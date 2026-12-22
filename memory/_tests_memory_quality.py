"""Offline tests for what gets saved where, facts that change, finding and forgetting, and the merge
between two computers (memory/facts.py and its users). Everything goes to a temp folder.

    python -m memory._tests_memory_quality
"""
import copy
import datetime as dt
import json
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core import gemini, phone_brain, transcript  # noqa: E402
from memory import checkup, extract, facts, memory_manager as mm, mentions, recall, semantic  # noqa: E402
from plugins import device_sync  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
mm.MEMORY_PATH = TMP / "long_term.json"
mm.BASE_DIR = TMP
transcript.DIR = TMP / "conversations"
semantic.engine = lambda: semantic._BUILTIN
semantic.warm = lambda: None
mentions.hints_enabled = lambda: True
extract.enabled = lambda: True
TODAY = dt.date.today()


def ago(days: int) -> str:
    return (TODAY - dt.timedelta(days=days)).isoformat()


def start(**cats) -> dict:
    for p in TMP.glob("long_term*"):
        p.unlink()
    (TMP / "memory" / "hints_shown.json").unlink(missing_ok=True)
    mentions._state.update(last=0.0, last_fact=0.0)
    mm.save_memory({**mm._empty_memory(), **cats})
    return mm.load_memory()


def fact(value, days=0, **more) -> dict:
    return {"value": value, "updated": ago(days), **more}


def say(key, value, cat="notes"):
    return mm.save_fact(cat, key, value)


# ── filing ────────────────────────────────────────────────────────────────────
def test_a_changed_fact_replaces_and_keeps_the_old_one():
    start(identity={"city": fact("Delft", 400)})
    got = say("lives_in", "Singapore", "identity")
    e = mm.load_memory()["identity"]
    assert got["key"] == "city" and got["replaced"] == "Delft" and list(e) == ["city"]
    assert e["city"]["value"] == "Singapore" and e["city"]["was"] == [{"value": "Delft", "until": ago(0)}]
    assert "Delft" in mm.search_memory("where did I live before")


def test_two_old_keys_for_one_thing_fold_without_loss():
    start(identity={"city": fact("Delft", 400), "lives_in": fact("Singapore", 5)})
    prompt = mm.format_memory_for_prompt(mm.load_memory())
    assert "Singapore" in prompt and "Delft" not in prompt
    say("city", "Eindhoven", "identity")
    e = mm.load_memory()["identity"]
    assert list(e) == ["city"] and {w["value"] for w in e["city"]["was"]} == {"Delft", "Singapore"}


def test_spelling_and_order_of_a_key_do_not_make_a_new_fact():
    start(preferences={"favorite_color": fact("red", 10)})
    say("Favourite Colour", "blue", "preferences")
    say("colour_favourite", "green", "preferences")
    p = mm.load_memory()["preferences"]
    assert list(p) == ["favorite_color"] and p["favorite_color"]["value"] == "green"


def test_different_facts_stay_apart():
    start(relationships={"ayse_city": fact("Delft"), "ayse_birthday": fact("3 May 1998")},
          preferences={"morning_drink": fact("strong black tea"), "coffee": fact("likes oat flat white")},
          identity={"home_city": fact("Chennai"), "name": fact("Sam")})
    say("wei_city", "Delft", "relationships")
    say("wei_birthday", "3 May 1998", "relationships")
    say("evening_drink", "strong black tea", "preferences")
    say("city", "Singapore", "identity")
    say("preferred_name", "Sammy", "identity")
    m = mm.load_memory()
    assert len(m["relationships"]) == 4 and len(m["preferences"]) == 3 and len(m["identity"]) == 4
    assert checkup.merge_duplicates() == 0


