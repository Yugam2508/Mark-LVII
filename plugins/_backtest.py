"""
_backtest.py — how one simple rule would have done, for plugins/markets.py (action=backtest).

    "How would buying the S&P when the VIX is above 30 have done?"
    "What about above 40?"    "And holding for three months each time?"
    "How does staying in only above the 200-day average compare?"

WHAT IT DOES
    A rule watches one price (the signal) and holds one asset, or cash. Without `hold` it is in only while the condition
    is true. With `hold` it buys when the condition comes true and keeps the asset for that many trading days, counted
    again from each new day on which it is true.

NOTHING FROM THE FUTURE
    The condition is read from closing prices of day t and acted on at the close of day t+1, so the first return earned is
    that of t+1 to t+2. A day is needed anyway: the VIX closes after US shares do. What FRED publishes late waits one day
    more. A moving average uses only the days up to t. Conditions are read from prices as they were quoted (corrected for
    splits only), because dividend-adjusted ones contain dividends that hadn't been paid yet.

WHAT IT IS SET AGAINST
    Holding the asset throughout, and luck, in two ways of which the less flattering one is reported:
    - shifted(): the rule's pattern of days in and out is moved to every other starting point in the history (wrapping
      round), which keeps its spells as long and the market's rough patches as clustered as they were.
    - flipped(): each case's gain over an average stretch is given a random sign. A rule that buys in rough markets is in on
      days that swing more than most, which the first way would take for skill; this one doesn't.
    Days inside one spell are nearly the same event, so cases are counted as spells at least three months apart.

LEFT OUT
    Taxes, slippage in a panic, futures roll costs, interest differences between currencies, and the fact that a rule or a
    share is usually picked after seeing how it did. The answer names those that matter for it.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import threading
import time
from pathlib import Path

import numpy as np

from plugins import markets as mk

COST = 0.1                       # percent of the amount, for each purchase and each sale
MOVE_HOLD = 21                   # trading days held after a one-day move, when nobody said
APART = 63                       # trading days between two spells that count as separate cases
FEW, THIN = 10, 30               # cases below which the result means nothing, or little
LUCK = 5                         # percent chance of doing as well by luck: more than this is no evidence
STALE = 7                        # days after which a signal price is too old to act on
KEEP_S = 30 * 60
TOTAL_RETURN = {"^GSPC": "^SP500TR"}      # the index with its dividends put back in
RULE = ("above", "below", "move", "average")
FIELDS = ("symbol", "signal", *RULE, "hold", "cost", "since")

_last: dict = {}
_kept: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


class BadRule(ValueError):
    """A sentence for the user; a question when it has a question mark."""


# ── the rule ──────────────────────────────────────────────────────────────────

def _num(p: dict, key: str) -> float | None:
    v = p.get(key)
    if v is None or v == "":
        return None
    try:
        v = float(str(v).replace(",", "").replace("%", ""))
    except ValueError:
        raise BadRule(f"{key} should be a number") from None
    if not math.isfinite(v):
        raise BadRule(f"{key} should be a number")
    return v


def _with_last(p: dict) -> dict:
    """"What about above 40?" and "and for gold?" are about the test before, with what is new put in."""
    now = {k: p[k] for k in FIELDS if p.get(k) not in (None, "")}
    if not _last or time.monotonic() - _last["at"] > KEEP_S:
        return now
    old, rule = _last["p"], [k for k in RULE if k in now]
    if now.get("symbol") and rule:
        return now                                   # a whole new question
    keep = {k: v for k, v in old.items() if not (rule and k in RULE)}
    if rule and "signal" not in now and set(rule) & {"move", "average"} and not set(rule) & set(old):
        keep.pop("signal", None)                     # from a VIX level to a 200-day average: of the asset itself
    if rule and "hold" not in now and ("move" in rule) != ("move" in old):
        keep.pop("hold", None)
    return {**keep, **now}


def request(p: dict) -> dict:
    """The rule in full, or BadRule."""
    p = _with_last(p)
    if not p.get("symbol"):
        raise BadRule("What would be bought?")
    r = {k: _num(p, k) for k in (*RULE, "hold", "cost", "since")}
    if all(r[k] is None for k in RULE):
        raise BadRule("Buy it when? For example when the VIX is above 30, after a one-day fall of 3%, or above its 200-day average.")
    if r["above"] is not None and r["below"] is not None and r["above"] >= r["below"]:
        raise BadRule("nothing is above the first level and below the second at once")
    if r["move"] == 0:
        raise BadRule("A move of how many percent?")
    if r["average"] is not None and not 2 <= abs(r["average"]) <= 1000:
        raise BadRule("the average should be over 2 to 1000 days")
    if r["hold"] is not None and not 1 <= r["hold"] <= 2520:
        raise BadRule("the holding time should be between 1 and 2520 trading days")
    if r["cost"] is not None and not 0 <= r["cost"] <= 10:
        raise BadRule("the cost should be between 0 and 10 percent")
    r["hold_assumed"] = r["move"] is not None and r["hold"] is None
    if r["hold_assumed"]:
        r["hold"] = MOVE_HOLD
    r["cost_assumed"] = r["cost"] is None
    r["cost"] = COST if r["cost"] is None else r["cost"]
    for k in ("hold", "average", "since"):
        r[k] = int(r[k]) if r[k] is not None else None
    return {**r, "symbol": str(p["symbol"]), "signal": str(p.get("signal") or p["symbol"]), "asked": p}


def words(r: dict, name: str, signal: str) -> str:
    own, parts = name == signal, []
    if r["above"] is not None:
        parts.append(f"above {r['above']:g}")
    if r["below"] is not None:
        parts.append(f"below {r['below']:g}")
    if r["average"] is not None:
        parts.append(f"{'above' if r['average'] > 0 else 'below'} its {abs(r['average'])}-day average")
    if r["move"] is not None:
        parts.append(f"{'up' if r['move'] > 0 else 'down'} {abs(r['move']):g}% or more on the day")
    verb, when, then = ("Buy", "when", f", and keep it {r['hold']} trading days") if r["hold"] else ("Hold", "while", ", and cash otherwise")
    return f"{verb} {name} {when} {'it' if own else signal} is {' and '.join(parts)}{then}"


# ── the prices ────────────────────────────────────────────────────────────────

def _fetch(symbol: str) -> dict:
    """Every daily close there is: {"day": ordinals, "close": as quoted, "total": with dividends, …}."""
    from urllib.parse import quote
    d = {"symbol": symbol, "name": mk._title(symbol), "currency": "", "type": "", "source": "FRED"}
    try:
        if symbol in mk.FRED_ONLY or symbol.startswith("FRED:"):
            raise mk.NoData("only FRED has it")
        res = mk._get(f"{mk.YAHOO}/v8/finance/chart/{quote(symbol, safe='')}",
                      {"period1": 0, "period2": int(time.time()) + 86400, "interval": "1d"}).json()["chart"]["result"][0]
        meta, ind = res["meta"], res["indicators"]
        close = ind["quote"][0].get("close") or []
        total = (ind.get("adjclose") or [{}])[0].get("adjclose") or close
        off = int(meta.get("gmtoffset") or 0) + 3 * 3600      # a bar stamped midnight must not slip a day in summer time
        rows = [(int((t + off) // 86400) + 719163, c, a) for t, c, a in zip(res.get("timestamp") or [], close, total)
                if c and a and c > 0 and a > 0]
        shut = (((meta.get("currentTradingPeriod") or {}).get("regular")) or {}).get("end")
        if rows and shut and time.time() < shut and rows[-1][0] == int((shut - 1 + int(meta.get("gmtoffset") or 0)) // 86400) + 719163:
            rows.pop()                                        # today isn't over, so its price is no close
        d.update(name=mk._title(symbol, meta.get("shortName") or ""), currency=meta.get("currency") or "",
                 type=meta.get("instrumentType") or "", source="Yahoo Finance")
    except Exception as e:
        sid = symbol[5:] if symbol.startswith("FRED:") else mk.FRED_IDS.get(symbol)
        if not sid:
            raise mk.NoData(str(e) if isinstance(e, mk.NoData) else "the price service didn't answer") from e
        try:
            text = mk._get(mk.FRED, {"id": sid, "cosd": "1970-01-01"}).text
        except Exception as e2:
            raise mk.NoData("neither price service answered") from e2
        rows = []
        for x in list(csv.reader(io.StringIO(text)))[1:]:
            try:
                rows.append((dt.date.fromisoformat(x[0]).toordinal(), float(x[1]), float(x[1])))
            except (IndexError, ValueError):
                continue
    rows = sorted({x[0]: x for x in rows}.values())           # one row a day
    if not rows:
        raise mk.NoData(f"there is no history for {d['name']}")
    day, close, total = (np.array(c) for c in zip(*rows))
    return {**d, "day": day.astype(int), "close": close.astype(float), "total": total.astype(float)}


def series(symbol: str) -> dict:
    with _lock:
        hit = _kept.get(symbol)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
    d = _fetch(symbol)
    with _lock:
        if len(_kept) > 12:
            _kept.clear()
        _kept[symbol] = (time.time(), d)
    return d


def _symbol(text: str) -> str:
    return mk.look_up(text)["symbol"] if mk._known(text) is None else mk.resolve(text)


def _gather(symbols: list[str]) -> dict:
    out: dict = {}

    def one(s):
        try:
            out[s] = series(s)
        except Exception as e:
            out[s] = e
    th = [threading.Thread(target=one, args=(s,), daemon=True) for s in symbols]
    for t in th:
        t.start()
    end = time.monotonic() + 20
    for t in th:
        t.join(max(0.0, end - time.monotonic()))
    return dict(out)


# ── the sums ──────────────────────────────────────────────────────────────────

def condition(r: dict, close: np.ndarray) -> np.ndarray:
    """Whether the rule's condition was true at each close, from that close and those before it."""
    ok = np.ones(close.size, bool)
    if r["above"] is not None:
        ok &= close > r["above"]
    if r["below"] is not None:
        ok &= close < r["below"]
    if r["average"] is not None:
        n = abs(r["average"])
        total = np.cumsum(np.concatenate([[0.0], close]))
        mean = np.full(close.size, np.nan)
        mean[n - 1:] = (total[n:] - total[:-n]) / n
        ok &= close > mean if r["average"] > 0 else close < mean      # false while there is no average yet
    if r["move"] is not None:
        ch = np.full(close.size, np.nan)
        ch[1:] = (close[1:] / close[:-1] - 1) * 100
        ok &= ch >= r["move"] if r["move"] > 0 else ch <= r["move"]
    return ok


