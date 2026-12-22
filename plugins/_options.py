"""
plugins/_options.py: option prices, Greeks and implied volatility, for `markets` action=option.

Not a tool. The first half is the mathematics and touches nothing outside; the second half turns what the user
said into numbers and writes down where each one came from, given or assumed.

THE MODEL
    Black-Scholes-Merton: one constant volatility, one constant rate, a continuous dividend yield, no costs.
    European options use the formula. American ones, which can be exercised early, use a Leisen-Reimer binomial
    tree (301 steps, within about 0.1% of the converged price). A future is an asset whose "yield" equals
    the interest rate (Black 1976); a currency's yield is the foreign interest rate (Garman-Kohlhagen).

UNITS
    Volatility, rate and yield are in percent a year for people and fractions inside. Rates are continuously
    compounded. Time is calendar days / 365. Vega is per volatility point, theta per calendar day, rho per
    percentage point of the rate.

_tests_options.py checks it against published values: Haug's "Option Pricing Formulas" and Ju's (1999) approximate
American prices, both as QuantLib's own tests quote them, and worked examples from Hull's textbook.
"""
from __future__ import annotations

import calendar
import datetime as dt
import math
import re
import time

STEPS = 301                 # odd, as Leisen-Reimer needs
VOL_MIN, VOL_MAX = 1e-3, 10.0


class BadOption(ValueError):
    """A sentence about what is wrong with the request."""


# ── the mathematics ───────────────────────────────────────────────────────────

def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _pdf(x: float) -> float:
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def _d(s, k, t, r, q, vol) -> tuple[float, float]:
    sd = vol * math.sqrt(t)
    d1 = (math.log(s / k) + (r - q) * t) / sd + sd / 2
    return d1, d1 - sd


def european(kind: str, s: float, k: float, t: float, r: float, q: float, vol: float) -> float:
    d1, d2 = _d(s, k, t, r, q, vol)
    w = 1 if kind == "call" else -1
    return w * (s * math.exp(-q * t) * _cdf(w * d1) - k * math.exp(-r * t) * _cdf(w * d2))


def tree(kind: str, s: float, k: float, t: float, r: float, q: float, vol: float, american: bool = True,
         n: int = STEPS) -> float:
    """Leisen and Reimer's (1996) binomial tree. Its error falls smoothly, unlike the usual tree's, so prices from
    slightly different inputs can be subtracted to get Greeks."""
    import numpy as np
    d1, d2 = _d(s, k, t, r, q, vol)

    def invert(z: float) -> float:                             # Peizer and Pratt's binomial inversion
        a = z / (n + 1 / 3 + 0.1 / (n + 1))
        return 0.5 + math.copysign(0.5 * math.sqrt(-math.expm1(-a * a * (n + 1 / 6))), z)
    p, up_share = invert(d2), invert(d1)
    if not (0 < p < 1 and 0 < up_share < 1):                   # so far in or out of the money that nothing is uncertain
        value = max(european(kind, s, k, t, r, q, vol), 0.0)
        return max(value, _intrinsic(kind, s, k)) if american else value
    h = t / n
    grow, disc = math.exp((r - q) * h), math.exp(-r * h)
    u = grow * up_share / p
    d = grow * (1 - up_share) / (1 - p)
    w = 1 if kind == "call" else -1
    j = np.arange(n + 1)
    log_s = math.log(s) + j * math.log(u) + (n - j) * math.log(d)
    v = np.maximum(w * (np.exp(log_s) - k), 0.0)
    for i in range(n - 1, -1, -1):
        v = disc * (p * v[1:] + (1 - p) * v[:-1])
        if american:
            j = np.arange(i + 1)
            v = np.maximum(v, w * (np.exp(math.log(s) + j * math.log(u) + (i - j) * math.log(d)) - k))
    return float(v[0])


def _intrinsic(kind: str, s: float, k: float) -> float:
    return max(s - k, 0.0) if kind == "call" else max(k - s, 0.0)


def value(kind: str, s: float, k: float, t: float, r: float, q: float, vol: float, american: bool = False) -> float:
    # Without dividends (and with a rate that isn't negative) waiting never costs a call anything: the formula is exact.
    if not american or (kind == "call" and q <= 0 <= r):
        return european(kind, s, k, t, r, q, vol)
    return tree(kind, s, k, t, r, q, vol)


