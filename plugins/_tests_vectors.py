"""
Steps with vectors and matrices.  python -m plugins._tests_vectors

As in _tests_working.py, the one thing that must not happen is a right step called wrong, so besides the cases written by hand there
are a few hundred right lines made from random numbers. numpy does the sums for those, not the code that is tested.
"""
from __future__ import annotations

import sys

import numpy as np

from plugins import _mathline as ml
from plugins import _vectors as ve
from plugins import _working

FAILS: list[str] = []
for _name in ("BUILD_SECONDS", "CHECK_SECONDS", "VARIANT_SECONDS"):         # is it right, not: is this machine quick
    setattr(_working, _name, getattr(_working, _name) * 10)


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def problem(symbols: dict, relations=(), goal=(), goal_expr="") -> dict:
    """symbols: name -> "value | unit | shape"."""
    out = {}
    for name, text in symbols.items():
        value, unit, shape = [x.strip() for x in (text + "||").split("|")][:3]
        out[name] = {"value": value, "unit": unit, "shape": shape, "meaning": ""}
    return {"id": "abc123", "symbols": out, "relations": list(relations), "goal": list(goal), "goal_expr": goal_expr, "steps": []}


def cases(title: str, p: dict, right="", wrong=(), other=()):
    """right: a line each, all of them true. wrong: (line, words of the clue). other: (line, verdicts, words of the clue, earlier lines)."""
    c = ve.checker(p)
    for line in filter(None, (x.strip() for x in right.split("\n"))):
        got = c.check(line)
        check(f"{title}: {line}", got["verdict"] in ("right", "rounded"), f"{got['verdict']}: {got['why']}")
    for line, clue in wrong:
        got = c.check(line)
        check(f"{title}: not {line}", got["verdict"] == "wrong", f"{got['verdict']}: {got['why']}")
        check(f"{title}: {line}: the clue has '{clue}'", clue in got["clue"], got["clue"])
    for line, verdict, *rest in other:
        got = c.check(line, rest[1] if len(rest) > 1 else ())
        check(f"{title}: {line} is {verdict}", got["verdict"] in verdict.split("|"), f"{got['verdict']}: {got['why']}")
        if rest and rest[0]:
            check(f"{title}: {line}: the clue has '{rest[0]}'", rest[0] in got["clue"], got["clue"])
    return c


# ── how it is written ──
AB = {"a": {"shape": "3"}, "b": {"shape": "3"}, "A": {"shape": "2x2"}, "m": {}}
for text, same in (("a × b = [1, 2, 3]", "cross(a, b) = vec(1, 2, 3)"), ("a · b = 2", "dot(a, b) = 2"), ("A = [[1, 2], [3, 4]]", "A = mat(1, 2; 3, 4)"),
                   ("A = [1, 2; 3, 4]", "A = mat(1, 2; 3, 4)"), ("a = (1, 2, 3)[N]", "a = vec(1, 2, 3)[N]"), ("Aᵀ = A", "transpose(A) = A"),
                   ("â = a/|a|", "a_hat = a/|a|"), ("a = 3î − 2k̂", "a = 3 i_hat - 2 k_hat"), ("A⁻¹ A = eye(2)", "A^(-1) A = eye(2)"),
                   ("a = ⟨1, 2, 3⟩", "a = vec(1, 2, 3)"), ("‖a‖ = 2", "|a| = 2"), ("a = 3.0 × 10^4 i_hat", "a = 3.0e4 i_hat")):
    check(f"'{text}' is read", ml.parse(text, AB) == ml.parse(same, AB), ml.parse(text, AB))
check("without vectors nothing is read differently", ml.parse("F = 3 × 2 · m", {"m"}) == ml.parse("F = 3 * 2 * m", {"m"}))
check("a problem's own 'dot' stays a symbol", ml.parse("dot = 3", {"dot"}) == ("rel", (("sym", "dot"), ("num", "3")), ("=",)))
for bad in ("A = mat(1, 2; 3)", "a = vec(", "a = cross(a)", "a × = 3"):
    try:
        ml.parse(bad, AB)
        check(f"'{bad}' can't be read", False)
    except ml.LineError:
        check(f"'{bad}' can't be read", True)
