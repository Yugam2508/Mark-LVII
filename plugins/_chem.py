"""
plugins/_chem.py — formulas, molar masses and equation balancing, for chem_calc.

    parse("Ca(OH)2")       -> {'Ca': 1, 'O': 2, 'H': 2}
    parse("CuSO4·5H2O")    -> hydrates; parse("SO4^2-") keeps the charge under '+'
    balance("C3H8 + O2 -> CO2 + H2O")

Atomic masses are the IUPAC abridged standard values in g/mol (for elements with no
stable isotope, the mass number of the longest-lived one).
"""
from __future__ import annotations

import re
from fractions import Fraction
from math import gcd

MASS = dict(zip(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr "
    "Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir "
    "Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm".split(),
    (1.008, 4.0026, 6.94, 9.0122, 10.81, 12.011, 14.007, 15.999, 18.998, 20.180, 22.990, 24.305, 26.982, 28.085,
     30.974, 32.06, 35.45, 39.95, 39.098, 40.078, 44.956, 47.867, 50.942, 51.996, 54.938, 55.845, 58.933, 58.693,
     63.546, 65.38, 69.723, 72.630, 74.922, 78.971, 79.904, 83.798, 85.468, 87.62, 88.906, 91.224, 92.906, 95.95,
     97, 101.07, 102.91, 106.42, 107.87, 112.41, 114.82, 118.71, 121.76, 127.60, 126.90, 131.29, 132.91, 137.33,
     138.91, 140.12, 140.91, 144.24, 145, 150.36, 151.96, 157.25, 158.93, 162.50, 164.93, 167.26, 168.93, 173.05,
     174.97, 178.49, 180.95, 183.84, 186.21, 190.23, 192.22, 195.08, 196.97, 200.59, 204.38, 207.2, 208.98, 209,
     210, 222, 223, 226, 227, 232.04, 231.04, 238.03, 237, 244, 243, 247)))

_SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "01234567890123456789+-")
NAMES = {
    "water": "H2O", "salt": "NaCl", "table salt": "NaCl", "sodium chloride": "NaCl", "sugar": "C12H22O11",
    "sucrose": "C12H22O11", "glucose": "C6H12O6", "ethanol": "C2H5OH", "methanol": "CH3OH", "acetone": "C3H6O",
    "isopropanol": "C3H8O", "ipa": "C3H8O", "ammonia": "NH3", "methane": "CH4", "propane": "C3H8",
    "carbon dioxide": "CO2", "sulfuric acid": "H2SO4", "sulphuric acid": "H2SO4", "hydrochloric acid": "HCl",
    "nitric acid": "HNO3", "acetic acid": "CH3COOH", "sodium hydroxide": "NaOH", "potassium hydroxide": "KOH",
    "baking soda": "NaHCO3", "hydrogen peroxide": "H2O2", "caffeine": "C8H10N4O2", "aspirin": "C9H8O4",
    "calcium carbonate": "CaCO3", "silica": "SiO2", "alumina": "Al2O3", "tris": "C4H11NO3",
}


def parse(formula: str) -> dict[str, int]:
    """Atoms in a formula. A charge, if any, is stored under '+' (negative for anions)."""
    f = (formula or "").strip()
    raw = NAMES.get(f.lower(), f)
    # A superscript is always a charge; a normal digit only after '^' or as a lone sign.
    raw = re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻])$", r"^\1", raw).translate(_SUB)
    raw = re.sub(r"\((?:s|l|g|aq)\)$", "", raw.replace(" ", ""))
    charge = 0
    m = re.search(r"\^\{?(\d*)([+-])\}?$|\^\{?([+-])(\d+)\}?$|(?<=[A-Za-z0-9)\]])([+-])$", raw)
    if m:
        sign = m[2] or m[3] or m[5]
        charge = int(m[1] or m[4] or 1) * (1 if sign == "+" else -1)
        raw = raw[:m.start()]
    total: dict[str, int] = {}
    if not raw:
        raise ValueError("there is no formula")
    for piece in re.split(r"[·•*.]", raw):
        m = re.match(r"(\d*)(.+)$", piece)
        if not m:
            raise ValueError(f"I can't read the formula '{formula}'")
        for el, n in _group(m[2], formula).items():
            total[el] = total.get(el, 0) + n * int(m[1] or 1)
    if charge:
        total["+"] = charge
    return total


