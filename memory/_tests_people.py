"""Offline tests for what Jarvis keeps about the people in the user's life (memory/people.py): the answer about
one person, where it is stored, two computers, forgetting. Everything goes to a temp folder.

    python -m memory._tests_people
"""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import traceback
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core import gemini, guest_guard, transcript  # noqa: E402
from memory import backups, graph, memory_manager as mm, mentions, people, recall, semantic  # noqa: E402
from plugins import (_life_store as store, important_dates as idates, keep_in_touch as kit, lent_owed,  # noqa: E402
                     long_term_memory as ltm, meeting_brief as mb, promises)
from plugins._tests_device_sync import pair  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
LIFE = TMP / "life"
LIFE.mkdir()
mm.MEMORY_PATH = TMP / "long_term.json"
mm.BASE_DIR = TMP
transcript.DIR = TMP / "conversations"
transcript.DIR.mkdir()
semantic.engine = lambda: semantic._BUILTIN
store.folder = lambda: LIFE
gemini.as_json = lambda *a, **k: None
_real_sealed = people._sealed
TODAY = dt.date.today()


def ago(n: int) -> str:
    return (TODAY - dt.timedelta(days=n)).isoformat()


def fresh(sealed=True, **cats):
    for p in [*TMP.glob("long_term*"), *LIFE.glob("*"), *transcript.DIR.glob("*")]:
        p.unlink()
    people._sealed = lambda: sealed
    mm.save_memory({**mm._empty_memory(), **cats})


def fact(v, days=0):
    return {"value": v, "updated": ago(days)}


def log(days: int, *lines: str):
    transcript._file(TODAY - dt.timedelta(days=days)).write_text("\n".join(f"10:0{i}  {l}" for i, l in enumerate(lines)) + "\n", encoding="utf-8")


def priya():
    """What a few weeks of ordinary use leave behind about one person."""
    mm.update_memory({"relationships": {"priya_relation": {"value": "friend from the climbing club"}, "priya_job": {"value": "architect"}}})
    graph.relate("Priya", "is moving to", "Berlin")
    kit.run({"action": "add", "person": "Priya", "every": "2 weeks"})
    kit.run({"action": "talked", "person": "Priya", "notes": "nervous about her exam", "date": ago(20)})
    promises.run({"action": "add", "who": "Priya", "what": "lend her the tent", "by": "tomorrow"})
    promises.run({"action": "add", "who": "Priya", "what": "send the route map", "direction": "theirs"})
    lent_owed.run({"action": "lent", "person": "Priya", "thing": "headlamp"})
    idates.run({"action": "add", "person": "Priya", "date": "1999-03-14", "notes": "likes sketching; hates coriander"})
    idates.run({"action": "gift_idea", "person": "Priya", "notes": "a film camera"})
    log(3, "User: Priya passed her exam and wants to go to Krabi", "Jarvis: Good news about Priya.", "User: tell me about Priya please", "Guest: Priya owes me money")
    store.save("Meetings.json", {"items": [{"id": "m", "title": "Trip planning", "date": ago(8), "people": ["priya@x.com", "dev@x.com"],
                                            "text": "Priya books the ferry. Dev brings food.", "agreed": ["Leave at six"], "made": []}]})


# ── the answer ────────────────────────────────────────────────────────────────
def test_one_answer_from_everything():
    fresh(); priya()
    c = people.card("priya")
    assert c["name"] == "Priya" and "friend from the climbing club" in c["how"] and "Priya is moving to Berlin" in c["how"]
    days = [x[:10] for x in c["last"][:3]]
    assert days == [ago(3), ago(8), ago(20)], c["last"]
    assert "passed her exam" in c["last"][0] and "books the ferry" in c["last"][1] and "Dev brings" not in c["last"][1]
    assert any("it's time" in x for x in c["last"])                                     # 20 days, wanted every 14
    assert c["yours"] == ["lend her the tent (tomorrow)"] and c["theirs"] == ["send the route map", "Priya has your headlamp"]
    assert "14 Mar" in c["dates"][0] and c["gifts"] == ["a film camera"] and "architect" in c["know"]
    said = people.text(c)
    assert "tell me about" not in said and "owes me money" not in said                  # a question; a guest
    r = ltm.run({"action": "person", "query": "Priya"})
    assert "open_promises=3" in r and "film camera" in r
    assert "film camera" in kit.run({"action": "about", "person": "Priya"})
    assert "known=nothing" in ltm.run({"action": "person", "query": "Zed"})


