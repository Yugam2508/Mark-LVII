"""
Self-test for the big screen's living core (gui/bigscreen_core.py): what it draws, and that it stays inside its square,
settles when motion is reduced, follows the theme and survives bad input.

    python -m core._bigscreen_core_tests

Draws into images only; no window, no sound, no files.
"""
from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PyQt6.QtGui import QImage, QPainter  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from gui import theme  # noqa: E402
from gui.bigscreen_core import STATES, LivingCore  # noqa: E402

_app = QApplication.instance() or QApplication([])
_ok = _fail = 0
R, SIZE = 100, 400


def check(name: str, cond, detail="") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


def shot(core: LivingCore) -> np.ndarray:
    """The picture on nothing, as (row, column, BGRA)."""
    img = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    core.paint(p, SIZE / 2, SIZE / 2, R)
    p.end()
    bits = img.constBits()
    bits.setsize(img.sizeInBytes())
    return np.frombuffer(bits, np.uint8).reshape(SIZE, SIZE, 4).astype(int)


def level(t: float) -> float:
    return abs(math.sin(7 * t))


def run(core: LivingCore, state: str, seconds: float = 2.0) -> LivingCore:
    for i in range(int(seconds * 60)):
        core.step(1 / 60, state, level(i / 60))
    return core


_yy, _xx = np.mgrid[0:SIZE, 0:SIZE] + 0.5
FAR = np.hypot(_xx - SIZE / 2, _yy - SIZE / 2) > LivingCore.EXTENT * R + 1


def test_states() -> None:
    pics = {}
    for s in STATES:
        c = run(LivingCore(), s)
        c.pulse(0.7)
        c.step(0.1, s, 1.0)
        pics[s] = shot(c)
        check(f"{s}: something is drawn", (pics[s][..., 3] > 20).sum() > 500, (pics[s][..., 3] > 20).sum())
        check(f"{s}: nothing beyond EXTENT", not pics[s][FAR].any(), pics[s][FAR].max())
        worst = (pics[s][..., :3].max(axis=2) - pics[s][..., 3]).max()
        check(f"{s}: colours fit their alpha", worst <= 1, worst)
    names = list(STATES)
    least = min((np.abs(pics[a] - pics[b])[..., :3].sum() / SIZE ** 2, a, b)
                for i, a in enumerate(names) for b in names[i + 1:])
    check("every state looks different", least[0] > 2, least)
    b, g, r = (pics["listening"][..., i].sum() for i in range(3))
    check("listening is green", g > r and g > b, (r, g, b))
    b, g, r = (pics["thinking"][..., i].sum() for i in range(3))
    check("thinking is amber", r > g > b, (r, g, b))
    check("sleeping is much dimmer than speaking",
          pics["sleeping"][..., :3].sum() * 2 < pics["speaking"][..., :3].sum())


def test_edge() -> None:
    worst = 0
    for s in ("speaking", "listening", "thinking"):
        c = run(LivingCore(), s, 1.0)
        for i in range(24):
            if i % 6 == 0:
                c.pulse(i)
            c.step(0.05, s, 1.0 if i % 8 < 4 else 0.0)
            worst = max(worst, shot(c)[FAR].max())
    check("loud moments and pulses stay inside too", worst == 0, worst)


def test_sound() -> None:
    for s in ("speaking", "listening"):
        quiet, loud = LivingCore(), LivingCore()
        for _ in range(60):
            quiet.step(1 / 60, s, 0.0)
            loud.step(1 / 60, s, 0.9)
        a, b = shot(quiet), shot(loud)
        check(f"{s}: the real level shows", np.abs(a - b)[..., :3].sum() / SIZE ** 2 > 2)


def test_fades() -> None:
    c = run(LivingCore(), "idle")
    before, biggest = shot(c)[..., :3], 0.0
    whole = np.abs(before - shot(run(LivingCore(), "thinking"))[..., :3]).mean()
    for _ in range(40):
        c.step(1 / 60, "thinking", 0.0)
        now = shot(c)[..., :3]
        # Blocks, not pixels: moving dots differ everywhere, a jump in light does not hide in an average.
        d = np.abs(now.reshape(20, 20, 20, 20, 3).mean((1, 3)) - before.reshape(20, 20, 20, 20, 3).mean((1, 3)))
        biggest, before = max(biggest, d.mean()), now
    check("idle to thinking is a fade, not a cut", biggest < whole * 0.35, (biggest, whole))


