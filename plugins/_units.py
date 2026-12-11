"""
plugins/_units.py — numbers with units and uncertainties, for physics_calc.

    evaluate("(9.81 ± 0.02 m/s^2) * (1.20 ± 0.01 s)^2 / 2")
    evaluate("h c / (532 nm) in eV")
    evaluate("sqrt(2 * 1.5 kg * 9.81 m/s^2 * 2 m / (1.5 kg))")

A Quantity carries a value in SI, its dimension (powers of m, kg, s, A, K, mol,
cd) and the sensitivity of the value to every uncertain number typed in. The
uncertainty is computed from those sensitivities at the end, so a quantity used
twice (x * x, or x - x) gets the right error instead of the naive
independent-errors one. This is first-order (linear) propagation: the usual lab
rule, fine while the relative errors are small.

Syntax: + - * / ^ (or **), brackets, implicit multiplication ("2 m", "h c"),
± (or +/-, +-, pm) after a number, functions sqrt exp ln log (base 10) log2
sin cos tan asin acos atan sinh cosh tanh abs, and "in"/"to" for the unit of
the answer. Temperatures in °C/°F convert as a lone value ("25 degC in K").
"""
from __future__ import annotations

import itertools
import math
import re

DIMS = ("m", "kg", "s", "A", "K", "mol", "cd")
_ids = itertools.count(1)


class UnitError(ValueError):
    pass


def _dim(**k) -> tuple:
    return tuple(float(k.get(d, 0)) for d in DIMS)


NONE = _dim()


class Q:
    __slots__ = ("v", "g", "d")

    def __init__(self, v: float, d: tuple = NONE, g: dict | None = None):
        self.v, self.d, self.g = float(v), d, g or {}

    @staticmethod
    def uncertain(v: float, sigma: float) -> "Q":
        return Q(v, NONE, {next(_ids): abs(float(sigma))} if sigma else {})

    @property
    def u(self) -> float:
        return math.sqrt(sum(x * x for x in self.g.values()))

    @staticmethod
    def _lift(o) -> "Q":
        return o if isinstance(o, Q) else Q(float(o))

    @staticmethod
    def _comb(a: dict, ca: float, b: dict, cb: float) -> dict:
        out = {k: ca * v for k, v in a.items()}
        for k, v in b.items():
            out[k] = out.get(k, 0.0) + cb * v
        return out

    def _same(self, o: "Q", op: str) -> None:
        if any(abs(x - y) > 1e-9 for x, y in zip(self.d, o.d)):
            raise UnitError(f"can't {op} {dim_name(self.d)} and {dim_name(o.d)}")

    def __add__(self, o):
        o = Q._lift(o); self._same(o, "add")
        return Q(self.v + o.v, self.d, Q._comb(self.g, 1, o.g, 1))

    def __sub__(self, o):
        o = Q._lift(o); self._same(o, "subtract")
        return Q(self.v - o.v, self.d, Q._comb(self.g, 1, o.g, -1))

    def __neg__(self):
        return Q(-self.v, self.d, {k: -v for k, v in self.g.items()})

    def __mul__(self, o):
        o = Q._lift(o)
        return Q(self.v * o.v, tuple(a + b for a, b in zip(self.d, o.d)), Q._comb(self.g, o.v, o.g, self.v))

    def __truediv__(self, o):
        o = Q._lift(o)
        if o.v == 0:
            raise UnitError("division by zero")
        return Q(self.v / o.v, tuple(a - b for a, b in zip(self.d, o.d)),
                 Q._comb(self.g, 1 / o.v, o.g, -self.v / o.v ** 2))

    def __pow__(self, o):
        o = Q._lift(o)
        if o.d != NONE:
            raise UnitError("an exponent must be a plain number")
        n = o.v
        if self.d != NONE and o.g:
            raise UnitError("a unit can't be raised to an uncertain power")
        if self.v < 0 and n != int(n):
            raise UnitError("a negative number to a fractional power")
        if self.v == 0 and n < 0:
            raise UnitError("zero to a negative power")
        val = self.v ** n
        g = {k: n * self.v ** (n - 1) * v for k, v in self.g.items()} if self.v != 0 or n >= 1 else {}
        if o.g and self.v > 0:
            g = Q._comb(g, 1, o.g, val * math.log(self.v))
        return Q(val, tuple(a * n for a in self.d), g)

    def apply(self, f, df, name: str) -> "Q":
        if self.d != NONE:
            raise UnitError(f"{name}() needs a plain number, not {dim_name(self.d)}")
        try:
            v = f(self.v)
            slope = df(self.v)
        except (ValueError, OverflowError, ZeroDivisionError):
            raise UnitError(f"{name}({fmt_num(self.v)}) is undefined")
        return Q(v, NONE, {k: slope * x for k, x in self.g.items()})


