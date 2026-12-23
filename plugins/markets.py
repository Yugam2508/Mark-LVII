"""
plugins/markets.py — prices, volatility and alerts, for someone who thinks about markets.

    "How are the markets?"                         action=overview
    "What's Nvidia at?" / "dollar to Sing dollar"  action=quote symbol=…
    "Is volatility cheap?" / "VIX versus realised" action=vol (symbol= for another one)
    "Price a one-year S&P put 5% out"              action=option kind=put symbol="S&P 500" out=5 expiry="1 year"
    "Spot 21, strike 20, 3 months, trades at 1.88: what's the implied vol?"
                                                   action=option kind=call spot=21 strike=20 expiry="3 months" price=1.88
    "What are the Greeks?" / "and the put?"        action=option (kind=put): the last option, with what's new
    "How would buying the S&P when the VIX is above 30 have done?"
                                                   action=backtest symbol="S&P 500" signal=vix above=30
    "What about above 40?"                         action=backtest above=40: the last test, with what's new
    "Anything unusual in markets?"                  action=regime
    "When's the next CPI?" / "what did the Fed do?"  action=calendar symbol=cpi
    "Chart gold over the last year"                action=chart symbol=gold range=1y
    "Tell me if the VIX goes above 25"             action=alert symbol=vix above=25
    "Tell me if Nvidia moves 5% in a day"          action=alert symbol=nvidia move=5
    "What alerts have I got?" / "drop the VIX one" action=alerts / remove_alert
    "Add the STI to my watchlist"                  action=watch / unwatch

WHERE THE NUMBERS COME FROM
    Yahoo Finance's chart service: free, no key, delayed by up to 15 minutes for many exchanges, and
    unofficial, so it can change or refuse without notice. When it does, the S&P 500, VIX, US yields
    and main currencies fall back to FRED (the St. Louis Fed), which has daily closes only. Every
    answer carries the time of its price, and an old one is called old.

VOLATILITY
    Realised volatility is the standard deviation of daily log returns over 21 trading days,
    annualised with 252. For the S&P 500 it is set against the VIX (what options imply for the next
    30 days). The gap is only a rough variance risk premium: the VIX looks forward, realised looks back.
    So it is also done properly for the past year: each day's VIX against what the next 21 days realised.

OPTIONS
    _options.py has the mathematics and its assumptions. No free service gives option quotes, so an implied
    volatility needs the option's price from the user. Every input that was assumed is listed in the answer.

BACKTESTS
    _backtest.py says how one simple rule would have done against just holding, after costs, and how often luck does as
    well. It acts a day after the signal, and says so when there are too few cases to mean anything.

UNUSUAL
    A move is judged against the asset's own habits: today's return divided by the standard deviation of
    the 21 daily returns before it. Two of those or more is called unusual. `regime` adds the state of the
    market: VIX against its 3-month version, the 10y-2y slope and high-yield credit spreads (both FRED,
    daily, a day or two behind), each with its place in the past year.

Alerts are checked every 10 minutes on the PC that runs proactive agents, each fires once, and the
list lives in "JARVIS Life/Markets.json". Nothing here trades, and none of it is advice.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import re
import threading
import time
import uuid
from pathlib import Path

from core import outcome
from plugins import _life_store as store

FILE = "Markets.json"
EMPTY = {"watch": [], "alerts": []}
YAHOO = "https://query1.finance.yahoo.com"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
TIMEOUT = 8
CACHE_S = 60
EVERY = 10 * 60
MAX_ALERTS = 30
REPORTS = Path(__file__).resolve().parent.parent / "reports" / "markets"

NAMES = {
    "^GSPC": ("S&P 500", "s&p", "s&p 500", "sp500", "spx", "s and p", "s and p 500", "the market", "us stocks"),
    "^IXIC": ("Nasdaq", "nasdaq", "nasdaq composite"), "^NDX": ("Nasdaq 100", "nasdaq 100", "ndx"),
    "^DJI": ("Dow Jones", "dow", "dow jones"), "^RUT": ("Russell 2000", "russell", "russell 2000"),
    "^VIX": ("VIX", "vix", "volatility index", "fear index"),
    "^STI": ("Straits Times Index", "sti", "straits times", "straits times index", "singapore stocks"),
    "^FTSE": ("FTSE 100", "ftse", "ftse 100", "footsie"), "^STOXX50E": ("Euro Stoxx 50", "euro stoxx", "stoxx", "euro stoxx 50"),
    "^N225": ("Nikkei 225", "nikkei", "nikkei 225"), "^HSI": ("Hang Seng", "hang seng", "hsi"),
    "^NSEI": ("Nifty 50", "nifty", "nifty 50"), "^BSESN": ("Sensex", "sensex"),
    "^TNX": ("US 10-year yield", "10 year", "10-year", "ten year", "us 10 year", "10 year yield", "treasuries", "us 10-year yield"),
    "GC=F": ("Gold", "gold"), "SI=F": ("Silver", "silver"), "HG=F": ("Copper", "copper"),
    "BZ=F": ("Brent crude", "brent", "oil", "brent crude", "crude"), "CL=F": ("WTI crude", "wti", "wti crude"),
    "NG=F": ("US natural gas", "natural gas", "henry hub"), "TTF=F": ("Dutch TTF gas", "ttf", "european gas", "dutch gas"),
    "BTC-USD": ("Bitcoin", "bitcoin", "btc"), "ETH-USD": ("Ethereum", "ethereum", "eth", "ether"),
    "DX-Y.NYB": ("Dollar index", "dollar index", "dxy"),
    "^VIX3M": ("3-month VIX", "vix3m", "3-month vix", "three month vix"), "^MOVE": ("MOVE index", "move index", "bond volatility"),
    "T10Y2Y": ("10y-2y slope", "yield curve", "10y-2y slope", "2s10s", "curve"),
    "BAMLH0A0HYM2": ("High-yield spread", "credit spreads", "high-yield spread", "high yield spread", "hy spread"),
}
_BY_NAME = {alias: sym for sym, names in NAMES.items() for alias in (names[0].lower(), *names[1:])}
_CUR = {"dollar": "USD", "us dollar": "USD", "usd": "USD", "sing dollar": "SGD", "singapore dollar": "SGD", "sgd": "SGD",
        "euro": "EUR", "eur": "EUR", "pound": "GBP", "sterling": "GBP", "gbp": "GBP", "yen": "JPY", "jpy": "JPY",
        "rupee": "INR", "indian rupee": "INR", "inr": "INR", "ringgit": "MYR", "myr": "MYR", "yuan": "CNY",
        "renminbi": "CNY", "cny": "CNY", "aussie dollar": "AUD", "australian dollar": "AUD", "aud": "AUD",
        "swiss franc": "CHF", "franc": "CHF", "chf": "CHF", "hong kong dollar": "HKD", "hkd": "HKD"}
FRED_IDS = {"^GSPC": "SP500", "^VIX": "VIXCLS", "^TNX": "DGS10", "USDSGD=X": "DEXSIUS", "EURUSD=X": "DEXUSEU",
            "^VIX3M": "VXVCLS", "T10Y2Y": "T10Y2Y", "BAMLH0A0HYM2": "BAMLH0A0HYM2", "GBPUSD=X": "DEXUSUK", "USDJPY=X": "DEXJPUS", "USDINR=X": "DEXINUS"}
OVERVIEW = ["^GSPC", "^IXIC", "^VIX", "^TNX", "^STI", "USDSGD=X", "GC=F", "BZ=F", "BTC-USD"]
FRED_ONLY = {"T10Y2Y", "BAMLH0A0HYM2"}     # percent, published once a day, a day or two late
POINTS = {"^TNX": "%", "^VIX": "", "^VIX3M": "", "^MOVE": "", "T10Y2Y": "%", "BAMLH0A0HYM2": "%"}   # move in points, not percent
UNUSUAL = 2.0                              # daily moves of this many standard deviations are worth a mention
RANGES = {"5d": "5d", "1mo": "1mo", "3mo": "3mo", "6mo": "6mo", "1y": "1y", "2y": "2y", "5y": "5y", "10y": "10y"}

_lock = threading.RLock()
_cache: dict[tuple, tuple[float, dict]] = {}


class NoData(RuntimeError):
    """A sentence about why there is no price."""


# ── fetching ──────────────────────────────────────────────────────────────────

def _get(url: str, params: dict):
    """One GET with a deadline. The tests replace this."""
    import requests
    # Yahoo turns away the library's own name. FRED is the opposite: it drops anything that claims
    # to be a browser and answers the plain library.
    head = {"User-Agent": "Mozilla/5.0"} if url.startswith(YAHOO) else None
    r = requests.get(url, params=params, timeout=TIMEOUT, headers=head)
    if r.status_code == 404:
        raise NoData("there is no such symbol")
    if r.status_code == 429:
        raise NoData("the price service is limiting requests right now; try again in a few minutes")
    r.raise_for_status()
    return r


def _clean(times, closes) -> tuple[list[float], list[float]]:
    rows = [(float(t), float(c)) for t, c in zip(times or [], closes or [])
            if t is not None and isinstance(c, (int, float)) and math.isfinite(c) and c > 0]
    return [t for t, _ in rows], [c for _, c in rows]


def _yahoo(symbol: str, rng: str) -> dict:
    from urllib.parse import quote
    data = _get(f"{YAHOO}/v8/finance/chart/{quote(symbol, safe='')}", {"range": rng, "interval": "1d"}).json()
    chart = data.get("chart") or {}
    if chart.get("error") or not chart.get("result"):
        raise NoData((chart.get("error") or {}).get("description") or "there is no such symbol")
    res = chart["result"][0]
    meta = res.get("meta") or {}
    quote_rows = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    t, c = _clean(res.get("timestamp"), quote_rows.get("close"))
    price = meta.get("regularMarketPrice") or (c[-1] if c else None)
    if not price:
        raise NoData("the price service has no price for it")
    at = float(meta.get("regularMarketTime") or (t[-1] if t else 0))
    # The close before today's session: with a 5-day chart that is the last daily bar from an earlier day.
    offset = int(meta.get("gmtoffset") or 0)
    today = int((at + offset) // 86400)
    earlier = [x for ts, x in zip(t, c) if int((ts + offset) // 86400) < today]
    return {"symbol": meta.get("symbol") or symbol, "price": float(price), "at": at, "t": t, "c": c,
            "prev": earlier[-1] if earlier else None, "earlier": earlier, "currency": meta.get("currency") or "",
            "name": _title(symbol, meta.get("shortName") or meta.get("longName") or ""), "source": "Yahoo Finance"}


def _fred(symbol: str, rng: str) -> dict:
    days = {"5d": 14, "1mo": 45, "3mo": 100, "6mo": 190, "1y": 370, "2y": 735, "5y": 1830, "10y": 3660}[rng]
    sid = FRED_IDS[symbol]
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    text = _get(FRED, {"id": sid, "cosd": since}).text
    times, closes = [], []
    for row in list(csv.reader(io.StringIO(text)))[1:]:
        try:
            closes.append(float(row[1]))
            times.append(dt.datetime.fromisoformat(row[0]).replace(tzinfo=dt.timezone.utc).timestamp())
        except (IndexError, ValueError):
            continue                       # FRED marks holidays with an empty cell or a dot
    if not closes:
        raise NoData("no price came back")
    return {"symbol": symbol, "price": closes[-1], "at": times[-1], "t": times, "c": closes, "currency": "",
            "prev": closes[-2] if len(closes) > 1 else None, "earlier": closes[:-1], "name": _title(symbol, symbol), "source": "FRED daily close"}


def fred_last(series: str) -> float:
    """The latest value of a FRED series, kept for an hour."""
    with _lock:
        hit = _cache.get((series, "last"))
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
    try:
        since = (dt.date.today() - dt.timedelta(days=14)).isoformat()
        rows = list(csv.reader(io.StringIO(_get(FRED, {"id": series, "cosd": since}).text)))[1:]
        value = [float(x[1]) for x in rows if len(x) > 1 and re.fullmatch(r"-?[\d.]*\d", x[1])][-1]
    except Exception as e:
        raise NoData("the interest rate couldn't be fetched; which one should I use, in percent?") from e
    with _lock:
        _cache[(series, "last")] = (time.time(), value)
    return value


def dividend_yield(symbol: str, price: float) -> tuple[float, str]:
    """(yield as a fraction, how to say it) from the past year's payments. The S&P 500's are those of the SPY fund."""
    from urllib.parse import quote
    pays = {"^GSPC": "SPY", "^NDX": "QQQ", "^DJI": "DIA", "^RUT": "IWM"}.get(symbol, symbol)
    if pays.startswith("^"):
        return 0.0, "taken as 0, because I have none for this index"
    try:
        res = _get(f"{YAHOO}/v8/finance/chart/{quote(pays, safe='')}",
                   {"range": "1y", "interval": "1d", "events": "div"}).json()["chart"]["result"][0]
        paid = sum(float(d["amount"]) for d in ((res.get("events") or {}).get("dividends") or {}).values())
        y = paid / (float(res["meta"]["regularMarketPrice"]) if pays != symbol else price)
    except Exception as e:
        print(f"[markets] dividends of {pays}: {e}")
        return 0.0, "taken as 0, because the dividends couldn't be fetched"
    if not y:
        return 0.0, "0%: it paid none in the past year"
    return math.log1p(y), f"{math.log1p(y) * 100:.2f}%, from the past year's payments" + (f" of the {pays} fund" if pays != symbol else "")


def history(symbol: str, rng: str = "5d") -> dict:
    key = (symbol, rng)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_S:
            return hit[1]
    try:
        if symbol in FRED_ONLY:
            raise NoData("only FRED has it")
        d = _yahoo(symbol, rng)
    except Exception as e:
        if symbol not in FRED_IDS:
            raise NoData(str(e) if isinstance(e, NoData) else "the price service didn't answer") from e
        if symbol not in FRED_ONLY:
            print(f"[markets] Yahoo {symbol}: {e}; using FRED")
        try:
            d = _fred(symbol, rng)
        except Exception as e2:
            raise NoData("neither price service answered") from e2
    with _lock:
        _cache[key] = (time.time(), d)
        if len(_cache) > 200:
            _cache.clear()
    return d


def _many(symbols: list[str], rng: str = "5d", timeout: float = 12) -> dict[str, dict]:
    out: dict = {}

    def one(s):
        try:
            out[s] = history(s, rng)
        except Exception as e:
            print(f"[markets] {s}: {e}")
    th = [threading.Thread(target=one, args=(s,), daemon=True) for s in symbols]
    for t in th:
        t.start()
    end = time.monotonic() + timeout
    for t in th:
        t.join(max(0.0, end - time.monotonic()))
    return dict(out)


# ── names ─────────────────────────────────────────────────────────────────────

def _title(symbol: str, fallback: str = "") -> str:
    if symbol in NAMES:
        return NAMES[symbol][0]
    m = re.match(r"^([A-Z]{3})([A-Z]{3})=X$", symbol)
    return f"{m.group(1)}/{m.group(2)}" if m else (fallback or symbol)


def _known(text: str) -> str | None:
    q = " ".join(str(text or "").lower().replace("’", "'").split()).strip(" ?.")
    q = re.sub(r"^(the|a)\s+|\s+(price|stock|share|shares|index|futures)$", "", q)
    if q in _BY_NAME:
        return _BY_NAME[q]
    m = re.match(r"^(.+?)\s*(?:/|\bto\b|\bvs\.?\b|\bagainst\b|\bin\b)\s*(?:the\s+)?(.+)$", q)
    if m and m.group(1) in _CUR and m.group(2) in _CUR and _CUR[m.group(1)] != _CUR[m.group(2)]:
        return f"{_CUR[m.group(1)]}{_CUR[m.group(2)]}=X"
    m = re.match(r"^([a-z]{3})([a-z]{3})$", q)
    if m and m.group(1) in _CUR and m.group(2) in _CUR and m.group(1) != m.group(2):
        return q.upper() + "=X"
    return None


def resolve(text: str) -> str:
    """The symbol for what the user said: a known name, a ticker as typed, or Yahoo's best match."""
    raw = str(text or "").strip()
    known = _known(raw)
    if known:
        return known
    if not raw:
        raise NoData("which one?")
    if _is_ticker(raw):
        return raw
    return _search(raw)


