"""
plugins/_life_stats.py — the numbers behind "how was my month?", "my year in review" and "what do my
good days have in common?" (plugins/weekly_review.py).

Everything comes from what other plugins already keep; nothing new to fill in:

    sleep, sleep quality      sleep_log          practice (per activity)   practice_log
    mood, wins                night_review       habits                    habits
    focus, distractions       focus_guard        study                     study_timer
    screen time               core/screen_time   spending                  money_tracker
    research                  _research_week

daily() turns them into one value per day. A day without a mood or a night's sleep is MISSING; a
day without practice, once you have started logging it, is a real zero. Mixing the two up would
invent patterns out of days you simply forgot to log.

patterns() looks for things that go together, and is built to say "nothing clear" rather than flatter:

    * rank correlation, so one marathon day can't make a pattern
    * days are not independent (a good week is seven alike days), so the number of days is cut down
      by how much each series resembles its own yesterday before anything is called significant
    * dozens of pairs are tried, so the bar is raised for that too (Benjamini-Hochberg, 10%)
    * at least 14 days with both numbers

It still only shows what goes together, never what causes what.
"""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np

from plugins import _life_store as store, _research_week

MIN_DAYS = 14
FDR = 0.10
WINDOW = 180


def _date(text) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _fill(values: dict[dt.date, float], today: dt.date) -> dict[dt.date, float]:
    """Zeros for the days since the first entry: not logged means it didn't happen."""
    if not values:
        return {}
    d, out = min(values), {}
    while d <= today:
        out[d] = values.get(d, 0.0)
        d += dt.timedelta(days=1)
    if today not in values:
        out.pop(today, None)                    # the day isn't over; it may still happen
    return out


# ── one reader per source: {series name: {date: value}} ───────────────────────

def _sleep(today):
    from plugins import sleep_log
    nights = store.load(sleep_log.FILE, sleep_log.EMPTY)["nights"]
    rows = [(_date(d), n) for d, n in nights.items() if _date(d)]
    return {"sleep": {d: float(n["hours"]) for d, n in rows if n.get("hours")},
            "sleep quality": {d: float(n["quality"]) for d, n in rows if n.get("quality")}}


def _mood(today):
    from plugins import night_review
    return {"mood": {_date(d): float(f["mood"][0]) for d, f in night_review.entries()
                     if _date(d) and str(f.get("mood", ""))[:1].isdigit()}}


def _practice(today):
    from plugins import practice_log as pl
    total: dict = {}
    for s in store.load(pl.FILE, pl.EMPTY)["sessions"]:
        d = _date(s.get("date"))
        if d:
            total[d] = total.get(d, 0.0) + float(s.get("minutes") or 0)
    return {"training and practice": _fill(total, today)}


