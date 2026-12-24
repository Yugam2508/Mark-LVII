"""
Self-test for gui/bigscreen_stage.py: every kind of scene at many sizes, how scenes change, and what gets repainted.

    python -m core._bigscreen_stage_tests

Draws to off-screen images with invented data. Not covered: how it looks, and real frame times on a real monitor.
"""
from __future__ import annotations

import itertools
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from gui import bigscreen_stage as S  # noqa: E402
from gui.theme import C  # noqa: E402

_ok = _fail = 0
SIZES = [(1300, 820, 1.0), (1850, 880, 1.0), (3400, 1900, 2.0), (2600, 1640, 2.0), (910, 580, 0.711), (1020, 1500, 1.0),
         (1020, 1500, 1.78), (380, 300, 1.0), (380, 300, 0.5), (400, 1400, 1.0), (3400, 300, 1.0), (760, 600, 0.6)]
LONG = "An extremely long sentence that goes on well past anything a scene could show in two lines " * 60


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        print(f"  FAIL {name} {str(detail)[:400]}")


def photo(w=1600, h=1000, fmt="JPG", quality=88, turned=False) -> bytes:
    """An invented landscape: a sky, hills and a sun."""
    im = QImage(w, h, QImage.Format.Format_RGB32)
    p = QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, 0, h)
    for at, col in ((0, "#16324f"), (0.45, "#c9785d"), (0.6, "#f3c98b"), (1, "#2a3a3f")):
        g.setColorAt(at, QColor(col))
    p.fillRect(im.rect(), g)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffe9bd"))
    p.drawEllipse(QPointF(w * 0.68, h * 0.46), h * 0.06, h * 0.06)
    for i, col in enumerate(("#6b5560", "#40434f", "#1d2a31")):
        p.setBrush(QColor(col))
        for x in range(-1, 5):
            p.drawEllipse(QPointF(w * (x * 0.27 + i * 0.11), h * (0.98 + i * 0.1)), w * 0.24, h * (0.42 - i * 0.05))
    p.end()
    return encoded(im, fmt, quality)


def encoded(im, fmt="PNG", quality=-1) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    im.save(buf, fmt, quality)
    return bytes(buf.data())


def plain(w, h, col, fmt="PNG"):
    im = QImage(w, h, QImage.Format.Format_ARGB32)
    im.fill(QColor(col))
    return encoded(im, fmt)


