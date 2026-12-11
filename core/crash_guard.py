"""
core/crash_guard.py — when something goes wrong, leave evidence and come back.

Before this, everything Jarvis said about itself went to the console. Started
from the desktop shortcut (pythonw, no console) a crash left nothing behind:
the window sat there or vanished, and "it stopped working" was all anyone could
report. Now:

  * Every line printed to the console is ALSO written to logs/jarvis.log
    (rotated at 2 MB, three old files kept), so the last few minutes before a
    problem are always on disk.
  * An uncaught exception, on the main thread or on any worker thread, writes a
    crash report to logs/crashes/: the traceback, the Mark, the commit, the OS,
    Python, and the last 150 log lines. One file per crash, the newest 20 kept.
  * A hard crash inside a C library (Qt, the audio driver) can't run Python
    code, so faulthandler dumps every thread's stack into logs/fatal.log.
  * The next start notices a report it hasn't shown yet and says, once:
    "Jarvis stopped unexpectedly last time" with a COPY button, so the report
    can be pasted straight into Claude Code.
  * `supervise()` runs the assistant's engine and starts it again if it dies,
    with back-off, instead of leaving a window that looks alive but isn't.

    python -m core.crash_guard            the newest report (or "no crashes")
    python -m core.crash_guard list       every report on disk
    python -m core.crash_guard bundle     one text file with the newest report,
                                          the log tail and the setup checklist,
                                          ready to send to someone

Standard library only, and nothing here may raise: a crash in the crash
handler is the one place nobody would ever see it.
"""
from __future__ import annotations

import faulthandler
import io
import json
import os
import platform
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOG_DIR = REPO / "logs"
CRASH_DIR = LOG_DIR / "crashes"
LOG_FILE = LOG_DIR / "jarvis.log"
FATAL_FILE = LOG_DIR / "fatal.log"
SEEN_FILE = LOG_DIR / "crashes" / ".seen.json"

MAX_LOG_BYTES = 2 * 1024 * 1024
KEEP_OLD_LOGS = 3
KEEP_REPORTS = 20
TAIL_LINES = 150

_tail: deque[str] = deque(maxlen=TAIL_LINES)
_lock = threading.RLock()
_installed = False
_fatal_handle = None
_log_handle = None


# ── The log file ─────────────────────────────────────────────────────────────

def _rotate() -> None:
    """jarvis.log → jarvis.1.log → jarvis.2.log …, oldest dropped."""
    global _log_handle
    try:
        if _log_handle is not None:
            _log_handle.close()
    except Exception:
        pass
    _log_handle = None
    try:
        for i in range(KEEP_OLD_LOGS, 0, -1):
            src = LOG_DIR / (f"jarvis.{i - 1}.log" if i > 1 else "jarvis.log")
            dst = LOG_DIR / f"jarvis.{i}.log"
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.rename(dst)
    except Exception:
        pass


def _write_log(text: str) -> None:
    global _log_handle
    with _lock:
        try:
            if _log_handle is None:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                _log_handle = open(LOG_FILE, "a", encoding="utf-8", errors="replace")
            _log_handle.write(text)
            _log_handle.flush()
            if _log_handle.tell() > MAX_LOG_BYTES:
                _rotate()
        except Exception:
            _log_handle = None