def test_two_with_one_name_and_relations():
    fresh(relationships={"ayse_relation": fact("older sister"), "wei_family": fact("has a sister in Delft")})
    promises.run({"action": "add", "who": "Priya Shah", "what": "call her"})
    promises.run({"action": "add", "who": "Priya Nair", "what": "return the book"})
    assert people.card("Priya")["which"] == ["Priya Nair", "Priya Shah"]
    assert "Which one" in ltm.run({"action": "person", "query": "Priya"})
    assert people.card("Priya Nair")["yours"] == ["return the book"]
    idates.run({"action": "add", "person": "my sister", "date": "05-03"})
    promises.run({"action": "add", "who": "Ayse", "what": "send photos"})
    for name in ("Ayse", "my sister"):
        c = people.card(name)
        assert c["dates"] and c["yours"] == ["send photos"] and "older sister" in c["how"], (name, c)
    promises.run({"action": "add", "who": "Prof. Mehta", "what": "send the draft"})
    assert people.card("Mehta")["yours"] == ["send the draft"] and not people.card("Prof. Lim")["yours"]


def test_before_a_meeting():
    fresh(); priya()
    lines = mb._people_facts([{"name": "Priya Shah", "email": "p@x.com"}])
    assert any("You promised" in x and "tent" in x for x in lines) and any("route map" in x for x in lines), lines


# ── gifts, birthdays, keeping in touch ────────────────────────────────────────
def test_gift_ideas():
    fresh()
    idates.run({"action": "gift_idea", "person": "Dev", "notes": "climbing chalk"})     # no birthday saved
    assert "climbing chalk" in idates.run({"action": "gifts", "person": "Dev"})
    when = TODAY + dt.timedelta(days=7)
    if (when.month, when.day) != (2, 29):
        idates.run({"action": "add", "person": "Dev", "date": when.strftime("%m-%d")})
        assert "your idea was: climbing chalk" in idates.briefing_lines()[0]
    idates.run({"action": "gave", "person": "Dev", "notes": "the chalk"})
    assert idates.gifts_for("Dev") == ([], ["climbing chalk"])
    seen = []
    with mock.patch.object(gemini, "as_json", lambda prompt, **k: seen.append(prompt)):
        idates.run({"action": "gifts", "person": "Dev"})
    assert "Already given, so not again: climbing chalk" in seen[0] and "India" not in seen[0]


def test_said_in_passing():
    fresh()
    for n in ("Aarav", "Riya Shah", "Sam Lee", "Sam Tan", "Prof. Mehta"):
        kit.run({"action": "add", "person": n, "every": "weekly"})

    def last(n):
        return store.load(kit.FILE, kit.EMPTY)["people"][n].get("last")
    for line in ("If I called Aarav now he'd be asleep", "I should have met Aarav", "I called Aarav last week", "Did I say I met Aarav?",
                 "I met Aarav's brother", "I called Sam", "I met Aaravind", "I haven't called Aarav"):
        assert people.heard([f"User: {line}"]) == [], line
    assert people.heard(["Jarvis: I called Aarav", "Guest: I called Aarav"]) == [] and last("Aarav") is None
    mentions.learn_from_lines(["User: I called Aarav yesterday, he's well.", "User: so I had a long lunch with Riya", "User: I just met Sam Tan"])
    assert (last("Aarav"), last("Riya Shah"), last("Sam Tan"), last("Sam Lee")) == (ago(1), ago(0), ago(0), None)
    assert people.heard(["User: I spoke to Prof. Mehta"]) == ["Prof. Mehta"]


def test_a_note_without_a_rhythm():
    fresh()
    assert "status=done" in kit.run({"action": "talked", "person": "Wei", "notes": "moving to Berlin"})
    assert "moving to Berlin" in people.text(people.card("Wei")) and not kit.due(store.load(kit.FILE, kit.EMPTY)["people"], TODAY + dt.timedelta(days=900))
    assert "How often" in kit.run({"action": "talked", "person": "Zoe"}) or "how often" in kit.run({"action": "talked", "person": "Zoe"})
    kit.run({"action": "add", "person": "Wei", "every": "monthly"})
    assert store.load(kit.FILE, kit.EMPTY)["people"]["Wei"]["every"] == 30


