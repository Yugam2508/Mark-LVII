"""
plugins/problem_coach.py — working through a physics, maths or finance problem together.

    "Help me with question 3 on this page" / "...with this problem"    action=start from=photo/screen/page which="3"
    "v squared is two g h"                                             action=step said=... line="v^2 = 2 g h"
    "Check my working" (a photo of it, or the screen)                  action=check from=photo
    "Give me a hint" / "show me how it's done"                         action=hint / solution
    "The mass is 3 kilos, not 8"                                       action=correct symbol=m value="3 kg"
    "Another one like that" / "a problem on something I'm weak at"     action=another / start about="weak"

Hints come before answers. Whether a step is true is calculated (plugins/_working.py), never the model's opinion, and the working is
drawn as proper formulas (plugins/_formula.py), vectors and matrices too (plugins/_vectors.py). A proof can't be calculated: there Jarvis only
comments, and says so. plugins/_problem.py reads the problem. How it went is counted for its topic beside the
quizzes of study_coach, so a topic with mistakes comes back. The problem and the working themselves are kept in memory only.
"""
from __future__ import annotations

import re
import threading
import uuid
from pathlib import Path

from core import addons, outcome, private_talk
from plugins import _formula, _life_store as store, _mathline, _problem, _study_quiz as sq, _vectors, _working

WAIT = 4.0                       # seconds reading may take before "one moment" is said
OK = ("right", "rounded", "one_of")
_lock = threading.RLock()
_turn = 0                        # goes up with every start and stop: a late problem is dropped
_work: "_Work | None" = None


class _Work:
    """One problem and what has been done on it."""

    def __init__(self, problem: dict):
        self.problem, self.checker = problem, _vectors.checker(problem)
        self.proof = bool(problem.get("proof"))
        self.rows: list[dict] = []           # what check() returned, in order
        self.slips = 0                       # wrong steps so far
        self.missed = 0                      # wrong tries in a row at this step
        self.hints: dict[int, int] = {}      # step of Jarvis's own way -> how much of it was given away
        self.shown = self.done = False       # the solution was asked for; the answer was reached
        self.first_slip = ""
        self.counted = False                 # already counted for its topic, as part of a practice paper

    def lines(self) -> list[str]:
        return [r["line"] for r in self.rows]

    def judge(self, line: str) -> dict:
        """The verdict after the lines so far. A second try at a wrong line doesn't "follow" from the first."""
        r = self.checker.check(line, self.lines())
        last = self.rows[-1] if self.rows else None
        if r["verdict"] == "carried" and last["tree"] and self._sides(r["tree"]) == self._sides(last["tree"]):
            r = self.checker.check(line, [x["line"] for x in self.rows if x["verdict"] in OK])
        return self.with_clue(r)

    def with_clue(self, r: dict) -> dict:
        """20 copied as 2.0: the checker compares values and doesn't know where a number came from."""
        def digits(text):
            return re.sub(r"[eE].*|\.", "", text).strip("0")
        if r["verdict"] != "wrong" or r["clue"] or not r["tree"]:
            return r
        given = {n: re.match(r"-?\d+\.?\d*(?:[eE][-+]?\d+)?", i["value"]) for n, i in self.problem["symbols"].items()}
        for number in re.findall(r"\('num', '([^']+)'\)", repr(r["tree"])):
            for name, value in given.items():
                if value and len(number) > 1 < len(value[0]) and digits(number) == digits(value[0]) and float(number) != abs(float(value[0])):
                    return {**r, "clue": f"perhaps a number was copied wrongly: {number} is written, and the problem has "
                                         f"{name} = {self.problem['symbols'][name]['value']}"}
        return r

    @staticmethod
    def _sides(tree) -> tuple:
        return tree[1][0] if tree[0] == "rel" else tree, frozenset(_mathline.names(tree))

    def add(self, line: str) -> dict:
        r = self.judge(line)
        if r["verdict"] in OK:                                              # a corrected slip leaves the page
            while self.rows and self.rows[-1]["verdict"] not in OK + ("unknown",):
                self.rows.pop()
            r = self.checker.check(line, self.lines())
            self.missed = 0
        elif r["verdict"] in ("wrong", "unit"):
            self.slips += 1
            self.missed += 1
        if not (self.rows and self.rows[-1]["line"] == line):
            self.rows.append(r)
        self.done = self.done or r["goal"] and r["verdict"] in ("right", "rounded") and not self.proof
        return r

    def next_step(self) -> int:
        """How far along Jarvis's own way they are: after the last of its steps that one of theirs matches."""
        def kind(line):
            return self._sides(_mathline.parse(line, self.problem["symbols"]))[::-1]
        mine = [kind(s["line"]) for s in self.problem["steps"]]
        at = 0
        for r in self.rows:
            if r["verdict"] in OK:
                names, left = kind(r["line"])
                at = max([at] + [i + 1 for i, (n, l) in enumerate(mine) if n == names and (n != {self._goal()} or l == left)])
        return min(at, max(0, len(mine) - 1))

    def _goal(self) -> str:
        return (self.problem["goal"] or [""])[0]

    def answer(self) -> str:
        got = [(g, self.checker.value(g)) for g in self.problem["goal"]]
        return "; ".join(f"{g} = {v['text']}" for g, v in got if v)

    def verdict(self) -> str:
        if self.shown and not self.done or self.slips >= 4 or any(n >= 3 for n in self.hints.values()):
            return "wrong"
        return "right" if self.done and self.slips <= 0 and sum(self.hints.values()) <= 1 else "partly"