def positions(r: dict, day: np.ndarray, sig_day: np.ndarray, sig_true: np.ndarray, lag: int = 1) -> np.ndarray:
    """in[i]: whether the asset is held from close i-1 to close i. It rests on signals up to day i-1-lag, no later."""
    at = np.searchsorted(sig_day, day, side="right") - 1             # the last signal known on each of the asset's days
    fresh = (at >= 0) & (day - sig_day[np.maximum(at, 0)] <= STALE)
    if r["hold"]:
        seen = np.concatenate([[0], np.cumsum(sig_true)])[at + 1]    # an event on the asset's holiday still counts
        event = np.diff(seen, prepend=seen[0]) > 0
        event[0] = fresh[0] and bool(sig_true[at[0]]) if at[0] >= 0 else False
        last = np.maximum.accumulate(np.where(event, np.arange(day.size), -10 ** 9))
        want = np.arange(day.size) - last < r["hold"]
    else:
        want = fresh & sig_true[np.maximum(at, 0)]
    held = np.zeros(day.size, bool)
    held[1 + lag:] = want[:-(1 + lag)]
    return held


def spells(held: np.ndarray, apart: int = 0) -> list[tuple[int, int]]:
    """[first, last] of each stretch held, stretches less than `apart` days from the one before joined to it."""
    edge = np.diff(np.concatenate([[0], held.astype(int), [0]]))
    out: list[tuple[int, int]] = []
    for a, b in zip(np.flatnonzero(edge == 1), np.flatnonzero(edge == -1) - 1):
        if out and a - out[-1][1] <= apart:
            out[-1] = (out[-1][0], int(b))
        else:
            out.append((int(a), int(b)))
    return out


