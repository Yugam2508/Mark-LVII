"""
Self-test for "a new PC finds your other copies": core/doctor.py data_sources(), memory_is_fresh() and the
Device sync line of the setup checklist, plus the first Get-started step that points to it.

    python -m core._data_sources_tests

Temp folders only; no network, no window.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import types
from pathlib import Path

os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import doctor  # noqa: E402

_ok = _fail = 0


def check(name: str, cond, detail="") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


def _tree(path: Path) -> list[str]:
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def test_sources() -> None:
    home = Path(tempfile.mkdtemp())
    od = Path(tempfile.mkdtemp())
    saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "OneDrive", "OneDriveConsumer", "OneDriveCommercial")}
    try:
        os.environ.update(HOME=str(home), USERPROFILE=str(home), OneDrive=str(od))
        os.environ.pop("OneDriveConsumer", None)
        os.environ.pop("OneDriveCommercial", None)
        doctor._config = lambda: {}

        before = _tree(od) + _tree(home)
        s = doctor.data_sources()
        check("nothing around: no backups, no sync folder", s == {"backups": [], "sync_folder": None}, s)
        check("looking creates no folders", _tree(od) + _tree(home) == before)

        b = od / "JARVIS Backups"
        b.mkdir()
        old, new = b / "jarvis-backup-2026-12-01-100000-000.zip", b / "jarvis-backup-2026-12-20-100000-000.zip"
        old.write_bytes(b"x")
        new.write_bytes(b"x")
        os.utime(old, (time.time() - 5000, time.time() - 5000))
        (b / "notes.zip").write_bytes(b"x")
        (home / "JARVIS Backups").mkdir()
        also = home / "JARVIS Backups" / "jarvis-backup-2026-11-30-100000-000.zip"
        also.write_bytes(b"x")
        os.utime(also, (time.time() - 9000, time.time() - 9000))
        s = doctor.data_sources()
        names = [p.name for p in s["backups"]]
        check("finds backups in OneDrive and the home folder, newest first, ignores other zips",
              names == [new.name, old.name, also.name], names)

        (od / "JARVIS Sync").mkdir()
        check("an empty sync folder doesn't count", doctor.data_sources()["sync_folder"] is None)
        (od / "JARVIS Sync" / "long_term.json").write_text("{}")
        check("a sync folder with files does", doctor.data_sources()["sync_folder"] == od / "JARVIS Sync")

        own = Path(tempfile.mkdtemp())
        mine = own / "jarvis-backup-2026-12-21-100000-000.zip"
        mine.write_bytes(b"x")
        doctor._config = lambda: {"plugin_config": {"backup": {"folder": str(own)}}}
        check("a backup folder chosen in settings is searched too",
              mine in doctor.data_sources()["backups"])
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_fresh() -> None:
    from memory import memory_manager as mm
    real = mm.load_memory
    try:
        mm.load_memory = lambda: {"identity": {}, "notes": {}}
        check("empty memory is fresh", doctor.memory_is_fresh())
        mm.load_memory = lambda: {"identity": {"name": {"value": "Yugam"}}, "notes": {"a": 1, "b": 2}}
        check("a few facts is not fresh", not doctor.memory_is_fresh())

        def boom():
            raise OSError("locked")
        mm.load_memory = boom
        check("an unreadable memory is not called fresh (it must never invite an overwrite)",
              not doctor.memory_is_fresh())
    finally:
        mm.load_memory = real


def test_checklist_line() -> None:
    od = Path(tempfile.mkdtemp())
    saved = os.environ.get("OneDrive")
    os.environ["OneDrive"] = str(od)
    real_fresh, real_src, real_cfg = doctor.memory_is_fresh, doctor.data_sources, doctor._config
    try:
        doctor._config = lambda: {"plugin_config": {"device_sync": {"enabled": True}}}
        doctor.memory_is_fresh = lambda: True
        st, detail, fix = doctor._sync()
        check("sync on: ok, even on a fresh PC", st == doctor.OK and "sync is on" in detail, detail)

        doctor._config = lambda: {}
        newest = Path("jarvis-backup-2026-12-20-100000-000.zip")
        doctor.data_sources = lambda: {"backups": [newest, Path("older.zip")], "sync_folder": None}
        st, detail, fix = doctor._sync()
        check("fresh PC with backups: says how many, which is newest, and how to restore",
              st == doctor.TODO and "2 backup" in detail and newest.name in detail and "restore Jarvis" in fix,
              (detail, fix))

        doctor.data_sources = lambda: {"backups": [newest], "sync_folder": Path("JARVIS Sync")}
        st, detail, fix = doctor._sync()
        check("a sync folder wins over backups (it is live, a backup is a day old)",
              "sync folder" in detail and "Device sync" in fix, (detail, fix))

        doctor.data_sources = lambda: {"backups": [], "sync_folder": None}
        st, detail, fix = doctor._sync()
        check("fresh PC with nothing visible: says so and says what to run on the other PC",
              "no copy" in detail and "jarvis_sync.py connect" in fix, (detail, fix))

        doctor.memory_is_fresh = lambda: False
        st, detail, fix = doctor._sync()
        check("a PC that already knows you gets the ordinary suggestion",
              st == doctor.TODO and "doesn't share memory" in detail, detail)
    finally:
        doctor.memory_is_fresh, doctor.data_sources, doctor._config = real_fresh, real_src, real_cfg
        if saved is None:
            os.environ.pop("OneDrive", None)
        else:
            os.environ["OneDrive"] = saved


def test_welcome_step() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from gui.window import MainWindow
    except Exception as e:                                   # no Qt on this machine: not a failure
        print(f"  SKIP  welcome step ({e!r})")
        return
    called = []
    stub = types.SimpleNamespace(_run_checklist=lambda: None, _open_join=lambda: called.append("join"))
    stub._welcome_base_steps = lambda g: MainWindow._welcome_base_steps(stub, g)
    real = doctor.memory_is_fresh
    try:
        doctor.memory_is_fresh = lambda: True
        steps = MainWindow._welcome_steps(stub)
        check("a fresh PC's tour starts with bringing your memory over", steps[0][0] == "memory", [s[0] for s in steps])
        steps[0][3]()
        check("its button asks for the sync passphrase", called == ["join"], called)
        doctor.memory_is_fresh = lambda: False
        steps = MainWindow._welcome_steps(stub)
        check("a PC that knows you gets the usual tour", "memory" not in [s[0] for s in steps] and steps[0][0] == "audio",
              [s[0] for s in steps])
    finally:
        doctor.memory_is_fresh = real


if __name__ == "__main__":
    test_sources()
    test_fresh()
    test_checklist_line()
    test_welcome_step()
    print(f"\n{_ok} passed, {_fail} failed")
    sys.exit(1 if _fail else 0)
