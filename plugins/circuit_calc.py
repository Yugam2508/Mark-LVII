"""
plugins/circuit_calc.py — bench electronics: parts, dividers, filters and whole small circuits.

    "What resistor for a red LED on 5 volts?"            action=led supply=5 vf=2 current=20m
    "Divider from 12 to 3.3 volts with standard values"  action=divider vin=12 vout=3.3
    "Low-pass at 1 kHz with a 10k"                       action=filter r=10k f=1k
    "Resonance of 100 microhenry and 220 pF"             action=resonance l=100u c=220p
    "Closest standard value to 4.9k?"                    action=standard value=4.9k
    "Brown black orange gold?"                           action=colours value="brown black orange gold"
    "Solve: 5 V source, 1k to out, 2k to ground"         action=solve netlist="V1 in 0 5; R1 in out 1k; R2 out 0 2k"
    "Frequency response of that"                         action=sweep netlist=... output=out f_min=10 f_max=1M

The arithmetic is in plugins/_circuit.py. A circuit is ideal and linear: no diodes or transistors.
"""
from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import numpy as np

from plugins import _circuit as cc

OUT_DIR = Path(__file__).resolve().parent.parent / "reports" / "circuit_calc"
eng = cc.eng

_S = {"type": "STRING"}
PLUGIN = {
    "name": "circuit_calc",
    "description": (
        "Electronics calculator; use it instead of working values out yourself. ohm: any two of v, i, r, p. divider: "
        "vin with r1 (top) and r2 (bottom), or vin and vout to choose standard resistors. filter: RC (r, c, f: give "
        "two) or RL (r, l, f). resonance: l and c, optional series r. led: supply, vf, current. standard: nearest E-series "
        "value and best pair for `value`. colours: resistor bands to ohms, or ohms to bands. combine: `parts` such as "
        "'10k,4.7k' in series and parallel (for C the two swap). solve: DC, or AC at f, of a `netlist`. sweep: its frequency "
        "response with a chart. Netlist lines are separated by ';': 'V1 in 0 5; R1 in out 1k; C1 out 0 100n; U1 plus "
        "minus out' (U = ideal op-amp, 0 = ground, also L and I). Values take suffixes: p n u m k M."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["ohm", "divider", "filter", "resonance", "led", "standard",
                                                  "colours", "combine", "solve", "sweep"]},
            **{k: _S for k in ("v", "i", "r", "p", "c", "l", "f", "vin", "vout", "r1", "r2", "supply", "vf",
                               "current", "value", "parts")},
            "series": {"type": "INTEGER", "description": "E-series: 6, 12, 24 (default) or 96"},
            "netlist": _S,
            "output": {"type": "STRING", "description": "sweep: the node to plot"},
            "f_min": _S, "f_max": _S,
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Electronics: Ohm's law, dividers, filters, standard values, colour codes, small circuits.",
}


def _get(p: dict, key: str, required: bool = True, positive: bool = True):
    if p.get(key) in (None, ""):
        if required:
            raise ValueError(f"I need {key}")
        return None
    v = cc.value(p[key], key)
    if positive and v <= 0:
        raise ValueError(f"{key} must be more than zero")
    return v


def _series(p: dict) -> int:
    try:
        s = int(p.get("series") or 24)
    except (TypeError, ValueError):
        s = 0
    if s not in cc.E_SERIES:
        raise ValueError("the series must be 6, 12, 24 or 96")
    return s


def ohm(p):
    v, i, r, w = (_get(p, k, False) for k in ("v", "i", "r", "p"))
    if sum(x is not None for x in (v, i, r, w)) != 2:
        raise ValueError("give exactly two of voltage, current, resistance and power")
    if v is not None and i is not None:
        r, w = v / i, v * i
    elif v is not None and r is not None:
        i, w = v / r, v * v / r
    elif v is not None:
        i, r = w / v, v * v / w
    elif i is not None and r is not None:
        v, w = i * r, i * i * r
    elif i is not None:
        v, r = w / i, w / i ** 2
    else:
        v, i = math.sqrt(w * r), math.sqrt(w / r)
    return f"{eng(v, 'V')}, {eng(i, 'A')}, {eng(r, 'Ω')}, {eng(w, 'W')}"


