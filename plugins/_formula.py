"""
plugins/_formula.py — draws lines of working the way a textbook prints them.

    draw("Block on a ramp", [{"tree": parse("v^2 = u^2 + 2 a s"), "mark": "right", "step": 1}])     a PNG for player.show_image
    plain(tree)     "v² = u² + 2as"                          one line for the panel and the phone
    spoken(tree)    "v squared equals u squared plus two a s"

Vectors and matrices are calls too: vec(a, b, c), mat(row(a, b), row(c, d)), dot, cross, norm, det, inv, transpose, tr, eye,
angle, and arrow(x), hat(x) for a symbol with an arrow or a hat over its letter.

The trees come from plugins/_mathline.py and have no brackets, so what needs brackets is worked out here. All three
functions first turn the tree into a flatter one (_norm), in which a sum is one node with all its terms and a product
one node with all its factors: that is how a formula is read, and it keeps long lines from recursing deeply.

The typesetting is a small version of what TeX does: every piece becomes a Box with a width, a height above the line
and a depth below it, and boxes are put together into bigger boxes. Fraction bars, roots, tall brackets and the marks
are drawn as shapes, so they don't depend on the fonts of the PC. Pillow only.
"""
from __future__ import annotations

import math
import re
import tempfile
import threading
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

from plugins._mathline import GREEK

BG, GRID, DIM, TEXT, INK = (8, 14, 26), (28, 44, 66), (120, 150, 182), (200, 225, 245), (236, 243, 250)
CYAN, AMBER, RED, GREEN, GREY = (0, 212, 255), (255, 184, 0), (255, 80, 90), (90, 230, 150), (130, 148, 170)
COLOUR = {"right": GREEN, "rounded": GREEN, "wrong": RED, "carried": AMBER, "one_of": AMBER, "unit": AMBER, "unknown": GREY,
          "given": GREY, "now": CYAN}
OUT, SS = 2, 2                          # the picture has twice the logical size (sharp on a big screen), drawn twice as big again
K = OUT * SS
W_MIN, W_MAX, H_MAX = 620, 960, 900     # logical size; taller than H_MAX and the oldest rows are left out
EM = 31                                 # size of the formulas
TALL = 420                              # a line higher than this (a big matrix) is set smaller
KEEP_FILES = 6
MAX_ROWS = 60

_lock = threading.Lock()                # FreeType faces are shared between calls, and calls come from several threads

LETTERS = {name: ch for ch, name in GREEK.items()} | {"hbar": "ħ", "ell": "ℓ", "inf": "∞"}
RELS = {"=": "=", "<": "<", ">": ">", "<=": "≤", ">=": "≥", "≈": "≈", "!=": "≠"}
TRIG = {"sin", "cos", "tan", "sec", "csc", "cot", "sinh", "cosh", "tanh"}
OPEN = TRIG | {"asin", "acos", "atan", "asinh", "acosh", "atanh", "ln", "log", "log2", "det", "tr"}      # need no brackets round something simple
SHOWN = {"asin": "arcsin", "acos": "arccos", "atan": "arctan", "asinh": "arsinh", "acosh": "arcosh", "atanh": "artanh", "sign": "sgn",
         "var": "Var", "sd": "SD", "normcdf": "Φ", "normpdf": "φ", "norminv": "Φ⁻¹", "atan2": "atan2", "perm": "P", "comb": "C",
         "hat": "unit"}
UNITS = {"ohm": "Ω", "deg": "°", "degC": "°C", "degF": "°F", "angstrom": "Å", "um": "µm", "us": "µs", "uA": "µA", "uC": "µC", "uF": "µF",
         "uV": "µV", "uN": "µN", "uJ": "µJ", "uW": "µW", "ug": "µg", "uL": "µL", "uT": "µT", "uH": "µH", "kohm": "kΩ", "Mohm": "MΩ", "mohm": "mΩ"}


# ── the tree, made easier to print ──────────────────────────────────────────────────────────────────────────────

def _norm(node):
    """The same thing with ("sum", ((sign, term), ...)), ("prod", (factor, ...)), ("pm", a); a minus stands in front
    of its whole term, and a b / c / d x is grouped the way a person would write it."""
    kind = node[0]
    if kind in ("num", "sym"):
        return node
    if kind == "unit":
        return ("unit", _norm(node[1]), node[2])
    if kind in ("rel", "or", "and"):
        return (kind, tuple(_norm(n) for n in node[1])) + node[2:]
    if kind == "call":
        args = tuple(_norm(n) for n in node[2])
        if node[1] in ("arrow", "hat") and args[0][:2] == ("call", "arrow"):    # a hat instead of the arrow, not both
            args = args[0][2]
        return args[0] if node[1] == "arrow" and args[0][0] != "sym" else ("call", node[1], args)
    if kind in ("neg", "fact"):
        return (kind, _norm(node[1]))
    if kind == "^":
        return ("^", _norm(node[1]), _norm(node[2]))
    spine = []                                                              # a - b + c ... leans to the left: walk, don't recurse
    while node[0] in ("+", "-", "±", "*", "/"):
        spine.append((node[0], node[2]))
        node = node[1]
    left = _norm(node)
    for op, right in reversed(spine):
        right = _norm(right)
        if op == "±" and left == ("num", "0"):
            left = ("pm", right)
        elif op in "+-±":
            terms = list(left[1]) if left[0] == "sum" else [("", left)]
            if op == "+" and right[0] == "sum" and right[1][0][1][0] != "neg":
                terms += [("+", right[1][0][1]), *right[1][1:]]
            else:
                terms.append((op, right))
            left = ("sum", tuple(terms))
        else:
            minus = left[0] == "neg"
            a = left[1] if minus else left
            if op == "*":
                more = right[1] if right[0] == "prod" else (right,)
                new = ("prod", (a[1] if a[0] == "prod" else (a,)) + more)
            elif a[0] == "prod" and len(a[1]) == 2 and a[1][0][0] == "/":   # a/b * c/d: two fractions, not one tower
                new = ("prod", (a[1][0], ("/", a[1][1], right)))
            elif a[0] == "/" and a[1][0] == "/":                            # a/b/c/d...: at most two storeys
                new = ("/", a[1], _times(a[2], right))
            else:
                new = ("/", a, right)
            left = ("neg", new) if minus else new
    return left


def _times(a, b):
    return ("prod", (a[1] if a[0] == "prod" else (a,)) + (b[1] if b[0] == "prod" else (b,)))


def _is_sci(node) -> bool:
    return node[0] == "num" and "e" in node[1].lower()


def _low(node) -> bool:
    """Falls apart when something is written next to it: a + b, -a, ±a."""
    return node[0] in ("sum", "neg", "pm")


def _is(node, *names) -> bool:
    return node[0] == "call" and node[1] in names


def _array(node) -> bool:
    """A column or a matrix, with or without a unit: brings its own brackets."""
    return _is(node[1] if node[0] == "unit" else node, "vec", "mat", "row")


def _ends_array(node) -> bool:
    """Said aloud, it ends with a list of entries."""
    while node[0] in ("neg", "sum", "prod") or _is(node, "norm", "det", "tr", "hat", "dot", "cross") and node[2]:
        node = {"neg": node[1], "sum": node[1][-1][-1], "prod": node[1][-1], "call": node[-1][-1]}[node[0]]
    return _is(node, "vec", "mat", "row")


def _mid(node) -> bool:
    """a · b and a × b: fine as a term of a sum, need brackets anywhere else."""
    return _is(node, "dot", "cross")


def _letter(node) -> tuple[str, str] | None:
    """(name, what is drawn over it) of a symbol, a vector symbol or a unit vector."""
    if _is(node, "arrow", "hat") and node[2][0][0] == "sym":
        return node[2][0][1], node[1]
    return (node[1], "") if node[0] == "sym" else None


def _rows(args) -> list[tuple]:
    """The rows of a matrix, all made equally long; None stands for an entry that is missing."""
    rows = [r[2] if _is(r, "row") else (r,) for r in args]
    n = max(map(len, rows), default=0)
    return [tuple(r) + (None,) * (n - len(r)) for r in rows]


def _numeric(node) -> bool:
    if _is(node, "vec", "mat", "row", "eye"):
        return False
    if node[0] in ("num", "sym"):
        return node[0] == "num" or node[1] in ("pi", "inf")
    if node[0] == "sum":
        return all(_numeric(t) for _s, t in node[1])
    if node[0] in ("prod", "call"):
        return all(_numeric(n) for n in node[-1])
    return all(_numeric(n) for n in node[1:] if isinstance(n, tuple))


def _atom(node) -> bool:
    """Can carry a power without brackets."""
    return node[0] == "sym" or node[0] == "num" and not _is_sci(node) or node[0] == "call" and node[1] not in OPEN | {
        "sqrt", "cbrt", "exp", "diff", "int", "sum", "prod", "dot", "cross", "inv", "transpose"} or _is(node, "det") and _is(node[2][0], "mat")


def _func_power(node) -> bool:
    """sin² x: the power goes on the name."""
    return (node[0] == "^" and node[1][0] == "call" and node[1][1] in TRIG and node[2][0] == "num" and node[2][1].isdigit()
            and int(node[2][1]) > 1)


def _open(node) -> bool:
    return node[0] == "call" and node[1] in OPEN and not _array(node[2][0]) or _func_power(node)


def _bare(arg) -> bool:
    """sin 2x, ln x, cos 30°, but sin(x + y)."""
    if arg[0] == "prod":
        return all(n[0] == "sym" or n[0] == "num" and not _is_sci(n) or n[0] == "^" and n[1][0] == "sym" and n[2][0] in ("num", "sym")
                   for n in arg[1]) and len(arg[1]) <= 4 and not any(n[0] == "num" for n in arg[1][1:])
    if arg[0] == "unit":
        return arg[1][0] == "num" and arg[2] in ("deg", "°")
    if _letter(arg) or _is(arg, "eye") or _is(arg, "inv", "transpose") and _letter(arg[2][0]):
        return True
    return arg[0] == "sym" or arg[0] == "num" and not _is_sci(arg) or arg[0] == "^" and arg[1][0] == "sym" and arg[2][0] in ("num", "sym")


