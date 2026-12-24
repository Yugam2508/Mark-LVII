"""
plugins/_talk.py: a talk as an outline, as PowerPoint slides, and as something that was just said. For plugins/talk_coach.py; not a tool.

The outline is a Markdown file in the form of plugins/_draft.py, so it can be edited anywhere:

    # Title
    <!-- talk: 10 min | for: physicists | from: C:/…/essay.md -->
    ## What the slide says
    <!-- plan: 1.5 min -->
    - a point
    - another one

    What to say while it is up: the speaker notes.

follow() works out which slide each sentence of a rehearsal belongs to: from the slide show itself when PowerPoint was
running, else from the words. Nothing here asks a model.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from plugins import _draft as D

CHECK = "[check]"               # after a number that isn't in the text the talk was made from
_HEAD = re.compile(r"<!-- talk: (.*?) -->", re.S)
_TIME = re.compile(r"([\d.]+) min")
_CLOSING = re.compile(r"\W*(?:references|bibliography|sources|thank(?:s| you)|(?:any )?questions|q ?(?:&|and) ?a|appendix|backup)\b", re.I)


@dataclass
class Slide:
    title: str
    points: list[str] = field(default_factory=list)
    notes: str = ""
    minutes: float = 0.0


@dataclass
class Talk:
    title: str
    slides: list[Slide] = field(default_factory=list)
    minutes: float = 0.0
    audience: str = ""
    source: str = ""


# ── the outline ───────────────────────────────────────────────────────────────

def _line(text) -> str:
    return " ".join(str(text or "").replace("-->", "").split())


def dump(t: Talk) -> str:
    facts = [f"{t.minutes:g} min"] + ([f"for: {_line(t.audience).replace('|', '/')}"] if t.audience else []) + ([f"from: {t.source}"] if t.source else [])
    sections = []
    for s in t.slides:
        notes = [b.strip() for b in re.split(r"\n[ \t]*\n", s.notes) if b.strip()]
        sections.append(D.Section(_line(s.title), f"{s.minutes:g} min" if s.minutes else "",
                                  (["\n".join(f"- {_line(p)}" for p in s.points)] if s.points else []) + notes))
    return D.dump(D.Draft(f"# {_line(t.title)}\n\n<!-- talk: {' | '.join(facts)} -->", sections))


def parse(text: str) -> Talk:
    d = D.parse(text)
    head = _HEAD.search(d.head)
    t = Talk(d.title)
    for part in (head[1] if head else "").split(" | "):
        name, _, value = part.partition(": ")
        if name == "for":
            t.audience = value.strip()
        elif name == "from":
            t.source = value.strip()
        elif m := _TIME.fullmatch(part.strip()):
            t.minutes = _number(m[1])
    for sec in d.sections:
        s = Slide(sec.title, minutes=_number(m[1]) if (m := _TIME.search(sec.plan)) else 0.0)
        notes = []
        for block in sec.paras:
            rest = []
            for line in block.splitlines():
                m = re.match(r"\s*[-*•]\s+(.+)", line)
                if m:
                    s.points.append(m[1].strip())
                else:
                    rest.append(line)
            if rest:
                notes.append("\n".join(rest))
        s.notes = "\n\n".join(notes)
        t.slides.append(s)
    return t


def _number(text) -> float:
    try:
        return max(0.0, float(text))
    except (TypeError, ValueError):
        return 0.0


def from_model(raw, most: int = 40) -> list[Slide]:
    """The slides in a model's reply, whatever shape it is in."""
    if isinstance(raw, dict):
        raw = raw.get("slides")
    out = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict) or not _line(r.get("title")):
            continue
        points = r.get("points") if isinstance(r.get("points"), list) else []
        notes = str(r.get("notes") or "").strip()
        # A line that looks like a point or a heading would become one when the file is read again.
        notes = re.sub(r"^[ \t]*(?:[-*•]|#+)[ \t]+", "", notes, flags=re.M)
        picture = _line(r.get("visual"))
        if picture and picture.lower() not in ("none", "n/a", "-"):
            notes += f"\n\nPicture idea: {picture}"
        out.append(Slide(_line(r["title"])[:120], [_line(p) for p in points if _line(p)][:8], notes.strip(), _number(r.get("minutes"))))
    return out[:most]


def share_time(slides: list[Slide], minutes: float) -> None:
    """Each slide's part of the time, to a quarter of a minute."""
    given = [s.minutes or 1.0 for s in slides]
    if minutes and given:
        for s, g in zip(slides, given):
            s.minutes = max(0.25, round(4 * g * minutes / sum(given)) / 4)


