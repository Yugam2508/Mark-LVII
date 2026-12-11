"""
plugins/on_this_day.py — "on this day": what you were doing a month, six
months, a year (or more) ago, pulled from what Jarvis already keeps.

    "What was I doing a year ago?"          action=show
    "On this day"                           action=show
    "What happened on 3 June last year?"    action=show date=2025-06-03
    "How far have I come since last year?"  action=compare

Sources, all in "JARVIS Life/" (nothing new is stored):
  • the night-review journal (Journal.md): wins, what was hard, notes
  • the practice log: what you trained or practised, and how much
  • trips: where you were
  • the comedy notebook: gigs
  • the decision journal: decisions made that day
  • keep-in-touch notes: who you caught up with

Looks back exactly 1 month, 6 months, 1 year, 2 years … (a window of ±1 day
for the practice log and the journal, so a missed day still finds something).
"compare" puts this month's practice next to the same month a year ago.

The morning briefing gets one short line when there is something from a year
or more ago (never for a month ago, to keep the briefing short).
"""
from __future__ import annotations

import datetime as dt

from core import outcome
from plugins import _life_store as store


def _today() -> dt.date:
    return dt.date.today()


def _back(d: dt.date, months: int) -> dt.date:
    y, m = divmod(d.month - 1 - months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return dt.date(y, m, day)
        except ValueError:
            continue
    return dt.date(y, m, 28)


def anchors(today: dt.date, years_back: int = 5) -> list[tuple[str, dt.date]]:
    out = [("a month ago", _back(today, 1)), ("six months ago", _back(today, 6))]
    for y in range(1, years_back + 1):
        out.append(("a year ago" if y == 1 else f"{y} years ago", _back(today, 12 * y)))
    return out


def _d(text) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except Exception:
        return None


def _near(day: dt.date, other: dt.date | None, slack: int) -> bool:
    return other is not None and abs((other - day).days) <= slack


def memories(day: dt.date) -> list[str]:
    """Everything kept about `day` (journal and practice ±1 day)."""
    out: list[str] = []
    try:
        from plugins import night_review
        near = [(abs((_d(date) - day).days), date, fields) for date, fields in night_review.entries()
                if _near(day, _d(date), 1)]
        if near:  # the exact day first, else the day either side
            _, date, fields = min(near, key=lambda r: r[0])
            bits = [f"{k}: {v}" for k, v in fields.items() if v][:3]
            if bits:
                out.append(f"journal {date}: " + "; ".join(bits))
    except Exception:
        pass
    try:
        data = store.load("Practice Log.json", {"sessions": []})
        acts: dict[str, int] = {}
        for s in data["sessions"]:
            if _near(day, _d(s.get("date")), 1):
                acts[s["activity"]] = acts.get(s["activity"], 0) + int(s.get("minutes") or 0)
        if acts:
            out.append("practised " + ", ".join(f"{a} ({m} min)" if m else a for a, m in acts.items()))
    except Exception:
        pass
    try:
        data = store.load("Trips.json", {"trips": []})
        for t in data["trips"]:
            s, e = _d(t.get("start")), _d(t.get("end")) or _d(t.get("start"))
            if s and e and s <= day <= e:
                out.append(f"you were in {t.get('destination', 'a trip')}")
    except Exception:
        pass
    try:
        data = store.load("Comedy Notebook.json", {"gigs": []})
        for g in data["gigs"]:
            if _d(g.get("date")) == day:
                out.append(f"comedy gig at {g.get('venue') or g.get('name') or 'an open mic'}")
    except Exception:
        pass
    try:
        data = store.load("Decisions.json", {"entries": []})
        for e in data["entries"]:
            if _d(e.get("made")) == day:
                out.append(f"decided: {e['title']}" + (f" ({e['choice']})" if e.get("choice") else ""))
    except Exception:
        pass
    try:
        data = store.load("Keep In Touch.json", {"people": {}})
        for name, p in data["people"].items():
            for n in p.get("notes", []):
                if _d(n.get("date")) == day:
                    out.append(f"caught up with {name}: {n['text']}")
    except Exception:
        pass
    return out


def look_back(today: dt.date | None = None) -> list[tuple[str, dt.date, list[str]]]:
    today = today or _today()
    return [(label, d, m) for label, d in anchors(today) if (m := memories(d))]


def month_practice(year: int, month: int) -> dict[str, tuple[int, int]]:
    """{activity: (sessions, minutes)} for one calendar month."""
    data = store.load("Practice Log.json", {"sessions": []})
    out: dict[str, list[int]] = {}
    for s in data["sessions"]:
        d = _d(s.get("date"))
        if d and d.year == year and d.month == month:
            row = out.setdefault(s["activity"], [0, 0])
            row[0] += 1
            row[1] += int(s.get("minutes") or 0)
    return {k: (v[0], v[1]) for k, v in out.items()}


def compare_text(today: dt.date | None = None) -> str:
    today = today or _today()
    now = month_practice(today.year, today.month)
    then = month_practice(today.year - 1, today.month)
    if not now and not then:
        return ""
    lines = [f"{today:%B}: this year vs last year (practice log)"]
    for act in sorted(set(now) | set(then)):
        a, b = now.get(act, (0, 0)), then.get(act, (0, 0))
        lines.append(f"  {act}: {a[0]} sessions, {a[1]} min  vs  {b[0]} sessions, {b[1]} min")
    return "\n".join(lines)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        for label, d, m in look_back(today):
            if "year" in label:
                return [f"On this day {label}: {m[0]}."]
    except Exception:
        return []
    return []


PLUGIN = {
    "name": "on_this_day",
    "description": (
        "'On this day' memories from the user's own journal, practice log, trips, comedy gigs, decisions and "
        "catch-ups. Use when the user asks what they were doing a month/six months/a year ago, 'on this day', "
        "what happened on a past date, or how this month compares with the same month last year. Actions: "
        "show (optional date YYYY-MM-DD for one day), compare."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "show | compare"},
            "date": {"type": "STRING", "description": "show: one past day, YYYY-MM-DD"},
        },
        "required": [],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "show").strip().lower()
    try:
        if action == "compare":
            text = compare_text()
            if not text:
                return outcome.done("compared", found=False,
                                    note="no practice logged this month or the same month last year")
            store.show(player, "THIS YEAR VS LAST", text)
            return outcome.done("compared", report=text)

        if p.get("date"):
            day = _d(p["date"])
            if not day:
                return outcome.ask("on this day", "Which date? Like 2025-06-03.")
            m = memories(day)
            if not m:
                return outcome.done("looked back", date=day.isoformat(), found=False)
            text = "\n".join("• " + x for x in m)
            store.show(player, f"{day:%d %B %Y}".upper(), text)
            return outcome.done("looked back", date=day.isoformat(),
                                memories=outcome.untrusted("your notes", text))

        found = look_back()
        if not found:
            return outcome.done("looked back", found=False,
                                note="nothing kept for a month, six months or a year ago yet")
        text = "\n\n".join(f"{label.upper()} ({d:%d %b %Y})\n" + "\n".join("• " + x for x in m)
                           for label, d, m in found)
        store.show(player, "ON THIS DAY", text)
        return outcome.done("looked back", memories=outcome.untrusted("your notes", text))
    except Exception as e:
        return outcome.failed("on this day", f"{type(e).__name__}: {e}")