def _factor_brackets(factors, i, slashed: bool) -> bool:
    """Does factor i of a product need brackets? slashed: fractions are written a/b here, not stacked."""
    f = factors[i]
    if _low(f) or _mid(f):
        return True
    value = f[1] if f[0] == "unit" else f
    if _is_sci(value):                                                      # (6.6 × 10⁻³⁴ J s)(3.0 × 10⁸ m/s)
        return i > 0 or _numeric(factors[1])
    if f[0] == "/" and slashed:
        return True
    return f[0] == "call" and f[1] in ("sum", "prod", "int") and i < len(factors) - 1


def _side_brackets(node, slashed: bool) -> bool:
    """Does one side of a · b or a × b need brackets? Also when it would show a sign of its own, as in 2 kg · a."""
    if node[0] == "prod":
        br = [_factor_brackets(node[1], i, slashed) for i in range(len(node[1]))]
        return any(_link(*node[1][i:i + 2], *br[i:i + 2]) in ("×", "·") for i in range(len(br) - 1))
    return _low(node) or _mid(node) or _is(node, "int", "sum", "prod") or node[0] == "/" and slashed or node[0] == "unit" and not _array(node)


def _unit_brackets(value) -> bool:
    return value[0] in ("sum", "prod", "/", "neg", "pm", "unit") or _mid(value)


def _starts_bracket(node) -> bool:
    if _is(node, "inv", "transpose"):
        return not _atom(node[2][0])
    return node[0] == "^" and not _atom(node[1]) and not _func_power(node) or node[0] == "unit" and node[1][0] in ("sum", "prod")


def _starts_digit(node) -> bool:
    if node[0] in ("^", "fact", "unit"):
        return _starts_digit(node[1])
    return node[0] == "num" or node[0] == "/" and _numeric(node) or node[0] == "prod" and _starts_digit(node[1][0])


def _link(a, b, a_br: bool, b_br: bool) -> str:
    """What stands between two factors: "×", "·", " " or nothing. Numbers must not run into each other or into a unit."""
    b_br = b_br or _starts_bracket(b)
    if _array(b):                                                           # 3 kg [1 2 3]: a dot or a cross would mean something else
        return " "
    if _numeric(a) and _numeric(b):
        if b_br and (a_br or a[0] in ("num", "/", "sym")):
            return ""
        return " " if a[0] != "unit" and not b_br and not _starts_digit(b) else "×"
    if a[0] == "unit" and not a_br or not b_br and _starts_digit(b):
        return "·"
    a, b = (n[2][0] if _is(n, "inv", "transpose") else n for n in (a, b))
    single = all(n[0] == "num" or (x := _letter(n)) and len(_split(x[0])[0]) == 1
                 or n[0] == "^" and _atom(n[1]) and (n[1][0] != "call" or _letter(n[1])) for n in (a, b))
    return "" if single or b_br or a_br else " "


def _split(name: str) -> tuple[str, str, str]:
    """"v_max" -> ("v", "max", ""): the letter, what hangs below it, primes."""
    primes = len(name) - len(name.rstrip("'"))
    base, _, sub = name.rstrip("'").partition("_")
    if not sub and (m := re.fullmatch(r"([A-Za-z]+?)(\d+)", base)):          # x1, theta2
        base, sub = m[1], m[2]
    head = LETTERS.get(base, base)
    if head == base and (m := re.fullmatch(r"([Dd]elta)([A-Za-z]+)", base)) and (len(m[2]) == 1 or m[2] in LETTERS):
        head = LETTERS[m[1]] + LETTERS.get(m[2], m[2])                       # Δx
    return head, ",".join(LETTERS.get(p, p) for p in sub.split("_") if p), "′" * primes


def _unit_parts(unit: str) -> list[tuple[str, str]]:
    """"kg m^2/s^2" -> [("kg", ""), (" ", ""), ("m", "2"), ("/", ""), ("s", "2")]"""
    out: list[tuple[str, str]] = []
    for m in re.finditer(r"(?P<pow>(?:\^|\*\*)\s*\(?\s*(?P<n>[-+]?\d+(?:\.\d+)?(?:/\d+(?=\s*\)))?)\s*\)?)|(?P<gap>\s*[*·⋅]\s*|\s+)|(?P<sign>\s*/\s*|[()])|(?P<other>[^\s*^/()·⋅]+)", unit):
        if m["pow"]:
            if out:
                out[-1] = (out[-1][0], m["n"].replace("-", "−"))
        elif m["gap"]:
            out.append((" ", ""))
        elif m["sign"]:
            if out and out[-1][0] == " ":
                out.pop()
            out.append((m["sign"].strip(), ""))
        else:
            out.append((UNITS.get(m["other"], m["other"]), ""))
    return [p for i, p in enumerate(out) if p[0] != " " or 0 < i < len(out) - 1 and out[i - 1][0] != "/"]


def _sci(text: str) -> tuple[str, str]:
    a, _, b = text.lower().partition("e")
    return a, str(int(b)).replace("-", "−")


# ── fonts ───────────────────────────────────────────────────────────────────────────────────────────────────────

# Windows first, then a Mac, then Linux. A letter that one font lacks is taken from the next.
_ROMAN = (("cambria.ttc", 0), ("times.ttf", 0), ("Times New Roman.ttf", 0), ("LiberationSerif-Regular.ttf", 0), ("DejaVuSerif.ttf", 0),
          ("FreeSerif.ttf", 0))
_ITALIC = (("cambriai.ttf", 0), ("timesi.ttf", 0), ("Times New Roman Italic.ttf", 0), ("LiberationSerif-Italic.ttf", 0), ("FreeSerifItalic.ttf", 0),
           ("DejaVuSans-Oblique.ttf", 0))
_SANS = (("segoeui.ttf", 0), ("DejaVuSans.ttf", 0), ("arial.ttf", 0), ("Arial.ttf", 0), ("LiberationSans-Regular.ttf", 0))
_BOLD = (("seguisb.ttf", 0), ("segoeuib.ttf", 0), ("DejaVuSans-Bold.ttf", 0), ("arialbd.ttf", 0))
_REST = (("cambria.ttc", 1), ("seguisym.ttf", 0), ("DejaVuSans.ttf", 0), ("msyh.ttc", 0), ("malgun.ttf", 0), ("ipag.ttf", 0), ("unifont.otf", 0))
_CHAINS = {"rm": _ROMAN + _REST, "it": _ITALIC + _ROMAN + _REST, "sans": _SANS + _REST, "bold": _BOLD + _SANS + _REST}


@lru_cache(maxsize=400)
def _face(name: str, index: int, px: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(name, px, index=index, layout_engine=ImageFont.Layout.BASIC)
    except Exception:
        return None


@lru_cache(maxsize=60)
def _default(px: int):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=px)
    except TypeError:                                                       # an old Pillow
        return ImageFont.load_default()


@lru_cache(maxsize=4000)
def _has(name: str, index: int, ch: str) -> bool:
    """Pillow can't be asked for a font's letters, but a missing one is drawn as the same box as any other missing one."""
    f = _face(name, index, 40)
    if f is None:
        return False
    try:
        a, b = f.getmask(ch), f.getmask("\U0010fffe")
        return ch.isspace() or a.size != b.size or bytes(a) != bytes(b)
    except Exception:
        return False


@lru_cache(maxsize=4000)
def _pick(style: str, ch: str):
    for name, index in _CHAINS[style]:
        if _has(name, index, ch):
            return name, index
    return next(((n, i) for n, i in _CHAINS[style] if _face(n, i, 40)), None)


def _font(face, px: float):
    px = max(4, round(px))
    return (_face(*face, px) if face else None) or _default(px)


def _runs(s: str, style: str):
    """Pieces of the text that one font can draw."""
    out: list[list] = []
    for ch in s:
        face = out[-1][1] if ch in " \u0301\u0302" and out else _pick(style, ch)
        if out and out[-1][1] == face:
            out[-1][0] += ch
        else:
            out.append([ch, face])
    return out


# ── boxes ───────────────────────────────────────────────────────────────────────────────────────────────────────

class Box:
    """w wide, h above the line, d below it. ops: ("t", x, y, text, font), ("p", points); y grows downwards, 0 is the line.
    lean: how far a slanted letter sticks out at the top right, so that a power doesn't touch it. over: how high an arrow or
    a hat over a letter reaches, if there is one: brackets need not grow for it."""
    __slots__ = ("w", "h", "d", "ops", "lean", "over")

    def __init__(self, w=0.0, h=0.0, d=0.0, ops=(), lean=0.0):
        self.w, self.h, self.d, self.ops, self.lean, self.over = w, h, d, list(ops), lean, 0.0

    def moved(self, dx, dy):
        for o in self.ops:
            yield ("t", o[1] + dx, o[2] + dy, *o[3:]) if o[0] == "t" else ("p", [(x + dx, y + dy) for x, y in o[1]])

    def put(self, other: "Box", x: float, y: float = 0.0) -> "Box":
        self.ops.extend(other.moved(x, y))
        self.h, self.d = max(self.h, other.h - y), max(self.d, other.d + y)
        self.w = max(self.w, x + other.w)
        self.over = max(self.over, other.over - y if other.over else 0.0)
        return self


def _text(s: str, em: float, style: str = "rm") -> Box:
    box = Box()
    for run, face in _runs(s, style):
        f = _font(face, em)
        x0, y0, x1, y1 = f.getbbox(run, anchor="ls")
        w = f.getlength(run)
        box.ops.append(("t", box.w, 0.0, run, f))
        box.h, box.d, box.lean = max(box.h, -y0), max(box.d, y1), max(0.0, x1 - w)
        box.w += w
    return box


