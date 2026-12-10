"""
plugins/science_calc.py — an exact, offline calculator with units and physical constants.

    "what's 17.5% of 2340?"                         expression="0.175 * 2340"
    "convert 100 km/h to m/s"                       expression="100 km/h" to="m/s"
    "de Broglie wavelength of a 100 eV electron"    expression="h / sqrt(2 * m_e * 100 eV)" to=nm
    "escape velocity of Earth"                      expression="sqrt(2 G 5.972e24 kg / 6.371e6 m)" to="km/s"
    "what is 0 °C in kelvin?"                       expression="0 degC" to=K
    "what's the value of the Boltzmann constant?"   action=constant name=k_B

WHY THIS EXISTS
    Language models are bad at arithmetic and worse at unit bookkeeping, and they
    say a wrong number in exactly the same confident voice as a right one. This
    file does the sums: a small tokenizer and recursive-descent parser (nothing the
    user says ever reaches eval/exec), quantities carried as a value plus a
    dimension vector over the seven SI base units, and CODATA 2018 constants. The
    model's only job is to turn a spoken question into an expression.

HOW TO READ AN EXPRESSION
    - Precedence: ( ) , then ^ / ** (right-associative, so 2^3^2 = 512), then unary
      minus (so -2^2 = -4), then * / and juxtaposition left to right, then + -.
    - A number followed by units, or units written side by side, form ONE
      quantity: "6.371e6 m", "W/m^2 K^4" = W/(m^2*K^4), "J/kg K" = J/(kg*K),
      "2 G 5.972e24 kg / 6.371e6 m" = 2*G*(5.972e24 kg)/(6.371e6 m).
    - Ambiguous names: "e" is Euler's number (elementary charge is e_charge or q_e);
      "h" is Planck's constant on its own and the hour after a number or unit
      ("3 h", "km/h"); "g" is standard gravity on its own and the gram after a
      number ("5 g"). Every such choice is reported back in `assumed`.
    - Trig takes radians; write "sin(30 deg)" for degrees and "asin(0.5) in deg"
      to get degrees out.
    - Temperatures: "25 degC to K" / "300 K in degF" are converted with the
      offset. Inside a larger expression °C and °F are kelvin-sized differences.
"""
from __future__ import annotations

import difflib
import math
import re
from fractions import Fraction

from core import outcome

PLUGIN = {
    "name": "science_calc",
    "description": (
        "Exact offline calculator with units and physical constants. Use it for ANY numeric, "
        "unit-conversion, physics or engineering calculation instead of doing arithmetic in your head "
        "— your mental arithmetic is not reliable, this is. Translate the user's question into an "
        "expression yourself: '+ - * / ^', parentheses, sqrt exp ln log10 sin cos tan asin acos atan "
        "sinh cosh tanh abs hypot min max, n!, units with SI prefixes (m, km, nm, kg, g, s, ms, h, min, "
        "day, yr, A, K, degC, degF, mol, N, J, eV, keV, MeV, W, kWh, Pa, bar, atm, psi, torr, Hz, C, V, "
        "ohm, F, H, T, L, mL, ft, in, mi, mph, lb, au, ly, pc, deg, rad, cal) and constants (c, h, hbar, "
        "e_charge, G, k_B, N_A, m_e, m_p, m_n, amu, epsilon_0, mu_0, sigma, R, g, a_0, alpha, pi, e). "
        "'e' is Euler's number; 'h' alone is Planck's constant but 'km/h' or '3 h' is the hour. "
        "Put the wanted unit in `to` (or end the expression with 'in nm' / 'to m/s'). Examples: "
        "'convert 100 km/h to m/s' → expression='100 km/h' to='m/s'; 'de Broglie wavelength of an "
        "electron at 100 eV' → expression='h / sqrt(2 * m_e * 100 eV)' to='nm'; 'sin of 30 degrees' → "
        "'sin(30 deg)'. Use parentheses for compound denominators: 'J/(kg K)'. "
        "action=constant name=... gives a constant's value, unit and meaning. Read the result's number "
        "and unit back exactly; do not re-round it into something else. For money and spending use "
        "money_tracker, and for times and dates use the reminder/time tools — this is for numbers."
    ),
    "brief": "Exact calculator with units and physical constants — use it for any arithmetic or "
             "unit conversion instead of mental maths (expression, to, action=constant).",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "calculate (default) | convert | constant | list_constants"},
            "expression": {"type": "STRING",
                           "description": "The maths, e.g. 'h / sqrt(2 * m_e * 100 eV)' or '100 km/h'. "
                                          "May end with 'in <unit>' or 'to <unit>'."},
            "to": {"type": "STRING", "description": "Unit to give the answer in, e.g. 'nm', 'km/s', 'eV', 'degC'"},
            "name": {"type": "STRING", "description": "For action=constant: the constant, e.g. 'k_B', "
                                                      "'electron mass', 'speed of light'"},
            "sig_figs": {"type": "INTEGER", "description": "Significant figures in the answer (default 6)"},
        },
        "required": [],
    },
}