_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def check_numbers(slides: list[Slide], source: str) -> int:
    """Marks every number that isn't in the source. Returns how many there are."""
    have = {n.replace(",", "") for n in _NUM.findall(source)} | {D._NUMBERS[w] for w in re.findall(r"[a-z]+", source.lower()) if w in D._NUMBERS}
    n = 0

    def mark(text: str) -> str:
        out, at = [], 0
        cites = [m.span() for m in D.CITE.finditer(text)]
        for m in _NUM.finditer(text):
            if m[0].replace(",", "") in have or any(a <= m.start() < b for a, b in cites) or text[m.end():].lstrip().startswith(CHECK):
                continue
            nonlocal n
            n += 1
            out.append(text[at:m.end()] + " " + CHECK)
            at = m.end()
        return "".join(out) + text[at:]
    for s in slides:
        s.title, s.points, s.notes = mark(s.title), [mark(p) for p in s.points], mark(s.notes)
    return n


# ── slides ────────────────────────────────────────────────────────────────────

INK, BLUE, GREY, RED = "1B2430", "1F4E79", "6B7683", "C62828"


def make(t: Talk, target: Path, cite=lambda text: text, references: list[str] = ()) -> None:
    """A PowerPoint file: a title slide, one slide for each of the outline, the references. Real titles and text
    boxes from the layouts, so a design chosen in PowerPoint applies to all of it."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml import parse_xml
    from pptx.util import Inches, Pt

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def place(shape, x, y, w, h):
        shape.left, shape.top, shape.width, shape.height = Inches(x), Inches(y), Inches(w), Inches(h)
    first, plain = deck.slide_layouts[0], deck.slide_layouts[1]
    for layout in (first, plain):               # the built-in ones are made for the old narrow format
        for ph in list(layout.placeholders):
            kind = ph.placeholder_format.idx
            if kind == 0:
                place(ph, 0.9, *((2.3, 11.5, 1.7) if layout is first else (0.45, 11.5, 1.15)))
            elif kind == 1:
                place(ph, 0.9, *((4.2, 11.5, 1.2) if layout is first else (1.9, 11.5, 4.7)))
            else:
                ph._element.getparent().remove(ph._element)

    def write(par, text: str, size: float, colour: str = INK, bold: bool = False):
        for piece in re.split(rf"({re.escape(CHECK)}|{re.escape(D.NO_SOURCE)})", cite(text)):
            if piece:
                run = par.add_run()
                run.text = piece
                run.font.size, run.font.bold, run.font.name = Pt(size), bold, "Calibri"
                run.font.color.rgb = RGBColor.from_string(RED if piece in (CHECK, D.NO_SOURCE) else colour)

    def line(slide, y, w):
        bar = slide.shapes.add_shape(1, Inches(1.0), Inches(y), Inches(w), Inches(0.05))
        bar.fill.solid()
        bar.fill.fore_color.rgb = RGBColor.from_string(BLUE)
        bar.line.fill.background()
        bar.name = "Line"

    s = deck.slides.add_slide(first)
    title, sub = s.placeholders[0].text_frame, s.placeholders[1].text_frame
    title.vertical_anchor = MSO_ANCHOR.BOTTOM
    title.paragraphs[0].alignment = sub.paragraphs[0].alignment = PP_ALIGN.LEFT
    write(title.paragraphs[0], t.title, 44 if len(t.title) < 60 else 34, BLUE, True)
    write(sub.paragraphs[0], t.audience and f"For {t.audience}", 20, GREY)
    if not t.audience:
        s.shapes._spTree.remove(s.placeholders[1]._element)
    line(s, 4.08, 2.2)

    slides = t.slides + ([Slide("References", list(references))] if references else [])
    for item in slides:
        s = deck.slides.add_slide(plain)
        head, body = s.placeholders[0].text_frame, s.placeholders[1].text_frame
        head.vertical_anchor, head.word_wrap = MSO_ANCHOR.BOTTOM, True
        head.paragraphs[0].alignment = PP_ALIGN.LEFT
        write(head.paragraphs[0], item.title, 32 if len(item.title) < 60 else 26, BLUE, True)
        line(s, 1.68, 1.2)
        refs = item.title == "References" and bool(references)
        long = sum(len(p) // 60 + 1 for p in item.points)
        size = (14 if long <= 14 else 10) if refs else 28 if long <= 5 else 24 if long <= 8 else 18
        body.word_wrap = True
        for i, p in enumerate(item.points):
            par = body.paragraphs[0] if i == 0 else body.add_paragraph()
            par.space_after = Pt(4 if refs else size * 0.5)
            write(par, p, size)
        if not item.points:
            s.shapes._spTree.remove(s.placeholders[1]._element)
        notes = (f"({item.minutes:g} min)\n" if item.minutes else "") + cite(item.notes)
        if notes.strip():
            s.notes_slide.notes_text_frame.text = notes.strip()
        box = s.shapes.add_textbox(Inches(12.1), Inches(6.9), Inches(0.8), Inches(0.35))
        box.name = "Slide number"
        par = box.text_frame.paragraphs[0]
        par.alignment = PP_ALIGN.RIGHT
        par._p.append(parse_xml('<a:fld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" '
                                f'type="slidenum"><a:rPr lang="en-GB" sz="1200"><a:solidFill><a:srgbClr val="{GREY}"/></a:solidFill></a:rPr>'
                                f'<a:t>{len(deck.slides)}</a:t></a:fld>'))
    deck.core_properties.title = t.title
    deck.save(str(target))


def read_deck(path: Path) -> Talk:
    """Any PowerPoint file, also one the user made or changed."""
    from pptx import Presentation
    deck = Presentation(str(path))
    t = Talk(path.stem)
    for n, slide in enumerate(deck.slides, 1):
        head = slide.shapes.title
        s = Slide(_line(head.text_frame.text) if head is not None else "")
        for sh in slide.shapes:
            if head is not None and sh.shape_id == head.shape_id or sh.name == "Slide number":
                continue
            if getattr(sh, "has_text_frame", False):
                s.points += [x for p in sh.text_frame.paragraphs if (x := _line("".join(r.text for r in p.runs)))]
            elif getattr(sh, "has_table", False):
                s.points += [_line(" ".join(c.text for c in row.cells)) for row in sh.table.rows]
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            s.notes = slide.notes_slide.notes_text_frame.text.strip()
            if m := re.match(r"\(([\d.]+) min\)\s*", s.notes):
                s.minutes, s.notes = _number(m[1]), s.notes[m.end():]
        if not s.title:                         # a slide of pictures, or its heading is an ordinary text box
            s.title = s.points.pop(0)[:80] if s.points else f"Slide {n}"
        t.slides.append(s)
    t.minutes = sum(s.minutes for s in t.slides)
    return t


# ── what was said ─────────────────────────────────────────────────────────────

_STOP = set("""a an the of in on at to for and or by with is are was were do does did be been being what this that these those it its we you they he
she i our your their his her my me us them so but if then than as from into about over under up down out not no can could will would should may might
must have has had just very also more most some any all one two which who when where why how there here now okay well going get got let lets like
really actually basically know see say said look want use used using make made thing things because""".split())
_NEXT = re.compile(r"\b(?:next slide|moving on|(?:let'?s|let us|i'?ll|we) (?:now )?(?:move|go) on|(?:on|in) (?:the|my|this) next (?:slide|part))\b", re.I)


def terms(text: str) -> set[str]:
    def stem(w: str) -> str:
        return w if w[0].isdigit() else (w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)[:6]
    return {stem(w) for w in D._words(D.plain(text)) if (len(w) > 2 or w[0].isdigit()) and w not in _STOP}


def cut(pieces: list) -> list[tuple[float, float, str]]:
    """Recognised pieces [start, end, text], in seconds, as sentences: a piece can run over a change of slide."""
    out = []
    for a, b, text in pieces:
        parts = D.sentences(text)
        total = sum(len(p) for p in parts) or 1
        span = b - a
        for p in parts:
            c = a + span * len(p) / total
            out.append((a, c, p))
            a = c
    return out


def by_words(said: list[tuple[float, float, str]], slides: list[Slide]) -> list[int]:
    """The slide each sentence belongs to. The best path through the slides as a whole: going on by one is cheap, jumping
    ahead costs more and going back most, so a word that is on two slides doesn't throw it off."""
    n = len(slides)
    if not said or not n:
        return []
    weight = []
    for s in slides:
        w = {x: 1.0 for x in terms(s.notes)}
        w.update({x: 1.3 for p in s.points for x in terms(p)})
        w.update({x: 1.6 for x in terms(s.title)})
        weight.append(w)
    rare = {x: math.log(1 + n / sum(x in w for w in weight)) for w in weight for x in w}
    cost, back = [0.3 * k for k in range(n)], []
    before = False
    for _a, _b, text in said:
        t = terms(text) & rare.keys()
        sure = min(1.0, len(t) / 3)
        whole = sum(rare[x] for x in t) * 1.6 or 1.0
        fit = [sure * sum(rare[x] * w.get(x, 0) for x in t) / whole for w in weight]
        cue = before or bool(_NEXT.search(text))
        before = bool(_NEXT.search(text)) and len(text.split()) <= 6      # "Next slide." and then the slide
        now, come = [], []
        for k in range(n):
            ways = [(cost[j] + (0.0 if j == k else (0.05 if cue else 0.35) + 0.25 * (k - j - 1) if k > j else 1.0 + 0.2 * (j - k)), j) for j in range(n)]
            c, j = min(ways, key=lambda x: (round(x[0], 9), x[1]))      # as late as the words allow
            now.append(c - fit[k])
            come.append(j)
        cost = now
        back.append(come)
    k = min(range(n), key=lambda i: cost[i])
    path = []
    for come in reversed(back):
        path.append(k)
        k = come[k]
    return path[::-1]


