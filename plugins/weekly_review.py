"""
plugins/weekly_review.py — a Sunday look back at the week, and ahead at the next one.

    "Weekly review" / "how did my week go?"          action=show
    "Give me my week in review"                     action=show
    "Save this week's review"                       action=save
    "How was my month?" / "my year in review"       action=show period=month | year
    "What do my good days have in common?"          action=patterns

It reads what the other plugins already keep, so there is nothing new to fill in:

  * practice & training (practice_log) — sessions per activity this week vs last
    week, weekly targets hit or missed, current streaks
  * focus sessions (focus_guard) — sessions, minutes, what pulled you away
  * the journal (night_review) — evening reviews this week, average mood, the
    "tomorrow" focus lines you set
  * study (study_timer) — minutes per subject
  * research (_research_week) — papers read and what you said about them, lab runs, words
    written, new papers citing yours, and deadlines within two weeks
  * next week — trips starting within two weeks, life-profile goals due within
    two weeks, and how many calendar events are on the next seven days

Every source is optional: one that is missing or broken is simply left out.
"Save" appends the review as a dated section to "JARVIS Life/Weekly Reviews.md".

On Sundays from 19:00 Jarvis brings the review up by itself, once per week
(⚙ → PLUGIN SETTINGS → WEEKLY REVIEW to switch that off). On 31 December from 18:00
he offers the year. Months, years and patterns are worked out in plugins/_life_stats.py.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path

from core import outcome
from plugins import _life_store as store, _research_week

NAMESPACE = "weekly_review"
FILE = "Weekly Reviews.md"
LONG_FILE = "Reviews.md"       # months and years
SUNDAY_HOUR = 19
_lock = threading.Lock()
_HEAD = re.compile(r"^## Week of (\d{4}-\d{2}-\d{2})\b.*$", re.M)


# ─────────────────────────────────────────────────────────────────────────────
#  When to bring it up
# ─────────────────────────────────────────────────────────────────────────────
def week_key(d: dt.date | dt.datetime) -> str:
    """ISO week as '2026-W50'."""
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def due(now: dt.datetime, last_week: str | None) -> bool:
    """Sunday at/after 19:00 local time, and not already done this ISO week."""
    return now.weekday() == 6 and now.hour >= SUNDAY_HOUR and week_key(now) != (last_week or "")


def _state_path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "weekly_review.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "weekly_review.json"


def _state() -> dict:
    try:
        d = json.loads(_state_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _last_week() -> str:
    return str(_state().get("last_week") or "")


def year_due(now: dt.datetime, last_year: str | None) -> bool:
    """31 December from 18:00, once."""
    return (now.month, now.day) == (12, 31) and now.hour >= 18 and str(now.year) != str(last_year or "")


def _mark_done(key: str, what: str = "last_week") -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({**_state(), what: key}), encoding="utf-8")
    tmp.replace(p)


# ─────────────────────────────────────────────────────────────────────────────
#  Gathering — each source on its own, so one failing never breaks the rest
# ─────────────────────────────────────────────────────────────────────────────
def _fmt_min(m: float) -> str:
    m = int(round(m))
    h, r = divmod(m, 60)
    return f"{h} h {r} min" if h and r else f"{h} h" if h else f"{r} min"


def _practice(today: dt.date) -> dict | None:
    from plugins import practice_log as pl
    data = store.load(pl.FILE, pl.EMPTY)
    acts = pl._known(data)
    if not acts:
        return None
    monday = today - dt.timedelta(days=today.weekday())
    this = pl.week_summary(data, today=today)
    last = pl.week_summary(data, today=monday - dt.timedelta(days=1))
    rows, hit, missed = [], [], []
    for a in acts:
        t, l = this.get(a), last.get(a)
        target = int((data["targets"].get(a) or {}).get("per_week") or 0)
        if not t and not l and not target:
            continue
        n = t["sessions"] if t else 0
        rows.append({"activity": a, "sessions": n, "minutes": t["minutes"] if t else 0,
                     "amounts": dict(t["amounts"]) if t else {},
                     "last_sessions": l["sessions"] if l else 0,
                     "target": target, "streak": pl.streak(pl._days(data, a), today)})
        if target:
            (hit if n >= target else missed).append(a)
    return {"rows": rows, "hit": hit, "missed": missed} if rows else None


def _focus() -> dict | None:
    from plugins import focus_guard
    r = focus_guard.report(days=7)
    if not r.get("sessions") and not r.get("distractions"):
        return None
    return r


def _journal(today: dt.date) -> dict | None:
    from plugins import night_review
    monday = (today - dt.timedelta(days=today.weekday())).isoformat()
    rows = [(d, f) for d, f in night_review.entries() if monday <= d <= today.isoformat()]
    if not rows:
        return None
    moods = [int(f["mood"][0]) for _, f in rows if str(f.get("mood", ""))[:1].isdigit()]
    focus = [f"{d}: {f['tomorrow']}" for d, f in rows if f.get("tomorrow")]
    wins = [f"{d}: {f['wins']}" for d, f in rows if f.get("wins")]
    return {"count": len(rows), "mood": round(sum(moods) / len(moods), 1) if moods else None,
            "focus": focus, "wins": wins}


def _study(today: dt.date) -> dict | None:
    from plugins import study_timer
    s = study_timer._stats(today.weekday() + 1)
    return {k: float(v) for k, v in s.items() if v} or None


def _trips(today: dt.date) -> list[str]:
    from plugins import trips
    data = store.load(trips.FILE, trips.EMPTY)
    out = []
    for t in sorted(data["trips"], key=lambda t: t.get("start") or "9999"):
        s = trips._date(t.get("start"))
        if s and 0 <= (s - today).days <= 14:
            out.append(trips._countdown(t, today))
    return out


def _goals() -> list[str]:
    from plugins import life_profile
    return [f"{g} ({a}, {'today' if d == 0 else f'in {d} days'})" for d, a, g in life_profile.next_goals(14)]


def _calendar_count(timeout: float = 6.0) -> int | None:
    """Events over the next 7 days, or None when the calendar isn't reachable in time."""
    box: dict = {}

    def work():
        try:
            from plugins import daily_briefing
            box["n"] = sum(len(daily_briefing.calendar_day(i)) for i in range(1, 8))
        except Exception as e:
            print(f"[weekly_review] calendar: {e}")

    th = threading.Thread(target=work, name="weekly_review_cal", daemon=True)
    th.start()
    th.join(timeout)
    return box.get("n")


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        print(f"[weekly_review] {getattr(fn, '__name__', fn)}: {e}")
        return None


