"""
plugins/renewals.py — everything that expires or renews: warranties, IDs and
visas, insurance, subscriptions, domain names, a student card.

    "My laptop warranty runs out on 3 March 2027, receipt is in Downloads"
        action=add item="laptop" kind=warranty expires=2027-03-03 file="C:/Users/…/Downloads/receipt.pdf"
    "The G14 has a 2 year warranty, bought it 15 Jan 2025"
        action=add item="G14" kind=warranty bought=2025-01-15 term="2 years"
    "Spotify renews on the 5th every month, 12.98 dollars"
        action=add item=Spotify kind=subscription expires=2027-01-05 repeat=monthly cost=12.98
    "My student visa expires 30 June 2027"             action=add item="student visa" kind=document expires=2027-06-30
    "Is my laptop still under warranty?"               action=check item=laptop
    "What's expiring soon?"                            action=upcoming days=60
    "How much do my subscriptions cost?"               action=costs
    "I renewed the domain, next year same day"         action=renewed item=domain
    "I cancelled Netflix"                              action=remove item=Netflix
    "Show everything"                                  action=list

A repeating item (monthly / yearly) rolls forward by itself once its date
passes, so subscriptions never show as "expired". A one-off item (warranty,
passport) stays and is shown as expired until removed.

Warnings: the morning briefing names anything that ends today, tomorrow, in a
week or in 30 days (60 for documents like passports and visas, since renewing
those takes time). A subscription renewal is only mentioned the day before, as
a chance to cancel it.

Kept in "JARVIS Life/Renewals.json" beside the life profile. The passport for
trips stays in plugins/trips.py; this file is for everything else.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Renewals.json"
EMPTY = {"items": []}
KINDS = ("warranty", "document", "insurance", "subscription", "membership", "other")
WARN_DAYS = {"document": (60, 30, 7, 1, 0), "subscription": (1,), "default": (30, 7, 1, 0)}

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def _today() -> dt.date:
    return dt.date.today()


def parse_date(text, today: dt.date | None = None) -> dt.date | None:
    """'2027-03-03', '3 March 2027', 'March 3 2027', '03/03/2027' (day first), 'the 5th' (next one)."""
    today = today or _today()
    s = str(text or "").strip().lower()
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", s)
    if m:
        d, mo, y = map(int, m.groups())
        y += 2000 if y < 100 else 0
        try:
            return dt.date(y, mo, d)
        except ValueError:
            return None
    mon = next((_MONTHS[w[:3]] for w in re.findall(r"[a-z]+", s) if w[:3] in _MONTHS), None)
    nums = [int(n) for n in re.findall(r"\d+", s)]
    year = next((n for n in nums if n > 31), None)
    day = next((n for n in nums if 1 <= n <= 31), None)
    if mon:
        y = year or today.year
        try:
            d = dt.date(y, mon, day or 1)
        except ValueError:
            return None
        if not year and d < today:
            d = d.replace(year=y + 1)
        return d
    if day and not year:  # "the 5th"
        y, mo = today.year, today.month
        for _ in range(2):
            try:
                d = dt.date(y, mo, day)
                if d >= today:
                    return d
            except ValueError:
                pass
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return None


def add_term(start: dt.date, term: str) -> dt.date | None:
    """start + '2 years' / '18 months' / '90 days' / '1 year'."""
    m = re.search(r"(\d+)\s*(day|week|month|year)s?", str(term or "").lower())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    if unit in ("day", "week"):
        return start + dt.timedelta(days=n * (7 if unit == "week" else 1))
    months = n * (12 if unit == "year" else 1)
    return _add_months(start, months)


def _add_months(d: dt.date, months: int) -> dt.date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return dt.date(y, m, day)
        except ValueError:
            continue
    return dt.date(y, m, 28)


def _step(item: dict) -> int:
    return {"monthly": 1, "quarterly": 3, "yearly": 12, "annually": 12}.get(item.get("repeat", ""), 0)


def roll_forward(items: list[dict], today: dt.date | None = None) -> bool:
    """Move repeating items whose date has passed to their next date. True when anything changed."""
    today = today or _today()
    changed = False
    for it in items:
        step = _step(it)
        if not step or not it.get("expires"):
            continue
        d = dt.date.fromisoformat(it["expires"])
        while d < today:
            d = _add_months(d, step)
            changed = True
        it["expires"] = d.isoformat()
    return changed


def days_left(it: dict, today: dt.date | None = None) -> int:
    return (dt.date.fromisoformat(it["expires"]) - (today or _today())).days


def _when(n: int) -> str:
    if n < 0:
        return f"expired {-n} day{'s' if n != -1 else ''} ago"
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if n < 60:
        return f"in {n} days"
    return f"in about {round(n / 30)} months"


def _fmt(it: dict, today: dt.date | None = None) -> str:
    n = days_left(it, today)
    verb = "renews" if _step(it) else "ends"
    bits = [f"{it['item']} ({it['kind']}) {verb} {it['expires']}, {_when(n)}"]
    if it.get("cost"):
        bits.append(f"{it['cost']:g}" + (f"/{it['repeat']}" if it.get("repeat") else ""))
    if it.get("file"):
        bits.append(f"file: {it['file']}")
    return " · ".join(bits)


def match(name: str, items: list[dict]) -> tuple[dict | None, list[dict]]:
    q = str(name or "").strip().lower()
    if not q:
        return None, []
    exact = [i for i in items if i["item"].lower() == q]
    if exact:
        return exact[0], []
    inside = [i for i in items if q in i["item"].lower() or i["item"].lower() in q]
    if len(inside) == 1:
        return inside[0], []
    if inside:
        return None, inside
    close = difflib.get_close_matches(q, [i["item"].lower() for i in items], n=3, cutoff=0.7)
    c = [i for i in items if i["item"].lower() in close]
    return (c[0], []) if len(c) == 1 else (None, c)


def monthly_costs(items: list[dict]) -> tuple[float, list[tuple[str, float]]]:
    rows = []
    for it in items:
        step = _step(it)
        if it.get("cost") and step:
            rows.append((it["item"], it["cost"] / step))
    rows.sort(key=lambda r: -r[1])
    return sum(r[1] for r in rows), rows


def warnings(items: list[dict], today: dt.date | None = None) -> list[str]:
    out = []
    for it in sorted(items, key=lambda i: i.get("expires", "")):
        n = days_left(it, today)
        marks = WARN_DAYS.get(it["kind"], WARN_DAYS["default"])
        if n in marks:
            if it["kind"] == "subscription":
                cost = f" ({it['cost']:g})" if it.get("cost") else ""
                out.append(f"{it['item']} renews {_when(n)}{cost}, cancel today if you don't need it")
            else:
                out.append(f"{it['item']} {it['kind']} ends {_when(n)}")
    return out


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            if roll_forward(data["items"], today):
                store.save(FILE, data)
        w = warnings(data["items"], today)
    except Exception:
        return []
    return ["Renewals: " + "; ".join(w) + "."] if w else []


PLUGIN = {
    "name": "renewals",
    "description": (
        "Tracks things that expire or renew: product warranties (with receipt file), IDs and visas, insurance, "
        "subscriptions with cost, memberships, domains. Use when the user mentions a warranty, an expiry or "
        "renewal date, a subscription and its price, asks whether something is still under warranty, what's "
        "expiring soon, what their subscriptions cost a month, says they renewed or cancelled one. Actions: add "
        "(item, kind, expires OR bought+term, repeat monthly/yearly, cost, file), check, upcoming (days), costs, "
        "renewed, remove, list. The trips passport is handled by the trips tool."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | check | upcoming | costs | renewed | remove | list"},
            "item": {"type": "STRING", "description": "What it is: 'laptop', 'Spotify', 'student visa'"},
            "kind": {"type": "STRING", "description": "warranty | document | insurance | subscription | membership | other"},
            "expires": {"type": "STRING", "description": "End or next renewal date: YYYY-MM-DD, '3 March 2027', 'the 5th'"},
            "bought": {"type": "STRING", "description": "Warranty: purchase date, used with term"},
            "term": {"type": "STRING", "description": "Warranty length, e.g. '2 years', '18 months'"},
            "repeat": {"type": "STRING", "description": "monthly | quarterly | yearly for subscriptions"},
            "cost": {"type": "NUMBER", "description": "Price per renewal"},
            "file": {"type": "STRING", "description": "Path to the receipt or document"},
            "days": {"type": "INTEGER", "description": "upcoming: look-ahead in days (default 60)"},
        },
        "required": ["action"],
    },
}


def _kind(text, item: str) -> str:
    k = str(text or "").strip().lower()
    for kind in KINDS:
        if k.startswith(kind[:4]):
            return kind
    s = item.lower()
    if re.search(r"passport|visa|licen[cs]e|permit|\bid\b|card", s):
        return "document"
    if re.search(r"spotify|netflix|prime|youtube|icloud|subscription|gpt|claude|adobe|office|domain", s):
        return "subscription"
    if "insurance" in s:
        return "insurance"
    return "warranty" if k == "" else "other"


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    name = re.sub(r"\s+", " ", str(p.get("item") or "").strip())
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            items = data["items"]
            if roll_forward(items):
                store.save(FILE, data)

            if action == "add":
                if not name:
                    return outcome.ask("add renewal", "What is it, like 'laptop warranty' or 'Spotify'?")
                expires = parse_date(p.get("expires"))
                if not expires and p.get("bought") and p.get("term"):
                    b = parse_date(p.get("bought"))
                    expires = add_term(b, p["term"]) if b else None
                if not expires:
                    return outcome.ask("add renewal", f"When does {name} end or renew? A date, or the purchase "
                                       "date and how long the warranty is.")
                kind = _kind(p.get("kind"), name)
                repeat = str(p.get("repeat") or "").strip().lower()
                if repeat not in ("monthly", "quarterly", "yearly", "annually"):
                    repeat = "monthly" if kind == "subscription" and not repeat else ""
                old, _ = match(name, items)
                it = old if old and old["item"].lower() == name.lower() else None
                if it is None:
                    it = {"id": uuid.uuid4().hex[:8], "item": name}
                    items.append(it)
                it.update(kind=kind, expires=expires.isoformat())
                if repeat:
                    it["repeat"] = repeat
                if p.get("cost") not in (None, ""):
                    try:
                        it["cost"] = float(p["cost"])
                    except (TypeError, ValueError):
                        pass
                if str(p.get("file") or "").strip():
                    it["file"] = str(p["file"]).strip()
                roll_forward([it])
                store.save(FILE, data)
                return outcome.done("updated" if old is it else "added", item=name, kind=kind,
                                    date=it["expires"], when=_when(days_left(it)), repeat=it.get("repeat"))

            if action in ("upcoming", "list"):
                look = int(p.get("days") or 60) if action == "upcoming" else 100000
                rows = [it for it in sorted(items, key=lambda i: i["expires"]) if days_left(it) <= look]
                if not rows:
                    return outcome.done("checked renewals", count=0, within_days=look if action == "upcoming" else None)
                text = "\n".join("• " + _fmt(it) for it in rows)
                store.show(player, "RENEWALS", text)
                return outcome.done("listed renewals", count=len(rows), items=text)

            if action == "costs":
                total, rows = monthly_costs(items)
                if not rows:
                    return outcome.done("subscription costs", count=0, tip="add a cost to each subscription")
                text = "\n".join(f"{n}: {c:.2f}/month" for n, c in rows) + \
                    f"\nTotal: {total:.2f} a month, {total * 12:.2f} a year"
                store.show(player, "SUBSCRIPTIONS", text)
                return outcome.done("subscription costs", monthly=round(total, 2), yearly=round(total * 12, 2),
                                    breakdown=text)

            if not name:
                return outcome.ask(action or "renewals", "Which item?")
            it, cands = match(name, items)
            if not it:
                if cands:
                    return outcome.ask(action, "Which one: " + ", ".join(c["item"] for c in cands) + "?")
                return outcome.failed(action, f"nothing called '{name}' is tracked",
                                      tracked=[i["item"] for i in items][:15])

            if action == "check":
                n = days_left(it)
                covered = n >= 0
                return outcome.done("checked", item=it["item"], kind=it["kind"], until=it["expires"],
                                    still_valid=covered, when=_when(n), file=it.get("file"))

            if action == "renewed":
                if p.get("expires"):
                    d = parse_date(p["expires"])
                elif _step(it):
                    d = _add_months(dt.date.fromisoformat(it["expires"]), _step(it))
                elif p.get("term"):
                    d = add_term(max(_today(), dt.date.fromisoformat(it["expires"])), p["term"])
                else:
                    return outcome.ask("renewed", f"Until when is {it['item']} renewed?")
                if not d:
                    return outcome.ask("renewed", "I didn't catch the new date.")
                it["expires"] = d.isoformat()
                store.save(FILE, data)
                return outcome.done("renewed", item=it["item"], until=it["expires"])

            if action == "remove":
                data["items"] = [i for i in items if i["id"] != it["id"]]
                store.save(FILE, data)
                return outcome.done("removed", item=it["item"])

        return outcome.failed(action or "renewals", "unknown action",
                              actions="add check upcoming costs renewed remove list")
    except Exception as e:
        return outcome.failed(action or "renewals", f"{type(e).__name__}: {e}")
