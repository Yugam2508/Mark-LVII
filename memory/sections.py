"""
memory/sections.py — "chapter 3" in the user's own files, as passages in reading order.

Used by the study coach: a quiz or a revision plan needs one part of a book, not the best
matches for a question. Everything comes from the index of memory/documents.py.

HOW
    A numbered part is looked for as a file or folder ("ch03_waves.docx", "Week 2/"), as a heading
    in Word and Markdown, and as a line in a PDF, slides or plain text. The index has no line
    breaks, so for a PDF it only says which pages can hold the heading; those few pages are read
    again to tell a heading from a contents page, a running header and "as we saw in Chapter 3".
    Anything else that was said is the name of a file, a heading, or a subject to search for.

"JARVIS Life/" is in the same index but is Jarvis's own bookkeeping, so it is left out.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator, Optional

import numpy as np

from memory import documents as docs
from memory.documents import OVERLAP_WORDS, PASSAGE_WORDS, Hit

OWN_FOLDER = "jarvis life"
MAX_CHOICES = 6
GOOD_SHARE = 0.6                    # of the weight of a topic's words that a passage must carry
STEP = PASSAGE_WORDS - OVERLAP_WORDS

_KINDS = {"chapter": "chapter|chapt|chap|ch", "lecture": "lecture|lect|lec", "week": "week|wk", "unit": "unit",
          "module": "module|mod", "lesson": "lesson", "session": "session", "tutorial": "tutorial|tut", "lab": "lab",
          "part": "part|pt", "topic": "topic", "section": "section|sect|sec"}
_KIND_OF = {short: kind for kind, forms in _KINDS.items() for short in forms.split("|")}
_FORMS = "|".join(sorted(_KIND_OF, key=len, reverse=True))
_ONES = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth").split()
_WORDED = rf"(?:(?:{'|'.join(_TENS)})[\s-]+)?(?:{'|'.join(reversed(_ONES))})|{'|'.join(_TENS)}"
_NUMBER = rf"(?:\d{{1,3}}(?:\.\d{{1,3}})*(?!\d)|(?<=[\s_.\-])(?:{_WORDED}|[ivx]{{1,6}})(?![^\W_]))"
_PART = re.compile(rf"(?<![^\W_])({_FORMS})s?[\s_.\-#]*({_NUMBER})", re.I)
_PART_OF = {kind: re.compile(_PART.pattern.replace(_FORMS, forms), re.I) for kind, forms in _KINDS.items()}
_DOTTED = re.compile(r"(?<![\w.])(\d{1,2}(?:\.\d{1,2})*)(?=[.):]?\s+[^\W\d_])")

_PAGES = re.compile(r"\b(page|slide|pp?)s?\.?\s*(\d{1,4})"
                    r"(?:\s*(?:-|–|to|until|till|through|and)\s*(?:page\s*)?(\d{1,4}))?\b")

_GENERIC = docs._STOP | set("""all book books chapter chapters coach course document documents entire everything exam file
files folder lecture lectures material note notes page pages pdf please quiz questions reader revise revision slide slides
study subject test textbook the topic whole""".split())
_A_FILE = re.compile(r"\b(notes?|book|textbook|pdf|files?|documents?|folder|slides|reader)\b", re.I)
# "as we saw in Chapter 3": a line of a PDF can start in the middle of a sentence.
_MENTION = set("""a an and as at before by cf during e.g for from i.e in into like of on or our per plus read reread
revisit see since than that the this through to under unlike until using via with""".split())
_SMALL = set("a an and as at by for from in into of on or the to via with versus vs".split())
_AFTER_LAST = re.compile(r"\W*(appendix|appendices|bibliography|references|index|glossary|answers|solutions)\b", re.I)


@dataclass(frozen=True)
class Section:
    title: str              # short and speakable: 'Chapter 3: Diffraction' or 'Diffraction'
    path: str               # the file; the first one when it spans several
    passages: list[Hit]     # in reading order, without the overlap between neighbours


@dataclass(frozen=True)
class _File:
    id: int
    path: str
    lo: int                 # its passages are lo..hi: a file is written in one go
    hi: int                 # (the pages of a scan join them once the last one is read)

    @property
    def ext(self) -> str:
        return Path(self.path).suffix.lower()


@dataclass(frozen=True)
class _Mark:
    """Where a part starts: the passage, the word in it, and the page when that was looked up."""
    pid: int
    word: int
    number: tuple
    title: str
    page: int = 0
    level: int = 0
    top: bool = False       # nothing stands above it on that page

    @property
    def at(self) -> tuple[int, int]:
        return self.pid, self.word

    @property
    def end(self) -> tuple[int, int, int]:
        """What comes before it ends here, on this page (0: not looked up)."""
        return self.pid, self.word, self.page - self.top if self.page else 0


# ── what was said ─────────────────────────────────────────────────────────────

@lru_cache(maxsize=1024)
def _number(text: str) -> tuple:
    """(3,) for "3", "03", "iii" and "three", (2, 1) for "2.1", () when it is none."""
    text = text.lower().strip()
    if text[:1].isdigit():
        return tuple(int(n) for n in text.split("."))
    words = re.split(r"[\s-]+", text)
    if all(w in _TENS or w in _ONES for w in words):
        return (sum(_TENS.get(w) or _ONES.index(w) + 1 for w in words),)
    for n in range(1, 40):
        if _roman(n) == text:
            return (n,)
    return ()


def _roman(n: int) -> str:
    return "x" * (n // 10) + ["", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix"][n % 10]


def _worded(n: int) -> str:
    if n < 20:
        return _ONES[n - 1] if n else ""
    ten = next((w for w, v in _TENS.items() if v == n // 10 * 10), "")
    return f"{ten} {_ONES[n % 10 - 1]}" if ten and n % 10 else ten


def _in_digits(said: str) -> str:
    """"section two point one" -> "section 2.1", "the third chapter" -> "the chapter 3"."""
    s = said.lower().strip()
    s = re.sub(rf"\b({'|'.join(_ORDINALS)}|\d+(?=st|nd|rd|th))(?:st|nd|rd|th)?\s+({_FORMS})\b", lambda m:
               f"{m[2]} {m[1] if m[1].isdigit() else _ORDINALS.index(m[1]) + 1}", s)
    s = re.sub(rf"\b({_WORDED})\b", lambda m: str(_number(m[1])[0]), s)
    s = re.sub(rf"\b({_FORMS})\s+number\s+", r"\1 ", s)
    return re.sub(r"(?<=\d)\s+(?:point|dot)\s+(?=\d)", ".", s)


def _terms(text: str) -> list[str]:
    """The words that say which file or subject is meant."""
    words = [w.lstrip("0") or w for w in re.findall(r"[^\W\d_]+|\d+", re.sub(r"['’]s\b", "", text.lower()))]
    return [w for w in dict.fromkeys(words) if w not in _GENERIC]


def _has(name: str, terms: list[str]) -> bool:
    """Every term is a word of this name, give or take an ending: "optic" and "optics"."""
    words = [w.lstrip("0") or w for w in re.findall(r"[^\W\d_]+|\d+", name.lower())]
    return bool(terms) and all(any(w == t or min(len(w), len(t)) >= 4 and abs(len(w) - len(t)) <= 2
                                   and (w.startswith(t) or t.startswith(w)) for w in words) for t in terms)


def _called(files: list[_File], terms: list[str]) -> list[_File]:
    """The files with these words in their name, else those with them in the folders above."""
    return [f for f in files if _has(Path(f.path).stem, terms)] or [f for f in files if _has(f.path, terms)]


# ── the index ─────────────────────────────────────────────────────────────────

def _files(c) -> list[_File]:
    rows = c.execute("SELECT f.id, f.path, MIN(p.id), MAX(p.id) FROM passages p JOIN files f ON f.id=p.file "
                     "WHERE NOT (p.recognised AND p.file IN (SELECT file FROM scans)) GROUP BY p.file").fetchall()
    return sorted((_File(*r) for r in rows if OWN_FOLDER not in (x.lower() for x in re.split(r"[\\/]", r[1]))),
                  key=lambda f: _natural(f.path))


def _natural(path: str) -> list:
    """Chapter 10 after chapter 9."""
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", path.lower()) if x]


def _rows(c, lo: int, hi: int) -> list[tuple[int, str, int, str]]:
    return c.execute("SELECT p.id, p.place, p.page, w.text FROM passages p JOIN words w ON w.rowid=p.id "
                     "WHERE p.id BETWEEN ? AND ? ORDER BY p.id", (lo, hi)).fetchall()


def _matching(c, query: str, f: Optional[_File] = None) -> list[tuple[int, str, int, str]]:
    lo, hi = (f.lo, f.hi) if f else (0, 1 << 60)
    return c.execute("SELECT p.id, p.place, p.page, w.text FROM words w JOIN passages p ON p.id=w.rowid "
                     "WHERE words MATCH ? AND w.rowid BETWEEN ? AND ? ORDER BY w.rowid", (query, lo, hi)).fetchall()


def _pages_of(place: str) -> tuple[int, int]:
    m = re.fullmatch(r"pages? (\d+)(?:-(\d+))?", place)
    return (int(m[1]), int(m[2] or m[1])) if m else (0, 0)


def _pages_with(rows: list[tuple[int, str, int, str]]) -> list[int]:
    return sorted({p for _pid, place, _page, _text in rows for p in range(_pages_of(place)[0], _pages_of(place)[1] + 1)
                   if p})


def _runs_on(words: list[str], after: list[str]) -> bool:
    return len(words) == PASSAGE_WORDS and words[STEP:] == after[:OVERLAP_WORDS]


def _hits(c, f: _File, start: tuple[int, int, int], end: Optional[tuple[int, int, int]] = None) -> list[Hit]:
    """The text from (passage, word, page) up to (passage, word, last page). A passage gives up the words the
    next one repeats, not the other way round, so that its page stays the page its text starts on."""
    first, skip, page_there = start
    last, stop, last_page = end or (f.hi, 0, 0)
    rows = _rows(c, first, last + 1 if last < f.hi else f.hi)
    recognised = {r[0] for r in c.execute("SELECT id FROM passages WHERE recognised AND id BETWEEN ? AND ?", (first, last))}
    out = []
    for i, (pid, place, page, text) in enumerate(rows):
        if pid > last or (end and pid == last and not stop):
            break
        words = text.split()
        page_end = min(_pages_of(place)[1], last_page or 1 << 30)
        if i + 1 < len(rows) and _runs_on(words, rows[i + 1][3].split()):
            words = words[:STEP]
            page_end = min(page_end, rows[i + 1][2])
        if end and pid == last:
            words = words[:stop]
        if i == 0:
            words = words[skip:]
            page = page_there or page
        if not words:
            continue
        if page:
            place = f"page {page}" if page_end <= page else f"pages {page}-{page_end}"
        out.append(Hit(0.0, f.path, place, page, " ".join(words), pid in recognised))
    return out


# ── the pages themselves ──────────────────────────────────────────────────────

Lines = Callable[[int], Optional[list[str]]]


@contextmanager
def _open(f: _File) -> Iterator[Lines]:
    """page number -> its lines, or None when they can't be had: not a PDF, moved, or PDFium is busy.
    PDFium is not safe on two threads at once, and the index is read on another one."""
    pdf, held = None, False
    try:
        if f.ext == ".pdf":
            held = docs._scan_lock.acquire(timeout=0.2)
            if held:
                try:
                    import pypdfium2
                    pdf = pypdfium2.PdfDocument(f.path)
                except Exception:           # damaged since, gone, or the library isn't there
                    pdf = None

        @lru_cache(maxsize=None)
        def lines(n: int) -> Optional[list[str]]:
            if pdf is None or not 1 <= n <= len(pdf):
                return None
            page = pdf[n - 1]
            text = page.get_textpage()
            try:
                found = docs._joined(text.get_text_bounded() or "").splitlines()
            finally:
                text.close()
                page.close()
            if len(" ".join(found).split()) < docs.SCAN_WORDS:
                return None                 # a picture: what was recognised on it is only in the index
            return [" ".join(line.split()) for line in found if line.strip()]
        yield lines
    finally:
        if pdf is not None:
            pdf.close()
        if held:
            docs._scan_lock.release()


def _locate(c, f: _File, page: int, words: list[str]) -> Optional[tuple[int, int]]:
    """Where these words of a page stand in the index."""
    ids = c.execute("SELECT id FROM passages WHERE file=? AND page BETWEEN ? AND ? ORDER BY id",
                    (f.id, page - 3, page)).fetchall()
    n = len(words)
    for pid, place, _p, text in _rows(c, ids[0][0], ids[-1][0]) if ids and n else []:
        here = text.split()
        if _pages_of(place)[1] >= page:
            at = next((i for i in range(len(here) - n + 1) if here[i:i + n] == words), None)
            if at is not None and (at < STEP or pid == f.hi):
                return pid, at
    return None


# ── titles ────────────────────────────────────────────────────────────────────

def _short(title: str) -> str:
    title = title.strip(" \t.:;,|–—-_*#\"")
    if len(title) > 60:
        title = title[:60].rsplit(" ", 1)[0]
    if title.isupper() and len(title) > 4:
        title = title.capitalize()
    return title[:1].upper() + title[1:]


def _without_page(title: str, listed: bool = False) -> str:
    """"Waves . . . 57" -> "Waves". One digit is a page in a list of contents, else "World War 2"."""
    return re.sub(r"\s*(?:[.…·_]\s*){2,}\d+$|\s+" + (r"\d+$" if listed else r"\d{2,3}$"), "", title.strip())


def _named(kind: str, number: tuple, title: str) -> str:
    label = f"{kind.capitalize()} {'.'.join(map(str, number))}"
    return f"{label}: {title}" if title else label


def _flat_title(after: str) -> str:
    """The title in running text: capitalised words, up to where a sentence begins."""
    took: list[str] = []
    words = after.lstrip(" .:|–—-").split()
    for i, w in enumerate(words[:9]):
        if not (w[:1].isupper() or took and w.lower() in _SMALL):
            if len(took) > 1 and w[:1].islower():
                took.pop()                  # "Waves | Light is a wave"
            break
        took.append(w)
        if w[-1] in ".!?;,":
            break
    else:
        took = took if len(words) <= 9 else []
    while took and took[-1].lower() in _SMALL:
        took.pop()
    return _short(" ".join(took))


# ── parts inside a file ───────────────────────────────────────────────────────

def _query(kind: str, numbers: Optional[list[tuple]]) -> str:
    """The full-text query for "chapter 3" however it is written; any chapter when no numbers are given."""
    forms = _KINDS[kind].split("|")
    if numbers is None:
        return " OR ".join(f'"{f}"' for f in forms)
    if kind == "section":                   # mostly written as the bare number
        return " OR ".join(f'"{" ".join(map(str, n))}"' for n in numbers)
    out = []
    for n in numbers:
        spelt = [" ".join(map(str, n))]
        if len(n) == 1:
            spelt += [f"0{n[0]}", _roman(n[0]) if n[0] < 40 else "", _worded(n[0])]
        out += [f'"{f} {s}"' for f in forms for s in spelt if s]
        out += [f'"{f}{s}"' for f in forms for s in spelt[:2]]
    return " OR ".join(out)


def _parts_in(kind: str, text: str) -> Iterator[tuple[int, int, tuple]]:
    """(start, end, number) of every "Chapter 3" in this text; for a section also a bare "2.1 Title"."""
    seen = set()
    for m in _PART_OF[kind].finditer(text):
        n = _number(m[2])
        formula = m[0].startswith("CH") and m[0][2:3].isdigit() or text[m.end():m.end() + 1].isalpha()     # CH3, CH3OH
        if n and not formula:
            seen.add(m.end())
            yield m.start(), m.end(), n
    if kind == "section":
        for m in _DOTTED.finditer(text):
            if m.end() not in seen and not re.search(rf"(?:{_FORMS}|figure|fig|table|equation|eq)s?\W*$",
                                                     text[max(0, m.start() - 12):m.start()], re.I):
                yield m.start(), m.end(), _number(m[1])


def _may_be_heading(before: str, text: str, after: str) -> bool:
    """Not "as we saw in Chapter 3" nor "Chapter 3 shows that"."""
    last = before.split()[-1] if before.split() else ""
    if last.lower().strip("([*") in _MENTION or last.endswith(("(", "[", ",")):
        return False
    if before and text[:1].islower():
        return False
    after = after.lstrip()
    return bool(re.match(r"[.):]?\s*(?:[:|–—-]\s*\S|[^\w\s,;)'’?!]*(?:[A-Z\d]|[^\W\d_a-z])|$)", after)) \
        and not re.match(r"[,;)'’?!]", after)


def _candidates(c, f: _File, kind: str, numbers: Optional[list[tuple]]) -> list[tuple]:
    """[(passage, word, number, place, title as far as running text shows it)], each place once."""
    rows = _matching(c, _query(kind, numbers), f)
    by_id = {r[0]: r[3].split() for r in rows}
    deck = f.ext == ".pptx"
    out: dict[tuple[int, int], tuple] = {}
    refused = set()
    for pid, place, _page, text in rows:
        if place.startswith(("under ", "table ")):
            continue                        # there the headings say it
        for a, b, n in _parts_in(kind, text):
            if numbers is not None and n not in numbers:
                continue
            word = len(text[:a].split())
            if deck and word:
                continue                    # the title of a slide comes first
            at = (pid, word)
            if word >= STEP and _runs_on(by_id[pid], by_id.get(pid + 1, [])):
                at = (pid + 1, word - STEP)
            if at in refused:
                continue
            if not _may_be_heading(text[:a], text[a:b], text[b:]):
                refused.add(at)
                out.pop(at, None)
            else:                           # the later passage shows more of what follows
                out[at] = (*at, n, place, _flat_title(text[b:]))
    return [out[k] for k in sorted(out)]


def _listed(kind: str, lines: list[str]) -> bool:
    """A contents page: headings of several parts, or mostly lines that end in a page number."""
    if any(re.fullmatch(r"\W*(table of )?contents\W*", x, re.I) for x in lines[:4]):
        return True
    if re.match(r"\W*(table of )?contents\b", lines[0] if lines else "", re.I):
        return True
    parts = {n for x in lines for _a, _b, n in _parts_in(kind, x)}
    numbered = sum(bool(re.search(r"[\s.…]\d{1,4}$", x)) for x in lines)
    return len(parts) >= 3 and len(lines) <= 60 and numbered >= 2 or len(lines) >= 4 and numbered >= len(lines) / 2


def _crowded(c, f: _File, kind: str, pid: int, word: int) -> bool:
    """The same without lines to go by: three parts within thirty words either way."""
    words: list[str] = []
    for p, _place, _page, text in _rows(c, max(f.lo, pid - 1), min(f.hi, pid + 1)):
        more = text.split()
        if _runs_on(words[-PASSAGE_WORDS:], more):
            more = more[OVERLAP_WORDS:]
            word += len(words) - OVERLAP_WORDS if p == pid else 0
        elif p == pid:
            word += len(words)
        words += more
    near = " ".join(words[max(0, word - 30):word + 30])
    return len({n for _a, _b, n in _parts_in(kind, near)}) >= 3


def _heading_on(kind: str, number: tuple, lines: list[str]) -> Optional[tuple[str, bool, bool]]:
    """(title, whether it is a running header, whether it is the first line) of the line that is this heading."""
    for i, line in enumerate(lines):
        for a, b, n in _parts_in(kind, line):
            lead = line[:a].strip(" .|-–—•")
            if n != number or lead and not lead.isdigit():
                continue
            before = lines[i - 1] if i else ""
            rest = line[b:].strip()
            if not _may_be_heading(before if not lead else "", line[a:b].capitalize(), rest):
                continue
            bare = kind == "section" and line[a:b][:1].isdigit()
            if bare and (len(rest.split()) > 12 or rest.endswith((".", ";", ",", "?"))):
                continue                    # "3. Find the angle of the first minimum."
            header = bool(lead or rest != _without_page(rest))
            if len(rest) > 90:              # the text runs on behind the title
                return _flat_title(rest), header, i == 0
            if not rest.strip(" .:|–—-"):
                below = next((x for x in lines[i + 1:i + 2] if len(x.split()) <= 10 and x[:1].isupper()
                              and x[-1] not in ".,;:?"), "")
                rest = below
            return _short(_without_page(rest)), header, i == 0
    return None


def _titled(c, f: _File, kind: str, number: tuple, title: str, lines: Lines, before: int = 0) -> Optional[_Mark]:
    """The page with this title on a line of its own, for books that print "3  Waves" or only "Waves"
    where the chapter begins. `before`: look only on the two pages ahead of this one."""
    if before:
        pages = [p for p in (before - 2, before - 1) if p > 0]
    else:
        query = " ".join(re.findall(r"\w+", title))
        pages = _pages_with(_matching(c, f'"{query}"', f))[:30] if query else []
    want = re.compile(rf"(?:{'.'.join(map(str, number))}\W+)?{re.escape(title)}", re.I)
    for page in pages:
        here = lines(page) or []
        line = next((x for x in here if want.fullmatch(x)), "")
        if line and not _listed(kind, here):
            above = here[max(0, here.index(line) - 1)]          # the number has a line of its own
            if above.strip(" .") == ".".join(map(str, number)):
                line = f"{above} {line}"
            at = _locate(c, f, page, line.split())
            if at:
                return _Mark(*at, number, title, page, top=" ".join(here).startswith(line))
    return None


def _openings(c, f: _File, kind: str, numbers: Optional[list[tuple]], lines: Lines) -> dict[tuple, _Mark]:
    """The start of each part in a file without headings of its own."""
    found = _candidates(c, f, kind, numbers)
    out: dict[tuple, _Mark] = {}
    for number in dict.fromkeys(x[2] for x in found):
        in_list = None
        for pid, word, n, place, title in found:
            if n != number:
                continue
            page, header, top = 0, False, False
            first, last = _pages_of(place)
            if first and lines(first) is not None:
                got = next(((p, h) for p in range(first, last + 1) if (h := _heading_on(kind, n, lines(p) or []))), None)
                if not got:
                    continue
                page, (title, header, top) = got
                listed = _listed(kind, lines(page) or [])
            else:
                listed = _crowded(c, f, kind, pid, word)
            mark = _Mark(pid, word, n, title, page, top=top)
            if listed:
                in_list = in_list or mark
                last_listed = mark
                continue
            if header and title:            # the page it begins on often has no header
                mark = _titled(c, f, kind, n, title, lines, before=page) or mark
            out[n] = mark
            break
        else:
            if in_list:
                title = _without_page(in_list.title, listed=True)
                real = _titled(c, f, kind, number, title, lines) if in_list.page and title else None
                if real:
                    out[number] = real
                elif last_listed.at != in_list.at or not in_list.page:
                    out[number] = last_listed       # short parts, several on a page
    return out


def _heading(text: str, kind: str) -> tuple[tuple, str]:
    """((3,), "Waves") for the heading "Chapter 3: Waves"; ((), "") when it is no part of this kind."""
    m = re.match(rf"\W*{_PART.pattern}", text, re.I)
    if m and _KIND_OF[m[1].lower()] == kind:
        return _number(m[2]), _short(text[m.end():])
    if kind == "section" and (m := re.match(r"\W*(\d{1,2}(?:\.\d{1,2})*)[.):]?\s+(?=\S)", text)):
        return _number(m[1]), _short(text[m.end():])
    return (), ""


@lru_cache(maxsize=16)
def _word_levels(path: str, _mtime: float) -> list[tuple[str, int]]:
    """[(heading, level)] of a Word file; the index keeps only the heading."""
    import docx
    out = []
    for p in docx.Document(path).paragraphs:
        style = str(getattr(p.style, "name", "") or "").lower()
        if style.startswith(("heading", "title")) and p.text.strip():
            n = re.search(r"\d+", style)
            out.append((p.text.strip()[:80], int(n[0]) if n else 0))
    return out


def _headings(c, f: _File) -> list[_Mark]:
    """The headings of a Word, Markdown or TeX file, in order, with their level (1 is the highest)."""
    out, was = [], None
    for pid, place in c.execute("SELECT id, place FROM passages WHERE file=? ORDER BY id", (f.id,)).fetchall():
        if place != was and place.startswith('under "'):
            out.append((pid, place[7:-1]))
        was = place
    if not out:
        return []
    levels: list[int] = []
    if f.ext == ".docx":
        try:
            known = _word_levels(f.path, Path(f.path).stat().st_mtime)
        except Exception:                   # moved or locked: then only numbered parts can be told apart
            known = []
        i = 0
        for _pid, text in out:
            j = next((j for j in range(i, len(known)) if known[j][0] == text), None)
            levels.append(known[j][1] if j is not None else 0)
            i = i if j is None else j + 1
    else:
        for pid, _text in out:
            start = c.execute("SELECT text FROM words WHERE rowid=?", (pid,)).fetchone()[0][:20]
            m = re.match(r"(#+)|\\((?:sub)*)section", start)
            levels.append(0 if not m else len(m[1]) if m[1] else 1 + len(m[2]) // 3)
    return [_Mark(pid, 0, (), text, 0, lv) for (pid, text), lv in zip(out, levels)]


def _heading_end(heads: list[_Mark], i: int, kind: str = "") -> Optional[_Mark]:
    """Where the part under heading i ends: the next of its kind or a higher heading; subheadings belong to it."""
    me = heads[i]
    number = _heading(me.title, kind)[0] if kind else ()
    same_level = None
    for h in heads[i + 1:]:
        n = _heading(h.title, kind)[0] if kind else ()
        if n and n[:len(number)] != number:
            return h                        # "# Diffraction" between "# Chapter 3" and "# Chapter 4" is in chapter 3
        if h.level < me.level or not number and h.level == me.level:
            return same_level or h
        if h.level == me.level and not n:
            same_level = same_level or h
    return same_level


def _after_last(c, f: _File, mark: _Mark, lines: Lines) -> Optional[tuple[int, int, int]]:
    """The appendix or index behind the last chapter of a PDF."""
    rows = _matching(c, "appendix OR appendices OR bibliography OR references OR index OR glossary OR answers "
                        "OR solutions", f)
    back = re.compile(r"\b(?:Append|Biblio|Referen|Index|Gloss|Answers|Solutions|"
                      r"APPEND|BIBLIO|REFEREN|INDEX|GLOSS|ANSWERS|SOLUTIONS)")
    pages = [p for p in _pages_with([r for r in rows if back.search(r[3])]) if p > mark.page]
    for page in pages[:40]:
        top = next(iter(lines(page) or []), "")
        if _AFTER_LAST.match(top) and len(top.split()) <= 8:
            at = _locate(c, f, page, top.split())
            return (*at, page - 1) if at else None
    return None


def _within(c, f: _File, kind: str, number: tuple) -> Optional[Section]:
    """The numbered part of this file, from its heading to the next of its kind."""
    if f.ext not in (".pdf", ".pptx"):
        heads = _headings(c, f)
        for i, h in enumerate(heads):
            n, title = _heading(h.title, kind)
            if n == number:
                end = _heading_end(heads, i, kind)
                return Section(_named(kind, n, title), f.path, _hits(c, f, (h.pid, 0, 0), end.end if end else None))
    with _open(f) as lines:
        if kind != "section":
            marks = _openings(c, f, kind, [number], lines)
            if number not in marks:
                return None
            later = _openings(c, f, kind, [(number[0] + k,) for k in (1, 2, 3)], lines)
            if not any(m.at > marks[number].at for m in later.values()):     # chapter 4 is followed by 30, or by none
                later = _openings(c, f, kind, None, lines)
            marks |= later
        else:
            up = number[:-1]
            wanted = [number] + [(*up, number[-1] + k) for k in (1, 2, 3)]
            if up:
                wanted += [(*up[:-1], up[-1] + 1), (*up[:-1], up[-1] + 1, 1)]
            marks = _openings(c, f, kind, wanted, lines)
            if number not in marks:
                return None
            if up:
                marks |= _openings(c, f, "chapter", [(number[0] + 1,)], lines)
        return _cut_out(c, f, kind, marks[number], marks, lines)


def _cut_out(c, f: _File, kind: str, mark: _Mark, marks: dict[tuple, _Mark], lines: Lines) -> Section:
    end = min((m.end for n, m in marks.items() if n > mark.number and n[:len(mark.number)] != mark.number
               and m.at > mark.at), default=None) or _after_last(c, f, mark, lines)
    return Section(_named(kind, mark.number, mark.title), f.path, _hits(c, f, (*mark.at, mark.page), end))


# ── files and folders that are a part ─────────────────────────────────────────

def _parts_of_name(name: str) -> dict[str, tuple[tuple, str]]:
    """{"chapter": ((3,), "Waves")} for "ch03_waves"; nothing for "Chapters 1-5"."""
    out = {}
    for m in _PART.finditer(name):
        n = _number(m[2])
        upto = re.match(r"\s*(?:-|–|to|and|&)\s*(\d{1,2})(?!\d)", name[m.end():])
        if n and not (upto and n[0] < int(upto[1]) <= n[0] + 15):
            out.setdefault(_KIND_OF[m[1].lower()], (n, _short(re.sub(r"[_\s]+", " ", name[m.end():]))))
    return out


def _is_part(f: _File, kind: str) -> Optional[tuple[str, tuple, str]]:
    """(the file or folder, number, title) when the name of this file or of a folder above it is a part."""
    p = Path(f.path)
    for folder in p.parents:
        got = _parts_of_name(folder.name).get(kind)
        if got:
            return str(folder), *got
    got = _parts_of_name(p.stem).get(kind)
    if not got and p.stem[:1].isdigit():    # "Lectures/04 Interference.pdf"
        got = _parts_of_name(f"{p.parent.name} {p.stem}").get(kind)
    return (f.path, *got) if got else None


def _whole(c, title: str, files: list[_File]) -> Section:
    return Section(title, files[0].path, [h for f in files for h in _hits(c, f, (f.lo, 0, 0))])


def _plain_name(name: str) -> str:
    return _short(re.sub(r"[_\s]+", " ", name)) or name


def _numbered(c, files: list[_File], kind: str, number: tuple) -> list[Section]:
    """This part, in every one of these files that has it."""
    groups: dict[str, list[_File]] = {}
    titles, other = {}, []
    for f in files:
        part = _is_part(f, kind)
        if part is None:
            other.append(f)
        elif part[1] == number:
            groups.setdefault(part[0], []).append(f)
            titles[part[0]] = part[2]
    out = [_whole(c, _named(kind, number, titles[k]), g) for k, g in groups.items()]
    starts = sorted(other, key=lambda f: f.lo)
    los = [f.lo for f in starts]
    has = set()
    for pid, _place, _page, text in _matching(c, _query(kind, [number])):
        i = bisect_right(los, pid) - 1
        if i >= 0 and pid <= starts[i].hi and any(n == number for _a, _b, n in _parts_in(kind, text)):
            has.add(starts[i])
    out += [s for f in sorted(has, key=lambda f: _natural(f.path)) if (s := _within(c, f, kind, number))]
    return _no_copies(out)


def _no_copies(found: list[Section]) -> list[Section]:
    """"Optics.docx" beside "Optics.pdf" or "Optics (1).pdf" is one book; the PDF has the pages."""
    kept: dict[tuple, Section] = {}
    for s in sorted(found, key=lambda s: not s.path.lower().endswith(".pdf")):
        kept.setdefault(_book(s.path), s)
    return [s for s in found if any(s is k for k in kept.values())]


def _book(path: str) -> tuple[str, str]:
    p = Path(path)
    return str(p.parent).lower(), re.sub(r"\s*(\(\d+\)|- copy)$", "", p.stem.lower())


# ── pages ─────────────────────────────────────────────────────────────────────

def _page_range(c, files: list[_File], unit: str, a: int, b: int) -> list[Section]:
    title = f"{unit.capitalize()} {a}" if a == b else f"{unit.capitalize()}s {a} to {b}"
    out = []
    for f in files:
        if unit == "slide":
            if f.ext == ".pptx":
                hits = [h for h in _hits(c, f, (f.lo, 0, 0)) if a <= int(h.where.split()[-1]) <= b]
                if hits:
                    out.append(Section(title, f.path, hits))
            continue
        ids = c.execute("SELECT id, page FROM passages WHERE file=? AND page BETWEEN ? AND ? ORDER BY id",
                        (f.id, max(1, a - 3), b)).fetchall() if f.ext == ".pdf" else []
        if not ids:
            continue
        with _open(f) as lines:
            def top(n: int) -> Optional[tuple[int, int]]:
                """A passage runs over the edge of a page; the page tells where the edge is."""
                return _locate(c, f, n, " ".join(lines(n) or []).split()[:6])
            start = top(a)
            end = (*edge, b) if (edge := top(b + 1)) else None
        inside = [i for i, p in ids if p >= a]
        if start:
            first = (*start, a)
        elif inside:
            first = (inside[0], 0, 0)
        else:
            continue
        if not end and ids[-1][0] < f.hi:
            end = (ids[-1][0] + 1, 0, 0)
        hits = _hits(c, f, first, end)
        if hits:
            out.append(Section(title, f.path, hits))
    return _no_copies(out)


# ── a subject ─────────────────────────────────────────────────────────────────

def _same(a: str, terms: list[str]) -> bool:
    """These words and nothing else that matters."""
    return _has(a, terms) and len(_terms(a)) <= len(terms)


def _by_name(c, files: list[_File], terms: list[str], exactly: bool) -> list[Section]:
    """Whole files, or a whole folder, called this."""
    folders = {}
    for f in files:
        for folder in Path(f.path).parents:
            if _same(folder.name, terms):
                folders.setdefault(str(folder), []).append(f)
                break
    named = [f for f in files if _has(Path(f.path).stem, terms)]
    if exactly:
        named = [f for f in named if _same(_PART.sub(" ", Path(f.path).stem), terms)]
    inside = {f for g in folders.values() for f in g}
    if folders and (len(named) != 1 and set(named) <= inside):
        return [_whole(c, _plain_name(Path(k).name), g) for k, g in folders.items()]
    return _no_copies([_whole(c, _plain_name(Path(f.path).stem), [f]) for f in named])


def _under_heading(c, files: list[_File], terms: list[str]) -> list[Section]:
    """The parts of Word and Markdown files whose heading is this subject."""
    ids = {f.id: f for f in files if f.ext not in (".pdf", ".pptx")}
    first = max(terms, key=len)[:4]
    rows = c.execute("SELECT DISTINCT file, place FROM passages WHERE place LIKE 'under \"%' AND place LIKE ?",
                     (f"%{first}%",)).fetchall()
    out = []
    for fid in dict.fromkeys(r[0] for r in rows if r[0] in ids and _has(r[1][6:], terms)):
        heads = _headings(c, ids[fid])
        fits = [i for i, h in enumerate(heads) if _has(h.title, terms)]
        exact = [i for i in fits if _same(_PART.sub(" ", re.sub(r"^\W*[\d.]+", "", heads[i].title)), terms)]
        if not exact and not (fits and len(_terms(heads[fits[0]].title)) <= len(terms) + 2):
            continue
        i = (exact or fits)[0]
        kind = next((k for k in _KINDS if _heading(heads[i].title, k)[0]), "")
        end = _heading_end(heads, i, kind)
        n, title = _heading(heads[i].title, kind) if kind else ((), _short(heads[i].title))
        out.append((not exact, Section(_named(kind, n, title) if n and kind != "section" else title, ids[fid].path,
                                       _hits(c, ids[fid], (heads[i].pid, 0, 0), end.end if end else None))))
    return _no_copies([s for loose, s in out if not loose] or [s for _loose, s in out])


def _by_part_title(c, files: list[_File], topic: str) -> list[Section]:
    """"Diffraction" when a PDF has "Chapter 4: Diffraction" or "2.3 Diffraction"."""
    of = {f.id: f for f in files if f.ext == ".pdf"}
    if not of:
        return []
    words = re.findall(r"\w+", topic)
    said = re.compile(r"\b" + r"\W+".join(words) + r"\b", re.I)
    ahead = re.compile(rf"(?:(?<![^\W_])({_FORMS})[\s.]*)?(?<![\w.])({_NUMBER})[\s.:|–—-]+$", re.I)
    starts = sorted(of.values(), key=lambda f: f.lo)
    los = [f.lo for f in starts]
    parts = {}
    for pid, _place, _page, text in _matching(c, '"' + " ".join(words) + '"'):
        i = bisect_right(los, pid) - 1
        if i < 0 or pid > starts[i].hi:
            continue
        for at in said.finditer(text):
            m = ahead.search(text[max(0, at.start() - 30):at.start()]) if at[0][0].isupper() else None
            if not m:
                continue
            n = _number(m[2])
            kind = _KIND_OF[m[1].lower()] if m[1] else "section" if len(n) > 1 else ""
            if n and kind:
                parts.setdefault(starts[i], (kind, n))
    out = [_within(c, f, *part) for f, part in list(parts.items())[:MAX_CHOICES]]
    return _no_copies([s for s in out if s and _has(s.title, _terms(topic))])


def _search(c, files: list[_File], topic: str) -> Optional[Section]:
    """The passages about a subject and their neighbours. Like documents.search, but that can't leave
    Jarvis's own files out, and there forty flashcards would crowd out the notes."""
    file_of = {pid: f for f in files for pid in range(f.lo, f.hi + 1)}
    among = set(file_of)
    good = [pid for pid, share in docs._by_words(c, topic, among, 50) if share >= GOOD_SHARE][:10]
    good += [pid for pid in _clearly_about(c, topic, among) if pid not in good][:6]
    if not good:
        return None
    places = {}
    for pid in good:
        f = file_of[pid]
        rows = c.execute("SELECT id, place FROM passages WHERE id BETWEEN ? AND ?",
                         (max(f.lo, pid - 1), min(f.hi, pid + 1))).fetchall()
        here = dict(rows)[pid]
        for i, place in rows:               # the neighbour under another heading is about something else
            if place == here or place.startswith(("page", "line")):
                places.setdefault(f, set()).add(i)
    hits = []
    for f, ids in places.items():
        run: list[int] = []
        for i in [*sorted(ids), None]:
            if run and i != run[-1] + 1:
                hits += _hits(c, f, (run[0], 0, 0), (run[-1], PASSAGE_WORDS, 0))
                run = []
            run.append(i)
    return Section(_short(topic), hits[0].path, hits)