SCENES = {
    "opening": {"id": "o", "kind": "opening", "label": "Good morning", "title": "Wednesday 23 December", "note": "Rain this afternoon. The first thing is at half past nine.",
                "stats": [{"value": "5", "label": "events"}, {"value": "2", "label": "due today"}, {"value": "7°", "label": "light rain"},
                          {"value": "3", "label": "new papers"}]},
    "agenda": {"id": "a", "kind": "agenda", "label": "Your day", "title": "Free until two, then busy", "now": "13:18", "items": [
        {"time": "09:30", "end": "10:30", "text": "Project meeting", "place": "Room 4.12", "level": 1},
        {"time": "11:00", "end": "12:00", "text": "Reading group", "place": "Library", "level": 1},
        {"time": "14:00", "end": "15:30", "text": "Supervision", "place": "Office 2.07", "level": 2},
        {"time": "15:00", "end": "16:00", "text": "Call with the lab", "place": "Online", "level": 1},
        {"time": "18:00", "text": "Abstract is due", "place": "", "level": 3},
        {"time": "", "text": "Pick up the parcel", "place": "Post office", "level": 1}]},
    "weather": {"id": "w", "kind": "weather", "label": "Outside", "title": "Take an umbrella after three", "note": "As of 08:10",
                "now": {"temp": 7.0, "words": "light cloud"}, "low": 3, "high": 9, "text": "Rain from 15:00 until about 18:00.",
                "hours": [{"t": f"{h:02d}:00", "temp": t, "rain": r} for h, t, r in zip(range(8, 24), (
                    7, 7.2, 7.6, 8.1, 8.6, 9, 8.8, 8, 7.2, 6.8, 6.5, 6, 5.1, 4.4, 3.6, 3), (
                    0, 0, 5, 5, 10, 15, 35, 80, 90, 85, 60, 30, 10, 5, 0, 0))]},
    "list": {"id": "l", "kind": "list", "label": "Waiting for you", "title": "Four things before Friday", "tone": "amber", "items": [
        {"text": "Send the abstract to the conference", "note": "The form closes at midnight", "level": 3, "time": "today"},
        {"text": "Renew the library card", "note": "Takes two minutes online", "level": 2, "time": "Thu"},
        {"text": "Choose a date for the site visit", "note": "Three people still have to answer", "level": 1, "time": "Fri"},
        {"text": "Back up the laptop", "note": "Finished at 07:40", "level": 1, "done": True}]},
    "mission": {"id": "m", "kind": "mission", "label": "Mission", "title": "Submit the grant application", "goal": "Submit the grant application",
                "done": 7, "total": 12, "left": "9 days left", "items": [
                    {"text": "Draft the methods section", "who": "you", "status": "active", "due": "Thu"},
                    {"text": "Collect the five key references", "who": "jarvis", "status": "active", "due": ""},
                    {"text": "Budget table", "who": "you", "status": "pending", "due": "Mon"},
                    {"text": "Proofread the summary", "who": "jarvis", "status": "pending", "due": "Tue"},
                    {"text": "Outline agreed", "who": "you", "status": "done", "due": ""}]},
    "papers": {"id": "p", "kind": "papers", "label": "Research", "title": "Three papers worth your time", "first": 0, "items": [
        {"title": "Tidal mixing and the timing of coastal plankton blooms", "authors": "A. Example, B. Sample and others · 2026",
         "why": "Uses the same buoy data as you do, and finds the bloom starts eleven days earlier than the usual model says."},
        {"title": "A cheap sensor network for shallow estuaries", "authors": "C. Placeholder · 2026", "why": "The calibration in section 3 answers your open question."},
        {"title": "What remains unknown about winter mixing", "authors": "D. Invented, E. Madeup · 2025", "why": "A short review, good for the introduction."}]},
    "moves": {"id": "v", "kind": "moves", "label": "Markets", "title": "Chips down, energy up", "note": "Since yesterday's close", "items": [
        {"name": "Example Chips", "change": -2.4, "text": "Weak outlook"}, {"name": "Sample Energy", "change": 1.8, "text": "Oil above 80"},
        {"name": "World index", "change": -0.6, "text": ""}, {"name": "Placeholder Bank", "change": 0.3, "text": ""},
        {"name": "Test Motors", "change": None, "text": "Trading halted"}],
        "lines": ["Two of the five you follow moved more than one percent."]},
    "image": {"id": "i", "kind": "image", "title": "Evening over the hills", "note": "Found in your pictures", "credit": "© An invented photographer", "image": photo()},
    "message": {"id": "t", "kind": "message", "label": "Just so you know", "text": "I couldn't reach the calendar, so this is the plan as it stood at eight this morning."},
}
FULL = {
    "opening": dict(SCENES["opening"], title=LONG, note=LONG, stats=[{"value": LONG, "label": LONG}] * 4),
    "agenda": dict(SCENES["agenda"], title=LONG, items=[{"time": f"{8 + i // 2:02d}:{i % 2 * 30:02d}", "end": f"{9 + i // 2:02d}:30", "text": LONG, "place": LONG,
                                                         "level": i % 3 + 1} for i in range(9)] + [{"time": "all day", "text": LONG}] * 3),
    "weather": dict(SCENES["weather"], text=LONG, now={"temp": -17.6, "words": LONG}),
    "list": dict(SCENES["list"], title=LONG, items=[{"text": LONG, "note": LONG, "time": LONG, "level": 3}] * 8),
    "mission": dict(SCENES["mission"], title=LONG, goal="Another goal " + LONG, left=LONG, items=[{"text": LONG, "who": LONG, "status": "active", "due": LONG}] * 8),
    "papers": dict(SCENES["papers"], title=LONG, note=LONG, items=[{"title": LONG, "authors": LONG, "why": LONG}] * 4),
    "moves": dict(SCENES["moves"], items=[{"name": LONG, "change": c, "text": LONG} for c in (-99999, 5, None, 0, 3, -3, 1, 99999)], lines=[LONG] * 4),
    "image": dict(SCENES["image"], title=LONG, note=LONG, credit=LONG[:160]),
    "message": dict(SCENES["message"], title=LONG, text=LONG, note=LONG),
}


