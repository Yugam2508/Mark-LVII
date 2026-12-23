"""gui/bigscreen_panels.py — the information panels that slide in beside the core.

Deck owns up to four panels: where they sit, how they arrive and leave, and what has to be
repainted. It is not a widget. The window calls step() on a timer and paint() in its paintEvent.

A panel's text and glass are drawn once into a pixmap; moving it is a blit. Only the parts that
move by themselves (a song's bar and equaliser, the lit edge after a change) are drawn live.

Panels in one column never overlap, even halfway through a move: newcomers wait until the place
is free, everything in a column glides on one shared clock, and a panel that grows does so only
once its neighbours have moved out of the way.
"""
from __future__ import annotations

import math
import time
import unicodedata

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF, QRegion,
    QTextLayout, QTextOption,
)

from gui.style import blend, chamfer, px_font, with_alpha
from gui.theme import C

KINDS = ("today", "home", "tasks", "research", "music")
EMPTY = {"today": "Nothing planned", "home": "No devices reporting", "tasks": "Nothing running",
         "research": "No research yet", "music": "Nothing playing"}

ENTER_S, LEAVE_S, GLIDE_S, FLASH_S = 0.6, 0.35, 0.35, 0.9
REDUCED_S = 0.2
EQ_FPS = 8
_MIN_W, _MAX_W, _GAP = 320.0, 500.0, 22.0
_PAD, _HEAD, _FOOT = 22.0, 50.0, 18.0
_LIGHT = QFont.Weight.Light
# Values that tick by themselves: they are redrawn, but are not news worth lighting the edge for.
_TICKS = {"in_min", "minutes", "ago", "position", "at"}


# ── untrusted values ────────────────────────────────────────────────────────

def _text(v, limit: int = 400) -> str:
    """One plain line: no control characters, no direction overrides that could reorder a row."""
    if v is None or isinstance(v, (dict, list, tuple, set, bytes)):
        return ""
    s = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp", "Cs") else c
                for c in str(v)[:limit * 2]
                if c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    return " ".join(s.split())[:limit]


def _num(v, lo: float, hi: float):
    if isinstance(v, bool) or v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(lo, min(hi, f)) if math.isfinite(f) else None


def _rows(v, limit: int = 40) -> list[dict]:
    return [r for r in v if isinstance(r, dict)][:limit] if isinstance(v, (list, tuple)) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _clean(kind: str, d) -> dict:
    """The same shape every time, so drawing code never has to ask what it was given."""
    d = _dict(d)
    if kind == "today":
        n = _dict(d.get("next"))
        nxt = {"time": _text(n.get("time"), 12), "title": _text(n.get("title")),
               "note": _text(n.get("note")), "in_min": _num(n.get("in_min"), -1e6, 1e7)}
        items = [{"time": _text(r.get("time"), 12), "text": _text(r.get("text")),
                  "kind": _text(r.get("kind"), 12).lower(), "level": _num(r.get("level"), 1, 3) or 1}
                 for r in _rows(d.get("items"))]
        return {"day": _text(d.get("day"), 60), "weather": _text(d.get("weather")),
                "condition": _text(d.get("condition"), 8).upper(),
                "next": nxt if nxt["title"] or nxt["time"] else None,
                "items": [r for r in items if r["text"]]}
    if kind == "home":
        a = d.get("ac")
        ac = None
        if isinstance(a, dict):
            on = a.get("on")
            ac = {"on": on if isinstance(on, bool) else None, "setpoint": _num(a.get("setpoint"), -50, 99),
                  "room": _num(a.get("room"), -50, 99), "mode": _text(a.get("mode"), 24),
                  "next": _text(a.get("next"))}
        devices = [{"name": _text(r.get("name"), 80), "on": bool(r.get("on")),
                    "level": _num(r.get("level"), 0, 100)} for r in _rows(d.get("devices"))]
        health = [{"name": _text(r.get("name"), 80), "level": _text(r.get("level"), 8).lower(),
                   "text": _text(r.get("text"))} for r in _rows(d.get("health"))]
        return {"ac": ac, "devices": [r for r in devices if r["name"]],
                "presence": _text(d.get("presence"), 60), "health": [r for r in health if r["name"]]}
    if kind == "tasks":
        run = [{"title": _text(r.get("title")), "status": _text(r.get("status"), 60),
                "progress": _num(r.get("progress"), 0, 1), "note": _text(r.get("note")),
                "minutes": _num(r.get("minutes"), 0, 1e6)} for r in _rows(d.get("running"))]
        done = [{"title": _text(r.get("title")), "ago": _text(r.get("ago"), 24)}
                for r in _rows(d.get("done"))]
        return {"running": [r for r in run if r["title"]], "done": [r for r in done if r["title"]]}
    if kind == "research":
        t = _dict(d.get("task"))
        task = {"title": _text(t.get("title")), "progress": _num(t.get("progress"), 0, 1),
                "note": _text(t.get("note"))}
        papers = [{"title": _text(r.get("title")), "authors": _text(r.get("authors")),
                   "why": _text(r.get("why"))} for r in _rows(d.get("papers"))]
        secs = []
        for r in _rows(d.get("sections"), 12):
            lines = r.get("lines") if isinstance(r.get("lines"), (list, tuple)) else []
            lines = [x for x in (_text(v) for v in lines[:30]) if x]
            if lines:
                secs.append({"title": _text(r.get("title"), 80), "lines": lines})
        return {"headline": (lambda t: t[:1].upper() + t[1:])(_text(d.get("headline"))), "task": task if task["title"] else None,
                "papers": [r for r in papers if r["title"]], "sections": secs}
    return {"title": _text(d.get("title")), "artist": _text(d.get("artist")), "app": _text(d.get("app"), 40),
            "playing": bool(d.get("playing")), "position": _num(d.get("position"), 0, 1e7) or 0.0,
            "length": _num(d.get("length"), 0, 1e7) or 0.0, "at": _num(d.get("at"), 0, 1e12)}


def _news(v):
    """`v` without the parts that tick, for telling a real change from the clock moving on."""
    if isinstance(v, dict):
        return {k: _news(x) for k, x in v.items() if k not in _TICKS}
    return [_news(x) for x in v] if isinstance(v, list) else v


# ── drawing helpers ─────────────────────────────────────────────────────────

def _amber() -> QColor:
    return blend(C.ACC2, 0.62, C.ACC)


def _ease_out(t: float) -> float:
    return 1.0 - (1.0 - t) ** 3


