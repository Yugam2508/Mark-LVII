"""
Offline tests for backtests:  python -m plugins._tests_backtest

Known answers: sums done by a separate day-by-day loop, prices built so that only someone who sees the future profits, pure
chance (which must be called chance about as often as it should), and an effect put there on purpose.
"""
from __future__ import annotations

import datetime as dt
import math
import sys
import tempfile
from pathlib import Path

import numpy as np

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import _backtest as bt, markets as mk          # noqa: E402

mk.REPORTS = _tmp
FAILS: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if not cond and str(detail) else ""))
    if not cond:
        FAILS.append(name)


def rule(**k):
    return {**dict.fromkeys((*bt.RULE, "hold", "cost", "since")), **k}


def weekdays(n, start=dt.date(2000, 1, 3)):
    d = np.arange(start.toordinal(), start.toordinal() + n * 2)
    return d[(d - 1) % 7 < 5][:n]


def walk(rng, n, vol=.01, drift=.0003):
    return 100 * np.exp(np.cumsum(rng.normal(drift, vol, n)))


def test_by_hand():
    day = weekdays(8)
    price = np.array([100, 110, 121, 133.1, 146.41, 131.769, 144.9459, 144.9459])
    vix = np.array([10, 35, 35, 10, 10, 10, 10, 10.])
    held = bt.positions(rule(above=30), day, day, bt.condition(rule(above=30), vix))
    # True at closes 1 and 2, so bought at close 2 and sold at close 4: the returns of days 3 and 4.
    check("in from the close after the signal, out at the close after it ends", held.nonzero()[0].tolist() == [3, 4], held)
    e = bt.evaluate(day, price, held, None, 1.0)
    check("two days of 10%, less 1% twice", math.isclose(e["rule"]["wealth"][-1], 1.21 * .99 ** 2, rel_tol=1e-12), e["rule"])
    check("holding pays the cost once", math.isclose(e["hold"]["wealth"][-1], 1.449459 * .99, rel_tol=1e-9), e["hold"])
    check("the holding's worst fall is 10%", math.isclose(e["hold"]["fall"], -10, rel_tol=1e-9), e["hold"]["fall"])
    check("one trade, one case", len(e["trades"]) == 1 and math.isclose(e["trades"][0], (1.21 * .99 ** 2 - 1) * 100) and e["cases"] == 1, e)
    held = bt.positions(rule(move=9, hold=2), day, day, np.array([0, 1, 0, 0, 0, 0, 0, 0], bool))
    check("kept for two days after an event", held.nonzero()[0].tolist() == [3, 4], held)
    ma = bt.condition(rule(average=3), np.array([1, 2, 3, 2, 1, 4.]))
    check("above a 3-day average", ma.tolist() == [False, False, True, False, False, True], ma)
    fall = bt.condition(rule(move=-3), np.array([100, 97, 96, 90.]))
    check("a fall of 3% or more", fall.tolist() == [False, True, False, True], fall)


def test_against_a_loop():
    rng = np.random.default_rng(3)
    for trial in range(20):
        n, r = 400, rule(above=1.0, hold=[None, 5][trial % 2])
        day, price, sig, bills = weekdays(n), walk(rng, n), rng.normal(size=n), np.full(n, 5.0)
        e = bt.evaluate(day, price, bt.positions(r, day, day, bt.condition(r, sig)), bills, .2)
        cash, shares = 1.0, 0.0
        for i in range(n):                       # at each close: interest, then what yesterday's news says
            if i and not shares:
                cash *= 1 + .05 * (day[i] - day[i - 1]) / 360
            back = r["hold"] or 1
            want = i >= 1 and any(sig[j] > 1 for j in range(max(0, i - back), i)) and i < n - 1
            if want and not shares:
                shares, cash = cash * .998 / price[i], 0.0
            elif not want and shares and i < n - 1:
                cash, shares = shares * price[i] * .998, 0.0
        total = cash + shares * price[-1]
        # A sale at close i is booked by the fast version on the day after, so one on the last day but one still counts.
        check(f"same as a day-by-day loop {trial}", math.isclose(total, e["rule"]["wealth"][-1], rel_tol=1e-9), (total, e["rule"]["wealth"][-1]))


