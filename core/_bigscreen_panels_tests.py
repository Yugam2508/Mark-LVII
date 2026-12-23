"""
Self-test for gui/bigscreen_panels.py: where panels sit, how they move, and what gets repainted.

    python -m core._bigscreen_panels_tests

Draws to off-screen images with invented data and a fake clock. Not covered: how it looks, and
real frame times on a real monitor.
"""
from __future__ import annotations

import itertools
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtCore import QPointF, QRectF  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from gui import bigscreen_panels as B  # noqa: E402
from gui.theme import C  # noqa: E402

_ok = _fail = 0
NOW = 1_766_500_000.0
LONG = "An extremely long title that goes on well past anything a panel could show in two lines " * 3
DATA = {
    "today": {"day": "Wednesday 23 December", "weather": "Rain from 3 pm until about 5.", "condition": "AMBER",
              "next": {"time": "14:00", "title": LONG, "in_min": 42, "note": "Leave by 13:25"},
              "items": [{"time": "16:30", "text": "தமிழ் வகுப்பு", "kind": "event", "level": 1},
                        {"time": "", "text": LONG, "kind": "todo", "level": 1},
                        {"time": "18:00", "text": "和妈妈吃晚饭" * 12, "kind": "event", "level": 1},
                        {"time": "23:59", "text": "Paper due", "kind": "deadline", "level": 3}] * 3},
    "home": {"ac": {"on": True, "setpoint": 24, "room": 26.4, "mode": "cool", "next": "Off at 23:30"},
             "devices": [{"name": n, "on": i % 2 == 0, "level": 60 if i == 0 else None}
                         for i, n in enumerate(["Lamp", "客厅灯", "Fan", LONG, "TV", "Heater"])],
             "presence": "At home", "health": [{"name": "Hub", "level": "ok", "text": ""},
                                               {"name": "Backup", "level": "warn", "text": LONG}]},
    "tasks": {"running": [{"title": LONG, "status": "running", "progress": p, "note": "Reading", "minutes": 12,
                           "kind": "task"} for p in (0.6, None, 0.0, 1.0)],
              "done": [{"title": "Sorted files", "ago": "8 min ago"}] * 4},
    "research": {"headline": LONG, "task": {"title": "Checking", "progress": 0.3, "note": "7 of 20"},
                 "papers": [{"title": LONG, "authors": "A. Tan, 李明", "why": "Tests your claim"}] * 5,
                 "sections": [{"title": "Open", "lines": ["One", LONG]}]},
    "music": {"title": LONG, "artist": "Debussy", "app": "Spotify", "playing": True, "position": 100,
              "length": 300, "at": NOW},
}
SIZES = [(1920, 1080, 1.0), (3840, 2160, 2.0), (1366, 768, 0.711), (1080, 1920, 1.0), (1080, 1920, 1.78),
         (820, 580, 0.54), (640, 900, 0.6)]


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        print(f"  FAIL {name} {detail}")


def geometry(w, h, s):
    m = 30 * s
    area = QRectF(m, 70 * s, w - 2 * m, h - 150 * s)
    if w > h:
        q = min(w * 0.42, area.height())
        return area, QRectF((w - q) / 2, area.center().y() - q / 2, q, q)
    q = min(w * 0.75, h * 0.45)
    return area, QRectF((w - q) / 2, area.top(), q, q)


def deck(size=(1920, 1080, 1.0), data=DATA, want=(), reduced=False):
    d = B.Deck(reduced=reduced)
    d.now = NOW
    d._clock = lambda: d.now
    d.set_area(*geometry(*size), size[2])
    for k, v in data.items():
        d.set_data(k, v)
    d.set_wanted(list(want))
    return d


def run(d, seconds=3.0, each=None, dt=1 / 30):
    for _ in range(int(seconds / dt)):
        d.now += dt
        moving = d.step(dt)
        if each:
            each(moving)


def rects(d):
    return {p.kind: d._rect(p) for p in d._panels if p.shown}


def overlapping(rs):
    return any(a.adjusted(0.5, 0.5, -0.5, -0.5).intersects(b) for a, b in itertools.combinations(rs, 2))


def image(w=1920, h=1080):
    im = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(QColor(C.BG))
    return im


