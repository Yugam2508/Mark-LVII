"""
plugins/screen_record.py — record the screen by voice with Xbox Game Bar (already part of Windows 10/11).

    "Start recording" / "record this app"               action=start   (name= the app, optional; max_minutes= auto-stop)
    "Stop recording"                                    action=stop
    "Clip that" / "save the last 30 seconds"            action=clip
    "Take a Game Bar screenshot"                        action=screenshot
    "How long have I been recording?"                   action=status
    "Where are my recordings?"                          action=where
    "Open the last clip"                                action=open    (kind=video|screenshot)

Game Bar records ONE APP WINDOW, not the whole desktop and not File Explorer or the desktop itself. So `start`
first brings the window meant (the one named, else the top window that is not JARVIS) to the front, then
presses Win+Alt+R, which toggles recording of the app in front. `clip` is Win+Alt+G and only works when
"Record in the background while I'm playing" is on in Game Bar settings; `screenshot` is Win+Alt+PrtScn.

Files land in the Captures folder (the GameDVR AppCaptureFolder registry value, else ~/Videos/Captures). After
stop / clip / screenshot a background thread waits up to ~10 s for a new or grown file there and reports it on
the HUD; run() itself answers unverified straight away.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")
WAIT_S = 10.0
POLL_S = 0.5
VIDEO_EXT = (".mp4",)
IMAGE_EXT = (".png",)

_lock = threading.Lock()
_state: dict = {"started_at": None, "target": "", "timer": None}


def captures_dir() -> Path:
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\GameDVR") as k:
                v, _ = winreg.QueryValueEx(k, "AppCaptureFolder")
            v = os.path.expandvars(str(v or "").strip())
            if v:
                return Path(v)
        except Exception:
            pass
    return Path.home() / "Videos" / "Captures"


def snapshot(folder: Path, exts: tuple) -> dict:
    """{path: (mtime, size)} for the capture files of the given kinds."""
    out = {}
    try:
        for p in folder.iterdir():
            if p.suffix.lower() in exts and p.is_file():
                st = p.stat()
                out[str(p)] = (st.st_mtime, st.st_size)
    except Exception:
        pass
    return out


def changed_file(before: dict, after: dict) -> str | None:
    """Newest path that is new or bigger than in `before`, else None."""
    hits = [(v[0], p) for p, v in after.items() if p not in before or v[1] > before[p][1]]
    return max(hits)[1] if hits else None


def newest(folder: Path, exts: tuple) -> str | None:
    snap = snapshot(folder, exts)
    return max(snap, key=lambda p: snap[p][0]) if snap else None


def fmt_duration(seconds: float) -> str:
    s = int(max(0, seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}h {m}m" if h else f"{m}m {sec}s" if m else f"{sec}s"


def _log(player, text: str) -> None:
    try:
        if player is not None:
            player.write_log(text)
    except Exception:
        pass


def _report(player, title: str, text: str, kind: str = "info") -> None:
    _log(player, text)
    try:
        from core import addons
        addons.notice(title, text, kind)
    except Exception:
        pass


def _watch(player, what: str, folder: Path, exts: tuple, before: dict, wait_s: float | None = None) -> None:
    end = time.time() + (WAIT_S if wait_s is None else wait_s)
    while time.time() < end:
        time.sleep(POLL_S)
        hit = changed_file(before, snapshot(folder, exts))
        if hit:
            _report(player, "Screen recording", f"{what} saved: {hit}", "success")
            return
    hint = (" Background recording may be off in Game Bar (Win+G, Settings, Capturing)."
            if what == "Clip" else " Game Bar may not have been able to capture that window.")
    _report(player, "Screen recording", f"No new {what.lower()} file appeared in {folder}.{hint}", "warning")


def _spawn_watch(player, what: str, folder: Path, exts: tuple, before: dict) -> None:
    threading.Thread(target=_watch, args=(player, what, folder, exts, before), daemon=True).start()


def _press(*keys: str) -> None:
    import pyautogui
    pyautogui.hotkey(*keys)


def _focus_target(name: str) -> tuple[str, str | None]:
    """Bring the window meant to the front. Returns (title, error)."""
    from plugins import window_reader
    from plugins.windows_control import win
    w = win()
    wins = w.list()

    def proc(h):
        try:
            return window_reader._process_name(window_reader._pid_of(h))
        except Exception:
            return ""
    hit = window_reader.pick_window(name, wins, _own_hwnd, proc)
    if not hit:
        return "", "no_window"
    w.focus(hit[0])
    time.sleep(0.6)
    return hit[1], None


def _own_hwnd(h: int) -> bool:
    try:
        from plugins import window_reader
        return window_reader._own_pid(window_reader._pid_of(h))
    except Exception:
        return False


def _auto_stop(player, token: float) -> None:
    with _lock:
        if _state["started_at"] != token:
            return
    _log(player, "Screen recording: time limit reached, stopping.")
    _do_stop(player, auto=True)


def _do_stop(player, auto: bool = False) -> str:
    with _lock:
        started = _state["started_at"]
        t = _state["timer"]
        _state.update(started_at=None, target="", timer=None)
    if t is not None and not auto:
        t.cancel()
    if started is None:
        return outcome.failed("screen_record_stop", "no recording was started from here",
                              hint="if Game Bar is recording anyway, say stop again after it is in front")
    folder = captures_dir()
    before = snapshot(folder, VIDEO_EXT)
    _press("win", "alt", "r")
    _spawn_watch(player, "Recording", folder, VIDEO_EXT, before)
    return outcome.unverified("screen_record_stop", "Win+Alt+R sent; the file is checked in the background",
                              recorded=fmt_duration(time.time() - started), folder=str(folder))


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str(parameters.get("action") or "status").lower()
        if not WINDOWS:
            return outcome.failed("screen_record", "Game Bar recording works only on Windows")
        folder = captures_dir()

        if action == "start":
            if _state["started_at"] is not None:
                return outcome.failed("screen_record_start", "already recording",
                                      recorded=fmt_duration(time.time() - _state["started_at"]))
            title, err = _focus_target(str(parameters.get("name") or ""))
            if err:
                return outcome.failed("screen_record_start", "no app window to record was found; "
                                      "Game Bar records one app window, not the desktop or File Explorer")
            _press("win", "alt", "r")
            now = time.time()
            timer = None
            mins = parameters.get("max_minutes")
            if mins:
                timer = threading.Timer(max(1.0, float(mins) * 60), _auto_stop, args=(player, now))
                timer.daemon = True
                timer.start()
            with _lock:
                _state.update(started_at=now, target=title, timer=timer)
            return outcome.unverified("screen_record_start", "Win+Alt+R sent; a recording indicator should appear",
                                      window=outcome.untrusted("window title", title),
                                      auto_stop_min=mins or "none",
                                      note="Game Bar records this one app window only")
        if action == "stop":
            return _do_stop(player)
        if action == "clip":
            before = snapshot(folder, VIDEO_EXT)
            _press("win", "alt", "g")
            _spawn_watch(player, "Clip", folder, VIDEO_EXT, before)
            return outcome.unverified("screen_record_clip", "Win+Alt+G sent; works only with background recording on "
                                      "in Game Bar settings", folder=str(folder))
        if action == "screenshot":
            before = snapshot(folder, IMAGE_EXT)
            _press("win", "alt", "printscreen")
            _spawn_watch(player, "Screenshot", folder, IMAGE_EXT, before)
            return outcome.unverified("screen_record_screenshot", "Win+Alt+PrtScn sent", folder=str(folder))
        if action == "status":
            s = _state["started_at"]
            if s is None:
                return outcome.done("screen_record_status", recording=False)
            return outcome.done("screen_record_status", recording=True,
                                elapsed=fmt_duration(time.time() - s),
                                window=outcome.untrusted("window title", _state["target"]))
        if action in ("where", "open"):
            kind = str(parameters.get("kind") or "video").lower()
            exts = IMAGE_EXT if kind.startswith(("shot", "scr", "pic", "image")) else VIDEO_EXT
            last = newest(folder, exts) or newest(folder, VIDEO_EXT + IMAGE_EXT)
            if action == "where":
                return outcome.done("screen_record_where", folder=str(folder), exists=folder.exists(),
                                    newest=outcome.untrusted("file name", Path(last).name) if last else "none")
            if not last:
                return outcome.failed("screen_record_open", "no captures found", folder=str(folder))
            os.startfile(last)  # type: ignore[attr-defined]
            return outcome.unverified("screen_record_open", "opened with the default player",
                                      file=outcome.untrusted("file name", Path(last).name))
        return outcome.failed("screen_record", f"unknown action {action}")
    except Exception as e:
        return outcome.failed("screen_record", f"{type(e).__name__}: {e}")


PLUGIN = {
    "name": "screen_record",
    "description": (
        "Record the screen by voice with Xbox Game Bar. IMPORTANT: Game Bar records ONE APP WINDOW (the one in "
        "front), not the whole desktop and not File Explorer. start: brings the app named (name, else the top "
        "non-JARVIS window) to the front and starts recording (max_minutes = automatic stop). stop: ends it. "
        "clip: saves the last ~30 s ('clip that'; needs background recording on in Game Bar settings). "
        "screenshot: Game Bar screenshot. status: 'how long have I been recording?'. where: the Captures folder. "
        "open: plays the newest clip (kind=screenshot for the newest picture). Results are unverified at once; "
        "the saved file is confirmed a few seconds later on the HUD."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "stop", "clip", "screenshot", "status", "where", "open"]},
            "name": {"type": "STRING", "description": "App/window to record (start); default: the top window that is not JARVIS"},
            "max_minutes": {"type": "NUMBER", "description": "start: stop automatically after this many minutes"},
            "kind": {"type": "STRING", "enum": ["video", "screenshot"], "description": "open/where: which capture"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Game Bar screen recording: start/stop/clip/screenshot/open (one app window only).",
}