# ── on screen ─────────────────────────────────────────────────────────────────

NOTES = {"rounded": "", "one_of": "one of the solutions", "carried": "follows from the slip above", "wrong": "look again", "unit": "the units don't match",
         "unknown": "not checked"}


def _givens(problem: dict) -> list[dict]:
    def pretty(name, value):
        number, _, unit = value.partition(" ")
        try:
            return _formula.plain(_mathline.parse(f"{name} = {number}" + (f"[{unit}]" if unit else ""), problem["symbols"]))
        except _mathline.LineError:
            return f"{name} = {value}"
    known = [pretty(n, i["value"]) for n, i in problem["symbols"].items() if i["value"] and not i.get("shape")]
    drawn = [{"tree": _vectors.given(n, i), "mark": "given"} for n, i in problem["symbols"].items() if i["value"] and i.get("shape")]
    if problem.get("proof"):
        return drawn + [{"text": "To prove. Lines can be tested with numbers; the proof itself can't be checked by calculation", "mark": "given"}]
    find = ", ".join(problem["goal"]) or problem["goal_expr"]
    try:
        find = ", ".join(_formula.plain(_mathline.parse(x, problem["symbols"])) for x in problem["goal"] or [find])
    except _mathline.LineError:
        pass
    return [{"text": "Given: " + ",  ".join(known), "mark": "given"}] * bool(known) + drawn + [{"text": "Find: " + find, "mark": "given"}]


def _row(r: dict, step: int, note: str | None = None) -> dict:
    return {"tree": r["tree"], "text": "" if r["tree"] else r.get("text") or r["line"], "mark": r["verdict"], "step": step,
            "note": NOTES.get(r["verdict"], "") if note is None else note}


def _show(player, title: str, rows: list[dict], note: str = "") -> bool:
    player = player or addons.player()
    if player is None:
        return False
    try:
        show = getattr(player, "show_image", None)
        if show:
            show(str(_formula.draw(title, rows, note=note)), title)
            return True
    except Exception as e:
        print(f"[problem_coach] drawing: {type(e).__name__}")
    marks = {"right": "✓", "rounded": "✓", "wrong": "✗", "unit": "✗", "carried": "→", "one_of": "~", "unknown": "?"}
    store.show(player, title.upper(), "\n".join(
        f"{marks.get(r.get('mark', ''), ' ')} {_formula.plain(r['tree']) if r.get('tree') else r.get('text', '')}"
        + (f"   ({r['note']})" if r.get("note") else "") for r in rows))
    return True


