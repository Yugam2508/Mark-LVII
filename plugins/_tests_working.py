"""
Is a step of the working true?  python -m plugins._tests_working

The one thing that must not happen is a right step called wrong, so most cases are right steps in another form.
"""
from __future__ import annotations

import sys
import time

from plugins import _mathline as ml
from plugins import _working
from plugins._working import Checker, WorkingError

FAILS: list[str] = []
# These cases ask whether the verdict is right, not whether this machine is quick: a busy one (CI runs four suites at a
# time) ran out of time and said "unknown". The limits themselves are tested with the real ones, further down.
LIMITS = {n: getattr(_working, n) for n in ("BUILD_SECONDS", "CHECK_SECONDS", "VARIANT_SECONDS")}
for _name, _s in LIMITS.items():
    setattr(_working, _name, _s * 10)


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def problem(symbols: dict, relations=(), goal=(), goal_expr="") -> dict:
    """symbols: name -> "value | unit" or "value | unit | meaning"."""
    out = {}
    for name, text in symbols.items():
        value, unit, meaning = [x.strip() for x in (text + "||").split("|")][:3]
        out[name] = {"value": value, "unit": unit, "meaning": meaning}
    return {"id": "abc123", "symbols": out, "relations": list(relations), "goal": list(goal), "goal_expr": goal_expr, "steps": []}


def cases(title: str, p: dict, right="", wrong="", other=()) -> Checker:
    """right, wrong: one line each. other: (line, verdict or verdicts, words of the clue, earlier lines)."""
    c = Checker(p)
    for line in filter(None, (x.strip() for x in right.split("\n"))):
        got = c.check(line)
        check(f"{title}: {line}", got["verdict"] in ("right", "rounded"), f"{got['verdict']}: {got['why']}")
    for line in filter(None, (x.strip() for x in wrong.split("\n"))):
        got = c.check(line)
        check(f"{title}: not {line}", got["verdict"] == "wrong", f"{got['verdict']}: {got['why']}")
    for line, verdict, *rest in other:
        got = c.check(line, rest[1] if len(rest) > 1 else ())
        check(f"{title}: {line} is {verdict}", got["verdict"] in verdict.split("|"), f"{got['verdict']}: {got['why']}")
        if rest and rest[0]:
            check(f"{title}: {line}: the clue is '{rest[0]}'", rest[0] in got["clue"], got["clue"])
    return c


# ── mechanics ──
c = cases("fall", problem({"m": "|kg", "g": "9.81 m/s^2|m/s^2", "h": "20 m|m", "v": "|m/s|speed"}, ["m g h = 1/2 m v^2"], ["v"]), """
    g h = v^2/2
    v^2 = 2 g h
    v = sqrt(2 g h)
    v = (2 g h)^(1/2)
    v = sqrt(2 * 9.81[m/s^2] * 20[m])
    v = sqrt(2*9.81*20) = sqrt(392.4) = 19.8[m/s]
    v^2 = 392
    v = 19.8
    v = 19.81[m/s]
    v = 20[m/s]
    v = 71.3[km/h]
    v = 1980[cm/s]
    0 = m g h - 1/2 m v^2
    v = sqrt(2*10*20)""", """
    v^2 = g h
    v = sqrt(g h)
    v = 14.0[m/s]
    v = 19.8[km/h]
    m g h = m v^2
    v = 9.9""", [
    ("v = 392", "wrong", "square root"), ("v = 2 g h", "unit"), ("v = 19.8[m]", "unit"), ("v = -19.8", "one_of"),
    ("v = 14.0", "carried", "", ["v = sqrt(g h)"]), ("v = 19.8", "right|rounded", "", ["v^2 = g h"]), ("q = 3", "unknown")])
check("fall: the value", c.solved and c.value("v")["text"].startswith("19.81 m/s"), c.value("v"))
check("fall: an expression in another unit", c.value("g h", "km^2/s^2") is None or c.value("g h")["values"][0] - 196.2 < 1e-6)
r = c.check_all(["v^2 = 2 g h", "v^2 = 2*9.81*20", "v^2 = 39.24", "v = 6.26", "v = 6.26[m/s]"])
check("fall: the first wrong line, and the others carry it", r["first_wrong"] == 2 and [x["verdict"] for x in r["lines"][3:]] == ["carried"] * 2,
      [x["verdict"] for x in r["lines"]])