class _Tee(io.TextIOBase):
    """Writes to the real stream (when there is one) and to the log file.

    Under pythonw sys.stdout is None; then the log file is the only place
    output goes, which is exactly when it is needed most."""

    def __init__(self, stream, name: str):
        self._stream = stream
        self._name = name
        self._partial = ""

    # The app calls reconfigure() on stdout/stderr at start-up.
    def reconfigure(self, *a, **kw):
        if self._stream is not None and hasattr(self._stream, "reconfigure"):
            try:
                self._stream.reconfigure(*a, **kw)
            except Exception:
                pass

    @property
    def encoding(self):
        return getattr(self._stream, "encoding", None) or "utf-8"

    def isatty(self):
        try:
            return bool(self._stream and self._stream.isatty())
        except Exception:
            return False

    def fileno(self):
        if self._stream is None:
            raise io.UnsupportedOperation("no console")
        return self._stream.fileno()

    def writable(self):
        return True

    def write(self, s) -> int:
        if not isinstance(s, str):
            s = str(s)
        if self._stream is not None:
            try:
                self._stream.write(s)
            except Exception:
                pass
        try:
            text = self._partial + s
            lines = text.split("\n")
            self._partial = lines.pop()
            if lines:
                stamp = datetime.now().strftime("%H:%M:%S")
                out = []
                for line in lines:
                    _tail.append(line)
                    out.append(f"{stamp} {line}\n" if line.strip() else "\n")
                _write_log("".join(out))
        except Exception:
            pass
        return len(s)

    def flush(self):
        if self._stream is not None:
            try:
                self._stream.flush()
            except Exception:
                pass


# ── Crash reports ────────────────────────────────────────────────────────────

def _git(*args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                           timeout=5, creationflags=0x08000000 if sys.platform == "win32" else 0)
        return r.stdout.strip()
    except Exception:
        return ""


def _mark() -> str:
    try:
        from core import edition
        return str(edition.tag())
    except Exception:
        return "?"


def _header(where: str) -> list[str]:
    return [
        f"Jarvis crash report — {datetime.now().isoformat(timespec='seconds')}",
        f"Where:    {where}",
        f"Mark:     {_mark()}",
        f"Commit:   {_git('rev-parse', '--short', 'HEAD') or '?'} "
        f"({_git('rev-parse', '--abbrev-ref', 'HEAD') or '?'})",
        f"System:   {platform.system()} {platform.release()} ({platform.machine()})",
        f"Python:   {sys.version.split()[0]} ({sys.executable})",
        "",
    ]


def record(exc: BaseException | None = None, where: str = "main thread",
           tb=None, note: str = "") -> Path | None:
    """Write a crash report and return its path. Never raises."""
    try:
        CRASH_DIR.mkdir(parents=True, exist_ok=True)
        lines = _header(where)
        if note:
            lines += [note, ""]
        if exc is not None:
            lines.append("Traceback:")
            lines += "".join(traceback.format_exception(type(exc), exc, tb or exc.__traceback__)
                             ).rstrip().splitlines()
            lines.append("")
        lines.append(f"Last {len(_tail)} log lines:")
        lines += list(_tail)
        name = f"crash-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-{os.getpid()}.txt"
        path = CRASH_DIR / name
        n = 1
        while path.exists():
            n += 1
            path = CRASH_DIR / name.replace(".txt", f"-{n}.txt")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        _prune()
        _write_log(f"{datetime.now():%H:%M:%S} [crash_guard] report saved: {path}\n")
        return path
    except Exception:
        return None


def _prune() -> None:
    try:
        reports = sorted(CRASH_DIR.glob("crash-*.txt"))
        for old in reports[:-KEEP_REPORTS]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def summary(path: Path) -> str:
    """One line for a card: the exception, and the last frame inside this app."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return path.name
    where = next((l.split(":", 1)[1].strip() for l in text if l.startswith("Where:")), "")
    last_err, last_frame = "", ""
    in_tb = False
    for line in text:
        if line == "Traceback:":
            in_tb = True
            continue
        if in_tb:
            if not line.strip():
                break
            s = line.strip()
            if s.startswith('File "') and str(REPO) in s:
                last_frame = s
            last_err = s
    if last_frame:
        try:
            f = last_frame.split('"')[1]
            rel = os.path.relpath(f, REPO)
            ln = last_frame.split("line ")[1].split(",")[0]
            last_frame = f"{rel}:{ln}"
        except Exception:
            pass
    bits = [b for b in (last_err, f"at {last_frame}" if last_frame else "", f"({where})" if where else "") if b]
    return " ".join(bits)[:300] or path.name


def reports() -> list[Path]:
    try:
        return sorted(CRASH_DIR.glob("crash-*.txt"))
    except Exception:
        return []


def _seen() -> set[str]:
    try:
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def unseen() -> list[Path]:
    """Reports the person hasn't been told about yet, oldest first."""
    seen = _seen()
    return [p for p in reports() if p.name not in seen]


