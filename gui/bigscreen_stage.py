"""gui/bigscreen_stage.py — the scenes of a presentation on the big screen.

Stage shows one scene at a time (core/bigscreen_present.py decides which) and moves between them. Like Deck it
is not a widget: the window calls step() on a timer and paint() in its paintEvent.

A scene is read from across a room: few things, large, straight on the dark background. It is laid out as three to
five groups, each drawn once into a pixmap. An entrance is those pixmaps arriving one after the other, so a frame
is only a few blits. Pictures are read and scaled on a thread, because a photo can take longer than a frame.
"""
from __future__ import annotations

import math
import os
import re
import threading

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QColor, QFont, QImage, QImageIOHandler, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF, QRegion,
)

from gui.bigscreen_panels import _amber, _cells, _dict, _dot, _ease_out, _num, _Pen, _rows, _tone
from gui.bigscreen_panels import _text as _plain
from gui.style import blend, with_alpha
from gui.theme import C

KINDS = ("opening", "agenda", "weather", "list", "mission", "papers", "moves", "image", "message")
EMPTY = {"agenda": "Nothing planned", "weather": "No forecast right now", "list": "Nothing here", "papers": "No papers yet",
         "moves": "No prices right now", "message": "Nothing to show", "image": "There is no picture to show."}
ENTER_S, LEAVE_S, STAGGER_S, OVERLAP_S = 0.55, 0.24, 0.085, 0.14
REDUCED_S = 0.12
MAX_ZOOM = 3.0                   # a small picture blown up further is only blur
MAX_PIXELS = 64_000_000          # larger ones take seconds to read (and Qt itself refuses above 256 MB)
FORMATS = {b"png", b"jpg", b"jpeg", b"webp", b"bmp", b"gif"}      # no SVG: it can point at other files
_LIGHT, _MEDIUM = QFont.Weight.Light, QFont.Weight.Medium
_ZOOMS = (1.3, 1.15, 1.0, 0.88)


# ── a scene in the same shape every time ─────────────────────────────────────

def _text(v, limit: int = 400) -> str:
    """One plain line that says so when it was cut."""
    t = _plain(v, limit + 1)
    return t if len(t) <= limit else t[:limit - 1].rstrip() + "…"


def _items(d, keys, limit, need="text") -> list[dict]:
    out = []
    for r in _rows(d.get("items"), limit):
        row = {k: _text(r.get(k)) for k in keys}
        row["level"] = int(_num(r.get("level"), 1, 3) or 1)
        if row[need]:
            out.append(row | {"raw": r})
    return out


def _clean(scene) -> dict:
    d = _dict(scene)
    kind = _text(d.get("kind"), 20).lower()
    o = {"kind": kind if kind in KINDS else "message", "id": _text(d.get("id"), 200), "label": _text(d.get("label"), 80),
         "title": _text(d.get("title")), "note": _text(d.get("note")), "tone": _text(d.get("tone"), 8).lower()}
    kind = o["kind"]
    if kind == "opening":
        o["stats"] = [r for r in ({"value": _text(r.get("value"), 24), "label": _text(r.get("label"), 60)}
                                  for r in _rows(d.get("stats"), 4)) if r["value"]]
    elif kind == "agenda":
        o["now"] = _minutes(_text(d.get("now"), 12))
        o["items"] = _items(d, ("time", "end", "text", "place"), 40)
        for r in o["items"]:
            r["now"] = bool(r.pop("raw").get("now"))
            r["at"], r["to"] = _minutes(r["time"]), _minutes(r["end"])
            if r["at"] is not None and r["to"] is not None and r["to"] < r["at"]:
                r["to"] += 24 * 60                     # past midnight
    elif kind == "weather":
        n = _dict(d.get("now"))
        o["now"] = {"temp": _num(n.get("temp"), -99, 99), "words": _text(n.get("words"), 80), "t": _text(n.get("t"), 12)}
        o["low"], o["high"], o["text"] = _num(d.get("low"), -99, 99), _num(d.get("high"), -99, 99), _text(d.get("text"))
        o["hours"] = [{"t": _text(r.get("t"), 12), "temp": _num(r.get("temp"), -99, 99), "rain": _num(r.get("rain"), 0, 100)}
                      for r in _rows(d.get("hours"), 24)]
    elif kind == "list":
        o["items"] = _items(d, ("text", "note", "time"), 40)
        for r in o["items"]:
            r["done"] = bool(r.pop("raw").get("done"))
    elif kind == "mission":
        o["goal"], o["left"] = _text(d.get("goal")), _text(d.get("left"), 60)
        o["done"], o["total"] = _num(d.get("done"), 0, 9999), _num(d.get("total"), 0, 9999)
        o["items"] = _items(d, ("text", "who", "status", "due"), 40)
        for r in o["items"]:
            del r["raw"]
    elif kind == "papers":
        o["items"] = _items(d, ("title", "authors", "why"), 12, "title")
        for r in o["items"]:
            del r["raw"]
        first = _num(d.get("first"), -1, 99)
        o["first"] = int(first) if first is not None and first < len(o["items"]) else -1
    elif kind == "moves":
        o["items"] = _items(d, ("name", "text"), 40, "name")
        for r in o["items"]:
            r["change"] = _num(r.pop("raw").get("change"), -99999, 99999)
        lines = d.get("lines") if isinstance(d.get("lines"), (list, tuple)) else []
        o["lines"] = [x for x in map(_text, lines[:4]) if x]
    elif kind == "image":
        src = d.get("image")
        o["image"] = bytes(src) if isinstance(src, (bytes, bytearray)) else src if isinstance(src, str) else ""
        o["credit"] = _text(d.get("credit"), 200)
    else:
        o["text"] = _text(d.get("text"), 600)
    return o


def _minutes(t: str):
    m = re.fullmatch(r"(\d{1,2})[:.](\d{2})\s*([ap]\.?m\.?)?", t.strip().lower())
    if not m or int(m[1]) > 24 or int(m[2]) > 59:
        return None
    h = int(m[1]) if not m[3] else int(m[1]) % 12 + (12 if m[3][0] == "p" else 0)
    return h * 60 + int(m[2])


# ── layout ───────────────────────────────────────────────────────────────────

class _Part:
    """A piece of a scene that arrives by itself: `box` within the area, `draw(p)` with the box's corner at 0,0."""
    __slots__ = ("box", "draw", "bleed", "pix", "a", "d", "a0", "d0", "delay", "wait")

    def __init__(self, x, y, w, h, draw, bleed=0.0):
        self.box, self.draw, self.bleed = QRectF(round(x), round(y), math.ceil(w), math.ceil(h)), draw, bleed
        self.pix = None
        self.a = self.d = self.a0 = self.d0 = self.delay = 0.0      # shown 0..1, sideways offset, where both started
        self.wait = False                                           # a picture still being read


def _deg(v) -> str:
    return f"{v:.0f}°".replace("-0°", "0°").replace("-", "−")


def _fit_lines(k, text, sizes, w, limit, weight=_LIGHT):
    """The largest of `sizes` at which the text needs no more than `limit` lines."""
    for size in sizes:
        face = k.font(size, weight)
        if len(k.wrap(text, face, w, limit + 1)) <= limit:
            break
    return size, face, _even(k, text, face, w, limit)


def _even(k, text, face, w, limit) -> list[str]:
    """Wrapped so that the last line is not one lonely word."""
    lines = k.wrap(text, face, w, limit)
    if len(lines) < 2 or len(k.wrap(text, face, w, limit + 1)) > limit:
        return lines
    lo, hi = w / 2, w
    for _ in range(6):
        mid = (lo + hi) / 2
        if len(k.wrap(text, face, mid, len(lines) + 1)) > len(lines):
            lo = mid
        else:
            hi = mid
    return k.wrap(text, face, hi, limit)