def _is_ticker(raw: str) -> bool:
    return raw.upper() == raw and bool(re.match(r"^[\^A-Z0-9.=\-]{1,12}$", raw))


def _search(raw: str) -> str:
    try:
        hits = _get(f"{YAHOO}/v1/finance/search", {"q": raw, "quotesCount": 6, "newsCount": 0}).json().get("quotes") or []
    except NoData:
        raise
    except Exception as e:
        raise NoData("the price service didn't answer") from e
    hits = [h for h in hits if h.get("symbol")]
    if not hits:
        raise NoData(f"nothing trades under the name {raw}")
    return hits[0]["symbol"]


def look_up(text: str, rng: str = "5d") -> dict:
    """Prices for what the user said. Capitals can be a ticker (NVDA) or just a name (DBS, whose
    ticker is D05.SI), so one that doesn't exist is searched for before giving up."""
    raw = str(text or "").strip()
    symbol = resolve(raw)
    try:
        return history(symbol, rng)
    except NoData:
        if symbol != raw or not _is_ticker(raw):
            raise
        found = _search(raw)
        if found == symbol:
            raise
        return history(found, rng)


# ── sums ──────────────────────────────────────────────────────────────────────

def realised(closes: list[float], window: int = 21) -> list[float]:
    """Annualised volatility in %, one value per day once `window` returns exist."""
    import numpy as np
    c = np.asarray(closes, float)
    if c.size < window + 1:
        return []
    r = np.diff(np.log(c))
    return [float(np.std(r[i - window:i], ddof=1) * math.sqrt(252) * 100) for i in range(window, r.size + 1)]


