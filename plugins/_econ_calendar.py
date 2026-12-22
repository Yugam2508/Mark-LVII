"""
plugins/_econ_calendar.py — when the big US numbers come out, and what they were.

    Fed decisions, consumer prices (CPI), jobs, producer prices (PPI), PCE inflation, GDP

DATES
    The official 2027 schedules of the Federal Reserve, the Bureau of Labor Statistics and the Bureau of
    Economic Analysis are written below (read on 22 December 2026). Agencies move dates, so FRED's release
    calendar is asked first and wins once it lists a full year. FRED doesn't carry Fed meetings, so those come from the
    table only: note that the October 2027 meeting is about strategy and has no decision. known_until() says
    where the table ends, so a gap is never mistaken for a quiet month.

RESULTS
    From FRED, computed here: yearly changes on the unadjusted index and monthly ones on the seasonally adjusted
    one, as the agencies do. A figure counts only when it is for the period the release was about; until FRED
    has it, there is no result. No forecasts: there is no free, dependable source for them.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import threading
import time

UTC = dt.timezone.utc
CALENDAR = "https://fred.stlouisfed.org/releases/calendar"
CACHE_S = 12 * 3600

# key: (name, FRED release id or None, hour, minute in New York, words people use)
RELEASES = {
    "fed": ("Fed decision", None, 14, 0, ("fed", "fomc", "federal reserve", "interest rate decision", "rate decision")),
    "cpi": ("US consumer prices (CPI)", 10, 8, 30, ("cpi", "consumer price", "inflation")),
    "jobs": ("US jobs report", 50, 8, 30, ("jobs", "payroll", "nonfarm", "nfp", "unemployment", "employment situation")),
    "ppi": ("US producer prices (PPI)", 46, 8, 30, ("ppi", "producer price")),
    "pce": ("US PCE inflation", 54, 8, 30, ("pce", "personal income")),
    "gdp": ("US GDP", 53, 8, 30, ("gdp", "gross domestic")),
}
_BEA_2027 = "01-28 02-25 03-31 04-29 05-27 06-25 07-29 08-25 09-30 10-28 11-24 12-22"
TABLE = {
    ("fed", 2026): "12-09", ("fed", 2027): "01-27 03-17 04-28 06-09 07-28 09-15 11-17", ("fed", 2028): "01-26",
    ("cpi", 2027): "01-13 02-11 03-10 04-13 05-12 06-10 07-14 08-11 09-14 10-14 11-10 12-10",
    ("jobs", 2027): "01-08 02-05 03-05 04-02 05-07 06-04 07-02 08-06 09-03 10-08 11-05 12-03",
    ("ppi", 2027): "01-14 02-12 03-12 04-14 05-13 06-11 07-15 08-10 09-10 10-15 11-12 12-15",
    ("pce", 2026): "12-23", ("gdp", 2026): "12-23", ("pce", 2027): _BEA_2027, ("gdp", 2027): _BEA_2027,
}
_MONTHS = ("January February March April May June July August September October November December").split()

_lock = threading.Lock()
_cache: dict[tuple, tuple[float, list[dt.date]]] = {}


def _get(url: str, params: dict) -> str:
    """The tests replace this."""
    from plugins import markets
    return markets._get(url, params).text


# ── dates ─────────────────────────────────────────────────────────────────────

def new_york(day: dt.date, hour: int, minute: int) -> dt.datetime:
    """A New York clock time as UTC. By rule, because Windows has no time zone database of its own: summer time
    runs from the second Sunday of March to the first Sunday of November."""
    def sunday(month: int, nth: int) -> dt.date:
        first = dt.date(day.year, month, 1)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    summer = sunday(3, 2) <= day < sunday(11, 1)
    return dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone(dt.timedelta(hours=-4 if summer else -5))) \
        .astimezone(UTC)


def parse_calendar(html: str) -> list[dt.date]:
    """The dates on one of FRED's release calendar pages."""
    out = []
    for month, day, year in re.findall(r">\s*(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})\s*<", html):
        if month in _MONTHS:
            out.append(dt.date(int(year), _MONTHS.index(month) + 1, int(day)))
    return sorted(set(out))


