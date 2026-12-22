"""
core/pc_media.py — what this PC is playing, live on the linked phone, and its buttons.

The phone asks with {"type": "media_watch", "on": true} while its panel is on the screen and lets go when it
isn't. Only then does one hidden PowerShell process look at Windows' media controls (plugins/media_sessions.py)
and print a line when something changed. Each change goes to the phones that asked:

    {"type": "pc_media", "tracks": [{"app", "id", "title", "artist", "playing", "position", "length"}]}

A press comes back as {"type": "media_control", "id", "key": "play"|"pause"|"next"|"previous"}.
"""
from __future__ import annotations

import os
import subprocess
import threading
from typing import Callable

KEYS = ("play", "pause", "next", "previous")
MAX_TRACKS = 5
_AGAIN_SECONDS = 10.0


def tracks(sessions: list[dict]) -> list[dict]:
    """media_sessions' rows as the phone shows them, the playing one first."""
    from plugins import media_sessions as ms

    def number(v) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0
    rows = [{"id": str(s.get("app") or "")[:200], "app": ms.friendly(str(s.get("app") or ""))[:40],
             "title": str(s.get("title") or "")[:200], "artist": str(s.get("artist") or "")[:200],
             "playing": s.get("status") == "Playing", "current": bool(s.get("current")),
             "position": number(s.get("position")), "length": number(s.get("length"))}
            for s in sessions if s.get("title") or s.get("status") == "Playing"]
    rows.sort(key=lambda r: (not r["playing"], not r.pop("current")))
    return rows[:MAX_TRACKS]


class Watcher:
    """Runs only while somebody watches. `send(tracks)` is called from its own thread."""

    def __init__(self, send: Callable[[list[dict]], None]):
        self._send = send
        self._who: set = set()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self.last: list[dict] = []

    def watch(self, who, on: bool) -> None:
        with self._lock:
            self._who.add(who) if on else self._who.discard(who)
            if self._who and self._proc is None:
                self._start()
            elif not self._who and self._proc is not None:
                proc, self._proc = self._proc, None
                self.last = []
                proc.kill()

    @property
    def watchers(self) -> set:
        with self._lock:
            return set(self._who)

    def _start(self) -> None:
        cmd = self._command()
        if cmd is None:
            return
        try:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                          text=True, encoding="utf-8", errors="replace",
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            print(f"[Media] can't watch what is playing: {e}")
            return
        threading.Thread(target=self._read, args=(self._proc,), daemon=True, name="pc_media").start()

    @staticmethod
    def _command() -> list[str] | None:
        from plugins import media_sessions as ms
        if not ms.WINDOWS:
            return None
        script = ms._PS_WATCH.replace("{PID}", str(os.getpid())).replace("{MS}", "1500")
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]

    def _read(self, proc: subprocess.Popen) -> None:
        from plugins import media_sessions as ms
        for line in proc.stdout:
            line = line.strip()
            if not line.startswith(("[", "{")):
                if line:
                    print(f"[Media] {line[:200]}")
                continue
            now = tracks(ms.parse_sessions(line))
            with self._lock:
                if self._proc is not proc:
                    return
                self.last = now
            try:
                self._send(now)
            except Exception as e:
                print(f"[Media] {type(e).__name__}: {e}")
        with self._lock:
            if self._proc is proc:
                self._proc = None                    # it ended by itself: again in a moment, if still wanted
                again = threading.Timer(_AGAIN_SECONDS, self._again)
                again.daemon = True
                again.start()

    def _again(self) -> None:
        with self._lock:
            if self._who and self._proc is None:
                self._start()


def press(key: str, app_id: str) -> str:
    """A button on the phone. Runs on a worker thread."""
    from plugins import media_sessions as ms
    if key not in KEYS:
        return ""
    return ms.run({"action": key, "app": app_id, "where": "pc"})
