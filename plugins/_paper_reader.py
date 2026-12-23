"""
plugins/_paper_reader.py — a paper as something to read aloud together: its sections in order, the page every
sentence stands on, and its numbered equations.

Not a tool; plugins/read_paper.py is. memory/sections.py does the same for the user's books and notes, but from
the index, which has no line breaks or letter sizes. A paper is short enough to read again each time, and its
headings are told apart by exactly those: "2 Methods" in the text and as a heading are the same words.

Sections come from the PDF's own bookmarks when it has them, else from the look of the lines. Nothing here asks a
model, so an outline or a page number is never made up.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from memory import documents as docs

MAX_PAGES = 120
PART_CHARS = 3200               # what is read and talked about in one go
SMALL = 700                     # a subsection shorter than this is read with what comes before it

_KNOWN = ("abstract|introduction|background|related work|theory|preliminaries|model|methods?|methodology|materials and methods|"
          "experiments?|experimental (?:setup|details|methods)|data|results?|results and discussion|analysis|evaluation|"
          "discussion|limitations|future work|outlook|summary|conclusions?|summary and conclusions?|conclusions? and outlook|"
          "discussion and conclusions?|references|bibliography|acknowledge?ments?|appendix|appendices|supplementary "
          "(?:material|information)|data availability|code availability|author contributions?|competing interests|funding")
_NAMED = re.compile(rf"(?:{_KNOWN})[.:]?", re.I)
_NUMBERED = re.compile(r"(?:(?:appendix|section)\s+)?((?:\d{1,2}|[A-H])(?:\.\d{1,2}){0,3}|[IVX]{1,5})(?:[.):]\s*|\s+)([^\W\d_].*)", re.I)
_NOT_READ = re.compile(r"\W*(references|bibliography|acknowledge?ments?|author contributions?|competing interests|funding|"
                       r"data availability|code availability|conflicts? of interest)\b", re.I)
_ABSTRACT = re.compile(r"abstract\s*[—–:.\-]+\s*(?=\S)|abstract\s+(?=[A-Z])", re.I)
_LABEL = re.compile(r"\(\s*((?:[A-Z]\.?|S)?\d{1,3}(?:\.\d{1,3})?[a-z]?)\s*\)\s*[.,]?$")
_MATHS = re.compile(r"[=<>≤≥≈≃≡∼∝∑∏∫√∂∇±×·⟨⟩|^+−∈→⇒∞]|[\u0370-\u03ff]|[\U0001d400-\U0001d7ff]")


@dataclass
class Line:
    text: str
    page: int                   # from 1
    box: tuple[float, float, float, float]      # left, bottom, right, top, in points
    size: float = 0.0
    bold: bool = False

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class Section:
    title: str
    level: int
    lines: list[Line] = field(default_factory=list)
    page: int = 0


@dataclass
class Part:
    """One stop on the way through the paper."""
    title: str
    text: str
    first: int
    last: int
    number: int = 1             # part 1 of 2 of a long section
    of: int = 1

    @property
    def pages(self) -> str:
        return f"page {self.first}" if self.first == self.last else f"pages {self.first} to {self.last}"


@dataclass
class Paper:
    path: Path
    pages: int
    lines: list[Line]
    sections: list[Section]
    parts: list[Part]
    equations: dict[str, Line]


class NoText(RuntimeError):
    """A scan, or a file that isn't a PDF."""


# ── the lines of the PDF ──────────────────────────────────────────────────────

