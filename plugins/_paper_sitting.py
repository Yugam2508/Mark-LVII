"""
plugins/_paper_sitting.py — sitting a practice paper: open it, start the clock, hand it in, get it marked.

study_coach (action=paper) passes every request on to run(). plugins/_paper.py reads, plugins/_paper_marks.py marks.

While a paper is being sat Jarvis helps with none of its questions, except for a hint that was asked for: problem_coach asks sitting()
first. A mark scheme is only read once the paper is handed in, so nothing of it can slip out before.

Two things are kept. "JARVIS Life/Practice Papers.json", which the user's computers share, has the running clock, so a restart doesn't lose it,
and for finished papers the marks per question and their topics. The questions, the answers and the mark scheme are only in
config/practice_papers/ on this PC, one file per marked paper, so that it can be gone through again later. That folder is in no sync, no backup
and no repository (memory/backups.py takes only files directly in config/). do=delete removes them, and a setting stops keeping them.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import platform
import re
import threading
import time
import uuid
from pathlib import Path

from core import addons, confirm, outcome
from memory import config_manager
from plugins import _life_store as store, _paper as reader, _paper_marks as marks, _problem, _study_quiz as sq, _vectors
from plugins._paper import label, main

FILE = "Practice Papers.json"
EMPTY = {"running": None, "done": []}
TOGETHER_S = 20 * 60             # photos of one sheet arrive within this time
KEEP = 200
KEEP_WHOLE = 60                  # papers with their questions and answers
_lock = threading.RLock()
_now = time.time
_open: "Sitting | None" = None


class Sitting:
    """One paper, from opening it to its marks."""

    def __init__(self, paper: dict, pages: list, scheme: str = "", minutes: int = 0):
        self.id = uuid.uuid4().hex[:6]
        self.paper, self.pages, self.scheme = paper, pages, scheme
        self.minutes = minutes or paper["minutes"] or guess(paper)
        self.opened = _now()
        self.began = self.ended = self.paused_at = 0.0
        self.paused = 0.0                    # seconds
        self.hints: dict[str, list[str]] = {}
        self.told: set[str] = set()          # what the clock has said
        self.setups: dict[str, dict] = {}
        self.points: dict[str, dict] = {}    # the mark scheme, once it has been read
        self.answers: dict[str, list[dict]] = {}
        self.seen: set[str] = set()          # files of working already read
        self.unread = 0                      # pages of working nobody could read
        self.results: dict[str, dict] = {}
        self.day = ""                        # when it was marked
        self.old = False                     # read back from an earlier time: its topics have been counted
        self.stop = threading.Event()

    def used(self) -> float:
        """Seconds of working time so far."""
        if not self.began:
            return 0.0
        return max(0.0, (self.ended or self.paused_at or _now()) - self.began - self.paused)

    def left(self) -> float:
        return self.minutes * 60 - self.used()

    def running(self) -> bool:
        return bool(self.began and not self.ended)


def guess(paper: dict) -> int:
    """A minute and a half for a mark, when no time is printed."""
    return max(5, round(paper["total"] * 1.5 / 5) * 5)


def sitting() -> bool:
    """A paper is being sat: no help with its questions until it is handed in."""
    return _open is not None and _open.running()


def _private(text: str) -> str:
    return outcome.untrusted("documents", text)


def _n(x: float) -> str:
    return f"{x:g}"


def _minutes(seconds: float) -> int:
    return int(round(seconds / 60))


# ── what is kept ──────────────────────────────────────────────────────────────

def _keep(s: "Sitting | None") -> None:
    """The running clock, for after a restart. None: nothing is running."""
    row = None if s is None or not s.running() or not s.pages[0].path else {
        "pc": platform.node(), "paths": list(dict.fromkeys(p.path for p in s.pages)), "scheme": s.scheme, "title": s.paper["title"], "minutes": s.minutes,
        "began": s.began, "paused_at": s.paused_at, "paused": s.paused, "hints": {k: len(v) for k, v in s.hints.items()}}
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            data["running"] = row
            store.save(FILE, data)
    except OSError as e:
        print(f"[paper] not saved: {type(e).__name__}")


def _again() -> bool:
    """Pick up the paper that was being sat when Jarvis closed. Slow: it has to be read again."""
    global _open
    row = store.load(FILE, EMPTY)["running"]
    if _open or not isinstance(row, dict) or row.get("pc") != platform.node() or _now() - float(row.get("began") or 0) > 24 * 3600:
        return False
    pages = _pages(row["paths"])
    got = reader.read(pages) if not isinstance(pages, str) else {"status": "failed"}
    if got["status"] != "ok":
        return False
    s = Sitting(got["paper"], pages, row["scheme"], int(row["minutes"]))
    s.began, s.paused_at, s.paused = (row[k] for k in ("began", "paused_at", "paused"))
    s.hints = {k: [""] * n for k, n in row["hints"].items()}
    s.told = {name for name, _text in _due(s)} - {"over"}   # not all at once
    with _lock:
        if _open:
            return False
        _open = s
    _quiet(s, True)
    _watch(s)
    return True


def done() -> list[dict]:
    return [d for d in store.load(FILE, EMPTY)["done"] if isinstance(d, dict) and d.get("of")]


def _filed(s: Sitting) -> None:
    """The result among the finished papers. Marked again, it replaces the earlier one."""
    s.day = s.day or dt.date.today().isoformat()
    t = marks.total(s.paper, s.results)
    row = {"id": s.id, "title": s.paper["title"], "subject": s.paper["subject"], "date": s.day, "minutes": s.minutes,
           "used": _minutes(s.used()) if s.began else None, "got": t["got"], "low": t["low"], "high": t["high"], "of": t["of"], "with_scheme": bool(s.points),
           "questions": [{"q": label(q["id"]), "topic": q["topic"], "got": s.results[q["id"]]["got"], "of": q["marks"]} for q in s.paper["questions"]]}
    with store.lock():
        data = store.load(FILE, EMPTY)
        if not s.old:
            data["running"] = None
        data["done"] = ([d for d in data["done"] if d.get("id") != s.id] + [row])[-KEEP:]
        store.save(FILE, data)


# ── whole papers, on this PC only ─────────────────────────────────────────────

_WHOLE = ("id", "paper", "scheme", "minutes", "began", "ended", "paused", "hints", "setups", "points", "answers", "results", "day")


def _shelf() -> Path:
    return config_manager.CONFIG_DIR / "practice_papers"


def _put_away(s: Sitting) -> None:
    """Keep the paper with its questions and answers, unless the user doesn't want that."""
    if not config_manager.get_plugin_setting("study_coach", "keep_papers", True):
        return
    row = {k: getattr(s, k) for k in _WHOLE}
    row["results"] = {i: {**r, "rows": []} for i, r in s.results.items()}
    row["paths"] = list(dict.fromkeys(p.path for p in s.pages if p.path))
    try:
        folder = _shelf()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f"{s.id}.tmp"
        tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, folder / f"{s.id}.json")
        for extra in sorted(folder.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-KEEP_WHOLE]:
            extra.unlink()
    except (OSError, TypeError, ValueError) as e:
        print(f"[paper] not put away: {type(e).__name__}")


