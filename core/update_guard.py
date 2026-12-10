"""
core/update_guard.py — restarts Jarvis after an update and rolls it back if it won't start.

plugins/updater.py starts this as its own detached process just before the old Jarvis
closes. It uses only the standard library and is copied out of the Jarvis folder first, so
nothing an update changes (or a rollback changes back) can break it halfway through.

    python update_guard.py <path of .git/jarvis-update/state.json>

What it does:
    1. waits for the old Jarvis to close (its process id is in the state file);
    2. starts the new one, with its output going to .git/jarvis-update/boot.log;
    3. waits for the new Jarvis to say it is healthy: plugins/updater.py writes the
       `healthy` file once it has been running for a little while;
    4. if the new Jarvis exits before that, it puts the code back to the commit it was
       on before the update (`git reset --keep`), reinstalls the old packages when the
       update changed requirements.txt, starts that version again and leaves the reason
       in the state file. The restored Jarvis reads it and tells you.

Everything it writes lives inside .git/, which git never tracks and device sync never
copies, so settings, keys, memory and the jarvis-data sync branch are never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HEALTH_WINDOW = 240        # seconds the new Jarvis has to report healthy
OLD_EXIT_WAIT = 60         # seconds to wait for the old Jarvis to close
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil  # in requirements.txt; optional here
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != "zombie"
    except ImportError:
        pass
    except Exception:
        return False
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259                    # STILL_ACTIVE
    try:
        os.kill(pid, 0)                             # signal 0 only checks, on POSIX
        return True
    except OSError:
        return False


class Guard:
    def __init__(self, state_path: Path):
        self.state_path = state_path
        self.dir = state_path.parent
        self.state = json.loads(state_path.read_text(encoding="utf-8"))
        self.repo = Path(self.state["repo"])
        self.log_path = self.dir / "guard.log"

    # ── bookkeeping ───────────────────────────────────────────────────────
    def log(self, text: str) -> None:
        try:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(f"{_now()}  {text}\n")
        except OSError:
            pass

    def save(self, **changes) -> None:
        try:        # the restored Jarvis writes to this file too ("announced"); keep its keys
            self.state = {**json.loads(self.state_path.read_text(encoding="utf-8")), **self.state}
            self.state.update({k: v for k, v in json.loads(
                self.state_path.read_text(encoding="utf-8")).items() if k == "announced"})
        except (OSError, ValueError):
            pass
        self.state.update(changes)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def git(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run([shutil.which("git") or "git", "-C", str(self.repo), *args],
                              capture_output=True, text=True, timeout=timeout,
                              creationflags=_NO_WINDOW)

    # ── the steps ─────────────────────────────────────────────────────────
    def wait_for_old(self) -> None:
        pid = int(self.state.get("old_pid") or 0)
        end = time.monotonic() + OLD_EXIT_WAIT
        while _alive(pid) and time.monotonic() < end:
            time.sleep(0.5)
        if _alive(pid):
            self.log(f"old Jarvis (pid {pid}) still running after {OLD_EXIT_WAIT}s; starting anyway")
        time.sleep(1.5)        # let it release the dashboard port and the microphone

    def launch(self, label: str) -> subprocess.Popen:
        healthy = self.dir / "healthy"
        healthy.unlink(missing_ok=True)
        log = (self.dir / "boot.log").open("w", encoding="utf-8", errors="replace")
        log.write(f"{_now()}  starting {label}\n")
        log.flush()
        exe = self.state.get("python") or sys.executable
        env = dict(os.environ, JARVIS_UPDATE_GUARD="1")
        flags = 0x00000200 if sys.platform == "win32" else 0   # NEW_PROCESS_GROUP
        return subprocess.Popen([exe, str(self.repo / "main.py")], cwd=str(self.repo),
                                stdout=log, stderr=subprocess.STDOUT, env=env,
                                creationflags=flags,
                                start_new_session=(sys.platform != "win32"))

    def watch(self, proc: subprocess.Popen) -> str:
        """'' when healthy (or still running at the end), else why it failed."""
        healthy = self.dir / "healthy"
        end = time.monotonic() + HEALTH_WINDOW
        while time.monotonic() < end:
            if healthy.exists():
                return ""
            code = proc.poll()
            if code is not None:
                time.sleep(0.5)
                if healthy.exists():           # reported, then closed on purpose
                    return ""
                return f"the new version closed {self._elapsed(proc)} after starting (exit code {code})"
            time.sleep(1)
        self.log("no health report within the window, but it is still running; keeping it")
        return ""

    def _elapsed(self, proc) -> str:
        started = self.state.get("_launched", time.time())
        return f"{int(time.time() - started)}s"

    def boot_tail(self, lines: int = 12) -> str:
        try:
            text = (self.dir / "boot.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        keep = [ln for ln in text.splitlines() if ln.strip()][-lines:]
        return "\n".join(keep)

    def roll_back(self) -> tuple[bool, str]:
        before = self.state["before"]
        r = self.git("reset", "--keep", before)
        if r.returncode != 0:
            r = self.git("reset", "--merge", before)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()[:300]
        if self.state.get("requirements_changed"):
            pip = subprocess.run([self.state.get("pip_python") or sys.executable, "-m", "pip",
                                  "install", "-q", "-r", str(self.repo / "requirements.txt")],
                                 capture_output=True, text=True, timeout=900,
                                 cwd=str(self.repo), creationflags=_NO_WINDOW)
            if pip.returncode != 0:
                self.log("pip for the old version failed: " + (pip.stderr or pip.stdout)[-300:])
        return True, ""

    def run(self) -> int:
        self.log(f"guard started for {self.state.get('before', '')[:8]} -> "
                 f"{self.state.get('after', '')[:8]}")
        self.wait_for_old()
        self.save(result="starting", _launched=time.time())
        proc = self.launch("updated Jarvis")
        why = self.watch(proc)
        if not why:
            self.save(result="ok", finished=_now())
            self.log("new version is healthy")
            return 0

        tail = self.boot_tail()
        self.log("FAILED: " + why + ("\n" + tail if tail else ""))
        if self.state.get("no_rollback"):
            self.save(result="failed", reason=why, boot_tail=tail, finished=_now())
            return 1
        ok, err = self.roll_back()
        if not ok:
            self.save(result="rollback_failed", reason=why, boot_tail=tail,
                      rollback_error=err, finished=_now())
            self.log("rollback failed: " + err)
            return 1
        self.save(result="rolled_back", reason=why, boot_tail=tail, finished=_now(),
                  _launched=time.time())
        self.log(f"rolled back to {self.state['before'][:8]}; starting it again")
        proc = self.launch("previous Jarvis (after rollback)")
        again = self.watch(proc)
        if again:
            self.log("the previous version did not start either: " + again)
            self.save(restart_after_rollback=again)
        return 1


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    try:
        return Guard(Path(sys.argv[1])).run()
    except Exception as e:                      # never die silently
        try:
            with (Path(sys.argv[1]).parent / "guard.log").open("a", encoding="utf-8") as f:
                f.write(f"{_now()}  guard crashed: {e!r}\n")
        except OSError:
            pass
        return 3


if __name__ == "__main__":
    sys.exit(main())