def mark_seen(paths) -> None:
    try:
        seen = _seen() | {Path(p).name for p in paths}
        names = {p.name for p in reports()}
        SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        SEEN_FILE.write_text(json.dumps(sorted(seen & names)), encoding="utf-8")
    except Exception:
        pass


def _fatal_note() -> str:
    """Text faulthandler left from a hard crash last run, or ''."""
    try:
        if FATAL_FILE.exists() and FATAL_FILE.stat().st_size > 0:
            return FATAL_FILE.read_text(encoding="utf-8", errors="replace")[-6000:]
    except Exception:
        pass
    return ""


# ── Hooks ────────────────────────────────────────────────────────────────────

def _excepthook(exc_type, exc, tb):
    if issubclass(exc_type, KeyboardInterrupt):
        return sys.__excepthook__(exc_type, exc, tb)
    record(exc, "main thread", tb)
    try:
        sys.__excepthook__(exc_type, exc, tb)
    except Exception:
        pass


def _thread_hook(args):
    if args.exc_type is SystemExit:
        return
    name = getattr(args.thread, "name", "?")
    record(args.exc_value, f"thread '{name}'", args.exc_traceback)
    try:
        traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)
    except Exception:
        pass


def install() -> None:
    """Start logging to logs/ and catch every uncaught exception. Call once,
    as early as possible. Safe to call again; never raises."""
    global _installed, _fatal_handle
    if _installed:
        return
    _installed = True
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        return
    # A hard crash last time: faulthandler left its stacks. Turn them into a
    # normal report (so the next-start card covers it) before the file is reused.
    note = _fatal_note()
    if note:
        record(None, "hard crash (native code)", note="faulthandler output:\n" + note)
        try:
            FATAL_FILE.unlink()
        except Exception:
            pass
    try:
        _fatal_handle = open(FATAL_FILE, "w", encoding="utf-8")
        faulthandler.enable(file=_fatal_handle, all_threads=True)
    except Exception:
        pass
    if os.environ.get("JARVIS_NO_LOG_FILE") != "1":
        try:
            if not isinstance(sys.stdout, _Tee):
                sys.stdout = _Tee(sys.stdout, "stdout")
            if not isinstance(sys.stderr, _Tee):
                sys.stderr = _Tee(sys.stderr, "stderr")
        except Exception:
            pass
    sys.excepthook = _excepthook
    threading.excepthook = _thread_hook
    _write_log(f"\n{datetime.now():%Y-%m-%d %H:%M:%S} ── Jarvis starting (pid {os.getpid()}) ──\n")


def clean_exit() -> None:
    """A normal close: an empty fatal.log means 'no hard crash' next time."""
    try:
        faulthandler.disable()
        if _fatal_handle is not None:
            _fatal_handle.close()
        FATAL_FILE.unlink(missing_ok=True)
    except Exception:
        pass


# ── Keeping the engine alive ─────────────────────────────────────────────────

