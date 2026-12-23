"""
plugins/_working.py — is this step of the working true? Calculated, never asked of a model.

    c = Checker(problem)                      the dict described in plugins/_problem.py; WorkingError if it can't be used
    c.check("v = 19.8", earlier)              {"verdict", "line", "tree", "why", "left", "right", "clue", "goal", "defines"}
    c.check_all(lines)                        {"lines": [...], "first_wrong": 2 or None}
    c.value("v"), c.value("m g h", "kJ")      {"text": "19.8 m/s", "values": [19.8]} or None
    c.verify_steps(steps), c.solved

The verdicts: right, rounded (true within the figures written), one_of (true for some of the solutions), carried (false, but it
follows from an earlier slip), wrong, unit (the two sides measure different things), unknown (can't be decided).

How: the problem's relations are solved numerically into WORLDS, sets of values in SI units that satisfy them all: one world for
each root, and several random draws when some symbols have no value, so that "v = sqrt(2 g h)" can be checked without numbers.
A line is right when it holds in every world. A line can be READ in several ways (is "20" in m/s or in km/h, is "sin(30)" in
degrees?). It is right if any sensible reading is, and wrong only if all of them are false. Being told you are wrong when you
are right is the one thing this must not do, so every doubt ends in "unknown".

Every value travels with an error (see _Eval): either the tiny error of the calculation itself, which decides "right", or the
rounding of the numbers as they were written, which decides "rounded".
"""
from __future__ import annotations

import itertools
import math
import re
import statistics
import time

import numpy as np

from plugins import _units
from plugins._mathline import LineError, names as _names, parse

BUILD_SECONDS, CHECK_SECONDS, VARIANT_SECONDS = 1.6, 0.8, 0.25
MAX_RELATIONS, MAX_SYMBOLS, MAX_EARLIER, MAX_NODES = 30, 60, 40, 6000
EPS = 3e-9                                 # relative error allowed for each number of a calculation
CLOSE = 0.003                              # this near counts as rounding along the way, whatever was written
RIGHT, ROUNDED, LOOSE, UNDEF, FALSE = 4, 3, 2, 1, 0
NONE = _units.NONE
TRIG, ARC = ("sin", "cos", "tan", "sec", "csc", "cot"), ("asin", "acos", "atan", "atan2")
ZERO, ONE, TWO, PI = ("num", "0"), ("num", "1"), ("num", "2"), ("sym", "pi")
BUILT_IN = {"pi", "e", "inf"}
_POSITIVE = re.compile(r"speed|distance|length|mass|time|radius|height|magnitude|width|depth|wavelength|frequency|period|area|volume"
                       r"|density|resist|temperature|thickness|diameter|number of|probability", re.I)
_CHANGE = re.compile(r"change|differ|rise|fall|drop|increase|decrease", re.I)
_WHOLE = re.compile(r"number of|integer|whole", re.I)


class WorkingError(ValueError):
    """The problem itself can't be used; the text says why."""


class _Undecided(Exception):
    """This can't be calculated, so nothing may be concluded from it."""


class _TimeUp(_Undecided):
    pass


class _Mismatch(Exception):
    def __init__(self, a, b):
        super().__init__()
        self.a, self.b = a, b


_SAFE = (_Undecided, _Mismatch, RecursionError, ArithmeticError, ValueError, TypeError, IndexError, KeyError, MemoryError)


class _Clock:
    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds

    def tick(self) -> None:
        if time.monotonic() > self.end:
            raise _TimeUp


# ── Trees ─────────────────────────────────────────────────────────────────────

def _kids(n) -> tuple:
    if n[0] in ("num", "sym"):
        return ()
    if n[0] == "unit":
        return (n[1],)
    if n[0] == "call":
        return n[2]
    return n[1] if n[0] in ("rel", "or", "and") else n[1:]


def _with(n, kids):
    kids = tuple(kids)
    if n[0] in ("num", "sym"):
        return n
    if n[0] == "unit":
        return ("unit", kids[0], n[2])
    if n[0] == "call":
        return ("call", n[1], kids)
    if n[0] == "rel":
        return ("rel", kids, n[2])
    return (n[0], kids) if n[0] in ("or", "and") else (n[0], *kids)


def _walk(n):
    stack = [n]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(_kids(n))


def _map(n, f):
    """f(node) gives a replacement or None to look further down."""
    new = f(n)
    return new if new is not None else _with(n, [_map(k, f) for k in _kids(n)])


def _has(n, name: str) -> bool:
    return name in _names(n)


def _count(n, name: str) -> int:
    return sum(k == ("sym", name) for k in _walk(n))


def _calls(n, *functions) -> bool:
    return any(k[0] == "call" and k[1] in functions for k in _walk(n))


def _indefinite(n) -> bool:
    return any(k[0] == "call" and k[1] == "int" and len(k[2]) == 2 for k in _walk(n))


def _literal(n):
    """The number of "19.8", "-19.8" or "19.8[m/s]"; None for anything that still has to be worked out."""
    while n[0] in ("neg", "unit"):
        n = n[1]
    return n if n[0] == "num" else None


def _bare(n) -> bool:
    """Only numbers, no symbol and no unit: it may stand for a quantity whose unit was left out."""
    return not any(k[0] == "unit" or k[0] == "sym" and k[1] not in BUILT_IN for k in _walk(n))


def _signs(n) -> list:
    """The line with + and with - for every ±, the upper signs together and the lower ones together."""
    if not any(k[0] == "±" for k in _walk(n)):
        return [n]

    def pick(op):
        def f(k):
            return (op, _map(k[1], f), _map(k[2], f)) if k[0] == "±" else None
        return _map(n, f)
    return [pick("+"), pick("-")]


def _pairs(rel) -> list:
    return [(rel[1][i], rel[1][i + 1], op) for i, op in enumerate(rel[2])]


def _add(a, b):
    return b if a == ZERO else a if b == ZERO else ("+", a, b)


def _sub(a, b):
    return a if b == ZERO else ("neg", b) if a == ZERO else ("-", a, b)


def _mul(a, b):
    return ZERO if ZERO in (a, b) else b if a == ONE else a if b == ONE else ("*", a, b)


def _div(a, b):
    return ZERO if a == ZERO else a if b == ONE else ("/", a, b)


def _fn(f, *args):
    return ("call", f, args)


# ── Units ─────────────────────────────────────────────────────────────────────

_unit_cache: dict[str, tuple] = {}


def _unit(text: str) -> tuple[float, float, tuple]:
    """(factor, offset, dimension): SI = number * factor + offset."""
    t = str(text or "").strip()
    if t not in _unit_cache:
        u = re.sub(r"°\s*([CF])\b", r"deg\1", t).replace("%", " percent ").replace("Å", "angstrom")
        u = re.sub(r"\bdeg(?:rees?)?\s+([CF])\b", r"deg\1", u)
        if u in ("degC", "celsius", "Celsius"):
            got = (1.0, 273.15, _units.TH)
        elif u in ("degF", "fahrenheit", "Fahrenheit"):
            got = (5 / 9, 459.67 * 5 / 9, _units.TH)
        elif not u:
            got = (1.0, 0.0, NONE)
        else:
            if re.search(r"\d{4}", u) or len(u) > 60:
                raise _units.UnitError("that is not a unit")
            q = _units.parse(re.sub(r"\bdegC\b", "K", re.sub(r"\bdegF\b", "(5 K / 9)", u)))
            if not (math.isfinite(q.v) and q.v > 0):
                raise _units.UnitError("that is not a unit")
            got = (q.v, 0.0, q.d)
        if len(_unit_cache) > 500:
            _unit_cache.clear()
        _unit_cache[t] = got
    return _unit_cache[t]


def _same_dim(a, b) -> bool:
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


# ── Calculating a tree ────────────────────────────────────────────────────────

def _whole(x: float) -> int:
    if not math.isfinite(x) or abs(x - round(x)) > 1e-6 * max(1.0, abs(x)) or abs(x) > 1e9:
        raise ValueError
    return round(x)


def _fact(x):
    n = _whole(x)
    return float(math.factorial(n)) if 0 <= n <= 170 else math.nan


def _comb(n, k, ordered=False):
    n, k = _whole(n), _whole(k)
    if n < 0 or k < 0:
        return math.nan
    if k > n:
        return 0.0
    if n <= 1000:
        return float((math.perm if ordered else math.comb)(n, k))
    return math.exp(math.lgamma(n + 1) - math.lgamma(n - k + 1) - (0 if ordered else math.lgamma(k + 1)))


def _option(kind):
    def price(s, k, t, r, vol, q=0.0):
        from plugins._options import european
        return european(kind, s, k, t, r, q, vol)
    return price


def _slow(f):
    """A function of plain numbers, made to take arrays; NaN where it is undefined."""
    def one(*a):
        try:
            return float(f(*map(float, a)))
        except (ValueError, OverflowError, ZeroDivisionError, statistics.StatisticsError):
            return math.nan
    return lambda *a: np.array([one(*v) for v in zip(*(x.ravel() for x in np.broadcast_arrays(*a)))]).reshape(np.broadcast_shapes(
        *(np.shape(x) for x in a)))


def _spread(*a):
    m = sum(a) / len(a)
    return sum((x - m) ** 2 for x in a)


_F = {
    "sqrt": np.sqrt, "cbrt": np.cbrt, "exp": np.exp, "ln": np.log, "log2": np.log2, "log": np.log10,
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "sec": lambda x: 1 / np.cos(x), "csc": lambda x: 1 / np.sin(x), "cot": lambda x: 1 / np.tan(x),
    "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan, "atan2": np.arctan2, "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh,
    "asinh": np.arcsinh, "acosh": np.arccosh, "atanh": np.arctanh, "abs": np.abs, "sign": np.sign, "floor": np.floor, "ceil": np.ceil,
    "normcdf": _slow(lambda x: 0.5 * math.erfc(-x / math.sqrt(2))), "normpdf": lambda x: np.exp(-x * x / 2) / math.sqrt(2 * math.pi),
    "norminv": _slow(statistics.NormalDist().inv_cdf), "comb": _slow(_comb), "perm": _slow(lambda n, k: _comb(n, k, True)),
    "min": lambda *a: np.min(np.broadcast_arrays(*a), axis=0), "max": lambda *a: np.max(np.broadcast_arrays(*a), axis=0),
    "mean": lambda *a: sum(a) / len(a), "var": lambda *a: _spread(*a) / (len(a) - 1) if len(a) > 1 else np.nan * a[0],
    "sd": lambda *a: np.sqrt(_spread(*a) / (len(a) - 1)) if len(a) > 1 else np.nan * a[0],
    "bs_call": _slow(_option("call")), "bs_put": _slow(_option("put")),
}
_DOMAIN = {"sqrt": (0, np.inf), "asin": (-1, 1), "acos": (-1, 1), "acosh": (1, np.inf)}


def _power(a, b):
    v = np.float_power(a, b)
    odd = np.round(1 / np.where(b == 0, np.nan, b))                          # the real cube root of a negative number
    cube = (a < 0) & np.isnan(v) & (np.abs(odd) % 2 == 1) & (np.abs(odd * b - 1) < 1e-12)
    third = np.round(b * 3)
    cube3 = (a < 0) & np.isnan(v) & ~cube & (np.abs(third - 3 * b) < 1e-9)
    if np.any(cube):
        v = np.where(cube, -np.float_power(np.abs(a), b), v)
    if np.any(cube3):
        v = np.where(cube3, np.float_power(np.abs(a), b) * np.where(third % 2 == 0, 1.0, -1.0), v)
    return v


def _figures(text: str) -> tuple[int, float]:
    """(significant figures, the size of the last figure) of a number as written."""
    m, _, e = text.lower().partition("e")
    whole, dot, part = m.partition(".")
    digits = (whole + part).lstrip("0")
    unit = 10.0 ** (int(e or 0) - len(part))
    return len(digits), unit


class _Eval:
    """Values of trees as (value, error) arrays, one entry per world.

    mode  "si": symbols in SI units. "own": as plain numbers, each in the unit the problem gives it. "base": plain numbers in SI
    deg   numbers inside sin() are degrees, and asin() gives degrees
    ln    log means the natural logarithm. pop: sd and var divide by n
    delta [degC] in the line is a difference of temperature
    written  errors are the rounding of the written numbers, instead of the error of the calculation
    """
    def __init__(self, core, env, clock, mode="si", deg=False, ln=False, pop=False, delta=False, written=False, deriv="near"):
        self.core, self.env, self.clock = core, env, clock
        self.mode, self.deg, self.ln, self.pop, self.delta, self.written, self.deriv = mode, deg, ln, pop, delta, written, deriv
        self.opts = dict(mode=mode, deg=deg, ln=ln, pop=pop, delta=delta, written=written, deriv=deriv)

    def __call__(self, node):
        with np.errstate(all="ignore"):
            v, e = self.go(node)
            v = np.asarray(v, float)
            return np.where(np.isfinite(v), v, np.nan), np.where(np.isfinite(e), e, np.inf)

    def number(self, name, si):
        """A symbol's SI value as the number that stands for it in this mode, and back with si_of."""
        f, off, _d = self.core.units.get(name, (1.0, 0.0, None))
        return (si - off) / f if self.mode == "own" else si

    def si_of(self, name, number):
        f, off, _d = self.core.units.get(name, (1.0, 0.0, None))
        return number * f + off if self.mode == "own" else number

    def go(self, n):
        self.clock.tick()
        kind = n[0]
        if kind == "num":
            v = float(n[1])
            if not self.written:
                return np.float64(v), EPS * abs(v)
            figures, unit = _figures(n[1])
            plain = n[1].isdigit()
            if v in self.core.printed:                                      # a number copied from the problem isn't a rounded one
                return np.float64(v), 0.0
            return np.float64(v), 0.0 if plain and (figures < 2 or self.core.exact) else unit / 2
        if kind == "sym":
            name = n[1]
            if name in self.env:
                v = self.number(name, self.env[name])
                return v, 0.0 if self.written else EPS * np.abs(v)
            if name in ("pi", "e"):
                v = math.pi if name == "pi" else math.e
                return np.float64(v), 0.0 if self.written else 1e-15
            raise _Undecided
        if kind == "unit":
            f, off, _d = self.core.line_unit(n[2])
            v, e = self.go(n[1])
            return v * f + (0 if self.delta else off), e * f
        if kind == "neg":
            v, e = self.go(n[1])
            return -v, e
        if kind == "fact":
            v, _e = self.go(n[1])
            v = _slow(_fact)(np.asarray(v))
            return v, 0.0 if self.written else 1e-9 * np.abs(v)
        if kind in "+-*/^" and len(n) == 3:
            (a, ea), (b, eb) = self.go(n[1]), self.go(n[2])
            if kind in "+-":
                return (a + b if kind == "+" else a - b), ea + eb
            if kind == "*":
                return a * b, np.abs(a) * eb + np.abs(b) * ea + ea * eb
            if kind == "/":
                room = np.abs(b) - eb
                v = np.where((b == 0) | (room <= 0) & (not self.written), np.nan, a) / b
                return v, (ea + np.abs(v) * eb) / np.where(room > 0, room, np.nan)
            v = _power(a, b)
            return v, self.wobble(lambda x: _power(x, b), a, ea, v) + self.wobble(lambda x: _power(a, x), b, eb, v)
        if kind == "call":
            return self.call(n[1], n[2], n)
        raise _Undecided

    @staticmethod
    def wobble(f, a, e, v):
        """How far f moves when its argument is off by e."""
        if not np.any(e):
            return 0.0
        return np.fmax(np.fmax(np.abs(f(a + e) - v), np.abs(f(a - e) - v)), 0.0)

    def call(self, f, args, n):
        if f == "diff":
            tree = self.core.expand(n, self.deriv)
            return self.go(tree)
        if f == "int":
            return self.integral(args)
        if f in ("sum", "prod"):
            return self.series(f, args)
        if f == "_slope":
            return self.slope(*args)
        if f == "log" and len(args) == 2:
            return self.go(("/", _fn("ln", args[0]), _fn("ln", args[1])))
        if f == "log" and self.ln:
            f = "ln"
        got = [self.go(a) for a in args]
        a, e = [np.asarray(x[0], float) for x in got], [x[1] for x in got]
        if f in TRIG and self.in_degrees(args[0]):
            a, e = [a[0] * math.pi / 180], [e[0] * math.pi / 180]
        fun = _F[f]
        if f in ("sd", "var") and self.pop:
            share = (len(a) - 1) / len(a)
            fun = lambda *x, g=fun: g(*x) * (share if f == "var" else math.sqrt(share))      # noqa: E731
        if f in _DOMAIN:                                                                     # sqrt(-1e-17) is sqrt(0)
            lo, hi = _DOMAIN[f]
            small = 1e-9 * np.maximum(1, np.abs(a[0])) if self.written else e[0] + 1e-15
            a[0] = np.where((a[0] < lo) & (a[0] >= lo - small), lo, np.where((a[0] > hi) & (a[0] <= hi + small), hi, a[0]))
        v = fun(*a)
        err = 0.0 if self.written else 1e-14 * np.abs(v)
        if f in ("floor", "ceil", "sign", "comb", "perm"):
            err = err + 0.0
        else:
            for i in range(len(a)):
                err = err + self.wobble(lambda x, i=i: fun(*a[:i], x, *a[i + 1:]), a[i], e[i], v)
        if f in ARC and self.deg and self.mode != "si":
            v, err = v * 180 / math.pi, err * 180 / math.pi
        return v, err

    def in_degrees(self, arg) -> bool:
        if self.mode == "own" and any(k[0] == "sym" and k[1] in self.core.degrees for k in _walk(arg)):
            return True
        return self.deg and _bare(arg) and not _has(arg, "pi")

    # ── one world at a time ──
    def each(self, f):
        """f(evaluator of one world) -> (v, e), for things that need a whole array for themselves."""
        size = max([np.size(v) for v in self.env.values()] + [1])
        if size > 4000:
            raise _Undecided
        out = []
        for i in range(size):
            self.clock.tick()
            env = {k: (np.float64(np.ravel(v)[i]) if np.size(v) > 1 else np.float64(np.ravel(v)[0])) for k, v in self.env.items()}
            try:
                out.append(f(env))
            except (ValueError, ArithmeticError):
                out.append((math.nan, 0.0))
        v, e = np.array([float(x[0]) for x in out]), np.array([float(x[1]) for x in out])
        return (v, e) if size > 1 else (v[0], e[0])

    def at(self, env):
        return _Eval(self.core, env, self.clock, **self.opts)

    def limit(self, env, n):
        for sign, m in ((1.0, n), (-1.0, n[1] if n[0] == "neg" else None)):
            if m == ("sym", "inf"):
                return sign * math.inf, 0.0
        v, e = self.at(env).go(n)
        return float(v), float(e)

    def integral(self, args):
        if len(args) == 2:
            raise _Undecided                                                 # has no value; see _Judge.up_to_constant
        body, var = args[0], args[1][1]

        def one(env):
            (a, ea), (b, eb) = self.limit(env, args[2]), self.limit(env, args[3])
            if a == b:
                return 0.0, 0.0
            if math.isnan(a) or math.isnan(b):
                return math.nan, 0.0

            def f(x):
                v, e = self.at({**env, var: x}).go(body)
                return np.broadcast_to(v, x.shape).astype(float), np.broadcast_to(e, x.shape).astype(float)
            v, err = _integrate(f, a, b, self.clock)
            _s, spill = (0.0, 0.0) if not self.written else _integrate(lambda x: (f(x)[1], np.zeros(x.shape)), a, b, self.clock)
            ends = sum(abs(float(np.nan_to_num(f(np.array([p]))[0][0]))) * q for p, q in ((a, ea), (b, eb)) if q and math.isfinite(p))
            return v, (abs(_s) if self.written and math.isfinite(_s) else 0 if self.written else err + 1e-8 * abs(v)) + ends
        return self.each(one)

    def series(self, f, args):
        body, var = args[0], args[1][1]

        def one(env):
            a, b = self.limit(env, args[2])[0], self.limit(env, args[3])[0]
            lo = _whole(a)

            def terms(hi):
                n = np.arange(lo, hi + 1, dtype=float)
                v, e = self.at({**env, var: n}).go(body)
                return np.broadcast_to(v, n.shape), np.broadcast_to(e, n.shape)
            if math.isinf(b):
                if f == "prod" or b < 0:
                    return math.nan, 0.0
                return _to_infinity(terms, lo)
            hi = _whole(b)
            if hi < lo:
                return (0.0 if f == "sum" else 1.0), 0.0
            if hi - lo > 200_000:
                raise _Undecided
            v, e = terms(hi)
            if f == "sum":
                return float(np.sum(v)), float(np.sum(e))
            p = float(np.prod(v))
            return p, abs(p) * float(np.sum(e / np.where(v == 0, np.nan, np.abs(v)))) if p else 0.0
        return self.each(one)

    def slope(self, body, var):
        """The derivative by differences, for the few functions without a formula here."""
        x = np.asarray(self.go(var)[0], float)
        h = 0.02 * np.where(x == 0, 1.0, np.abs(x))
        table = []
        for i in range(4):
            step = h / 2 ** i
            hi, lo = (self.at({**self.env, var[1]: self.si_of(var[1], x + s)}).go(body)[0] for s in (step, -step))
            table.append((hi - lo) / (2 * step))
        last = table
        for k in range(1, 4):
            last, before = [(4 ** k * b - a) / (4 ** k - 1) for a, b in zip(last, last[1:])], last
        return last[0], 0.0 if self.written else 3 * np.abs(last[0] - before[-1]) + 1e-8 * np.abs(last[0])