def _clearly_about(c, topic: str, among: set[int]) -> list[int]:
    """By meaning, above the engine's floor: documents.py takes the nearest passages however far they are."""
    from memory import semantic
    near = docs._by_meaning(c, topic, among, 6)
    if not near:
        return []
    eng = docs._engine()
    q = docs._shorten(semantic.query_vector(topic, eng))[0]
    out = []
    for pid in near:
        row = c.execute("SELECT v FROM vectors WHERE passage=? AND engine=?", (pid, eng.name)).fetchone()
        if row and float(np.frombuffer(row[0], dtype=np.float16).astype(np.float32) @ q) >= semantic._floor(eng):
            out.append(pid)
    return out


# ── the two questions ─────────────────────────────────────────────────────────

def _answer(found: list[Section], sure: bool = True) -> tuple[Optional[Section], list[Section]]:
    return (found[0], []) if len(found) == 1 and sure else (None, found[:MAX_CHOICES])


def find(what: str, named: str = "") -> tuple[Optional[Section], list[Section]]:
    """(the section, []), (None, what it could be) or (None, []).

    When a file was named that isn't there, what other files have comes back as a choice, even if
    it is only one: chapter 3 of another book must not pass for the one that was asked for."""
    what = what if (what or "").strip() else named
    said = _in_digits(what or "")
    if not said or not docs.DB_FILE.exists():
        return None, []
    with closing(docs._db()) as c:
        files = _files(c)
        pages = _PAGES.search(said)
        part = None if pages else _PART.search(said)
        if not (pages or part):
            return _subject(c, files, what, named)
        m = pages or part
        terms = _terms(f"{named} {said[:m.start()]} {said[m.end():]}")
        if pages:
            a, b = sorted((int(pages[2]), int(pages[3] or pages[2])))
            unit = "slide" if pages[1] == "slide" else "page"

            def look(among): return _page_range(c, among, unit, a, b)
        else:
            kind, number = _KIND_OF[part[1]], _number(part[2])

            def look(among): return _numbered(c, among, kind, number)
        if not terms:
            return _answer(look(files))
        for among in ([f for f in files if _has(Path(f.path).stem, terms)], [f for f in files if _has(f.path, terms)]):
            found = look(among) if among else []
            if found:
                return _answer(found)
        found = look(files)
        titled = [s for s in found if _has(s.title, terms)]     # "chapter 3 diffraction"
        return _answer(titled) if titled else _answer(found, sure=False)


