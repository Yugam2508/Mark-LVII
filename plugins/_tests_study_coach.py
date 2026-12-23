"""
The study coach from the request to the result:  python -m plugins._tests_study_coach

Real files read by the real index, a made-up model and calendar. The parts have tests of their own
(memory/_tests_sections.py, _tests_study_quiz.py, _tests_revision.py).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp()).resolve()
NOTES, LIFE = TMP / "Notes", TMP / "Notes" / "JARVIS Life"
LIFE.mkdir(parents=True)
store.folder = lambda: LIFE

from core import addons, confirm, gemini, private_talk                                       # noqa: E402
from memory import documents as docs                                                       # noqa: E402
from plugins import _day_plan, _revision as rv, _study_quiz as sq, _tests_day_plan as tdp   # noqa: E402
from plugins import calendar_control as cal, flashcards, grade_tracker as gt               # noqa: E402
from plugins import knowledge_base as kb, study_coach as sc, study_timer                   # noqa: E402

store.folder = lambda: LIFE                   # _tests_day_plan has set its own
docs.DB_FILE = TMP / "documents.db"
docs._engine = lambda: None
kb._folder = lambda: NOTES
kb._extra_folders = lambda: []
kb.OLD_INDEX = TMP / "old.json"
cal._hours = lambda: (dt.time(8, 0), dt.time(22, 0))
study_timer.LOG_FILE = TMP / "study_log.json"
confirm.bind(lambda *a: None, lambda: None)
FAILS: list[str] = []
TODAY = dt.date.today()
told: list[str] = []
addons.notify = lambda title, text, instruction, **kw: told.append(instruction) or "said"


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


(NOTES / "Optics.md").write_text("""# Chapter 1: Rays
Light travels in straight lines in a uniform medium. The angle of incidence equals the angle of reflection for a mirror.
# Chapter 2: Lenses
A converging lens brings parallel rays together at its focal point. A short focal length means a strong lens.
# Chapter 3: Diffraction
A narrow slit spreads light out more than a wide slit. The first minimum lies where the path difference is one wavelength.
## Gratings
A grating with more lines per millimetre separates the colours further. Red light is bent further than blue light by a grating.
""", encoding="utf-8")
(NOTES / "Biology.md").write_text("# Chapter 3: Cells\nThe mitochondrion releases energy from glucose in every animal cell.\n"
                                  "# Chapter 4: Genes\nA gene is a stretch of DNA that codes for a protein.\n", encoding="utf-8")


class Panel:
    def __init__(self): self.quiz, self.grade, self.shown = None, None, []
    def show_quiz(self, topic, questions, grade=None): self.quiz, self.grade = questions, grade
    def show_content(self, title, text): self.shown.append((title, text))


class Writer:
    """A model that asks about each sentence it is given, quoting it."""
    slow = 0.0
    calls = 0

    def __call__(self, prompt, **_kw):
        self.calls += 1
        time.sleep(self.slow)
        if "Mark a spoken answer" in prompt:
            return {"verdict": "partly"}
        n = int(re.search(r"Write (\d+)", prompt)[1])
        out = []
        for number, text in re.findall(r"\[(\d+)\] \(.*?\)\n(.*?)(?=\n\n\[|\n<<<END)", prompt, re.S):
            for s in re.findall(r"[A-Z][^.#]+\.", text):
                words = s.split()
                out.append({"question": f"Why is it that {words[-3]} {words[1]} {words[2]}?", "answer": s, "points": [s],
                            "topic": " ".join(words[1:3]), "passage": int(number), "quote": s})
        out = [q for q in out if q["question"] not in prompt]
        return {"questions": out[:n]}


writer = Writer()
gemini.as_json = writer


def qid(text): return re.search(r"\(id ([0-9a-f]{6})\)", text)[1]


def ask(**p): return sc.run(p)


def test_quiz():
    r = ask(action="quiz", about="chapter 3")
    check("two books have a chapter 3: asks", r.startswith("status=ask") and "Optics.md" in r and "Biology.md" in r, r)
    r = ask(action="quiz", about="chapter 3", file="optics", count=3)
    check("the first question", r.startswith("status=done") and "questions=3" in r and "Diffraction" in r, r)
    check("only from that chapter", "mitochond" not in r and "straight lines" not in r and "Optics.md" in r)
    check("marked as private", private_talk._SOURCE.search(r) is not None)
    check("the marking answer is kept apart from the question", "FOR MARKING ONLY" in r)
    first = qid(r)
    r = ask(action="answer", said="light spreads more when the slit is narrow", verdict="right", id=first)
    check("right, and the next one", "verdict=right" in r and qid(r) != first and "left with this one: 2" in r, r)
    second = qid(r)
    r = ask(action="answer", said="I don't know", verdict="right", id=second)
    check("'I don't know' is never right", "verdict=wrong" in r, r)
    third = qid(r)
    r = ask(action="answer", said="something about lines", id=third)
    check("the result at the end", "verdict=partly" in r and "status=done action=study_quiz_over right=1 partly=1 wrong=1" in r, r)
    r = ask(action="answer", said="I did say that", verdict="right", id=second)
    check("a mark can be corrected afterwards", "right=2" in r and "wrong=0" in r, r)
    r = ask(action="answer", said="no, wrong after all", verdict="wrong", id=second)
    saved = (LIFE / sq.FILE).read_text(encoding="utf-8")
    check("three topics kept", len(json.loads(saved)["topics"]) == 3)
    check("no question or passage kept", "Why is it" not in saved and "spreads light out" not in saved)
    check("stop when it is over", "study_quiz_over" in ask(action="stop"))
    check("nothing runs any more", ask(action="answer", said="x").startswith("status=failed"))
    check("nor to skip", ask(action="skip").startswith("status=failed"))


def test_not_found():
    r = ask(action="quiz", about="photosynthesis")
    check("not in the files: says so", r.startswith("status=failed") and "add_folder" in r, r)
    check("nothing said and nothing weak due: asks or takes the weak ones", "status=" in ask(action="quiz"))
    ask(action="stop")
    for said in ("weak", "my weak topics", "what I'm weak at", "the ones I got wrong"):
        check(f"weak: {said}", sc.WEAK.fullmatch(said))
    for said in ("the weak interaction", "weak acids", "chapter 3 again"):
        check(f"not weak: {said}", not sc.WEAK.fullmatch(said))


def test_weak():
    r = ask(action="quiz", about="weak", count=2)
    check("a quiz on what went wrong", r.startswith("status=done") and "Weak topics" in r, r)
    r2 = ask(action="skip")
    check("skip", qid(r2) != qid(r), r2)
    ask(action="stop")
    check("nothing weak in that subject", ask(action="quiz", about="weak", file="biology").startswith("status=ask"))


def test_late():
    sc.WAIT, writer.slow = 0.05, 0.4
    try:
        r = ask(action="quiz", about="lenses")
        check("a slow model: says it is on its way", r.startswith("status=started"), r)
        time.sleep(0.8)
        check("the question arrives by itself", len(told) == 1 and "QUESTION TO ASK" in told[0], told)
        check("and stays private", time.monotonic() < private_talk._until)
        ask(action="stop")
        told.clear()
        ask(action="quiz", about="rays")
        ask(action="stop")
        time.sleep(0.8)
        check("stopped while it was being written: nothing comes", not told and sc._quiz is None, told)
        ask(action="quiz", about="rays")
        ask(action="quiz", about="genes")
        time.sleep(0.9)
        check("asked for another: only that one comes", len(told) == 1 and "DNA" in told[0], told)
    finally:
        sc.WAIT, writer.slow = 4.0, 0.0
        ask(action="stop")


def test_screen():
    panel = Panel()
    addons.player = lambda: panel
    ask(action="quiz", about="chapter 3", file="optics", count=2)
    r = sc.run({"action": "screen"}, player=panel)
    check("on screen", r.startswith("status=started") and len(panel.quiz) == 2, r)
    ask(action="stop")
    q = panel.quiz[0]
    check("an answer the code can't judge", panel.grade(q, "it has to do with the gap") is None)
    r = ask(action="answer", id=q["type"], verdict="partly")
    check("the assistant's verdict is taken by id", "action=study_mark" in r and "saved=true" in r, r)
    check("one not answered yet", "haven't answered" in ask(action="answer", id=panel.quiz[1]["id"], verdict="right"))
    panel.quiz = None
    check("a break quiz", study_timer._quiz("optics") and len(panel.quiz) >= 1)
    check("no notes, no break quiz", not study_timer._quiz("pottery"))


def test_plan():
    google = tdp.Google([tdp.event("x", "Lecture", tdp.at(9), tdp.at(12))])
    _day_plan._svc = lambda: google
    day = TODAY + dt.timedelta(days=12)
    check("no date: asks", ask(action="plan", subject="optics").startswith("status=ask"))
    check("a date nobody can read: asks", ask(action="plan", subject="optics", when="soon").startswith("status=ask"))
    r = ask(action="plan", subject="optics", when=day.isoformat())
    check("one card first", "[CONFIRMATION_PENDING]" in r and "Lenses" in r and "Diffraction" in r, r)
    check("the other book isn't in it", "Cells" not in r)
    check("nothing booked before the yes", len(google.store) == 1 and rv.current() is None)
    card, confirm._pending = confirm._pending, None
    card.run()
    mine = [e for e in google.store.values() if e["summary"].startswith("Revise")]
    check("booked after it", len(mine) >= 4, len(mine))
    check("weak topics come twice", any(s["kind"] == "again" for s in rv.current()["sessions"]))
    check("none on the lecture", all(not (e["start"]["dateTime"] < tdp.at(12).isoformat() and
                                          e["end"]["dateTime"] > tdp.at(9).isoformat()) for e in mine))
    r = ask(action="plan", subject="optics", when=day.isoformat(), missed="lenses")
    check("again: replaces the old plan", "Replaces" in r, r)
    r = ask(action="overview")
    check("overview: the next session", "Next revision" in r, r)
    r = ask(action="cancel_plan")
    check("cancelled", r.startswith("status=done") and len(google.store) == 1, r)
    _day_plan._svc = lambda: None
    r = ask(action="plan", subject="pottery", when=day.isoformat())
    check("no notes on it: asks what it covers", r.startswith("status=ask") and "topics" in r, r)
    r = ask(action="plan", subject="pottery", when=day.isoformat(), topics="glazing; throwing")
    check("without Google: kept, and said", "calendar_read=false" in r and "glazing" in r, r)


def test_overview():
    gt.run({"action": "add_course", "course": "Optics", "target": 70})
    gt.run({"action": "add_assessment", "course": "Optics", "assessment": "midterm", "weight": 40})
    gt.run({"action": "score", "course": "Optics", "assessment": "midterm", "score": "60%"})
    gt.run({"action": "add_assessment", "course": "Optics", "assessment": "final", "weight": 60,
            "due": (TODAY + dt.timedelta(days=9)).isoformat()})
    flashcards.run({"action": "add", "deck": "Physics", "front": "h-bar", "back": "reduced Planck constant"})
    r = ask(action="overview")
    check("exam and the mark it takes", "final in 9 days; 76.7% on what's left reaches the 70% target" in r, r)
    check("flashcards due", "1 flashcard due in Physics" in r)
    check("weak topics", "opics" in r)
    r = ask(action="plan", subject="optics")
    check("the exam date comes from the grades", "no notes" not in r and (TODAY + dt.timedelta(days=9)).isoformat() in r, r)
    check("the briefing takes both", isinstance(sc.briefing_lines(TODAY + dt.timedelta(days=1)), list)
          and any("go over again" in x for x in sc.briefing_lines(TODAY + dt.timedelta(days=1))))


if __name__ == "__main__":
    for fn in (test_quiz, test_not_found, test_weak, test_late, test_screen, test_plan, test_overview):
        fn()
    print("\n" + (f"{len(FAILS)} FAILED: {FAILS}" if FAILS else "all passed"))
    sys.exit(1 if FAILS else 0)
