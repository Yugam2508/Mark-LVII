"""
plugins/important_dates.py — birthdays, anniversaries and other yearly dates.

    "Aarav's birthday is 14 March 2005"              action=add person=Aarav date=2005-03-14
    "Mum and Dad's anniversary is on 22 November"    action=add person="Mum and Dad" occasion=anniversary date=11-22
    "Riya likes sketching and matcha"                action=add person=Riya notes="likes sketching, matcha"
    "When is Aarav's birthday?"                      action=when person=Aarav
    "What's coming up?" / "birthdays this month"     action=upcoming (days=30 by default)
    "Change Riya's birthday to 3 May"                action=edit person=Riya date=05-03
    "Gift ideas for Aarav under 2000 rupees"         action=gifts person=Aarav budget="2000 rupees"
    "Priya keeps looking at film cameras, remember that for a present"
                                                     action=gift_idea person=Priya notes="film camera"
    "I gave Priya the film camera"                   action=gave person=Priya notes="film camera"
    "Forget Aarav's birthday"                        action=remove person=Aarav
    "Show all the dates"                             action=list

The date is YYYY-MM-DD when the year is known (so Jarvis can say the age they
turn, or which anniversary it is) and MM-DD when it isn't. Someone born on
29 February is wished on 28 February in years that have no 29th.

Kept in Jarvis's memory (memory/people.py), or without a sync passphrase in
"JARVIS Life/Important Dates.json" and "Gift Ideas.json". The morning briefing mentions a date on the day, the day before and a
week before.

Sending the wish itself is not this plugin's job: the assistant can use the
existing `whatsapp_message` tool to send it now, or `send_later` to schedule it
for the morning of the day. This file never calls them.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Important Dates.json"
EMPTY = {"dates": []}
GIFTS = "Gift Ideas.json"
NO_GIFTS = {"items": []}

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


# ─────────────────────────────────────────────────────────────────────────────
#  Dates
# ─────────────────────────────────────────────────────────────────────────────
def _month(word: str) -> int | None:
    return _MONTHS.get(word.strip(".").lower()[:3])


def parse_date(value) -> tuple[int | None, int, int] | None:
    """(year or None, month, day) from 'YYYY-MM-DD', 'MM-DD', '14 March 2005' or 'March 14'.

    None when it isn't a real calendar date. 29 February is accepted without a
    year (it is checked against a leap year) and with a leap year only.
    """
    s = str(value or "").strip().lower().replace("/", "-")
    if not s:
        return None
    y = m = d = None
    if mt := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s):
        y, m, d = (int(x) for x in mt.groups())
    elif mt := re.fullmatch(r"-{0,2}(\d{1,2})-(\d{1,2})", s):
        m, d = int(mt.group(1)), int(mt.group(2))
    else:
        s2 = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s).replace(",", " ")
        s2 = re.sub(r"\bof\b", " ", s2)
        if mt := re.fullmatch(r"\s*(\d{1,2})\s+([a-z.]+)\s*(\d{4})?\s*", s2):
            d, m, y = int(mt.group(1)), _month(mt.group(2)), mt.group(3)
        elif mt := re.fullmatch(r"\s*([a-z.]+)\s+(\d{1,2})\s*(\d{4})?\s*", s2):
            m, d, y = _month(mt.group(1)), int(mt.group(2)), mt.group(3)
        else:
            return None
        y = int(y) if y else None
    if not m:
        return None
    try:
        dt.date(y if y else 2000, m, d)
    except (ValueError, TypeError):
        return None
    if y is not None and not (1900 <= y <= dt.date.today().year + 1):
        return None
    return y, m, d


def _on(year: int, month: int, day: int) -> dt.date:
    """The date in `year`; 29 Feb becomes 28 Feb when the year has no 29th."""
    try:
        return dt.date(year, month, day)
    except ValueError:
        return dt.date(year, month, 28)


def _md(rec: dict) -> tuple[int, int]:
    m, d = str(rec.get("date") or "01-01").split("-")[:2]
    return int(m), int(d)


def next_date(rec: dict, today: dt.date | None = None) -> dt.date:
    """The next time this date comes round, today included."""
    today = today or dt.date.today()
    m, d = _md(rec)
    when = _on(today.year, m, d)
    return when if when >= today else _on(today.year + 1, m, d)


def _poss(name: str) -> str:
    return name + ("'" if name.endswith("s") else "'s")


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _years(rec: dict, when: dt.date) -> str:
    """'turns 21' / '25th anniversary' / '' — only when the first year is known."""
    y = rec.get("year")
    if not isinstance(y, int) or when.year <= y:
        return ""
    n = when.year - y
    occ = rec.get("occasion", "birthday")
    if occ == "birthday":
        return f"turns {n}"
    if occ == "anniversary":
        return f"{_ordinal(n)} anniversary"
    return f"{n} years"


def _label(rec: dict) -> str:
    return f"{_poss(rec['person'])} {rec.get('occasion', 'birthday')}"


def _describe(rec: dict, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    when = next_date(rec, today)
    days = (when - today).days
    rel = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
    extra = _years(rec, when)
    return f"{_label(rec)} — {when.strftime('%a %d %b')} ({rel}{', ' + extra if extra else ''})"


def _render(rec: dict, today: dt.date | None = None) -> str:
    lines = [_describe(rec, today)]
    if rec.get("year"):
        lines.append(f"Since {rec['year']}")
    if rec.get("notes"):
        lines.append(f"Notes: {rec['notes']}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
#  Records
# ─────────────────────────────────────────────────────────────────────────────
def _occasion(value) -> str:
    o = re.sub(r"\s+", " ", str(value or "").strip().lower())
    if not o or o in ("bday", "b-day", "birth day", "birthday"):
        return "birthday"
    if o.startswith("anniv") or o in ("wedding anniversary", "marriage anniversary"):
        return "anniversary"
    return o[:60]


def _person(value) -> str:
    p = re.sub(r"\s+", " ", str(value or "").strip())
    p = re.sub(r"(?:'s|')$", "", p).strip()
    return p[:80]


def _matches(data: dict, person: str, occasion: str = "") -> list[dict]:
    q = person.lower()
    recs = data["dates"]
    if not q:
        return []
    found = [r for r in recs if r["person"].lower() == q]
    if not found:
        found = [r for r in recs if q in r["person"].lower() or r["person"].lower() in q]
    if not found:
        names = sorted({r["person"].lower() for r in recs})
        close = difflib.get_close_matches(q, names, n=1, cutoff=0.75)
        found = [r for r in recs if close and r["person"].lower() == close[0]]
    if occasion:
        occ = _occasion(occasion)
        narrowed = [r for r in found if r.get("occasion") == occ]
        return narrowed
    return found


def _pick(data: dict, p: dict, what: str):
    """(record, None) or (None, an outcome string to return)."""
    person = _person(p.get("person"))
    if not person:
        return None, outcome.ask(what, "Whose date?")
    found = _matches(data, person, str(p.get("occasion") or "").strip())
    if not found:
        return None, outcome.failed(what, f"no saved date for {person}", person=person)
    if len(found) > 1:
        opts = ", ".join(_label(r) for r in found)
        return None, outcome.ask(what, f"Which one: {opts}?", person=person)
    return found[0], None


def _parse_days(value, default: int = 30) -> int:
    try:
        n = int(float(str(value)))
    except (TypeError, ValueError):
        return default
    return max(0, min(n, 366))


def upcoming(data: dict, days: int = 30, today: dt.date | None = None) -> list[tuple[int, dict]]:
    today = today or dt.date.today()
    out = []
    for r in data["dates"]:
        try:
            n = (next_date(r, today) - today).days
        except Exception:
            continue
        if n <= days:
            out.append((n, r))
    out.sort(key=lambda x: (x[0], x[1]["person"].lower()))
    return out


# ─────────────────────────────────────────────────────────────────────────────
#  Gift ideas
# ─────────────────────────────────────────────────────────────────────────────
def gifts_for(person: str) -> tuple[list[str], list[str]]:
    """(ideas the user had for them, what they were given already)."""
    from memory import people
    rows = [g for g in store.load(GIFTS, NO_GIFTS)["items"] if people.same(g.get("person"), person)]
    return [g["idea"] for g in rows if not g.get("given")], [g["idea"] for g in rows if g.get("given")]


def _note_gift(person: str, idea: str, given: bool) -> str:
    from memory import people
    with store.lock():
        data = store.load(GIFTS, NO_GIFTS)
        words = set(re.findall(r"\w{3,}", idea.lower()))
        mine = [g for g in data["items"] if people.same(g.get("person"), person)]
        rec = next((g for g in mine if g["idea"].lower() == idea.lower()), None) or next(
            (g for g in mine if given and not g.get("given") and words & set(re.findall(r"\w{3,}", g["idea"].lower()))), None)
        if rec is None:
            rec = {"id": uuid.uuid4().hex[:8], "person": person, "idea": idea, "made": dt.date.today().isoformat()}
            data["items"].append(rec)
        if given:
            rec["given"] = dt.date.today().isoformat()
        store.save(GIFTS, data)
    return outcome.done("noted gift", person=person, idea=rec["idea"], given=rec.get("given"))


def _home() -> str:
    try:
        from memory import memory_manager as mm
        return mm._entry_value((mm.load_memory().get("identity") or {}).get("city"))
    except Exception:
        return ""


def _model_gifts(rec: dict, budget: str, today: dt.date | None = None) -> list[str] | None:
    try:
        from core import gemini
        when = next_date(rec, today) if rec.get("date") else None
        age = _years(rec, when) if when else ""
        ideas, given = gifts_for(rec["person"])
        home = _home()
        prompt = (
            f"Suggest 6 thoughtful gift ideas for {rec['person']}" + (f"'s {rec.get('occasion', 'birthday')}" if when else "")
            + (f" ({age})" if age else "")
            + (f" on {when.strftime('%d %B')}" if when else "") + "."
            + (f" What I know about them: {rec['notes']}." if rec.get("notes") else "")
            + (f" Ideas I had myself, to build on: {'; '.join(ideas)}." if ideas else "")
            + (f" Already given, so not again: {'; '.join(given)}." if given else "")
            + (f" Budget: {budget}." if budget else "")
            + (f" The giver lives in {home}." if home else "") + " Be specific (not just 'a book'), mix one experience with things, "
              "and keep each idea under 15 words. Reply as JSON: {\"ideas\": [short strings]}."
        )
        data = gemini.as_json(prompt, tier=gemini.FAST)
        if not isinstance(data, dict):
            return None
        ideas = [str(i).strip()[:120] for i in data.get("ideas", []) if str(i).strip()]
        return ideas[:8] or None
    except Exception:
        return None


def _gifts(rec: dict, budget: str, player) -> str:
    ideas = _model_gifts(rec, budget)
    notes = rec.get("notes", "")
    mine, given = gifts_for(rec["person"])
    text = (_render(rec) if rec.get("date") else rec["person"]) + (f"\nBudget: {budget}" if budget else "")
    if mine:
        text += "\n\nYour own ideas:\n" + "\n".join(f"• {i}" for i in mine)
    if given:
        text += "\n\nAlready given:\n" + "\n".join(f"• {i}" for i in given)
    if ideas:
        text += "\n\nIdeas:\n" + "\n".join(f"• {i}" for i in ideas)
    store.show(player, f"GIFT IDEAS · {rec['person'].upper()}", text)
    if not ideas:
        return outcome.done("gift ideas", person=rec["person"], occasion=rec.get("occasion"),
                            saved_notes=notes or "none", your_ideas="; ".join(mine) or None, already_given="; ".join(given) or None,
                            suggestions="model unavailable — suggest ideas from the saved notes yourself"
                            if notes else "model unavailable and nothing saved about them — ask what they like")
    return outcome.done("gift ideas", person=rec["person"], occasion=rec.get("occasion"),
                        saved_notes=notes or "none", your_ideas="; ".join(mine) or None,
                        already_given="; ".join(given) or None, budget=budget or None, shown_on_screen=True) + \
        "\n" + outcome.untrusted("gift_model", "\n".join(f"- {i}" for i in ideas))


# ─────────────────────────────────────────────────────────────────────────────
#  Briefing
# ─────────────────────────────────────────────────────────────────────────────
def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or dt.date.today()
    try:
        data = store.load(FILE, EMPTY)
    except Exception:
        return []
    out = []
    for n, r in upcoming(data, 7, today):
        if n not in (0, 1, 7):
            continue
        when = next_date(r, today)
        extra = _years(r, when)
        tag = f" ({extra})" if extra else ""
        if n == 0:
            out.append(f"It's {_label(r)} today{tag} — want me to send a message?")
        elif n == 1:
            out.append(f"{_label(r)} is tomorrow{tag}")
        else:
            ideas = gifts_for(r["person"])[0]
            out.append(f"{_label(r)} is in a week, on {when.strftime('%a %d %b')}{tag}"
                       + (f" — time to sort a gift{'; your idea was: ' + ideas[-1] if ideas else ''}" if r.get("occasion") in ("birthday", "anniversary") else ""))
    return out[:3]


# ─────────────────────────────────────────────────────────────────────────────
#  Tool
# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "important_dates",
    "description": (
        "Birthdays, anniversaries and other yearly dates for people in the user's life: save one "
        "('Aarav's birthday is 14 March 2005'), 'when is X's birthday?', 'what's coming up?', change or "
        "forget a date, notes about the person (likes, relationship, gift ideas), and 'gift ideas for X' "
        "with an optional budget; also an idea for a present the user mentions, with or without a date "
        "(gift_idea, idea in notes), and what they gave someone (gave). To actually send a wish use whatsapp_message or send_later. "
        "Do NOT use for one-off calendar events or meetings (use calendar_control) or for life goals "
        "(use life_profile)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "add | when | upcoming | list | edit | remove | gifts | gift_idea | gave"},
            "person": {"type": "STRING", "description": "Who the date belongs to: 'Aarav', 'Mum and Dad'"},
            "occasion": {"type": "STRING",
                         "description": "birthday (default) | anniversary | any other words, e.g. 'name day'"},
            "date": {"type": "STRING",
                     "description": "YYYY-MM-DD when the year is known (birth/wedding year), MM-DD when not"},
            "notes": {"type": "STRING",
                      "description": "What they like, gift ideas, how they're related. On add it is "
                                     "appended; on edit it replaces the notes"},
            "new_person": {"type": "STRING", "description": "For edit: a new name for the person"},
            "days": {"type": "NUMBER", "description": "For upcoming: how many days ahead (default 30)"},
            "budget": {"type": "STRING", "description": "For gifts: e.g. '2000 rupees'"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "upcoming").lower().strip()
    action = {"get": "when", "find": "when", "coming": "upcoming", "next": "upcoming", "delete": "remove",
              "forget": "remove", "update": "edit", "gift": "gifts", "gift_ideas": "gifts",
              "save": "add", "all": "list", "given": "gave"}.get(action, action)
    try:
        if action in ("gift_idea", "gave"):
            person, idea = _person(p.get("person")), str(p.get("notes") or "").strip()[:200]
            if not person or not idea:
                return outcome.ask("note a gift", "Who is it for, and what is it?")
            return _note_gift(person, idea, action == "gave")
        gift_rec = None
        with store.lock():
            data = store.load(FILE, EMPTY)
            if not isinstance(data.get("dates"), list):
                data["dates"] = []

            if action == "add":
                person = _person(p.get("person"))
                if not person:
                    return outcome.ask("save a date", "Whose date is it?")
                occ = _occasion(p.get("occasion"))
                notes = str(p.get("notes") or "").strip()[:500]
                raw = p.get("date")
                parsed = parse_date(raw) if raw else None
                if raw and parsed is None:
                    return outcome.ask("save a date", f"I couldn't read '{raw}' as a date — which day and month?",
                                       person=person)
                existing = [r for r in data["dates"]
                            if r["person"].lower() == person.lower() and r.get("occasion") == occ]
                rec = existing[0] if existing else None
                if rec is None:
                    if parsed is None:
                        return outcome.ask("save a date", f"What's the date of {_poss(person)} {occ}?",
                                           person=person)
                    rec = {"id": uuid.uuid4().hex[:8], "person": person, "occasion": occ}
                    data["dates"].append(rec)
                if parsed:
                    y, m, d = parsed
                    rec["date"] = f"{m:02d}-{d:02d}"
                    rec["year"] = y
                if notes:
                    old = rec.get("notes", "")
                    rec["notes"] = (old + "; " + notes if old and notes.lower() not in old.lower() else old or notes)[:1000]
                store.save(FILE, data)
                store.show(player, "IMPORTANT DATES", _render(rec))
                when = next_date(rec)
                return outcome.done("saved date" if not existing else "updated date", date=_describe(rec),
                                    next=when.isoformat(), year_known=bool(rec.get("year")),
                                    notes=rec.get("notes") or None)

            if action in ("upcoming", "list"):
                days = 366 if action == "list" else _parse_days(p.get("days"))
                items = upcoming(data, days)
                if not items:
                    return outcome.done("listed dates", within_days=days,
                                        dates="none saved" if not data["dates"] else "nothing in that window")
                lines = [_describe(r) for _, r in items]
                store.show(player, "IMPORTANT DATES", "\n".join(lines))
                return outcome.done("listed dates", within_days=days, count=len(lines),
                                    dates=" | ".join(lines[:10]) + (" | …" if len(lines) > 10 else ""))

            if action == "when":
                person = _person(p.get("person"))
                if not person:
                    return outcome.ask("look up a date", "Whose date?")
                found = _matches(data, person, str(p.get("occasion") or "").strip())
                if not found:
                    return outcome.failed("look up a date", f"no saved date for {person}", person=person)
                text = "\n\n".join(_render(r) for r in found)
                store.show(player, "IMPORTANT DATES", text)
                return outcome.done("looked up date", dates=" | ".join(_describe(r) for r in found),
                                    notes=" | ".join(r["notes"] for r in found if r.get("notes")) or None)

            if action == "remove":
                rec, err = _pick(data, p, "forget a date")
                if err:
                    return err
                data["dates"].remove(rec)
                store.save(FILE, data)
                return outcome.done("removed date", removed=_label(rec))

            if action == "edit":
                rec, err = _pick(data, p, "change a date")
                if err:
                    return err
                changed = []
                if p.get("date"):
                    parsed = parse_date(p.get("date"))
                    if parsed is None:
                        return outcome.ask("change a date", f"I couldn't read '{p.get('date')}' as a date — "
                                           "which day and month?", person=rec["person"])
                    y, m, d = parsed
                    rec["date"], rec["year"] = f"{m:02d}-{d:02d}", y
                    changed.append("date")
                if p.get("notes") is not None and str(p.get("notes")).strip():
                    rec["notes"] = str(p["notes"]).strip()[:1000]
                    changed.append("notes")
                new_person = _person(p.get("new_person"))
                if new_person:
                    rec["person"] = new_person
                    changed.append("name")
                if not changed:
                    return outcome.ask("change a date", "What should change — the date, the notes or the name?",
                                       current=_describe(rec))
                store.save(FILE, data)
                store.show(player, "IMPORTANT DATES", _render(rec))
                return outcome.done("changed date", changed=", ".join(changed), now=_describe(rec),
                                    notes=rec.get("notes") or None)

            if action == "gifts":
                person = _person(p.get("person"))
                if person and not _matches(data, person):        # no date saved: the ideas still are
                    gift_rec = {"person": person}
                else:
                    rec, err = _pick(data, p, "gift ideas")
                    if err:
                        return err
                    gift_rec = dict(rec)

        if gift_rec is not None:
            # Outside the lock: the model can take seconds and nothing else should wait on it.
            return _gifts(gift_rec, str(p.get("budget") or "").strip()[:60], player)

        return outcome.failed("important_dates", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"important_dates {action}", str(e))
