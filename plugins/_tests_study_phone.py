"""
Quizzes on the phone alone, the PC's side:  python -m plugins._tests_study_phone

core/study_cases.json holds the rules both sides follow; the phone's StudyTest.kt reads the same file.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp()).resolve()
store.folder = lambda: TMP

from core import gemini, hub_role, phone_brain, phone_files            # noqa: E402
from memory.documents import Hit                                       # noqa: E402
from memory.sections import Section                                    # noqa: E402
from plugins import _revision as revision, _study_phone as phone, _study_quiz as sq, flashcards, study_coach  # noqa: E402

phone.WAITING = TMP / "waiting.json"
CASES = json.loads((Path(__file__).resolve().parent.parent / "core" / "study_cases.json").read_text(encoding="utf-8"))
TODAY = dt.date.today()
FAILS: list[str] = []
pause = threading.Event()              # time.sleep is replaced in one test


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def fresh() -> None:
    (TMP / sq.FILE).unlink(missing_ok=True)
    sq._marks.clear()


def topics() -> dict:
    return {t["topic"]: t for t in store.load(sq.FILE, sq.EMPTY)["topics"]}


def test_rules() -> None:
    for a, b, want in CASES["same_topic"]:
        check(f"same topic: {a} / {b}", sq._same_topic(a, b) is want)
    for a, b, want in CASES["same_question"]:
        check(f"same question: {a} / {b}", sq._same_question(a, b) is want)
    for a, b, want in CASES["contains"]:
        check(f"contains: {a} / {b}", sq._contains(a, b) is want)
    for said, want in CASES["blank"]:
        check(f"blank: {said!r}", flashcards.blank(said) is want)
    for answer, said, want in CASES["auto_grade"]:
        check(f"clear: {answer} / {said}", flashcards.auto_grade(answer, said) is want)
    for c in CASES["sm2"]:
        check(f"sm2 {c['card']}", flashcards.sm2(dict(c["card"]), c["q"], dt.date.fromisoformat(c["day"])) == c["after"])
    hits = [Hit(1, f, w, 0, t) for f, w, t in CASES["checked"]["passages"]]
    for raw, want in CASES["checked"]["cases"]:
        got = sq._checked(raw, hits)
        check(f"checked: {raw}", (got and {k: got[k] for k in want}) == want if want else got is None, got)
    fresh()
    for (q, f, topic, place, v, day), after in zip(CASES["record"]["marks"], CASES["record"]["after"]):
        sq.record({"id": q, "question": topic, "topic": topic, "path": f, "where": f"{f}, {place}"}, v, dt.date.fromisoformat(day))
        check(f"record {q} {v} {day}", store.load(sq.FILE, sq.EMPTY)["topics"] == after)
    check("due", [t["topic"] for t in sq.due(dt.date.fromisoformat(CASES["due"]["day"]))] == CASES["due"]["topics"])
    check("weakest", [t["topic"] for t in sq.weakest(5)] == CASES["weakest"])
    fresh()
    asked: list[str] = []
    with mock.patch.object(gemini, "as_json", lambda p, **k: asked.append(p) or []):
        sq._ask(Section("Optics", hits[0].path, hits), CASES["ask"]["count"], CASES["ask"]["avoid"])
        sq._model_verdict(CASES["mark"]["question"], CASES["mark"]["said"])
    check("the prompt that asks", asked[0] == CASES["ask"]["prompt"])
    check("the prompt that marks", asked[1] == CASES["mark"]["prompt"])


def mark(n: int, q: str, verdict: str, day=TODAY, topic="Gain", file="Lasers.md") -> dict:
    return {"id": n, "q": q, "file": file, "topic": topic, "place": "notes", "verdict": verdict, "day": day.isoformat()}


def test_marks() -> None:
    fresh()
    first = {"from": "phone-a", "marks": [mark(1, "x1", "right"), mark(2, "x2", "wrong")], "last": 2}
    r = phone.exchange(first)
    t = topics()["Gain"]
    check("marks from the phone count", (t["right"], t["wrong"], t["file"], t["place"], r["study_ack"]) == (1, 1, "Lasers.md", "notes", 2), t)
    check("and the topic goes back", r["study"]["topics"] == [t])
    sq._marks.clear()                                      # Jarvis was started again
    phone.exchange(first)
    check("the same marks again count once", topics()["Gain"]["right"] == 1 and topics()["Gain"]["wrong"] == 1, topics())
    phone.exchange({"from": "phone-b", "marks": [mark(1, "y1", "right")], "last": 1})
    check("another phone has numbers of its own", topics()["Gain"]["right"] == 2)
    r = phone.exchange({"from": "phone-a", "last": 6, "marks": [
        {"id": 3}, {**mark(4, "x4", "right"), "day": "soon"}, {**mark(5, "x5", "brilliant")}, "nonsense",
        mark(6, "x6", "partly", TODAY + dt.timedelta(days=30), "Pumping", "../../Lasers.md")]})
    check("a broken one doesn't hold up the rest", topics()["Pumping"]["partly"] == 1 and r["study_ack"] == 6, topics())
    check("a phone whose clock is ahead", topics()["Pumping"]["last"] == TODAY.isoformat())
    check("a file is a name, not a path", topics()["Pumping"]["file"] == "Lasers.md")
    with mock.patch.object(phone, "MAX_MARKS", 2):
        r = phone.exchange({"from": "phone-c", "marks": [mark(n, f"c{n}", "right", topic="Mirrors") for n in (1, 2, 3)], "last": 3})
    check("more than fit in one go: the rest is asked for again", r["study_ack"] == 2 and topics()["Mirrors"]["right"] == 2, r["study_ack"])
    check("nothing to hear, nothing acknowledged", "study_ack" not in phone.exchange(None))
    with mock.patch.object(store, "save", side_effect=OSError("locked")):
        check("not saved is not acknowledged", phone_brain._study({"study": {"from": "phone-a", "marks": [mark(7, "z", "right")], "last": 7}}) == {})
    with mock.patch.object(hub_role, "is_box", lambda: True):
        check("a hub without a study coach leaves them with the phone", phone_brain._study({"study": first}) == {})
    check("it is part of what the phone is told", "topics" in phone_brain._study({})["study"])


def test_dates() -> None:
    now = dt.datetime.now().astimezone()
    exam = {"title": "Optics exam", "subject": "Optics", "date": TODAY + dt.timedelta(days=9), "weight": None, "course": None}
    def s(h, **k): return {"title": f"in {h}", "topics": ["Gain"], "kind": "learn", "start": now + dt.timedelta(hours=h), "end": now + dt.timedelta(hours=h + 1), **k}
    revision._save("optics", {"exam": exam, "booked": True, "not_covered": [], "sessions": [s(-30), s(50), s(2, event_id="e")]}, TODAY)
    got = phone.known(now)["sessions"]
    check("the coming sessions, in order", [(x["title"], x["booked"]) for x in got] == [("in 2", True), ("in 50", False)], got)
    check("with the exam", got[0]["exam"] == "Optics exam" and got[0]["exam_date"] == exam["date"].isoformat())
    json.dumps(got)


class Link:
    def __init__(self, abilities=(phone.ABILITY,), answer=None):
        self.abilities, self.answer, self.got = list(abilities), answer or {"ok": True}, []

    def phone_info(self): return {"abilities": self.abilities} if self.abilities is not None else None

    def call_phone_sync(self, action, args, timeout):
        if isinstance(self.answer, Exception):
            raise self.answer
        path = phone_files.offered(args["id"])
        self.got.append((action, json.loads(path.read_text(encoding="utf-8")), path.stat().st_size == args["size"], path))
        return self.answer


PART = Section("Chapter 3: Diffraction", str(TMP / "Optics.pdf"), [
    Hit(1, str(TMP / "Optics.pdf"), "page 12", 12, "A narrow slit spreads light."), Hit(1, str(TMP / "Optics.pdf"), "page 13", 13, " "),
    Hit(1, str(TMP / "Optics.pdf"), "page 14", 14, "λ sets the scale.", True)])


def test_carry() -> None:
    link = Link()
    with mock.patch.object(phone_files, "_link", lambda: link), mock.patch.object(study_coach, "_fresh", lambda: None), \
            mock.patch.object(study_coach, "_find", lambda about, file: (PART, []) if "3" in about else (None, [])):
        r = study_coach.run({"action": "to_phone", "about": "chapter 3"})
        check("a chapter goes to the phone", "on the phone now" in r and len(link.got) == 1, r)
        action, sent, whole, path = link.got[0]
        check("with where it says so, without the folders", action == phone.ABILITY and whole and sent["file"] == "Optics.pdf" and str(TMP) not in json.dumps(sent)
              and [p["where"] for p in sent["passages"]] == ["page 12", "page 14 (recognised text)"], sent)
        check("nothing of it stays behind", not path.exists() and not path.parent.exists())
        check("asked again it replaces", phone.bundle(PART)["id"] == sent["id"])
        check("nothing found", "nothing about that" in study_coach.run({"action": "to_phone", "about": "poetry"}))
        check("nothing said", "Which chapter" in study_coach.run({"action": "to_phone"}))
        link.answer = {"ok": False, "text": "the phone holds 60 chapters already"}
        check("the phone's reason is passed on", "60 chapters" in study_coach.run({"action": "to_phone", "about": "chapter 3"}) and not phone._read())
        link.abilities = ["receive_file"]
        check("an old app", "too old" in study_coach.run({"action": "to_phone", "about": "chapter 3"}))
        link.abilities, link.answer = [phone.ABILITY], RuntimeError("gone")
        check("a link that breaks: it waits", "isn't linked" in study_coach.run({"action": "to_phone", "about": "chapter 3"}))
        link.abilities = None
        study_coach.run({"action": "to_phone", "about": "chapter 3"})
        rows = phone._read()
        check("once, and only the request", len(rows) == 1 and "slit" not in phone.WAITING.read_text(encoding="utf-8"), rows)
        find = lambda about, file: study_coach._part(about, file)[0]             # noqa: E731
        check("no phone, nothing goes", phone.deliver(find) == 0 and phone._read())
        link.abilities, link.got = [phone.ABILITY], []
        check("still broken: it goes on waiting", phone.deliver(find) == 0 and len(phone._read()) == 1)
        link.answer = {"ok": True}
        with mock.patch.object(time, "sleep", lambda s: None):
            study_coach.on_phone_linked()
            for _ in range(200):
                if not phone._read():
                    break
                pause.wait(0.02)
        check("linked: it goes", len(link.got) == 1 and not phone._read())
        big = Section("All", PART.path, [Hit(1, PART.path, "", 0, "x" * (phone.MAX_CHARS + 1))])
        for part, why in ((big, "too much"), (Section("None", PART.path, []), "no text")):
            try:
                phone.carry(part, "a", "b")
                check(why, False)
            except ValueError as e:
                check(f"refused: {why}", why in str(e))


if __name__ == "__main__":
    for test in (test_rules, test_marks, test_dates, test_carry):
        test()
    print(f"\n{'FAILED: ' + '; '.join(FAILS) if FAILS else 'all good'}")
    sys.exit(bool(FAILS))