def greeks(kind: str, s: float, k: float, t: float, r: float, q: float, vol: float, american: bool = False,
           future: bool = False) -> dict:
    """delta, gamma, vega (per vol point), theta (per calendar day), rho (per 1% of rate). On a future the yield
    is the interest rate, so rho moves both."""
    if not american:
        d1, d2 = _d(s, k, t, r, q, vol)
        w = 1 if kind == "call" else -1
        fs, fk, root = s * math.exp(-q * t), k * math.exp(-r * t), math.sqrt(t)
        return {"delta": w * math.exp(-q * t) * _cdf(w * d1), "gamma": math.exp(-q * t) * _pdf(d1) / (s * vol * root),
                "vega": fs * _pdf(d1) * root / 100,
                "theta": (-fs * _pdf(d1) * vol / (2 * root) - w * r * fk * _cdf(w * d2) + w * q * fs * _cdf(w * d1)) / 365,
                "rho": -t * european(kind, s, k, t, r, q, vol) / 100 if future
                else w * k * t * math.exp(-r * t) * _cdf(w * d2) / 100}

    def v(ds=0.0, dt_=0.0, dr=0.0, dvol=0.0) -> float:
        return value(kind, s + ds, k, t + dt_, r + dr, q + (dr if future else 0), vol + dvol, True)
    hs, ht = s * min(0.005, vol * math.sqrt(t) / 10), min(1 / 365, t / 4)
    up, mid, down = v(ds=hs), v(), v(ds=-hs)
    hv = min(0.005, vol / 2)
    return {"delta": (up - down) / (2 * hs), "gamma": (up - 2 * mid + down) / hs ** 2,
            "vega": (v(dvol=hv) - v(dvol=-hv)) / (2 * hv) / 100, "theta": -(v(dt_=ht) - v(dt_=-ht)) / (2 * ht) / 365,
            "rho": (v(dr=1e-3) - v(dr=-1e-3)) / 2e-3 / 100}


def implied(kind: str, price: float, s: float, k: float, t: float, r: float, q: float, american: bool = False) -> float:
    """The volatility at which the model gives `price`. BadOption when none does."""
    w = 1 if kind == "call" else -1
    low = max(w * (s * math.exp(-q * t) - k * math.exp(-r * t)), 0.0)
    high = s * math.exp(-q * t) if kind == "call" else k * math.exp(-r * t)
    if american:
        low, high = max(low, _intrinsic(kind, s, k)), s if kind == "call" else k
    if price <= low + 1e-9 * s:
        raise BadOption(f"no volatility gives a price of {price:g}: with these inputs the option is worth at least "
                        f"{low:.4g} even if nothing moves. Check the price, the spot and the date are from the same moment")
    if price >= high:
        raise BadOption(f"no volatility gives a price of {price:g}: the option can't be worth more than {high:.4g}")
    a, b = VOL_MIN, 0.5
    while value(kind, s, k, t, r, q, b, american) < price:
        a, b = b, b * 2
        if b > VOL_MAX:
            raise BadOption("the implied volatility would be over 1000%; check the price and the date")
    for _ in range(60):
        mid = (a + b) / 2
        if value(kind, s, k, t, r, q, mid, american) < price:
            a = mid
        else:
            b = mid
        if b - a < 1e-7:
            break
    return (a + b) / 2


# ── what the user said ────────────────────────────────────────────────────────

_NUMBER = {w: i for i, w in enumerate("a one two three four five six seven eight nine ten eleven twelve".split())} | {"a": 1, "an": 1}