# ─────────────────────────────────────────────────────────────────────────────
#  Dimensions and quantities
# ─────────────────────────────────────────────────────────────────────────────
BASE = ("m", "kg", "s", "A", "K", "mol", "cd")
_N = len(BASE)
ZERO = (Fraction(0),) * _N


def _dim(**exps) -> tuple:
    return tuple(Fraction(exps.get(b, 0)) for b in BASE)


class CalcError(Exception):
    """A problem with what the user asked, worded for them."""


class Q:
    __slots__ = ("v", "d")

    def __init__(self, v: float, d: tuple = ZERO):
        self.v = float(v)
        self.d = d

    @property
    def dimensionless(self) -> bool:
        return all(x == 0 for x in self.d)

    def __mul__(self, o: "Q") -> "Q":
        return Q(_finite(self.v * o.v), tuple(a + b for a, b in zip(self.d, o.d)))

    def __truediv__(self, o: "Q") -> "Q":
        if o.v == 0:
            raise CalcError("division by zero")
        return Q(_finite(self.v / o.v), tuple(a - b for a, b in zip(self.d, o.d)))

    def add(self, o: "Q", sign: int) -> "Q":
        if self.d != o.d:
            raise CalcError(f"cannot add or subtract {_describe(self.d)} and {_describe(o.d)}")
        return Q(_finite(self.v + sign * o.v), self.d)

    def power(self, p: "Q") -> "Q":
        if not p.dimensionless:
            raise CalcError(f"an exponent must be a plain number, not {_describe(p.d)}")
        x = p.v
        if self.dimensionless:
            if self.v < 0 and not float(x).is_integer():
                raise CalcError("a negative number to a fractional power is not a real number")
            if self.v == 0 and x < 0:
                raise CalcError("division by zero")
            try:
                return Q(_finite(math.pow(self.v, x)))
            except OverflowError:
                raise CalcError("the result is too large") from None
        frac = Fraction(x).limit_denominator(12)
        if abs(float(frac) - x) > 1e-9:
            raise CalcError(f"cannot raise {_describe(self.d)} to the power {x:g}")
        if self.v < 0 and frac.denominator != 1:
            raise CalcError("a negative number to a fractional power is not a real number")
        if self.v == 0 and x < 0:
            raise CalcError("division by zero")
        try:
            val = math.pow(self.v, x)
        except OverflowError:
            raise CalcError("the result is too large") from None
        return Q(_finite(val), tuple(a * frac for a in self.d))


def _finite(x: float) -> float:
    if math.isnan(x):
        raise CalcError("the result is not a number")
    if math.isinf(x):
        raise CalcError("the result is too large")
    return x


# ─────────────────────────────────────────────────────────────────────────────
#  Units
# ─────────────────────────────────────────────────────────────────────────────
_E = 1.602176634e-19
_PLANCK = 6.62607015e-34
_AU = 149597870700.0

L_, M_, T_, I_, TH, N_, J_ = (_dim(m=1), _dim(kg=1), _dim(s=1), _dim(A=1), _dim(K=1), _dim(mol=1), _dim(cd=1))
D_FORCE = _dim(kg=1, m=1, s=-2)
D_ENERGY = _dim(kg=1, m=2, s=-2)
D_POWER = _dim(kg=1, m=2, s=-3)
D_PRESSURE = _dim(kg=1, m=-1, s=-2)
D_CHARGE = _dim(A=1, s=1)
D_VOLT = _dim(kg=1, m=2, s=-3, A=-1)