def _work(today):
    from plugins import focus_guard, study_timer
    log = focus_guard._load_log()
    work, lost = {}, {}
    for s in log["sessions"]:
        d = _date(s.get("start"))
        if d:
            work[d] = work.get(d, 0.0) + float(s.get("minutes") or 0)
    try:
        study = json.loads(study_timer.LOG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        study = []
    for s in study:
        d = _date(s.get("date"))
        if d:
            work[d] = work.get(d, 0.0) + float(s.get("minutes") or 0)
    for x in log["distractions"]:
        d = _date(x.get("at"))
        if d:
            lost[d] = lost.get(d, 0.0) + float(x.get("seconds") or 0) / 60
    return {"focused work": _fill(work, today), "distraction": _fill(lost, today)}


def _habits(today):
    from plugins import habits
    data = store.load(habits.FILE, habits.EMPTY)
    out = {}
    for name, h in data["habits"].items():
        log = data["log"].get(name, {})
        d, row = habits._start(h, log, today), {}
        while d <= today:
            if habits.is_scheduled(h, d) and (d != today or habits.is_done(h, log, d)):
                row[d] = 1.0 if habits.is_done(h, log, d) else 0.0
            d += dt.timedelta(days=1)
        if row:
            out[f"habit: {name}"] = row
    return out


def _screen(today, days=400):
    from core import screen_time
    out = {}
    for i in range(1, days):                   # today isn't over yet
        d = today - dt.timedelta(days=i)
        apps = screen_time.load(d.isoformat())
        if apps:
            out[d] = sum(float(v) for v in apps.values()) / 60
    return {"PC screen time": out}


READERS = [_sleep, _mood, _practice, _work, _habits, _screen]
UNITS = {"sleep": "h", "sleep quality": "/5", "mood": "/5", "training and practice": "min", "focused work": "min",
         "distraction": "min", "PC screen time": "min"}


def daily(today: dt.date | None = None) -> dict[str, dict[dt.date, float]]:
    today = today or dt.date.today()
    out: dict = {}
    for fn in READERS:
        try:
            out.update({k: v for k, v in fn(today).items() if v})
        except Exception as e:
            print(f"[life_stats] {fn.__name__}: {e}")
    return out


# ── patterns ──────────────────────────────────────────────────────────────────

def pairs(names) -> list[tuple[str, str, int]]:
    """(outcome, driver, lag in days). Lag 1 = the day before."""
    names = set(names)
    acts = sorted(n for n in names if n.startswith("habit: "))
    want = [("mood", d, 0) for d in ["sleep", "sleep quality", "training and practice", "focused work",
                                     "distraction", "PC screen time", *acts]]
    want += [("mood", "training and practice", 1), ("focused work", "sleep", 0), ("focused work", "sleep quality", 0),
             ("focused work", "training and practice", 0), ("focused work", "training and practice", 1),
             ("training and practice", "sleep", 0), ("sleep", "training and practice", 1), ("sleep", "PC screen time", 1),
             ("sleep quality", "training and practice", 1), ("sleep quality", "PC screen time", 1),
             ("sleep quality", "focused work", 1)]
    want += [("focused work", a, 0) for a in acts]
    return [(o, d, lag) for o, d, lag in want if o in names and d in names]


def _ranks(a: np.ndarray) -> np.ndarray:
    _u, inv, n = np.unique(a, return_inverse=True, return_counts=True)
    return (np.cumsum(n) - (n - 1) / 2.0)[inv]


def _lag1(days: list[dt.date], r: np.ndarray) -> float:
    """How much a series resembles its own yesterday, from the days that do follow each other."""
    i = [k for k in range(1, len(days)) if (days[k] - days[k - 1]).days == 1]
    if len(i) < 8:
        return 0.0
    z = r - r.mean()
    var = float((z * z).mean())
    return max(0.0, min(0.95, float(np.mean([z[k] * z[k - 1] for k in i])) / var)) if var else 0.0


def relate(outcome: dict, driver: dict, lag: int = 0) -> dict | None:
    """{rho, p, n, high, low, ...} for one pair, or None when there isn't enough to go on."""
    from plugins._numerics import correlation, t_two_sided_p
    days = sorted(d for d in outcome if d - dt.timedelta(days=lag) in driver)
    if len(days) < MIN_DAYS:
        return None
    y = np.array([outcome[d] for d in days])
    x = np.array([driver[d - dt.timedelta(days=lag)] for d in days])
    rx, ry = _ranks(x), _ranks(y)
    rho, _p, n = correlation(rx, ry)
    if not math.isfinite(rho):
        return None
    both = _lag1(days, rx) * _lag1(days, ry)
    eff = max(4.0, n * (1 - both) / (1 + both))
    t = rho * math.sqrt((eff - 2) / max(1e-9, 1 - rho * rho))
    cut = float(np.median(x))
    top = x > cut if (x > cut).sum() >= 4 else x >= cut
    if top.sum() < 4 or (~top).sum() < 4:
        return None
    return {"rho": rho, "p": t_two_sided_p(t, eff - 2), "n": n, "high": float(y[top].mean()),
            "low": float(y[~top].mean()), "cut": float(x[top].min())}


def patterns(series: dict[str, dict], today: dt.date | None = None, window: int = WINDOW) -> dict:
    """{found: [...], tried: n, short: {series: days logged}}"""
    today = today or dt.date.today()
    since = today - dt.timedelta(days=window)
    series = {k: {d: v for d, v in s.items() if since <= d <= today} for k, s in series.items()}
    tried = []
    for o, d, lag in pairs(series):
        r = relate(series[o], series[d], lag)
        if r:
            tried.append({"outcome": o, "driver": d, "lag": lag, **r})
    tried.sort(key=lambda r: r["p"])
    last = max((i for i, r in enumerate(tried, 1) if r["p"] <= FDR * i / len(tried)), default=0)
    # Real but tiny isn't worth telling anyone, and the two halves have to point the same way as the ranks.
    found = [r for r in tried[:last] if abs(r["rho"]) >= 0.2 and (r["high"] - r["low"]) * r["rho"] > 0]
    return {"found": found, "tried": len(tried), "days": {k: len(v) for k, v in series.items()},
            "short": {k: len(v) for k, v in series.items() if len(v) < MIN_DAYS and k in ("mood", "sleep")}}


def _val(name: str, v: float) -> str:
    unit = UNITS.get(name, "")
    if unit == "h":
        return f"{v:.1f} h"
    if unit == "/5":
        return f"{v:.1f}/5"
    return f"{v:.0f} {unit}".strip()


def sentence(r: dict) -> str:
    o, d = r["outcome"], r["driver"]
    before = " the day before" if r["lag"] else ""
    if d.startswith("habit: "):
        a, b = f"on days with {d[7:]}{before}", "without"
    else:
        a, b = f"when {d}{before} is {_val(d, r['cut'])} or more", "below that"
    return f"{o.capitalize()} averages {_val(o, r['high'])} {a}, {_val(o, r['low'])} {b} ({r['n']} days)"


# ── a month, a year ───────────────────────────────────────────────────────────

def span(name: str, today: dt.date) -> tuple[dt.date, dt.date, str, dt.date, dt.date]:
    """(start, end, label, previous start, previous end). The previous stretch is equally far in,
    so the 5th of the month isn't compared with a whole month."""
    if name == "last_month":
        end = today.replace(day=1) - dt.timedelta(days=1)
        start = end.replace(day=1)
        p1 = start - dt.timedelta(days=1)
        return start, end, start.strftime("%B %Y"), p1.replace(day=1), p1
    if name == "last_year":
        y = today.year - 1
        return dt.date(y, 1, 1), dt.date(y, 12, 31), str(y), dt.date(y - 1, 1, 1), dt.date(y - 1, 12, 31)
    if name == "year":
        start = dt.date(today.year, 1, 1)
        p0 = dt.date(today.year - 1, 1, 1)
        return start, today, str(today.year), p0, p0 + (today - start)
    start = today.replace(day=1)
    p_end = start - dt.timedelta(days=1)
    p0 = p_end.replace(day=1)
    return start, today, today.strftime("%B %Y"), p0, min(p_end, p0 + (today - start))


def _within(s: dict, a: dt.date, b: dt.date) -> dict:
    return {d: v for d, v in s.items() if a <= d <= b}


def _hours(minutes: float) -> str:
    return f"{minutes / 60:.0f} h" if minutes >= 600 else f"{minutes / 60:.1f} h" if minutes >= 60 else f"{minutes:.0f} min"


def _change(now: float, before: float | None) -> str:
    if not before:
        return ""
    pct = (now - before) / before * 100
    return " (about the same as before)" if abs(pct) < 5 else f" ({'up' if pct > 0 else 'down'} {abs(pct):.0f}%)"


def _activities(a: dt.date, b: dt.date, p0: dt.date, p1: dt.date) -> list[str]:
    from plugins import practice_log as pl
    data = store.load(pl.FILE, pl.EMPTY)
    now: dict = {}
    before: dict = {}
    for s in data["sessions"]:
        d = _date(s.get("date"))
        if not d:
            continue
        if a <= d <= b:
            r = now.setdefault(s["activity"], {"n": 0, "min": 0.0, "amounts": {}, "days": set()})
            r["n"] += 1
            r["min"] += float(s.get("minutes") or 0)
            r["days"].add(d)
            if s.get("amount"):
                u = s.get("unit") or ""
                r["amounts"][u] = r["amounts"].get(u, 0) + float(s["amount"])
        elif p0 <= d <= p1:
            before[s["activity"]] = before.get(s["activity"], 0) + 1
    out = []
    for act, r in sorted(now.items(), key=lambda kv: -kv[1]["n"]):
        best = max((pl.streak(r["days"], d) for d in r["days"]), default=0)
        bits = [f"{r['n']} session{'s' if r['n'] != 1 else ''}{_change(r['n'], before.get(act))}"]
        if r["min"]:
            bits.append(_hours(r["min"]))
        bits += [f"{v:.4g} {u}".strip() for u, v in r["amounts"].items()]
        if best >= 3:
            bits.append(f"longest streak {best} days")
        out.append(f"{act.capitalize()}: " + ", ".join(bits))
    return out


def _wins(a: dt.date, b: dt.date, limit: int) -> list[str]:
    """Wins you wrote down, the best-mood days first, back in date order."""
    from plugins import night_review
    rows = [(_date(d), f) for d, f in night_review.entries() if _date(d) and a <= _date(d) <= b and f.get("wins")]
    rows.sort(key=lambda r: (-(int(r[1]["mood"][0]) if str(r[1].get("mood", ""))[:1].isdigit() else 0), r[0]))
    return [f"{d:%d %b}: {f['wins'][:140]}" for d, f in sorted(rows[:limit], key=lambda r: r[0])]


def _spending(a: dt.date, b: dt.date, p0: dt.date, p1: dt.date) -> list[str]:
    from plugins import money_tracker as mt
    cats: dict = {}
    now = before = 0.0
    for r in mt.read_rows():
        d = _date(r["date"])
        if d and a <= d <= b:
            now += r["amount"]
            cats[r["category"]] = cats.get(r["category"], 0) + r["amount"]
        elif d and p0 <= d <= p1:
            before += r["amount"]
    if not now:
        return []
    top = ", ".join(f"{k} {v:,.0f}" for k, v in sorted(cats.items(), key=lambda kv: -kv[1])[:3])
    return [f"{now:,.0f} logged{_change(now, before)}; most on {top}"]


def _apps(a: dt.date, b: dt.date) -> list[str]:
    from core import screen_time
    tot: dict = {}
    d = a
    while d <= b:
        for k, v in screen_time.load(d.isoformat()).items():
            tot[k] = tot.get(k, 0) + float(v)
        d += dt.timedelta(days=1)
    top = sorted(tot.items(), key=lambda kv: -kv[1])[:4]
    return [", ".join(f"{k} {_hours(v / 60)}" for k, v in top) + " (this PC)"] if top else []


def _goals(today: dt.date) -> list[str]:
    from plugins import goals
    out = []
    for g in store.load(goals.FILE, goals.EMPTY)["goals"]:
        try:
            done = goals.progress(g, today)["overall"]
        except Exception as e:
            print(f"[life_stats] goal: {e}")
            continue
        if done is not None:
            out.append(f"{g['title']}: {done * 100:.0f}% done")
    return out[:4]


def review(name: str, today: dt.date | None = None) -> dict:
    """{label, sections: [(title, [lines])], logged_from}"""
    today = today or dt.date.today()
    a, b, label, p0, p1 = span(name, today)
    series = daily(today)
    sections: list[tuple[str, list[str]]] = []

    def add(title, fn, *args):
        try:
            lines = [x for x in fn(*args) if x]
            if lines:
                sections.append((title, lines))
        except Exception as e:
            print(f"[life_stats] {title}: {e}")

    def body():
        out = []
        for key, what in (("sleep", "Sleep"), ("mood", "Mood")):
            now, old = _within(series.get(key, {}), a, b), _within(series.get(key, {}), p0, p1)
            if now:
                mean = sum(now.values()) / len(now)
                line = f"{what}: {_val(key, mean)} on average over {len(now)} {'nights' if key == 'sleep' else 'days'}"
                if len(old) >= 5 and len(now) >= 5:
                    line += f" (before: {_val(key, sum(old.values()) / len(old))})"
                out.append(line)
        return out

    def work():
        s = series.get("focused work", {})
        now = sum(_within(s, a, b).values())
        if not now:
            return []
        best = max(_within(s, a, b).items(), key=lambda kv: kv[1])
        return [f"{_hours(now)} of focus and study sessions{_change(now, sum(_within(s, p0, p1).values()))}",
                f"Biggest day: {best[0]:%d %b}, {_hours(best[1])}"]

    def habits():
        out = []
        for k, s in series.items():
            now = _within(s, a, b)
            if k.startswith("habit: ") and len(now) >= 3:
                out.append((sum(now.values()) / len(now), f"{k[7:].capitalize()}: {sum(now.values()):.0f} of {len(now)} days"))
        return [t for _v, t in sorted(out, reverse=True)][:6]

    def by_month():
        rows = {}
        for key in ("training and practice", "focused work"):
            for d, v in _within(series.get(key, {}), a, b).items():
                rows[(d.year, d.month)] = rows.get((d.year, d.month), 0) + v
        rows = {k: v for k, v in rows.items() if v}
        if len(rows) < 2:
            return []
        top = max(rows, key=rows.get)
        return [f"{dt.date(*top, 1):%B}: {_hours(rows[top])} of practice, training and focus"]

    year = name in ("year", "last_year")
    add("TRAINING & PRACTICE", _activities, a, b, p0, p1)
    add("FOCUS", work)
    add("RESEARCH", _research_week.lines, a, b, (p0, p1), 8 if year else 5)
    add("HABITS", habits)
    add("SLEEP & MOOD", body)
    if year:
        add("BUSIEST MONTH", by_month)
        add("GOALS", _goals, today)
    add("SPENDING", _spending, a, b, p0, p1)
    add("SCREEN", _apps, a, b)
    add("WINS YOU WROTE DOWN", _wins, a, b, 8 if year else 4)
    first = min((min(s) for s in series.values() if s), default=None)
    return {"label": label, "sections": sections, "logged_from": first if first and first > a else None}


def render(r: dict) -> str:
    out = []
    for title, lines in r["sections"]:
        out.append(title + "\n" + "\n".join(f"• {x}" for x in lines))
    if not out:
        return "Nothing logged in that time yet."
    if r["logged_from"]:
        out.append(f"Your logs start on {r['logged_from']:%d %b %Y}, so this covers the time since then.")
    return "\n\n".join(out)