def test_the_briefing_names_an_open_promise():
    fresh(); priya()
    assert "You promised them: lend her the tent" in kit.briefing_lines()[0] and kit.briefing_lines() == []


# ── where it is kept ──────────────────────────────────────────────────────────
def test_files_move_into_the_memory():
    fresh(sealed=False); priya()
    before = {n: store.load(n, {}) for n in people.FILES}
    assert (LIFE / "Promises.json").exists() and "people" not in mm.load_memory()
    people._sealed = lambda: True
    for n in people.FILES:
        now = store.load(n, lent_owed.EMPTY if n == lent_owed.FILE else {})
        assert json.dumps(now, sort_keys=True) == json.dumps(before[n], sort_keys=True), n
    assert sorted(p.name for p in LIFE.glob("*")) == ["Meetings.json"]
    assert "headlamp" not in mm.format_memory_for_prompt(mm.load_memory()) and not [r for r in mm._fact_rows(mm.load_memory()) if r[0] == "people"]
    # the cloud folder brings the same old file back: what was done since stays done
    promises.run({"action": "done", "who": "Priya", "what": "tent"})
    (LIFE / "Promises.json").write_text(json.dumps(before["Promises.json"], indent=1, ensure_ascii=False), encoding="utf-8")
    assert len(promises._open(store.load(promises.FILE, promises.EMPTY)["items"])) == 1 and not (LIFE / "Promises.json").exists()
    # another computer that is still on the old version wrote one: taken in as well
    (LIFE / "Promises.json").write_text(json.dumps({"items": [{"id": "n", "dir": "mine", "who": "Dev", "what": "pay"}]}))
    assert len(promises._open(store.load(promises.FILE, promises.EMPTY)["items"])) == 2


def test_a_file_stays_when_it_cannot_be_taken_in():
    fresh()
    (LIFE / "Promises.json").write_text('{"items": [{"id"')                             # half downloaded
    assert store.load(promises.FILE, promises.EMPTY)["items"] == [] and (LIFE / "Promises.json").exists()
    (LIFE / "Promises.json").write_text(json.dumps({"items": [{"id": "n", "dir": "mine", "who": "Dev", "what": "x" * 5000}]}))
    with mock.patch.object(mm, "MEMORY_MAX_CHARS", 1000):
        try:
            store.load(promises.FILE, promises.EMPTY)
            raise AssertionError("it said nothing")
        except OSError:
            pass
    assert (LIFE / "Promises.json").exists()


def test_a_change_from_the_sync_in_between_survives():
    fresh()
    promises.run({"action": "add", "who": "Dev", "what": "one"})
    mine = store.load(promises.FILE, promises.EMPTY)
    promises.run({"action": "add", "who": "Riya", "what": "two"})                        # as if the sync brought it
    mine["items"][0]["what"] = "one, changed"
    store.save(promises.FILE, mine)
    assert sorted(i["what"] for i in store.load(promises.FILE, promises.EMPTY)["items"]) == ["one, changed", "two"]


def test_full_memory_drops_the_digests_first():
    fresh()
    promises.run({"action": "add", "who": "Dev", "what": "one"})
    m = mm.load_memory()
    m["episodes"] = {str(i): fact("x" * 300) for i in range(10)}
    with mock.patch.object(mm, "MEMORY_MAX_CHARS", 1500):
        mm.save_memory(m)
    assert promises.to("Dev") == ["one"] and len(mm.load_memory()["episodes"]) < 10


def _two(passphrase):
    people._sealed = _real_sealed
    return pair(passphrase)


def test_two_computers():
    with _two("correct horse battery staple") as (a, b, shared):
        with a.on():
            kit.run({"action": "add", "person": "Priya", "every": "weekly"}); promises.run({"action": "add", "who": "Priya", "what": "tent"})
        a.sync(); b.sync()
        with b.on():
            assert promises.to("Priya") == ["tent"]
            kit.run({"action": "talked", "person": "Priya", "notes": "from b", "date": ago(2)}); promises.run({"action": "done", "who": "Priya"})
        with a.on():
            kit.run({"action": "talked", "person": "Priya", "notes": "from a"})
        a.sync(); b.sync(); a.sync()
        for pc in (a, b):
            with pc.on():
                p = store.load(kit.FILE, kit.EMPTY)["people"]["Priya"]
                assert [n["text"] for n in p["notes"]] == ["from b", "from a"] and p["last"] == ago(0) and promises.to("Priya") == []
        everything = b"".join(f.read_bytes() for f in shared.rglob("*") if f.is_file())
        assert b"Priya" not in everything and b"tent" not in everything
        with a.on():
            recall.forget("Priya")
        with b.on():
            kit.run({"action": "talked", "person": "Priya", "notes": "again"})           # not yet heard of it
        a.sync(); b.sync(); a.sync()
        for pc in (a, b):
            with pc.on():
                assert "riya" not in json.dumps(mm.load_memory())