def _header(k, d, w, h, sizes=(58, 50, 44), note=True):
    """Label, title and note: (height, draw). Leaves the right corner to the close mark."""
    s, short = k.s, h < 600 * k.s
    iw, tone = w - 64 * s, d["tone"]
    size, face, title = _fit_lines(k, d["title"], [z for z in sizes if z > 80] or sizes[:1], iw, 1)
    if len(k.wrap(d["title"], face, iw, 2)) > 1:                                 # not on one line at a good size
        size, face, title = _fit_lines(k, d["title"], sizes, iw, 1 if short else 2)
    if short and size == sizes[-1]:
        title = k.wrap(d["title"], face, iw, 1)
    note = k.wrap(d["note"], k.font(25), iw, 1 if short else 2) if note else []
    lab, step = (42 * s if d["label"] else 14 * s), size * 1.18 * s
    if not (title or note or d["label"]):
        return 0.0, lambda p: None
    air = (4 + size * 0.1) * s

    def draw(p):
        p.fillRect(QRectF(0, round(12 * s), round(44 * s), max(2, round(3 * s))), _tone(tone) or QColor(C.PRI))
        if d["label"]:
            k.line(p, 60 * s, 0, iw - 60 * s, 27 * s, d["label"].upper(), k.font(20, mono=True, spacing=4), _tone(tone) or C.TEXT)
        y = k.lines(p, 0, lab + (0 if d["label"] else 12 * s), iw, title, face, C.WHITE, step)
        k.lines(p, 0, y + air, iw, note, k.font(25), C.TEXT_MED, 34 * s)
    return lab + (0 if d["label"] else 12 * s) + step * len(title) + (34 * len(note) * s + air if note else 0), draw


def _stack(k, items, make, w, h, zooms=_ZOOMS, air=20, keep=None):
    """Rows as large as they all fit; what doesn't fit even small is counted. Returns (rows, height),
    a row being (y, height, draw(p, x, y, w)). `keep(i)`: the higher, the longer it stays."""
    for z in zooms:
        kz = _Pen(k.s * z, w)
        rows = [make(kz, r, i, w) for i, r in enumerate(items)]
        if sum(r[0] for r in rows) <= h:
            break
    more, more_h = 0, 38 * k.s
    order = sorted(range(len(rows)), key=lambda i: (keep(i) if keep else 0, -i))      # first to go first
    left = set(range(len(rows)))
    while left and sum(rows[i][0] for i in left) + (more_h if more else 0) > h:
        left.discard(order[more])
        more += 1
    rows = [rows[i] for i in sorted(left)]
    if more:
        text = f"+{more} more"
        rows.append((more_h, lambda p, x, y, w: k.line(p, x, y, w, more_h, text, k.font(22), C.TEXT_MED)))
    gap = min(air * k.s, max(0.0, h - sum(r[0] for r in rows)) / max(1, len(rows) - 1)) if len(rows) > 1 else 0.0
    out, y = [], 0.0
    for rh, draw in rows:
        out.append((y, rh, draw))
        y += rh + gap
    return out, max(0.0, y - gap)


def _chunks(rows, x, y, w, k, n=3) -> list[_Part]:
    """Rows as at most `n` parts that arrive one after the other."""
    out, size = [], max(1, math.ceil(len(rows) / n))
    for i in range(0, len(rows), size):
        some = rows[i:i + size]
        top = some[0][0]

        def draw(p, some=some, top=top):
            for ry, _h, d in some:
                d(p, 0, ry - top, w)
        out.append(_Part(x, y + top, w, some[-1][0] + some[-1][1] - top, draw, 10 * k.s))
    return out


def _level(n) -> QColor:
    return QColor(C.RED) if n >= 3 else _amber() if n == 2 else QColor(C.PRI)


def _tick(p, cx, cy, r, col) -> None:
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(col), max(1.5, r * 0.3), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPolyline(QPolygonF([QPointF(cx - r, cy), QPointF(cx - r * 0.25, cy + r * 0.75), QPointF(cx + r, cy - r * 0.8)]))


