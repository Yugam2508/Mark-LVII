"""
core/home/ac_state.py — what the AC is doing, as far as Jarvis knows, and how long it has run.

An IR remote is one-way: the AC never reports back. So the state here is "the last thing Jarvis told it",
recorded every time plugins/aircon.py sends a code. That is enough to answer "is the AC on?", to know the
current setpoint for comfort holds, and to add up running hours for the energy report.

    record("on") / record("temp_24") / record("off") / record("cool")
    state()                    -> {"power": "on", "setpoint": 24, "mode": "cool", "since": "..."}
    energy(start, end, kw, tariff, now)  -> hours, kWh, cost, per day

The run log is a list of intervals [start, end or None, setpoint]. A setpoint change closes one interval
and opens the next, so the estimate can weigh colder setpoints more. Kept for 400 days.

Standard library only: this also runs on the Raspberry Pi hub.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

KEEP_DAYS = 400
MODES = ("cool", "dry", "fan", "auto", "heat", "eco", "sleep", "turbo", "quiet")
# An inverter AC uses roughly 3-5 % more energy per degree colder. Rated power is taken as the draw at
# 25 °C; each degree below adds this share, each degree above removes it (floored at 40 %).
PER_DEGREE = 0.04
REF_SETPOINT = 25

_lock = threading.RLock()


def _default_path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "ac_state.json"
    except Exception:
        return Path(__file__).resolve().parents[2] / "memory" / "ac_state.json"


PATH: Path | None = None          # tests point this at a temp file


def _path() -> Path:
    return PATH or _default_path()


def _blank() -> dict:
    return {"power": "unknown", "setpoint": None, "mode": None, "since": None, "log": []}


def load() -> dict:
    try:
        with _lock:                           # not while it is being replaced
            d = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            b = _blank()
            b.update(d)
            return b
    except Exception:
        pass
    return _blank()


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    for left in range(10, -1, -1):
        try:
            tmp.replace(p)
            return
        except PermissionError:               # Windows: something is reading the old one for a moment
            if not left:
                raise
            time.sleep(0.05)


def _iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat()


def interpret(command: str) -> dict:
    """A saved code name -> what it does to the AC. {'power': 'on'|'off', 'setpoint': n, 'mode': m}."""
    c = (command or "").strip().lower()
    if c == "off":
        return {"power": "off"}
    m = re.match(r"^temp_(\d{2})$", c)
    if m:
        return {"power": "on", "setpoint": int(m.group(1))}
    if c in MODES:
        return {"power": "on", "mode": c}
    m = re.match(r"^(" + "|".join(MODES) + r")_(\d{2})$", c)        # "cool_24"
    if m:
        return {"power": "on", "mode": m.group(1), "setpoint": int(m.group(2))}
    if c == "on":
        return {"power": "on"}
    return {}


def record(command: str, now: dt.datetime | None = None) -> dict:
    """Note that `command` was sent. Returns the new state."""
    now = now or dt.datetime.now()
    eff = interpret(command)
    if not eff:
        return state()
    with _lock:
        d = load()
        log = d["log"]
        was_on = d["power"] == "on"
        new_set = eff.get("setpoint", d.get("setpoint"))
        if eff["power"] == "off":
            if log and log[-1][1] is None:
                log[-1][1] = _iso(now)
            if was_on or d["power"] == "unknown":
                d["since"] = _iso(now)
            d["power"] = "off"
        else:
            changed = new_set != d.get("setpoint")
            if not was_on:
                if log and log[-1][1] is None:          # stale open interval (state was unknown)
                    log[-1][1] = _iso(now)
                log.append([_iso(now), None, new_set])
                d["since"] = _iso(now)
            elif changed:
                if log and log[-1][1] is None:
                    log[-1][1] = _iso(now)
                log.append([_iso(now), None, new_set])
            d["power"] = "on"
            d["setpoint"] = new_set
            if eff.get("mode"):
                d["mode"] = eff["mode"]
        cutoff = now - dt.timedelta(days=KEEP_DAYS)
        d["log"] = [i for i in log if i[1] is None or dt.datetime.fromisoformat(i[1]) >= cutoff]
        d["updated"] = _iso(now)
        _save(d)
        return {k: v for k, v in d.items() if k != "log"}


def state() -> dict:
    d = load()
    return {k: v for k, v in d.items() if k != "log"}


def on_for(now: dt.datetime | None = None) -> float:
    """Hours the AC has been on in its current run (0 when off or unknown)."""
    now = now or dt.datetime.now()
    d = load()
    if d["power"] != "on" or not d.get("since"):
        return 0.0
    return max(0.0, (now - dt.datetime.fromisoformat(d["since"])).total_seconds() / 3600)


def factor(setpoint) -> float:
    if setpoint in (None, ""):
        return 1.0
    return max(0.4, 1 + PER_DEGREE * (REF_SETPOINT - float(setpoint)))


def energy(start: dt.datetime, end: dt.datetime, kw: float, tariff: float,
           now: dt.datetime | None = None, log: list | None = None) -> dict:
    """Running hours, kWh and cost between start and end, with a per-day breakdown."""
    now = now or dt.datetime.now()
    log = load()["log"] if log is None else log
    days: dict[str, list[float]] = {}
    hours = kwh = 0.0
    for a, b, sp in log:
        s = dt.datetime.fromisoformat(a)
        e = dt.datetime.fromisoformat(b) if b else now
        s, e = max(s, start), min(e, end)
        while s < e:                                       # split at midnight for the per-day view
            nxt = min(e, dt.datetime.combine(s.date() + dt.timedelta(days=1), dt.time()))
            h = (nxt - s).total_seconds() / 3600
            k = h * kw * factor(sp)
            day = days.setdefault(s.date().isoformat(), [0.0, 0.0])
            day[0] += h
            day[1] += k
            hours += h
            kwh += k
            s = nxt
    return {"hours": round(hours, 2), "kwh": round(kwh, 2), "cost": round(kwh * tariff, 2),
            "days": {d: (round(v[0], 2), round(v[1], 2), round(v[1] * tariff, 2)) for d, v in sorted(days.items())}}


def period(name: str, now: dt.datetime | None = None) -> tuple[dt.datetime, dt.datetime, str]:
    """'today' | 'yesterday' | 'week' | 'last_week' | 'month' | 'last_month' | 'year' -> (start, end, label)."""
    now = now or dt.datetime.now()
    today = dt.datetime.combine(now.date(), dt.time())
    n = (name or "month").lower().replace(" ", "_").replace("this_", "")
    if n == "today":
        return today, now, "today"
    if n == "yesterday":
        return today - dt.timedelta(days=1), today, "yesterday"
    if n in ("week", "7_days"):
        return today - dt.timedelta(days=6), now, "the last 7 days"
    if n == "last_week":
        mon = today - dt.timedelta(days=today.weekday())
        return mon - dt.timedelta(days=7), mon, "last week"
    if n == "last_month":
        first = today.replace(day=1)
        prev = (first - dt.timedelta(days=1)).replace(day=1)
        return prev, first, prev.strftime("%B")
    if n == "year":
        return today.replace(month=1, day=1), now, str(now.year)
    return today.replace(day=1), now, now.strftime("%B so far")
