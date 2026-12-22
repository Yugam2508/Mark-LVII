"""
Offline tests for option pricing:  python -m plugins._tests_options

The published values are from Haug, "Option Pricing Formulas" (1998), and Ju's (1999) approximation for American
options, as QuantLib's test-suite quotes them (europeanoption.cpp, americanoption.cpp), and from worked examples in
Hull, "Options, Futures, and Other Derivatives". Ju's method is an approximation,
off by up to 3 cents or 0.3% on these, so the tree is also held to a second, independently written one with ten times the steps.
"""
from __future__ import annotations

import datetime as dt
import math
import sys
import tempfile
import time
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import _options as op, markets as mk          # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def near(name: str, got: float, want: float, tol: float) -> None:
    check(name, abs(got - want) <= tol, f"got {got:.6g}, published {want:.6g}")


# kind, strike, spot, yield, rate, years, volatility, value
HAUG = [
    ("call", 65, 60, 0, .08, .25, .30, 2.1334), ("put", 95, 100, .05, .10, .5, .20, 2.4648),
    ("put", 19, 19, .10, .10, .75, .28, 1.7011), ("call", 19, 19, .10, .10, .75, .28, 1.7011),
    ("call", 1.6, 1.56, .08, .06, .5, .12, .0291), ("put", 70, 75, .05, .10, .5, .35, 4.0870),
    ("call", 100, 90, .10, .10, .1, .15, .0205), ("call", 100, 110, .10, .10, .5, .35, 15.3086),
    ("put", 100, 90, .10, .10, .1, .15, 9.9210), ("put", 100, 110, .10, .10, .1, .25, .4551)]
JU = [("put", 35, 40, 0, .0488, .3333, .2, .201), ("put", 40, 40, 0, .0488, .5833, .2, 1.984),
      ("put", 45, 40, 0, .0488, .0833, .2, 5.000), ("put", 45, 40, 0, .0488, .5833, .3, 6.231),
      ("put", 40, 40, 0, .0488, .3333, .4, 3.381), ("put", 45, 40, 0, .0488, .5833, .4, 7.367),
      ("call", 100, 80, .07, .03, 3, .2, 2.605), ("call", 100, 100, .07, .03, 3, .2, 9.065),
      ("call", 100, 120, .07, .03, 3, .4, 32.709), ("call", 100, 100, .03, .07, 3, .3, 23.402)]


def plain_tree(kind, s, k, t, r, q, vol, n):
    """Cox, Ross and Rubinstein's tree, as in the textbooks."""
    import numpy as np
    h = t / n
    u = math.exp(vol * math.sqrt(h))
    p, disc, w = (math.exp((r - q) * h) - 1 / u) / (u - 1 / u), math.exp(-r * h), 1 if kind == "call" else -1
    v = np.maximum(w * (s * u ** (2.0 * np.arange(n + 1) - n) - k), 0)
    for i in range(n - 1, -1, -1):
        v = np.maximum(disc * (p * v[1:] + (1 - p) * v[:-1]), w * (s * u ** (2.0 * np.arange(i + 1) - i) - k))
    return float(v[0])


def test_published_prices():
    for kind, k, s, q, r, t, v, want in HAUG:
        near(f"Haug {kind} {k}/{s}", op.european(kind, s, k, t, r, q, v), want, 1e-4)
        near("  the tree agrees", op.tree(kind, s, k, t, r, q, v, american=False), want, 3e-4)
    for kind, k, s, q, r, t, v, want in JU:
        near(f"Ju American {kind} {k}/{s}", op.value(kind, s, k, t, r, q, v, True), want, max(.012 if t < 1 else .03, .003 * want))
    for a in (("put", 40, 45, .5833, .0488, 0, .4), ("call", 80, 100, 3, .03, .07, .2),
              ("call", 100, 100, 3, .07, .03, .3), ("call", 120, 100, 3, .03, .07, .4)):
        want = (plain_tree(*a, 3000) + plain_tree(*a, 3001)) / 2
        near(f"a plain 3000-step tree agrees {a[0]} {a[2]}/{a[1]}", op.value(*a, True), want, .001 * want)
    near("Hull call", op.european("call", 42, 40, .5, .10, 0, .20), 4.76, .005)
    near("Hull put", op.european("put", 42, 40, .5, .10, 0, .20), .81, .005)
    near("Hull index option", op.european("call", 930, 900, 2 / 12, .08, .03, .20), 51.83, .005)
    near("Hull American put", op.value("put", 50, 50, 5 / 12, .10, 0, .40, True), 4.28, .005)


def test_published_greeks():
    near("delta call", op.greeks("call", 105, 100, .5, .10, .10, .36)["delta"], .5946, 1e-4)
    near("delta put", op.greeks("put", 105, 100, .5, .10, .10, .36)["delta"], -.3566, 1e-4)
    near("gamma", op.greeks("put", 55, 60, .75, .10, 0, .30)["gamma"], .0278, 1e-4)
    near("vega", op.greeks("call", 55, 60, .75, .10, 0, .30)["vega"], .189358, 1e-6)
    near("theta per day", op.greeks("put", 430, 405, 1 / 12, .07, .05, .20)["theta"], -.0855, 1e-4)
    near("rho", op.greeks("call", 72, 75, 1, .09, 0, .19)["rho"], .387325, 1e-6)


