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
    The phone can only send, not learn. Paste or load a whole remote on the hub page ("open the home
    dashboard" → ADD CODES): a SmartIR .json, a Flipper .ir file, a GitHub link to one, or a list of codes. Each
    one has a TRY button, so you keep only what the AC answers to. "Save these AC codes: …" does the same by
    chat, and a single code still works as before. core/home/ircodes.py reads them.

FROM ANY COMPUTER
    With a hub set up, the laptop hands all of this to it (core/home/link.py): one AC state, one set of
    schedules, and the phone linked to the hub sends the code.

Schedules stay on this computer (memory/aircon_schedule.json). One missed by more than 15 minutes
(the PC was asleep or off) is skipped and reported, so the AC never turns on hours late. "Off" is the
exception: up to 12 hours late it is still sent, unless the AC was switched since or it is off already.
When the phone isn't linked at that moment (it needs a minute after a restart), it is tried again every
minute inside the same limits.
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
from core.home import ircodes, link, phone_clock
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "aircon"
LATE_LIMIT = dt.timedelta(minutes=15)
LATE_OFF = dt.timedelta(hours=12)
RETRY = dt.timedelta(minutes=1)
_lock = threading.Lock()


def codes() -> dict:
    c = get_plugin_setting(NAMESPACE, "codes", {}) or {}
    return dict(c) if isinstance(c, dict) else {}


def _name(command: str = "", temperature=None) -> str:
    if temperature not in (None, ""):
        try:
            return f"temp_{int(round(float(temperature)))}"
        except (TypeError, ValueError):
            pass
    c = re.sub(r"[^a-z0-9]+", "_", (command or "").strip().lower()).strip("_")
    return {"turn_on": "on", "power_on": "on", "turn_off": "off", "power_off": "off"}.get(c, c)


def resolve(command: str, have: dict) -> tuple[str | None, bool]:
    """(saved code to send, is it a toggle). Some AC remotes have one power button instead of on and off."""
    if command in have:
        return command, command == "power"
    if command in ("on", "off") and "power" in have:
        return "power", True
    return None, False


def send_raw(code: str, command: str = "") -> dict:
    """Have the phone send one code; `command` tells it what the AC is doing now, for its own AC button."""
    from plugins.phone_control import phone
    args = {"code": code, "repeat": 1}
    if command:
        args["ac"] = command
    return phone("ir_send", args, 10)


def save_codes(new: dict) -> int:
    """Add codes (name → code). Returns how many are saved now."""
    c = codes()
    c.update(new)
    save_plugin_config(NAMESPACE, {"codes": c})
    return len(c)


def send(command: str) -> str:
    r = link.forward(NAMESPACE, {"action": "send", "command": command})
    if r is not None and link.NO_PHONE not in r:          # the hub has no phone: maybe this computer does
        return r
    have = codes()
    name, toggle = resolve(command, have)
    code = have.get(name or "")
    if not code:
        have = ", ".join(sorted(codes())) or "none yet"
        return outcome.failed("aircon", f"no IR code saved for '{command}' (saved: {have}). Save one with "
                              "'save this code as …', or a whole remote on the hub page ('open the home "
                              "dashboard', ADD CODES)")
    try:
        r = send_raw(code, command)
    except Exception as e:
        return outcome.failed("aircon", str(e)[:160])
    if not r.get("ok"):
        return outcome.failed("aircon", r.get("text") or "the phone didn't answer")
    if (r.get("data") or {}).get("already"):              # a timed one, done by the phone on time (phone_clock.py)
        phone_clock.mark(phone_clock.current())
        return outcome.done("aircon", command=command, note="the phone had done it on time by itself")
    try:                                    # remember it: comfort holds and the energy report read this
        from core.home import ac_state
        ac_state.record(command)
    except Exception as e:
        print(f"[aircon] state: {e}")
    link.ac_sent(command)
    return outcome.unverified("aircon", "the phone sent the IR code; an AC doesn't report back, so check it beeped",
                              command=command, note="this remote has one power button, so it may have done the "
                              "opposite" if toggle else None)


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


def later(command: str, at: dt.datetime, due: str = "") -> None:
    """An AC plan that couldn't be sent when it was due: keep at it like a timer (plugins/ac_comfort.py)."""
    with _lock:
        items = _load()
        items.append({"id": uuid.uuid4().hex[:8], "command": command, "at": at.isoformat(timespec="minutes"),
                      "due": due, "retry": at.isoformat(timespec="seconds")})
        _save(items)


def _verdict(command: str, at: dt.datetime, now: dt.datetime, state: dict, newer: bool = False) -> str:
    """'send', 'miss' (too late: skip it and say so) or 'drop' (it no longer matters)."""
    late = now - at
    if late <= RETRY:
        return "send"
    if newer or (state.get("updated") and dt.datetime.fromisoformat(state["updated"]) > at):
        return "drop"                            # something later was due, or someone has switched it since
    if command == "off":
        if state.get("power") == "off":
            return "drop"
        # Not with a single power button: after a power cut it might turn the AC on.
        limit = LATE_LIMIT if resolve("off", codes())[1] else LATE_OFF
    else:
        limit = LATE_LIMIT
    return "send" if late <= limit else "miss"


def _due(i: dict) -> str:
    return i.get("due") or phone_clock.due_key("ac", i["id"], dt.datetime.fromisoformat(i["at"]))


def _when(at: dt.datetime, now: dt.datetime) -> str:
    return at.strftime("%H:%M" if at.date() == now.date() else "%a %H:%M")


def _missed(i: dict) -> None:
    from core import hub_care
    why = "the phone couldn't be reached" if i.get("tries") else "Jarvis was off or asleep"
    name = i["command"].replace("temp_", "to ").replace("_", " ")
    hub_care.missed("ac", f"AC {name} at {_when(dt.datetime.fromisoformat(i['at']), dt.datetime.now())} was skipped: {why}.",
                    {"text": "Do it now", "do": {"do": "ac", "command": i["command"]}}, due=_due(i))


def _tick(now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now()
    at = lambda i: dt.datetime.fromisoformat(i["at"])                                       # noqa: E731
    with _lock:
        items = _load()
        past = [i for i in items if at(i) <= now]
        due = [i for i in past if not i.get("retry") or dt.datetime.fromisoformat(i["retry"]) <= now]
        if not due:
            return
        _save([i for i in items if i not in due])
    from core.home import ac_state
    before = ac_state.state()
    for i in sorted(due, key=at):
        if phone_clock.ran(_due(i)):
            continue
        late, tries = now - at(i), int(i.get("tries") or 0)
        verdict = _verdict(i["command"], at(i), now, before, newer=any(at(o) > at(i) for o in past))
        if verdict == "drop":
            continue
        if verdict == "miss":
            _missed(i)
            continue
        with phone_clock.during(_due(i)):
            r = send(i["command"])
        if phone_clock.ran(_due(i)):
            continue
        bad = outcome.is_problem(r) and "status=unverified" not in r
        toggle = resolve(i["command"], codes())[1]
        # A power button pressed twice undoes itself, so it is only repeated when nothing can have been sent.
        if bad and resolve(i["command"], codes())[0] and (not toggle or link.NO_PHONE in r):
            with _lock:
                _save(_load() + [{**i, "tries": tries + 1, "retry": (now + RETRY).isoformat(timespec="seconds")}])
            if tries != 2:                       # say it once, when it is more than a phone that is reconnecting
                continue
            r += " It is tried again every minute."
        if not bad and late > LATE_LIMIT:
            from core import hub_care
            hub_care.say(f"The AC was still on, so it was turned off now; it was due at {_when(at(i), now)}.")
            continue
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
        "blaster, and save IR codes the user pastes (one code, a whole remote file, or a GitHub link to one). Use for anything about the AC / aircon / air conditioning."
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
            "code": {"type": "STRING", "description": "For set_code: Pronto hex, raw 'freq,on,off,…', a whole "
                                                      "SmartIR or Flipper file, or a GitHub link to one"},
        },
        "required": ["action"],
    },
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "send").lower().strip()
    try:
        if action in ("schedule", "schedules", "cancel", "codes"):
            r = link.forward(NAMESPACE, p, player)
            if r is not None:
                return r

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
            try:
                got = ircodes.read(str(p.get("code") or ""), ac=True, name=name)
            except ircodes.NotUnderstood as e:
                return outcome.failed("aircon", f"{e}. A code is Pronto hex (starting 0000) or a raw "
                                      "'frequency,on,off,…' list")
            if got.source == "one code" and not name:
                return outcome.ask("aircon", "What should this code be called (on, off, temp_24…)?")
            total = save_codes(got.codes)
            link.forward(NAMESPACE, p)                 # the hub needs them now, not at the next sync
            if got.source == "one code":
                return outcome.done("saved AC code", name=name, total=total)
            return outcome.done("saved AC codes", names=", ".join(sorted(got.codes)), total=total,
                                left_out="; ".join(got.skipped[:5]) or None,
                                note="not tried on the AC yet: say 'AC off' in the room and see if it answers")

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