def _row(parts) -> Box:
    """Boxes and spaces (numbers) side by side."""
    box = Box()
    for p in parts:
        if isinstance(p, Box):
            box.put(p, box.w)
            box.lean = p.lean
        else:
            box.w += p
    return box


def _rule(x0, y0, x1, y1):
    return ("p", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


@lru_cache(maxsize=200)
def _axis_of(em: int) -> float:
    """Height of the middle of a minus sign: fraction bars and tall brackets are centred on it."""
    b = _text("−", em)
    f = b.ops[0][4]
    _x0, y0, _x1, y1 = f.getbbox("−", anchor="ls")
    return -(y0 + y1) / 2


def _axis(em: float) -> float:
    return _axis_of(max(4, round(em)))


def _wrap_in(box: Box, em: float, left="(", right=")") -> Box:
    """Brackets as tall as what they hold."""
    ax = _axis(em)
    half = max(box.h - ax, box.d + ax)
    accent = box.over >= box.h - 0.01 * em and box.h <= 1.2 * em and box.d <= 0.32 * em      # only an arrow makes it tall
    if left == "|" and accent:                                              # |a| |b| with arrows: bars of one height, not far below the line
        bar = Box(0.17 * em, 1.02 * em, 0.24 * em, [_rule(0.06 * em, -1.02 * em, 0.115 * em, 0.24 * em)])
        return _row([bar, 0.03 * em, box, 0.02 * em + box.lean * 0.6, bar])
    if left == "(" and (half <= 0.70 * em or accent):
        return _row([_text("(", em), 0.02 * em, box, box.lean * 0.7, _text(")", em)])
    half = max(half, 0.5 * em) + (0.05 if left == "(" else 0.09) * em
    top, bottom = -ax - half, -ax + half
    wide = 0.20 * em + 0.045 * min(2 * half, 6 * em) if left == "(" else 0.20 * em
    out, t = Box(), 0.055 * em

    def curve(mirror: bool):
        thin, thick, pts, back = 0.028 * em, 0.078 * em, [], []
        for i in range(33):
            u = i / 16 - 1
            x = wide * 0.86 * abs(u) ** 2.1
            pts.append((x, -ax + u * half))
            back.append((x + thin + (thick - thin) * (1 - u * u), -ax + u * half))
        poly = pts + back[::-1]
        return ("p", [(wide - x, y) for x, y in poly] if mirror else poly)

    def straight(which: str, mirror: bool):
        x = wide / 2 - t / 2
        ops = [_rule(x, top, x + t, bottom)]
        foot = (x - 0.17 * em, x + t) if mirror else (x, x + t + 0.17 * em)
        if which in "⌊⌋[]":
            ops.append(_rule(foot[0], bottom - t, foot[1], bottom))
        if which in "⌈⌉[]":
            ops.append(_rule(foot[0], top, foot[1], top + t))
        return ops

    lo = Box(wide, -top, bottom, [curve(False)] if left == "(" else straight(left, False))
    hi = Box(wide, -top, bottom, [curve(True)] if right == ")" else straight(right, True))
    out = _row([lo, 0.04 * em, box, 0.04 * em + box.lean * 0.5, hi])
    return out


def _fraction(a: Box, b: Box, em: float) -> Box:
    t, ax = 0.05 * em, _axis(em)
    up = max(ax + t / 2 + 0.13 * em + a.d, 0.62 * em)
    down = max(b.h + 0.14 * em + t / 2 - ax, 0.66 * em)
    side, w = 0.10 * em, max(a.w + a.lean, b.w + b.lean) + 0.16 * em
    out = Box(w + 2 * side, 0, 0, [_rule(side, -ax - t / 2, side + w, -ax + t / 2)])
    out.put(a, side + (w - a.w) / 2, -up).put(b, side + (w - b.w) / 2, down)
    return out


def _root(box: Box, em: float, index: Box | None = None) -> Box:
    t = 0.05 * em
    h, d = max(box.h, 0.60 * em) + 0.13 * em, max(box.d, 0.04 * em) + 0.05 * em
    tall = h + d
    w = min(0.62, 0.44 + 0.07 * tall / em) * em
    # the tick: a thin hook, a thick stroke down, a thin stroke up to the bar
    hook, low = d - min(0.55 * tall, 0.62 * em), d
    pts = [(0.02 * em, hook + 0.07 * em), (0.17 * w + 0.05 * em, hook - 0.02 * em), (0.52 * w, low - 0.22 * em), (w - 0.02 * em, -h - t),
           (w + 0.03 * em, -h - t), (w + 0.03 * em, -h), (w + 0.02 * em, -h), (0.52 * w + 0.015 * em, low), (0.52 * w - 0.045 * em, low),
           (0.17 * w - 0.015 * em, hook + 0.055 * em), (0.03 * em, hook + 0.10 * em)]
    end = w + 0.06 * em + box.w + box.lean + 0.06 * em
    out = Box(end + 0.05 * em, h + t, d, [("p", pts), _rule(w, -h - t, end, -h)])
    out.put(box, w + 0.06 * em)
    if index:
        shift = max(0.0, index.w - 0.30 * w)
        out = Box().put(out, shift).put(index, 0.0, hook - 0.10 * em)
    return out


def _scripts(base: Box, em: float, sup: Box | None = None, sub: Box | None = None, tall: bool = False) -> Box:
    out = Box().put(base, 0)
    gap = 0.04 * em
    up = max(0.40 * em, base.h - 0.30 * em if tall else 0) if sup else 0
    down = max(0.17 * em, base.d - 0.02 * em if tall else 0) if sub else 0
    if sup:
        up = max(up, sup.d + 0.28 * em)
    if sub:
        down = max(down, sub.h - 0.36 * em)
    if sup and sub and (crowd := (sub.h - down) + sup.d - up + 0.08 * em) > 0:
        up += crowd * 0.6
        down += crowd * 0.4
    if sub:
        out.put(sub, base.w + 0.02 * em, down)
    if sup:
        out.put(sup, base.w + base.lean + gap, -up)
    out.w += 0.03 * em
    return out


# ── from the tree to boxes ──────────────────────────────────────────────────────────────────────────────────────

class _Style:
    """em: letter size now; full: size of the line; small: inside a power or a limit, where fractions are written a/b;
    deep: how many fractions we are inside of."""
    __slots__ = ("em", "full", "small", "deep")

    def __init__(self, em, full, small=False, deep=0):
        self.em, self.full, self.small, self.deep = em, full, small, deep

    def script(self):
        return _Style(max(0.68 * self.em, 0.48 * self.full), self.full, True, self.deep)

    def inside_fraction(self):
        return _Style(self.em if not self.deep else max(0.80 * self.em, 0.55 * self.full), self.full, self.small, self.deep + 1)


def _over(ch: str, em: float, style: str, over: str) -> Box:
    """A letter with an arrow or a hat over it, drawn as shapes."""
    if ch in "ij" and _pick("it", dotless := "ıȷ"["ij".index(ch)]) == _pick("it", ch):
        ch = dotless
    box = _text(ch, em, style)
    f = box.ops[0][4]
    x0, _y0, x1, _y1 = f.getbbox(ch, anchor="ls")
    mid = (x0 + x1) / 2 + (0.07 * em if style == "it" else 0)               # the top of a slanted letter is further right
    if over == "arrow":
        half, y = max(0.21 * em, 0.42 * (x1 - x0)), -box.h - 0.15 * em
        t, a, b = 0.024 * em, mid - half, mid + half
        pts = [(a, y - t), (b - 0.09 * em, y - t), (b - 0.17 * em, y - 0.095 * em), (b - 0.13 * em, y - 0.115 * em), (b, y),
               (b - 0.13 * em, y + 0.115 * em), (b - 0.17 * em, y + 0.095 * em), (b - 0.09 * em, y + t), (a, y + t)]
    else:
        half, y = 0.17 * em, -box.h - 0.08 * em
        a, b = mid - half, mid + half
        pts = [(a, y - 0.02 * em), (mid - 0.03 * em, y - 0.17 * em), (mid + 0.03 * em, y - 0.17 * em), (b, y - 0.02 * em), (b - 0.035 * em, y + 0.01 * em),
               (mid, y - 0.12 * em), (a + 0.035 * em, y + 0.01 * em)]
    left = max(0.0, 0.03 * em - a)                                                   # wider than a thin letter: keep clear of the neighbours
    out = Box(left).put(box, left)
    out.ops.append(("p", [(x + left, v) for x, v in pts]))
    out.h, out.lean = -min(v for _x, v in pts), max(box.lean, b - box.w + 0.04 * em)
    out.over = out.h
    return out


def _sym(name: str, s: _Style, sup: Box | None = None, over: str = "") -> Box:
    head, sub, primes = _split(name)
    upright = head in "∞ħ" and head != "ħ" or head[0] in "ΓΔΘΛΞΠΣΦΨΩ"
    if len(head) > 1 and upright:
        base = _row([_text(head[0], s.em), _over(head[1:], s.em, "it", over) if over else _text(head[1:], s.em, "it")])
    elif over:
        base = _over(head, s.em, "rm" if upright else "it", over)
    else:
        base = _text(head, s.em, "rm" if upright else "it")
    if primes:
        base = _row([base, base.lean, _text(primes, s.em)])
    if not sub and not sup:
        return base
    low = None
    if sub:                                                                 # v_x is slanted like x; v_max, k_B and v_0 are upright
        small = s.script()
        low = _text(sub, small.em, "it" if len(sub) == 1 and (sub.islower() or sub in LETTERS.values()) else "rm")
    return _scripts(base, s.em, sup, low)


def _unit_box(unit: str, em: float) -> Box:
    parts: list = []
    for name, power in _unit_parts(unit):
        if name == " ":
            parts.append(0.17 * em)
        else:
            b = _text(name, em)
            parts.append(_scripts(b, em, _text(power, 0.68 * em)) if power else b)
    return _row(parts)


def _brackets(node, s: _Style, always=True) -> Box:
    b = _box(node, s)
    return _wrap_in(b, s.em) if always else b


def _number(text: str, s: _Style) -> Box:
    if "e" not in text.lower():
        return _text(text, s.em)
    a, b = _sci(text)
    gap = (0.10 if s.small else 0.17) * s.em
    return _row([_text(a, s.em), gap, _text("×", s.em), gap, _scripts(_text("10", s.em), s.em, _text(b, s.script().em))])


def _terms(node, s: _Style) -> list[Box]:
    """A sum as its terms, each with its sign in front: a long line can be broken between them."""
    if node[0] != "sum":
        return [_box(node, s)]
    out = []
    for sign, t in node[1]:
        b = _brackets(t, s, bool(sign) and (_low(t)))
        gap = (0.08 if s.small else 0.23) * s.em
        out.append(_row([gap, _text(sign.replace("-", "−"), s.em), gap, b]) if sign else b)
    return out


def _commas(args, s: _Style) -> Box:
    """(a, b, c); a very long one on several lines."""
    lines: list[Box] = [Box()]
    for i, a in enumerate(args):
        b = _box(a, s)
        if lines[-1].w and lines[-1].w + b.w > 22 * s.em:
            lines.append(Box())
        lines[-1] = _row([lines[-1], 0.2 * s.em if lines[-1].w else 0, b, _text(",", s.em) if i < len(args) - 1 else 0])
    return _wrap_in(lines[0] if len(lines) == 1 else _grid([[b] for b in lines], s.em, "l"), s.em)


def _grid(cells: list[list[Box]], em: float, align: str) -> Box:
    """Rows and columns, centred on the axis; every row is as far from the next as the tallest pair needs. align: l, c or r for each column."""
    if not cells or not cells[0]:
        return Box(0.3 * em, 0.6 * em)
    hs, ds = [max(0.66 * em, *(b.h for b in r)) for r in cells], [max(0.02 * em, *(b.d for b in r)) for r in cells]
    step = max((d + h for d, h in zip(ds, hs[1:])), default=0) + 0.42 * em
    step = max(step, 1.16 * em)
    y = -_axis(em) + (hs[0] - ds[-1] - step * (len(cells) - 1)) / 2
    out, x = Box(), 0.0
    for j, how in enumerate(align):
        wide = max(r[j].w + r[j].lean for r in cells)
        for i, r in enumerate(cells):
            room = wide - r[j].w - (r[j].lean if how != "l" else 0)
            out.put(r[j], x + room * {"l": 0, "c": 0.5, "r": 1}[how], y + i * step)
        x += wide + 0.62 * em
    out.w = x - 0.62 * em
    return out


def _array_box(name: str, args, s: _Style, left="[", right="]") -> Box:
    """A column vector (as a row where there is no room for one) or a matrix."""
    em = s.em
    if name == "row" or name == "vec" and (s.small or s.deep or len(args) > 6):
        return _commas(args, s)
    cell = _Style(em, s.full, s.small, max(1, s.deep))                      # fractions inside are set a little smaller
    rows = _rows(args)
    boxes = [[_box(n, cell) if n else Box() for n in r] for r in rows]

    def figures(n) -> int:
        n = n[1] if n and n[0] == "neg" else n
        return len(n[1].partition(".")[2]) if n and n[0] == "num" and not _is_sci(n) else -1
    # numbers with equally many decimals stand under each other digit by digit
    align = ["r" if len(d := {figures(n) for n in c}) == 1 and -1 not in d else "c" for c in zip(*rows)]
    grid = _grid(boxes, em, "".join(align))
    pad = 0.12 * em
    out = Box(grid.w + 2 * pad).put(grid, pad)
    out.h, out.d = out.h + 0.05 * em, out.d + 0.05 * em
    return _wrap_in(out, em, left, right)


def _product(node, s: _Style) -> Box:
    f, parts = node[1], []
    br = [_factor_brackets(f, i, s.small) for i in range(len(f))]
    for i, n in enumerate(f):
        if i:
            link = _link(f[i - 1], n, br[i - 1], br[i])
            if link in ("×", "·"):
                gap = (0.09 if s.small else 0.19) * s.em
                parts += [gap, _text(link, s.em), gap]
            else:
                parts.append((0.17 if link else 0.055) * s.em + (parts[-1].lean * (1 if parts[-1].over else 0.6) if isinstance(parts[-1], Box) else 0))
        closed = i < len(f) - 1 and not _open(f[i + 1])                     # sin(x) y, but sin x cos x
        parts.append(_wrap_in(_box(n, s), s.em) if br[i] else _box(n, s, closed))
    return _row(parts)


def _func(name: str, arg, s: _Style, closed: bool, sup: Box | None = None) -> Box:
    base = None
    sub = None
    if name == "log2":
        name, sub = "log", _text("2", s.script().em)
    if name == "norminv":
        name, sup = "normcdf", _text("−1", s.script().em)
    base = _text(SHOWN.get(name, name), s.em, "it" if name == "normpdf" else "rm")
    if isinstance(arg, tuple) and arg and isinstance(arg[0], tuple):         # several values
        if name == "log" and len(arg) == 2:
            sub, arg = _box(arg[1], s.script()), arg[0]
        elif len(arg) == 1:
            arg = arg[0]
    head = _scripts(base, s.em, sup, sub) if sup or sub else base
    if isinstance(arg[0], tuple):
        return _row([head, 0.02 * s.em, _commas(arg, s)])
    if name in OPEN and _bare(arg) and not closed:
        return _row([head, 0.17 * s.em, _box(arg, s)])
    if name in OPEN and arg[0] == "call" and arg[1] == "abs" and not closed:
        return _row([head, 0.10 * s.em, _box(arg, s)])
    return _row([head, (0.12 if _array(arg) else 0.03) * s.em, _brackets(arg, s, not _is(arg, "vec", "mat"))])


def _big_sign(ch: str, height: float, em: float) -> Box:
    """∫ ∑ ∏ at a given height, centred on the axis."""
    probe = _text(ch, 100)
    size = height / max(1.0, probe.h + probe.d) * 100
    b = _text(ch, size)
    f = b.ops[0][4]
    x0, y0, x1, y1 = f.getbbox(ch, anchor="ls")
    dy = -_axis(em) - (y0 + y1) / 2
    return Box(x1 - x0, -(y0 + dy), y1 + dy, [("t", -x0, dy, ch, f)])


def _calculus(name: str, args, s: _Style) -> Box:
    em, small = s.em, s.script()
    if name == "diff":
        order = args[2] if len(args) == 3 else None
        n = None if order in (None, ("num", "1")) else _box(order, small)
        f = s.inside_fraction()
        whole = _letter(args[0])                                            # dy/dx, else d/dx in front
        n_f = _box(order, f.script()) if n else None
        top = _scripts(_text("d", f.em), f.em, n_f) if n else _text("d", f.em)
        if whole:
            top = _row([top, 0.03 * em, _box(args[0], f)])
        bottom = _row([_text("d", f.em), 0.03 * em, _sym(args[1][1], f, n_f)])
        frac = _fraction(top, bottom, em)
        return frac if whole else _row([frac, 0.05 * em, _brackets(args[0], s)])
    if name == "int":
        sign = _big_sign("∫", (1.5 if s.small else 2.15) * em, em)
        head = Box().put(sign, 0)
        if len(args) == 4:
            hi, lo = _box(args[3], small), _box(args[2], small)
            head.put(lo, sign.w * 0.62, sign.d - lo.d + 0.10 * em)
            head.put(hi, sign.w * 1.02 + 0.05 * em, -(sign.h - hi.h * 0.80))
        body = _brackets(args[0], s, _low(args[0]) and args[0][0] != "neg")
        return _row([head, 0.14 * em, body, 0.17 * em + body.lean, _text("d", em), 0.02 * em, _sym(args[1][1], s)])
    sign = _big_sign("∑" if name == "sum" else "∏", (1.05 if s.small else 1.45) * em, em)
    lo = _row([_sym(args[1][1], small), 0.10 * em, _text("=", small.em), 0.10 * em, _box(args[2], small)])
    hi = _box(args[3], small)
    w = max(sign.w, lo.w, hi.w)
    head = Box(w).put(sign, (w - sign.w) / 2)
    top, bottom = sign.h, sign.d
    head.put(hi, (w - hi.w) / 2, -(top + 0.16 * em + hi.d)).put(lo, (w - lo.w) / 2, bottom + 0.16 * em + lo.h)
    return _row([head, 0.15 * em, _brackets(args[0], s, _low(args[0]))])


def _box(node, s: _Style, closed: bool = False) -> Box:
    """closed: something follows, so sin x has to be sin(x)."""
    kind, em = node[0], s.em
    if kind == "num":
        return _number(node[1], s)
    if kind == "sym":
        return _sym(node[1], s)
    if kind == "unit":
        inner = _brackets(node[1], s, _unit_brackets(node[1]))
        tight = _unit_parts(node[2])[:1] in ([("°", "")], [("%", "")])
        return _row([inner, 0 if tight else 0.20 * em + inner.lean, _unit_box(node[2], em)])
    if kind == "sum":
        return _row(_terms(node, s))
    if kind in ("neg", "pm"):
        return _row([_text("−" if kind == "neg" else "±", em), 0.05 * em, _brackets(node[1], s, _low(node[1]))])
    if kind == "prod":
        return _product(node, s)
    if kind == "/":
        if s.small:
            a, b = node[1], node[2]
            return _row([_brackets(a, s, _low(a) or _mid(a) or a[0] == "/"), 0.04 * em, _text("/", em), 0.04 * em,
                         _brackets(b, s, _low(b) or _mid(b) or b[0] in ("prod", "/", "unit") or _is_sci(b))])
        f = s.inside_fraction()
        return _fraction(_box(node[1], f), _box(node[2], f), em)
    if kind == "^":
        if _func_power(node):
            return _func(node[1][1], node[1][2], s, closed, _box(node[2], s.script()))
        sup = _box(node[2], s.script())
        return _power(node[1], sup, s)
    if kind == "fact":
        return _row([_brackets(node[1], s, node[1][0] not in ("num", "sym") or _is_sci(node[1])), 0.02 * em, _text("!", em)])
    return _call(node[1], node[2], s, closed)


def _power(base, sup: Box, s: _Style) -> Box:
    if x := _letter(base):
        return _sym(x[0], s, sup, x[1])
    if _is(base, "eye"):
        return _eye(base[2], s, sup)
    return _scripts(_brackets(base, s, not _atom(base)), s.em, sup, tall=True)


def _eye(args, s: _Style, sup: Box | None = None) -> Box:
    """The identity matrix: a heavy upright I, printed twice with a small shift so that it needs no bold font."""
    i = _text("I", s.em)
    heavy = Box().put(i, 0).put(i, 0.022 * s.em).put(i, 0.044 * s.em)
    n = _box(args[0], s.script()) if args and args[0][0] in ("num", "sym") else None
    return _scripts(heavy, s.em, sup, n) if n or sup else heavy


def _vectors(name: str, args, s: _Style) -> Box | None:
    em = s.em
    if name in ("vec", "mat", "row"):
        return _array_box(name, args, s)
    if name == "eye":
        return _eye(args, s)
    if name in ("arrow", "hat") and args[0][0] == "sym":
        return _sym(args[0][1], s, None, name)
    if name in ("dot", "cross"):
        parts: list = []
        for i, x in enumerate(args):
            br = _side_brackets(x, s.small)
            parts += [parts[-1].lean * 0.6 + (gap := (0.10 if s.small else 0.21) * em), _text("·" if name == "dot" else "×", em), gap] if i else []
            parts.append(_wrap_in(_box(x, s), em) if br else _box(x, s, True))
        return _row(parts)
    if name == "norm":
        inner = _box(args[0], s)
        return _wrap_in(_row([0.02 * em, inner, 0.02 * em + inner.lean * 0.5]), em, "|", "|")
    if name == "det" and _is(args[0], "mat"):
        return _array_box("mat", args[0][2], s, "|", "|")
    if name in ("inv", "transpose"):
        return _power(args[0], _text("−1" if name == "inv" else "T", s.script().em), s)
    if name == "angle":                                                     # the sign is drawn: few fonts have it
        t, w, h = 0.055 * em, 0.60 * em, 0.60 * em
        sign = Box(w, h, 0, [("p", [(0, 0), (w * 0.72, -h), (w * 0.72 + t, -h + t * 0.6), (t * 2, -t), (w, -t), (w, 0)])])
        return _row([sign, 0.06 * em, _commas(args, s)])
    return None


def _call(name: str, args, s: _Style, closed: bool) -> Box:
    if (b := _vectors(name, args, s)) is not None:
        return b
    em, a = s.em, args[0]
    if name == "sqrt":
        return _root(_box(a, s), em)
    if name == "cbrt":
        return _root(_box(a, s), em, _text("3", 0.55 * em))
    if name == "exp":
        if a[0] == "call" and a[1] in ("int", "sum", "prod"):
            return _func("exp", a, s, closed)
        return _scripts(_text("e", em, "it"), em, _box(a, s.script()))
    if name in ("abs", "floor", "ceil"):
        return _wrap_in(_box(a, s), em, *{"abs": "||", "floor": "⌊⌋", "ceil": "⌈⌉"}[name])
    if name in ("diff", "int", "sum", "prod"):
        return _calculus(name, args, s)
    if name == "comb":
        f = s.inside_fraction() if not s.small else s
        top, bottom, ax = _box(a, f), _box(args[1], f), _axis(em)
        w = max(top.w, bottom.w)
        pair = Box(w).put(top, (w - top.w) / 2, -(ax + 0.16 * em + top.d)).put(bottom, (w - bottom.w) / 2, bottom.h + 0.16 * em - ax)
        return _wrap_in(pair, em)
    if name in ("bs_call", "bs_put"):
        head = _scripts(_text("C" if name == "bs_call" else "P", em, "it"), em, None, _text("BS", s.script().em))
        return _row([head, 0.02 * em, _commas(args, s)])
    return _func(name, args if len(args) > 1 else a, s, closed)


# ── one row: its lines ──────────────────────────────────────────────────────────────────────────────────────────

class _Formula:
    """A row's formula, set at one size: what stands left of the first sign, then groups that start with a sign (or with
    "or"), each made of terms. Lines are broken before a group, and inside a group before a + or -."""

    def __init__(self, tree, em: float):
        self.em = em
        s = _Style(em, em)
        self.left: list[Box] = []
        self.groups: list[tuple[Box, list[Box]]] = []
        joined = tree[0] in ("or", "and")
        for i, rel in enumerate(tree[1] if joined else (tree if tree[0] == "rel" else ("rel", (tree,), ()),)):
            for j, e in enumerate(rel[1]):
                if not i and not j:
                    self.left = _terms(e, s)
                    continue
                sign = _row([0.28 * em, _text(RELS[rel[2][j - 1]], em), 0.28 * em]) if j else _row([0.65 * em, _text(tree[0], em), 0.65 * em])
                self.groups.append((sign, _terms(e, s)))
        self.left_w = sum(b.w for b in self.left)
        self.aligned = bool(self.groups) and bool((tree[1][0] if joined else tree)[2])

    def lines(self, column: float, width: float, wrap: bool) -> tuple[list[Box], float]:
        """Lines, with the first sign at `column` when the left side fits before it; and the widest line."""
        em = self.em
        at = max(column, self.left_w) if self.aligned else 0.0
        first = Box()
        if not wrap or self.left_w <= width:
            first.put(_row(self.left), at - self.left_w if self.aligned else 0.0)
            out = [first]
        else:
            out = self._break(self.left, Box(), 0.0, 1.2 * em, width)
            at = out[-1].w
        total = [_row([sign, *terms]) for sign, terms in self.groups]
        one_line = out[-1].w + sum(b.w for b in total) <= width or not wrap
        for i, (sign, terms) in enumerate(self.groups):
            line = out[-1]
            if i and not one_line:
                line = Box()
                out.append(line)
                at = min(at, width * 0.35)
            x = at if i == 0 or not one_line else line.w
            if one_line or x + total[i].w <= width:
                line.put(total[i], x)
                continue
            line.put(sign, x)
            out += self._break(terms, line, line.w, x + sign.w + 0.6 * em, width)[1:]
        return out, max(b.w for b in out)

    @staticmethod
    def _break(terms, line: Box, x: float, indent: float, width: float) -> list[Box]:
        out, fresh = [line], True
        for t in terms:
            if not fresh and out[-1].w + t.w > width:
                out.append(Box(indent))
            out[-1].put(t, max(out[-1].w, x) if fresh else out[-1].w)
            fresh = False
        return out


def _fit(tree, column: float, width: float, em: float) -> tuple[list[Box], float]:
    """A little smaller before it is broken, broken before it gets small."""
    for scale, wrap in ((1, False), (0.9, False), (1, True), (0.88, True), (0.75, True), (0.62, True), (0.5, True)):
        got = _Formula(tree, em * scale).lines(min(column, width * 0.4), width, wrap)
        tall = max(b.h + b.d for b in got[0])
        if got[1] <= width and tall <= TALL * K:
            return got
    small = max(0.12, 0.5 * min(1, width / got[1], TALL * K / tall))        # one enormous fraction or matrix
    return _Formula(tree, em * small).lines(0.0, width, True)


# ── the picture ─────────────────────────────────────────────────────────────────────────────────────────────────

def _words(text, limit: int = 600) -> str:
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()[:limit]


def _paragraph(text: str, px: float, width: float, most: int, style: str = "sans") -> list[Box]:
    lines, line = [], ""
    for word in text.split(" "):
        while word:
            trial = f"{line} {word}".strip()
            if _text(trial, px, style).w <= width:
                line, word = trial, ""
            elif line:
                lines, line = lines + [line], ""
            else:                                                           # one endless word
                n = max(1, next((i for i in range(len(word), 0, -1) if _text(word[:i], px, style).w <= width), 1))
                lines, word = lines + [word[:n]], word[n:]
    lines += [line] if line else []
    if len(lines) > most:
        last = lines[most - 1]
        while last and _text(last + " …", px, style).w > width:
            last = last[:-1]
        lines = lines[:most - 1] + [last.rstrip() + " …"]
    return [_text(ln, px, style) for ln in lines]


class _Canvas:
    def __init__(self, w: float, h: float):
        from PIL import Image, ImageDraw
        self.img = Image.new("RGB", (round(w), round(h)), BG)
        self.d = ImageDraw.Draw(self.img)

    def box(self, b: Box, x: float, y: float, colour) -> None:
        for o in b.moved(x, y):
            if o[0] == "t":
                self.d.text((o[1], o[2]), o[3], font=o[4], fill=colour, anchor="ls")
            else:
                xs, ys = [p[0] for p in o[1]], [p[1] for p in o[1]]
                if len(o[1]) == 4:                                          # bars must stay crisp: whole pixels, never thinner than one
                    x0, y0 = round(min(xs)), round(min(ys))
                    self.d.rectangle([x0, y0, max(x0, round(max(xs)) - 1), max(y0 + 1, y0 + round(max(ys) - min(ys)) - 1)], fill=colour)
                else:
                    self.d.polygon(o[1], fill=colour)

    def stroke(self, pts, width: float, colour) -> None:
        """A line with round ends and corners."""
        self.d.line(pts, fill=colour, width=round(width), joint="curve")
        for x, y in pts:
            self.d.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill=colour)

    def mark(self, kind: str, x: float, y: float, r: float) -> None:
        """Round (x, y). Every mark has its own shape: it must read without colour."""
        c, d = COLOUR.get(kind), self.d
        if not c:
            return
        t = r * 0.24

        def at(*p):
            return [(x + a * r, y + b * r) for a, b in p]
        ring = [x - r, y - r, x + r, y + r]
        if kind in ("right", "wrong"):
            d.ellipse(ring, fill=c)
            if kind == "right":
                self.stroke(at((-0.45, 0.04), (-0.13, 0.38), (0.47, -0.34)), t, BG)
            else:
                self.stroke(at((-0.36, -0.36), (0.36, 0.36)), t, BG)
                self.stroke(at((-0.36, 0.36), (0.36, -0.36)), t, BG)
        elif kind == "unit":                                                # a warning triangle
            self.stroke(at((0, -0.82), (0.88, 0.72), (-0.88, 0.72), (0, -0.82)), t, c)
            self.stroke(at((0, -0.28), (0, 0.18)), t, c)
            self.stroke(at((0, 0.44), (0, 0.45)), t, c)
        elif kind == "now":
            d.polygon(at((-0.5, -0.8), (0.8, 0), (-0.5, 0.8)), fill=c)
        elif kind == "given":
            d.ellipse([x - r * 0.3, y - r * 0.3, x + r * 0.3, y + r * 0.3], fill=c)
        else:
            d.ellipse(ring, outline=c, width=round(t * 0.8))
            if kind == "rounded":                                           # about: a wave
                self.stroke([(x + r * (i / 12 - 0.5), y - r * 0.2 * math.sin(i / 12 * 2 * math.pi)) for i in range(13)], t * 0.9, c)
            elif kind == "carried":                                         # comes from further up: an arrow
                self.stroke(at((-0.48, 0), (0.42, 0)), t * 0.9, c)
                self.stroke(at((0.1, -0.34), (0.45, 0), (0.1, 0.34)), t * 0.9, c)
            elif kind == "one_of":                                          # half of it
                d.pieslice([x - r * 0.62, y - r * 0.62, x + r * 0.62, y + r * 0.62], 90, 270, fill=c)
            else:
                q = _text("?", r * 1.5, "bold")
                self.box(q, x - q.w / 2, y + (q.h - q.d) / 2, c)