def years(text, today: dt.date | None = None) -> tuple[float, str]:
    """(time to expiry in years, how to say it) from '2027-03-19', '3 months', 'one year', '45 days', '0.5'."""
    today = today or dt.date.today()
    s = str(text or "").strip().lower().replace("-", " ") if not re.match(r"\d{4}-\d", str(text or "").strip()) else str(text).strip()
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", s):
        y, m, d = map(int, s.split("-"))
        if not (1 <= m <= 12 and 1 <= d <= calendar.monthrange(y, m)[1]):
            raise BadOption(f"{s} isn't a date")
        day = dt.date(y, m, d)
        left = (day - today).days
        if left <= 0:
            raise BadOption(f"{day:%d %B %Y} has " + ("come: an option on its last day is worth its payoff" if left == 0 else "passed"))
        return left / 365, f"{day:%d %b %Y}, {left} days"
    m = re.fullmatch(r"(?:in )?([\d.]+|[a-z]+)?\s*(d|days?|w|weeks?|wks?|m|mo|months?|y|yrs?|years?)?", s)
    n = None
    if m and s:
        word = m.group(1)
        n = _NUMBER.get(word) if word and word.isalpha() else float(word) if word and re.fullmatch(r"\d*\.?\d+|\d+\.", word) else None
    if not n:
        raise BadOption("when does it expire? Give a date or a length such as '3 months'")
    unit = (m.group(2) or "y")[0]
    t = n * {"d": 1 / 365, "w": 7 / 365, "m": 1 / 12, "y": 1}[unit]
    if t > 30:
        raise BadOption("that is more than 30 years away")
    return t, f"{n:g} {dict(d='day', w='week', m='month', y='year')[unit]}{'' if n == 1 else 's'}"


def _num(p: dict, key: str) -> float | None:
    v = p.get(key)
    if v is None or v == "":
        return None
    try:
        v = float(str(v).replace(",", "").replace("%", "").replace("$", ""))
    except ValueError:
        raise BadOption(f"{key} should be a number") from None
    if not math.isfinite(v):
        raise BadOption(f"{key} should be a number")
    return v


_last: dict = {}                 # so "what are the Greeks?" and "and the put?" need not repeat everything
KEEP_S = 30 * 60
_REPLACES = {"strike": "out", "out": "strike", "price": "vol", "vol": "price", "spot": "symbol", "symbol": "spot"}
FIELDS = ("kind", "symbol", "spot", "strike", "out", "expiry", "price", "vol", "rate", "dividend", "style")


def _with_last(p: dict) -> tuple[dict, bool]:
    """A question that names no underlying is about the option before it, with what is new put in."""
    now = {k: p[k] for k in FIELDS if p.get(k) not in (None, "")}
    if now.get("symbol") or now.get("spot") or not _last or time.monotonic() - _last["at"] > KEEP_S:
        return now, False
    old = {k: v for k, v in _last["p"].items() if _REPLACES.get(k) not in now}
    other = any(k in now and str(now[k]).lower() != str(old.get(k, "")).lower() for k in ("kind", "strike", "out", "expiry", "style"))
    if other and old.pop("price", None) is not None and "vol" not in now and _last.get("implied"):
        # A market price belongs to one contract. What carries over to another is the volatility it implied.
        old["vol"], old["carried"] = _last["implied"] * 100, True
    if "vol" in now or "price" in now:
        old.pop("carried", None)
    return {**old, **now}, True


def _treasury(t: float) -> tuple[float, str]:
    """US Treasury yield for this maturity, continuously compounded. (rate, words)"""
    from plugins import markets as mk
    table = [(1 / 12, "DGS1MO", "1-month"), (0.25, "DGS3MO", "3-month"), (0.5, "DGS6MO", "6-month"), (1, "DGS1", "1-year"),
             (2, "DGS2", "2-year"), (5, "DGS5", "5-year"), (10, "DGS10", "10-year"), (30, "DGS30", "30-year")]
    _, sid, name = min(table, key=lambda x: abs(math.log(x[0] / t)))
    y = mk.fred_last(sid)
    r = 2 * math.log(1 + y / 200)            # Treasury yields are quoted with two payments a year
    return r, f"{r * 100:.2f}%, the {name} US Treasury yield"


def _own_vol(symbol: str, name: str, t: float) -> tuple[float, str]:
    """A stand-in when no volatility is given: the VIX for the S&P 500, else what the asset has done lately."""
    from plugins import markets as mk
    if symbol == "^GSPC":
        vix = "^VIX3M" if t > 60 / 365 else "^VIX"
        d = mk.history(vix)
        return d["price"] / 100, f"{d['price']:.1f}%, the {d['name']}, an average over strikes: low ones usually carry more volatility, high ones less"
    closes = mk.history(symbol, "1y")["c"]
    want = 21 if t < 45 / 365 else 63 if t < 0.4 else len(closes) - 1
    window = min(want, len(closes) - 1)
    rv = mk.realised(closes, window) if window >= 21 else []
    if not rv:
        raise BadOption(f"there isn't enough price history for {name}; which volatility should I use?")
    return rv[-1] / 100, (f"{rv[-1]:.1f}%, what {name} realised over the last {window} trading days. The market's own "
                          "implied volatility can be quite different")