def _subject(c, files: list[_File], what: str, named: str) -> tuple[Optional[Section], list[Section]]:
    terms = _terms(what)
    if named.strip() and _terms(named):
        files = _called(files, _terms(named))
        terms = [t for t in terms if t not in _terms(named)] or terms
        if not files:
            return None, []
        if not terms:
            return _answer(_by_name(c, files, _terms(named), False))
    if not terms:
        return None, []
    found = [m for m in re.finditer(r"[^\W\d_]+|\d+", what) if _terms(m[0]) and _terms(m[0])[0] in terms]
    topic = what[found[0].start():found[-1].end()]              # "the waves and optics notes" -> "waves and optics"
    a_file = bool(_A_FILE.search(what))
    found = _by_name(c, files, terms, exactly=not a_file) or _under_heading(c, files, terms) \
        or _by_name(c, files, terms, False) or _by_part_title(c, files, topic)
    if found:
        return _answer(found)
    m = re.search(r"^(.+)\s(?:of|in|from)\s(.+)$", what.strip(), re.I)
    if m and not named.strip() and _terms(m[1]) and _terms(m[2]) and _called(files, _terms(m[2])):
        return _subject(c, files, m[1], m[2])
    section = _search(c, files, topic)
    return section, []


def outline(named: str) -> list[Section]:
    """The chapters, lectures or top headings of the files or folder called this, in order."""
    terms = _terms(_in_digits(named or ""))
    if not terms or not docs.DB_FILE.exists():
        return []
    with closing(docs._db()) as c:
        files = _files(c)
        within = [f for f in files if any(_same(p.name, terms) for p in Path(f.path).parents)]
        out: list[Section] = []
        done = set()
        files = within or _called(files, terms)
        for f in files:
            part = next(((kind, *got) for kind in _KINDS if (got := _is_part(f, kind))), None)
            if part is None:
                out += _parts(c, f)
            elif part[1] not in done:
                done.add(part[1])
                group = [g for g in files if (got := _is_part(g, part[0])) and got[0] == part[1]]
                out.append(_whole(c, _named(part[0], part[2], part[3]), group))
        originals = {s.path for s in _no_copies(out)}
        return [s for s in out if s.path in originals]