def gather(today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    return {"today": today,
            "practice": _safe(_practice, today),
            "focus": _safe(_focus),
            "journal": _safe(_journal, today),
            "study": _safe(_study, today),
            "research": _safe(_research_week.week, today) or [],
            "deadlines": _safe(_research_week.deadlines, today) or [],
            "trips": _safe(_trips, today) or [],
            "goals": _safe(_goals) or [],
            "calendar": _safe(_calendar_count)}


# ─────────────────────────────────────────────────────────────────────────────
#  Rendering
# ─────────────────────────────────────────────────────────────────────────────
def render(g: dict) -> str:
    """The review as plain text for the panel and the Markdown file."""
    today = g["today"]
    monday = today - dt.timedelta(days=today.weekday())
    out = [f"Week of {monday.strftime('%a %d %b')} – {today.strftime('%a %d %b %Y')}"]

    p = g.get("practice")
    if p:
        out.append("\nPRACTICE & TRAINING")
        for r in p["rows"]:
            bits = [f"{r['sessions']} session{'s' if r['sessions'] != 1 else ''}"]
            if r["minutes"]:
                bits.append(_fmt_min(r["minutes"]))
            bits += [f"{v:g} {u}".strip() for u, v in r["amounts"].items()]
            line = f"• {r['activity']}: " + ", ".join(bits) + f" (last week {r['last_sessions']})"
            if r["target"]:
                line += f" · target {r['target']} {'✓' if r['sessions'] >= r['target'] else '✗'}"
            if r["streak"] >= 2:
                line += f" · {r['streak']}-day streak"
            out.append(line)

    f = g.get("focus")
    if f:
        out.append("\nFOCUS")
        out.append(f"• {f['sessions']} session{'s' if f['sessions'] != 1 else ''}, {_fmt_min(f['focus_minutes'])}")
        if f["distractions"]:
            out.append("• Distractions: " + ", ".join(
                f"{w} ×{n} ({_fmt_min(s / 60)})" for w, n, s in f["distractions"][:3]))

    s = g.get("study")
    if s:
        out.append("\nSTUDY")
        out.append("• " + ", ".join(f"{k} {_fmt_min(v)}" for k, v in s.items())
                   + f" · total {_fmt_min(sum(s.values()))}")

    if g.get("research"):
        out.append("\nRESEARCH")
        out += [f"• {x}" for x in g["research"]]

    j = g.get("journal")
    if j:
        out.append("\nJOURNAL")
        out.append(f"• {j['count']} evening review{'s' if j['count'] != 1 else ''}"
                   + (f", average mood {j['mood']:g}/5" if j["mood"] is not None else ""))
        for line in j["wins"][-3:]:
            out.append(f"• Win {line}")
        for line in j["focus"][-3:]:
            out.append(f"• Focus {line}")

    ahead = []
    ahead += [f"• Deadline: {x}" for x in g.get("deadlines") or []]
    ahead += [f"• Trip: {t}" for t in g.get("trips") or []]
    ahead += [f"• Goal: {x}" for x in (g.get("goals") or [])[:4]]
    if g.get("calendar"):
        ahead.append(f"• {g['calendar']} calendar event{'s' if g['calendar'] != 1 else ''} in the next 7 days")
    if ahead:
        out.append("\nNEXT WEEK")
        out += ahead

    if len(out) == 1:
        out.append("\nNothing logged this week yet — practice, focus, study, research or evening reviews will show up here.")
    return "\n".join(out)


def facts(g: dict) -> dict:
    """Compact facts for the model to speak from. Journal free text goes in untrusted."""
    out: dict = {}
    p = g.get("practice")
    if p:
        out["practice"] = "; ".join(f"{r['activity']} {r['sessions']} (last week {r['last_sessions']})"
                                    for r in p["rows"])
        if p["hit"]:
            out["targets_hit"] = ", ".join(p["hit"])
        if p["missed"]:
            out["targets_missed"] = ", ".join(p["missed"])
    f = g.get("focus")
    if f:
        out["focus"] = f"{f['sessions']} sessions, {_fmt_min(f['focus_minutes'])}"
        if f["distractions"]:
            out["top_distraction"] = f["distractions"][0][0]
    s = g.get("study")
    if s:
        out["study"] = ", ".join(f"{k} {_fmt_min(v)}" for k, v in s.items())
    if g.get("research"):
        out["research"] = outcome.untrusted("research", "\n".join(g["research"]))
    if g.get("deadlines"):
        out["deadlines_14_days"] = outcome.untrusted("deadlines", "; ".join(g["deadlines"]))
    j = g.get("journal")
    if j:
        out["evening_reviews"] = j["count"]
        if j["mood"] is not None:
            out["average_mood"] = f"{j['mood']:g}/5"
        if j["focus"] or j["wins"]:
            out["journal"] = outcome.untrusted("journal", "\n".join(j["wins"][-3:] + j["focus"][-3:]))
    if g.get("trips"):
        out["trips_soon"] = outcome.untrusted("trips", "; ".join(g["trips"]))
    if g.get("goals"):
        out["goals_due_14_days"] = outcome.untrusted("goals", "; ".join(g["goals"][:4]))
    if g.get("calendar"):
        out["calendar_events_next_7_days"] = g["calendar"]
    return out or {"logged": "nothing this week"}


def save_review(text: str, today: dt.date | None = None) -> str:
    """Write (or replace) this week's section in Weekly Reviews.md. Returns the block."""
    today = today or dt.date.today()
    monday = (today - dt.timedelta(days=today.weekday())).isoformat()
    body = text.split("\n", 1)[1].strip("\n") if "\n" in text else text
    block = f"## Week of {monday} ({week_key(today)})\n\n{body}\n"
    with store.lock():
        p = store.path(FILE)
        try:
            old = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            old = "# Weekly Reviews\n"
        heads = list(_HEAD.finditer(old))
        for i, m in enumerate(heads):
            if m.group(1) == monday:
                end = heads[i + 1].start() if i + 1 < len(heads) else len(old)
                new = old[:m.start()] + block + "\n" + old[end:].lstrip("\n")
                break
        else:
            new = old.rstrip("\n") + "\n\n" + block
        tmp = p.with_suffix(".md.tmp")
        tmp.write_text(new, encoding="utf-8")
        tmp.replace(p)
    return block


# ─────────────────────────────────────────────────────────────────────────────
#  Tool
# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "weekly_review",
    "description": (
        "Review of the user's week, month or year, and what their good days have in common (sleep, mood, training, "
        "focus). The week covers practice and training vs last week and weekly targets, focus sessions "
        "and distractions, evening journal mood, study minutes per subject, research (papers read, lab runs, words written), and what's coming next week "
        "(deadlines, trips, goals, calendar). Use for 'weekly review', 'how did my week go?', 'how was my research week?', 'week in review', "
        "'save this week's review'. With period it does the same for a month or a year ('how was my month?', "
        "'my year in review'). action=patterns finds what goes together across sleep, mood, training, focus, "
        "habits and screen time ('what do my good days have in common?', 'does sleep affect my work?'). For a single activity's progress use practice_log; for tonight's "
        "check-in use night_review."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["show", "save", "patterns"]},
            "period": {"type": "STRING", "enum": ["week", "month", "last_month", "year", "last_year"],
                       "description": "For show/save; default week"},
        },
        "required": [],
    },
    "tier": "extra",
    "brief": "Review of the week, month or year; patterns across sleep, mood, training and focus.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "WEEKLY REVIEW",
    "fields": [
        {"key": "auto_sunday", "label": "Bring up my week in review on Sunday evenings",
         "type": "toggle", "default": True},
    ],
}


