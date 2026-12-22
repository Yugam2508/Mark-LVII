"""
plugins/_circuit.py — component values and a small linear circuit solver, for circuit_calc.

    value("4.7k") -> 4700.0      value("100nF") -> 1e-7      value("4k7") -> 4700.0
    solve(parse_netlist("V1 in 0 5; R1 in out 1k; R2 out 0 2k")) -> node voltages, currents

Modified nodal analysis with numpy: resistors, capacitors, inductors, voltage and current
sources, and ideal op-amps, at DC or one frequency. No diodes or transistors.
"""
from __future__ import annotations

import math
import re

import numpy as np

_PREFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0,
           "k": 1e3, "K": 1e3, "M": 1e6, "meg": 1e6, "Meg": 1e6, "MEG": 1e6, "G": 1e9}
_UNIT = r"(?:ohms?|Ω|Ω|R|F|H|V|A|W|Hz|S)?"
_NUM = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"

E_SERIES = {
    6: [10, 15, 22, 33, 47, 68],
    12: [10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82],
    24: [10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91],
}
# E96 follows the formula exactly; E24 and below do not.
E_SERIES[96] = [round(100 * 10 ** (i / 96)) for i in range(96)]


def value(text, what: str = "value") -> float:
    """A component value in SI units. 'm' is milli and 'M' is mega, as printed on parts."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    t = str(text or "").strip().replace(" ", "").replace(",", "")
    m = re.fullmatch(r"(\d+)([kKMRr])(\d+)", t)                     # 4k7, 2R2
    if m:
        return float(f"{m[1]}.{m[3]}") * _PREFIX.get(m[2] if m[2] not in "Rr" else "", 1.0)
    m = re.fullmatch(_NUM + r"(meg|Meg|MEG|[fpnuµμmkKMG]?)" + _UNIT, t)
    if not m:
        raise ValueError(f"I can't read the {what} '{text}'")
    return float(m[1]) * _PREFIX[m[2]]


def eng(v: float, unit: str = "", sig: int = 4) -> str:
    """0.0047 'F' -> '4.7 mF'."""
    if v == 0 or not math.isfinite(v):
        return f"{v:g} {unit}".strip()
    e = min(max(int(math.floor(math.log10(abs(v)) / 3 + 1e-12)), -5), 3)
    n = float(f"{v / 10 ** (3 * e):.{sig}g}")
    if abs(n) >= 1000 and e < 3:
        n, e = n / 1000, e + 1
    p = {-5: "f", -4: "p", -3: "n", -2: "µ", -1: "m", 0: "", 1: "k", 2: "M", 3: "G"}[e]
    return f"{n:.{sig}g} {p}{unit}".strip()


def series_values(series: int, lo: float = 1.0, hi: float = 1e7) -> list[float]:
    base = E_SERIES[series]
    top = 100 if series == 96 else 10
    out = []
    for d in range(int(math.floor(math.log10(lo))) - 1, int(math.ceil(math.log10(hi))) + 1):
        out += [float(f"{b / top * 10 ** d:.6g}") for b in base]
    return [v for v in out if lo * (1 - 1e-9) <= v <= hi * (1 + 1e-9)]


def nearest(target: float, series: int = 24) -> float:
    if target <= 0:
        raise ValueError("the value must be positive")
    return min(series_values(series, target / 12, target * 12), key=lambda v: abs(math.log(v / target)))


def best_pair(target: float, series: int, how: str) -> tuple[float, float, float]:
    """(a, b, total) of two standard parts in 'series' or 'parallel' closest to target."""
    vals = series_values(series, target / 1000, target * 1000)
    a = np.array(vals)
    if how == "series":
        want = target - a
        total = lambda x, y: x + y                                   # noqa: E731
    else:
        with np.errstate(divide="ignore"):
            want = 1 / (1 / target - 1 / a)
        total = lambda x, y: x * y / (x + y)                         # noqa: E731
    best = None
    for x, w in zip(vals, want):
        if not (math.isfinite(w) and w > 0):
            continue
        for y in a[np.argsort(np.abs(np.log(a / w)))[:2]]:
            err = abs(total(x, y) - target)
            if best is None or err < best[0] - 1e-12 * target:
                best = (err, max(x, y), min(x, y), total(x, y))
    if best is None:
        raise ValueError("no pair of standard values fits")
    return float(best[1]), float(best[2]), float(best[3])


def best_divider(ratio: float, series: int, total: float = 20e3) -> tuple[float, float, float]:
    """(top, bottom, real ratio) near `total` ohms in all."""
    if not 0 < ratio < 1:
        raise ValueError("the output must be between 0 and the input voltage")
    best = None
    for r2 in series_values(series, max(1.0, total * ratio / 3.2), total * ratio * 3.2):
        r1 = nearest(r2 * (1 - ratio) / ratio, series)
        got = r2 / (r1 + r2)
        score = (round(abs(got - ratio) / ratio, 5), abs(math.log((r1 + r2) / total)))
        if best is None or score < best[0]:
            best = (score, r1, r2, got)
    return best[1], best[2], best[3]


# ── the solver ────────────────────────────────────────────────────────────────

GROUND = {"0", "gnd", "ground"}


def parse_netlist(text: str) -> list[dict]:
    """'V1 in 0 5; R1 in out 1k' -> parts. An op-amp is 'U1 plus minus out'."""
    parts, names = [], set()
    for raw in re.split(r"[;\n]+", text or ""):
        w = raw.split("#")[0].split()
        if not w:
            continue
        name, kind = w[0], w[0][0].upper()
        if kind not in "RCLVIU" or len(w) < 4:
            raise ValueError(f"I can't read the line '{raw.strip()}'; write it like 'R1 in out 1k'")
        if name.lower() in names:
            raise ValueError(f"{name} appears twice")
        names.add(name.lower())
        nodes = ["0" if n.lower() in GROUND else n.lower() for n in w[1:4 if kind == "U" else 3]]
        part = {"name": name, "kind": kind, "nodes": nodes}
        if kind != "U":
            v = [x for x in w[3:] if x.lower() not in ("dc", "ac")]
            if not v:
                raise ValueError(f"{name} has no value")
            part["value"] = value(v[0], f"value of {name}")
            if kind in "RCL" and part["value"] <= 0:
                raise ValueError(f"{name} must be positive")
        parts.append(part)
    if not parts:
        raise ValueError("the circuit is empty")
    if not any("0" in p["nodes"] for p in parts):
        raise ValueError("nothing is connected to ground (node 0)")
    return parts


def solve(parts: list[dict], freq: float = 0.0) -> dict:
    """{'v': {node: volts}, 'i': {part: amps from its first node to its second}}, complex at freq > 0."""
    nodes = sorted({n for p in parts for n in p["nodes"]} - {"0"})
    idx = {n: i for i, n in enumerate(nodes)}
    extra = [p for p in parts if p["kind"] in "VLU"]
    n, size = len(nodes), len(nodes) + len(extra)
    A = np.zeros((size, size), complex)
    b = np.zeros(size, complex)
    w = 2 * math.pi * freq

    def stamp(r, c, v):
        if r != "0" and c != "0":
            A[idx[r], idx[c]] += v

    for p in parts:
        if p["kind"] in "RC":
            y = 1 / p["value"] if p["kind"] == "R" else 1j * w * p["value"]
            a, c = p["nodes"]
            stamp(a, a, y); stamp(c, c, y); stamp(a, c, -y); stamp(c, a, -y)
        elif p["kind"] == "I":                      # flows from the first node through the source
            a, c = p["nodes"]
            if a != "0":
                b[idx[a]] -= p["value"]
            if c != "0":
                b[idx[c]] += p["value"]
    for k, p in enumerate(extra):
        row = n + k
        if p["kind"] == "U":
            plus, minus, out = p["nodes"]
            if out != "0":
                A[idx[out], row] += 1
            for node, s in ((plus, 1), (minus, -1)):
                if node != "0":
                    A[row, idx[node]] += s
            continue
        for node, s in zip(p["nodes"], (1, -1)):
            if node != "0":
                A[idx[node], row] += s
                A[row, idx[node]] += s
        if p["kind"] == "V":
            b[row] = p["value"]
        else:
            A[row, row] -= 1j * w * p["value"]
    scale = np.abs(A).max(axis=1)
    if (scale == 0).any() or np.linalg.matrix_rank(A / np.where(scale, scale, 1)[:, None]) < size:
        raise ValueError("this circuit has no single answer: a node is floating, or sources or op-amps conflict")
    x = np.linalg.solve(A, b)
    volts = {"0": 0j, **{m: complex(x[i]) for m, i in idx.items()}}
    amps = {}
    for p in parts:
        if p["kind"] == "I":
            amps[p["name"]] = complex(p["value"])
        elif p["kind"] in "RC":
            d = volts[p["nodes"][0]] - volts[p["nodes"][1]]
            amps[p["name"]] = d / p["value"] if p["kind"] == "R" else d * 1j * w * p["value"]
    for k, p in enumerate(extra):
        amps[p["name"]] = complex(x[n + k])
    return {"v": volts, "i": amps}


# ── resistor colours ──────────────────────────────────────────────────────────

COLOURS = ["black", "brown", "red", "orange", "yellow", "green", "blue", "violet", "grey", "white"]
_ALIAS = {"gray": "grey", "purple": "violet"}
_TOL = {"brown": 1, "red": 2, "green": 0.5, "blue": 0.25, "violet": 0.1, "grey": 0.05, "gold": 5, "silver": 10}


def decode_colours(text: str) -> tuple[float, float]:
    """(ohms, tolerance %) from 3, 4, 5 or 6 bands."""
    bands = [_ALIAS.get(b, b) for b in re.findall(r"[a-z]+", (text or "").lower()) if b not in ("and", "band", "bands")]
    if not 3 <= len(bands) <= 6:
        raise ValueError("a resistor has 3 to 6 colour bands")
    digits = 3 if len(bands) >= 5 else 2
    bad = [b for b in bands[:digits] if b not in COLOURS] + \
          [b for b in bands[digits:digits + 1] if b not in COLOURS + ["gold", "silver"]]
    if bad:
        raise ValueError(f"'{bad[0]}' can't be in that position")
    n = int("".join(str(COLOURS.index(b)) for b in bands[:digits]))
    mult = {"gold": -1, "silver": -2}.get(bands[digits], COLOURS.index(bands[digits]) if bands[digits] in COLOURS else 0)
    tol = 20.0
    if len(bands) > digits + 1:
        if bands[digits + 1] not in _TOL:
            raise ValueError(f"'{bands[digits + 1]}' is not a tolerance band")
        tol = _TOL[bands[digits + 1]]
    return n * 10.0 ** mult, tol


def encode_colours(ohms: float) -> str:
    """The bands to look for: 4-band when two digits are enough, else 5-band 1%."""
    if not 0.1 <= ohms < 1e11:
        raise ValueError("that is outside what colour bands can show")
    for digits, tol in ((2, "gold"), (3, "brown")):
        e = math.floor(math.log10(ohms) + 1e-9) - digits + 1
        n = ohms / 10.0 ** e
        if abs(n - round(n)) < 1e-6 * n and e >= -2:
            mult = {-1: "gold", -2: "silver"}.get(e) or COLOURS[e]
            return ", ".join([COLOURS[int(c)] for c in str(round(n))] + [mult, tol])
    raise ValueError("that value needs more digits than colour bands have")