for info, shape in (({"value": "(3, -1, 2) N"}, "3"), ({"value": "[1, 2; 3, 4]"}, "2x2"), ({"value": "[[1, 2, 3], [4, 5, 6]]"}, "2x3"), ({"value": "3.0 m/s"}, ""),
                    ({"value": "3 i_hat + 4 j_hat"}, "3"), ({"value": "", "shape": "3x1"}, "3"), ({"value": "", "shape": "2×2"}, "2x2"), ({"value": ""}, ""),
                    ({"value": "", "shape": "99"}, ""), ({"value": "5 kg", "shape": "3"}, "")):
    check(f"the shape of {info}", ve.shape_of(info) == shape, ve.shape_of(info))
check("without vectors it is the plain checker", type(ve.checker(problem({"x": ""}, ["2 x = 4"], ["x"]))) is _working.Checker)

# ── vectors ──
c = cases("cross", problem({"a": "(1, 2, 3)", "b": "(4, 5, 6)", "n": "||3"}, ["n = cross(a, b)"], ["n"]), """
    n = a × b
    n = -b × a
    n = (2*6 - 3*5, 3*4 - 1*6, 1*5 - 2*4)
    n = (-3, 6, -3)
    n = -3 i_hat + 6 j_hat - 3 k_hat
    a × b = 3 (-1, 2, -1)
    |n| = sqrt(54) = 7.35
    n · a = 0
    n_x = -3
    a · b = 32
    cos(angle(a, b)) = 32/(sqrt(14) sqrt(77))
    a^2 = 14
    2a - b = (-2, -1, 0)""", [
    ("n = (3, -6, 3)", "order in a cross product"), ("n = (-3, -6, -3)", "middle component"), ("n = (-3, 6, -2)", "z component"),
    ("n = b × a", "order"), ("a × b = b × a", "order"), ("a · b = 24", "sign in the dot product"), ("|a| = 6", "sum of the squares"),
    ("|a| = 14", "square root"), ("a + 3 = b", "can't be added"), ("n = 5", "single number"), ("a = (1, 2, 3, 4)", "different sizes")], [
    ("|n| = 9", "carried", "", ["n = (-3, 6, -6)"]), ("|a × b| = 7", "carried|rounded", "", ["a × b = (-3, 6, -2)"]),
    ("c = b - a", "unknown"), ("c = (3, 3, 3)", "right", "", ["c = b - a"]), ("c = (3, 3, 4)", "wrong", "z component", ["c = b - a"]),
    ("w = 3 q", "unknown"), ("n < a", "wrong"), ("q × a = b", "unknown")])
check("cross: the value", c.value("n")["text"] == "(-3, 6, -3)" and c.solved, c.value("n"))
check("cross: this is the answer", c.check("n = (-3, 6, -3)")["goal"] and not c.check("n = a × b")["goal"] and not c.check("a · b = 32")["goal"])
check("cross: the answer in three lines", [r["goal"] for r in c.check_all(["n_x = -3", "n_y = 6", "n_z = -3"])["lines"]] == [False, False, True])
check("cross: arrows for the drawing", c.check("n = a × b")["tree"][1][0] == ("call", "arrow", (("sym", "n"),)))
r = c.check_all(["n = a × b", "n = (-3, -6, -3)", "|n| = sqrt(54)", "n/|n| = (-3, -6, -3)/sqrt(54)", "n · a = -24"])
check("cross: the first wrong line, and the others carry it", r["first_wrong"] == 1 and [x["verdict"] for x in r["lines"][2:]] == ["right", "carried", "carried"],
      [x["verdict"] for x in r["lines"]])
c = cases("work", problem({"F": "(3, 4) N|N", "d": "5 i_hat m|m", "W": "|J", "theta": "|deg"},
                          ["W = dot(F, d)", "cos(theta) = dot(F, d)/(norm(F) norm(d))"], ["W"]), """
    W = F · d
    W = F d cos(theta)
    W = 3*5 + 4*0 = 15[J]
    |F| = 5[N]
    F = 5[N]
    theta = 53.1[deg]""", [("W = 35[J]", ""), ("|F| = 7[N]", "sum of the squares")], [("W = 15[N]", "unit"), ("W = 25[J]", "wrong")])
