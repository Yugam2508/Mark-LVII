"""
core/home/board.py — what the hub page (/home, dashboard/static/home.html) shows and what its buttons do.

    board()      the house and Jarvis's own health, as one JSON-able dict. On a computer that isn't the hub
                 this is the HUB's board, plus the health of the computer you are at.
    local()      this computer's own board (what the hub answers with)
    do(request)  one press on the page: {"do": "ac", "command": "off"} …  → {"ok": bool, "text": "…"}

Every part is optional: a part that fails is left out or says why, and never takes the page with it. Slow
parts (Home Assistant, the phone, Windows settings) are read in the background and shown with their age, so
a wall tablet asking every few seconds costs next to nothing.

Buttons go through the same tools as the voice (aircon, ac_comfort, ir_remote, home_routines), so a press,
"Jarvis, AC off" and a routine all leave the same state behind. Locks, garage doors and alarms are shown by
Home Assistant itself, not here: those need the on-screen confirmation.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from core import hub_care, hub_role, outcome
from core.home import ac_state, ircodes, link, store

SWITCHABLE = ("light", "switch", "fan", "input_boolean", "scene")
MAX_DEVICES = 80
_started = time.time()
_cache: dict[str, dict] = {}
_lock = threading.Lock()


# ── reading slowly changing things in the background ─────────────────────────

def _slow(name: str, every: float, fn, wait: float = 0.0):
    """The last value of fn(), refreshed on a thread when it is older than `every` seconds. The first
    request waits up to `wait` for it. Returns (value or None, age in seconds or None)."""
    with _lock:
        c = _cache.setdefault(name, {"at": 0.0, "value": None, "busy": None})
        thread = c["busy"]
        if thread is None and time.time() - c["at"] > every:
            def go():
                try:
                    value = fn()
                except Exception as e:
                    print(f"[Home] board {name}: {type(e).__name__}: {e}")
                    value = None
                with _lock:
                    c.update(at=time.time(), value=value, busy=None)
            thread = c["busy"] = threading.Thread(target=go, name=f"board-{name}", daemon=True)
            thread.start()
        first = not c["at"]
    if thread is not None and first and wait:
        thread.join(wait)
    with _lock:
        return c["value"], (time.time() - c["at"] if c["at"] else None)


def forget(name: str) -> None:
    """Something was just pressed: read this part again next time."""
    with _lock:
        if name in _cache:
            _cache[name]["at"] = min(_cache[name]["at"], 1.0)


# ── the house ────────────────────────────────────────────────────────────────

def _ac() -> dict:
    from plugins import ac_comfort, aircon
    have, st = aircon.codes(), ac_state.state()
    now = dt.datetime.now()
    kw, tariff = ac_comfort.setting("power_kw"), ac_comfort.setting("tariff")
    week = ac_state.energy(*ac_state.period("week", now)[:2], kw, tariff, now=now)
    days = []
    for i in range(6, -1, -1):
        d = (now.date() - dt.timedelta(days=i)).isoformat()
        h, _k, cost = week["days"].get(d, (0.0, 0.0, 0.0))
        days.append({"date": d, "hours": h, "cost": cost})
    plans = ac_comfort.load()
    temps = sorted(ac_comfort.saved_temps())
    coming = [{"at": i["at"], "command": i["command"], "id": i["id"], "kind": "timer"} for i in aircon._load()
              if dt.datetime.fromisoformat(i["at"]) > now]
    if not plans["paused"]:
        for p in plans["plans"]:
            t = ac_comfort.next_fire(p, now) if p.get("days") else (
                dt.datetime.fromisoformat(f"{p['date']}T{p['at']}") if p.get("date") else None)
            if t and t < now and p.get("days"):
                t = ac_comfort.next_fire({**p, "last": now.isoformat(timespec="minutes")}, now)
            if t and not p.get("off"):
                coming.append({"at": t.isoformat(timespec="minutes"), "command": p["command"], "id": p["id"],
                               "kind": "plan", "days": ac_comfort.days_label(p.get("days") or [])})
    coming.sort(key=lambda c: c["at"])
    room, _age = _slow("room", 60, ac_comfort.room_temp, wait=2)
    others = sorted(k for k in have if k not in ("on", "off", "power") and not k.startswith("temp_"))
    return {"power": st.get("power"), "setpoint": st.get("setpoint"), "mode": st.get("mode"),
            "since": st.get("since"), "room": room, "temps": temps, "modes": others[:12],
            "can_on": bool(aircon.resolve("on", have)[0]), "can_off": bool(aircon.resolve("off", have)[0]),
            "codes": len(have), "hold": plans.get("hold"), "paused": plans["paused"], "next": coming[:5],
            "days": days, "currency": ac_comfort.setting("currency")}


def _remotes() -> list[dict]:
    from plugins import ir_remote
    return [{"device": d, "buttons": sorted(b)} for d, b in sorted(ir_remote.devices().items())]


def _routines() -> list[dict]:
    from core.home import service
    saved, running = store.load(), service.running()
    out = []
    for k in [*store.TEMPLATES, *(k for k in saved if k not in store.TEMPLATES)]:
        r = saved.get(k) or store.from_template(k)
        failed = [x for x in r.get("last_results") or [] if not x.get("ok")]
        nxt = service.next_run(k)
        out.append({"name": k, "steps": [s.get("text", "") for s in r.get("steps") or []], "at": r.get("at") or "",
                    "days": r.get("days") or [], "on": r.get("on") or "", "enabled": r.get("enabled", True),
                    "running": k in running, "last_run": r.get("last_run") or 0, "last_by": r.get("last_source") or "",
                    "next": nxt, "failed": [f"{x.get('text')}: {x.get('note')}" for x in failed][:6]})
    return out


def _read_devices() -> dict:
    from plugins import home_assistant as ha
    if not all(ha._cfg()):
        return {"state": "off", "items": []}
    try:
        states = ha._api("GET", "/states") or []
    except Exception as e:
        return {"state": "down", "text": str(e)[:160], "items": []}
    items = []
    for e in states:
        eid = str(e.get("entity_id") or "")
        domain = eid.split(".")[0]
        if domain in SWITCHABLE:
            a = e.get("attributes") or {}
            level = a.get("brightness") if e.get("state") == "on" else None
            items.append({"id": eid, "name": str(a.get("friendly_name") or eid)[:60], "kind": domain,
                          "state": str(e.get("state"))[:20],
                          "level": round(level / 255 * 100) if isinstance(level, (int, float)) else None})
    items.sort(key=lambda i: (SWITCHABLE.index(i["kind"]), i["name"].lower()))
    return {"state": "on", "items": items[:MAX_DEVICES], "more": max(0, len(items) - MAX_DEVICES)}


def _devices() -> dict:
    value, age = _slow("devices", 8, _read_devices, wait=4)
    return {**(value or {"state": "reading", "items": []}), "age": age}


def _problems() -> dict:
    from plugins import home_health
    value, age = _slow("problems", 300, lambda: home_health.check_all()[0])
    items = sorted(value or [], key=lambda p: ("bad", "warn", "info").index(p["level"]))
    return {"ready": value is not None, "age": age,
            "items": [{"level": p["level"], "what": str(p["what"])[:80], "text": str(p["problem"])[:160]}
                      for p in items[:30] if not p["key"].startswith("hub:")]}       # the Hub line says those


# ── Jarvis himself ───────────────────────────────────────────────────────────

def _assistant():
    from core import addons
    return addons.assistant()


def _phones() -> list[str]:
    d = getattr(_assistant(), "_dashboard", None)
    return [str(p.get("name") or "phone") for p in list((getattr(d, "_phones", None) or {}).values())]


def _voice():
    from core import offline
    a = _assistant()
    if hub_role.is_box():
        return "info", "this hub doesn't talk; your phone and PCs do"
    if a is None:
        return "warn", "starting"
    if getattr(a, "session", None) is not None:
        return "ok", "connected"
    return ("warn", "no internet: answering from this computer") if offline.is_down() else ("bad", "not connected")


def _phone():
    names = _phones()
    return ("ok", "linked: " + ", ".join(names)) if names else \
        ("warn", "no phone linked, so the AC and remotes can't be used")


def _tailscale():
    from core import tailnet
    s = tailnet.status()
    if s.get("running") and s.get("ip"):
        return "ok", "connected"
    return "warn", "not connected: nothing reaches Jarvis from outside" if s.get("installed") else "not installed"


def _sync():
    from memory.config_manager import get_plugin_setting
    from plugins import device_sync
    if not get_plugin_setting(device_sync.NAMESPACE, "enabled", False):
        return "warn", "off: this computer keeps its memory to itself"
    last, result = device_sync._status.get("last_run"), str(device_sync._status.get("last_result") or "")
    if result.startswith("error") or "Nothing was changed" in result:
        return "bad", result[:160]
    return "ok", f"last at {last[:5]}" if last else "waiting for the first round"


def _crashes():
    from core import crash_guard
    week = time.time() - 7 * 86400
    recent = [p for p in crash_guard.reports() if p.stat().st_mtime > week]
    if not recent:
        return "ok", "none this week"
    return "warn", f"{len(recent)} this week, newest: {crash_guard.summary(recent[-1])[:110]}"


def _backup():
    from plugins import backup
    return backup.store.health()


def _hub():
    if hub_role.is_hub():
        from core import hub_check
        found = hub_check.problems()
        if not found:
            return "ok", "this computer, and it is ready to be left on"
        return "warn", "this computer. " + "; ".join(f"{w}: {fix}" for w, fix in found)[:300]
    r = hub_role.other()
    if not r:
        return "info", 'none set up: say "this PC is my hub" on the one that stays on'
    name = r.get("name") or "another computer"
    return ("ok", f"{name}, and it answers") if hub_role.reachable() else ("bad", f"{name} doesn't answer")


CHECKS = (("Voice", _voice), ("Phone", _phone), ("Hub", _hub), ("Tailscale", _tailscale), ("Memory sync", _sync),
          ("Backup", _backup), ("Crashes", _crashes))


def _read_health() -> list[dict]:
    out = []
    for name, fn in CHECKS:
        try:
            level, text = fn()
        except Exception as e:
            level, text = "info", f"couldn't check ({str(e)[:80]})"
        out.append({"name": name, "level": level, "text": text})
    return out


def _vitals() -> dict:
    from plugins import holo_display
    return holo_display._vitals()


def _identity() -> dict:
    from core import edition
    try:
        from plugins import device_link
        name = device_link.me()
    except Exception:
        name = "this computer"
    return {"name": name, "mark": edition.MARK, "up_seconds": int(time.time() - _started), "is_hub": hub_role.is_hub()}


def health() -> dict:
    rows, _age = _slow("health", 30, _read_health, wait=4)
    vitals, _age = _slow("vitals", 5, _vitals, wait=1)
    return {**_identity(), "checks": rows or [], "vitals": vitals or {}}


# ── the whole page ───────────────────────────────────────────────────────────

def _limits() -> list[str]:
    if not hub_role.is_box():
        return []
    from core import box
    return list(box.LIMITS)


def _presence() -> str:
    from core.home import service
    return service.presence_state()


def local() -> dict:
    out: dict = {"time": dt.datetime.now().isoformat(timespec="seconds"), "health": health()}
    for key, fn in (("ac", _ac), ("remotes", _remotes), ("routines", _routines), ("devices", _devices),
                    ("problems", _problems), ("notes", hub_care.notes), ("presence", _presence), ("phones", _phones),
                    ("limits", _limits)):
        try:
            out[key] = fn()
        except Exception as e:
            print(f"[Home] board {key}: {type(e).__name__}: {e}")
            out[key] = None
    return out


def board() -> dict:
    """What the page shows here: the hub's board when another computer is the hub and answers."""
    from_hub = link.snapshot()
    if from_hub:
        return {**from_hub, "via": "hub", "here": {**health(), "notes": hub_care.notes()}}
    out = local()
    other = hub_role.other()
    return {**out, "via": "alone" if other else "self", "hub_name": (other or {}).get("name") or ""}


