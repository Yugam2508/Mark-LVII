"""
Offline tests for quick_sim and latex_doctor:  python -m plugins._tests_sim_latex

The simulations are checked against closed forms (vacuum projectile, small and
large-angle pendulum, circular orbit, RC charging); the LaTeX checks run on a
small throwaway project with one of each problem planted in it.
"""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

import numpy as np

from plugins import latex_doctor as ld
from plugins import quick_sim as qs

FAILS: list[str] = []
_tmp = Path(tempfile.mkdtemp())
qs.OUT_DIR = _tmp / "sim"


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def num(pattern: str, text: str) -> float:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else float("nan")


def test_sim():
    ts, ys, _ = qs.rk4(lambda t, y: np.array([y[1], -y[0]]), [1.0, 0.0], 2 * math.pi, 2000)
    check("rk4 harmonic", abs(ys[-1, 0] - 1) < 1e-9 and abs(ys[-1, 1]) < 1e-9)
    text, _, img = qs.simulate({"system": "projectile", "params": "v0=20, angle=30"})
    check("vacuum range", abs(num(r"range ([\d.]+) m", text) - 400 * math.sin(math.radians(60)) / qs.G0) < 0.01, text)
    check("chart", img.exists() and img.stat().st_size > 5000)
    text, spoken, _ = qs.simulate({"system": "projectile",
                                   "params": "v0=25, angle=40, drag=0.47, mass=0.43, diameter=0.22"})
    vac = num(r"No air: range ([\d.]+)", text)
    drag = num(r"With drag .*?range ([\d.]+)", text)
    check("drag shortens range", 0 < drag < vac, text)
    check("best angle below 45 with drag", num(r"≈ (\d+)°", text) < 45, text)
    text, _, _ = qs.simulate({"system": "pendulum", "params": "length=1, amplitude=2"})
    T0 = 2 * math.pi / math.sqrt(qs.G0)
    check("small angle period", abs(num(r"= ([\d.]+) s\n", text) - T0) < 1e-3, text)
    text, _, _ = qs.simulate({"system": "pendulum", "params": "length=1, amplitude=90"})
    check("90 degree period +18%", abs(num(r"\(\+([\d.]+)%\)", text) - 18.03) < 0.05, text)
    text, _, _ = qs.simulate({"system": "orbit", "params": "altitude=400000"})
    a = qs.R_EARTH + 4e5
    T = 2 * math.pi * math.sqrt(a ** 3 / (qs.G_NEWTON * qs.M_EARTH)) / 60
    check("ISS orbit period", abs(num(r"period ([\d.]+) min", text) - T) < 0.05, text)
    text, spoken, _ = qs.simulate({"system": "orbit", "params": "altitude=400000, v0=12000"})
    check("escape", "escapes" in spoken)
    text, _, _ = qs.simulate({"system": "rc", "params": "R=1000, C=0.001, V=5"})
    check("rc tau", "τ = 1 s" in text, text)
    text, _, _ = qs.simulate({"system": "oscillator", "params": "mass=1, k=1, damping=2"})
    check("critical damping", "critically damped" in text, text)
    text, spoken, _ = qs.simulate({"system": "ode", "equations": "dx/dt = -k*x", "initial": "x=1",
                                   "constants": "k=0.5", "params": "t_end=2"})
    check("ode exp decay", abs(num(r"end ([\d.]+)", text) - math.exp(-1)) < 1e-4, text)
    for bad in ("dx/dt = __import__('os').system('x')", "dx/dt = x.real", "dx/dt = y"):
        try:
            qs.simulate({"system": "ode", "equations": bad, "initial": "x=1"})
            check(f"ode refuses {bad!r}", False)
        except ValueError:
            check(f"ode refuses {bad!r}", True)
    check("unknown system is a sentence", qs.run({"system": "warp"}).startswith("Sir,"))


def test_latex():
    d = _tmp / "paper"
    (d / "figs").mkdir(parents=True)
    (d / "figs" / "pend.png").write_bytes(b"x")
    (d / "main.tex").write_text(
        "\\documentclass{article}\n\\graphicspath{{figs/}}\n\\begin{document}\n"
        "We saw the the effect \\cite{smith2020,nobody99}. See~\\ref{fig:pend} and \\eqref{eq:missing}.\n"
        "% \\ref{commented}\n\\input{methods}\n"
        "\\includegraphics{pend}\\label{fig:pend}\n\\includegraphics{ghost}\\label{fig:pend}\n"
        "TODO: conclusion\n\\bibliography{refs}\n\\end{document}\n", encoding="utf-8")
    (d / "methods.tex").write_text("\\section{Methods} Done \\cite{jones}.\\todo{errors}\n", encoding="utf-8")
    (d / "refs.bib").write_text("@article{smith2020, title={A}}\n@book{jones, title={B}}\n@misc{spare, title={C}}\n",
                                encoding="utf-8")
    r = ld.check(ld.find_main(str(d / "methods.tex")))
    check("finds main from a child file", r["main"].name == "main.tex")
    check("undefined ref", [x.split()[0] for x in r["undefined_refs"]] == ["eq:missing"], str(r["undefined_refs"]))
    check("comment ignored", not any("commented" in x for x in r["undefined_refs"]))
    check("missing cite", [x.split()[0] for x in r["missing_cites"]] == ["nobody99"], str(r["missing_cites"]))
    check("unused bib", r["unused_bib"] == ["spare"], str(r["unused_bib"]))
    check("missing figure via graphicspath", [x.split()[0] for x in r["missing_figures"]] == ["ghost"])
    check("duplicate label", len(r["duplicate_labels"]) == 1)
    check("todos", len(r["todos"]) == 2, str(r["todos"]))
    check("doubled word", len(r["doubled"]) == 1)
    info = ld.parse_log("! Undefined control sequence.\nl.12 \\bgein\n"
                        "! LaTeX Error: File `siunitx.sty' not found.\n"
                        "LaTeX Warning: Reference `x' on page 1 undefined\nOutput written on main.pdf (3 pages, 1 bytes).")
    check("log errors explained", len(info["errors"]) == 2 and "siunitx.sty" in info["errors"][1]["hint"]
          and info["errors"][0]["where"].startswith("line 12"), str(info))
    check("log pages", info["pages"] == "3")
    csv = _tmp / "pend.csv"
    csv.write_text("L (m),T (s),dT (s)\n0.2,0.8973,0.0042\n0.5,1.4187,0.0051\n", encoding="utf-8")
    from plugins import data_lab
    data_lab.STATE = _tmp / "dl.json"
    tex, _ = ld.latex_table(str(csv))
    check("table merges errors", "$0.8973 \\pm 0.0042$" in tex and "dT" not in tex, tex)


if __name__ == "__main__":
    test_sim()
    test_latex()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