def _parts(c, f: _File) -> list[Section]:
    """The parts of one file: its chapters or lectures, else its highest headings, else all of it."""
    heads = [] if f.ext in (".pdf", ".pptx") else _headings(c, f)
    for kind in _KINDS:
        marks = [(i, *got) for i, h in enumerate(heads) if (got := _heading(h.title, kind))[0] and len(got[0]) == 1]
        if len(marks) >= 2:
            return [Section(_named(kind, n, t), f.path, _hits(c, f, (heads[i].pid, 0, 0),
                    end.end if (end := _heading_end(heads, i, kind)) else None)) for i, n, t in marks]
    for level in sorted({h.level for h in heads}):
        top = [i for i, h in enumerate(heads) if h.level == level and not _AFTER_LAST.match(h.title)]
        if len(top) >= 2:
            return [Section(_short(heads[i].title), f.path, _hits(c, f, (heads[i].pid, 0, 0),
                    end.end if (end := _heading_end(heads, i)) else None)) for i in top]
    if not heads:
        with _open(f) as lines:
            for kind in _KINDS:
                numbers = [(n,) for n in range(1, 21)] if kind == "section" else None
                marks = {n: m for n, m in _openings(c, f, kind, numbers, lines).items() if len(n) == 1}
                order = sorted(marks.values(), key=lambda m: m.at)
                if len(order) >= 2 and [m.number for m in order] == sorted(marks):
                    return [_cut_out(c, f, kind, m, marks, lines) for m in order]
    return [_whole(c, _plain_name(Path(f.path).stem), [f])]