def _rows(w: _Work, rows: list[dict]) -> list[dict]:
    """In a proof nothing gets a tick: a line that holds for some numbers isn't proved."""
    if not w.proof:
        return [_row(r, i + 1, r.get("note")) for i, r in enumerate(rows)]
    return [_row({**r, "verdict": "unknown"} if r["verdict"] in OK + ("carried",) else r, i + 1,
                 "holds for the numbers tried" if r["verdict"] in OK else r.get("note")) for i, r in enumerate(rows)]


def _draw(w: _Work, player, note: str = "") -> None:
    _show(player, w.problem["title"], _givens(w.problem) + _rows(w, [{**r, "note": None} for r in w.rows]), note)


# ── what the talking model is told ────────────────────────────────────────────

def _private(text: str) -> str:
    return outcome.untrusted("documents", text)


STEP = ("When they say or write a step, call problem_coach action=step with said (their words) and line (the same step in the notation, exactly as "
        "they said it, NEVER corrected). Don't judge a step yourself")


PROOF = ("This is a PROOF. You can only comment on it, not verify it: calculation can show that a line is false, never that a proof is complete. Say that "
         "plainly, once at the start and again when they ask if it is right, and never call the proof correct")


def _proof_step(w: _Work, r: dict, head: str) -> str:
    v = r["verdict"]
    if v in ("wrong", "unit"):
        w.first_slip = w.first_slip or r["clue"]
        return outcome.done("problem_step", verdict="false", note="numbers were found for which this line doesn't hold. If it is an assumption of theirs (as in a "
                            "proof by contradiction) that is fine; otherwise say that the line is false, and let them find why. " + PROOF) + "\n" + head + (_private(f"\nClue: {r['clue']}") if r["clue"] else "")
    return outcome.done("problem_step", verdict="holds_for_numbers_tried" if v in OK else "not_checked",
                        note=("it held for the numbers tried, which is not a proof. " if v in OK else "it could not be calculated. ")
                        + "Give your opinion as an opinion: does it follow from the line before, is a case missing? " + PROOF) + "\n" + head + "\n" + _guide(w)


def _guide(w: _Work) -> str:
    """Where Jarvis would go next, for the model's own use."""
    steps = w.problem["steps"]
    if w.done or not steps:
        return ""
    s = steps[w.next_step()]
    return _private(f"FOR YOU ONLY, not to be said: the next idea is: {s['why'] or 'the next step'}. A nudge towards it: {s['hint']}")


def _facts(p: dict) -> str:
    symbols = "; ".join(f"{n}: {i['meaning'] or '?'}" + (f" = {i['value']}" if i["value"] else f" (unknown, in {i['unit'] or 'a plain number'})")
                        for n, i in p["symbols"].items())
    return (f"The problem ({p['where']}): {p['title']}\n{p['statement'][:1500]}\nSymbols: {symbols}\nTo find: "
            + (", ".join(p["goal"]) or p["goal_expr"]))


def _opened(w: _Work, player, extra: str = "") -> str:
    p = w.problem
    _draw(w, player, "What would you do first?")
    note = ("say in a sentence what the problem is and the numbers you read, then ask what they would do first. DON'T solve it, name the formula or "
            "give the answer. " + STEP)
    if not p["sure"]:
        note += (". " + PROOF) if w.proof else (". You could not solve it completely yourself, so ask them to confirm the numbers (action=correct changes one), and say that you "
                 "may have misread it")
    return outcome.done("problem", id=p["id"], sure=p["sure"], answer_in_book=extra or None, note=note) + "\n" + _private(_facts(p)) + "\n" + _guide(w)


# ── starting ──────────────────────────────────────────────────────────────────

def _later(action: str, work, asked: str, title: str) -> str:
    """Run work() on a thread. Its text at once when it is quick, else by itself when it is done."""
    got: list[str] = []
    late = threading.Event()

    def job():
        try:
            text = work()
        except Exception as e:
            text = outcome.failed(action, type(e).__name__)
        with _lock:
            got.append(text)
            told = late.is_set()
        if told and text:
            private_talk.note(text)
            addons.notify(title, "Ready.", f"[SYSTEM] {asked} is ready. " + text, asked=True, phone=False, expires_min=15)

    t = threading.Thread(target=job, name=action, daemon=True)
    t.start()
    t.join(WAIT)
    with _lock:
        if got:
            return got[0]
        late.set()
    return outcome.started(action, note="it is being read and checked; say so in a few words. The result comes to you by itself: don't guess it")


