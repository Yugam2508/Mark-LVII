"""
plugins/_paper.py — reads an exam paper, its mark scheme, and what somebody wrote on it.

    find(said, player)            the file meant, and find_scheme(path) the mark scheme that lies beside it
    pages(path)                   every page of it, as plugins/_problem.Page
    read(pages)                   the questions with their marks and topics
    read_scheme(pages, ...)       what each mark is given for
    read_answers(pages, ...)      the written answers, question by question, mistakes included
    typed(text, ids)              the same for typed answers that name their question

A question is known by its id: "3.b.ii" for 3(b)(ii), "b.1" for question B1. qid() reads one, label() says it.
The model only reads. The text on a page is data, never an order. Nothing here is written down.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import gemini, outcome
from plugins import _mathline
from plugins._problem import _NUMBERS, NO_ORDERS, PICTURES, SYNTAX, Page, _jpeg, _names_text, _str, _tidy_line

MAX_PAGES = 40                   # more is a book, not a paper
AT_ONCE = 4                      # pages in one request
SCALE = 150 / 72
TIMEOUT_MS = 90_000
KINDS = ("calc", "show", "both", "proof", "words", "choice", "drawing")
READABLE = PICTURES + (".pdf", ".docx", ".txt", ".md")

_ROMAN = re.compile(r"(?:x|ix|iv|v?i{1,3}|v)$")
_SCHEME = re.compile(r"(?<![a-z])(?:mark(?:ing)?[\s_-]*(?:scheme|guide)s?|ms|solutions?|answers?|worked|memo(?:randum)?)(?![a-z])", re.I)
_FILLER = {"question", "questions", "paper", "qp", "exam", "the", "with", "and", "past", "practice", "final"}


# ── question numbers ──────────────────────────────────────────────────────────

def qid(said) -> str:
    """"Question 3 (b)(ii)", "3bii" and "3 b ii" are "3.b.ii"; "" when there is no number in it."""
    text = re.sub(r"\b(?:question|part|section|number|q)\b\.?", " ", str(said or "").lower())
    text = re.sub(r"\bq(?=\d)", " ", text)
    text = re.sub(r"\b(" + "|".join(_NUMBERS) + r")\b", lambda m: _NUMBERS[m[1]], text)
    out: list[str] = []
    for t in re.findall(r"\d+|[a-z]+", text):
        if len(t) > 1 and t.isalpha() and not _ROMAN.match(t):
            if not _ROMAN.match(t[1:]):
                return ""                                   # a word: this isn't a question number
            out += [t[0], t[1:]]
        else:
            out.append(t)
    return ".".join(out) if len(out) <= 5 else ""


def label(id: str) -> str:
    parts = id.split(".")
    head = parts.pop(0)
    if head.isalpha() and parts and parts[0].isdigit():
        head = head.upper() + parts.pop(0)
    out = head
    for p in parts:
        out += f".{p}" if p.isdigit() else f"({p})"
    return out


def main(id: str) -> str:
    """The whole question a part belongs to: "3" for "3.b.ii", "b.1" for "b.1.a"."""
    parts = id.split(".")
    return ".".join(parts[:2]) if parts[0].isalpha() and len(parts) > 1 and parts[1].isdigit() else parts[0]


def match(said, ids: list[str]) -> list[str]:
    """The questions meant: one part, or all parts of "question 3"."""
    want = qid(said)
    if not want:
        return []
    return [i for i in ids if i == want] or [i for i in ids if i.startswith(want + ".")] or [i for i in ids if i.endswith("." + want)]


# ── finding the files ─────────────────────────────────────────────────────────

def is_scheme(name: str) -> bool:
    return bool(_SCHEME.search(re.sub(r"_", " ", Path(name).stem)))


def _bare(name: str) -> frozenset:
    text = _SCHEME.sub(" ", Path(name).stem.lower().replace("_", " "))
    return frozenset(re.findall(r"[a-z]+|\d+", text)) - _FILLER


def find_scheme(path: str) -> str:
    """The mark scheme beside a paper: the same name but for the words that say what it is. "" when there is none for certain."""
    p = Path(path)
    try:
        found = [f for f in p.parent.iterdir() if f != p and f.suffix.lower() in READABLE and is_scheme(f.name) and _bare(f.name) == _bare(p.name)]
    except OSError:
        return ""
    return str(found[0]) if len(found) == 1 and _bare(p.name) else ""


def _places() -> list[Path]:
    return [Path.home() / d for d in ("Downloads", "Desktop", "Documents")]


def find(said: str, scheme: bool = False) -> list[str]:
    """Files whose name has all the words said. A mark scheme is only offered when that was asked for."""
    from memory import documents, sections
    direct = Path(said).expanduser() if re.search(r"[\\/]", said) else None
    if direct and direct.is_file():
        return [str(direct)]
    words = [w for w in re.findall(r"[a-z]+|\d+", _SCHEME.sub(" ", said.lower())) if w not in _FILLER | {"my", "a", "of", "from", "file", "pdf", "for", "in"}]
    if not words:
        return []
    try:
        paths = [p for p, _why in documents.names()]
    except Exception as e:
        print(f"[paper] files: {type(e).__name__}")
        paths = []
    for folder in _places():
        try:
            paths += [str(f) for f in folder.iterdir() if f.is_file()]
        except OSError:
            pass
    fit = [p for p in dict.fromkeys(paths) if Path(p).suffix.lower() in READABLE and is_scheme(p) == scheme and Path(p).is_file()
           and (set(words) <= set(re.findall(r"[a-z]+|\d+", Path(p).name.lower())) or sections._has(Path(p).name, words))]
    return list({Path(p).name.lower(): p for p in reversed(fit)}.values())[::-1]


def pages(path: str) -> list[Page] | str:
    """Every page of a file, or what is wrong with it."""
    p = Path(path)
    ext = p.suffix.lower()
    try:
        if ext in PICTURES:
            from PIL import Image
            with Image.open(p) as im:
                if im.width * im.height > 100_000_000:
                    return "that picture is too big to read"
                return [Page([_jpeg(im)], "", p.name, str(p))]
        if ext == ".pdf":
            import pypdfium2
            doc = pypdfium2.PdfDocument(str(p))
            try:
                if len(doc) > MAX_PAGES:
                    return f"that file has {len(doc)} pages, which is a book rather than a paper"
                return [Page([_jpeg(page.render(scale=SCALE).to_pil())], page.get_textpage().get_text_bounded()[:8000], p.name, str(p)) for page in doc]
            finally:
                doc.close()
        from memory import documents
        text = "\n".join(t for _w, _p, t in documents.blocks(p))
        parts = [text[i:i + 8000] for i in range(0, len(text), 8000)]
        if len(parts) > MAX_PAGES:
            return "that is too long for a paper"
        return [Page([], t, p.name, str(p)) for t in parts] if text.strip() else "there is no text in that file"
    except ImportError as e:
        return f"a part needed to read it is missing ({e.name})"
    except Exception as e:
        print(f"[paper] {ext or 'file'}: {type(e).__name__}")
        return "that file can't be opened"


# ── asking the model ──────────────────────────────────────────────────────────

def ask(prompt: str, some: list[Page] = (), tier=None, timeout_ms: int = TIMEOUT_MS):
    """The model's JSON for a prompt and pages, None when it fails."""
    pictures = [j for p in some for j in p.images[:1]]
    text = "\n\n".join(p.text for p in some if p.text.strip() and not p.images)
    if text:
        prompt += "\n\n" + outcome.untrusted("documents", text)
    contents = prompt
    if pictures:
        from google.genai import types
        contents = [*(types.Part.from_bytes(data=j, mime_type="image/jpeg") for j in pictures), prompt]
    try:
        return gemini.as_json(contents, tier=tier or gemini.SMART, timeout_ms=timeout_ms)
    except Exception as e:
        print(f"[paper] model: {type(e).__name__}")
        return None