def by_show(said: list[tuple[float, float, str]], track: list) -> list[int]:
    """The slide that was up, from [second, slide] noted during the slide show."""
    out = []
    for a, b, _t in said:
        k = track[0][1]
        for at, i in track:
            if at <= (a + b) / 2:
                k = i
        out.append(k)
    return out


@dataclass
class Run:
    """One rehearsal, worked out."""
    seconds: float
    words: int
    each: list[float]                   # seconds on each slide
    skipped: list[int]
    unsaid: list[tuple[int, str]]       # points of slides that were shown, but that weren't heard
    exact: bool                         # the slide show was followed, not only the words

    @property
    def pace(self) -> int:
        return round(self.words / max(self.seconds / 60, 0.1))


def follow(pieces: list, slides: list[Slide], track: list | None = None) -> Run | None:
    said = cut(pieces)
    if not said:
        return None
    start, end = said[0][0], said[-1][1]
    track = [[float(a), int(i)] for a, i in track or [] if 0 <= int(i) < len(slides) and float(a) <= end]
    each = [0.0] * len(slides)
    if track:
        marks = [(max(start, a), i) for a, i in track]
        marks[0] = (start, marks[0][1])
    else:
        marks = [(a, k) for (a, _b, _t), k in zip(said, by_words(said, slides))]
    seen = {k for _a, k in marks}
    for (a, k), (b, _k) in zip(marks, marks[1:] + [(end, -1)]):
        each[k] += max(0.0, b - a)
    # Clicking past a slide is not showing it; the title slide is allowed to be quick.
    skipped = []
    for k, s in enumerate(slides):
        if _CLOSING.match(s.title) or k == 0 and (track or not s.points):
            continue
        by_ear = len(terms(" ".join([s.title, *s.points, s.notes]))) >= 3       # else it can't be told from the words
        if each[k] < 3.0 if track else k not in seen and by_ear:
            skipped.append(k)
    heard = {x for _a, _b, t in said for x in terms(t)}
    unsaid = []
    for k, s in enumerate(slides):
        if k in skipped or _CLOSING.match(s.title):
            continue
        for p in s.points:
            want = terms(D.CITE.sub(" ", p))
            if len(want) >= 2 and len(want & heard) < 0.4 * len(want):
                unsaid.append((k, p))
    return Run(end - start, sum(len(t.split()) for _a, _b, t in said), each, skipped, unsaid, bool(track))