def test_a_category_that_does_not_exist_is_still_seen():
    start(sessions=[{"date": ago(1), "summary": "talked about sailing"}])
    say("climbing", "climbs on Tuesdays", "hobbies")
    say("x", "y", "sessions")
    say("z", "planted", "forgotten")
    m = mm.load_memory()
    assert m["preferences"]["climbing"]["value"] == "climbs on Tuesdays"
    assert m["sessions"][0]["summary"] and "z" not in m.get("forgotten", {}) and m["notes"]["z"]
    mm.update_memory({"sessions": {"a": "b"}})
    assert isinstance(mm.load_memory()["sessions"], list)
    old = start(hobbies={"chess": fact("plays chess online")})
    assert "chess online" in mm.format_memory_for_prompt(old)


def test_saying_it_again_renews_it_and_a_guess_never_beats_the_user():
    start(projects={"gre": fact("preparing for the GRE", 200, source="auto")})
    assert checkup.stale()
    say("gre", "preparing for the GRE", "projects")
    e = mm.load_memory()["projects"]["gre"]
    assert e["updated"] == ago(0) and "source" not in e and "was" not in e and not checkup.stale()
    mm.update_memory({"projects": {"gre": {"value": "finished the GRE", "source": "auto"}}})
    assert mm.load_memory()["projects"]["gre"]["value"] == "preparing for the GRE"


def test_history_is_short_and_an_addition_is_not_history():
    start()
    say("food", "loves ramen")
    say("food", "loves ramen and laksa")
    assert "was" not in mm.load_memory()["notes"]["food"]
    for i in range(9):
        say("gym", f"goes on day {i}")
    assert len(mm.load_memory()["notes"]["gym"]["was"]) == facts.MAX_WAS


def test_old_plain_strings_still_work():
    start(identity={"city": "Delft"}, notes={"bin_day": "Tuesday"})
    assert "Delft" in mm.search_memory("city") and "Tuesday" in mm.search_memory("bin day")
    say("city", "Singapore", "identity")
    assert mm.load_memory()["identity"]["city"]["was"][0]["value"] == "Delft"


# ── finding ───────────────────────────────────────────────────────────────────
def first(q: str) -> str:
    return mm.rank_facts(q)[0][2]


def test_questions_find_the_right_fact():
    start(identity={"city": fact("Singapore", 90), "job": fact("research engineer", 90)},
          relationships={"ayse_relation": fact("older sister", 300), "ayse_likes": fact("pottery and ceramics", 300),
                         "wei_relation": fact("lab mate", 300)},
          preferences={"party": fact("dislikes loud parties", 2), "history": fact("likes history podcasts", 2),
                       "favorite_food": fact("laksa", 200)},
          notes={"car": fact("drives a blue hatchback", 100), "career": fact("wants to move into finance", 100)})
    for q, key in {"where do I live": "city", "what is my job": "job", "what does Ayse like": "ayse_likes",
                   "what's my favourite food": "favorite_food", "who is Wei": "wei_relation", "my car": "car",
                   "what is my sister called": "ayse_relation"}.items():
        assert first(q) == key, (q, mm.rank_facts(q)[:3])


def test_other_scripts_and_no_match():
    start(notes={"妹妹": fact("喜欢陶艺"), "a": fact("likes tea")})
    assert first("陶艺") == "妹妹"
    assert mm.search_memory("quantum chromodynamics").startswith("Nothing stored")


def test_everything_starts_with_who_you_are():
    start(identity={"name": fact("Sam", 900)}, notes={f"n{i}": fact(f"note number {i}", i) for i in range(30)})
    out = mm.search_memory("what do you remember about me").splitlines()
    assert "Sam" in out[1] and "note number 0" in out[2] and len(out) > 25


def test_prompt_puts_what_is_coming_first():
    soon = (TODAY + dt.timedelta(days=5)).isoformat()
    m = start(wishes={"japan": fact("visit Japan in March 2025"), "flight": fact(f"flies to Delft on {soon}", 100)},
              notes={f"n{i}": fact("something long enough to fill the prompt up " * 3 + str(i), 1) for i in range(9)},
              identity={"age": fact("25", 400)})
    p = mm.format_memory_for_prompt(m)
    assert soon in p and "in March 2025" not in p and f"Age: 25 (as of {ago(400)[:7]})" in p
    assert "japan" in p                      # still in the list of what can be looked up