cases("throw", problem({"v_0": "(3, 4) m/s|m/s", "g": "(0, -9.81) m/s^2|m/s^2", "t": "2 s|s", "r": "|m|2", "v": "|m/s|2"},
                       ["v = v_0 + g t", "r = v_0 t + 1/2 g t^2"], ["r"]), """
    v = (3, -15.62)[m/s]
    v = (3, -15.6)
    v_y = v_0y + g_y t
    r = (6, 8)[m] + (0, -19.62)[m]
    r = (6, -11.6)[m]
    r_x = 3*2 = 6[m]
    |v| = 15.9[m/s]""", [("v = (3, 23.6)", "y component"), ("r = (6, -31.2)[m]", "y component")], [("r = (6, -11.6)[s]", "unit")])
cases("torque", problem({"r": "(0.30, 0, 0) m|m", "F": "(0, 20, 0) N|N", "tau": "|N m|3"}, ["tau = cross(r, F)"], ["tau"]), """
    tau = r × F
    tau = (0, 0, 6)[N m]
    tau = 6[N m] k_hat
    tau = |r||F| sin(90)
    tau = 6.0[N m]""", [("tau = F × r", "order")])
cases("unit vector", problem({"a": "(3, 0, 4)", "n": "||3"}, ["n = hat(a)"], ["n"]), """
    |a| = sqrt(9 + 16) = 5
    n = a/|a|
    â = a/5
    n = (0.6, 0, 0.8)
    n = (3/5, 0, 4/5)""", [("n = (3, 0, 4)", "divided by its length")])
cases("letters", problem({"u": "||3", "w": "||3"}, [], [], "cross(u, w) + cross(w, u)"), """
    0
    u × w = -w × u
    |u × w|^2 = |u|^2 |w|^2 - (u · w)^2
    (u + w) · (u - w) = |u|^2 - |w|^2
    u · (u × w) = 0""", [("u × w = w × u", "order"), ("|u + w| = |u| + |w|", "")])
cases("derivative", problem({"t": "|s", "r": "|m|2"}, ["r = vec(3 t^2, 2 t)"], [], "diff(r, t)"), """
    diff(r, t) = (6 t, 2)
    6 t i_hat + 2 j_hat""", [], [("(6 t, 3)", "wrong", "y component"), ("(5 t, 2)", "wrong|unit")])
cases("at right angles", problem({"a": "(1, k, 2)", "b": "(2, -1, 3)", "k": ""}, ["dot(a, b) = 0"], ["k"]), "a · b = 2 - k + 6\n8 - k = 0\nk = 8",
      [("k = -8", "sign")])

# ── matrices ──
c = cases("product", problem({"A": "[1, 2; 3, 4]", "B": "[0, 1; 1, 0]", "C": "||2x2"}, ["C = A B"], ["C"]), """
    C = [1*0 + 2*1, 1*1 + 2*0; 3*0 + 4*1, 3*1 + 4*0]
    C = [2, 1; 4, 3]
    C_12 = 1
    det(A) = 1*4 - 2*3 = -2
    |A| = -2
    A^(-1) = [-2, 1; 1.5, -0.5]
    A^(-1) = -1/2 [4, -2; -3, 1]
    A Aᵀ = [5, 11; 11, 25]
    A^2 = [7, 10; 15, 22]
    (A B)^T = B^T A^T
    det(A B) = det(A) det(B)
    tr(A) = 5
    A I = A""", [
    ("C = [3, 4; 1, 2]", "wrong order"), ("C = [0, 2; 3, 0]", "entry by entry"), ("C = [2, 1; 4, 5]", "row 2, column 2"), ("A^2 = [1, 4; 9, 16]", "entry by entry"),
    ("|A| = 10", "with a minus"), ("A^(-1) = [4, -2; -3, 1]", "determinant is missing"), ("A^(-1) = -1/2 [4, 2; 3, 1]", "off the diagonal"),
    ("A^(-1) = -1/2 [1, -2; -3, 4]", "swap places"), ("A^T = [1, 2; 3, 4]", "rows and columns"), ("A B = B A", "wrong order"), ("A - 3 = B", "identity matrix"),
    ("A (1, 2, 3) = (1, 2)", "can't be multiplied")])
