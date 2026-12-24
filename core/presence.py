"""
core/presence.py — is the user free to be spoken to right now?

    free   at the PC and not busy: JARVIS can just say things
    busy   talking to someone else, on a call, gaming or watching something:
           things go on screen as cards that stay until dismissed, no speech
    away   no keyboard or mouse for a while: cards stay on screen, and the phone
           gets a notification (plugins/phone_alerts.py)

Busy comes from any of:
    * you said so ("I'm talking to someone", "I'm on a call") — plugins/conversation.py
    * you just spoke and the assistant judged it was not meant for it (main.py
      calls note_not_addressed() when a turn of your speech gets no reply)
    * another app is using the microphone — Discord, Zoom, Teams, a browser call
      (Windows records this; JARVIS's own use is ignored)
    * gaming or watching mode is on
    * a presentation or a full-screen program is on the screen

Standard library only (winreg/ctypes on Windows), so the routines engine and the
task engine can ask without importing the GUI.
"""
from __future__ import annotations

import os
import sys
import threading
import time

_lock = threading.Lock()
_busy_until = 0.0
_busy_reason = ""
_not_addressed_at = 0.0
NOT_ADDRESSED_WINDOW = 120.0      # seconds a not-for-me remark keeps us quiet
_SELF = ("python", "pythonw", "jarvis")


def _setting(key: str, default):
    try:
        from memory.config_manager import get_plugin_setting
        v = get_plugin_setting("conversation", key, default)
        return default if v in (None, "") else v
    except Exception:
        return default


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (0 when it can't be known)."""
    if sys.platform != "win32":
        return 0.0
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        # Both are unsigned 32-bit milliseconds, but ctypes reads the first as signed: without the
        # mask this went negative (never idle) once Windows had been up for 25 days.
        return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 0.0


def mic_in_use_by() -> str:
    """Name of another app using the microphone right now ('' if none / unknown)."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
        for path in (base + r"\NonPackaged", base):
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
            except OSError:
                continue
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                if name == "NonPackaged":
                    continue
                try:
                    with winreg.OpenKey(key, name) as sub:
                        start = winreg.QueryValueEx(sub, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(sub, "LastUsedTimeStop")[0]
                except OSError:
                    continue
                if start and not stop:
                    app = name.replace("#", "\\").split("\\")[-1].split("_")[0]
                    if not any(s in app.lower() for s in _SELF):
                        return app.replace(".exe", "")
    except Exception:
        pass
    return ""


def full_screen() -> bool:
    """A presentation or a full-screen program is up (Windows' own "don't show notifications now")."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
        if state.value not in (2, 3, 4):     # full-screen window, full-screen game, presentation mode
            return False
        pid = ctypes.c_ulong(0)              # JARVIS's own window full screen doesn't silence it
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(),
                                                      ctypes.byref(pid))
        if pid.value == os.getpid():
            return False
        # The big screen fills a monitor beside the work, and Windows reports that too. Then only a
        # full-screen window in front counts.
        return _fills_its_monitor() if big_screen_up else True
    except Exception:
        return False


big_screen_up = False              # set by the window while gui/bigscreen.py is open


def _fills_its_monitor() -> bool:
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD)]
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    u.MonitorFromWindow.argtypes, u.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR
    u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(Info)]
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    hwnd, r, info = u.GetForegroundWindow(), wintypes.RECT(), Info(size=ctypes.sizeof(Info))
    if not hwnd or not u.GetWindowRect(hwnd, ctypes.byref(r)) \
            or not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(info)):
        return False
    m = info.monitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def _speech_idle() -> float:
    """Seconds since the user last spoke to JARVIS, on any microphone (huge when unknown)."""
    try:
        from core import addons
        fn = getattr(addons.assistant(), "conversation_state", None)
        return float(fn()["since_user"]) if callable(fn) else 1e9
    except Exception:
        return 1e9


def set_busy(minutes: float, reason: str = "talking to someone") -> None:
    global _busy_until, _busy_reason
    with _lock:
        _busy_until = time.time() + max(1.0, minutes) * 60
        _busy_reason = reason


def clear_busy() -> None:
    global _busy_until, _not_addressed_at
    with _lock:
        _busy_until = 0.0
        _not_addressed_at = 0.0


def note_not_addressed() -> None:
    """The user spoke and it wasn't to the assistant."""
    global _not_addressed_at
    with _lock:
        _not_addressed_at = time.time()


def _taken() -> str:
    """Why nothing Jarvis says would be heard: the notes stay silent, and an interpreter only translates."""
    from core import dictation, interpreting
    return "taking notes" if dictation.active() else "interpreting" if interpreting.active() else ""


def state() -> tuple[str, str]:
    """('free' | 'busy' | 'away', why)."""
    away_after = float(_setting("away_minutes", 10)) * 60
    # Someone talking to JARVIS without touching the keyboard is here, not away.
    idle = min(idle_seconds(), _speech_idle())
    if idle >= away_after:
        return "away", f"no input for {int(idle // 60)} min"
    now = time.time()
    writing = _taken()
    if writing:
        return "busy", writing
    with _lock:
        if now < _busy_until:
            return "busy", _busy_reason or "busy"
        if now - _not_addressed_at < NOT_ADDRESSED_WINDOW:
            return "busy", "talking to someone else"
    app = mic_in_use_by()
    if app:
        return "busy", f"on a call ({app})"
    try:
        from core import addons
        mode = addons.mode_policy().get("mode")
        if mode in ("gaming", "watching"):
            return "busy", f"{mode} mode"
    except Exception:
        pass
    if full_screen():
        return "busy", "something is full screen"
    return "free", ""