def supervise(start, *, name: str = "engine", on_crash=None, max_restarts: int = 5,
              window: float = 600.0, sleep=time.sleep) -> bool:
    """Run start(); if it raises, record it and run it again after a pause.

    The pause doubles each time (5 s, 10 s, 20 s … up to a minute). More than
    `max_restarts` crashes inside `window` seconds means something is
    persistently broken; then it stops and returns False rather than spinning.
    Returns True when start() returned normally. on_crash(path, summary_text,
    will_retry) is told about each crash (for a card on screen)."""
    crashes: list[float] = []
    delay = 5.0
    while True:
        try:
            start()
            return True
        except KeyboardInterrupt:
            return True
        except BaseException as e:      # noqa: BLE001 — the whole point
            if isinstance(e, SystemExit):
                return True
            path = record(e, name)
            now = time.monotonic()
            crashes = [t for t in crashes if now - t < window] + [now]
            retry = len(crashes) <= max_restarts
            print(f"[crash_guard] {name} crashed: {type(e).__name__}: {e}"
                  + (f" — restarting in {delay:.0f}s" if retry else " — too many crashes, giving up"))
            if on_crash is not None:
                try:
                    on_crash(path, summary(path) if path else f"{type(e).__name__}: {e}", retry)
                except Exception:
                    pass
            if not retry:
                return False
            sleep(delay)
            delay = min(delay * 2, 60.0)


# ── Showing it ───────────────────────────────────────────────────────────────

def announce(ui) -> None:
    """On start-up: tell the person, once, about crashes since they last looked."""
    try:
        new = unseen()
        if not new or ui is None:
            return
        newest = new[-1]
        text = newest.read_text(encoding="utf-8", errors="replace")
        count = f"{len(new)} crashes" if len(new) > 1 else "A crash"
        title = "Jarvis stopped unexpectedly last time"
        note = (f"{count} since you last looked. Newest: {summary(newest)}\n"
                f"Saved in {CRASH_DIR}. COPY and paste it into Claude Code to get it fixed.")
        shown = False
        if hasattr(ui, "show_editable"):
            try:
                ui.show_editable(title, [{"key": "report", "label": "Report", "value": text,
                                          "multiline": True}],
                                 [{"label": "OPEN FOLDER", "run": lambda _v: open_folder(),
                                   "close": False},
                                  {"label": "OK", "run": lambda _v: "", "primary": True,
                                   "close": True}],
                                 note=note, copy="report")
                shown = True
            except Exception:
                shown = False
        if not shown and hasattr(ui, "show_notice"):
            ui.show_notice(title, note, "warn")
        mark_seen(new)
    except Exception as e:
        print(f"[crash_guard] announce skipped: {e}")


def open_folder() -> str:
    try:
        CRASH_DIR.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(CRASH_DIR))        # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(CRASH_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(CRASH_DIR)])
        return "Opened."
    except Exception as e:
        return f"Couldn't open it: {e}"


def log_tail(n: int = 200) -> str:
    try:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return ""


def bundle() -> Path:
    """One file with everything worth sending: newest report, log tail, checklist."""
    parts = [f"Jarvis problem report — {datetime.now().isoformat(timespec='seconds')}", ""]
    rs = reports()
    parts += ["== Newest crash report ==", rs[-1].read_text(encoding="utf-8", errors="replace")
              if rs else "(no crash reports)", ""]
    parts += ["== Setup checklist ==", _doctor_text(), ""]
    parts += ["== Last 300 log lines ==", log_tail(300) or "(no log yet)", ""]
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / f"report-{datetime.now():%Y%m%d-%H%M%S}.txt"
    out.write_text("\n".join(parts), encoding="utf-8")
    return out


def _doctor_text() -> str:
    try:
        from core import doctor
        rows = doctor.run_checks(network=False)
        return "\n".join(f"[{r[0]}] {r[1]}: {r[2]}" for r in rows)
    except Exception as e:
        return f"(checklist unavailable: {e})"


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "show"
    if cmd == "list":
        rs = reports()
        if not rs:
            print("No crash reports.")
        for p in rs:
            print(f"{p.name}  {summary(p)}")
        return 0
    if cmd == "bundle":
        print(bundle())
        return 0
    rs = reports()
    if not rs:
        print(f"No crash reports in {CRASH_DIR}.")
        return 0
    print(rs[-1].read_text(encoding="utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