def _sentence(k, text, w, h) -> list[_Part]:
    """What stands where the content would have been."""
    lines = k.wrap(text, k.font(36, _LIGHT), w, max(1, int(min(h, 200 * k.s) // (46 * k.s))))
    return [_Part(0, 0, w, 46 * k.s * len(lines), lambda p: k.lines(p, 0, 0, w, lines, k.font(36, _LIGHT), C.TEXT, 46 * k.s), 6 * k.s)]


def _opening(k, d, w, h):
    s, st = k.s, d["stats"]
    narrow = w < 1000 * s and len(st) > 2
    cols = 2 if narrow else max(1, len(st))
    cw = min(w / cols, 380 * s)
    nrows = math.ceil(len(st) / cols)
    rh = 138 * s
    if nrows * rh > h:
        nrows, st = 1, st[:cols]

    def stats(p, some, first):
        for i, r in enumerate(some, first):
            x, y = (i % cols - first % cols) * cw, (i // cols - first // cols) * rh
            iw = cw - 52 * s
            p.fillRect(QRectF(x, round(y), max(1, round(s)), 108 * s), with_alpha(C.PRI, 0.45))
            size, face, _ = _fit_lines(k, r["value"], (76, 60, 46, 34), iw, 1)
            k.line(p, x + 24 * s, y - 6 * s, iw, 82 * s, r["value"], face, C.WHITE)
            k.line(p, x + 24 * s, y + 78 * s, iw, 30 * s, r["label"], k.font(24), C.TEXT)
    if narrow:
        return [_Part(0, i * rh, w, rh, lambda p, i=i: stats(p, st[i * cols:(i + 1) * cols], i * cols), 8 * s) for i in range(nrows)]
    return [_Part(i * cw, 0, cw, rh, lambda p, i=i: stats(p, st[i:i + 1], i), 8 * s) for i in range(len(st))]


def _plain_row(kz, r, i, w):
    """An agenda entry without a clock time."""
    s = kz.s

    def draw(p, x, y, w):
        _dot(p, x + 9 * s, y + 21 * s, 4.5 * s, _level(r["level"]), diamond=r["level"] >= 3)
        tw = kz.line(p, x + 34 * s, y, w * 0.3, 42 * s, r["time"], kz.font(24), C.TEXT) if r["time"] else 0
        tx = x + 34 * s + (tw + 18 * s if tw else 0)
        used = kz.line(p, tx, y, x + w - tx, 42 * s, r["text"], kz.font(27), C.WHITE)
        rest = x + w - tx - used - 20 * s
        if r["place"] and rest > 90 * s:
            kz.line(p, tx + used + 20 * s, y, rest, 42 * s, r["place"], kz.font(23), C.TEXT_MED)
    return 46 * s, draw


def _agenda(k, d, w, h):
    s = k.s
    timed = sorted((r for r in d["items"] if r["at"] is not None), key=lambda r: (r["at"], r["to"] or 0))
    loose = [r for r in d["items"] if r["at"] is None]
    if not timed:
        rows, _ = _stack(k, loose, _plain_row, w, h)
        return _chunks(rows, 0, 0, w, k)
    lh, tail = 0.0, []
    if loose:
        room = min(h * 0.36, (44 + 46 * len(loose)) * s)
        rows, used = _stack(k, loose, _plain_row, w, room - 44 * s, (1.0,), 0)
        lh = 44 * s + used + 14 * s

        def draw(p):
            tw = k.line(p, 0, 0, w, 28 * s, "ANY TIME", k.font(20, mono=True, spacing=2.6), C.TEXT_MED)
            p.fillRect(QRectF(tw + 12 * s, round(14 * s), max(0.0, w - tw - 12 * s), max(1, round(s))), with_alpha(C.PRI, 0.20))
            for y, _h, row in rows:
                row(p, 0, 44 * s + y, w)
        tail = [_Part(0, 0, w, lh - 14 * s, draw, 8 * s)]
    parts, used = _timeline(k, timed, d["now"], w, h - lh)
    for t in tail:
        t.box.moveTop(round(used + 14 * s))
    return parts + tail


def _timeline(k, items, now, w, h):
    """Bars on a vertical time axis, each tied to its line of text. Text that would collide is moved apart; bars never are."""
    s, n = k.s, len(items)
    past = [now is not None and (r["to"] or r["at"] + 1) <= now and not r["now"] for r in items]
    two = next((z for z in (1.25, 1.1, 1.0) if n * 78 * s * z <= h), 0)          # two lines each when there is room
    kz = _Pen(s * (two or 1.0), w)
    z, rh = kz.s, (78 * kz.s if two else 42 * s)
    more = 0
    if n * rh > h:
        room = max(1, int((h - 36 * s) // rh))
        more = n - room
        order = sorted(range(n), key=lambda i: (not past[i], items[i]["now"], items[i]["level"], i if past[i] else -i))
        gone = set(order[:more])
        items, past = [r for i, r in enumerate(items) if i not in gone], [x for i, x in enumerate(past) if i not in gone]
        n = len(items)
    foot = 36 * s if more else 0.0
    marks = [r["at"] for r in items] + [r["to"] for r in items if r["to"] is not None] + ([now] if now is not None else [])
    lo, hi = math.floor(min(marks) / 60) * 60, math.ceil((max(marks) + 1) / 60) * 60
    if hi - lo < 180:
        hi = lo + 180
    tall = min(h - foot, max(n * rh * 1.5, 420 * s))
    top, axis_h = 20 * s, tall - 40 * s
    at = lambda m: top + axis_h * (m - lo) / (hi - lo)                          # noqa: E731
    step = next((m for m in (60, 120, 180, 240, 360) if axis_h * m / (hi - lo) >= 40 * s), 720)
    small, tface = k.font(20, mono=True), kz.font(27 if two else 24, mono=True)
    ax = k.width("00:00", small) + 20 * s
    lanes, ends = [], []
    for r in items:
        end = r["to"] if r["to"] is not None else r["at"] + 1
        free = next((i for i, e in enumerate(ends) if e <= r["at"]), len(ends) if len(ends) < 3 else 2)
        if free == len(ends):
            ends.append(end)
        ends[free] = max(ends[free], end)
        lanes.append(free)
    bx = lambda i: ax + (8 + 15 * lanes[i]) * s                                 # noqa: E731
    tx = ax + (8 + 15 * len(ends) + 52) * s
    mid = 21 * z if two else rh / 2                                              # the first line's centre within a row
    ys = [at(r["at"]) + min(12 * s, (at(r["to"]) - at(r["at"])) / 2 if r["to"] else 0) - mid for r in items]
    ideal = [y + mid for y in ys]
    for i in range(n):
        ys[i] = max(ys[i], ys[i - 1] + rh if i else 0.0)
    for i in reversed(range(n)):
        ys[i] = min(ys[i], ys[i + 1] - rh if i < n - 1 else tall - rh)

    def axis(p):
        y0, y1 = at(lo), at(hi)
        cut = at(now) if now is not None else y0
        p.fillRect(QRectF(round(ax), y0, max(1, round(s)), max(0, cut - y0)), with_alpha(C.PRI, 0.22))
        p.fillRect(QRectF(round(ax), cut, max(1, round(s)), y1 - cut), with_alpha(C.PRI, 0.55))
        for m in range(lo, hi + 1, step):
            y = at(m)
            p.fillRect(QRectF(round(ax - 6 * s), round(y), round(6 * s), max(1, round(s))), with_alpha(C.PRI, 0.5))
            if now is None or abs(y - at(now)) > 25 * s:
                k.line(p, 0, y - 13 * s, ax - 14 * s, 26 * s, f"{m // 60 % 24:02d}:00", small, C.TEXT_DIM, "r")
        for i, r in enumerate(items):
            col = _level(r["level"])
            hot = r["now"] or not past[i]
            y, x = at(r["at"]), bx(i)
            if r["to"] is not None and at(r["to"]) - y > 9 * s:
                p.fillRect(QRectF(round(x), round(y) + 1, round(8 * s), round(at(r["to"]) - y) - 2), with_alpha(col, 0.95 if r["now"] else 0.7 if hot else 0.25))
            else:
                _dot(p, x + 4 * s, y, 4.5 * s, col if hot else blend(col, 0.35), diamond=r["level"] >= 3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(with_alpha(col, 0.5 if hot else 0.2), max(1.0, s)))
            a, b, ty = x + 11 * s, tx - 14 * s, ys[i] + mid
            turn = ax + (8 + 15 * len(ends)) * s
            p.drawPolyline(QPolygonF([QPointF(a, ideal[i]), QPointF(turn, ideal[i]), QPointF(b - 12 * s, ty), QPointF(b, ty)]))
        if now is not None:
            y = at(now)
            k.line(p, 0, y - 14 * s, ax - 14 * s, 28 * s, f"{now // 60 % 24:02d}:{now % 60:02d}", k.font(20, _MEDIUM, mono=True), C.WHITE, "r")
            p.fillRect(QRectF(round(ax - 9 * s), round(y - s), round((17 + 15 * len(ends)) * s), max(2, round(2 * s))), QColor(C.WHITE))

    tcol = max(k.width(r["time"], tface) for r in items) + 26 * z

    def row(r, old):
        def draw(p, x, y, w):
            col, white = _level(r["level"]), blend(C.TEXT_MED, 0.8) if old else C.WHITE
            if r["now"]:
                g = QLinearGradient(x, 0, x + w * 0.8, 0)
                g.setColorAt(0, with_alpha(col, 0.20))
                g.setColorAt(1, with_alpha(col, 0.0))
                p.fillRect(QRectF(x - 10 * s, y + (0 if two else 1 * s), w * 0.8, rh - (6 * z if two else 2 * s)), g)
            lh = 42 * z if two else rh
            tcolour = C.TEXT_DIM if old else blend(col, 0.8, C.WHITE) if r["level"] > 1 or r["now"] else C.TEXT
            kz.line(p, x, y, tcol, lh, r["time"], tface, tcolour)
            used = kz.line(p, x + tcol, y, w - tcol, lh, r["text"], kz.font(31 if two else 27, _MEDIUM if r["now"] else QFont.Weight.Normal), white)
            until = f"until {r['end']}" if r["to"] is not None else ""
            dim = C.TEXT_DIM if old else C.TEXT_MED
            if two:
                kz.line(p, x + tcol, y + 39 * z, w - tcol, 30 * z, " · ".join(t for t in (r["place"], until) if t), kz.font(22), dim)
            elif r["place"] and w - tcol - used > 110 * s:
                kz.line(p, x + tcol + used + 18 * s, y, w - tcol - used - 18 * s, lh, r["place"], kz.font(22), dim)
        return draw
    parts = [_Part(0, 0, tx - 12 * s, tall, axis, 6 * s)]
    rows = [(ys[i], rh, row(r, past[i])) for i, r in enumerate(items)]
    if more:
        rows.append((tall, 34 * s, lambda p, x, y, w: k.line(p, x, y, w, 34 * s, f"+{more} more", k.font(22), C.TEXT_MED)))
    return parts + _chunks(rows, tx, 0, w - tx, k, 2), tall + foot


def _weather(k, d, w, h):
    s, n, hours = k.s, d["now"], d["hours"]
    hours = hours if sum(r["temp"] is not None or r["rain"] is not None for r in hours) > 1 else []
    wide = w >= 1050 * s or h < 520 * s and w >= 860 * s
    lw = (330 * s if w >= 1050 * s else 250 * s) if wide and hours else w
    big = 150 if h >= 380 * s else 104
    if n["temp"] is not None:                                                      # "−18°" is much wider than "7°"
        big = _fit_lines(k, _deg(n["temp"]), [z for z in (150, 128, 104, 88, 72) if z <= big], lw - 12 * s, 1)[0]
    range_ = "  ".join(t for t in (f"High {_deg(d['high'])}" if d["high"] is not None else "",
                                   f"Low {_deg(d['low'])}" if d["low"] is not None else "") if t)
    text = d["text"] if d["text"] != d["title"] else ""
    stacked = bool(hours) and not wide
    tx = 0.0 if not stacked or n["temp"] is None else k.width(_deg(n["temp"]), k.font(big, _LIGHT)) + 36 * s
    words = n["words"][:1].upper() + n["words"][1:]
    room = (h if not stacked else h * 0.45) - (0 if stacked or n["temp"] is None else big * s)
    lines = []                # (text, face, colour name, step)
    for t, size, col, cap in ((words, 32, "WHITE", 2), (range_, 25, "TEXT_MED", 1), (text, 27, "TEXT", 3)):
        left = int((room - sum(x[3] for x in lines)) // (size * 1.32 * s))
        for i, t in enumerate(k.wrap(t, k.font(size), lw - tx - 20 * s, min(cap, left)) if left > 0 else []):
            lines.append((t, k.font(size), col, size * 1.32 * s))
            if i == 0 and t and size == 27 and len(lines) > 1 and room - sum(x[3] for x in lines) > 20 * s:
                lines.insert(-1, ("", k.font(size), col, 16 * s))
    used = sum(x[3] for x in lines)
    fig = big * 0.92 * s if n["temp"] is not None else 0.0
    left_h = max(fig, used + 8 * s) if stacked else min(h, fig + used + 10 * s)

    def now(p):
        if n["temp"] is not None:
            face = k.font(big, _LIGHT)
            p.setFont(face[0])
            p.setPen(QColor(C.WHITE))
            p.drawText(QPointF(-face[1].leftBearing(_deg(n["temp"])[0]), 0.80 * big * s), _deg(n["temp"]))
        y = (left_h - used) / 2 if stacked else fig + 10 * s
        for t, face, col, step in lines:
            k.line(p, tx, y, lw - tx, step, t, face, getattr(C, col))
            y += step
    parts = [_Part(0, 0, lw, left_h, now, 8 * s)] if fig or lines else []
    if hours:
        x, y = (lw + 36 * s if parts else 0, 0) if wide else (0, left_h + 20 * s if parts else 0)
        ch = min(h - y, 560 * s)
        parts += _chart(k, hours, n["t"], x, y, w - x, ch)
        if wide and parts[0].box.height() < ch:                                   # beside the middle of its chart
            if len(parts) > 1 and parts[0].box.x() == 0 and x:
                parts[0].box.moveTop(round((ch - left_h) * 0.3))
    return parts


def _chart(k, hours, now_t, x0, y0, w, h):
    """Temperature as a line, the chance of rain as bars under it, on one row of hours."""
    s, n = k.s, len(hours)
    temps = [r["temp"] for r in hours if r["temp"] is not None]
    rains = any(r["rain"] for r in hours)
    foot, small, face = 36 * s, k.font(20, mono=True), k.font(25)
    rain_h = (h - foot) * (0.34 if temps else 0.9) if rains else 0.0
    head = 34 * s                                                                  # room for the figures on the bars
    base = h - foot
    t0, t1 = 44 * s, base - rain_h - (26 * s if rains else 14 * s)
    cw = w / n
    cx = lambda i: cw * (i + 0.5)                                                # noqa: E731
    lo, hi = (min(temps), max(temps)) if temps else (0, 1)
    if hi - lo < 4:                                                                # a one-degree wobble is not a cliff
        lo, hi = (lo + hi) / 2 - 2, (lo + hi) / 2 + 2
    ty = lambda t: t1 - (t1 - t0) * (t - lo) / (hi - lo)                         # noqa: E731
    pts = [(cx(i), ty(r["temp"]), r["temp"]) for i, r in enumerate(hours) if r["temp"] is not None]
    here = next((i for i, r in enumerate(hours) if now_t and r["t"][:2] == now_t[:2]), 0)
    every = max(1, math.ceil(k.width("00:00", small) * 1.25 / cw))
    nx = cx(here)

    def back(p):
        p.fillRect(QRectF(0, round(base), w, max(1, round(s))), with_alpha(C.PRI, 0.35))
        for i, r in enumerate(hours):
            if i % every == here % every and i != here and abs(cx(i) - nx) > every * cw * 0.9 and r["t"]:
                tw = k.width(r["t"], small)
                k.line(p, min(max(0, cx(i) - tw / 2), w - tw - 1), base + 6 * s, tw + 1, 28 * s, r["t"], small, C.TEXT_MED)
        p.setPen(QPen(with_alpha(C.WHITE, 0.5), max(1.0, s), Qt.PenStyle.DashLine))
        p.drawLine(QPointF(round(nx) + 0.5, 0), QPointF(round(nx) + 0.5, base))
        tw = k.width("Now", k.font(22))
        k.line(p, max(0, nx - tw / 2), base + 6 * s, tw + 2, 28 * s, "Now", k.font(22), C.WHITE)
        if rains:
            peak = max(r["rain"] or 0 for r in hours)
            fig = k.width("100%", k.font(22)) + 8 * s
            last = -1e9
            for i, r in enumerate(hours):
                v = r["rain"] or 0
                bh, bw = (rain_h - head) * v / 100, max(2, round(cw * 0.62))
                g = QLinearGradient(0, base - bh, 0, base)
                g.setColorAt(0, with_alpha(C.PRI, 0.30 + 0.45 * v / 100))
                g.setColorAt(1, with_alpha(C.PRI, 0.12))
                p.fillRect(QRectF(round(cx(i) - bw / 2), base - bh, bw, bh), g)
                p.fillRect(QRectF(round(cx(i) - bw / 2), round(base - bh), bw, max(1, round(2 * s))), with_alpha(C.PRI, 0.9 if v else 0.0))
                first_peak = v == peak and not any((q["rain"] or 0) == peak for q in hours[:i])
                clear = all((q["rain"] or 0) != peak or abs(cx(j) - cx(i)) >= fig for j, q in enumerate(hours)) or first_peak
                if first_peak or v >= 30 and clear and cx(i) - last >= fig and cw * 1.6 > fig:
                    last = cx(i)
                    k.line(p, min(max(0, cx(i) - fig / 2), w - fig), base - bh - 30 * s, fig, 28 * s, f"{v:.0f}%", k.font(22), C.TEXT, "c")

    def line(p):
        if len(pts) < 2:
            return
        path = QPainterPath(QPointF(*pts[0][:2]))
        rise = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(pts, pts[1:])]
        # Harmonic mean of the slopes on both sides: smooth, yet never higher or lower than the figures themselves.
        lean = [rise[0], *(2 * a * b / (a + b) if a * b > 0 else 0.0 for a, b in zip(rise, rise[1:])), rise[-1]]
        for a, b, m, n in zip(pts, pts[1:], lean, lean[1:]):
            d = (b[0] - a[0]) / 3
            path.cubicTo(QPointF(a[0] + d, a[1] + m * d), QPointF(b[0] - d, b[1] - n * d), QPointF(b[0], b[1]))
        under = QPainterPath(path)
        under.lineTo(pts[-1][0], t1 + 14 * s)
        under.lineTo(pts[0][0], t1 + 14 * s)
        g = QLinearGradient(0, t0, 0, t1 + 14 * s)
        g.setColorAt(0, with_alpha(C.PRI, 0.18))
        g.setColorAt(1, with_alpha(C.PRI, 0.0))
        p.fillPath(under, g)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(C.PRI), max(2.0, 3.5 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
        told: list[float] = []
        top, low = max(pts, key=lambda q: q[2]), min(pts, key=lambda q: q[2])
        for q in (pts[0], top, low, pts[-1]):
            tw = k.width(_deg(q[2]), face) + 6 * s
            if any(abs(q[0] - o) < tw * 1.8 for o in told):
                continue
            told.append(q[0])
            _dot(p, q[0], q[1], 5 * s, C.WHITE)
            left = q[0] + 8 * s if abs(q[0] - nx) < tw / 2 and q[0] + tw + 8 * s < w else q[0] - tw / 2     # beside the "now" line
            k.line(p, min(max(0, left), w - tw), q[1] - 43 * s, tw, 32 * s, _deg(q[2]), face, C.WHITE, "c")
    bottom = _Part(x0, y0, w, h, back, 8 * s)
    if not temps:
        return [bottom]
    if rains and rain_h - head > 40 * s:
        inner, title = back, "CHANCE OF RAIN"

        def back_titled(p):
            inner(p)
            caps = k.font(20, mono=True, spacing=2.6)
            if k.width(title, caps) < w * 0.45 and all(
                    (r["rain"] or 0) < 45 for i, r in enumerate(hours) if cx(i) - cw / 2 < k.width(title, caps) + 34 * s + max(0, nx)):
                k.line(p, nx + 14 * s, base - rain_h - 4 * s, w * 0.45, 26 * s, title, caps, C.TEXT_MED)
        bottom.draw = back_titled
    return [bottom, _Part(x0, y0, w, t1 + 20 * s, line, 12 * s)]


def _list(k, d, w, h):
    def make(kz, r, i, w):
        s = kz.s
        tcol = min(w * 0.3, kz.width(r["time"], kz.font(26, mono=True)) + 26 * s) if r["time"] else 0
        iw = w - 46 * s - tcol
        lines, note = kz.wrap(r["text"], kz.font(32), iw, 2), kz.wrap(r["note"], kz.font(23), iw, 2 if s > k.s else 1)
        rh = (41 * len(lines) + 31 * len(note) + 14) * s

        def draw(p, x, y, w):
            col = _level(r["level"])
            if r["done"]:
                _tick(p, x + 12 * s, y + 21 * s, 9 * s, blend(C.GREEN, 0.7))
            else:
                _dot(p, x + 12 * s, y + 21 * s, 6 * s, col, diamond=r["level"] >= 3)
            yy = kz.lines(p, x + 46 * s, y, iw, lines, kz.font(32), blend(C.TEXT_MED, 0.85) if r["done"] else C.WHITE, 41 * s)
            kz.lines(p, x + 46 * s, yy, iw, note, kz.font(23), C.TEXT_DIM if r["done"] else C.TEXT_MED, 31 * s)
            if tcol:
                kz.line(p, x + w - tcol, y, tcol, 41 * s, r["time"], kz.font(26, mono=True),
                        C.TEXT_DIM if r["done"] else blend(col, 0.8, C.WHITE) if r["level"] > 1 else C.TEXT, "r")
        return rh, draw
    rows, _ = _stack(k, d["items"], make, w, h, air=26, keep=lambda i: d["items"][i]["level"] - 9 * d["items"][i]["done"])
    return _chunks(rows, 0, 0, w, k)


def _mission(k, d, w, h):
    s, parts, y = k.s, [], 0.0
    if d["total"]:
        done, total = min(d["done"] or 0, d["total"]), d["total"]
        flat = h < 330 * s
        nface = k.font(56 if flat else 104, _LIGHT)
        num, of = f"{done:.0f}", f"of {total:.0f} done"
        nh = (62 if flat else 100) * s

        def draw(p):
            nw = k.line(p, 0, -4 * s, w * 0.4, nh, num, nface, C.WHITE)
            mid = nh / 2 + nface[1].capHeight() / 2 - 4 * s                         # both on the number's baseline
            f = k.font(30)
            by = mid - 20 * s - (f[1].ascent() - f[1].descent()) / 2
            used = k.line(p, nw + 18 * s, by, w * 0.5 - nw - 18 * s, 40 * s, of, f, C.TEXT)
            k.line(p, nw + used + 50 * s, by, w - nw - used - 50 * s, 40 * s, d["left"], f, _tone(d["tone"]) or C.TEXT, "r")
            _cells(p, 0, nh + 10 * s, w, 12 * s, 1.6 * s, done / total, C.PRI)
        parts.append(_Part(0, 0, w, nh + 24 * s, draw, 8 * s))
        y = nh + (38 if flat else 56) * s
    elif d["left"]:
        parts.append(_Part(0, 0, w, 44 * s, lambda p: k.line(p, 0, 0, w, 44 * s, d["left"], k.font(30), _tone(d["tone"]) or C.TEXT), 6 * s))
        y = 60 * s

    def make(kz, r, i, w):
        z = kz.s
        lines = kz.wrap(r["text"], kz.font(29), w * 0.66 - 46 * z, 2 if z > k.s else 1)
        rh = (38 * len(lines) + 12) * z

        def draw(p, x, y, w):
            cy, st, live = y + 19 * z, r["status"].lower(), r["status"].lower() == "active"
            if st == "done":
                _tick(p, x + 12 * z, cy, 9 * z, blend(C.GREEN, 0.7))
            elif live:
                _dot(p, x + 12 * z, cy, 6 * z, C.PRI)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(with_alpha(C.PRI, 0.55), max(1.2, 1.8 * z)))
                p.drawEllipse(QPointF(x + 12 * z, cy), 7 * z, 7 * z)
            kz.lines(p, x + 46 * z, y, w * 0.66 - 46 * z, lines, kz.font(29),
                     blend(C.TEXT_MED, 0.85) if st == "done" else C.WHITE if live else blend(C.WHITE, 0.82), 38 * z)
            who = {"you": "You", "jarvis": "Jarvis"}.get(r["who"].lower(), r["who"])
            kz.line(p, x + w * 0.69, y, w * 0.14, 38 * z, who, kz.font(24), C.TEXT if who == "You" and st != "done" else C.TEXT_MED)
            kz.line(p, x + w * 0.84, y, w * 0.16, 38 * z, r["due"], kz.font(24), C.TEXT_DIM if st == "done" else _level(r["level"]) if r["level"] > 1 else C.TEXT_MED, "r")
        return rh, draw
    rank = {"active": 2, "done": 0}
    rows, _ = _stack(k, d["items"], make, w, h - y, keep=lambda i: rank.get(d["items"][i]["status"].lower(), 1))
    return parts + _chunks(rows, 0, y, w, k)


def _papers(k, d, w, h):
    first = d["first"]

    def make(kz, r, i, w):
        s, lit, dim = kz.s, first == i, first >= 0 and first != i
        iw = min(w - 84 * s, 1500 * s)
        size, step = (34, 44) if lit else (29, 38)
        title = kz.wrap(r["title"], kz.font(size), iw, 3 if lit else 2)
        auth = kz.wrap(r["authors"], kz.font(22), iw, 1)
        why = [] if dim else kz.wrap(r["why"], kz.font(26), iw, 3 if lit else 2)
        rh = (step * len(title) + 32 * len(auth) + (35 * len(why) + 6 if why else 0) + 24) * s

        def draw(p, x, y, w):
            if lit:
                p.fillRect(QRectF(round(x), round(y + 4 * s), max(2, round(4 * s)), rh - 32 * s), QColor(C.PRI))
            kz.line(p, x + 22 * s, y, 50 * s, step * s, str(i + 1), kz.font(size + 6, _LIGHT), C.PRI if lit or not dim else C.TEXT_DIM)
            yy = kz.lines(p, x + 84 * s, y, iw, title, kz.font(size), blend(C.TEXT_MED, 0.9) if dim else C.WHITE, step * s)
            yy = kz.lines(p, x + 84 * s, yy, iw, auth, kz.font(22), C.TEXT_DIM if dim else C.TEXT_MED, 32 * s)
            kz.lines(p, x + 84 * s, yy + 6 * s, iw, why, kz.font(26), C.TEXT, 35 * s)
        return rh, draw
    rows, _ = _stack(k, d["items"], make, w, h, (1.2, 1.08, 1.0, 0.88), 26, keep=lambda i: i == first)
    return _chunks(rows, 0, 0, w, k, 4)


def _moves(k, d, w, h):
    s, items, parts = k.s, d["items"], []
    notes = []
    for t in d["lines"]:
        notes += [(j == 0, x) for j, x in enumerate(k.wrap(t, k.font(26), w - 34 * s, 2))]
    keep = min(len(notes), int(h * (0.4 if items else 1.0) // (37 * s)))
    while keep and keep < len(notes) and not notes[keep][0]:                     # never half a remark
        keep -= 1
    notes = notes[:keep]
    nh = 37 * s * len(notes) + 26 * s if notes else 0.0
    vals = [r["change"] for r in items if r["change"] is not None]
    lo, hi = min([0.0, *vals]), max([0.0, *vals])
    y = 0.0
    if items:
        def pct(v):
            return "" if v is None else f"{v:+.1f}%".replace("-", "−") if abs(v) < 1000 else f"{v:+,.0f}%".replace("-", "−")

        def make(kz, r, i, w):
            z, two = kz.s, any(q["text"] for q in items)
            nf, vf = kz.font(30), kz.font(28, mono=True)
            name_w = min(w * 0.40, max([kz.width(q["name"], nf) for q in items]
                                       + [kz.width(q["text"], kz.font(22)) for q in items])) + 30 * z
            lab = max(kz.width(pct(q["change"]), vf if q["change"] is not None else kz.font(22)) for q in items) + 16 * z
            rh = (76 if two else 54) * z

            def draw(p, x, y, w):
                mid = y + (19 if not r["text"] and not two else 32 if two else 19) * z
                kz.line(p, x, y if r["text"] or not two else mid - 19 * z, name_w - 26 * z, 38 * z, r["name"], nf, C.WHITE)
                kz.line(p, x, y + 36 * z, name_w - 26 * z, 29 * z, r["text"], kz.font(22), C.TEXT_MED)
                a, b = x + name_w + (lab if lo < 0 else 0), x + w - (lab if hi > 0 or lo == hi or None in [q["change"] for q in items] else 0)
                zero = a + (b - a) * (-lo / (hi - lo) if hi > lo else 0)
                p.fillRect(QRectF(round(zero), y - 6 * z, max(1, round(z)), rh), with_alpha(C.PRI, 0.45))
                v = r["change"]
                if v is None:
                    kz.line(p, zero + 14 * z, mid - 19 * z, lab, 38 * z, pct(v), kz.font(22), C.TEXT_DIM)
                    return
                col = QColor(C.GREEN if v > 0 else C.RED if v < 0 else C.TEXT_MED)
                end = zero + (b - a) * v / (hi - lo) if hi > lo else zero
                left, wide = min(zero, end), max(2 * z, abs(end - zero))
                g = QLinearGradient(zero, 0, end if abs(end - zero) > 1 else zero + 1, 0)
                g.setColorAt(0, with_alpha(col, 0.25))
                g.setColorAt(1, with_alpha(col, 0.85))
                p.fillRect(QRectF(left, round(mid - 11 * z), wide, round(22 * z)), g)
                if v < 0:
                    kz.line(p, end - lab, mid - 19 * z, lab - 12 * z, 38 * z, pct(v), vf, blend(col, 0.75, C.WHITE), "r")
                else:
                    kz.line(p, end + 12 * z, mid - 19 * z, lab - 12 * z, 38 * z, pct(v), vf, blend(col, 0.75, C.WHITE) if v else C.TEXT)
            return rh, draw
        # No air between rows: the zero line runs through all of them.
        rows, y = _stack(k, items, make, w, h - nh, air=0, keep=lambda i: abs(items[i]["change"] or 0))
        parts = _chunks(rows, 0, 0, w, k)
    if notes:
        def draw(p):
            for j, (start, t) in enumerate(notes):
                if start:
                    _dot(p, 8 * s, (37 * j + 18) * s, 4 * s, C.PRI)
                k.line(p, 34 * s, 37 * j * s, w - 34 * s, 37 * s, t, k.font(26), C.TEXT)
        parts.append(_Part(0, y + (26 * s if items else 0), w, 37 * s * len(notes), draw, 8 * s))
    return parts


_BODY = {"opening": _opening, "agenda": _agenda, "weather": _weather, "list": _list, "mission": _mission, "papers": _papers,
         "moves": _moves}


def _scale(w, h, scale) -> float:
    """Type follows the monitor, but a small or narrow area gets smaller type rather than fewer words."""
    return max(0.2, min(scale, w / 720, h / 520))


def _lay(d, w, h, s) -> list[_Part]:
    """The parts of any scene but a picture, in an area `w` by `h` with the progress marks already taken off."""
    k, kind = _Pen(s, w), d["kind"]
    if kind == "message":
        return _message(k, d, w, h)
    if kind == "mission" and d["goal"]:
        d = dict(d, title=d["title"] or d["goal"], note=d["note"] or (d["goal"] if d["title"] and d["title"] != d["goal"] else ""))
    empty = kind != "opening" and not (d.get("items") or d.get("hours") or d.get("lines") or d.get("total")
                                       or kind == "weather" and (d["now"]["temp"] is not None or d["now"]["words"] or d["text"]))
    hh, head = _header(k, d, w, h, (108, 96, 84, 72, 58) if kind == "opening" and h > 560 * s else (72, 58, 50) if kind == "opening" else (58, 50, 44))
    gap = (64 if kind == "opening" else 40) * s if h > 600 * s else 24 * s
    top = hh + gap if hh else 0.0
    room = h - top
    if empty and kind in EMPTY:
        body = _sentence(k, EMPTY[kind], w, room)
    elif empty and kind == "mission":
        body = []
    else:
        body = _BODY[kind](k, d, w, room)
    used = max((b.box.bottom() for b in body), default=-gap) + top
    drop = round(min(max(0.0, h - used) * (0.42 if kind == "opening" else 0.30), 200 * s))
    for b in body:
        b.box.translate(0, round(top) + drop)
    return ([_Part(0, drop, w, hh, head, 8 * s)] if hh else []) + body


def _message(k, d, w, h):
    s = k.s
    text = d["text"] or (d["title"] and " ") or d["note"] or EMPTY["message"]
    if text == d["note"]:
        d = dict(d, note="")
    hh, head = _header(k, dict(d, title=d["title"] if text.strip() else ""), w, h, note=False)
    text = text.strip() or d["title"]
    iw = min(w - 20 * s, 1500 * s)
    note = k.wrap(d["note"], k.font(25), iw, 2)
    top, nh = hh + (24 * s if hh else 0), 34 * s * len(note) + 22 * s if note else 0.0
    sizes = (46, 40, 34, 28) if d["title"] and d["text"] else (64, 54, 46, 38, 30)
    for size in sizes:
        face = k.font(size, _LIGHT)
        fits = max(1, int((h - top - nh) // (size * 1.3 * s)))
        lines = _even(k, text, face, iw, fits)
        if len(k.wrap(text, face, iw, fits + 1)) <= min(fits, 5 if size > sizes[-1] else 99):
            break
    step = size * 1.3 * s
    drop = max(0.0, h - top - step * len(lines) - nh) * 0.42
    out = [_Part(0, drop, w, hh, head, 8 * s)] if hh else []
    out.append(_Part(0, drop + top, w, step * len(lines), lambda p: k.lines(p, 0, 0, iw, lines, face, C.WHITE, step), 8 * s))
    if note:
        out.append(_Part(0, drop + top + step * len(lines) + 22 * s, w, 34 * s * len(note),
                         lambda p: k.lines(p, 0, 0, iw, note, k.font(25), C.TEXT_MED, 34 * s), 6 * s))
    return out


# ── pictures ─────────────────────────────────────────────────────────────────

class _Picture:
    """One picture: its size at once, its pixels a little later (`image`), or a sentence saying why not (`error`)."""

    def __init__(self, src):
        self.src, self.image, self.error, self.size = src, None, "", None
        self.want: QSize | None = None
        self.fresh = False                    # something arrived that the stage has not taken yet
        self.thread: threading.Thread | None = None
        try:
            if not src:
                self.error = EMPTY["image"]
            elif isinstance(src, str) and not os.path.isfile(src):
                self.error = "That picture isn't there any more."
            else:
                r, _keep = self._reader()
                size = r.size()
                if bytes(r.format()).lower() not in FORMATS or not size.isValid() or size.isEmpty():
                    self.error = "That picture couldn't be read."
                elif size.width() * size.height() > MAX_PIXELS:
                    self.error = "That picture is too large to show."
                else:
                    self.turned = bool(r.transformation() & QImageIOHandler.Transformation.TransformationRotate90)
                    self.size = size.transposed() if self.turned else size
        except (OSError, ValueError, TypeError):
            self.error = "That picture couldn't be read."

    def _reader(self):
        buf = None
        if isinstance(self.src, bytes):
            buf = QBuffer()
            buf.setData(QByteArray(self.src))
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            r = QImageReader(buf)
        else:
            r = QImageReader(self.src)
        r.setDecideFormatFromContent(True)
        r.setAutoTransform(True)
        return r, buf                         # the reader does not keep its buffer alive

    def load(self, size: QSize) -> None:
        """Ask for the pixels at `size`; `fresh` says when they are there."""
        if self.error or self.want == size:
            return
        self.want = QSize(size)
        if self.thread is None or not self.thread.is_alive():
            # Not a daemon: Python waits for it at the end, and Qt must not be taken down while it reads a picture.
            self.thread = threading.Thread(target=self._work, name="picture")
            self.thread.start()

    def _work(self) -> None:
        done = None
        while done != self.want:              # the area may have changed meanwhile
            done = QSize(self.want)
            try:
                img = self._read(done)
            except Exception:                 # noqa: BLE001 - whatever is wrong with a picture, the show goes on
                img = None
            if img is None or img.isNull():
                self.error = "That picture couldn't be read."
                break
            self.image = img
        self.fresh = True

    def _read(self, size: QSize) -> QImage:
        r, _keep = self._reader()
        if size.width() < self.size.width():  # a JPEG is far quicker to read small than to read and shrink
            r.setScaledSize(size.transposed() if self.turned else size)
        img = r.read()
        if img.isNull():
            return img
        if img.size() != size:
            img = img.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if not img.hasAlphaChannel():
            return img.convertToFormat(QImage.Format.Format_RGB32)
        return _on_mat(img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))

    @property
    def busy(self) -> bool:
        return self.fresh or self.thread is not None and self.thread.is_alive()


def _on_mat(img: QImage) -> QImage:
    """A see-through picture on plain paper: light under dark ink, dark under light ink."""
    small = img.scaled(48, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    ink = light = 0.0
    for y in range(48):
        for x in range(48):
            c = small.pixelColor(x, y)
            ink += c.alphaF()
            light += c.alphaF() * c.lightnessF()
    out = QImage(img.size(), QImage.Format.Format_RGB32)
    out.fill(QColor("#e9eef1") if ink and light / ink < 0.55 else QColor("#0a141b"))
    p = QPainter(out)
    p.drawImage(0, 0, img)
    p.end()
    return out


def _lay_image(d, pic: _Picture, w, h, s) -> tuple[list[_Part], QRectF]:
    """A line of title, note and credit, and the picture under it as large as it goes. The picture's part is the last."""
    k = _Pen(s, w)
    title, note, credit = d["title"] or d["label"], d["note"], d["credit"]
    iw = w - 64 * s
    tf, nf = k.font(36, _LIGHT), k.font(22)
    cw = k.width(credit, nf)
    one = k.width(title, tf) + (cw + 40 * s if credit else 0) <= iw and cw < iw * 0.6
    room = iw - (cw + 40 * s if credit else 0) if one else iw
    tw = min(room, k.width(title, tf))
    beside = bool(note) and room - tw > max(160 * s, k.width(note, nf) * 0.6 + 30 * s)
    rows = [] if one or not credit else k.wrap(credit, nf, w, 2)
    under = [x for x in ([] if beside or not note else k.wrap(note, nf, w, 1))]
    first = bool(title or one and credit or beside)
    strip = max(46 * s, (52 * s if first else 0) + 31 * s * len(under + rows))    # always room for the close mark

    def draw(p):
        k.line(p, 0, 0, room, 46 * s, title, tf, C.WHITE)
        drop = (tf[1].ascent() - tf[1].descent() - nf[1].ascent() + nf[1].descent()) / 2       # onto the title's baseline
        if beside:
            k.line(p, tw + (24 * s if title else 0), drop, room - tw - 24 * s, 46 * s, note, nf, C.TEXT_MED)
        if one:
            k.line(p, iw - cw - 1, drop if title else 0, cw + 1, 46 * s, credit, nf, C.TEXT_MED, "r")
        y = 52 * s if first else 0.0
        y = k.lines(p, 0, y, w if first else iw, under, nf, C.TEXT_MED, 31 * s)
        k.lines(p, 0, y, w if first else iw, rows, nf, C.TEXT_MED, 31 * s)
    parts = [_Part(0, 0, w, strip, draw, 6 * s)] if title or note or credit else []
    top = strip + 12 * s
    if pic.error:
        text = _sentence(k, pic.error, w, h - top)
        for t in text:
            t.box.translate(0, top + max(0, h - top - t.box.height()) * 0.42)
        return parts + text, QRectF()
    edge = max(1, round(s))
    fw, fh = w - 2 * edge, h - top - 2 * edge
    pw, ph = pic.size.width(), pic.size.height()
    zoom = min(fw / pw, fh / ph, MAX_ZOOM)
    pw, ph = max(1, round(pw * zoom)), max(1, round(ph * zoom))
    box = QRectF((w - pw) / 2 - edge, top + (fh - ph) / 2, pw + 2 * edge, ph + 2 * edge)

    def show(p):
        p.fillRect(QRectF(0, 0, pw + 2 * edge, ph + 2 * edge), blend(C.PRI, 0.45))
        if pic.image is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF(edge, edge, pw, ph), pic.image)
    part = _Part(box.x(), box.y(), box.width(), box.height(), show)
    part.wait = pic.image is None
    return parts + [part], QRectF(0, 0, pw, ph)


# ── the stage ────────────────────────────────────────────────────────────────

class _View:
    """One scene on the stage, arriving, up or leaving."""

    def __init__(self, key, scene):
        self.key, self.scene = key, scene
        self.parts: list[_Part] = []
        self.pic = _Picture(scene["image"]) if scene["kind"] == "image" else None
        self.photo = QRectF()                 # the picture's size on screen
        self.out, self.t, self.moving = False, 0.0, False
        self.goal = (1.0, 0.0)


class Stage:
    def __init__(self, reduced: bool = False):
        self.reduced = bool(reduced)
        self._area, self._ask, self._s = QRectF(), 1.0, 1.0
        self._views: list[_View] = []         # the last one is the scene; those before it are leaving
        self._index, self._count = 0, 1
        self._chrome = 0.0                    # how visible the marks and the cross are
        self._lit = ""
        self._dpr = 1.0
        self._region = QRegion()
        self._palette = self._colours()

    # ── what is up ──

    def set_area(self, area: QRectF, scale: float) -> None:
        area, scale = QRectF(area), max(0.2, float(scale))
        if (area, scale) == (self._area, self._ask):
            return
        self._mark_all()
        self._area, self._ask = area, scale
        self._s = _scale(area.width(), area.height(), scale)
        self._views = [v for v in self._views if not v.out]      # no fading out in a place that is gone
        for v in self._views:
            self._layout(v)
        self._mark_all()

    def set_scene(self, scene: dict | None, index: int = 0, count: int = 1, forward: bool = True) -> None:
        self._mark_chrome()
        cur, way = self._current(), 1.0 if forward else -1.0
        if not isinstance(scene, dict):
            if cur:
                self._aim(cur, True, way)
            self._mark_chrome()
            return
        marks = self._count > 1
        self._count = int(_num(count, 1, 99) or 1)
        self._index = int(_num(index, 0, self._count - 1) or 0)
        d = _clean(scene)
        key = d["id"] or f"#{self._index} {d['kind']}"
        if marks != (self._count > 1):                             # the foot is there or not: more or less room
            for v in self._views:
                self._mark_view(v)
                self._layout(v)
                self._mark_view(v)
        view = next((v for v in self._views if v.key == key), None)
        if view is None:
            view = _View(key, d)
            self._layout(view)
            if cur:
                self._aim(cur, True, way)
            self._views.append(view)
            self._aim(view, False, way, OVERLAP_S if cur else 0.0)
        else:
            if view.scene != d:
                self._mark_view(view)
                if d["kind"] != "image":
                    view.pic = None
                elif view.pic is None or view.pic.src != d["image"]:
                    view.pic = _Picture(d["image"])
                view.scene = d
                self._layout(view)
                self._mark_view(view)
            if view.out:                                           # called back while it was leaving
                if cur:
                    self._aim(cur, True, way)
                self._views.remove(view)
                self._views.append(view)
                self._aim(view, False, way)
        for v in self._views[:-4]:                                 # someone holds the arrow key down
            self._mark_view(v)
            self._views.remove(v)
        self._mark_chrome()

    def empty(self) -> bool:
        return not self._views

    def loading(self) -> bool:
        """A picture is still being read; it appears by itself."""
        return any(v.pic is not None and v.pic.busy for v in self._views)

    def wait(self, seconds: float = 10.0) -> None:
        """Until every picture has been read, for tests and stills."""
        for v in self._views:
            if v.pic is not None and v.pic.thread is not None:
                v.pic.thread.join(seconds)

    def _current(self) -> _View | None:
        return self._views[-1] if self._views and not self._views[-1].out else None

    def _layout(self, v: _View) -> None:
        """Lay the scene out again; parts that were up stay as far along as they were."""
        w, h, s = self._area.width(), self._area.height(), self._s
        if w < 40 or h < 40:
            v.parts = []
            return
        h -= self._foot()
        old = v.parts
        if v.pic is not None:
            v.parts, v.photo = _lay_image(v.scene, v.pic, w, h, s)
            if not v.photo.isEmpty():
                v.pic.load(QSize(max(1, round(v.photo.width() * self._dpr)), max(1, round(v.photo.height() * self._dpr))))
        else:
            v.parts = _lay(v.scene, w, h, s)
        if not old:
            return
        for i, part in enumerate(v.parts):
            o = old[min(i, len(old) - 1)]
            if part.wait:
                part.d = part.d0 = o.d
                continue
            part.a, part.d, part.a0, part.d0, part.delay = o.a, o.d, o.a0, o.d0, o.delay
            if o.wait and not v.out:                               # a sentence, or the picture, in the place kept for it
                part.a = part.a0 = 0.0
                part.delay = v.t
                v.moving = True

    def _aim(self, v: _View, out: bool, way: float, delay: float = 0.0) -> None:
        """Send every part from wherever it is now to on or off the stage."""
        slide = 0.0 if self.reduced else self._s * way
        v.out, v.t, v.moving = out, 0.0, True
        v.goal = (0.0, -56.0 * slide) if out else (1.0, 0.0)
        for i, part in enumerate(v.parts):
            if not out and part.a <= 0:
                part.d = 84.0 * slide
            part.a0, part.d0 = part.a, part.d
            part.delay = 0.0 if out else delay + (0.0 if self.reduced or part.a > 0 else i * STAGGER_S)

    # ── motion ──

    def step(self, dt: float) -> bool:
        dt = max(0.0, min(0.1, float(dt)))    # after a pause, resume rather than skip to the end
        colours = self._colours()
        if colours != self._palette:          # the theme changed while this was up
            self._palette = colours
            for v in self._views:
                for part in v.parts:
                    part.pix = None
            self._mark_all()
        busy = False
        for v in list(self._views):
            if v.pic is not None and v.pic.busy:
                busy = True
                if v.pic.fresh and not v.pic.thread.is_alive():
                    v.pic.fresh = False
                    self._mark_view(v)
                    self._layout(v)
                    self._mark_view(v)
            if v.moving:
                busy = True
                self._move(v, dt)
        want = 1.0 if self._current() else 0.0
        if self._chrome != want:
            busy = True
            gone = dt / (REDUCED_S if self.reduced else 0.3)
            self._chrome = min(want, self._chrome + gone) if want else max(want, self._chrome - gone)
            self._mark_chrome(True)
        return busy or not self._region.isEmpty()

    def _move(self, v: _View, dt: float) -> None:
        v.t += dt
        v.moving = False
        a1, d1 = v.goal
        took = REDUCED_S if self.reduced else LEAVE_S if v.out else ENTER_S
        for part in v.parts:
            if part.wait:
                continue
            t = max(0.0, min(1.0, (v.t - part.delay) / took))
            v.moving |= t < 1
            e = _ease_out(t)
            a, d = part.a0 + (a1 - part.a0) * (e if v.out else min(1.0, t * 1.6)), part.d0 + (d1 - part.d0) * e
            if (a, d) != (part.a, part.d):
                self._mark(self._at(part))
                part.a, part.d = a, d
                self._mark(self._at(part))
        if v.out and not v.moving:
            self._mark_view(v)
            self._views.remove(v)

    # ── repaint bookkeeping ──

    @staticmethod
    def _colours():
        return C.BG, C.PRI, C.TEXT, C.TEXT_MED, C.TEXT_DIM, C.WHITE, C.ACC, C.ACC2, C.GREEN, C.RED

    def _at(self, part: _Part) -> QRectF:
        """Where a part is right now, its soft edge included; empty while it can't be seen."""
        if part.a <= 0 or part.wait:
            return QRectF()
        b = part.bleed
        return part.box.translated(self._area.x() + part.d, self._area.y()).adjusted(-b, -b, b, b)

    def _mark(self, r: QRectF) -> None:
        if not r.isEmpty():
            self._region += r.adjusted(-2, -2, 2, 2).toAlignedRect()

    def _mark_view(self, v: _View) -> None:
        for part in v.parts:
            self._mark(self._at(part))

    def _mark_chrome(self, fading: bool = False) -> None:
        if self._chrome > 0 or fading:
            for r in (self._cross(), self._strip()):
                self._mark(r)

    def _mark_all(self) -> None:
        for v in self._views:
            self._mark_view(v)
        self._mark_chrome()

    def dirty(self) -> QRegion:
        r, self._region = self._region, QRegion()
        return r

    # ── the marks, arrows and cross ──

    def _foot(self) -> float:
        return round(58 * self._s) if self._count > 1 else 0

    def _cross(self) -> QRectF:
        a, n = self._area, 46 * self._s
        return QRectF(a.right() - n, a.top(), n, n)

    def _cell(self) -> float:
        """Width of one progress mark with its gap; 0 when they would get too small to count."""
        w = min(50 * self._s, (self._area.width() - 150 * self._s) / max(1, self._count))
        return w if w >= 12 * self._s else 0.0

    def _strip(self) -> QRectF:
        """Marks and arrows together."""
        a, s = self._area, self._s
        if self._count < 2:
            return QRectF()
        w = (self._cell() * self._count or 110 * s) + 2 * 60 * s
        return QRectF(a.center().x() - w / 2, a.bottom() - 44 * s, w, 44 * s)

    def _arrow(self, name: str) -> QRectF:
        r = self._strip()
        if r.isEmpty() or self._index == (0 if name == "prev" else self._count - 1):
            return QRectF()
        n = 52 * self._s
        return QRectF(r.left() if name == "prev" else r.right() - n, r.top(), n, r.height())

    def hit(self, pos) -> str:
        if self._current() is None or pos is None:
            return ""
        pos = QPointF(pos)
        for name, r in (("close", self._cross()), ("prev", self._arrow("prev")), ("next", self._arrow("next"))):
            if r.contains(pos):
                return name
        return "stage" if self._area.contains(pos) else ""

    def hover(self, pos) -> bool:
        """Light what the mouse is on; None when it has left."""
        lit = self.hit(pos)
        lit = "" if lit == "stage" else lit
        if lit == self._lit:
            return False
        self._lit = lit
        self._mark_chrome()
        return True

    # ── painting ──

    def paint(self, p: QPainter, clip: QRectF) -> None:
        dev, clip = p.device(), QRectF(clip)
        dpr = dev.devicePixelRatioF() if dev else 1.0
        if dpr != self._dpr:                  # the monitor's own pixels are known only here
            self._dpr = dpr
            for v in self._views:
                if v.pic is not None and not v.photo.isEmpty():
                    v.pic.load(QSize(round(v.photo.width() * dpr), round(v.photo.height() * dpr)))
        whole = p.opacity()
        for v in self._views:
            for part in v.parts:
                r = self._at(part)
                if r.isEmpty() or not r.adjusted(-2, -2, 2, 2).intersects(clip):
                    continue
                if part.pix is None or part.pix.devicePixelRatioF() != dpr:
                    part.pix = self._render(part, dpr)
                p.setOpacity(whole * part.a)
                # On whole device pixels, so the text stays as sharp as it was drawn.
                p.drawPixmap(QPointF(round(r.x() * dpr) / dpr, round(r.y() * dpr) / dpr), part.pix)
        p.setOpacity(whole)
        if self._chrome > 0:
            p.save()
            p.setOpacity(whole * self._chrome)
            self._paint_chrome(p, clip)
            p.restore()

    @staticmethod
    def _render(part: _Part, dpr: float) -> QPixmap:
        b = part.bleed
        pix = QPixmap(math.ceil((part.box.width() + 2 * b) * dpr), math.ceil((part.box.height() + 2 * b) * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent if b else QColor(C.BG))
        p = QPainter(pix)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        p.translate(b, b)
        part.draw(p)
        p.end()
        return pix

    def _paint_chrome(self, p: QPainter, clip: QRectF) -> None:
        s, lit = self._s, self._lit
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        def ink(name):
            return QPen(QColor(C.WHITE) if lit == name else with_alpha(C.TEXT_MED, 0.55), max(1.5, 2.2 * s),
                        Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        r = self._cross()
        if r.adjusted(-2, -2, 2, 2).intersects(clip):
            c, n = r.center(), 8 * s
            p.setPen(ink("close"))
            p.drawLine(QPointF(c.x() - n, c.y() - n), QPointF(c.x() + n, c.y() + n))
            p.drawLine(QPointF(c.x() - n, c.y() + n), QPointF(c.x() + n, c.y() - n))
        strip = self._strip()
        if strip.isEmpty() or not strip.adjusted(-2, -2, 2, 2).intersects(clip):
            return
        p.setBrush(Qt.BrushStyle.NoBrush)
        for name, way in (("prev", -1), ("next", 1)):
            a = self._arrow(name)
            if not a.isEmpty():
                c, n = a.center(), 8 * s
                p.setPen(ink(name))
                p.drawPolyline(QPolygonF([QPointF(c.x() - way * n / 2, c.y() - n), QPointF(c.x() + way * n / 2, c.y()),
                                          QPointF(c.x() - way * n / 2, c.y() + n)]))
        cell, x, cy = self._cell(), strip.left() + 60 * s, strip.center().y()
        if not cell:
            k = _Pen(s, 110 * s)
            k.line(p, x, cy - 15 * s, 110 * s, 30 * s, f"{self._index + 1} / {self._count}", k.font(20), C.TEXT_MED, "c")
            return
        for i in range(self._count):
            here = i == self._index
            h = max(2, round((5 if here else 3) * s))
            p.fillRect(QRectF(round(x + i * cell + cell * 0.12), round(cy - h / 2), round(cell * 0.76), h),
                       QColor(C.PRI) if here else with_alpha(C.PRI, 0.5 if i < self._index else 0.22))