# ── buttons ──────────────────────────────────────────────────────────────────

def _tool(name: str, args: dict) -> dict:
    import importlib
    return _said(importlib.import_module(f"plugins.{name}").run(args, player=None))


def _said(result: str) -> dict:
    """A tool's status line, for a person. 'unverified' is what every IR send answers: it was sent."""
    import re
    status = (re.match(r"status=(\w+)", result) or [None, ""])[1]
    facts = {k: a or b for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|(\S+))', result.splitlines()[0] if result else "")}
    ok = status in (outcome.DONE, outcome.UNVERIFIED, outcome.STARTED)
    if not ok:
        return {"ok": False, "text": facts.get("reason") or facts.get("question") or facts.get("error")
                or outcome.unwrap(result)[:200] or "it didn't work"}
    return {"ok": True, "text": facts.get("did_not_work") and "Didn't work: " + facts["did_not_work"]
            or facts.get("note") or ("Sent" if status == outcome.UNVERIFIED else
                                     "Started" if status == outcome.STARTED else "Done")}


def _do_ac(q: dict) -> dict:
    command = ircodes.slug(q.get("command"))
    return _tool("aircon", {"action": "send", "command": command})


def _do_ac_nudge(q: dict) -> dict:
    return _tool("ac_comfort", {"action": "nudge", "delta": 1 if q.get("warmer") else -1})