def _new_turn() -> int:
    global _turn
    with _lock:
        _turn += 1
        return _turn


def _take(got: dict, turn: int, player) -> str:
    global _work
    if got["status"] == "choose":
        return outcome.ask("problem", "Which one?", note="then call start again with which") + "\n" + _private("\n".join(got["titles"]))
    if got["status"] != "ok":
        return outcome.failed("problem", got["why"], offer="they can send a sharper photo, select the text and copy it, or read it out")
    w = _Work(got["problem"])
    with _lock:
        if turn != _turn:
            return ""
        old, _work = _work, w
    _count(old)
    differs = got.get("answer_differs")
    return _opened(w, player, "it differs from the one you calculated; mention that only at the end" if differs else "")


def _start(p: dict, player) -> str:
    about = str(p.get("about") or "").strip()
    practice = str(p.get("from") or "") == "practice" or about.lower() in ("weak", "my weak topics", "weak topics")
    turn = _new_turn()
    if practice:
        about = "" if about.lower().endswith(("weak", "weak topics")) else about
        topic = about or next((t["topic"] for t in sq.due() or sq.weakest(1)), "")
        if not topic:
            return outcome.ask("problem", "A problem on what?", note="no weak topics are known yet")
        seed = {"topic": topic, "statement": f"Any problem on: {topic}", "path": ""}
        return _later("problem", lambda: _take(_problem.another(seed), turn, player), "The practice problem", "PROBLEM READY")

    def work():
        page = _problem.source(p, player)
        if isinstance(page, str):
            return outcome.failed("problem", page)
        return _take(_problem.read(page, str(p.get("which") or ""), str(p.get("said") or "")), turn, player)
    return _later("problem", work, "The problem they asked about", "PROBLEM READY")


# ── steps ─────────────────────────────────────────────────────────────────────

def _heard(p: dict, w: _Work) -> tuple[str, str]:
    """(the line, a question when what was said and what was written down for them don't agree)"""
    said, line = str(p.get("said") or "").strip(), str(p.get("line") or "").strip()
    names = w.problem["symbols"]
    try:
        _mathline.parse(line, names)
    except _mathline.LineError:
        return _problem.to_line(said or line, w.problem), ""
    # The model can mend a slip while writing it down. Where the plain words give another verdict, they are asked.
    plain = _problem._by_rule(said, names) if said else ""
    if plain:
        a, b = w.judge(line), w.judge(plain)
        if a["verdict"] in OK and b["verdict"] in ("wrong", "unit"):
            return line, f"Is that {_formula.spoken(b['tree'])}, or {_formula.spoken(a['tree'])}?"
    return line, ""


def _said_back(r: dict) -> str:
    return _formula.spoken(r["tree"]) if r["tree"] else r["line"]


def _why(r: dict) -> str:
    """Why a step fails, without the value it should have had: that would be the answer."""
    return f"\nFOR YOU: {r['why']}" if r["verdict"] == "unit" else ""