def test_no_future():
    rng = np.random.default_rng(5)
    n = 3000
    day, price = weekdays(n), walk(rng, n, drift=0)
    r = rule(move=1.0, hold=1)
    held = bt.positions(r, day, day, bt.condition(r, price))
    e = bt.evaluate(day, price, held, None, 0)
    check("a jump that has happened earns nothing", abs(e["per_day_in"]) < 40, e["per_day_in"])
    # A price that always follows a jump with another the next day: gone by the time one can act.
    jump = np.zeros(n)
    jump[::50], jump[1::50] = .05, .05
    price = 100 * np.cumprod(1 + jump)
    r = rule(move=4.0)
    e = bt.evaluate(day, price, bt.positions(r, day, day, bt.condition(r, price) & (np.arange(n) % 50 == 0)), None, 0)
    check("the day after the signal isn't earned", abs(e["rule"]["wealth"][-1] - 1) < 1e-12, e["rule"]["wealth"][-1])
    for r in (rule(average=20), rule(above=100.0), rule(move=-1.0, hold=7)):
        price = walk(rng, 600, drift=0)
        d = day[:600]
        full = bt.positions(r, d, d, bt.condition(r, price))
        other = np.concatenate([price[:300], price[300:] * rng.uniform(.5, 2, 300)])
        cut = bt.positions(r, d, d, bt.condition(r, other))
        check(f"changing the future changes nothing before it {[k for k in r if r[k]]}", (full[:302] == cut[:302]).all() and (full != cut).any())
    late = bt.positions(rule(above=0.5), day[:10], day[:10], np.arange(10) == 3, lag=2)
    check("late figures wait a day more", late.nonzero()[0].tolist() == [6], late)


def test_calendars():
    day = np.array([10, 11, 12, 16, 17, 18, 19, 40, 41, 42])
    sig = np.array([10, 11, 12, 13, 16, 17, 18])
    true = sig == 13                                     # happened while the asset's market was shut
    held = bt.positions(rule(move=1, hold=1), day, sig, true)
    check("an event on the asset's holiday still counts, once", day[held].tolist() == [18], day[held])
    held = bt.positions(rule(above=1), day, sig, sig == 18)
    check("a signal gone quiet isn't trusted for weeks", day[held].tolist() == [40, 41], day[held])
    check("spells", bt.spells(np.array([1, 1, 0, 1, 0, 0, 0, 1], bool)) == [(0, 1), (3, 3), (7, 7)])
    check("spells joined when close", bt.spells(np.array([1, 1, 0, 1, 0, 0, 0, 1], bool), 2) == [(0, 3), (7, 7)])


def test_luck():
    """On pure chance about 5% of rules may look good at 5%, also when the rule is in on the rough days."""
    rng = np.random.default_rng(11)
    p, rough = [], []
    n = 4000
    day = weekdays(n)
    for _ in range(300):
        calm = np.convolve(rng.normal(size=n + 100), np.ones(101) / 10, "valid")      # slow, like the VIX
        r = rule(above=1.0)
        for out, vol in ((p, np.full(n, .01)), (rough, np.where(calm > 1, .03, .008))):
            price = 100 * np.exp(np.cumsum(rng.normal(0, 1, n) * np.roll(vol, 2)))
            held = bt.positions(r, day, day, calm > 1)
            out.append(bt.evaluate(day, price, held, None, 0)["luck"])
    good = [100 * np.mean(np.array(x) <= bt.LUCK) for x in (p, rough)]
    check("chance is seldom called skill", good[0] <= 8, good)
    check("nor when the rule is in on the rough days", good[1] <= 8, good)
    check("and the test isn't blind", good[0] >= 1, good)
    calm = np.convolve(rng.normal(size=n + 100), np.ones(101) / 10, "valid")
    held = bt.positions(rule(above=1.0), day, day, calm > 1)
    price = 100 * np.exp(np.cumsum(rng.normal(0, .01, n) + .003 * held))
    e = bt.evaluate(day, price, held, None, 0)
    check("an effect that is there is found", e["luck"] < 2, e["luck"])
    check("and measured: .3% a day is 76% a year", abs(e["per_day_in"] - 76) < 25, e["per_day_in"])


class R:
    def __init__(self, data=None, text=""):
        self._d, self.text = data, text
    def json(self): return self._d


N = 6000
DAY = weekdays(N)
_rng = np.random.default_rng(8)
_vix = 18 + np.convolve(_rng.normal(size=N + 60), np.ones(61) / 1.6, "valid")
_spx = walk(_rng, N)
DATA = {"^VIX": ("INDEX", "USD", np.maximum(_vix, 9)), "^GSPC": ("INDEX", "USD", _spx), "^SP500TR": ("INDEX", "USD", _spx * np.exp(np.arange(N) * .00008)),
        "NVDA": ("EQUITY", "USD", walk(_rng, N, .03)), "^STI": ("INDEX", "SGD", walk(_rng, N))}
