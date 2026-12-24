"""
Preparing and rehearsing a talk:  python -m plugins._tests_talk_coach

The files, the PowerPoint, the recorder and its made-up sound are real; the models, what is said and the slide show are not.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp(prefix="talk_coach_")).resolve()
store.folder = lambda: TMP

from core import _room_recorder_tests as rt, addons, dictation, gemini, room_recorder as rr, undo     # noqa: E402
from plugins import _talk as T, _writing, citations, co_writer as cw, lecture_notes as ln, paper_finder as pf, talk_coach as tc     # noqa: E402

store.folder = lambda: TMP
dictation.folder = lambda name="Dictations": (TMP / name).mkdir(parents=True, exist_ok=True) or (TMP / name)
rr.FOLDER = TMP / "recordings"
rr.can_listen_here = lambda: True
_writing._user_name = lambda: "Sam"
TOLD: list = []
BAR: list = []


class Screen:
    def show_recording(self, info): BAR.append(info)
    def show_content(self, *a): pass
    def show_notice(self, *a): pass
    def write_log(self, *a): pass


addons.notify = lambda title, text, instruction, **k: TOLD.append(instruction) or "said"
addons._player = Screen()

ESSAY = """# Optical trapping

## Introduction

Light can hold a glass bead without touching it. A focused laser pulls the bead towards the brightest point, and that is how we levitate it in vacuum.
{++Ashkin showed it in 1970.++} The bead is 150 nanometres wide [@ashkin1970, p. 2].

## Feedback cooling

We measure where the bead is and push back with an electric field. The delay of the feedback loop sets the limit of the cooling.
We reached 0.56 quanta of motion in March, which is close to the ground state [source?].

## Outlook

