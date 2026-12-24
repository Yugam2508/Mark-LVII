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

def c(name: str, *args) -> tuple:
    return "call", name, args


def e(text: str) -> tuple:
    return parse(text, S)[1][0]


def vec(*entries: str) -> tuple:
    return c("vec", *map(e, entries))


def mat(*rows_: str) -> tuple:
    return c("mat", *(c("row", *map(e, r.split(","))) for r in rows_))


def eq(*parts) -> tuple:
    return "rel", parts, ("=",) * (len(parts) - 1)


A, B, x, y, M = e("a"), e("b"), e("x"), e("y"), mat("1, 2", "3, 4")
va, vb, vF = c("arrow", A), c("arrow", B), c("arrow", ("sym", "F_net"))
for tree, plain, spoken in (
        (vec("1", "2", "3"), "(1, 2, 3)", "the vector one, two, three"),
        (M, "[1, 2; 3, 4]", "the matrix with rows one, two, and three, four"),
        (c("dot", va, vb), "a · b", "a dot b"), (c("cross", va, vb), "a × b", "a cross b"),
        (c("dot", va, c("cross", vb, ("-", va, vb))), "a · (b × (a − b))", None),
        (c("cross", ("neg", va), ("*", e("2"), vb)), "(−a) × 2b", None),
        (("*", e("2"), c("dot", va, vb)), "2(a · b)", "two times open bracket a dot b close bracket"),
        (("+", c("dot", va, vb), c("dot", va, va)), "a · b + a · a", None),
        (("^", c("dot", va, vb), e("2")), "(a · b)²", None),
        (("/", c("dot", va, vb), ("*", c("norm", va), c("norm", vb))), "(a · b)/(|a| |b|)",
         "a dot b, all over the length of a times the length of b"),
        (c("norm", va), "|a|", "the length of a"), (c("norm", ("+", va, vb)), "|a + b|", "the length of open bracket a plus b close bracket"),
        (c("det", x), "det x", "the determinant of x"), (c("det", ("+", x, y)), "det(x + y)", None),
        (c("det", M), "det[1, 2; 3, 4]", "the determinant of the matrix with rows one, two, and three, four"),
        (("*", c("det", x), y), "det(x) y", None), (("^", c("det", M), e("2")), "(det[1, 2; 3, 4])²", None),
        (c("inv", x), "x⁻¹", "x inverse"), (c("transpose", x), "xᵀ", "x transposed"), (c("transpose", c("inv", x)), "(x⁻¹)ᵀ", "x inverse transposed"),
        (c("inv", ("*", x, y)), "(xy)⁻¹", "open bracket x y close bracket inverse"), (c("inv", M), "[1, 2; 3, 4]⁻¹", None),
        (("*", c("transpose", x), y), "xᵀy", None),
        (c("tr", x), "tr x", "the trace of x"), (c("tr", ("+", x, y)), "tr(x + y)", None),
        (c("eye", e("3")), "I₃", "the identity matrix"), (c("eye", e("n + 1")), "I", "the identity matrix"),
        (vF, "Fₙₑₜ", "F net"), (("*", e("2"), va), "2a", "two a"), (("^", va, e("2")), "a²", "a squared"),
        (c("hat", ("sym", "i")), "î", "i hat"), (c("hat", ("sym", "k")), "k\u0302", "k hat"), (c("hat", c("arrow", ("sym", "n"))), "n\u0302", "n hat"),
        (c("hat", ("+", va, vb)), "unit(a + b)", None),
        (c("angle", va, vb), "∠(a, b)", "the angle between a and b"),
        (("unit", vec("1", "-2"), "N"), "(1, −2) N", "the vector one, minus two newtons"),
        (("*", ("unit", e("3"), "kg"), vec("1", "2")), "3 kg (1, 2)", None), (("*", x, vec("1", "2")), "x (1, 2)", "x times the vector one, two"),
        (("+", vec("1", "2"), vec("3", "4")), "(1, 2) + (3, 4)", "the vector one, two, plus the vector three, four"),
        (("*", M, vec("1", "2")), "[1, 2; 3, 4] (1, 2)", "the matrix with rows one, two, and three, four, times the vector one, two"),
        (c("vec"), "()", "the empty vector"), (c("mat", c("row", x, y), c("row", x)), "[x, y; x]", None), (c("mat"), "[]", None)):
    check(f"plain: {plain}", fm.plain(tree) == plain, fm.plain(tree))
    if spoken:
        check(f"spoken: {spoken}", fm.spoken(tree) == spoken, fm.spoken(tree))


