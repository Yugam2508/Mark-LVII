"""
Self-test for core/crash_guard.py.

    python -m core._crash_tests

Points the log folder at a temp directory; no network, no window.
"""
from __future__ import annotations

import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import crash_guard as cg  # noqa: E402

_ok = _fail = 0


def check(name: str, cond, detail: str = "") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


def _point_at(tmp: Path) -> None:
    cg.LOG_DIR = tmp
    cg.CRASH_DIR = tmp / "crashes"
    cg.LOG_FILE = tmp / "jarvis.log"
    cg.FATAL_FILE = tmp / "fatal.log"
    cg.SEEN_FILE = tmp / "crashes" / ".seen.json"
    cg._log_handle = None
    cg._tail.clear()


def test_report_and_summary(tmp: Path) -> None:
    print("\n[1] A crash leaves a report that names the cause")
    cg._tail.extend(["[JARVIS] Connecting...", "[Plugins] loaded"])
    try:
        {}["missing_key"]
    except KeyError as e:
        path = cg.record(e, "thread 'test'")
    check("report written", path is not None and path.exists())
    text = path.read_text(encoding="utf-8")
    check("traceback in report", "KeyError" in text and "missing_key" in text)
    check("log tail in report", "[Plugins] loaded" in text)
    check("where in report", "thread 'test'" in text)
    s = cg.summary(path)
    check("summary names the error", "KeyError" in s, s)
    check("summary names the file", "_crash_tests.py" in s, s)


def test_unseen_and_prune(tmp: Path) -> None:
    print("\n[2] Each crash is announced once; old reports are pruned")
    new = cg.unseen()
    check("new report is unseen", len(new) == 1, str(new))
    cg.mark_seen(new)
    check("then it is seen", cg.unseen() == [])
    for i in range(cg.KEEP_REPORTS + 5):
        cg.record(RuntimeError(f"boom {i}"), "loop")
    check("pruned to the limit", len(cg.reports()) == cg.KEEP_REPORTS, str(len(cg.reports())))


class _FakeUI:
    def __init__(self):
        self.cards = []

    def show_editable(self, title, fields, actions, note="", copy=""):
        self.cards.append((title, fields, note, copy))


def test_announce(tmp: Path) -> None:
    print("\n[3] The next start shows one card with a COPY button")
    cg.record(ValueError("bad"), "engine")
    ui = _FakeUI()
    cg.announce(ui)
    check("one card", len(ui.cards) == 1, str(ui.cards))
    title, fields, note, copy = ui.cards[0]
    check("card has the report to copy", copy == "report" and "ValueError" in fields[0]["value"])
    cg.announce(ui)
    check("not shown twice", len(ui.cards) == 1)
    cg.announce(None)          # no window: must not raise
    check("no ui is fine", True)


def test_supervise() -> None:
    print("\n[4] The engine is restarted after a crash, and given up on when it keeps crashing")
    calls = {"n": 0}
    told = []

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("first runs fail")

    sleeps = []
    ok = cg.supervise(flaky, on_crash=lambda p, t, r: told.append(r), sleep=sleeps.append)
    check("came back after two crashes", ok and calls["n"] == 3)
    check("backed off 5s then 10s", sleeps == [5.0, 10.0], str(sleeps))
    check("told twice, both retrying", told == [True, True], str(told))

    def always():
        raise RuntimeError("always")

    told.clear()
    ok = cg.supervise(always, max_restarts=2, on_crash=lambda p, t, r: told.append(r),
                      sleep=lambda s: None)
    check("gives up", ok is False)
    check("last notice says it gave up", told and told[-1] is False, str(told))
    check("normal return is True", cg.supervise(lambda: None) is True)


def test_tee(tmp: Path) -> None:
    print("\n[5] Console output also reaches the log file, even with no console")
    tee = cg._Tee(None, "stdout")              # pythonw: no console at all
    tee.write("hello from pythonw\npart")
    tee.write("ial line\n")
    tee.flush()
    log = cg.LOG_FILE.read_text(encoding="utf-8")
    check("lines logged", "hello from pythonw" in log and "partial line" in log, log[-200:])
    check("tail kept for reports", "partial line" in list(cg._tail))
    old_max = cg.MAX_LOG_BYTES
    cg.MAX_LOG_BYTES = 200
    for i in range(30):
        tee.write(f"line {i} " + "x" * 40 + "\n")
    cg.MAX_LOG_BYTES = old_max
    check("log rotated", (tmp / "jarvis.1.log").exists())


def test_thread_hook(tmp: Path) -> None:
    print("\n[6] An exception on a worker thread is recorded")
    before = len(cg.reports())
    old_hook = threading.excepthook
    threading.excepthook = cg._thread_hook
    import io
    old_err, sys.stderr = sys.stderr, io.StringIO()
    try:
        t = threading.Thread(target=lambda: 1 / 0, name="worker-x")
        t.start()
        t.join()
    finally:
        threading.excepthook = old_hook
        sys.stderr = old_err
    rs = cg.reports()
    check("report from the thread", len(rs) >= min(before + 1, cg.KEEP_REPORTS)
          and "worker-x" in rs[-1].read_text(encoding="utf-8"))


def test_fatal_note(tmp: Path) -> None:
    print("\n[7] A hard crash's faulthandler dump becomes a report on the next start")
    cg.FATAL_FILE.write_text("Fatal Python error: Segmentation fault\n  File \"x.py\", line 1",
                             encoding="utf-8")
    check("fatal note read", "Segmentation fault" in cg._fatal_note())


def test_bundle(tmp: Path) -> None:
    print("\n[8] bundle() writes one file to send")
    out = cg.bundle()
    text = out.read_text(encoding="utf-8")
    check("bundle has the sections", "Newest crash report" in text and "Last 300 log lines" in text)


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        _point_at(tmp)
        test_report_and_summary(tmp)
        test_unseen_and_prune(tmp)
        test_announce(tmp)
        test_supervise()
        test_tee(tmp)
        test_thread_hook(tmp)
        test_fatal_note(tmp)
        test_bundle(tmp)
        try:
            if cg._log_handle is not None:
                cg._log_handle.close()
        except Exception:
            pass
        cg._log_handle = None
    print(f"\n{_ok} passed, {_fail} failed")
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