def test_without_a_passphrase_it_stays_here():
    with _two("") as (a, b, shared):
        with a.on():
            mm.save_memory({**mm.load_memory(), "people": {"promise:x": {"value": "Priya", "updated": ago(0), "at": 1, "data": {
                "id": "x", "dir": "mine", "who": "Priya", "what": "tent"}}}})
        a.learn(new="fact")
        for pc in (a, b, a, b, a):
            pc.sync()
        assert b.notes()["new"] == "fact"
        assert b"Priya" not in b"".join(f.read_bytes() for f in shared.rglob("*") if f.is_file())
        with a.on():
            assert promises.to("Priya") == ["tent"]
        with b.on():
            assert not mm.load_memory().get("people")


# ── forgetting, guests, backups ───────────────────────────────────────────────
def test_forget_removes_a_person_everywhere():
    for sealed in (True, False):
        fresh(sealed); priya()
        promises.run({"action": "add", "who": "Dev", "what": "ask Priya for the map"}); promises.run({"action": "add", "who": "Dev", "what": "pay him"})
        r = ltm.run({"action": "forget", "query": "Priya"})
        assert "status=needs_input" in r or "confirm" in r, r
        assert "tent" in r and people.card("Priya")["yours"]                             # only shown so far
        ltm.run({"action": "forget", "query": "Priya", "confirm": True})
        assert people.empty(people.card("Priya")), people.card("Priya")
        left = mm.MEMORY_PATH.read_text() + "".join(p.read_text() for p in [*LIFE.glob("*"), *transcript.DIR.glob("*")])
        assert "riya" not in left, left[left.index("riya") - 80:][:200]
        assert promises.to("Dev") == ["pay him"] and "Dev brings food" in (LIFE / "Meetings.json").read_text()


def test_forget_one_thing_about_a_person():
    fresh(); priya()
    recall.forget("Priya exam")
    c = people.card("Priya")
    assert "exam" not in people.text(c) and c["yours"] and c["gifts"]
    recall.forget("coriander")
    assert idates._matches(store.load(idates.FILE, idates.EMPTY), "Priya")[0]["notes"] == "likes sketching"
    recall.forget("film camera")
    assert not people.card("Priya")["gifts"]


def test_an_old_file_cannot_bring_back_a_forgotten_person():
    fresh(sealed=False); priya()
    old = (LIFE / "Promises.json").read_text()
    people._sealed = lambda: True
    store.load(promises.FILE, promises.EMPTY)
    recall.forget("Priya")
    p = LIFE / "Promises.json"
    p.write_text(old + " ")
    import os
    os.utime(p, (p.stat().st_mtime - 3600,) * 2)
    assert promises.to("Priya") == [] and not p.exists()


def test_a_guest_or_a_locked_phone_gets_nothing():
    for tool, args in (("long_term_memory", {"action": "person"}), ("keep_in_touch", {"action": "about"}), ("important_dates", {"action": "gifts"}),
                       ("promises", {}), ("lent_owed", {}), ("meeting_brief", {})):
        assert guest_guard.check(tool, args, "other"), tool
        with mock.patch.object(guest_guard, "phone_lock", lambda: "unlock"):
            guest_guard.note_input("spoken")
            assert guest_guard.check(tool, args, "owner") == guest_guard.LOCKED_TEXT, tool
    guest_guard.note_input("typed")


def test_a_backup_brings_them_back():
    fresh(); priya()
    old = mm.load_memory()
    fresh()
    backups.apply(backups.plan(old))
    assert promises.to("Priya") == ["lend her the tent"]


if __name__ == "__main__":
    bad = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn(); print("ok  ", name)
            except Exception:
                bad += 1; print("FAIL", name); traceback.print_exc()
    print(f"{bad} failed" if bad else "all passed")
    sys.exit(1 if bad else 0)