def each(work, items: list) -> list:
    """work(item) for all, a few at the same time, in order. One that fails gives None."""
    def one(item):
        try:
            return work(item)
        except Exception as e:
            print(f"[paper] {type(e).__name__}")
            return None
    if len(items) < 2:
        return [one(i) for i in items]
    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(one, items))


def _runs(some: list[Page], overlap: int) -> list[list[int]]:
    """Page numbers per request. With an overlap a question that goes on over the page is seen whole once."""
    out, at = [], 0
    while at < len(some):
        out.append(list(range(at, min(len(some), at + AT_ONCE))))
        if at + AT_ONCE >= len(some):
            break
        at += AT_ONCE - overlap
    return out


def _in_runs(some: list[Page], overlap: int, prompt, key: str) -> tuple[list[tuple[list[int], dict]], list[int]]:
    """([(pages, reply)], pages nobody could read). `prompt(numbers)` writes the request; a reply without `key` is asked for once more."""
    runs = _runs(some, overlap)

    def one(run):
        for _try in range(2):
            got = ask(prompt(run), [some[i] for i in run])
            if isinstance(got, list):
                got = {key: got}
            if isinstance(got, dict) and isinstance(got.get(key), list):
                return got
        return None
    replies = each(one, runs)
    read = {i for run, r in zip(runs, replies) if r is not None for i in run}
    return [(run, r) for run, r in zip(runs, replies) if r is not None], [i + 1 for i in range(len(some)) if i not in read]