def clock(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 60}:{s % 60:02d}"


def report(run: Run, slides: list[Slide], minutes: float, last: dict | None = None) -> str:
    """What to tell the user, as lines."""
    out = [f"Time: {clock(run.seconds)}" + (f" of {minutes:g} minutes" if minutes else "")]
    if minutes:
        over = run.seconds - minutes * 60
        out[0] += (f", {clock(over)} too long" if over > max(15, minutes * 3) else
                   f", {clock(-over)} to spare" if -over > max(15, minutes * 6) else ", right on time")
    out.append(f"Pace: {run.pace} words a minute" + (" (fast; 120 to 150 is easy to follow)" if run.pace > 165 else
                                                     " (slow)" if run.pace < 100 else ""))
    if last:
        d = run.seconds - last["seconds"]
        out.append(f"Last time: {clock(last['seconds'])}, so this was {clock(abs(d))} {'longer' if d > 0 else 'shorter'}")
    out.append("Time on each slide" + ("" if run.exact else " (worked out from the words, so to within a sentence or two)") + ":")
    for k, s in enumerate(slides):
        plan = s.minutes * 60
        flag = " skipped" if k in run.skipped else ""
        if plan and not flag and run.each[k] > plan * 1.4 and run.each[k] - plan > 20:
            flag = f"  over its {s.minutes:g} min"
        out.append(f"  {k + 1}. {s.title}: {clock(run.each[k])}{flag}")
    if run.unsaid:
        out.append("On the slides, but I didn't hear it:")
        out += [f"  {k + 1}. {p}" for k, p in run.unsaid[:12]]
    return "\n".join(out)
