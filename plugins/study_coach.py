"""
plugins/study_coach.py — a study coach that works from your own notes.

    "Quiz me on chapter 3" / "quiz me on diffraction, 8 questions"   action=quiz about="chapter 3" (count=8)
    "Quiz me on what I'm weak at"                                    action=quiz about="weak"
    (your spoken answer)                                             action=answer said=... verdict=...
    "Skip that one" / "stop the quiz" / "put them on screen"         action=skip / stop / screen
    "Plan my revision for the optics exam on the 12th"               action=plan subject=optics when="the 12th"
    "Cancel my revision plan"                                        action=cancel_plan
    "Put chapter 3 on my phone"                                      action=to_phone about="chapter 3"
    "Let's do this past paper" ... "I'm done"                        action=paper do=open / begin / hand_in ...
    "What should I study now?" / "how's my studying going?"          action=overview

The questions are asked out loud, one at a time. They come from the passages of your files and every
answer is marked against the page its question came from. What went badly comes back a few days later.

    memory/sections.py       finds "chapter 3" in your files
    plugins/_study_quiz.py   writes and marks the questions, and knows which topics are due again
    plugins/_revision.py     fits revision into the calendar, booked after one yes
    plugins/_study_phone.py  chapters for quizzes on the phone alone, and the marks that come back
    plugins/_paper_sitting.py  a past paper against the clock, marked with _paper_marks.py once it is handed in

The overview adds what the other study tools know: flashcards due, exams and the marks they need
(grade_tracker, deadline_radar), study time (study_timer) and mock interviews.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from collections import deque
from pathlib import Path

from core import addons, outcome, private_talk
from memory import sections
from memory.sections import Section
from plugins import _revision as revision, _study_phone as study_phone, _study_quiz as sq, _life_store as store

WAIT = 4.0                       # seconds the first question may take before "one moment" is said
# "the weak interaction" is a chapter, not a request for weak topics
WEAK = re.compile(r"(?:(?:my|the) )?(?:weak|weakest)(?: (?:topics?|spots?|areas?|points?|ones))?|(?:topics )?due(?: topics)?"
                  r"|.*\bi(?:'m|’m| am|'ve|’ve| have)? .*\b(?:weak|bad at|struggl\w*|wrong)\b.*", re.I)
WEAK_TOPICS = 4
_lock = threading.Lock()
_quiz: sq.Quiz | None = None
_turn = 0                        # goes up with every quiz asked for and every stop: a late one is dropped
_asked: deque[str] = deque(maxlen=60)       # so a second quiz on a chapter isn't the same one


# ── what to ask about ─────────────────────────────────────────────────────────

def _find(what: str, file: str) -> tuple[Section | None, list[Section]]:
    section, others = sections.find(what, file)
    if section is None and not others and re.search(r"\bchapter\b", what, re.I):
        return sections.find(re.sub(r"\bchapter\b", "section", what, flags=re.I), file)     # a book that prints "3 Waves"
    return section, others


def _weak_section(about: str = "") -> Section | None:
    """The pages behind the topics that are due again, else the weakest, as one section."""
    topics = sq.due() or sq.weakest(WEAK_TOPICS)
    if about:
        topics = [t for t in topics if sections._has(f"{t['topic']} {Path(t['file']).stem}", sections._terms(about))]
    found = []
    for t in topics[:WEAK_TOPICS]:
        # "Problems" and "Optics papers": from a photo (problem_coach) or a practice paper, before there were notes on it
        nowhere = t["file"] == "Problems" or t["file"].endswith(" papers")
        section, _ = sections.find(t["topic"], "" if nowhere else Path(t["file"]).stem)
        if section:
            found.append((t["topic"], section))
    if not found:
        return None
    seen, passages = set(), []
    for _topic, s in found:
        for p in s.passages[:6]:
            if (p.path, p.text) not in seen:
                seen.add((p.path, p.text))
                passages.append(p)
    return Section("Weak topics: " + ", ".join(t for t, _s in found), found[0][1].path, passages)


def _fresh() -> None:
    from plugins import knowledge_base
    knowledge_base._ensure_fresh()


def _reading() -> str | None:
    from plugins import knowledge_base
    return knowledge_base._progress() or None


# ── the spoken quiz ───────────────────────────────────────────────────────────

def _private(text: str) -> str:
    return outcome.untrusted("documents", text)


def _question(q: dict, left: int) -> str:
    return _private(f"QUESTION TO ASK (id {q['id']}): {q['question']}\n"
                    f"FOR MARKING ONLY, don't say it before they answer:\nAnswer: {q['answer']}\n"
                    f"A full answer has: {'; '.join(q['points']) or 'the answer above'}\n"
                    f"From {q['where']}: {q['passage']}") + f"\nQuestions left with this one: {left}"


ASK = ("ask ONLY the question, in your own voice, then stop and wait; give no hint. When they answer, judge it against the "
       "answer and the passage and call study_coach action=answer with said (their words), verdict (right, partly or wrong) "
       "and id")


def _begin(section: Section, count: int, turn: int, avoid: list[str]) -> str:
    """Write the questions and open the quiz. Returns what the model is told."""
    global _quiz
    title = section.title
    questions = sq.write(section, count, avoid=avoid)
    if not questions and avoid:                 # a short chapter has been asked in full: start again
        questions = sq.write(section, count)
    with _lock:
        if turn != _turn:
            return ""
        if not questions:
            return outcome.failed("study_quiz", "no good questions could be written from that part just now",
                                  offer="try again, or another part")
        _quiz = quiz = sq.Quiz(questions, title)
        _asked.extend(q["question"] for q in questions)
    return outcome.done("study_quiz", questions=len(questions), note=f"say in a few words what the quiz is on, then {ASK}") \
        + "\n" + _private(f"The quiz is on: {title}, {Path(section.path).name}") + "\n" + _question(quiz.current(), len(questions))


def _start(p: dict) -> str:
    global _turn, _quiz
    about, file = str(p.get("about") or "").strip(), str(p.get("file") or "").strip()
    count = max(1, min(sq.MAX_QUESTIONS, int(p.get("count") or 5)))
    _fresh()
    weak = not about and not file or bool(WEAK.fullmatch(about))
    if weak:
        section = _weak_section(file)
        if section is None:
            return outcome.ask("study_quiz", "Quiz you on what: a chapter, a topic, or one of your files?",
                               note="no weak topics are known yet" if about else None)
    else:
        section, others = _find(about, file)
        if others:
            return outcome.ask("study_quiz", "Which one do you mean?") + "\n" + outcome.untrusted(
                "files", "\n".join(f"{s.title}, in {Path(s.path).name}" for s in others)) \
                + "\nThen call again with file set to the one they choose."
        if section is None:
            return outcome.failed("study_quiz", "nothing about that was found in the user's files", still_reading=_reading(),
                                  offer="add the folder their notes are in (knowledge_base add_folder), or quiz them from general "
                                        "knowledge, saying it isn't from their notes")
    with _lock:
        _turn += 1
        turn, _quiz = _turn, None
    got: list[str] = []
    late = threading.Event()

    def work():
        try:
            text = _begin(section, count, turn, [] if weak else list(_asked))
        except Exception as e:
            text = outcome.failed("study_quiz", type(e).__name__)
        with _lock:
            got.append(text)
            told = late.is_set()
        if told and text:
            private_talk.note(text)
            addons.notify("QUIZ READY", "The first question is ready.", "[SYSTEM] The quiz the user asked for is ready. "
                          + text, asked=True, phone=False, expires_min=15)

    t = threading.Thread(target=work, name="study_quiz", daemon=True)
    t.start()
    t.join(WAIT)
    with _lock:
        if got:
            return got[0]
        late.set()
    return outcome.started("study_quiz", note="the questions are being written from their pages; say so in a few words. The "
                           "first one comes to you by itself; don't make one up") \
        + "\n" + _private(f"The quiz is on: {section.title}, {Path(section.path).name}")


def _over(quiz: sq.Quiz) -> str:
    """The result, once: the quiz stays, so that the last mark can still be corrected."""
    s = quiz.summary()
    text = "\n".join(f"{a['verdict']}: {a['topic']} ({a['where']})" for a in s["again"])
    store.show(addons.player(), "QUIZ RESULT", f"{s['title']}\n{s['right']} right, {s['partly']} partly, {s['wrong']} wrong"
               + (f"\n\nWORTH READING AGAIN\n{text}" if text else ""))
    return outcome.done("study_quiz_over", right=s["right"], partly=s["partly"], wrong=s["wrong"], skipped=s["skipped"] or None,
                        note="tell them how it went in a sentence or two, with the pages worth reading again; those topics come "
                             "back by themselves in a few days") + ("\n" + _private(text) if text else "")


def _answer(p: dict) -> str:
    quiz, id = _quiz, str(p.get("id") or "")
    if id and (quiz is None or not any(q["id"] == sq._id_in(id) for q in quiz.questions)):
        r = sq.mark(id, str(p.get("verdict") or ""))             # one from the quiz on screen
        if r is None:
            return outcome.failed("study_mark", "there is no such question any more")
        if r["status"] != "marked":
            return outcome.failed("study_mark", "it needs a verdict: right, partly or wrong" if r["status"] == "needs_verdict"
                                  else "they haven't answered that one")
        return outcome.done("study_mark", id=r["id"], verdict=r["verdict"], saved=r["saved"])
    if quiz is None:
        return outcome.failed("study_answer", "no quiz is running", offer="start one")
    r = quiz.answer(str(p.get("said") or ""), str(p.get("verdict") or ""), id=id)
    if r["status"] == "finished":
        return _over(quiz)
    if r["status"] == "needs_verdict":
        return outcome.failed("study_answer", "that answer couldn't be marked; judge it yourself and call again with a verdict") \
            + "\n" + _question(r, r["left"])
    head = outcome.done("study_answer", verdict=r["verdict"], saved=None if r["saved"] else False,
                        note="say if it was right and, when it wasn't, what was missing and the page, in one or two sentences"
                             + (f"; then {ASK}" if r["next"] else "; then the result below")) \
        + "\n" + _private(f"Their answer was to: {r['question']}\nThe answer: {r['answer']}\nFrom {r['where']}")
    return head + "\n" + (_question(r["next"], r["left"]) if r["next"] else _over(quiz))


def _stop() -> str:
    global _quiz, _turn
    with _lock:
        _turn += 1
        quiz, _quiz = _quiz, None
    if quiz is None or not quiz.summary()["asked"]:
        return outcome.done("study_quiz_stop", note="stopped; nothing had been answered")
    return _over(quiz)


def _skip() -> str:
    quiz = _quiz
    if quiz is None:
        return outcome.failed("study_skip", "no quiz is running")
    q = quiz.skip()
    return outcome.done("study_skip", note=ASK) + "\n" + _question(q, len(quiz.remaining())) if q else _over(quiz)


def _screen(player) -> str:
    if _quiz is None:
        return outcome.failed("study_screen", "no quiz is running")
    n = sq.screen(_quiz, player)
    if not n:
        return outcome.failed("study_screen", "there is no screen to show it on, or no question left")
    return outcome.started("study_screen", questions=n, note="they answer on screen now; don't ask them aloud. For each answer "
                           "that comes back as NEEDS MARKING call action=answer with its id and your verdict")


def break_quiz(subject: str) -> bool:
    """Three questions on screen in a study break (plugins/study_timer.py). True when they are up."""
    _fresh()
    section = _weak_section(subject) or _find(subject, "")[0]
    questions = sq.write(section, 3) if section else []
    return sq.screen(sq.Quiz(questions, f"{subject}: break quiz"), addons.player()) > 0


# ── on the phone alone ────────────────────────────────────────────────────────

def _part(about: str, file: str) -> tuple[Section | None, list[Section]]:
    if WEAK.fullmatch(about):
        return _weak_section(file), []
    return _find(about, file)


def _to_phone(p: dict) -> str:
    about, file = str(p.get("about") or "").strip(), str(p.get("file") or "").strip()
    if not about and not file:
        return outcome.ask("study_to_phone", "Which chapter, topic or file should go to the phone?")
    _fresh()
    section, others = _part(about, file)
    if others:
        return outcome.ask("study_to_phone", "Which one do you mean?") + "\n" + outcome.untrusted(
            "files", "\n".join(f"{s.title}, in {Path(s.path).name}" for s in others)) \
            + "\nThen call again with file set to the one they choose."
    if section is None:
        return outcome.failed("study_to_phone", "nothing about that was found in the user's files", still_reading=_reading())
    how = study_phone.carry(section, about, file)
    what = "\n" + _private(f"{section.title}, {Path(section.path).name}")
    if how == "waiting":
        return outcome.started("study_to_phone", note="the phone isn't linked to this PC; it goes by itself when it next is") + what
    return outcome.done("study_to_phone", note="it is on the phone now: 'quiz me on it' works there with this PC off") + what


def on_phone_linked() -> None:
    """Called by dashboard/server.py. Quizzes asked for while the phone was away are taken along now."""
    def later():
        try:
            time.sleep(3)
            study_phone.deliver(lambda about, file: _part(about, file)[0])
        except Exception as e:
            print(f"[study_coach] to the phone: {type(e).__name__}: {e}")
    threading.Thread(target=later, name="study_phone", daemon=True).start()


# ── the revision plan ─────────────────────────────────────────────────────────

def _list(value) -> list[str]:
    return [x.strip() for x in re.split(r"[;\n]+", str(value or "")) if x.strip()]


def _calendar():
    from plugins import _day_plan
    return _day_plan._svc()


def _plan(p: dict, player) -> str:
    now = dt.datetime.now().astimezone()
    today = now.date()
    subject, when = str(p.get("subject") or "").strip(), str(p.get("when") or "").strip()
    exam = revision.find_exam(subject, when, today)
    if exam is None:
        return outcome.ask("revision_plan", "What date is the exam?" if not when else "Which date is that? I need a day and a month.",
                           said=when or None)
    if isinstance(exam, list):
        return outcome.ask("revision_plan", "Which exam?") + "\n" + outcome.untrusted(
            "grades", "\n".join(f"{e['title']}, {e['date']:%d %B}" for e in exam))
    old = revision.current(exam["subject"], today) if exam["subject"] else None
    said = _list(p.get("topics"))
    file = str(p.get("file") or "").strip() or exam["subject"]
    if not said and not file:
        return outcome.ask("revision_plan", "Which subject is it, or which of your files does it cover?")
    parts = []
    if not said:
        _fresh()
        parts = sections.outline(file)
    names = {Path(s.path).name for s in parts}
    terms = sections._terms(file)
    weak = [t["topic"] for t in sq.weakest(20)
            if t["file"] in names or terms and sections._has(f"{t['topic']} {Path(t['file']).stem}", terms)]
    titles = said or [s.title for s in parts]
    if not titles and not weak and not old:
        return outcome.ask("revision_plan", "I can't find notes on that. Which topics does the exam cover?",
                           note="call again with topics, separated by ;", still_reading=_reading())
    if not titles and old:                      # its notes are on another PC: what was planned before still counts
        titles = list(dict.fromkeys(t for s in old["sessions"] for t in s["topics"]))
        titles += [t for t in old["not_covered"] if t not in titles]
    return revision.propose(exam, revision.topics_for(titles, weak, exam), _calendar(), now,
                            minutes=max(20, min(120, int(p.get("minutes") or 50))),
                            per_day=max(1, min(4, int(p.get("per_day") or 2))), missed=_list(p.get("missed")), player=player)


# ── the overview ──────────────────────────────────────────────────────────────

def _planned(now) -> list[str]:
    s = revision.next_session(now)
    return [f"Next revision: {s['title']} for {s['exam']['title']}, {s['start']:%a %d %b %H:%M}"
            + ("" if s["booked"] else " (not on the calendar)")] if s else []


def _exams(now) -> list[str]:
    from plugins import grade_tracker as gt
    known, _ = revision._known("", now.date())
    courses = {c["name"]: c for c in store.load(gt.FILE, gt.EMPTY)["courses"]}
    out = []
    for e in sorted((e for e in known if e["date"]), key=lambda e: e["date"])[:3]:
        line = f"{e['title']} in {(e['date'] - now.date()).days} days"
        course = courses.get(e["course"])
        if course and course.get("target"):
            n = gt.needed(course, float(course["target"]))
            if n["state"] == "possible":
                line += f"; {n['needed']:g}% on what's left reaches the {course['target']:g}% target"
            elif n["state"] == "impossible":
                line += f"; the {course['target']:g}% target is out of reach, {n['maximum']:g}% is the most"
        out.append(line)
    return out


def _again(now) -> list[str]:
    due = sq.due(now.date())
    names = list(dict.fromkeys(t["topic"] for t in due or sq.weakest(4)))[:4]
    return [("Topics due again: " if due else "Weakest topics: ") + ", ".join(names)] if names else []


def _cards(now) -> list[str]:
    from plugins import flashcards
    return flashcards.briefing_lines(now.date())


def _time(_now) -> list[str]:
    from plugins import study_timer
    stats = study_timer._stats(7)
    return ["Studied in the last 7 days: " + ", ".join(f"{s} {m / 60:.1f} h" for s, m in list(stats.items())[:4])] if stats else []


def _interviews(_now) -> list[str]:
    from plugins import mock_interview as mi
    ranked = mi.weak_spots(store.load(mi.FILE, mi.EMPTY))
    return [f"Weakest in mock interviews: {ranked[0][0].replace('_', ' ')} ({ranked[0][1]}/5)"] if ranked else []


def _papers(_now) -> list[str]:
    from plugins import _paper_sitting
    return _paper_sitting.overview()


def _overview(player) -> str:
    now = dt.datetime.now().astimezone()
    lines: list[str] = []
    for part in (_papers, _planned, _exams, _again, _cards, _time, _interviews):
        try:
            lines += part(now)
        except Exception as e:
            print(f"[study_coach] {part.__name__}: {type(e).__name__}")
    if not lines:
        return outcome.done("study_overview", note="nothing is known yet; offer a quiz from their notes or a revision plan")
    text = "\n".join(lines)
    store.show(player, "STUDY", text)
    return outcome.done("study_overview", note="say in two or three sentences where they stand and suggest ONE thing to do now") \
        + "\n" + _private(text)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or dt.date.today()
    return revision.briefing_lines(today) + sq.briefing_lines(today)


# ── plugin ────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "study_coach",
    "description": (
        "Study coach from the user's OWN notes: 'quiz me on chapter 3' (asked aloud), 'what am I weak at', 'plan my revision "
        "for the exam on the 12th', 'what should I study?'. "
        "quiz: about = the chapter, topic, pages or file as they said it, or 'weak' for topics that went badly; count. It "
        "returns one question: ask it, wait, then answer with said, verdict and id, and it gives the next. "
        "answer is also how you change a mark, or mark a '[study question #id]' from a quiz on screen. skip, stop, screen (the "
        "rest on screen instead). to_phone: puts a chapter, topic or file (about, file) on the phone, to be quizzed there without "
        "this PC. plan: subject, when; puts the sessions on a card and books them after the user's yes; call it "
        "again to re-plan, with missed for sessions that didn't happen. cancel_plan. overview: where they stand and what to do "
        "next. paper: practise a past paper or problem sheet against the clock. do=open (file, or from=photo; minutes, scheme = their mark scheme if they name one) "
        "reads it, begin starts the clock when they are ready, then time, pause, resume; hint with which ONLY when they ask for one; hand_in when they are done (photos "
        "from the phone, file, or text) marks it. After that: result, review (go through question which together), mark (which, marks: they "
        "correct a mark), scheme (one given later); an older paper by its name in file; delete (its questions and answers, or file='all'); stop. "
        "Never help with its questions before it is handed in. For one problem to solve use problem_coach; "
        "for their flashcard decks use flashcards; for a timed study session use study_timer."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["quiz", "answer", "skip", "stop", "screen", "to_phone", "plan", "cancel_plan", "paper", "overview"]},
            "do": {"type": "STRING", "enum": ["open", "begin", "time", "pause", "resume", "hint", "hand_in", "result", "review", "mark", "scheme", "delete", "stop"],
                   "description": "paper: which step"},
            "which": {"type": "STRING", "description": "paper: the question, e.g. '3b'"},
            "from": {"type": "STRING", "enum": ["photo", "screen", "clipboard"], "description": "paper: where the paper or the answers are; default photo or the file dropped on Jarvis"},
            "text": {"type": "STRING", "description": "paper hand_in: typed answers, one line per step, each question starting with its number: '1a: v = 3[m/s]'"},
            "scheme": {"type": "STRING", "description": "paper: words from the mark scheme's file name, or 'photo'"},
            "marks": {"type": "NUMBER", "description": "paper mark: the marks they settled on"},
            "about": {"type": "STRING", "description": "quiz: e.g. 'chapter 3', 'diffraction', 'pages 10 to 20', 'weak'"},
            "file": {"type": "STRING", "description": "quiz/plan/paper: words from the name of the file or folder, if they named one"},
            "count": {"type": "INTEGER", "description": "quiz: how many questions, default 5"},
            "said": {"type": "STRING", "description": "answer: what they answered, in their words; paper hint: where they are stuck"},
            "verdict": {"type": "STRING", "enum": ["right", "partly", "wrong"], "description": "answer: your judgement"},
            "id": {"type": "STRING", "description": "answer: the id of the question it belongs to"},
            "subject": {"type": "STRING", "description": "plan/cancel_plan: the exam's subject, e.g. 'optics' or 'optics midterm'"},
            "when": {"type": "STRING", "description": "plan: the exam date as they said it; leave out if they didn't"},
            "topics": {"type": "STRING", "description": "plan: only if they list what to cover, separated by ;"},
            "minutes": {"type": "INTEGER", "description": "plan: length of a session, default 50; paper: the time allowed, if they say one"},
            "per_day": {"type": "INTEGER", "description": "plan: most sessions in a day, default 2"},
            "missed": {"type": "STRING", "description": "plan: topics of earlier sessions they did NOT do, separated by ;"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Quiz aloud from the user's own notes, weak topics, revision plan for an exam, practice papers against the clock with marking.",
}

PLUGIN_SETTINGS = {
    "namespace": "study_coach",
    "title": "STUDY COACH",
    "fields": [
        {"key": "keep_papers", "label": "Keep the questions and my answers of marked practice papers on this PC, to go through them again",
         "type": "toggle", "default": True},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "overview").lower().strip()
    try:
        if action == "quiz":
            return _start(p)
        if action == "answer":
            return _answer(p)
        if action == "skip":
            return _skip()
        if action == "stop":
            return _stop()
        if action == "screen":
            return _screen(player)
        if action == "to_phone":
            return _to_phone(p)
        if action == "paper":
            from plugins import _paper_sitting
            return _paper_sitting.run(p, player)
        if action == "plan":
            return _plan(p, player)
        if action == "cancel_plan":
            return revision.cancel(_calendar(), dt.datetime.now().astimezone(), str(p.get("subject") or ""))
        if action == "overview":
            return _overview(player)
        return outcome.failed("study_coach", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"study_{action}", f"{type(e).__name__}: {str(e)[:150]}")