# name: (factor to SI, dimension, may take an SI prefix)
UNITS: dict[str, tuple[float, tuple, bool]] = {
    "m": (1.0, L_, True), "g": (1e-3, M_, True), "s": (1.0, T_, True), "A": (1.0, I_, True),
    "K": (1.0, TH, True), "mol": (1.0, N_, True), "cd": (1.0, J_, True),
    "N": (1.0, D_FORCE, True), "J": (1.0, D_ENERGY, True), "W": (1.0, D_POWER, True),
    "Pa": (1.0, D_PRESSURE, True), "Hz": (1.0, _dim(s=-1), True), "C": (1.0, D_CHARGE, True),
    "V": (1.0, D_VOLT, True), "ohm": (1.0, _dim(kg=1, m=2, s=-3, A=-2), True),
    "F": (1.0, _dim(kg=-1, m=-2, s=4, A=2), True), "H": (1.0, _dim(kg=1, m=2, s=-2, A=-2), True),
    "T": (1.0, _dim(kg=1, s=-2, A=-1), True), "Wb": (1.0, _dim(kg=1, m=2, s=-2, A=-1), True),
    "S": (1.0, _dim(kg=-1, m=-2, s=3, A=2), True),
    "eV": (_E, D_ENERGY, True), "Wh": (3600.0, D_ENERGY, True), "cal": (4.184, D_ENERGY, True),
    "L": (1e-3, _dim(m=3), True), "l": (1e-3, _dim(m=3), True), "bar": (1e5, D_PRESSURE, True),
    "min": (60.0, T_, False), "h": (3600.0, T_, False), "hr": (3600.0, T_, False),
    "day": (86400.0, T_, False), "week": (604800.0, T_, False), "yr": (31557600.0, T_, False),
    "year": (31557600.0, T_, False), "sec": (1.0, T_, False),
    "ft": (0.3048, L_, False), "in": (0.0254, L_, False), "inch": (0.0254, L_, False),
    "yd": (0.9144, L_, False), "mi": (1609.344, L_, False), "mile": (1609.344, L_, False),
    "mph": (0.44704, _dim(m=1, s=-1), False), "kph": (1 / 3.6, _dim(m=1, s=-1), False),
    "knot": (1852 / 3600, _dim(m=1, s=-1), False),
    "lb": (0.45359237, M_, False), "oz": (0.028349523125, M_, False), "tonne": (1000.0, M_, False),
    "lbf": (4.4482216152605, D_FORCE, False),
    "atm": (101325.0, D_PRESSURE, False), "psi": (6894.757293168361, D_PRESSURE, False),
    "torr": (101325.0 / 760, D_PRESSURE, False), "mmHg": (133.322387415, D_PRESSURE, False),
    "au": (_AU, L_, False), "AU": (_AU, L_, False), "ly": (9460730472580800.0, L_, False),
    "pc": (_AU * 648000 / math.pi, L_, True), "angstrom": (1e-10, L_, False), "Å": (1e-10, L_, False),
    "amu": (1.66053906660e-27, M_, False), "Da": (1.66053906660e-27, M_, True),
    "u": (1.66053906660e-27, M_, False),
    "degC": (1.0, TH, False), "degF": (5 / 9, TH, False),
    "rad": (1.0, ZERO, False), "deg": (math.pi / 180, ZERO, False), "sr": (1.0, ZERO, False),
    "percent": (0.01, ZERO, False), "hp": (745.69987158227022, D_POWER, False),
    "kWh": (3.6e6, D_ENERGY, False), "kcal": (4184.0, D_ENERGY, False),
}

PREFIXES = {"Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3,
            "h": 1e2, "da": 1e1, "d": 1e-1, "c": 1e-2, "m": 1e-3, "µ": 1e-6, "u": 1e-6, "n": 1e-9,
            "p": 1e-12, "f": 1e-15, "a": 1e-18, "z": 1e-21, "y": 1e-24}

_TEMP_ABS = {"degC": ("°C", 273.15, 1.0), "degF": ("°F", 459.67, 5 / 9), "K": ("K", 0.0, 1.0)}


def _unit(name: str) -> tuple[float, tuple] | None:
    if name in UNITS:
        f, d, _ = UNITS[name]
        return f, d
    for plen in (2, 1):
        pre, rest = name[:plen], name[plen:]
        if pre in PREFIXES and rest in UNITS and UNITS[rest][2]:
            f, d, _ = UNITS[rest]
            return PREFIXES[pre] * f, d
    return None