def _do_ac_mark(q: dict) -> dict:
    return _tool("ac_comfort", {"action": "mark", "command": "on" if q.get("on") else "off"})


def _do_ac_timer(q: dict) -> dict:
    minutes = max(1, min(24 * 60, int(q.get("minutes") or 60)))
    return _tool("aircon", {"action": "schedule", "command": ircodes.slug(q.get("command") or "off"),
                            "in_minutes": minutes})


def _do_ac_timers_off(_q: dict) -> dict:
    return _tool("aircon", {"action": "cancel"})


def _do_remote(q: dict) -> dict:
    return _tool("ir_remote", {"action": "press", "device": str(q.get("device") or ""),
                               "button": str(q.get("button") or ""), "repeat": 1})


def _do_routine(q: dict) -> dict:
    from core.home import service
    if q.get("stop"):
        return _tool("home_routines", {"action": "cancel", "name": str(q.get("name") or "")})
    r = service.run_routine(str(q.get("name") or ""), source="manual", wait=6.0)
    if not r.get("ok"):
        return {"ok": False, "text": r.get("error") or "it didn't start"}
    service.note_said(r["name"])
    bad = [x for x in r.get("results") or [] if not x["ok"]]
    if bad:
        return {"ok": False, "text": "Didn't work: " + "; ".join(f"{x['text']} ({x['note']})" for x in bad)[:400]}
    return {"ok": True, "text": "Done" if "results" in r else "Running"}


