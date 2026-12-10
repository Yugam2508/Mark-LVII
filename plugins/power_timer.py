"""
plugins/power_timer.py — "sleep the PC in 45 minutes", "shut down when the download finishes".

    "Put the PC to sleep in an hour"              action=schedule what=sleep minutes=60
    "Shut down at 1 a.m."                         action=schedule what=shutdown at=01:00
    "Sleep when the download finishes"            action=schedule what=sleep when=downloads_finish
    "Lock the PC in 5 minutes" / "screen off in 10"   what=lock / screen_off
    "How long until it sleeps?"                   action=status
    "Cancel the shutdown" / "don't sleep"         action=cancel

Shutdown, restart and hibernate close every program, so arming one puts a
CONFIRM on the HUD first (core/confirm.py) — the model can't approve it. When
it fires, Windows' own one-minute shutdown warning appears, and "cancel the
shutdown" still stops it then. Sleep, lock and screen off lose nothing, so
they arm straight away; a minute before, a line goes up in the activity log.

"When the download finishes" waits until the PC has received less than about
150 KB/s for two minutes in a row, after a download was seen (the
receive rate was above that at least once), so it works for Steam, browsers
and torrents alike without knowing which one.

The timer lives in this JARVIS process: closing JARVIS cancels it, and status
says so.
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
import threading
import time

from core import outcome

WINDOWS = sys.platform.startswith("win")
_RISKY = {"shutdown", "restart", "hibernate"}
_TITLES = {"shutdown": "Shut down", "restart": "Restart", "hibernate": "Hibernate"}
_KINDS = ("sleep", "hibernate", "shutdown", "restart", "lock", "screen_off")
QUIET_BPS = 150_000
QUIET_SECONDS = 120

_lock = threading.Lock()
_job: dict = {}            # {"what", "due" (epoch or None), "when", "cancel": Event, "thread"}


def due_time(minutes, at: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """minutes from now, or the next HH:MM (today, else tomorrow). None if neither parses."""
    now = now or dt.datetime.now()
    if minutes not in (None, ""):
        try:
            m = float(minutes)
            if m >= 0:
                return now + dt.timedelta(minutes=m)
        except (TypeError, ValueError):
            pass
    text = (at or "").strip().lower().replace(".", "")
    if not text:
        return None
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p", "%H"):
        try:
            t = dt.datetime.strptime(text, fmt).time()
        except ValueError:
            continue
        when = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        return when if when > now else when + dt.timedelta(days=1)
    return None


class QuietWatch:
    """Has the download finished? Feed it (time, bytes received so far)."""

    def __init__(self, quiet_bps: int = QUIET_BPS, quiet_s: float = QUIET_SECONDS):
        self.quiet_bps, self.quiet_s = quiet_bps, quiet_s
        self.last = None
        self.seen_busy = False
        self.quiet_since = None

    def feed(self, t: float, received: int) -> bool:
        if self.last is not None:
            dt_s = max(0.001, t - self.last[0])
            rate = (received - self.last[1]) / dt_s
            if rate >= self.quiet_bps:
                self.seen_busy = True
                self.quiet_since = None
            elif self.seen_busy and self.quiet_since is None:
                self.quiet_since = t
        self.last = (t, received)
        return bool(self.seen_busy and self.quiet_since is not None and t - self.quiet_since >= self.quiet_s)


def _do(what: str) -> str:
    import ctypes
    if what == "lock":
        ctypes.windll.user32.LockWorkStation()
    elif what == "screen_off":
        ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
    elif what in ("sleep", "hibernate"):
        # Through ctypes, not `rundll32 powrprof.dll,SetSuspendState`, which misreads
        # its arguments and hibernates instead of sleeping on PCs with hibernation on.
        ctypes.windll.powrprof.SetSuspendState(what == "hibernate", False, False)
    elif what in ("shutdown", "restart"):
        r = subprocess.run(["shutdown", "/s" if what == "shutdown" else "/r", "/t", "60", "/c",
                            "JARVIS timer. Say 'cancel the shutdown' to stop it."], capture_output=True, text=True)
        if r.returncode != 0:
            return f"shutdown refused: {(r.stderr or r.stdout).strip()[:100]}"
    return ""


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(text)
        except Exception:
            pass


def _worker(what: str, due: float | None, when: str, cancel: threading.Event, player) -> None:
    try:
        if when == "downloads_finish":
            import psutil
            watch = QuietWatch()
            while not cancel.wait(5):
                if watch.feed(time.time(), psutil.net_io_counters().bytes_recv):
                    break
            if cancel.is_set():
                return
            _log(player, f"Downloads look finished — {what.replace('_', ' ')} in one minute (say 'cancel' to stop).")
            if cancel.wait(60):
                return
        else:
            warn_at = (due or time.time()) - 60
            if warn_at > time.time() and cancel.wait(warn_at - time.time()):
                return
            if what not in ("shutdown", "restart"):
                _log(player, f"{what.replace('_', ' ').capitalize()} in one minute (say 'cancel' to stop).")
            if cancel.wait(max(0.0, (due or time.time()) - time.time())):
                return
        err = _do(what)
        _log(player, f"Power timer: {what} {'failed: ' + err if err else 'now'}.")
    finally:
        with _lock:
            if _job.get("cancel") is cancel:
                _job.clear()


def _arm(what: str, due: dt.datetime | None, when: str, player) -> str:
    with _lock:
        if _job:
            _job["cancel"].set()
        cancel = threading.Event()
        due_ts = due.timestamp() if due else None
        t = threading.Thread(target=_worker, args=(what, due_ts, when, cancel, player), daemon=True)
        _job.update(what=what, due=due_ts, when=when, cancel=cancel, thread=t)
        t.start()
    if when == "downloads_finish":
        return f"{what} armed for when downloads finish"
    return f"{what} armed for {due:%H:%M}"


def _describe() -> str:
    if not _job:
        return ""
    what = _job["what"].replace("_", " ")
    if _job.get("when") == "downloads_finish":
        return f"{what} when downloads finish"
    left = max(0, int(_job["due"] - time.time()))
    return f"{what} at {dt.datetime.fromtimestamp(_job['due']):%H:%M} (in {left // 3600}h {left % 3600 // 60}m)" \
        if left >= 3600 else f"{what} at {dt.datetime.fromtimestamp(_job['due']):%H:%M} (in {left // 60} min)"


PLUGIN = {
    "name": "power_timer",
    "description": (
        "Timers for this PC's power: schedule sleep / hibernate / shutdown / restart / lock / screen_off after "
        "minutes, at a clock time (at='23:30'), or when='downloads_finish'; status ('when will it sleep?'); "
        "cancel (also stops a shutdown already counting down). Shutdown, restart and hibernate put a CONFIRM on "
        "the HUD and are NOT armed until the user presses it: never say they are set before that."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["schedule", "status", "cancel"]},
            "what": {"type": "STRING", "enum": list(_KINDS)},
            "minutes": {"type": "NUMBER", "description": "In how many minutes"},
            "at": {"type": "STRING", "description": "Clock time, e.g. '23:30' or '1 am'"},
            "when": {"type": "STRING", "enum": ["downloads_finish"], "description": "Instead of a time"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Sleep / shut down / lock the PC later, or when downloads finish.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        if action == "status":
            with _lock:
                d = _describe()
            return outcome.done("power_timer_status", timer=d or "none set",
                                note="closing JARVIS cancels it" if d else None)
        if action == "cancel":
            with _lock:
                had = _describe()
                if _job:
                    _job["cancel"].set()
                    _job.clear()
            aborted = False
            if WINDOWS:
                aborted = subprocess.run(["shutdown", "/a"], capture_output=True).returncode == 0
            if not had and not aborted:
                return outcome.done("power_timer_cancel", cancelled="nothing was set")
            return outcome.done("power_timer_cancel", cancelled=had or "the shutdown countdown")

        what = str(parameters.get("what") or "").lower()
        if what not in _KINDS:
            return outcome.ask("power_timer", "Sleep, shut down, restart, hibernate, lock or turn the screen off?")
        if not WINDOWS:
            return outcome.failed("power_timer", "power timers are built for Windows")
        when = str(parameters.get("when") or "")
        due = None if when == "downloads_finish" else due_time(parameters.get("minutes"), str(parameters.get("at") or ""))
        if when != "downloads_finish" and due is None:
            return outcome.ask("power_timer", "In how many minutes, or at what time?")

        if what in _RISKY:
            from core import confirm
            label = "when downloads finish" if due is None else f"at {due:%H:%M}"
            return confirm.request(
                f"power_timer_{what}",
                f"{_TITLES[what]} this PC {label}",
                "Every program closes; anything unsaved is lost. Windows warns one minute before, and "
                "'cancel the shutdown' stops it.",
                lambda: _arm(what, due, when, player))
        return outcome.done("power_timer_schedule", armed=_arm(what, due, when, player),
                            note="closing JARVIS cancels it")
    except Exception as e:
        return outcome.failed(f"power_timer_{action}", str(e)[:160])