def _page_lines(page, number: int) -> list[Line]:
    """A page in the order it was typeset, which for two columns is the order it is read in."""
    import ctypes
    import pypdfium2.raw as raw
    tp = page.get_textpage()
    out: list[Line] = []
    chars: list[str] = []
    places: list[int] = []
    flags = ctypes.c_int()
    name = ctypes.create_string_buffer(128)
    box = [ctypes.c_double() for _ in range(4)]

    def flush() -> None:
        text = "".join(chars)
        if text.strip():
            boxes, sizes, bold = [], [], 0
            for i in places:
                raw.FPDFText_GetCharBox(tp, i, *(ctypes.byref(b) for b in box))      # left, right, bottom, top
                left, right, bottom, top = (b.value for b in box)
                if right > left:
                    boxes.append((left, bottom, right, top))
                sizes.append(round(raw.FPDFText_GetFontSize(tp, i), 1))
            looked = places[:12]
            for i in looked:
                raw.FPDFText_GetFontInfo(tp, i, name, 128, ctypes.byref(flags))
                font = name.value.decode("latin-1").lower()
                bold += bool(re.search(r"bold|black|heavy|semibd|cmbx|cmbsy|sfbx|sfsx|-?demi|\bbx|nimbus\w*-medi|medi$", font)) \
                    or raw.FPDFText_GetFontWeight(tp, i) >= 600
            if boxes:
                whole = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
                upright = whole[3] - whole[1] < 60 or whole[2] - whole[0] > whole[3] - whole[1]
                if upright:                                      # not the arXiv stamp up the margin
                    out.append(Line(re.sub(r"[ \t\xa0]+", " ", text).strip(), number, whole,
                                    Counter(sizes).most_common(1)[0][0], bold * 2 > len(looked)))
        chars.clear()
        places.clear()

    try:
        for i in range(raw.FPDFText_CountChars(tp)):
            code = raw.FPDFText_GetUnicode(tp, i)
            c = chr(code) if code < 0x110000 else " "
            if c in "\r\n":
                flush()
            elif code >= 32 or c in "\t\x02":
                chars.append(c)
                if not c.isspace() and c != "\x02":
                    places.append(i)
        flush()
    finally:
        tp.close()
    return out


def _without_running(lines: list[Line], heights: dict[int, float]) -> list[Line]:
    """Without page numbers and what stands at the top or foot of every page."""
    def edge(x: Line) -> bool:
        h = heights[x.page]
        return x.box[1] > 0.91 * h or x.box[3] < 0.09 * h

    def shape(x: Line) -> str:
        return re.sub(r"\d+", "#", x.text.lower())
    often = Counter(s for s, _p in {(shape(x), x.page) for x in lines if edge(x)})
    least = max(2, min(3, len(heights)))        # two pages can only agree twice
    return [x for x in lines if not (edge(x) and (often[shape(x)] >= least or re.fullmatch(r"\W*\d{1,4}\W*", x.text)))]


# ── headings ──────────────────────────────────────────────────────────────────

