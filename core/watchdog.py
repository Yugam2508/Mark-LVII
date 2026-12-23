"""
core/watchdog.py — brings Jarvis back when the whole process is gone.

core/crash_guard.py restarts the voice engine inside a running Jarvis. It can't help when the
process itself dies (a crash inside Qt or the audio driver, Windows closing it) or freezes. On a PC
that is the always-on hub nobody is there to click the shortcut, so a Windows scheduled task runs

    pythonw core\\watchdog.py check        at sign-in and every 5 minutes
    pythonw core\\watchdog.py waiting      when Windows starts, before anyone signs in

which starts Jarvis when hub mode is on and no Jarvis is running. It leaves Jarvis alone when you
quit it yourself (tray, Quit): that is remembered until the PC restarts or you open Jarvis again.
A copy that is running but hasn't shown a sign of life for two checks in a row is closed and
started again.

The second one exists because Jarvis needs somebody signed in: after a power cut the PC can sit at the
sign-in screen for days. If nobody has signed in 10 minutes after Windows started, the phone gets one alert.
It also gets one when Jarvis keeps stopping and the check has given up.

    python core/watchdog.py status         what it sees
    python core/watchdog.py check          one check, now

hub-setup.ps1 registers the task. Standard library, plus psutil when it is installed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core import single  # noqa: E402

STATE = REPO / "config" / "running.json"         # written by the running Jarvis
WATCH = REPO / "config" / "watchdog.json"        # written by the checks
LOG = REPO / "logs" / "watchdog.log"
BEAT_SECONDS = 20
FROZEN_SECONDS = 240             # no beat for this long, seen by two checks in a row = frozen
RESTART_GRACE = 180              # an update restarts Jarvis itself; step in only after this
MAX_STARTS_PER_HOUR = 6

_state_lock = threading.Lock()
_restarting = False
_closing = False


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, d: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _log(text: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 200_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


# ── the running Jarvis's side ────────────────────────────────────────────────

def started() -> None:
    """main.py, once the lock is held."""
    old = _read(STATE)
    # What the last run left behind, for core/hub_care.py. A run that died before its first sign of life
    # says nothing, so the one before it counts.
    before = {k: old[k] for k in ("beat", "exit", "at") if k in old} or old.get("before") or {}
    _write(STATE, {"pid": os.getpid(), "started": time.time(), "before": before})


def beat() -> None:
    """From the engine's event loop: still alive, still turning."""
    with _state_lock:
        if _closing:
            return
        d = _read(STATE)
        if d.get("pid") != os.getpid():
            d = {"pid": os.getpid(), "started": time.time()}
        d["beat"] = time.time()
        _write(STATE, d)


def expect_restart() -> None:
    """The updater is about to close and reopen Jarvis: this is not the user quitting."""
    global _restarting
    _restarting = True


def note_exit() -> None:
    """main.py, when the window has closed on purpose."""
    global _closing
    with _state_lock:
        _closing = True
        _write(STATE, {"exit": "restart" if _restarting else "quit", "at": time.time()})


def listen_for_second_copy(show, sleep=time.sleep) -> None:
    """Answer core/single.py when the shortcut is clicked while Jarvis is already running."""
    def loop():
        while not _closing:
            sleep(1.0)
            if not _closing and single.take_show_request():
                try:
                    show()
                except Exception as e:
                    print(f"[single] could not show the window: {e}")
    threading.Thread(target=loop, name="single-instance", daemon=True).start()


# ── the scheduled check ──────────────────────────────────────────────────────

def _hub_mode() -> bool:
    try:
        from core import keepawake
        return keepawake.hub_mode()
    except Exception:
        return False


def _boot_time() -> float:
    try:
        import psutil
        return float(psutil.boot_time())
    except Exception:
        return 0.0


def decide(state: dict, watch: dict, *, hub: bool, alive: bool, now: float, boot: float) -> tuple[str, str]:
    """('ok' | 'start' | 'restart' | 'leave' | 'wait', why). No side effects."""
    if not hub:
        return "leave", "hub mode is off on this PC"
    if alive:
        beat_at = state.get("beat")
        if not beat_at or now - beat_at < FROZEN_SECONDS:
            return "ok", "running"
        if watch.get("stale_beat") == beat_at:
            return "restart", f"no sign of life for {int((now - beat_at) / 60)} min"
        return "wait", "no recent sign of life; looking again at the next check"
    at = float(state.get("at") or 0)
    if state.get("exit") == "quit" and at > boot:
        return "leave", "you quit it"
    if state.get("exit") == "restart" and 0 <= now - at < RESTART_GRACE:
        return "wait", "an update is restarting it"
    recent = [t for t in watch.get("starts", []) if now - t < 3600]
    if len(recent) >= MAX_STARTS_PER_HOUR:
        return "leave", f"started {len(recent)} times in the last hour and it keeps stopping"
    return "start", "it was not running"