check("product: the value", c.value("C")["text"] == "[2, 1; 4, 3]" and c.check("C = [2, 1; 4, 3]")["goal"], c.value("C"))
c = cases("system", problem({"A": "[2, 1, -1; -3, -1, 2; -2, 1, 2]", "b": "(8, -11, -3)", "x": "||3"}, ["A x = b"], ["x"]), """
    2 x_1 + x_2 - x_3 = 8
    mat(2, 1, -1, 8; -3, -1, 2, -11; -2, 1, 2, -3)
    mat(2, 1, -1, 8; 0, 1/2, 1/2, 1; 0, 2, 1, 5)
    mat(2, 1, -1, 8; 0, 0.5, 0.5, 1; 0, 0, -1, 1)
    x_3 = -1
    x = A^(-1) b
    x = (2, 3, -1)""", [("x = (2, 3, 1)", "entry 3"), ("mat(2, 1, -1, 8; 0, 1/2, 1/2, 1; 0, 2, 1, 6)", "row 3"),
                       ("mat(2, 1, -1, 8; 2, 1, -1, 8; 0, 2, 1, 5)", "row was lost")])
r = c.check_all(["mat(2, 1, -1, 8; 0, 1/2, 1/2, 1; 0, 2, 1, 6)", "mat(2, 1, -1, 8; 0, 1, 1, 2; 0, 2, 1, 6)", "mat(2, 1, -1, 8; 0, 1, 1, 2; 0, 0, -1, 2)"])
check("system: row operations after a slip", [x["verdict"] for x in r["lines"]] == ["wrong", "carried", "carried"], [x["verdict"] for x in r["lines"]])
c = cases("eigenvalues", problem({"A": "[2, 1; 1, 2]", "v": "||2", "lambda": ""}, ["A v = lambda v"], ["lambda", "v"]), """
    det(A - lambda I) = 0
    (2 - lambda)^2 - 1 = 0
    lambda^2 - 4 lambda + 3 = 0
    lambda = 1 or lambda = 3
    v = (1, 1)
    v = (1, -1) or v = (1, 1)
    v = 1/sqrt(2) (1, -1)
    v = s (1, 1)""", [("lambda = 2", ""), ("v = (1, 2)", "eigenvalue times"), ("v = (0, 0)", "zero vector")],
          [("lambda = 3", "one_of"), ("v_1 = v_2", "one_of"), ("v_1 = 2 v_2", "wrong")])
check("eigenvalues: the vectors", c.value("v")["text"] == "any multiple of (1, -1) or (1, 1)" and c.solved, c.value("v"))
c = cases("one eigenvector", problem({"A": "[4, 1; 2, 3]", "v": "||2"}, ["A v = 5 v"], ["v"]), "v = (1, 1)\nv_1 = v_2\n-v_1 + v_2 = 0\nv = (3, 3)",
          [("v = (1, -2)", "eigenvalue times")])
check("one eigenvector: it is solved", c.solved and c.check("v = (1, 1)")["goal"])
cases("inverse", problem({"M": "[2, 0, 1; 1, 3, 2; 1, 1, 2]", "K": "||3x3"}, ["M K = eye(3)"], ["K"]), """
    det(M) = 2(6 - 2) + 1(1 - 3) = 6
    K = M^(-1)
    K = 1/6 [4, 1, -3; 0, 3, -3; -2, -2, 6]
    mat(2, 0, 1, 1, 0, 0; 0, 3, 1.5, -0.5, 1, 0; 1, 1, 2, 0, 0, 1)""", [
    ("det(M) = 10", "middle term"), ("K = [4, 1, -3; 0, 3, -3; -2, -2, 6]", "determinant"), ("K = 1/6 [4, 0, -2; 1, 3, -2; -3, -3, 6]", "rows and columns")])
cases("determinant", problem({}, [], [], "det(mat(1, 2, 3; 4, 5, 6; 7, 8, 10))"), "1(50 - 48) - 2(40 - 42) + 3(32 - 35)\n2 + 4 - 9 = -3\n-3", [("-11", "middle term")])
cases("unknown entries", problem({"A": "[1, 1; 1, -1]", "x": "", "y": ""}, ["A vec(x, y) = vec(5, 1)"], ["x", "y"]), """
    x + y = 5
    mat(1, 1, 5; 0, -2, -4)
    x = 3
    vec(x, y) = (3, 2)""", [("y = 3", "")])