def _smooth(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def _clock_text(sec: float) -> str:
    s = int(max(0, sec))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class _Pen:
    """Fonts and text at one UI scale. Everything goes through drawText, which is always plain."""

    def __init__(self, s: float, w: float, tight: bool = False):
        self.s, self.w = s, w
        self.tight = tight                    # very little height: one-line versions of the big parts
        self._fonts: dict = {}

    def font(self, size, weight=QFont.Weight.Normal, mono=False, spacing=0.0):
        key = (size, weight, mono, spacing)
        if key not in self._fonts:
            f = px_font(round(size * self.s), weight, mono, spacing * self.s)
            self._fonts[key] = (f, QFontMetricsF(f))
        return self._fonts[key]

    @property
    def caps(self):
        return self.font(13, mono=True, spacing=2.6)

    def width(self, text, face) -> float:
        return face[1].horizontalAdvance(text)

    def line(self, p, x, y, w, h, text, face, col, align="l") -> float:
        """One elided line centred in the height `h`; returns the width used."""
        if w <= 0 or not text:
            return 0.0
        f, m = face
        text = m.elidedText(text, Qt.TextElideMode.ElideRight, w)
        tw = min(w, m.horizontalAdvance(text))
        p.setFont(f)
        p.setPen(QColor(col))
        x += {"l": 0.0, "c": (w - tw) / 2, "r": w - tw}[align]
        p.drawText(QPointF(x, y + (h + m.ascent() - m.descent()) / 2), text)
        return tw

    def wrap(self, text, face, w, limit) -> list[str]:
        """At most `limit` lines; whatever is left over is elided into the last one."""
        if not text or w <= 0:
            return []
        lay = QTextLayout(text, face[0])
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        lay.setTextOption(opt)
        raw, out = text.encode("utf-16-le"), []      # Qt counts UTF-16 units, Python does not
        lay.beginLayout()
        while True:
            ln = lay.createLine()
            if not ln.isValid():
                break
            ln.setLineWidth(w)
            a, n = ln.textStart(), ln.textLength()
            if len(out) == limit - 1:
                rest = raw[a * 2:].decode("utf-16-le", "ignore").strip()
                out.append(face[1].elidedText(rest, Qt.TextElideMode.ElideRight, w))
                break
            out.append(raw[a * 2:(a + n) * 2].decode("utf-16-le", "ignore").strip())
        lay.endLayout()
        return [t for t in out if t]

    def lines(self, p, x, y, w, lines, face, col, step) -> float:
        for t in lines:
            self.line(p, x, y, w, step, t, face, col)
            y += step
        return y


def _cells(p, x, y, w, h, s, frac, col) -> None:
    """A segmented bar. `frac` None means "working, no idea how far": evenly spaced dim cells,
    which cannot be mistaken for an amount."""
    step, cell = max(3, round(9 * s)), max(2, round(6 * s))
    n = max(1, int((w + step - cell) // step))
    off, on = with_alpha(C.PRI, 0.13), QColor(col)
    lit = -1 if frac is None else round(frac * n) if frac < 1 else n
    if frac and lit == 0:
        lit = 1
    x, y, h = round(x), round(y), max(2, round(h))
    for i in range(n):
        if frac is None:
            c = with_alpha(on, 0.60) if i % 4 == 0 else off
        elif i < lit:
            c = on if i == lit - 1 else with_alpha(on, 0.62)
        else:
            c = off
        p.fillRect(x + i * step, y, cell, h, c)


def _dot(p, cx, cy, r, col, diamond=False) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(with_alpha(col, 0.22))
    p.drawEllipse(QPointF(cx, cy), r * 1.9, r * 1.9)
    p.setBrush(QColor(col))
    if diamond:
        r *= 1.35
        p.drawPolygon(QPolygonF([QPointF(cx, cy - r), QPointF(cx + r, cy), QPointF(cx, cy + r),
                                 QPointF(cx - r, cy)]))
    else:
        p.drawEllipse(QPointF(cx, cy), r, r)


class _Block:
    """A strip of a panel. `drop` 0 stays; otherwise the highest goes first when space is short.
    A dropped `row` is counted in its group's "+3 more"."""
    __slots__ = ("h", "draw", "drop", "group", "row", "live")

    def __init__(self, h, draw=None, drop=0, group="", row=False, live=""):
        self.h, self.draw, self.drop, self.group, self.row, self.live = h, draw, drop, group, row, live


class _Layout:
    __slots__ = ("w", "h", "placed", "live", "pen", "head", "tone", "over")


def _head(k: _Pen, title, right="", tone=None):
    def draw(p, x, y, w):
        h = 20 * k.s
        rw = 0.0
        if right:
            rw = min(w * 0.5, k.width(right.upper(), k.caps))
            k.line(p, x + w - rw, y, rw + 1, h, right.upper(), k.caps, tone or C.TEXT_MED, "r")
        k.line(p, x, y, w - rw - (14 * k.s if rw else 0), h, title.upper(), k.caps, C.TEXT)
    return draw


def _label(k: _Pen, text, drop=0, group="", col=None, top=8.0):
    """A small caps heading with a hairline, starting a section."""
    def draw(p, x, y, w):
        ly = y + top * k.s
        tw = k.line(p, x, ly, w, 20 * k.s, text.upper(), k.caps, col or C.TEXT_MED)
        p.fillRect(QRectF(x + tw + 8 * k.s, round(ly + 10 * k.s), max(0.0, w - tw - 8 * k.s), 1),
                   with_alpha(C.PRI, 0.20))
    return _Block((top + 26) * k.s, draw, drop, group)


# ── the five panels ─────────────────────────────────────────────────────────

def _countdown(m) -> list[tuple[str, str]]:
    m = int(m)
    if m <= 0:
        return [("Now", "")]
    if m < 60:
        return [(str(m), "MIN")]
    if m < 24 * 60:
        return [(str(m // 60), "H")] + ([(f"{m % 60:02d}", "MIN")] if m % 60 else [])
    days = round(m / 1440)
    return [(str(days), "DAY" if days == 1 else "DAYS")]


def _today(k: _Pen, d):
    s, w, out, tone = k.s, k.w, [], None
    cond = d["condition"]
    if cond in ("AMBER", "RED"):
        tone = "red" if cond == "RED" else "amber"
    n = d["next"]
    if n and k.tight:
        when = " ".join(a + (" " + u.lower() if u else "") for a, u in _countdown(n["in_min"])) \
            if n["in_min"] is not None else ""
        when = f"in {when}" if when and when != "Now" else when
        when = " · ".join(x for x in (n["time"], when) if x)

        def draw(p, x, y, w):
            k.line(p, x, y, w, 30 * s, n["title"], k.font(22), C.WHITE)
            k.line(p, x, y + 30 * s, w, 25 * s, when, k.font(18), C.TEXT)
        out.append(_Block(57 * s, draw))
    elif n:
        title = k.wrap(n["title"], k.font(24), w, 2)
        note = k.wrap(n["note"], k.font(18), w, 2)
        soon = n["in_min"] is not None and n["in_min"] <= 15
        big = _countdown(n["in_min"]) if n["in_min"] is not None else [(n["time"] or "Next", "")]
        fig_h, step, nstep = 66 * s, 32 * s, 25 * s

        def draw(p, x, y, w):
            col = _amber() if soon else QColor(C.WHITE)
            num, cx = k.font(60, _LIGHT), x
            base = y + 54 * s
            for a, unit in big:
                p.setFont(num[0])
                p.setPen(col)
                p.drawText(QPointF(cx, base), a)
                cx += k.width(a, num) + 6 * s
                if unit:
                    p.setFont(k.caps[0])
                    p.setPen(QColor(C.TEXT_MED))
                    p.drawText(QPointF(cx, base), unit)
                    cx += k.width(unit, k.caps) + 12 * s
            if n["time"] and n["in_min"] is not None:
                k.line(p, cx, y + 4 * s, x + w - cx, 18 * s, "NEXT AT", k.caps, C.TEXT_MED, "r")
                k.line(p, cx, y + 23 * s, x + w - cx, 36 * s, n["time"],
                       k.font(30, _LIGHT, mono=True), C.TEXT, "r")
            y = k.lines(p, x, y + fig_h, w, title, k.font(24), C.WHITE, step)
            k.lines(p, x, y + 2 * s, w, note, k.font(18), _amber() if soon else C.TEXT_MED, nstep)
        out.append(_Block(fig_h + step * len(title) + (nstep * len(note) + 2 * s if note else 0) + 8 * s, draw))
    items = d["items"]
    if items:
        out.append(_label(k, "Later" if n else "Coming up", 1, "items"))
        face, tface = k.font(19), k.font(17, mono=True)
        # With no times at all the column would only be a gap.
        tcol = max((k.width(r["time"], tface) for r in items), default=0)
        tcol = min(tcol, w * 0.3)
        lane = tcol + (24 if tcol else 10) * s
        for i, r in enumerate(items):
            lines = k.wrap(r["text"], face, w - lane - 18 * s, 2)
            hot = r["level"] >= 3 or r["kind"] in ("alert", "deadline") and r["level"] >= 2
            rh = (26 * len(lines) + 12) * s

            def draw(p, x, y, w, r=r, lines=lines, hot=hot, rh=rh, first=i == 0, last=i == len(items) - 1):
                cy, lx = y + 19 * s, x + lane
                top, bot = (cy if first else y), (cy if last else y + rh)
                p.fillRect(QRectF(round(lx), top, 1, bot - top), with_alpha(C.PRI, 0.32))
                col = QColor(C.RED) if r["level"] >= 3 and r["kind"] == "alert" else _amber() if hot else QColor(C.PRI)
                _dot(p, round(lx) + 0.5, cy, 4 * s, col, diamond=r["kind"] in ("alert", "deadline"))
                k.line(p, x, y + 6 * s, tcol, 26 * s, r["time"], tface, C.TEXT, "r")
                k.lines(p, lx + 18 * s, y + 6 * s, w - lane - 18 * s, lines, face,
                        blend(col, 0.75, C.WHITE) if hot else C.WHITE, 26 * s)
            out.append(_Block(rh, draw, (10 if hot else 50) + i, "items", True))
    if d["weather"]:
        lines = k.wrap(d["weather"], k.font(18), w, 2)
        if out:
            out.append(_label(k, "Weather", 5, "weather"))
        out.append(_Block((25 * len(lines) + 2) * s, lambda p, x, y, w, lines=lines: k.lines(
            p, x, y, w, lines, k.font(18), C.TEXT, 25 * s) and None, 5 if n or items else 0, "weather"))
    right = "" if cond not in ("AMBER", "RED") else cond
    return _head(k, d["day"] or "Today", right, _tone(tone)), out, tone


def _tone(tone):
    return {"red": QColor(C.RED), "amber": _amber()}.get(tone)


def _dial(k: _Pen, p, cx, cy, r, ac) -> None:
    """Setpoint as lit ticks over a 270 degree sweep, room temperature as a pointer outside it."""
    lo, hi, n = 16.0, 30.0, 43
    live, sp, s = ac["on"] is not False, ac["setpoint"], k.s
    frac = None if sp is None else max(0.0, min(1.0, (sp - lo) / (hi - lo)))
    for i in range(n):
        a = math.radians(135 + 270 * i / (n - 1))
        lit = live and frac is not None and i / (n - 1) <= frac + 1e-6
        p.setPen(QPen(QColor(C.PRI) if lit else with_alpha(C.PRI, 0.2), max(1.5, 3 * s)))
        ca, sa = math.cos(a), math.sin(a)
        p.drawLine(QPointF(cx + ca * r * 0.84, cy + sa * r * 0.84), QPointF(cx + ca * r * 0.97, cy + sa * r * 0.97))
    p.setPen(QPen(with_alpha(C.PRI, 0.35), 1))
    p.setBrush(with_alpha(C.PRI, 0.05))
    p.drawEllipse(QPointF(cx, cy), r * 0.73, r * 0.73)
    if ac["room"] is not None:
        a = math.radians(135 + 270 * max(0.0, min(1.0, (ac["room"] - lo) / (hi - lo))))
        ca, sa = math.cos(a), math.sin(a)
        tip, back, half = r * 1.0, r * 1.12, r * 0.06
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(C.WHITE))
        p.drawPolygon(QPolygonF([QPointF(cx + ca * tip, cy + sa * tip),
                                 QPointF(cx + ca * back - sa * half, cy + sa * back + ca * half),
                                 QPointF(cx + ca * back + sa * half, cy + sa * back - ca * half)]))
    number = live and sp is not None
    txt = f"{sp:g}" if number else "Off" if ac["on"] is False else "On" if ac["on"] else "–"
    big, deg = k.font(48 if number else 34, _LIGHT), k.font(26, _LIGHT)
    wide = k.width(txt, big)              # centred on the digits; the degree sign hangs outside
    base = cy + big[1].capHeight() * 0.38
    p.setPen(QColor(C.WHITE if live else C.TEXT_MED))
    p.setFont(big[0])
    p.drawText(QPointF(cx - wide / 2, base), txt)
    if number:
        p.setFont(deg[0])
        p.drawText(QPointF(cx + wide / 2, base - big[1].capHeight() + deg[1].capHeight()), "°")
    k.line(p, cx - r * 0.6, cy + r * 0.32, r * 1.2, 18 * s, "SET" if number else "AC",
           k.caps, C.TEXT_MED, "c")


def _home(k: _Pen, d):
    s, w, out = k.s, k.w, []
    ac, bad = d["ac"], [h for h in d["health"] if h["level"] in ("warn", "bad")]
    if ac and k.tight:
        bits = (f"Set to {ac['setpoint']:g}°" if ac["setpoint"] is not None and ac["on"] is not False else "",
                "AC off" if ac["on"] is False else "", f"room {ac['room']:g}°" if ac["room"] is not None else "")
        gist = " · ".join(x for x in bits if x) or "AC state unknown"
        out.append(_Block(36 * s, lambda p, x, y, w: k.line(p, x, y, w, 30 * s, gist, k.font(22), C.WHITE) and None))
    elif ac:
        r = min(78 * s, w * 0.25)
        dw = r * 2.3
        roomy = w - dw - 22 * s >= 170 * s
        nxt = k.wrap(ac["next"], k.font(18), w - dw - 22 * s if roomy else w, 3 if roomy else 2)
        side_h = (64 + 28 + (25 * len(nxt) if roomy else 0)) * s
        bh = max(r * 2.16, side_h)

        def draw(p, x, y, w):
            _dial(k, p, x + dw / 2, y + bh / 2 + r * 0.06, r, ac)
            cx, cw = x + dw + 22 * s, w - dw - 22 * s
            cy = y + (bh - side_h) / 2
            mode = (ac["mode"] if ac["on"] is not False else "") or \
                ("Off" if ac["on"] is False else "On" if ac["on"] else "State unknown")
            if ac["room"] is not None:
                f, col = k.font(42, _LIGHT), C.WHITE
                k.line(p, cx, cy, cw, 18 * s, "ROOM", k.caps, C.TEXT_MED)
                k.line(p, cx, cy + 17 * s, cw, 46 * s, f"{ac['room']:.1f}".removesuffix(".0") + "°", f, col)
            else:
                k.line(p, cx, cy, cw, 18 * s, "ROOM", k.caps, C.TEXT_MED)
                k.line(p, cx, cy + 17 * s, cw, 46 * s, "No reading", k.font(18), C.TEXT_MED)
            k.line(p, cx, cy + 66 * s, cw, 26 * s, mode[:1].upper() + mode[1:], k.font(19), C.TEXT)
            if roomy:
                k.lines(p, cx, cy + 92 * s, cw, nxt, k.font(18), C.TEXT_MED, 25 * s)
        out.append(_Block(bh + 6 * s, draw))
        if nxt and not roomy:
            out.append(_Block((25 * len(nxt) + 4) * s, lambda p, x, y, w: k.lines(
                p, x, y, w, nxt, k.font(18), C.TEXT_MED, 25 * s) and None, 40, "next"))
    for i, h in enumerate(sorted(bad, key=lambda h: h["level"] != "bad")):
        col = "red" if h["level"] == "bad" else "amber"
        lines = k.wrap(h["name"] + (": " + h["text"] if h["text"] else ""), k.font(18), w - 24 * s, 2)

        def draw(p, x, y, w, col=col, lines=lines):
            _dot(p, x + 7 * s, y + 18 * s, 4.5 * s, _tone(col), diamond=True)
            k.lines(p, x + 24 * s, y + 5 * s, w - 24 * s, lines, k.font(18), blend(_tone(col), 0.7, C.WHITE), 25 * s)
        out.append(_Block((25 * len(lines) + 9) * s, draw, 10 + i, "bad", True))
    if d["devices"]:
        out.append(_label(k, "Devices", 1, "devices"))
        face, dev = k.font(18), sorted(d["devices"], key=lambda r: not r["on"])
        for i, row in enumerate(_flow(k, dev, w, lambda r: k.width(r["name"], face) + 42 * s + (
                k.width(f"{r['level']:.0f}%", face) + 10 * s if r["on"] and r["level"] is not None else 0), 10 * s)):
            def draw(p, x, y, w, row=row):
                for cx, cw, r in row:
                    box = QRectF(round(x + cx) + 0.5, round(y) + 0.5, round(cw) - 1, round(34 * s))
                    p.setPen(QPen(with_alpha(C.PRI, 0.7 if r["on"] else 0.25), 1))
                    p.setBrush(with_alpha(C.PRI, 0.16 if r["on"] else 0.03))
                    p.drawPolygon(chamfer(box, 7 * s))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(C.PRI) if r["on"] else with_alpha(C.PRI, 0.3))
                    p.drawEllipse(QPointF(box.left() + 16 * s, box.center().y()), 4 * s, 4 * s)
                    lv, room = "", cw - 42 * s
                    if r["on"] and r["level"] is not None:
                        lv = f"{r['level']:.0f}%"
                        lw = k.width(lv, face)
                        k.line(p, box.right() - 12 * s - lw, box.top(), lw + 1, box.height(), lv, face, C.TEXT)
                        room -= lw + 10 * s
                    k.line(p, box.left() + 28 * s, box.top(), room + 1, box.height(), r["name"], face,
                           C.WHITE if r["on"] else C.TEXT_MED)
            b = _Block(43 * s, draw, 30 + i, "devices", True)
            b.row = len(row)
            out.append(b)
    fine = [h for h in d["health"] if h not in bad]
    if fine:
        out.append(_label(k, "Systems", 2, "fine"))
        face = k.font(17)
        for i, row in enumerate(_flow(k, fine, w, lambda r: k.width(r["name"], face) + 20 * s, 20 * s)):
            def draw(p, x, y, w, row=row):
                for cx, cw, r in row:
                    _dot(p, x + cx + 6 * s, y + 13 * s, 3.5 * s, C.PRI if r["level"] == "info" else C.GREEN)
                    k.line(p, x + cx + 19 * s, y, cw - 19 * s, 26 * s, r["name"], face, C.TEXT)
            b = _Block(27 * s, draw, 60 + i, "fine", True)
            b.row = len(row)
            out.append(b)
    tone = "red" if any(h["level"] == "bad" for h in bad) else "amber" if bad else None
    where = "at home" if d["presence"].lower() == "home" else d["presence"]
    return _head(k, "Home", where), out, tone


def _flow(k, items, w, width, gap) -> list[list[tuple[float, float, dict]]]:
    rows, x = [[]], 0.0
    for r in items:
        cw = min(w, math.ceil(width(r)) + 1)
        if rows[-1] and x + cw > w:
            rows.append([])
            x = 0.0
        rows[-1].append((x, cw, r))
        x += cw + gap
    return rows


def _job(k: _Pen, r, face, limit=1, drop=0, group=""):
    """A title with its progress: used by tasks and by research's running task."""
    s = k.s
    pct = None if r["progress"] is None else f"{math.floor(r['progress'] * 100 + 1e-6)}%"
    big = k.font(26, _LIGHT)
    pw = k.width(pct, big) + 14 * s if pct else 0
    lines = k.wrap(r["title"], face, k.w - pw, 1 if k.tight else limit)
    status = r.get("status", "")
    stuck = any(x in status.lower() for x in ("wait", "need", "block", "paus", "fail", "stuck"))
    mins = r.get("minutes") or None               # a mission has no running time
    took = "" if mins is None else f"{mins:.0f} min" if mins < 60 else f"{mins // 60:.0f} h {mins % 60:02.0f}"
    note = " · ".join(x for x in (status if stuck or not r["note"] else "", r["note"]) if x)
    if not note and pct is None:
        note = "Working"
    note = note[:1].upper() + note[1:]
    foot = bool(note or took) and not k.tight
    top = 27 * s * len(lines) + 4 * s

    def draw(p, x, y, w):
        col = _amber() if stuck else QColor(C.PRI)
        k.lines(p, x, y, w - pw, lines, face, C.WHITE, 27 * s)
        if pct:
            k.line(p, x + w - pw, y - 2 * s, pw, 30 * s, pct, big, col if stuck else C.WHITE, "r")
        _cells(p, x, y + top, w, 9 * s, s, r["progress"], col)
        if foot:
            tw = k.line(p, x, y + top + 13 * s, w, 25 * s, took, k.font(17), C.TEXT_MED, "r")
            k.line(p, x, y + top + 13 * s, w - tw - 16 * s, 25 * s, note, k.font(17),
                   col if stuck else C.TEXT_MED)
    return _Block(top + (13 + (25 if foot else 0) + 13) * s, draw, drop, group, True), stuck


def _tasks(k: _Pen, d):
    s, out, tone = k.s, [], None
    for i, r in enumerate(d["running"]):
        b, stuck = _job(k, r, k.font(20), 2 if len(d["running"]) < 3 else 1, 0 if i == 0 else 20 + i, "running")
        if stuck and i:
            b.drop = 10 + i                   # what waits for the user outlasts what runs by itself
        tone = "amber" if stuck else tone
        out.append(b)
    if d["done"]:
        if out:
            out.append(_label(k, "Done", 1, "done", top=2))
        for i, r in enumerate(d["done"]):
            def draw(p, x, y, w, r=r):
                pen = QPen(QColor(C.GREEN), max(1.5, 2 * s))
                p.setPen(pen)
                p.drawPolyline(QPolygonF([QPointF(x + 2 * s, y + 15 * s), QPointF(x + 6 * s, y + 20 * s),
                                          QPointF(x + 14 * s, y + 10 * s)]))
                tw = k.line(p, x, y + 2 * s, w, 26 * s, r["ago"], k.font(17), C.TEXT_MED, "r")
                k.line(p, x + 26 * s, y + 2 * s, w - 26 * s - tw - 16 * s, 26 * s, r["title"], k.font(18), C.TEXT)
            out.append(_Block(31 * s, draw, 60 + i, "done", True))
    n = len(d["running"])
    return _head(k, "Tasks", f"{n} running" if n else ""), out, tone


def _research(k: _Pen, d):
    s, w, out = k.s, k.w, []
    if d["headline"]:
        lines = k.wrap(d["headline"], k.font(26, _LIGHT), w, 1 if k.tight else 3)
        out.append(_Block((34 * len(lines) + 16) * s, lambda p, x, y, w, lines=lines: k.lines(
            p, x, y, w, lines, k.font(26, _LIGHT), C.WHITE, 34 * s) and None))
    if d["task"]:
        out.append(_job(k, d["task"], k.font(19), 2, 0 if not out else 3, "task")[0])
        out[-1].row = False
    if d["papers"]:
        out.append(_label(k, "Papers", 1, "papers", top=2))
        inset, face, small = 40 * s, k.font(19), k.font(17)
        for i, r in enumerate(d["papers"]):
            title, why = k.wrap(r["title"], face, w - inset, 2), k.wrap(r["why"], small, w - inset - 12 * s, 2)
            h = (26 * len(title) + (24 if r["authors"] else 0) + (24 * len(why) + 4 if why else 0) + 14) * s

            def draw(p, x, y, w, i=i, r=r, title=title, why=why):
                k.line(p, x, y - 3 * s, inset - 8 * s, 36 * s, str(i + 1), k.font(32, _LIGHT), C.PRI)
                x, w = x + inset, w - inset
                y = k.lines(p, x, y, w, title, face, C.WHITE, 26 * s)
                if r["authors"]:
                    k.line(p, x, y, w, 24 * s, r["authors"], small, C.TEXT_MED)
                    y += 24 * s
                if why:
                    y += 4 * s
                    p.fillRect(QRectF(x, y + 3 * s, max(1, round(2 * s)), (24 * len(why) - 6) * s), with_alpha(C.PRI, 0.6))
                    k.lines(p, x + 12 * s, y, w - 12 * s, why, small, C.TEXT, 24 * s)
            out.append(_Block(h, draw, 20 + i, "papers", True))
    for j, sec in enumerate(d["sections"]):
        g = f"section{j}"
        out.append(_label(k, sec["title"] or "Notes", 2, g, top=4))
        for i, t in enumerate(sec["lines"]):
            lines = k.wrap(t, k.font(18), w - 20 * s, 2)

            def draw(p, x, y, w, lines=lines):
                p.fillRect(QRectF(x + 1 * s, round(y + 12 * s), 9 * s, max(1, round(2 * s))), with_alpha(C.PRI, 0.7))
                k.lines(p, x + 20 * s, y, w - 20 * s, lines, k.font(18), C.WHITE, 25 * s)
            out.append(_Block((25 * len(lines) + 5) * s, draw, 60 + 20 * j + i, g, True))
    return _head(k, "Research"), out, None


def _music(k: _Pen, d):
    s, w, out = k.s, k.w, []
    if not (d["title"] or d["artist"]):
        return _head(k, "Music", d["app"]), out, None
    title = k.wrap(d["title"] or "Unknown title", k.font(27, _LIGHT), w, 1 if k.tight else 2)

    def draw(p, x, y, w):
        y = k.lines(p, x, y, w, title, k.font(27, _LIGHT), C.WHITE, 35 * s)
        k.line(p, x, y, w, 28 * s, d["artist"], k.font(19), C.TEXT)
    out.append(_Block((35 * len(title) + (28 if d["artist"] else 0) + 8) * s, draw))
    out.append(_Block(38 * s, drop=5, live="eq"))
    if d["length"] > 0:
        out.append(_Block(42 * s, live="bar"))
    app = d["app"]
    return _head(k, "Playing" if d["playing"] else "Paused", app), out, None


_BUILD = {"today": _today, "home": _home, "tasks": _tasks, "research": _research, "music": _music}


def _build(kind: str, data, s: float, w: float, tight: bool = False):
    k = _Pen(s, w - 2 * _PAD * s, tight)
    head, blocks, tone = _BUILD[kind](k, data)
    if not blocks:
        blocks = [_Block(30 * s, lambda p, x, y, w: k.line(
            p, x, y, w, 28 * s, EMPTY[kind], k.font(20), C.TEXT_MED) and None)]
    return k, head, blocks, tone


def _fit(built, w: float, max_h: float) -> _Layout:
    """Choose the strips that fit in `max_h` and place them, least important dropped first."""
    k, head, blocks, tone = built
    s = k.s
    room, more_h = max_h - (_HEAD + _FOOT) * s, 27 * s
    keep = [True] * len(blocks)

    def hidden():
        """group -> rows left out; a group with no rows left shares one line, the "" entry."""
        out: dict = {}
        alive = {b.group for i, b in enumerate(blocks) if b.row and keep[i]}
        for i, b in enumerate(blocks):
            if b.row and not keep[i]:
                g = b.group if b.group in alive else ""
                out[g] = out.get(g, 0) + int(b.row)
        if "" in out and len(out) > 1:        # two "+n more" lines under each other say nothing extra
            folded = out.pop("")
            out[list(out)[-1]] += folded
        return out

    def total():
        return sum(b.h for i, b in enumerate(blocks) if keep[i]) + more_h * len(hidden())

    while total() > room:
        can = [i for i, b in enumerate(blocks) if keep[i] and b.drop > 0]
        if not can:
            can = [i for i in range(len(blocks)) if keep[i]][1:]
            if not can:
                break
            keep[can[-1]] = False
            continue
        i = max(can, key=lambda i: (blocks[i].drop, i))
        keep[i] = False
        g = blocks[i].group
        if blocks[i].row and not any(keep[j] and b.row and b.group == g for j, b in enumerate(blocks)):
            for j, b in enumerate(blocks):        # a heading over nothing goes with its last row
                if b.group == g:
                    keep[j] = False

    def more(n):
        return lambda p, x, y, w: k.line(p, x, y, w, 25 * s, f"+{n} more", k.font(17), C.TEXT_MED) and None

    hid, y, lay = hidden(), _HEAD * s, _Layout()
    lay.placed, lay.live = [], {}
    alive = {b.group for i, b in enumerate(blocks) if b.row and keep[i]}
    for i, b in enumerate(blocks):
        if not keep[i]:
            if b.row and b.group not in alive and "" in hid:        # where the first missing group was
                lay.placed.append((y, more(hid.pop(""))))
                y += more_h
            continue
        if b.live:
            lay.live[b.live] = QRectF(_PAD * s, y, w - 2 * _PAD * s, b.h - 4 * s)
        else:
            lay.placed.append((y, b.draw))
        y += b.h
        if b.group in hid and b.row and not any(
                keep[j] and c.row and c.group == b.group for j, c in enumerate(blocks) if j > i):
            lay.placed.append((y, more(hid[b.group])))
            y += more_h
    lay.over = y + _FOOT * s > max_h + 1
    lay.w, lay.h, lay.pen, lay.head, lay.tone = w, float(math.ceil(min(max_h, y + _FOOT * s))), k, head, tone
    return lay


def _arrange(kind: str, data, built, w: float, max_h: float) -> _Layout:
    lay = _fit(built, w, max_h)
    return _fit(_build(kind, data, built[0].s, w, tight=True), w, max_h) if lay.over else lay


def _render(lay: _Layout, dpr: float) -> QPixmap:
    w, h, s = lay.w, lay.h, lay.pen.s
    pix = QPixmap(math.ceil(w * dpr), math.ceil(h * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    tone = _tone(lay.tone) or QColor(C.PRI)
    box = QRectF(1, 1, w - 2, h - 2)
    shape = chamfer(box, 16 * s)
    g = QLinearGradient(0, 0, 0, h)
    g.setColorAt(0.0, with_alpha(blend(C.PRI, 0.17), 0.90))
    g.setColorAt(0.45, with_alpha(blend(C.PRI, 0.085), 0.86))
    g.setColorAt(1.0, with_alpha(blend(C.PRI, 0.045), 0.82))
    p.setPen(QPen(with_alpha(tone, 0.5 if lay.tone else 0.38), max(1.0, s)))
    p.setBrush(g)
    p.drawPolygon(shape)
    p.setPen(QPen(with_alpha(tone, 0.85), max(1.5, 1.6 * s)))       # the cut corner catches the light
    p.drawLine(QPointF(1, 1 + 16 * s), QPointF(1 + 16 * s, 1))
    r = _segment(lay)
    glow = QLinearGradient(0, r.top(), 0, r.top() + 16 * s)
    glow.setColorAt(0, with_alpha(tone, 0.28))
    glow.setColorAt(1, with_alpha(tone, 0.0))
    p.fillRect(QRectF(r.left(), r.top(), r.width(), 16 * s), glow)
    p.fillRect(r, tone)
    x, iw = _PAD * s, w - 2 * _PAD * s
    lay.head(p, x, 18 * s, iw)
    for y, draw in lay.placed:
        draw(p, x, y, iw)
    p.end()
    return pix


def _segment(lay) -> QRectF:
    s = lay.pen.s
    return QRectF(round(lay.w - 74 * s), 0, round(52 * s), max(2, round(3 * s)))


# ── the deck ────────────────────────────────────────────────────────────────

class _Panel:
    def __init__(self, kind: str):
        self.kind, self.col = kind, -1
        self.shown = self.out = False
        self.enter = 0.0          # 0..1 slide and materialise
        self.fade = 0.0           # 0..1 opacity
        self.flash = 0.0          # 1..0 lit edge after a change
        self.y = self.y0 = self.y1 = 0.0
        self.lay: _Layout | None = None
        self.next: _Layout | None = None      # waiting for room
        self.pix: QPixmap | None = None
        self.version = 0
        self.built = self.fitted = None       # (key, value) caches

    def swap(self, lay):
        if lay is not self.lay:
            self.lay, self.pix = lay, None
            self.version += 1
        self.next = None


class _Column:
    def __init__(self, x, w, top, bottom, dx, dy, centre):
        self.x, self.w, self.top, self.bottom = x, w, top, bottom
        self.dx, self.dy = dx, dy             # where panels come from
        self.centre = centre                  # y to centre the stack on, or None to hang from the top
        self.glide = 1.0
        self.members: tuple = ()


class Deck:
    def __init__(self, reduced: bool = False):
        self.reduced = bool(reduced)
        self.arrived = None
        self.scale = 1.0
        self._clock = time.time               # tests replace it
        self._area = self._core = QRectF()
        self._cols: list[_Column] = []
        self._per = 0
        self._want: list[str] = []
        self._panels: list[_Panel] = []       # top to bottom within a column
        self._data = {k: _clean(k, None) for k in KINDS}
        self._ver = dict.fromkeys(KINDS, 0)
        self._stale = False
        self._region = QRegion()
        self._palette = self._colours()
        self._eq_t = self._eq_wait = 0.0
        self._sec = None

    # ── what to show ──

    def set_area(self, area: QRectF, core: QRectF, scale: float) -> None:
        area, core, scale = QRectF(area), QRectF(core), max(0.2, float(scale))
        if (area, core, scale) == (self._area, self._core, self.scale):
            return
        for p in self._panels:
            self._mark(self._bounds(p))
        shape = [c.dx for c in self._cols], self._per
        self._area, self._core, self.scale = area, core, scale
        self._plan()
        self._panels = [p for p in self._panels if not p.out]
        if ([c.dx for c in self._cols], self._per) != shape:
            for p in self._panels:
                p.col = -1
        self._choose()
        self._panels = [p for p in self._panels if not p.out]      # no fading out in a place that is gone
        for i in range(len(self._cols)):
            self._reflow(i, snap=True)
        for p in self._panels:
            self._mark(self._bounds(p))

    def set_wanted(self, kinds: list[str]) -> None:
        want = list(dict.fromkeys(k for k in kinds or [] if k in KINDS))
        if want != self._want:
            self._want = want
            self._choose()

    def set_data(self, kind: str, data: dict | None) -> None:
        if kind not in KINDS:
            return
        new, old = _clean(kind, data), self._data[kind]
        if new == old:
            return
        self._data[kind] = new
        p = next((p for p in self._panels if p.kind == kind and p.shown and not p.out), None)
        if kind == "music" and _news(new) == _news(old):
            self._sec = None                  # only the playhead moved: its bar repaints, the panel does not
            return
        self._ver[kind] += 1
        self._stale = True
        if p and _news(new) != _news(old):
            p.flash = 1.0

    def hit(self, pos: QPointF) -> str:
        for p in self._panels:
            if p.shown and not p.out and self._rect(p).contains(QPointF(pos)):
                return p.kind
        return ""

    # ── placement ──

    def _plan(self) -> None:
        a, c, s = self._area, self._core, self.scale
        gap = _GAP * s
        self._cols, self._per = [], 0
        right, left = a.right() - c.right() - gap, c.left() - a.left() - gap
        beside = [r for r in (right, left) if r >= _MIN_W * s]
        if beside and a.height() >= 170 * s:
            mid = max(a.top(), min(a.bottom(), c.center().y()))
            w = math.floor(min(_MAX_W * s, min(beside)))
            if right >= _MIN_W * s:
                self._cols.append(_Column(a.right() - w, w, a.top(), a.bottom(), 0.45 * w, 0, mid))
            if left >= _MIN_W * s:
                self._cols.append(_Column(a.left(), w, a.top(), a.bottom(), -0.45 * w, 0, mid))
            self._per = 2 if a.height() >= 2 * 230 * s + gap else 1
            return
        top = max(a.top(), c.bottom() + gap)
        room = a.bottom() - top
        if room < 165 * s or a.width() < 200 * s:
            return                            # nowhere a panel could be read without covering the core
        two = a.width() >= 2 * _MIN_W * s + gap
        w = math.floor((a.width() - gap) / 2 if two else min(a.width(), 640 * s))
        w = min(w, 600 * s)
        used = 2 * w + gap if two else w
        x = a.left() + (a.width() - used) / 2
        if two:
            self._cols.append(_Column(x + w + gap, w, top, a.bottom(), 0, 70 * s, None))
        self._cols.append(_Column(x, w, top, a.bottom(), 0, 70 * s, None))
        self._per = 2 if room >= 2 * 230 * s + gap else 1

    def _choose(self) -> None:
        want = self._want[:len(self._cols) * self._per]
        have = {p.kind: p for p in self._panels}
        for p in list(self._panels):
            if p.kind in want:
                p.out = False
            elif p.shown:
                p.out = True
            else:
                self._panels.remove(p)
        fresh = [have[k] if k in have else _Panel(k) for k in want if k not in have or not have[k].shown
                 or have[k].col < 0]
        for p in fresh:
            p.col = -1
        self._panels = [p for p in self._panels if p not in fresh] + fresh
        for p in fresh:
            count = [sum(q.col == i and not q.out for q in self._panels) for i in range(len(self._cols))]
            p.col = count.index(min(count))
        self._stale = True

    def _layout(self, p: _Panel, col: _Column, max_h: float) -> _Layout:
        key = (self._ver[p.kind], col.w, self.scale)
        if p.built is None or p.built[0] != key:
            p.built, p.fitted = (key, _build(p.kind, self._data[p.kind], self.scale, col.w)), None
        max_h = math.floor(max_h)
        natural = p.fitted and p.fitted[1].h <= max_h and p.fitted[2]
        if p.fitted is None or not (natural or p.fitted[0] == max_h):
            whole = _fit(p.built[1], col.w, 1e9)
            fits = whole.h <= max_h
            p.fitted = (max_h, whole if fits else _arrange(p.kind, self._data[p.kind], p.built[1], col.w, max_h), fits)
        return p.fitted[1]

    def _reflow(self, i: int, snap: bool = False) -> bool:
        col, gap = self._cols[i], _GAP * self.scale
        ps = [p for p in self._panels if p.col == i]
        if any(p.out for p in ps):
            return False                      # hold the column still until the leaving panel is gone
        if not ps:
            col.members, col.glide = (), 1.0
            return True
        room = col.bottom - col.top - gap * (len(ps) - 1)
        lays = [self._layout(p, col, room) for p in ps]
        if len(ps) == 2 and sum(x.h for x in lays) > room:
            small = min(lays[0].h, lays[1].h, room / 2)
            j = 0 if lays[0].h <= lays[1].h else 1
            lays[j] = self._layout(ps[j], col, max(small, room / 2))
            lays[1 - j] = self._layout(ps[1 - j], col, room - lays[j].h)
        total = sum(x.h for x in lays) + gap * (len(ps) - 1)
        members = tuple(p.kind for p in ps)
        top = col.top
        if col.centre is not None:
            top = max(col.top, min(col.bottom - total, col.centre - total / 2))
            # Changed data only makes a panel longer or shorter; recentring each time would make it bob.
            if members == col.members and not snap and ps[0].shown and ps[0].y1 + total <= col.bottom:
                top = ps[0].y1
        col.members = members
        y, moving = round(top), False
        for p, lay in zip(ps, lays):
            p.y0, p.y1 = p.y, float(y)
            if snap or not p.shown or self.reduced:
                p.y = p.y0 = p.y1
                p.swap(lay)
            else:
                moving |= abs(p.y1 - p.y) > 0.5
                if p.lay is None or lay.h <= p.lay.h:
                    p.swap(lay)
                else:
                    p.next = lay
            y = math.ceil(y + lay.h + gap)
        col.glide = 0.0 if moving else 1.0
        if not moving:
            self._land(i)
        return True

    def _land(self, i: int) -> None:
        for p in self._panels:
            if p.col == i:
                p.y = p.y0 = p.y1
                if p.next is not None:
                    p.swap(p.next)

    # ── motion ──

    def step(self, dt: float) -> bool:
        dt = max(0.0, min(0.1, float(dt)))    # after a pause, resume rather than skip to the end
        before = {id(p): (self._sig(p), self._bounds(p)) for p in self._panels}
        colours = self._colours()
        if colours != self._palette:          # the theme changed while the screen was up
            self._palette = colours
            for p in self._panels:
                p.pix = None
                p.version += 1
        busy = self._advance(dt)
        now = {id(p) for p in self._panels}
        for key, (sig, box) in before.items():
            if key not in now:
                self._mark(box)
        for p in self._panels:
            sig, box = before.get(id(p), (None, QRectF()))
            if self._sig(p) != sig:
                self._mark(box)
                self._mark(self._bounds(p))
        return busy or not self._region.isEmpty()

    def _advance(self, dt: float) -> bool:
        busy = False
        for p in list(self._panels):
            if p.out:
                p.fade -= dt / (REDUCED_S if self.reduced else LEAVE_S)
                busy = True
                if p.fade <= 0:
                    self._panels.remove(p)
                    self._stale = True
        if self._stale:
            done = [self._reflow(i) for i in range(len(self._cols))]
            self._stale = not all(done)
            busy = True
        for i, c in enumerate(self._cols):
            if c.glide < 1:
                busy = True
                c.glide = min(1.0, c.glide + dt / GLIDE_S)
                t = _smooth(c.glide)
                for p in self._panels:
                    if p.col == i:
                        p.y = p.y0 + (p.y1 - p.y0) * t
                if c.glide >= 1:
                    self._land(i)
        for p in self._panels:
            if not p.shown:
                busy = True
                if self._cols[p.col].glide >= 1 and not self._stale_column(p.col) and self._clear(p):
                    p.shown = True
                    p.enter, p.fade = (1.0, 0.0) if self.reduced else (0.0, 0.0)
                    if self.arrived:
                        col = self._cols[p.col]
                        self.arrived(p.kind, QPointF(col.x + col.w / 2, p.y1 + p.lay.h / 2))
                else:
                    continue
            if p.out:
                continue
            if p.enter < 1:
                busy = True
                p.enter = 1.0 if self.reduced else min(1.0, p.enter + dt / ENTER_S)
            if p.fade < 1:
                busy = True
                p.fade = min(1.0, p.fade + dt / (REDUCED_S if self.reduced else ENTER_S * 0.35))
            if p.flash > 0:
                busy = True
                p.flash = max(0.0, p.flash - dt / FLASH_S)
                self._mark(self._flash_rect(p))
            if p.kind == "music":
                self._tick_music(p, dt)
        return busy

    def _stale_column(self, i: int) -> bool:
        return any(p.col == i and p.out for p in self._panels)

    def _clear(self, p: _Panel) -> bool:
        a, b = p.y1, p.y1 + p.lay.h
        return not any(q is not p and q.shown and q.col == p.col and q.y < b and q.y + q.lay.h > a
                       for q in self._panels)

    def _elapsed(self) -> float:
        d = self._data["music"]
        t = d["position"]
        if d["playing"] and d["at"]:
            t += max(0.0, self._clock() - d["at"])
        return min(t, d["length"]) if d["length"] else t

    def _sounding(self) -> bool:
        d = self._data["music"]
        return d["playing"] and not (d["length"] and self._elapsed() >= d["length"])

    def playing(self) -> bool:
        """A song's panel is up and its bar moves, so step() must be called even when all else is still."""
        return any(q.kind == "music" for q in self._panels) and self._sounding()

    def _tick_music(self, p: _Panel, dt: float) -> None:
        r, live = self._rect(p), p.lay.live
        sec = int(self._elapsed())
        if sec != self._sec and "bar" in live:
            self._sec = sec
            self._mark(live["bar"].translated(r.topLeft()))
        if "eq" in live and not self.reduced and self._sounding():
            self._eq_wait += dt
            if self._eq_wait >= 1 / EQ_FPS - 1e-6:
                self._eq_wait = 0.0
                self._eq_t += 1 / EQ_FPS
                self._mark(live["eq"].translated(r.topLeft()))

    # ── repaint bookkeeping ──

    @staticmethod
    def _colours():
        return C.BG, C.PRI, C.TEXT, C.TEXT_MED, C.WHITE, C.ACC, C.ACC2, C.GREEN, C.RED

    def _rect(self, p: _Panel) -> QRectF:
        """Where the panel is right now, including its slide."""
        if p.lay is None or not 0 <= p.col < len(self._cols):
            return QRectF()
        c, away = self._cols[p.col], 1.0 - _ease_out(p.enter)
        return QRectF(c.x + c.dx * away, p.y + c.dy * away, p.lay.w, p.lay.h)

    def _bounds(self, p: _Panel) -> QRectF:
        return self._rect(p) if p.shown else QRectF()

    def _sig(self, p: _Panel):
        r = self._bounds(p)
        return p.shown, r.x(), r.y(), r.width(), r.height(), p.fade, p.enter, p.version

    def _flash_rect(self, p: _Panel) -> QRectF:
        r, s = self._rect(p), self.scale
        return QRectF(r.left(), r.top(), r.width(), 18 * s)

    def _mark(self, r: QRectF) -> None:
        if not r.isEmpty():
            self._region += r.adjusted(-2, -2, 2, 2).toAlignedRect()

    def dirty(self) -> QRegion:
        r, self._region = self._region, QRegion()
        return r

    # ── painting ──

    def paint(self, p: QPainter, clip: QRectF) -> None:
        dev = p.device()
        dpr = dev.devicePixelRatioF() if dev else 1.0
        for q in self._panels:
            r = self._bounds(q)
            if r.isEmpty() or not r.adjusted(-2, -2, 2, 2).intersects(QRectF(clip)):
                continue
            if q.pix is None or q.pix.devicePixelRatioF() != dpr:
                q.pix = _render(q.lay, dpr)
            p.save()
            self._paint_panel(p, q, r, dpr)
            p.restore()

    def _paint_panel(self, p: QPainter, q: _Panel, r: QRectF, dpr: float) -> None:
        s = self.scale
        # On whole device pixels, so the text stays as sharp as it was drawn.
        at = QPointF(round(r.x() * dpr) / dpr, round(r.y() * dpr) / dpr)
        full = max(0.0, min(1.0, q.fade)) * p.opacity()
        p.setOpacity(full)
        seen = r.height()
        if q.enter < 1:
            seen = round(r.height() * _smooth(min(1.0, q.enter / 0.9)))
            p.setOpacity(full * 0.16)
            p.drawPixmap(QPointF(at.x(), at.y() + seen), q.pix,
                         QRectF(0, seen * dpr, q.pix.width(), q.pix.height() - seen * dpr))
            p.setOpacity(full)
            p.drawPixmap(at, q.pix, QRectF(0, 0, q.pix.width(), seen * dpr))
            tone = _tone(q.lay.tone) or QColor(C.PRI)
            tail = min(seen, 46 * s)
            g = QLinearGradient(0, at.y() + seen - tail, 0, at.y() + seen)
            g.setColorAt(0, with_alpha(tone, 0.0))
            g.setColorAt(1, with_alpha(tone, 0.30))
            p.fillRect(QRectF(at.x() + 1, at.y() + seen - tail, r.width() - 2, tail), g)
            p.fillRect(QRectF(at.x() + 1, at.y() + max(0, seen - 2 * s), r.width() - 2, 2 * s), QColor(C.WHITE))
            p.setClipRect(QRectF(at.x(), at.y(), r.width(), seen), Qt.ClipOperation.IntersectClip)
        else:
            p.drawPixmap(at, q.pix)
        p.translate(at)
        if q.kind == "music":
            self._paint_music(p, q.lay)
        if q.flash > 0:
            seg = _segment(q.lay)
            tone = _tone(q.lay.tone) or QColor(C.PRI)
            grow = 0.0 if self.reduced else (q.lay.w - 98 * s - seg.width()) * _smooth(q.flash)
            seg.setLeft(seg.left() - grow)
            g = QLinearGradient(0, 0, 0, 16 * s)
            g.setColorAt(0, with_alpha(tone, 0.45 * q.flash))
            g.setColorAt(1, with_alpha(tone, 0.0))
            p.fillRect(QRectF(seg.left(), 0, seg.width(), 16 * s), g)
            p.fillRect(seg, with_alpha(blend(C.WHITE, 0.6, tone), min(1.0, 1.4 * q.flash)))

    def _paint_music(self, p: QPainter, lay: _Layout) -> None:
        k, s, d = lay.pen, self.scale, self._data["music"]
        eq, bar = lay.live.get("eq"), lay.live.get("bar")
        if eq is not None:
            step, cell = max(3, round(9 * s)), max(2, round(5 * s))
            base, n = round(eq.top() + 28 * s), int((eq.width() + step - cell) // step)
            on, t = self._sounding(), self._eq_t
            col = with_alpha(C.PRI, 0.75 if on else 0.28)
            for i in range(n):
                v = 0.0
                if on:
                    v = abs(math.sin(i * 0.9 + t * 3.1) * math.sin(i * 0.37 - t * 2.3) + 0.35 * math.sin(i * 2.7 + t * 5.3))
                h = round((3 + 23 * min(1.0, v)) * s)
                p.fillRect(round(eq.left()) + i * step, base - h, cell, h, col)
        if bar is not None:
            now = self._elapsed()
            _cells(p, bar.left(), bar.top(), bar.width(), 9 * s, s, now / d["length"], C.PRI)
            face = k.font(17, mono=True)
            k.line(p, bar.left(), bar.top() + 13 * s, bar.width() / 2, 24 * s, _clock_text(now), face, C.TEXT)
            k.line(p, bar.left() + bar.width() / 2, bar.top() + 13 * s, bar.width() / 2, 24 * s,
                   _clock_text(d["length"]), face, C.TEXT_MED, "r")