def _patterns(player) -> str:
    from plugins import _life_stats as ls
    r = ls.patterns(ls.daily())
    lines = [ls.sentence(x) for x in r["found"]]
    logged = ", ".join(f"{k} {n}" for k, n in sorted(r["days"].items(), key=lambda kv: -kv[1]))
    more = [f"{k} has {n} of the {ls.MIN_DAYS} days it needs" for k, n in r["short"].items()]
    body = "\n".join(f"• {x}" for x in lines) or (
        "Nothing stands out clearly." if r["tried"] else "Not enough logged yet to compare anything.")
    foot = [f"{r['tried']} pairs compared over the last {ls.WINDOW} days. These go together; that doesn't show which "
            "causes which."] if r["tried"] else []
    foot += more + ([f"Days logged: {logged}"] if logged else [])
    store.show(player, "PATTERNS", body + "\n\n" + "\n".join(foot))
    if not r["tried"]:
        return outcome.done("life patterns", found=0, needs="; ".join(more) or f"{ls.MIN_DAYS} days of sleep, mood, "
                            "training, focus or habits", days_logged=outcome.untrusted("days logged", logged or "none"),
                            note="say there isn't enough logged yet and what to log; an evening review with a mood is "
                                 "the most useful")
    return outcome.done("life patterns", found=len(lines), pairs_compared=r["tried"],
                        note=("tell them the strongest one or two in plain words with the numbers, as things that go "
                              "together, never as cause and effect" if lines else
                              "say plainly that nothing clear shows up yet; do not guess at a pattern")) \
        + "\n" + outcome.untrusted("patterns", "\n".join(lines + more))