A cold bead feels tiny forces, so it could look for dark matter or test gravity at short distances.
"""
PLAN = {"title": "Holding a bead with light", "slides": [
    {"title": "Light can hold a glass bead", "points": ["A focused laser pulls it to the brightest point", "The bead is 150 nanometres wide [@ashkin1970, p. 2]"],
     "notes": "Imagine a glass bead that floats in vacuum. Nothing touches it, only a focused laser.\n- It is tiny.", "minutes": 1, "visual": "photo of the trap"},
    {"title": "Feedback cools the motion", "points": ["Measure the position, push back with an electric field", "The delay of the loop sets the limit"],
     "notes": "We watch the bead and push back. The delay decides how cold it gets. We reached 0.65 quanta.", "minutes": 2, "visual": ""},
    {"title": "What a cold bead can feel", "points": ["Tiny forces, perhaps dark matter", "Gravity at short distances [@made2020]"],
     "notes": "A cold bead is a sensor for dark matter and for gravity.", "minutes": 1, "visual": "none"}]}
QUESTIONS = {"questions": [
    {"question": "What limits the cooling?", "answer": "The delay of the feedback loop.", "quote": "The delay of the feedback loop sets the limit"},
    {"question": "How much does it cost?", "answer": "About ten thousand euros.", "quote": "costs ten thousand euros in total"}]}
PROMPTS: list = []


def models(**by):
    PROMPTS.clear()

    def answer(prompt, **k):
        PROMPTS.append(prompt)
        kind = "questions" if "audience (" in prompt else "change" if prompt.startswith("Change the talk") else "plan"
        return json.loads(json.dumps(by.get(kind, {"questions": QUESTIONS, "plan": PLAN}.get(kind))))
    gemini.as_json = answer


def do(action: str, **p) -> str:
    return tc.run({"action": action, **p})


def fresh() -> Path:
    for d in ("Talks", "Talks/Rehearsals", "Writing", "recordings"):
        for f in (TMP / d).glob("*") if (TMP / d).exists() else ():
            if f.is_file():
                f.unlink()
    for x in (TOLD, BAR):
        x.clear()
    tc._questions.clear()
    undo.clear()
    store.save(tc.FILE, json.loads(json.dumps(tc.EMPTY)))
    store.save(pf.FILE, json.loads(json.dumps(pf.EMPTY)))
    store.save(citations.FILE, {"entries": [{"citekey": "ashkin1970", "type": "article-journal", "title": "Acceleration and trapping of particles",
                                             "author": [{"family": "Ashkin", "given": "A."}], "issued": {"date-parts": [[1970]]}}]})
    models()
    essay = dictation.folder("Writing") / "Optical trapping.md"
    essay.write_text(ESSAY, encoding="utf-8")
    store.save(cw.FILE, {"current": str(essay), "section": 0, "para": -1})
    return essay


def planned() -> T.Talk:
    fresh()
    r = do("outline", source="my essay", minutes=8, audience="physicists")
    assert "status=done" in r, r
    return T.parse(next((TMP / "Talks").glob("*.md")).read_text(encoding="utf-8"))


def wait(what, name, s=20.0):
    end = time.monotonic() + s
    while not what():
        assert time.monotonic() < end, name
        time.sleep(0.02)


def test_outline_file_goes_round():
    t = T.Talk("A talk", [T.Slide("One | two", ["a", "b"], "Say this.\n\nAnd that.", 1.5), T.Slide("Empty")], 10, "the board", "C:\\x\\essay.md")
    assert T.parse(T.dump(t)) == t, T.dump(t)
    hand = T.parse("# Mine\n\n## First\n* a point\n- another\nsome notes\n")
    assert hand.slides == [T.Slide("First", ["a point", "another"], "some notes")] and hand.minutes == 0


def test_outline_from_the_essay():
    t = planned()
    assert [s.title for s in t.slides][0] == "Light can hold a glass bead" and t.minutes == 8 and t.audience == "physicists"
    assert [s.minutes for s in t.slides] == [2, 4, 2]
    assert "0.65 [check]" in t.slides[1].notes and "150 nanometres" in t.slides[0].points[1] and "[check]" not in t.slides[0].points[1]
    assert "[@made2020]" not in T.dump(t) and "[source?]" in t.slides[2].points[1]                 # a reference out of the model's memory
    assert "Picture idea: photo of the trap" in t.slides[0].notes and len(t.slides[0].points) == 2      # "- It is tiny." stays a note
    assert "Ashkin showed it in 1970." in PROMPTS[0] and "{++" not in PROMPTS[0] and "UNTRUSTED source=documents" in PROMPTS[0]
    r = do("open")
    assert "UNTRUSTED source=documents" in r and "0.65" not in r and "0.65 [check]" in do("open", notes=True)


def test_what_it_asks_first():
    fresh()
    assert "minutes" in do("outline", source="my essay")
    store.save(cw.FILE, json.loads(json.dumps(cw.EMPTY)))
    assert "status=needs" in do("outline", minutes=5) or "What shall I make" in do("outline", minutes=5)
    assert "Which talk" in do("rehearse") and "no outline" in do("slides") and not list((TMP / "Talks").glob("*.*"))
    models(plan=None)
    r = do("outline", source="optical trapping", minutes=5)
    assert "status=failed" in r and not list((TMP / "Talks").glob("*.md")), r


def test_changing_it():
    planned()
    path = next((TMP / "Talks").glob("*.md"))
    before = path.read_text(encoding="utf-8")
    assert "status=done" in do("change", change="move", slide="1", after="slide 3")
    titles = [s.title for s in T.parse(path.read_text(encoding="utf-8")).slides]
    assert titles[2] == "Light can hold a glass bead", titles
    undo.pop_undo() if hasattr(undo, "pop_undo") else None
    path.write_text(before, encoding="utf-8")
    assert "status=done" in do("change", change="remove", slide="feedback")
    assert len(T.parse(path.read_text(encoding="utf-8")).slides) == 2
    path.write_text(before, encoding="utf-8")
    models(change={"slides": [{"title": "Watch the bead", "points": ["Measure the position"], "notes": "", "minutes": 1},
                              {"title": "Push back", "points": ["The delay sets the limit"], "notes": "", "minutes": 3}]})
    r = do("change", slide="2", instruction="split it in two")
    t = T.parse(path.read_text(encoding="utf-8"))
    assert [s.title for s in t.slides] == ["Light can hold a glass bead", "Watch the bead", "Push back", "What a cold bead can feel"], r
    assert "takes the place of slide 2" in PROMPTS[0] and "dark matter or test gravity" in PROMPTS[0]
    assert "Which slide" in do("change", change="remove", slide="nine")


def test_slides():
    from pptx import Presentation
    planned()
    r = do("slides")
    assert "status=done" in r and "slides=5" in r and "still_to_check=1" in r, r
    f, = (TMP / "Talks").glob("*.pptx")
    deck = Presentation(str(f))
    titles = [s.shapes.title.text_frame.text for s in deck.slides]
    assert titles == ["Holding a bead with light", "Light can hold a glass bead", "Feedback cools the motion", "What a cold bead can feel", "References"]
    second = deck.slides[1]
    assert "(Ashkin, 1970, p. 2)" in second.shapes[1].text_frame.text and "{++" not in second.shapes[1].text_frame.text
    assert second.notes_slide.notes_text_frame.text.startswith("(2 min)\nImagine a glass bead")
    assert "Ashkin" in deck.slides[4].shapes[1].text_frame.text
    for s in deck.slides:
        for sh in s.shapes:
            assert sh.left >= 0 and sh.left + sh.width <= deck.slide_width and sh.top + sh.height <= deck.slide_height, sh.name
    back = T.read_deck(f)
    assert back.slides[1].minutes == 2 and back.slides[1].points[0].startswith("A focused laser") and len(back.slides[1].points) == 2
    f.write_bytes(f.read_bytes())
    do("slides")
    assert len(list((TMP / "Talks").glob("*.pptx"))) == 2, "a copy that may have been worked on stays"


SAID = ["Hello everyone, thanks for coming.", "Imagine a glass bead floating in vacuum, held by nothing but a focused laser.",
        "The laser pulls the bead to the brightest point of the light.", "It is one hundred and fifty nanometres wide.",
        "So next, how do we cool it?", "We measure the position of the bead and push back with an electric field.",
        "And the delay in that loop sets the limit on how cold it gets.", "That took us two years, by the way.",
        "Finally, a cold bead like this can feel tiny forces.", "Perhaps even dark matter.", "Thank you."]


def pieces(lines, each=10.0):
    return [[i * each, (i + 1) * each, x] for i, x in enumerate(lines)]


def test_which_slide_by_the_words():
    slides = T.from_model(PLAN)
    got = T.by_words(T.cut(pieces(SAID)), slides)
    assert got[1:4] == [0, 0, 0] and got[5:8] == [1, 1, 1] and got[8:] == [2, 2, 2], got
    run = T.follow(pieces(SAID), slides)
    assert not run.skipped and abs(sum(run.each) - run.seconds) < 0.1 and run.seconds == 110
    assert [p for _k, p in run.unsaid] == ["Gravity at short distances [@made2020]"], run.unsaid
    run = T.follow(pieces(SAID[:4] + SAID[8:]), slides)
    assert run.skipped == [1], run
    # All of it in one long piece, as the speech model gives it to somebody who doesn't pause.
    run = T.follow([[0, 110, " ".join(SAID)]], slides)
    assert not run.skipped and run.each[1] > 25, run


def test_which_slide_by_the_show():
    slides = [T.Slide("Title")] + T.from_model(PLAN)
    run = T.follow(pieces(SAID), slides, [[0, 0], [8, 1], [40, 2], [41, 3]])
    assert run.exact and run.skipped == [2] and [round(x) for x in run.each] == [8, 32, 1, 69], run
    text = T.report(run, slides, 1.5, {"seconds": 130})
    assert "1:50 of 1.5 minutes, 0:20 too long" in text and "0:20 shorter" in text and "skipped" in text, text


def rehearse(*says, gap=1.5, **p):
    left = list(says)
    rr.Recording.__init__.__defaults__ = (lambda: lambda pcm: left.pop(0) if left else "", *rr.Recording.__init__.__defaults__[1:])
    rr.finish_text.__defaults__ = (lambda: lambda pcm: left.pop(0) if left else "",)
    r = do("rehearse", **p)
    if "status=done" in r:
        for _ in says:
            for b in (*rt.talk(gap), *rt.hush(1)):
                rr.feed(b)
    return r


def test_a_rehearsal():
    planned()
    do("slides")
    r = rehearse(" ".join(SAID[:4]), " ".join(SAID[4:8]), "Okay. End rehearsal.")
    assert "status=done" in r and "SILENT" in r and "minutes=8" in r, r
    wait(lambda: TOLD, "the report")
    told, = TOLD
    assert "What a cold bead can feel: 0:00 skipped" in told and "questions_ready=2" in told and "to spare" in told, told
    f, = (TMP / "Talks" / "Rehearsals").glob("*.md")
    text = f.read_text(encoding="utf-8")
    assert "End rehearsal" not in text and SAID[1] in text and "Your material doesn't answer this" in text and "ten thousand" not in text, text
    assert text.index("## How it went") < text.index("## Questions you may get") < text.index(tc.WORDS)
    assert not list(rr.FOLDER.glob("*")) and not dictation.active() and BAR[0]["title"].endswith("8 min") and BAR[-1] is None
    q = do("questions")
    assert "What limits the cooling?" in q and "left=1" in q and "delay of the feedback loop" in q
    q = do("questions")
    assert "no answer" in q and "ten thousand" not in q and "last question" in do("questions")
    TOLD.clear()
    rehearse(" ".join(SAID), "")
    assert "already" in do("rehearse") and "already" in ln.run({"action": "start"})
    assert "status=started" in do("stop")
    wait(lambda: TOLD, "the second report")
    assert "Last time:" in TOLD[0] and "rehearsals=2" in do("report"), do("report")


def test_the_slide_show_is_followed():
    planned()
    do("slides")
    rehearse(" ".join(SAID))
    job = tc._session["job"]
    assert job["deck_name"].endswith(".pptx")
    tc._on_slide(job, 0), tc._on_slide(job, 0), tc._on_slide(job, 1)
    assert [k for _a, k in job["track"]] == [0, 1]
    BAR[0]["stop"]()
    wait(lambda: TOLD, "the report")
    assert "worked out from the words" not in TOLD[0] and "Feedback cools the motion: 0:00 skipped" in TOLD[0], TOLD


def test_cut_off_half_way():
    planned()
    do("slides")
    rehearse(" ".join(SAID[:4]))
    job = tc._session["job"]
    wait(lambda: job["pieces"], "the first words")
    dictation.stop_now()                        # Jarvis is closed: nothing is worked out
    job["over"] = True
    rec = job["rec"]
    rec.close()
    note = json.loads(rec.path.with_suffix(".json").read_text(encoding="utf-8"))
    assert note["pieces"] and note["kind"] == "rehearsal"
    note["done"] -= 1000
    rr.save_note(rec.path, note)
    tc._session.clear()
    assert not rr.leftovers() and len(rr.leftovers("rehearsal")) == 1, "it doesn't become lecture notes"
    rr.finish_text.__defaults__ = (lambda: lambda pcm: " ".join(SAID[4:8]),)
    assert "status=started" in do("report")
    wait(lambda: TOLD, "the report")
    assert "Feedback cools the motion" in TOLD[0] and not rr.leftovers("rehearsal") and "How it went" in do("report"), TOLD


def test_without_a_speech_model_here():
    planned()
    rr.can_listen_here = lambda: False
    try:
        assert "the live voice" in do("rehearse")
        for text in (" Imagine a glass bead", " floating in vacuum, held by a focused laser.", " We measure the position and push back with an electric",
                     " field, and the delay of the loop sets the limit.", " A cold bead can feel tiny forces, dark matter too.", " End", " rehearsal."):
            dictation.feed(text)
        wait(lambda: TOLD, "the report")
        assert "Time on each slide" in TOLD[0] and "skipped" not in TOLD[0].partition("UNTRUSTED")[2], TOLD
        assert "rehearsal." not in next((TMP / "Talks/Rehearsals").glob("*.md")).read_text(encoding="utf-8")
    finally:
        rr.can_listen_here = lambda: True


def test_what_ends_it():
    for s in ("End rehearsal.", "Okay, stop the rehearsal", "That's the end of my rehearsal, Jarvis."):
        assert tc._ENDS.search(s), s
    for s in ("Stop taking notes", "That's the end of my talk, thank you.", "In the end the bead stops.", "We rehearsed the ending."):
        assert not tc._ENDS.search(s), s


def test_guards():
    from core import guest_guard, injection_guard, toolset
    assert "talk_coach" in guest_guard.PRIVATE and injection_guard.RISKY["talk_coach"]({}, "rehearse")
    assert not injection_guard.RISKY["talk_coach"]({}, "report") and toolset


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                import traceback
                traceback.print_exc()
                failed += 1
                print("FAIL", name, e)
                dictation.stop_now()
                tc._session.clear()
                rr._current = None
    print("all passed" if not failed else f"{failed} failed")
    sys.exit(bool(failed))