def test_consistency():
    """The formulas against each other, across a grid."""
    worst = dict.fromkeys(("parity", "delta", "gamma", "vega", "theta", "rho"), 0.0)
    for k in (80, 100, 125):
        for t in (.1, 1, 3):
            for q in (0, .04):
                a = (100, k, t, .05, q, .25)
                c, p = op.european("call", *a), op.european("put", *a)
                worst["parity"] = max(worst["parity"], abs(c - p - 100 * math.exp(-q * t) + k * math.exp(-.05 * t)))
                for kind in ("call", "put"):
                    real, op.value = op.value, lambda *b: op.european(*b[:7])     # the tree's differences, on the exact price
                    bumped = op.greeks(kind, *a, american=True)
                    op.value = real
                    for name, x in op.greeks(kind, *a).items():
                        worst[name] = max(worst[name], abs(x - bumped[name]) / max(abs(x), 1e-3))
                    check(f"American is worth at least European {kind} {k} {t} {q}",
                          op.value(kind, *a, True) >= op.european(kind, *a) - 2e-3)
    check("put-call parity", worst.pop("parity") < 1e-10)
    check("bumped Greeks match the formulas", max(worst.values()) < .02, worst)
    g = op.greeks("put", 100, 100, 1, .05, 0, .25, True)
    check("American put Greeks are sane", -1 < g["delta"] < 0 < g["gamma"] < .05 and g["vega"] > 0 > g["theta"], g)
    f = [op.european("call", 100, 100, 1, r, r, .25) for r in (.049, .051)]
    near("rho on a future", op.greeks("call", 100, 100, 1, .05, .05, .25, future=True)["rho"], (f[1] - f[0]) / .2, 1e-5)


def test_implied():
    near("Hull implied volatility", op.implied("call", 1.875, 21, 20, .25, .10, 0), .235, 5e-4)
    near("Hull on a currency", op.implied("call", .043, 1.6, 1.6, 4 / 12, .08, .11), .141, 5e-4)
    for american in (False, True):
        for kind in ("call", "put"):
            for v in (.08, .3, 1.5):
                a = (100, 105, .5, .04, .02)
                near(f"there and back {kind} {v} american={american}",
                     op.implied(kind, op.value(kind, *a, v, american), *a, american), v, 1e-5)
    for name, price in (("under the floor", .5), ("over the ceiling", 25)):
        try:
            got = op.implied("call", price, 21, 20, .25, .1, 0)
        except op.BadOption as e:
            got = str(e)
        check(name, isinstance(got, str) and "no volatility" in got, got)


def test_expiry():
    d = dt.date(2026, 12, 22)
    for said, want in {"1 year": 1, "one year": 1, "3 months": .25, "a month": 1 / 12, "45 days": 45 / 365, "0.5": .5, "6m": .5,
                       "one-year": 1, "2027-12-22": 1, "2w": 14 / 365, "18 months": 1.5}.items():
        near(f"expiry {said}", op.years(said, d)[0], want, 1e-12)
    for bad in ("", None, "soon", "2026-12-22", "2020-01-01", "2027-02-30", "0 days", "80 years", "1.2.3 years"):
        try:
            got = op.years(bad, d)
        except op.BadOption:
            got = None
        check(f"refused: {bad!r}", got is None, got)


class R:
    def __init__(self, data=None, text=""):
        self._d, self.text = data, text
    def json(self): return self._d


up = [True]


def fake(url, params):
    if not up[0]:
        raise OSError("down")
    if "fred" in url:
        return R(text=f"observation_date,{params['id']}\n2026-12-20,.\n2026-12-21,4.0\n")
    sym = url.rsplit("/", 1)[1].replace("%5E", "^").replace("%3D", "=")
    last, cur = {"^GSPC": (7000, "USD"), "^VIX": (18, ""), "^VIX3M": (20, ""), "AAPL": (300, "USD"), "SPY": (700, "USD"),
                 "D05.SI": (50, "SGD"), "USDSGD=X": (1.3, "SGD"), "GC=F": (3600, "USD")}[sym]
    now = time.time()
    closes = [last * (1.01 if i % 2 else 1) for i in range(251)]
    pay = {"SPY": 7.0, "AAPL": 3.0}.get(sym)
    return R({"chart": {"error": None, "result": [{
        "meta": {"symbol": sym, "currency": cur, "gmtoffset": 0, "shortName": sym, "regularMarketPrice": last, "regularMarketTime": now},
        "timestamp": [now - 86400 * (250 - i) for i in range(251)], "indicators": {"quote": [{"close": closes}]},
        "events": {"dividends": {"1": {"amount": pay}}} if pay else {}}]}})


def ask(**p):
    return mk.run({"action": "option", **p})