def shifted(held: np.ndarray, excess: np.ndarray) -> float:
    """Percent of all starting points at which the same pattern of days earned at least as much over cash."""
    n = held.size
    x = held.astype(float)
    sums = np.fft.irfft(np.conj(np.fft.rfft(x)) * np.fft.rfft(excess), n)     # sums[k] = Σ x[i]·excess[i+k]
    return 100 * float(np.mean(sums >= sums[0] - 1e-9 * (np.abs(excess).sum() + 1e-30)))


def flipped(rare: np.ndarray, excess: np.ndarray, sign: int) -> float:
    """Percent of random signs on the cases' gains (against an average stretch as long) that add up to at least as much.
    `rare` marks the state that is the exception; `sign` is -1 when that is being out."""
    c = excess - excess.mean()
    d = np.array([sign * c[a:b + 1][rare[a:b + 1]].sum() for a, b in spells(rare, APART)])
    if d.size <= 14:                                             # all of them
        signs = 1 - 2 * ((np.arange(2 ** d.size)[:, None] >> np.arange(d.size)) & 1)
    else:
        signs = np.random.default_rng(1).choice([-1, 1], (20000, d.size))
    return 100 * float(np.mean(signs @ d >= d.sum() - 1e-9 * (np.abs(d).sum() + 1e-30)))