def request(p: dict) -> dict:
    """Everything the sums need, with a line for each input on where it came from. Raises BadOption, or
    markets.NoData when a price can't be had."""
    from plugins import markets as mk
    p, continued = _with_last(p)
    _last.clear()                                # kept even if something is missing: the answer to "which rate?" is about this one
    _last.update(at=time.monotonic(), p=p)
    kind = str(p.get("kind") or "").lower().strip().rstrip("s")
    if kind not in ("call", "put"):
        raise BadOption("is it a call or a put?")
    symbol = name = currency = ""
    spot = _num(p, "spot")
    notes = []
    if p.get("symbol"):
        d = mk.look_up(p["symbol"])
        symbol, name, currency = d["symbol"], d["name"], d["currency"]
        if symbol in mk.POINTS:
            raise BadOption(f"{name} isn't something you can hold, so options on it are priced off its futures; give me the "
                            "futures price as the spot, and the interest rate as the dividend yield")
        if spot is None:
            spot = d["price"]
            age = mk._age(d)
            notes.append(f"Spot {mk.fmt(spot)}, {name} from {d['source']}" + (f" ({age})" if age else ""))
        else:
            notes.append(f"Spot {mk.fmt(spot)}, as given")
    elif spot is not None:
        notes.append(f"Spot {mk.fmt(spot)}, as given")
    if spot is None:
        raise BadOption("on what? Name the stock or index, or give the spot price")
    if spot <= 0:
        raise BadOption("the spot price has to be above zero")
    t, expiry = years(p.get("expiry"))
    notes.append(f"Expiry: {expiry}")

    strike, out = _num(p, "strike"), _num(p, "out")
    if strike is None:
        if out is None:
            raise BadOption("at what strike? Give a price, or how far out of the money in percent")
        strike = spot * (1 + (out if kind == "call" else -out) / 100)
        notes.append(f"Strike {mk.fmt(strike)}, {abs(out):g}% {'out of' if out > 0 else 'in'} the money from spot" if out else
                     f"Strike {mk.fmt(strike)}, at the money")
    if strike <= 0:
        raise BadOption("the strike has to be above zero")

    fx, future = symbol.endswith("=X"), symbol.endswith("=F")
    style = str(p.get("style") or "").lower().strip()
    if style not in ("european", "american"):
        share = bool(symbol) and not fx and not symbol.startswith("^") and not symbol.endswith("-USD")
        style = "american" if share else "european"
        notes.append(f"{style.capitalize()} style assumed" + (", as is usual for this kind of underlying" if symbol else ""))
    rate = _num(p, "rate")
    if rate is not None:
        r = rate / 100
        notes.append(f"Interest rate {rate:g}%, as given")
    elif fx or currency not in ("", "USD"):
        money = symbol[3:6] if fx else currency
        raise BadOption(f"which {money} interest rate should I use, in percent?"
                        + (f" And which {symbol[:3]} rate, as the dividend yield?" if fx and _num(p, "dividend") is None else ""))
    else:
        r, words = _treasury(t)
        notes.append(f"Interest rate {words}")

    dividend = _num(p, "dividend")
    if dividend is not None:
        q = dividend / 100
        notes.append(f"{'Foreign interest rate' if fx else 'Dividend yield'} {dividend:g}%, as given")
    elif fx:
        raise BadOption(f"which {symbol[:3]} interest rate should I use? Give it as the dividend yield")
    elif future:
        q = r
        notes.append("Priced on the future, so its yield is the interest rate (Black 1976)")
    elif symbol and not symbol.endswith("-USD"):
        q, words = mk.dividend_yield(symbol, spot)
        notes.append(f"Dividend yield {words}")
    else:
        q = 0.0
        notes.append("No dividends")

    vol, price = _num(p, "vol"), _num(p, "price")
    out_ = {"kind": kind, "s": spot, "k": strike, "t": t, "r": r, "q": q, "american": style == "american", "price": price,
            "symbol": symbol, "name": name, "currency": "" if symbol.startswith("^") else currency, "notes": notes, "future": future, "expiry": expiry, "continued": continued}
    if price is not None:
        if price <= 0:
            raise BadOption("the option's price has to be above zero")
        notes.append(f"Option price {price:g}, as given")
    elif vol is not None:
        if not 0.5 <= vol <= 1000:
            raise BadOption(f"a volatility of {vol:g}% a year can't be right; give it in percent, such as 20")
        out_["vol"] = vol / 100
        notes.append(f"Volatility {vol:.2f}%, implied by the price of the option before this one; the market may well "
                     "price this one at another" if p.get("carried") else f"Volatility {vol:g}%, as given")
    else:
        if not symbol:
            raise BadOption("which volatility should I use, in percent? Or give the option's price and I'll work it out")
        out_["vol"], words = _own_vol(symbol, name, t)
        notes.append(f"Volatility {words}")
    return out_


