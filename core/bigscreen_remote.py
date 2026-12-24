"""
core/bigscreen_remote.py — the phone as the big screen's remote.

    phone -> PC   {"type": "big_watch", "on": true}            while its panel is on the phone's screen
                  {"type": "big_key", "key": one of KEYS}
                  POST /api/big-screen, a picture              up full size, kept nowhere
    PC -> phone   {"type": "big_state", "up", "view", "index", "count", "title", "speaking"}

view: "core" (the full display), "show" (a scene or a picture), "room" (the calm view, core/room_display.py).
The window tells `tell` what is up; whoever listens hears about changes only.
"""
from __future__ import annotations

import threading
from typing import Callable

KEYS = ("open", "close", "room", "next", "back", "stop")
CLOSED = {"up": False, "view": "", "index": 0, "count": 0, "title": "", "speaking": False}
MAX_BYTES = 15 * 1024 * 1024

_lock = threading.Lock()
_state = dict(CLOSED)
_listeners: list[Callable[[dict], None]] = []


def state() -> dict:
    with _lock:
        return {"type": "big_state", **_state}


def tell(new: dict | None) -> None:
    """From the window's thread. None: it is closed."""
    global _state
    new = {**CLOSED, **(new or {})}
    with _lock:
        if new == _state:
            return
        _state = new
        who = list(_listeners)
    for fn in who:
        try:
            fn(state())
        except Exception as e:
            print(f"[BigScreen] remote: {type(e).__name__}: {e}")


def listen(fn: Callable[[dict], None]) -> None:
    with _lock:
        if fn not in _listeners:
            _listeners.append(fn)


def _window():
    from plugins import holo_display
    return holo_display._window(None)


def press(key: str) -> str:
    """What happened, in words. Waits for the window, so call it from a worker thread."""
    if key not in KEYS:
        return "unknown key"
    win = _window()
    if win is None:
        return "there is no screen on this computer"
    from plugins.holo_display import _ask_window
    return _ask_window(win, "big_remote", key)["msg"]


def picture(raw: bytes) -> str:
    """'' when it is up, else why not, for the phone to say."""
    from core import bigscreen_pictures
    win = _window()
    if win is None:
        return "The computer your phone is linked to has no screen"
    got = bigscreen_pictures.from_phone(raw)
    if "error" in got:
        return got["error"]
    from plugins.holo_display import _ask_window
    msg = _ask_window(win, "big_present", "picture", scenes=[got["scene"]])["msg"]
    return msg if msg.startswith(("no ", "failed", "unknown")) else ""