def divider(p):
    vin = _get(p, "vin")
    r1, r2 = _get(p, "r1", False), _get(p, "r2", False)
    if r1 and r2:
        out = vin * r2 / (r1 + r2)
        return (f"Output {eng(out, 'V')}. It draws {eng(vin / (r1 + r2), 'A')} and looks like "
                f"{eng(r1 * r2 / (r1 + r2), 'Ω')} to whatever it feeds")
    vout = _get(p, "vout")
    if vout >= vin:
        raise ValueError("a divider can only lower the voltage")
    s = _series(p)
    if r1 or r2:
        exact = r1 * vout / (vin - vout) if r1 else r2 * (vin - vout) / vout
        got = cc.nearest(exact, s)
        a, b = (r1, got) if r1 else (got, r2)
    else:
        a, b, _ = cc.best_divider(vout / vin, s)
    real = vin * b / (a + b)
    return (f"Top {eng(a, 'Ω')}, bottom {eng(b, 'Ω')} gives {eng(real, 'V')} ({(real / vout - 1) * 100:+.2g}%), drawing "
            f"{eng(vin / (a + b), 'A')}. A load should be well above {eng(a * b / (a + b), 'Ω')}")


def filt(p):
    r, c, l, f = (_get(p, k, False) for k in ("r", "c", "l", "f"))
    if l is not None and c is not None:
        raise ValueError("with both L and C, use resonance or solve")
    if sum(x is not None for x in (r, c, l, f)) != 2:
        raise ValueError("give two of: resistance, capacitance (or inductance) and cutoff frequency")
    s = _series(p)
    note = ""
    if f is None:
        if r is None:
            raise ValueError("I need the resistance too")
        f = 1 / (2 * math.pi * r * c) if c else r / (2 * math.pi * l)
    elif r is None:
        exact = 1 / (2 * math.pi * f * c) if c else 2 * math.pi * f * l
        r = cc.nearest(exact, s)
        f, note = 1 / (2 * math.pi * r * c) if c else r / (2 * math.pi * l), f". Exact would be {eng(exact, 'Ω')}"
    else:
        exact = 1 / (2 * math.pi * r * f)
        c = cc.nearest(exact, 12 if s == 24 else s)
        f, note = 1 / (2 * math.pi * r * c), f". Exact would be {eng(exact, 'F')}"
    tau = r * c if c else l / r
    other = eng(c, "F") if c else eng(l, "H")
    return f"Cutoff (-3 dB) {eng(f, 'Hz')} with {eng(r, 'Ω')} and {other}, time constant {eng(tau, 's')}{note}"


def resonance(p):
    l, c, r = _get(p, "l"), _get(p, "c"), _get(p, "r", False)
    f0, z0 = 1 / (2 * math.pi * math.sqrt(l * c)), math.sqrt(l / c)
    out = f"Resonates at {eng(f0, 'Hz')}, characteristic impedance {eng(z0, 'Ω')}"
    if r:
        q = z0 / r
        out += f". With {eng(r, 'Ω')} in series, Q is {q:.3g} and the bandwidth {eng(f0 / q, 'Hz')}"
    return out


def led(p):
    vs, vf = _get(p, "supply"), _get(p, "vf")
    i = _get(p, "current", False) or 0.02
    if vf >= vs:
        raise ValueError("the supply must be higher than the LED's forward voltage")
    exact = (vs - vf) / i
    s = _series(p)
    r = cc.nearest(exact, s)
    if r < exact * (1 - 1e-9):                      # round up, so the LED never gets more than asked
        r = min(v for v in cc.series_values(s, exact, exact * 12))
    real = (vs - vf) / r
    w = real ** 2 * r
    rating = next((n for lim, n in ((0.0625, "1/8 W"), (0.125, "1/4 W"), (0.25, "1/2 W"), (0.5, "1 W")) if w <= lim),
                  f"at least {eng(2 * w, 'W')}")
    return f"Use {eng(r, 'Ω')}: {eng(real, 'A')} through the LED, {eng(w, 'W')} in the resistor, so a {rating} part is enough"


def standard(p):
    v, s = _get(p, "value"), _series(p)
    n = cc.nearest(v, s)
    out = f"Nearest E{s} value is {eng(n)} ({(n / v - 1) * 100:+.2g}%)"
    if abs(n / v - 1) > 1e-6:
        for how in ("series", "parallel"):
            a, b, t = cc.best_pair(v, s, how)
            out += f". Two in {how}: {eng(a)} and {eng(b)} make {eng(t)} ({(t / v - 1) * 100:+.2g}%)"
    return out


def colours(p):
    t = str(p.get("value") or "").strip()
    if not t:
        raise ValueError("tell me the bands or the resistance")
    if any(c in t.lower() for c in cc.COLOURS + ["gold", "silver", "gray", "purple"]):
        ohms, tol = cc.decode_colours(t)
        return f"{eng(ohms, 'Ω')}, ±{tol:g}%"
    return f"{eng(cc.value(t), 'Ω')}: {cc.encode_colours(cc.value(t))}"