check("fall: which of Jarvis's own steps don't hold", c.verify_steps([{"line": "v^2 = 2 g h"}, {"line": "v = g h"}, {"line": "((("}]) == [1, 2])
cases("ramp", problem({"m": "3 kg|kg", "g": "9.81 m/s^2|m/s^2", "theta": "30 deg|deg", "mu": "0.2|", "a": "|m/s^2", "N": "|N", "F_f": "|N"},
                      ["N = m g cos(theta)", "F_f = mu N", "m a = m g sin(theta) - F_f"], ["a"]), """
    a = g (sin(theta) - mu cos(theta))
    a = 9.81 (sin 30 - 0.2 cos 30)
    a = 9.81 (0.5 - 0.2*0.866)
    a = 3.2
    N = 25.5[N]
    F_f = 5.1[N]
    m g sin(theta) = 14.7[N]""", """
    a = g (sin(theta) + mu cos(theta))
    N = m g sin(theta)
    a = 4.9""")
cases("throw", problem({"v_0": "15 m/s|m/s", "g": "9.81 m/s^2|m/s^2", "y": "0 m|m", "h": "2 m|m", "t": "|s|time"},
                       ["y = h + v_0 t - 1/2 g t^2"], ["t"]), """
    0 = 2 + 15 t - 4.905 t^2
    4.905 t^2 - 15 t - 2 = 0
    t = (15 ± sqrt(15^2 + 4*4.905*2))/(2*4.905)
    t = 3.19[s]""", "t = 3.06[s]", [("t = -0.128[s]", "one_of")])

# ── electricity, waves, heat ──
cases("circuit", problem({"V": "12 V|V", "R_1": "4 ohm|ohm", "R_2": "6 ohm|ohm", "R": "|ohm", "I": "|A"},
                         ["1/R = 1/R_1 + 1/R_2", "V = I R"], ["I"]), """
    R = R_1 R_2/(R_1 + R_2)
    1/R = 5/12
    R = 2.4[ohm]
    I = V/R
    I = 5[A]
    I = 5000[mA]""", """
    R = 10[ohm]
    1/R = 2/10""", [("I = V R", "unit"), ("R = 5/12", "wrong", "upside down"), ("I = 1.2[A]", "carried", "", ["R = 10[ohm]"])])
cases("photon", problem({"h": "6.626e-34 J s|J s", "c": "2.998e8 m/s|m/s", "lambda": "532 nm|nm", "E": "|J"}, ["E = h c/lambda"], ["E"]), """
    E = 3.73e-19[J]
    E = 2.33[eV]
    E = 6.63×10^-34 * 3.00×10^8 / 532×10^-9
    E = 6.626e-34 * 2.998e8 / 532e-9""", "E = 1.2e-27[J]", [("E = 6.626e-34 * 2.998e8 / 532", "wrong|unknown|unit")])
cases("Snell", problem({"theta": "30 deg|deg", "n": "1.5|", "phi": "|deg"}, ["sin(theta) = n sin(phi)"], ["phi"]), """
    sin(phi) = 0.5/1.5
    sin phi = 0.333
    phi = asin(sin(30[deg])/1.5)
    phi = 19.5[deg]
    phi = 19.5
    phi = 0.340[rad]""", "sin phi = 0.75\nphi = 48.6[deg]")
cases("gas", problem({"p": "|Pa", "V": "2.0 L|L", "n": "0.10 mol|mol", "R": "8.314 J/(mol K)|J/(mol K)", "T": "25 degC|degC"}, ["p V = n R T"], ["p"]), """
    p = n R T/V
    p = 0.10*8.314*298/0.0020
    p = 1.24e5[Pa]
    p = 124[kPa]""", "p = 0.10*8.314*25/0.0020\np = 1.04e4[Pa]")

cases("near light speed", problem({"v": "0.8 c|m/s", "c": "3e8 m/s|m/s", "gamma": "|", "t": "|s", "t_0": "2 s|s"},
                                  ["gamma = 1/sqrt(1 - v^2/c^2)", "t = gamma t_0"], ["t"]), "gamma = 1/0.6\ngamma = 5/3\nt = 10/3", "gamma = 0.6")
cases("orbit", problem({"G": "6.674e-11 N m^2/kg^2|N m^2/kg^2", "M": "5.97e24 kg|kg", "r": "6.77e6 m|m", "v": "|m/s", "T": "|s"},
                       ["G M/r^2 = v^2/r", "T = 2 pi r/v"], ["T"]), "v = sqrt(G M/r)\nv = 7.67[km/s]\nT = 92.4[min]\nT^2 = 4 pi^2 r^3/(G M)", "T = 55.5[min]")
