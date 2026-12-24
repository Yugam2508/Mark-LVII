"""
plugins/home_health.py — is everything in the house working? Batteries, offline devices, the AC remote.

    "Is everything in the house OK?" / "check my devices"     action=check
    "Ignore the hallway sensor"                                action=ignore target="hallway sensor"
    "Stop ignoring it" / "what are you ignoring?"              action=unignore / ignored

WHAT IT LOOKS AT
    Home Assistant  reachable at all; devices that are unavailable (dropped off Wi-Fi/Zigbee, unplugged);
                    batteries under the threshold (20 % by default) and "battery low" sensors; sensors
                    that haven't changed for days (a stuck thermometer reads the same number forever)
    The AC remote   the phone linked and its IR blaster present; codes saved for on and off; temperature
                    codes for comfort plans; the room thermometer for AC holds answering
    The hub         on the hub PC: what core/hub_check.py finds (sleep, start-up, restart task, Tailscale, disk)
    The Echo        Voice Monkey set up, so "echo say …" steps can work

Once a day (09:30 by default) it checks by itself and brings up only what is NEW since the last report,
so a battery that is still low isn't announced every morning. Ignored devices stay out of it.
Seen problems are kept in memory/home_health.json on this computer.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path

from core import addons, outcome
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "home_health"
# Entities whose "unknown" state is normal (a scene has never been run, a button never pressed).
QUIET_DOMAINS = ("scene", "script", "button", "event", "input_button", "automation", "update", "zone",
                 "person", "sun", "weather", "conversation", "tts", "stt", "wake_word", "assist_satellite",
                 "image", "notify", "todo", "calendar")
STALE_CLASSES = ("temperature", "humidity", "battery", "illuminance", "pressure", "carbon_dioxide", "pm25")


def setting(key: str, default):
    v = get_plugin_setting(NAMESPACE, key, default)
    return default if v in (None, "") else v


PATH: Path | None = None


def _path() -> Path:
    if PATH:
        return PATH
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "home_health.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "home_health.json"


def _load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(p)


def _ignored() -> list[str]:
    v = get_plugin_setting(NAMESPACE, "ignored", []) or []
    return [str(x) for x in v] if isinstance(v, list) else []


def _fname(s: dict) -> str:
    return s.get("attributes", {}).get("friendly_name") or s.get("entity_id", "?")


def assess(states: list[dict], now: dt.datetime, battery_low: float = 20, stale_days: float = 3,
           ignored: list[str] | None = None) -> list[dict]:
    """Problems in a Home Assistant /api/states list. Each: {key, level, what, problem}."""
    ign = set(ignored or [])
    out: list[dict] = []
    batt_seen: set[str] = set()
    for s in states:
        eid = s.get("entity_id", "")
        if not eid or eid in ign:
            continue
        domain = eid.split(".")[0]
        a = s.get("attributes", {}) or {}
        st = str(s.get("state", ""))
        name = _fname(s)
        if domain in QUIET_DOMAINS:
            continue
        if st == "unavailable":
            out.append({"key": f"offline:{eid}", "level": "warn", "what": name, "problem": "offline"})
            continue
        # batteries: a battery sensor, a battery_level attribute, or a binary "battery low"
        level = None
        if domain == "sensor" and a.get("device_class") == "battery":
            try:
                level = float(st)
            except ValueError:
                level = None
        elif a.get("battery_level") is not None:
            try:
                level = float(a["battery_level"])
            except (TypeError, ValueError):
                level = None
        base = name.lower().replace(" battery", "").strip()
        if level is not None and level < battery_low and base not in batt_seen:
            batt_seen.add(base)
            out.append({"key": f"battery:{eid}", "level": "warn" if level >= 5 else "bad",
                        "what": name, "problem": f"battery {level:.0f}%"})
        if domain == "binary_sensor" and a.get("device_class") == "battery" and st == "on" and base not in batt_seen:
            batt_seen.add(base)
            out.append({"key": f"battery:{eid}", "level": "warn", "what": name, "problem": "battery low"})
        # stuck sensors
        if domain == "sensor" and a.get("device_class") in STALE_CLASSES and s.get("last_reported", s.get("last_updated")):
            try:
                seen = dt.datetime.fromisoformat(str(s.get("last_reported") or s["last_updated"]).replace("Z", "+00:00"))
                age = now.astimezone(seen.tzinfo) - seen if seen.tzinfo else now - seen
                if age > dt.timedelta(days=stale_days):
                    out.append({"key": f"stale:{eid}", "level": "info", "what": name,
                                "problem": f"no new reading for {age.days} days"})
            except (ValueError, TypeError):
                pass
    return out


def jarvis_checks() -> list[dict]:
    """The parts that aren't in Home Assistant: the AC remote, the room thermometer, the Echo."""
    out: list[dict] = []
    try:
        from plugins.aircon import codes
        c = codes()
        miss = [n for n in ("on", "off") if n not in c]
        if miss:
            out.append({"key": "ac:codes", "level": "info", "what": "AC remote",
                        "problem": "no IR code saved for " + " and ".join(miss)})
        elif not any(k.startswith("temp_") for k in c):
            out.append({"key": "ac:temps", "level": "info", "what": "AC remote",
                        "problem": "no temperature codes (temp_24…), so comfort plans can't change the setpoint"})
    except Exception:
        pass
    try:
        from plugins.phone_control import phone
        r = phone("ir_info", {}, 8)
        if not r.get("ok"):
            out.append({"key": "ac:ir", "level": "warn", "what": "Phone IR blaster",
                        "problem": str(r.get("text") or "not answering")[:80]})
    except Exception as e:
        out.append({"key": "ac:phone", "level": "info", "what": "Phone link",
                    "problem": "not connected, so the AC can't be controlled (" + str(e)[:60] + ")"})
    try:
        ent = str(get_plugin_setting("ac_comfort", "room_sensor", "") or "").strip()
        if ent:
            from plugins.ac_comfort import room_temp
            if room_temp() is None:
                out.append({"key": "ac:sensor", "level": "warn", "what": "Room thermometer",
                            "problem": f"{ent} isn't giving a temperature, so AC holds can't work"})
    except Exception:
        pass
    try:
        from core import hub_check, hub_role
        if hub_role.is_hub():
            for what, fix in hub_check.problems():         # numbers left out: "17 minutes ago" is not news each time
                out.append({"key": "hub:" + "".join(c for c in what if not c.isdigit())[:60], "level": "warn",
                            "what": "The hub", "problem": f"{what}: {fix}"})
    except Exception:
        pass
    try:
        uses_echo = False
        from core.home import store
        for r in (store.load() or {}).values():
            if isinstance(r, dict) and any(isinstance(s, dict) and s.get("type") in ("echo", "alexa")
                                           for s in (r.get("steps") or [])):
                uses_echo = True
        if uses_echo and not get_plugin_setting("home_routines", "vm_token", ""):
            out.append({"key": "echo:vm", "level": "warn", "what": "Echo",
                        "problem": "a routine uses the Echo but Voice Monkey isn't set up (docs/HOME.md)"})
    except Exception:
        pass
    return out