def test_a_named_person_brings_up_their_facts():
    start(relationships={"ayse_relation": fact("older sister", 500), "ayse_likes": fact("pottery", 500),
                         "wei_relation": fact("lab mate", 500)},
          **{c: {f"{c}{i}": fact("filler for the prompt " * 2 + str(i)) for i in range(20)}
             for c in ("notes", "projects", "preferences", "wishes")})
    t = time.time()
    note = mentions.hint("I need a present for my sister this week", now=t)
    assert note and "pottery" in note and "lab mate" not in note
    assert not mentions.hint("My sister is visiting this weekend", now=t + 60)       # already handed over
    assert "lab mate" in mentions.hint("I'm meeting Wei later", now=t + 120)
    assert "pottery" in mentions.hint("My sister is here now", now=t + 7 * 3600)
    assert not mentions.hint("what is the weather like today", now=t + 9 * 3600)


# ── learning from a conversation ──────────────────────────────────────────────
def test_a_long_conversation_is_read_whole_and_the_last_word_stands():
    start(notes={"bin_day": fact("Tuesday", 50)})
    prompts = []

    def answer(prompt, **_k):
        prompts.append(prompt)
        out = [{"category": "notes", "key": "bin_day", "value": "Tuesday", "confidence": 1}]
        if "moving to Delft" in prompt:
            out.append({"category": "identity", "key": "city", "value": "Delft", "confidence": 1})
        if "actually Eindhoven" in prompt:
            out.append({"category": "identity", "key": "lives_in", "value": "Eindhoven", "confidence": 1})
        return out
    real, gemini.as_json = gemini.as_json, answer
    try:
        lines = ["User: I'm moving to Delft, the bins go out on Tuesday"] + ["User: more talk", "Jarvis: ok"] * 60 + \
                ["User: actually Eindhoven, not Delft"]
        saved = extract.learn_from_conversation(lines)
    finally:
        gemini.as_json = real
    m = mm.load_memory()
    assert len(prompts) == 3 and all(TODAY.isoformat() in p for p in prompts) and len(saved) == 2
    assert m["identity"]["city"]["value"] == "Eindhoven" and m["notes"]["bin_day"]["updated"] == ago(0)
    assert m["notes"]["bin_day"].get("source") is None


def test_the_model_is_shown_the_facts_being_talked_about():
    m = start(notes={f"n{i}": fact(f"filler {i}", 1) for i in range(200)}, preferences={"climbing": fact("climbs weekly", 900)})
    assert "preferences/climbing" in extract._known(m, "I quit climbing last month")


# ── forgetting ────────────────────────────────────────────────────────────────
def test_forgetting_is_exact_and_complete():
    start(notes={"car": fact("drives a hatchback"), "career": fact("wants to go into finance"), "card": fact("collects cards")},
          identity={"city": fact("Singapore", 0, was=[{"value": "Delft", "until": ago(9)}])},
          checkup={"notes/car": fact(ago(1))})
    mm._write_file(mm.load_memory())                       # leaves a backup copy holding the car
    recall.forget("my car")
    m = mm.load_memory()
    assert set(m["notes"]) == {"career", "card"} and not m["checkup"]
    assert "hatchback" not in "".join(p.read_text() for p in TMP.glob("long_term*"))
    recall.forget("Delft")
    m = mm.load_memory()
    assert m["identity"]["city"]["value"] == "Singapore" and "was" not in m["identity"]["city"]
    assert not recall.is_forgotten(m, "city", "Eindhoven") and recall.is_forgotten(m, "city", "Delft")