def _do_device(q: dict) -> dict:
    from plugins import home_assistant as ha
    eid = str(q.get("id") or "")
    domain = eid.split(".")[0]
    if domain not in SWITCHABLE or not all(c.isalnum() or c in "._" for c in eid):
        return {"ok": False, "text": "That one can't be switched from here"}
    if domain == "scene":
        ha._call("scene", "turn_on", {"entity_id": eid})
    else:
        ha._call("homeassistant", "turn_on" if q.get("on") else "turn_off", {"entity_id": eid})
    forget("devices")
    return {"ok": True, "text": "Done"}


def _do_codes_read(q: dict) -> dict:
    """Paste, file or link → the codes in it, for the page to try one by one. Nothing is saved yet."""
    got = ircodes.read(str(q.get("text") or ""), ac=ircodes.slug(q.get("device") or "ac") in ("ac", "aircon"))
    return {"ok": True, "text": f"{len(got.codes)} codes from a {got.source}", "codes": got.codes,
            "skipped": got.skipped[:20]}


def _do_codes_try(q: dict) -> dict:
    """Send a code that isn't saved. The AC's record is left alone: whether it answered isn't known yet."""
    from plugins import aircon
    r = aircon.send_raw(ircodes.one(q.get("code")))
    return {"ok": bool(r.get("ok")), "text": "Sent. Did it react?" if r.get("ok") else str(r.get("text") or "")[:200]}


def _do_codes_save(q: dict) -> dict:
    codes = q.get("codes")
    if not isinstance(codes, dict) or not codes or len(codes) > ircodes.MAX_CODES:
        return {"ok": False, "text": "Nothing to save"}
    clean = {ircodes.slug(k): ircodes.one(v) for k, v in codes.items() if ircodes.slug(k)}
    device = ircodes.slug(q.get("device") or "ac")
    if device in ("ac", "aircon"):
        r = _tool("aircon", {"action": "set_code", "code": json.dumps(clean)})
    else:
        r = _tool("ir_remote", {"action": "save_code", "device": device, "code": json.dumps(clean)})
    return {**r, "text": f"Saved {len(clean)} codes" if r["ok"] else r["text"]}


def _do_note_done(q: dict) -> dict:
    note = str(q.get("id") or "")
    hub_care.done(note)
    if link.client():
        link.ask("note_done", timeout=8, id=note)
    return {"ok": True, "text": "Done"}


ACTIONS = {"note_done": _do_note_done, "ac": _do_ac, "ac_nudge": _do_ac_nudge, "ac_mark": _do_ac_mark, "ac_timer": _do_ac_timer,
           "ac_timers_off": _do_ac_timers_off, "remote": _do_remote, "routine": _do_routine, "device": _do_device,
           "codes_read": _do_codes_read, "codes_try": _do_codes_try, "codes_save": _do_codes_save}


def do(request: dict) -> dict:
    q = request if isinstance(request, dict) else {}
    fn = ACTIONS.get(str(q.get("do") or ""))
    if fn is None:
        return {"ok": False, "text": "Unknown button"}
    try:
        return fn(q)
    except ircodes.NotUnderstood as e:
        text = str(e)
        return {"ok": False, "text": text[:1].upper() + text[1:]}
    except Exception as e:
        return {"ok": False, "text": str(e)[:200] or type(e).__name__}