class _Item:
    """One row, measured: where its lines go and how tall it is."""

    def __init__(self, row: dict, width: float, column: float, side: float):
        k = K
        self.mark = str(row.get("mark") or "")
        self.step = _words(row.get("step"), 4)
        tree, words = row.get("_tree"), _words(row.get("text"))
        self.lines: list[tuple[Box, float, float, tuple]] = []              # box, x, baseline, colour
        self.right, y, first = 0.0, 0.0, None

        def add(b: Box, x: float, gap: float, colour, least_h: float, least_d: float):
            nonlocal y, first
            top = y + (gap if self.lines else 0)
            line = top + max(b.h, least_h)
            self.lines.append((b, x, line, colour))
            y = line + max(b.d, least_d)
            self.right = max(self.right, x + b.w)
            return line
        if tree is not None:
            for b in _paragraph(words, 14.5 * k, width, 2) if words else []:
                add(b, 0, 4 * k, DIM, 11 * k, 3 * k)
            for i, b in enumerate(_fit(tree, column, width, EM * k)[0]):
                line = add(b, 0, (9 if b.h < 1.6 * EM * k else 16) * k, INK, 0.72 * EM * k, 0.24 * EM * k)
                if not i:
                    first = line - _axis(EM * k)
        else:
            for i, b in enumerate(_paragraph(words or "…", 18 * k, width, 5)):
                line = add(b, 0, 6 * k, TEXT, 14 * k, 4 * k)
                if not i:
                    first = line - 6.5 * k
        self.middle = first
        self.note = _words(row.get("note"))
        self.beside: list[Box] = []
        self.colour = COLOUR.get(self.mark, DIM)
        if self.note and side:
            self.beside = _paragraph(self.note, 15 * k, side, 4)
        elif self.note:
            for i, b in enumerate(_paragraph(self.note, 15 * k, width, 3)):
                add(b, 0, (9 if not i else 5) * k, self.colour, 11 * k, 3 * k)
        self.h = y

    def note_top(self) -> float:
        return self.middle - (len(self.beside) - 1) * 10 * K + 5 * K        # baseline of the first line of the note