def combine(p):
    vals = [cc.value(x, "part") for x in str(p.get("parts") or "").replace(";", ",").split(",") if x.strip()]
    if len(vals) < 2 or min(vals) <= 0:
        raise ValueError("give two or more positive values, separated by commas")
    return (f"Added up: {eng(sum(vals))}. Reciprocal sum: {eng(1 / sum(1 / v for v in vals))}. Resistors and inductors "
            "add in series, capacitors add in parallel")


def _amp(z: complex, unit: str, ac: bool) -> str:
    if not ac:
        return eng(z.real if abs(z.real) > 1e-15 else 0.0, unit)
    return f"{eng(abs(z), unit)} at {math.degrees(math.atan2(z.imag, z.real)):.1f}°"


def solve(p):
    f = _get(p, "f", False) or 0.0
    parts = cc.parse_netlist(str(p.get("netlist") or ""))
    s = cc.solve(parts, f)
    volts = [f"{n}: {_amp(v, 'V', f > 0)}" for n, v in s["v"].items() if n != "0"]
    lines = [f"{k}: {_amp(v, 'A', f > 0)}" for k, v in s["i"].items()]
    text = (f"At {eng(f, 'Hz')}\n" if f else "DC\n") + "\n".join(volts) + "\n\nCurrents, first node to second\n" + \
        "\n".join(lines)
    return ("; ".join(volts[:8]), text)


def sweep(p):
    parts = cc.parse_netlist(str(p.get("netlist") or ""))
    out = str(p.get("output") or "out").strip().lower()
    if out not in {n for q in parts for n in q["nodes"]}:
        raise ValueError(f"there is no node called '{out}'")
    srcs = [q for q in parts if q["kind"] in "VI" and q["value"]]
    if len(srcs) != 1:
        raise ValueError("a sweep needs exactly one source that is not zero")
    lo, hi = _get(p, "f_min", False) or 10.0, _get(p, "f_max", False) or 1e6
    if hi <= lo:
        raise ValueError("f_max must be above f_min")
    fs = np.geomspace(lo, hi, 400)
    mag = np.array([abs(cc.solve(parts, float(f))["v"][out]) for f in fs]) / abs(srcs[0]["value"])
    db = 20 * np.log10(np.maximum(mag, 1e-15))
    top = int(np.argmax(db))
    edges = [i for i in range(len(fs) - 1) if (db[i] - db[top] + 3.0103) * (db[i + 1] - db[top] + 3.0103) < 0]
    cut = []
    for i in edges:
        t = (db[top] - 3.0103 - db[i]) / (db[i + 1] - db[i])
        cut.append(fs[i] * (fs[i + 1] / fs[i]) ** t)
    from plugins import _plot
    path = OUT_DIR / f"{dt.datetime.now():%Y%m%d-%H%M%S}-sweep.png"
    _plot.lines(path, [(np.log10(fs), db, "")], title=f"Response at {out}", xlabel="log10 of frequency (Hz)",
                ylabel="Gain (dB)", marks=[(math.log10(c), db[top] - 3.0103, eng(c, "Hz")) for c in cut])
    said = f"Highest gain {db[top]:.3g} dB at {eng(float(fs[top]), 'Hz')}"
    said += f"; 3 dB below that at {' and '.join(eng(c, 'Hz') for c in cut)}" if cut else "; no 3 dB point in this range"
    return said, said + f"\n\nChart saved: {path}", path


ACTIONS = {"ohm": ohm, "divider": divider, "filter": filt, "resonance": resonance, "led": led, "standard": standard,
           "colours": colours, "colors": colours, "combine": combine, "solve": solve, "sweep": sweep}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    fn = ACTIONS.get(str(p.get("action") or "").strip().lower())
    if fn is None:
        return "I can't do that one. I know: " + ", ".join(k for k in ACTIONS if k != "colors") + "."
    try:
        got = fn(p)
    except ValueError as e:
        return f"I can't work that out: {e}."
    except Exception as e:
        return f"The circuit calculator hit an error: {e}"
    said, text, img = (got, got, None) if isinstance(got, str) else (*got, None)[:3]
    if player is not None:
        try:
            player.show_content("CIRCUIT", text)
            if img:
                player.show_image(str(img), "CIRCUIT")
        except Exception:
            pass
    return said + "."