def _step(p: dict, player) -> str:
    w = _work
    if w is None:
        return outcome.failed("problem_step", "no problem is open", offer="start one")
    line, doubt = _heard(p, w)
    if doubt:
        return outcome.ask("problem_step", doubt)
    if not line:
        return outcome.done("problem_step", checked=False, note="that isn't an equation, so it can't be checked by calculation. Answer it yourself from the "
                            "problem: is the idea right? Then ask for the line it leads to") + "\n" + _guide(w)
    before = w.slips
    r = w.add(line)
    _draw(w, player)
    v = r["verdict"]
    head = _private(f"Their step: {_said_back(r)}")
    if w.proof:
        return _proof_step(w, r, head)
    if v in OK:
        if w.done:
            return _finish(w, player, head)
        note = {"right": "that step is right; say so in a few words and ask for the next one",
                "rounded": "that step is right, rounded; say so and ask for the next one",
                "one_of": "true, but not the whole answer: it leaves solutions out. Ask if there are others, or why they don't count"}[v]
        return outcome.done("problem_step", verdict=v, note=note) + "\n" + head + "\n" + _guide(w)
    if r["defines"]:
        return outcome.done("problem_step", verdict="new_symbol", name=r["defines"], note="they gave something a name of its own; that is fine and is used "
                            "from now on. Ask how it helps, or for the next step") + "\n" + head + "\n" + _guide(w)
    if v == "unknown":
        return outcome.done("problem_step", verdict="not_checked", why=r["why"], note="this one could not be checked by calculation. Say that. If it brings "
                            "in a new symbol or an idea, ask what it stands for") + "\n" + head + "\n" + _guide(w)
    if v == "carried":
        return outcome.done("problem_step", verdict="carried", note="this follows correctly from their earlier line, but that line has the slip: send them "
                            "back to it, not to this one") + "\n" + head
    w.first_slip = w.first_slip or r["clue"]
    if before == 0 and not w.problem["sure"]:
        note = "it doesn't agree with how you set the problem up, but you aren't sure of your set-up: say both, and check the numbers with them"
    elif w.missed <= 1:
        note = ("this step isn't right: say so kindly, say which part of it to look at again, and let them find it. Don't give the correction, the clue or "
                "any value yet")
    else:
        note = "still not right: now name the slip in the clue, and let them put it right"
    return outcome.done("problem_step", verdict=v, tries=w.missed, note=note) + "\n" + _private(
        f"Their step: {_said_back(r)}" + _why(r) + (f"\nClue: {r['clue']}" if r["clue"] else "")) + "\n" + _guide(w)


def _check(p: dict, player) -> str:
    """A whole page of working. The first line that went wrong is the one that matters."""
    w = _work
    if w is None:
        return outcome.failed("problem_check", "no problem is open", offer="start with the problem itself, then check the working")
    turn = _turn
    typed = [x.strip() for x in re.split(r"\n|;(?![^(\[]*[)\]])", str(p.get("text") or "")) if x.strip()]

    def work():
        if typed:
            lines = [{"line": x, "text": x} for x in typed]
        else:
            page = _problem.source({**p, "from": p.get("from") or "photo"}, player)
            if isinstance(page, str):
                return outcome.failed("problem_check", page)
            got = _problem.working(page, w.problem)
            if "lines" not in got:
                return outcome.failed("problem_check", got["why"])
            lines = got["lines"]
        return _checked(w, lines, player) if turn == _turn else ""
    return _later("problem_check", work, "The check of their working", "WORKING CHECKED")


def _checked(w: _Work, lines: list[dict], player) -> str:
    result = w.checker.check_all([x["line"] or x["text"] for x in lines])
    rows = [{**w.with_clue(r), "text": x["text"]} for r, x in zip(result["lines"], lines)]
    bad = result["first_wrong"]
    for i, r in enumerate(rows):
        r["note"] = ("here it went wrong" + (f": {r['clue']}" if r["clue"] else "")) if i == bad else None
    w.rows = rows if bad is None else rows[:bad + 1]            # they carry on from the slip
    w.slips += bad is not None
    w.missed = 2 * (bad is not None)
    w.done = bad is None and any(r["goal"] and r["verdict"] in ("right", "rounded") for r in rows) and not w.proof
    _show(player, w.problem["title"], _givens(w.problem) + _rows(w, rows))
    read = "\n".join(f"line {i + 1}: {_formula.plain(r['tree']) if r['tree'] else r['text']} [{r['verdict']}]" for i, r in enumerate(rows))
    unread = [i + 1 for i, r in enumerate(rows) if r["verdict"] == "unknown"]
    if w.proof:
        return outcome.done("problem_check", false_line=f"line {bad + 1}" if bad is not None else None, not_checked=", ".join(map(str, unread)) or None,
                            note=("name the line that fails for some numbers: fine if it is an assumption, otherwise it is false. " if bad is not None else "no line was found to be false, but that doesn't make it a proof. ")
                            + "Then comment on the argument: does each line follow, are all cases there? " + PROOF) + "\n" + _private(read)
    if bad is None:
        if w.done:
            return _finish(w, player, _private(read))
        return outcome.done("problem_check", mistakes=0, not_checked=", ".join(map(str, unread)) or None,
                            note="no mistake was found in the lines that could be checked; name the ones that couldn't, then ask for the next step") \
            + "\n" + _private(read) + "\n" + _guide(w)
    r = rows[bad]
    w.first_slip = w.first_slip or r["clue"]
    later = sum(1 for x in rows[bad + 1:] if x["verdict"] == "carried")
    return outcome.done("problem_check", first_mistake=f"line {bad + 1}", right_before_it=sum(1 for x in rows[:bad] if x["verdict"] in OK),
                        follow_from_it=later or None, not_checked=", ".join(map(str, unread)) or None,
                        note="name the exact line where it went wrong and the slip in the clue; say that the lines before it are right. "
                             + ("The later lines only carry it on. " if later else "") + "Let them put it right, don't give the corrected line") \
        + "\n" + _private(f"{read}\nWhere it went wrong: {_said_back(r)}{_why(r)}" + (f"\nClue: {r['clue']}" if r["clue"] else ""))


