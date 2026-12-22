"""
plugins/chem_calc.py — chemistry sums for the lab bench.

    "Molar mass of calcium hydroxide"                action=molar_mass formula=Ca(OH)2
    "Balance propane burning"                        action=balance equation="C3H8 + O2 -> CO2 + H2O"
    "How much NaCl for 500 ml of 0.15 molar?"        action=solution formula=NaCl molarity="0.15 M" volume="500 mL"
    "Dilute 12 molar HCl to 1 molar, 250 ml"         action=dilute c1="12 M" c2="1 M" v2="250 mL"
    "10 g of propane, how much CO2?"                 action=yield equation=... have="10 g C3H8" want=CO2
    "pH of 0.1 molar acetic acid, pKa 4.76"          action=ph conc="0.1 M" pka=4.76

The model supplies formulas; plugins/_chem.py does the counting and plugins/_units.py the units.
"""
from __future__ import annotations

import math
import re

from plugins import _chem, _units

_S = {"type": "STRING"}
PLUGIN = {
    "name": "chem_calc",
    "description": (
        "Chemistry calculator; use it instead of working it out yourself. molar_mass: formula (mass and composition "
        "by element). balance: equation 'A + B -> C'. solution: mass of `formula` for a `molarity` and `volume` "
        "(optional purity %). dilute: three of c1, v1, c2, v2. yield: `equation`, `have` = amounts of reactants such "
        "as '10 g C3H8, 20 g O2', `want` = product; finds the limiting reactant. ph: `conc` with `pka` (weak acid), "
        "`pkb` (weak base), or kind strong_acid / strong_base; add `salt_conc` for a buffer. Amounts carry units: "
        "'0.15 M', '250 mL', '10 g', '2 mol'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["molar_mass", "balance", "solution", "dilute", "yield", "ph"]},
            "formula": _S, "equation": _S, "molarity": _S, "volume": _S,
            "purity": {"type": "NUMBER", "description": "Percent, default 100"},
            "c1": _S, "v1": _S, "c2": _S, "v2": _S, "have": _S, "want": _S, "conc": _S, "salt_conc": _S,
            "pka": {"type": "NUMBER"}, "pkb": {"type": "NUMBER"},
            "kind": {"type": "STRING", "enum": ["strong_acid", "strong_base"]},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Molar mass, balancing, solutions, dilutions, yields, pH.",
}

_VOLUME, _CONC = _units.parse("1 L").d, _units.parse("1 M").d


def _qty(p: dict, key: str, dim, what: str) -> float:
    """In SI: m^3 for volumes, mol/m^3 for concentrations."""
    t = str(p.get(key) or "").strip()
    if not t:
        raise ValueError(f"I need {what}")
    t = re.sub(r"\bml\b", "mL", t)
    t = re.sub(r"(?<=\d)\s*(?:molar)\b", " M", t, flags=re.I)
    q = _units.parse(t)
    if any(abs(a - b) > 1e-9 for a, b in zip(q.d, dim)):
        raise ValueError(f"{what} needs a unit like {'250 mL' if dim == _VOLUME else '0.1 M'}, not '{t}'")
    if q.v <= 0:
        raise ValueError(f"{what} must be more than zero")
    return q.v


def _num(x: float) -> str:
    return _units.fmt_num(x, 4)


def _grams(g: float) -> str:
    return f"{_num(g * 1000)} mg" if g < 0.1 else f"{_num(g / 1000)} kg" if g >= 1e4 else f"{_num(g)} g"


def _litres(m3: float) -> str:
    l = m3 * 1000
    return f"{_num(l)} L" if l >= 1 else f"{_num(l * 1000)} mL" if l >= 1e-3 else f"{_num(l * 1e6)} µL"


def _conc(c: float) -> str:
    m = c / 1000
    return f"{_num(m)} M" if m >= 0.1 else f"{_num(m * 1000)} mM" if m >= 1e-4 else f"{_num(m * 1e6)} µM"


def molar_mass(p):
    f = str(p.get("formula") or "")
    atoms, total = _chem.parse(f), _chem.molar_mass(f)
    share = sorted(((el, 100 * _chem.MASS[el] * n / total) for el, n in atoms.items() if el != "+"),
                   key=lambda t: -t[1])
    return f"{f}: {total:.2f} g/mol. By mass: " + ", ".join(f"{el} {s:.1f}%" for el, s in share)


def balance(p):
    return _chem.write(_chem.balance(str(p.get("equation") or "")))


def solution(p):
    c, v = _qty(p, "molarity", _CONC, "the molarity"), _qty(p, "volume", _VOLUME, "the volume")
    purity = float(p.get("purity") or 100)
    if not 0 < purity <= 100:
        raise ValueError("the purity must be between 0 and 100 percent")
    f = str(p.get("formula") or "")
    mm = _chem.molar_mass(f)
    return (f"Weigh {_grams(c * v * mm / (purity / 100))} of {f} ({mm:.2f} g/mol"
            f"{f', {purity:g}% pure' if purity < 100 else ''}), dissolve it, then top up to {_litres(v)} for {_conc(c)}")


def dilute(p):
    have = {k: str(p.get(k) or "").strip() for k in ("c1", "v1", "c2", "v2")}
    gone = [k for k, t in have.items() if not t]
    if len(gone) != 1:
        raise ValueError("give three of: stock concentration c1, stock volume v1, final concentration c2, final volume v2")
    names = {"c1": "the stock concentration", "v1": "the stock volume", "c2": "the final concentration",
             "v2": "the final volume"}
    q = {k: _qty(p, k, _CONC if k[0] == "c" else _VOLUME, names[k]) for k in have if k != gone[0]}
    k = gone[0]
    q[k] = {"c1": lambda: q["c2"] * q["v2"] / q["v1"], "v1": lambda: q["c2"] * q["v2"] / q["c1"],
            "c2": lambda: q["c1"] * q["v1"] / q["v2"], "v2": lambda: q["c1"] * q["v1"] / q["c2"]}[k]()
    if q["v1"] > q["v2"] * (1 + 1e-9):
        raise ValueError("the final solution would be stronger than the stock, and diluting can't do that")
    return (f"Take {_litres(q['v1'])} of the {_conc(q['c1'])} stock and make it up to {_litres(q['v2'])}: "
            f"{_conc(q['c2'])}, a {_num(q['v2'] / q['v1'])}-fold dilution")


def _amount(text: str) -> tuple[float, str]:
    """'10 g C3H8' -> (moles, 'C3H8')."""
    m = re.fullmatch(r"\s*([\d.]+(?:[eE][-+]?\d+)?)\s*(kg|g|mg|ug|µg|mol|mmol|umol|µmol)\s+(?:of\s+)?(\S.*?)\s*", text)
    if not m:
        raise ValueError(f"write an amount like '10 g C3H8', not '{text.strip()}'")
    n, u, f = float(m[1]), m[2], m[3]
    scale = {"k": 1e3, "m": 1e-3, "u": 1e-6, "µ": 1e-6}.get(u[0] if u not in ("mol", "g") else "", 1.0)
    return (n * scale if u.endswith("mol") else n * scale / _chem.molar_mass(f)), f


def yields(p):
    left, right = _chem.balance(str(p.get("equation") or ""))
    key = lambda f: tuple(sorted(_chem.parse(f).items()))            # noqa: E731
    coef = {key(f): n for n, f in left}
    prod = {key(f): (n, f) for n, f in right}
    want = str(p.get("want") or "").strip() or right[0][1]
    if key(want) not in prod:
        raise ValueError(f"{want} is not a product of that reaction")
    runs = []
    for part in re.split(r"[,;]| and ", str(p.get("have") or "")):
        if part.strip():
            mol, f = _amount(part)
            if key(f) not in coef:
                raise ValueError(f"{f} is not a reactant of that reaction")
            runs.append((mol / coef[key(f)], f, mol))
    if not runs:
        raise ValueError("tell me how much of a reactant you have")
    extent, limiting, _ = min(runs)
    n = extent * prod[key(want)][0]
    out = (f"{_chem.write((left, right))}. At most {_grams(n * _chem.molar_mass(want))} of {want} ({_num(n)} mol)")
    if len(runs) > 1:
        out += f"; {limiting} runs out first"
        left_over = [f"{_grams((m - extent * coef[key(f)]) * _chem.molar_mass(f))} of {f}" for e, f, m in runs
                     if e > extent * (1 + 1e-9)]
        if left_over:
            out += ", leaving " + " and ".join(left_over)
    return out


KW = 1e-14


def _solve_h(c: float, k: float | None) -> float:
    """[H+] (or [OH-] for a base) for a strong (k None) or weak acid of concentration c in mol/L,
    counting water's own ions, by bisection on the charge balance."""
    lo, hi = 1e-7, max(c, 1e-7) * 1.01 + 1e-7
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        ions = c if k is None else c * k / (k + mid)
        if mid - KW / mid - ions > 0:
            hi = mid
        else:
            lo = mid
    return math.sqrt(lo * hi)


def ph(p):
    c = _qty(p, "conc", _CONC, "the concentration") / 1000
    kind = str(p.get("kind") or "")
    pka, pkb = p.get("pka"), p.get("pkb")
    if p.get("salt_conc"):
        if pka is None:
            raise ValueError("a buffer needs the pKa")
        s = _qty(p, "salt_conc", _CONC, "the salt concentration") / 1000
        return f"pH {float(pka) + math.log10(s / c):.2f} for the buffer (Henderson-Hasselbalch, 25 °C)"
    if sum((pka is not None, pkb is not None, bool(kind))) != 1:
        raise ValueError("say whether it is strong_acid or strong_base, or give one pKa or pKb")
    base = kind == "strong_base" or pkb is not None
    k = None if kind else 10 ** -float(pkb if base else pka)
    x = -math.log10(_solve_h(c, k))
    out = f"pH {14 - x if base else x:.2f} at 25 °C"
    if k is not None:
        out += f", {100 * k / (k + 10 ** -x):.2g}% ionised"
    return out + (". At this strength the real value differs, because ions crowd each other" if c > 0.5 else "")


ACTIONS = {"molar_mass": molar_mass, "balance": balance, "solution": solution, "dilute": dilute, "yield": yields,
           "ph": ph}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    fn = ACTIONS.get(str(p.get("action") or "").strip().lower())
    if fn is None:
        return "I can do molar_mass, balance, solution, dilute, yield or ph. Which one?"
    try:
        text = fn(p) + "."
    except (ValueError, TypeError) as e:
        return f"I can't work that out: {e}."
    except Exception as e:
        return f"The chemistry calculator hit an error: {e}"
    if player is not None:
        try:
            player.show_content("CHEMISTRY", text)
        except Exception:
            pass
    return text