def draw(d, im, region=None):
    p = QPainter(im)
    if region is not None:
        p.setClipRegion(region)
        p.fillRect(im.rect(), QColor(C.BG))
    d.paint(p, QRectF(region.boundingRect()) if region is not None else QRectF(im.rect()))
    p.end()


def test_every_subset_and_size():
    for size in SIZES:
        area, core = geometry(*size)
        for n in range(1, 6):
            for want in itertools.combinations(B.KINDS, n):
                d = deck(size, want=want)
                run(d, 1.6, dt=0.1)
                rs = rects(d)
                tag = f"{size} {want}"
                check("something is up " + tag, rs)
                check("no panel on another " + tag, not overlapping(rs.values()), rs)
                check("no panel on the core " + tag, not any(r.intersects(core) for r in rs.values()), rs)
                check("inside the area " + tag, all(area.adjusted(-1, -1, 1, 1).contains(r) for r in rs.values()), rs)
        check(f"four at once on a wide screen {size}", size[0] < size[1] or size[0] < 1000 or len(rects(
            _settled(size, B.KINDS))) == 4)


def _settled(size, want):
    d = deck(size, want=want)
    run(d, 2, dt=0.1)
    return d


def test_text_stays_inside():
    real, seen = B._Pen.line, []

    def line(self, p, x, y, w, h, text, face, col, align="l"):
        used = real(self, p, x, y, w, h, text, face, col, align)
        left = x + {"l": 0, "c": (w - used) / 2, "r": w - used}[align]
        if used:
            seen.append((left, y, left + used, y + h, text))
        return used
    B._Pen.line = line
    try:
        for s, w, room in itertools.product((0.6, 1.0, 2.0), (320, 500), (170, 240, 420, 5000)):
            for kind in B.KINDS:
                data = B._clean(kind, DATA[kind])
                lay = B._arrange(kind, data, B._build(kind, data, s, w * s), w * s, room * s)
                seen.clear()
                B._render(lay, 1.0)
                pad = B._PAD * s
                bad = [t for t in seen if t[0] < pad - 1 or t[2] > w * s - pad + 1 or t[1] < 0 or t[3] > lay.h + 1]
                tag = f"{kind} s={s} w={w} h={room}"
                check("text inside the panel " + tag, not bad, bad[:2])
                check("within the height given " + tag, lay.h <= room * s, lay.h)
                if room == 240 and kind in ("today", "tasks", "research"):
                    check("what was left out is counted " + tag, any(t[4].startswith("+") and t[4].endswith(" more")
                                                                    for t in seen), [t[4] for t in seen])
                rows = sorted((t[1], t[3]) for t in seen if t[0] < pad + 1)
                check("lines do not sit on each other " + tag,
                      all(b[0] - a[0] > 12 * s for a, b in zip(rows, rows[1:]) if b[0] != a[0]), rows)
    finally:
        B._Pen.line = real


def test_more_counts_every_missing_row():
    items = [{"time": "", "text": f"item {i}", "kind": "todo", "level": 1} for i in range(9)]
    said, real = [], B._Pen.line
    B._Pen.line = lambda self, p, x, y, w, h, text, *a: said.append(text) or real(self, p, x, y, w, h, text, *a)
    try:
        for room in range(180, 520, 20):
            said.clear()
            B._render(B._fit(B._build("today", B._clean("today", {"items": items}), 1, 500), 500, room), 1)
            shown = sum(t.startswith("item") for t in said)
            more = sum(int(t[1:].split()[0]) for t in said if t.startswith("+"))
            check(f"shown and left out add up at {room}", shown + more == 9, (shown, more))
    finally:
        B._Pen.line = real


def test_sides():
    d = deck(want=["today", "home", "tasks", "music"])
    run(d)
    side = {k: r.center().x() > 960 for k, r in rects(d).items()}
    check("right, left, right, left", side == {"today": True, "home": False, "tasks": True, "music": False}, side)
    d.set_wanted(["research", "music", "tasks", "home"])
    clash = []
    run(d, 3, lambda _m: clash.append(overlapping(rects(d).values())))
    after = {k: r.center().x() > 960 for k, r in rects(d).items()}
    check("those that stay keep their side", all(after[k] == side[k] for k in ("home", "tasks", "music")), after)
    check("the new one takes the free place", after.get("research") is True, after)
    check("no overlap at any moment", not any(clash))