def _long_review(period: str, save: bool, player) -> str:
    from plugins import _life_stats as ls
    r = ls.review(period)
    text = ls.render(r)
    title = f"{r['label'].upper()} IN REVIEW"
    if not r["sections"]:
        return outcome.done("review", period=r["label"], logged="nothing in that time")
    if save:
        _save_section(r["label"], text)
        title += " · SAVED"
    store.show(player, title, text)
    return outcome.done("review", period=r["label"], saved_to=LONG_FILE if save else None,
                        shown_on_screen=bool(player),
                        note="3-4 warm sentences: the biggest thing, one surprise, one thing for next time; the rest is "
                             "on screen" + ("" if save else "; offer to save it")) \
        + "\n" + outcome.untrusted("review", text)


def _save_section(label: str, text: str) -> None:
    """Write (or replace) '## <label>' in Reviews.md."""
    block = f"## {label}\n\n{text}\n"
    with store.lock():
        p = store.path(LONG_FILE)
        try:
            old = p.read_text(encoding="utf-8")
        except FileNotFoundError:
            old = "# Reviews\n"
        m = re.search(rf"^## {re.escape(label)}\n.*?(?=^## |\Z)", old, re.M | re.S)
        new = old[:m.start()] + block + "\n" + old[m.end():] if m else old.rstrip("\n") + "\n\n" + block
        tmp = p.with_suffix(".md.tmp")
        tmp.write_text(new, encoding="utf-8")
        tmp.replace(p)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "show").lower().strip()
    period = str(p.get("period") or "week").lower().strip()
    try:
        if action == "patterns":
            return _patterns(player)
        if period in ("month", "last_month", "year", "last_year") and action in ("show", "save", "status", "review"):
            return _long_review(period, action == "save", player)
        g = gather()
        text = render(g)
        if action == "save":
            save_review(text, g["today"])
            store.show(player, "WEEK IN REVIEW · SAVED", text)
            return outcome.done("saved weekly review", file=FILE, week=week_key(g["today"]), **facts(g))
        if action not in ("show", "status", "review"):
            return outcome.failed("weekly review", f"unknown action {action}")
        store.show(player, "WEEK IN REVIEW", text)
        return outcome.done("weekly review", shown_on_screen=bool(player),
                            speak="2-3 sentences: the highlights, one thing to improve, what's next week",
                            **facts(g))
    except Exception as e:
        return outcome.failed(f"weekly review {action}", str(e))


