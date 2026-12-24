"""Offline tests for what Jarvis keeps about the people in the user's life (memory/people.py): the answer about
one person, where it is stored, two computers, forgetting. Everything goes to a temp folder.

    python -m memory._tests_people
"""
import contextlib
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile
import time
import traceback
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core import gemini, guest_guard, handoff, phone_brain, transcript  # noqa: E402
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
_real_sealed, _real_shared = people._sealed, people._is_shared
TODAY = dt.date.today()


def ago(n: int) -> str:
    return (TODAY - dt.timedelta(days=n)).isoformat()


def fresh(sealed=True, **cats):
    for p in [*TMP.glob("long_term*"), *LIFE.glob("*"), *transcript.DIR.glob("*")]:
        p.unlink()
    people._sealed, people._is_shared = lambda: sealed, lambda keys, box: True
    mm.save_memory({**mm._empty_memory(), **cats})
    if sealed:
        mm.save_memory(people.announced(mm.load_memory()))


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
    assert not people.in_memory("Promises.json")                                         # no round of the sync finished yet
    mm.save_memory(people.announced(mm.load_memory()))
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
    for p in LIFE.glob("*"):
        p.unlink()
    people._sealed, people._is_shared = _real_sealed, _real_shared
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


class Named:
    """A computer of pair() with its own name. An `old` one runs Jarvis from before the lists were in the memory."""
    def __init__(self, pc, name, old=False):
        self.pc, self.name, self.old = pc, name, old

    @contextlib.contextmanager
    def on(self):
        with contextlib.ExitStack() as st:
            st.enter_context(self.pc.on())
            st.enter_context(mock.patch.object(handoff, "device_name", lambda: self.name))
            if self.old:
                st.enter_context(mock.patch.object(people, "in_memory", lambda n: False))
                st.enter_context(mock.patch.object(people, "announced", lambda m: m))
            yield

    def sync(self):
        with self.on():
            mm.update_memory({"episodes": {}})
            m = mm.load_memory()
            m.setdefault("episodes", {})[f"{ago(0)}@{self.name}"] = {"value": "talked", "updated": ago(0), "day": ago(0), "device": self.name}
            mm.save_memory(m)
            return self.pc.sync()

    def owes(self):
        with self.on():
            return sorted(promises.to("Priya"))


def test_the_lists_wait_for_a_computer_that_is_not_updated():
    with _two("correct horse battery staple") as (a, b, shared):
        a, b = Named(a, "laptop"), Named(b, "desktop", old=True)
        with a.on():
            handoff.publish(["User: hi"])
        with b.on():
            handoff.publish(["User: hi"])
            promises.run({"action": "add", "who": "Priya", "what": "tent"})
        b.sync(); a.sync(); b.sync(); a.sync()
        with a.on():
            assert people.waiting_for() == ["desktop"] and "desktop" in people.held_up()
            promises.run({"action": "add", "who": "Priya", "what": "map"})
        assert a.owes() == b.owes() == ["map", "tent"] and (LIFE / "Promises.json").exists()   # both see everything
        b.old = False                                                                          # now it is updated
        for pc in (b, a, b, a):
            pc.sync()
        assert a.owes() == ["map", "tent"] and (LIFE / "Promises.json").exists()               # in the memory, not yet in the sync
        with a.on():
            assert not people.held_up() and people.in_memory("Promises.json")
        a.sync(); assert a.owes() == ["map", "tent"] and not (LIFE / "Promises.json").exists()
        b.sync(); assert b.owes() == ["map", "tent"]
        with b.on():
            promises.run({"action": "done", "who": "Priya", "what": "map"})
        b.sync(); a.sync()
        assert a.owes() == b.owes() == ["tent"]