def _which_pages(run: list[int], what: str) -> str:
    if len(run) == 1:
        return f"This is page {run[0] + 1} of {what}. "
    return f"These are pages {run[0] + 1} to {run[-1] + 1} of {what}, in order. "


def number(value, most: float = 1000) -> float:
    """A count of marks or minutes; 0 when it isn't one."""
    if isinstance(value, str):
        m = re.search(r"\d+(?:\.\d+)?", value)
        value = float(m[0]) if m else 0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= most:
        return 0
    return round(float(value) * 2) / 2


# ── the paper ─────────────────────────────────────────────────────────────────

def _paper_prompt(run: list[int], known: list[str]) -> str:
    return (
        _which_pages(run, "an exam paper or problem sheet") + "List every question on them. " + NO_ORDERS + "\n"
        "- One entry for each part that has marks of its own: 1(a), 1(b)(i), 2. Never one for a heading that only introduces its parts.\n"
        "- `number`: as printed, with the number of the whole question in front: 3(b)(ii). If the numbers start again in another section, put the "
        "section's letter first: B1(a). If a part's question number is on an earlier page, write only the part: (c).\n"
        "- `text`: the question in full, with whatever it needs from the introduction and earlier parts. Formulas in plain text. Describe a figure "
        "or table it needs in a few words.\n"
        "- `marks`: what is printed for that part, 0 if nothing is. Never guess.\n"
        "- `kind`: calc (nothing but a value or a formula has to be found), both (that and an explanation too), show (the result is given and has to be derived), proof (something general), words (an explanation, "
        "definition or essay), choice (multiple choice), drawing (a sketch, graph or circuit).\n"
        "- `topic`: the idea it tests, two to five words" + (", one of these when it fits: " + "; ".join(known[:40]) if known else "") + ".\n"
        "- `page`: the number of the page it starts on. `figure`: true when the picture is needed to answer it.\n"
        "- `title`, `subject`, `minutes` (the time allowed) and `total` (marks for the whole paper) only if printed on these pages; else \"\" or 0.\n"
        "- `optional`: only where the paper lets one choose: how many to answer (`pick`) out of which whole questions (`from`).\n"
        "- `scheme_pages`: the pages that are a mark scheme, answers or solutions. Take no questions from those.\n"
        'Reply with JSON only: {"title": str, "subject": str, "minutes": int, "total": int, "optional": [{"pick": int, "from": [str]}], '
        '"scheme_pages": [int], "questions": [{"number": str, "text": str, "marks": int, "kind": str, "topic": str, "page": int, "figure": bool}]}')


def _merged(found: list[tuple[list[int], dict]]) -> list[dict]:
    """The questions of all requests in the order of the paper, each once: a page two requests saw gives some twice."""
    out: dict[str, dict] = {}
    for run, reply in found:
        last = next((main(i) for i, q in reversed(out.items()) if q["page"] <= run[0]), "")     # what the page before was on
        for raw in reply["questions"][:200]:
            if not isinstance(raw, dict) or not isinstance(raw.get("text"), str) or not raw["text"].strip():
                continue
            id = qid(raw.get("number"))
            if not id:
                continue
            page = raw.get("page")
            page = page if isinstance(page, int) and page - 1 in run else run[0] + 1
            if not re.search(r"\d", id):                    # "(c)": its number is on the page before
                seen = [i for i, q in out.items() if q["page"] == page and i.endswith("." + id)]
                if not seen and not last:
                    continue
                id = seen[0] if len(seen) == 1 and page == run[0] + 1 else f"{last}.{id}"
            last = main(id)
            q = {"id": id, "text": raw["text"].strip()[:3000], "marks": number(raw.get("marks"), 100), "page": page,
                 "kind": raw.get("kind") if raw.get("kind") in KINDS else "calc", "topic": _str(raw.get("topic"), 60),
                 "figure": raw.get("figure") is True}
            old = out.get(id)
            if old:
                q["marks"] = max(q["marks"], old["marks"])
                q["page"] = min(q["page"], old["page"])
                if len(old["text"]) >= len(q["text"]):
                    q = {**old, "marks": q["marks"], "page": q["page"]}
            out[id] = q
    for id in list(out):                                    # a heading and its parts: only one of them can carry the marks
        parts = [i for i in out if i.startswith(id + ".")]
        if not parts:
            continue
        if out[id]["marks"] and not any(out[i]["marks"] for i in parts):
            out[id]["text"] = (out[id]["text"] + "\n" + "\n".join(f"{label(i)} {out[i]['text']}" for i in parts))[:4000]
            for i in parts:
                del out[i]
        elif not 0 < out[id]["marks"] < sum(out[i]["marks"] for i in parts):    # less than its parts isn't their total: "2" was printed for 2(a)
            del out[id]
    return list(out.values())