cases("rotation", problem({"theta": "30 deg|deg", "R": "[cos(theta), -sin(theta); sin(theta), cos(theta)]", "p": "(2, 0)", "q": "||2"}, ["q = R p"], ["q"]), """
    det(R) = 1
    R^T = R^(-1)
    q = (2 cos(30), 2 sin(30))
    q = (1.73, 1)""", [("q = (1.73, -1)", "")])
cases("portfolio", problem({"w": "(0.6, 0.4)", "S": "[0.04, 0.01; 0.01, 0.09]", "var_p": "", "sigma_p": ""}, ["var_p = transpose(w) S w", "sigma_p = sqrt(var_p)"],
                           ["sigma_p"]), "S w = (0.028, 0.042)\nvar_p = w^T S w = 0.0336\nsigma_p = 18.3%", [("var_p = 0.0312", "")],
      [("sigma_p = 0.17", "carried", "", ["var_p = 0.0288"])])
cases("least squares", problem({"A": "[1, 0; 1, 1; 1, 2]", "y": "(1, 2, 4)", "c": "||2"}, ["transpose(A) A c = transpose(A) y"], ["c"]),
      "A^T A = [3, 3; 3, 5]\nA^T y = (7, 10)\nc = (5/6, 3/2)\n[3, 3, 7; 0, 2, 3]", [("A c = y", "")])
cases("moving charge", problem({"q": "1.6e-19 C|C", "v": "(2e6, 0, 0) m/s|m/s", "B": "(0, 0, 0.5) T|T", "F": "|N|3"}, ["F = q cross(v, B)"], ["F"]),
      "F = q v × B\n|F| = q v B\nF = q v B\nF = -1.6 × 10^-13[N] ĵ\nv × B = (0, -1e6, 0)[V/m]", [("F = (0, 1.6e-13, 0)[N]", "order")])
cases("triangle", problem({"P": "(1, 0, 0)", "Q": "(0, 2, 0)", "R": "(0, 0, 3)", "n": "||3", "area": ""}, ["n = cross(Q - P, R - P)", "area = 1/2 norm(n)"], ["area"]),
      "PQ = Q - P = (-1, 2, 0)\nPR = (-1, 0, 3)\nn = PQ × PR\nn = (6, 3, 2)\narea = 3.5", [("PQ = (1, -2, 0)", "wrong way round"), ("area = 7", "factor of 2")],
      [("area = 1/2 sqrt(36 + 9 + 16)", "carried", "", ["n = (6, 3, 4)"])])
c = cases("three eigenvalues", problem({"A": "[2, 0, 0; 0, 3, 4; 0, 4, 9]", "v": "||3", "lambda": ""}, ["A v = lambda v"], ["lambda", "v"]),
          "lambda = 1 or lambda = 2 or lambda = 11\nv = (0, 1, 2)\nv = (0, 2, -1)\nv = (1, 0, 0)", [("v = (0, 1, 1)", "eigenvalue times")])
check("three eigenvalues: solved", c.solved and "(0, 1, 2)" in c.value("v")["text"] and "(1, 0, 0)" in c.value("v")["text"], c.value("v"))
for name, p in {"sizes that don't fit": problem({"A": "[1, 2; 3, 4]", "b": "(1, 2, 3)", "x": "||2"}, ["A x = b"], ["x"]),
                "an unreadable relation": problem({"a": "(1, 2)"}, ["a = = 3"], ["a"]),
                "no inverse": problem({"M": "[1, 2; 2, 4]", "K": "||2x2"}, ["M K = eye(2)"], ["K"])}.items():
    try:
        ve.checker(p)
        check(f"{name} is refused", False)
    except _working.WorkingError:
        check(f"{name} is refused", True)
for line in ("", "vec(vec(1, 2), 3) = a", "x" * 5000, "(" * 200, "det(det(A)) = 3", "A^99 = A", "eye(99) = A", "mat() = 3", "inv(0) = A", "a × b × = 2", "vec(1/0, 2) = a"):
    got = ve.checker(problem({"A": "[1, 2; 3, 4]", "a": "(1, 2)"}, ["A a = A a"], ["a"])).check(line)
    check(f"'{line[:24]}' does no harm", got["verdict"] in ("unknown", "wrong"), got)