def _shelved() -> list[dict]:
    """The papers that can be gone through again, newest first."""
    out = []
    for f in _shelf().glob("*.json") if _shelf().is_dir() else []:
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
            if all(k in row for k in _WHOLE) and row["id"] == f.stem:
                out.append(row)
        except (OSError, ValueError, TypeError):
            continue
    return sorted(out, key=lambda r: (r["day"], r["ended"]), reverse=True)


def _meant(said: str, rows: list[dict]) -> list[dict]:
    """The papers whose title, subject or date has the words said; all of them when nothing was said."""
    words = set(re.findall(r"[a-z]+|\d+", said.lower())) - reader._FILLER - {"my", "a", "last", "one", "from", "of", "all"}
    return [r for r in rows if words <= set(re.findall(r"[a-z]+|\d+", f"{r['paper']['title']} {r['paper']['subject']} {_date(r['day'])}".lower()))]


def _date(day: str) -> str:
    try:
        return f"{dt.date.fromisoformat(day):%A %d %B %Y}".replace(" 0", " ")
    except ValueError:
        return ""


def _taken_out(row: dict) -> Sitting:
    pages = [_problem.Page([], "", Path(p).name, p) for p in row["paths"]] or [_problem.Page()]
    s = Sitting(row["paper"], pages, row["scheme"], row["minutes"])
    for k in _WHOLE:
        setattr(s, k, row[k])
    s.old = True
    return s


def _pick(p: dict) -> str:
    """Make sure the paper meant is the open one: the one just marked, or an older one by its name. A phrase when it can't be."""
    global _open
    said = str(p.get("file") or p.get("about") or "").strip()
    s = _open
    if s is not None and s.running():
        return outcome.failed("paper_result", "a paper is being sat; it hasn't been handed in yet")
    if s is not None and s.results and (not said or _meant(said, [{"paper": s.paper, "day": s.day}])):
        return ""
    rows = _shelved()
    fit = _meant(said, rows)
    if not fit:
        known = [d for d in done() if said and set(re.findall(r"[a-z]+|\d+", said.lower())) - reader._FILLER <= set(re.findall(r"[a-z]+|\d+", d["title"].lower()))]
        if known and known[-1].get("phone"):
            return outcome.failed("paper_result", "it was marked on the phone, and its questions and answers stay there",
                                  offer="open Practice papers in the phone app and press Go through it")
        if known:
            return outcome.failed("paper_result", "only its marks are here: it was marked on another PC, or its questions and answers were deleted or not kept")
        return outcome.failed("paper_result", "there is no marked paper like that" if said else "no marked paper is kept on this PC")
    if said and len({(r["paper"]["title"], r["day"]) for r in fit}) > 1:
        return outcome.ask("paper_result", "Which one?", note="then call again with its title and date in file") + "\n" + _private(
            "\n".join(f"{r['paper']['title']}, {_date(r['day'])}" for r in fit[:8]))
    with _lock:
        _open = _taken_out(fit[0])
    return ""