def box(tree, small: bool = False):
    return fm._box(fm._norm(tree), fm._Style(100, 100, small))


mid = fm._axis(100)
for name, tree in (("a column", vec("1", "x^2", "3/4")), ("a matrix", M), ("a determinant", c("det", M)), ("a column with a unit", ("unit", vec("1", "2"), "N"))):
    b = box(tree)
    check(f"{name} is centred on the axis", abs((b.h - mid) - (b.d + mid)) < 1, (b.h, b.d, mid))
check("a column is higher than wide, a long vector a row", box(vec("1", "2", "3")).h > 100 and box(vec(*"1234567")).h < 100)
check("a vector is a row in a power and in a fraction", box(vec("1", "2", "3"), True).h < 100 and box(("/", vec("1", "2", "3"), x)).h < box(vec("1", "2", "3")).h)
lefts = [o[1] for o in box(mat("1, 2", "3, 4", "5, 6")).ops if o[0] == "t"]
check("columns stand under each other", max(lefts[:3]) - min(lefts[:3]) < 1 and max(lefts[3:]) - min(lefts[3:]) < 1 and lefts[3] > lefts[0] + 50, lefts)
lines = [o[2] for o in box(vec("1", "x^2", "3/4", "y")).ops if o[0] == "t" and o[3] in ("1", "x", "y")]
check("rows are evenly spaced", abs((lines[2] - lines[0]) / 3 - (lines[1] - lines[0])) < 1, lines)
check("the arrow makes a symbol higher, not much wider", box(va).h > box(A).h + 10 and box(va).w < box(A).w + 10)
check("the arrow is over the letter, not the subscript", max(px for o in box(vF).ops if o[0] == "p" for px, _y in o[1]) < box(e("m")).w * 1.2)
check("a hat takes the place of the arrow", len(box(c("hat", va)).ops) == 2 == len(box(va).ops))
check("bars round vector symbols are equally tall", box(c("norm", va)).h == box(c("norm", vb)).h)
check("bars are as tall as a column", box(c("norm", vec("1", "2", "3"))).h > box(vec("1", "2", "3")).h)

many = [str(i) for i in range(1, 61)]
sum_, big = vec("1", "-2", "3/4"), mat(*(",".join(str(i * j) for i in range(1, 16)) for j in range(1, 16)))
for i in range(14):
    sum_ = ("+", sum_, vec(str(i), "a", "-2"))
turn = mat("cos(theta), -sin(theta)", "sin(theta), cos(theta)")
for name, tree in (
        ("a long sum of columns", eq(x, sum_)), ("a vector with 60 entries", eq(x, vec(*many))), ("a big matrix", eq(x, big)), ("big matrices in a row", ("*", big, big)),
        ("a tall matrix", c("mat", *(c("row", e(n)) for n in many))), ("a chain", eq(("*", turn, vec("x", "y")), *[vec("x cos(theta) - y sin(theta)", "x")] * 5)),
        ("wide entries", vec(" + ".join(f"x^{i}" for i in range(2, 40)), "1")), ("an empty vec", c("vec")), ("an empty mat", c("mat")), ("empty rows", c("mat", c("row"), c("row"))),
        ("ragged rows", c("mat", c("row", x, y), c("row", x), y)), ("a lone row", c("row", x, y)), ("a vec of vecs", c("vec", vec("1", "2"), M)),
        ("an arrow over a sum", c("arrow", ("+", x, y))), ("a hat over a column", c("hat", vec("1", "2"))), ("an identity without a size", ("^", c("eye"), e("2"))),
        ("powers", eq(("^", vF, e("2")), ("^", M, e("2")), c("transpose", M), c("inv", c("transpose", va)), ("^", x, M))),
        ("no arguments", c("norm")), ("a derivative", eq(vF, c("diff", c("arrow", ("sym", "p")), e("t"))))):
    img = np.asarray(Image.open(fm.draw("T", [{"tree": tree}], path=TMP / "v.png")).convert("RGB")).astype(int)
    edges = np.concatenate([part.reshape(-1, 3) for part in (img[:8], img[-8:], img[:, :8], img[:, -8:])])
    ink = (np.abs(img - img[2, 2]).max(axis=2) > 60).sum()
    check(f"{name}: drawn, nothing cut off", np.abs(edges - img[2, 2]).max() < 12 and ink > 300 and img.shape[0] <= 2 * fm.H_MAX, img.shape)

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
