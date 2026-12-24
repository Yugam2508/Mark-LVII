"""
core/room_display.py — the big screen as a calm room display while nobody is using this PC.

    "Use the big screen as a room display when I'm away"     on, from now on (off until asked for)
    "Go to the room view"                                    now, once

After a few minutes without keyboard, mouse or talk it shows the time, the weather, what is next and the home, on an
almost black screen. A word to Jarvis brings the full big screen; keyboard or mouse gives the PC back as it was.

This file is the thinking: when it may open, what it says, when it dims. gui/bigscreen_room.py draws it, gui/bigscreen.py
goes in and out of it, gui/window.py asks `may_open` every few seconds.

It hangs in a room with nobody at the PC, so it says less than the panels do: people's names are cut out of
appointments, private ones have no title, and it never tells whether anyone is home.

Settings (plugin_config "big_screen", kept on this PC): room, room_minutes, room_dim ("22:30-07:00").
"""
from __future__ import annotations

import datetime as dt
import re
import sys
import time

MINUTES = 5
DIM = "22:30-07:00"
AGAIN_S = 60.0              # after a talk it settles again this soon
HOLD_FROM = 30.0            # idle this long, and Windows is kept from switching the monitor off before the display opens
NAMES_S = 600.0

_names: tuple[str, ...] | None = None        # people Jarvis knows; None = not known yet
_names_at = -1e9
_held = False


def settings() -> dict:
    from core.bigscreen import settings as big
    s = big()
    try:
        minutes = min(240, max(1, int(s.get("room_minutes") or MINUTES)))
    except (TypeError, ValueError):
        minutes = MINUTES
    return {"on": s.get("room") is True, "minutes": minutes, "dim": str(s.get("room_dim") or DIM)}


def save(on: bool, minutes=None) -> dict:
    from core.bigscreen import save_setting
    if minutes:
        save_setting("room_minutes", min(240, max(1, int(minutes))))
    save_setting("room", bool(on))
    return settings()


# ── when ─────────────────────────────────────────────────────────────────────

def idle() -> float | None:
    """Seconds without keyboard or mouse; None where that can't be known."""
    from core import presence
    return presence.idle_seconds() if sys.platform == "win32" else None


def _locked() -> bool:
    """The lock screen or a password question is up."""
    import ctypes
    u = ctypes.windll.user32
    u.OpenInputDesktop.restype = ctypes.c_void_p
    u.CloseDesktop.argtypes = [ctypes.c_void_p]
    d = u.OpenInputDesktop(0, False, 0x0100)
    if not d:
        return True
    u.CloseDesktop(d)
    return False


def _video() -> bool:
    """Something asked Windows to keep the monitor on, as every video player does."""
    import ctypes
    flags = ctypes.c_ulong(0)
    if ctypes.windll.powrprof.CallNtPowerInformation(16, None, 0, ctypes.byref(flags), 4) != 0:
        return False
    return bool(flags.value & 2)


def busy() -> str:
    """Why this is no moment for it, though nobody touches the PC: '' when it is one."""
    from core import keepawake, presence
    if not keepawake.on_mains():
        return "on battery"
    if presence.full_screen():
        return "something is full screen"
    if presence.mic_in_use_by():
        return "on a call"
    try:
        from core import addons
        if addons.mode_policy().get("mode") in ("gaming", "watching"):
            return "gaming or watching"
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            if _locked():
                return "locked"
            if not _held and _video():
                return "a video is playing"
        except Exception as e:
            print(f"[RoomDisplay] {type(e).__name__}: {e}")
            return "can't tell"
    return ""


def hold(on: bool) -> None:
    """Keep the monitor from switching off. Always from the same thread: Windows ties it to that one."""
    global _held
    if on == _held:
        return
    _held = on
    from core import keepawake
    keepawake._set(keepawake.ES_CONTINUOUS | (2 if on else 0))


def dimmed(now: dt.datetime, window: str = DIM) -> bool:
    try:
        first, last = (dt.time.fromisoformat(x.strip()) for x in window.split("-"))
    except ValueError:
        first, last = dt.time(22, 30), dt.time(7, 0)
    t = now.time()
    return first <= t < last if first <= last else t >= first or t < last


# ── what it says ─────────────────────────────────────────────────────────────

def load_names() -> None:
    """Reads the people file, so never on the window's thread."""
    global _names, _names_at
    if time.monotonic() - _names_at < NAMES_S:
        return
    try:
        from memory import people
        _names = tuple({w.lower() for n in people._known(people._lists()) for w in re.findall(r"[^\W\d_]{2,}", str(n))})
        _names_at = time.monotonic()
    except Exception as e:
        print(f"[RoomDisplay] names: {type(e).__name__}: {e}")


def title(text: str) -> str:
    """An appointment's name for a wall nobody is watching over."""
    from core.bigscreen_show import sensitive
    t = " ".join(str(text or "").split())[:200]
    if not t or sensitive(t):
        return "Private appointment"
    known = set(_names or ())
    m = re.search(r"\s+(?:with|w/|and|&|x)\s+([^\W\d_]+)", t, re.I)
    if m and (m.group(1)[0].isupper() or m.group(1).lower() in known):
        t = t[:m.start()].rstrip(" ,:-")
    if _names is None or "@" in t or any(w.lower() in known for w in re.findall(r"[^\W\d_]+", t)):
        return "An appointment"
    return t


def lines(today: dict | None, home: dict | None, since: float = 0.0) -> dict:
    """{"weather", "time", "next", "in", "home": [...]}; every one may be empty. `since`: seconds since `today` was read."""
    today, home = today or {}, home or {}
    out = {"weather": str(today.get("weather") or ""), "time": "", "next": "", "in": "", "home": []}
    nxt = today.get("next")
    if nxt:
        mins = int(nxt.get("in_min") or 0) - int(since // 60)
        if mins > -5:
            note = str(nxt.get("note") or "")
            day = re.match(r"(Tomorrow|\w+day)\b", note)
            out.update(time=str(nxt.get("time") or ""), next=title(nxt.get("title")))
            leave = re.search(r"Leave at \d\d:\d\d", note)
            out["in"] = leave.group(0) if leave and not day else day.group(1) if day else "now" if mins <= 0 else \
                f"in {mins} min" if mins < 100 else f"in {round(mins / 60)} hours"
    ac = home.get("ac")
    if ac:
        if ac.get("on"):
            out["home"].append("AC on" + (f", {ac['setpoint']}°" if ac.get("setpoint") else ""))
        elif ac.get("on") is False:
            out["home"].append("AC off")
        if ac.get("room") is not None:
            out["home"].append(f"{ac['room']}° in the room")
    on = [d for d in home.get("devices") or [] if d.get("on")]
    if on:
        out["home"].append(f"{on[0]['name']} on" if len(on) == 1 else f"{len(on)} devices on")
    bad = [h for h in home.get("health") or [] if h.get("level") == "bad"]
    if bad:
        out["home"].append(f"{bad[0]['name']} needs a look" if len(bad) == 1 else f"{len(bad)} things need a look")
    return out