def _double_exponential(f, points, weights):
    v, _e = f(points)
    v = np.where(np.isfinite(v), v, np.nan) * weights
    peak = np.nanmax(np.abs(v)) if np.any(np.isfinite(v)) else np.nan
    if np.any(np.isnan(v) & (np.abs(weights) > 1e-10 * np.max(np.abs(weights)))) or np.isnan(peak):
        return math.nan
    return float(np.nansum(v))


def _integrate(f, a, b, clock) -> tuple[float, float]:
    """(value, error) of a definite integral; NaN when it doesn't settle, so a singular one is never given a number."""
    if a > b:
        v, e = _integrate(f, b, a, clock)
        return -v, e
    if math.isinf(a) or math.isinf(b):
        if math.isinf(a) and math.isinf(b):                                  # split at the peak
            grid = np.concatenate([-np.logspace(6, -6, 400), [0.0], np.logspace(-6, 6, 400)])
            y = np.abs(np.nan_to_num(f(grid)[0], posinf=0, neginf=0))
            c = float(grid[int(np.argmax(y))])
            (v1, e1), (v2, e2) = _integrate(f, a, c, clock), _integrate(f, c, b, clock)
            return v1 + v2, e1 + e2
        side, c = (1, a) if math.isinf(b) else (-1, b)
        for scale in (1.0, 1e-3, 1e3, 1e-9, 1e9, 1e-20, 1e20):
            clock.tick()
            sums = []
            for h in (1 / 16, 1 / 32):
                t = np.arange(-4.2, 4.2 + h / 2, h)
                x = scale * np.exp(np.pi / 2 * np.sinh(t))
                sums.append(_double_exponential(f, c + side * x, h * x * np.pi / 2 * np.cosh(t)))
            if all(map(math.isfinite, sums)) and abs(sums[0] - sums[1]) <= 1e-8 * abs(sums[1]) and sums[1]:
                return sums[1], abs(sums[0] - sums[1])
        return math.nan, 0.0
    width, sums = b - a, []
    for h in (1 / 16, 1 / 32):                                              # tanh-sinh copes with roots at the ends
        t = np.arange(h, 3.4, h)
        q = 1 / (1 + np.exp(np.pi * np.sinh(t)))
        w = h * np.pi * np.cosh(t) * q * (1 - q) * width
        x = np.concatenate([a + width * q, [a + width / 2], b - width * q])
        sums.append(_double_exponential(f, x, np.concatenate([w, [h * np.pi / 4 * width], w])))
    size = max(abs(s) for s in sums)
    if all(map(math.isfinite, sums)) and abs(sums[0] - sums[1]) <= 1e-9 * size + 1e-300:
        return sums[1], abs(sums[0] - sums[1])
    (x1, w1), (x2, w2) = (np.polynomial.legendre.leggauss(n) for n in (10, 21))
    edges = np.linspace(a, b, 17)
    lo, hi, total, err = edges[:-1], edges[1:], 0.0, 0.0
    for _round in range(40):                                                # halve the pieces that haven't settled (kinks)
        clock.tick()
        mid, half = (lo + hi)[:, None] / 2, (hi - lo)[:, None] / 2
        s1, s2 = ((np.where(np.isfinite(y := f((mid + half * x).ravel())[0]), y, np.nan).reshape(len(lo), -1) * w).sum(1) * half[:, 0]
                  for x, w in ((x1, w1), (x2, w2)))
        if np.any(np.isnan(s2)):
            return math.nan, 0.0
        gap = np.abs(s1 - s2)
        size = max(size if math.isfinite(size) else 0, abs(total + s2.sum()))
        bad = gap > 1e-10 * size + 1e-300
        total, err = total + float(s2[~bad].sum()), err + float(gap[~bad].sum())
        if not bad.any():
            return total, err
        if bad.sum() > 400:
            break
        centre = (lo + hi)[bad] / 2
        lo, hi = np.concatenate([lo[bad], centre]), np.concatenate([centre, hi[bad]])
    return math.nan, 0.0


def _to_infinity(terms, lo) -> tuple[float, float]:
    """An infinite sum: by adding up when it dies away fast, by Richardson's extrapolation when it falls like 1/n^2."""
    v, _e = terms(lo + 4095)
    if not np.all(np.isfinite(v)):
        cut = int(np.argmin(np.isfinite(v)))
        if cut < 20 or np.any(np.abs(v[cut - 5:cut]) > 1e-15 * np.max(np.abs(v[:cut]))):
            return math.nan, 0.0
        v = v[:cut]
    total, size = float(np.sum(v)), float(np.max(np.abs(v))) or 1.0
    if np.max(np.abs(v[-10:])) * len(v) < 1e-13 * size:
        return total, 1e-12 * size
    if not np.all(np.isfinite(v)) or len(v) < 4096:
        return math.nan, 0.0
    part = np.cumsum(v)
    last = [float(part[2 ** k - 1]) for k in range(6, 13)]
    tail = np.abs(v[[1023, 2047, 4095]])
    if not (tail[2] < 0.45 * tail[1] < 0.45 * 0.45 * tail[0] * 1.02):         # like 1/n or slower: it has no sum
        return math.nan, 0.0
    for k in range(1, 7):
        last, before = [(2 ** k * b - a) / (2 ** k - 1) for a, b in zip(last, last[1:])], last
    gap = abs(last[0] - before[-1])
    return (last[0], gap) if gap < 1e-9 * max(abs(last[0]), size) else (math.nan, 0.0)


# ── The problem as read ───────────────────────────────────────────────────────

class _Eq:
    """One relation: any of `alts` (pairs of trees, more than one for ± and "or") must hold. op is =, <, ..."""
    def __init__(self, alts, op, text, mode="si"):
        self.alts, self.op, self.text, self.mode = alts, op, text, mode
        self.names = set().union(*(_names(a) | _names(b) for a, b in alts)) - BUILT_IN


def _tidy(text) -> str:
    """Things people write that _mathline reads as something else."""
    t = str(text or "").strip()
    t = re.sub(r"\[\s*°\s*([CF])\s*\]", r"[deg\1]", t)
    t = re.sub(r"°\s*([CF])\b", r"[deg\1]", t)
    t = re.sub(r"\[([^\[\]]*)\]", lambda m: "[" + m[1].replace("°", "deg").replace("%", "percent") + "]", t)
    t = re.sub(r"(?<=[\d)])\s*%", "[percent]", t)
    t = re.sub(r"^\s*(?:let|call|define|say|set|so|then|thus|hence|therefore|=>|⇒|∴)\b[:,]?\s*|^\s*(?:=>|⇒|→|∴)\s*", "", t, flags=re.I)
    t = re.sub(r"^\s*[=≈]\s*", "", t)
    t = re.sub(r"\bd\^?2\s*([A-Za-z]\w*)\s*/\s*d\s*([A-Za-z])\^?2(?!\w)", r"diff(\1, \2, 2)", t)
    t = re.sub(r"(?<![A-Za-z0-9_])d([A-Za-z]\w*)\s*/\s*d([A-Za-z]\w*)(?![\w(])", r"diff(\1, \2)", t)
    m = re.match(r"^\s*d\s*/\s*d([A-Za-z]\w*)\s*(?=\()", t)                                   # d/dx (…) = …
    if m:
        depth = 0
        for i in range(m.end(), len(t)):
            depth += {"(": 1, ")": -1}.get(t[i], 0)
            if not depth:
                return f"diff({t[m.end() + 1:i]}, {m[1]}){t[i + 1:]}"
    return t


