"""
plugins/stats_planner.py — planning-stage statistics for an experiment or study.

    "How many subjects per group do I need to detect an effect size of 0.5?"
    "What power do I get with 20 per group and d = 0.6?"
    "Sample size to detect a correlation of 0.3"
    "Sample size for 40% versus 25% success rates"
    "95% confidence interval for these values: 4.1 4.3 3.9 4.4"
    "Confidence interval for 8 out of 10"
    "Combine my error sources: length 0.2%, timing 1.5%, temperature 0.3%"
    "Convert d = 0.5 to a correlation"

Everything is computed here with numpy and the stdlib (no scipy). t-test power
uses the noncentral t distribution, integrated numerically over the chi
distribution of the sample standard deviation, so sample sizes match G*Power
(d = 0.5 -> 64 per group). Proportions use the normal approximation (Fleiss,
no continuity correction) and correlations Fisher's z.
"""
from __future__ import annotations

import math
import re

import numpy as np

from plugins import _numerics as nx

PLUGIN = {
    "name": "stats_planner",
    "description": (
        "Statistics helper for PLANNING an experiment or study, and for quick intervals from a few "
        "numbers. Actions: sample_size (n per group needed for a two-sample, paired or one-sample "
        "t-test, two proportions, or a correlation, at given alpha and power), power (achieved "
        "power for a given n and effect; with no effect, the smallest detectable effect), ci "
        "(confidence interval for a mean from values or mean/sd/n, for a proportion from "
        "successes/n (Wilson), or for a difference of two means), error_budget (combine independent "
        "uncertainty sources in quadrature and show which dominates), effect (convert Cohen's d, "
        "correlation r and odds ratio, and say if small, medium or large). All numbers are computed "
        "exactly, so ALWAYS use this instead of estimating sample sizes or power yourself. To "
        "analyse a data file use data_lab; for unit maths and propagating errors through a formula "
        "use physics_calc."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "sample_size (default) | power | ci | error_budget | effect"},
            "test": {"type": "STRING", "description":
                     "For sample_size/power: two_sample (default), paired, one_sample, proportions, "
                     "correlation. For ci: mean (default), proportion, difference"},
            "effect": {"type": "STRING", "description":
                       "Effect size: Cohen's d for t-tests, r for correlation. For action effect: "
                       "the value to convert, e.g. 'd=0.5', 'r=0.3', 'OR=2.5'"},
            "alpha": {"type": "STRING", "description": "Significance level, default 0.05"},
            "power": {"type": "STRING", "description": "Wanted power, default 0.8"},
            "tails": {"type": "STRING", "description": "2 (default, two-sided) or 1 (one-sided)"},
            "n": {"type": "STRING", "description":
                  "Sample size (per group for two-sample tests; 'n1,n2' for unequal groups). "
                  "For ci of a proportion: number of trials"},
            "mean": {"type": "STRING", "description":
                     "Mean of group 1 (or the mean difference for paired tests, or for ci)"},
            "mean2": {"type": "STRING", "description": "Mean of group 2"},
            "sd": {"type": "STRING", "description": "Standard deviation (of group 1, or common)"},
            "sd2": {"type": "STRING", "description": "Standard deviation of group 2 (ci difference)"},
            "n2": {"type": "STRING", "description": "Size of group 2 (ci difference)"},
            "p1": {"type": "STRING", "description": "Proportion in group 1, e.g. 0.40 or 40%"},
            "p2": {"type": "STRING", "description": "Proportion in group 2"},
            "successes": {"type": "STRING", "description": "For ci of a proportion: number of successes"},
            "values": {"type": "STRING", "description": "For ci: numbers separated by commas or spaces"},
            "values2": {"type": "STRING", "description": "For ci difference: the second group's numbers"},
            "confidence": {"type": "STRING", "description": "Confidence level for ci, default 0.95"},
            "sources": {"type": "STRING", "description":
                        "For error_budget: 'name=value' items separated by commas; a value ending "
                        "in % is relative, e.g. 'length=0.2, timing=1.5%, temp=0.1'"},
            "value": {"type": "STRING", "description":
                      "For error_budget: the measured value, needed to mix absolute and % sources"},
        },
        "required": [],
    },
}


# ── Distributions ─────────────────────────────────────────────────────────────