def test_conversation():
    mk._get = fake
    r = ask(kind="put", symbol="S&P 500", out=5, expiry="1 year")
    rate, q = 2 * math.log(1.02), math.log1p(.01)
    want = op.european("put", 7000, 6650, 1, rate, q, .20)
    check("one-year put, 5% out", f"price={want:.2f}" in r and "strike 6,650" in r and "3-month VIX" in r and "SPY" in r, r)
    check("every input is listed", all(w in r for w in ("Spot 7,000", "3.96%", "1.00%", "European style assumed")), r)
    r = ask(kind="call")
    check("and the call?", "strike 7,350" in r and "rest_from_last_option=true" in r, r)
    r = ask(price=500, strike=7000)
    check("now with a price: the volatility comes out", "implied_vol=" in r and "strike 7,000" in r and "realised_21d" in r, r)
    r = ask(kind="put", symbol="AAPL", out=0, expiry="3 months")
    check("a share is American, with its dividend", "American put" in r and "exercise early" in r and "1.00%" in r, r)
    r = ask(kind="call", symbol="D05.SI", out=0, expiry="3 months")
    check("another currency: its rate is asked for", "status=ask" in r and "SGD interest rate" in r, r)
    r = ask(rate=1.5)
    check("and the answer belongs to that option", "D05.SI" in r and "1.5%, as given" in r and "status=done" in r, r)
    r = ask(kind="call", symbol="dollar to sing dollar", strike=1.3, expiry="6 months", vol=5, rate=1.5, dividend=4)
    check("currency", "Foreign interest rate 4%" in r and "status=done" in r, r)
    r = ask(kind="call", symbol="gold", out=0, expiry="6 months")
    check("a future", "Black 1976" in r and "Dividends are" not in r, r)
    check("not on the VIX itself", "status=failed" in ask(kind="call", symbol="vix", strike=20, expiry="1 month"))
    r = ask(kind="call", spot=21, strike=20, expiry="3 months", price=1.875, rate=10)
    check("textbook numbers", "implied_vol=23.45%" in r, r)
    first = dict(kind="call", spot=21, strike=20, expiry="3 months", price=1.88, rate=10, dividend=0, style="european")
    iv = op.implied("call", 1.88, 21, 20, .25, .1, 0)
    for new in ({"kind": "put"}, {"strike": 25}, {"out": 10}, {"expiry": "1 year"}, {"style": "american"}):
        ask(**first)
        r = ask(**new)
        check(f"another contract doesn't keep the old price: {new}", "price=" in r and "implied_vol=" not in r
              and "23.60%, implied by the price of the option before" in r, r)
    ask(**first)
    want = op.european("put", 21, 20, .25, .1, 0, iv)
    check("and the put, at that volatility", f"price={want:.4g}" in ask(kind="put"), want)
    check("and one more step on", "implied by the price" in ask(strike=22))
    ask(**first)
    check("the Greeks of the same one keep it", "implied_vol=23.60%" in ask(kind="call", strike=20))
    check("so does another rate", "implied_vol=" in ask(rate=5) and "Option price 1.88" in ask(rate=5))
    check("a new price is used", "Option price 1, as given" in ask(kind="put", price=1))
    r = ask(kind="call", spot=100, strike=20, expiry="1 month", price=80.2, rate=2)
    check("barely depends on volatility: says so", "loose=true" in r, r)
    check("impossible price", "status=failed" in ask(kind="call", spot=21, strike=20, expiry="3 months", price=.5, rate=10))
    op._last.clear()
    for p in ({}, {"kind": "call"}, {"kind": "call", "spot": 5}, {"kind": "call", "spot": 5, "expiry": "1y"},
              {"kind": "call", "spot": 5, "strike": 5, "expiry": "1y", "rate": 3}, {"kind": "call", "spot": "x"}):
        op._last.clear()
        check(f"asks: {p}", "status=ask" in ask(**p) or "should be a number" in ask(**p), ask(**p))
    check("0.2 for 20% is questioned", "status=failed" in ask(kind="call", spot=5, strike=5, expiry="1y", rate=3, vol=.2))
    up[0] = False
    mk._cache.clear()
    r = ask(kind="call", spot=5, strike=5, expiry="1y", vol=20)
    check("no rate to be had: asks", "status=" in r and "which one should I use" in r, r)
    check("with everything given it needs no internet", "status=done" in ask(kind="call", spot=5, strike=5, expiry="1y", vol=20, rate=3))


def test_after_the_vix():
    day = 86400.0
    t = [day * i for i in range(200)]
    c = [100 * math.exp(.01 * (i % 2)) for i in range(200)]
    got = mk.after_the_vix({"t": t, "c": [30.0] * 100 + [10.0] * 100}, {"t": t, "c": c})
    rv = mk.realised(c)[0]
    check("each day against the 21 after it", got["days"] == 179 and got["said"] == 10 and abs(got["came"] - rv) < .5
          and got["above"] == round(100 * 100 / 179) and got["day"] == dt.date(1970, 1, 1) + dt.timedelta(178), got)
    check("too little to say", mk.after_the_vix({"t": t[:50], "c": c[:50]}, {"t": t[:50], "c": c[:50]}) is None)


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed: {FAILS}" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