def _picture(title: str, rows: list[dict], note: str):
    k = K
    pad, gutter = 30 * k, 62 * k                                            # gutter: step number and mark
    most = W_MAX * k - 2 * pad - gutter
    column = 0.0
    for r in rows:
        if r["_tree"] is not None:
            f = _Formula(r["_tree"], EM * k)
            r["_right"] = f.left_w
            if f.aligned and f.left_w <= most * 0.33:
                column = max(column, f.left_w)
    # remarks stand in a column of their own when all of them fit there, else under their line
    items = [_Item(r, most, column, 0) for r in [{**r, "note": ""} for r in rows]]
    notes = [_words(r.get("note")) for r in rows]
    right = max((i.right for i in items), default=0.0)
    side = 0.0
    if any(notes):
        longest = max(_text(n, 15 * k, "sans").w for n in notes)
        room = most - right - 34 * k
        if room >= min(longest, 230 * k):
            side = min(longest + 2, room, 330 * k)
        items = [_Item(r, most, column, side) for r in rows]
        right = max(i.right for i in items) + (34 * k + side if side else 0)
    gap = 20 * k
    head = _paragraph(_words(title, 200) or "Working", 20 * k, most + gutter, 2, "bold")
    foot = _paragraph(_words(note), 15 * k, most + gutter, 4) if _words(note) else []
    top = pad + len(head) * 27 * k + 20 * k
    bottom = pad + (len(foot) * 21 * k + 16 * k if foot else 0)

    # the newest rows, and the first wrong one: that is the row the talk is about
    wrong = next((i for i, it in enumerate(items) if it.mark == "wrong"), None)
    room, kept = H_MAX * k - top - bottom, []
    if wrong is not None:
        room -= items[wrong].h + gap
    for i in range(len(items) - 1, -1, -1):
        need = 0 if i == wrong else max(items[i].h, len(items[i].beside) * 20 * k) + gap
        if kept and need > room - (26 * k if i else 0):
            break
        room -= need
        kept.append(i)
    if wrong is not None and wrong not in kept:
        kept.append(wrong)
    kept.sort()
    layout, y, last = [], top + 4 * k, -1                                   # (item or None for "…", y)
    for i in kept:
        if i != last + 1:
            layout.append((None, y))
            y += 30 * k
        it = items[i]
        extra = max(0.0, -(it.note_top() - 12 * k)) if it.beside else 0.0
        layout.append((i, y + extra))
        y += extra + max(it.h, it.note_top() + (len(it.beside) - 1) * 20 * k + 4 * k if it.beside else 0) + gap
        last = i
    heads = max([b.w for b in head] + [b.w for b in foot])
    width = min(W_MAX * k, max(W_MIN * k, right + gutter + 2 * pad, heads + 2 * pad))
    width -= width % SS
    height = y - gap + 12 * k + bottom
    height -= height % SS

    c = _Canvas(width, height)
    for i, b in enumerate(head):
        c.box(b, pad, pad + (17 + 27 * i) * k, TEXT)
    line_y = round(top - 12 * k)
    c.d.rectangle([pad, line_y, width - pad, line_y + k - 1], fill=GRID)
    x = pad + gutter
    for i, y in layout:
        if i is None:
            for n in range(3):
                c.d.ellipse([x + (4 + 11 * n) * k, y + 5 * k, x + (8 + 11 * n) * k, y + 9 * k], fill=DIM)
            continue
        it = items[i]
        low = y + max(it.h, it.note_top() + (len(it.beside) - 1) * 20 * k + 4 * k if it.beside else 0)
        if i == wrong or it.mark == "now":
            fill, edge = ((46, 18, 32), RED) if i == wrong else ((12, 27, 45), CYAN)
            area = [pad - 14 * k, y - 9 * k, width - pad + 14 * k, low + 9 * k]
            c.d.rounded_rectangle(area, 7 * k, fill=fill, outline=edge if i == wrong else None, width=round(1.2 * k))
            c.d.rounded_rectangle([area[0], area[1], area[0] + 5 * k, area[3]], 2.5 * k, fill=edge)
        mid = y + it.middle
        if it.step:
            b = _text(it.step, 14 * k, "sans")
            c.box(b, pad + 16 * k - b.w, mid + 5 * k, DIM)
        c.mark(it.mark, pad + 36 * k, mid, 10.5 * k)
        for b, bx, by, colour in it.lines:
            c.box(b, x + bx, y + by, colour)
        for n, b in enumerate(it.beside):
            c.box(b, x + right - side, y + it.note_top() + n * 20 * k, it.colour)
    if foot:
        fy = height - bottom + 4 * k
        c.d.rectangle([pad, round(fy), width - pad, round(fy) + k - 1], fill=GRID)
        for i, b in enumerate(foot):
            c.box(b, pad, fy + (24 + 21 * i) * k, DIM)
    return c.img.reduce(SS)


