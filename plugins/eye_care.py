"""
plugins/eye_care.py — screens that go easy on your eyes: evening dimming and 20-20-20 breaks.

    "Dim my monitors in the evenings"                action=on   what=dimming
    "Remind me to rest my eyes"                      action=on   what=breaks
    "Dim from 8 pm to 11, down to 25%"               action=set  start=20:00 end=23:00 night_level=25
    "Turn eye care off" / "stop the eye breaks"      action=off  what=all|breaks|dimming
    "Eye care status"                                action=status

Dimming: from `start` to `end` the desk monitors' own brightness (DDC/CI,
through monitor_control) slides from the day level to the night level, a few
percent at a time so it is never noticed as a jump, and goes back to the day
level in the morning. If you change the brightness yourself, it leaves it alone
until the next evening.

Breaks: after 20 minutes of continuous use (keyboard or mouse active), a quiet
card says to look at something 20 feet (6 m) away for 20 seconds. Being away
from the PC for 5 minutes counts as a break. No sound, no speech.

Settings are per PC in config/eye_care.json.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from core import outcome

TICK_S = 60.0
BREAK_AFTER_MIN = 20
AWAY_RESETS_MIN = 5
DEFAULTS = {"dimming": False, "breaks": False, "start": "19:30", "end": "22:30", "day_level": 70,
            "night_level": 30}
_lock = threading.Lock()
_started = [False]
_state = {"active_since": None, "last_set": None, "manual_until": None}


def _file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "eye_care.json"


def load() -> dict:
    try:
        return {**DEFAULTS, **json.loads(_file().read_text(encoding="utf-8"))}
    except Exception:
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cfg, indent=1), encoding="utf-8")


def _hm(text: str) -> dt.time:
    return dt.datetime.strptime(text.strip(), "%H:%M").time()


def level_at(now: dt.datetime, cfg: dict) -> int:
    """The brightness the schedule wants at `now`: day level, a linear slide from start to end, night level
    until 06:00, then day again."""
    start, end = _hm(cfg["start"]), _hm(cfg["end"])
    day, night = int(cfg["day_level"]), int(cfg["night_level"])
    t = now.time()
    if t < dt.time(6, 0):
        return night
    s = now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    e = now.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if now < s:
        return day
    if now >= e:
        return night
    frac = (now - s).total_seconds() / max(1.0, (e - s).total_seconds())
    return round(day + (night - day) * frac)


def break_due(active_since: float | None, now: float) -> bool:
    return active_since is not None and now - active_since >= BREAK_AFTER_MIN * 60


def _brightness_now() -> int | None:
    from plugins import monitor_control as mc
    d = mc._DDC()
    try:
        for m in d.monitors:
            got = d.get(m, mc.VCP_BRIGHTNESS)
            if got:
                return round(got[0] * 100 / (got[1] or 100))
    finally:
        d.close()
    return None


def _set_brightness(level: int) -> None:
    """Straight to the monitors: not through monitor_control.run, which would fill the undo list."""
    from plugins import monitor_control as mc
    d = mc._DDC()
    try:
        for m in d.monitors:
            got = d.get(m, mc.VCP_BRIGHTNESS)
            if got:
                d.set(m, mc.VCP_BRIGHTNESS, mc.target_level(got[0], got[1], level, None))
    finally:
        d.close()


def _tick(now: dt.datetime, cfg: dict) -> None:
    if cfg.get("dimming"):
        want = level_at(now, cfg)
        if _state["manual_until"] and now < _state["manual_until"]:
            pass
        else:
            cur = _brightness_now()
            last = _state["last_set"]
            if cur is not None and last is not None and abs(cur - last) > 5:
                # The person changed it themselves: respect that until tomorrow evening.
                tomorrow = (now + dt.timedelta(days=1)).date()
                _state["manual_until"] = dt.datetime.combine(tomorrow, _hm(cfg["start"]))
            elif cur is not None and abs(cur - want) >= 3:
                step = max(-5, min(5, want - cur))           # gentle: at most 5 points a minute
                _set_brightness(cur + step)
                _state["last_set"] = cur + step
            elif cur is not None:
                _state["last_set"] = cur
    if cfg.get("breaks"):
        try:
            from core import presence
            idle = presence.idle_seconds()
        except Exception:
            idle = 0.0
        t = time.time()
        if idle >= AWAY_RESETS_MIN * 60:
            _state["active_since"] = None
        elif _state["active_since"] is None:
            _state["active_since"] = t
        elif break_due(_state["active_since"], t):
            try:
                from core import addons
                addons.notice("Eye break", "Look at something about 6 m away for 20 seconds.", "info")
            except Exception:
                pass
            _state["active_since"] = t


def _loop() -> None:
    while True:
        try:
            cfg = load()
            if not cfg.get("dimming") and not cfg.get("breaks"):
                with _lock:
                    _started[0] = False
                return
            _tick(dt.datetime.now(), cfg)
        except Exception as e:
            print(f"[eye_care] {e}")
        time.sleep(TICK_S)


def _ensure_loop() -> None:
    with _lock:
        if _started[0]:
            return
        _started[0] = True
    threading.Thread(target=_loop, name="eye_care", daemon=True).start()


PLUGIN = {
    "name": "eye_care",
    "description": (
        "Eye care on this PC: dimming (desk monitors slide from day_level to night_level between start and end, "
        "back to day in the morning) and breaks (a quiet 20-20-20 card after 20 minutes of continuous use). "
        "on / off with what = dimming | breaks | all; set changes start, end (HH:MM), day_level, night_level; status."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["on", "off", "set", "status"]},
            "what": {"type": "STRING", "enum": ["dimming", "breaks", "all"]},
            "start": {"type": "STRING", "description": "Evening dimming starts, HH:MM"},
            "end": {"type": "STRING", "description": "Fully dimmed by, HH:MM"},
            "day_level": {"type": "INTEGER"},
            "night_level": {"type": "INTEGER"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Evening monitor dimming and 20-20-20 eye breaks.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    what = str(parameters.get("what") or "all")
    try:
        with _lock:
            cfg = load()
        if action in ("on", "off"):
            for k in (("dimming", "breaks") if what == "all" else (what,)):
                cfg[k] = action == "on"
            if action == "on":
                _state["manual_until"] = None
        elif action == "set":
            for k in ("start", "end"):
                if parameters.get(k):
                    _hm(str(parameters[k]))                  # raises on a bad time
                    cfg[k] = str(parameters[k]).strip()
            for k in ("day_level", "night_level"):
                if parameters.get(k) not in (None, ""):
                    cfg[k] = max(0, min(100, int(parameters[k])))
            _state["manual_until"] = None
        if action != "status":
            with _lock:
                save(cfg)
        if cfg.get("dimming") or cfg.get("breaks"):
            _ensure_loop()
        return outcome.done(f"eye_care_{action}", dimming=cfg["dimming"], breaks=cfg["breaks"],
                            schedule=f"{cfg['start']}–{cfg['end']}, {cfg['day_level']}% → {cfg['night_level']}%",
                            now_wants=f"{level_at(dt.datetime.now(), cfg)}%" if cfg["dimming"] else None)
    except ValueError:
        return outcome.failed("eye_care_set", "times need to look like 20:30")
    except Exception as e:
        return outcome.failed(f"eye_care_{action}", str(e)[:160])


try:
    _c = load()
    if _c.get("dimming") or _c.get("breaks"):
        _ensure_loop()
except Exception:
    pass
