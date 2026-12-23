"""
Self-tests for device sync between two computers, over a shared folder.

    python -m plugins._tests_device_sync

Two complete, separate Jarvis data folders take turns; nothing outside a
temporary folder is read or written.
"""
from __future__ import annotations

import json
import re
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
            "enabled": True, "method": "folder", "folder": str(shared), "passphrase": passphrase},
            "backup": {"folder": str(self.base / "backups")}}}))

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


def test_what_was_offered_travels_encrypted_or_not_at_all():
    from core import patterns
    mark = {"0123456789ab@1140": "offered"}
    for phrase in ("correct horse battery", ""):
        with pair(phrase) as (a, b, shared):
            with a.on():
                assert patterns.share(mark)
            a.sync(), b.sync()
            with b.on():
                assert patterns.shared() == (mark if phrase else {})
            for f in shared.rglob("*"):
                if f.is_file():
                    text = f.read_text(errors="replace")
                    assert "0123456789ab" not in text and "noticed_private" not in text, f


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


def everything_in(shared: Path) -> str:
    return "\n".join(f"{p.name}\n{p.read_text()}" for p in shared.rglob("*") if p.is_file())


def test_passphrase_leaves_nothing_readable():
    with pair("correct horse battery") as (a, b, shared):
        (shared / "handoff_old.json").write_text('{"device": "old", "at": 1, "turns": ["User: my exam"]}')
        a.sync()
        text = everything_in(shared)
        for private in ("Mina", "Sam", "user_name", "gym", KEY, "my exam"):
            # As a word: the sealed text is long enough to hold any three letters by chance.
            assert not re.search(rf"\b{re.escape(private)}\b", text), private
        with a.on():
            cm.save_assistant_config("JARVIS", "Samira")
        a.sync(), b.sync()
        assert b.setting("user_name") == "Samira"
        assert "(0 from other devices, 0 sent)" in a.sync(), "it settles"


def test_readable_settings_from_an_older_jarvis_are_taken_in():
    with pair("correct horse battery") as (a, b, shared):
        # as Mark XCVI and before left it: settings readable, and agreed as such on both sides
        for pc in (a, b):
            snap = pc.base / "config" / "device_sync_base.json"
            data = json.loads(snap.read_text())
            name = ds._k(("user_name",))
            data["settings"] = {name: data["secrets"].pop(name)}
            snap.write_text(json.dumps(data))
        opened, salt = ds.decrypt_secrets((shared / "secrets.enc").read_text(), "correct horse battery")
        opened.pop(name)
        (shared / "secrets.enc").write_text(ds.encrypt_secrets(opened, "correct horse battery", salt))
        (shared / "settings.json").write_text(json.dumps({name: "Samuel"}))      # changed elsewhere
        for pc in (a, b):
            assert "in sync" in pc.sync()
            assert pc.setting("user_name") == "Samuel" and pc.setting("gemini_api_key") == KEY
        assert "Samuel" not in everything_in(shared)


def test_no_encryption_means_no_sync_at_all():
    with pair("correct horse battery") as (a, _, shared):
        before = everything_in(shared)
        a.learn(secret="plans")
        with mock.patch.object(ds.vault, "available", lambda: False):
            assert "cannot encrypt" in a.sync()
        assert everything_in(shared) == before
        (shared / "secrets.enc").write_text('{"half')
        assert "trying again" in a.sync() and "plans" not in everything_in(shared)


def test_wrong_or_missing_passphrase_changes_nothing():
    with pair("correct horse battery") as (a, _, shared):
        before = everything_in(shared)
        for other in ("", "another passphrase"):
            c = PC(a.base.parent, f"c{len(other)}", shared, other)
            c.learn(pet="cat")
            assert "Nothing was changed" in c.sync()
            assert everything_in(shared) == before and c.notes() == {"pet": "cat"}


def test_git_history_names_nobody():
    from core import gitsync
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        remote = root / "remote.git"
        gitsync._run(["init", "--bare", "--quiet", str(remote)], None)
        (root / "gitconfig").write_text("[user]\n\tname = Real Name\n\temail = me@example.edu\n")
        home = {"GIT_CONFIG_GLOBAL": str(root / "gitconfig"), "GIT_AUTHOR_EMAIL": "me@example.edu"}
        a = PC(root, "a", root / "clone", "correct horse battery")
        a.learn(sister="Mina")
        with a.on():
            cm.save_plugin_config("device_sync", {"method": "git", "remote": str(remote), "branch": "data"})
        with mock.patch.dict(os.environ, home), mock.patch.object(ds.platform, "node", lambda: "SAMS-LAPTOP"):
            assert "in sync" in a.sync()
            import jarvis_sync
            with a.on(), mock.patch("builtins.print"):
                from core import single
                with mock.patch.object(single, "running", lambda: True):
                    assert jarvis_sync.scrub_history(yes=True) == 1       # its next round would undo it
                with mock.patch.object(gitsync.DataRepo, "remote_commits", lambda self: 7):
                    assert jarvis_sync.scrub_history(yes=True) == 1       # never "Done" on a kept history
                    assert len(list((a.base / "backups").glob("jarvis-history-*.enc"))) == 1
                before = gitsync._run(["rev-list", "--all"], remote).stdout
                from memory import backups
                with mock.patch.object(backups.vault, "open_", side_effect=backups.vault.WrongPassphrase):
                    a.sync()
                    assert jarvis_sync.scrub_history(yes=True) == 1       # a backup that doesn't open: stop
                with mock.patch.object(gitsync.DataRepo, "unbundle", lambda *_: ("0" * 40, 1)):
                    assert jarvis_sync.scrub_history(yes=True) == 1       # nor one with another history in it
                with mock.patch.object(backups, "folder", side_effect=OSError("disk full")):
                    assert jarvis_sync.scrub_history(yes=True) == 1
                assert gitsync._run(["rev-list", "--all"], remote).stdout == before
                assert jarvis_sync.scrub_history(yes=True) == 0
            assert gitsync._run(["rev-list", "--count", "data"], remote).stdout.strip() == "1"
            log = gitsync._run(["log", "--all", "-p", "--format=%an %ae %cn %ce %B"], remote).stdout
        assert "jarvis@localhost" in log
        for private in ("example.edu", "Real Name", "SAMS-LAPTOP", "Mina"):
            assert private not in log, private


def test_public_repository_needs_a_passphrase():
    from core import gitsync
    with pair() as (a, _, _s):
        with a.on():
            cm.save_plugin_config("device_sync", {"method": "git", "remote": "https://github.com/x/y.git"})
        with mock.patch.object(gitsync, "is_public_github", lambda url: True), \
             mock.patch.dict(ds._public, clear=True):
            assert "public" in a.sync()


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