class _Core:
    """The parsed problem: symbols, units, relations, and the derivative rules that need them."""
    def __init__(self, problem: dict):
        if not isinstance(problem, dict):
            raise WorkingError("the problem has no content")
        self.units: dict[str, tuple] = {}                                    # name -> (factor, offset, dim or None)
        self.unit_text: dict[str, str] = {}
        self.meaning: dict[str, str] = {}
        self.given: dict[str, float] = {}
        self.degrees: set[str] = set()
        self.labels: set[str] = set()                                        # "units" like "coins" that are only words
        self.short: dict[str, str] = {}
        self._expand_cache: dict = {}
        self.proof = bool(problem.get("proof"))
        symbols = problem.get("symbols") or {}
        if not isinstance(symbols, dict) or len(symbols) > MAX_SYMBOLS * (3 if problem.get("components") else 1):
            raise WorkingError("the symbols can't be used")
        self.declared: set[str] = set()
        for raw, info in symbols.items():
            info = info if isinstance(info, dict) else {}
            try:
                node = parse(str(raw), {str(raw).strip()})
                name = node[1][0][1] if node[1][0][0] == "sym" else ""
            except (LineError, RecursionError):
                name = ""
            if not name:
                raise WorkingError(f"'{str(raw)[:30]}' can't be used as a symbol")
            self.declared.add(name)
            self.meaning[name] = str(info.get("meaning") or "")
            value = str(info.get("value") if info.get("value") is not None else "").strip()
            for other, its in symbols.items():                              # v = 0.8 c with c = 3e8: this problem's c, not the exact one
                if other != raw and other in _units.CONSTANTS and isinstance(its, dict) and str(its.get("value") or "").strip():
                    value = re.sub(rf"(?<![\w^]){re.escape(other)}(?!\w)", lambda _m: f"({str(its['value']).strip()})", value)
            self.symbol(name, str(info.get("unit") or "").strip(), value)
        self.known = set(self.declared)
        self.relations: list[_Eq] = []
        self.pieces: list = []                                               # every tree of the problem, for its integers
        lines = problem.get("relations") or []
        if not isinstance(lines, (list, tuple)) or len(lines) > MAX_RELATIONS * (4 if problem.get("components") else 1):
            raise WorkingError("the relations can't be used")
        parsed = [(self.read(line, "relation"), line if isinstance(line, str) else "") for line in lines]
        goal_expr = problem.get("goal_expr") or ""
        goal_expr = goal_expr if isinstance(goal_expr, tuple) else str(goal_expr).strip()
        self.goal_expr = None
        if goal_expr:
            tree = self.read(goal_expr, "goal")
            if tree[0] != "rel" or len(tree[1]) != 1:
                raise WorkingError("the thing to work out must be one expression")
            self.goal_expr = tree[1][0]
            self.pieces.append(self.goal_expr)
        self.goals = []
        wanted = problem.get("goal") or []
        for g in [wanted] if isinstance(wanted, str) else wanted:
            name = self.short.get(str(g).strip().replace("_", ""), "")
            if not name:
                try:
                    name = parse(str(g), {str(g).strip()})[1][0][1]
                except (LineError, RecursionError, IndexError):
                    pass
            if not isinstance(name, str) or not name:
                raise WorkingError(f"'{str(g)[:30]}' can't be a goal")
            self.goals.append(name)
        numbers = [k[1] for t, _s in parsed for k in _walk(t) if k[0] == "num"]
        if self.goal_expr:
            numbers += [k[1] for k in _walk(self.goal_expr) if k[0] == "num"]
        values = [str(i.get("value") or "") for i in symbols.values() if isinstance(i, dict)]
        self.exact = all(n.isdigit() for n in numbers) and all(re.fullmatch(r"-?\d*", v.strip()) for v in values)
        self.printed = {float(n) for n in numbers + re.findall(r"\d+\.?\d*(?:[eE][-+]?\d+)?", " ".join(values))}
        self.clean = True
        for tree, text in parsed:
            self.relate(tree, text)
        self.known |= set().union(*(e.names for e in self.relations), _names(self.goal_expr) - BUILT_IN if self.goal_expr else set())
        self.known |= set(self.goals)
        for name in self.known:
            self.short.setdefault(name.replace("_", ""), name)
        self.defs: dict[str, list] = {}
        for e in self.relations:
            if e.op == "=" and len(e.alts) == 1:
                for a, b in (e.alts[0], e.alts[0][::-1]):
                    if a[0] == "sym" and a[1] not in self.given and not _has(b, a[1]):
                        self.defs.setdefault(a[1], []).append(b)
        self.infer_units()
        for e in self.relations:
            self.reading_of(e)
        self.whole = {n for n in self.known if _WHOLE.search(self.meaning.get(n, "")) and self.units.get(n, (1, 0, NONE))[2] in (NONE, None)}
        for tree in self.pieces:
            self.whole |= self.integers(tree)

    @staticmethod
    def integers(tree) -> set[str]:
        out = set()
        for k in _walk(tree):
            inside = k[1:] if k[0] == "fact" else k[2] if k[0] == "call" and k[1] in ("comb", "perm") else \
                k[2][2:] if k[0] == "call" and k[1] in ("sum", "prod") else ()
            out |= {i[1] for i in inside if i[0] == "sym"} - BUILT_IN
        return out

    # ── symbols ──
    def symbol(self, name: str, unit: str, value: str) -> None:
        f, off, dim = 1.0, 0.0, None
        try:
            f, off, dim = _unit(unit) if unit else (1.0, 0.0, None)
        except (_units.UnitError, OverflowError, ValueError):
            if re.search(r"[\d/^]", unit):
                raise WorkingError(f"I don't know the unit '{unit[:30]}' of {name}")
            self.labels.add(unit)
            unit, f, off, dim = "", 1.0, 0.0, NONE
        change = off and (name.startswith(("Delta", "d")) or _CHANGE.search(self.meaning.get(name, "")))
        if change:
            off = 0.0
        if value:
            for label in self.labels:
                value = value.replace(label, "").strip()
            m = re.fullmatch(r"([-+]?[\d.]+)(?:\s*±\s*[\d.]+)?\s*(°\s*[CF]|deg\s?[CF])", value)
            pct = re.fullmatch(r"([-+]?[\d.]+)\s*%", value)
            try:
                if m:
                    vf, voff, vdim = _unit(m[2])
                    v = float(m[1]) * vf + (0.0 if change or name.startswith("Delta") else voff)
                    if not unit:
                        unit, f, off, dim = m[2], vf, voff, vdim
                elif pct:
                    v, vdim = float(pct[1]) / 100, NONE
                    if not unit:
                        dim = NONE
                else:
                    q = _units.parse(value)
                    v, vdim = q.v, q.d
                    if q.d == NONE and unit and not re.search(r"[a-zA-Z°]", re.sub(r"\d[eE][-+]?\d", "", value).replace("pi", "").replace("sqrt", "")):
                        v, vdim = q.v * f + off, dim                        # a bare number is in the symbol's unit
                    elif not unit:
                        tail = re.sub(r"^[-+(]*[\d.]+(?:[eE][-+]?\d+)?\s*(?:(?:±|\+/-)\s*[\d.]+(?:[eE][-+]?\d+)?)?\s*\)?\s*", "", value)
                        dim = vdim
                        try:
                            f, off, d2 = _unit(tail)
                            unit = tail if _same_dim(d2, vdim) else ""
                            f = f if unit else 1.0
                        except (_units.UnitError, OverflowError, ValueError):
                            f, unit = 1.0, ""
            except (_units.UnitError, OverflowError, ValueError, ZeroDivisionError, RecursionError):
                raise WorkingError(f"the value of {name} can't be read") from None
            if not math.isfinite(v):
                raise WorkingError(f"the value of {name} can't be read")
            if not _same_dim(vdim, dim):
                raise WorkingError(f"the value of {name} is in {_units.dim_name(vdim)}, but its unit is {unit}")
            self.given[name] = v
        self.units[name], self.unit_text[name] = (f, off, dim), unit
        if dim == NONE and abs(f - math.pi / 180) < 1e-12:
            self.degrees.add(name)
        self.short.setdefault(name.replace("_", ""), name)

    def read(self, text, what="line", extra=()):
        """text: a line, or the tree of one (plugins/_vectors.py writes a vector as its components)."""
        try:
            tree = text if isinstance(text, tuple) else parse(_tidy(text), self.declared | set(extra))
        except LineError as e:
            if what == "line":
                raise
            raise WorkingError(f"a {what} can't be read: {e}") from None
        except (RecursionError, ValueError, OverflowError, IndexError):
            if what == "line":
                raise LineError("that line is too tangled to read") from None
            raise WorkingError(f"a {what} can't be read") from None
        if sum(1 for _ in _walk(tree)) > MAX_NODES:
            raise LineError("that line is too long") if what == "line" else WorkingError(f"a {what} is too long")

        def rename(n):                                                      # v0 and v_0 are the same thing
            if n[0] == "sym" and n[1] not in self.units and n[1] not in extra and n[1] not in BUILT_IN:
                return ("sym", self.short.get(n[1].replace("_", ""), n[1]))
        return _map(tree, rename)

    def line_unit(self, text):
        if text in self.labels:
            return 1.0, 0.0, NONE
        try:
            return _unit(text)
        except (_units.UnitError, OverflowError, ValueError, ZeroDivisionError, RecursionError):
            raise _Undecided from None

    # ── relations ──
    def relate(self, tree, text) -> None:
        self.pieces.append(tree)
        parts = tree[1] if tree[0] in ("and", "or") else (tree,)
        if any(not p[2] for p in parts):
            raise WorkingError(f"a relation needs an = sign: {text[:60]}")
        if tree[0] == "or":
            if any(len(p[2]) != 1 or p[2][0] not in ("=", "≈") for p in parts):
                raise WorkingError(f"a relation can't be used: {text[:60]}")
            self.relations.append(_Eq([(a, b) for p in parts for s in _signs(p) for a, b, _o in _pairs(s)], "=", text))
            return
        for p in parts:
            for i in range(len(p[2])):
                pair = ("rel", p[1][i:i + 2], (p[2][i],))
                op = "=" if p[2][i] == "≈" else p[2][i]
                self.relations.append(_Eq([(a, b) for s in _signs(pair) for a, b, _o in _pairs(s)], op, text))

    def infer_units(self) -> None:
        """What a symbol without a unit is measured in, when a relation says so: F = m a."""
        for _ in range(4):
            for name, trees in self.defs.items():
                if self.units.get(name, (1, 0, None))[2] is None:
                    for t in trees:
                        try:
                            d = self.dim(t, "strict")
                        except (_Mismatch, _Undecided, RecursionError):
                            continue
                        if d is not None:
                            self.units[name] = (1.0, 0.0, d)
                            break

    def reading_of(self, e: _Eq) -> None:
        """Relations with bare numbers in them, "v = 3 t^2 + 2", are about the numbers in the units given."""
        for a, b in e.alts:
            try:
                x, y = self.dim(a, "strict"), self.dim(b, "strict")
                ok = x is None or y is None or _same_dim(x, y)
                if ok and any(n in self.degrees or self.units.get(n, (1, 0, 0))[0] != 1 for n in e.names) and \
                        (_literal(a) or _literal(b)) and NONE in (x, y) and not any(k[0] == "unit" for k in (*_walk(a), *_walk(b))) \
                        and _literal(a if _literal(a) else b)[1] != "0":
                    ok = not (a[0] == "sym" or b[0] == "sym")               # "theta = 30" with theta in degrees
            except _Mismatch:
                ok = False
            except (_Undecided, RecursionError):
                continue
            if not ok:
                e.mode = "own"
                try:
                    x, y = self.dim(a, "loose"), self.dim(b, "loose")
                    if x is not None and y is not None and not _same_dim(x, y):
                        self.clean = False
                except (_Mismatch, _Undecided):
                    self.clean = False                                      # the units given can't all be true

    # ── dimensions ──
    def dim(self, n, policy: str, pure=lambda text: False):
        """The dimension of a tree, None when it could be anything. "strict": a bare number is a pure number. "loose": it may
        stand for a quantity in any unit. "fair": only numbers that don't look like a plain factor may."""
        def go(n):
            kind = n[0]
            if kind == "num":
                if float(n[1]) == 0:
                    return None
                return NONE if policy == "strict" or policy == "fair" and pure(n[1]) else None
            if kind == "sym":
                if n[1] in BUILT_IN and n[1] not in self.units:
                    return NONE
                return self.units.get(n[1], (1, 0, None))[2]
            if kind == "unit":
                inner = go(n[1])
                d = self.line_unit(n[2])[2]
                return d if inner is None or inner == NONE else tuple(x + y for x, y in zip(inner, d))
            if kind == "neg":
                return go(n[1])
            if kind == "fact":
                return NONE
            if kind in ("+", "-", "±"):
                a, b = go(n[1]), go(n[2])
                if a is not None and b is not None and not _same_dim(a, b):
                    raise _Mismatch(a, b)
                return b if a is None else a
            if kind in "*/":
                a, b = go(n[1]), go(n[2])
                if a is None or b is None:
                    return None
                return tuple(x + y if kind == "*" else x - y for x, y in zip(a, b))
            if kind == "^":
                a, b = go(n[1]), go(n[2])
                if b is not None and not _same_dim(b, NONE):
                    raise _Mismatch(b, NONE)
                if a is None or _same_dim(a, NONE):
                    return a
                if any(k[0] == "sym" and k[1] not in self.given for k in _walk(n[2])):
                    return None
                p = float(_Eval(self, self.given, _Clock(0.05))(n[2])[0])
                return tuple(x * p for x in a) if math.isfinite(p) else None
            f, args = n[1], n[2]
            if f in ("diff", "int", "sum", "prod"):
                a, x = go(args[0]), go(args[1])
                if f == "prod" or a is None:
                    return None
                if f == "sum":
                    return a
                if x is None:
                    return None
                times = 1 if f == "int" else -(int(args[2][1]) if len(args) > 2 and args[2][0] == "num" and args[2][1].isdigit() else 1)
                return tuple(p + times * q for p, q in zip(a, x))
            got = [go(a) for a in args]
            if f in ("sqrt", "cbrt"):
                return None if got[0] is None else tuple(x / (2 if f == "sqrt" else 3) for x in got[0])
            if f in ("abs", "floor", "ceil", "min", "max", "mean", "sd", "var"):
                known = [d for d in got if d is not None]
                for d in known[1:]:
                    if not _same_dim(d, known[0]):
                        raise _Mismatch(known[0], d)
                return None if not known else tuple(2 * x for x in known[0]) if f == "var" else known[0]
            if f in ("ln", "log", "log2", "sign"):                          # ln V2 - ln V1 is allowed
                return NONE
            if f == "atan2":
                return NONE
            if f in ("bs_call", "bs_put"):
                return got[0]
            for d in got:
                if d is not None and not _same_dim(d, NONE):
                    raise _Mismatch(d, NONE)
            return NONE
        return go(n)

    # ── derivatives ──
    def expand(self, n, deriv: str):
        """A tree without diff."""
        key = (n, deriv)
        if key not in self._expand_cache:
            if len(self._expand_cache) > 400:
                self._expand_cache.clear()

            def f(k):
                if k[0] == "call" and k[1] == "diff":
                    times = 1
                    if len(k[2]) == 3:
                        if k[2][2][0] != "num" or not k[2][2][1].isdigit() or not 0 < int(k[2][2][1]) < 7:
                            raise _Undecided
                        times = int(k[2][2][1])
                    x, body = k[2][1][1], self.expand(k[2][0], deriv)
                    if not self.varies(body, x, deriv):
                        raise _Undecided                                    # how it depends on x isn't known, which is not zero
                    for _ in range(times):
                        body = self.d(body, x, deriv)
                        if sum(1 for _ in itertools.islice(_walk(body), MAX_NODES + 1)) > MAX_NODES:
                            raise _Undecided
                    return body
                return None
            self._expand_cache[key] = _map(n, f)
        return self._expand_cache[key]

    def varies(self, body, x, deriv) -> bool:
        names = _names(body) - BUILT_IN
        if x in names or all(n in self.given for n in names):
            return True
        return any(self.depends(n, x, deriv) is not None for n in names)

    def depends(self, y: str, x: str, deriv: str, seen=()):
        """dy/dx as a tree when a relation makes y a function of x, None when it is taken as a constant.
        "near": a definition (y = ... x ...) or a constraint with nothing else unknown in it (x + y = 10). "far": any relation."""
        if deriv == "partial" or y in self.given or y == x or y in seen or len(seen) > 5:
            return None
        rates = [(e, a, b) for e in self.relations if e.op == "=" and len(e.alts) == 1 for a, b in (e.alts[0], e.alts[0][::-1])
                 if a == _fn("diff", ("sym", y), ("sym", x))]
        if rates:                                                           # a differential equation says it outright
            return rates[0][2]
        for t in self.defs.get(y, ()):
            if x in _names(t) or any(self.depends(n, x, deriv, (*seen, y)) is not None for n in _names(t) - BUILT_IN):
                return self.d(self.expand(t, deriv) if _calls(t, "diff") else t, x, deriv, (*seen, y))
        for e in self.relations:
            if e.op != "=" or len(e.alts) != 1 or not {x, y} <= e.names or _calls(e.alts[0][0], "diff") or _calls(e.alts[0][1], "diff"):
                continue
            others = {n for n in e.names if n not in self.given} - {x, y}
            defines = any(s[0] == "sym" and s[1] not in self.given and s[1] != y for s in e.alts[0])
            if deriv == "far" or not others and not defines:
                f = _sub(*e.alts[0])
                return ("neg", _div(self.d(f, x, "partial"), self.d(f, y, "partial")))
        return None

    def d(self, n, x: str, deriv: str = "near", seen=(), chain=True):
        kind = n[0]
        if kind == "num":
            return ZERO
        if kind == "sym":
            if n[1] == x:
                return ONE
            return (n[1] not in BUILT_IN and self.depends(n[1], x, deriv, seen)) or ZERO

        def go(k):
            return self.d(k, x, deriv, seen, chain)
        if kind == "unit":
            inner = go(n[1])
            return ZERO if inner == ZERO else _mul(inner, ("unit", ONE, n[2]))
        if kind == "neg":
            inner = go(n[1])
            return ZERO if inner == ZERO else ("neg", inner)
        if kind in ("+", "-"):
            return (_add if kind == "+" else _sub)(go(n[1]), go(n[2]))
        if kind == "*":
            return _add(_mul(go(n[1]), n[2]), _mul(n[1], go(n[2])))
        if kind == "/":
            a, b = go(n[1]), go(n[2])
            return _div(a, n[2]) if b == ZERO else _div(_sub(_mul(a, n[2]), _mul(n[1], b)), ("^", n[2], TWO))
        inside = (lambda k: go(k)) if chain else (lambda k: ZERO if go(k) == ZERO else ONE)
        if kind == "^":
            a, b = inside(n[1]), inside(n[2])
            first = _mul(_mul(n[2], ("^", n[1], _sub(n[2], ONE))), a)
            return first if b == ZERO else _add(ZERO if a == ZERO else first, _mul(_mul(n, _fn("ln", n[1])), b))
        if kind != "call":
            if self.varies_in(n, x, deriv, seen):
                raise _Undecided
            return ZERO
        f, args = n[1], n[2]
        if f == "int":
            var = args[1][1]
            if len(args) == 2:
                return _mul(args[0], ONE if var == x else self.d(args[1], x, deriv, seen, chain))
            at = [_mul(_map(args[0], lambda k, p=p: p if k == args[1] else None), go(p)) for p in args[2:]]
            inner = ZERO if var == x else go(args[0])
            return _add(_sub(at[1], at[0]), ZERO if inner == ZERO else _fn("int", inner, *args[1:]))
        if f == "sum" and args[1][1] != x and go(args[2]) == go(args[3]) == ZERO:
            inner = go(args[0])
            return ZERO if inner == ZERO else _fn("sum", inner, *args[1:])
        if f == "diff":
            return go(self.expand(n, deriv))
        if f == "mean":
            total = ZERO
            for a in args:
                total = _add(total, go(a))
            return _div(total, ("num", str(len(args))))
        moving = [i for i, a in enumerate(args) if inside(a) != ZERO]
        if not moving:
            return ZERO
        u = args[0]
        if len(args) == 1 or f == "log" and moving == [0]:
            sq = ("^", u, TWO)
            slope = {
                "sqrt": lambda: _div(ONE, _mul(TWO, n)), "cbrt": lambda: _div(ONE, _mul(("num", "3"), ("^", n, TWO))), "exp": lambda: n,
                "ln": lambda: _div(ONE, u), "log2": lambda: _div(ONE, _mul(u, _fn("ln", TWO))),
                "log": lambda: _div(ONE, _mul(u, _fn("ln", args[1] if len(args) > 1 else ("num", "10")))),
                "sin": lambda: _fn("cos", u), "cos": lambda: ("neg", _fn("sin", u)), "tan": lambda: _div(ONE, ("^", _fn("cos", u), TWO)),
                "sec": lambda: _mul(n, _fn("tan", u)), "csc": lambda: ("neg", _mul(n, _fn("cot", u))), "cot": lambda: ("neg", ("^", _fn("csc", u), TWO)),
                "asin": lambda: _div(ONE, _fn("sqrt", _sub(ONE, sq))), "acos": lambda: ("neg", _div(ONE, _fn("sqrt", _sub(ONE, sq)))),
                "atan": lambda: _div(ONE, _add(ONE, sq)), "sinh": lambda: _fn("cosh", u), "cosh": lambda: _fn("sinh", u),
                "tanh": lambda: _sub(ONE, ("^", n, TWO)), "asinh": lambda: _div(ONE, _fn("sqrt", _add(sq, ONE))),
                "acosh": lambda: _div(ONE, _fn("sqrt", _sub(sq, ONE))), "atanh": lambda: _div(ONE, _sub(ONE, sq)),
                "abs": lambda: _fn("sign", u), "normcdf": lambda: _fn("normpdf", u), "normpdf": lambda: ("neg", _mul(u, n)),
                "norminv": lambda: _div(ONE, _fn("normpdf", n))}.get(f)
            if slope:
                return _mul(slope(), inside(u))
        if any(n2 != x and self.depends(n2, x, deriv, seen) is not None for n2 in _names(n) - BUILT_IN):
            raise _Undecided
        return _fn("_slope", n, ("sym", x))

    def varies_in(self, n, x, deriv, seen) -> bool:
        return any(m == x or self.depends(m, x, deriv, seen) is not None for m in _names(n) - BUILT_IN)


# ── Solving ───────────────────────────────────────────────────────────────────

_SCAN = np.unique(np.concatenate([s * np.concatenate([np.logspace(-30, 30, 481), np.logspace(-6, 6, 481) * 1.0137]) for s in (1, -1)]
                                 + [np.linspace(-100, 100, 4001) + 0.0123456789, [0.0]]))


def _isolate(a, b, s: str, trig: bool):
    """[trees for s] from a = b when s stands in one place only; None when it has to be searched for."""
    if _count(a, s) + _count(b, s) != 1 or a[0] == "rel":
        return None
    if _count(b, s):
        a, b = b, a
    out = [(a, b)]
    while out[0][0] != ("sym", s):
        new = []
        for a, r in out:
            k = a[0]
            if k == "neg":
                new.append((a[1], ("neg", r)))
            elif k == "unit":
                new.append((a[1], ("/", r, ("unit", ONE, a[2]))))
            elif k in ("+", "-", "*", "/", "^"):
                p, q = a[1], a[2]
                left = _count(p, s)
                if k == "+":
                    new.append((p, ("-", r, q)) if left else (q, ("-", r, p)))
                elif k == "-":
                    new.append((p, ("+", r, q)) if left else (q, ("-", p, r)))
                elif k == "*":
                    if r == ZERO:
                        return None                                         # either factor may be the zero one
                    new.append((p, ("/", r, q)) if left else (q, ("/", r, p)))
                elif k == "/":
                    new.append((p, ("*", r, q)) if left else (q, ("/", p, r)))
                elif left:
                    neg = q[0] == "neg"
                    num = q[1] if neg else q
                    if num[0] != "num":
                        return None
                    root = ("^", r, ("/", ONE, q))
                    new.append((p, root))
                    if float(num[1]) % 2 == 0:
                        new.append((p, ("neg", root)))
                else:
                    new.append((q, ("/", _fn("ln", r), _fn("ln", p))))
            elif k == "call" and len(a[2]) == 1:
                f, u = a[1], a[2][0]
                turn = [ZERO, ("*", TWO, PI), ("neg", ("*", TWO, PI))]
                if f in TRIG and not trig:
                    return None
                if f == "sin":
                    x = _fn("asin", r)
                    new += [(u, ("+", y, t)) for t in turn for y in (x, ("-", PI, x))]
                elif f == "cos":
                    x = _fn("acos", r)
                    new += [(u, ("+", y, t)) for t in turn for y in (x, ("neg", x))]
                elif f == "tan":
                    new += [(u, ("+", _fn("atan", r), t)) for t in (ZERO, PI, ("neg", PI), turn[1])]
                elif f in ("exp", "ln", "sqrt", "log", "cbrt") or f in ARC and trig:
                    new.append((u, {"exp": _fn("ln", r), "ln": _fn("exp", r), "sqrt": ("^", r, TWO), "cbrt": ("^", r, ("num", "3")),
                                    "log": ("^", ("num", "10"), r)}.get(f) or _fn(f[1:], r)))
                elif f == "abs":
                    new += [(u, r), (u, ("neg", r))]
                else:
                    return None
            else:
                return None
        if not 0 < len(new) <= 16:
            return None
        out = new
    return [r for _s, r in out]


