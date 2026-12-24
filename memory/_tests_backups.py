"""Backups that open, going back to a day, and a memory that survives damage and bulk changes.

    python -m memory._tests_backups

Whole pretend computers in a temporary folder; nothing outside it is read or written.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import time
import traceback
import zipfile
from contextlib import contextmanager
from unittest import mock

os.environ["JARVIS_SYNC_NO_THREAD"] = os.environ["JARVIS_NO_BACKGROUND"] = "1"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core import confirm, transcript  # noqa: E402
from memory import backups as bk, config_manager as cm, memory_manager as mm, recall, semantic  # noqa: E402
from plugins import backup, device_sync as ds  # noqa: E402
from plugins._tests_device_sync import KEY, PC, pair  # noqa: E402

semantic.engine = lambda: semantic._BUILTIN
semantic.warm = lambda: None
PHRASE = "correct horse battery"


@contextmanager
def one(passphrase=PHRASE):
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        pc = PC(root, "a", root / "shared", passphrase)
        with pc.on(), mock.patch.object(transcript, "DIR", pc.base / "memory" / "conversations"):
            yield pc


def facts(**kv):
    mm.update_memory({"notes": {k: {"value": v} for k, v in kv.items()}})


def notes():
    return {k: v["value"] for k, v in mm.load_memory()["notes"].items()}


def dated(path, when: str):
    """The same backup, as if made then."""
    new = path.with_name(path.name.replace(bk.made(path).strftime("%Y-%m-%d-%H%M%S"), when))
    os.replace(path, new)
    return new


def text_of(path):
    raw = path.read_bytes()
    if path.suffix == ".enc":
        return raw.decode()
    with zipfile.ZipFile(path) as z:
        return "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def test_encrypted_and_opened_again():
    with one() as pc:
        facts(sister="Mina")
        cm.save_api_keys(KEY)
        transcript.DIR.mkdir()
        (transcript.DIR / "2026-12-01.md").write_text("10:00  You: hello Mina\n")
        p = bk.make()
        assert p.suffix == ".enc" and p.parent == pc.base / "backups"
        assert not any(w in text_of(p) for w in ("Mina", KEY, PHRASE))
        got = bk.contents(bk.read(p))
        assert KEY.encode() in got["config/api_keys.json"] and "memory/conversations/2026-12-01.md" in got
        assert bk.memory_in(p)["notes"]["sister"]["value"] == "Mina"
        with mock.patch.object(bk.vault, "available", lambda: False):
            try:
                bk.make()
                raise AssertionError("wrote a readable backup although there is a passphrase")
            except RuntimeError as e:
                assert "encrypt" in str(e)
        assert len(bk.backups()) == 1


def test_the_google_sign_in_and_prices_from_email_stay_on_this_pc():
    with one() as pc:
        facts(sister="Mina")
        assert mm.MEMORY_PATH.is_relative_to(pc.base) and cm.CONFIG_DIR.is_relative_to(pc.base)
        private = {"config/token_google.json", "memory/bills.json", "memory/deliveries.json"}
        for name in private:
            (pc.base / name).write_text('{"x": 1}', encoding="utf-8")
        got = set(bk.contents(bk.read(bk.make())))
        assert "memory/long_term.json" in got and not got & private, got


def test_readable_ones_hide_the_passphrase_and_are_sealed_later():
    with one("") as pc:
        facts(sister="Mina")
        cm.save_api_keys(KEY)
        cfg = json.loads(pc.config.read_text())
        cfg["plugin_config"]["device_sync"]["passphrase"] = PHRASE
        cfg["plugin_config"]["phone_link"] = {"command_topic": "jarvis-cmd-abc"}
        pc.config.write_text(json.dumps(cfg))
        with mock.patch.object(bk, "passphrase", lambda: ""):
            p = bk.make()
        assert p.suffix == ".zip" and "Mina" in text_of(p)
        assert not any(w in text_of(p) for w in (KEY, PHRASE, "jarvis-cmd-abc"))
        assert bk.seal_readable() == 1 and not p.exists()
        (q,) = bk.backups()
        assert q.suffix == ".enc" and bk.memory_in(q)["notes"]["sister"]["value"] == "Mina" and bk.made(q) == bk.made(p)


def test_a_readable_one_stays_when_its_copy_does_not_open():
    with one() as pc:
        facts(sister="Mina")
        with mock.patch.object(bk, "passphrase", lambda: ""):
            p = bk.make()
        with mock.patch.object(bk, "read", lambda *a: b"other"):
            assert bk.seal_readable() == 0
        assert p.exists()


def test_a_backup_that_reads_back_wrong_is_an_error():
    with one():
        facts(sister="Mina")
        real = bk._write
        with mock.patch.object(bk, "_write", lambda p, data: real(p, data[:-90] if p.suffix == ".enc" else data)):
            try:
                bk.make()
                raise AssertionError("said a damaged backup is fine")
            except RuntimeError as e:
                assert "opened again" in str(e)
        assert bk.backups() == []


def test_check_finds_the_damaged_one_and_old_passphrases_still_open():
    with one() as pc:
        facts(sister="Mina")
        first, second = dated(bk.make(), "2026-12-01-100000"), bk.make()
        second.write_bytes(second.read_bytes()[:-200])
        cm.save_plugin_config("device_sync", {"passphrase": "a new passphrase"})
        third = bk.make()
        got = bk.check()
        assert got["checked"] == 3 and list(got["bad"]) == [second.name], got
        assert bk.pick(str(dt.date.today()) + " 23:59")[0] == third
        third.unlink()
        assert bk.pick("today")[0] == first and bk.health()[0] == "bad"      # past the damaged one
        assert bk.check(everything=False)["checked"] == 0


def test_thinning():
    today = dt.date(2026, 12, 23)
    paths = []
    for age in range(400, -1, -1):
        day = today - dt.timedelta(days=age)
        paths += [pathlib.Path(f"jarvis-backup-{day}-{h:02}0000-000-a.enc") for h in ((9, 21) if age else range(0, 24, 2))]
    left = [p for p in paths if p not in bk.to_drop(paths, today)]
    ages = [(today - bk.made(p).date()).days for p in left]
    assert sum(a < 14 for a in ages) == 13 * 2 + 5, ages
    assert 7 <= sum(14 <= a < 70 for a in ages) <= 10 and 5 <= sum(a >= 70 for a in ages) <= 7 and max(ages) < 260, ages
    assert left == [p for p in left if p not in bk.to_drop(left, today)]          # settled
    old = [pathlib.Path("jarvis-backup-2020-01-01-100000-000-a.enc")]
    assert bk.to_drop(old, today) == []                                          # never the last one
    bad = {left[-1].name}
    assert left[-2] not in bk.to_drop(left, today, bad)


def test_only_thins_its_own():
    with one():
        facts(a="1")
        p = bk.make()
        other = p.with_name("jarvis-backup-2020-01-01-100000-000-desktop.enc")
        mine = p.with_name(f"jarvis-backup-2020-01-01-100000-000-{bk._me()}.enc")
        for q in (other, mine):
            q.write_bytes(p.read_bytes())
        bk.make()
        assert other.exists() and not mine.exists() and p.exists()


def test_which_day():
    now = dt.datetime(2026, 12, 23, 10, 0)        # a Wednesday
    want = {"monday": "2026-12-21 23:59", "Wednesday": "2026-12-16 23:59", "yesterday": "2026-12-22 23:59",
            "the day before yesterday": "2026-12-21 23:59", "3 days ago": "2026-12-20 23:59", "a week ago": "2026-12-16 23:59",
            "2026-12-20": "2026-12-20 23:59", "2026-12-20 09:05": "2026-12-20 09:05", "today": "2026-12-23 23:59"}
    for text, day in want.items():
        assert f"{bk.moment(text, now):%Y-%m-%d %H:%M}" == day, text
    assert bk.moment("before", now) is None and bk.moment("2026-13-45", now) is None and bk.moment("", now) is None


def test_put_my_memory_back():
    with one():
        facts(sister="Mina", team="blue", secret_club="chess on Fridays", pet="cat")
        mm.update_memory({"identity": {"city": "Singapore"}})
        monday = dated(bk.make(), "2026-12-21-100000")
        recall.forget("chess", include_conversations=False)
        facts(team="red", new="learnt later", pet="cat")
        mm.forget("sister")
        shown, said = [], []
        confirm.bind(lambda t, d: shown.append((t, d)), lambda: None)
        before = mm.load_memory()
        said = backup.run({"action": "restore", "day": "2026-12-21"})
        assert "CONFIRMATION_PENDING" in said and "bring back 1, change 1 back and remove 1" in said, said
        title, detail = shown[-1]
        for part in ("Monday 21 December", "sister: Mina", "red → blue", "new: learnt later", "stay forgotten"):
            assert part.lower() in detail.lower(), (part, detail)
        assert mm.load_memory() == before                       # nothing before the yes
        facts(meanwhile="said while the question was open")
        confirm.resolve(True)
        wait(lambda: "sister" in notes())
        assert notes() == {"sister": "Mina", "team": "blue", "pet": "cat", "meanwhile": "said while the question was open"}
        assert mm.load_memory()["identity"]["city"]["value"] == "Singapore"
        # ...and a restore can itself be undone
        path, data = bk.pick("before")
        bk.apply(bk.plan(json.loads(data[bk.MEMORY_ARC])))
        assert notes()["team"] == "red" and "sister" not in notes() and "new" in notes()
        assert monday.exists()


def wait(cond):
    end = time.time() + 10
    while not cond():
        assert time.time() < end
        time.sleep(0.05)
    time.sleep(0.2)


def test_no_means_no_and_nothing_to_do_is_said():
    with one():
        facts(sister="Mina")
        bk.make()
        assert "already matches" in backup.run({"action": "restore"}) or bk.count(mm.load_memory()) < 3
        facts(a="1", b="2", c="3")
        bk.make()
        mm.forget("a")
        confirm.bind(lambda t, d: None, lambda: None)
        assert "PENDING" in backup.run({"action": "restore"})
        confirm.resolve(False)
        time.sleep(0.2)
        assert "a" not in notes()
        assert "oldest backup" in backup.run({"action": "restore", "day": "2020-01-01"})
        assert "which day" in backup.run({"action": "restore", "day": "whenever"})


def test_only_what_is_missing():
    with one():
        facts(sister="Mina", team="blue", pet="cat")
        old = bk.memory_in(bk.make())
        mm.forget("sister")
        facts(team="red", new="x")
        p = bk.plan(old, only_missing=True)
        assert [k for _, k, _ in p["back"]] == ["sister"] and not p["changed"] and not p["gone"]
        bk.apply(p)
        assert notes() == {"sister": "Mina", "team": "red", "pet": "cat", "new": "x"}


def test_a_restore_reaches_the_other_computer():
    with pair(PHRASE) as (a, b, _):
        with a.on():
            p = bk.make()
        with b.on():
            mm.forget("team")
            facts(sister="Nobody")
        b.sync(), a.sync()
        assert a.notes() == {"sister": "Nobody"}
        with a.on():
            assert bk.apply(bk.plan(bk.memory_in(p))) == 2
        for pc in (a, b, a, b):
            assert "in sync" in pc.sync()
            assert pc.notes() == {"sister": "Mina", "team": "blue"}, pc.notes()


def test_a_bulk_loss_from_another_device_is_kept_first():
    with pair(PHRASE) as (a, b, _):
        a.learn(**{f"f{i}": f"fact {i}" for i in range(12)})
        a.sync(), b.sync()
        with b.on():
            for i in range(12):
                mm.forget(f"f{i}")
        b.sync()
        with a.on(), mock.patch.object(bk, "make", side_effect=OSError("disk full")):
            assert "Nothing was changed" in ds.sync_once()
        assert len(a.notes()) == 14
        assert "12 facts were dropped" in a.sync() and len(a.notes()) == 2
        with a.on():
            path, data = bk.pick("before")
            bk.apply(bk.plan(json.loads(data[bk.MEMORY_ARC])))
        a.sync(), b.sync()
        assert len(a.notes()) == len(b.notes()) == 14


def test_a_big_loss_here_is_kept_first():
    with one():
        facts(**{f"f{i}": f"fact {i}" for i in range(12)})
        mm.set_before_save(backup._before_save)
        try:
            mm.forget("f0")
            assert bk.backups() == []                       # tidying up is not a disaster
            mm.save_memory(mm._empty_memory())
            assert len(bk.backups()) == 1 and len(bk.memory_in(bk.pick("before")[0])["notes"]) == 11
        finally:
            mm.set_before_save(None)


def damage(how, path):
    if how == "cut short":
        path.write_text(path.read_text()[: len(path.read_text()) // 2])
    elif how == "scrambled":
        blob = json.loads(path.read_text())
        mid = len(blob["data"]) // 2
        blob["data"] = blob["data"][:mid] + ("A" if blob["data"][mid] != "A" else "B") + blob["data"][mid + 1:]
        path.write_text(json.dumps(blob))
    else:
        path.write_bytes(b"\xff\x00\xfe")


def test_a_damaged_shared_copy_is_mended_without_losing_anything():
    for victim in ("long_term.enc", "secrets.enc", "files/places.json.enc", "settings.json"):
        for how in ("cut short", "scrambled", "not text"):
            if how == "scrambled" and not victim.endswith(".enc"):
                continue
            with pair(PHRASE) as (a, b, shared):
                b.learn(only_b="told b, and a hasn't heard")
                b.sync()
                damage(how, shared / victim)
                said = a.sync()
                assert "Nothing was changed" in said or "trying again" in said, said      # maybe still downloading
                ds._unreadable_since = {k: v - 3700 for k, v in ds._unreadable_since.items()}
                assert "mended" in a.sync(), (victim, how)
                for pc in (b, a, b):
                    assert "in sync" in pc.sync()
                for pc in (a, b):
                    assert pc.notes() == {"sister": "Mina", "team": "blue", "only_b": "told b, and a hasn't heard"}, (victim, how, pc.notes())
                    assert pc.setting("gemini_api_key") == KEY and pc.setting("user_name") == "Sam"
                    assert (pc.base / "memory" / "places.json").read_text() == '{"gym": "x"}'
                with a.on():
                    mm.forget("team")
                a.sync(), b.sync()
                assert "team" not in b.notes()                  # an ordinary deletion still is one


def test_git_mends_at_once_and_the_scrubbed_history_can_still_be_read():
    from core import gitsync
    import jarvis_sync
    with tempfile.TemporaryDirectory() as d, mock.patch.object(gitsync, "is_public_github", lambda url: None):
        root = pathlib.Path(d)
        remote = root / "remote.git"
        gitsync._run(["init", "--bare", "--quiet", str(remote)], None)
        a, b = (PC(root, n, root / f"clone_{n}") for n in "ab")
        for pc in (a, b):
            with pc.on():
                cm.save_plugin_config("device_sync", {"method": "git", "remote": str(remote), "branch": "data"})
        a.learn(old_flat="Elm Street 4")
        assert "in sync" in a.sync()                            # readable, as it was in November
        with a.on():
            mm.forget("old_flat")
        for pc in (a, b):
            with pc.on():
                cm.save_plugin_config("device_sync", {"passphrase": PHRASE})
            pc.learn(sister="Mina")
            assert "in sync" in pc.sync()
        b.learn(only_b="x")
        b.sync()
        damage("scrambled", root / "clone_b" / "long_term.enc")
        repo = gitsync.DataRepo(root / "clone_b", str(remote), "data")
        assert repo.commit("bad") and repo.push()
        assert "mended" in a.sync()
        b.sync(), a.sync()
        assert a.notes() == b.notes() == {"sister": "Mina", "only_b": "x"}, (a.notes(), b.notes())
        with a.on(), mock.patch("builtins.print"), mock.patch("core.single.running", lambda: False):
            with mock.patch("builtins.input", lambda *_: "no"):
                assert jarvis_sync.main(["scrub-history"]) == 1
            assert int(gitsync._run(["rev-list", "--count", "data"], remote).stdout) > 3
            commits = gitsync._run(["rev-list", "--reverse", "data"], remote).stdout.split()
            assert jarvis_sync.main(["scrub-history", "--yes"]) == 0
            url = "https://github.com/someone/Mark-LVII.git"
            with mock.patch.object(ds, "_remote", lambda: url):
                text = jarvis_sync._still_on_github(commits[0], commits[-1])
            assert "NOT GONE YET" in text and "/Mark-LVII/activity" in text and commits[0] in text and commits[-1] in text
            assert gitsync._run(["rev-list", "--count", "data"], remote).stdout.strip() == "1"
            kept = sorted((a.base / "backups").glob("jarvis-history-*.enc"))[-1]
            assert "Elm Street" not in kept.read_text()
            assert jarvis_sync.main(["open-backup", str(kept), str(root / "out")]) == 0
        assert "Elm Street 4" in gitsync._run(["log", "-p"], root / "out").stdout
        assert "in sync" in b.sync() and b.notes()["sister"] == "Mina"          # the other PC carries on


def test_a_mistyped_passphrase_mends_nothing():
    with pair(PHRASE) as (a, b, shared):
        def files():
            return {p: p.read_bytes() for p in shared.rglob("*") if p.is_file()}
        for broken in (False, True):
            if broken:
                damage("cut short", shared / "long_term.enc")
            before = files()
            with a.on():
                cm.save_plugin_config("device_sync", {"passphrase": "correct horse batery"})
            for _ in range(3):
                a.sync()
                ds._unreadable_since = {k: v - 3700 for k, v in ds._unreadable_since.items()}
            assert files() == before and a.notes() == {"sister": "Mina", "team": "blue"}


def test_a_new_passphrase_everywhere():
    from core import gitsync
    import jarvis_sync
    new = "seven quiet otters"
    for git in (False, True):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(gitsync, "is_public_github", lambda url: None), \
                mock.patch("core.single.running", lambda: False), mock.patch.object(ds, "_told_wrong", False):
            root = pathlib.Path(d)
            a, b = (PC(root, n, root / (f"clone_{n}" if git else "shared"), PHRASE) for n in "ab")
            if git:
                gitsync._run(["init", "--bare", "--quiet", str(root / "remote.git")], None)
                for pc in (a, b):
                    with pc.on():
                        cm.save_plugin_config("device_sync", {"method": "git", "remote": str(root / "remote.git"), "branch": "data"})
            with a.on():
                cm.save_api_keys(KEY)
                cm.save_plugin_config("phone_link", {"command_topic": "jarvis-cmd2-old", "alert_topic": "jarvis-alerts2-old"})
                mm.update_memory({"notes": {"sister": {"value": "Mina"}}})
                old_backup = bk.make()
                with mock.patch.object(bk, "passphrase", lambda: ""):
                    bk.make()                                        # and a readable one
            for pc in (a, b, a):
                assert "in sync" in pc.sync()
            b.learn(only_b="not synced yet")

            def change(pc, phrase, second=None):
                answers = iter([phrase, second or phrase])
                with pc.on(), mock.patch("builtins.print"), mock.patch.object(jarvis_sync.getpass, "getpass", lambda *_: next(answers)):
                    return jarvis_sync.main(["change-passphrase"])

            assert change(a, new, "seven quiet otter") == 1 and change(a, "short") == 1 and change(a, PHRASE) == 1
            # stopped half way: nothing has changed anywhere
            stop = mock.patch.object(gitsync.DataRepo, "push", lambda *a, **k: False) if git else \
                mock.patch.object(ds, "_rekeyed", side_effect=OSError("disk"))
            with stop:
                assert change(a, new) == 1
            assert "in sync" in b.sync() and "in sync" in a.sync()
            assert change(a, new) == 0
            shared = root / ("clone_a" if git else "shared")
            for p in [*shared.glob("*.enc"), *(shared / "files").glob("*.enc")]:
                bk.vault.open_text(p.read_text(), new)
            with a.on():
                assert all(p.suffix == ".enc" for p in bk.backups()) and old_backup in bk.backups()
                for p in bk.backups():
                    assert bk.memory_in(p, [new])["notes"]["sister"]["value"] == "Mina"
                assert bk._passphrases() == [new]
                topic = cm.get_plugin_config("phone_link")["command_topic"]
                assert topic.startswith("jarvis-cmd2-") and topic != "jarvis-cmd2-old"
            # the other computer: refused until it is told, nothing lost, a card says why
            b.learn(later="learnt while locked out")
            with mock.patch("core.addons.notice") as card:
                assert "Nothing was changed" in b.sync() and "Nothing was changed" in b.sync()
                assert [c.args[0] for c in card.call_args_list].count("New sync passphrase needed") == 1    # others may speak too
            assert change(b, "a wrong new passphrase") == 1
            assert change(b, new) == 0
            a.sync()
            assert a.notes() == b.notes() == {"sister": "Mina", "only_b": "not synced yet", "later": "learnt while locked out"}
            with b.on():
                assert cm.get_plugin_config("phone_link")["command_topic"] == topic
            assert b.setting("gemini_api_key") == KEY


def test_a_dead_pc():
    """Its backup, on a new computer: everything is back, and what belongs to the old one isn't."""
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        old, new = PC(root, "old", root / "s", PHRASE), PC(root, "new", root / "s2")
        with old.on(), mock.patch.object(transcript, "DIR", old.base / "memory" / "conversations"):
            facts(sister="Mina", team="blue", pet="cat")
            cm.save_api_keys(KEY)
            cm.save_assistant_config("JARVIS", "Sam")
            data = json.loads(old.config.read_text())
            data["input_device"] = 7
            old.config.write_text(json.dumps(data))
            (old.base / "memory" / "shopping.json").write_text('["milk"]')
            transcript.DIR.mkdir()
            (transcript.DIR / "2026-12-01.md").write_text("10:00  You: hello\n")
            with mock.patch.object(bk.platform, "node", lambda: "OLD-PC"):
                p = bk.make()
        shelf = new.base / "backups"
        shelf.mkdir()
        os.replace(p, shelf / p.name)
        import jarvis_sync
        with new.on(), mock.patch.object(transcript, "DIR", new.base / "memory" / "conversations"), \
                mock.patch("builtins.print"), mock.patch("core.single.running", lambda: False):
            try:
                bk.pick()
                raise AssertionError("opened without the passphrase")
            except LookupError as e:
                assert "passphrase" in str(e)
            with mock.patch.object(jarvis_sync.getpass, "getpass", lambda *_: "wrong one"):
                assert jarvis_sync.main(["restore", "--everything", "--yes"]) == 1
            with mock.patch.object(jarvis_sync.getpass, "getpass", lambda *_: PHRASE):
                assert jarvis_sync.main(["restore", "--everything", "--yes"]) == 0
                assert jarvis_sync.main(["open-backup", str(shelf / p.name), str(new.base / "out")]) == 0
            assert "Mina" in (new.base / "out" / "memory" / "long_term.json").read_text()
            assert notes() == {"sister": "Mina", "team": "blue", "pet": "cat"}
            assert new.setting("gemini_api_key") == KEY and new.setting("user_name") == "Sam" and new.setting("input_device") is None
            assert (new.base / "memory" / "shopping.json").read_text() == '["milk"]'
            assert (transcript.DIR / "2026-12-01.md").exists()