def _table(key: str, year: int) -> list[dt.date]:
    return [dt.date.fromisoformat(f"{year}-{d}") for d in TABLE.get((key, year), "").split()]


def dates(key: str, year: int) -> list[dt.date]:
    """Release days in a year: FRED's when it lists the whole year (or we have nothing better), else the table."""
    rid, own = RELEASES[key][1], _table(key, year)
    if rid is None:
        return own
    with _lock:
        hit = _cache.get((key, year))
    if hit and time.time() - hit[0] < CACHE_S:
        got = hit[1]
    else:
        try:
            got = [d for d in parse_calendar(_get(CALENDAR, {"rid": rid, "y": year})) if d.year == year]
        except Exception as e:
            print(f"[econ_calendar] {key} {year}: {type(e).__name__}: {str(e)[:100]}; using the built-in dates")
            return own
        with _lock:
            _cache[(key, year)] = (time.time(), got)
    return got if len(got) >= 10 or not own else own


def events(start: dt.datetime, end: dt.datetime, keys=None) -> list[dict]:
    """Releases between two aware times, in order: [{"id", "key", "name", "at" (UTC), "day" (New York)}]."""
    out = []
    for key in keys or RELEASES:
        name, _, h, m, _ = RELEASES[key]
        for year in range(start.astimezone(UTC).year, end.astimezone(UTC).year + 1):
            for d in dates(key, year):
                at = new_york(d, h, m)
                if start <= at <= end:
                    out.append({"id": f"{key}:{d}", "key": key, "name": name, "at": at, "day": d})
    return sorted(out, key=lambda e: (e["at"], e["key"]))


def match(text: str) -> str:
    """'cpi' for "the next inflation number", or ''. PCE goes first: "PCE inflation" is not CPI."""
    t = " ".join(str(text or "").lower().split())
    for key in ("pce", "ppi", "gdp", "jobs", "fed", "cpi"):
        if any(re.search(rf"\b{re.escape(w)}s?\b", t) for w in RELEASES[key][4]):
            return key
    return ""


def following(key: str, now: dt.datetime | None = None) -> dict | None:
    now = now or dt.datetime.now(UTC)
    return next(iter(events(now, now + dt.timedelta(days=200), [key])), None)


def known_until() -> dt.date:
    """The last Fed decision in the table: the one date FRED can't fill in."""
    return max(d for (k, y) in TABLE if k == "fed" for d in _table(k, y))


def when(e: dict, now: dt.datetime | None = None) -> str:
    """'today 21:30', 'tomorrow 03:00' or 'Wed 13 Jan 21:30', in the user's own time."""
    at = e["at"].astimezone()
    days = (at.date() - (now or dt.datetime.now(UTC)).astimezone().date()).days
    return f"{ {0: 'today', 1: 'tomorrow', -1: 'yesterday'}.get(days) or f'{at:%a} {at.day} {at:%b}'} {at:%H:%M}"


# ── results ───────────────────────────────────────────────────────────────────

def _series(sid: str, since: dt.date) -> dict[dt.date, float]:
    from plugins import markets
    out = {}
    for row in list(csv.reader(io.StringIO(_get(markets.FRED, {"id": sid, "cosd": since.isoformat()}))))[1:]:
        try:
            out[dt.date.fromisoformat(row[0])] = float(row[1])
        except (IndexError, ValueError):
            continue
    return out


