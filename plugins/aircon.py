"""
plugins/aircon.py — the AC, through the phone's IR blaster.

    "Turn the AC on" / "AC off"                        action=send command=on | off
    "Set the AC to 24"                                 action=send temperature=24
    "AC on at 6pm" / "turn the AC off in 2 hours"      action=schedule command=on at=18:00 | in_minutes=120
    "What's scheduled for the AC?" / "cancel it"       action=schedules | cancel
    "Is the IR blaster working?"                       action=check
    "Save this code as AC on: 0000 006D …"             action=set_code command=on code=…

HOW IT WORKS
    The phone (Jarvis app, Mark LXIV or later) transmits the code; the phone must be in the room and pointed
    roughly at the AC. An AC remote sends its whole state (power, mode, temperature, fan) in every press, so
    a "code" here is one complete state: "on" might be "cool, 24°, auto fan". Codes are saved by name in the
    plugin settings (shared between your PCs); a name like temp_24 is used for "set it to 24".

WHERE CODES COME FROM
    The phone can only send, not learn. Get the codes for your AC's model as Pronto hex (starts "0000 ")
    from an IR code database, or as a raw list "38000,9000,4500,…" (carrier Hz, then microseconds), and say
    or paste "save this code as …". Built-in encoders for specific brands can then replace this step.

Schedules stay on this computer (memory/aircon_schedule.json). One missed by more than 15 minutes
(the PC was asleep) is skipped and reported, so the AC never turns on hours late.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from pathlib import Path

from core import addons, outcome
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "aircon"
LATE_LIMIT = dt.timedelta(minutes=15)
_lock = threading.Lock()
_PRONTO = re.compile(r"^0000( [0-9A-Fa-f]{4}){5,}$")
_RAW = re.compile(r"^\d{5}([ ,]+\d{1,6}){2,}$")


def codes() -> dict:
    c = get_plugin_setting(NAMESPACE, "codes", {}) or {}
    return dict(c) if isinstance(c, dict) else {}


def valid_code(code: str) -> bool:
    c = re.sub(r"\s+", " ", (code or "").strip())
    return bool(_PRONTO.match(c) or _RAW.match(c))


def _name(command: str = "", temperature=None) -> str:
    if temperature not in (None, ""):
        try:
            return f"temp_{int(round(float(temperature)))}"
        except (TypeError, ValueError):
            pass
    c = re.sub(r"[^a-z0-9]+", "_", (command or "").strip().lower()).strip("_")
    return {"turn_on": "on", "power_on": "on", "turn_off": "off", "power_off": "off"}.get(c, c)


def send(command: str) -> str:
    code = codes().get(command)
    if not code:
        have = ", ".join(sorted(codes())) or "none yet"
        return outcome.failed("aircon", f"no IR code saved for '{command}' (saved: {have}). Save one with "
                              "'save this code as …' — see plugins/aircon.py for where codes come from")
    try:
        from plugins.phone_control import phone
        r = phone("ir_send", {"code": code, "repeat": 1}, 10)
    except Exception as e:
        return outcome.failed("aircon", str(e)[:160])
    if not r.get("ok"):
        return outcome.failed("aircon", r.get("text") or "the phone didn't answer")
    try:                                    # remember it: comfort holds and the energy report read this
        from core.home import ac_state
        ac_state.record(command)
    except Exception as e:
        print(f"[aircon] state: {e}")
    return outcome.unverified("aircon", "the phone sent the IR code; an AC doesn't report back, so check it beeped",
                              command=command)


# ── schedules ────────────────────────────────────────────────────────────────

def _path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "aircon_schedule.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "aircon_schedule.json"


def _load() -> list[dict]:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(p)


def _tick(now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now()
    with _lock:
        items = _load()
        due = [i for i in items if dt.datetime.fromisoformat(i["at"]) <= now]
        if not due:
            return
        _save([i for i in items if i not in due])
    for i in due:
        late = now - dt.datetime.fromisoformat(i["at"]) > LATE_LIMIT
        if late:
            r = outcome.failed("aircon", "skipped: the computer was asleep or off at that time")
        else:
            r = send(i["command"])
        bad = outcome.is_problem(r) and "status=unverified" not in r
        addons.notify("AC " + i["command"].replace("_", " ") + (" — not sent" if bad else ""),
                      f"Scheduled for {i['at'][11:16]}",
                      f"[SYSTEM] A scheduled AC command '{i['command']}' was due at {i['at'][11:16]}. Result: {r}. "
                      "Tell the user in one short sentence.", kind="warning" if bad else "info")


def _loop() -> None:
    time.sleep(25)
    while True:
        try:
            _tick()
        except Exception as e:
            print(f"[aircon] {e}")
        time.sleep(20)


PLUGIN = {
    "name": "aircon",
    "description": (
        "Control the air conditioner through the phone's IR blaster: turn it on or off, set a temperature, "
        "schedule it ('AC on at 6pm', 'turn the AC off in 2 hours'), list or cancel AC schedules, check the IR "
        "blaster, and save IR codes the user pastes. Use for anything about the AC / aircon / air conditioning."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "send | schedule | schedules | cancel | check | set_code | codes"},
            "command": {"type": "STRING", "description": "Saved code name: on, off, cool, fan, temp_24…"},
            "temperature": {"type": "NUMBER", "description": "Target temperature (uses the code saved as temp_<n>)"},
            "at": {"type": "STRING", "description": "For schedule: 'HH:MM', '6pm' or 'YYYY-MM-DDTHH:MM'"},
            "in_minutes": {"type": "NUMBER", "description": "For schedule: minutes from now"},
            "code": {"type": "STRING", "description": "For set_code: Pronto hex or raw 'freq,on,off,…'"},
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "send").lower().strip()
    try:
        if action == "send":
            name = _name(p.get("command", ""), p.get("temperature"))
            if not name:
                return outcome.ask("aircon", "On, off, or which temperature?")
            return send(name)

        if action == "check":
            from plugins.phone_control import phone
            r = phone("ir_info", {}, 8)
            n = len(codes())
            return (outcome.done("IR blaster check", phone=r.get("text"), saved_codes=n) if r.get("ok")
                    else outcome.failed("IR blaster check", r.get("text") or "the phone didn't answer"))

        if action == "set_code":
            name = _name(p.get("command", ""), p.get("temperature"))
            code = re.sub(r"\s+", " ", str(p.get("code") or "").strip())
            if not name:
                return outcome.ask("aircon", "What should this code be called (on, off, temp_24…)?")
            if not valid_code(code):
                return outcome.failed("aircon", "that isn't Pronto hex (starting 0000) or a raw 'frequency,on,off,…' list")
            c = codes()
            c[name] = code
            save_plugin_config(NAMESPACE, {"codes": c})
            return outcome.done("saved AC code", name=name, total=len(c))

        if action == "codes":
            return outcome.done("AC codes", saved=", ".join(sorted(codes())) or "none yet")

        if action == "schedule":
            from plugins.send_later import when
            name = _name(p.get("command", ""), p.get("temperature"))
            t = when(p.get("at", ""), p.get("in_minutes"))
            if not name or t is None:
                return outcome.ask("aircon", "What should the AC do, and when?")
            if name not in codes():
                return outcome.failed("aircon", f"no IR code saved for '{name}' yet, so a schedule would do nothing")
            with _lock:
                items = _load()
                items.append({"id": uuid.uuid4().hex[:8], "command": name, "at": t.isoformat(timespec="minutes")})
                _save(items)
            return outcome.done("scheduled AC", command=name, at=t.strftime("%a %H:%M"),
                               note="the phone must be linked and in the room at that time")

        if action == "schedules":
            items = sorted(_load(), key=lambda i: i["at"])
            return outcome.done("AC schedules", items="; ".join(f"{i['command']} at {i['at'][:16].replace('T', ' ')}"
                                                                  for i in items) or "none")

        if action == "cancel":
            name = _name(p.get("command", ""), p.get("temperature"))
            with _lock:
                items = _load()
                keep = [i for i in items if name and i["command"] != name] if name else []
                _save(keep)
            return outcome.done("cancelled AC schedules", removed=len(items) - len(keep))

        return outcome.failed("aircon", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"aircon {action}", str(e)[:160])


threading.Thread(target=_loop, name="aircon", daemon=True).start()