def _delete(p: dict) -> str:
    """Remove questions, answers and mark scheme from this PC. The marks and topics stay."""
    said = str(p.get("file") or p.get("about") or "").strip()
    everything = said.lower() in ("all", "everything", "all papers", "all of them")
    rows = _shelved()
    fit = rows if everything else _meant(said, rows)
    if not fit:
        return outcome.failed("paper_delete", "no questions or answers of a paper like that are kept on this PC")
    if not everything and len(fit) > 1:
        return outcome.ask("paper_delete", "Which one, or all of them?", note="then call again with its title and date, or 'all', in file") + "\n" + _private(
            "\n".join(f"{r['paper']['title']}, {_date(r['day'])}" for r in fit[:8]))
    names = "\n".join(f"{r['paper']['title']}, {_date(r['day'])}" for r in fit)

    def go() -> str:
        global _open
        gone = 0
        for r in fit:
            try:
                (_shelf() / f"{r['id']}.json").unlink(missing_ok=True)
                gone += 1
            except OSError as e:
                print(f"[paper] delete: {type(e).__name__}")
            with _lock:
                if _open and _open.id == r["id"]:
                    _open = None
        if gone < len(fit):
            return outcome.unverified("paper_delete", "some files are in use", deleted=gone, of=len(fit), offer="try again")
        return outcome.done("paper_delete", deleted=gone, note="the questions and answers are gone from this PC; the marks and topics are kept")
    return confirm.request(key="paper_delete", title="Delete " + ("a practice paper" if len(fit) == 1 else f"{len(fit)} practice papers"),
                           detail=f"{names}\n\nThe questions, your answers and the mark scheme on this PC. The marks stay.", run=go)


# ── the clock ─────────────────────────────────────────────────────────────────

def _pace(s: Sitting) -> str:
    """Where one would be by now, by the marks: "question 4"."""
    share, sofar = min(1.0, s.used() / (s.minutes * 60)), 0.0
    whole = sum(q["marks"] for q in s.paper["questions"])
    for q in s.paper["questions"]:
        sofar += q["marks"]
        if sofar >= share * whole:
            return f"question {label(q['id'])}"
    return ""


def _due(s: Sitting) -> list[tuple[str, str]]:
    """What the clock has to say now, once each."""
    left, out = s.left(), []
    if s.minutes >= 40 and left <= s.minutes * 30:
        out.append(("half", "Half of the time is gone."))
    last = 10 if s.minutes >= 40 else 5
    if s.minutes >= 15 and left <= last * 60:
        out.append(("last", f"{last} minutes left."))
    if left <= 0:
        out.append(("over", "Time is up."))
    return [(n, t) for n, t in out if n not in s.told]


def _tick(s: Sitting) -> None:
    due = _due(s)
    if not due or s.paused_at:
        return
    s.told |= {n for n, _t in due}
    name, text = due[-1]
    if name == "over":
        note = ("say in one short sentence that time is up, that they can hand in now (a photo of each page) or carry on, and that you note how much "
                "longer it took")
    else:
        note = f"say only this, in a few words: {text}" + (f" At an even pace they would be at about {_pace(s)}." if name == "half" else "")
    addons.notify("PRACTICE PAPER", text, f"[SYSTEM] The user is sitting a practice paper. {note} Don't talk about its questions.", asked=True,
                  urgent=name == "over", expires_min=4)


def _watch(s: Sitting) -> None:
    def loop():
        while not s.stop.wait(2.0):
            if _open is not s or not s.running():
                return
            _tick(s)
    threading.Thread(target=loop, name="practice_paper", daemon=True).start()


def _quiet(s: Sitting, on: bool) -> None:
    """Study mode while the clock runs, then back to what was on."""
    try:
        from plugins import modes
        (modes.study_on if on else modes.study_off)(f"paper {s.id}")
    except Exception as e:
        print(f"[paper] mode: {type(e).__name__}")


def _end(s: Sitting) -> None:
    if not s.running():
        return
    s.ended = s.paused_at or _now()
    s.stop.set()
    _quiet(s, False)
    _keep(None)
    try:
        from plugins import study_timer
        study_timer._log_minutes(s.paper["subject"] or s.paper["title"], s.used() / 60)
    except Exception as e:
        print(f"[paper] study time: {type(e).__name__}")


# ── files ─────────────────────────────────────────────────────────────────────

def _pages(paths: list[str]) -> list | str:
    out = []
    for p in paths:
        got = reader.pages(p)
        if isinstance(got, str):
            return got
        out += got
    return out if len(out) <= reader.MAX_PAGES else "that is more pages than a paper has"


def _arrived(since: float = 0) -> list[str]:
    """What the phone sent, oldest first: since a moment, or the last batch."""
    from core import phone_files
    rows = [r for r in phone_files.arrived(30) if Path(r["path"]).suffix.lower() in reader.READABLE]
    if not rows:
        return []
    since = since or max(r["at"] for r in rows) - TOGETHER_S
    return [r["path"] for r in sorted(rows, key=lambda r: r["at"]) if r["at"] >= since]


def _which_file(p: dict, player) -> list | str:
    """The pages of the paper meant, or what to say."""
    said = str(p.get("file") or p.get("about") or "").strip()
    kind = str(p.get("from") or "").strip()
    if kind in ("screen", "clipboard") or len(str(p.get("text") or "")) > 40:
        page = _problem.source({"from": "said" if p.get("text") else kind, "text": p.get("text")}, player)
        return page if isinstance(page, str) else [page]
    loaded = _problem._loaded(player)
    if said:
        if loaded and said.lower() in loaded.name.lower():
            return _pages([str(loaded)])
        found = reader.find(said)
        if len(found) > 1:
            return "several files fit: " + "; ".join(Path(f).name for f in found[:6]) + ". Ask which one, then call again with file"
        return _pages(found) if found else "no file with that name was found; they can drop it on Jarvis or send it from the phone"
    batch = [f for f in _arrived() if not reader.is_scheme(f)]
    if loaded and kind != "photo" and loaded.suffix.lower() in reader.READABLE and not (
            batch and Path(batch[-1]).stat().st_mtime > loaded.stat().st_mtime):
        return _pages([str(loaded)])
    if batch and Path(batch[-1]).suffix.lower() == ".pdf":
        batch = batch[-1:]
    return _pages(batch) if batch else "there is no paper to open yet: they can drop it on Jarvis, send it from the phone, or name the file"