def test_forgetting_a_topic_does_not_stop_learning_its_words():
    start(preferences={"coffee_order": fact("oat flat white")}, relationships={"sarah_relation": fact("my ex")})
    recall.forget("coffee order")
    m = mm.load_memory()
    assert recall.is_forgotten(m, "coffee_order", "espresso") and recall.is_forgotten(m, "cafe", "his usual coffee order")
    assert not recall.is_forgotten(m, "lab", "waiting for an order of lenses")
    recall.forget("my ex Sarah")
    assert recall.is_forgotten(mm.load_memory(), "wedding", "Sarah got married")
    say("coffee_order", "espresso", "preferences")         # told on purpose: allowed again
    assert not recall.is_forgotten(mm.load_memory(), "coffee_order", "cortado")
    start(relationships={"kim_relation": fact("ex")}, notes={"exam": fact("exam in May")})
    recall.forget("my ex")
    m = mm.load_memory()
    assert not m["relationships"] and m["notes"] and recall.is_forgotten(m, "lunch", "had lunch with an ex")


def test_tidy_keeps_the_wording():
    start(preferences={"coffee": fact("likes a large oat flat white", 50), "coffee_order": fact("likes an oat flat white")})
    assert checkup.merge_duplicates() == 1
    e = mm.load_memory()["preferences"]["coffee_order"]
    assert e["was"][0]["value"] == "likes a large oat flat white"


def test_a_conflict_is_asked_about():
    start(identity={"job": fact("student", 30), "role": fact("quant intern", 2)})
    q = checkup.question_of_the_day()
    assert "student" in q and "quant intern" in q
    assert checkup.outdated("") == "identity/job: student"


# ── two computers and the phone ───────────────────────────────────────────────
def merged(base, ours, theirs, cat="identity"):
    a = device_sync.merge({cat: base}, {cat: ours}, {cat: theirs})[0][cat]
    b = device_sync.merge({cat: base}, {cat: theirs}, {cat: ours})[0][cat]
    assert a == b, "both computers must end up the same"
    return a


def test_the_newer_change_wins_on_both_computers():
    old = {"city": fact("Delft", 90)}
    got = merged(old, {"city": fact("Singapore", 5)}, {"city": fact("Eindhoven", 1)})["city"]
    assert got["value"] == "Eindhoven" and {w["value"] for w in got["was"]} == {"Singapore"}
    got = merged(old, {"city": fact("Delft", 0)}, {"city": fact("Singapore", 3)})["city"]
    assert got["value"] == "Singapore"                     # said again there, changed here: the change counts
    now = int(time.time())
    got = merged(old, {"city": fact("A town", 0, at=now - 60)}, {"city": fact("B town", 0, at=now)})["city"]
    assert got["value"] == "B town"
    assert merged(old, {}, {"city": fact("Delft", 0)}) == {}   # forgotten stays forgotten
    stone = {facts.tombstone("fact:city=delft"): {"value": "1", "updated": ago(0)}}
    m = device_sync.merge({"identity": old}, {"identity": {"city": fact("Singapore", 5, was=[{"value": "Delft", "until": ago(5)}])}},
                          {"identity": {"city": fact("Eindhoven", 1)}, "forgotten": stone})[0]
    assert "Delft" not in json.dumps(m)
    base = {"d": {"value": "x", "updated": ago(3), "status": "open"}}
    done = {"d": {"value": "x", "updated": ago(0), "status": "done"}}
    assert device_sync.merge({"followups": base}, {"followups": done}, {"followups": {}})[0]["followups"] == done


def test_a_late_message_from_the_phone_does_not_undo_a_newer_fact():
    start(identity={"city": fact("Singapore", 1)})
    late = {"id": 1, "op": "set", "cat": "identity", "key": "city", "value": "Delft", "updated": ago(4)}
    for _ in range(2):
        phone_brain._apply([late])
    e = mm.load_memory()["identity"]["city"]
    assert e["value"] == "Singapore" and e["was"] == [{"value": "Delft", "until": ago(1)}]
    phone_brain._apply([{**late, "value": "Eindhoven", "updated": ago(0), "at": time.time()},
                        {"id": 3, "op": "set", "cat": "notes", "key": "odd", "value": "ok", "updated": "??", "at": "x"}])
    m = mm.load_memory()
    assert m["identity"]["city"]["value"] == "Eindhoven" and m["notes"]["odd"]["value"] == "ok"
    phone_brain._apply([{"id": 4, "op": "del", "cat": "identity", "key": "lives_in"}])
    assert "city" not in mm.load_memory()["identity"]