class _Trivial(Exception):
    """The equation holds whatever the unknown is."""


def _unique(roots) -> list[float]:
    out: list[float] = []
    for r in sorted((float(r) for r in roots if np.isfinite(r)), key=abs):
        nice = float(f"{r:.8g}")
        r = nice if abs(nice - r) <= 3e-11 * abs(r) else r
        if not any(abs(r - o) <= 1e-7 * max(abs(r), abs(o)) for o in out):
            out.append(r + 0.0)
    return out


class _Truth:
    """The worlds of a problem. `free` symbols were drawn at random; `fixed` ones have one set of values for good."""
    def __init__(self, core: _Core, clock: _Clock, deriv="near", bare="own", given=None, relations=None, light=False):
        self.core, self.clock, self.deriv, self.bare = core, clock, deriv, bare
        self.given = dict(core.given if given is None else given)
        self.relations = core.relations if relations is None else relations
        self.partial = False                                                # ran out of time or met something unusable
        self.light = light
        self.region = None
        problem = None
        for seed in range(1 if light else 4):
            try:
                if self.build(np.random.default_rng(57 + seed)):
                    return
                problem = "nothing satisfies all the relations at once"
            except _TimeUp:
                self.partial = True
                break
            if not self.free:
                break
        if not self.partial:
            raise WorkingError(problem)
        self.worlds, self.plan, self.checks = [(0, dict(self.given))], [], []
        self.free = [s for s in sorted(core.known) if s not in self.given]
        self.finish()

    def evaluator(self, env, eq=None, **more):
        mode = "si" if eq is None or eq.mode == "si" else self.bare
        return _Eval(self.core, env, self.clock, mode=mode, deriv=self.deriv, **more)

    def draw(self, name: str, rng, group: int):
        f, off, dim = self.core.units.get(name, (1.0, 0.0, None))
        if name in self.core.degrees or dim == NONE and re.match(r"theta|phi|alpha|beta", name):
            return float(np.radians(rng.uniform(8, 80)))
        if name in self.core.whole or dim in (None, NONE) and group % 3 == 0:
            return float(rng.integers(2, 9))
        size = float(np.exp(rng.uniform(math.log(0.25), math.log(6))))
        if dim in (None, NONE):
            if _WHOLE.search(self.core.meaning.get(name, "")) or "probability" in self.core.meaning.get(name, "").lower():
                return float(rng.uniform(0.1, 0.9))
            return -size if group % 3 == 2 and rng.random() < 0.6 else size
        return size * f + off

    def build(self, rng) -> bool:
        core = self.core
        eqs = [e for e in self.relations if e.op == "="]
        self.filters = [e for e in self.relations if e.op != "="]
        self.plan, self.checks, self.free = [], [], []
        used = set().union(*(e.names for e in self.relations)) if self.relations else set()
        todo = sorted((used | core.known) - set(self.given))
        in_eqs = set().union(*(e.names for e in eqs)) if eqs else set()
        worlds = [(0, {k: np.float64(v) for k, v in self.given.items()})]
        known = set(self.given)
        lone = {side[1] for e in eqs for alt in e.alts for side in alt if side[0] == "sym"}
        region = {n for e in self.filters for n in e.names if n not in known and n not in in_eqs}
        if region:
            todo = [n for n in todo if n not in region]
        eqs = list(eqs)
        while True:
            self.clock.tick()
            for e in [e for e in eqs if e.names <= known]:
                eqs.remove(e)
                self.checks.append(e)
            block = self.next_block(eqs, known)
            if block:
                these, syms = block
                got, failed = [], False
                try:
                    for g, env in worlds:
                        got += [(g, new) for new in self.solve(these, syms, env)[:12]]
                except _Trivial:                                            # one of them says nothing new
                    eqs.remove(these[-1])
                    self.checks.append(these[-1])
                    continue
                except _TimeUp:
                    raise
                except _Undecided:
                    failed = True
                if failed:
                    eqs = [e for e in eqs if e not in these]
                    self.partial = True
                    continue
                if not got:
                    return False
                worlds = self.agreeing(got, [e for e in eqs if e.names <= known | set(syms) and e not in these])
                if not worlds:
                    return False
                self.plan.append((these, syms))
                known |= set(syms)
                eqs = [e for e in eqs if e not in these]
                continue
            left = [n for n in todo if n not in known]
            if not left:
                break
            # nothing more follows, so something has to be chosen: a goal last, a symbol that has a formula late
            pick = min(left, key=lambda n: (n in core.goals, n in lone, n not in in_eqs, n))
            if not self.free:
                count = (12 if in_eqs - set(self.given) else 30) if not self.light else 5
                worlds = [(g, dict(env)) for g in range(count) for _g, env in worlds]
            self.free.append(pick)
            known.add(pick)
            drawn: dict[int, float] = {}
            for g, env in worlds:
                if g not in drawn:
                    drawn[g] = self.draw(pick, rng, g)
                env[pick] = np.float64(drawn[g])
        worlds = self.agreeing(worlds, self.checks)
        if region:
            self.region = sorted(region, key=lambda n: (n not in core.goals, n))
            self.free += self.region
        else:
            worlds = self.agreeing(worlds, self.filters)
        if not worlds:
            return False
        self.worlds = [(g, self.without_dust(env)) for g, env in worlds]
        self.finish()
        return True

    def without_dust(self, env) -> dict:
        """Solving can leave 3e-17 for a value that is zero. It is zero when everything still holds with it."""
        for eqs, syms in self.plan:
            for s in syms:
                if 0 < abs(env[s]) < 1e-9:
                    zero = {**env, s: np.float64(0.0)}
                    try:
                        if all(max(self.holds(e, a, b, zero) for a, b in e.alts) == 2 for e in self.relations if e.op == "=" and s in e.names):
                            env = zero
                    except _TimeUp:
                        raise
                    except _SAFE:
                        pass
        return env

    def next_block(self, eqs, known):
        open_ = [(e, e.names - known) for e in eqs]
        singles = [(e, n) for e, n in open_ if len(n) == 1]
        if singles:
            def rank(item):
                e, n = item
                ways = [_isolate(a, b, next(iter(n)), True) for a, b in e.alts]
                return min(sum(map(len, ways)) if all(ways) else 99, 99)
            e, n = min(singles, key=rank)
            return [e], sorted(n)
        for size in (2, 3, 4):
            if len(open_) > 14 and size > 3:
                break
            for group in itertools.combinations(open_, size):
                n = set().union(*(x[1] for x in group))
                if len(n) <= size:
                    return [x[0] for x in group][:max(len(n), 1)], sorted(n)
        return None

    def agreeing(self, worlds, checks):
        """The worlds in which the other relations hold too. Printed numbers are rounded, so a near miss will do if nothing is exact."""
        for e in checks:
            kept = {1: [], 2: []}
            for g, env in worlds:
                try:
                    s = max(self.holds(e, a, b, env) for a, b in e.alts)
                except _TimeUp:
                    raise
                except _SAFE:
                    s = 2
                if s:
                    kept[1].append((g, env))
                    if s == 2:
                        kept[2].append((g, env))
            groups = {g for g, _e in kept[2]}
            worlds = kept[2] + [w for w in kept[1] if w[0] not in groups]
        return sorted(worlds, key=lambda w: w[0])

    def holds(self, e, a, b, env) -> int:
        ev = self.evaluator(env, e)
        (x, ex), (y, ey) = ev(a), ev(b)
        if not (np.isfinite(x) and np.isfinite(y)):
            return 0
        gap, room = abs(x - y), 20 * (ex + ey) + 1e-300
        if e.op == "=":
            return 2 if gap <= room else 1 if gap <= 0.02 * max(abs(x), abs(y)) else 0
        if e.op == "!=":
            return 2 if gap > room else 0
        touching = gap <= ex + ey
        return 2 if (e.op in ("<=", ">=") if touching else (x < y) == (e.op[0] == "<")) else 0

    # ── equations ──
    def solve(self, eqs, syms, env) -> list[dict]:
        out = []
        for alts in itertools.islice(itertools.product(*(e.alts for e in eqs)), 8):
            pairs = [(a, b, e) for (a, b), e in zip(alts, eqs)]
            if any(_calls(t, "diff") for p in pairs for t in p[:2]):
                pairs = [(self.core.expand(a, self.deriv), self.core.expand(b, self.deriv), e) for a, b, e in pairs]
                syms = sorted(set().union(*(_names(a) | _names(b) for a, b, _e in pairs)) - BUILT_IN - set(env))
                if not syms or len(syms) > len(pairs):
                    raise _Trivial
            out += self.block(pairs, list(syms), env)
        kept: list[dict] = []
        for new in out:
            if not any(all(abs(new[s] - k[s]) <= 1e-7 * max(abs(new[s]), abs(k[s])) for s in syms) for k in kept):
                kept.append(new)
        return kept

    def block(self, pairs, syms, env) -> list[dict]:
        self.clock.tick()
        if len(syms) == 1:
            s = syms[0]
            first = [{**env, s: np.float64(r)} for r in self.roots(pairs[0], s, env)]
            return [w for w in first if all(max(0, self.holds(e, a, b, w)) == 2 for a, b, e in pairs[1:])]
        same = len({e.mode for _a, _b, e in pairs}) == 1
        if same:
            choices = []
            for i, (a, b, e) in enumerate(pairs):
                for s in syms:
                    ways = _isolate(a, b, s, e.mode == "si")
                    if ways and len(ways) <= 2:
                        choices.append((len(ways), sum(_count(x, s) + _count(y, s) for x, y, _e in pairs), i, s, ways))
            for k, (_n, _c, i, s, ways) in enumerate(sorted(choices, key=lambda c: c[:4])[:6]):
                try:
                    out = self.put_in(pairs, syms, env, i, s, ways)
                except _Trivial:
                    if not k:
                        raise
                    continue
                if out:                                                     # none when it was divided by a coefficient that is 0: try another
                    return out
            if choices:
                return []
        return self.newton(pairs, syms, env)

    def put_in(self, pairs, syms, env, i, s, ways) -> list[dict]:
        """s from equation i, put into the others."""
        out = []
        for way in ways:
            rest = [tuple(_map(t, lambda k: way if k == ("sym", s) else None) for t in p[:2]) + (p[2],) for j, p in enumerate(pairs) if j != i]
            left = [n for n in syms if n != s and any(_has(t, n) for p in rest for t in p[:2])]
            if len(left) < len(syms) - 1:
                raise _Trivial
            for w in self.block(rest, left, env):
                ev = self.evaluator(w, pairs[i][2])
                v = ev(way)[0]
                if np.isfinite(v):
                    w = {**w, s: np.float64(ev.si_of(s, float(v)))}
                    if all(self.holds(e, a, b, w) == 2 and not self.drowned(e, a, b, w) for a, b, e in pairs):
                        out.append(w)
        return out

    def drowned(self, e, a, b, env) -> bool:
        """1 = 3e25 - 3e25 "holds" only because the sum can't be told from anything: a system without a solution."""
        ev = self.evaluator(env, e)
        (x, ex), (y, ey) = ev(a), ev(b)
        return any(p and ep < 1e-6 * abs(p) and 20 * eq > abs(p) for p, ep, eq in ((x, ex, ey), (y, ey, ex)))

    def roots(self, pair, s, env) -> list[float]:
        """Every value of s that makes the equation true, as far as a search can find them."""
        a, b, e = pair
        ev = self.evaluator(env, e)
        ways = _isolate(a, b, s, e.mode == "si")
        if ways:
            found = []
            for way in ways:
                v = float(ev(way)[0])
                if math.isfinite(v):
                    v = ev.si_of(s, v)
                    if self.holds(e, a, b, {**env, s: np.float64(v)}) == 2:
                        found.append(v)
            return _unique(found)
        f_, off, _d = self.core.units.get(s, (1.0, 0.0, None))

        def f(x):
            ev2 = self.evaluator({**env, s: x}, e)
            (p, ep), (q, eq) = ev2(a), ev2(b)
            return np.broadcast_to(p - q, x.shape).astype(float), np.broadcast_to(ep + eq, x.shape).astype(float)
        wave = any(k[0] == "call" and k[1] in TRIG and _has(k, s) for t in (a, b) for k in _walk(t))
        slow = _calls(a, "int", "sum", "prod", "_slope", "norminv", "bs_call", "bs_put", "normcdf") or \
            _calls(b, "int", "sum", "prod", "_slope", "norminv", "bs_call", "bs_put", "normcdf")
        grid = _SCAN if not slow else np.unique(np.concatenate([np.logspace(-4, 4, 60), -np.logspace(-4, 4, 60), [0.0]]))
        if wave:                                                            # the small ones; there is no end of them
            turn = 4 * math.pi / f_ if s in self.core.degrees else 13.0
            grid = np.linspace(-turn, turn, 4001 if not slow else 201) + turn * 1.2345e-6
            grid = np.append(grid, 0.0)
            grid.sort()
        x = grid * f_ + off
        y, err = f(x)
        good = np.isfinite(y)
        if not good.any():
            return []
        if np.mean(np.abs(y[good]) <= err[good]) > 0.9:
            raise _Trivial
        x, y, err = x[good], y[good], err[good]
        zero = y == 0
        runs = zero & np.r_[False, zero[:-1]] | zero & np.r_[zero[1:], False]
        found = list(x[zero & ~runs])
        i = np.nonzero(y[:-1] * y[1:] < 0)[0]
        i = i[np.argsort(np.abs(x[i]))][:60]
        lo, hi = x[i], x[i + 1]
        m = np.abs(y)
        j = np.nonzero((m[1:-1] <= m[:-2]) & (m[1:-1] <= m[2:]) & (y[:-2] * y[2:] > 0) & (y[1:-1] * y[2:] > 0))[0] + 1
        j = j[np.argsort(m[j])][:40]                                        # it may touch zero, or dip through it between two points
        if len(j):
            p, q = x[j - 1], x[j + 1]
            for _ in range(9):
                pts = p[:, None] + (q - p)[:, None] * np.linspace(0, 1, 33)
                v = f(pts.ravel())[0].reshape(pts.shape)
                cross = v[:, :-1] * v[:, 1:] < 0
                for r, c in zip(*np.nonzero(cross)):
                    lo, hi = np.append(lo, pts[r, c]), np.append(hi, pts[r, c + 1])
                c = np.clip(np.nanargmin(np.where(np.isfinite(v), np.abs(v), np.inf), axis=1), 1, 31)
                rows = np.arange(len(j))
                keep = ~cross.any(axis=1)
                p, q = pts[rows, c - 1][keep], pts[rows, c + 1][keep]
                j = j[keep]
                if not len(j):
                    break
            for mid, width in zip((p + q) / 2, np.maximum(np.abs(p + q) * 1e-4, 1e-12 * f_)):
                y3 = f(mid + width * np.array([-1.0, 0.0, 1.0]))[0]         # the lowest point of the parabola through three
                bend = y3[0] - 2 * y3[1] + y3[2]
                if np.isfinite(bend) and bend:
                    mid = mid + width * (y3[0] - y3[2]) / (2 * bend)
                nice = float(f"{mid:.8g}")
                found.append(nice if abs(nice - mid) < 1e-7 * abs(mid) or abs(mid) < 1e-9 * f_ else mid)
        if len(lo):
            lo, hi = lo[:200], hi[:200]
            for _ in range(12):
                pts = lo[:, None] + (hi - lo)[:, None] * np.linspace(0, 1, 33)
                v = f(pts.ravel())[0].reshape(pts.shape)
                flip = (np.sign(v[:, :-1]) != np.sign(v[:, 1:])) & np.isfinite(v[:, :-1]) & np.isfinite(v[:, 1:])
                c = np.argmax(flip, axis=1)
                rows = np.arange(len(lo))
                lo, hi = pts[rows, c], pts[rows, c + 1]
            found += list((lo + hi) / 2)
        out = []
        for r in _unique(found):
            r = min((r, float(f"{r:.10g}")), key=lambda t: abs(f(np.array([t]))[0][0]) if np.isfinite(f(np.array([t]))[0][0]) else np.inf)
            if self.holds(e, a, b, {**env, s: np.float64(r)}) == 2:
                out.append(r)
        return _unique(out)[:12]

    def newton(self, pairs, syms, env) -> list[dict]:
        rng = np.random.default_rng(11)
        n, starts = len(syms), 160
        scale = np.array([self.core.units.get(s, (1.0, 0.0, None))[0] for s in syms])[:, None]
        x = scale * np.exp(rng.uniform(math.log(0.05), math.log(100), (n, starts))) * np.where(rng.random((n, starts)) < 0.3, -1, 1)

        def f(x):
            rows = []
            for a, b, e in pairs:
                ev = self.evaluator({**env, **{s: x[i] for i, s in enumerate(syms)}}, e)
                rows.append(np.broadcast_to(ev(a)[0] - ev(b)[0], x.shape[1:]))
            return np.array(rows, float)
        y = f(x)
        for _ in range(45):
            self.clock.tick()
            jac = np.empty((starts, n, n))
            for i in range(n):
                h = 1e-6 * np.maximum(np.abs(x[i]), 1e-6 * scale[i])
                up, down = x.copy(), x.copy()
                up[i], down[i] = up[i] + h, down[i] - h
                jac[:, :, i] = ((f(up) - f(down)) / (2 * h)).T
            jac = np.where(np.isfinite(jac), jac, 0.0)
            size = np.maximum(np.abs(jac).max(axis=2, keepdims=True), 1e-300)
            rhs = np.where(np.isfinite(y), y, 0.0).T[:, :, None] / size
            cols = np.maximum(np.abs(jac / size).max(axis=1, keepdims=True), 1e-300)
            step = (np.linalg.pinv(jac / size / cols, rcond=1e-13) @ rhs)[:, :, 0].T / cols[:, 0, :].T
            better, best = x, np.nansum(np.abs(y) / size[:, :, 0].T, axis=0) + np.where(np.isfinite(y).all(axis=0), 0, np.inf)
            for part in (1.0, 0.5, 0.1, 0.01):
                new = x - part * step
                got = f(new)
                value = np.nansum(np.abs(got) / size[:, :, 0].T, axis=0) + np.where(np.isfinite(got).all(axis=0), 0, np.inf)
                better = np.where(value < best, new, better)
                best = np.fmin(best, value)
            if np.all(np.abs(better - x) <= 1e-15 * np.abs(x)):
                break
            x = better
            y = f(x)
        out: list[dict] = []
        for k in range(starts):
            w = {**env, **{s: np.float64(float(f"{x[i, k]:.13g}")) for i, s in enumerate(syms)}}
            if any(all(abs(w[s] - o[s]) <= 1e-6 * max(abs(w[s]), abs(o[s]), 1e-9 * scale[i, 0]) for i, s in enumerate(syms)) for o in out):
                continue
            if all(np.isfinite(w[s]) for s in syms) and all(self.holds(e, a, b, w) == 2 for a, b, e in pairs):
                out.append(w)
                if len(out) > 24:
                    raise _Trivial                                          # a whole line of solutions: they aren't independent
        return out

    # ── afterwards ──
    def finish(self) -> None:
        keys = sorted(set().union(*(w.keys() for _g, w in self.worlds)))
        self.env = {k: np.array([float(w.get(k, math.nan)) for _g, w in self.worlds]) for k in keys}
        self.group = np.array([g for g, _w in self.worlds])
        self.fixed = set(self.given)
        if not self.free:
            self.fixed |= set(keys)
        else:
            moved = set(self.free)
            for eqs, syms in self.plan:
                if set().union(*(e.names for e in eqs)) & moved:
                    moved |= set(syms)
            self.fixed |= set(keys) - moved
        self.pref = self.preferred()

    def preferred(self):
        """Of several roots, the ones a reader means without saying so: a positive speed, the angle below 90 degrees."""
        ok = np.ones(len(self.worlds), bool)
        for name, v in self.env.items():
            if name in self.given or name in self.free:
                continue
            dim, meaning = self.core.units.get(name, (1, 0, None))[2], self.core.meaning.get(name, "")
            for g in np.unique(self.group):
                i = np.nonzero(self.group == g)[0]
                if len(i) < 2:
                    continue
                if name in self.core.degrees or dim == NONE and self.core.unit_text.get(name) in ("rad", "deg") or "angle" in meaning.lower():
                    for top in (math.pi / 2, math.pi):
                        inside = (v[i] >= 0) & (v[i] <= top + 1e-9)
                        if inside.any():
                            ok[i] &= inside
                            break
                elif dim not in (None, NONE) or _POSITIVE.search(meaning):
                    for k in i:
                        if v[k] < 0 and (_POSITIVE.search(meaning) and "velocity" not in meaning and (v[i] >= 0).any()
                                         or np.any(np.abs(v[i] + v[k]) <= 1e-7 * abs(v[k]))):
                            ok[k] = False
        for g in np.unique(self.group):
            i = self.group == g
            if not ok[i].any():
                ok[i] = True
        return ok

    def tied(self, names) -> bool:
        """Do the relations already connect these symbols, so that another formula for them must be false?"""
        names = [n for n in names if n not in self.fixed]
        if not names:
            return True
        cols = [n for n in self.env if n not in self.fixed]
        eqs = [(e, a, b) for these, _s in self.plan for e in these for a, b in e.alts[:1]]
        votes = []
        for k in range(min(3, len(self.worlds))):
            k = len(self.worlds) * k // 3
            env = {n: np.float64(v[k]) for n, v in self.env.items()}
            rows = []
            for e, a, b in eqs:
                row = []
                for c in cols:
                    t = _sub(self.core.expand(a, self.deriv), self.core.expand(b, self.deriv))
                    v = float(self.evaluator(env, e)(self.core.d(t, c, "partial"))[0]) if _has(t, c) else 0.0
                    row.append(v * (abs(env[c]) or 1.0))
                size = max(map(abs, row), default=0)
                if not math.isfinite(size):
                    raise _Undecided
                if size:
                    rows.append([v / size for v in row])
            space = np.eye(len(cols))
            if rows:
                _u, sv, vt = np.linalg.svd(np.array(rows))
                space = vt[int(np.sum(sv > 1e-7 * sv[0])):]
            part = space[:, [cols.index(n) for n in names]] if len(space) else np.zeros((0, len(names)))
            votes.append((np.linalg.matrix_rank(part, tol=1e-6) if part.size else 0) < len(names))
        return all(votes)


