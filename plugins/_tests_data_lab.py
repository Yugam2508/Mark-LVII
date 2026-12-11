"""
Offline tests for data_lab and physics_calc:  python -m plugins._tests_data_lab

Reference values come from scipy (t/chi^2 tails) and from closed forms, so a
regression in the numerics shows up as a number that moved.
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path

import numpy as np

from plugins import _numerics as nx
from plugins import _units as un
from plugins import data_lab, physics_calc

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def close(a, b, rel=1e-6):
    return abs(a - b) <= rel * max(1.0, abs(b))


def test_distributions():
    check("t tail", close(nx.t_two_sided_p(2.0, 10), 0.0733880347707, 1e-9))
    check("t tail large dof", close(nx.t_two_sided_p(1.96, 1e6), 0.04999579, 1e-5))
    check("chi2 tail", close(nx.chi2_sf(10, 5), 0.0752352461, 1e-8))
    check("chi2 tail upper", close(nx.chi2_sf(3, 10), 0.9814240637, 1e-8))
    w = nx.welch([1, 2, 3, 4, 5], [3, 4, 5, 6, 7.5])
    check("welch t", close(w["t"], -1.99323179, 1e-6))
    check("welch p", close(w["p"], 0.0817161278, 1e-5), str(w["p"]))


def test_fits():
    rng = np.random.default_rng(7)
    x = np.linspace(0.1, 10, 50)
    cases = {
        "linear": (lambda x: 2 * x + 1, [2, 1]),
        "exponential": (lambda x: 5 * np.exp(-0.4 * x) + 1, [5, -0.4, 1]),
        "power": (lambda x: 3 * x ** 1.5, [3, 1.5]),
        "gaussian": (lambda x: 4 * np.exp(-0.5 * ((x - 6) / 1.2) ** 2) + 0.5, [4, 6, 1.2, 0.5]),
        "sine": (lambda x: 2 * np.sin(2 * np.pi * 0.3 * x + 0.5) + 1, [2, 0.3, 0.5, 1]),
    }
    for name, (f, truth) in cases.items():
        y = f(x) + rng.normal(0, 0.05, x.size)
        r = nx.fit(x, y, name, np.full(x.size, 0.05))
        pulls = [abs(p - t) / e for p, t, e in zip(r["params"], truth, r["errors"])]
        check(f"fit {name} recovers parameters", max(pulls) < 5, str(pulls))
        check(f"fit {name} reduced chi2 ~ 1", 0.4 < r["red_chi2"] < 2, str(r["red_chi2"]))
        check(f"auto picks {name}", nx.auto_fit(x, y)["model"] == name, nx.auto_fit(x, y)["model"])
    # Unweighted linear errors match the textbook formula.
    y = 2 * x + 1 + rng.normal(0, 0.3, x.size)
    r = nx.fit(x, y, "linear")
    res = y - (r["params"][0] * x + r["params"][1])
    s2 = res @ res / (x.size - 2)
    se_m = math.sqrt(s2 / np.sum((x - x.mean()) ** 2))
    check("linear slope error", close(r["errors"][0], se_m, 1e-6))
    check("too few points", "error" in nx.fit([1, 2], [1, 2], "quadratic"))
    check("fmt_pm", nx.fmt_pm(9.81234, 0.0234) == "9.812 ± 0.023", nx.fmt_pm(9.81234, 0.0234))


def test_plugin():
    d = Path(tempfile.mkdtemp())
    data_lab.STATE = d / "state.json"
    data_lab.OUT_DIR = d / "out"
    L = np.linspace(0.2, 1.2, 12)
    T = 2 * np.pi * np.sqrt(L / 9.81)
    csv = d / "pendulum.csv"
    csv.write_text("# lab notes\nLength (m),Period (s),dT (s)\n"
                   + "".join(f"{a:.4f},{b:.5f},0.002\n" for a, b in zip(L, T)) + "0.7,3.5,0.002\n")
    text, spoken, img, _ = data_lab.analyse({"file": str(csv)})
    check("summary flags outlier", "outliers in data rows 13" in text, text)
    text, spoken, img, _ = data_lab.analyse({"action": "fit", "x": "length", "y": "period",
                                             "yerr": "dT", "model": "power", "drop_outliers": True})
    check("remembers last file", "pendulum" in text)
    import re
    m = re.search(r"n\s+= ([\d.]+)", text)
    check("pendulum exponent 0.5", bool(m) and abs(float(m.group(1)) - 0.5) < 0.002, text)
    check("chart written", img is not None and img.exists() and img.stat().st_size > 5000)
    text, spoken, img, _ = data_lab.analyse({"action": "plot", "x": "1", "y": "2"})
    check("plot by column number", img is not None and img.exists())
    text, spoken, img, _ = data_lab.analyse({"action": "histogram", "y": "period"})
    check("histogram", img is not None and img.exists())
    out = data_lab.run({"action": "fit", "x": "nope", "y": "period"})
    check("bad column is a sentence", out.startswith("Sir,") and "Length (m)" in out, out)
    # Whitespace .dat without a header, decimal points, a NaN.
    dat = d / "run.dat"
    dat.write_text("% t  v\n0 1.0\n1 3.1\n2 4.9\n3 nan\n4 9.1\n")
    text, spoken, _, _ = data_lab.analyse({"file": str(dat), "action": "fit", "model": "linear"})
    check("headerless .dat fit", "col2 against col1" in text and "4 points" in text, text)
    # Excel.
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["control", "treated"])
        for a, b in zip([5.1, 4.9, 5.3, 5.0, 5.2], [5.9, 6.1, 6.0, 5.8, 6.3]):
            ws.append([a, b])
        x = d / "trial.xlsx"
        wb.save(x)
        text, spoken, _, _ = data_lab.analyse({"file": str(x), "action": "compare", "x": "control", "y": "treated"})
        check("xlsx compare significant", "significant difference" in spoken and "no significant" not in spoken, spoken)
    except ImportError:
        print("skip xlsx (openpyxl missing)")


def test_units():
    def ev(s):
        return un.evaluate(s)
    check("photon energy", ev("h c / (532 nm) in eV")["text"] == "2.33053 eV", ev("h c / (532 nm) in eV")["text"])
    check("mph", close(ev("65 mph in m/s")["value"], 29.0576))
    r = ev("(9.81 ± 0.02 m/s^2) * (1.20 ± 0.01 s)^2 / 2")
    check("propagation", close(r["value"], 7.0632) and close(r["uncertainty"], 0.1184, 1e-3), r["text"])
    check("correlated square", close(ev("(2.0 ± 0.1)^2")["uncertainty"], 0.4))
    check("x - x has no error", ev("(2.0 ± 0.1) - (2.0 ± 0.1)")["uncertainty"] > 0)   # two separate inputs
    check("fine structure", close(ev("1/alpha")["value"], 137.035999, 1e-8))
    check("celsius", ev("25 degC in K")["text"] == "298.15 K")
    check("fahrenheit", ev("98.6 degF to degC")["text"] == "37 °C")
    check("RC time", ev("10 uF * 5 kohm in ms")["text"] == "50 ms")
    check("named unit", ev("1/2 * 3 kg * (4 m/s)^2")["text"] == "24 J")
    for bad in ("3 m + 2 s", "5 kg in m", "sin(2 m)", "2 +", "x"):
        try:
            ev(bad)
            check(f"rejects {bad!r}", False)
        except un.UnitError:
            check(f"rejects {bad!r}", True)
    check("plugin answer", physics_calc.run({"expression": "1 atm", "unit": "kPa"}) == "101.325 kPa")
    check("plugin error", physics_calc.run({"expression": "3 m + 2 s"}).startswith("Sir, I can't"))


if __name__ == "__main__":
    test_distributions()
    test_fits()
    test_plugin()
    test_units()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
