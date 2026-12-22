"""
Self-tests for device sync between two computers, over a shared folder.

    python -m plugins._tests_device_sync

Two complete, separate Jarvis data folders take turns; nothing outside a
temporary folder is read or written.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

os.environ["JARVIS_SYNC_NO_THREAD"] = "1"

from memory import config_manager as cm  # noqa: E402
from memory import memory_manager as mm  # noqa: E402
from plugins import device_sync as ds  # noqa: E402

KEY = "AIza-test-key-0123456789"


class PC:
    def __init__(self, root: Path, name: str, shared: Path, passphrase: str = ""):
        self.base = root / name
        (self.base / "memory").mkdir(parents=True)
        (self.base / "config").mkdir()
        self.memory = self.base / "memory" / "long_term.json"
        self.config = self.base / "config" / "api_keys.json"
        self.config.write_text(json.dumps({"plugin_config": {"device_sync": {
            "enabled": True, "method": "folder", "folder": str(shared), "passphrase": passphrase}}}))

    @contextmanager
    def on(self):
        with mock.patch.multiple(mm, MEMORY_PATH=self.memory), \
             mock.patch.multiple(cm, CONFIG_FILE=self.config, CONFIG_DIR=self.base / "config"), \
             mock.patch.multiple(ds, BASE_DIR=self.base, CONFIG_DIR=self.base / "config",
                                 SNAPSHOT_FILE=self.base / "config" / "device_sync_base.json"):
            yield

    def sync(self) -> str:
        with self.on():
            return ds.sync_once()

    def learn(self, **facts):
        with self.on():
            mm.update_memory({"notes": {k: {"value": v} for k, v in facts.items()}})

    def notes(self) -> dict:
        with self.on():
            return {k: v["value"] for k, v in mm.load_memory()["notes"].items()}

    def setting(self, key):
        return json.loads(self.config.read_text()).get(key)


@contextmanager
def pair(passphrase=""):
    """Two PCs that have already agreed on two facts, a setting and (sealed) a key."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        a, b = (PC(root, n, root / "shared", passphrase) for n in "ab")
        a.learn(sister="Mina", team="blue")
        with a.on():
            cm.save_assistant_config("JARVIS", "Sam")
            cm.save_api_keys(KEY)
        (a.base / "memory" / "places.json").write_text('{"gym": "x"}')
        for pc in (a, b, a):
            assert "in sync" in pc.sync()
        assert b.notes() == {"sister": "Mina", "team": "blue"} and b.setting("user_name") == "Sam"
        yield a, b, root / "shared"


def both_keep_everything(a, b):
    for pc in (a, b, a, b):
        pc.sync()
    for pc in (a, b):
        assert {"sister", "team"} <= set(pc.notes()), pc.notes()


def test_forgetting_one_fact_travels():
    with pair() as (a, b, _):
        with a.on():
            mm.forget("team")
        a.sync(), b.sync()
        assert b.notes() == {"sister": "Mina"}


def test_half_written_memory_is_restored():
    with pair() as (a, b, _):
        a.memory.write_text(a.memory.read_text()[:40])
        a.learn(pet="cat")
        both_keep_everything(a, b)
        assert b.notes()["pet"] == "cat" and list(a.memory.parent.glob("*broken*"))
        with a.on():
            assert not mm.recovered()


def test_missing_memory_is_not_a_deletion():
    with pair() as (a, b, _):
        a.memory.unlink()
        both_keep_everything(a, b)


def test_missing_settings_and_keys_come_back():
    with pair("correct horse battery") as (a, b, _):
        assert b.setting("gemini_api_key") == KEY
        mine = json.loads(a.config.read_text())
        a.config.write_text(json.dumps({"plugin_config": mine["plugin_config"]}))
        a.config.with_name(f"api_keys.json.broken-{2 ** 33}").write_text("{")
        for pc in (a, b):
            pc.sync()
            assert pc.setting("user_name") == "Sam" and pc.setting("gemini_api_key") == KEY


def test_shared_copy_losing_files_deletes_nothing():
    for victim in ("secrets.enc", "settings.json"):
        with pair("correct horse battery") as (a, b, shared):
            (shared / victim).unlink()
            for pc in (b, a):
                pc.sync()
                assert pc.setting("gemini_api_key") == KEY and pc.setting("user_name") == "Sam", victim


def test_half_synced_settings_wait():
    with pair() as (a, _, shared):
        (shared / "settings.json").write_text('{"half')
        assert "trying again" in a.sync() and a.setting("user_name") == "Sam"


def test_locked_file_is_not_a_deleted_file():
    with pair() as (a, b, _):
        real = Path.read_text

        def locked(self, *args, **kw):
            if self.name == "places.json" and self.parent.parent == a.base:
                raise PermissionError(13, "in use")
            return real(self, *args, **kw)
        with mock.patch.object(Path, "read_text", locked):
            assert "in use" in a.sync()
        a.sync(), b.sync()
        assert (b.base / "memory" / "places.json").exists()


def test_facts_saved_during_a_round_survive():
    with pair() as (a, _, _s):
        stop = threading.Event()
        saved = []
        with a.on():
            def talk():
                while not stop.is_set() and len(saved) < 400:
                    mm.update_memory({"notes": {f"n{len(saved)}": {"value": "x"}}})
                    saved.append(1)
            t = threading.Thread(target=talk)
            t.start()
            for _ in range(5):
                ds.sync_once()
            stop.set()
            t.join()
            have = mm.load_memory()["notes"]
        missing = [i for i in range(len(saved)) if f"n{i}" not in have]
        assert saved and not missing, missing[:5]


def test_full_memory_drops_bookkeeping_first():
    old, new = "2026-01-01", "2026-12-01"
    memory = {"identity": {"name": {"value": "Sam", "updated": old}},
              "episodes": {f"d{i}": {"value": "z" * 700, "updated": new} for i in range(320)}}
    with mock.patch("builtins.print"):
        mm._trim_to_limit(memory)
    assert memory["identity"].get("name") and len(memory["episodes"]) < 320


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