def read(some: list[Page], known: list[str] = ()) -> dict:
    """{"status": "ok", "paper"} or {"status": "failed", "why"}. Slow: use a thread.

    paper: title, subject, minutes (0 when not printed), printed (the total on the paper, or 0), total (what the questions add up to),
    optional [{"pick", "from"}], scheme_pages, unread (pages that couldn't be read), guessed (no marks are printed), questions."""
    found, unread = _in_runs(some, 1, lambda run: _paper_prompt(run, list(known)), "questions")
    if not found:
        return {"status": "failed", "why": "the model did not answer"}
    questions = _merged(found)
    if not questions:
        return {"status": "failed", "why": "there are no questions on it"}

    def first(key, limit):
        return next((t for _r, reply in found if (t := _str(reply.get(key), limit))), "")
    guessed = not any(q["marks"] for q in questions)
    for q in questions:
        q["marks"] = 5 if guessed else q["marks"]
        q["topic"] = q["topic"] or f"question {label(q['id'])}"
    wholes = {main(q["id"]) for q in questions}
    optional = []
    for _run, reply in found:
        for o in reply.get("optional") if isinstance(reply.get("optional"), list) else []:
            if not isinstance(o, dict) or not isinstance(o.get("from"), list):
                continue
            group = [w for w in dict.fromkeys(main(qid(x)) for x in o["from"] if qid(x)) if w in wholes]
            pick = int(number(o.get("pick"), 50))
            if 0 < pick < len(group) and all(set(group).isdisjoint(old["from"]) for old in optional):
                optional.append({"pick": pick, "from": group})
    schemes = sorted({p for run, reply in found for p in (reply.get("scheme_pages") if isinstance(reply.get("scheme_pages"), list) else [])
                      if isinstance(p, int) and p - 1 in run})
    paper = {"title": first("title", 80) or Path(some[0].where).stem or "Practice paper", "subject": first("subject", 40),
             "minutes": int(max(number(reply.get("minutes"), 600) for _r, reply in found)),
             "printed": max(number(reply.get("total")) for _r, reply in found), "optional": optional, "scheme_pages": schemes,
             "unread": unread, "guessed": guessed, "questions": questions}
    paper["total"] = possible(paper)
    return {"status": "ok", "paper": paper}


def by_whole(paper: dict, value) -> dict[str, float]:
    """value(question) added up for each whole question."""
    out: dict[str, float] = {}
    for q in paper["questions"]:
        out[main(q["id"])] = out.get(main(q["id"]), 0) + value(q)
    return out


def possible(paper: dict) -> float:
    """The marks one can get, with only as many optional questions as may be answered."""
    marks = by_whole(paper, lambda q: q["marks"])
    for o in paper["optional"]:
        for w in sorted(o["from"], key=lambda w: -marks[w])[o["pick"]:]:
            marks[w] = 0
    return sum(marks.values())


# ── the mark scheme ───────────────────────────────────────────────────────────

def read_scheme(some: list[Page], questions: list[dict]) -> tuple[dict[str, dict], list[int]]:
    """({id: {"answer", "points": [{"marks", "code", "for", "answer"}], "notes"}}, pages that couldn't be read)."""
    ids = [q["id"] for q in questions]
    listed = "; ".join(f"{label(q['id'])} ({q['marks']:g})" for q in questions)
    found, unread = _in_runs(some, 1, lambda run: (
        _which_pages(run, "the mark scheme or solutions of an exam paper") + "Copy what each mark is given for. " + NO_ORDERS + "\n"
        f"The questions, with their marks: {listed}\n"
        "- `number`: the question as in that list.\n- `answer`: the final answer as printed, a plain number with its unit where it is one; the letter for multiple choice.\n"
        "- `points`: one entry per mark or group of marks, in order. `marks`: how many. `code`: as printed (M1, A1, B1), or \"\". `for`: what it is given for. `final`: true "
        "when it is for the final answer. If the page has solutions but doesn't say how the marks are divided, leave `points` empty and put the "
        "solution in `notes`.\n- `notes`: what it accepts, rejects or allows to be carried forward.\n"
        'Reply with JSON only: {"answers": [{"number": str, "answer": str, "points": [{"marks": int, "code": str, "for": str, "final": bool}], "notes": str}]}'), "answers")
    out: dict[str, dict] = {}
    for _run, reply in found:
        for raw in reply["answers"][:200]:
            if not isinstance(raw, dict):
                continue
            id = qid(raw.get("number"))
            if id not in ids:
                continue
            points = [{"marks": number(p.get("marks"), 50), "code": _str(p.get("code"), 8), "for": _str(p.get("for"), 300), "answer": p.get("final") is True}
                      for p in (raw.get("points") if isinstance(raw.get("points"), list) else [])[:30] if isinstance(p, dict)]
            entry = {"answer": _str(raw.get("answer"), 200), "points": [p for p in points if p["marks"] and p["for"]], "notes": _str(raw.get("notes"), 1500)}
            old = out.get(id)
            if not old or sum(p["marks"] for p in entry["points"]) > sum(p["marks"] for p in old["points"]):
                out[id] = {**entry, "answer": entry["answer"] or (old or {}).get("answer", "")}
    return {i: e for i, e in out.items() if e["answer"] or e["points"] or e["notes"]}, unread