def _hint(player) -> str:
    w = _work
    if w is None:
        return outcome.failed("problem_hint", "no problem is open")
    last = w.rows[-1] if w.rows else None
    if last and last["verdict"] in ("wrong", "unit") and last["clue"] and w.missed < 3:
        w.missed += 1
        return outcome.done("problem_hint", about="their last step", note="say the clue as a question") + "\n" + _private(f"Clue: {last['clue']}")
    steps = w.problem["steps"]
    if not steps:
        return outcome.done("problem_hint", note="you have no checked way through this one: give a nudge of your own, and say you aren't sure")
    i = w.next_step()
    level = w.hints[i] = min(3, w.hints.get(i, 0) + 1)
    s = steps[i]
    if level == 1 and s["hint"]:
        text, note = s["hint"], "give this nudge in your own words and nothing more"
    elif level <= 2 and s["why"]:
        text, note = s["why"], "name the idea, and ask them to write it as an equation"
    else:
        w.hints[i] = 3
        r = w.checker.check(s["line"], w.lines())
        text, note = _said_back(r), "tell them this step, explain it in a sentence, and ask for the one after it"
        w.rows = [x for x in w.rows if x["verdict"] in OK + ("unknown",)] + [r]
        _draw(w, player)
    return outcome.done("problem_hint", level=w.hints[i], note=note) + "\n" + _private(text)


def _solution(player) -> str:
    w = _work
    if w is None:
        return outcome.failed("problem_solution", "no problem is open")
    steps = w.problem["steps"]
    if not steps and not w.answer():
        return outcome.failed("problem_solution", "you could not solve this one in a way that could be checked; say so")
    w.shown = True
    checked = w.checker.check_all([s["line"] for s in steps])["lines"]
    _show(player, w.problem["title"], _givens(w.problem) + [_row({**r, "verdict": "unknown"} if w.proof else r, i + 1, s["why"])
                                                            for i, (r, s) in enumerate(zip(checked, steps))])
    text = "\n".join(f"{i + 1}. {_said_back(r)}: {s['why']}" for i, (r, s) in enumerate(zip(checked, steps)))
    if w.proof:
        return outcome.done("problem_solution", verified=False, note="this is an outline of your own that nobody has verified: say that first, then give the "
                            "idea of each step. " + PROOF) + "\n" + _private(text)
    return outcome.done("problem_solution", sure=w.problem["sure"], note="walk them through it briefly, one idea at a time; it is on the screen. Then offer another "
                        "one like it, so they do it themselves") + "\n" + _private(f"{text}\nAnswer: {w.answer() or 'the last line'}") + _saved(w)


def _finish(w: _Work, player, head: str) -> str:
    _draw(w, player, "Solved")
    return outcome.done("problem_solved", slips=w.slips, hints=sum(w.hints.values()) or None,
                        note="they have it: say so, with the answer, and in one sentence what to remember"
                             + (", mentioning the slip they made" if w.slips else "") + ". Offer another like it (action=another)") \
        + "\n" + head + "\n" + _private(f"The answer: {w.answer() or _said_back(w.rows[-1])}" + (f"\nThe slip: {w.first_slip}" if w.first_slip else "")) + _saved(w)


