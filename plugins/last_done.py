"""
plugins/last_done.py — "when did I last…?" for the things nobody schedules:
a haircut, changing the bedsheets, calling Grandma, cleaning the bike, a
dentist visit, descaling the kettle.

    "I got a haircut today"                         action=did thing=haircut
    "Changed the bedsheets yesterday"               action=did thing=bedsheets date=yesterday
    "When did I last get a haircut?"                action=when thing=haircut
    "Remind me if I haven't cleaned the bike in 3 weeks"   action=every thing="clean bike" every="3 weeks"
    "What's overdue?"                               action=overdue
    "Show the list"                                 action=list

Every "did" is kept (the last 20), so "when did I last…" also says the usual
gap ("about every 5 weeks"). With an interval, the morning briefing mentions
the thing once it's overdue, one item a day, at most once a week each.

Kept in "JARVIS Life/Last Done.json" beside the life profile.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Last Done.json"
EMPTY = {"things": {}}
KEEP = 20


def _today() -> dt.date:
    return dt.date.today()


def _key(text: str) -> str:
    s = re.sub(r"\b(my|the|a|an|got|get|did|do|done|last)\b", " ", str(text or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def parse_every(text) -> int | None:
    s = str(text or "").lower()
    m = re.search(r"(\d+)?\s*(day|week|month|year)s?", s)
    if m:
        return int(m.group(1) or 1) * {"day": 1, "week": 7, "month": 30, "year": 365}[m.group(2)]
    for word, n in (("weekly", 7), ("fortnight", 14), ("monthly", 30), ("yearly", 365), ("daily", 1)):
        if word in s:
            return n
    return int(s) if s.strip().isdigit() else None


def _date(text) -> dt.date | None:
    s = str(text or "").strip().lower()
    if not s or s == "today":
        return _today()
    if s == "yesterday":
        return _today() - dt.timedelta(days=1)
    m = re.search(r"(\d+)\s*(day|week)s?\s*ago", s)
    if m:
        return _today() - dt.timedelta(days=int(m.group(1)) * (7 if m.group(2) == "week" else 1))
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def match(q: str, things: dict) -> list[str]:
    k = _key(q)
    if k in things:
        return [k]
    hits = [t for t in things if k and (k in t or t in k)]
    if hits:
        return hits
    words = {w.rstrip("s") for w in k.split() if len(w) > 2}
    hits = [t for t in things if words & {w.rstrip("s") for w in t.split()}]
    return hits or difflib.get_close_matches(k, list(things), n=3, cutoff=0.7)


def _span(days: int) -> str:
    if days < 14:
        return f"{days} day{'s' if days != 1 else ''}"
    if days < 60:
        return f"{round(days / 7)} weeks"
    if days < 730:
        return f"{round(days / 30.4)} months"
    return f"{round(days / 365)} years"


def usual_gap(dates: list[str]) -> int | None:
    ds = sorted(dt.date.fromisoformat(d) for d in dates)
    gaps = [(b - a).days for a, b in zip(ds, ds[1:]) if (b - a).days > 0]
    if len(gaps) < 2:
        return None
    gaps.sort()
    return gaps[len(gaps) // 2]


def overdue(things: dict, today: dt.date | None = None) -> list[tuple[str, int, int]]:
    """[(key, days since, interval)] most overdue first."""
    today = today or _today()
    out = []
    for k, t in things.items():
        if not t.get("every") or not t.get("dates"):
            continue
        since = (today - dt.date.fromisoformat(max(t["dates"]))).days
        if since >= t["every"]:
            out.append((k, since, t["every"]))
    return sorted(out, key=lambda r: -(r[1] / r[2]))


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            for k, since, _ in overdue(data["things"], today):
                t = data["things"][k]
                if t.get("nudged") and (today - dt.date.fromisoformat(t["nudged"])).days < 7:
                    continue
                t["nudged"] = today.isoformat()
                store.save(FILE, data)
                return [f"It's been {_span(since)} since: {t['name']}."]
    except Exception:
        return []
    return []


PLUGIN = {
    "name": "last_done",
    "description": (
        "'When did I last…?' tracker for occasional chores and things (haircut, bedsheets, calling grandma, "
        "cleaning the bike, dentist). Use when the user says they just did one of those, asks when they last did "
        "something, wants a nudge if something hasn't been done in a while, or asks what's overdue. Actions: did "
        "(thing, date), when, every (thing, every '3 weeks'), overdue, list, forget. For daily habits use habits; "
        "for training sessions use practice_log."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "did | when | every | overdue | list | forget"},
            "thing": {"type": "STRING", "description": "e.g. haircut, bedsheets, call Grandma"},
            "date": {"type": "STRING", "description": "did: 'yesterday', '3 days ago' or YYYY-MM-DD when not today"},
            "every": {"type": "STRING", "description": "every: interval like '3 weeks', 'monthly'; 'none' to stop"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "when").strip().lower()
    thing = str(p.get("thing") or "").strip()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            things = data["things"]

            if action in ("overdue", "list"):
                rows = overdue(things) if action == "overdue" else sorted(
                    ((k, (_today() - dt.date.fromisoformat(max(t["dates"]))).days, t.get("every") or 0)
                     for k, t in things.items() if t.get("dates")), key=lambda r: -r[1])
                if not rows:
                    return outcome.done(action, count=0)
                text = "\n".join(f"{things[k]['name']}: " + (f"{_span(s)} ago" if s else "today") + (f" (every {_span(e)})" if e else "")
                                 for k, s, e in rows)
                store.show(player, "OVERDUE" if action == "overdue" else "LAST DONE", text)
                return outcome.done(action, items=text)

            k = _key(thing)
            if not k:
                return outcome.ask(action, "What was it?")
            hits = match(thing, things)

            if action in ("did", "done"):
                day = _date(p.get("date"))
                if not day:
                    return outcome.ask("did", "Which day was that?")
                key = hits[0] if len(hits) == 1 else k
                t = things.setdefault(key, {"name": thing, "dates": []})
                prev = max(t["dates"]) if t["dates"] else None
                if day.isoformat() not in t["dates"]:
                    t["dates"] = sorted(t["dates"] + [day.isoformat()])[-KEEP:]
                t.pop("nudged", None)
                store.save(FILE, data)
                gap = (day - dt.date.fromisoformat(prev)).days if prev and prev < day.isoformat() else None
                return outcome.done("noted", thing=t["name"], date=day.isoformat(),
                                    previous_was=f"{_span(gap)} before" if gap else None)

            if len(hits) > 1:
                return outcome.ask(action, "Which one: " + ", ".join(things[h]["name"] for h in hits) + "?")

            if action == "every":
                n = parse_every(p.get("every"))
                off = str(p.get("every") or "").strip().lower() in ("none", "off", "stop")
                if not n and not off:
                    return outcome.ask("every", "How often, like every 3 weeks?")
                key = hits[0] if hits else k
                t = things.setdefault(key, {"name": thing, "dates": []})
                if off:
                    t.pop("every", None)
                else:
                    t["every"] = n
                store.save(FILE, data)
                return outcome.done("interval set", thing=t["name"], every=None if off else _span(n),
                                    note=None if t["dates"] else "say when you last did it so I can count from then")

            if not hits:
                return outcome.done("checked", thing=thing, found=False)
            t = things[hits[0]]

            if action == "when":
                if not t["dates"]:
                    return outcome.done("checked", thing=t["name"], found=False)
                last = max(t["dates"])
                since = (_today() - dt.date.fromisoformat(last)).days
                gap = usual_gap(t["dates"])
                return outcome.done("last done", thing=t["name"], date=last, ago=_span(since) if since else "today",
                                    usually_every=_span(gap) if gap else None, times_logged=len(t["dates"]))

            if action == "forget":
                things.pop(hits[0])
                store.save(FILE, data)
                return outcome.done("forgotten", thing=t["name"])

        return outcome.failed(action, "unknown action", actions="did when every overdue list forget")
    except Exception as e:
        return outcome.failed(action or "last done", f"{type(e).__name__}: {e}")