def test_quality() -> None:
    c = run(LivingCore(), "idle")
    c.step(0.0, "idle", 0.0)
    light = [shot(c)[..., :3].mean()]
    for q in (1, 0, 2):
        c.quality = q
        for _ in range(150):
            c.step(1 / 60, "idle", 0.0)
            if _ % 10 == 0:
                light.append(shot(c)[..., :3].mean())
    check("changing quality keeps the brightness", max(light) < 1.25 * min(light), (min(light), max(light)))


def test_reduced() -> None:
    pics = []
    for s in STATES:
        c = LivingCore(reduced=True)
        moved = [c.step(1 / 30, s, level(i / 30)) for i in range(150)]
        check(f"reduced {s}: settles", not any(moved[-30:]))
        a = shot(c)
        c.pulse(1.0)
        check(f"reduced {s}: then holds still", not c.step(1 / 30, s, 1.0) and (shot(c) == a).all())
        pics.append(a)
    least = min(np.abs(a - b)[..., :3].sum() / SIZE ** 2 for i, a in enumerate(pics) for b in pics[i + 1:])
    check("reduced: the states still differ", least > 2, least)
    c = run(LivingCore(), "speaking")
    c.reduced = True
    check("reduced can be switched on live", not [c.step(1 / 30, "speaking", 0.5) for _ in range(150)][-1])
    c.reduced = False
    check("and off again", c.step(1 / 30, "speaking", 0.5))
    c = run(LivingCore(), "offline", 4)
    check("offline comes to rest", not c.step(1 / 60, "offline", 0.0))


def test_theme() -> None:
    old = theme.C.PRI
    c = LivingCore(reduced=True)
    for _ in range(150):
        c.step(1 / 30, "idle", 0.0)
    a = shot(c)
    try:
        theme.apply_ui_accent("#ff40c0")
        check("a new accent asks for a repaint", c.step(1 / 30, "idle", 0.0))
        b = shot(c)
        check("and changes the colours", np.abs(a - b)[..., :3].sum() / SIZE ** 2 > 2 and b[..., 2].sum() > b[..., 1].sum())
    finally:
        theme.apply_ui_accent(theme.DEFAULT_UI_COLOR if old == theme.DEFAULT_UI_COLOR else old)
    c.step(1 / 30, "idle", 0.0)
    check("and back", (shot(c) == a).all() and theme.C.PRI == old)


def test_bad_input() -> None:
    c = LivingCore()
    nan, inf = float("nan"), float("inf")
    try:
        for s in ("speaking", "listening", "nonsense", "", "thinking"):
            for lv in (nan, 5, -1, inf, None):
                for dt in (0, 1e6, -3, nan, 0.016):
                    c.step(dt, s, lv)
            pic = shot(c)
            check(f"bad levels and times are safe ({s or 'empty'})", not pic[FAR].any() and pic.any())
        c.pulse(nan)
        c.pulse(1e9)
        img = QImage(50, 50, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        for r in (0, -5, nan, 1, 20):
            c.paint(p, 25, 25, r)
        p.end()
        check("odd sizes are safe", True)
    except Exception as e:                                   # noqa: BLE001 - the failure is the result
        check("bad input is safe", False, repr(e))
    c = run(LivingCore(), "idle")
    a = c._ph["spin"]
    c.step(3600, "idle", 0.0)
    check("a long stall does not leap", abs(c._ph["spin"] - a) < 0.1)


def test_speed() -> None:
    img = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0xFF00060A)
    p = QPainter(img)
    for q, most in ((2, 90), (1, 70), (0, 50)):              # ten times the target: only a real slip fails here
        c = LivingCore()
        c.quality = q
        run(c, "speaking", 1.5)
        took = []
        for i in range(30):
            t = time.perf_counter()
            c.step(1 / 60, "speaking", level(i / 60))
            c.paint(p, 960, 540, 300)
            took.append((time.perf_counter() - t) * 1000)
        ms = float(np.median(took))
        check(f"quality {q}: a frame takes {ms:.1f} ms", ms < most)
    p.end()


if __name__ == "__main__":
    for t in (test_states, test_edge, test_sound, test_fades, test_quality, test_reduced, test_theme,
              test_bad_input, test_speed):
        t()
    print(f"\n{_ok} passed, {_fail} failed")
    sys.exit(1 if _fail else 0)