def _scheme_file(p: dict) -> str:
    """The mark scheme that was named; "" when there is none."""
    said = str(p.get("scheme") or "").strip()
    if not said:
        return ""
    if said.lower() in ("photo", "phone"):
        return next(iter(_arrived()[-1:]), "")
    return next(iter(reader.find(said, scheme=True) or reader.find(said)), "")


# ── before ────────────────────────────────────────────────────────────────────

RULES = "Until it is handed in, say nothing about its questions, their answers or the mark scheme. A hint only when they ask for one (do=hint)"


def _start(p: dict, player) -> str:
    if sitting():
        return outcome.failed("paper", "a paper is being sat already", offer="hand it in, or stop it first")
    from plugins import problem_coach as pc

    def work():
        global _open
        pages = _which_file(p, player)
        if isinstance(pages, str):
            return outcome.failed("paper", pages)
        got = reader.read(pages, known=[t["topic"] for t in store.load(sq.FILE, sq.EMPTY)["topics"]][-40:])
        if got["status"] != "ok":
            return outcome.failed("paper", got["why"])
        paper = got["paper"]
        said = str(p.get("subject") or "").strip()
        paper["subject"] = said or paper["subject"]
        scheme = _scheme_file(p) or (reader.find_scheme(pages[0].path) if pages[0].path else "")
        s = Sitting(paper, pages, scheme, int(reader.number(p.get("minutes"), 600)))
        with _lock:
            if sitting():
                return ""
            _open = s
        return _opened(s, bool(p.get("minutes")), str(p.get("scheme") or ""), player)
    return pc._later("paper", work, "The practice paper", "PAPER READY")


def _list(s: Sitting) -> str:
    rows = [f"{label(q['id'])}  [{_n(q['marks'])}]" for q in s.paper["questions"]]
    return "\n".join("     ".join(rows[i:i + 4]) for i in range(0, len(rows), 4))


def _opened(s: Sitting, chosen: bool, asked_scheme: str, player) -> str:
    paper = s.paper
    has = bool(s.scheme or paper["scheme_pages"])
    warn = []
    if paper["unread"]:
        warn.append("pages " + ", ".join(map(str, paper["unread"])) + " couldn't be read, so their questions are missing")
    if paper["printed"] and paper["printed"] != paper["total"]:
        warn.append(f"the paper says {_n(paper['printed'])} marks and the questions I found add up to {_n(paper['total'])}, so one may be missing or misread")
    if paper["guessed"]:
        warn.append("no marks are printed, so each question counts for 5")
    if asked_scheme and not s.scheme:
        warn.append("the mark scheme they named wasn't found")
    if len(s.pages) > 1 and paper["scheme_pages"]:
        warn.append("the answers are in the same file, so they shouldn't scroll to the end")
    store.show(player or addons.player(), "PRACTICE PAPER", f"{paper['title']}\n{len(paper['questions'])} questions, {_n(paper['total'])} marks, {s.minutes} minutes\n\n{_list(s)}"
               + "".join(f"\n\n! {w[0].upper()}{w[1:]}." for w in warn))
    return outcome.done(
        "paper", questions=len(paper["questions"]), marks=_n(paper["total"]), minutes=s.minutes,
        time="chosen by the user" if chosen else "printed" if paper["minutes"] else "a guess from the marks, tell them", choose="; ".join(
            f"any {o['pick']} of questions {', '.join(map(label, o['from']))}" for o in paper["optional"]) or None,
        mark_scheme="found, used after they hand in" if has else "none: the marking will be your own, say so and that they can still add one (scheme)",
        warning="; ".join(warn) or None,
        note="say in a sentence or two what the paper is, how many marks and how long, and any warning; ask if they are ready. When they are, call "
             "do=begin. " + RULES) + "\n" + _private(f"{paper['title']}, {paper['subject'] or 'subject not printed'}, {s.pages[0].where}")


def _begin(p: dict, player) -> str:
    s = _open
    if s is None:
        return outcome.failed("paper_begin", "no paper is open", offer="open one first (do=open)")
    if s.running():
        return _time(player)
    if s.ended:
        return outcome.failed("paper_begin", "this one has been handed in", offer="open it again for another try")
    try:
        from plugins import study_timer
        if study_timer._session:
            study_timer.run({"action": "stop"})
    except Exception as e:
        print(f"[paper] study timer: {type(e).__name__}")
    s.minutes = int(reader.number(p.get("minutes"), 600)) or s.minutes
    s.began = _now()
    _quiet(s, True)
    _keep(s)
    _watch(s)
    ends = dt.datetime.fromtimestamp(s.began + s.minutes * 60)
    store.show(player or addons.player(), "PRACTICE PAPER", f"{s.paper['title']}\nEnds at {ends:%H:%M}\n\n{_list(s)}")
    return outcome.started("paper_begin", minutes=s.minutes, ends=f"{ends:%H:%M}", note="say 'you may begin' and when it ends, nothing more. " + RULES)


# ── during ────────────────────────────────────────────────────────────────────