cases("trigonometry", problem({"x": "|rad"}, ["2 sin(x)^2 + 3 cos(x) = 0"], ["x"]), "2(1 - cos(x)^2) + 3 cos(x) = 0\n(2 cos x + 1)(cos x - 2) = 0\ncos x = -1/2",
      "cos x = 1/2")
cases("parity", problem({"C": "10||", "S": "100||", "K": "95||", "r": "0.05||", "T": "1||", "P": "||"}, ["C - P = S - K exp(-r T)"], ["P"]),
      "P = C - S + K exp(-r T)\nP = 10 - 100 + 90.37\nP = 0.37", "P = C + S - K exp(-r T)")

# ── algebra and calculus ──
cases("quadratic", problem({"x": "|"}, ["x^2 - 5x + 6 = 0"], ["x"]), """
    (x - 2)(x - 3) = 0
    x = (5 ± sqrt(25 - 24))/2
    x = (5 ± 1)/2
    x = 2 or x = 3
    x = 3, 2
    x^2 = 5x - 6
    x (x - 5) = -6
    (x - 5/2)^2 = 1/4""", """
    (x + 2)(x + 3) = 0
    x = -2 or x = -3
    x = 6""", [("x = 2", "one_of"), ("x^2 - 5x = 6", "wrong", "sign")])
cases("two unknowns", problem({"x": "|", "y": "|"}, ["x + y = 10", "x - y = 4"], ["x", "y"]), """
    2x = 14
    x = 10 - y
    10 - y - y = 4
    x = 7 and y = 3""", "2y = 14\nx = 6")
cases("inequality", problem({"x": "|"}, ["|x - 2| < 3"], ["x"]), "-3 < x - 2 < 3\n-1 < x < 5\nx > -1 and x < 5\nx < 5",
      "x > 5", [("-1 < x < 3", "one_of"), ("-1 <= x <= 5", "wrong|rounded")])
cases("inequality in two parts", problem({"x": "|"}, ["x^2 - 5x + 6 >= 0"], ["x"]), "(x - 2)(x - 3) >= 0\nx <= 2 or x >= 3", "2 <= x <= 3", [("x >= 3", "one_of")])
cases("inequality turned round", problem({"x": "|"}, ["-2x < 6"], ["x"]), "x > -3\n2x > -6", "", [("x < -3", "wrong", "turns round")])
cases("root in an end point", problem({"x": "|"}, ["x^2 < 2"], ["x"]), "-sqrt(2) < x < sqrt(2)\n|x| < 1.41", "")
cases("derivative", problem({"x": "|"}, (), (), "diff(x^2 sin(x), x)"), """
    2x sin(x) + x^2 cos(x)
    x (2 sin x + x cos x)
    diff(x^2 sin(x), x) = 2x sin(x) + x^2 cos(x)
    diff(x^2, x) = 2x""", "2x sin(x) - x^2 cos(x)\ndiff(sin(x), x) = -cos(x)", [("2x cos(x)", "wrong", "product rule")])
cases("chain rule", problem({"x": "|"}, (), (), "diff(exp(-3x^2), x)"), "-6x exp(-3x^2)\n-6x e^(-3x^2)", "6x exp(-3x^2)", [("exp(-3x^2)", "wrong|unknown")])
cases("integral", problem({"x": "|"}, (), (), "int(x exp(x^2), x)"), "1/2 exp(x^2) + C\nexp(x^2)/2", "exp(x^2) + C\nx^2/2 exp(x^2) + C")
cases("area", problem({"A": "|"}, ["A = int(x^2, x, 0, 3)"], ["A"]), "A = 3^3/3 - 0^3/3\nA = 9", "A = 27\nA = 6")
cases("symbols only", problem({"L": "|m", "g": "|m/s^2", "T": "|s", "omega": "|rad/s"}, ["omega = sqrt(g/L)", "T = 2 pi/omega"], ["T"]), """
    T = 2 pi sqrt(L/g)
    T^2 = 4 pi^2 L/g
    g = 4 pi^2 L/T^2""", "T = 2 pi sqrt(2 L/g)\nT^2 = 2 pi L/g", [("T = 2 pi sqrt(g/L)", "wrong|unit")])

