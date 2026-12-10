"""
plugins/physics_calc.py — a calculator that understands units and error bars.

    "What's (9.81 ± 0.02 m/s^2) times (1.20 ± 0.01 s) squared over 2?"
    "Energy of a 532 nanometre photon in electronvolts"   -> h c / (532 nm) in eV
    "Convert 65 mph to metres per second"
    "Escape velocity of Earth"                            -> sqrt(2 G M_earth / R_earth)

The model turns the request into an expression; plugins/_units.py does every
bit of the arithmetic, the unit bookkeeping and the error propagation, so the
answer is exact rather than recalled. A mismatch ("add metres to seconds") is
reported instead of silently producing a number.
"""
from __future__ import annotations

from plugins import _units

PLUGIN = {
    "name": "physics_calc",
    "description": (
        "Exact calculator with units, physical constants and uncertainty propagation. Use for ANY "
        "arithmetic, unit conversion or physics formula, rather than computing in your head. Write "
        "'expression' with * / ^ and brackets; implicit multiplication works ('2 kg', 'h c'). "
        "Uncertainties: '9.81 ± 0.02' or '9.81 +/- 0.02'. Put the wanted unit in 'unit' or end the "
        "expression with 'in <unit>'. Units: SI with prefixes (nm, kPa, MeV, uF, kWh...), min, hr, "
        "day, yr, inch, ft, mi, lb, oz, mph, atm, psi, bar, torr, eV, cal, deg, rad, au, ly, pc, "
        "degC/degF (lone temperature conversions only). Constants: c, h, hbar, kB, e (elementary "
        "charge), NA, R, G, g0, me, mp, mn, eps0, mu0, sigma_SB, a0, alpha, M_sun, M_earth, R_earth, "
        "pi. Note: 'g' is grams (use g0 for gravity) and 'h' is Planck's constant (use hr for hours). "
        "Functions: sqrt exp ln log sin cos tan asin acos atan sinh cosh tanh abs. For data files "
        "use data_lab instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "expression": {"type": "STRING", "description": "e.g. '(2.0 ± 0.1 m) / (0.45 ± 0.02 s)' or 'h c / (532 nm)'"},
            "unit": {"type": "STRING", "description": "Optional unit for the answer, e.g. 'eV', 'km/hr', 'kN'"},
        },
        "required": ["expression"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    expr = str((parameters or {}).get("expression") or "").strip()
    unit = str((parameters or {}).get("unit") or "").strip()
    if not expr:
        return "Sir, what should I calculate?"
    try:
        r = _units.evaluate(expr, unit)
    except _units.UnitError as e:
        return f"Sir, I can't evaluate that: {e}."
    except RecursionError:
        return "Sir, that expression is nested too deeply."
    except Exception as e:
        return f"Sir, the calculator hit an error: {e}"
    text = r["text"]
    if r.get("relative"):
        text += f"  ({r['relative'] * 100:.2g}% relative uncertainty)"
    if player is not None:
        try:
            player.write_log(f"JARVIS: {expr}{' in ' + unit if unit else ''} = {text}")
            player.show_content("CALC", f"{expr}{' in ' + unit if unit else ''}\n\n= {text}")
        except Exception:
            pass
    return text