# ── One line ──────────────────────────────────────────────────────────────────

class _Judge:
    """Compares the two sides of a line in the worlds of one truth."""
    def __init__(self, truth: _Truth, clock: _Clock, env=None, group=None, pref=None):
        self.t, self.core, self.clock = truth, truth.core, clock
        self.env = truth.env if env is None else env
        self.group = truth.group if group is None else group
        self.pref = truth.pref if pref is None else pref

    def sides(self, a, b, reading):
        ev = _Eval(self.core, self.env, self.clock, deriv=self.t.deriv, **reading)
        wr = _Eval(self.core, self.env, self.clock, deriv=self.t.deriv, written=True, **reading)
        n = len(self.group)
        flat = [np.broadcast_to(v, n) for v in (*ev(a), *ev(b), wr(a)[1], wr(b)[1])]
        return flat

    def status(self, a, b, op, reading):
        """For each world: does "a op b" hold?"""
        x, ex, y, ey, wx, wy = self.sides(a, b, reading)
        undefined = ~(np.isfinite(x) & np.isfinite(y))
        gap, room = np.abs(x - y), ex + ey
        size = np.maximum(np.abs(x), np.abs(y))
        with np.errstate(all="ignore"):
            rel = np.where(size > 0, gap / size, 0.0)
            same = gap <= room
            rough = self.rough(a, b, x, y, wx, wy, gap, rel, room)
        if op in ("=", "≈"):
            out = np.where(same, RIGHT, rough)
            if op == "≈":
                out = np.where((out < ROUNDED) & (rel < 0.02), ROUNDED, out)
        elif op == "!=":
            out = np.where(same, FALSE, RIGHT)
        else:
            holds = np.where(same, op in ("<=", ">="), (x < y) == (op[0] == "<"))
            out = np.where(holds, RIGHT, np.where((rough == ROUNDED) & ~same, ROUNDED, FALSE))
        return np.where(undefined, UNDEF, out)

    def rough(self, a, b, x, y, wx, wy, gap, rel, room):
        """ROUNDED where the difference is within the figures written, LOOSE where that would forgive too much."""
        numbers = [k[1] for s in (a, b) for k in _walk(s) if k[0] == "num"]
        if not any(len(n) > 1 for n in numbers) and not (_literal(a) or _literal(b)):
            return np.full(len(gap), FALSE)
        out = np.full(len(gap), FALSE)
        for lit, other, v in ((_literal(a), b, y), (_literal(b), a, x)):
            if lit is None:
                continue
            figures, last = _figures(lit[1])
            f = 1.0
            side = a if other is b else b
            while side[0] in ("neg", "unit"):
                f, side = f * (self.core.line_unit(side[2])[0] if side[0] == "unit" else 1.0), side[1]
            if lit[1].isdigit():                                            # "20" for 19.8, "1200" for 1234; never "2" for 2.4
                tail = len(lit[1]) - len(lit[1].rstrip("0")) if float(lit[1]) else 0
                near_whole = np.abs(v / f - np.round(v / f)) < 1e-6
                ok = (gap <= last * 10 ** tail / 2 * f * (1 + 1e-9)) & (rel <= 0.05) & ~(near_whole & (rel > CLOSE))
                ok &= ~(near_whole & self.core.exact)
            else:                                                           # cut off after the last figure instead of rounded: fine too
                cut = 1.0 if figures >= 2 else 0.5
                other_error = wy if other is b else wx
                ok = (gap <= last * cut * f * (1 + 1e-9) + np.minimum(other_error, 0.05 * np.abs(v))) & ((rel <= 0.05) | (gap <= last / 2 * f * (1 + 1e-9)))
            out = np.where(ok, ROUNDED, out)
        within = gap <= (wx + wy) * (1 + 1e-9)
        if _literal(a) is None and _literal(b) is None:
            out = np.where((out == FALSE) & within, np.where(rel <= 0.05, ROUNDED, LOOSE), out)
        elif _literal(a) is None or _literal(b) is None:                    # 0.3 * 9 = 2.7 for 3: the figures allow it, barely
            out = np.where((out == FALSE) & within, np.where(rel <= 0.05, ROUNDED, LOOSE), out)
        whole = all(n.isdigit() for n in numbers) and self.core.exact
        measured = any(not n.isdigit() or len(n) > 2 for n in numbers)
        if measured and not whole:
            out = np.where((out < ROUNDED) & (rel <= CLOSE) & (np.maximum(np.abs(x), np.abs(y)) > 100 * room), ROUNDED, out)
        return out

    # ── putting the worlds together ──
    def sum_up(self, s) -> tuple[str, str]:
        """(right | rounded | one_of | loose | no | undefined, remark)"""
        defined = s != UNDEF
        groups = [g for g in np.unique(self.group) if defined[self.group == g].any()]
        need = 3 if len(np.unique(self.group)) > 5 else 1
        if len(groups) < need:
            return "undefined", ""

        def over(groups):
            worst, part, loose = RIGHT, False, False
            for g in groups:
                i = (self.group == g) & defined
                v = s[i]
                if (v >= ROUNDED).all():
                    worst = min(worst, v.min())
                    continue
                p = i & self.pref
                if p.any() and (s[p] >= ROUNDED).all():
                    worst = min(worst, s[p].min())
                elif (v >= ROUNDED).any():
                    part, worst = True, min(worst, v[v >= ROUNDED].min())
                elif (v == LOOSE).any():
                    loose = True
                else:
                    return "no"
            return "loose" if loose else "one_of" if part else "right" if worst == RIGHT else "rounded"
        got = over(groups)
        if got == "no" and self.t.free:
            drawn = [self.env[n] for n in self.t.free if n in self.env]
            positive = [g for g in groups if all((v[self.group == g] > 0).all() for v in drawn)]
            whole = [g for g in groups if all((np.abs(v - np.round(v))[self.group == g] < 1e-9).all() for v in drawn)]
            if len(positive) >= 3 and len(positive) < len(groups) and over(positive) in ("right", "rounded"):
                return over(positive), "for positive values"
            if len(whole) >= 3 and any(n in "nmkjNl" for n in self.t.free) and over(whole) in ("right", "rounded"):
                return over(whole), "for whole numbers"
        return got, ""

    def rel_status(self, rel, reading):
        return np.min([self.status(a, b, op, reading) for a, b, op in _pairs(rel)], axis=0)

    def line(self, tree, reading) -> tuple[str, str, int]:
        """(as sum_up, remark, the pair of sides that fails)"""
        if tree[0] == "and":
            joined = self.sum_up(np.min([self.rel_status(p, reading) for p in tree[1] if p[2]] or [np.zeros(len(self.group))], axis=0))
            if any(not p[2] for p in tree[1]):                              # "x = 2, 3" is never about both at once
                joined = ("no", "")
            first = tree[1][0]
            lone = first[2] == ("=",) and all(p[2] in ((), ("=",)) for p in tree[1])
            if joined[0] == "no" and lone and all(not p[2] or p[1][0] == first[1][0] for p in tree[1]):       # "x = 2, 3"
                tree = ("or", tuple(p if p[2] else ("rel", (first[1][0], p[1][0]), ("=",)) for p in tree[1]))
            else:
                return (*joined, 0)
        plus_minus = tree[0] == "rel" and len(_signs(tree)) == 2
        parts = [s for p in (tree[1] if tree[0] == "or" else (tree,)) for s in _signs(p)]
        if len(parts) == 1:
            pairs = [self.status(a, b, op, reading) for a, b, op in _pairs(parts[0])]
            got = self.sum_up(np.min(pairs, axis=0))
            bad = next((i for i, s in enumerate(pairs) if self.sum_up(s)[0] == "no"), 0)
            return (*got, bad)
        each = [self.rel_status(p, reading) for p in parts]
        together = self.sum_up(np.max(each, axis=0))
        nowhere = [i for i, s in enumerate(each) if not (s >= ROUNDED).any()]
        if any((s == LOOSE).any() for s in each):
            return "loose", "", 0
        if nowhere and not plus_minus:
            if len(nowhere) < len(parts) and together[0] in ("right", "rounded"):
                return "one_of", "one of these doesn't fit the problem", 0
            return "no", "", 0
        if nowhere and together[0] not in ("right", "rounded"):
            return "no", "", 0
        return (*together, 0)


def _part(text: str) -> bool:
    """A number that looks like a plain factor of a formula, not like a measured value."""
    return text in ("1", "2", "3", "4", "0.5", "1.5", "0.25")