def test_an_old_computer_that_turns_up_later_loses_nothing():
    """It was away too long to be waited for, or never synced: only the OneDrive folder connects it."""
    with _two("correct horse battery staple") as (a, b, _shared):
        a, b = Named(a, "laptop"), Named(b, "desktop", old=True)
        with a.on():
            kit.run({"action": "add", "person": "Priya", "every": "weekly", "notes": "from climbing"})
            for w in ("tent", "map", "rope"):
                promises.run({"action": "add", "who": "Priya", "what": w})
        full = (LIFE / "Promises.json").read_text()
        a.sync(); a.owes(); a.sync()
        assert a.owes() == ["map", "rope", "tent"] and not (LIFE / "Promises.json").exists()
        with a.on():
            promises.run({"action": "done", "who": "Priya", "what": "map"})
        with b.on():                                                                           # sees no file, begins new ones
            assert promises.to("Priya") == []
            promises.run({"action": "add", "who": "Priya", "what": "book"})
            kit.run({"action": "add", "person": "Priya"}); kit.run({"action": "talked", "person": "Priya", "notes": "on b"})
        assert a.owes() == ["book", "rope", "tent"]
        with a.on():
            p = store.load(kit.FILE, kit.EMPTY)["people"]["Priya"]
            assert p["about"] == "from climbing" and [n["text"] for n in p["notes"]] == ["on b"]
        a.sync(); a.owes()
        # it was offline, and brings back the whole old file with one thing added and one done
        old = json.loads(full)
        old["items"][2]["closed"] = ago(0)
        old["items"].append({"id": "new1", "dir": "mine", "who": "Priya", "what": "stove", "made": ago(0)})
        (LIFE / "Promises.json").write_text(json.dumps(old, indent=1))
        os.utime(LIFE / "Promises.json", (time.time() + 10,) * 2)
        assert a.owes() == ["book", "stove", "tent"], a.owes()                                 # "map" stays done


def test_forgetting_while_the_old_file_is_still_there():
    fresh(sealed=False); priya()
    people._sealed, people._is_shared = lambda: True, lambda keys, box: False
    mm.save_memory(people.announced(mm.load_memory()))
    assert promises.to("Priya") and (LIFE / "Promises.json").exists()
    promises.run({"action": "add", "who": "Dev", "what": "pay him"})
    recall.forget("Priya")
    assert "riya" not in "".join(p.read_text() for p in LIFE.glob("*")) and promises.to("Priya") == [] and promises.to("Dev") == ["pay him"]


def test_the_same_card_as_on_the_phone():
    """memory/people_cases.json: PeopleBookTest.kt runs it on the phone's side."""
    t = json.loads((pathlib.Path(__file__).parent / "people_cases.json").read_text(encoding="utf-8"))
    today = dt.date.fromisoformat(t["today"])
    fresh(**t["facts"])
    m = mm.load_memory()
    for n, (k, r) in enumerate(t["records"].items()):
        kind = k.partition(":")[0]
        m["people"][k] = people._entry(r, next(w for kd, _b, w in people.FILES.values() if kd == kind), n)
    mm.save_memory(m)
    lines = lambda names: [(l["date"], l["text"]) for l in t["lines"] if any(people._in(n, l["text"]) for n in names)]
    with mock.patch.object(people, "_met", lines), mock.patch.object(people, "_said", lambda *a, **k: []), \
            mock.patch.object(mentions, "open_followups", lambda: t["open"]), mock.patch.object(lent_owed, "_today", lambda: today):
        for want in t["cards"]:
            got = people.card(want["ask"], today)
            assert got["which"] == want.get("which", []), got
            if got["which"]:
                continue
            assert got["name"] == want["name"], got
            for k in ("how", "know"):
                assert sorted(got[k]) == sorted(want.get(k, [])), (want["ask"], k, got[k])
            for k in ("last", "yours", "theirs", "dates", "gifts"):
                assert got[k] == want.get(k, []), (want["ask"], k, got[k])


# ── the phone ─────────────────────────────────────────────────────────────────
def _phone(*changes):
    got = phone_brain.exchange({"people_changes": list(changes), "people_last": 7})
    assert got["people_ack"] == 7
    return got["people"]


