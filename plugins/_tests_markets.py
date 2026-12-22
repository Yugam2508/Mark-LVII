"""
Offline tests for markets:  python -m plugins._tests_markets        (add --live to ask the real services)

A small fake answers in the shapes Yahoo Finance and FRED use.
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

from plugins import markets as mk          # noqa: E402

REAL_GET = mk._get
mk.REPORTS = _tmp
FAILS: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


class R:
    def __init__(self, data=None, text=""):
        self._d, self.text = data, text
    def json(self): return self._d


PRICES: dict = {}
yahoo_up = [True]


def chart(sym, closes, price=None, at=None):
    now = at or time.time()
    ts = [now - 86400 * (len(closes) - 1 - i) for i in range(len(closes))]
    return {"chart": {"error": None, "result": [{"meta": {"symbol": sym, "currency": "USD", "gmtoffset": 0, "shortName": f"{sym} Inc",
            "regularMarketPrice": price or closes[-1], "regularMarketTime": now},
            "timestamp": ts, "indicators": {"quote": [{"close": closes}]}}]}}


def fake(url, params):
    if "fred" in url:
        rows = [f"{dt.date.today() - dt.timedelta(days=3 - i)},{v}" for i, v in enumerate(["15.0", ".", "16.5"])]
        return R(text=f"observation_date,{params['id']}\n" + "\n".join(rows) + "\n")
    if not yahoo_up[0]:
        raise OSError("refused")
    if "search" in url:
        return R({"quotes": [{"symbol": {"Nvidia": "NVDA", "DBS": "D05.SI"}[params["q"]]}]
                  if params["q"] in ("Nvidia", "DBS") else []})
    from urllib.parse import unquote
    sym = unquote(url.rsplit("/", 1)[1])
    if sym not in PRICES:
        raise mk.NoData("there is no such symbol")
    return R(PRICES[sym])


def reset(**prices):
    mk._cache.clear()
    PRICES.clear()
    PRICES.update({"^GSPC": chart("^GSPC", [100, 101, None, 102]), "NVDA": chart("NVDA", [200, 210]), "D05.SI": chart("D05.SI", [50, 51]),
                   "^VIX": chart("^VIX", [18, 20])})
    yahoo_up[0] = True
    mk._get = fake


def test_names():
    reset()
    for said, want in {"the S&P 500": "^GSPC", "VIX": "^VIX", "dollar to sing dollar": "USDSGD=X", "EUR/USD": "EURUSD=X",
                       "gbpusd": "GBPUSD=X", "gold price": "GC=F", "STI": "^STI", "D05.SI": "D05.SI", "Nvidia": "NVDA"}.items():
        check(f"resolve {said}", mk.resolve(said) == want, mk.resolve(said))
    try:
        mk.resolve("qwertyuiop")
        check("unknown name refused", False)
    except mk.NoData:
        check("unknown name refused", True)


def test_quotes():
    reset()
    d = mk.history("^GSPC")
    check("change is against yesterday's close, holes skipped", abs(mk.change(d) - (102 / 101 - 1) * 100) < 1e-9, d)
    r = mk.run({"action": "quote", "symbol": "Nvidia; nonsense"})
    check("one found, one not", "NVDA Inc: 210.00 USD  +5.00%" in r and "nonsense" in r and "status=done" in r, r)
    check("all missing is a failure", "status=failed" in mk.run({"action": "quote", "symbol": "nonsense"}))
    check("the VIX moves in points", mk.line(mk.history("^VIX")) == "VIX: 20.00  +2.00", mk.line(mk.history("^VIX")))
    check("capitals that aren't a ticker are looked up by name", mk.look_up("DBS")["symbol"] == "D05.SI")
    check("a real ticker is taken as typed", mk.look_up("NVDA")["symbol"] == "NVDA")
    check("small prices keep their digits", mk.fmt(0.0140040004) == "0.014" and mk.fmt(0.014137) == "0.01414")
    d = {**d, "at": time.time() - 86400 * 9}
    check("an old price is called old", "old: from" in mk.line(d), mk.line(d))
    mk._cache.clear()
    yahoo_up[0] = False
    d = mk.history("^VIX")
    check("FRED when Yahoo is down", d["source"].startswith("FRED") and d["price"] == 16.5 and d["prev"] == 15.0, d)
    r = mk.run({"action": "quote", "symbol": "NVDA"})
    check("no fallback: says so", "status=failed" in r and "didn't answer" in r, r)


def test_vol():
    reset()
    up, c = True, [100.0]
    for _ in range(80):
        c.append(c[-1] * math.exp(0.01 if up else -0.01))
        up = not up
    rv = mk.realised(c)
    want = 0.01 * math.sqrt(252) * 100 * math.sqrt((1 - (1 / 21) ** 2) * 21 / 20)
    check("realised volatility", abs(rv[-1] - want) < 1e-9 and len(rv) == 60, (rv[-1], want, len(rv)))
    PRICES["^GSPC"] = chart("^GSPC", c)
    r = mk.run({"action": "vol"})
    check("against the VIX", "vix=20.0" in r and "implied_minus_realised" in r, r)
    check("too little history", "status=failed" in mk.run({"action": "vol", "symbol": "NVDA"}))
    check("percentile", mk.percentile([1, 2, 3, 4], 3) == 50)


def test_alerts():
    reset()
    said = []
    from core import addons
    addons.notify = lambda title, text, instruction, **k: said.append(text)
    check("already there: refused", "already above" in mk.run({"action": "alert", "symbol": "vix", "above": 19}))
    check("needs one level", "status=ask" in mk.run({"action": "alert", "symbol": "vix"}))
    r = mk.run({"action": "alert", "symbol": "vix", "above": 25})
    mk.run({"action": "alert", "symbol": "NVDA", "move": 8})
    check("set", "status=done" in r and len(mk._load()["alerts"]) == 2, r)
    check("quiet while nothing happens", mk.check_alerts() == 0 and not said)
    mk._cache.clear()
    PRICES["^VIX"] = chart("^VIX", [20, 26])
    check("goes off", mk.check_alerts() == 1 and "VIX goes above 25" in said[0], said)
    check("once", mk.check_alerts() == 0 and len(mk._load()["alerts"]) == 1)
    mk._cache.clear()
    PRICES["NVDA"] = chart("NVDA", [200, 100], at=time.time() - 86400)
    check("yesterday's price sets nothing off", mk.check_alerts() == 0)
    mk._cache.clear()
    PRICES["NVDA"] = chart("NVDA", [200, 180])
    check("a fall counts as a move", mk.check_alerts() == 1)
    mk.run({"action": "alert", "symbol": "vix", "below": 10})
    check("removed by name", "status=done" in mk.run({"action": "remove_alert", "symbol": "the VIX"}) and not mk._load()["alerts"])


def test_rest():
    reset()
    check("no watchlist, no briefing line", mk.briefing_lines() == [])
    mk.run({"action": "watch", "symbol": "Nvidia"})
    mk.run({"action": "watch", "symbol": "NVDA"})
    check("watched once, and briefed", len(mk._load()["watch"]) == 1 and "NVDA Inc" in mk.briefing_lines()[0])
    r = mk.run({"action": "overview"})
    check("overview with gaps", "shown=5" in r and "missing=5" in r, r)
    r = mk.run({"action": "chart", "symbol": "s&p", "range": "6mo"})
    check("chart", "status=done" in r and any(_tmp.glob("*.png")), r)
    check("unwatch", "status=done" in mk.run({"action": "unwatch", "symbol": "nvda"}) and not mk._load()["watch"])


def live() -> None:
    """Not part of the automatic run: the services are other people's and may refuse a test machine."""
    mk._get = REAL_GET
    mk._cache.clear()
    print(mk.run({"action": "quote", "symbol": "DBS; rupee to sing dollar"}))
    for fn in (mk._yahoo, mk._fred):
        for sym in ("^GSPC", "^VIX", "USDSGD=X"):
            try:
                d = fn(sym, "1y")
                print("live", fn.__name__, mk.line(d), f"({len(d['c'])} days, {d['source']})")
            except Exception as e:
                print("live", fn.__name__, sym, "FAILED:", type(e).__name__, str(e)[:150])
    print(mk.run({"action": "vol"}))
    print(mk.run({"action": "quote", "symbol": "Nvidia; TTF; STI"}))


if __name__ == "__main__":
    if "--live" in sys.argv:
        live()
        sys.exit(0)
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