# ── Units and constants ───────────────────────────────────────────────────────

L, M, T, I, TH, N, J = (_dim(m=1), _dim(kg=1), _dim(s=1), _dim(A=1), _dim(K=1), _dim(mol=1), _dim(cd=1))


def _d(*parts) -> tuple:
    out = [0.0] * 7
    for base, p in parts:
        for i, v in enumerate(base):
            out[i] += v * p
    return tuple(out)


FORCE = _d((M, 1), (L, 1), (T, -2))
ENERGY = _d((M, 1), (L, 2), (T, -2))
POWER = _d((ENERGY, 1), (T, -1))
CHARGE = _d((I, 1), (T, 1))
VOLT = _d((POWER, 1), (I, -1))
PRESS = _d((FORCE, 1), (L, -2))

# Units that take SI prefixes: symbol -> (factor to SI, dimension)
PREFIXABLE = {
    "m": (1, L), "g": (1e-3, M), "s": (1, T), "A": (1, I), "K": (1, TH), "mol": (1, N), "cd": (1, J),
    "Hz": (1, _d((T, -1))), "N": (1, FORCE), "Pa": (1, PRESS), "J": (1, ENERGY), "W": (1, POWER),
    "C": (1, CHARGE), "V": (1, VOLT), "F": (1, _d((CHARGE, 1), (VOLT, -1))),
    "ohm": (1, _d((VOLT, 1), (I, -1))), "Ω": (1, _d((VOLT, 1), (I, -1))),
    "S": (1, _d((I, 1), (VOLT, -1))), "Wb": (1, _d((VOLT, 1), (T, 1))),
    "T": (1, _d((VOLT, 1), (T, 1), (L, -2))), "H": (1, _d((VOLT, 1), (T, 1), (I, -1))),
    "L": (1e-3, _d((L, 3))), "l": (1e-3, _d((L, 3))), "eV": (1.602176634e-19, ENERGY),
    "bar": (1e5, PRESS), "Wh": (3600, ENERGY), "pc": (3.0856775814913673e16, L),
    "ly": (9.4607304725808e15, L), "M": (1000, _d((N, 1), (L, -3))), "Gy": (1, _d((L, 2), (T, -2))),
    "Bq": (1, _d((T, -1))), "cal": (4.184, ENERGY), "t": (1000, M),
}
PREFIX = {"Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3,
          "h": 1e2, "da": 1e1, "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
          "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}

OTHER = {
    "min": (60, T), "hr": (3600, T), "hour": (3600, T), "hours": (3600, T), "day": (86400, T),
    "days": (86400, T), "week": (604800, T), "yr": (3.15576e7, T), "year": (3.15576e7, T),
    "years": (3.15576e7, T), "minute": (60, T), "minutes": (60, T), "second": (1, T), "seconds": (1, T),
    "inch": (0.0254, L), "inches": (0.0254, L), "ft": (0.3048, L), "foot": (0.3048, L), "feet": (0.3048, L),
    "yd": (0.9144, L), "mi": (1609.344, L), "mile": (1609.344, L), "miles": (1609.344, L),
    "nmi": (1852, L), "au": (1.495978707e11, L), "AU": (1.495978707e11, L), "Å": (1e-10, L),
    "angstrom": (1e-10, L), "lb": (0.45359237, M), "lbs": (0.45359237, M), "oz": (0.028349523125, M),
    "stone": (6.35029318, M), "amu": (1.66053906660e-27, M), "Da": (1.66053906660e-27, M),
    "mph": (0.44704, _d((L, 1), (T, -1))), "kph": (1 / 3.6, _d((L, 1), (T, -1))),
    "knot": (1852 / 3600, _d((L, 1), (T, -1))), "knots": (1852 / 3600, _d((L, 1), (T, -1))),
    "atm": (101325, PRESS), "psi": (6894.757293168, PRESS), "torr": (101325 / 760, PRESS),
    "mmHg": (133.322387415, PRESS), "kcal": (4184, ENERGY), "Cal": (4184, ENERGY), "BTU": (1055.05585262, ENERGY),
    "erg": (1e-7, ENERGY), "dyn": (1e-5, FORCE), "lbf": (4.4482216152605, FORCE), "hp": (745.69987158227, POWER),
    "gal": (3.785411784e-3, _d((L, 3))), "rad": (1, NONE), "sr": (1, NONE), "deg": (math.pi / 180, NONE),
    "°": (math.pi / 180, NONE), "degree": (math.pi / 180, NONE), "degrees": (math.pi / 180, NONE),
    "arcmin": (math.pi / 10800, NONE), "arcsec": (math.pi / 648000, NONE), "rpm": (1 / 60, _d((T, -1))),
    "G_gauss": (1e-4, _d((VOLT, 1), (T, 1), (L, -2))), "gauss": (1e-4, _d((VOLT, 1), (T, 1), (L, -2))),
    "kmh": (1 / 3.6, _d((L, 1), (T, -1))), "percent": (0.01, NONE), "ppm": (1e-6, NONE),
}

CONSTANTS = {   # CODATA 2018 exact / recommended values
    "c": (299792458, _d((L, 1), (T, -1)), 0), "h": (6.62607015e-34, _d((ENERGY, 1), (T, 1)), 0),
    "hbar": (1.054571817e-34, _d((ENERGY, 1), (T, 1)), 0), "ħ": (1.054571817e-34, _d((ENERGY, 1), (T, 1)), 0),
    "kB": (1.380649e-23, _d((ENERGY, 1), (TH, -1)), 0), "k_B": (1.380649e-23, _d((ENERGY, 1), (TH, -1)), 0),
    "e": (1.602176634e-19, CHARGE, 0), "NA": (6.02214076e23, _d((N, -1)), 0),
    "N_A": (6.02214076e23, _d((N, -1)), 0), "R": (8.314462618, _d((ENERGY, 1), (TH, -1), (N, -1)), 0),
    "G": (6.67430e-11, _d((L, 3), (M, -1), (T, -2)), 1.5e-15),
    "g0": (9.80665, _d((L, 1), (T, -2)), 0), "g_n": (9.80665, _d((L, 1), (T, -2)), 0),
    "me": (9.1093837015e-31, M, 2.8e-40), "m_e": (9.1093837015e-31, M, 2.8e-40),
    "mp": (1.67262192369e-27, M, 5.1e-37), "m_p": (1.67262192369e-27, M, 5.1e-37),
    "mn": (1.67492749804e-27, M, 9.5e-37), "m_n": (1.67492749804e-27, M, 9.5e-37),
    "eps0": (8.8541878128e-12, _d((CHARGE, 2), (ENERGY, -1), (L, -1)), 1.3e-21),
    "epsilon_0": (8.8541878128e-12, _d((CHARGE, 2), (ENERGY, -1), (L, -1)), 1.3e-21),
    "ε0": (8.8541878128e-12, _d((CHARGE, 2), (ENERGY, -1), (L, -1)), 1.3e-21),
    "mu0": (1.25663706212e-6, _d((FORCE, 1), (I, -2)), 1.9e-16),
    "mu_0": (1.25663706212e-6, _d((FORCE, 1), (I, -2)), 1.9e-16),
    "μ0": (1.25663706212e-6, _d((FORCE, 1), (I, -2)), 1.9e-16),
    "sigma_SB": (5.670374419e-8, _d((POWER, 1), (L, -2), (TH, -4)), 0),
    "a0": (5.29177210903e-11, L, 8.0e-21), "alpha": (7.2973525693e-3, NONE, 1.1e-12),
    "Ry": (2.1798723611035e-18, ENERGY, 4.2e-30), "M_sun": (1.98847e30, M, 7e25),
    "M_earth": (5.9722e24, M, 6e20), "R_earth": (6.3710e6, L, 0), "pi": (math.pi, NONE, 0),
    "π": (math.pi, NONE, 0), "tau": (2 * math.pi, NONE, 0),
}

FUNCS = {
    "sqrt": (math.sqrt, lambda x: 0.5 / math.sqrt(x)), "exp": (math.exp, math.exp),
    "ln": (math.log, lambda x: 1 / x), "log": (math.log10, lambda x: 1 / (x * math.log(10))),
    "log10": (math.log10, lambda x: 1 / (x * math.log(10))), "log2": (math.log2, lambda x: 1 / (x * math.log(2))),
    "sin": (math.sin, math.cos), "cos": (math.cos, lambda x: -math.sin(x)),
    "tan": (math.tan, lambda x: 1 / math.cos(x) ** 2), "asin": (math.asin, lambda x: 1 / math.sqrt(1 - x * x)),
    "acos": (math.acos, lambda x: -1 / math.sqrt(1 - x * x)), "atan": (math.atan, lambda x: 1 / (1 + x * x)),
    "sinh": (math.sinh, math.cosh), "cosh": (math.cosh, math.sinh),
    "tanh": (math.tanh, lambda x: 1 - math.tanh(x) ** 2), "abs": (abs, lambda x: 1.0 if x >= 0 else -1.0),
}

_const_cache: dict[str, Q] = {}


def lookup(name: str) -> Q:
    if name in CONSTANTS:
        if name not in _const_cache:   # one shared id per constant, so G*G correlates
            v, d, u = CONSTANTS[name]
            q = Q.uncertain(v, u)
            _const_cache[name] = Q(q.v, d, q.g)
        return _const_cache[name]
    if name in OTHER:
        f, d = OTHER[name]
        return Q(f, d)
    if name in PREFIXABLE:
        f, d = PREFIXABLE[name]
        return Q(f, d)
    for p in sorted(PREFIX, key=len, reverse=True):
        if name.startswith(p) and name[len(p):] in PREFIXABLE:
            f, d = PREFIXABLE[name[len(p):]]
            return Q(PREFIX[p] * f, d)
    raise UnitError(f"I don't know the unit or constant '{name}'")


# ── Display ───────────────────────────────────────────────────────────────────

NAMED = [("N", FORCE), ("J", ENERGY), ("W", POWER), ("Pa", PRESS), ("C", CHARGE), ("V", VOLT),
         ("Ω", PREFIXABLE["ohm"][1]), ("F", PREFIXABLE["F"][1]), ("T", PREFIXABLE["T"][1]),
         ("Wb", PREFIXABLE["Wb"][1]), ("H", PREFIXABLE["H"][1]), ("m/s", _d((L, 1), (T, -1))),
         ("m/s²", _d((L, 1), (T, -2))), ("J/K", _d((ENERGY, 1), (TH, -1))), ("J s", _d((ENERGY, 1), (T, 1))),
         ("kg m/s", _d((M, 1), (L, 1), (T, -1))), ("Hz", _d((T, -1)))]
SUP = str.maketrans("-0123456789.", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹·")


def dim_name(d: tuple) -> str:
    if all(abs(x) < 1e-9 for x in d):
        return "a plain number"
    for name, nd in NAMED:
        if all(abs(a - b) < 1e-9 for a, b in zip(d, nd)):
            return name
    parts = []
    for sym, p in zip(DIMS, d):
        if abs(p) < 1e-9:
            continue
        ps = f"{p:g}"
        parts.append(sym if ps == "1" else sym + ps.translate(SUP))
    return " ".join(parts)


def fmt_num(v: float, sig: int = 6) -> str:
    if v == 0:
        return "0"
    a = abs(v)
    if 1e-4 <= a < 1e7:
        return f"{v:.{sig}g}"
    m, e = f"{v:.{sig - 1}e}".split("e")
    m = m.rstrip("0").rstrip(".")
    return f"{m}×10{str(int(e)).translate(SUP)}"


def fmt_pm(v: float, u: float) -> str:
    if not u or not math.isfinite(u):
        return fmt_num(v)
    e = math.floor(math.log10(u)) - 1          # two significant figures in the error
    big = max(abs(v), u)
    p = math.floor(math.log10(big)) if big else 0
    if -4 <= p < 7 and e >= -12:
        dp = max(0, -e)
        return f"{round(v, dp):.{dp}f} ± {round(u, dp):.{dp}f}"
    s = 10.0 ** p
    dp = max(0, p - e)
    return f"({v / s:.{dp}f} ± {u / s:.{dp}f})×10{str(p).translate(SUP)}"


# ── Parser ────────────────────────────────────────────────────────────────────

_TOKEN = re.compile(r"""
    (?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<pm>±|\+/-|\+-|\bpm\b)
  | (?P<op>\*\*|[-+*/^()])
  | (?P<name>[A-Za-z_°Ωµμπħεσα][A-Za-z_0-9°Ωµμπħεσα]*|Å)
  | (?P<ws>\s+)
""", re.X)


def _prep(text: str) -> str:
    t = text.strip()
    for a, b in (("×", "*"), ("·", "*"), ("⋅", "*"), ("÷", "/"), ("−", "-"), ("–", "-"), ("√", "sqrt"),
                 ("²", "^2"), ("³", "^3"), ("⁻¹", "^-1"), ("⁻²", "^-2"), ("⁻³", "^-3"), ("°C", " degC"),
                 ("°F", " degF"), ("km/h", "kmh"), ("km/hr", "kmh"), ("x10^", "e"), ("×10^", "e")):
        t = t.replace(a, b)
    t = re.sub(r"(\d)\s*\*\s*10\s*\^\s*([+-]?\d+)", r"\1e\2", t)    # 3*10^8 -> 3e8
    t = re.sub(r"(\d)\s*(?:x|X)\s*10\s*\^\s*([+-]?\d+)", r"\1e\2", t)
    return t


def tokenize(text: str) -> list[tuple[str, str]]:
    out, i = [], 0
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m:
            raise UnitError(f"I can't read '{text[i:i + 10]}'")
        i = m.end()
        kind = m.lastgroup
        if kind != "ws":
            out.append((kind, m.group()))
    return out


class _Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, val=None):
        k, v = self.peek()
        if val is not None and v != val:
            raise UnitError(f"expected '{val}'" + (f" but found '{v}'" if v else " at the end"))
        self.i += 1
        return k, v

    def parse(self) -> Q:
        q = self.expr()
        if self.i != len(self.t):
            raise UnitError(f"unexpected '{self.peek()[1]}'")
        return q

    def expr(self) -> Q:
        q = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            r = self.term()
            q = q + r if op == "+" else q - r
        return q

    def term(self) -> Q:
        q = self.unary()
        while True:
            k, v = self.peek()
            if v in ("*", "/"):
                self.take()
                r = self.unary()
                q = q * r if v == "*" else q / r
            elif k in ("num", "name") or v == "(":
                q = q * self.power()          # implicit multiplication
            else:
                return q

    def unary(self) -> Q:
        if self.peek()[1] == "-":
            self.take()
            return -self.unary()
        if self.peek()[1] == "+":
            self.take()
            return self.unary()
        return self.power()

    def power(self) -> Q:
        base = self.atom()
        if self.peek()[1] in ("^", "**"):
            self.take()
            return base ** self.unary()
        return base

    def _number(self) -> Q:
        v = float(self.take()[1])
        if self.peek()[0] == "pm":
            self.take()
            neg = False
            if self.peek()[1] == "-":
                self.take(); neg = True
            k, s = self.take()
            if k != "num":
                raise UnitError("a number must follow ±")
            return Q.uncertain(v, float(s))
        return Q(v)

    def atom(self) -> Q:
        k, v = self.peek()
        if k == "num":
            return self._number()
        if v == "(":
            self.take()
            q = self.expr()
            self.take(")")
            if self.peek()[0] == "pm":      # (a) ± b  — absolute error on a bracketed value
                self.take()
                _, s = self.take()
                q = Q(q.v, q.d, Q._comb(q.g, 1, {next(_ids): float(s)}, 1))
            return q
        if k == "name":
            self.take()
            if v in FUNCS and self.peek()[1] == "(":
                self.take()
                arg = self.expr()
                self.take(")")
                if v == "sqrt":
                    return arg ** 0.5
                if v == "abs":
                    return arg if arg.v >= 0 else -arg
                f, df = FUNCS[v]
                return arg.apply(f, df, v)
            return lookup(v)
        raise UnitError("the expression ended early" if k is None else f"unexpected '{v}'")


def parse(text: str) -> Q:
    return _Parser(tokenize(_prep(text))).parse()


_TEMPS = {"degC": ("C", lambda x: x + 273.15, lambda k: k - 273.15),
          "C": ("C", lambda x: x + 273.15, lambda k: k - 273.15),
          "degF": ("F", lambda x: (x - 32) * 5 / 9 + 273.15, lambda k: (k - 273.15) * 9 / 5 + 32),
          "F": ("F", lambda x: (x - 32) * 5 / 9 + 273.15, lambda k: (k - 273.15) * 9 / 5 + 32),
          "K": ("K", lambda x: x, lambda k: k)}


def _temperature(expr: str, target: str) -> str | None:
    m = re.fullmatch(r"\s*([-+]?\d+\.?\d*)\s*(?:±\s*(\d+\.?\d*)\s*)?(degC|degF|K|C|F)\s*", _prep(expr))
    t = re.fullmatch(r"\s*(degC|degF|K|C|F)\s*", _prep(target or ""))
    if not m or not t or ("deg" not in m.group(3) + t.group(1) and "K" not in m.group(3) + t.group(1)):
        return None
    k = _TEMPS[m.group(3)][1](float(m.group(1)))
    out = _TEMPS[t.group(1)][2](k)
    unit = {"C": "°C", "F": "°F", "K": "K"}[_TEMPS[t.group(1)][0]]
    u = m.group(2)
    if u:
        scale = 9 / 5 if _TEMPS[t.group(1)][0] == "F" and _TEMPS[m.group(3)][0] != "F" else \
                5 / 9 if _TEMPS[m.group(3)][0] == "F" and _TEMPS[t.group(1)][0] != "F" else 1
        return f"{fmt_pm(out, float(u) * scale)} {unit}"
    return f"{fmt_num(out)} {unit}"


def split_target(text: str) -> tuple[str, str]:
    m = re.search(r"\s(?:in|into|to|as)\s+([^\s].*)$", text.strip())
    if m:
        return text.strip()[:m.start()], m.group(1).strip()
    return text.strip(), ""


def evaluate(text: str, target: str = "") -> dict:
    """{'value', 'uncertainty', 'unit', 'text'} or raises UnitError."""
    expr, tgt = split_target(text)
    target = (target or tgt).strip()
    temp = _temperature(expr, target)
    if temp:
        return {"text": temp, "value": None, "uncertainty": None, "unit": target}
    q = parse(expr)
    if target:
        tq = parse(target)
        if tq.v == 0:
            raise UnitError("the target unit is zero")
        if any(abs(a - b) > 1e-9 for a, b in zip(q.d, tq.d)):
            raise UnitError(f"the answer is in {dim_name(q.d)}, which can't be shown in {target}")
        v, u = q.v / tq.v, q.u / abs(tq.v)
        unit = target
    else:
        v, u = q.v, q.u
        unit = "" if q.d == NONE else dim_name(q.d)
    txt = fmt_pm(v, u) + (f" {unit}" if unit else "")
    return {"value": v, "uncertainty": u, "unit": unit, "text": txt,
            "relative": (u / abs(v)) if v and u else 0.0}