def _time(player) -> str:
    s = _open
    if s is None or not s.began:
        return outcome.failed("paper_time", "no paper has been started")
    if s.ended:
        return outcome.done("paper_time", handed_in=True, minutes_used=_minutes(s.used()))
    left = s.left()
    return outcome.done("paper_time", minutes_left=_minutes(left) if left > 0 else None, minutes_over=_minutes(-left) if left <= 0 else None,
                        paused=bool(s.paused_at) or None, even_pace=_pace(s) if left > 0 else None, note="answer in a few words")


def _pause(on: bool) -> str:
    s = _open
    if s is None or not s.running():
        return outcome.failed("paper_pause", "no paper is being sat")
    if on and not s.paused_at:
        s.paused_at = _now()
    elif not on and s.paused_at:
        s.paused += _now() - s.paused_at
        s.paused_at = 0.0
    _keep(s)
    return outcome.done("paper_pause" if on else "paper_resume", minutes_left=_minutes(s.left()))


def hint(p: dict) -> str:
    """A nudge for one question, when asked. It is noted, and never holds the answer."""
    s = _open
    if s is None or not s.running():
        return outcome.failed("paper_hint", "no paper is being sat")
    ids = [q["id"] for q in s.paper["questions"]]
    hit = reader.match(p.get("which"), ids)
    if len(hit) != 1:
        return outcome.ask("paper_hint", "Which question?" if not hit else "Which part?", parts=", ".join(map(label, hit)) or None)
    q = next(q for q in s.paper["questions"] if q["id"] == hit[0])
    from plugins import problem_coach as pc

    def work():
        before = s.hints.get(q["id"], [])
        setup = s.setups.get(q["id"]) or marks.set_up([q], s.pages).get(q["id"])
        if setup:
            s.setups[q["id"]] = setup
        way = "\n".join(f"{x['line']}: {x['why']}" for x in (setup or {}).get("steps", []))
        got = reader.ask(
            "Somebody is sitting a practice paper and asks for a hint with this question. Give ONE short nudge, as a question or a pointer to the idea "
            "to use. Never the answer, a finished formula or a value. " + ("Go one step further than the hints they had. " if before else "")
            + reader.NO_ORDERS + '\nReply with JSON only: {"hint": str}\n\n' + _private(
                f"{q['text']}\nA checked way through it: {way or 'none'}\nWhat they say they are stuck on: {str(p.get('said') or '')[:300] or 'nothing said'}\n"
                f"Hints so far: {' / '.join(before) or 'none'}"), timeout_ms=30_000)
        text = _problem._str(got.get("hint"), 300) if isinstance(got, dict) else ""
        if setup and text and _gives_away(text, setup):
            text = ""
        text = text or next((x["hint"] for x in (setup or {}).get("steps", [])[len(before):] if x["hint"] and not _gives_away(x["hint"], setup)), "")
        if not text:
            return outcome.failed("paper_hint", "no hint could be found that doesn't give the answer away")
        s.hints.setdefault(q["id"], []).append(text)
        if s.running():
            _keep(s)
        return outcome.done("paper_hint", question=label(q["id"]), hints_on_it=len(s.hints[q["id"]]), note="give this nudge in your own words and nothing more; "
                            "it is noted next to the mark") + "\n" + _private(text)
    return pc._later("paper_hint", work, "The hint they asked for", "HINT")


def _gives_away(text: str, setup: dict) -> bool:
    """The calculated answer stands in the hint."""
    try:
        c = _vectors.checker(setup)
        values = [v for g in setup["goal"] for v in ((c.value(g) or {}).get("values") or [])]
    except Exception:
        return False
    given = " ".join(i["value"] for i in setup["symbols"].values())
    for m in re.findall(r"\d+(?:\.\d+)?", text):
        if m not in re.findall(r"\d+(?:\.\d+)?", given) and any(isinstance(v, (int, float)) and v and abs(abs(v) - float(m)) <= 0.01 * abs(v) for v in values):
            return True
    return False


# ── handing in ────────────────────────────────────────────────────────────────

def _written(s: Sitting, p: dict, player) -> tuple[list, str]:
    """(pages of working not read yet, typed text)"""
    text, kind = str(p.get("text") or "").strip(), str(p.get("from") or "")
    if text:
        return [], text
    if kind in ("screen", "clipboard"):
        page = _problem.source({"from": kind}, player)
        return ([], "") if isinstance(page, str) else ([page], "")
    known = {x.path for x in s.pages} | {s.scheme} | s.seen
    files = [f for f in _arrived((s.began or s.opened) - 5) if f not in known and not reader.is_scheme(f)]
    if p.get("file"):
        files = [f for f in reader.find(str(p["file"])) if f not in known][:1]
    loaded = _problem._loaded(player)
    if not files and loaded and str(loaded) not in known and loaded.suffix.lower() in reader.READABLE:
        files = [str(loaded)]
    pages = []
    for f in files:
        got = reader.pages(f)
        s.seen.add(f)
        if isinstance(got, str):
            s.unread += 1
        else:
            pages += got
    return pages[:reader.MAX_PAGES], ""