_erfc = np.frompyfunc(math.erfc, 1, 1)


def norm_cdf(x):
    """Standard normal CDF; works on floats and numpy arrays."""
    if isinstance(x, np.ndarray):
        return 0.5 * _erfc(-x / math.sqrt(2.0)).astype(float)
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def norm_ppf(p: float) -> float:
    """Inverse normal CDF: Acklam's rational approximation plus one Halley step."""
    if not 0.0 < p < 1.0:
        if p == 0.0:
            return -math.inf
        if p == 1.0:
            return math.inf
        raise ValueError("probability must be between 0 and 1")
    a = (-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00)
    b = (-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01)
    c = (-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00)
    d = (7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00)
    lo = 0.02425
    if p < lo:
        q = math.sqrt(-2 * math.log(p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    elif p <= 1 - lo:
        q = p - 0.5
        r = q * q
        x = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
            (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    else:
        q = math.sqrt(-2 * math.log1p(-p))
        x = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    e = norm_cdf(x) - p                       # Halley refinement
    u = e * math.sqrt(2 * math.pi) * math.exp(x * x / 2)
    return x - u / (1 + x * u / 2)


def t_ppf(p: float, dof: float) -> float:
    """Inverse CDF of Student's t, by bisection on the two-sided tail."""
    if not 0.0 < p < 1.0:
        raise ValueError("probability must be between 0 and 1")
    if dof <= 0:
        raise ValueError("degrees of freedom must be positive")
    if p == 0.5:
        return 0.0
    tail = 2 * min(p, 1 - p)                   # wanted P(|T| >= t)
    lo, hi = 0.0, max(10.0, abs(norm_ppf(p)) * 2)
    while nx.t_two_sided_p(hi, dof) > tail:
        hi *= 2
        if hi > 1e12:
            break
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if nx.t_two_sided_p(mid, dof) > tail:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12 * max(1.0, hi):
            break
    t = 0.5 * (lo + hi)
    return t if p > 0.5 else -t


def nct_power(delta: float, dof: float, alpha: float, tails: int = 2) -> float:
    """Power of a t-test with noncentrality `delta`: P(reject) for the noncentral t,
    integrating P(Z + delta > t_c * S) over S = sqrt(chi2_dof / dof)."""
    tc = t_ppf(1 - alpha / tails, dof)
    k = math.sqrt(dof)
    lo, hi = max(0.0, k - 10.0), k + 10.0
    s = np.linspace(lo, hi, 2001)                        # chi variable, chi^2 = s^2
    with np.errstate(divide="ignore"):
        logf = (dof - 1) * np.log(np.where(s > 0, s, 1e-300)) - s * s / 2
    f = np.exp(logf - logf.max())
    f /= np.trapz(f, s) if hasattr(np, "trapz") else np.trapezoid(f, s)
    scale = s / k
    pr = norm_cdf(delta - tc * scale)
    if tails == 2:
        pr = pr + norm_cdf(-delta - tc * scale)
    integ = np.trapz if hasattr(np, "trapz") else np.trapezoid
    return float(min(1.0, max(0.0, integ(pr * f, s))))


# ── Power and sample size ─────────────────────────────────────────────────────

def t_power(d: float, n1: float, n2: float | None, alpha: float, tails: int, kind: str) -> float:
    d = abs(d)
    if kind == "two_sample":
        n2 = n1 if n2 is None else n2
        if n1 < 2 or n2 < 2:
            return float("nan")
        return nct_power(d / math.sqrt(1 / n1 + 1 / n2), n1 + n2 - 2, alpha, tails)
    if n1 < 2:
        return float("nan")
    return nct_power(d * math.sqrt(n1), n1 - 1, alpha, tails)


def prop_power(p1: float, p2: float, n: float, alpha: float, tails: int) -> float:
    za = norm_ppf(1 - alpha / tails)
    pb = (p1 + p2) / 2
    num = abs(p1 - p2) * math.sqrt(n) - za * math.sqrt(2 * pb * (1 - pb))
    return norm_cdf(num / math.sqrt(p1 * (1 - p1) + p2 * (1 - p2)))


def corr_power(r: float, n: float, alpha: float, tails: int) -> float:
    if n <= 3:
        return float("nan")
    za = norm_ppf(1 - alpha / tails)
    z = abs(math.atanh(r)) * math.sqrt(n - 3)
    p = norm_cdf(z - za)
    if tails == 2:
        p += norm_cdf(-z - za)
    return p


def _min_n(power_of, target: float, start: int = 2, cap: int = 10_000_000) -> int | None:
    """Smallest integer n >= start with power_of(n) >= target (power rises with n)."""
    lo, hi = start, max(start + 1, 4)
    while not power_of(hi) >= target:
        lo = hi
        hi *= 2
        if hi > cap:
            return None
    if power_of(lo) >= target:
        return lo
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if power_of(mid) >= target:
            hi = mid
        else:
            lo = mid
    return hi


def sample_size(test: str, *, d=None, p1=None, p2=None, r=None,
                alpha=0.05, power=0.8, tails=2) -> dict:
    za, zb = norm_ppf(1 - alpha / tails), norm_ppf(power)
    if test in ("two_sample", "paired", "one_sample"):
        if not d:
            return {"error": "I need a non-zero effect size d (or the two means and the sd)"}
        kind = "two_sample" if test == "two_sample" else "one"
        approx = (2 if kind == "two_sample" else 1) * ((za + zb) / abs(d)) ** 2
        n = _min_n(lambda m: t_power(d, m, None, alpha, tails, kind) >= power and 1 or 0,
                   1, start=max(2, int(approx * 0.8)))
        if n is None:
            return {"error": "that effect is too small to reach with any practical sample"}
        got = t_power(d, n, None, alpha, tails, kind)
        groups = 2 if kind == "two_sample" else 1
        return {"n": n, "total": n * groups, "groups": groups, "power": got, "approx": approx}
    if test == "proportions":
        if p1 is None or p2 is None or p1 == p2:
            return {"error": "I need two different proportions p1 and p2"}
        if not (0 < p1 < 1 and 0 < p2 < 1):
            return {"error": "proportions must be between 0 and 1"}
        pb = (p1 + p2) / 2
        raw = (za * math.sqrt(2 * pb * (1 - pb)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 \
            / (p1 - p2) ** 2
        n = math.ceil(raw - 1e-9)
        return {"n": n, "total": 2 * n, "groups": 2, "power": prop_power(p1, p2, n, alpha, tails),
                "approx": raw}
    if test == "correlation":
        if r is None or r == 0 or abs(r) >= 1:
            return {"error": "I need a correlation r between -1 and 1, not zero"}
        raw = ((za + zb) / math.atanh(abs(r))) ** 2 + 3
        n = math.ceil(raw - 1e-9)
        return {"n": n, "total": n, "groups": 1, "power": corr_power(r, n, alpha, tails), "approx": raw}
    return {"error": f"I don't know the test '{test}'"}


def detectable_effect(test: str, n1: float, n2: float | None, alpha: float, power: float,
                      tails: int) -> float | None:
    """Smallest d (or r) reaching `power` with the given n."""
    if test == "correlation":
        f = lambda e: corr_power(e, n1, alpha, tails)
        lo, hi = 1e-6, 0.999999
    elif test in ("two_sample", "paired", "one_sample"):
        kind = "two_sample" if test == "two_sample" else "one"
        f = lambda e: t_power(e, n1, n2, alpha, tails, kind)
        lo, hi = 1e-6, 20.0
    else:
        return None
    if not f(hi) >= power:
        return None
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if f(mid) >= power:
            hi = mid
        else:
            lo = mid
    return hi


# ── Confidence intervals ──────────────────────────────────────────────────────

def ci_mean(mean: float, sd: float, n: int, conf: float = 0.95) -> dict:
    if n < 2:
        return {"error": "a confidence interval for a mean needs at least two values"}
    t = t_ppf(1 - (1 - conf) / 2, n - 1)
    half = t * sd / math.sqrt(n)
    return {"lo": mean - half, "hi": mean + half, "est": mean, "half": half, "t": t, "dof": n - 1}


def ci_wilson(k: float, n: float, conf: float = 0.95) -> dict:
    if n <= 0 or k < 0 or k > n:
        return {"error": "successes must be between 0 and the number of trials"}
    z = norm_ppf(1 - (1 - conf) / 2)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z / den * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return {"lo": max(0.0, centre - half), "hi": min(1.0, centre + half), "est": p}


def ci_diff(m1, s1, n1, m2, s2, n2, conf: float = 0.95) -> dict:
    if n1 < 2 or n2 < 2:
        return {"error": "each group needs at least two values"}
    v1, v2 = s1 * s1 / n1, s2 * s2 / n2
    se = math.sqrt(v1 + v2)
    if se == 0:
        return {"error": "both groups have no spread"}
    dof = (v1 + v2) ** 2 / (v1 * v1 / (n1 - 1) + v2 * v2 / (n2 - 1))
    t = t_ppf(1 - (1 - conf) / 2, dof)
    diff = m1 - m2
    return {"lo": diff - t * se, "hi": diff + t * se, "est": diff, "half": t * se, "dof": dof,
            "p": nx.t_two_sided_p(diff / se, dof)}


# ── Error budget ──────────────────────────────────────────────────────────────

def error_budget(sources: list[tuple[str, float, bool]], value: float | None = None) -> dict:
    """sources: (name, size, is_relative_fraction). Returns combined absolute and/or
    relative uncertainty and each source's share of the variance."""
    if not sources:
        return {"error": "no uncertainty sources given"}
    kinds = {rel for _, _, rel in sources}
    if len(kinds) > 1 and not value:
        return {"error": "some sources are percentages and some absolute; give the measured value "
                         "so I can put them on one scale"}
    if len(kinds) == 1 and not value:
        mode = "relative" if kinds.pop() else "absolute"
        sizes = [abs(v) for _, v, _ in sources]
    else:
        mode = "absolute"
        sizes = [abs(v * value) if rel else abs(v) for _, v, rel in sources]
    var = [s * s for s in sizes]
    total = sum(var)
    if total <= 0:
        return {"error": "all the sources are zero"}
    combined = math.sqrt(total)
    rows = sorted(((name, s, v / total) for (name, _, _), s, v in zip(sources, sizes, var)),
                  key=lambda t: -t[2])
    out = {"mode": mode, "combined": combined, "rows": rows, "dominant": rows[0][0],
           "linear_sum": sum(sizes)}
    if value:
        if mode == "absolute":
            out["relative"] = combined / abs(value)
        else:
            out["absolute"] = combined * abs(value)
    return out


# ── Effect sizes ──────────────────────────────────────────────────────────────

def convert_effect(kind: str, x: float) -> dict:
    """From d, r or odds ratio to all three (equal groups; OR via the logistic link)."""
    if kind == "r":
        if not -1 < x < 1:
            raise ValueError("r must be between -1 and 1")
        d = 2 * x / math.sqrt(1 - x * x)
    elif kind == "or":
        if x <= 0:
            raise ValueError("an odds ratio must be positive")
        d = math.log(x) * math.sqrt(3) / math.pi
    else:
        d = x
    r = d / math.sqrt(d * d + 4)
    return {"d": d, "r": r, "or": math.exp(d * math.pi / math.sqrt(3)), "size": classify_d(d)}


def classify_d(d: float) -> str:
    a = abs(d)
    if a < 0.2:
        return "negligible"
    if a < 0.5:
        return "small"
    if a < 0.8:
        return "medium"
    return "large"


def classify_r(r: float) -> str:
    a = abs(r)
    return "negligible" if a < 0.1 else "small" if a < 0.3 else "medium" if a < 0.5 else "large"


# ── Parsing helpers ───────────────────────────────────────────────────────────

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def _num(v) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace("−", "-").replace(",", "") if re.fullmatch(
        r"\s*[-+]?\d{1,3}(,\d{3})+(\.\d+)?\s*", str(v)) else str(v).strip().replace("−", "-")
    m = re.search(_NUM, s)
    return float(m.group()) if m else None


def _prob(v, default: float | None = None) -> float | None:
    """0.05, '5%', '0.8', '80%' or '80' -> fraction."""
    if v is None or str(v).strip() == "":
        return default
    x = _num(v)
    if x is None:
        return default
    if "%" in str(v) or x > 1:
        x /= 100.0
    return x


def _values(v) -> list[float]:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [float(a) for a in v if _num(a) is not None]
    return [float(a) for a in re.findall(_NUM, str(v).replace("−", "-"))]


def _test_name(text: str, params: dict) -> str:
    t = (text or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not t:
        if params.get("p1") not in (None, "") or params.get("p2") not in (None, ""):
            return "proportions"
        eff = str(params.get("effect") or "").lower()
        if eff.startswith("r"):
            return "correlation"
        return "two_sample"
    if "pair" in t or "within" in t or "repeated" in t or "before" in t:
        return "paired"
    if "one" in t and "sample" in t or t in ("single", "one"):
        return "one_sample"
    if "prop" in t or "rate" in t or "percent" in t or "chi" in t or "binom" in t:
        return "proportions"
    if "corr" in t or t in ("r", "pearson"):
        return "correlation"
    if "diff" in t:
        return "difference"
    if t in ("mean", "average"):
        return "mean"
    return "two_sample"


def _effect_d(params: dict, test: str) -> float | None:
    e = _num(params.get("effect"))
    if e is not None:
        return e
    m1, m2, sd = _num(params.get("mean")), _num(params.get("mean2")), _num(params.get("sd"))
    if sd and m1 is not None and m2 is not None:
        return (m2 - m1) / sd
    if sd and m1 is not None and test in ("paired", "one_sample"):
        return m1 / sd
    return None


def _ns(v) -> tuple[float | None, float | None]:
    vals = _values(v)
    if not vals:
        return None, None
    return vals[0], (vals[1] if len(vals) > 1 else None)


def _pct(x: float) -> str:
    return f"{x * 100:.3g}%"


def _show(player, title: str, text: str) -> None:
    if player is None:
        return
    try:
        player.show_content(title, text)
    except Exception:
        pass


# ── Actions ───────────────────────────────────────────────────────────────────

_TEST_LABEL = {"two_sample": "two-sample t-test", "paired": "paired t-test",
               "one_sample": "one-sample t-test", "proportions": "two-proportion test",
               "correlation": "correlation test"}


def _do_sample_size(p: dict, player) -> str:
    test = _test_name(p.get("test"), p)
    alpha, power = _prob(p.get("alpha"), 0.05), _prob(p.get("power"), 0.8)
    tails = 1 if str(p.get("tails") or "2").strip().startswith("1") or "one" in str(p.get("tails") or "").lower() else 2
    if not (0 < alpha < 1 and 0 < power < 1):
        return "Sir, alpha and power must both be between 0 and 1."
    kw = {"alpha": alpha, "power": power, "tails": tails}
    if test == "proportions":
        kw.update(p1=_prob(p.get("p1")), p2=_prob(p.get("p2")))
    elif test == "correlation":
        kw["r"] = _num(p.get("effect"))
    else:
        if test not in _TEST_LABEL:
            test = "two_sample"
        kw["d"] = _effect_d(p, test)
    r = sample_size(test, **kw)
    if "error" in r:
        return f"Sir, {r['error']}."
    label = _TEST_LABEL[test]
    side = "two-sided" if tails == 2 else "one-sided"
    if test == "proportions":
        eff = f"p1 = {nx.fmt(kw['p1'])}, p2 = {nx.fmt(kw['p2'])}"
    elif test == "correlation":
        eff = f"r = {nx.fmt(kw['r'])}"
    else:
        eff = f"d = {nx.fmt(kw['d'])} ({classify_d(kw['d'])})"
    detail = (f"{label}, {eff}\nalpha = {nx.fmt(alpha)} ({side}), target power = {nx.fmt(power)}\n\n"
              f"n = {r['n']}{' per group' if r['groups'] == 2 else ''}\n"
              f"total = {r['total']}\nachieved power = {r['power']:.4f}\n"
              f"normal-approximation n = {r['approx']:.2f}\n")
    if test in ("two_sample", "paired", "one_sample"):
        detail += "\nExact: noncentral t distribution."
    elif test == "proportions":
        detail += "\nNormal approximation (Fleiss), no continuity correction."
    else:
        detail += "\nFisher z approximation."
    detail += "\nAdd a margin for dropouts (n / (1 - dropout rate))."
    _show(player, "SAMPLE SIZE", detail)
    if r["groups"] == 2:
        return (f"You need {r['n']} per group, {r['total']} in total, for {_pct(power)} power at "
                f"alpha {nx.fmt(alpha)} with {eff}.")
    return f"You need {r['n']} {'pairs' if test == 'paired' else 'subjects'} for {_pct(power)} power at alpha {nx.fmt(alpha)} with {eff}."


def _do_power(p: dict, player) -> str:
    test = _test_name(p.get("test"), p)
    if test not in _TEST_LABEL:
        test = "two_sample"
    alpha = _prob(p.get("alpha"), 0.05)
    tails = 1 if str(p.get("tails") or "2").strip().startswith("1") or "one" in str(p.get("tails") or "").lower() else 2
    n1, n2 = _ns(p.get("n"))
    if n1 is None:
        return "Sir, I need the sample size n to work out the power."
    if not 0 < alpha < 1:
        return "Sir, alpha must be between 0 and 1."
    side = "two-sided" if tails == 2 else "one-sided"
    if test == "proportions":
        p1, p2 = _prob(p.get("p1")), _prob(p.get("p2"))
        if p1 is None or p2 is None or not (0 < p1 < 1 and 0 < p2 < 1):
            return "Sir, I need two proportions p1 and p2 between 0 and 1."
        pw = prop_power(p1, p2, n1, alpha, tails)
        eff = f"p1 = {nx.fmt(p1)}, p2 = {nx.fmt(p2)}"
    else:
        e = _num(p.get("effect")) if test == "correlation" else _effect_d(p, test)
        if e is None:
            target = _prob(p.get("power"), 0.8)
            mde = detectable_effect(test, n1, n2, alpha, target, tails)
            if mde is None:
                return "Sir, no effect size reaches that power with this sample."
            name = "r" if test == "correlation" else "d"
            size = classify_r(mde) if name == "r" else classify_d(mde)
            _show(player, "DETECTABLE EFFECT",
                  f"{_TEST_LABEL[test]}, n = {_values(p.get('n'))}\nalpha = {nx.fmt(alpha)} ({side}), "
                  f"power = {nx.fmt(target)}\n\nsmallest detectable {name} = {mde:.4f} ({size})")
            return (f"With n = {nx.fmt(n1)} you can detect {name} = {mde:.3g} ({size}) "
                    f"with {_pct(target)} power.")
        if test == "correlation":
            if not -1 < e < 1:
                return "Sir, a correlation must be between -1 and 1."
            pw = corr_power(e, n1, alpha, tails)
            eff = f"r = {nx.fmt(e)}"
        else:
            kind = "two_sample" if test == "two_sample" else "one"
            pw = t_power(e, n1, n2, alpha, tails, kind)
            eff = f"d = {nx.fmt(e)} ({classify_d(e)})"
    if not math.isfinite(pw):
        return "Sir, that sample is too small to compute a power."
    ns = f"n = {nx.fmt(n1)}" + (f" and {nx.fmt(n2)}" if n2 else (" per group" if test in ("two_sample", "proportions") else ""))
    _show(player, "POWER", f"{_TEST_LABEL[test]}, {eff}, {ns}\nalpha = {nx.fmt(alpha)} ({side})\n\n"
                           f"power = {pw:.4f}\nchance of missing a real effect = {1 - pw:.4f}")
    verdict = "" if pw >= 0.8 else " That is below the usual 80 percent."
    return f"Power is {_pct(pw)} with {ns} and {eff}.{verdict}"


def _do_ci(p: dict, player) -> str:
    conf = _prob(p.get("confidence"), 0.95)
    if not 0 < conf < 1:
        return "Sir, the confidence level must be between 0 and 1."
    test = _test_name(p.get("test"), {})
    vals, vals2 = _values(p.get("values")), _values(p.get("values2"))
    k = _num(p.get("successes"))
    if test == "proportions" or (k is not None and test != "difference"):
        n = _num(p.get("n"))
        if k is None and n is not None and _prob(p.get("p1")) is not None:
            k = _prob(p.get("p1")) * n
        if k is None or n is None:
            return "Sir, for a proportion I need the number of successes and the number of trials."
        r = ci_wilson(k, n, conf)
        if "error" in r:
            return f"Sir, {r['error']}."
        _show(player, "CONFIDENCE INTERVAL",
              f"proportion {nx.fmt(k)}/{nx.fmt(n)} = {r['est']:.4f}\n{_pct(conf)} Wilson interval: "
              f"{r['lo']:.4f} to {r['hi']:.4f}")
        return (f"The proportion is {_pct(r['est'])}, {_pct(conf)} interval {_pct(r['lo'])} to "
                f"{_pct(r['hi'])}.")
    if test == "difference" or vals2 or p.get("mean2") not in (None, ""):
        if len(vals) >= 2 and len(vals2) >= 2:
            a, b = np.asarray(vals), np.asarray(vals2)
            m1, s1, n1 = float(a.mean()), float(a.std(ddof=1)), a.size
            m2, s2, n2 = float(b.mean()), float(b.std(ddof=1)), b.size
        else:
            m1, s1, n1 = _num(p.get("mean")), _num(p.get("sd")), _num(p.get("n"))
            m2, s2, n2 = _num(p.get("mean2")), _num(p.get("sd2")), _num(p.get("n2"))
            s2 = s1 if s2 is None else s2
            n2 = n1 if n2 is None else n2
            if None in (m1, s1, n1, m2, s2, n2):
                return "Sir, for a difference I need both groups' values, or their means, sds and sizes."
        r = ci_diff(m1, s1, n1, m2, s2, n2, conf)
        if "error" in r:
            return f"Sir, {r['error']}."
        _show(player, "CONFIDENCE INTERVAL",
              f"group 1: mean {nx.fmt(m1)}, sd {nx.fmt(s1)}, n {nx.fmt(n1)}\n"
              f"group 2: mean {nx.fmt(m2)}, sd {nx.fmt(s2)}, n {nx.fmt(n2)}\n\n"
              f"difference = {nx.fmt_pm(r['est'], r['half'])} ({_pct(conf)}, Welch, dof {r['dof']:.1f})\n"
              f"interval: {nx.fmt(r['lo'])} to {nx.fmt(r['hi'])}\np = {nx.fmt(r['p'])}")
        zero = "excludes" if r["lo"] > 0 or r["hi"] < 0 else "includes"
        return (f"The difference is {nx.fmt(r['est'])}, {_pct(conf)} interval {nx.fmt(r['lo'])} to "
                f"{nx.fmt(r['hi'])}, which {zero} zero.")
    if len(vals) >= 2:
        a = np.asarray(vals)
        mean, sd, n = float(a.mean()), float(a.std(ddof=1)), int(a.size)
    else:
        mean, sd, n = _num(p.get("mean")), _num(p.get("sd")), _num(p.get("n"))
        if None in (mean, sd, n):
            return "Sir, I need the values, or the mean, standard deviation and n."
        n = int(n)
    r = ci_mean(mean, sd, n, conf)
    if "error" in r:
        return f"Sir, {r['error']}."
    _show(player, "CONFIDENCE INTERVAL",
          f"mean = {nx.fmt(mean)}, sd = {nx.fmt(sd)}, n = {n}\n"
          f"t({r['dof']}) = {r['t']:.4f}\n\n{_pct(conf)} interval: {nx.fmt(r['lo'])} to {nx.fmt(r['hi'])}\n"
          f"mean = {nx.fmt_pm(mean, r['half'])}")
    return f"The mean is {nx.fmt(mean)}, {_pct(conf)} interval {nx.fmt(r['lo'])} to {nx.fmt(r['hi'])}."


def _parse_sources(text) -> list[tuple[str, float, bool]]:
    out = []
    if not text:
        return out
    for i, part in enumerate(re.split(r"[;,\n]+", str(text))):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(.*?)\s*(?:=|:)\s*(.+)$", part)
        name, val = (m.group(1).strip(), m.group(2)) if m else ("", part)
        if not m:
            mm = re.match(r"^(.*?)(" + _NUM + r".*)$", part)
            if mm:
                name, val = mm.group(1).strip(), mm.group(2)
        val = val.replace("±", "").replace("+/-", "")
        x = _num(val)
        if x is None:
            raise ValueError(f"I couldn't read a number in '{part}'")
        rel = "%" in val or "percent" in val.lower()
        if "ppm" in val.lower():
            out.append((name or f"source {i + 1}", x * 1e-6, True))
            continue
        out.append((name or f"source {i + 1}", x / 100.0 if rel else x, rel))
    return out


def _do_budget(p: dict, player) -> str:
    try:
        src = _parse_sources(p.get("sources") or p.get("values"))
    except ValueError as e:
        return f"Sir, {e}."
    value = _num(p.get("value"))
    r = error_budget(src, value)
    if "error" in r:
        return f"Sir, {r['error']}."
    rel = r["mode"] == "relative"
    show = (lambda x: _pct(x)) if rel else (lambda x: nx.fmt(x))
    lines = [f"{'source':<22} {'size':>12} {'share of variance':>18}"]
    for name, size, share in r["rows"]:
        lines.append(f"{name[:22]:<22} {show(size):>12} {share * 100:>17.1f}%")
    lines.append("")
    lines.append(f"combined in quadrature: {show(r['combined'])}")
    lines.append(f"(straight sum, worst case: {show(r['linear_sum'])})")
    if "relative" in r:
        lines.append(f"relative to {nx.fmt(value)}: {_pct(r['relative'])}")
    if "absolute" in r:
        lines.append(f"absolute on {nx.fmt(value)}: {nx.fmt(r['absolute'])}")
    top = r["rows"][0]
    if len(r["rows"]) > 1:
        rest = math.sqrt(sum(s * s for _, s, _ in r["rows"][1:]))
        lines.append(f"\nRemoving '{top[0]}' entirely would leave {show(rest)}.")
    _show(player, "ERROR BUDGET", "\n".join(lines))
    extra = f" ({_pct(r['relative'])})" if "relative" in r else ""
    return (f"Combined uncertainty is {show(r['combined'])}{extra}. The dominant source is "
            f"{top[0]}, at {top[2] * 100:.0f} percent of the variance.")


def _do_effect(p: dict, player) -> str:
    text = str(p.get("effect") or "").strip().lower()
    if not text:
        return "Sir, which effect size should I convert, for example d = 0.5 or r = 0.3?"
    x = _num(text)
    if x is None:
        return "Sir, I couldn't read a number in that effect size."
    if re.search(r"\b(or|odds)", text):
        kind = "or"
    elif re.match(r"^\s*r\b", text) or "corr" in text:
        kind = "r"
    elif re.search(r"\bd\b|cohen|hedges|\bg\b", text):
        kind = "d"
    else:
        kind = _test_name(p.get("test"), {}) == "correlation" and "r" or "d"
    try:
        c = convert_effect(kind, x)
    except ValueError as e:
        return f"Sir, {e}."
    _show(player, "EFFECT SIZE",
          f"Cohen's d = {c['d']:.4f} ({classify_d(c['d'])})\n"
          f"correlation r = {c['r']:.4f} ({classify_r(c['r'])})\n"
          f"odds ratio = {c['or']:.4f}\n\n"
          "Benchmarks (Cohen): d 0.2 / 0.5 / 0.8, r 0.1 / 0.3 / 0.5 for small / medium / large.\n"
          "d <-> r assumes equal groups; d <-> OR uses the logistic link (Chinn 2000).")
    return (f"That is d = {c['d']:.3g}, r = {c['r']:.3g}, odds ratio {c['or']:.3g}: a {c['size']} "
            f"effect.")


ACTIONS = {"sample_size": _do_sample_size, "power": _do_power, "ci": _do_ci,
           "error_budget": _do_budget, "effect": _do_effect}
_ACTION_ALIASES = {"n": "sample_size", "samplesize": "sample_size", "size": "sample_size",
                   "how_many": "sample_size", "confidence": "ci", "interval": "ci",
                   "confidence_interval": "ci", "budget": "error_budget", "errors": "error_budget",
                   "uncertainty": "error_budget", "convert": "effect", "effect_size": "effect",
                   "mde": "power", "detectable": "power"}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = dict(parameters or {})
    a = str(p.get("action") or "sample_size").strip().lower().replace(" ", "_").replace("-", "_")
    a = _ACTION_ALIASES.get(a, a)
    fn = ACTIONS.get(a)
    if fn is None:
        return "Sir, I can do sample_size, power, ci, error_budget or effect."
    try:
        return fn(p, player)
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        return f"Sir, I couldn't compute that: {e}."
    except Exception as e:
        return f"Sir, the statistics planner hit an error: {e}"