def _stop_frozen(pid) -> bool:
    """Close the frozen copy, after making sure that pid really is Jarvis's main.py."""
    try:
        import psutil
        p = psutil.Process(int(pid))
        main = str(REPO / "main.py").lower()
        if not any(os.path.abspath(os.path.join(p.cwd(), a)).lower() == main
                   for a in p.cmdline()[1:]):
            return False
        p.kill()
        p.wait(15)
        return True
    except Exception as e:
        _log(f"could not close the frozen copy: {e}")
        return False


def _python() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if sys.platform == "win32" and w.exists() else exe)


def _launch() -> None:
    cmd = [_python(), str(REPO / "main.py")]
    if sys.platform != "win32":
        subprocess.Popen(cmd, cwd=str(REPO), start_new_session=True)
        return
    # NORMAL priority: a scheduled task runs below normal and its children inherit that, which
    # is audible as stuttering speech. Breaking away from the task's job object keeps Jarvis
    # independent of the task; not every job allows it, hence the second try.
    base = 0x00000008 | 0x00000200 | 0x00000020      # DETACHED | NEW_PROCESS_GROUP | NORMAL_PRIORITY
    try:
        subprocess.Popen(cmd, cwd=str(REPO), creationflags=base | 0x01000000, close_fds=True)
    except OSError:
        subprocess.Popen(cmd, cwd=str(REPO), creationflags=base, close_fds=True)


def check(launch=_launch, stop=_stop_frozen, push=None) -> tuple[str, str]:
    now, push = time.time(), push or _push
    state, watch = _read(STATE), _read(WATCH)
    what, why = decide(state, watch, hub=_hub_mode(), alive=single.running(), now=now, boot=_boot_time())
    if what == "wait" and "sign of life" in why:
        watch["stale_beat"] = state.get("beat")
    elif what != "restart":
        watch.pop("stale_beat", None)
    if what == "restart":
        if stop(state.get("pid")):
            what = "start"
        watch.pop("stale_beat", None)
    if what == "start":
        watch["starts"] = [t for t in watch.get("starts", []) if now - t < 3600] + [now]
        launch()
    if (what, why) != (watch.get("last"), watch.get("why")) and what not in ("ok",):
        _log(f"{what}: {why}")
    if what == "leave" and "keeps stopping" in why and now - float(watch.get("told") or 0) > 86400:
        if push("Jarvis keeps stopping", f"On the hub it {why}. It is tried again every hour; the reason is "
                                         "in logs/crashes on that PC."):
            watch["told"] = now
    watch.update(last=what, why=why, checked=now)
    _write(WATCH, watch)
    return what, why


def _push(title: str, text: str) -> bool:
    """To the phone's alert channel, without Jarvis running."""
    try:
        from plugins import _ntfy
        return _ntfy.publish("alert", text, title=title, priority=4, tags=["warning"])
    except Exception as e:
        _log(f"could not tell the phone: {e}")
        return False


def needs_sign_in(state: dict, watch: dict, *, hub: bool, alive: bool, boot: float) -> bool:
    """Windows is up, nobody has signed in since (a sign-in runs a check), and Jarvis isn't running."""
    return hub and not alive and bool(boot) and float(watch.get("checked") or 0) < boot \
        and float(state.get("started") or 0) < boot


def waiting(push=_push, sleep=time.sleep, wait: float = 600, tries: int = 20) -> bool:
    """The task at Windows' start. True when the phone was told."""
    sleep(wait)
    for _ in range(tries):                       # the router may need longer than the PC after a power cut
        boot = _boot_time()
        if not needs_sign_in(_read(STATE), _read(WATCH), hub=_hub_mode(), alive=single.running(), boot=boot):
            return False
        at = time.strftime("%H:%M", time.localtime(boot))
        if push("The hub needs you to sign in", f"The hub PC restarted at {at} and is at the Windows sign-in screen. "
                "Jarvis, routines and the AC timers start when you sign in."):
            _log("told the phone that nobody has signed in")
            return True
        sleep(120)
    return False


def last_check() -> dict:
    """{'checked': time, 'last': …, 'why': …} from the scheduled task; {} when it never ran."""
    return _read(WATCH)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "check":
        print(": ".join(check()))
    elif len(sys.argv) > 1 and sys.argv[1] == "waiting":
        waiting()
    else:
        w = last_check()
        print(json.dumps({"hub_mode": _hub_mode(), "running": single.running(),
                          "state": _read(STATE), "watch": w}, indent=1))