def test_never_overlap_while_changing():
    d = deck(want=["today"])
    steps = [["today", "home", "tasks"], ["tasks", "music", "home", "research"], ["today"], ["music", "today"],
             ["research", "tasks", "today", "music"], [], ["home"], ["today", "home"], ["home", "music", "tasks"]]
    core, bad = geometry(1920, 1080, 1.0)[1], []

    def look(_m):
        rs = rects(d)
        if overlapping(rs.values()) or any(r.intersects(core) for r in rs.values()):
            bad.append((d._want, rs))
    for i, want in enumerate(steps * 2):
        d.set_wanted(want)
        run(d, 0.2 if i % 3 else 0.9, look)
        d.set_data("tasks", DATA["tasks"] if i % 2 else {"running": DATA["tasks"]["running"][:1]})
        d.set_data("today", None if i % 2 else DATA["today"])
        run(d, 0.15, look)
    check("nothing touches, whatever changes mid-move", not bad, bad[:1])
    run(d)
    check("ends with what was asked for", set(rects(d)) == set(steps[-1]), rects(d))


def test_dirty_covers_every_change():
    for reduced in (False, True):
        d = deck(want=["today", "music"], reduced=reduced)
        kept, worst = image(), []

        def frame(_m, d=d, kept=kept, worst=worst):
            draw(d, kept, d.dirty())
            full = image()
            draw(d, full)
            worst.append(full == kept)
        events = [lambda: None, lambda: d.set_wanted(["today", "music", "tasks"]),
                  lambda: d.set_data("today", {"day": "Thursday", "items": DATA["today"]["items"][:2]}),
                  lambda: d.set_wanted(["home", "tasks"]), lambda: d.set_area(*geometry(1366, 768, 0.711), 0.711),
                  lambda: setattr(C, "PRI", "#40ff90"), lambda: d.set_wanted([])]
        old = C.PRI
        try:
            for e in events:
                e()
                run(d, 0.8, frame, dt=0.05)
        finally:
            C.PRI = old
        check(f"repainting only dirty() equals a full repaint, reduced={reduced}", all(worst),
              f"{worst.count(False)} of {len(worst)} frames differ, first {worst.index(False) if False in worst else ''}")


def test_goes_quiet():
    d = deck(want=["today", "home", "tasks", "research"])
    run(d)
    d.dirty()
    check("still when nothing moves", not any(d.step(1 / 60) for _ in range(120)))
    check("and nothing to repaint", d.dirty().isEmpty())
    d.set_data("today", DATA["today"])
    check("the same data again is not a change", not d.step(1 / 60))
    changed = dict(DATA["today"], next=dict(DATA["today"]["next"], in_min=41))
    d.set_data("today", changed)
    check("the countdown is redrawn", d.step(1 / 60) and not d.dirty().isEmpty())
    today = next(p for p in d._panels if p.kind == "today")
    check("but the clock moving on is not news", today.flash == 0)
    d.set_data("today", dict(changed, weather="Clear"))
    check("a real change lights the edge, without a new entrance",
          d.step(1 / 60) and today.flash > 0 and today.enter == 1)
    run(d)
    d.dirty()
    check("then still again", not d.step(1 / 60))


def test_music():
    d = deck(want=["music"])
    run(d)
    d.dirty()
    panel, hits = rects(d)["music"], []
    for _ in range(120):
        d.now += 1 / 60
        if d.step(1 / 60):
            hits.append(d.dirty().boundingRect())
    check("a playing song repaints rarely", 10 <= len(hits) <= 2 * (B.EQ_FPS + 2), len(hits))
    check("and only its own bars", hits and all(r.height() < panel.height() * 0.45 for r in hits), hits[:2])
    check("the bar moves by itself", 104 < d._elapsed() < 107, d._elapsed())
    p = d._panels[0]
    v = p.version
    d.set_data("music", dict(DATA["music"], position=200, at=d.now))
    d.step(1 / 60)
    check("a new playhead does not redraw the panel", p.version == v and p.flash == 0 and not d.dirty().isEmpty())
    d.now += 500
    run(d, 0.5)
    d.dirty()
    check("it stops at the end", d._elapsed() == 300 and not d.step(1 / 60))
    d.set_data("music", dict(DATA["music"], playing=False, at=d.now))
    run(d)
    d.dirty()
    check("paused is still", not any(d.step(1 / 60) for _ in range(60)))