# ─────────────────────────────────────────────────────────────────────────────
#  Sunday evening, by itself
# ─────────────────────────────────────────────────────────────────────────────
def _enabled() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting(NAMESPACE, "auto_sunday", True))
    except Exception:
        return True


def _tick(now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now()
    with _lock:
        if not _enabled():
            return False
        if year_due(now, _state().get("last_year")):
            from core import addons
            from plugins import _life_stats as ls
            r = ls.review("year", now.date())
            _mark_done(str(now.year), "last_year")
            if r["sections"]:
                text = ls.render(r)
                addons.notify(f"{now.year} in review", text,
                              f"[SYSTEM] It's New Year's Eve: the user's {now.year} in review is on screen. In 3-4 warm "
                              "sentences give the biggest thing and one surprise, wish them a happy new year, and "
                              "offer to save it.\n" + outcome.untrusted("review", text))
                return True
        if not due(now, _last_week()):
            return False
        g = gather(now.date())
        text = render(g)
        from core import addons
        addons.notify("Week in review", text,
                      "[SYSTEM] It's Sunday evening: here is the user's week in review, shown on screen. "
                      f"Facts: {outcome.done('weekly review', **facts(g))}. Give it in 2-3 short sentences — "
                      "the highlights, one thing to improve, what's coming next week — and offer to save it.")
        _mark_done(week_key(now))
        return True


def _loop() -> None:
    time.sleep(90)
    while True:
        try:
            _tick()
        except Exception as e:
            print(f"[weekly_review] {e}")
        time.sleep(300)


threading.Thread(target=_loop, name="weekly_review", daemon=True).start()