def measure(growth: np.ndarray, cash: np.ndarray, years: float) -> dict:
    """From daily growth factors: yearly growth %, volatility %, Sharpe ratio, worst fall %."""
    wealth = np.concatenate([[1.0], np.cumprod(growth)])
    over = growth - 1 - cash
    sd = float(np.std(over, ddof=1))
    return {"cagr": (wealth[-1] ** (1 / years) - 1) * 100, "vol": sd * math.sqrt(252) * 100,
            "sharpe": float(over.mean()) / sd * math.sqrt(252) if sd > 1e-12 else 0.0,
            "fall": float((wealth / np.maximum.accumulate(wealth) - 1).min()) * 100, "wealth": wealth}


def evaluate(day: np.ndarray, price: np.ndarray, held: np.ndarray, rate: np.ndarray | None, cost: float) -> dict:
    """The rule against holding. `held` as from positions(); `rate` is the yearly interest on cash in % on each day."""
    ret = price[1:] / price[:-1] - 1
    cash = np.zeros(ret.size) if rate is None else rate[:-1] / 100 * np.diff(day) / 360
    h = held[1:]
    trades = np.diff(np.concatenate([[0], h.astype(int)])) != 0
    fee = 1 - cost / 100
    years = (day[-1] - day[0]) / 365.25
    grow = np.where(h, 1 + ret, 1 + cash) * np.where(trades, fee, 1.0)
    hold = 1 + ret
    hold[0] *= fee
    each = [float(np.prod(1 + ret[a:b + 1]) * fee ** 2 - 1) * 100 for a, b in spells(h)]
    rare = h if h.mean() <= .5 else ~h                         # the evidence is in the state that is the exception
    mid = ret.size // 2
    over = ret - cash
    per = lambda m, x: float(x[m].mean()) * 252 * 100 if m.any() else None  # noqa: E731
    return {"years": years, "in": float(h.mean()) * 100, "days": int(h.sum()), "rule": measure(grow, cash, years),
            "hold": measure(hold, cash, years), "trades": each, "cases": len(spells(rare, APART)), "luck": max(shifted(h, over), flipped(rare, over, 1 if h.mean() <= .5 else -1)),
            "per_day_in": per(h, over), "per_day_all": float(over.mean()) * 252 * 100,
            "halves": [(per(h[s], over[s]), float(over[s].mean()) * 252 * 100) for s in (slice(0, mid), slice(mid, None))]}