def _plain(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def _number(title: str) -> str:
    m = _NUMBERED.fullmatch(title.strip())
    return m[1] if m and (m[1][0].isdigit() or m[1].isupper()) else ""


def _by_bookmarks(marks: list[tuple[str, int, int]], lines: list[Line]) -> dict[int, tuple[str, int, int]]:
    """{line: (title, level, lines it takes)} for the bookmarks found on their page."""
    out: dict[int, tuple[str, int, int]] = {}
    after = -1
    for title, page, level in marks:
        want = _plain(title)
        for i, x in enumerate(lines):
            if i <= after or x.page not in (page, page + 1) or not want:
                continue
            for n in (1, 2, 3):
                here = _plain(" ".join(y.text for y in lines[i:i + n]))
                if here.endswith(want) and len(here) - len(want) <= 8:
                    number = _number(" ".join(y.text for y in lines[i:i + n]))
                    out[i] = (f"{number} {title}" if number and not _number(title) else title, level, n)
                    after = i
                    break
            if after == i:
                break
    return out


def _by_look(lines: list[Line], body: float) -> dict[int, tuple[str, int, int]]:
    out: dict[int, tuple[str, int, int]] = {}
    skip, ended = -1, False
    for i, x in enumerate(lines):
        if i <= skip or x.words > 14 or x.text.endswith((",", ";")):
            continue
        stands_out = x.size > body * 1.06 or x.bold or (x.text.isupper() and len(x.text) > 5)
        number = _number(x.text)
        if number and number in "ABCDEFGH" and not out:
            number = ""                         # "A. Author" before the first heading
        rest = _NUMBERED.fullmatch(x.text)[2] if number else x.text
        lettered = re.match(r"[A-H]\. [A-Z]", x.text) and number and x.words <= 9 and _alone(lines, i) and not _LABEL.search(x.text)
        if _NAMED.fullmatch(rest) and rest[:1].isupper() and (stands_out or number or x.words <= 3 and _alone(lines, i)):
            pass
        elif lettered and not ended or _bare_heading(x, body) and out and not ended and _alone(lines, i):
            pass
        elif not (number and stands_out and rest[:1].isupper() and len(re.findall(r"[^\W\d_]", rest)) > 2
                  and not _LABEL.search(x.text)):
            continue
        n = 1
        while n < 3 and i + n < len(lines) and _same_heading(x, lines[i + n]):
            n += 1
        title = " ".join(y.text for y in lines[i:i + n])
        ended = ended or bool(re.fullmatch(r"references|bibliography", rest, re.I))
        out[i] = (title, 2 if lettered else _depth(number), n)
        skip = i + n - 1
    return out


def _bare_heading(x: Line, body: float) -> bool:
    """A heading without a number, as in Nature or a letter: bold or larger, short, and no sentence."""
    return (x.bold or x.size > body * 1.15) and x.words <= 9 and x.text[:1].isupper() and not x.text.endswith(".") \
        and len(re.findall(r"[^\W\d_]{3,}", x.text)) >= 1 and not _MATHS.search(x.text) \
        and not re.match(r"(fig|table|algorithm|theorem|lemma|proof|definition|eq)", x.text, re.I)


def _alone(lines: list[Line], i: int) -> bool:
    """Shorter than a line of text, with nothing else at its height in the lines around it."""
    x = lines[i]
    widths = sorted(y.box[2] - y.box[0] for y in lines[max(0, i - 15):i + 25])
    return x.box[2] - x.box[0] < 0.85 * widths[int(len(widths) * 0.75)] \
        and not any(y.page == x.page and y is not x and min(y.box[3], x.box[3]) - max(y.box[1], x.box[1]) > 2
                    for y in lines[max(0, i - 2):i + 3])


def _same_heading(a: Line, b: Line) -> bool:
    return b.page == a.page and abs(a.size - b.size) < 0.2 and b.bold == a.bold and (a.bold or a.size != 0) and not _number(b.text) \
        and 0 < a.box[1] - b.box[1] < 2.2 * max(a.size, 8) and b.words <= 10 and (a.bold or a.text.isupper() and b.text.isupper()) \
        and not _NAMED.fullmatch(b.text)


def _depth(number: str) -> int:
    if not number:
        return 1
    if re.fullmatch(r"[IVX]+", number):
        return 1
    return number.count(".") + 1


def _unjoin(lines: list[Line]) -> str:
    """The lines as running text, with words split at the end of a line put together."""
    return " ".join(docs._joined("\n".join(x.text for x in lines)).split())


def _split(lines: list[Line], marks: list[tuple[str, int, int]]) -> list[Section]:
    weight: Counter = Counter()
    for x in lines:
        weight[x.size] += len(x.text)
    body = weight.most_common(1)[0][0] if weight else 10.0
    looks = _by_look(lines, body)
    heads = _by_bookmarks(marks, lines) if len(marks) >= 3 else {}
    if len(heads) >= max(3, len(marks) // 2):
        taken = {j for i, (_t, _l, n) in heads.items() for j in range(i, i + n)}
        heads.update({i: h for i, h in looks.items() if i not in taken and _NAMED.fullmatch(h[0])})      # no bookmark has these
    else:
        heads = looks
    first = min(heads, default=0)
    out = [Section("", 1, [])]
    i = 0
    while i < len(lines):
        x = lines[i]
        if i in heads:
            title, level, n = heads[i]
            title = " ".join(title.replace("\x02", "").split()).rstrip(".:")
            out.append(Section(title.capitalize() if title.isupper() and not _number(title) else title, level, [], x.page))
            i += n
            continue
        m = _ABSTRACT.match(x.text) if i <= max(first, 60) and x.page <= 2 else None
        if m and not any(s.title.lower() == "abstract" for s in out):
            out.append(Section("Abstract", 1, [Line(x.text[m.end():], x.page, x.box, x.size, x.bold)], x.page))
        else:
            out[-1].lines.append(x)
        i += 1
    # What stands before the first heading is the title and the authors, and in a letter the abstract and the opening.
    front = out[0]
    prose = _prose(front.lines, body)
    front.lines = front.lines[prose:] if prose is not None else []
    if sum(x.words for x in front.lines) >= 40:
        front.title, front.page = "Opening", front.lines[0].page
    else:
        out = out[1:] or [Section("The paper", 1, lines, lines[0].page)]
    return out


def _prose(lines: list[Line], body: float) -> int | None:
    """Where running text begins: full lines in a row, in the size of text."""
    run = words = 0
    for i, x in enumerate(lines):
        full = x.words >= 7 and x.size <= body * 1.1 and x.text.count(",") < 5
        run, words = (run + 1, words + x.words) if full else (0, 0)
        if run >= 2 and words >= 32:
            return i - run + 1
    return None


# ── the stops ─────────────────────────────────────────────────────────────────

def _stops(sections: list[Section]) -> list[Part]:
    joined: list[Section] = []
    reading = True
    for s in sections:
        if s.level == 1 or not joined:
            reading = not _NOT_READ.match(re.sub(r"^[\dIVXA-H.]+\s+", "", s.title))
        if not reading:
            continue
        size = sum(len(x.text) for x in s.lines)
        last = joined[-1] if joined else None
        if last and s.level > 1 and (size < SMALL or sum(len(x.text) for x in last.lines) < 200):
            last.lines += [Line(s.title + ".", s.page, (0, 0, 0, 0))] + s.lines
        else:
            joined.append(Section(s.title, s.level, list(s.lines), s.page))
    out: list[Part] = []
    for s in joined:
        if sum(len(x.text) for x in s.lines) < 60:
            continue
        groups: list[list[Line]] = [[]]
        total = sum(len(x.text) + 1 for x in s.lines)
        each = total / max(1, math.ceil(total / PART_CHARS))
        size = 0
        for x in s.lines:
            # A new part starts after a full stop, once this one has its share.
            if size >= each and groups[-1][-1].text.rstrip().endswith((".", "?", "!")) or size > each * 1.4:
                groups.append([])
                size = 0
            groups[-1].append(x)
            size += len(x.text) + 1
        if len(groups) > 1 and sum(len(x.text) for x in groups[-1]) < 300:
            groups[-2] += groups.pop()
        for n, g in enumerate(groups, 1):
            out.append(Part(s.title, _unjoin(g), g[0].page, max(x.page for x in g), n, len(groups)))
    return out


# ── equations ─────────────────────────────────────────────────────────────────

def _numbered(lines: list[Line]) -> dict[str, Line]:
    """{"3": the line with "(3)" at its end}. "as in Eq. (3)" also ends that way, but is prose."""
    out: dict[str, Line] = {}
    for i, x in enumerate(lines):
        m = _LABEL.search(x.text)
        if not m or m[1] in out:
            continue
        before = x.text[:m.start()].strip()
        words = re.findall(r"[^\W\d_]{3,}", before)
        if re.search(r"\b(eqs?|equations?|refs?|figs?|tables?|and|in|of|by|from|to|see|step|case|item)\.?$", before, re.I):
            continue
        if len(words) > 4 and len(words) > len(_MATHS.findall(before)):
            continue
        if not re.search(r"\w", before):                       # the number has a line of its own: there is a formula beside it
            near = [y for y in lines[max(0, i - 6):i + 4] if y is not x and y.page == x.page
                    and abs(y.box[1] - x.box[1]) < 40]
            if not any(_MATHS.search(y.text) for y in near):
                continue
        elif not _MATHS.search(before):
            continue
        out[m[1]] = x
    return out


def picture(paper: Paper, label: str = "", page: int = 0, scale: float = 3.0) -> bytes:
    """PNG of a numbered equation as it is printed, with a little of what stands around it, or of a whole page."""
    import io
    import pypdfium2
    x = paper.equations.get(label)
    with docs._scan_lock:
        doc = pypdfium2.PdfDocument(str(paper.path))
        try:
            p = doc[(x.page if x else page) - 1]
            w, h = p.get_size()
            crop = (0, 0, 0, 0)
            if x:
                near = _around(paper, x)
                low, high = min(y.box[1] for y in near) - 6, max(y.box[3] for y in near) + 6
                left, right = min(y.box[0] for y in near) - 8, max(y.box[2] for y in near) + 8
                crop = (max(0, left), max(0, low), max(0, w - right), max(0, h - high))
            image = p.render(scale=scale if x else 2.0, crop=crop).to_pil().convert("RGB")
            p.close()
        finally:
            doc.close()
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _around(paper: Paper, x: Line) -> list[Line]:
    """The lines a displayed formula is made of: PDFs give a fraction or a sum as several."""
    same = [y for y in paper.lines if y.page == x.page]
    near, grew = [x], True
    # The column the number stands in, from the lines of text that share its right edge.
    column = [y for y in same if y.words >= 6 and y.box[0] < x.box[2] <= y.box[2] + 12]
    left = min((y.box[0] for y in column), default=x.box[0]) - 4
    right = max((y.box[2] for y in column), default=x.box[2]) + 4
    while grew:
        grew = False
        low, high = min(y.box[1] for y in near), max(y.box[3] for y in near)
        for y in same:
            if y in near or y.box[0] < left or y.box[2] > right or _is_prose(y) or _LABEL.search(y.text) and y is not x:
                continue
            if y.box[1] < high + 5 and y.box[3] > low - 5 and max(high, y.box[3]) - min(low, y.box[1]) < 170:
                near.append(y)
                grew = True
    return near


def _is_prose(x: Line) -> bool:
    words = re.findall(r"[^\W\d_]{3,}", x.text)
    return len(words) > 4 and len(words) > len(_MATHS.findall(x.text))


def around_text(paper: Paper, label: str, lines: int = 14) -> str:
    """What the paper says just before and after a numbered equation."""
    i = paper.lines.index(paper.equations[label])
    return _unjoin(paper.lines[max(0, i - lines):i + lines])


# ── reading and searching ─────────────────────────────────────────────────────

def read(path: Path) -> Paper:
    try:
        import pypdfium2
    except ImportError as e:
        raise NoText("the PDF reader isn't installed here") from e
    with docs._scan_lock:                       # PDFium isn't safe on two threads at once
        try:
            doc = pypdfium2.PdfDocument(str(path))
        except Exception as e:
            raise NoText("that file isn't a PDF I can open") from e
        try:
            count = min(len(doc), MAX_PAGES)
            lines: list[Line] = []
            heights = {}
            for n in range(1, count + 1):
                page = doc[n - 1]
                heights[n] = page.get_height()
                lines += _page_lines(page, n)
                page.close()
            marks = []
            try:
                for b in doc.get_toc(max_depth=4):
                    dest = b.get_dest()
                    at = dest.get_index() if dest else None
                    if at is not None:
                        marks.append((b.get_title() or "", at + 1, b.level + 1))
            except Exception as e:              # broken bookmarks: the look of the lines will do
                print(f"[paper_reader] bookmarks: {type(e).__name__}")
        finally:
            doc.close()
    lines = _without_running(lines, heights)
    if sum(x.words for x in lines) < 100:
        raise NoText("it is a scan: there is no text in it to read from")
    sections = _split(lines, marks)
    parts = _stops(sections) or [Part("The paper", _unjoin(lines)[:PART_CHARS], 1, count)]
    return Paper(Path(path), count, lines, sections, parts, _numbered(lines))


def _stem(w: str) -> str:
    return re.sub(r"(?:ations?|ings?|ed|es|s|e|ly)$", "", w) if len(w) > 4 else w


def _terms(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[^\W_]+", text.lower()) if (len(w) > 1 or w.isdigit()) and w not in docs._STOP]


_ABOUT = {_stem(w) for w in "paper papers author authors say says said mean means page section use used using explain tell".split()}


def search(paper: Paper, question: str, k: int = 4) -> tuple[list[tuple[int, str, str]], float]:
    """([(page, section, passage)], how much of the question's weight the best ones carry, 0 to 1)."""
    pieces: list[tuple[int, str, str]] = []
    for s in paper.sections:
        if re.match(r"(?:\d+\.?\s*)?(?:references|bibliography)", s.title, re.I):
            continue
        for n in range(0, len(s.lines), 7):
            group = s.lines[n:n + 10]                   # ten lines, three of them shared with the next
            for page in sorted({x.page for x in group}):
                text = _unjoin([x for x in group if x.page == page])
                if len(text) > 40:
                    pieces.append((page, s.title, text))
    want = [t for t in dict.fromkeys(_terms(question)) if t not in _ABOUT]
    if not want or not pieces:
        return [], 0.0
    bags = [Counter(_terms(f"{title} {text}")) for _p, title, text in pieces]
    seen = {t: sum(t in b for b in bags) for t in want}
    idf = {t: math.log(1 + (len(bags) + 0.5) / (seen[t] + 0.5)) for t in want}
    scored = sorted(((sum(idf[t] * b[t] * 2.2 / (b[t] + 1.2) for t in want if b[t]), i) for i, b in enumerate(bags)), reverse=True)
    best = [i for score, i in scored if score > 0]
    chosen: list[int] = []
    for i in best:
        if len(chosen) == k:
            break
        if not any(abs(i - j) == 1 and pieces[i][1] == pieces[j][1] and pieces[i][2][:80] in pieces[j][2] for j in chosen):
            chosen.append(i)
    covered = {t for i in chosen[:2] for t in want if bags[i][t]}
    return [pieces[i] for i in sorted(chosen)], sum(idf[t] for t in covered) / sum(idf.values())


def page_of(paper: Paper, quote: str) -> int:
    """The page a quotation really stands on, 0 when it is nowhere."""
    want = _plain(quote)
    if len(want) < 12:
        return 0
    for n in range(1, paper.pages + 1):
        here = [x for x in paper.lines if x.page in (n, n + 1)]
        text = _plain("".join(x.text for x in here))
        at = text.find(want)
        if at >= 0:
            return n if at < len(_plain("".join(x.text for x in here if x.page == n))) else n + 1
    return 0


def full_text(paper: Paper, limit: int = 90_000) -> str:
    """The whole paper with its page numbers, for a model to answer from."""
    out, page = [], 0
    for x in paper.lines:
        if x.page != page:
            page = x.page
            out.append(f"\n[page {page}]")
        out.append(x.text)
    return docs._joined("\n".join(out))[:limit]


def find_part(paper: Paper, said: str) -> int | None:
    """The stop that "the methods", "section 3" or "2.1" means."""
    s = said.lower().strip(" .?!")
    m = re.search(r"\bpages?\s+(\d+)", s)
    if m:
        return next((i for i, p in enumerate(paper.parts) if p.first <= int(m[1]) <= p.last), None)
    m = re.search(r"(?:^|section\s+|part\s+)((?:\d+(?:\.\d+)*)|[ivx]+|[a-h])$", s)
    if m:
        for i, p in enumerate(paper.parts):
            if _number(p.title).lower() == m[1]:
                return i
        inside = next((i for i, p in enumerate(paper.parts) if re.search(rf"(?<![\w.]){re.escape(m[1])}\.? [A-Z]", p.text)), None)
        if "." in m[1] and inside is not None:
            return inside
        return None
    want = [t for t in _terms(re.sub(r"\b(section|part|chapter|bit)\b", "", s))]
    if not want:
        return None
    same = {"method": "methodolog approach model experimental", "result": "finding experiment evaluat", "conclusion": "summary discuss outlook",
            "conclus": "summary discuss outlook", "intro": "introduct", "start": "abstract open", "begin": "abstract open"}
    titles = [" ".join(_terms(p.title)) for p in paper.parts]
    for words in (want, [w for t in want for w in same.get(t, "").split()]):
        for i, t in enumerate(titles):
            if words and (all(w in t for w in words) if words is want else any(w in t for w in words)):
                return i
    return None