def after_the_vix(vix: dict, spx: dict, window: int = 21) -> dict | None:
    """What the VIX said against what then happened: each day's VIX beside the volatility realised over the next
    `window` trading days. None without a few months of both."""
    day = lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc).date()  # noqa: E731
    said = {day(t): c for t, c in zip(vix["t"], vix["c"])}
    rv = realised(spx["c"], window)                    # rv[i] covers the returns from day i to day i + window
    rows = [(day(spx["t"][i]), said[day(spx["t"][i])], x) for i, x in enumerate(rv) if day(spx["t"][i]) in said]
    if len(rows) < 60:
        return None
    gaps = [a - b for _, a, b in rows]
    return {"day": rows[-1][0], "said": rows[-1][1], "came": rows[-1][2], "days": len(rows),
            "mean": sum(gaps) / len(gaps), "above": round(100 * sum(g > 0 for g in gaps) / len(gaps))}


def percentile(values: list[float], x: float) -> int:
    """Share of `values` below x, in %."""
    return round(100 * sum(v < x for v in values) / len(values)) if values else 0


def change(d: dict) -> float | None:
    return (d["price"] / d["prev"] - 1) * 100 if d.get("prev") else None


def fmt(v: float) -> str:
    if 0 < abs(v) < 1:                       # a rupee in Singapore dollars: 0.0140 would hide the moves
        return f"{v:.4g}"
    return f"{v:,.4f}" if abs(v) < 10 else f"{v:,.2f}" if abs(v) < 10000 else f"{v:,.0f}"


