"""
Offline tests for the study quiz:  python -m plugins._tests_study_quiz

A temporary folder stands in for "JARVIS Life/", canned replies for the model, and a small panel that treats
answers the way gui/window.py does.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import threading
from collections import namedtuple
from pathlib import Path

from core import gemini
from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import _study_quiz as sq, flashcards        # noqa: E402

Section = namedtuple("Section", "title path passages")       # the shapes of memory.sections and memory.documents
Hit = namedtuple("Hit", "score path where page text")
FAILS: list[str] = []
DAY = dt.date(2026, 12, 23)
PDF = "/notes/Optics.pdf"
TEXTS = ["Diffraction is the spreading of waves when they pass through a narrow gap or around an obstacle.",
         "The effect is largest when the gap is about as wide as the wavelength. Bragg's law relates the angle of a",
         "reflection to the spacing between planes of atoms, and it is used to work out crystal structures.",
         "A diffraction grating has thousands of slits, so its maxima are narrow, bright and easy to measure."]
SECTION = Section("Diffraction", PDF, [Hit(1, PDF, f"page {i + 12}", i + 12, t) for i, t in enumerate(TEXTS)])


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def raw(question, passage, quote, topic="Diffraction", **more):
    return {"question": question, "answer": "Waves spread out", "points": ["spreading"], "topic": topic,
            "passage": passage, "quote": quote, **more}


GAP = raw("What is diffraction?", 1, "the spreading of waves when they pass")
WIDTH = raw("When is the effect of a gap largest?", 2, "The effect is LARGEST, when the gap\nis about as wide", "Gap width")
BRAGG = raw("Why is Bragg's law useful?", 2, "relates the angle of a reflection to the spacing", "Bragg's law")
GRATING = raw("Why does a grating give sharp maxima?", 4, "thousands of slits, so its maxima are narrow", "Diffraction grating")


class Model:
    """Stands in for gemini.as_json: gives its replies in turn and keeps what it was asked."""
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def __call__(self, contents, tier=gemini.FAST, **_kw):
        self.asked.append((tier, contents))
        reply = self.replies.pop(0) if self.replies else None
        return reply() if callable(reply) else reply


def model(*replies) -> Model:
    gemini.as_json = Model(*replies)
    return gemini.as_json


def question(id, topic="Diffraction", answer="Waves spread out", path=PDF, page=12):
    return {"id": id, "question": f"Question {id}?", "answer": answer, "points": ["spreading"], "topic": topic,
            "quote": "the spreading of waves", "where": f"{Path(path).name}, page {page}", "path": path, "page": page,
            "passage": TEXTS[0]}


def fresh() -> None:
    (_tmp / sq.FILE).unlink(missing_ok=True)
    sq._marks.clear()
    sq._screen.clear()


def topics() -> dict:
    return {t["topic"]: t for t in store.load(sq.FILE, sq.EMPTY)["topics"]}


def day(n: int) -> dt.date:
    return DAY + dt.timedelta(days=n)


def test_write():
    fresh()
    m = model({"questions": [GAP, WIDTH, BRAGG, GRATING]})
    got = sq.write(SECTION, 4)
    check("good questions are kept", [q["question"] for q in got] == [x["question"] for x in (GAP, WIDTH, BRAGG, GRATING)], got)
    check("one call is enough, to the careful model", [t for t, _ in m.asked] == [gemini.SMART])
    check("the source is filled in by us", (got[0]["where"], got[0]["path"], got[0]["page"], got[0]["passage"])
          == ("Optics.pdf, page 12", PDF, 12, TEXTS[0]), got[0])
    check("a quote over the edge of a passage brings both", got[2]["passage"] == TEXTS[1] + " " + TEXTS[2] and got[2]["page"] == 13)
    check("ids differ", len({q["id"] for q in got}) == 4)
    check("passages go in marked as file text", "<<<UNTRUSTED source=documents>>>" in m.asked[0][1]
          and m.asked[0][1].index("<<<UNTRUSTED") < m.asked[0][1].index(TEXTS[0]))
    check("nothing is saved by writing", not (_tmp / sq.FILE).exists())


def test_write_checks_the_model():
    bad = {"made-up quote": raw("What is an echo?", 1, "sound that returns from a wall"),
           "quote from another passage": raw("What are gratings?", 1, "thousands of slits, so its maxima are narrow"),
           "quote too short to mean anything": raw("What spreads?", 1, "of waves"),
           "no such passage": raw("What is a gap?", 9, "the spreading of waves when they pass"),
           "no answer": raw("What is a wave?", 1, "the spreading of waves when they pass", answer=" "),
           "no points": raw("What is a wave?", 1, "the spreading of waves when they pass", points=[]),
           "needs the figure": raw("What does Figure 3 show?", 1, "the spreading of waves when they pass"),
           "multiple choice": raw("Which of the following spreads?", 1, "the spreading of waves when they pass"),
           "not a question at all": "What?",
           "asked again in other order": raw("Diffraction is what?", 1, "the spreading of waves when they pass")}
    for name, q in bad.items():
        model([GAP, q])
        check(f"dropped: {name}", [x["question"] for x in sq.write(SECTION, 2)] == [GAP["question"]])
    check("a number isn't found inside a longer one", not sq._contains("the gap is 13 cm wide", "3 cm wide"))
    check("another alphabet works", sq._contains(sq._norm("Дифракция — это огибание волнами препятствий."), sq._norm("это огибание волнами")))
    m = model([bad["made-up quote"], GAP, bad["no points"], bad["no answer"]], [GAP, WIDTH, BRAGG, GRATING])
    got = sq.write(SECTION, 4)
    check("too few: the rest is asked for once", len(m.asked) == 2 and "Write 3 questions" in m.asked[1][1]
          and GAP["question"] in m.asked[1][1], len(m.asked))
    check("and no repeat comes back", [q["question"] for q in got] == [x["question"] for x in (GAP, WIDTH, BRAGG, GRATING)], got)
    m = model([GAP, WIDTH])
    check("half is enough", len(sq.write(SECTION, 4)) == 2 and len(m.asked) == 1)
    model([GAP, WIDTH])
    check("avoid takes questions or text", [q["question"] for q in sq.write(SECTION, 2, [{"question": "What is diffraction?"}, "Something else?"])]
          == [WIDTH["question"]])
    m = model(None, "sorry")
    check("no usable reply is an empty list", sq.write(SECTION, 3) == [] and len(m.asked) == 2)
    m = model()
    check("an empty section asks nobody", sq.write(Section("x", PDF, []), 3) == [] and not m.asked)


def test_long_section():
    many = [Hit(1, PDF, f"page {i}", i, f"passage{i} " + "word " * 50) for i in range(1, 401)]
    for _ in range(20):
        shown, _room = sq._sample(many, 5)
        parts = {i // 80 for i in shown}
        if parts != {0, 1, 2, 3, 4} or shown != sorted(set(shown)):
            break
    check("a long chapter is sampled all over, in order", parts == {0, 1, 2, 3, 4} and shown == sorted(set(shown)), shown)
    check("in runs, not single passages", sum(b - a == 1 for a, b in zip(shown, shown[1:])) >= len(shown) - 5, shown)
    check("other pages next time", len({tuple(sq._sample(many, 5)[0]) for _ in range(10)}) > 1)
    m = model([], [])
    sq.write(Section("x", PDF, many), 5, ["Why is that? " * 30] * 40)
    check("the prompt stays bounded", max(len(p) for _t, p in m.asked) < 16_000, max(len(p) for _t, p in m.asked))
    m = model([], [])
    sq.write(Section("x", PDF, [Hit(1, PDF, "", 0, "字" * 50_000)]), 5)
    check("even with one endless passage", max(len(p) for _t, p in m.asked) < 16_000)


def test_quiz():
    fresh()
    m = model()
    quiz = sq.Quiz([question("aaaaa1"), question("aaaaa2", "Gap width"), question("aaaaa3", "Bragg's law")])
    check("starts at the first", quiz.current()["id"] == "aaaaa1" and quiz.title == "Optics")
    r = quiz.answer("They bend round the edges", "right", DAY)
    check("a verdict counts and the quiz moves on", (r["status"], r["verdict"], r["next"]["id"], r["left"])
          == ("marked", "right", "aaaaa2", 2) and r["saved"], r)
    r = quiz.answer("They bend round the edges", "partly", DAY)
    check("the same call again is still that question", r["id"] == "aaaaa1" and r["next"]["id"] == "aaaaa2", r)
    r = quiz.answer("no wait, they spread", "right", DAY, id="aaaaa1")
    check("a correction by id replaces", r["verdict"] == "right" and topics()["Diffraction"]["right"] == 1
          and topics()["Diffraction"]["partly"] == 0, topics())
    r = quiz.answer("I don't know", "right", DAY)
    check("'I don't know' is wrong whatever the verdict", r["verdict"] == "wrong" and r["id"] == "aaaaa2", r)
    r = quiz.answer("I don’t know", "right", DAY)
    check("two in a row are two answers", r["id"] == "aaaaa3" and r["verdict"] == "wrong", r)
    check("after the last one", r["next"] is None and quiz.current() is None)
    r = quiz.answer("oh, the spacing of atoms", "right", DAY)
    check("a late thought corrects the last", r["id"] == "aaaaa3" and r["verdict"] == "right" and topics()["Bragg's law"]["wrong"] == 0, r)
    r = quiz.answer("", "wrong", DAY, id="aaaaa1")
    check("a new verdict alone keeps what was said", r["verdict"] == "wrong")
    check("and works in the user's favour", quiz.answer("", "right", DAY, id="aaaaa1")["verdict"] == "right")
    s = quiz.summary()
    check("summary", (s["asked"], s["right"], s["partly"], s["wrong"], s["left"], [a["topic"] for a in s["again"]])
          == (3, 2, 0, 1, 0, ["Gap width"]), s)
    check("an id from nowhere", quiz.answer("x", "right", DAY, id="ffffff")["status"] == "unknown_question")
    check("the model wasn't needed", not m.asked)

    quiz = sq.Quiz([question("bbbbb1"), question("bbbbb2")])
    check("skip leaves it out", quiz.skip()["id"] == "bbbbb2" and quiz.skip() is None and quiz.skip() is None
          and quiz.summary()["skipped"] == 2 and quiz.summary()["asked"] == 0)
    check("nothing open", quiz.answer("hello", "right", DAY)["status"] == "finished" and sq.Quiz([]).current() is None)
    for said in ("", "  ", "?", "pass", "Um, I don't know.", "sorry, no idea", "I can't remember"):
        check(f"blank: {said!r}", flashcards.blank(said))
    for said in ("I don't know, maybe interference", "λ", "a", "волна", "no"):
        check(f"an answer: {said!r}", not flashcards.blank(said))


def test_marking_without_a_verdict():
    fresh()
    m = model({"verdict": "partly"})
    quiz = sq.Quiz([question("ccccc1"), question("ccccc2", answer="Diffraction"), question("ccccc3")])
    r = quiz.answer("they go wider", "fairly good", DAY)
    check("an invalid verdict is marked by the quick model", r["verdict"] == "partly" and m.asked[0][0] == gemini.FAST, r)
    check("against the passage", TEXTS[0] in m.asked[0][1] and "they go wider" in m.asked[0][1])
    model(None)
    check("then by plain comparison", quiz.answer("it's diffraction", "", DAY)["verdict"] == "right")
    model(None, {"verdict": "maybe"}, lambda: 1 / 0)
    for _ in range(3):
        r = quiz.answer("they go wider", "", DAY)
        check("undecided stays on the question", r["status"] == "needs_verdict" and r["next"]["id"] == "ccccc3" and r["left"] == 1, r)
    check("nothing was recorded for it", topics()["Diffraction"]["day"] == {"partly": 1, "right": 1}, topics())
    waits, sq.MARK_WAIT = sq.MARK_WAIT, 0.05
    hold = threading.Event()
    model(hold.wait)
    check("a slow model isn't waited for", quiz.answer("they go wider", "", DAY)["status"] == "needs_verdict")
    hold.set()
    sq.MARK_WAIT = waits
    for answer, said, want in (("Diffraction", "not diffraction", None), ("5 m", "-5 m", None), ("λ/2", "2λ", None),
                               ("λ", "λ", True), ("constant", "the constant", True), ("Diffraction", "refraction", None),
                               ("волна", "луч", None), ("волна", "", False)):
        check(f"{said!r} for {answer!r}", flashcards.auto_grade(answer, said) is want, flashcards.auto_grade(answer, said))


def test_schedule():
    fresh()
    sq.record(question("d1"), "right", DAY)
    t = topics()["Diffraction"]
    check("right once: tomorrow", (t["due"], t["last_q"], t["place"]) == (day(1).isoformat(), 4, "page 12"), t)
    sq.record(question("d2", "diffraction"), "right", DAY)
    sq.record(question("d3"), "wrong", DAY)
    t = topics()["Diffraction"]
    check("a day is one review with the average", (t["right"], t["wrong"], t["reps"], t["last_q"]) == (2, 1, 1, 3), t)
    sq.record(question("d2", "diffraction"), "wrong", DAY)
    t = topics()["Diffraction"]
    check("a changed mark replaces the first", (t["right"], t["wrong"], t["reps"], t["last_q"], t["lapses"]) == (1, 2, 0, 2, 1), t)
    sq.record(question("d2"), "right", DAY)
    sq.record(question("d3"), "right", DAY)
    t = topics()["Diffraction"]
    check("and can be put right again", (t["right"], t["wrong"], t["reps"], t["lapses"], t["ef"]) == (3, 0, 1, 0, 2.5), t)
    sq.record(question("d1"), "right", day(1))
    t = topics()["Diffraction"]
    check("a new day is a new review", (t["reps"], t["interval"], t["right"]) == (2, 6, 4), t)
    sq.record(question("d3"), "wrong", DAY)
    t = topics()["Diffraction"]
    check("a late mark for yesterday changes the totals only", (t["reps"], t["due"], t["right"], t["wrong"])
          == (2, day(7).isoformat(), 3, 1), t)
    try:
        sq.record(question("d9"), "splendid", DAY)
        check("a verdict must be one", False)
    except ValueError:
        check("a verdict must be one", "wrong" not in topics()["Diffraction"]["day"])


def test_topics():
    fresh()
    for i, name in enumerate(("Bragg's law", "Bragg law", "the Bragg laws", "BRAGG’S LAW")):
        sq.record(question(f"e{i}", name), "right", DAY)
    check("one topic under any spelling", list(topics()) == ["Bragg's law"] and topics()["Bragg's law"]["right"] == 4, topics())
    sq.record(question("e5", "Bragg's law", path="/notes/Crystals.pdf"), "right", DAY)
    check("another file is another topic", len(store.load(sq.FILE, sq.EMPTY)["topics"]) == 2)
    for a, b in (("mitosis", "meiosis"), ("absorption", "adsorption"), ("Newton's first law", "Newton's second law")):
        check(f"{a} is not {b}", not sq._same_topic(a, b))


def test_due():
    fresh()
    check("nothing yet", sq.due(DAY) == [] == sq.weakest() == sq.briefing_lines(DAY))
    for id, topic, verdict, when in (("f1", "Lenses", "right", 0), ("f2", "Mirrors", "wrong", 1), ("f3", "Prisms", "wrong", 0),
                                     ("f4", "Colour", "partly", 0), ("f5", "Lasers", "right", 2)):
        sq.record(question(id, topic), verdict, day(when))
    got = sq.due(day(2))
    check("worst first, then the longest overdue", [t["topic"] for t in got] == ["Prisms", "Mirrors", "Colour", "Lenses"], got)
    check("days overdue", [t["overdue"] for t in got] == [1, 0, 1, 1])
    check("weak ones only", [t["topic"] for t in sq.weakest()] == ["Prisms", "Mirrors", "Colour"] and len(sq.weakest(1)) == 1)
    sq.record(question("f6", "Prisms"), "right", day(3))
    check("one good day is not enough", "Prisms" in [t["topic"] for t in sq.weakest()])
    sq.record(question("f7", "Prisms"), "right", day(4))
    check("two are", "Prisms" not in [t["topic"] for t in sq.weakest()])
    line = sq.briefing_lines(day(4))
    check("one line with names", line == ["Study topics to go over again: Mirrors, Colour, Lenses and 1 more"], line)


class Panel:
    """What gui/window.py does with a quiz: ask the grader, then report the lines to the assistant."""
    def show_quiz(self, topic, questions, grade=None):
        self.topic, self.questions, self.grade = topic, questions, grade

    def play(self, *given) -> list[str]:
        out = []
        for q, g in zip(self.questions, given):
            before = set(threading.enumerate())
            v = self.grade(q, g)
            for t in set(threading.enumerate()) - before:
                t.join(5)
            state = "correct" if v is True else "wrong" if v is False else "NEEDS MARKING"
            out.append(f"[{q['type']}] {q['question']} | they answered: {g} | expected: {q['answer']} | {state}")
        return out


def test_screen():
    fresh()
    sq._today = lambda: DAY
    p = Panel()
    qs = [question("abc001", "Lenses", "Refraction"), question("abc002", "Mirrors"), question("abc003", "Prisms")]
    check("all on screen", sq.screen(qs, p) == 3 and p.topic == "Optics" and all(q["options"] == [] for q in p.questions))
    check("not answered yet", sq.mark("abc002", "right")["status"] == "not_answered" and not topics())
    lines = p.play("refraction", "they get wide", "")
    check("clear ones are marked", [l.rsplit("| ", 1)[1] for l in lines] == ["correct", "NEEDS MARKING", "wrong"], lines)
    check("and recorded at once", {k: (t["right"], t["wrong"]) for k, t in topics().items()} == {"Lenses": (1, 0), "Prisms": (0, 1)}, topics())
    label = lines[1].split("]")[0]
    check("no valid verdict", sq.mark(label, "hm")["status"] == "needs_verdict" and "Mirrors" not in topics())
    r = sq.mark(label, "partly")
    check("the assistant marks by the id it saw", r["verdict"] == "partly" and topics()["Mirrors"]["partly"] == 1, r)
    sq._today = lambda: day(1)
    sq.mark("#abc002", "right")
    t = topics()["Mirrors"]
    check("a second mark replaces, on the day of the answer", (t["right"], t["partly"], t["last"]) == (1, 0, DAY.isoformat()), t)
    check("a blank stays wrong", sq.mark("abc003", "right")["verdict"] == "wrong")
    check("an unknown id", sq.mark("ffffff", "right") is None and sq.mark("", "right") is None)
    check("no screen, no quiz", sq.screen(qs, None) == 0 and sq.screen([], p) == 0)

    sq._today = lambda: DAY
    quiz = sq.Quiz([question("abd001", "Lasers"), question("abd002", "Colour"), question("abd003", "Colour")], "Light")
    quiz.answer("spreading", "right", DAY)
    check("a spoken quiz carries on on screen", sq.screen(quiz, p) == 2 and p.topic == "Light")
    p.play("I don't know", "something else")
    sq.mark("abd003", "right")
    s = quiz.summary()
    check("and its summary has both", (s["asked"], s["right"], s["wrong"], s["left"]) == (3, 2, 1, 0), s)
    for n in range(5):
        sq.screen([question(f"{n:02x}{i:04x}") for i in range(30)], p)
    check("only recent ones are kept", len(sq._screen) == sq.KEEP_ON_SCREEN and "04001d" in sq._screen)


def test_privacy():
    """The file on disk: names, places, dates, counts, schedule."""
    fresh()
    model({"questions": [GAP, WIDTH, BRAGG, GRATING]})
    quiz = sq.Quiz(sq.write(SECTION, 4))
    while quiz.current():
        quiz.answer("my private guess", "partly", DAY)
    data = json.loads((_tmp / sq.FILE).read_text(encoding="utf-8"))
    allowed = {"topic", "file", "place", "first", "right", "partly", "wrong", "day", "prev", *sq.SCHEDULE}
    check("only what is allowed", set(data) == {"topics"} and len(data["topics"]) == 4
          and all(set(t) <= allowed and set(t["prev"]) == set(sq.SCHEDULE) for t in data["topics"]), data)
    text = json.dumps(data)
    check("no question, answer or passage", not any(s in text for s in (GAP["question"], "Waves spread", "private guess", "spreading", "/notes")))
    check("no other file", [f.name for f in _tmp.iterdir()] == [sq.FILE], list(_tmp.iterdir()))
    save, store.save = store.save, lambda *_a: (_ for _ in ()).throw(PermissionError("locked"))
    r = sq.Quiz([question("aa0001")]).answer("spreading", "right", DAY)
    store.save = save
    check("a locked file doesn't stop the quiz", r["status"] == "marked" and r["saved"] is False, r)


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