def _tidy(folder: Path, keep: int) -> None:
    """The user's working stays on the disk no longer than needed."""
    try:
        files = sorted(folder.glob("working-*.png"), key=lambda f: f.name)
    except OSError:
        return
    for f in files[:-keep]:
        try:
            f.unlink()
        except OSError:                                                     # still open somewhere; next time
            pass


def draw(title: str, rows: list[dict], path=None, note: str = "") -> Path:
    """A PNG of the working. rows: {"tree", "text", "mark", "note", "step"}, all optional; see /plugins/_working.py for the marks.
    A row that can't be set as a formula is shown as text. Without a path it goes into a temporary folder that keeps only the
    newest few."""
    usable = []
    for r in list(rows or [])[-MAX_ROWS:]:
        r = dict(r) if isinstance(r, dict) else {"text": r}
        r["_tree"] = None
        if r.get("tree"):
            try:
                tree = _norm(r["tree"])
                with _lock:
                    _Formula(tree, EM)                                      # small and quick: does it work at all?
                r["_tree"] = tree
            except Exception:                                               # nested too deeply, or not a tree
                r["text"] = r.get("text") or plain(r["tree"])
        usable.append(r)
    with _lock:
        img = _picture(title, usable, note)
    if path is None:
        folder = Path(tempfile.gettempdir()) / "jarvis_working"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"working-{time.time_ns():020d}.png"
        img.save(path)
        _tidy(folder, KEEP_FILES)
        return path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")
    return path