def test_forgotten_stays_forgotten_in_the_log_too_and_newer_logs_and_keys_stay():
    with one() as pc:
        facts(a="1", b="2", c="3")
        cm.save_api_keys("old-key")
        transcript.DIR.mkdir()
        gone, today = transcript.DIR / "2026-12-01.md", transcript.DIR / "2026-12-02.md"
        gone.write_text("10:00  You: Zebedee called\n10:01  You: buy milk\n")
        today.write_text("09:00  You: one\n")
        _, data = bk.pick(str(dt.date.today())) if bk.make() else (None, None)
        cm.save_api_keys("new-key")
        gone.unlink()
        today.write_text("09:00  You: one\n09:01  You: two\n")
        facts(friend="Zebedee")
        recall.forget("Zebedee")
        bk.restore_files(data, same_pc=True)
        assert "Zebedee" not in gone.read_text() and "buy milk" in gone.read_text()
        assert "two" in today.read_text() and pc.setting("gemini_api_key") == "new-key"


def test_an_empty_jarvis_does_not_hide_the_good_backup():
    with one():
        facts(a="1", b="2", c="3")
        good = dated(bk.make(), "2026-12-20-100000")
        mm.save_memory(mm._empty_memory())
        bk.make()
        assert bk.pick()[0] == good
        n = len(bk.backups())
        with mock.patch.object(bk, "made", lambda p: dt.datetime(2026, 1, 1)):
            backup._daily()
        assert len(bk.backups()) == n


if __name__ == "__main__":
    passed = failed = 0
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                passed += 1
                print("  PASS ", _name)
            except Exception:
                failed += 1
                print("  FAIL ", _name)
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
