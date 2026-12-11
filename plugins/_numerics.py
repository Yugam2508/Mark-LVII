"""
plugins/_numerics.py — the maths behind data_lab, on numpy alone.

No pandas, no scipy, no matplotlib: those are hundreds of megabytes the app does
not ship (see requirements.txt). Everything a quick look at lab data needs fits
in this file:

    describe()      count, mean, std, sem, median, quartiles, min, max, missing
    outliers()      points past 1.5 IQR from the quartiles (Tukey's fences)
    correlation()   Pearson r with its p-value
    fit()           least squares for linear, polynomial, exponential, power,
                    log, gaussian and sine models, weighted by y errors when
                    given, with 1-sigma parameter errors, R^2 and reduced chi^2
    welch()         Welch's t-test for two samples, two-sided p-value

p-values use the regularised incomplete beta function (Numerical Recipes'
continued fraction), so they agree with scipy to about 1e-10.
"""
from __future__ import annotations

import math

import numpy as np


# ── Distributions ─────────────────────────────────────────────────────────────

def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-14:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t: float, dof: float) -> float:
    """P(|T| >= |t|) for Student's t with `dof` degrees of freedom."""
    if not math.isfinite(t):
        return 0.0
    if dof <= 0:
        return float("nan")
    return betainc(dof / 2.0, 0.5, dof / (dof + t * t))


def chi2_sf(chi2: float, dof: float) -> float:
    """P(X >= chi2) for a chi-squared variable — the regularised upper gamma Q(dof/2, chi2/2)."""
    if dof <= 0 or chi2 < 0:
        return float("nan")
    a, x = dof / 2.0, chi2 / 2.0
    if x == 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1.0:                    # series for P, then Q = 1 - P
        ap, s, d = a, 1.0 / a, 1.0 / a
        for _ in range(1000):
            ap += 1.0
            d *= x / ap
            s += d
            if abs(d) < abs(s) * 1e-15:
                break
        return max(0.0, 1.0 - s * math.exp(-x + a * math.log(x) - gln))
    b = x + 1.0 - a                    # continued fraction for Q
    c, d = 1.0 / 1e-300, 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = b + an / c
        c = c if abs(c) > 1e-300 else 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - gln) * h


# ── Descriptive statistics ────────────────────────────────────────────────────

def clean(values) -> np.ndarray:
    a = np.asarray(values, dtype=float)
    return a[np.isfinite(a)]


def describe(values) -> dict:
    raw = np.asarray(values, dtype=float)
    a = raw[np.isfinite(raw)]
    out = {"n": int(a.size), "missing": int(raw.size - a.size)}
    if a.size == 0:
        return out
    q1, med, q3 = np.percentile(a, [25, 50, 75])
    std = float(a.std(ddof=1)) if a.size > 1 else 0.0
    if std <= 1e-12 * max(1.0, float(np.abs(a).max())):
        std = 0.0
    out.update(mean=float(a.mean()), std=std, sem=std / math.sqrt(a.size) if a.size else 0.0,
               median=float(med), q1=float(q1), q3=float(q3),
               min=float(a.min()), max=float(a.max()))
    return out


def outliers(values) -> list[int]:
    """Indices (into the original array) of points outside Tukey's fences."""
    a = np.asarray(values, dtype=float)
    ok = np.isfinite(a)
    if ok.sum() < 4:
        return []
    q1, q3 = np.percentile(a[ok], [25, 75])
    iqr = q3 - q1
    if iqr == 0:
        return []
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    return [int(i) for i in np.nonzero(ok & ((a < lo) | (a > hi)))[0]]