# ── one line of text ────────────────────────────────────────────────────────────────────────────────────────────

_SUP = {**dict(zip("0123456789+-−ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻ⁿⁱ"))}
_SUB = dict(zip("0123456789aehijklmnoprstuvx+-−", "₀₁₂₃₄₅₆₇₈₉ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ₊₋₋"))
_VULGAR = {("1", "2"): "½", ("1", "4"): "¼", ("3", "4"): "¾", ("1", "3"): "⅓", ("2", "3"): "⅔"}


def _raised(s: str) -> str:
    return "".join(_SUP[c] for c in s) if s and all(c in _SUP for c in s) else "^" + (s if len(s) == 1 else f"({s})")


def _name(name: str, hat: bool = False) -> str:
    head, sub, primes = _split(name)
    if hat:
        head = unicodedata.normalize("NFC", head + "\u0302")                # î is one letter, k̂ is two
    low = "" if not sub else "".join(_SUB[c] for c in sub) if all(c in _SUB for c in sub) else "_" + sub
    return head + low + primes


def _p(node, closed: bool = False) -> str:
    kind = node[0]
    br = lambda n, yes=True: f"({_p(n)})" if yes else _p(n)                 # noqa: E731
    if kind == "num":
        if not _is_sci(node):
            return node[1]
        a, b = _sci(node[1])
        return f"{a}×10{_raised(b)}"
    if kind == "sym":
        return _name(node[1])
    if kind == "unit":
        unit = "".join(n + (_raised(p) if p else "") for n, p in _unit_parts(node[2]))
        return br(node[1], _unit_brackets(node[1])) + ("" if unit in ("°", "%") else " ") + unit
    if kind == "sum":
        return "".join((f" {s.replace('-', '−')} " if s else "") + br(t, bool(s) and _low(t)) for s, t in node[1])
    if kind in ("neg", "pm"):
        return ("−" if kind == "neg" else "±") + br(node[1], _low(node[1]))
    if kind == "prod":
        f, out = node[1], ""
        for i, n in enumerate(f):
            half = _VULGAR.get((n[1][1], n[2][1])) if n[0] == "/" and n[1][0] == n[2][0] == "num" else None
            b = _factor_brackets(f, i, True) and not half
            piece = half or br(n) if b or half else _p(n, i < len(f) - 1 and not _open(f[i + 1]))
            if i:
                link = _link(f[i - 1], n, was, b)
                if not link and "_" in out[-6:].split(" ")[-1] and not b:   # k_B T must not become k_BT
                    link = " "
                out += {"×": " × ", "·": "·"}.get(link, link)
            out, was = out + piece, b
        return out
    if kind == "/":
        a, b = node[1], node[2]
        lone = a[0] == "sym" or a[0] == "num"
        return (br(a, _low(a) or _mid(a) or a[0] == "/") + "/" + br(b, _low(b) or _mid(b) or b[0] in ("prod", "/") or _is_sci(b)
                or b[0] == "unit" and not lone or b[0] == "unit" and "/" in b[2]))
    if kind == "^":
        if _func_power(node):
            return _pf(node[1][1], node[1][2][0], closed, _raised(node[2][1]))
        return br(node[1], not _atom(node[1]) or _is(node[1], "det")) + _raised(_p(node[2]))
    if kind == "fact":
        return br(node[1], node[1][0] not in ("num", "sym") or _is_sci(node[1])) + "!"
    if kind in ("or", "and"):
        return f" {kind} ".join(_p(n) for n in node[1])
    if kind == "rel":
        return _p(node[1][0]) + "".join(f" {RELS[r]} {_p(e)}" for r, e in zip(node[2], node[1][1:]))
    name, args = node[1], node[2]
    if name in ("vec", "row"):
        return f"({', '.join(_p(x) for x in args)})"
    if name == "mat":
        return f"[{'; '.join(', '.join(_p(x) for x in r if x) for r in _rows(args))}]"
    if name == "eye":
        return _name("I_" + args[0][1]) if args and args[0][0] in ("num", "sym") else "I"
    if name in ("dot", "cross"):
        return (" · " if name == "dot" else " × ").join(br(x) if _side_brackets(x, True) else _p(x, not i) for i, x in enumerate(args))
    a = args[0]
    if x := _letter(node):
        return _name(x[0], x[1] == "hat")
    if name in ("inv", "transpose"):
        return br(a, not _atom(a) or _is(a, "det")) + ("⁻¹" if name == "inv" else "ᵀ")
    if name == "norm":
        return f"|{_p(a)}|"
    if name == "angle":
        return f"∠({', '.join(_p(x) for x in args)})"
    if name in ("sqrt", "cbrt"):
        return ("√" if name == "sqrt" else "∛") + br(a, not (a[0] == "sym" or a[0] == "num" and not _is_sci(a)))
    if name == "exp":
        return "e" + _raised(_p(a))
    if name in ("abs", "floor", "ceil"):
        l, r = {"abs": "||", "floor": "⌊⌋", "ceil": "⌈⌉"}[name]
        return l + _p(a) + r
    if name == "diff":
        n = "" if len(args) < 3 or args[2] == ("num", "1") else _raised(_p(args[2]))
        if _letter(a):
            return f"d{n}{_p(a)}/d{_p(args[1])}{n}"
        return f"d{n}/d{_p(args[1])}{n} ({_p(a)})"
    if name in ("int", "sum", "prod"):
        sign = {"int": "∫", "sum": "∑", "prod": "∏"}[name]
        if name == "int":
            limits = ""
            if len(args) == 4:
                lo, hi = _p(args[2]), _p(args[3])
                simple = all(c in _SUB for c in lo) and all(c in _SUP for c in hi)
                limits = "".join(_SUB[c] for c in lo) + _raised(hi) if simple else f"[{lo} to {hi}]"
            return f"{sign}{limits} {br(a, a[0] in ('sum', 'pm'))} d{_p(args[1])}"
        return f"{sign}[{_p(args[1])}={_p(args[2])} to {_p(args[3])}] {br(a, _low(a))}"
    if name in ("bs_call", "bs_put"):
        return ("Call(" if name == "bs_call" else "Put(") + ", ".join(_p(x) for x in args) + ")"
    if name == "log" and len(args) == 2:
        base = _p(args[1])
        return "log" + ("".join(_SUB[c] for c in base) if all(c in _SUB for c in base) else f"_({base})") + f"({_p(a)})"
    if len(args) > 1:
        return f"{SHOWN.get(name, name)}({', '.join(_p(x) for x in args)})"
    return _pf(name, a, closed)


def _pf(name: str, arg, closed: bool, sup: str = "") -> str:
    head = ("log₂" if name == "log2" else SHOWN.get(name, name)) + sup
    return f"{head} {_p(arg)}" if name in OPEN and _bare(arg) and not closed else head + (_p(arg) if _is(arg, "vec", "mat") else f"({_p(arg)})")


def plain(tree) -> str:
    """One line of ordinary text."""
    try:
        return _p(_norm(tree))
    except Exception:                                                       # deeper than Python can follow, or not a tree
        return "a formula too long to write here"


# ── said aloud ──────────────────────────────────────────────────────────────────────────────────────────────────

_COUNT = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
          "eighteen nineteen twenty").split()
_PARTS = {"2": ("half", "halves"), "3": ("third", "thirds"), "4": ("quarter", "quarters"), "5": ("fifth", "fifths"), "6": ("sixth", "sixths"),
          "8": ("eighth", "eighths"), "10": ("tenth", "tenths")}
_SAID = {"sin": "sine", "cos": "cosine", "tan": "tangent", "sec": "secant", "csc": "cosecant", "cot": "cotangent", "asin": "arc sine",
         "acos": "arc cosine", "atan": "arc tangent", "sinh": "hyperbolic sine", "cosh": "hyperbolic cosine", "tanh": "hyperbolic tangent",
         "asinh": "inverse hyperbolic sine", "acosh": "inverse hyperbolic cosine", "atanh": "inverse hyperbolic tangent", "ln": "natural log",
         "log": "log", "log2": "log base two", "sign": "sign", "floor": "floor", "ceil": "ceiling", "normcdf": "normal distribution function",
         "normpdf": "normal density", "norminv": "inverse normal", "mean": "mean", "var": "variance", "sd": "standard deviation",
         "min": "smallest", "max": "largest", "atan2": "arc tangent"}
_REL_SAID = {"=": "equals", "<": "is less than", ">": "is greater than", "<=": "is less than or equal to", ">=": "is greater than or equal to",
             "≈": "is about", "!=": "is not equal to"}
_UNIT_SAID = {"m": "metre", "g": "gram", "s": "second", "A": "ampere", "K": "kelvin|kelvin", "mol": "mole", "cd": "candela", "N": "newton",
              "J": "joule", "W": "watt", "Pa": "pascal", "V": "volt", "C": "coulomb", "Hz": "hertz|hertz", "F": "farad", "T": "tesla|tesla",
              "Wb": "weber", "H": "henry|henries", "Ω": "ohm", "eV": "electronvolt", "L": "litre", "l": "litre", "rad": "radian", "h": "hour",
              "hr": "hour", "min": "minute", "day": "day", "yr": "year", "year": "year", "°": "degree", "°C": "degree Celsius|degrees Celsius",
              "°F": "degree Fahrenheit|degrees Fahrenheit", "%": "percent|percent", "Å": "angstrom", "bar": "bar", "atm": "atmosphere",
              "km": "kilometre", "kg": "kilogram", "cal": "calorie", "Bq": "becquerel", "t": "tonne", "S": "siemens|siemens", "lm": "lumen"}
_PREFIX = {"k": "kilo", "M": "mega", "G": "giga", "T": "tera", "m": "milli", "µ": "micro", "μ": "micro", "u": "micro", "n": "nano", "p": "pico",
           "f": "femto", "c": "centi", "d": "deci", "h": "hecto"}