def test_reduced():
    d = deck(want=["today", "music"], reduced=True)
    xs, fades = set(), []

    def look(_m):
        for p in d._panels:
            if p.shown:
                xs.add((p.kind, d._rect(p).x(), d._rect(p).y()))
                fades.append(p.fade)
    run(d, 0.3, look, dt=1 / 60)
    check("no slide", len(xs) == 2, xs)
    check("a fade instead", any(0 < f < 1 for f in fades) and fades[-1] == 1)
    run(d)
    d.dirty()
    n = 0
    for _ in range(120):
        d.now += 1 / 60
        n += d.step(1 / 60)
        d.dirty()
    check("no equaliser, only the seconds", 1 <= n <= 3, n)


def test_plain_text():
    markup = "<b>bold</b> <img src='x'> &amp; **md**"
    said, real = [], B._Pen.line
    B._Pen.line = lambda self, p, x, y, w, h, text, *a: said.append(text) or real(self, p, x, y, w, h, text, *a)
    try:
        for kind, data in (("today", {"next": {"title": markup}}), ("home", {"devices": [{"name": markup, "on": True}]}),
                           ("tasks", {"running": [{"title": markup}]}), ("research", {"papers": [{"title": markup}]}),
                           ("music", {"title": markup})):
            said.clear()
            B._render(B._fit(B._build(kind, B._clean(kind, data), 1, 900), 900, 900), 1)
            check(f"markup is shown as typed in {kind}", markup in " ".join(said), said)      # a wide font wraps it
    finally:
        B._Pen.line = real
    check("one line, no control or reordering characters", B._text("a\nb\x00\u202ec\u2028d") == "a b c d", repr(B._text("a\nb\x00\u202ec\u2028d")))


def test_bad_data():
    junk = [None, {}, [], "text", 5, {"next": "x", "items": "y", "ac": [], "devices": [None, 3], "health": {},
            "running": [{"title": "t", "progress": "nan", "minutes": "many"}], "papers": [{}], "task": 7,
            "sections": [{"lines": None}, {"title": "a", "lines": [None, {}, "ok"]}], "title": None,
            "length": float("inf"), "position": -5, "playing": "yes"},
            {"ac": {"on": None, "setpoint": None, "room": None}, "next": {"in_min": 10 ** 9, "title": "😀" * 300}}]
    for kind, data in itertools.product(B.KINDS, junk):
        d = deck(data={kind: data}, want=[kind])
        run(d, 1, dt=0.1)
        try:
            draw(d, image())
            check(f"{kind} survives {str(data)[:20]}", rects(d)[kind].height() > 60)
        except Exception as e:      # noqa: BLE001 - the failure is the finding
            check(f"{kind} survives {str(data)[:40]}", False, repr(e))
    d = deck()
    d.set_wanted(["nonsense", "today", "today"])
    d.set_data("nonsense", {})
    run(d)
    check("unknown and repeated names are ignored", set(rects(d)) == {"today"})


def test_arrived_and_hit():
    d, came = deck(want=["today", "home"]), []
    d.arrived = lambda k, at: came.append((k, at))
    run(d)
    rs = rects(d)
    check("told once for each arrival", [k for k, _ in came] == ["today", "home"], came)
    check("at the centre it will have", all((rs[k].center() - at).manhattanLength() < 2 for k, at in came))
    check("hit finds a panel", d.hit(rs["home"].center()) == "home" and d.hit(QPointF(960, 540)) == "")
    d.set_wanted(["today"])
    d.step(1 / 60)
    check("a leaving panel is not hit", d.hit(rs["home"].center()) == "")
    d.set_wanted(["today", "home"])
    run(d)
    check("coming back halfway out is not an arrival", len(came) == 2 and "home" in rects(d))


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"bigscreen panels: {_ok} passed, {_fail} failed")
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