def _group(s: str, whole: str) -> dict[str, int]:
    stack: list[dict[str, int]] = [{}]
    i = 0
    while i < len(s):
        if s[i] in "([":
            stack.append({})
            i += 1
            continue
        if s[i] in ")]":
            m = re.match(r"\d+", s[i + 1:])
            n = int(m[0]) if m else 1
            if len(stack) == 1:
                raise ValueError(f"the brackets don't match in '{whole}'")
            for el, k in stack.pop().items():
                stack[-1][el] = stack[-1].get(el, 0) + k * n
            i += 1 + (len(m[0]) if m else 0)
            continue
        m = re.match(r"([A-Z][a-z]?)(\d*)", s[i:])
        if m and m[1] not in MASS and m[1][0] in MASS and len(m[1]) == 2:
            m = None
        if not m or m[1] not in MASS:
            raise ValueError(f"I don't know the element at '{s[i:i + 3]}' in '{whole}'")
        stack[-1][m[1]] = stack[-1].get(m[1], 0) + int(m[2] or 1)
        i += len(m[0])
    if len(stack) != 1:
        raise ValueError(f"the brackets don't match in '{whole}'")
    return stack[0]


def molar_mass(formula: str) -> float:
    return sum(MASS[el] * n for el, n in parse(formula).items() if el != "+")


def split_equation(text: str) -> tuple[list[str], list[str]]:
    sides = re.split(r"\s*(?:<?[-=]+>|→|⇌|=)\s*", (text or "").strip())
    if len(sides) != 2:
        raise ValueError("write it like 'H2 + O2 -> H2O'")
    # With spaces around it a '+' separates substances; one that touches a formula is a charge.
    out = []
    for s in sides:
        parts = re.split(r"\s+\+\s+", s) if re.search(r"\s\+\s", s) else s.split("+")
        out.append([re.sub(r"^\d+\s*(?=[A-Z(\[])", "", p.strip()) for p in parts if p.strip()])
    if not out[0] or not out[1]:
        raise ValueError("both sides need at least one substance")
    return out[0], out[1]


def balance(text: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Smallest whole-number coefficients, by exact elimination on the atom table."""
    left, right = split_equation(text)
    species = left + right
    comp = [parse(s) for s in species]
    elements = sorted({e for c in comp for e in c})
    rows = [[Fraction(c.get(e, 0) * (1 if i < len(left) else -1)) for i, c in enumerate(comp)] for e in elements]
    n, pivots, r = len(species), [], 0
    for col in range(n):
        hit = next((k for k in range(r, len(rows)) if rows[k][col]), None)
        if hit is None:
            continue
        rows[r], rows[hit] = rows[hit], rows[r]
        d = rows[r][col]
        rows[r] = [x / d for x in rows[r]]
        for k in range(len(rows)):
            if k != r and rows[k][col]:
                m = rows[k][col]
                rows[k] = [a - m * b for a, b in zip(rows[k], rows[r])]
        pivots.append(col)
        r += 1
    free = [c for c in range(n) if c not in pivots]
    if not free:
        raise ValueError("it can't be balanced: check that every element is on both sides")
    if len(free) > 1:
        raise ValueError("it has more than one balanced form, so it is really several reactions at once")
    sol = [Fraction(0)] * n
    sol[free[0]] = Fraction(1)
    for k, col in enumerate(pivots):
        sol[col] = -rows[k][free[0]]
    if any(x <= 0 for x in sol):
        raise ValueError("it can't be balanced with these substances on these sides")
    lcm = 1
    for x in sol:
        lcm = lcm * x.denominator // gcd(lcm, x.denominator)
    ints = [int(x * lcm) for x in sol]
    g = 0
    for x in ints:
        g = gcd(g, x)
    ints = [x // g for x in ints]
    return list(zip(ints, left)), list(zip(ints[len(left):], right))[:len(right)]


def write(sides) -> str:
    return " → ".join(" + ".join((f"{n} " if n > 1 else "") + s for n, s in side) for side in sides)