# ─────────────────────────────────────────────────────────────────────────────
#  Constants (CODATA 2018)
# ─────────────────────────────────────────────────────────────────────────────
# name: (value, dimension, display unit, description, exact, aliases)
CONSTANTS: dict[str, tuple] = {
    "c": (299792458.0, _dim(m=1, s=-1), "m/s", "speed of light in vacuum", True,
          ["speed of light", "light speed"]),
    "h": (_PLANCK, _dim(kg=1, m=2, s=-1), "J·s", "Planck constant", True, ["planck", "planck constant"]),
    "hbar": (_PLANCK / (2 * math.pi), _dim(kg=1, m=2, s=-1), "J·s", "reduced Planck constant (h/2π)", True,
             ["h bar", "reduced planck", "dirac constant"]),
    "e_charge": (_E, D_CHARGE, "C", "elementary charge", True,
                 ["q_e", "elementary charge", "electron charge", "charge of electron"]),
    "G": (6.67430e-11, _dim(m=3, kg=-1, s=-2), "N·m^2/kg^2", "Newtonian constant of gravitation", False,
          ["gravitational constant", "newton constant", "big g"]),
    "k_B": (1.380649e-23, _dim(kg=1, m=2, s=-2, K=-1), "J/K", "Boltzmann constant", True,
            ["k", "kb", "boltzmann", "boltzmann constant"]),
    "N_A": (6.02214076e23, _dim(mol=-1), "1/mol", "Avogadro constant", True,
            ["na", "avogadro", "avogadro number", "avogadro constant"]),
    "m_e": (9.1093837015e-31, M_, "kg", "electron mass", False, ["electron mass", "mass of electron", "me"]),
    "m_p": (1.67262192369e-27, M_, "kg", "proton mass", False, ["proton mass", "mass of proton", "mp"]),
    "m_n": (1.67492749804e-27, M_, "kg", "neutron mass", False, ["neutron mass", "mass of neutron", "mn"]),
    "amu": (1.66053906660e-27, M_, "kg", "atomic mass constant (unified atomic mass unit, dalton)", False,
            ["m_u", "atomic mass unit", "dalton"]),
    "epsilon_0": (8.8541878128e-12, _dim(kg=-1, m=-3, s=4, A=2), "F/m", "vacuum electric permittivity", False,
                  ["eps0", "epsilon0", "permittivity", "vacuum permittivity", "electric constant"]),
    "mu_0": (1.25663706212e-6, _dim(kg=1, m=1, s=-2, A=-2), "N/A^2", "vacuum magnetic permeability", False,
             ["mu0", "permeability", "vacuum permeability", "magnetic constant"]),
    "sigma": (5.670374419e-8, _dim(kg=1, s=-3, K=-4), "W/(m^2·K^4)", "Stefan-Boltzmann constant", True,
              ["stefan boltzmann", "stefan-boltzmann constant"]),
    "R": (8.314462618, _dim(kg=1, m=2, s=-2, K=-1, mol=-1), "J/(mol·K)", "molar gas constant", True,
          ["gas constant", "ideal gas constant", "universal gas constant"]),
    "g": (9.80665, _dim(m=1, s=-2), "m/s^2", "standard acceleration of gravity", True,
          ["g0", "g_n", "standard gravity", "gravity", "acceleration due to gravity"]),
    "a_0": (5.29177210903e-11, L_, "m", "Bohr radius", False, ["a0", "bohr radius"]),
    "alpha": (7.2973525693e-3, ZERO, "", "fine-structure constant (about 1/137.036)", False,
              ["fine structure", "fine-structure constant"]),
    "F_const": (96485.33212, _dim(A=1, s=1, mol=-1), "C/mol", "Faraday constant", True,
                ["faraday", "faraday constant"]),
    "R_inf": (10973731.568160, _dim(m=-1), "1/m", "Rydberg constant", False, ["rydberg", "rydberg constant"]),
    "pi": (math.pi, ZERO, "", "pi", True, ["π"]),
    "e": (math.e, ZERO, "", "Euler's number", True, ["euler", "euler's number"]),
}
_CONST_ALIAS = {"q_e": "e_charge", "e0": "e_charge", "π": "pi", "m_u": "amu", "k_b": "k_B", "kB": "k_B",
                "NA": "N_A", "eps_0": "epsilon_0", "eps0": "epsilon_0", "mu0": "mu_0", "a0": "a_0", "g0": "g",
                "g_n": "g", "tau": None}

_FUNCS = {"sqrt", "cbrt", "exp", "ln", "log", "log10", "log2", "sin", "cos", "tan", "asin", "acos", "atan",
          "atan2", "sinh", "cosh", "tanh", "abs", "hypot", "min", "max", "floor", "ceil", "round"}
_AMBIGUOUS = {"h": "Planck constant", "g": "standard gravity"}
_AMBIG_UNIT = {"h": "hour", "g": "gram"}