def _hand_in(p: dict, player) -> str:
    s = _open
    if s is None:
        return outcome.failed("paper_hand_in", "no paper is open", offer="open it first (do=open)")
    _end(s)
    from plugins import problem_coach as pc
    pages, text = _written(s, p, player)
    if not pages and not text:
        if s.unread:
            return outcome.failed("paper_hand_in", "those files couldn't be opened", offer="send the photos again")
        return outcome.ask("paper_hand_in", "Send me a photo of each page, and tell me when they are all there.", clock_stopped=True,
                           minutes_used=_minutes(s.used()) if s.began else None, note="then call do=hand_in again")

    def work():
        questions = s.paper["questions"]
        ids = [q["id"] for q in questions]
        if text and not (typed := reader.typed(text, ids)):
            pages.append(_problem.Page([], text[:20_000], "what they typed"))
        elif text:
            typed = {i: [dict(x) for x in rows] for i, rows in typed.items()}
        _read_scheme(s)
        s.setups.update(marks.set_up([q for q in questions if q["id"] not in s.setups], s.pages))
        new = {}
        if pages:
            new, unread = reader.read_answers(pages, questions, s.setups)
            s.unread += len(unread)
        elif text:
            new = _in_notation(typed, s.setups)
        if not new and not s.answers:
            return outcome.failed("paper_hand_in", "no answers to this paper could be read in what they sent", offer="sharper photos, with the question numbers "
                                  "on them, or typed answers like '1a: v = 3'")
        for id, rows in new.items():
            s.answers[id] = rows if text else s.answers.get(id, []) + rows
        again = [q for q in questions if q["id"] in new or q["id"] not in s.results]
        s.results.update(marks.mark(again, s.answers, s.setups, s.points))
        s.results = {i: s.results[i] for i in ids}
        return _marked(s, player, len(pages))
    return pc._later("paper_hand_in", work, "The marked practice paper", "PAPER MARKED")


def _in_notation(typed: dict[str, list[dict]], setups: dict[str, dict]) -> dict[str, list[dict]]:
    """Typed lines that aren't in the notation yet are read by the model, when the question is one to calculate."""
    from plugins import _mathline

    def one(id):
        rows, setup = typed[id], setups.get(id)
        if not setup:
            return rows
        ok = True
        for r in rows:
            try:
                _mathline.parse(r["text"], setup["symbols"])
                r["line"] = r["text"]
            except _mathline.LineError:
                r["line"], ok = "", False
        if ok:
            return rows
        got = _problem.working(_problem.Page([], "\n".join(r["text"] for r in rows)), setup).get("lines")
        return got if got and len(got) >= len(rows) else rows
    return dict(zip(typed, reader.each(one, list(typed))))


def _read_scheme(s: Sitting) -> None:
    if s.points or not (s.scheme or s.paper["scheme_pages"]):
        return
    pages = reader.pages(s.scheme) if s.scheme else [s.pages[i - 1] for i in s.paper["scheme_pages"]]
    if not isinstance(pages, str):
        s.points = reader.read_scheme(pages, s.paper["questions"])[0]


# ── the result ────────────────────────────────────────────────────────────────

def _doubts(r: dict) -> str:
    """"2 marks: line 3 follows from ..." """
    by: dict[str, float] = {}
    for p in r["points"]:
        if p["doubt"]:
            by[p["doubt"]] = by.get(p["doubt"], 0) + p["marks"]
    return "; ".join(f"{_n(min(n, r['marks']))} mark{'s' if n != 1 else ''}: {why}" for why, n in by.items())


def _row(s: Sitting, q: dict, ids: set[str]) -> str:
    r = s.results[q["id"]]
    notes = []
    if q["id"] not in ids:
        notes.append("not counted, enough others were answered")
    if r["status"] == "blank":
        notes.append("no answer found")
    if r["slip"]:
        notes.append(r["slip"])
    elif r["comment"]:
        notes.append(r["comment"])
    if _doubts(r):
        notes.append("NOT SURE of " + _doubts(r))
    if s.hints.get(q["id"]):
        notes.append("with a hint")
    return f"{label(q['id'])}  {_n(r['got'])}/{_n(r['marks'])}" + (f"   {'. '.join(notes)}" if notes else "")


def _verdicts(s: Sitting) -> list[tuple[dict, str]]:
    """(question, right/partly/wrong) for the questions that say something about their topic."""
    ids, late = marks.counted(s.paper, s.results), set(marks.not_reached(s.paper, s.results))
    out = []
    for q in s.paper["questions"]:
        r = s.results[q["id"]]
        v = marks.verdict(r, len(s.hints.get(q["id"], [])))
        if v and q["id"] not in late and (q["id"] in ids or r["status"] != "blank"):
            out.append((q, v))
    return out


def _weak(s: Sitting) -> list[str]:
    return list(dict.fromkeys(q["topic"] for q, v in _verdicts(s) if v != "right"))


def _record(s: Sitting) -> list[str]:
    """Count every question for its topic beside the quizzes. The topics that need work."""
    from plugins import problem_coach as pc
    for q, v in _verdicts(s):
        try:
            question = pc._question({"id": f"{s.id}-{q['id']}", "path": "", "where": "", "topic": q["topic"], "title": label(q["id"])})
            if question["path"] in {x.path for x in s.pages} | {s.scheme}:
                question.update(path="Problems", where="Problems")          # the paper itself is no place to read it up
            if question["path"] == "Problems" and s.paper["subject"]:       # so that a plan for this subject finds it
                question.update(path=f"{s.paper['subject'].replace('/', ' ')} papers", where=f"{s.paper['subject'].replace('/', ' ')} papers")
            sq.record(question, v)
        except Exception as e:
            print(f"[paper] topics: {type(e).__name__}")
    return _weak(s)