def _age(d: dict, now: float | None = None) -> str:
    """'' for a fresh price, else how old it is. Weekends and holidays make this normal."""
    s = (now or time.time()) - d["at"]
    if s < 45 * 60:
        return ""
    when = dt.datetime.fromtimestamp(d["at"])
    return f"as of {when:%a %H:%M}" if s < 6 * 86400 else f"old: from {when:%d %b}"


def line(d: dict) -> str:
    sym = d["symbol"]
    if sym in POINTS:
        unit = POINTS[sym]
        move = f"  {d['price'] - d['prev']:+.2f}" if d.get("prev") else ""
        text = f"{d['name']}: {d['price']:.2f}{unit}{move}"
    else:
        ch = change(d)
        cur = f" {d['currency']}" if d["currency"] and not sym.startswith("^") and not sym.endswith("=X") else ""
        text = f"{d['name']}: {fmt(d['price'])}{cur}" + (f"  {ch:+.2f}%" if ch is not None else "")
    age = _age(d)
    return text + (f"  ({age})" if age else "")


def surprise(d: dict, window: int = 21) -> float | None:
    """The latest daily move in standard deviations of the `window` moves before it. None without the history.
    A yield or a spread is measured in points, since it can sit near zero; everything else in log returns."""
    import numpy as np
    past = d.get("earlier") or []
    if len(past) < window + 1:
        return None
    c = np.asarray([*past[-(window + 1):], d["price"]], float)
    if POINTS.get(d["symbol"]) == "%":
        r = np.diff(c)
    elif (c > 0).all():
        r = np.diff(np.log(c))
    else:
        return None
    sd = float(np.std(r[:-1], ddof=1))
    return float(r[-1]) / sd if sd > 1e-12 else None


def unusual(prices: dict[str, dict], now: float | None = None) -> list[tuple[float, dict]]:
    """(standard deviations, price) for moves out of the ordinary, biggest first. A price more than four days
    old is left out: it is a holiday or a fault, not news."""
    now = now or time.time()
    out = [(z, d) for d in prices.values() if now - d["at"] < 4 * 86400
           for z in [surprise(d)] if z is not None and abs(z) >= UNUSUAL]
    return sorted(out, key=lambda x: -abs(x[0]))