def correlation(x, y) -> tuple[float, float, int]:
    """Pearson r, its two-sided p-value and the number of pairs used."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    n = int(x.size)
    def flat(a): return a.std() <= 1e-12 * max(1.0, float(np.abs(a).max()))
    if n < 3 or flat(x) or flat(y):
        return float("nan"), float("nan"), n
    r = float(np.corrcoef(x, y)[0, 1])
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        return r, 0.0, n
    t = r * math.sqrt((n - 2) / (1 - r * r))
    return r, t_two_sided_p(t, n - 2), n


def welch(a, b) -> dict:
    a, b = clean(a), clean(b)
    if a.size < 2 or b.size < 2:
        return {"error": "each group needs at least two numbers"}
    va, vb = a.var(ddof=1) / a.size, b.var(ddof=1) / b.size
    if va + vb == 0:
        return {"error": "both groups have no spread"}
    t = (a.mean() - b.mean()) / math.sqrt(va + vb)
    dof = (va + vb) ** 2 / (va ** 2 / (a.size - 1) + vb ** 2 / (b.size - 1))
    return {"t": float(t), "dof": float(dof), "p": t_two_sided_p(float(t), float(dof)),
            "mean_a": float(a.mean()), "mean_b": float(b.mean()),
            "diff": float(a.mean() - b.mean()), "diff_err": math.sqrt(va + vb)}


# ── Fitting ───────────────────────────────────────────────────────────────────
# Each model: parameter names, formula text, f(x, p), a starting guess from data
# and an optional check that the data suits it (positive x for log, etc.).

def _f_exp(x, p):   return p[0] * np.exp(p[1] * x) + p[2]
def _f_pow(x, p):   return p[0] * np.power(x, p[1])
def _f_log(x, p):   return p[0] * np.log(x) + p[1]
def _f_gauss(x, p): return p[0] * np.exp(-0.5 * ((x - p[1]) / p[2]) ** 2) + p[3]
def _f_sine(x, p):  return p[0] * np.sin(2 * np.pi * p[1] * x + p[2]) + p[3]


def _g_exp(x, y):
    # Fit log(y - c) for a rough rate, with c just below the smallest y.
    order = np.argsort(x)
    xs, ys = x[order], y[order]
    c = ys.min() - 0.05 * (np.ptp(ys) or 1.0) if ys[-1] > ys[0] else ys.min() - 0.05 * (np.ptp(ys) or 1.0)
    shift = ys - c
    shift[shift <= 0] = 1e-12
    k, lna = np.polyfit(xs, np.log(shift), 1)
    return [float(np.exp(lna)), float(k), float(c)]


def _g_pow(x, y):
    ok = (x > 0) & (y > 0)
    if ok.sum() >= 2:
        b, lna = np.polyfit(np.log(x[ok]), np.log(y[ok]), 1)
        return [float(np.exp(lna)), float(b)]
    return [1.0, 1.0]


def _g_gauss(x, y):
    base = float(np.median(y))
    i = int(np.argmax(np.abs(y - base)))
    amp = float(y[i] - base)
    half = np.abs(y - base) >= abs(amp) / 2
    width = float(np.ptp(x[half])) / 2.355 if half.sum() > 1 else float(np.ptp(x)) / 6 or 1.0
    return [amp, float(x[i]), width or 1.0, base]


def _g_sine(x, y):
    order = np.argsort(x)
    xs, ys = x[order], y[order] - y.mean()
    span = float(xs[-1] - xs[0]) or 1.0
    # Frequency from an evenly resampled FFT.
    grid = np.linspace(xs[0], xs[-1], max(64, xs.size * 4))
    spec = np.abs(np.fft.rfft(np.interp(grid, xs, ys)))
    freqs = np.fft.rfftfreq(grid.size, d=(grid[1] - grid[0]))
    k = int(np.argmax(spec[1:]) + 1) if spec.size > 1 else 1
    f = float(freqs[k]) if freqs[k] > 0 else 1.0 / span
    amp = float(np.sqrt(2) * ys.std()) or 1.0
    best = min(np.linspace(0, 2 * np.pi, 16, endpoint=False),
               key=lambda ph: float(np.sum((amp * np.sin(2 * np.pi * f * xs + ph) - ys) ** 2)))
    return [amp, f, float(best), float(y.mean())]


MODELS = {
    "linear":      {"params": ["m", "c"], "formula": "y = m*x + c", "poly": 1},
    "quadratic":   {"params": ["a", "b", "c"], "formula": "y = a*x^2 + b*x + c", "poly": 2},
    "cubic":       {"params": ["a", "b", "c", "d"], "formula": "y = a*x^3 + b*x^2 + c*x + d", "poly": 3},
    "proportional": {"params": ["k"], "formula": "y = k*x", "poly": "through0"},
    "exponential": {"params": ["A", "k", "c"], "formula": "y = A*exp(k*x) + c", "f": _f_exp, "guess": _g_exp},
    "power":       {"params": ["A", "n"], "formula": "y = A*x^n", "f": _f_pow, "guess": _g_pow,
                    "need": "positive x"},
    "log":         {"params": ["a", "b"], "formula": "y = a*ln(x) + b", "f": _f_log,
                    "guess": lambda x, y: [1.0, 0.0], "need": "positive x"},
    "gaussian":    {"params": ["A", "mu", "sigma", "c"], "formula": "y = A*exp(-(x-mu)^2/(2 sigma^2)) + c",
                    "f": _f_gauss, "guess": _g_gauss},
    "sine":        {"params": ["A", "f", "phi", "c"], "formula": "y = A*sin(2 pi f x + phi) + c",
                    "f": _f_sine, "guess": _g_sine},
}
ALIASES = {"line": "linear", "straight": "linear", "lin": "linear", "poly2": "quadratic",
           "parabola": "quadratic", "poly3": "cubic", "exp": "exponential", "decay": "exponential",
           "growth": "exponential", "powerlaw": "power", "power law": "power", "logarithmic": "log",
           "ln": "log", "gauss": "gaussian", "normal": "gaussian", "peak": "gaussian",
           "sin": "sine", "sinusoid": "sine", "oscillation": "sine", "cos": "sine",
           "through origin": "proportional", "origin": "proportional", "direct": "proportional"}


def model_name(text: str) -> str | None:
    t = (text or "").strip().lower()
    if not t or t == "auto":
        return "auto"
    if t in MODELS:
        return t
    if t in ALIASES:
        return ALIASES[t]
    for k, v in ALIASES.items():
        if k in t:
            return v
    for k in MODELS:
        if k in t:
            return k
    return None


def _jacobian(f, x, p, step=1e-6):
    p = np.asarray(p, float)
    f0 = f(x, p)
    J = np.empty((x.size, p.size))
    for j in range(p.size):
        h = step * max(1.0, abs(p[j]))
        q = p.copy()
        q[j] += h
        J[:, j] = (f(x, q) - f0) / h
    return J


def _lm(f, x, y, w, p0, iters=200):
    """Levenberg–Marquardt on sum(w*(y-f)^2). Returns params, covariance (unscaled), chi2."""
    p = np.asarray(p0, float)
    lam = 1e-3
    with np.errstate(all="ignore"):
        r = (y - f(x, p)) * np.sqrt(w)
        chi = float(r @ r) if np.all(np.isfinite(r)) else np.inf
        for _ in range(iters):
            J = _jacobian(f, x, p) * np.sqrt(w)[:, None]
            if not np.all(np.isfinite(J)):
                break
            A = J.T @ J
            g = J.T @ r
            improved = False
            for _ in range(30):
                try:
                    dp = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-12), g)
                except np.linalg.LinAlgError:
                    lam *= 10
                    continue
                q = p + dp
                rq = (y - f(x, q)) * np.sqrt(w)
                cq = float(rq @ rq) if np.all(np.isfinite(rq)) else np.inf
                if cq < chi:
                    done = (chi - cq) < 1e-12 * max(chi, 1e-300)
                    p, r, chi = q, rq, cq
                    lam = max(lam / 10, 1e-12)
                    improved = True
                    break
                lam *= 10
            if not improved or done:
                break
        J = _jacobian(f, x, p) * np.sqrt(w)[:, None]
        try:
            cov = np.linalg.pinv(J.T @ J)
        except np.linalg.LinAlgError:
            cov = np.full((p.size, p.size), np.nan)
    return p, cov, chi


def fit(x, y, model: str = "linear", yerr=None) -> dict:
    """Least-squares fit. With `yerr`, parameter errors come from those errors
    (and reduced chi^2 tells you whether they were realistic); without, they are
    scaled by the scatter of the residuals, as every spreadsheet does."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    e = None if yerr is None else np.abs(np.asarray(yerr, float))
    ok = np.isfinite(x) & np.isfinite(y)
    if e is not None:
        ok &= np.isfinite(e) & (e > 0)
    m = MODELS[model]
    if m.get("need") == "positive x":
        ok &= x > 0
    x, y = x[ok], y[ok]
    e = e[ok] if e is not None else None
    k = len(m["params"])
    if x.size <= k:
        return {"error": f"a {model} fit needs more than {k} usable points; I found {x.size}"}
    w = np.ones_like(y) if e is None else 1.0 / e ** 2

    poly = m.get("poly")
    if poly == "through0":
        A = x[:, None]
    elif poly:
        A = np.vander(x, poly + 1)
    if poly:
        sw = np.sqrt(w)
        p, *_ = np.linalg.lstsq(A * sw[:, None], y * sw, rcond=None)
        cov = np.linalg.pinv((A * w[:, None]).T @ A)
        f = (lambda xx, pp: np.vander(np.asarray(xx, float), poly + 1) @ pp) if poly != "through0" \
            else (lambda xx, pp: np.asarray(xx, float) * pp[0])
        chi = float(np.sum(w * (y - f(x, p)) ** 2))
    else:
        f = m["f"]
        p, cov, chi = _lm(f, x, y, w, m["guess"](x, y))
        if model == "sine":   # also try a few frequency multiples; sine fits lock onto harmonics
            for mult in (0.5, 2.0, 1.5):
                g = m["guess"](x, y)
                g[1] *= mult
                q, cq, chq = _lm(f, x, y, w, g)
                if chq < chi:
                    p, cov, chi = q, cq, chq
        if model == "gaussian":
            p[2] = abs(p[2])
    dof = x.size - k
    red = chi / dof if dof > 0 else float("nan")
    scale = 1.0 if e is not None else (red if math.isfinite(red) else 1.0)
    errs = np.sqrt(np.clip(np.diag(cov) * scale, 0, None))
    yhat = f(x, p)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    out = {"model": model, "formula": m["formula"], "names": m["params"],
           "params": [float(v) for v in p], "errors": [float(v) for v in errs],
           "r2": 1 - ss_res / ss_tot if ss_tot > 0 else float("nan"),
           "n": int(x.size), "dof": int(dof), "rms": math.sqrt(ss_res / x.size),
           "f": lambda xx, pp=p: f(np.asarray(xx, float), pp), "weighted": e is not None}
    if e is not None:
        out["chi2"] = chi
        out["red_chi2"] = red
        out["p_chi2"] = chi2_sf(chi, dof)
    if not all(math.isfinite(v) for v in out["params"]):
        return {"error": f"the {model} fit did not converge"}
    return out