class Checker:
    def __init__(self, problem: dict):
        clock = _Clock(BUILD_SECONDS)
        try:
            self.core = _Core(problem)
            self.truths = [_Truth(self.core, clock)]
            for other in self.other_readings():
                try:
                    self.truths.append(_Truth(self.core, clock, **other))
                except WorkingError:
                    pass
        except WorkingError:
            raise
        except _SAFE:
            raise WorkingError("the problem can't be calculated") from None
        self._cache: dict = {}
        self._variants: dict = {}
        self.window = 6                                                     # how many earlier slips are followed

    def other_readings(self) -> list[dict]:
        """Relations that can honestly be meant in two ways are solved both ways, and a line may agree with either."""
        out = []
        own = [e for e in self.core.relations if e.mode == "own"]
        if any(self.core.units.get(n, (1.0,))[0] != 1 or self.core.units[n][1] for e in own for n in e.names if n in self.core.units):
            out.append({"bare": "base"})
        for e in self.core.relations:
            for t in (t for alt in e.alts for t in alt if _calls(t, "diff")):
                try:
                    if self.core.expand(t, "near") != self.core.expand(t, "far"):
                        out.append({"deriv": "far"})
                        return out
                except _SAFE:
                    continue
        return out

    # ── what the calculation gives ──
    @property
    def solved(self) -> bool:
        """Every goal is fixed, by numbers or by a formula in the symbols that have no value."""
        t = self.truths[0]
        if self.core.goal_expr is not None:
            return not t.partial
        return bool(self.core.goals) and not t.partial and not (set(self.core.goals) & set(t.free)) and not t.region

    def value(self, name_or_expr, unit: str = "") -> dict | None:
        try:
            tree = self.core.read(name_or_expr)
            if tree[0] != "rel" or len(tree[1]) != 1 or _names(tree) - BUILT_IN - self.core.known:
                return None
            t, node = self.truths[0], tree[1][0]
            if t.partial and not all(n in t.fixed for n in _names(node) - BUILT_IN) or t.region and _names(node) & set(t.region):
                return None
            name = node[1] if node[0] == "sym" else ""
            v, e = _Eval(self.core, t.env, _Clock(CHECK_SECONDS), deriv=t.deriv)(node)
            v = np.broadcast_to(v, len(t.group))[t.pref]
            if not np.isfinite(v).any():
                return None
            for g in np.unique(t.group[t.pref]):                            # drawn symbols: only what doesn't depend on them
                if len(np.unique(t.group)) > 1 and not np.allclose(v[t.group[t.pref] == g][:1], v[0], rtol=1e-7, atol=0):
                    return None
            v = v[t.group[t.pref] == t.group[t.pref][0]]
            values = sorted(_unique(v))
            dim = self.core.dim(node, "strict")
            if unit:
                f, off, d = _unit(unit)
                if dim is not None and not _same_dim(d, dim):
                    return None
                label = unit
            else:
                f, off, label = self.shown_in(node, dim)
            values = [(x - off) / f for x in values]
            text = " or ".join(self.number(x) for x in values) + (f" {label}" if label else "")
            return {"text": (f"{name} = " if len(values) > 1 and name else "") + text, "values": values}
        except _SAFE:
            return None

    @staticmethod
    def number(x: float) -> str:
        return _units.fmt_num(x, 4 if abs(x - round(x)) > 1e-9 * abs(x) else 6)

    def shown_in(self, node, dim) -> tuple[float, float, str]:
        if node[0] == "sym" and self.core.unit_text.get(node[1]):
            f, off, _d = self.core.units[node[1]]
            return f, off, self.core.unit_text[node[1]].replace("deg", "°").replace("°C", "°C") if node[1] in self.core.degrees else self.core.unit_text[node[1]]
        if dim is None or _same_dim(dim, NONE):
            return 1.0, 0.0, ""
        return 1.0, 0.0, _units.dim_name(dim)

    # ── checking ──
    def check(self, line: str, earlier=()) -> dict:
        earlier = [str(e) for e in (earlier or ())][-MAX_EARLIER:]
        clock = _Clock(CHECK_SECONDS)
        state = {"defs": {}, "slips": []}
        for i, old in enumerate(earlier):
            got = self._one(old, tuple(earlier[:i]), state, clock)
            self._remember(got, state)
        return {k: v for k, v in self._one(str(line), tuple(earlier), state, clock).items() if not k.startswith("_")}

    def check_all(self, lines) -> dict:
        out, state = [], {"defs": {}, "slips": []}
        lines = [str(line) for line in lines]
        for i, line in enumerate(lines):
            got = self._one(line, tuple(lines[max(0, i - MAX_EARLIER):i]), state, _Clock(CHECK_SECONDS))
            self._remember(got, state)
            out.append({k: v for k, v in got.items() if not k.startswith("_")})
        return {"lines": out, "first_wrong": next((i for i, r in enumerate(out) if r["verdict"] in ("wrong", "unit")), None)}

    def verify_steps(self, steps) -> list[int]:
        """Steps that are false or can't be read. A step that merely can't be decided is not in the list."""
        lines = [str(s.get("line") or "") if isinstance(s, dict) else str(s) for s in steps or ()]
        return [i for i, r in enumerate(self.check_all(lines)["lines"]) if r["verdict"] in ("wrong", "unit", "carried") or r["tree"] is None]

    @staticmethod
    def _remember(got: dict, state: dict) -> None:
        if got.get("_defines"):
            name, tree = got["_defines"]
            state["defs"].setdefault(name, tree)
        if got["verdict"] in ("wrong", "carried", "rounded", "unit") and got["_tree"] is not None:
            state["slips"].append((got["_tree"], got["verdict"] == "rounded", got.get("_reading") or {}))

    def _one(self, line: str, earlier: tuple, state: dict, clock: _Clock) -> dict:
        key = (line, earlier)
        if key in self._cache:
            return self._cache[key]
        out = {"verdict": "unknown", "line": line, "tree": None, "why": "", "left": "", "right": "", "clue": "", "goal": False, "defines": "",
               "_tree": None}
        late = False
        try:
            self._judge(line, state, clock, out)
        except LineError as e:
            out["why"] = str(e)
        except _TimeUp:
            late = True
            out.update(verdict="unknown", clue="", why="that takes too long to work out")
        except _SAFE:
            out.update(verdict="unknown", clue="", why="that can't be worked out with numbers")
        if not late:
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[key] = out
        return out

    def _judge(self, line: str, state: dict, clock: _Clock, out: dict) -> None:
        core, defs = self.core, state["defs"]
        said = isinstance(line, str) and bool(re.match(r"\s*(?:let|call|define|say)\b", line, re.I))
        text = self.functions(line, defs) if isinstance(line, str) else line
        tree = core.read(text, extra=set(defs) | core.known)
        out["tree"] = tree
        known = core.known | set(defs)
        tree = self.answer_names(tree, known)
        new = _names(tree) - known - BUILT_IN - self.bound(tree)
        whole = self.fill(tree, defs)
        constant = {n for n in new if re.fullmatch(r"[CcKk](?:_?\d)?|const(?:ant)?", n)}

        if tree[0] == "rel" and len(tree[1]) == 1:                          # an expression by itself
            self.expression(whole[1][0], new - constant, state, clock, out)
            return
        up_to = self.up_to_constant(whole, new, constant)
        if up_to:
            self.antiderivative(whole, up_to, clock, out, bool(constant))
            return
        if new:
            sides = tree[1] if tree[0] == "rel" and set(tree[2]) <= {"=", "≈"} else ()
            lone = [s for s in sides if s[0] == "sym" and s[1] in new]
            if len(new) == 1 and len(lone) == 1:
                name = lone[0][1]
                rest = [s for s in whole[1] if s != lone[0]]
                if len(rest) > 1:                                           # k = 2 * 3 = 6: the rest must still be true
                    inner = dict(out)
                    self.settle(("rel", tuple(rest), ("=",) * (len(rest) - 1)), state, clock, inner)
                    if inner["verdict"] in ("wrong", "unit"):
                        out.update({k: inner[k] for k in ("verdict", "why", "left", "right", "clue")})
                        return
                out["defines"], out["_defines"] = name, (name, rest[-1] if _literal(rest[-1]) is None else rest[0])
                if core.goal_expr is not None and not _names(rest[-1]) & new:
                    inner = dict(out)
                    self.expression(rest[-1], set(), state, clock, inner)
                    if inner["verdict"] in ("right", "rounded", "carried"):
                        out.update({k: inner[k] for k in ("verdict", "why", "left", "right", "goal")})
                        return
                if self.by_constants(tree, whole, new, state, clock, out):
                    return
                out.update(verdict="right" if said else "unknown", why=f"this says what {name} stands for")
                return
            if self.by_constants(tree, whole, new, state, clock, out):
                return
            out["why"] = f"I don't know what {', '.join(sorted(new))[:60]} means here"
            return
        self.settle(whole, state, clock, out)
        out["goal"] = self.states_goal(whole)

    # ── reading the line ──
    def functions(self, line: str, defs) -> str:
        """f(x) = ... names a function, it isn't f times x."""
        text = _tidy(line)
        m = re.match(r"\s*([A-Za-z]'*)\s*\(\s*([A-Za-z])\s*\)\s*(?==)", text)
        if m and (m[1] not in self.core.declared and m[1] not in "eN" or m[2] == "x" and m[1] != "e" and f"{m[1]}({m[2]})" not in self.relation_text()):
            return m[1] + " " + text[m.end():]
        return text

    def relation_text(self) -> str:
        return " ".join(e.text for e in self.core.relations).replace(" ", "")

    def answer_names(self, tree, known):
        """y' and dy/dx mean the derivative asked for, when y itself was never introduced."""
        goal = self.core.goal_expr

        def f(n):
            if n[0] == "sym" and n[1].endswith("'") and n[1] not in known:
                base, times = n[1].rstrip("'"), n[1].count("'")
                var = goal[2][1] if goal and goal[0] == "call" and goal[1] == "diff" else ("sym", "x")
                if base in known and var[1] in known:
                    return _fn("diff", ("sym", base), var, *((("num", str(times)),) if times > 1 else ()))
                order = goal[2][2][1] if goal and goal[0] == "call" and goal[1] == "diff" and len(goal[2]) == 3 else "1"
                if goal and goal[0] == "call" and goal[1] == "diff" and base in ("y", "f") and str(times) == order:
                    return goal
            if n[0] == "call" and n[1] == "diff" and n[2][0][0] == "sym" and n[2][0][1] not in known and goal and goal[0] == "call" \
                    and goal[1] == "diff" and n[2][1:] == goal[2][1:] and n[2][0][1] in ("y", "f"):
                return goal
        return _map(tree, f)

    @staticmethod
    def bound(tree) -> set[str]:
        """Variables that only run inside an integral or a sum."""
        inside, outside = set(), set()
        for k in _walk(tree):
            if k[0] == "call" and k[1] in ("int", "sum", "prod") and len(k[2]) == 4:
                inside.add(k[2][1][1])

        def f(n):
            if n[0] == "call" and n[1] in ("int", "sum", "prod") and len(n[2]) == 4:
                return n
            if n[0] == "sym":
                outside.add(n[1])
        _map(tree, f)
        return inside - outside

    @staticmethod
    def fill(tree, defs):
        """Names the user made up, replaced by what they stand for."""
        for _ in range(5):
            if not any(k[0] == "sym" and k[1] in defs for k in _walk(tree)):
                break

            def f(n):
                if n[0] == "call" and n[1] in ("diff", "int") and n[2][1][0] == "sym" and n[2][1][1] in defs:
                    raise _Undecided if n[1] == "diff" else _Undecided
                return defs.get(n[1]) if n[0] == "sym" else None
            tree = _map(tree, f)
            if sum(1 for _ in itertools.islice(_walk(tree), MAX_NODES + 1)) > MAX_NODES:
                raise _Undecided
        return tree

    # ── verdicts ──
    def readings(self, tree) -> list[dict]:
        """The ways the numbers of a line can be meant, the plainest first."""
        core = self.core
        nodes = list(_walk(tree))
        numbers = [k[1] for k in nodes if k[0] == "num" and k[1] != "0"]
        try:
            dims = [core.dim(s, "strict") for p in (tree[1] if tree[0] != "rel" else (tree,)) for s in p[1]]
            fits = all(a is None or b is None or _same_dim(a, b) for p in self.parts(tree, dims) for a, b in zip(p, p[1:]))
        except _Mismatch:
            fits = False
        scaled = any(k[0] == "sym" and k[1] in core.units and (core.units[k[1]][0] != 1 or core.units[k[1]][1]) and
                     core.units[k[1]][2] in (NONE, None) for k in nodes)
        turns = any(k[0] == "call" and (k[1] in TRIG and _bare(k[2][0]) and not _has(k[2][0], "pi") or k[1] in ARC) for k in nodes)
        temperature = any(k[0] == "unit" and core.line_unit(k[2])[1] for k in nodes)
        modes = (["si"] if fits else []) + (["own", "base"] if numbers and (not fits or scaled) else [])
        out = []
        for mode in modes or ["si"]:
            out.append({"mode": mode})
            if temperature:
                out.append({"mode": mode, "delta": True})
            if turns:
                out.append({"mode": mode, "deg": True})
        if turns and "own" not in modes:
            out.append({"mode": "own", "deg": True})
        if any(k[0] == "call" and k[1] == "log" and len(k[2]) == 1 for k in nodes):
            out += [{**r, "ln": True} for r in out]
        return out if modes or not numbers else out + [{"mode": "own"}]

    @staticmethod
    def parts(tree, dims):
        i = 0
        for p in (tree[1] if tree[0] != "rel" else (tree,)):
            yield dims[i:i + len(p[1])]
            i += len(p[1])

    def misfit(self, tree, policy):
        """(dimension, dimension) of two sides that can't be equal, or None."""
        values = set()
        if policy == "fair":                                                # a 2 that is somebody's value isn't a plain factor
            t = self.truths[0]
            for n, v in t.env.items():
                f, off, _d = self.core.units.get(n, (1.0, 0.0, None))
                values |= {f"{x:.6g}" for x in (*v[:8], *((v[:8] - off) / f))}

        def pure(text):
            return _part(text) and f"{float(text):.6g}" not in values
        for p in (tree[1] if tree[0] != "rel" else (tree,)):
            dims = []
            for s in p[1]:
                if policy == "fair" and _bare(s):
                    dims.append(None)
                    continue
                try:
                    dims.append(self.core.dim(s, policy, pure))
                except _Mismatch as m:
                    return m.a, m.b
            seen = [d for d in dims if d is not None]
            for a, b in zip(seen, seen[1:]):
                if not _same_dim(a, b):
                    return a, b
        return None

    def settle(self, tree, state, clock, out) -> None:
        """The verdict on a line whose symbols are all known."""
        if self.core.clean:
            bad = self.misfit(tree, "loose")
            if bad:
                a, b = map(_units.dim_name, bad)
                out.update(verdict="unit", why=f"one side is {a} and the other is {b}", _tree=tree, _reading={})
                return
        results = []
        for t in self.truths:
            if t.region and _names(tree) & set(t.region):
                results.append(self.in_region(t, tree, clock))
            else:
                results.append(self.against(t, tree, clock))
        rank = ("right", "rounded", "one_of", "unknown", "wrong")
        best = min(results, key=lambda r: rank.index(r["verdict"]))
        out.update({k: v for k, v in best.items() if v or k in ("verdict", "why")})
        out["_tree"] = tree
        if best["verdict"] != "wrong":
            return
        other = self.other_value(tree, clock)
        if other:
            out.update(other)
            return
        follows = self.follows(tree, state["slips"], clock)
        if follows:
            out.update(verdict=follows, why="this follows from the rounded value before it" if follows == "rounded" else
                       "this follows correctly from an earlier line that was wrong", clue="")
            return
        if self.core.clean and "_shape" not in out:
            bad = self.misfit(tree, "fair")
            if bad:
                a, b = map(_units.dim_name, bad)
                out.update(verdict="unit", why=f"one side is {a} and the other is {b}")
                return
        try:
            out["clue"] = out.get("clue") or self.clue(tree, best, clock)
        except _SAFE:
            pass

    def against(self, t: _Truth, tree, clock, judge=None) -> dict:
        judge = judge or _Judge(t, clock)
        best, doubt, wrong = None, "", None
        for reading in self.readings(tree):
            try:
                got, remark, pair = judge.line(tree, reading)
            except _TimeUp:
                raise
            except _SAFE:
                doubt = doubt or "that can't be worked out with numbers"
                continue
            if got in ("right", "rounded", "one_of"):
                if best is None or ("right", "rounded", "one_of").index(got) < ("right", "rounded", "one_of").index(best[0]):
                    best = (got, remark, pair, reading)
                if got == "right":
                    break
            elif got in ("undefined", "loose"):
                doubt = doubt or ("the numbers are too rounded to tell" if got == "loose" else "it has no value here")
            elif wrong is None:
                wrong = (got, remark, pair, reading)
        if best:
            got, remark, pair, reading = best
            left, right, gap = self.shown(judge, tree, pair if got != "one_of" else 0, reading, got)
            why = {"right": "true in this problem", "rounded": f"true to the figures written{gap}"}.get(got) or self.roots_text(t, tree)
            return {"verdict": got, "why": why + (f", {remark}" if remark else ""), "left": left, "right": right, "_reading": reading}
        if doubt or wrong is None:
            return {"verdict": "unknown", "why": doubt or "it can't be worked out"}
        names = _names(tree) - BUILT_IN
        if t.partial and names - set(t.given):
            return {"verdict": "unknown", "why": "the problem doesn't fix these values"}
        loose = names - t.fixed
        if loose:
            settled = self.core.goal_expr is not None or self.core.goals and not set(self.core.goals) & set(t.free)
            identity = self.core.goal_expr is not None and tree[0] == "rel" and set(tree[2]) == {"="} \
                and not any(s[0] == "sym" and s[1] in loose for s in tree[1]) and not self.core.relations
            if self.core.proof:                                             # a counterexample counts, but "n = 2 k" may be an assumption
                identity = tree[0] == "rel" and set(tree[2]) == {"="} and not any(s[0] == "sym" and s[1] in loose for s in tree[1])
            if not identity and not (settled and t.tied(names)):
                return {"verdict": "unknown", "why": "nothing in the problem says so, and nothing says otherwise"}
        # a sample standard deviation or the one of the whole population: both are taught
        if _calls(tree, "sd", "var") or any(_calls(x, "sd", "var") for e in t.relations for alt in e.alts for x in alt):
            for reading in self.readings(tree):
                if judge.line(tree, {**reading, "pop": True})[0] in ("right", "rounded"):
                    return {"verdict": "unknown", "why": "true if you divide by n, but not with n - 1", "clue": "divided by n instead of n - 1"}
        _g, _r, pair, reading = wrong
        left, right, _gap = self.shown(judge, tree, pair, reading, "no")
        parts = tree[1] if tree[0] != "rel" else (tree,)
        signs = parts[0][2]
        where = f"the {('first', 'second', 'third', 'fourth')[min(pair, 3)]} = sign fails: " if len(signs) > 1 and pair < 4 else ""
        why = where + (f"the left side is {left}, the right side {right}" if left and right else "the two sides aren't equal"
                       if signs and signs[0] == "=" else "it isn't true")
        return {"verdict": "wrong", "why": why, "left": left, "right": right, "_reading": reading, "_pair": pair}

    def roots_text(self, t, tree) -> str:
        names = [n for n in _names(tree) if n in t.env and n not in t.given]
        if len(names) == 1 and not t.free:
            v = _unique(t.env[names[0]])
            f, off, label = self.shown_in(("sym", names[0]), None)
            if 1 < len(v) <= 6:
                return f"true for one of the solutions: {names[0]} = " + " or ".join(self.number((x - off) / f) for x in sorted(v)) + (
                    f" {label}" if label else "")
        return "true for some of the solutions only"

    def shown(self, judge, tree, pair, reading, got) -> tuple[str, str, str]:
        """Both sides as text, when each is one number."""
        rel = tree[1][0] if tree[0] != "rel" else tree
        if len(rel[1]) < 2 or pair >= len(rel[2]):
            return "", "", ""
        try:
            a, b = rel[1][pair], rel[1][pair + 1]
            x, _ex, y, _ey, _wx, _wy = judge.sides(a, b, reading)
        except _SAFE:
            return "", "", ""
        pick = judge.pref
        x, y = x[pick], y[pick]
        if not len(x) or not np.allclose(x, x[0], rtol=1e-7) or not np.allclose(y, y[0], rtol=1e-7):
            return "", "", ""
        mode, f, off, label = reading.get("mode", "si"), 1.0, 0.0, ""
        written = next((k[2] for s in (a, b) for k in _walk(s) if k[0] == "unit"), "")
        sym = next((s for s in (a, b) if s[0] == "sym"), None)
        dim = None
        if sym and self.core.unit_text.get(sym[1]):
            f, off, label = self.shown_in(sym, None)
        else:
            for s in (a, b):
                try:
                    dim = dim or self.core.dim(s, "strict")
                except _SAFE:
                    pass
            if written and dim is not None and _same_dim(self.core.line_unit(written)[2], dim) and _literal(b):
                (f, off, _d), label = self.core.line_unit(written), written
            else:
                f, off, label = self.shown_in(("num", "1"), dim)
        if mode == "own":
            f, off = 1.0, 0.0
        gap = abs(x[0] - y[0]) / max(abs(x[0]), abs(y[0]), 1e-300)
        digits = 4 if gap > 2e-3 else 6
        text = [(_units.fmt_num((v - off) / f, digits) + (f" {label}" if label else "")) for v in (x[0], y[0])]
        return text[0], text[1], f" ({100 * gap:.2g}% off)" if got == "rounded" else ""

    # ── bare expressions ──
    def expression(self, node, new, state, clock, out) -> None:
        core, goal = self.core, self.core.goal_expr
        if new:
            out["why"] = f"I don't know what {', '.join(sorted(new))[:60]} means here"
            return
        if goal is None:
            if len(core.goals) == 1:
                inner = dict(out)
                self.settle(("rel", (("sym", core.goals[0]), node), ("=",)), {"slips": []}, clock, inner)
                if inner["verdict"] in ("right", "rounded", "one_of"):
                    out.update(inner, goal=self.final(node))
                    return
            out["why"] = "this is an expression, not a statement that can be true or false"
            return
        if _indefinite(goal) or any(_indefinite(t) for e in core.relations for alt in e.alts for t in alt) or _indefinite(node):
            tree = ("rel", (goal, node), ("=",))
            var = self.up_to_constant(tree, set(), set())
            if var:
                self.antiderivative(tree, var, clock, out, bool(_names(node) - core.known - BUILT_IN))
                out["goal"] = not _indefinite(node)
                return
        if _names(node) - core.known - BUILT_IN - self.bound(node):
            out["why"] = "it has a symbol the problem doesn't have"
            return
        self.settle(("rel", (goal, node), ("=",)), state, clock, out)
        if out["verdict"] in ("wrong", "unit") and self.is_piece(node, clock):
            out.update(verdict="unknown", why="this is a part of the answer, not all of it", clue="", _tree=None)
        out["goal"] = self.final(node) and node != goal

    def is_piece(self, node, clock) -> bool:
        """Working out one term first is a fair step."""
        goal, t = self.core.goal_expr, self.truths[0]
        trees = list(itertools.islice(_walk(goal), 60))
        if goal[0] == "call" and goal[1] == "diff":
            try:
                trees += itertools.islice(_walk(self.core.expand(goal, t.deriv)), 120)
                trees += [self.core.d(k, goal[2][1][1]) for k in itertools.islice(_walk(goal[2][0]), 40)]
            except _SAFE:
                pass
        if goal[0] == "call" and goal[1] == "int":                          # integrals term by term
            for k in list(itertools.islice(_walk(goal[2][0]), 20)):
                trees.append(_fn("int", k, *goal[2][1:]))
        judge = _Judge(t, clock)
        for k in trees:
            if k[0] in ("num", "sym") or k == node:
                if k == node:
                    return True
                continue
            try:
                if judge.line(("rel", (k, node), ("=",)), {})[0] in ("right", "rounded"):
                    return True
            except _TimeUp:
                raise
            except _SAFE:
                continue
        return False

    # ── antiderivatives ──
    def up_to_constant(self, tree, new, constant) -> str:
        """The variable to differentiate by, when a line can only be true up to a constant."""
        if tree[0] != "rel" or not set(tree[2]) <= {"=", "≈"} or not tree[2] or new - constant:
            return ""
        for k in _walk(tree):
            if k[0] == "call" and k[1] == "int" and len(k[2]) == 2:
                var = k[2][1][1]
                goal = self.core.goal_expr
                if goal and goal[0] == "call" and goal[1] == "int" and len(goal[2]) == 2:
                    return goal[2][1][1]
                return var
        for n in _names(tree) - BUILT_IN - self.core.known.symmetric_difference(self.core.known):
            for e in self.core.relations:
                for a, b in [p for alt in e.alts for p in (alt, alt[::-1])]:
                    if a == ("sym", n) and _indefinite(b):
                        return next(k[2][1][1] for k in _walk(b) if k[0] == "call" and k[1] == "int" and len(k[2]) == 2)
                    if constant and a[0] == "call" and a[1] == "diff" and a[2][0] == ("sym", n) and len(a[2]) == 2:
                        return a[2][1][1]
        return ""

    def antiderivative(self, tree, x, clock, out, has_constant) -> None:
        core, t = self.core, self.truths[0]
        try:
            slopes = tuple(core.expand(core.d(s, x, "near"), "near") for s in tree[1])
        except _Undecided:
            out["why"] = "that can't be checked by differentiating"
            return
        env = dict(t.env)
        group, pref = t.group, t.pref
        rng = np.random.default_rng(5)
        if len(group) < 12:                                                 # x has a value, or few were drawn: draw plenty
            group = np.arange(24)
            pref = np.ones(24, bool)
            env = {k: np.full(24, v[0]) for k, v in env.items()}
        size = np.exp(rng.uniform(math.log(0.15), math.log(5), len(group)))
        env[x] = size * np.where(np.arange(len(group)) % 4 == 3, -1, 1)
        judge = _Judge(t, clock, env, group, pref)
        rel = ("rel", slopes, tree[2])
        try:
            got, _remark, pair = judge.line(rel, {})
            if got == "no" and _calls(rel, "log"):
                got = judge.line(rel, {"ln": True})[0]
        except _TimeUp:
            raise
        except _SAFE:
            got, pair = "undefined", 0
        if any(n not in core.known for s in slopes for n in _names(s) - BUILT_IN - self.bound(s)):
            got = "undefined"
        out["_tree"] = tree if got == "no" else None
        if got in ("right", "rounded"):
            final = not _indefinite(tree[1][-1])
            missing = final and not has_constant and _indefinite(tree) or final and not has_constant and core.goal_expr and _indefinite(core.goal_expr)
            out.update(verdict=got, why="differentiating it gives back what was integrated" + (", but the + C is missing" if missing else ""),
                       goal=final and core.goal_expr is not None or self.states_goal(tree))
        elif got == "no" and not (_names(tree) - core.known - BUILT_IN) - {n for n in _names(tree) if re.fullmatch(r"[CcKk](?:_?\d)?|const(?:ant)?", n)}:
            loose = [n for n in _names(rel) - BUILT_IN - {x} if n not in t.fixed and core.relations]
            if loose and not t.tied(loose + [x]):
                out["why"] = "nothing in the problem decides that"
                return
            clue = ""
            for k, words in ((-1, "the sign is the wrong way round"), (2, "a factor of 2"), (0.5, "a factor of 2")):
                a, b = slopes[pair], slopes[pair + 1]
                if judge.line(("rel", (a, _mul(b, ("neg", ONE) if k == -1 else ("num", str(k)))), ("=",)), {})[0] == "right":
                    clue = words
                    break
            if not clue:
                a, b = judge.sides(slopes[pair], slopes[pair + 1], {})[0::2][:2]
                with np.errstate(all="ignore"):
                    r = (a / b)[np.isfinite(a / b)]
                if len(r) > 3 and np.allclose(r, r[0], rtol=1e-7):
                    clue = f"a constant factor of {_units.fmt_num(float(1 / r[0]), 4)} too much: check the inside of the bracket or the power"
            out.update(verdict="wrong", why="differentiating it doesn't give back what was integrated", clue=clue)
        else:
            out["why"] = "that can't be checked by differentiating"

    # ── inequalities ──
    def in_region(self, t, tree, clock) -> dict:
        """The unknown may lie anywhere in a range: compare the range the line allows with the range the problem allows."""
        ops = {op for p in (tree[1] if tree[0] != "rel" else (tree,)) for op in p[2]}
        if ops <= {"=", "≈"}:
            rng = np.random.default_rng(3)
            keep = []
            for _g, w in t.worlds[:1]:
                pts = {n: np.concatenate([rng.uniform(-10, 10, 600), rng.uniform(-100, 100, 200)]) for n in t.region}
                env = {**{k: np.full(800, float(v)) for k, v in w.items()}, **pts}
                keep = self.inside(t, [(e.alts[0], e.op) for e in t.filters], env, clock)[0]
                env = {k: v[keep] for k, v in env.items()}
            if np.sum(keep) > 5:
                n = int(np.sum(keep))
                judge = _Judge(t, clock, env, np.arange(n), np.ones(n, bool))
                if judge.line(tree, {})[0] == "right":
                    return {"verdict": "right", "why": "true for every solution"}
            return {"verdict": "unknown", "why": "the problem asks for a range, so an equation doesn't settle it"}
        problem = [(e.alts[0], e.op) for e in t.filters]
        if any(len(e.alts) != 1 for e in t.filters):
            return {"verdict": "unknown", "why": "the problem's range can't be worked out"}
        joined = tree[0]
        lines = [[((a, b), op) for a, b, op in _pairs(p)] for p in (tree[1] if joined != "rel" else (tree,))]
        verdicts = [self.one_range(t, w, problem, lines, joined, clock) for w in {g: w for g, w in t.worlds}.values()][:5]
        for v in ("wrong", "unknown", "one_of", "rounded"):
            for r in verdicts:
                if r["verdict"] == v:
                    return r
        return verdicts[0]

    def inside(self, t, conditions, env, clock, reading=None, written=False):
        """(which points satisfy all conditions, where one is undefined, where a side only just touches)"""
        ok = bad = near = None
        for (a, b), op in conditions:
            ev = _Eval(self.core, env, clock, deriv=t.deriv, **(reading or {}))
            (x, ex), (y, ey) = ev(a), ev(b)
            gap = np.abs(x - y)
            touch = gap <= ex + ey
            if op in ("=", "≈"):
                s = touch
            elif op == "!=":
                s = ~touch
            else:
                s = np.where(touch, op in ("<=", ">="), (x < y) == (op[0] == "<"))
            undefined = ~(np.isfinite(x) & np.isfinite(y))
            s = s & ~undefined
            n = touch
            if written:
                wr = _Eval(self.core, env, clock, deriv=t.deriv, written=True, **(reading or {}))
                n = gap <= wr(a)[1] + wr(b)[1] + ex + ey
                for side in (a, b):
                    if _literal(side) and not _literal(side)[1].isdigit():
                        n = n | (gap <= _figures(_literal(side)[1])[1])
            n = np.broadcast_to(n, s.shape)
            ok, bad, near = (s, undefined, n) if ok is None else (ok & s, bad | undefined, near | n)
        return ok, bad, near

    def one_range(self, t, world, problem, lines, joined, clock) -> dict:
        reading = {"mode": "own"} if any(self.core.units.get(n, (1, 0, None))[0] != 1 for n in t.region) else {}
        fixed = {k: v for k, v in world.items() if k not in t.region}

        def line_at(env, written=False):
            got = [self.inside(t, c, env, clock, reading, written) for c in lines]
            ok = np.any([g[0] for g in got], axis=0) if joined == "or" else np.all([g[0] for g in got], axis=0)
            return ok, np.any([g[1] for g in got], axis=0), np.any([g[2] for g in got], axis=0)

        def problem_at(env):
            return self.inside(t, problem, env, clock, {"mode": t.bare} if any(e.mode == "own" for e in t.filters) else {})
        if len(t.region) == 1:
            x = t.region[0]
            f, off, _d = self.core.units.get(x, (1.0, 0.0, None))
            grid = _SCAN[(np.abs(_SCAN) < 1e7) & ((np.abs(_SCAN) > 1e-7) | (_SCAN == 0))] * f + off
            ends = []
            for at in (problem_at, line_at):
                state = np.array([s.astype(int) for s in at({**fixed, x: grid})[:2]])
                for i in np.nonzero(np.any(state[:, 1:] != state[:, :-1], axis=0))[0][:40]:
                    lo, hi = grid[i], grid[i + 1]
                    left = state[:, i]
                    for _ in range(12):
                        pts = np.linspace(lo, hi, 33)
                        s = np.array([q.astype(int) for q in at({**fixed, x: pts})[:2]])
                        c = max(int(np.argmax(np.any(s != left[:, None], axis=0))), 1)
                        lo, hi = pts[c - 1], pts[c]
                    ends.append(((lo + hi) / 2, at is problem_at))
            # One end point is found a hair to the left or right, depending on the sign and on which side is calculated.
            groups: list[list] = []
            for e, own in sorted(ends):
                if groups and e - groups[-1][-1][0] <= 1e-7 * max(abs(e), f):
                    groups[-1].append((e, own))
                else:
                    groups.append([(e, own)])
            marks, own_ends = [], set()
            for g in groups:
                middle = sum(e for e, _own in g) / len(g)
                neat = float(f"{middle:.6g}")
                marks.append(neat if abs(neat - middle) <= 1e-7 * max(abs(middle), f) else middle)
                if any(own for _e, own in g):
                    own_ends.add(marks[-1])
            pts = np.array(marks or [0.0])
            between = np.concatenate([[pts[0] - f, pts[0] - 1000 * f], (pts[1:] + pts[:-1]) / 2, [pts[-1] + f, pts[-1] + 1000 * f]])
            points, is_end = np.concatenate([pts, between]), np.r_[np.ones(len(pts), bool), np.zeros(len(between), bool)]
            env = {**fixed, x: points}
        else:
            rng = np.random.default_rng(9)
            env = {**fixed, **{n: (rng.uniform(-10, 10, 3000) if self.core.units.get(n, (1, 0, None))[2] in (None, NONE) else rng.uniform(0, 10, 3000))
                               * self.core.units.get(n, (1.0,))[0] for n in t.region}}
            is_end, own_ends, marks = np.zeros(3000, bool), set(), []
        want, undefined, _n = problem_at(env)
        got, _u, near = line_at(env, True)
        if not want.any():
            return {"verdict": "unknown", "why": "nothing satisfies the problem's own range"}
        lost, extra = want & ~got, got & ~want & ~undefined
        if not lost.any() and not extra.any():
            return {"verdict": "right", "why": "it allows exactly the same values"}
        if not (lost & ~is_end).any() and not (extra & ~is_end).any():
            simple = all(_literal(a) or _literal(b) for c in lines for (a, b), _op in c)
            return {"verdict": "wrong" if simple else "right", "why": "only an end point is different",
                    "clue": "whether the end point itself is included (< or <=)" if simple else ""}
        if not ((lost | extra) & ~near & ~is_end).any():
            return {"verdict": "rounded", "why": "the same range, with a rounded end point"}
        if joined == "rel" and len(lines[0]) == 1:                          # did the sign have to turn round?
            (a, b), op = lines[0][0]
            turned = self.inside(t, [((b, a), op)], env, clock, reading)[0]
            if not ((turned != want) & ~undefined & ~is_end).any():
                return {"verdict": "wrong", "why": "it allows the values the problem rules out",
                        "clue": "the inequality sign turns round when you multiply or divide by a negative number"}
        if not extra.any() and got.any():
            return {"verdict": "one_of", "why": "every value it allows works, but it leaves some solutions out"}
        if not lost.any() and len(t.region) == 1 and set(marks) == own_ends:
            return {"verdict": "right", "why": "true for every solution, but not the whole answer yet"}
        if len(t.region) > 1 and not lost.any():
            return {"verdict": "unknown", "why": "true for every solution, but it allows more than the problem does"}
        return {"verdict": "wrong", "why": "it doesn't allow the same values as the problem"}

    # ── g, slips carried forward, clues ──
    def variant(self, key, **changes):
        """The worlds of a slightly different problem; None when it has none."""
        if key not in self._variants:
            try:
                self._variants[key] = _Truth(self.core, _Clock(VARIANT_SECONDS), light=True, **changes)
            except _TimeUp:
                return None
            except (WorkingError, *_SAFE):
                self._variants[key] = None
        t = self._variants[key]
        return None if t is None or t.partial and not self.truths[0].partial else t

    def agrees(self, t, tree, clock, judge=None, close=True) -> bool:
        """Is the line true in these other worlds, more nearly than chance would have it?"""
        judge = judge or _Judge(t, clock)
        for reading in self.readings(tree):
            clock.tick()
            try:
                got, _remark, pair = judge.line(tree, reading)
                if got == "right":
                    return True
                if got in ("rounded", "one_of"):
                    if not close:
                        return True
                    for p in (tree[1] if tree[0] != "rel" else (tree,)):
                        gaps = []
                        for a, b, _op in _pairs(_signs(p)[0]):
                            x, _e, y, *_rest = judge.sides(a, b, reading)
                            with np.errstate(all="ignore"):
                                gaps.append(np.nanmin(np.abs(x - y) / np.maximum(np.abs(x), np.abs(y))))
                        if gaps and max(gaps) <= 0.01:
                            return True
            except _TimeUp:
                raise
            except _SAFE:
                continue
        return False

    def other_value(self, tree, clock) -> dict | None:
        """10 m/s^2 for g instead of 9.81 is a choice, not a mistake."""
        for name, v in self.core.given.items():
            d = self.core.units.get(name, (1, 0, None))[2]
            if d is None or not _same_dim(d, _units._d((_units.L, 1), (_units.T, -2))) or not 9.77 < v < 10.01 or not name.startswith("g"):
                continue
            for g in (9.81, 10.0, 9.8, 9.80665):
                if abs(g - v) > 1e-9:
                    t = self.variant(("g", name, g), given={**self.core.given, name: g})
                    if t and self.against(t, tree, clock)["verdict"] in ("right", "rounded"):
                        return {"verdict": "rounded", "why": f"right with {name} = {g:g} m/s², where the problem has {v:g}"}
        return None

    def follows(self, tree, slips, clock) -> str:
        """"carried" or "rounded" when the line is true in a world where earlier lines were."""
        if not slips:
            return ""
        for soft_only in ((True, False) if any(s[1] for s in slips) else (False,)):
            use = [s for s in slips if s[1] or not soft_only]
            if soft_only and len(use) == 0:
                continue
            for t in self.truths[:2]:
                if t.region:
                    continue
                beams = [t.worlds]
                for slip, _soft, reading in use[-self.window:]:
                    if self.same_claim(slip, tree, t, clock):
                        return "rounded" if soft_only else "carried"
                    new = []
                    for worlds in beams[:4]:
                        new += self.assume(t, worlds, slip, reading, clock)
                    beams = (new + beams)[:8]
                for worlds in beams:
                    if worlds is t.worlds:
                        continue
                    for w in self.onwards(t, worlds, tree, clock):
                        env = {k: np.array([float(x[1].get(k, math.nan)) for x in w]) for k in t.env}
                        group = np.array([x[0] for x in w])
                        judge = _Judge(t, clock, env, group, np.ones(len(w), bool))
                        if self.agrees(t, tree, clock, judge, close=False):
                            return "rounded" if soft_only else "carried"
        return ""

    def same_claim(self, slip, tree, t, clock) -> bool:
        """Two lines "goal = ..." with the same right side: the second only rewrites the first."""
        if slip[0] != "rel" or tree[0] != "rel" or slip[1][0] != tree[1][0] or not slip[2] or not tree[2]:
            return False
        try:
            return _Judge(t, clock).line(("rel", (slip[1][-1], *tree[1][1:]), ("=", *tree[2][1:])), {})[0] in ("right", "rounded")
        except _TimeUp:
            raise
        except _SAFE:
            return False

    def assume(self, t, worlds, slip, reading, clock) -> list:
        """The worlds changed so that a wrong line is true in them."""
        rels = list(slip[1]) if slip[0] in ("and", "or") else [slip]
        out = []
        trees = []
        for rel in rels:
            for r in _signs(rel):
                if len(r[1]) > 1 and set(r[2]) <= {"=", "≈"}:
                    trees.append([(r[1][0], r[1][-1])] + ([(r[1][0], r[1][1])] if len(r[1]) > 2 else []))
        for e in t.relations:                                               # x^2 - 5x + 6 = (x - 2)(x + 3), and the left side was 0
            if e.op == "=" and len(trees) == 1 and len(e.alts) == 1:
                for a, b in (e.alts[0], e.alts[0][::-1]):
                    if a == trees[0][0][0] and a[0] != "sym":
                        trees.append([(trees[0][0][1], b)])
        if slip[0] in ("or", "and") or len(trees) > 1 and len(trees[0]) == 1 and len(_signs(rels[0])) == 2:
            union = []
            for pairs in trees:                                             # x = 2 or x = -3: one world for each
                got = self.put(t, worlds, pairs[0], None, reading, clock)
                union += got or []
            if union:
                out.append(sorted(union, key=lambda w: w[0]))
        for pairs in trees[:3]:
            for a, b in pairs:
                free = [n for n in sorted((_names(a) | _names(b)) - BUILT_IN) if n not in self.core.given]
                lone = [s[1] for s in (a, b) if s[0] == "sym" and s[1] in t.env]
                for s in dict.fromkeys(lone + sorted(free, key=lambda n: n in t.free)[:3]):
                    got = self.put(t, worlds, (a, b), s, reading, clock)
                    if got:
                        out.append(got)
        return out[:6]

    def put(self, t, worlds, pair, s, reading, clock):
        a, b = pair
        if s is None:
            s = next((x[1] for x in (a, b) if x[0] == "sym"), None)
            if s is None:
                return None
        e = _Eq([pair], "=", "", reading.get("mode", "si"))
        new, old = [], (t.clock, t.bare)
        t.clock, t.bare = clock, reading.get("mode", t.bare) if e.mode != "si" else t.bare
        try:
            for g, w in worlds:
                rest = {k: v for k, v in w.items() if k != s}
                if any(n not in rest for n in e.names - {s}):
                    return None
                for r in t.roots((a, b, e), s, rest)[:4]:
                    new.append((g, {**rest, s: np.float64(r)}, ))
        except _TimeUp:
            raise
        except (_Trivial, *_SAFE):
            return None
        finally:
            t.clock, t.bare = old
        return new

    def onwards(self, t, worlds, tree, clock):
        """The changed worlds, and what follows in them by one relation or by redoing the whole calculation."""
        yield worlds
        truth = {g: w for g, w in t.worlds}
        changed = {k for g, w in worlds[:3] for k, v in w.items() if g in truth and not np.isclose(v, truth[g].get(k, math.nan), rtol=1e-9, atol=0)}
        old = t.clock
        t.clock = clock
        try:
            def redo(worlds, these, syms):
                new = []
                for g, w in worlds:
                    env = {k: v for k, v in w.items() if k not in syms}
                    new += [(g, x) for x in t.solve(these, syms, env)[:4]]
                return new
            for order in (t.plan, t.plan[::-1]):
                now, moved = worlds, set(changed)
                for these, syms in order:
                    if set(syms) & changed or not set().union(*(e.names for e in these)) & moved:
                        continue
                    try:
                        got = redo(now, these, syms)
                    except _TimeUp:
                        raise
                    except (_Trivial, *_SAFE):
                        continue
                    if got:
                        now, moved = got, moved | set(syms)
                yield now
            wanted = [n for n in _names(tree) - BUILT_IN if n in t.env and n not in changed and n not in t.given]
            step = []                                                       # each relation that gives a symbol from the changed one
            for n in wanted[:4]:
                for e in t.relations:
                    if e.op == "=" and n in e.names and e.names & changed:
                        try:
                            got = redo(worlds, [e], [n])
                        except _TimeUp:
                            raise
                        except (_Trivial, *_SAFE):
                            continue
                        if got:
                            step.append(got)
            yield from step
            for now in step[:3]:                                            # and one more: v, then p = m v, then F = p / t
                moved = {k for g, w in now[:3] for k, v in w.items() if g in truth and not np.isclose(v, truth[g].get(k, math.nan), rtol=1e-9, atol=0)}
                for n in wanted[:4]:
                    for e in t.relations:
                        if e.op == "=" and n in e.names and n not in moved and e.names & moved:
                            try:
                                got = redo(now, [e], [n])
                            except _TimeUp:
                                raise
                            except (_Trivial, *_SAFE):
                                continue
                            if got:
                                yield got
            for e in t.relations:                                           # a value in between that the line doesn't mention
                for n in e.names - changed - set(t.given) - set(wanted):
                    if e.op == "=" and e.names & changed:
                        try:
                            now = redo(worlds, [e], [n])
                            for m in wanted[:3]:
                                for e2 in t.relations:
                                    if e2 is not e and e2.op == "=" and {n, m} <= e2.names:
                                        got = redo(now, [e2], [m]) if now else None
                                        if got:
                                            yield got
                        except _TimeUp:
                            raise
                        except (_Trivial, *_SAFE):
                            continue
        finally:
            t.clock = old

    def clue(self, tree, wrong, clock) -> str:
        """The slip that explains a wrong line exactly, or nothing."""
        if tree[0] != "rel" or not set(tree[2]) <= {"=", "≈"} or len(_signs(tree)) > 1:
            return ""
        core, t, reading, pair = self.core, self.truths[0], wrong.get("_reading") or {}, wrong.get("_pair", 0)
        judge = _Judge(t, clock)
        a, b = tree[1][pair], tree[1][pair + 1]
        x, _ex, y, _ey, wx, wy = judge.sides(a, b, reading)

        def true(p, q, r=None) -> bool:
            clock.tick()
            try:
                if judge.line(("rel", (p, q), ("=",)), r or reading)[0] not in ("right", "rounded"):
                    return False
                u, _e, v, *_rest = judge.sides(p, q, r or reading)
                with np.errstate(all="ignore"):
                    off = (np.abs(u - v) / np.maximum(np.abs(u), np.abs(v)))[judge.pref]
                    return bool(np.isfinite(off).any() and np.nanmax(off) <= 0.01)
            except _TimeUp:
                raise
            except _SAFE:
                return False
        pick = judge.pref & np.isfinite(x) & np.isfinite(y) & (y != 0)
        with np.errstate(all="ignore"):
            ratio = (x / y)[pick]
        steady = len(ratio) > 0 and np.allclose(ratio, ratio[0], rtol=1e-6)
        room = 1e-7
        if steady and (_literal(a) or _literal(b)):                         # the written number is only good to its own figures
            text = (_literal(b) or _literal(a))[1]
            figures, last = _figures(text)
            room = min(0.01, last * 0.5000001 / (abs(float(text)) or 1.0)) if figures >= 2 or not text.isdigit() else 1e-7

        def is_(k) -> bool:
            return steady and abs(ratio[0] / k - 1) <= max(room, 1e-7)
        if is_(-1):
            return "the sign is the wrong way round"
        numeric = all(n in t.fixed for n in _names(tree) - BUILT_IN)
        if numeric:                                                         # a value put in without converting it
            for name, v in core.given.items():
                f, off, d = core.units.get(name, (1.0, 0.0, None))
                if f == 1 and not off or d is None:
                    continue
                raw = self.variant(("raw", name), given={**core.given, name: (v - off) / f})
                if raw and self.agrees(raw, tree, clock):
                    if name in core.degrees:
                        return f"{name} is in degrees, but was used as radians (calculator mode)"
                    unit = core.unit_text.get(name, "")
                    if abs(f * 3.6 - 1) < 1e-9:
                        return f"{name} is in {unit} and was not converted to m/s (divide by 3.6)"
                    return f"{name} is in {unit} and was not converted to {'K' if off else _units.dim_name(d)}"
        if any(k[0] == "call" and k[1] in TRIG for k in _walk(tree)) and reading.get("deg") is None and true(a, b, {**reading, "deg": True}):
            return "degrees were taken as radians"
        for k, words in ((2, "a factor of 2 is missing"), (0.5, "there is a factor of 2 too much"), (4, "a factor of 4 is missing"),
                         (0.25, "there is a factor of 4 too much")):
            if is_(k):
                return words
        for k in (3.6, 1 / 3.6):
            if is_(k):
                return "a factor of 3.6: km/h and m/s were mixed up"
        for k in (60, 1 / 60, 3600, 1 / 3600):
            if is_(k):
                return f"a factor of {round(max(k, 1 / k))}: hours, minutes and seconds were mixed up"
        if steady and ratio[0] > 0:
            n = round(math.log10(ratio[0]))
            if n and abs(n) <= 15 and is_(10.0 ** n):
                return f"a power of ten is wrong (a factor of 10^{abs(n)}): a unit prefix that wasn't converted, or the decimal point"
        if is_(math.pi / 180) or is_(180 / math.pi):
            return "degrees and radians were mixed up"
        squared, root = ("^", b, TWO), _fn("sqrt", b)
        if true(a, root):
            return "a square root is missing"
        if not (_literal(b) and _literal(b)[1] in ("0", "1")):
            if true(a, squared):
                return "a square is missing" if _literal(b) is None else "a square root too many, or a square is missing"
            if true(a, _div(ONE, b)):
                return "it is upside down"
        goal = core.goal_expr
        for s, other in ((a, b), (b, a)):
            if s[0] == "call" and s[1] == "diff" and len(s[2]) == 2 and s[2][1][0] == "sym":
                v = s[2][1][1]
                if true(core.d(core.expand(s[2][0], t.deriv), v, t.deriv, chain=False), other):
                    return "the chain rule: multiply by the derivative of the inside"
                f = s[2][0]
                if f[0] == "*" and true(_mul(core.d(f[1], v), core.d(f[2], v)), other):
                    return "the product rule: the derivative of a product isn't the product of the derivatives"
                if true(_fn("int", s[2][0], ("sym", v), ZERO, ("sym", v)), other):
                    return "it was integrated instead of differentiated"
            if s[0] == "call" and s[1] == "int" and len(s[2]) == 4 and true(("neg", s), other):
                return "the limits are the wrong way round"
        for i, side in ((1, b), (0, a)):                                    # one change inside a formula
            if _literal(side) is not None or side == goal:
                continue
            for new, words in itertools.islice(_changes(side), 80):
                if true(a if i else new, new if i else b):
                    return words
        if numeric and _literal(b) is not None and len(re.sub(r"\D", "", _literal(b)[1]).strip("0")) >= 2:
            for k, e in enumerate(core.relations):                          # the same slip made in one of the problem's own formulas
                if e.op != "=" or len(e.alts) != 1:
                    continue
                for j, side in enumerate(e.alts[0]):
                    for m, (new, words) in enumerate(itertools.islice(_changes(side, True), 25)):
                        alt = (new, e.alts[0][1]) if j == 0 else (e.alts[0][0], new)
                        other = _Eq([alt], "=", e.text, e.mode)
                        changed = self.variant(("relation", k, j, m), relations=[other if r is e else r for r in core.relations])
                        if changed and self.agrees(changed, tree, clock):
                            return words + (f", in {e.text.strip()[:80]}" if e.text else "")
        return ""

    # ── constants the problem didn't list ──
    def by_constants(self, tree, whole, new, state, clock, out) -> bool:
        """"E = h c / lambda" when the problem never mentioned h: the usual values may prove a line right, never wrong."""
        extra = {}
        for n in new:
            if n in ("g",):
                extra[n] = (9.81, _units._d((_units.L, 1), (_units.T, -2)))
            elif n in _units.CONSTANTS:
                extra[n] = _units.CONSTANTS[n][:2]
            else:
                return False
        core, t = self.core, self.truths[0]
        if t.region or not extra:
            return False
        env = {**t.env, **{n: np.full(len(t.group), float(v)) for n, (v, _d) in extra.items()}}
        before = dict(core.units)
        try:
            core.units.update({n: (1.0, 0.0, d) for n, (_v, d) in extra.items()})
            if self.misfit(whole, "loose"):
                return False
            got = self.against(t, whole, clock, _Judge(t, clock, env))
        finally:
            core.units.clear()
            core.units.update(before)
        if got["verdict"] not in ("right", "rounded"):
            return False
        out.update({k: got[k] for k in ("verdict", "why", "left", "right")}, defines="")
        out.pop("_defines", None)
        out["goal"] = self.states_goal(whole)
        return True

    # ── is it the answer? ──
    def states_goal(self, tree) -> bool:
        parts = tree[1] if tree[0] != "rel" else (tree,)
        goal = self.core.goal_expr
        for p in parts:
            for one in _signs(p):
                if len(one[1]) < 2:
                    continue
                for first, last in ((one[1][0], one[1][-1]), (one[1][-1], one[1][0])):
                    named = first[0] == "sym" and first[1] in self.core.goals
                    if (named or goal is not None and first == goal) and last != goal and self.final(last):
                        return True
                    if self.truths[0].region and first == ("sym", self.truths[0].region[0]) and _literal(last):
                        return True
                if self.truths[0].region and len(one[1]) == 3 and one[1][1] == ("sym", self.truths[0].region[0]):
                    return all(_literal(s) or self.final(s) for s in (one[1][0], one[1][2]))
        return False

    def final(self, node) -> bool:
        """Nothing left to work out: a number, an exact form like sqrt(2)/2, or a formula in the symbols that were given no value."""
        if _literal(node) is not None:
            return True
        names, t = _names(node) - BUILT_IN, self.truths[0]
        if _calls(node, "diff", "int", "sum", "prod", "mean", "sd", "var", "comb", "perm", "bs_call", "bs_put") or names - set(t.env):
            return False
        if names:
            return not any(n in t.fixed or n not in t.free or n in self.core.goals for n in names)
        while node[0] in ("unit", "neg"):
            node = node[1]
        for k in _walk(node):
            if k[0] == "num" and not k[1].isdigit() or k[0] == "fact":
                return False
            if k[0] in ("+", "-", "*", "^") and all(s[0] == "num" for s in k[1:]):
                return False
            if k[0] == "/" and all(s[0] == "num" for s in k[1:]) and (k[2][1] in ("0", "1") or math.gcd(int(k[1][1]), int(k[2][1])) > 1):
                return False
            if k[0] == "call" and k[1] == "sqrt" and k[2][0][0] == "num" and math.isqrt(int(k[2][0][1])) ** 2 == int(k[2][0][1]):
                return False
            if k[0] == "call" and k[1] not in ("sqrt", "ln", "exp", "cbrt", "normcdf"):
                return False
        return True