def unusual_line(z: float, d: dict) -> str:
    return f"{line(d)}, {abs(z):.1f}× its usual daily move"


def _place(d: dict) -> int:
    return percentile(d["earlier"], d["price"])


def regime(prices: dict[str, dict]) -> list[dict]:
    """The state of the market from one-year histories: [{"key", "text", "flag"}]. flag marks what is out of the ordinary.
    Whatever has no data is left out."""
    out = []
    spx, vix, v3 = prices.get("^GSPC"), prices.get("^VIX"), prices.get("^VIX3M")
    if spx and vix and vix.get("earlier"):
        rv = realised(spx["c"])
        pct = _place(vix)
        text = f"VIX {vix['price']:.1f}, higher than {pct}% of the past year"
        gap = vix["price"] - rv[-1] if rv else None
        if gap is not None:
            text += f"; S&P 500 realised {rv[-1]:.1f}% over 21 days, so implied is {abs(gap):.1f} points {'above' if gap >= 0 else 'below'} it"
        out.append({"key": "vol", "text": text, "flag": pct >= 95 or (gap is not None and gap < 0)})
    if vix and v3 and abs(vix["at"] - v3["at"]) < 36 * 3600:      # two different days would make a false slope
        ratio = vix["price"] / v3["price"]
        out.append({"key": "term", "text": f"VIX is {ratio:.2f} of its 3-month version: " + (
            "inverted, the market fears the next month more than the next three" if ratio > 1 else "the usual upward slope"),
            "flag": ratio > 1})
    curve, hy = prices.get("T10Y2Y"), prices.get("BAMLH0A0HYM2")
    if curve and curve.get("earlier"):
        flipped = curve["prev"] is not None and (curve["prev"] < 0) != (curve["price"] < 0)
        out.append({"key": "curve", "text": f"10y-2y slope {curve['price']:+.2f}%, " + (
            "just changed sign, " if flipped else "") + f"higher than {_place(curve)}% of the past year"
            + (f" ({_age(curve)})" if _age(curve) else ""), "flag": flipped})
    if hy and hy.get("earlier"):
        pct = _place(hy)
        out.append({"key": "credit", "text": f"High-yield spread {hy['price']:.2f}%, higher than {pct}% of the past year"
                    + (f" ({_age(hy)})" if _age(hy) else ""), "flag": pct >= 95})
    return out


REGIME = ["^GSPC", "^VIX", "^VIX3M", "T10Y2Y", "BAMLH0A0HYM2"]


def survey(timeout: float = 20) -> dict:
    """Everything the research brief says about markets, from one round of requests:
    {"prices": {symbol: price}, "unusual": [(z, price)], "regime": [...], "watch": [symbols]}."""
    watch = [w["symbol"] for w in _load()["watch"]]
    syms = list(dict.fromkeys([*OVERVIEW, *watch, *REGIME]))
    got = _many(syms, "1y", timeout=timeout)
    judged = {s: d for s, d in got.items() if s in OVERVIEW or s in watch}
    return {"prices": got, "unusual": unusual(judged), "regime": regime(got), "watch": watch}


def vol_report(symbol: str) -> tuple[list[str], dict]:
    d = look_up(symbol, "1y")
    symbol = d["symbol"]
    if POINTS.get(symbol) == "%":
        raise NoData(f"{d['name']} is a rate, so a percentage volatility means little for it")
    rv = realised(d["c"])
    if not rv:
        raise NoData("there isn't enough price history for a volatility")
    facts = {"realised_21d": f"{rv[-1]:.1f}%", "percentile_1y": percentile(rv, rv[-1])}
    lines = [f"{d['name']}: realised volatility {rv[-1]:.1f}% over 21 days, higher than "
             f"{facts['percentile_1y']}% of the past year (range {min(rv):.1f}–{max(rv):.1f}%)"]
    longer = realised(d["c"], 63)
    if longer:
        facts["realised_63d"] = f"{longer[-1]:.1f}%"
        lines.append(f"Over 63 days: {longer[-1]:.1f}%")
    if symbol == "^GSPC":
        try:
            v = history("^VIX", "1y")
        except NoData as e:
            return lines + [f"VIX: {e}"], facts
        pct = percentile(v["c"], v["price"])
        gap = v["price"] - rv[-1]
        facts.update(vix=f"{v['price']:.1f}", vix_percentile_1y=pct, implied_minus_realised=f"{gap:+.1f} points")
        lines += [f"VIX: {v['price']:.1f}, higher than {pct}% of the past year" + (f" ({_age(v)})" if _age(v) else ""),
                  f"Implied minus realised: {gap:+.1f} points; in variance {(v['price'] ** 2 - rv[-1] ** 2) / 100:+.2f} "
                  "(% squared / 100)",
                  "Options look forward 30 days, realised looks back 21, so read the gap as rough."]
        past = after_the_vix(v, d)
        if past:
            facts.update(vix_minus_what_followed_1y=f"{past['mean']:+.1f} points", vix_was_higher=f"{past['above']}% of days")
            lines += [f"Like for like: on {past['day']:%d %b} the VIX said {past['said']:.1f}, and the 21 trading days after "
                      f"it realised {past['came']:.1f}%",
                      f"Over the past year the VIX was above what followed on {past['above']}% of days, by {past['mean']:+.1f} "
                      f"points on average ({past['days']} overlapping windows, so about {past['days'] // 21} independent ones)"]
    return lines, facts