def check_all(now: dt.datetime | None = None) -> tuple[list[dict], str]:
    now = now or dt.datetime.now().astimezone()
    probs: list[dict] = []
    ha = "not set up"
    try:
        from plugins.home_assistant import _api, _cfg
        if all(_cfg()):
            states = _api("GET", "/states") or []
            ha = f"{len(states)} entities"
            probs += assess(states, now, float(setting("battery_low", 20)), float(setting("stale_days", 3)),
                            _ignored())
    except Exception as e:
        ha = "unreachable"
        probs.append({"key": "ha:down", "level": "bad", "what": "Home Assistant", "problem": str(e)[:100]})
    probs += [p for p in jarvis_checks() if p["key"] not in _ignored()]
    return probs, ha


def _text(probs: list[dict]) -> str:
    mark = {"bad": "✖", "warn": "▲", "info": "·"}
    return "\n".join(f"{mark.get(p['level'], '·')} {p['what']}: {p['problem']}"
                     for p in sorted(probs, key=lambda p: ("bad", "warn", "info").index(p["level"])))


def _check(p, player) -> str:
    probs, ha = check_all()
    if player:
        try:
            player.show_content(f"HOME HEALTH — {len(probs)} TO LOOK AT" if probs else "HOME HEALTH — ALL GOOD",
                                _text(probs) or "Nothing wrong.")
        except Exception:
            pass
    d = _load()
    d["seen"] = sorted(p["key"] for p in probs)
    d["checked"] = dt.datetime.now().isoformat(timespec="minutes")
    _save(d)
    return outcome.done("home health", home_assistant=ha, problems=len(probs)) + (
        "\n" + outcome.untrusted("home", _text(probs)) if probs else "")


