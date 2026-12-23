"""
plugins/promises.py — small promises, both ways, so nothing slips.

    "I told Riya I'd send her the lab notes by Friday"   action=add who=Riya what="send the lab notes" by=friday
    "Dev said he'd return the slides tomorrow"            action=add who=Dev what="return the slides" by=tomorrow direction=theirs
    "What did I promise people?"                           action=list direction=mine
    "What am I waiting on?"                                action=list direction=theirs
    "Sent Riya the notes" / "Dev sent the slides"          action=done who=Riya (what=notes)
    "Drop the slides one"                                  action=drop what=slides

"mine" = something you promised someone; "theirs" = something someone
promised you (you're waiting for it). The morning briefing lists your own
promises due today or overdue, and things you're waiting on that are 2+ days
late (a good moment for a polite nudge — the assistant can draft one with
the messaging tools, never sending it on its own).

Kept in Jarvis's memory (memory/people.py), or without a sync passphrase in
"JARVIS Life/Promises.json".
"""
from __future__ import annotations

import datetime as dt
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Promises.json"
EMPTY = {"items": []}
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _today() -> dt.date:
    return dt.date.today()


def parse_by(text, today: dt.date | None = None) -> dt.date | None:
    today = today or _today()
    s = str(text or "").strip().lower()
    if not s:
        return None
    if s in ("today", "tonight"):
        return today
    if s == "tomorrow":
        return today + dt.timedelta(days=1)
    if "next week" in s:
        return today + dt.timedelta(days=7 - today.weekday())
    if "end of the week" in s or "this week" in s:
        return today + dt.timedelta(days=max(0, 4 - today.weekday()))
    m = re.search(r"in (\d+) (day|week)s?", s)
    if m:
        return today + dt.timedelta(days=int(m.group(1)) * (7 if m.group(2) == "week" else 1))
    for i, d in enumerate(_DAYS):
        if re.search(rf"\b{d}", s):
            ahead = (i - today.weekday()) % 7  # 'by Friday' on a Friday = today
            return today + dt.timedelta(days=ahead)
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def _open(items: list[dict]) -> list[dict]:
    return [i for i in items if not i.get("closed")]


def _fmt(i: dict, today: dt.date | None = None) -> str:
    today = today or _today()
    head = f"You → {i['who']}: {i['what']}" if i["dir"] == "mine" else f"{i['who']} → you: {i['what']}"
    if i.get("by"):
        n = (dt.date.fromisoformat(i["by"]) - today).days
        when = "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days" if n > 1 else f"{-n} days late"
        head += f" ({when})"
    return head


def to(person: str) -> list[str]:
    """What the user promised this person and hasn't done."""
    from memory import people
    return [i["what"] for i in _open(store.load(FILE, EMPTY)["items"]) if i["dir"] == "mine" and people.same(i["who"], person)]


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    try:
        items = _open(store.load(FILE, EMPTY)["items"])
    except Exception:
        return []
    mine = [i for i in items if i["dir"] == "mine" and i.get("by") and i["by"] <= today.isoformat()]
    late = [i for i in items if i["dir"] == "theirs" and i.get("by")
            and (today - dt.date.fromisoformat(i["by"])).days >= 2]
    out = []
    if mine:
        out.append("You promised: " + "; ".join(f"{i['what']} for {i['who']}" for i in mine[:3]) + ".")
    if late:
        out.append("Still waiting on: " + "; ".join(f"{i['who']} ({i['what']})" for i in late[:3]) + ".")
    return out


PLUGIN = {
    "name": "promises",
    "description": (
        "Tracks small promises both ways: things the user promised someone ('I told Riya I'd send the notes by "
        "Friday') and things someone promised the user ('Dev said he'd return the slides tomorrow'). Use when the "
        "user mentions such a promise, asks what they promised or what they're waiting on, or says one was done "
        "or should be dropped. Actions: add (who, what, by, direction mine|theirs), list (direction), done, drop. "
        "For the user's own tasks with no other person use the to-do list."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | list | done | drop"},
            "who": {"type": "STRING", "description": "The other person"},
            "what": {"type": "STRING", "description": "What was promised"},
            "by": {"type": "STRING", "description": "Due: today, tomorrow, friday, next week, YYYY-MM-DD"},
            "direction": {"type": "STRING", "description": "mine (I promised) or theirs (they promised me)"},
        },
        "required": ["action"],
    },
}


def _find(items: list[dict], who: str, what: str) -> list[dict]:
    w, t = who.lower().strip(), what.lower().strip()
    out = _open(items)
    if w:
        out = [i for i in out if w.split()[0] in i["who"].lower()]
    if t:
        words = [x for x in re.findall(r"[a-z0-9]+", t) if len(x) > 2]
        out = [i for i in out if t in i["what"].lower() or any(x in i["what"].lower() for x in words)]
    return out


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    who = re.sub(r"\s+", " ", str(p.get("who") or "").strip())
    what = str(p.get("what") or "").strip()
    direction = "theirs" if str(p.get("direction") or "").lower().startswith(("their", "they", "wait")) else "mine"
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            items = data["items"]

            if action == "add":
                if not who or not what:
                    return outcome.ask("add promise", "Who is it with, and what was promised?")
                by = parse_by(p.get("by"))
                if p.get("by") and not by:
                    return outcome.ask("add promise", "By when?")
                it = {"id": uuid.uuid4().hex[:8], "dir": direction, "who": who, "what": what,
                      "made": _today().isoformat()}
                if by:
                    it["by"] = by.isoformat()
                items.append(it)
                store.save(FILE, data)
                return outcome.done("noted promise", summary=_fmt(it))

            if action == "list":
                rows = _open(items)
                if p.get("direction"):
                    rows = [i for i in rows if i["dir"] == direction]
                if who:
                    rows = [i for i in rows if who.lower().split()[0] in i["who"].lower()]
                if not rows:
                    return outcome.done("listed promises", open=0)
                rows.sort(key=lambda i: i.get("by") or "9999")
                text = "\n".join("• " + _fmt(i) for i in rows)
                store.show(player, "PROMISES", text)
                return outcome.done("listed promises", open=len(rows), items=text)

            if action in ("done", "drop"):
                hits = _find(items, who, what)
                if not hits:
                    return outcome.failed(action, "no open promise matches", who=who or None, what=what or None)
                if len(hits) > 1:
                    return outcome.ask(action, "Which one: " + "; ".join(_fmt(i) for i in hits[:5]) + "?")
                hits[0]["closed"] = _today().isoformat()
                hits[0]["result"] = "kept" if action == "done" else "dropped"
                store.save(FILE, data)
                return outcome.done("kept" if action == "done" else "dropped", promise=_fmt(hits[0]))

        return outcome.failed(action, "unknown action", actions="add list done drop")
    except Exception as e:
        return outcome.failed(action or "promises", f"{type(e).__name__}: {e}")