# ── alerts ────────────────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def alert_text(a: dict) -> str:
    if a["kind"] == "move":
        return f"{a['name']} moves {a['level']:g}% or more in a day"
    return f"{a['name']} goes {a['kind']} {fmt(a['level'])}"


def hit(a: dict, d: dict, now: float | None = None) -> bool:
    """Whether this price sets the alert off. A price from before the alert, or a stale one, never does."""
    now = now or time.time()
    if d["at"] < a["since"] - 20 * 60 or now - d["at"] > 3 * 3600:
        return False
    if a["kind"] == "above":
        return d["price"] >= a["level"]
    if a["kind"] == "below":
        return d["price"] <= a["level"]
    ch = change(d)
    return ch is not None and abs(ch) >= a["level"]


def check_alerts() -> int:
    alerts = _load()["alerts"]
    if not alerts:
        return 0
    prices = _many(sorted({a["symbol"] for a in alerts}))
    fired = [(a, prices[a["symbol"]]) for a in alerts if a["symbol"] in prices and hit(a, prices[a["symbol"]])]
    if not fired:
        return 0
    ids = {a["id"] for a, _ in fired}
    with store.lock():                          # read again: one may have been added while prices came in
        data = _load()
        data["alerts"] = [a for a in data["alerts"] if a["id"] not in ids]
        store.save(FILE, data)
    from core import addons
    for a, d in fired:
        addons.notify(f"Market alert · {a['name']}", f"{line(d)}\nYou asked: tell me if {alert_text(a)}",
                      "[SYSTEM] A market alert the user set has gone off. Tell them in one sentence, with the price:\n"
                      + outcome.untrusted("market", f"{line(d)} — alert: {alert_text(a)}"))
    return len(fired)


def _loop() -> None:
    time.sleep(120)
    while True:
        try:
            from plugins import agent_watch
            if agent_watch._cfg()["run_here"]:
                check_alerts()
        except Exception as e:
            print(f"[markets] alerts: {type(e).__name__}: {e}")
        time.sleep(EVERY)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """Morning briefing: one line, only for people who keep a watchlist here."""
    watch = _load()["watch"]
    if not watch:
        return []
    got = _many([w["symbol"] for w in watch[:6]], timeout=5)
    parts = [line(got[w["symbol"]]) for w in watch if w["symbol"] in got]
    return ["Markets: " + "; ".join(parts)] if parts else []


# ── tool ──────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "markets",
    "description": (
        "Market prices, volatility and the VIX, option pricing (implied vol, Greeks), backtests of a rule, charts, price alerts. Stocks, "
        "indices, rates, currencies, commodities, crypto. For 'how are the markets', 'is vol cheap?', 'tell me if the VIX goes above 25'; also a "
        "market watchlist shown in the morning briefing. regime = what is unusual, VIX term structure, yield curve, credit. calendar = dates and results of Fed decisions, US inflation (CPI, PPI, PCE), jobs and GDP; symbol = which one. option = "
        "price a call or put, its Greeks, or the implied volatility when the option's price is given; never compute these "
        "yourself. Pass only what the user said, leave the rest out: it is filled in and the assumptions are listed. 'What "
        "are the Greeks?' or 'and the put?' needs only what is new. backtest = how a rule would have done: 'how would buying "
        "the S&P when the VIX is above 30 have done?' is symbol, signal, above; 'and above 40?' needs only what is new. Use this instead of a web search for prices. Prices can be 15 "
        "minutes late. Never give buy or sell advice. For the price of a product in a shop use agent_watch."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["overview", "quote", "vol", "option", "backtest", "regime", "calendar", "chart", "alert", "alerts",
                                                  "remove_alert", "watch", "unwatch"]},
            "symbol": {"type": "STRING", "description": "Name or ticker: 'S&P 500', 'Nvidia', 'D05.SI', 'dollar to sing "
                                                        "dollar', 'gold'. Several for quote: separated by ;"},
            "above": {"type": "NUMBER", "description": "alert: at or above this price. backtest: buy while the signal is above this"},
            "below": {"type": "NUMBER", "description": "alert: at or below this price. backtest: buy while the signal is below this"},
            "move": {"type": "NUMBER", "description": "alert: a daily move of this many percent, either way. "
                                                      "backtest: buy after a one-day move of this many percent, negative for a fall"},
            "signal": {"type": "STRING", "description": "backtest: what the rule watches, if not the thing bought, e.g. 'VIX'"},
            "average": {"type": "INTEGER", "description": "backtest: buy while above the average of this many days, e.g. 200; "
                                                          "negative for below it"},
            "hold": {"type": "INTEGER", "description": "backtest: trading days to keep it after each signal (21 a month, 252 a "
                                                       "year), only if the user said"},
            "cost": {"type": "NUMBER", "description": "backtest: percent paid per trade, only if the user said"},
            "since": {"type": "INTEGER", "description": "backtest: first year, only if the user said"},
            "kind": {"type": "STRING", "enum": ["call", "put"], "description": "option"},
            "spot": {"type": "NUMBER", "description": "option: price of the underlying, only if the user gave it"},
            "strike": {"type": "NUMBER", "description": "option: strike price"},
            "out": {"type": "NUMBER", "description": "option, instead of strike: percent out of the money. 0 = at the "
                                                     "money, negative = in the money"},
            "expiry": {"type": "STRING", "description": "option: YYYY-MM-DD, or a length: '3 months', '1 year', '45 days'"},
            "price": {"type": "NUMBER", "description": "option: what the option costs, to get its implied volatility"},
            "vol": {"type": "NUMBER", "description": "option: volatility in percent a year, e.g. 20"},
            "rate": {"type": "NUMBER", "description": "option: interest rate in percent"},
            "dividend": {"type": "NUMBER", "description": "option: dividend yield in percent (foreign interest rate for a currency)"},
            "style": {"type": "STRING", "enum": ["european", "american"], "description": "option: only if the user said"},
            "range": {"type": "STRING", "enum": list(RANGES), "description": "chart: default 6mo"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Market prices, volatility, option pricing, backtests, charts and price alerts.",
}