def test_a_late_message_from_the_phone_does_not_undo_a_newer_wish():
    start(relationships={"sarah_job": fact("works at Shell", 9)}, identity={"city": fact("Singapore", at=int(time.time()))})
    recall.forget("Sarah")
    old = {"id": 1, "op": "set", "cat": "relationships", "key": "sarah_job", "value": "Sarah is a lawyer",
           "updated": ago(0), "at": time.time() - 3600}
    phone_brain._apply([old, {"id": 2, "op": "del", "cat": "identity", "key": "city", "at": time.time() - 2 * 86400}])
    m = mm.load_memory()
    assert not m["relationships"] and m[mm.FORGOTTEN], "forgotten here after it was said there"
    assert m["identity"]["city"]["value"] == "Singapore", "said again here after it was forgotten there"
    phone_brain._apply([{**old, "at": time.time() + 5}, {"id": 4, "op": "del", "cat": "identity", "key": "city", "at": time.time() + 5}])
    m = mm.load_memory()
    assert m["relationships"]["sarah_job"]["value"] == "Sarah is a lawyer" and not m["identity"]


def test_two_spellings_from_two_devices_become_one_again():
    start(preferences={"favourite_color": fact("red", 5), "favorite_colour": fact("blue", 2)})
    say("favorite_color", "green", "preferences")
    (e,), = [list(mm.load_memory()["preferences"].values())]
    assert e["value"] == "green" and {w["value"] for w in e["was"]} == {"red", "blue"}, e


# ── size ──────────────────────────────────────────────────────────────────────
def test_a_full_memory_drops_guesses_before_what_you_said():
    fill = {f"g{i}": fact("x" * 300, 1, source="auto") for i in range(700)}
    start(identity={"name": fact("Sam", 3000)}, notes={"told": fact("the spare key is with Wei", 2000), **fill})
    m = mm.load_memory()
    assert len(json.dumps(m, ensure_ascii=False)) <= mm.MEMORY_MAX_CHARS
    assert m["identity"]["name"] and m["notes"]["told"] and len(m["notes"]) > 400


def test_nothing_is_lost_by_reading_an_existing_memory():
    m = start(identity={"city": fact("Delft"), "lives_in": fact("Singapore")}, hobbies={"a": fact("b")},
              relations={"r_1": fact("Ayse | works at | ASML")}, notes={"plain": "text"})
    before = copy.deepcopy(m)
    mm.format_memory_for_prompt(m), mm.search_memory("x"), checkup.checkup(), mentions.related_facts("Ayse and Delft", m)
    assert m == before == mm.load_memory()


def test_a_big_memory_stays_quick():
    start(notes={f"topic{i % 97}_{i}": fact(f"thing {i} about subject {i % 53} and place {i % 31}", i % 300) for i in range(1500)})
    mm.search_memory("warm up")
    t = time.perf_counter()
    mm.search_memory("what about subject 12 and place 7")
    extract._known(mm.load_memory(), "many words " + " ".join(f"word{i}" for i in range(250)))
    checkup.checkup()
    assert time.perf_counter() - t < 4, time.perf_counter() - t


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                t0 = time.perf_counter()
                fn()
                print("PASS", name, f"{time.perf_counter() - t0:.2f}s")
            except Exception as e:
                import traceback
                failed += 1
                print("FAIL", name, repr(e))
                traceback.print_exc()
    sys.exit(1 if failed else 0)