def _changes(tree, relation=False):
    """(tree with one typical slip put right, what the slip was). For a relation of the problem, the slip is put IN instead."""
    said = {"sign": "a sign (+ and -) is swapped", "trig": "sin and cos are swapped", "square": "a square is missing",
            "extra": "there is a square too many", "root": "a square root is missing", "flip": "something is upside down",
            "half": "a factor of 2 (or ½) is missing"}

    def spots(n, back):
        yield n, back
        for i, k in enumerate(_kids(n)):
            kids = _kids(n)
            yield from spots(k, lambda new, i=i, n=n, kids=kids, back=back: back(_with(n, (*kids[:i], new, *kids[i + 1:]))))
    found = list(itertools.islice(spots(tree, lambda new: new), 120))
    for n, back in found:
        if n[0] in ("+", "-"):
            yield back(("-" if n[0] == "+" else "+", n[1], n[2])), said["sign"]
        elif n[0] == "call" and n[1] in ("sin", "cos"):
            yield back(_fn("cos" if n[1] == "sin" else "sin", *n[2])), said["trig"]
    for n, back in found:
        if n[0] == "^" and n[2] == TWO:
            yield back(n[1]), said["square"] if relation else said["extra"]
        elif n[0] == "sym" and n[1] not in BUILT_IN and not relation or n[0] == "unit" and not relation:
            yield back(("^", n, TWO)), said["square"]
        elif relation and n[0] == "*" and n[1] in (TWO, ("num", "0.5"), ("/", ONE, TWO)):
            yield back(n[2]), said["half"]
        elif relation and n[0] == "/" and n[2] == TWO:
            yield back(n[1]), said["half"]
        elif relation and n[0] == "call" and n[1] == "sqrt":
            yield back(n[2][0]), said["root"]
    for n, back in found:
        if n[0] in ("*", "/") and not relation:
            yield back(("/" if n[0] == "*" else "*", n[1], n[2])), "something was multiplied that should be divided, or the other way round"
        elif n[0] == "/" and relation and n[1] != ONE:
            yield back(("/", n[2], n[1])), said["flip"]
    for n, back in found:
        if not relation and n[0] == "/" and _literal(n[1]) is None:
            yield back(("/", n[2], n[1])), said["flip"]