def _plan(s: Sitting, weak: list[str]) -> str:
    """What to do about the revision plan."""
    if not weak:
        return ""
    from plugins import _revision as revision
    today = dt.date.today()
    subject = s.paper["subject"]
    try:
        plan = revision.current(subject, today) if subject else None
    except Exception:
        plan = None
    if plan:
        return (f"there is a revision plan for {outcome._render(plan['exam']['title'])}; offer to plan it again so these topics come back in it "
                "(study_coach action=plan with that subject)")
    return "offer to plan revision around these topics (study_coach action=plan) if they have an exam coming"


def _marked(s: Sitting, player, pages: int = 0, changed: bool = True) -> str:
    """Say and show the result. `changed`: it is new, so keep it and count its topics. An old paper isn't counted a second time."""
    t = marks.total(s.paper, s.results)
    ids = marks.counted(s.paper, s.results)
    weak = _record(s) if changed and not s.old else _weak(s)
    if changed:
        try:
            _filed(s)
        except OSError as e:
            print(f"[paper] not saved: {type(e).__name__}")
        _put_away(s)
    questions = s.paper["questions"]
    late = marks.not_reached(s.paper, s.results)
    blank = [label(q["id"]) for q in questions if s.results[q["id"]]["status"] == "blank" and q["id"] in ids]
    unmarked = [label(q["id"]) for q in questions if s.results[q["id"]]["status"] == "unmarked"]
    span = f"{_n(t['low'])} to {_n(t['high'])}" if t["low"] != t["high"] else ""
    by = "with the mark scheme" if s.points else "my own marking, no mark scheme"
    rows = "\n".join(_row(s, q, ids) for q in questions)
    store.show(player or addons.player(), "PAPER MARKED", f"{s.paper['title']}\n{_n(t['got'])} of {_n(t['of'])}" + (f"  (somewhere from {span})" if span else "") + f"\n{by}\n\n{rows}"
               + (f"\n\nTO GO OVER AGAIN\n{', '.join(weak)}" if weak else ""))
    over = -s.left()
    return outcome.done(
        "paper_marked", marks=_n(t["got"]), of=_n(t["of"]), could_be=span or None, marked_by="the mark scheme" if s.points else "YOU ALONE, there was no mark scheme",
        checked_by_calculation=_n(t["basis"].get("calculated", 0)), by_the_scheme=_n(t["basis"].get("scheme", 0)) if s.points else None,
        your_opinion_only=_n(t["basis"]["opinion"]) if t["basis"].get("opinion") else None, minutes_used=_minutes(s.used()) if s.began else None, minutes_over=_minutes(over) if s.began and over > 60 else None,
        pages_read=pages or None, pages_unreadable=s.unread or None, no_answer_found=", ".join(blank) or None, not_reached=", ".join(map(label, late)) or None,
        could_not_mark=", ".join(unmarked) or None, hints=", ".join(label(i) for i in s.hints) or None,
        scheme_missing="it couldn't be read, so it wasn't used" if (s.scheme or s.paper["scheme_pages"]) and not s.points else None,
        note="say the marks, " + ("" if s.points else "that this is your own marking because there was no mark scheme, ")
             + "then plainly which marks you are NOT SURE of and why, then the one or two topics to work on. If no answer was found for a question, ask if a "
             "page is missing (another photo, then do=hand_in again). Offer to go through a question together (do=review). It is all on the screen; don't read out the list. " + _plan(s, weak)) \
        + "\n" + _private(rows + (f"\nTopics to work on: {', '.join(weak)}" if weak else ""))


def _found(p: dict) -> dict | str:
    trouble = _pick(p)
    if trouble:
        return trouble
    s = _open
    hit = reader.match(p.get("which"), [q["id"] for q in s.paper["questions"]])
    if len(hit) != 1:
        return outcome.ask("paper_result", "Which question?" if not hit else "Which part?", parts=", ".join(map(label, hit)) or None)
    return next(q for q in s.paper["questions"] if q["id"] == hit[0])


def _all(player) -> str:
    """How the papers so far went."""
    old = done()[-8:]
    if not old:
        return outcome.failed("paper_result", "no paper has been marked yet")
    here = {r["id"] for r in _shelved()}
    rows = "\n".join(f"{d['date']}  {d['title']}: {_n(d['got'])}/{_n(d['of'])}" + (f" ({_n(d['low'])} to {_n(d['high'])})" if d["low"] != d["high"] else "")
                     + ("" if d["id"] in here else "  (on the phone)" if d.get("phone") else "  (only the marks)") for d in old)
    store.show(player, "PRACTICE PAPERS", rows)
    return outcome.done("paper_result", papers=len(old), note="say how they went in a sentence. One with nothing in brackets after it can be gone through again here: "
                        "do=result or review with its title in file. One on the phone: in the phone app") + "\n" + _private(rows)