# ── the answer ────────────────────────────────────────────────────────────────

def _month(ordinal) -> str:
    return f"{dt.date.fromordinal(int(ordinal)):%b %Y}"


def _verdict(e: dict) -> str:
    n, me, it = e["cases"], e["rule"]["cagr"], e["hold"]["cagr"]
    p = "less than 1%" if e["luck"] < 1 else f"about {e['luck']:.0f}%"
    end = f"It {'made more' if me > it else 'made less'} than just holding: {me:.1f}% a year against {it:.1f}%."
    if n < FEW:
        return f"{end} Too few cases to mean anything: only {n} separate one{'' if n == 1 else 's'}."
    if e["luck"] > LUCK:
        return f"{end} No evidence that its days were better than any others: chance does as well {p} of the time."
    return (f"{end} The days it was in were better than most, more than chance easily explains (it does as well {p} of the time)."
            + (f" But {n} separate cases is thin." if n < THIN else "")
            + " One rule in twenty looks this good by luck, so it counts for less if several were tried.")


def answer(p: dict) -> tuple[list[str], dict]:
    """(lines for the screen, {"x", "rule", "hold", "name"} for a chart)."""
    r = request(p)
    asset, sig = _symbol(r["symbol"]), _symbol(r["signal"])
    if asset in mk.POINTS:
        raise BadRule(f"{mk._title(asset)} can't be bought itself, only futures or funds that behave differently. "
                      "What would be bought instead?")
    if r["move"] is not None and mk.POINTS.get(sig) == "%":
        raise BadRule(f"{mk._title(sig)} is a rate, so a move in percent means little. At what level instead?")
    bought = TOTAL_RETURN.get(asset, asset)
    got = _gather(list(dict.fromkeys([bought, asset, sig, "FRED:DTB3"])))
    a, s, bills = got.get(bought), got.get(sig), got.get("FRED:DTB3")
    if not isinstance(a, dict):                               # without the dividends rather than not at all
        a = got.get(asset)
    for d in (a, s):
        if not isinstance(d, dict):
            raise d if isinstance(d, mk.NoData) else mk.NoData("the price service took too long; try again in a minute")
    name, signal = mk._title(asset, a["name"]), mk._title(sig, s["name"])

    lag = 2 if sig in mk.FRED_ONLY else 1
    warm = abs(r["average"]) - 1 if r["average"] is not None else 0
    if s["day"].size <= warm + 60:
        raise mk.NoData(f"there isn't enough history of {signal}")
    first = max(int(a["day"][0]), int(s["day"][warm]), dt.date(r["since"], 1, 1).toordinal() if r["since"] and 1900 < r["since"] < 2200 else 0)
    keep = (a["day"] >= first) & (a["day"] <= s["day"][-1] + STALE)
    day, price = a["day"][keep], a["total"][keep]
    if day.size < 252:
        raise mk.NoData("there is less than a year of history of both together, which is too little to test on")

    usd = a["currency"] == "USD"
    rate = None
    if usd and isinstance(bills, dict):
        rate = bills["close"][np.maximum(np.searchsorted(bills["day"], day, side="right") - 1, 0)]
    days_in = lambda rule: positions(rule, day, s["day"], condition(rule, s["close"]), lag)  # noqa: E731
    held = days_in(r)
    rule = words(r, name, signal)
    if not held.any() or held[1 + lag:].all():
        seen = s["close"][(s["day"] >= first)]
        raise BadRule(f"{rule}: that was {'always' if held.any() else 'never'} so between {_month(day[0])} and {_month(day[-1])}, "
                      f"when {signal} went from {mk.fmt(seen.min())} to {mk.fmt(seen.max())}, so there is nothing to compare")
    e = evaluate(day, price, held, rate, r["cost"])
    me, it = e["rule"], e["hold"]

    lines = [f"{rule}.", f"{_month(day[0])} to {_month(day[-1])}, {e['years']:.0f} years", "", "VERDICT", _verdict(e), "",
             "THE RULE AGAINST JUST HOLDING"]
    lines += [f"{what}: {me[k]:{f}}{u} against {it[k]:{f}}{u}" for what, k, f, u in (
        ("Growth a year", "cagr", ".1f", "%"), ("Volatility", "vol", ".1f", "%"), ("Return per unit of risk (Sharpe)", "sharpe", ".2f", ""),
        ("Worst fall", "fall", ".0f", "%"))]
    wins = sum(x > 0 for x in e["trades"])
    lines += [f"In the market {e['in']:.0f}% of the time. Bought {len(e['trades'])} times, {wins} of them at a profit; "
              f"best {max(e['trades']):+.0f}%, worst {min(e['trades']):+.0f}%. Separate cases, three months apart: {e['cases']}",
              f"Return over cash on the days in, as a yearly rate: {e['per_day_in']:+.0f}%, against {e['per_day_all']:+.0f}% on all days"]
    halves = [f"{'first' if i == 0 else 'second'} half {'never in' if x is None else f'{x:+.0f}%'} against {y:+.0f}%"
              for i, (x, y) in enumerate(e["halves"])]
    lines.append("The same by halves: " + "; ".join(halves))
    key = next((k for k in ("above", "below") if r[k]), None)
    if key and (r["above"] is None or r["below"] is None):
        near = []
        for f in (.9, 1.1):
            other = {**r, key: r[key] * f}
            h = days_in(other)
            near.append(f"at {other[key]:g}, " + (f"{evaluate(day, price, h, rate, r['cost'])['rule']['cagr']:.1f}% a year" if h.any() else "never in"))
        lines.append("A slightly different level: " + "; ".join(near))

    lines += ["", "ASSUMED",
              f"The condition is read at one close and acted on at the {'next' if lag == 1 else 'second'} close"
              + (" after it, because this figure is published late" if lag == 2 else ""),
              f"{r['cost']:g}% paid on each purchase and sale" + (" (my assumption)" if r["cost_assumed"] else ""),
              "Out of the market, cash earns the 3-month US Treasury bill rate" if rate is not None else
              "Out of the market, cash earns nothing" + (", because the bill rate couldn't be fetched" if usd else "")]
    if r["hold_assumed"]:
        lines.append(f"Held {r['hold']} trading days (about a month) each time, because you didn't say")
    if a["symbol"] == "^SP500TR":
        lines.append("Dividends reinvested")
    elif a["type"] == "INDEX" or asset.startswith("^"):
        lines.append("Without dividends, which makes both look worse, and holding most of all")
    elif a["type"] == "EQUITY":
        lines.append("Dividends reinvested. This is one share known today to have survived, which flatters both")
    elif a["type"] == "FUTURE" or asset.endswith("=F"):
        lines.append("Futures prices joined end to end: the cost or gain of rolling them is left out")
    elif asset.endswith("=X"):
        lines.append("Interest differences between the two currencies are left out")
    lines.append("No taxes, and no worse prices in a panic")
    _last.clear()
    _last.update(p=r["asked"], at=time.monotonic())
    x = 1970 + (day - 719163) / 365.2425
    return lines, {"x": x, "rule": me["wealth"], "hold": it["wealth"], "name": name}


def chart(c: dict, folder: Path) -> Path:
    from plugins import _plot
    folder.mkdir(parents=True, exist_ok=True)
    # The last point only makes room for the names at the top.
    return _plot.lines(folder / "backtest.png", [(c["x"], c["rule"], "the rule"), (c["x"], c["hold"], f"holding {c['name']}"),
                       (c["x"][:1], [1.15 * max(c["rule"].max(), c["hold"].max())], "")],
                       title=f"Growth of 1 · {c['name']}", xlabel="year", ylabel="growth of 1, after costs")