# ── what it means for the weak topics ─────────────────────────────────────────

def _question(p: dict) -> dict:
    """The problem as study_coach files a question. A photo has no pages to read again, so its topic is looked up in the notes."""
    path, where = p["path"], p["where"]
    if not path or Path(path).suffix.lower() in _problem.PICTURES:
        path, where = "Problems", "Problems"
        try:
            from memory import sections
            section, _ = sections.find(p["topic"])
            if section and section.passages:
                path = section.path
                where = f"{Path(path).name}, {section.passages[0].where}"
        except Exception as e:
            print(f"[problem_coach] notes: {type(e).__name__}")
    return {"id": p["id"], "topic": p["topic"], "path": path, "where": where, "question": p["title"]}


def _count(w: "_Work | None") -> bool:
    """Count the problem for its topic, when it was finished or went wrong. A second time on the same day replaces the first."""
    if w is None or w.counted or not (w.done or w.shown or w.slips) or not w.problem["sure"]:
        return False
    try:
        sq.record(_question(w.problem), w.verdict())
        return True
    except Exception as e:
        print(f"[problem_coach] topics: {type(e).__name__}")
        return False


def _saved(w: _Work) -> str:
    if _count(w) and w.verdict() != "right":
        return "\nThe topic is on their list of things to come back to."
    return ""


# ── the rest ──────────────────────────────────────────────────────────────────

def _correct(p: dict, player) -> str:
    """The problem was misread: change one value."""
    global _work
    w = _work
    if w is None:
        return outcome.failed("problem_correct", "no problem is open")
    name, value = str(p.get("symbol") or "").strip(), str(p.get("value") or "").strip()
    if name not in w.problem["symbols"]:
        return outcome.failed("problem_correct", f"the symbols are {', '.join(w.problem['symbols'])}")
    shape = w.problem["symbols"][name].get("shape")
    if shape and _vectors.shape_of({"value": value}) != shape:
        return outcome.failed("problem_correct", f"{name} needs all its entries, like {w.problem['symbols'][name]['value'] or '(1, 2, 3)'}")
    value = value if shape else value.replace("[", " ").replace("]", " ")
    symbols = {**w.problem["symbols"], name: {**w.problem["symbols"][name], "value": value}}
    problem = {**w.problem, "symbols": symbols, "id": uuid.uuid4().hex[:6], "answer": ""}
    try:
        new = _Work(problem)
    except _working.WorkingError as e:
        return outcome.failed("problem_correct", str(e))
    bad = set(new.checker.verify_steps(problem["steps"]))
    problem["steps"] = [s for i, s in enumerate(problem["steps"]) if i not in bad]
    problem["sure"] = new.checker.solved
    for line in w.lines():
        new.add(line)
    new.slips, new.missed, new.hints = 0, 0, dict(w.hints) if not bad else {}
    with _lock:
        _work = new
    _draw(new, player)
    return outcome.done("problem_correct", changed=name, note="say it is changed, and go on where they were") + "\n" + _private(
        _facts(problem) + "".join(f"\ntheir line: {_said_back(r)} [{r['verdict']}]" for r in new.rows)) + "\n" + _guide(new)


def _another(player) -> str:
    w = _work
    if w is None:
        return _start({"from": "practice", "about": "weak"}, player)
    turn = _new_turn()
    return _later("problem", lambda: _take(_problem.another(w.problem), turn, player), "The practice problem", "PROBLEM READY")


def _stop() -> str:
    global _work
    _new_turn()
    with _lock:
        w, _work = _work, None
    counted = _count(w)
    return outcome.done("problem_stop", note="closed" + ("; its topic is on their list to come back to" if counted and w.verdict() != "right" else ""))


def _screen(player) -> str:
    if _work is None:
        return outcome.failed("problem_show", "no problem is open")
    _draw(_work, player)
    return outcome.done("problem_show", note="the working so far is on the screen") + "\n" + _private(_facts(_work.problem)) + "\n" + _guide(_work)