def auto_fit(x, y, yerr=None) -> dict:
    """Try the simple models and keep the one with the best adjusted R^2 (or reduced
    chi^2 when errors are known) — preferring fewer parameters when they tie."""
    best, best_score = None, -np.inf
    for name in ("proportional", "linear", "quadratic", "exponential", "power", "log", "gaussian", "sine"):
        r = fit(x, y, name, yerr)
        if "error" in r:
            continue
        n, k = r["n"], len(r["params"])
        if "red_chi2" in r and math.isfinite(r["red_chi2"]):
            score = -abs(math.log(max(r["red_chi2"], 1e-12)))
        elif math.isfinite(r["r2"]) and n - k - 1 > 0:
            score = 1 - (1 - r["r2"]) * (n - 1) / (n - k - 1)
        else:
            continue
        score -= 0.002 * k               # a hair of preference for simpler models
        if score > best_score:
            best, best_score = r, score
    return best or {"error": "no model fitted these points"}


# ── Formatting ────────────────────────────────────────────────────────────────

def fmt_pm(value: float, err: float) -> str:
    """'1.234(5)'-style rounding as '1.234 ± 0.005': error to 2 significant
    figures, the value to the same decimal place."""
    if not math.isfinite(value):
        return str(value)
    if not math.isfinite(err) or err <= 0:
        return fmt(value)
    exp = math.floor(math.log10(err)) - 1
    if abs(value) >= 1e5 or abs(value) < 1e-3 and value != 0 or exp > 4 or exp < -6:
        p = math.floor(math.log10(abs(value))) if value else exp
        mant, emant = value / 10 ** p, err / 10 ** p
        d = max(0, p - exp)
        return f"({mant:.{d}f} ± {emant:.{d}f})e{p}"
    d = max(0, -exp)
    return f"{round(value, d):.{d}f} ± {round(err, d):.{d}f}"


def fmt(v: float, sig: int = 4) -> str:
    if v is None or not isinstance(v, (int, float)) or not math.isfinite(v):
        return str(v)
    if v == 0:
        return "0"
    if 1e-3 <= abs(v) < 1e6:
        return f"{v:.{sig}g}"
    return f"{v:.{sig - 1}e}"