def stage(scene=None, size=(1300, 820, 1.0), reduced=False, index=0, count=1):
    st = S.Stage(reduced)
    st.set_area(QRectF(20, 20, *size[:2]), size[2])
    if scene is not None:
        st.set_scene(scene, index, count)
        st.wait()
    return st


def run(st, seconds=2.0, each=None, dt=1 / 30):
    for _ in range(int(seconds / dt)):
        moving = st.step(dt)
        if each:
            each(moving)


def image(size=(1340, 860)):
    im = QImage(size[0], size[1], QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(QColor(C.BG))
    return im


def draw(st, im, region=None):
    p = QPainter(im)
    if region is not None:
        p.setClipRegion(region)
        p.fillRect(im.rect(), QColor(C.BG))
    st.paint(p, QRectF(region.boundingRect()) if region is not None else QRectF(im.rect()))
    p.end()


def alike(a, b):
    """The same but for rounding: a see-through blit cut to a region may differ by one step of 255."""
    if a == b:
        return True
    x, y = (np.frombuffer(im.constBits().asstring(im.sizeInBytes()), np.uint8).astype(np.int16) for im in (a, b))
    return int(np.abs(x - y).max()) <= 3


def settled(scene, size=(1300, 820, 1.0), count=1):
    st = stage(scene, size, count=count, index=count // 2)
    run(st, 2.0, dt=0.1)
    return st


class Spy:
    """Every line of text drawn, with its box in the area's coordinates: (left, top, right, bottom, asked for, drawn)."""

    def __enter__(self):
        self.seen, self.real, self.render, self.at = [], S._Pen.line, S.Stage._render, QPointF()

        def line(pen, p, x, y, w, h, text, face, col, align="l"):
            used = self.real(pen, p, x, y, w, h, text, face, col, align)
            if used and text.strip():
                left, mid = x + {"l": 0, "c": (w - used) / 2, "r": w - used}[align] + self.at.x(), y + h / 2 + self.at.y()
                tall = face[1].height() * 0.33                    # the letters, without the air above and below
                self.seen.append((left, mid - tall, left + used, mid + tall, text, face[0].pixelSize()))
            return used

        def render(part, dpr):
            self.at = part.box.topLeft()
            return self.render(part, dpr)
        S._Pen.line, S.Stage._render = line, staticmethod(render)
        return self

    def __exit__(self, *_):
        S._Pen.line, S.Stage._render = self.real, staticmethod(self.render)


def test_every_kind_and_size():
    for (which, scenes), size, count in itertools.product((("plain", SCENES), ("full", FULL)), SIZES, (1, 6)):
        for kind, scene in scenes.items():
            tag = f"{which} {kind} {size} of {count}"
            with Spy() as spy:
                st = settled(scene, size, count)
                spy.seen.clear()
                for v in st._views:
                    for part in v.parts:
                        part.pix = None
                draw(st, image((size[0] + 40, size[1] + 40)))
            w, h, seen, foot = size[0], size[1], spy.seen, st._foot()
            seen = [t for t in seen if t[1] < h - foot + 20 or "/" not in t[4]]
            check("says something " + tag, seen)
            out = [t for t in seen if t[0] < -1 or t[2] > w + 1 or t[1] < -1 or t[3] > h - foot + 1]
            check("text inside the area " + tag, not out, out)
            on = [(a[4][:30], b[4][:30], a[:4], b[:4]) for a, b in itertools.combinations(seen, 2)
                  if min(a[2], b[2]) - max(a[0], b[0]) > 2 and min(a[3], b[3]) - max(a[1], b[1]) > 1.5]
            check("no text on other text " + tag, not on, on[:2])
            cross = [t for t in seen if t[2] > w - 44 * st._s and t[1] < 44 * st._s]
            check("the cross is free " + tag, not cross, cross)
            small = [t for t in seen if t[5] < 20 * st._s * 0.87]
            check("nothing in small print " + tag, not small, small[:2])
            parts = [part.box for v in st._views for part in v.parts]
            check("parts inside the area " + tag, all(b.top() >= -1 and b.bottom() <= h - foot + 2 and b.left() >= -1 and b.right() <= w + 2 for b in parts), parts)


def test_more_counts_every_missing_row():
    rows = {"agenda": [{"time": f"{6 + i}:15", "text": f"row {i}"} for i in range(12)], "list": [{"text": f"row {i}"} for i in range(8)],
            "mission": [{"text": f"row {i}", "status": "pending"} for i in range(8)], "moves": [{"name": f"row {i}", "change": i} for i in range(8)],
            "papers": [{"title": f"row {i}", "authors": "A. Example", "why": "Because"} for i in range(4)]}
    for (kind, items), h in itertools.product(rows.items(), range(300, 900, 50)):
        with Spy() as spy:
            st = settled({"kind": kind, "title": "Title", "items": items}, (1300, h, 1.0))
            draw(st, image((1340, h + 40)))
        shown = sum(t[4].startswith("row") for t in spy.seen)
        more = sum(int(t[4][1:].split()[0]) for t in spy.seen if t[4].startswith("+") and t[4].endswith("more"))
        check(f"{kind} at {h}: shown and left out add up", shown and shown + more == len(items), (shown, more))


def test_timeline_is_in_order():
    with Spy() as spy:
        draw(settled(SCENES["agenda"]), image())
    ys = {t[4]: t[1] for t in spy.seen}
    names = [r["text"] for r in SCENES["agenda"]["items"]]
    check("rows follow the clock", [ys.get(n) for n in names] == sorted(ys.get(n, 0) for n in names), ys)
    check("'now' is on the axis between them", ys["Reading group"] < ys["13:18"] < ys["Call with the lab"], ys)


def test_cold_fits():
    """The big temperature is not drawn by _Pen.line, so its edge is looked at in the picture."""
    for size in SIZES[:9]:
        st = settled(dict(SCENES["weather"], now={"temp": -38, "words": ""}), size)
        part, im = st._views[0].parts[1], image((size[0] + 40, size[1] + 40))
        draw(st, im)
        x, top = int(20 + part.box.right() + part.bleed) - 1, int(20 + part.box.top())
        cut = [y for y in range(top, top + int(100 * st._s)) if im.pixelColor(x, y).lightness() > 60]
        check(f"the temperature is not cut off {size}", not cut or part.box.width() >= size[0] - 1, cut[:3])
    check("text that was cut says so", S._text("a" * 500).endswith("…") and S._text("a" * 400) == "a" * 400)


def test_plain_text():
    markup = "<b>bold</b> &amp; **md**"
    for kind, scene in {"opening": {"title": markup}, "agenda": {"items": [{"time": "10:00", "text": markup}]}, "list": {"items": [{"text": markup}]},
                        "message": {"text": markup}, "papers": {"items": [{"title": markup}]}, "moves": {"items": [{"name": markup, "change": 1}]},
                        "mission": {"goal": markup}, "weather": {"title": markup, "now": {"temp": 1}}}.items():
        with Spy() as spy:
            draw(settled(dict(scene, kind=kind), (2600, 900, 1.0)), image((2640, 940)))
        check(f"markup is shown as typed in {kind}", markup in " ".join(t[4] for t in spy.seen), [t[4] for t in spy.seen])


def test_bad_data():
    bad = [None, 5, "text", [], {}, [None, 3, "x", {}], {"a": 1}, float("nan"), float("inf"), True, b"bytes", "\u202eabc\u2066\x00\n", "😀" * 3000,
           "שלום עולם " * 40, "<b>x</b>" * 500, [{"text": None, "title": 7, "name": [], "value": {}, "time": "99:99", "change": "nan", "temp": "x", "rain": None}],
           [{"text": "a", "title": "b", "name": "c", "value": 1, "time": "24:00", "end": "00:10", "level": "9", "change": 10 ** 400, "t": 5, "temp": 10 ** 9, "rain": -4}] * 60,
           [{"text": "a", "time": "23:30", "end": "01:00"}, {"text": "b", "time": "23:30", "end": "23:30", "now": 1}]]
    keys = ("title", "note", "label", "tone", "stats", "items", "now", "low", "high", "hours", "text", "goal", "done", "total", "left", "first", "lines", "image", "credit")
    for kind, value in itertools.product((*S.KINDS, "nonsense", None), bad):
        for scene in ({"kind": kind, **dict.fromkeys(keys, value)}, dict(SCENES.get(kind, {}), **{k: value for k in keys if k != "title"}),
                      dict(SCENES.get(kind, {}), title=value, note=value)):
            try:
                draw(settled(scene, (700, 500, 0.7)), image((740, 540)))
                check("", True)
            except Exception as e:      # noqa: BLE001 - the failure is the finding
                check(f"{kind} survives {str(value)[:40]}", False, repr(e))
    st = stage()
    for junk in (None, 5, "x", []):
        st.set_scene(junk, "a", None)
    check("something that is no scene shows nothing", st.empty())
    st.set_scene(SCENES["list"], index="x", count=float("nan"))
    st.set_scene(SCENES["message"], index=99, count=3)
    st.hover(None)
    st.set_area(QRectF(), 1.0)
    run(st)
    draw(st, image())
    check("no room at all is survived", True)


def test_dirty_covers_every_change():
    old = C.PRI
    for reduced in (False, True):
        st = stage(reduced=reduced)
        kept, same = image(), []

        def frame(_m=None, st=st, kept=kept, same=same):
            draw(st, kept, st.dirty())
            full = image()
            draw(st, full)
            same.append(alike(full, kept))

        def go(name, i, forward=True, st=st):
            st.set_scene(SCENES[name], i, 5, forward)
            st.wait()
        events = [("first", lambda: go("opening", 0), 1), ("next", lambda: go("agenda", 1), 0.2), ("interrupted", lambda: go("weather", 2), 0.2),
                  ("back", lambda: go("agenda", 1, False), 1), ("content", lambda: st.set_scene(dict(SCENES["agenda"], now="14:20", items=SCENES["agenda"]["items"][:4]), 1, 5), 0.3),
                  ("arrow", lambda: st.hover(st._arrow("next").center()), 0.1), ("picture", lambda: go("image", 3), 1), ("theme", lambda: setattr(C, "PRI", "#40ff90"), 0.2),
                  ("smaller", lambda: st.set_area(QRectF(200, 60, 900, 700), 0.8), 0.5), ("no marks", lambda: st.set_scene(SCENES["mission"]), 0.2),
                  ("gone", lambda: st.set_scene(None), 0.1), ("again", lambda: st.set_scene(SCENES["mission"]), 0.6), ("off", lambda: st.set_scene(None), 1)]
        try:
            for name, event, seconds in events:
                same.clear()
                event()
                st.wait()
                if name == "theme":
                    st.step(0)                               # it looks at the palette there
                frame()                                      # painted before the next step
                run(st, seconds, frame, dt=0.05)
                check(f"repainting only dirty() equals a full repaint: {name}, reduced={reduced}", all(same), f"{same.count(False)} of {len(same)}, first {same.index(False) if False in same else ''}")
        finally:
            C.PRI = old
        check("empty in the end", st.empty() and kept == image())


def test_goes_quiet():
    for kind, scene in SCENES.items():
        st = settled(scene, count=4)
        st.dirty()
        check(f"still when nothing moves: {kind}", not any(st.step(1 / 60) for _ in range(60)) and st.dirty().isEmpty())
        st.set_scene(dict(scene), 2, 4)
        st.dirty()
        check(f"the same scene again is no change: {kind}", not st.step(1 / 60))
    st = settled(SCENES["list"], count=4)
    st.dirty()
    before = [(q.a, q.d) for q in st._views[0].parts]
    st.set_scene(dict(SCENES["list"], title="Another title"), 2, 4)
    check("new content in the same scene is repainted without a slide", not st.dirty().isEmpty() and len(st._views) == 1
          and [(q.a, q.d) for q in st._views[0].parts] == before and not st.step(1 / 60))


def test_interrupted():
    st, jumps, last = settled(SCENES["opening"], count=5), [], {}

    def look(_m=None):
        for v in st._views:
            for i, part in enumerate(v.parts):
                was = last.get((v.key, i))
                if was and part.a > 0.05 and was[0] > 0.05 and (abs(part.a - was[0]) > 0.45 or abs(part.d - was[1]) > 60):
                    jumps.append((v.key, i, was, part.a, part.d))
                last[v.key, i] = part.a, part.d
    look()
    for i, name in enumerate(("agenda", "opening", "agenda", "weather", "agenda", "opening", "list", "mission") * 3):
        st.set_scene(SCENES[name], i % 5, 5, i % 3 > 0)
        look()
        run(st, 0.07 * (i % 4 + 1), look)
    check("nothing jumps, whenever it is interrupted", not jumps, jumps[:2])
    for i in range(60):
        st.set_scene(dict(SCENES["message"], id=str(i)), i, 60)
    check("a held arrow key does not pile scenes up", len(st._views) <= 5, len(st._views))
    run(st)
    check("the last one asked for is up, alone", [v.key for v in st._views] == ["59"] and all(q.a == 1 and q.d == 0 for q in st._views[0].parts))
    st.set_scene(None)
    check("leaving is not empty yet, and can't be clicked", not st.empty() and st.hit(QPointF(600, 400)) == "")
    run(st)
    st.dirty()
    check("then it is", st.empty() and not st.step(0.1))


def test_direction_and_reduced():
    for forward, reduced in itertools.product((True, False), repeat=2):
        st = stage(reduced=reduced)
        st.set_scene(SCENES["list"], 1, 3, forward)
        ds, alphas = [], []

        def look(_m, st=st, ds=ds, alphas=alphas):
            ds.extend(q.d for q in st._views[0].parts)
            alphas.append(st._views[0].parts[0].a)
        run(st, 0.5, look, dt=1 / 60)
        check(f"slides from the right side, forward={forward} reduced={reduced}", not any(ds) if reduced else max(ds) > 20 and min(ds) >= 0 if forward else
              min(ds) < -20 and max(ds) <= 0, (min(ds), max(ds)))
        check("fades in", any(0 < a < 1 for a in alphas) and alphas[-1] == 1)


def test_hit_and_hover():
    st = settled(SCENES["list"], count=5)
    a = st._area
    check("arrows, cross and stage", [st.hit(q) for q in (st._arrow("prev").center(), st._arrow("next").center(), st._cross().center(), a.center(), QPointF(5, 5))]
          == ["prev", "next", "close", "stage", ""])
    st.dirty()
    check("lighting an arrow is a change, once", st.hover(st._arrow("next").center()) and not st.dirty().isEmpty() and not st.hover(st._arrow("next").center()))
    check("and so is leaving it", st.hover(a.center()) and not st.hover(None))
    st.set_scene(SCENES["list"], 0, 5)
    check("no way back from the first", st._arrow("prev").isEmpty() and not st._arrow("next").isEmpty())
    st.set_scene(SCENES["list"], 4, 5)
    check("nor on from the last", st._arrow("next").isEmpty())
    st.set_scene(SCENES["list"], 0, 1)
    check("one scene has no marks", st._strip().isEmpty() and st.hit(st._cross().center()) == "close")


def test_pictures():
    said = {}
    huge = QImage(12000, 9000, QImage.Format.Format_Mono)
    huge.fill(0)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bild ü 1.jpg"
        path.write_bytes(photo(3000, 2000))
        whole = photo(800, 600, "PNG")
        cases = {"file": str(path), "bytes": photo(), "small": plain(64, 48, "#aa3322"), "wide": plain(4000, 60, "#226688"), "tall": plain(50, 4000, "#226688"),
                 "white": plain(900, 700, "#ffffff"), "clear": plain(900, 700, "#00000000"), "one pixel": plain(1, 1, "#ffffff"),
                 "missing": str(Path(tmp) / "none.png"), "folder": tmp, "none": None, "empty": b"", "text": b"<svg xmlns='http://www.w3.org/2000/svg' width='9' height='9'/>",
                 "cut off": whole[:60], "half": whole[:len(whole) // 3], "huge": encoded(huge), "nul": "a\0b"}
        for (name, src), size in itertools.product(cases.items(), ((1850, 880, 1.0), (500, 900, 0.6))):
            t = time.perf_counter()
            with Spy() as spy:
                st = settled(dict(SCENES["image"], image=src), size)
                draw(st, image((size[0] + 40, size[1] + 40)))
            took, text, v = time.perf_counter() - t, " ".join(q[4] for q in spy.seen), st._views[0]
            wrong = any(q in text for q in ("picture isn't", "couldn't be read", "too large", "no picture"))
            said[name] = wrong
            check(f"{name}: quick enough", took < 5, took)
            if wrong:
                check(f"{name}: a sentence and no picture", v.photo.isEmpty())
                continue
            box, strip = v.parts[-1].box, v.parts[0].box
            pw, ph = v.pic.size.width(), v.pic.size.height()
            check(f"{name}: its own shape", abs(v.photo.width() * ph - v.photo.height() * pw) <= max(pw, ph), v.photo)
            check(f"{name}: at most three times its size", v.photo.width() <= 3 * pw + 1)
            check(f"{name}: as large as it goes", v.photo.width() >= min(3 * pw, size[0] - 6) or box.height() >= min(3 * ph, size[1] - strip.height() - 20), box)
            check(f"{name}: text never on the picture", all(q[3] <= box.top() for q in spy.seen), box)
            check(f"{name}: the credit is there", SCENES["image"]["credit"] in text, text)
        check("the right ones could not be shown", {n for n, bad in said.items() if bad} == {
            "missing", "folder", "none", "empty", "text", "cut off", "huge", "nul"} | ({"half"} if said["half"] else set()), said)
    dark_ink = QImage(600, 400, QImage.Format.Format_ARGB32)
    dark_ink.fill(0)
    p = QPainter(dark_ink)
    p.fillRect(100, 100, 400, 40, QColor("#111111"))
    p.end()
    st = settled(dict(SCENES["image"], image=encoded(dark_ink)))
    im = image()
    draw(st, im)
    box = st._views[0].parts[-1].box.translated(20, 20)
    ink = im.pixelColor(int(box.left() + box.width() / 2), int(box.top() + box.height() * 0.3)).lightness()
    paper = im.pixelColor(int(box.left() + box.width() / 2), int(box.top() + box.height() * 0.8)).lightness()
    check("dark ink on nothing gets light paper", paper - ink > 150, (paper, ink))


def test_picture_turned_and_late():
    im = QImage(400, 200, QImage.Format.Format_RGB32)
    im.fill(QColor("#ff0000"))
    p = QPainter(im)
    p.fillRect(200, 0, 200, 200, QColor("#0000ff"))
    p.end()
    raw = encoded(im, "JPG", 95)                             # "turn right by 90 degrees" is one entry in a tiny Exif block
    exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
    turned = raw[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + raw[2:]
    st = settled(dict(SCENES["image"], image=turned))
    out, box = image(), st._views[0].parts[-1].box.translated(20, 20)
    draw(st, out)
    top, low = (out.pixelColor(int(box.center().x()), int(box.top() + box.height() * f)) for f in (0.2, 0.8))
    check("a turned photo stands upright", box.height() > box.width() and top.red() > 200 and low.blue() > 200, (box, top.name(), low.name()))
    st, reads, real = stage(), [], S._Picture._read
    S._Picture._read = lambda self, size: reads.append(size) or time.sleep(0.15) or real(self, size)
    try:
        t = time.perf_counter()
        st.set_scene(dict(SCENES["image"], title="c"))        # as long as the later ones: a line more leaves the picture less room
        st.step(1 / 60)
        check("a slow picture holds nothing up", time.perf_counter() - t < 0.14 and st.loading())
        st.wait()
        run(st, 0.1)
        check("then it fades in", 0 < st._views[0].parts[-1].a < 1, st._views[0].parts[-1].a)
        run(st)
        draw(st, image())
        for title in ("a", "b"):
            st.set_scene(dict(SCENES["image"], title=title))
            run(st, 0.2)
        check("read once, whatever happens to the title", len(reads) == 1 and not st.loading() and st._views[0].parts[-1].a == 1, reads)
    finally:
        S._Picture._read = real


def test_sharp_monitor():
    st = settled(SCENES["image"])
    for _ in range(2):
        im = image((2680, 1720))
        im.setDevicePixelRatio(2.0)
        draw(st, im)
        st.wait()
        run(st, 0.5)
    v = st._views[0]
    check("on a 200% monitor the picture has twice the pixels", v.pic.image.width() == round(v.photo.width() * 2), v.pic.image.width())


def test_frame_cost():
    st, im, worst = stage(size=(1850, 1000, 1.0)), image((1920, 1080)), []
    for i, scene in enumerate(SCENES.values()):
        st.set_scene(scene, i, 9)
        for _ in range(25):
            t = time.perf_counter()
            st.step(1 / 30)
            draw(st, im, st.dirty())
            worst.append(time.perf_counter() - t)
    worst.sort()
    print(f"  a frame while changing: middle {worst[len(worst) // 2] * 1000:.1f} ms, 95% under {worst[len(worst) * 95 // 100] * 1000:.1f} ms, worst {worst[-1] * 1000:.1f} ms")
    check("a frame is nowhere near visible stutter", worst[len(worst) // 2] < 0.1 and worst[-1] < 1.0, worst[-3:])


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"bigscreen stage: {_ok} passed, {_fail} failed")
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