def _back(d: dt.date, months: int) -> dt.date:
    n = d.year * 12 + d.month - 1 - months
    return dt.date(n // 12, n % 12 + 1, 1)


def _change(s: dict, month: dt.date, months: int) -> float | None:
    a, b = s.get(_back(month, months)), s.get(month)      # by date: one missing month must not shift the sum
    return (b / a - 1) * 100 if a and b is not None else None


def _pct(v: float | None, tail: str) -> str:
    return "" if v is None else f"{round(v, 1) + 0.0:+.1f}% {tail}"


def result(e: dict) -> str:
    """What came out, in one line, or '' while FRED doesn't have it."""
    day, key = e["day"], e["key"]
    since = day - dt.timedelta(days=500)
    if key == "fed":
        lo, hi = _series("DFEDTARL", day - dt.timedelta(days=7)), _series("DFEDTARU", day - dt.timedelta(days=7))
        after = [d for d in hi if d > day and d in lo]            # a new range applies from the day after
        if not after or day not in hi:
            return ""
        new = min(after)
        step = hi[new] - hi[day]
        verb = "held" if abs(step) < 0.01 else f"{'raised' if step > 0 else 'cut'} by {abs(step):.2f} points to"
        return f"The Fed {verb} {'at ' if verb == 'held' else ''}{lo[new]:.2f}–{hi[new]:.2f}%"
    if key == "gdp":
        s = _series("A191RL1Q225SBEA", since)
        q = _back(day.replace(day=1), (day.month - 1) % 3 + 3)               # the quarter before the release's own
        if q not in s:
            return ""
        return f"US GDP grew {s[q]:.1f}% annualised in Q{(q.month + 2) // 3} {q.year}".replace("grew -", "shrank ")
    month = _back(day.replace(day=1), 1)
    label = _MONTHS[month.month - 1]
    if key == "jobs":
        pay, rate = _series("PAYEMS", since), _series("UNRATE", since)
        prev = _back(month, 1)
        if month not in pay or prev not in pay:
            return ""
        return f"US jobs in {label}: {(pay[month] - pay[prev]):+,.0f} thousand" \
            + (f", unemployment {rate[month]:.1f}%" if month in rate else "") \
            + (f" (from {rate[prev]:.1f}%)" if month in rate and prev in rate else "")
    unadj, adj, core_unadj, core_adj, name = {
        "cpi": ("CPIAUCNS", "CPIAUCSL", "CPILFENS", "CPILFESL", "US consumer prices"),
        "ppi": ("PPIFID", "PPIFIS", "", "", "US producer prices"),
        "pce": ("PCEPI", "PCEPI", "PCEPILFE", "PCEPILFE", "US PCE prices")}[key]
    a = _series(adj, since)
    if month not in a:
        return ""
    u = a if unadj == adj else _series(unadj, since)
    bits = [x for x in (_pct(_change(u, month, 12), "on the year"), _pct(_change(a, month, 1), "on the month")) if x]
    if not bits:
        return ""
    line = f"{name} in {label}: " + ", ".join(bits)
    if core_adj:
        ca = _series(core_adj, since)
        cu = ca if core_unadj == core_adj else _series(core_unadj, since)
        core = [x for x in (_pct(_change(cu, month, 12), "on the year"), _pct(_change(ca, month, 1), "on the month")) if x]
        if core:
            line += "; core " + ", ".join(core)
    return line


# ── for the brief ─────────────────────────────────────────────────────────────

def brief(reported: set[str], now: dt.datetime | None = None) -> dict:
    """{"out": [(id, line)] results not told yet from the last four days, "waiting": [lines],
        "soon": [lines within a day], "week": [lines in the rest of the week]}."""
    now = now or dt.datetime.now(UTC)
    out, waiting = [], []
    for e in events(now - dt.timedelta(days=4), now):
        if e["id"] in reported:
            continue
        try:
            line = result(e)
        except Exception as err:
            print(f"[econ_calendar] {e['id']}: {type(err).__name__}: {str(err)[:100]}")
            line = ""
        if line:
            out.append((e["id"], line))
        else:
            waiting.append(f"{e['name']} came out {when(e, now)}; the figure isn't in yet")
    ahead = events(now, now + dt.timedelta(days=7))
    day = now + dt.timedelta(days=1)
    return {"out": out, "waiting": waiting, "soon": [f"{e['name']}, {when(e, now)}" for e in ahead if e["at"] <= day],
            "week": [f"{e['name']}, {when(e, now)}" for e in ahead if e["at"] > day]}