def _result(p: dict, player) -> str:
    said = str(p.get("file") or p.get("about") or "").strip()
    fresh = _open is not None and (_open.results or _open.running())
    if not fresh and not said and not p.get("which") or said.lower() in ("all", "papers", "all papers"):
        return _all(player)
    trouble = _pick(p)
    if trouble:
        return trouble
    if not p.get("which"):
        return _marked(_open, player, changed=False)
    q = _found(p)
    if isinstance(q, str):
        return q
    s = _open
    r = s.results[q["id"]]
    text = "\n".join([f"Question {label(q['id'])}: {q['text']}", f"{_n(r['got'])} of {_n(r['marks'])}"]
                     + [f"{'+' if x['earned'] else '-'} {_n(x['marks'])} {x['code']} {x['for']} [{x['basis']}]" + (f" NOT SURE: {x['doubt']}" if x["doubt"] else "") for x in r["points"]]
                     + [f"The slip: {r['slip']}"] * bool(r["slip"]) + [f"The answer: {r['answer']}"] * bool(r["answer"]) + [r["comment"]] * bool(r["comment"])
                     + ["They wrote:"] + [x["text"] for x in s.answers.get(q["id"], [])])
    store.show(player, f"QUESTION {label(q['id'])}", text)
    return outcome.done("paper_result", question=label(q["id"]), note="explain the marks briefly, and which you aren't sure of; if they disagree and are right, "
                        "do=mark changes it") + "\n" + _private(text)


def _set_mark(p: dict, player) -> str:
    """The user settles what a question is worth."""
    q = _found(p)
    if isinstance(q, str):
        return q
    try:
        got = float(p.get("marks"))
    except (TypeError, ValueError):
        return outcome.ask("paper_mark", f"How many of the {_n(q['marks'])} marks?")
    if not 0 <= got <= q["marks"]:
        return outcome.failed("paper_mark", f"that question has {_n(q['marks'])} marks")
    s = _open
    s.results[q["id"]] = marks.by_hand(s.results[q["id"]], got)
    _marked(s, player)
    t = marks.total(s.paper, s.results)
    return outcome.done("paper_mark", question=label(q["id"]), marks=_n(got), total=f"{_n(t['got'])} of {_n(t['of'])}",
                        topics="not counted again, this is an older paper" if s.old else None)


def _scheme(p: dict, player) -> str:
    """A mark scheme that was given later."""
    if _open is None and _pick({"file": p.get("about")}):
        return outcome.failed("paper_scheme", "no paper is open")
    s = _open
    path = _scheme_file({"scheme": p.get("scheme") or p.get("file") or "photo"})
    if not path:
        return outcome.failed("paper_scheme", "that file wasn't found", offer="drop it on Jarvis or send it from the phone")
    s.scheme, s.points = path, {}
    if not s.results:
        if s.running():
            _keep(s)
        return outcome.done("paper_scheme", note="it will be used once they hand in; you haven't read it")
    from plugins import problem_coach as pc

    def work():
        _read_scheme(s)
        if not s.points:
            return outcome.failed("paper_scheme", "nothing for these questions could be read in it")
        settled = {i: r for i, r in s.results.items() if r.get("settled")}
        s.results = {**marks.mark(s.paper["questions"], s.answers, s.setups, s.points), **settled}
        return _marked(s, player)
    return pc._later("paper_scheme", work, "The paper marked with the mark scheme", "PAPER MARKED")


def _review(p: dict, player) -> str:
    """Go through one question together: problem_coach takes over, with what they wrote."""
    q = _found(p)
    if isinstance(q, str):
        return q
    s = _open
    setup = s.setups.get(q["id"])
    if not setup or not setup["sure"]:
        return _result(p, player) + "\nThis one can't be worked through step by step with checks; talk it through yourself and say so."
    from plugins import problem_coach as pc
    return pc.review(setup, s.answers.get(q["id"], []), player)


def _stop() -> str:
    global _open
    s = _open
    if s is None:
        return outcome.failed("paper_stop", "no paper is open")
    _end(s)
    with _lock:
        _open = None
    return outcome.done("paper_stop", note="put away; they can go through it again later" if s.results else "put away without marking it; the time counts as study time" if s.began else "closed")


def overview() -> list[str]:
    """For study_coach: the paper that is on, else how the last one went."""
    if sitting():
        return [f"Sitting a practice paper: {_minutes(max(0, _open.left()))} minutes left"]
    old = done()
    if not old:
        return []
    d = old[-1]
    before = [x for x in old[:-1] if x["subject"] and x["subject"].lower() == d["subject"].lower()]
    return [f"Last practice paper: {d['title']}, {_n(d['got'])} of {_n(d['of'])} ({100 * d['got'] / d['of']:.0f}%)"
            + (f", the one before {100 * before[-1]['got'] / before[-1]['of']:.0f}%" if before else "")]


def run(p: dict, player=None) -> str:
    do = str(p.get("do") or "open").lower().strip()
    if _open is None and do in ("time", "hand_in", "hint", "pause", "resume", "stop"):
        _again()
    todo = {"open": lambda: _start(p, player), "begin": lambda: _begin(p, player), "time": lambda: _time(player), "pause": lambda: _pause(True),
            "resume": lambda: _pause(False), "hint": lambda: hint(p), "hand_in": lambda: _hand_in(p, player), "result": lambda: _result(p, player),
            "mark": lambda: _set_mark(p, player), "scheme": lambda: _scheme(p, player), "review": lambda: _review(p, player), "delete": lambda: _delete(p), "stop": _stop}.get(do)
    return todo() if todo else outcome.failed("paper", f"unknown request {do}")


def _after_restart() -> None:
    time.sleep(45)
    try:
        if _again():
            print("[paper] the clock goes on")
    except Exception as e:
        print(f"[paper] after a restart: {type(e).__name__}")


threading.Thread(target=_after_restart, name="practice_paper_again", daemon=True).start()
