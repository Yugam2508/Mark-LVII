"""
core/home/phone_clock.py — timed routines go on when no computer is on: the phone runs its own part of them.

The computer that runs the home routines (the hub, or your only PC) sends the phone a timetable with its memory
(core/phone_brain.py): the timed routines, AC plans and AC timers, each step already worked out into something the
phone can do. At the time, the phone asks whether that computer is there. It is: the computer runs the routine as
always. It isn't: the phone does the steps that are its own (AC, remotes, do not disturb, ringer, alarm, volume),
shows what is left for the PC, and tells the computer when it is back (Routines.kt).

NEVER TWICE
    Every timed run has a name, e.g. "routine:goodnight@2026-12-24T23:30", worked out the same way on both sides.
    While the computer runs it, every request to the phone carries that name (`during` here, "due" in
    plugins/phone_control.py). All these steps go through the phone, so the phone decides: what it did itself it
    answers with "already done", and what a computer has started it leaves alone. This holds however late either
    of them wakes up, and also when both are on but can't reach each other.

LEFT OUT
    AC plans with "if it's above 30" (the phone can't check), holding a room temperature, and any routine without
    a step the phone can do. While you are in another time zone the phone runs nothing by itself.
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

PHONE_STEPS = ("dnd", "ringer", "alarm", "volume", "lock")
KEEP_DAYS = 4

PATH: Path | None = None                # tests point this at a temp file
_here = threading.local()
_lock = threading.RLock()


# ── the name of one timed run ────────────────────────────────────────────────

def due_key(kind: str, name: str, at: datetime | float) -> str:
    at = datetime.fromtimestamp(at) if isinstance(at, (int, float)) else at
    return f"{kind}:{name}@{at.strftime('%Y-%m-%dT%H:%M')}"


@contextmanager
def during(due: str):
    """What this thread asks of the phone now belongs to the timed run `due` ("" = nothing timed)."""
    before = current()
    _here.due = due
    try:
        yield
    finally:
        _here.due = before


def current() -> str:
    return getattr(_here, "due", "")


# ── what the phone has done ──────────────────────────────────────────────────

def _path() -> Path:
    if PATH:
        return PATH
    from memory.memory_manager import get_base_dir
    return get_base_dir() / "memory" / "phone_ran.json"


def _load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def ran(due: str) -> bool:
    """Has the phone done (or begun) this one by itself?"""
    with _lock:
        return bool(due) and due in _load()


def mark(due: str, finished: bool = False) -> bool:
    """Remember that the phone took this one. True when that is news."""
    with _lock:
        d = _load()
        new = due not in d or (finished and not d[due].get("finished"))
        if new:
            now = time.time()
            d = {k: v for k, v in d.items() if now - v.get("heard", 0) < KEEP_DAYS * 86400}
            d[due] = {"heard": now, "finished": finished}
            p = _path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            tmp.replace(p)
        return new


def heard(runs) -> None:
    """The phone's own runs of the last days, sent every time it links: record the new ones here."""
    from core import hub_care, phone_events
    from core.home import service
    for r in (runs if isinstance(runs, list) else [])[:60]:
        due = str(r.get("due") or "")[:160] if isinstance(r, dict) else ""
        kind, _, rest = due.partition(":")
        name = rest.rpartition("@")[0]
        if kind not in ("routine", "plan", "ac") or not name:
            continue
        finished = bool(r.get("finished"))
        if not mark(due, finished):
            continue
        hub_care.handled(due)
        if not finished:
            continue
        results = [{"text": str(x.get("text") or "")[:200], "ok": bool(x.get("ok")), "note": str(x.get("note") or "")[:200]}
                   for x in (r.get("results") or [])[:60] if isinstance(x, dict)]
        for x in (r.get("results") or [])[:60]:
            if isinstance(x, dict) and x.get("ok") and x.get("ac"):
                phone_events.ac_sent(str(x["ac"])[:40], x.get("at"))
        if kind == "routine":
            service.record_run(name, "time, by your phone", results)


# ── the timetable ────────────────────────────────────────────────────────────

def step(s: dict) -> dict:
    """A routine's step as the phone does it. {"text", "do"/"wait"/"say"/"pc": …}"""
    text, args = str(s.get("text") or "")[:200], dict(s.get("args") or {})
    tool, action = s.get("tool"), str(args.pop("action", ""))
    if s.get("type") == "wait":
        return {"text": text, "wait": int(s.get("seconds") or 0)}
    if s.get("type") == "say":
        return {"text": text, "say": str(s.get("speech") or text)[:300]}
    if s.get("type") == "tool":
        if tool == "aircon" and action == "send":
            from plugins.aircon import _name
            return _ac(text, _name(args.get("command", ""), args.get("temperature")))
        if tool == "ir_remote" and action == "press":
            return {"text": text, "do": "ir", "device": str(args.get("device") or ""),
                    "button": str(args.get("button") or ""), "repeat": int(args.get("repeat") or 1)}
        if tool == "phone_control" and action in PHONE_STEPS:
            return {"text": text, "do": action, "args": args}
    return {"text": text, "pc": True}


def _ac(text: str, button: str) -> dict:
    return {"text": text, "do": "ir", "device": "ac", "button": button, "repeat": 1}


def _command(name: str) -> str:
    return "AC " + name.replace("temp_", "to ").replace("_", " ")


def _items(now: datetime) -> list[dict]:
    from core.home import store
    from plugins import ac_comfort, aircon
    out = []
    routines = store.load()
    for k in store.TEMPLATES:                    # the starter ones answer to their name before they are ever changed
        routines.setdefault(k, store.from_template(k))
    for k, r in sorted(routines.items()):
        steps = [step(s) for s in r.get("steps") or [] if isinstance(s, dict)]
        if r.get("from_hub") or not any("do" in s for s in steps):
            continue
        item = {"id": f"routine:{k}", "name": k, "steps": steps, "phrases": (r.get("phrases") or [])[:10]}
        if r.get("at") and r.get("enabled", True):
            item.update(at=r["at"], days=r.get("days") or [1, 2, 3, 4, 5, 6, 7])
        out.append(item)
    plans = ac_comfort.load()
    for p in [] if plans["paused"] else plans["plans"]:
        if p.get("off") or p.get("if_above") not in (None, "") or not p.get("id"):
            continue
        item = {"id": f"plan:{p['id']}", "name": _command(p["command"]), "steps": [_ac(_command(p["command"]), p["command"])]}
        if p.get("days"):
            item.update(at=p["at"], days=[d + 1 for d in p["days"]])
        elif p.get("date"):
            item["once"] = f"{p['date']}T{p['at']}"
        else:
            continue
        out.append(item)
    for i in aircon._load():
        if not i.get("retry") and i.get("id") and datetime.fromisoformat(i["at"]) > now:
            out.append({"id": f"ac:{i['id']}", "name": _command(i["command"]), "once": i["at"][:16],
                        "steps": [_ac(_command(i["command"]), i["command"])]})
    return out


def timetable(now: datetime | None = None) -> dict | None:
    """For the phone, or None when another computer runs the routines (the phone then keeps that one's)."""
    from core import hub_role
    from core.home import service
    if hub_role.other():
        return None
    now = now or datetime.now()
    # Which Wi-Fi is home? A laptop's own network says nothing about that; the hub's does.
    home = service.home_prefixes() if hub_role.is_hub() or service.setting("home_networks", "") else []
    offset = now.astimezone().utcoffset()
    return {"offset": int(offset.total_seconds()) if offset else 0, "home": home, "items": _items(now)[:80]}
