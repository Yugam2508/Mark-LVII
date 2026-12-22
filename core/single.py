"""
core/single.py — one Jarvis at a time on this computer.

Start-at-login, the desktop shortcut, the updater and the hub watchdog can each start Jarvis. Two
copies means two voices answering, the second one without a phone page (the port is taken), and both
writing the same settings file. So the first thing main.py does is take a lock:

    single.claim()     True: this copy may run. False: another one is running; it was asked to come
                       to the front, and this copy should leave.

The lock is held by the operating system on an open file, so a crash or a power cut releases it by
itself and there is never a stale lock to delete. After an update the new copy starts while the old
one is still saving; the old one no longer answers, so the new one waits for it instead of leaving.

Standard library only: this runs before anything else is imported.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOCK_FILE = REPO / "config" / "jarvis.lock"
SHOW_FILE = REPO / "config" / "jarvis.show"     # "please come to the front", from a second copy
ANSWER_SECONDS = 5.0       # a healthy running copy answers within about a second
WAIT_SECONDS = 45.0        # one that is closing gets this long to finish
_handle = None


def _try_lock(path: Path):
    """An open, locked file, or None when someone else holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def running() -> bool:
    """Is some Jarvis holding the lock right now? (Does not count this process.)"""
    if _handle is not None:
        return False
    f = _try_lock(LOCK_FILE)
    if f is None:
        return True
    f.close()
    return False


def _clear_request() -> None:
    try:
        SHOW_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def claim(answer: float = ANSWER_SECONDS, wait: float = WAIT_SECONDS, sleep=time.sleep) -> bool:
    """Take the lock. See the module docstring. Never raises: a lock that can't be used at all
    (a read-only folder) must not stop Jarvis from starting."""
    global _handle
    if _handle is not None:
        return True
    try:
        _handle = _try_lock(LOCK_FILE)
        if _handle is not None:
            _clear_request()
            return True
        SHOW_FILE.write_text(str(os.getpid()), encoding="utf-8")
        start = time.monotonic()
        while time.monotonic() - start < wait:
            sleep(0.25)
            _handle = _try_lock(LOCK_FILE)
            if _handle is not None:
                _clear_request()
                return True
            if time.monotonic() - start < answer and not SHOW_FILE.exists():
                return False                  # the running copy took the request
        # It neither answered nor left: it is stuck. Starting beside it is better than a
        # shortcut that does nothing at all.
        _clear_request()
        print("[single] another copy holds the lock but doesn't answer; starting anyway")
        return True
    except OSError as e:
        print(f"[single] no lock ({e}); starting anyway")
        return True


def take_show_request() -> bool:
    """The running copy: did a second one ask us to come to the front?"""
    try:
        SHOW_FILE.unlink()
        return True
    except OSError:
        return False