down = set()


def fake(url, params):
    if "fred" in url:
        if "fred" in down:
            raise OSError("down")
        return R(text="observation_date,X\n" + "\n".join(f"{dt.date.fromordinal(int(d))},{'.' if i % 9 == 0 else 4.0 + (i % 700) / 1000 - .5 * (params['id'] == 'T10Y2Y') * 8.6}"
                                                         for i, d in enumerate(DAY)))
    sym = url.rsplit("/", 1)[1].replace("%5E", "^").replace("%3D", "=")
    if sym in down or sym not in DATA:
        raise mk.NoData("there is no such symbol")
    kind, cur, c = DATA[sym]
    t = [(int(d) - 719163) * 86400 + 52200 for d in DAY]
    close = [None if i == 77 else float(x) for i, x in enumerate(c)]
    return R({"chart": {"error": None, "result": [{
        "meta": {"symbol": sym, "currency": cur, "instrumentType": kind, "gmtoffset": -18000, "shortName": sym, "regularMarketPrice": close[-1],
                 "regularMarketTime": t[-1]}, "timestamp": t, "indicators": {"quote": [{"close": close}], "adjclose": [{"adjclose": close}]}}]}})


def ask(**p):
    return mk.run({"action": "backtest", **p})


def test_conversation():
    mk._get = fake
    r = ask()
    check("asks what", "status=ask" in r, r)
    r = ask(symbol="S&P 500")
    check("asks when", "status=ask" in r and "Buy it when" in r, r)
    r = ask(symbol="S&P 500", signal="vix", above=30)
    check("the question in the docs", "status=done" in r and "Hold S&P 500 while VIX is above 30" in r and "just holding" in r, r)
    check("what was assumed", all(w in r for w in ("next close", "0.1% paid", "my assumption", "Treasury bill", "Dividends reinvested", "at 27")), r)
    check("a chart", any(_tmp.glob("backtest.png")))
    r = ask(above=26)
    check("what about 26?", "Hold S&P 500 while VIX is above 26" in r, r)
    r = ask(hold=63)
    check("and for three months?", "Buy S&P 500 when VIX is above 26, and keep it 63" in r, r)
    r = ask(symbol="NVDA")
    check("and Nvidia?", "Buy NVDA when VIX is above 26" in r and "survived" in r, r)
    r = ask(average=200)
    check("a 200-day average is of the thing itself", "NVDA" in r and "above its 200-day average" in r, r)
    r = ask(symbol="S&P 500", move=-2)
    check("a fall, held a month", "down 2% or more" in r and "because you didn't say" in r, r)
    r = ask(symbol="S&P 500", signal="vix", above=20, below=22, cost=0, since=2010)
    check("between two levels, from 2010", "above 20 and below 22" in r and "Jan 2010" in r and "0% paid" in r, r)
    r = ask(symbol="sti", average=-50)
    check("not in dollars, no dividends", "cash earns nothing" in r and "Without dividends" in r, r)
    r = ask(symbol="S&P 500", signal="yield curve", below=0)
    check("late figures", "second close" in r, r)
    peak = float(np.sort(DATA["^VIX"][2])[-3])
    r = ask(symbol="S&P 500", signal="vix", above=round(peak, 1))
    check("too few cases", "Too few cases to mean anything" in r and "looks this good" not in r, r)
    r = ask(symbol="S&P 500", signal="vix", above=500)
    check("never happened", "status=failed" in r and "never so" in r, r)
    r = ask(symbol="S&P 500", above=1)
    check("always so", "always so" in r, r)
    check("the VIX can't be bought", "can't be bought" in ask(symbol="vix", above=20))
    for bad in (dict(above=30, below=20), dict(move=0), dict(average=1), dict(above=1, hold=0), dict(above=1, cost=50), dict(above="x")):
        r = ask(symbol="S&P 500", **bad)
        check(f"refused: {bad}", "status=done" not in r and "Error" not in r, r)
    bt._kept.clear()
    down.update({"^SP500TR", "fred"})
    r = ask(symbol="S&P 500", signal="vix", above=25)
    check("without dividends or bill rates rather than not at all", "status=done" in r and "Without dividends" in r and "couldn't be fetched" in r, r)
    bt._kept.clear()
    down.update({"^VIX"})
    r = ask(symbol="S&P 500", signal="vix", above=25)
    check("no signal, no answer", "status=failed" in r, r)


if __name__ == "__main__":
    for t in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        t()
    print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(bool(FAILS))