def _quote(p, player) -> str:
    asked = [s.strip() for s in re.split(r"[;\n]+", str(p.get("symbol") or "")) if s.strip()][:8]
    if not asked:
        return outcome.ask("markets_quote", "Which one?")
    lines, missing = [], []
    for name in asked:
        try:
            lines.append(line(look_up(name)))
        except NoData as e:
            missing.append(f"{name}: {e}")
    if not lines:
        return outcome.failed("markets_quote", "; ".join(missing))
    store.show(player, "MARKETS", "\n".join(lines + missing))
    return outcome.done("markets_quote", missing="; ".join(missing) or None,
                        note="check the name is the one they meant; if a price has a time or date beside it, say so") \
        + "\n" + outcome.untrusted("market", "\n".join(lines))


def _overview(player) -> str:
    watch = [w["symbol"] for w in _load()["watch"]]
    syms = list(dict.fromkeys(OVERVIEW + watch))
    got = _many(syms)
    if not got:
        return outcome.failed("markets_overview", "no price service answered")
    lines = [line(got[s]) for s in syms if s in got]
    store.show(player, "MARKETS", "\n".join(lines))
    return outcome.done("markets_overview", shown=len(lines), missing=len(syms) - len(lines) or None,
                        note="two or three sentences: the general direction and anything unusual, not every number. Do not "
                             "invent a reason for a move") + "\n" + outcome.untrusted("market", "\n".join(lines))


def _option(p, player) -> str:
    from plugins import _options
    try:
        lines, facts = _options.answer(p)
    except _options.BadOption as e:
        return outcome.ask("markets_option", str(e)) if "?" in str(e) else outcome.failed("markets_option", str(e))
    store.show(player, "OPTION", "\n".join(lines))
    return outcome.done("markets_option", **facts, note="say the number they asked for, then in one sentence the assumptions "
                        "that matter most, above all where the volatility came from. For study: no view on whether to trade it") \
        + "\n" + outcome.untrusted("market", "\n".join(lines))


def _backtest(p, player) -> str:
    from plugins import _backtest as bt
    try:
        lines, curve = bt.answer(p)
    except bt.BadRule as e:
        return outcome.ask("markets_backtest", str(e)) if "?" in str(e) else outcome.failed("markets_backtest", str(e))
    try:
        path = str(bt.chart(curve, REPORTS))
        if player is not None:
            player.show_image(path, f"Backtest · {curve['name']}")
    except Exception as e:                           # the numbers matter more than the picture
        print(f"[markets] backtest chart: {e}")
        path = None
    store.show(player, "BACKTEST", "\n".join(lines))
    return outcome.done("markets_backtest", file=path, note="say the verdict first, then growth and worst fall against just "
                        "holding, in three sentences at most, and that it acts a day late and includes costs. Never leave out that "
                        "there are too few cases or no evidence. For study: no view on whether to trade it") \
        + "\n" + outcome.untrusted("market", "\n".join(lines))


def _calendar(p, player) -> str:
    from plugins import _econ_calendar as ec
    now = dt.datetime.now(dt.timezone.utc)
    asked = str(p.get("symbol") or "").strip()
    key = ec.match(asked)
    if asked and not key:
        return outcome.failed("markets_calendar", f"I don't track a release called {asked}",
                              have=", ".join(r[0] for r in ec.RELEASES.values()))
    keys = [key] if key else None
    past = ec.events(now - dt.timedelta(days=100 if key else 14), now, keys)[-1 if key else -4:]
    lines = []
    for e in past:
        try:
            got = ec.result(e)
        except Exception as err:
            print(f"[markets] {e['id']}: {err}")
            got = ""
        lines.append(f"Out {ec.when(e, now)}: " + (got or f"{e['name']}, no figure available yet"))
    ahead = ec.events(now, now + dt.timedelta(days=200 if key else 21), keys)[:3 if key else 10]
    lines += [f"Next {ec.when(e, now)}: {e['name']}" for e in ahead]
    if not lines:
        return outcome.failed("markets_calendar", "no dates are known", fed_dates_until=ec.known_until().isoformat())
    store.show(player, "ECONOMIC CALENDAR", "\n".join(lines))
    return outcome.done("markets_calendar", times="the user's own", note="answer what was asked in one or two sentences; there "
                        "are no forecasts here, so don't call a figure better or worse than expected. deadline_radar add "
                        "with this title and no date sets a reminder") + "\n" + outcome.untrusted("market", "\n".join(lines))


