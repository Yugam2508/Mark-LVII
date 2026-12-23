"""
core/update_guard.py — a self-update that can't leave Jarvis broken.

plugins/updater.py pulls the newest code and restarts. Before this, a bad update
(a typo in one file, a package that would not install) meant Jarvis simply did
not come back, and the only fix was a terminal. Now every update is a step that
can be taken back:

    1. Before the pull, the updater calls `begin(previous_commit)`. That writes
       config/update_state.json: the commit Jarvis was on, and "not yet proven".
    2. The restart goes through `python -m core.update_guard watch`, which starts
       the new Jarvis and watches it for 90 seconds. If it exits with an error in
       that time, the guard puts the previous commit back and starts that one.
    3. If Jarvis is started by hand instead, `on_boot()` (top of main.py) counts
       the starts. Three starts in a row that never reached "healthy" also roll
       back, so a crash on start-up fixes itself on the third try.
    4. Once the window has been up for two minutes, the app calls
       `mark_healthy()` and the update is kept.

"Roll back the update" (voice, or Ctrl+K → Undo last update) does step 2 by
hand. The rollback uses `git reset --keep`, which refuses rather than overwrite
a file that was changed by hand, and settings, keys and memory are files git
does not track, so they are never touched.

Standard library only: this runs before anything else is imported, so that a
broken import elsewhere can't stop it from working.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STATE = REPO / "config" / "update_state.json"
SPARE = REPO / "config" / "before-update"      # settings and memory, copied by install-windows.ps1
SPARE_DAYS = 7
MAX_UNPROVEN_STARTS = 3          # the third start that never got healthy rolls back
WATCH_SECONDS = 90
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


# ── state file ───────────────────────────────────────────────────────────────

def _read() -> dict:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, STATE)
    except OSError as e:
        print(f"[update_guard] could not save state: {e}")


def _git(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    exe = shutil.which("git")
    if exe is None:
        raise RuntimeError("git is not installed")
    return subprocess.run([exe, "-C", str(REPO), *args], capture_output=True, text=True,
                          timeout=timeout, creationflags=_NO_WINDOW)


def head() -> str:
    try:
        return _git("rev-parse", "HEAD").stdout.strip()
    except Exception:
        return ""


# ── the updater's side ───────────────────────────────────────────────────────

def begin(previous: str) -> None:
    """Called by the updater just before it pulls."""
    d = _read()
    d.update(previous=previous, pending=True, starts=0, started_at=time.time(),
             rolled_back=None)
    _write(d)


def cancel() -> None:
    """The pull did not happen after all: nothing to prove."""
    d = _read()
    d["pending"] = False
    _write(d)


def mark_healthy() -> None:
    """The new code ran long enough to trust it."""
    d = _read()
    if d.get("pending"):
        d.update(pending=False, starts=0, healthy_at=time.time(), healthy_commit=head())
        _write(d)


def can_roll_back() -> bool:
    return bool(_read().get("previous"))


def take_notice() -> str | None:
    """A one-time message for the UI after an automatic rollback."""
    d = _read()
    msg = d.get("rolled_back")
    if msg:
        d["rolled_back"] = None
        _write(d)
    return msg


# ── rolling back ─────────────────────────────────────────────────────────────

def _python_console() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def roll_back(reason: str = "by request") -> tuple[bool, str]:
    """Put the commit from before the last update back. (ok, message)."""
    d = _read()
    prev = d.get("previous")
    if not prev:
        return False, "There is no earlier version to go back to (no update has run yet)."
    now = head()
    if now == prev:
        return False, "Jarvis is already on the version from before the last update."
    r = _git("reset", "--keep", prev)
    if r.returncode != 0:
        return False, ("Could not roll back: files in the Jarvis folder were changed by hand ("
                       + (r.stderr or r.stdout).strip()[:140] + ").")
    try:
        changed = _git("diff", "--name-only", prev, now).stdout.split() if now else []
    except Exception:
        changed = []
    if "requirements.txt" in changed:
        subprocess.run([_python_console(), "-m", "pip", "install", "-q", "-r",
                        str(REPO / "requirements.txt")], capture_output=True, text=True,
                       timeout=900, cwd=str(REPO), creationflags=_NO_WINDOW)
    d.update(pending=False, starts=0, previous=None, bad_commit=now,
             rolled_back=f"The last update was rolled back ({reason}). Jarvis is on the "
                         f"version from before it; say \"update yourself\" to try again later.")
    _write(d)
    return True, "Rolled back to the version from before the last update."


# ── start-up ─────────────────────────────────────────────────────────────────

def _drop_old_spare() -> None:
    """The copy is for the days after an update. Kept longer, it would hold on to things you
    have since asked Jarvis to forget."""
    try:
        if time.time() - max(f.stat().st_ctime for f in (SPARE, *SPARE.iterdir())) > SPARE_DAYS * 86400:
            shutil.rmtree(SPARE)
    except OSError:
        pass


def on_boot() -> bool:
    """Count an unproven start. Returns True when it rolled back (the caller
    should start again so the old code is what runs)."""
    _drop_old_spare()
    d = _read()
    if not d.get("pending"):
        return False
    d["starts"] = int(d.get("starts") or 0) + 1
    _write(d)
    if d["starts"] >= MAX_UNPROVEN_STARTS:
        ok, msg = roll_back(f"it failed to start {d['starts'] - 1} times")
        print(f"[update_guard] {msg}")
        return ok
    return False


def restart_command() -> list[str]:
    """What the updater runs to bring Jarvis back after an update."""
    return [sys.executable, "-m", "core.update_guard", "watch"]


def _launch() -> subprocess.Popen:
    kw: dict = {"cwd": str(REPO)}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED | NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen([sys.executable, str(REPO / "main.py")], **kw)


def start_again() -> None:
    """Replace this process with a fresh Jarvis, after a rollback. Does not return."""
    if sys.platform == "win32":
        # Windows' execv doesn't quote: a Python under "C:\Program Files" would be asked
        # to run a script called "Files\...". The new copy waits for this one's lock.
        _launch()
        raise SystemExit(0)
    os.execv(sys.executable, [sys.executable, *sys.argv])


def watch(delay: float = 6.0) -> int:
    """Start the updated Jarvis; if it dies with an error in the first
    WATCH_SECONDS, roll back and start the previous version instead."""
    time.sleep(delay)
    p = _launch()
    deadline = time.time() + WATCH_SECONDS
    while time.time() < deadline:
        code = p.poll()
        if code is not None:
            if code != 0 and _read().get("pending"):
                ok, msg = roll_back(f"the new version stopped with error {code} on start-up")
                print(f"[update_guard] {msg}")
                if ok:
                    _launch()
            return 0
        time.sleep(1)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "watch":
        sys.exit(watch())
    if len(sys.argv) > 1 and sys.argv[1] == "rollback":
        ok, msg = roll_back()
        print(msg)
        sys.exit(0 if ok else 1)
    print(json.dumps(_read(), indent=1))
