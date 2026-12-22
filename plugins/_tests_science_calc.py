"""
Offline tests for signal_lab, circuit_calc, chem_calc and materials:

    python -m plugins._tests_science_calc
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path

import numpy as np

from plugins import _chem, _circuit as cc, _signal as sg, _units
from plugins import chem_calc, circuit_calc, materials, signal_lab
from plugins import data_lab as dl

FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def near(a: float, b: float, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-300)


def signals() -> None:
    t = np.arange(0, 2, 1e-3)
    y = 3 * np.sin(2 * np.pi * 50 * t) + np.sin(2 * np.pi * 123.3 * t) + 7
    f, a = sg.spectrum(y, 1e-3)
    pk = sorted(sg.find_peaks(f, a), key=lambda k: -k["height"])
    check("spectrum amplitude", near(pk[0]["height"], 3, 1e-6), pk[0])
    check("frequency between bins", abs(sg.refine(f, a, pk[1]["i"]) - 123.3) < 0.03, sg.refine(f, a, pk[1]["i"]))
    low = sg.butterworth(y, 1e-3, None, 80, 8)
    mid = slice(200, -200)
    check("low-pass keeps 50 Hz and the offset", np.abs(low - 7 - 3 * np.sin(2 * np.pi * 50 * t))[mid].max() < 0.05)
    notch = sg.butterworth(y, 1e-3, 48, 52, 2, stop=True)
    check("notch removes only 50 Hz", np.abs(notch - 7 - np.sin(2 * np.pi * 123.3 * t))[slice(400, -400)].max() < 0.02)
    high = sg.butterworth(y, 1e-3, 100, None, 8)
    check("high-pass removes the offset", abs(high.mean()) < 0.01)
    half = sg.butterworth(np.sin(2 * np.pi * 50 * t), 1e-3, None, 50)[mid]
    check("-3 dB at the cutoff", near(np.ptp(half) / 2, math.sqrt(0.5), 0.01), np.ptp(half) / 2)

    x = np.linspace(0, 20, 2001)
    g = 5 * np.exp(-0.5 * ((x - 6) / 0.4) ** 2) + 2 * np.exp(-0.5 * ((x - 14) / 0.8) ** 2)
    ps = sg.find_peaks(x, g + np.random.default_rng(1).normal(0, 0.01, x.size), prominence=1)
    check("two peaks, right places", len(ps) == 2 and abs(ps[0]["x"] - 6) < 0.05 and abs(ps[1]["x"] - 14) < 0.15, ps)
    check("width is the FWHM", near(sg.find_peaks(x, g)[0]["fwhm"], 0.4 * 2.35482, 0.005))
    check("a flat top counts once", len(sg.find_peaks(np.arange(7.), np.array([0, 1, 2, 2, 2, 1, 0.]))) == 1)
    check("a ramp has no peak", sg.find_peaks(x, x) == [])
    cubic = x ** 2 - 3 * x
    check("smoothing leaves a parabola alone", np.abs(sg.savgol(cubic, 21) - cubic).max() < 1e-8)
    check("derivative of a parabola, ends too", np.abs(sg.savgol(cubic, 21, 2, 1, x[1]) - (2 * x - 3)).max() < 1e-7)
    check("area of a gaussian", near(sg.cumulative(x, g)[-1], math.sqrt(2 * math.pi) * (5 * .4 + 2 * .8), 1e-6))
    xe, _ye, step, resampled = sg.even(np.array([0, 1, 2, 4, 5.]), np.array([0, 1, 2, 4, 5.]))
    check("uneven data is resampled", resampled and xe.size == 6 and step == 1)

    with tempfile.TemporaryDirectory() as td:
        keep = signal_lab.OUT_DIR, dl._remember
        signal_lab.OUT_DIR, dl._remember = Path(td) / "out", lambda p: None
        try:
            csv = Path(td) / "scope.csv"
            csv.write_text("Time (s),Signal (V)\n" + "\n".join(f"{a:.4f},{b:.6f}" for a, b in zip(t, y)))
            out = signal_lab.run({"action": "spectrum", "file": str(csv)})
            check("spoken spectrum", "50 Hz" in out and "123.3" in out, out)
            for act, extra in (("peaks", {"x_max": 0.1}), ("smooth", {}), ("filter", {"notch": 50}),
                               ("derivative", {}), ("integrate", {})):
                out = signal_lab.run({"action": act, "file": str(csv), **extra})
                check(f"run {act}", "error" not in out and "can't" not in out, out)
            files = sorted(p.suffix for p in signal_lab.OUT_DIR.iterdir())
            check("curves are saved, all have charts", files.count(".csv") == 4 and files.count(".png") >= 5, files)
            for bad in ({"action": "filter"}, {"action": "filter", "high": 9999}, {"action": "smooth", "window": 99999},
                        {"action": "spectrum", "y": "nope"}, {"action": "spectrum", "x_min": 1.999}):
                out = signal_lab.run({"file": str(csv), **bad})
                check(f"refused in words: {bad}", out.startswith("I can't"), out)
        finally:
            signal_lab.OUT_DIR, dl._remember = keep


def circuits() -> None:
    for t, v in (("4.7k", 4700), ("4k7", 4700), ("100nF", 1e-7), ("2R2", 2.2), ("1M", 1e6), ("1m", 1e-3), ("10 µF", 1e-5),
                 ("1meg", 1e6), ("33", 33), ("1e3", 1000), ("20mA", 0.02), ("470 ohm", 470)):
        check(f"value {t}", near(cc.value(t), v), cc.value(t))
    for t in ("", "abc", "4.7q", "k"):
        try:
            cc.value(t)
            check(f"value '{t}' refused", False)
        except ValueError:
            check(f"value '{t}' refused", True)
    check("engineering form", [cc.eng(x) for x in (4700, 1e-7, 999.99, 0.0221)] == ["4.7 k", "100 n", "1 k", "22.1 m"],
          [cc.eng(x) for x in (4700, 1e-7, 999.99, 0.0221)])
    check("E96 has 96 distinct values", len(set(cc.E_SERIES[96])) == 96 and 499 in cc.E_SERIES[96])
    check("nearest across a decade", cc.nearest(9.8e3, 12) == 1e4)
    r = cc.solve(cc.parse_netlist("V1 in 0 5; R1 in out 1k; R2 out 0 2k"))
    check("divider solved", near(r["v"]["out"].real, 10 / 3) and near(r["i"]["R1"].real, 5 / 3000))
    # A Wheatstone bridge has no series/parallel shortcut: checked against the hand-solved node equations.
    r = cc.solve(cc.parse_netlist("V1 a 0 10; R1 a b 100; R2 a c 200; R3 b 0 300; R4 c 0 400; R5 b c 50"))
    b, c = r["v"]["b"].real, r["v"]["c"].real
    check("bridge obeys Kirchhoff", abs((10 - b) / 100 - b / 300 - (b - c) / 50) < 1e-12
          and abs((10 - c) / 200 - c / 400 - (c - b) / 50) < 1e-12)
    r = cc.solve(cc.parse_netlist("V1 in 0 1; R1 in m 1k; R2 m out 10k; U1 0 m out"))
    check("inverting amplifier", near(r["v"]["out"].real, -10))
    f0 = 1 / (2 * math.pi * math.sqrt(1e-3 * 1e-6))
    r = cc.solve(cc.parse_netlist("V1 in 0 1; L1 in m 1m; C1 m out 1u; R1 out 0 10"), f0)
    check("series LC is a short at resonance", near(abs(r["v"]["out"]), 1, 1e-6))
    check("an inductor is a short at DC", near(cc.solve(cc.parse_netlist("V1 a 0 1; L1 a b 1m; R1 b 0 1"))["v"]["b"].real, 1))
    for bad in ("V1 a 0 5; V2 a 0 3", "V1 a 0 5; R1 a b 1k; C1 b c 1u", "V1 a b 5; R1 a b 1k", "R1 a 0", "Q1 a b c 5",
                "R1 a 0 1k; R1 a 0 2k", ""):
        out = circuit_calc.run({"action": "solve", "netlist": bad})
        check(f"bad circuit explained: {bad[:24]}", out.startswith("I can't work that out"), out)
    for bands, want in (("brown black orange gold", (1e4, 5)), ("yellow violet black red brown", (47000, 1)),
                        ("red red gold", (2.2, 20)), ("gray red black", (82, 20))):
        check(f"bands {bands}", cc.decode_colours(bands) == want or near(cc.decode_colours(bands)[0], want[0]),
              cc.decode_colours(bands))
    for v in cc.series_values(96, 1, 1e6)[::7] + cc.series_values(24, 0.1, 1e7)[::5]:
        if not near(cc.decode_colours(cc.encode_colours(v))[0], v, 1e-9):
            check(f"colours round trip {v}", False, cc.encode_colours(v))
            break
    else:
        check("colours round trip", True)
    rr = circuit_calc.run
    check("led rounds up", "180 Ω" in rr({"action": "led", "supply": "5", "vf": "1.8", "current": "18m"}),
          rr({"action": "led", "supply": "5", "vf": "1.8", "current": "18m"}))
    check("filter reports the real cutoff", "1.061 kHz" in rr({"action": "filter", "r": "10k", "f": "1k"}))
    check("ohm from power", rr({"action": "ohm", "p": "2", "r": "8"}).startswith("4 V, 500 mA"))
    check("ohm wants two", "exactly two" in rr({"action": "ohm", "p": "2"}))
    with tempfile.TemporaryDirectory() as td:
        keep, circuit_calc.OUT_DIR = circuit_calc.OUT_DIR, Path(td)
        out = rr({"action": "sweep", "netlist": "V1 in 0 1; R1 in out 1k; C1 out 0 100n"})
        check("sweep finds the corner", "1.591 kHz" in out or "1.592 kHz" in out, out)
        check("sweep draws a chart", len(list(Path(td).glob("*.png"))) == 1)
        circuit_calc.OUT_DIR = keep


def chemistry() -> None:
    check("nested brackets", _chem.parse("Al2(SO4)3") == {"Al": 2, "S": 3, "O": 12})
    check("hydrate", _chem.parse("CuSO4·5H2O") == {"Cu": 1, "S": 1, "O": 9, "H": 10})
    check("charges", _chem.parse("SO4^2-")["+"] == -2 and _chem.parse("SO₄²⁻")["+"] == -2 and _chem.parse("NH4+")["+"] == 1
          and _chem.parse("Fe³⁺")["+"] == 3)
    check("Co is not CO", _chem.parse("Co") == {"Co": 1} and _chem.parse("CO") == {"C": 1, "O": 1})
    check("sucrose", abs(_chem.molar_mass("sucrose") - 342.30) < 0.01)
    w = lambda e: _chem.write(_chem.balance(e))                      # noqa: E731
    check("propane", w("C3H8 + O2 -> CO2 + H2O") == "C3H8 + 5 O2 → 3 CO2 + 4 H2O")
    check("permanganate", w("KMnO4+HCl=KCl+MnCl2+H2O+Cl2") == "2 KMnO4 + 16 HCl → 2 KCl + 2 MnCl2 + 8 H2O + 5 Cl2")
    ion = w("Fe^2+ + MnO4^- + H+ -> Fe^3+ + Mn^2+ + H2O")
    check("ions balance charge too", ion == "5 Fe^2+ + MnO4^- + 8 H+ → 5 Fe^3+ + Mn^2+ + 4 H2O", ion)
    check("old coefficients are ignored", w("3 H2 + 1 O2 -> 5 H2O") == "2 H2 + O2 → 2 H2O")
    for bad in ("H2 -> O2", "H2 + O2", "CO + CO2 + O2 -> C", "Xx -> H2"):
        out = chem_calc.run({"action": "balance", "equation": bad})
        check(f"refused: {bad}", out.startswith("I can't"), out)
    r = chem_calc.run
    check("solution", "4.383 g" in r({"action": "solution", "formula": "NaCl", "molarity": "0.15 M", "volume": "500 ml"}))
    check("a volume without a unit is asked about", "unit" in
          r({"action": "solution", "formula": "NaCl", "molarity": "0.15 M", "volume": "500"}))
    check("dilution", "20.83 mL" in r({"action": "dilute", "c1": "12 M", "c2": "1 M", "v2": "250 mL"}))
    check("no strengthening by dilution", "stronger" in r({"action": "dilute", "c1": "1 M", "c2": "2 M", "v2": "1 L"}))
    out = r({"action": "yield", "equation": "C3H8 + O2 -> CO2 + H2O", "have": "10 g C3H8, 20 g O2", "want": "CO2"})
    check("limiting reactant", "16.5 g" in out and "O2 runs out first" in out and "4.488 g of C3H8" in out, out)
    for args, want in (({"conc": "0.1 M", "pka": 4.76}, "2.88"), ({"conc": "0.01 M", "kind": "strong_base"}, "12.00"),
                       ({"conc": "10 nM", "kind": "strong_acid"}, "6.98"), ({"conc": "0.1 M", "pkb": 4.75}, "11.12"),
                       ({"conc": "0.1 M", "salt_conc": "0.2 M", "pka": 4.76}, "5.06")):
        out = r({"action": "ph", **args})
        check(f"pH {want}", out.startswith(f"pH {want}"), out)


def matter() -> None:
    for name, row in materials.TABLE.items():
        if len(row) != 1 + len(materials.PROPS):
            check(f"row length {name}", False)
    check("aliases point at rows", all(v in materials.TABLE for v in materials.ALIASES.values()))
    # Wiedemann-Franz: for pure metals k * rho / T is close to 2.44e-8, so a typo in either column shows.
    for m in ("aluminium", "copper", "gold", "silver", "lead", "tin", "zinc", "magnesium", "nickel", "platinum",
              "tungsten", "tantalum", "molybdenum", "iron", "niobium"):
        lor = materials.get(m, "thermal_conductivity") * materials.get(m, "resistivity") / 293
        check(f"conductivities agree: {m}", 1.8e-8 < lor < 3.3e-8, lor)
    # Dulong-Petit: about 25 J per mole of atoms per kelvin.
    for m, el in (("aluminium", "Al"), ("copper", "Cu"), ("gold", "Au"), ("silver", "Ag"), ("lead", "Pb"), ("iron", "Fe"),
                  ("nickel", "Ni"), ("tungsten", "W"), ("zinc", "Zn"), ("titanium", "Ti"), ("platinum", "Pt")):
        cm = materials.get(m, "specific_heat") * _chem.MASS[el] / 1000
        check(f"heat capacity is sane: {m}", 23 < cm < 28, cm)
    r = materials.run
    check("lookup by alias", "2700" in r({"action": "lookup", "material": "Aluminum", "property": "density"}))
    check("unknown is said", "isn't in the table" in r({"action": "lookup", "material": "unobtainium"}))
    check("a gap is said", "no band gap" in r({"action": "lookup", "material": "copper", "property": "band_gap"}))
    out = r({"action": "rank", "property": "thermal_conductivity", "kind": "metal", "min": 200})
    check("rank", out.splitlines()[1].startswith("silver") and "titanium" not in out, out)
    check("compare", "ratio" in r({"action": "compare", "material": "copper and aluminium"}))
    check("expansion", "0.702 mm" in r({"action": "expansion", "material": "steel", "length": "2 m", "delta_t": 30}),
          r({"action": "expansion", "material": "steel", "length": "2 m", "delta_t": 30}))
    check("km/hr converts", near(_units.evaluate("65 mph", "km/hr")["value"], 104.60736))


if __name__ == "__main__":
    signals()
    circuits()
    chemistry()
    matter()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
