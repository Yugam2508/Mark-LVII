"""
plugins/keep_in_touch.py — a small personal "CRM" so friends and mentors don't
quietly drift away.

    "Remind me to keep in touch with Aarav every two weeks"   action=add person=Aarav every="2 weeks"
    "Prof. Mehta is my supervisor, catch up monthly"          action=add person="Prof. Mehta" every=monthly
          notes="supervisor"
    "I called Aarav today, he got into the band"              action=talked person=Aarav
          notes="got into the band"
    "Who should I catch up with?" / "who am I losing touch with?"   action=due
    "What do I know about Aarav?" / "when did I last talk to Riya?" action=about person=Aarav
    "Pause Riya for a month"                                  action=snooze person=Riya days=30
    "Stop tracking Riya"                                      action=remove person=Riya
    "Show everyone"                                           action=list

Each person has a rhythm (every N days). Someone is due once that many days
have passed since you last talked; the most overdue (relative to their rhythm)
come first. Notes from each catch-up are kept with a date, so before you next
message them Jarvis can remind you what they were up to ("ask how the band
audition went").

"I met Wei, he's moving to Berlin" is kept as well when Wei isn't on the list,
without a rhythm. "I called Aarav" said in passing counts by itself (memory/people.py).

Kept in Jarvis's memory, which travels encrypted between your devices; without a
sync passphrase in "JARVIS Life/Keep In Touch.json". The morning briefing suggests at most one person a day, and not on
days it already did so for them this week. Messaging them is left to the
existing whatsapp_message / send_later tools.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Keep In Touch.json"
EMPTY = {"people": {}}
DEFAULT_EVERY = 30
MAX_NOTES = 30


def _today() -> dt.date:
    return dt.date.today()


def parse_every(text) -> int | None:
    """'2 weeks' → 14, 'monthly' → 30, 'every 10 days' → 10, 'fortnightly' → 14, '21' → 21."""
    s = str(text or "").strip().lower()
    if not s:
        return None
    named = {"daily": 1, "weekly": 7, "fortnightly": 14, "biweekly": 14, "monthly": 30,
             "quarterly": 91, "yearly": 365, "annually": 365}
    for k, v in named.items():
        if k in s:
            return v
    m = re.search(r"(\d+(?:\.\d+)?)?\s*(day|week|month|year)s?", s)
    if m:
        n = float(m.group(1) or 1)
        return max(1, int(round(n * {"day": 1, "week": 7, "month": 30, "year": 365}[m.group(2)])))
    m = re.fullmatch(r"\d+", s)
    return int(s) if m else None


def _every_text(days: int) -> str:
    if not days:
        return "no rhythm"
    for n, word in ((365, "year"), (30, "month"), (7, "week")):
        if days % n == 0:
            k = days // n
            return f"every {word}" if k == 1 else f"every {k} {word}s"
    return "every day" if days == 1 else f"every {days} days"


def match(name: str, people: dict) -> tuple[str | None, list[str]]:
    q = re.sub(r"\s+", " ", str(name or "").strip()).lower()
    if not q:
        return None, []
    keys = {k.lower(): k for k in people}
    if q in keys:
        return keys[q], []
    inside = [k for lk, k in keys.items() if q in lk or lk in q
              or q.split()[0] == lk.split()[0]]
    if len(inside) == 1:
        return inside[0], []
    if inside:
        return None, inside
    close = difflib.get_close_matches(q, list(keys), n=3, cutoff=0.75)
    return (keys[close[0]], []) if len(close) == 1 else (None, [keys[c] for c in close])


def days_since(p: dict, today: dt.date | None = None) -> int | None:
    last = p.get("last")
    if not last:
        return None
    return ((today or _today()) - dt.date.fromisoformat(last)).days


def overdue_ratio(p: dict, today: dt.date | None = None) -> float:
    """How far past their rhythm: 1.0 = exactly due. Never-contacted counts as due now."""
    today = today or _today()
    if p.get("every") == 0:                        # only notes, never "you should call"
        return 0.0
    if p.get("snooze_until") and dt.date.fromisoformat(p["snooze_until"]) > today:
        return 0.0
    ds = days_since(p, today)
    if ds is None:
        added = dt.date.fromisoformat(p.get("added", today.isoformat()))
        return max(1.0, (today - added).days / max(1, p.get("every", DEFAULT_EVERY)))
    return ds / max(1, p.get("every", DEFAULT_EVERY))


def due(people: dict, today: dt.date | None = None) -> list[tuple[str, float]]:
    rows = [(name, overdue_ratio(p, today)) for name, p in people.items()]
    return sorted([r for r in rows if r[1] >= 1.0], key=lambda r: -r[1])


def _last_text(p: dict, today: dt.date | None = None) -> str:
    ds = days_since(p, today)
    if ds is None:
        return "no catch-up logged yet"
    if ds == 0:
        return "talked today"
    if ds == 1:
        return "talked yesterday"
    if ds < 14:
        return f"talked {ds} days ago"
    if ds < 60:
        return f"talked {ds // 7} weeks ago"
    return f"talked {ds // 30} months ago"


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """One suggestion a day: the most overdue person not already suggested in the last 6 days."""
    today = today or _today()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            for name, _ in due(data["people"], today):
                p = data["people"][name]
                last_s = p.get("suggested")
                if last_s and (today - dt.date.fromisoformat(last_s)).days < 6:
                    continue
                p["suggested"] = today.isoformat()
                store.save(FILE, data)
                hint = ""
                if p.get("notes"):
                    hint = f" Last time: {p['notes'][-1]['text']}."
                from plugins import promises
                owed = promises.to(name)
                if owed:
                    hint += f" You promised them: {owed[0]}."
                return [f"Catch up with {name} ({_last_text(p, today)}).{hint}"]
    except Exception:
        return []
    return []


PLUGIN = {
    "name": "keep_in_touch",
    "description": (
        "Keep-in-touch list (personal CRM). Use when the user wants to stay in touch with someone regularly "
        "('keep in touch with Aarav every two weeks'), says they talked to, called, met or messaged someone on "
        "the list or somebody else in their life (log it with notes on what's new with them), asks who they should catch up with or are losing "
        "touch with, asks when they last talked, or wants to snooze or remove "
        "someone. Actions: add (person, every, notes), talked (person, notes, date), due, about, snooze (days), "
        "remove, list. For birthdays use important_dates; to send a message use whatsapp_message or send_later."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | talked | due | about | snooze | remove | list"},
            "person": {"type": "STRING", "description": "The person's name"},
            "every": {"type": "STRING", "description": "add: how often, e.g. '2 weeks', 'monthly', '10 days'"},
            "notes": {"type": "STRING", "description": "add: who they are; talked: what's new with them"},
            "date": {"type": "STRING", "description": "talked: YYYY-MM-DD or 'yesterday' when not today"},
            "days": {"type": "INTEGER", "description": "snooze: how many days"},
        },
        "required": ["action"],
    },
}


def _date(text) -> dt.date | None:
    s = str(text or "").strip().lower()
    if not s or s == "today":
        return _today()
    if s == "yesterday":
        return _today() - dt.timedelta(days=1)
    m = re.search(r"(\d+)\s*days?\s*ago", s)
    if m:
        return _today() - dt.timedelta(days=int(m.group(1)))
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        return None


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    person = re.sub(r"\s+", " ", str(p.get("person") or "").strip())
    notes = str(p.get("notes") or "").strip()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            people = data["people"]

            if action == "add":
                if not person:
                    return outcome.ask("keep in touch", "Who should I help you keep in touch with?")
                every = parse_every(p.get("every")) if p.get("every") else None
                name, _ = match(person, people)
                name = name if name and name.lower() == person.lower() else person
                entry = people.setdefault(name, {"added": _today().isoformat(), "notes": []})
                entry["every"] = every or entry.get("every") or DEFAULT_EVERY
                if notes:
                    entry["about"] = notes
                store.save(FILE, data)
                return outcome.done("keeping in touch", person=name, rhythm=_every_text(entry["every"]),
                                    last=_last_text(entry))

            if action == "list":
                if not people:
                    return outcome.done("listed people", count=0)
                rows = sorted(people.items(), key=lambda kv: -overdue_ratio(kv[1]))
                text = "\n".join(f"{'•' if overdue_ratio(v) >= 1 else ' '} {k} · {_every_text(v.get('every', DEFAULT_EVERY))}"
                                 f" · {_last_text(v)}" for k, v in rows)
                store.show(player, "KEEP IN TOUCH", text)
                return outcome.done("listed people", count=len(people), people=text)

            if action == "due":
                d = due(people)
                if not d:
                    return outcome.done("checked who is due", due=0)
                text = "\n".join(f"{n} ({_last_text(people[n])}, {_every_text(people[n].get('every', DEFAULT_EVERY))})"
                                 + (f" — last time: {people[n]['notes'][-1]['text']}" if people[n].get("notes") else "")
                                 for n, _ in d[:8])
                store.show(player, "TIME TO CATCH UP", text)
                return outcome.done("listed who is due", due=len(d), people=text)

            if not person:
                return outcome.ask(action or "keep in touch", "Who do you mean?")
            if action == "about":
                from plugins import long_term_memory
                return long_term_memory.about_person(person, player)
            name, cands = match(person, people)
            if not name:
                if action in ("talked", "met", "called", "log") and not cands and notes:
                    name = person
                    people[name] = {"added": _today().isoformat(), "notes": [], "every": 0}
                elif action == "talked" and not cands:
                    return outcome.ask("log catch-up", f"{person} isn't on your keep-in-touch list. "
                                       "Add them, and how often should you catch up?")
                elif cands:
                    return outcome.ask(action, f"Which one: {', '.join(cands)}?")
                else:
                    return outcome.failed(action, f"{person} isn't on the list", people=sorted(people)[:15])
            entry = people[name]

            if action in ("talked", "met", "called", "log"):
                day = _date(p.get("date"))
                if day is None:
                    return outcome.ask("log catch-up", "Which day was that?")
                if not entry.get("last") or day.isoformat() > entry["last"]:
                    entry["last"] = day.isoformat()
                entry.pop("snooze_until", None)
                if notes:
                    entry.setdefault("notes", []).append({"date": day.isoformat(), "text": notes})
                    entry["notes"] = entry["notes"][-MAX_NOTES:]
                store.save(FILE, data)
                if entry.get("every") == 0:
                    return outcome.done("noted", person=name, note="kept; they have no catch-up rhythm, "
                                        "which the user can set with 'keep in touch with them every month'")
                nxt = dt.date.fromisoformat(entry["last"]) + dt.timedelta(days=entry.get("every", DEFAULT_EVERY))
                return outcome.done("logged catch-up", person=name, next_due=nxt.isoformat())

            if action == "snooze":
                days = int(p.get("days") or 14)
                entry["snooze_until"] = (_today() + dt.timedelta(days=days)).isoformat()
                store.save(FILE, data)
                return outcome.done("snoozed", person=name, until=entry["snooze_until"])

            if action == "remove":
                people.pop(name)
                store.save(FILE, data)
                return outcome.done("removed", person=name)

        return outcome.failed(action or "keep in touch", "unknown action",
                              actions="add talked due about snooze remove list")
    except Exception as e:
        return outcome.failed(action or "keep in touch", f"{type(e).__name__}: {e}")
