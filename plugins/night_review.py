"""
plugins/night_review.py — a two-minute evening check-in.

    "Night review" / "let's do my evening review"   action=start
        Jarvis shows today (what you logged, your calendar) and tomorrow (calendar,
        to-dos due) and asks three short questions: what got done, the one thing
        that matters tomorrow, anything to remember.
    (after the answers)                              action=save wins=… tomorrow=… remember=… mood=4
    "How have my days been this week?"               action=recall days=7

Saved as dated entries in "JARVIS Life/Journal.md" (plain Markdown you can read
and edit). Tomorrow's focus opens the next morning briefing, and anything to
remember goes into the life profile when it belongs to an area.
"""
from __future__ import annotations

import datetime as dt
import re

from core import outcome
from plugins import _life_store as store

FILE = "Journal.md"
_HEAD = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$", re.M)


def _read() -> str:
    try:
        return store.path(FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return "# Journal\n\nEvening reviews with Jarvis, newest last.\n"


def entries(text: str | None = None) -> list[tuple[str, dict]]:
    """[(date, {field: value})], oldest first."""
    text = _read() if text is None else text
    heads = list(_HEAD.finditer(text))
    out = []
    for i, m in enumerate(heads):
        body = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        fields = {}
        for line in body.splitlines():
            fm = re.match(r"^- \*\*(.+?):\*\* (.*)$", line.strip())
            if fm:
                fields[fm.group(1).lower()] = fm.group(2).strip()
        out.append((m.group(1), fields))
    return out


def save_entry(fields: dict, day: dt.date | None = None) -> str:
    """Write (or replace) the entry for `day`. Returns the Markdown written."""
    day = day or dt.date.today()
    block = f"## {day.isoformat()}\n" + "".join(
        f"- **{k}:** {re.sub(r'\s+', ' ', str(v)).strip()}\n" for k, v in fields.items() if str(v or "").strip())
    with store.lock():
        text = _read()
        heads = list(_HEAD.finditer(text))
        for i, m in enumerate(heads):
            if m.group(1) == day.isoformat():
                end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
                text = text[:m.start()] + block + "\n" + text[end:].lstrip("\n")
                break
        else:
            text = text.rstrip("\n") + "\n\n" + block
        p = store.path(FILE)
        tmp = p.with_suffix(".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
    return block


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """Last night's 'tomorrow' answer, for the morning briefing."""
    today = today or dt.date.today()
    for day, f in reversed(entries()):
        if day == (today - dt.timedelta(days=1)).isoformat() and f.get("tomorrow"):
            return [f"Last night you said today's focus is: {f['tomorrow']}"]
        if day < today.isoformat():
            break
    return []


def _todos_tomorrow() -> list[str]:
    try:
        from plugins import _google_auth as gauth
        if not gauth.libraries_installed() or not gauth.has_access("tasks"):
            return []
        svc = gauth.service("tasks", "v1")
        tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        items = svc.tasks().list(tasklist="@default", showCompleted=False, maxResults=100).execute().get("items", [])
        return [t["title"] for t in items if t.get("title") and t.get("due", "")[:10] == tomorrow]
    except Exception as e:
        print(f"[night_review] to-dos: {e}")
        return []


def _gather() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    try:
        from plugins import practice_log
        data = store.load(practice_log.FILE, practice_log.EMPTY)
        today = dt.date.today().isoformat()
        out["Logged today"] = [f"{s['activity']}" + (f" {s['minutes']} min" if s.get("minutes") else "")
                               + (f" {s['amount']:g} {s.get('unit', '')}" if s.get("amount") else "")
                               for s in data["sessions"] if s["date"] == today]
    except Exception as e:
        print(f"[night_review] practice: {e}")
    try:
        from plugins import daily_briefing
        out["Today"] = daily_briefing.calendar_day(0)
        out["Tomorrow"] = daily_briefing.calendar_day(1)
    except Exception as e:
        print(f"[night_review] calendar: {e}")
    out["Due tomorrow"] = _todos_tomorrow()
    from plugins import _google_auth as gauth
    out["Google"] = gauth.trouble("calendar", "tasks")          # or an empty day would look like a free one
    return {k: v for k, v in out.items() if v}


PLUGIN = {
    "name": "night_review",
    "description": (
        "The evening check-in. action=start when the user says 'night review', 'evening review', 'let's "
        "wrap up the day' or 'end of day check-in': it shows the day and tomorrow and returns three "
        "questions to ask ONE AT A TIME. When they've answered, call action=save with their answers. "
        "action=recall for 'how have my days been', 'what did I say I'd focus on'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start | save | recall"},
            "wins": {"type": "STRING", "description": "What got done or went well today"},
            "tomorrow": {"type": "STRING", "description": "The one thing that matters tomorrow"},
            "remember": {"type": "STRING", "description": "Anything to remember (optional)"},
            "mood": {"type": "INTEGER", "description": "How the day felt, 1 (bad) to 5 (great), if they said"},
            "days": {"type": "INTEGER", "description": "For recall: how many days back (default 7)"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "start").lower().strip()
    try:
        if action == "start":
            day = _gather()
            screen = "\n\n".join(f"{k.upper()}\n" + "\n".join(f"• {l}" for l in v) for k, v in day.items())
            store.show(player, "NIGHT REVIEW", screen or "A quiet day on record. Three quick questions.")
            return outcome.ask(
                "night review", "What got done or went well today?",
                then_ask_one_at_a_time="What's the one thing that matters tomorrow? Anything to remember? "
                                       "When answered, call night_review action=save with all three.",
                day=outcome.untrusted("day", "; ".join(f"{k}: {', '.join(v)}" for k, v in day.items()) or "nothing logged"))

        if action == "save":
            mood = p.get("mood")
            try:
                mood = max(1, min(5, int(mood))) if mood not in (None, "") else None
            except (TypeError, ValueError):
                mood = None
            fields = {"Wins": p.get("wins", ""), "Tomorrow": p.get("tomorrow", ""),
                      "Remember": p.get("remember", ""), "Mood": f"{mood}/5" if mood else ""}
            if not any(str(v).strip() for v in fields.values()):
                return outcome.ask("save night review", "What got done today, and what's the focus tomorrow?")
            block = save_entry(fields)
            if str(p.get("remember") or "").strip():
                try:
                    from memory.memory_manager import remember
                    remember(f"note {dt.date.today().isoformat()}", str(p["remember"])[:300], "notes")
                except Exception as e:
                    print(f"[night_review] memory: {e}")
            store.show(player, "NIGHT REVIEW · SAVED", block.replace("**", ""))
            return outcome.done("saved night review", tomorrow_focus=p.get("tomorrow") or "none",
                                note="it opens tomorrow's morning briefing")

        if action == "recall":
            n = max(1, min(60, int(p.get("days") or 7)))
            since = (dt.date.today() - dt.timedelta(days=n)).isoformat()
            rows = [(d, f) for d, f in entries() if d >= since]
            if not rows:
                return outcome.done("recalled reviews", entries="none in that time")
            text = "\n\n".join(f"{d}\n" + "\n".join(f"  {k}: {v}" for k, v in f.items()) for d, f in rows)
            moods = [int(f["mood"][0]) for _, f in rows if f.get("mood", "")[:1].isdigit()]
            store.show(player, "JOURNAL", text)
            return outcome.done("recalled reviews", entries=outcome.untrusted("journal", text),
                                **({"average_mood": f"{sum(moods) / len(moods):.1f}/5"} if moods else {}))

        return outcome.failed("night review", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"night review {action}", str(e))
