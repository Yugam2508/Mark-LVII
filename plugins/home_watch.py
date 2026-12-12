"""
plugins/home_watch.py — keep an eye on the house while you're out, and on the damp while you're in.

    "Watch the house" / "stop watching"                 action=arm / disarm
    "Watch the house whenever I'm out"                  action=auto
    "Is the house being watched?"                       action=status
    "Vacation lights on" / "off"                        action=vacation on=true|false
    "Is it too humid in here?"                          action=humidity

AWAY WATCH
    While armed (by hand, or automatically when home routines say you're away), a door, window, motion or
    occupancy sensor in Home Assistant that goes off sends an urgent phone notification at once, with
    the sensor's name and time. Nothing is recorded or filmed; it only tells you.

VACATION LIGHTS
    While you're away, between 18:45 and 23:30, the lights you pick (⚙ → PLUGIN SETTINGS → HOME WATCH)
    are switched on and off at random 20-60 minute intervals, so the flat doesn't look empty. All off at
    23:30.

DAMP GUARD (Singapore)
    With a humidity sensor picked, Jarvis mentions it once a day when the room has been above 70 % for three
    hours (mould, musty clothes), and suggests the AC's dry mode. With "run dry mode by itself" ticked and
    you home, it sends the AC's "dry" code instead.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import threading
import time
from pathlib import Path

from core import addons, outcome
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "home_watch"
WATCH_CLASSES = ("door", "window", "opening", "motion", "occupancy", "garage_door", "presence", "moving")
VACATION = ("18:45", "23:30")
DAMP_LIMIT, DAMP_HOURS = 70.0, 3.0
_lock = threading.Lock()


def setting(key: str, default=None):
    v = get_plugin_setting(NAMESPACE, key, default)
    return default if v in (None, "") else v


PATH: Path | None = None


def _path() -> Path:
    if PATH:
        return PATH
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "home_watch.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "home_watch.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(p)


def away() -> bool:
    try:
        from core.home import service
        return service._presence.state == "away"
    except Exception:
        return False


def armed(mode: str, is_away: bool) -> bool:
    return mode == "on" or (mode == "auto" and is_away)


def _ts(s) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def tripped(states: list[dict], since: dt.datetime) -> list[dict]:
    """Watch sensors that turned on after `since` (aware datetime)."""
    out = []
    for s in states:
        eid = s.get("entity_id", "")
        a = s.get("attributes", {}) or {}
        if not eid.startswith("binary_sensor.") or a.get("device_class") not in WATCH_CLASSES:
            continue
        t = _ts(s.get("last_changed"))
        if s.get("state") == "on" and t and t > since:
            out.append({"entity_id": eid, "name": a.get("friendly_name") or eid, "at": t})
    return out


def in_window(now: dt.datetime, window=VACATION) -> bool:
    return window[0] <= now.strftime("%H:%M") < window[1]


def damp(points: list[tuple[dt.datetime, float]], now: dt.datetime, limit=DAMP_LIMIT, hours=DAMP_HOURS) -> bool:
    """True when every reading in the last `hours` is above `limit` and the readings span that long."""
    recent = [(t, v) for t, v in points if t >= now - dt.timedelta(hours=hours)]
    older = [(t, v) for t, v in points if t < now - dt.timedelta(hours=hours)]
    if not recent or not older:
        return False
    return older[-1][1] > limit and all(v > limit for _, v in recent)


def _push(title: str, text: str) -> None:
    try:
        from plugins import phone_alerts
        phone_alerts.push("warning", title, text, urgent=True)
    except Exception as e:
        print(f"[home_watch] push: {e}")
    addons.notify(title, text, "[SYSTEM] " + outcome.untrusted("home", f"{title}: {text}") +
                  " Tell the user in one sentence.", urgent=True, kind="warning", phone=False)


def _ha_states() -> list[dict]:
    from plugins.home_assistant import _api, _cfg
    if not all(_cfg()):
        return []
    return _api("GET", "/states") or []


def tick(now: dt.datetime | None = None, states: list[dict] | None = None) -> list[str]:
    now = now or dt.datetime.now().astimezone()
    did: list[str] = []
    mode = str(setting("mode", "off"))
    is_away = away()
    d = load()
    need = armed(mode, is_away) or (is_away and setting("vacation", False)) or setting("humidity_sensor", "")
    if not need:
        if d.get("watch_since"):
            d["watch_since"] = None
            save(d)
        return did
    states = _ha_states() if states is None else states

    # away watch
    if armed(mode, is_away):
        since = _ts(d.get("watch_since")) or now
        if not d.get("watch_since"):
            d["watch_since"] = now.isoformat()
        for t in tripped(states, since):
            did.append("alert " + t["entity_id"])
            _push("Home: " + t["name"], f"{t['name']} at {t['at'].astimezone():%H:%M} while you're out")
        d["watch_since"] = now.isoformat()
    elif d.get("watch_since"):
        d["watch_since"] = None

    # vacation lights
    lights = [x.strip() for x in str(setting("vacation_lights", "")).split(",") if x.strip()]
    if is_away and setting("vacation", False) and lights:
        from plugins.home_assistant import _call
        nxt = _ts(d.get("vac_next"))
        if in_window(now):
            if not nxt or now >= nxt:
                on = [l for l in lights if random.random() < 0.5] or [random.choice(lights)]
                for l in lights:
                    try:
                        _call("homeassistant", "turn_on" if l in on else "turn_off", {"entity_id": l})
                    except Exception:
                        pass
                d["vac_next"] = (now + dt.timedelta(minutes=random.randint(20, 60))).isoformat()
                d["vac_on"] = True
                did.append("vacation lights " + ",".join(on))
        elif d.get("vac_on"):
            for l in lights:
                try:
                    _call("homeassistant", "turn_off", {"entity_id": l})
                except Exception:
                    pass
            d["vac_on"] = False
            did.append("vacation lights off")

    # damp guard
    hs = str(setting("humidity_sensor", "") or "")
    if hs:
        st = next((s for s in states if s.get("entity_id") == hs), None)
        try:
            v = float(st.get("state")) if st else None
        except (TypeError, ValueError):
            v = None
        if v is not None:
            pts = [(_ts(t), x) for t, x in d.get("hum", [])]
            pts = [(t, x) for t, x in pts if t and t > now - dt.timedelta(hours=6)] + [(now, v)]
            d["hum"] = [(t.isoformat(), x) for t, x in pts][-200:]
            if damp(pts, now) and d.get("damp_day") != now.date().isoformat():
                d["damp_day"] = now.date().isoformat()
                if setting("auto_dry", False) and not is_away:
                    from plugins import aircon
                    r = aircon.send("dry")
                    did.append("dry mode")
                    addons.notify("Damp: AC dry mode", f"Humidity {v:.0f}% for 3 hours",
                                  "[SYSTEM] The room has been above 70% humidity for 3 hours, so the AC was put in "
                                  f"dry mode. Result: {r}. Tell the user in one sentence.")
                else:
                    did.append("damp warning")
                    addons.notify("Damp in the room", f"Humidity {v:.0f}% for 3 hours",
                                  f"[SYSTEM] The room has been above 70% humidity for 3 hours (now {v:.0f}%). "
                                  "Mention it in one sentence and offer the AC's dry mode.")
    save(d)
    return did


def _loop() -> None:
    time.sleep(40)
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[home_watch] {e}")
        time.sleep(15)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower()
    try:
        if action in ("arm", "disarm", "auto"):
            mode = {"arm": "on", "disarm": "off", "auto": "auto"}[action]
            save_plugin_config(NAMESPACE, {"mode": mode})
            n = len([s for s in _ha_states() if s.get("entity_id", "").startswith("binary_sensor.")
                     and (s.get("attributes") or {}).get("device_class") in WATCH_CLASSES])
            return outcome.done("home watch " + action, mode=mode, sensors=n,
                                note="phone alerts need the phone app linked" if n else
                                "no door/window/motion sensors in Home Assistant yet")
        if action == "status":
            mode = str(setting("mode", "off"))
            return outcome.done("home watch", mode=mode, watching=armed(mode, away()), away=away(),
                                vacation_lights=bool(setting("vacation", False)),
                                humidity_sensor=setting("humidity_sensor", "") or "none")
        if action == "vacation":
            on = p.get("on") not in (False, "false", "off", 0)
            save_plugin_config(NAMESPACE, {"vacation": on})
            lights = str(setting("vacation_lights", "") or "")
            return outcome.done("vacation lights", on=on, lights=lights or "none picked: choose them in ⚙ → "
                                "PLUGIN SETTINGS → HOME WATCH", window=f"{VACATION[0]}–{VACATION[1]} while away")
        if action == "humidity":
            hs = str(setting("humidity_sensor", "") or "")
            if not hs:
                return outcome.failed("humidity", "no humidity sensor picked in ⚙ → PLUGIN SETTINGS → HOME WATCH")
            from plugins.home_assistant import _api
            v = (_api("GET", f"/states/{hs}") or {}).get("state")
            return outcome.done("humidity", now=v, mould_risk="yes" if float(v) > DAMP_LIMIT else "no",
                                comfortable="40-60%")
        return outcome.failed("home_watch", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"home_watch {action}", str(e)[:160])


PLUGIN = {
    "name": "home_watch",
    "description": (
        "Watches the home: away watch (urgent phone alert when a door, window or motion sensor trips while "
        "armed or while the user is out), vacation lights (random lights in the evening while away), and the "
        "room's humidity (damp/mould warning, AC dry mode). Use for 'watch the house', 'vacation lights', "
        "'is it humid'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["arm", "disarm", "auto", "status", "vacation", "humidity"]},
            "on": {"type": "BOOLEAN", "description": "vacation: on or off"},
        },
        "required": ["action"],
    },
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "HOME WATCH",
    "fields": [
        {"key": "mode", "label": "Away watch", "type": "choice", "options": ["off", "auto", "on"], "default": "off"},
        {"key": "vacation", "label": "Vacation lights while I'm away", "type": "toggle", "default": False},
        {"key": "vacation_lights", "label": "Lights for vacation mode (entity ids, comma separated)",
         "type": "text", "placeholder": "light.living_room, light.bedroom"},
        {"key": "humidity_sensor", "label": "Humidity sensor (entity id)", "type": "text",
         "placeholder": "sensor.bedroom_humidity"},
        {"key": "auto_dry", "label": "Run the AC's dry mode by itself when it's damp and I'm home", "type": "toggle",
         "default": False},
    ],
}

threading.Thread(target=_loop, name="home_watch", daemon=True).start()