# ── chance and options ──
cases("binomial", problem({"n": "5||number of throws", "k": "2||", "p": "0.5||", "P": "||"}, ["P = comb(n, k) p^k (1 - p)^(n - k)"], ["P"]), """
    P = 10 * 0.5^2 * 0.5^3
    P = 10/32
    P = 0.3125
    P = 31.25[percent]""", "P = 0.5^5\nP = 0.25")
cases("spread", problem({"m": "||", "s": "||"}, ["m = mean(2, 4, 9)", "s = sd(2, 4, 9)"], ["s"]), "m = 5\ns = sqrt((9 + 1 + 16)/2)\ns = 3.61", "m = 4\ns = 13")
cases("Black-Scholes", problem({"S": "100||", "K": "105||", "T": "0.5||", "r": "0.03||", "sigma": "0.2||", "C": "||", "d_1": "||", "d_2": "||"},
                               ["d_1 = (ln(S/K) + (r + sigma^2/2) T)/(sigma sqrt(T))", "d_2 = d_1 - sigma sqrt(T)",
                                "C = S N(d_1) - K exp(-r T) N(d_2)"], ["C"]), """
    d_1 = -0.168
    d_1 = (ln(100/105) + (0.03 + 0.2^2/2)*0.5)/(0.2 sqrt(0.5))
    d_2 = -0.310
    C = bs_call(S, K, T, r, sigma)
    C = 4.18""", """
    d_1 = (ln(100/105) + (0.03 + 0.2/2)*0.5)/(0.2 sqrt(0.5))
    C = S N(d_1) - K N(d_2)
    C = 6.6""", [("d_1 = 0.168", "wrong", "sign")])

# ── what can't be used, and what is meant to break it ──
for name, bad in (("no content", None), ("symbols that aren't", {"symbols": [1]}), ("an unreadable relation", problem({"x": "|"}, ["x = (("], ["x"])),
                  ("a value that isn't one", problem({"x": "lots|m"}, ["x = 1"], ["x"]))):
    try:
        Checker(bad)
        check(f"{name} is refused", False)
    except WorkingError:
        check(f"{name} is refused", True)
c = Checker(problem({"x": "|", "y": "|"}, ["x + y = 10", "x - y = 4"], ["x"]))
slowest = 0.0
for _name, _s in LIMITS.items():
    setattr(_working, _name, _s)
for line in ("x = 10^10^10", "x = 200!^2", "x = int(1/x, x, 0, 1)", "x = sum(n^n, n, 1, 10^9)", "x = " + "(" * 200, "", "x = $$$", "hello world", "x" * 5000,
             "x = " + "-" * 300 + "1", "x = diff(diff(diff(x^x^x, x), x), x)"):
    start = time.monotonic()
    got = c.check(line)["verdict"]
    slowest = max(slowest, time.monotonic() - start)
    check(f"'{line[:24]}' can't be decided", got == "unknown", got)
check("and none of it takes long", slowest < 5, round(slowest, 1))
for _name, _s in LIMITS.items():
    setattr(_working, _name, _s * 10)
c = Checker(problem({"x": "|", "y": "|"}, ["x + y = 10"], ["x"]))
check("too few relations: a number is neither right nor wrong", c.check("x = 4")["verdict"] == "unknown", c.check("x = 4"))

# ── how a line is read ──
for text, same in (("v² = u² + as", "v^2 = u^2 + a s"), ("θ = 30°", "theta = 30[deg]"), ("x = 1, 2 or 3", "x = 1 or x = 2 or x = 3"),
                   ("3 × 10^8 v", "3e8 v"), ("sin^2(x)", "(sin(x))^2"), ("as^2", "a s^2"), ("|x|", "abs(x)"), ("√(x)", "sqrt(x)"), ("sin 2x", "sin(2 x)")):
    a, b = ml.parse(text, "u v a s x".split()), ml.parse(same, "u v a s x".split())
    check(f"{text} is {same}", a == b, a)
for text in ("", "2 +", "(x", "x = = 3", "sin", "x = 1 and y = 2 or z = 3", "diff(x^2)"):
    try:
        ml.parse(text, "x")
        check(f"'{text}' can't be read", False)
    except ml.LineError:
        check(f"'{text}' can't be read", True)
print(f"\n{len(FAILS)} failed" if FAILS else "\nall good")
sys.exit(1 if FAILS else 0)