def _unit_word(name: str) -> tuple[str, str]:
    front = ""
    word = _UNIT_SAID.get(name)
    if word is None and name[:1] in _PREFIX and name[1:] in _UNIT_SAID:
        front, word = _PREFIX[name[0]], _UNIT_SAID[name[1:]]
    one, _, many = (word or f"{name}|{name}").partition("|")
    return front + one, front + (many or one + "s")


def _say_unit(unit: str, single: bool) -> str:
    top, below, under, group = [], [], False, 0
    for name, power in _unit_parts(unit):
        if name == "/":
            under = True
        elif name in "()":
            group += 1 if name == "(" else -1
        elif name == " ":
            under = under and group > 0
        else:
            down = under or power.startswith("−")
            (below if down else top).append((name, power.lstrip("+−") if power.lstrip("+−") != "1" else ""))
            under = under and group > 0

    def say(name: str, power: str, many: bool) -> str:
        w = _unit_word(name)[many]
        if power in ("2", "3") and w.rstrip("s").endswith(("metre", "metres")):
            return ("square " if power == "2" else "cubic ") + w
        return w + ({"": "", "2": " squared", "3": " cubed"}.get(power) if power in ("", "2", "3") else f" to the {power}")
    out = [say(n, p, i == len(top) - 1 and not single) for i, (n, p) in enumerate(top)]
    return " ".join(out + (["per"] + [say(n, p, False) for n, p in below] if below else []))


class _Voice:
    def __init__(self, tree):
        seen: set[str] = set()
        stack = [tree]
        while stack:
            n = stack.pop()
            if isinstance(n, tuple):
                if len(n) == 2 and n[0] == "sym":
                    seen.add(n[1].partition("_")[0].rstrip("'"))
                else:
                    stack.extend(n)
        self.capital = {s for s in seen if len(s) == 1 and s.isupper() and s.lower() in seen}      # V and v on one line

    def name(self, name: str) -> str:
        head, sub, primes = _split(name)
        spelt = {v: k for k, v in LETTERS.items()} | {"ħ": "h bar", "ℓ": "ell", "∞": "infinity"}
        words = [spelt.get(c, c).lower() if c in spelt else c for c in head] if len(head) < 3 or head.isupper() or head[0] in spelt else [head]
        if head in self.capital:
            words = ["capital " + head]
        for p in sub.split(",") if sub else []:
            words.append(self.number(p) if p.isdigit() else spelt.get(p, p))
        return " ".join(words + ["prime"] * len(primes))

    @staticmethod
    def number(text: str) -> str:
        if "e" in text.lower():
            a, b = _sci(text)
            return f"{_Voice.number(a)} times ten to the {_Voice.power(b)}"
        return _COUNT[int(text)] if text.isdigit() and int(text) <= 20 and len(text) < 3 else text

    @staticmethod
    def power(b: str) -> str:
        return ("minus " if b.startswith("−") else "") + _Voice.number(b.lstrip("−"))

    def held(self, n, yes: bool = True) -> str:
        return f"open bracket {self.say(n)} close bracket" if yes else self.say(n)

    def join(self, parts) -> str:
        """(word before it, node, in brackets?): after the last entry of a vector comes a pause."""
        out, pause = "", ""
        for word, n, br in parts:
            out += pause * bool(out) + word + self.held(n, br)
            pause = "," if not br and _ends_array(n) else ""
        return out

    def of(self, words: str, n) -> str:
        """"the square root of x plus one" says nothing about where the root ends, so a longer one gets its end said."""
        return f"{words} of {self.held(n, n[0] in ('sum', 'pm'))}"

    def say(self, node) -> str:
        kind = node[0]
        if kind == "num":
            return self.number(node[1])
        if kind == "sym":
            return self.name(node[1])
        if kind == "unit":
            v = node[1]
            return self.held(v, _unit_brackets(v)) + " " + _say_unit(node[2], v == ("num", "1"))
        if kind == "sum":
            words = {"": "", "+": " plus ", "-": " minus ", "±": " plus or minus "}
            return self.join((words[s], t, bool(s) and _low(t)) for s, t in node[1])
        if kind in ("neg", "pm"):
            return ("minus " if kind == "neg" else "plus or minus ") + self.held(node[1], _low(node[1]))
        if kind == "prod":
            f, parts = node[1], []
            for i, n in enumerate(f):
                b, was, word = _low(n) or _mid(n), i and (_low(f[i - 1]) or _mid(f[i - 1])), ""
                if i:
                    times = (_link(f[i - 1], n, was, b) in ("×", "·") or b or was or _open(n) and _numeric(n) or _starts_bracket(n)
                             or _array(n) or _ends_array(f[i - 1]) or _is(n, "det", "tr", "norm", "eye", "angle", "inv", "transpose"))
                    word = " times " if times else " "
                parts.append((word, n, b))
            return self.join(parts)
        if kind == "/":
            a, b = node[1], node[2]
            if a[0] == b[0] == "num" and b[1] in _PARTS and a[1].isdigit() and 0 < int(a[1]) < int(b[1]):
                return f"{self.number(a[1])} {_PARTS[b[1]][a[1] != '1']}"
            if a[0] in ("sum", "/") or _mid(a):                              # a plus b, all over c
                return f"{self.say(a)}, all over {self.held(b, b[0] in ('sum', '/', 'neg'))}"
            return f"{self.say(a)} over {self.held(b, b[0] in ('sum', '/', 'neg'))}"
        if kind == "^":
            base, p = node[1], node[2]
            n = {("num", "2"): "squared", ("num", "3"): "cubed"}.get(p)
            if _func_power(node):
                return self.of(f"{_SAID[base[1]]} {n or 'to the ' + self.say(p)}", base[2][0])
            b = self.held(base, not _atom(base))
            long = p[0] in ("sum", "prod", "/", "neg") and not (p[0] == "neg" and p[1][0] in ("num", "sym"))
            return f"{b} {n}" if n else f"{b} to the power {self.say(p)}{',' if long else ''}"
        if kind == "fact":
            return self.held(node[1], node[1][0] not in ("num", "sym")) + " factorial"
        if kind in ("or", "and"):
            return f" {kind} ".join(self.say(n) for n in node[1])
        if kind == "rel":
            return self.join((f" {_REL_SAID[r]} " if r else "", e, False) for r, e in zip(("", *node[2]), node[1]))
        return self.call(node[1], node[2])

    def vectors(self, name: str, args) -> str | None:
        if name in ("vec", "row"):
            return "the vector " + ", ".join(self.say(x) for x in args) if args else "the empty vector"
        if name == "mat":
            rows = [", ".join(self.say(x) for x in r if x) for r in _rows(args)]
            return f"the matrix with row{'s' * (len(rows) > 1)} {', and '.join(rows)}" if any(rows) else "the empty matrix"
        if name == "eye":
            return "the identity matrix"
        if name in ("dot", "cross"):
            return self.join((f" {name} " if i else "", x, _side_brackets(x, False)) for i, x in enumerate(args))
        if name == "arrow":
            return self.say(args[0])
        if name == "hat":
            return self.say(args[0]) + " hat" if args[0][0] == "sym" else self.of("the unit vector", args[0]).replace(" of ", " along ", 1)
        if name in ("inv", "transpose"):
            a = args[0]
            return self.held(a, not (_atom(a) or _is(a, "inv", "transpose"))) + "," * (_atom(a) and _ends_array(a)) + (" inverse" if name == "inv" else " transposed")
        if name in ("norm", "det", "tr"):
            return self.of({"norm": "the length", "det": "the determinant", "tr": "the trace"}[name], args[0])
        if name == "angle":
            return "the angle between " + " and ".join(self.say(x) for x in args)
        return None

    def call(self, name: str, args) -> str:
        if (said := self.vectors(name, args)) is not None:
            return said
        a = args[0]
        if name in ("sqrt", "cbrt"):
            return self.of("the square root" if name == "sqrt" else "the cube root", a)
        if name == "exp":
            return self.say(("^", ("sym", "e"), a))
        if name == "abs":
            return "the absolute value of " + self.say(a)
        if name == "diff":
            n = "" if len(args) < 3 or args[2] == ("num", "1") else {"2": "second ", "3": "third "}.get(args[2][1], f"{self.say(args[2])}th ")
            return f"the {n}derivative of {self.say(a)}, with respect to {self.say(args[1])}"
        if name == "int":
            limits = f" from {self.say(args[2])} to {self.say(args[3])}" if len(args) == 4 else ""
            return f"the integral{limits} of {self.say(a)}, with respect to {self.say(args[1])}"
        if name in ("sum", "prod"):
            return f"the {'sum' if name == 'sum' else 'product'} from {self.say(args[1])} equals {self.say(args[2])} to {self.say(args[3])} of {self.held(a, _low(a))}"
        if name == "comb":
            return f"{self.say(a)} choose {self.say(args[1])}"
        if name == "perm":
            return f"the number of ways to arrange {self.say(args[1])} out of {self.say(a)}"
        if name in ("bs_call", "bs_put"):
            return f"the Black Scholes price of the {name[3:]}"
        if name == "log" and len(args) == 2:
            return f"log base {self.say(args[1])} of {self.held(a, a[0] in ('sum', 'pm'))}"
        said = _SAID.get(name, name)
        if len(args) > 1:
            return f"the {said} of " + ", ".join(self.say(x) for x in args[:-1]) + f" and {self.say(args[-1])}"
        if name in TRIG and _bare(a):
            return f"{said} {self.say(a)}"
        return self.of(("the " if name not in OPEN or name == "ln" else "") + said, a)


def spoken(tree) -> str:
    """How a teacher would say it."""
    try:
        tree = _norm(tree)
        return re.sub(r",(?=,|$)", "", re.sub(r"\s+", " ", _Voice(tree).say(tree))).strip()
    except Exception:
        return "a formula too long to say"