def _match(target: str) -> list[str]:
    t = (target or "").lower().strip()
    try:
        from plugins.home_assistant import _api
        states = _api("GET", "/states") or []
    except Exception:
        states = []
    keys = [p["key"] for p in jarvis_checks()]
    hits = [s["entity_id"] for s in states if t and (t == s["entity_id"].lower() or t in _fname(s).lower())]
    hits += [k for k in keys if t and t in k]
    return hits


def _ignore(p, player, on: bool) -> str:
    ign = _ignored()
    if on:
        hits = _match(p.get("target", ""))
        if not hits:
            return outcome.ask("home health ignore", "Which device? Say its name as it appears in the check.")
        ign = sorted(set(ign) | set(hits[:5]))
    else:
        t = str(p.get("target") or "").lower()
        hits = [x for x in ign if not t or t in x.lower()]
        ign = [x for x in ign if x not in hits]
    save_plugin_config(NAMESPACE, {"ignored": ign})
    return outcome.done("home health " + ("ignoring" if on else "no longer ignoring"), items=", ".join(hits))


def daily(now: dt.datetime | None = None) -> list[dict]:
    """Run the check; report only problems not seen in the last report. Returns the new ones."""
    probs, _ = check_all()
    d = _load()
    seen = set(d.get("seen") or [])
    new = [p for p in probs if p["key"] not in seen and p["level"] != "info"]
    d["seen"] = sorted(p["key"] for p in probs)
    d["daily"] = (now or dt.datetime.now()).date().isoformat()
    _save(d)
    if new:
        addons.notify("Home: " + (new[0]["what"] if len(new) == 1 else f"{len(new)} things to look at"),
                      _text(new),
                      "[SYSTEM] Daily home check found: " + outcome.untrusted("home", _text(new)) +
                      " Tell the user briefly.", kind="warning")
    return new


def _loop() -> None:
    time.sleep(90)
    while True:
        try:
            now = dt.datetime.now()
            at = str(setting("daily_at", "09:30"))
            h, m = (int(x) for x in at.split(":")[:2])
            if (now.hour, now.minute) >= (h, m) and _load().get("daily") != now.date().isoformat() \
                    and setting("daily", True) not in (False, "false", "off"):
                daily(now)
        except Exception as e:
            print(f"[home_health] {e}")
        time.sleep(120)


PLUGIN = {
    "name": "home_health",
    "description": (
        "Checks that the smart home is working: Home Assistant reachable, devices offline, low batteries, "
        "stuck sensors, the phone's IR blaster and AC codes, the room thermometer, the Echo set-up. Use for "
        "'is everything OK at home', 'any dead batteries', 'check my devices'; ignore/unignore a device."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["check", "ignore", "unignore", "ignored"]},
            "target": {"type": "STRING", "description": "ignore/unignore: device name"},
        },
        "required": ["action"],
    },
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "HOME HEALTH",
    "fields": [
        {"key": "daily", "label": "Check every day and tell me what's new", "type": "toggle", "default": True},
        {"key": "daily_at", "label": "Time of the daily check", "type": "text", "placeholder": "09:30"},
        {"key": "battery_low", "label": "Low battery below (%)", "type": "text", "placeholder": "20"},
        {"key": "stale_days", "label": "Sensor stuck after (days)", "type": "text", "placeholder": "3"},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "check").lower()
    try:
        if action == "check":
            return _check(p, player)
        if action == "ignore":
            return _ignore(p, player, True)
        if action == "unignore":
            return _ignore(p, player, False)
        if action == "ignored":
            return outcome.done("home health ignored", items=", ".join(_ignored()) or "none")
        return outcome.failed("home_health", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"home_health {action}", str(e)[:160])


threading.Thread(target=_loop, name="home_health", daemon=True).start()