# ─────────────────────────────────────────────────────────────────────────────
#  Tokenizer
# ─────────────────────────────────────────────────────────────────────────────
_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_NUM = re.compile(r"(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
_IDENT_START = re.compile(r"[A-Za-z_µμΩΩÅπ]")
_IDENT_CHAR = re.compile(r"[A-Za-z0-9_µμΩΩÅ]")


def _normalise(text: str) -> str:
    t = str(text or "")
    for a, b in (("×", "*"), ("·", "*"), ("⋅", "*"), ("−", "-"), ("–", "-"), ("÷", "/"), ("√", "sqrt"),
                 ("μ", "µ"), ("Ω", "ohm"), ("Ω", "ohm"), ("°C", "degC"), ("°F", "degF"), ("°", " deg"),
                 ("**", "^")):
        t = t.replace(a, b)
    # superscript powers: m² → m^2, s⁻¹ → s^-1
    t = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+", lambda m: "^" + m.group(0).translate(_SUPER), t)
    t = re.sub(r"(\d),(\d{3})(?!\d)", r"\1\2", t)    # 1,000,000 → 1000000 (one group at a time)
    t = re.sub(r"(\d),(\d{3})(?!\d)", r"\1\2", t)
    t = re.sub(r"(\d)\s*%", r"\1 percent", t)
    return t


def _tokenize(text: str) -> list[tuple[str, object]]:
    toks: list[tuple[str, object]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        m = _NUM.match(text, i)
        if m and (ch.isdigit() or ch == "."):
            toks.append(("num", float(m.group(0))))
            i = m.end()
            continue
        if _IDENT_START.match(ch):
            j = i + 1
            while j < n and _IDENT_CHAR.match(text[j]):
                j += 1
            toks.append(("id", text[i:j]))
            i = j
            continue
        if ch in "+-*/^(),!":
            toks.append(("op", ch))
            i += 1
            continue
        raise CalcError(f"I can't read the character {ch!r} in that expression")
    return toks


# ─────────────────────────────────────────────────────────────────────────────
#  Parser
# ─────────────────────────────────────────────────────────────────────────────
class _Parser:
    MAX_DEPTH = 60

    def __init__(self, toks: list):
        self.t = toks
        self.i = 0
        self.depth = 0
        self.no_units = 0
        self.assumed: list[str] = []

    def peek(self, k: int = 0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else ("end", None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def expect(self, op: str):
        tok = self.take()
        if tok != ("op", op):
            raise CalcError(f"expected '{op}'" + (f" but found '{tok[1]}'" if tok[0] != "end" else " at the end"))

    def parse(self) -> Q:
        if not self.t:
            raise CalcError("there is nothing to calculate")
        q = self.expr()
        if self.peek()[0] != "end":
            raise CalcError(f"I don't understand '{self.peek()[1]}' there")
        return q

    # expr: term (('+'|'-') term)*
    def expr(self) -> Q:
        self.depth += 1
        if self.depth > self.MAX_DEPTH:
            raise CalcError("that expression is nested too deeply")
        try:
            q = self.term()
            while self.peek() in (("op", "+"), ("op", "-")):
                sign = 1 if self.take()[1] == "+" else -1
                q = q.add(self.term(), sign)
            return q
        finally:
            self.depth -= 1

    def _starts_operand(self) -> bool:
        kind, val = self.peek()
        return kind in ("num", "id") or (kind, val) == ("op", "(")

    # term: unary (('*'|'/') unary | <juxtaposition> unary)*
    def term(self) -> Q:
        q = self.unary()
        while True:
            tok = self.peek()
            if tok in (("op", "*"), ("op", "/")):
                self.take()
                rhs = self.unary()
                q = q * rhs if tok[1] == "*" else q / rhs
            elif self._starts_operand():
                q = q * self.unary()
            else:
                return q

    def unary(self) -> Q:
        tok = self.peek()
        if tok == ("op", "-"):
            self.take()
            q = self.unary()
            return Q(-q.v, q.d)
        if tok == ("op", "+"):
            self.take()
            return self.unary()
        return self.power()

    # power: postfix ('^' unary)?   — right-associative through unary
    def power(self) -> Q:
        base = self.postfix()
        if self.peek() == ("op", "^"):
            self.take()
            self.no_units += 1
            try:
                exp = self.unary()
            finally:
                self.no_units -= 1
            return base.power(exp)
        return base

    def postfix(self) -> Q:
        q = self.group()
        while self.peek() == ("op", "!"):
            self.take()
            if not q.dimensionless or q.v < 0 or not float(q.v).is_integer() or q.v > 170:
                raise CalcError("factorial needs a whole number from 0 to 170")
            q = Q(float(math.factorial(int(q.v))))
        return q

    # ── a number or unit with the units written right after it ──
    def _is_unit_here(self, k: int = 0) -> bool:
        kind, name = self.peek(k)
        if kind != "id" or self.peek(k + 1) == ("op", "("):
            return False
        if name in _AMBIGUOUS:
            prev = self.t[self.i + k - 1] if self.i + k - 1 >= 0 else ("start", None)
            if prev[0] == "num" or (prev[0] == "id" and _unit(prev[1]) and prev[1] not in CONSTANTS):
                return True
            if prev == ("op", "/") and self.i + k - 2 >= 0:
                before = self.t[self.i + k - 2]
                return before[0] == "id" and before[1] not in CONSTANTS and _unit(before[1]) is not None
            return False
        if name in CONSTANTS or name in _CONST_ALIAS:
            return False
        return _unit(name) is not None

    def group(self) -> Q:
        kind, val = self.peek()
        if kind == "num":
            self.take()
            q = Q(val)
        elif kind == "id" and self._is_unit_here():
            q = self._unit_factor()
        else:
            return self.primary()
        if self.no_units:
            return q
        while self._is_unit_here():
            q = q * self._unit_factor()
        return q

    def _unit_factor(self) -> Q:
        name = self.take()[1]
        if name in _AMBIG_UNIT:
            self.assumed.append(f"{name}={_AMBIG_UNIT[name]}")
        f, d = _unit(name)
        q = Q(f, d)
        if self.peek() == ("op", "^"):
            self.take()
            self.no_units += 1
            try:
                exp = self.unary()
            finally:
                self.no_units -= 1
            q = q.power(exp)
        return q

    def primary(self) -> Q:
        kind, val = self.take()
        if kind == "num":
            return Q(val)
        if (kind, val) == ("op", "("):
            q = self.expr()
            self.expect(")")
            return q
        if kind == "id":
            if self.peek() == ("op", "(") and (val in _FUNCS or not (
                    val in CONSTANTS or val in _CONST_ALIAS or _unit(val))):
                if val not in _FUNCS:
                    raise CalcError(f"I don't know the function '{val}'")
                self.take()
                args = [self.expr()]
                while self.peek() == ("op", ","):
                    self.take()
                    args.append(self.expr())
                self.expect(")")
                return _call(val, args)
            name = _CONST_ALIAS.get(val, val) if val in _CONST_ALIAS else val
            if name == "tau":
                return Q(2 * math.pi)
            if name in CONSTANTS:
                if val in _AMBIGUOUS:
                    self.assumed.append(f"{val}={_AMBIGUOUS[val]}")
                if val == "e":
                    self.assumed.append("e=Euler's number (use e_charge for the elementary charge)")
                v, d = CONSTANTS[name][0], CONSTANTS[name][1]
                return Q(v, d)
            u = _unit(val)
            if u:
                return Q(*u)
            if val in _FUNCS:
                raise CalcError(f"'{val}' needs brackets, like {val}(x)")
            close = difflib.get_close_matches(val, list(CONSTANTS) + list(UNITS), n=1, cutoff=0.75)
            hint = f" — did you mean '{close[0]}'?" if close else ""
            raise CalcError(f"I don't know the name '{val}'{hint}")
        if kind == "end":
            raise CalcError("the expression ends too early")
        raise CalcError(f"I didn't expect '{val}' there")


def _plain(q: Q, fn: str) -> float:
    if not q.dimensionless:
        raise CalcError(f"{fn}() needs a plain number, not {_describe(q.d)}")
    return q.v


def _call(fn: str, args: list[Q]) -> Q:
    one = {"sqrt", "cbrt", "exp", "ln", "log10", "log2", "sin", "cos", "tan", "asin", "acos", "atan",
           "sinh", "cosh", "tanh", "abs", "floor", "ceil"}
    if fn in one and len(args) != 1:
        raise CalcError(f"{fn}() takes one value")
    a = args[0]
    try:
        if fn == "sqrt":
            if a.v < 0:
                raise CalcError("the square root of a negative number is not a real number")
            return a.power(Q(0.5))
        if fn == "cbrt":
            root = Q(abs(a.v), a.d).power(Q(1 / 3))
            return Q(math.copysign(root.v, a.v), root.d)
        if fn == "abs":
            return Q(abs(a.v), a.d)
        if fn in ("floor", "ceil"):
            return Q(float(getattr(math, fn)(a.v)), a.d)
        if fn == "round":
            nd = int(_plain(args[1], fn)) if len(args) > 1 else 0
            return Q(round(a.v, nd), a.d)
        if fn in ("min", "max"):
            for b in args[1:]:
                if b.d != a.d:
                    raise CalcError(f"{fn}() needs values of the same kind")
            pick = (min if fn == "min" else max)(args, key=lambda q: q.v)
            return Q(pick.v, pick.d)
        if fn == "hypot":
            for b in args[1:]:
                if b.d != a.d:
                    raise CalcError("hypot() needs values of the same kind")
            return Q(math.hypot(*[q.v for q in args]), a.d)
        if fn == "atan2":
            if len(args) != 2 or args[0].d != args[1].d:
                raise CalcError("atan2(y, x) needs two values of the same kind")
            return Q(math.atan2(args[0].v, args[1].v))
        if fn == "log":
            x = _plain(a, fn)
            if x <= 0:
                raise CalcError("log() needs a positive number")
            if len(args) == 2:
                base = _plain(args[1], fn)
                if base <= 0 or base == 1:
                    raise CalcError("log(x, base) needs a positive base other than 1")
                return Q(math.log(x) / math.log(base))
            return Q(math.log10(x))
        x = _plain(a, fn)
        if fn in ("ln", "log10", "log2") and x <= 0:
            raise CalcError(f"{fn}() needs a positive number")
        if fn in ("asin", "acos") and not -1 <= x <= 1:
            raise CalcError(f"{fn}() needs a value between -1 and 1")
        f = {"ln": math.log, "exp": math.exp}.get(fn) or getattr(math, fn)
        return Q(_finite(f(x)))
    except OverflowError:
        raise CalcError("the result is too large") from None
    except ValueError as e:
        raise CalcError(f"{fn}() can't take that value ({e})") from None


# ─────────────────────────────────────────────────────────────────────────────
#  Output
# ─────────────────────────────────────────────────────────────────────────────
_NAMED = [("J", D_ENERGY), ("N", D_FORCE), ("W", D_POWER), ("Pa", D_PRESSURE), ("C", D_CHARGE),
          ("V", D_VOLT), ("ohm", UNITS["ohm"][1]), ("F", UNITS["F"][1]), ("H", UNITS["H"][1]),
          ("T", UNITS["T"][1]), ("Wb", UNITS["Wb"][1])]
_PREFERRED = {
    _dim(m=1, s=-1): "m/s", _dim(m=1, s=-2): "m/s^2", _dim(kg=1, m=1, s=-1): "kg·m/s",
    _dim(kg=1, s=-3, K=-4): "W/(m^2·K^4)", _dim(m=3, kg=-1, s=-2): "N·m^2/kg^2",
    _dim(kg=1, m=2, s=-2, K=-1, mol=-1): "J/(mol·K)", _dim(kg=1, m=2, s=-2, K=-1): "J/K",
    _dim(kg=1, m=2, s=-1): "J·s", _dim(kg=-1, m=-3, s=4, A=2): "F/m", _dim(kg=1, m=1, s=-2, A=-2): "N/A^2",
    _dim(kg=1, m=-3): "kg/m^3", _dim(kg=1, m=1, s=-3, A=-1): "V/m", _dim(s=-1): "1/s",
    _dim(m=2, s=-2, K=-1): "J/(kg·K)", _dim(kg=1, s=-3): "W/m^2", _dim(m=2): "m^2", _dim(m=3): "m^3",
    _dim(kg=1, m=2): "kg·m^2", _dim(kg=1, m=2, s=-2, mol=-1): "J/mol", _dim(m=2, s=-2): "J/kg",
    _dim(mol=-1): "1/mol", _dim(A=1, s=1, mol=-1): "C/mol",
}
_KIND = {
    ZERO: "a plain number", L_: "length", M_: "mass", T_: "time", I_: "current", TH: "temperature",
    N_: "amount of substance", J_: "luminous intensity", _dim(m=1, s=-1): "velocity",
    _dim(m=1, s=-2): "acceleration", D_FORCE: "force", D_ENERGY: "energy", D_POWER: "power",
    D_PRESSURE: "pressure", D_CHARGE: "charge", D_VOLT: "voltage", _dim(s=-1): "frequency",
    _dim(m=2): "area", _dim(m=3): "volume", _dim(kg=1, m=1, s=-1): "momentum",
    _dim(kg=1, m=-3): "density", _dim(kg=1, m=2, s=-1): "action (energy × time)",
}


def _pow_str(sym: str, e: Fraction) -> str:
    if e == 1:
        return sym
    return f"{sym}^{e}" if e.denominator == 1 else f"{sym}^({e})"


def _base_str(d: tuple) -> str:
    num = [_pow_str(b, e) for b, e in zip(BASE, d) if e > 0]
    den = [_pow_str(b, -e) for b, e in zip(BASE, d) if e < 0]
    top = "·".join(num) or "1"
    if not den:
        return top if num else ""
    bottom = den[0] if len(den) == 1 else "(" + "·".join(den) + ")"
    return f"{top}/{bottom}"


def _si_unit(d: tuple) -> str:
    if all(x == 0 for x in d):
        return ""
    for sym, nd in _NAMED:
        if nd == d:
            return sym
    if d in _PREFERRED:
        return _PREFERRED[d]
    best, score = _base_str(d), sum(abs(x) for x in d)
    for sym, nd in _NAMED:
        for sign in (1, -1):
            resid = tuple(a - sign * b for a, b in zip(d, nd))
            s = sum(abs(x) for x in resid) + 2
            if s < score:
                rs = _base_str(resid)
                if sign == 1:
                    if not rs:
                        cand = sym
                    elif rs.startswith("1/"):
                        cand = sym + rs[1:]
                    elif "/" in rs:
                        top, bot = rs.split("/", 1)
                        cand = f"{sym}·{top}/{bot}"
                    else:
                        cand = f"{sym}·{rs}"
                else:
                    if rs.startswith("1/") or not rs:
                        continue
                    cand = f"{rs.split('/')[0]}/{sym}" if "/" not in rs else None
                    if cand is None:
                        continue
                best, score = cand, s
    return best


def _describe(d: tuple) -> str:
    kind = _KIND.get(d)
    unit = _si_unit(d)
    if kind and unit:
        return f"{kind} ({unit})"
    return kind or unit or "a plain number"


def _fmt(x: float, sig: int) -> str:
    if x == 0:
        return "0"
    s = f"{x:.{sig}g}"
    if "e" in s:
        mant, ex = s.split("e")
        return f"{mant}e{int(ex)}"
    return s


# ─────────────────────────────────────────────────────────────────────────────
#  The calculation
# ─────────────────────────────────────────────────────────────────────────────
_TEMP_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(degC|degF|K)\s*$")
_MAX_LEN = 600


def _split_target(expr: str) -> tuple[str, str]:
    """'100 km/h to m/s' → ('100 km/h', 'm/s'). ' to ' wins over ' in ' (inch)."""
    e = re.sub(r"^\s*(convert|calculate|compute|evaluate|what is|what's)\s+", "", expr, flags=re.I).strip()
    e = e.rstrip("?= ").strip()
    for sep in ("->", "→", " to ", " into ", " as "):
        idx = e.rfind(sep)
        if idx > 0 and e[:idx].count("(") == e[:idx].count(")"):
            return e[:idx].strip(), e[idx + len(sep):].strip()
    idx = e.rfind(" in ")
    if idx > 0 and e[:idx].count("(") == e[:idx].count(")") and e[idx + 4:].strip():
        return e[:idx].strip(), e[idx + 4:].strip()
    return e, ""


def _eval(text: str) -> tuple[Q, list[str]]:
    p = _Parser(_tokenize(text))
    try:
        q = p.parse()
    except RecursionError:
        raise CalcError("that expression is nested too deeply") from None
    return q, p.assumed


def _eval_unit(text: str) -> tuple[Q, list[str]]:
    """A target unit. A lone 'h' or 'g' there means hour or gram."""
    t = text.strip()
    if t in _AMBIG_UNIT:
        return Q(*_unit(t)), []
    return _eval(t)


def calculate(expression: str, to: str = "", sig: int = 6) -> dict:
    """The whole job, as facts. Raises CalcError for anything the user should hear about."""
    raw = str(expression or "").strip()
    if len(raw) > _MAX_LEN:
        raise CalcError("that expression is too long")
    src, tgt = _split_target(_normalise(raw))
    target = _normalise(to).strip() if to else tgt
    if not src:
        raise CalcError("there is nothing to calculate")
    sig = max(1, min(int(sig or 6), 15))

    temp = _TEMP_RE.match(src)
    if temp:                                   # a plain temperature: absolute, with offsets
        unit = temp.group(2)
        _, off, scale = _TEMP_ABS[unit]
        q, assumed = Q((float(temp.group(1)) + off) * scale, TH), []
        if q.v < -1e-9:
            raise CalcError("that is below absolute zero")
    else:
        q, assumed = _eval(src)

    facts: dict = {"expression": raw}
    if target:
        tname = target.strip()
        if tname in _TEMP_ABS and q.d == TH:
            label, off, scale = _TEMP_ABS[tname]
            val, unit_label = q.v / scale - off, label
        else:
            tq, more = _eval_unit(target)
            assumed += more
            if tq.d != q.d:
                raise CalcError(f"cannot convert {_describe(q.d)} to {target} ({_describe(tq.d)})")
            val, unit_label = q.v / tq.v, target
        facts.update(result=f"{_fmt(val, sig)} {unit_label}".strip(), value=_fmt(val, sig), unit=unit_label)
        si = _si_unit(q.d)
        si_text = f"{_fmt(q.v, sig)} {si}".strip()
        if si_text != facts["result"]:
            facts["si"] = si_text
    else:
        si = _si_unit(q.d)
        facts.update(result=f"{_fmt(q.v, sig)} {si}".strip(), value=_fmt(q.v, sig), unit=si or "none")
    full = _fmt(val if target else q.v, 12)
    if full != facts["value"]:
        facts["full_precision"] = full
    if assumed:
        facts["assumed"] = "; ".join(dict.fromkeys(assumed))
    return facts


def find_constant(name: str) -> str | None:
    n = str(name or "").strip()
    if not n:
        return None
    if n in CONSTANTS:
        return n
    if n in _CONST_ALIAS and _CONST_ALIAS[n]:
        return _CONST_ALIAS[n]
    low = n.lower().replace("constant", "").strip(" -_")
    table = {}
    for key, entry in CONSTANTS.items():
        for alias in [key, entry[3], *entry[5]]:
            table[alias.lower().replace("constant", "").strip(" -_")] = key
    if low in table:
        return table[low]
    close = difflib.get_close_matches(low, list(table), n=1, cutoff=0.7)
    return table[close[0]] if close else None


# ─────────────────────────────────────────────────────────────────────────────
#  Tool entry point
# ─────────────────────────────────────────────────────────────────────────────
def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower() or ("constant" if p.get("name") and not
                                                           p.get("expression") else "calculate")
    try:
        if action in ("list_constants", "constants", "list"):
            names = ", ".join(f"{k} ({v[3]})" for k, v in CONSTANTS.items())
            return outcome.done("list constants", constants=names, source="CODATA 2018")

        if action == "constant":
            key = find_constant(p.get("name") or p.get("expression"))
            if not key:
                return outcome.failed("constant", f"I don't have a constant called {p.get('name')!r}",
                                      known=", ".join(CONSTANTS))
            v, _, unit, desc, exact, _ = CONSTANTS[key]
            sig = int(p.get("sig_figs") or 10)
            _log(player, f"{desc}: {key} = {_fmt(v, sig)} {unit}")
            return outcome.done("constant", name=key, description=desc, value=_fmt(v, max(1, min(sig, 15))),
                                unit=unit or "none", exact="exact by SI definition" if exact else "measured",
                                source="CODATA 2018", use_in_expressions_as=key)

        expression = str(p.get("expression") or "").strip()
        if not expression:
            return outcome.failed("calculate", "no expression was given")
        try:
            sig = int(p.get("sig_figs") or 6)
        except (TypeError, ValueError):
            sig = 6
        facts = calculate(expression, str(p.get("to") or ""), sig)
        _log(player, f"{expression} = {facts['result']}")
        return outcome.done("calculate", **facts)
    except CalcError as e:
        return outcome.failed("calculate", str(e), expression=str(p.get("expression") or "")[:120] or None)
    except Exception as e:                       # a bug here must still not raise into the session
        return outcome.failed("calculate", f"the calculator hit an internal error ({type(e).__name__}: {e})",
                              expression=str(p.get("expression") or "")[:120] or None)