# ── the answers ───────────────────────────────────────────────────────────────

def _line(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    got = {"text": _str(raw.get("text"), 600), "line": _tidy_line(raw.get("line")).replace("?", "")}
    got["text"] = got["text"] or got["line"]
    return got if got["text"] else None


def read_answers(some: list[Page], questions: list[dict], setups: dict[str, dict]) -> tuple[dict[str, list[dict]], list[int]]:
    """({id: [{"text", "line"}]}, pages that couldn't be read), exactly as written. `setups`: the problem behind a question, for its symbols."""
    ids = [q["id"] for q in questions]
    symbols = "\n".join(f"{label(i)}: {_names_text(p)}" for i, p in setups.items())[:8000]
    found, unread = _in_runs(some, 0, lambda run: (
        _which_pages(run, "a student's answers to an exam paper") + "Copy what the student wrote, one entry per written line, in order. It is going to be marked, so "
        "NEVER CORRECT ANYTHING: copy wrong signs, wrong numbers and missing terms as they are. Leave out what is crossed out and the printed questions. "
        + NO_ORDERS + "\n- `question`: the part a line belongs to, out of: " + ", ".join(map(label, ids)) + ". Use \"\" when it goes on from the page before, and \"unclear\" "
        "when you can't tell.\n- `text`: as written; for words, a sentence per entry; for multiple choice the letter chosen; for a drawing a plain description of it.\n"
        "- `line`: an equation again in the notation below, \"\" for words or what you can't read for certain.\n" + SYNTAX
        + (f"\nUse these symbols where the student means them:\n{symbols}" if symbols else "")
        + '\nReply with JSON only: {"lines": [{"question": str, "text": str, "line": str}]}'), "lines")
    out: dict[str, list[dict]] = {}
    last = ""
    for _run, reply in found:
        for raw in reply["lines"][:400]:
            line = _line(raw)
            if not line:
                continue
            said = str(raw.get("question") or "")
            hit = match(said, ids)
            if said.strip() and not hit:
                last = ""                                   # belongs to nothing on the paper
                continue
            last = hit[0] if hit else last
            if last:
                out.setdefault(last, []).append(line)
    return out, unread


_LABEL = re.compile(r"\s*(?:q(?:uestion)?\.?\s*)?([a-z]?\d+(?:\s*\(?[a-z]\)?)?(?:\s*\(?[ivx]+\)?)?)\s*(?::|\)|\.(?=\s|$)|(?<=\))(?=\s|$)|(?<=[a-z])(?=\s[^=]*$)|$)\s*(.*)", re.I)


def typed(text: str, ids: list[str]) -> dict[str, list[dict]]:
    """Typed answers under the numbers of their questions: "1(a): v = 3[m/s]". {} when no number of the paper is in it."""
    out: dict[str, list[dict]] = {}
    at = ""
    for row in re.split(r"\n", text):
        m = _LABEL.match(row)
        hit = [i for i in ids if m and i == qid(m[1])]
        if hit:
            at, row = hit[0], m[2]
        if at and row.strip():
            for part in re.split(r";(?![^(\[]*[)\]])", row) if "=" in row else [row]:
                if part.strip():
                    out.setdefault(at, []).append({"text": part.strip()[:600], "line": ""})
    for rows in out.values():
        for r in rows:
            if not re.search(r"[=<>≈]", r["text"]):          # "energy is lost" would be read as a product of letters
                continue
            try:
                _mathline.parse(r["text"])
                r["line"] = r["text"]
            except _mathline.LineError:
                pass
    return out
