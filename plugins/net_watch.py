"""
plugins/net_watch.py — "is my internet down?", "tell me when it's back", "watch my connection".

    "Is my internet down?" / "why is the Wi-Fi not working"   action=check
    "Watch my connection" / "tell me if the internet drops"    action=watch on=true
    "Stop watching the internet"                               action=watch on=false
    "Tell me when the internet is back"                        action=once
    "How has my internet been today?" / "this week"            action=history period=today|week
    "Is the connection watch on?"                              action=status

A check needs no extra packages: TCP connects (2 s) to 1.1.1.1:443 and 8.8.8.8:53, a DNS
lookup of a well-known name, and the default gateway (read from `route print -4 0.0.0.0`)
reached by a TCP connect or one ping. From those three answers it says WHERE it is broken:
    gateway unreachable             -> router / Wi-Fi
    gateway fine, no internet       -> the provider (ISP)
    internet fine, names do not     -> DNS
Latency is the TCP connect time in milliseconds.

Watch mode runs a thread that checks every 15 s; two failures in a row count as down (a
single blip is ignored). Outages are kept in CONFIG_DIR/net_watch.json (last 200). While it
is down the cloud voice cannot be reached, so a card and a log line are used; when it is
back JARVIS says "Internet is back after N minutes". "once" watches only until the next
recovery and then switches itself off. The watch resumes after a restart if it was on.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import threading
import time

from core import outcome

WINDOWS = sys.platform.startswith("win")
INTERVAL_S = 15
TIMEOUT_S = 2.0
FAILS_FOR_DOWN = 2
MAX_OUTAGES = 200
DNS_NAME = "www.google.com"
TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 53))

_lock = threading.Lock()
_started = [False]
_tracker = [None]

_KIND_TEXT = {
    "router": "the router or Wi-Fi (the PC cannot reach its gateway)",
    "isp": "the internet provider (the router answers, the internet does not)",
    "dns": "DNS (addresses work, names do not)",
    "internet": "the internet connection (the gateway could not be identified)",
    "ok": "nothing, the connection is fine",
}


# ---------------------------------------------------------------- pure logic

def parse_default_gateway(text: str) -> str | None:
    """Gateway of the lowest-metric 0.0.0.0/0 route in `route print -4` output."""
    best = None
    for line in (text or "").splitlines():
        m = re.match(r"\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\S+)\s+(\d{1,3}(?:\.\d{1,3}){3})\s+(\d+)\s*$", line)
        if not m:
            continue
        gw = m.group(1)
        if not re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", gw) or gw == "0.0.0.0":
            continue                                    # "On-link" routes have no gateway
        metric = int(m.group(3))
        if best is None or metric < best[0]:
            best = (metric, gw)
    return best[1] if best else None


def diagnose(gateway_ok, ip_ok: bool, dns_ok: bool) -> str:
    """'ok' | 'dns' | 'router' | 'isp' | 'internet' (gateway_ok None = unknown)."""
    if ip_ok:
        return "ok" if dns_ok else "dns"
    if gateway_ok is False:
        return "router"
    if gateway_ok:
        return "isp"
    return "internet"


class Tracker:
    """Blip filter and outage bookkeeping. feed() returns None, ('down', start) or ('up', record)."""

    def __init__(self, fails_for_down: int = FAILS_FOR_DOWN):
        self.need = fails_for_down
        self.fails = 0
        self.first_fail: float | None = None
        self.outage: dict | None = None

    def feed(self, ok: bool, kind: str, now: float):
        if ok:
            self.fails, self.first_fail = 0, None
            if self.outage:
                rec = dict(self.outage, end=now)
                self.outage = None
                return ("up", rec)
            return None
        if self.fails == 0:
            self.first_fail = now
        self.fails += 1
        if self.outage:
            if kind and kind != "ok":
                self.outage["kind"] = kind
            return None
        if self.fails >= self.need:
            self.outage = {"start": self.first_fail, "end": None, "kind": kind}
            return ("down", self.first_fail)
        return None


def _day_start(now: float) -> float:
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def summarize(outages: list, now: float, period: str = "today") -> dict:
    since = _day_start(now) if period == "today" else _day_start(now) - 6 * 86400
    count, total, longest = 0, 0.0, 0.0
    for o in outages:
        start = float(o.get("start") or 0)
        end = float(o["end"]) if o.get("end") else now
        if end < since:
            continue
        count += 1
        d = max(0.0, end - max(start, since))
        total += d
        longest = max(longest, d)
    return {"period": period, "outages": count, "downtime_minutes": round(total / 60, 1),
            "longest_minutes": round(longest / 60, 1)}


def minutes_text(seconds: float) -> str:
    m = seconds / 60
    if m < 1:
        return "less than a minute"
    m = round(m)
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h, r = divmod(m, 60)
    return f"{h} hour{'s' if h != 1 else ''}" + (f" {r} min" if r else "")


# ---------------------------------------------------------------- state file

def _file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "net_watch.json"


def load() -> dict:
    base = {"watch": False, "once": False, "outages": []}
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return {**base, **d} if isinstance(d, dict) else base
    except Exception:
        return base


def save(cfg: dict) -> None:
    cfg = dict(cfg, outages=list(cfg.get("outages") or [])[-MAX_OUTAGES:])
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    tmp.replace(f)


def record_outage(cfg: dict, rec: dict) -> None:
    """Add or update (same start) an outage record in cfg['outages']."""
    out = cfg.setdefault("outages", [])
    for i, o in enumerate(out):
        if o.get("start") == rec.get("start"):
            out[i] = rec
            return
    out.append(rec)


# ---------------------------------------------------------------- probes

def tcp_ms(host: str, port: int, timeout: float = TIMEOUT_S):
    """Connect time in ms, or None. A refused connection still proves the host is there (returns ms)."""
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except ConnectionRefusedError:
        pass
    except OSError:
        return None
    return round((time.perf_counter() - t0) * 1000)


def dns_ok(name: str = DNS_NAME, timeout: float = TIMEOUT_S) -> bool:
    res = [False]

    def work():
        try:
            res[0] = bool(socket.getaddrinfo(name, 443))
        except Exception:
            res[0] = False

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout)
    return res[0]


def default_gateway() -> str | None:
    if not WINDOWS:
        return None
    try:
        r = subprocess.run(["route", "print", "-4", "0.0.0.0"], capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_default_gateway(r.stdout)
    except Exception:
        return None


def gateway_reachable(gw: str):
    """True/False, or None when there is no gateway to test."""
    if not gw:
        return None
    for port in (443, 80, 53):
        if tcp_ms(gw, port, 1.0) is not None:
            return True
    try:
        r = subprocess.run(["ping", "-n", "1", "-w", "1000", gw], capture_output=True, text=True, timeout=4,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0 and "TTL=" in (r.stdout or "").upper()
    except Exception:
        return False


def _par(fns: dict) -> dict:
    out: dict = {}
    ths = []
    for k, f in fns.items():
        def w(k=k, f=f):
            try:
                out[k] = f()
            except Exception:
                out[k] = None
        t = threading.Thread(target=w, daemon=True)
        t.start()
        ths.append(t)
    for t in ths:
        t.join(8)
    return out


def check() -> dict:
    """One full probe. Keys: ok, kind, latency_ms, gateway, gateway_ok, ip_ok, dns_ok."""
    gw = default_gateway()
    r = _par({"a": lambda: tcp_ms(*TARGETS[0]), "b": lambda: tcp_ms(*TARGETS[1]),
              "dns": dns_ok, "gw": lambda: gateway_reachable(gw)})
    lat = [x for x in (r.get("a"), r.get("b")) if x is not None]
    ip_ok = bool(lat)
    d_ok = bool(r.get("dns"))
    gw_ok = r.get("gw")
    kind = diagnose(gw_ok, ip_ok, d_ok)
    return {"ok": kind == "ok", "kind": kind, "latency_ms": min(lat) if lat else None,
            "gateway": gw, "gateway_ok": gw_ok, "ip_ok": ip_ok, "dns_ok": d_ok}


# ---------------------------------------------------------------- watcher

def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(text)
        except Exception:
            pass


def _say_down(kind: str, player) -> None:
    text = f"Internet is down. Likely cause: {_KIND_TEXT.get(kind, kind)}."
    _log(player, text)
    try:
        from core import addons
        addons.notice("Internet is down", text, "warning")
    except Exception:
        pass


def _say_up(rec: dict, player) -> None:
    mins = minutes_text((rec["end"] or time.time()) - rec["start"])
    text = f"Internet is back after {mins}."
    _log(player, text)
    try:
        from core import addons
        addons.notify("Internet is back", text,
                      f"Tell the user briefly: the internet is back after {mins}.", kind="info")
    except Exception:
        pass


def step(trk: Tracker, res: dict, now: float, player=None) -> str | None:
    """Apply one probe result: persist/announce outages. Returns 'down', 'up' or None."""
    ev = trk.feed(bool(res.get("ok")), res.get("kind") or "internet", now)
    with _lock:
        cfg = load()
        if trk.outage:
            record_outage(cfg, dict(trk.outage))
        if ev and ev[0] == "up":
            record_outage(cfg, ev[1])
            if cfg.get("once"):
                cfg["once"] = False
                cfg["watch"] = False
        elif cfg.get("once") and res.get("ok") and not trk.outage:
            cfg["once"], cfg["watch"] = False, False        # it was only a blip: nothing to wait for
            save(cfg)
        if ev or trk.outage:
            save(cfg)
    if ev and ev[0] == "down":
        _say_down(trk.outage["kind"], player)
    elif ev and ev[0] == "up":
        _say_up(ev[1], player)
    return ev[0] if ev else None


def _loop(player=None) -> None:
    trk = _tracker[0] or Tracker()
    _tracker[0] = trk
    while True:
        try:
            cfg = load()
            if not cfg.get("watch"):
                with _lock:
                    _started[0] = False
                return
            step(trk, check(), time.time(), player)
        except Exception as e:
            print(f"[net_watch] {e}")
        time.sleep(INTERVAL_S)


def _ensure_loop(player=None) -> None:
    with _lock:
        if _started[0]:
            return
        _started[0] = True
        _tracker[0] = Tracker()
    threading.Thread(target=_loop, args=(player,), name="net_watch", daemon=True).start()


def _set_watch(on: bool, once: bool = False) -> None:
    with _lock:
        cfg = load()
        cfg["watch"], cfg["once"] = on, once
        save(cfg)


# ---------------------------------------------------------------- plugin

PLUGIN = {
    "name": "net_watch",
    "description": (
        "Internet connection check and watcher. action=check: is the internet up, and if not, is it the "
        "router/Wi-Fi, the provider or DNS (with latency). action=watch on=true/false: watch in the background "
        "and announce outages and recovery. action=once: tell me when the internet is back (watches only "
        "until the next recovery). action=history period=today|week: outages and downtime. action=status."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["check", "watch", "once", "history", "status"]},
            "on": {"type": "BOOLEAN", "description": "For watch: true to start, false to stop"},
            "period": {"type": "STRING", "enum": ["today", "week"]},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Is the internet down? Router vs ISP vs DNS, outage watcher and history.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "check")
    try:
        if action == "check":
            r = check()
            facts = {"internet": "up" if r["ok"] else "down", "cause": r["kind"], "latency_ms": r["latency_ms"],
                     "gateway": r["gateway"], "gateway_reachable": r["gateway_ok"], "dns": r["dns_ok"]}
            return outcome.done("net_check", **facts)
        if action == "watch":
            on = parameters.get("on")
            on = True if on is None else bool(on)
            _set_watch(on, False)
            if on:
                _ensure_loop(player)
            return outcome.done("net_watch", watching=on)
        if action == "once":
            r = check()
            if r["ok"]:
                return outcome.done("net_once", internet="up", watching=False, latency_ms=r["latency_ms"])
            _set_watch(True, True)
            with _lock:
                trk = Tracker()
                trk.feed(False, r["kind"], time.time())
                _tracker[0] = trk
                started = _started[0]
                _started[0] = True
            if not started:
                threading.Thread(target=_loop, args=(player,), name="net_watch", daemon=True).start()
            return outcome.done("net_once", internet="down", cause=r["kind"], watching=True,
                                note="will announce when it is back")
        if action == "history":
            period = "week" if str(parameters.get("period") or "today") == "week" else "today"
            return outcome.done("net_history", **summarize(load()["outages"], time.time(), period))
        if action == "status":
            cfg = load()
            trk = _tracker[0]
            return outcome.done("net_status", watching=bool(cfg.get("watch")), once=bool(cfg.get("once")),
                                down_now=bool(trk and trk.outage),
                                **{k: v for k, v in summarize(cfg["outages"], time.time()).items() if k != "period"})
        return outcome.failed("net_watch", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"net_{action}", str(e)[:160])


try:
    if load().get("watch"):
        _ensure_loop()
except Exception:
    pass
