"""
The drawing of formulas, and how they are written and said:  python -m plugins._tests_formula
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

from plugins import _formula as fm
from plugins._mathline import parse

TMP = Path(tempfile.mkdtemp())
S = "u v a s m g h theta x y n k r t v_0 v_max sigma mu T K d_1 L b c R".split()
FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def size(line: str, **row) -> tuple[int, int]:
    return Image.open(fm.draw("T", [{"tree": parse(line, S), **row}], path=TMP / "p.png")).size


for line, plain, spoken in (
        ("v^2 = u^2 + 2 a s", "v² = u² + 2as", "v squared equals u squared plus two a s"),
        ("x = 2 or x = 3", "x = 2 or x = 3", "x equals two or x equals three"),
        ("v = sqrt(2 g h)", "v = √(2gh)", "v equals the square root of two g h"),
        ("E = 1/2 * 2.0[kg] * (3[m/s])^2 = 9.0[kg m^2/s^2]", "E = ½ × 2.0 kg × (3 m/s)² = 9.0 kg m²/s²", None),
        ("h = 6.63e-34[J s]", "h = 6.63×10⁻³⁴ J s", None),
        ("theta = 30[deg]", "θ = 30°", "theta equals 30 degrees"),
        ("a - (b - c)", "a − (b − c)", None), ("(a + b) c", "(a + b)c", None), ("a/(b c)", "a/(bc)", None), ("(x^2)^3", "(x²)³", None),
        ("-(-3)", "−(−3)", None), ("sin(2x) y", "sin(2x) y", None)):
    tree = parse(line, S)
    check(f"plain: {line}", fm.plain(tree) == plain, fm.plain(tree))
    if spoken:
        check(f"spoken: {line}", fm.spoken(tree) == spoken, fm.spoken(tree))

check("a fraction is stacked", size("x = a/b")[1] > size("x = a b")[1])
check("a long line wraps instead of growing without end", size("y = " + " + ".join(f"x^{i}" for i in range(2, 40)))[0] < 4000)
rows = [{"tree": parse(line, S), "mark": mark, "note": note, "step": i + 1} for i, (line, mark, note) in enumerate((
    ("m g h = 1/2 m v^2", "right", ""), ("v^2 = g h", "wrong", "a factor of 2"), ("v = sqrt(g h)", "carried", ""), ("v = 14[m/s]", "unit", ""),
    ("x = 2", "one_of", ""), ("y = 1", "unknown", ""), ("int(x^2, x, 0, 1) = 1/3", "rounded", ""), ("sum(1/n^2, n, 1, inf)", "given", ""), ("x = 1", "now", "")))]
img = np.asarray(Image.open(fm.draw("Every mark", rows, path=TMP / "all.png", note="At the foot")).convert("RGB")).astype(int)
red = (img[..., 0] > 200) & (img[..., 1] < 110)
check("the wrong line stands out in red", red.sum() > 500)
check("nothing is cut off at the edge", (np.abs(img[:, :4] - img[2, 2]).max() < 12) and (np.abs(img[:, -4:] - img[2, 2]).max() < 12))
for name, bad in (("no rows", []), ("words", [{"text": "только слова"}]), ("a broken tree", [{"tree": ("what", 3), "text": "x"}]), ("None", None),
                  ("a deep one", [{"tree": parse("(" * 50 + "x" + "+1)" * 50, S)}]), ("sixty lines", rows * 7)):
    check(f"drawing {name} still gives a picture", Image.open(fm.draw("T", bad, path=TMP / "b.png")).size[0] > 100)
made = [fm.draw("T", rows[:1]) for _ in range(12)]
check("only the newest few pictures are kept", made[-1].exists() and not made[0].exists())
for f in made:
    f.unlink(missing_ok=True)
print(f"\n{len(FAILS)} failed" if FAILS else "\nall good")
sys.exit(1 if FAILS else 0)