# ── the same scalar mistake this found: a solution that is zero ──
c = _working.Checker(problem({"x": "", "y": "", "z": ""}, ["3 x + 0.1 y + 2 z = 0.2", "x - 7 y + z = -14", "2 x + 0.7 y - 3 z = 1.4"], ["x", "y", "z"]))
check("a solution that is zero", [c.check(x)["verdict"] for x in ("x = 0", "y = 2", "z = 0")] == ["right"] * 3, c.value("x"))
c = _working.Checker(problem({"m": "|kg", "F": "9.11e-30 N|N", "a": "10 m/s^2|m/s^2"}, ["F = m a"], ["m"]))
check("a tiny mass is not zero", c.check("m = 9.11e-31[kg]")["verdict"] == "right" and c.check("m = 0")["verdict"] == "wrong", c.value("m"))

# ── right lines from random numbers: none may be called wrong; and a changed entry must be noticed ──
rng = np.random.default_rng(20)


def text(a, digits=None) -> str:
    a = np.asarray(a, float)
    one = (lambda x: f"{x:.{digits}g}") if digits else (lambda x: f"{x:.10g}")
    if a.ndim == 1:
        return "vec(" + ", ".join(map(one, a)) + ")"
    return "mat(" + "; ".join(", ".join(map(one, row)) for row in a) + ")"


missed = said_wrong = lines = 0
for k in range(45):
    n = 2 + k % 2
    whole = k % 3 > 0
    draw = (lambda *s: rng.integers(-6, 7, s).astype(float)) if whole else (lambda *s: np.round(rng.uniform(-9, 9, s), 1))
    A, B, a, b = draw(n, n), draw(n, n), draw(3), draw(3)
    if abs(np.linalg.det(A)) < 0.5 or not a.any() or not b.any():
        continue
    x = draw(n)
    c = ve.checker(problem({"A": text(A), "B": text(B), "a": text(a), "b": text(b), "r": text(A @ x), "x": f"||{n}"}, ["A x = r"], ["x"]))
    inv = np.linalg.inv(A)
    true = [("A B", A @ B), ("A + 2 B", A + 2 * B), ("A^T B", A.T @ B), ("cross(a, b)", np.cross(a, b)), ("a - 3 b", a - 3 * b), ("x", x), ("A x", A @ x), ("inv(A) r", x)]
    for left, value in true:
        lines += 1
        got = c.check(f"{left} = {text(value)}")
        if got["verdict"] not in ("right", "rounded"):
            said_wrong += 1
            print("     ", left, text(value), got["verdict"], got["why"])
        off = np.array(value, float)
        spot = tuple(rng.integers(0, s) for s in off.shape)
        off[spot] += 1 + abs(off[spot])
        if c.check(f"{left} = {text(off)}")["verdict"] not in ("wrong", "unit"):
            missed += 1
            print("      not noticed:", left, text(off), "for", text(value))
    for line in (f"inv(A) = {text(inv, 4)}", f"det(A) = {np.linalg.det(A):.10g}", f"norm(a) = {np.linalg.norm(a):.4g}", f"dot(a, b) = {a @ b:.10g}", f"tr(A B) = {np.trace(A @ B):.10g}",
                 "cross(a, b) = -cross(b, a)", "(A B)^T = B^T A^T", "dot(a, cross(a, b)) = 0", "inv(A B) = inv(B) inv(A)" if abs(np.linalg.det(B)) > 0.5 else "A - A = 0"):
        lines += 1
        got = c.check(line)
        if got["verdict"] not in ("right", "rounded"):
            said_wrong += 1
            print("     ", line, got["verdict"], got["why"], text(A), text(B), text(a), text(b))
check(f"{lines} random right lines are right", lines > 400 and not said_wrong, said_wrong)
check("and a changed entry is always noticed", not missed, missed)

print("\nall good" if not FAILS else f"\n{len(FAILS)} failed: " + "; ".join(FAILS))
sys.exit(1 if FAILS else 0)