def test_what_the_phone_gets():
    for sealed in (True, False):
        fresh(sealed); priya()
        p = _phone()
        assert {k.partition(":")[0] for k in p["records"]} == {"touch", "date", "promise", "gift", "lent"}
        assert p["records"]["touch:priya"]["name"] == "Priya" and any("Krabi" in l["text"] for l in p["lines"])
        assert any("books the ferry" in l["text"] for l in p["lines"]) and not any("owes me money" in l["text"] for l in p["lines"])
        json.dumps(p)


def test_what_the_phone_changes():
    for sealed in (True, False):
        fresh(sealed); priya()
        now = time.time()
        was = _phone()["records"]
        pr = next(k for k, r in was.items() if r.get("what") == "lend her the tent")
        t = was["touch:priya"]
        kit.run({"action": "talked", "person": "Priya", "notes": "on the PC", "date": ago(1)})          # meanwhile, here
        changes = [
            {"op": "set", "key": pr, "was": was[pr], "data": {**was[pr], "closed": ago(0), "result": "kept"}, "at": now},
            {"op": "set", "key": "touch:priya", "was": t, "data": {**t, "last": ago(2), "notes": t["notes"] + [{"date": ago(2), "text": "on the phone"}]}, "at": now},
            {"op": "set", "key": "gift:ph1", "data": {"id": "ph1", "person": "Dev", "idea": "a mug", "made": ago(0)}, "at": now}]
        for _again in range(2):
            rec = _phone(*changes)["records"]
            assert rec[pr]["result"] == "kept" and rec["gift:ph1"]["idea"] == "a mug"
            assert [n["text"] for n in rec["touch:priya"]["notes"]] == ["nervous about her exam", "on the phone", "on the PC"]
            assert rec["touch:priya"]["last"] == ago(1) and rec["touch:priya"]["every"] == 14
        # taken out here: a change to it that comes later doesn't bring it back
        kit.run({"action": "remove", "person": "Priya"})
        assert "touch:priya" not in _phone(changes[1])["records"]
        assert "gift:ph1" not in _phone({"op": "del", "key": "gift:ph1", "was": changes[2]["data"], "at": now + 1})["records"]


def test_nonsense_from_a_phone_changes_nothing():
    fresh(); priya()
    before = _phone()["records"]
    bad = [{"op": "set", "key": k, "data": d} for k, d in (
        ("date:x", {"id": "x", "person": "A", "occasion": "birthday", "date": "13-45"}), ("promise:x", {"id": "x", "who": "A", "what": "b", "dir": "up"}),
        ("promise:x", {"id": "x", "who": "A", "what": "b", "dir": "mine", "by": "soon"}), ("touch:x", {"name": "X", "notes": ["a"]}), ("gift:../x", {"id": "../x", "person": "A", "idea": "b"}),
        ("moved:gift", {"person": "A"}), ("lent:x", {"id": "x", "person": "A"}), ("gift:_", {"person": "A", "idea": "b"}), ("gift:x", None))]
    assert _phone(*bad, "x", None, {"op": "set"}, {"op": "drop all"})["records"] == before


def test_forget_on_the_phone():
    fresh(); priya()
    promises.run({"action": "add", "who": "Dev", "what": "pay him"})
    p = _phone({"op": "forget", "name": "Priya", "at": time.time() + 1})
    assert "riya" not in json.dumps(p) and promises.to("Dev") == ["pay him"]
    assert "riya" not in mm.MEMORY_PATH.read_text() + "".join(f.read_text() for f in [*LIFE.glob("*"), *transcript.DIR.glob("*")])
    # what the user told Jarvis after asking that is kept when the request arrives late
    fresh(); asked = time.time() - 5
    promises.run({"action": "add", "who": "Priya", "what": "tent"})
    _phone({"op": "forget", "name": "Priya", "at": asked})
    assert promises.to("Priya") == ["tent"]


def test_a_home_hub_says_nothing_about_people():
    fresh()
    with mock.patch("core.hub_role.is_box", lambda: True):
        assert "people" not in phone_brain.exchange({"people_changes": [], "people_last": 1})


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
    mm.save_memory(people.announced(mm.load_memory()))
    store.load(promises.FILE, promises.EMPTY)
    recall.forget("Priya")
    p = LIFE / "Promises.json"
    p.write_text(old + " ")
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