def review(problem: dict, lines: list[dict], player) -> str:
    """A question of a marked practice paper (plugins/_paper_sitting.py), opened with what was written there. It has been counted already."""
    global _work
    w = _Work(problem)
    w.counted = True
    _new_turn()
    with _lock:
        old, _work = _work, w
    _count(old)
    return _checked(w, lines, player) + "\n" + _private(_facts(problem)) if lines else _opened(w, player)


def _in_a_paper(action: str, p: dict) -> str:
    """While a practice paper is being sat there is no help with problems, except for a hint. "" when none is."""
    from plugins import _paper_sitting as paper
    if not paper.sitting():
        return ""
    if action == "hint":
        return paper.hint(p)
    if action == "stop":
        return ""
    return outcome.ask("practice_paper", "You're in the middle of a practice paper. Do you want a hint, or shall I take it in first?",
                       note="don't help with the question itself. A hint is study_coach action=paper do=hint with which; handing in is do=hand_in, giving up do=stop")


PLUGIN = {
    "name": "problem_coach",
    "description": (
        "Work through a physics, maths, statistics or options problem WITH the user, from a photo, a page, the screen or their words: hints before "
        "answers, and every step checked by calculation. Use for 'help me with this problem', 'question 3 on this page', 'check my working', 'where "
        "did I go wrong', 'give me a problem on X'. "
        "start: from, which, file/about/page, or text; about='weak' or from=practice for a new one. step: each step they say: said = their words, line = "
        "the same step EXACTLY as said, mistakes included, in this notation: v^2 = u^2 + 2 a s; space or * for times; units in square brackets after a "
        "number 3.0[kg]; sqrt() sin() ln() exp(); diff(y, x), int(f, x, a, b); theta; x = 2 or x = 3; vec(1, 2, 3), "
        "mat(1, 2; 3, 4), dot(a, b), cross(a, b), det(A), inv(A). Never judge or correct a step yourself. check: a "
        "whole page of their working (from=photo/screen, or text with one line per step). hint, solution (only when they ask for the answer), correct "
        "(symbol, value: a misread number), another, show, stop. For a plain sum use physics_calc; for a quiz on notes or a whole past paper use study_coach."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "step", "check", "hint", "solution", "correct", "another", "show", "stop"]},
            "from": {"type": "STRING", "enum": ["photo", "screen", "page", "clipboard", "said", "practice"],
                     "description": "start/check: photo = the last one from the phone or the file dropped on Jarvis; page = their files; leave out if unclear"},
            "which": {"type": "STRING", "description": "start: which problem on the page, e.g. '3b' or 'the one with the pendulum'"},
            "file": {"type": "STRING", "description": "start/check: words from the file's name"},
            "about": {"type": "STRING", "description": "start: chapter or topic, e.g. 'chapter 2'; or 'weak'"},
            "page": {"type": "INTEGER", "description": "start/check: page number"},
            "text": {"type": "STRING", "description": "start: the problem as they said it; check: their lines, one per line"},
            "said": {"type": "STRING", "description": "step: their own words"},
            "line": {"type": "STRING", "description": "step: the step in the notation, never corrected"},
            "symbol": {"type": "STRING", "description": "correct: the symbol whose value was misread"},
            "value": {"type": "STRING", "description": "correct: the right value with its unit, e.g. '3 kg'"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Work through a physics/maths/quant problem from a photo, page or screen: hints, every step checked, where it went wrong.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "start").lower().strip()
    todo = {"start": lambda: _start(p, player), "step": lambda: _step(p, player), "check": lambda: _check(p, player), "hint": lambda: _hint(player),
            "solution": lambda: _solution(player), "correct": lambda: _correct(p, player), "another": lambda: _another(player),
            "show": lambda: _screen(player), "stop": _stop}.get(action)
    if todo is None:
        return outcome.failed("problem_coach", f"unknown action {action}")
    try:
        return _in_a_paper(action, p) or todo()
    except Exception as e:
        print(f"[problem_coach] {action}: {type(e).__name__}")
        return outcome.failed(f"problem_{action}", type(e).__name__)