def _chart(p, player) -> str:
    from plugins import _plot
    rng = RANGES.get(str(p.get("range") or "6mo").lower(), "6mo")
    d = look_up(p.get("symbol"), rng)
    if len(d["c"]) < 3:
        return outcome.failed("markets_chart", "there isn't enough history to draw")
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / (re.sub(r"[^A-Za-z0-9]+", "_", d["symbol"]).strip("_") + f"_{rng}.png")
    days = [(t - d["t"][-1]) / 86400 for t in d["t"]]
    _plot.lines(path, [(days, d["c"], d["name"])], title=f"{d['name']} · {rng}",
                xlabel=f"days before {dt.datetime.fromtimestamp(d['t'][-1]):%d %b %Y}", ylabel=d["currency"] or "level")
    if player is not None:
        try:
            player.show_image(str(path), f"{d['name']} · {rng}")
        except Exception as e:
            print(f"[markets] chart: {e}")
    return outcome.done("markets_chart", file=str(path), change=f"{(d['c'][-1] / d['c'][0] - 1) * 100:+.1f}%",
                        low=fmt(min(d["c"])), high=fmt(max(d["c"])), range=rng) \
        + "\n" + outcome.untrusted("market", line(d))


def _add_alert(p) -> str:
    given = [(k, p.get(k)) for k in ("above", "below", "move") if p.get(k) not in (None, "")]
    if len(given) != 1:
        return outcome.ask("markets_alert", "At what level: above a price, below a price, or a daily move in percent?")
    kind, level = given[0][0], float(given[0][1])
    if not (level > 0 and math.isfinite(level)):
        return outcome.ask("markets_alert", "What level? It has to be a positive number.")
    d = look_up(p.get("symbol"))
    if d["symbol"] in FRED_ONLY:
        return outcome.failed("markets_alert", f"{d['name']} is only published once a day, a day or two late, so an alert "
                                               "can't work; the research brief says when it is unusual")
    if (kind == "above" and d["price"] >= level) or (kind == "below" and d["price"] <= level):
        return outcome.failed("markets_alert", f"it is already {kind} that", now=fmt(d["price"]), level=fmt(level))
    a = {"id": uuid.uuid4().hex[:8], "symbol": d["symbol"], "name": d["name"], "kind": kind, "level": level,
         "since": time.time()}
    with store.lock():
        data = _load()
        if len(data["alerts"]) >= MAX_ALERTS:
            return outcome.failed("markets_alert", f"there are already {MAX_ALERTS} alerts; remove some first")
        data["alerts"].append(a)
        store.save(FILE, data)
    return outcome.done("markets_alert", alert=alert_text(a), now=fmt(d["price"]), checked="every 10 minutes, fires once")


def _find(rows: list[dict], text: str) -> list[dict]:
    q = str(text or "").strip().lower()
    known = _known(q)
    return [r for r in rows if r["symbol"] == known or q == r["symbol"].lower() or (q and q in r["name"].lower())]


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "overview").lower().strip()
    try:
        if action == "overview":
            return _overview(player)
        if action == "quote":
            return _quote(p, player)
        if action == "vol":
            lines, facts = vol_report(p.get("symbol") or "^GSPC")
            store.show(player, "VOLATILITY", "\n".join(lines))
            return outcome.done("markets_vol", **facts, note="explain in two sentences; not advice") \
                + "\n" + outcome.untrusted("market", "\n".join(lines))
        if action == "option":
            return _option(p, player)
        if action == "backtest":
            return _backtest(p, player)
        if action == "regime":
            s = survey(timeout=12)
            lines = [unusual_line(z, d) for z, d in s["unusual"]] + [r["text"] for r in s["regime"]]
            if not s["prices"]:
                return outcome.failed("markets_regime", "no price service answered")
            store.show(player, "MARKET REGIME", "\n".join(lines))
            return outcome.done("markets_regime", unusual_moves=len(s["unusual"]),
                                note="two or three sentences on what is out of the ordinary; if nothing is, say so. Do not "
                                     "invent a reason for a move; not advice") + "\n" + outcome.untrusted("market", "\n".join(lines))
        if action == "calendar":
            return _calendar(p, player)
        if action == "chart":
            return _chart(p, player)
        if action == "alert":
            return _add_alert(p)
        if action == "alerts":
            data = _load()
            text = "\n".join("• " + alert_text(a) for a in data["alerts"]) or "No alerts set."
            store.show(player, "MARKET ALERTS", text)
            return outcome.done("markets_alerts", count=len(data["alerts"])) + "\n" + outcome.untrusted("alerts", text)
        if action == "watch":
            d = look_up(p.get("symbol"))
            with store.lock():
                data = _load()
                if not any(w["symbol"] == d["symbol"] for w in data["watch"]):
                    data["watch"].append({"symbol": d["symbol"], "name": d["name"]})
                    store.save(FILE, data)
            return outcome.done("markets_watch", added=d["name"], symbol=d["symbol"], count=len(data["watch"]),
                                note="it's in the morning briefing now")
        if action in ("unwatch", "remove_alert"):
            key = "watch" if action == "unwatch" else "alerts"
            with store.lock():
                data = _load()
                rows = _find(data[key], p.get("symbol"))
                if not rows:
                    return outcome.failed(f"markets_{action}", "nothing there matches that name",
                                          have=", ".join(r["name"] for r in data[key]) or "none")
                data[key] = [r for r in data[key] if r not in rows]
                store.save(FILE, data)
            return outcome.done(f"markets_{action}", removed="; ".join(
                alert_text(r) if key == "alerts" else r["name"] for r in rows))
        return outcome.failed("markets", f"unknown action {action}")
    except NoData as e:
        return outcome.failed(f"markets_{action}", str(e))
    except Exception as e:
        print(f"[markets] {type(e).__name__}: {e}")
        return outcome.failed(f"markets_{action}", f"{type(e).__name__}: {str(e)[:150]}")


threading.Thread(target=_loop, name="markets", daemon=True).start()