def _signed(x: float) -> str:
    return f"{x:+.3g}" if abs(x) < 0.1 else f"{x:+.3f}"


def answer(p: dict) -> tuple[list[str], dict]:
    """(lines for the screen, facts for the voice)."""
    from plugins import markets as mk
    o = request(p)
    args = (o["kind"], o["s"], o["k"], o["t"], o["r"], o["q"])
    am = o["american"]
    title = f"{'American' if am else 'European'} {o['kind']} on {o['name'] or 'the underlying'}, strike {mk.fmt(o['k'])}, {o['expiry']}"
    lines, facts = [title], {}
    asked_vol = o["price"] is not None
    if asked_vol:
        o["vol"] = implied(args[0], o["price"], *args[1:], am)
        _last["implied"] = o["vol"]
        facts["implied_vol"] = f"{o['vol'] * 100:.2f}%"
        lines.append(f"Implied volatility: {o['vol'] * 100:.2f}% a year")
    v = value(*args, o["vol"], am)
    g = greeks(*args, o["vol"], am, o["future"])
    if asked_vol:
        # How much to trust it: deep in the money, or nearly expired, a cent in the price is many points of volatility.
        tick = 0.01 * o["price"] / g["vega"] if g["vega"] > 1e-12 else float("inf")
        if tick > 2:
            lines.append("Take it loosely: this option's price hardly depends on volatility, so 1% on the price is "
                         + (f"{tick:.1f} points of implied volatility" if tick < 1000 else "any volatility at all"))
            facts["loose"] = True
        if o["symbol"]:
            try:
                rv = mk.realised(mk.history(o["symbol"], "1y")["c"])
                if rv:
                    lines.append(f"{o['name']} has realised {rv[-1]:.1f}% over the last 21 trading days")
                    facts["realised_21d"] = f"{rv[-1]:.1f}%"
            except mk.NoData as e:
                print(f"[options] realised: {e}")
    else:
        inside = _intrinsic(*args[:3])
        facts["price"] = f"{v:.4g}" if v < 1 else f"{v:,.2f}"
        lines.append(f"Price: {facts['price']}{' ' + o['currency'] if o['currency'] else ''} per unit, {v / o['s'] * 100:.2f}% of spot"
                     + (f"; {mk.fmt(inside)} of it is intrinsic value" if inside else ", all of it time value"))
        if am:
            early = v - european(*args, o["vol"])
            lines.append(f"Of that, the right to exercise early is worth {max(early, 0):.3g}")
    w = 1 if o["kind"] == "call" else -1
    chance = _cdf(w * _d(*args[1:], o["vol"])[1])
    facts.update({k: f"{x:+.4f}" if k in ("delta", "gamma") and abs(x) >= 1e-3 else f"{x:+.3g}" for k, x in g.items()})
    lines += [f"Delta {_signed(g['delta'])}: change in price for 1 up in the underlying",
              f"Gamma {_signed(g['gamma'])}: change in delta for 1 up in the underlying",
              f"Vega {_signed(g['vega'])}: for 1 point more volatility",
              f"Theta {_signed(g['theta'])}: for each calendar day that passes",
              f"Rho {_signed(g['rho'])}: for 1 percentage point more on the interest rate",
              f"Chance of finishing in the money: {chance * 100:.0f}% in the model's risk-neutral world, not a forecast",
              "", "What went in:"] + ["• " + n for n in o["notes"]]
    if o["continued"]:
        facts["rest_from_last_option"] = True
    if am and o["q"] > 0 and not o["future"]:
        lines.append("• Dividends are spread evenly over the year; near a payment date the real early exercise value differs")
    return lines, facts
