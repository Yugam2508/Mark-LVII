"""
plugins/lent_owed.py — who borrowed what, and who owes whom.

    "I lent Aarav my Kindle"                       action=lent person=Aarav thing=Kindle
    "Riya owes me 25 dollars for the concert"      action=lent person=Riya amount=25 thing="concert ticket"
    "I borrowed Dev's tent"                        action=borrowed person=Dev thing=tent
    "I owe Mum 40 for groceries"                   action=borrowed person=Mum amount=40 thing=groceries
    "Aarav gave the Kindle back" / "Riya paid me"  action=settle person=Riya (thing= / amount= for part)
    "Who has my stuff?" / "what do I owe?"         action=list (direction=out|in)
    "What does Aarav have of mine?"                action=list person=Aarav

Money is netted per person and currency ("Riya owes you 25, you owe her 10 →
she owes you 15"). A part payment lowers the amount. Things stay until given
back. Once a week the morning briefing mentions anything lent for more than
30 days, so a book doesn't quietly become theirs.

Kept in Jarvis's memory (memory/people.py), or without a sync passphrase in
"JARVIS Life/Lent and Owed.json".
"""
from __future__ import annotations

import datetime as dt
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Lent and Owed.json"
EMPTY = {"items": [], "nudged": ""}
OLD_DAYS = 30


def _today() -> dt.date:
    return dt.date.today()


def _same(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    return a == b or a.split()[0] == b.split()[0] if a and b else False


def _open(items: list[dict]) -> list[dict]:
    return [i for i in items if not i.get("settled")]


def balances(items: list[dict]) -> dict[tuple[str, str], float]:
    """{(person, currency): amount} — positive: they owe you; negative: you owe them."""
    out: dict[tuple[str, str], float] = {}
    for i in _open(items):
        if i.get("amount"):
            key = (i["person"], i.get("currency", ""))
            out[key] = round(out.get(key, 0) + (i["amount"] if i["dir"] == "out" else -i["amount"]), 2)
    return {k: v for k, v in out.items() if abs(v) >= 0.005}


def _money(v: float, cur: str) -> str:
    return f"{cur}{abs(v):g}" if cur and len(cur) == 1 else f"{abs(v):g}{(' ' + cur) if cur else ''}"


def _currency(text) -> str:
    s = str(text or "").strip()
    for sym, code in (("$", "$"), ("£", "£"), ("€", "€"), ("₹", "₹")):
        if sym in s:
            return code
    m = re.search(r"\b(sgd|usd|inr|gbp|eur|aud|rupees?|dollars?|pounds?)\b", s.lower())
    if not m:
        return ""
    w = m.group(1)
    return {"rupee": "₹", "rupees": "₹", "dollar": "$", "dollars": "$", "pound": "£", "pounds": "£"}.get(w, w.upper())


def summary(items: list[dict], person: str = "", direction: str = "") -> str:
    lines = []
    for (who, cur), v in sorted(balances(items).items()):
        if person and not _same(who, person):
            continue
        if direction == "out" and v < 0 or direction == "in" and v > 0:
            continue
        lines.append(f"{who} owes you {_money(v, cur)}" if v > 0 else f"You owe {who} {_money(v, cur)}")
    today = _today()
    for i in _open(items):
        if not i.get("thing") or i.get("amount"):
            continue
        if person and not _same(i["person"], person):
            continue
        if direction and i["dir"] != direction:
            continue
        days = (today - dt.date.fromisoformat(i["date"])).days
        age = f", {days} days" if days >= 7 else ""
        lines.append(f"{i['person']} has your {i['thing']}{age}" if i["dir"] == "out"
                     else f"You have {i['person']}'s {i['thing']}{age}")
    return "\n".join(lines)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            if data.get("nudged") and (today - dt.date.fromisoformat(data["nudged"])).days < 7:
                return []
            old = [i for i in _open(data["items"]) if i["dir"] == "out" and i.get("thing") and not i.get("amount")
                   and (today - dt.date.fromisoformat(i["date"])).days > OLD_DAYS]
            if not old:
                return []
            data["nudged"] = today.isoformat()
            store.save(FILE, data)
        names = "; ".join(f"{i['person']} still has your {i['thing']}" for i in old[:3])
        return [f"Lent out: {names}."]
    except Exception:
        return []


PLUGIN = {
    "name": "lent_owed",
    "description": (
        "Tracks things lent and borrowed and money owed between the user and friends or family (IOUs). Use when "
        "the user lends or borrows something ('I lent Aarav my Kindle', 'I borrowed Dev's tent'), says someone "
        "owes them or they owe someone money, says something was returned or paid back, or asks who has their "
        "stuff, what they owe or who owes them. Actions: lent (they have it / they owe me), borrowed (I have it / "
        "I owe), settle, list. Not for the user's own spending; that's money_tracker."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "lent | borrowed | settle | list"},
            "person": {"type": "STRING", "description": "The other person"},
            "thing": {"type": "STRING", "description": "The item, or what the money was for"},
            "amount": {"type": "NUMBER", "description": "Money amount, if it's money"},
            "currency": {"type": "STRING", "description": "Currency word or symbol, e.g. $, SGD, rupees"},
            "direction": {"type": "STRING", "description": "list: out (they have/owe mine) or in (I have/owe theirs)"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").strip().lower()
    person = re.sub(r"\s+", " ", str(p.get("person") or "").strip())
    thing = str(p.get("thing") or "").strip()
    try:
        amount = float(p["amount"]) if p.get("amount") not in (None, "") else None
    except (TypeError, ValueError):
        amount = None
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            items = data["items"]

            if action in ("lent", "borrowed", "lend", "borrow", "owes_me", "i_owe"):
                d = "out" if action in ("lent", "lend", "owes_me") else "in"
                if not person:
                    return outcome.ask(action, "Who with?")
                if not thing and amount is None:
                    return outcome.ask(action, "What was it, or how much?")
                known = next((i["person"] for i in items if _same(i["person"], person)), person)
                it = {"id": uuid.uuid4().hex[:8], "dir": d, "person": known, "date": _today().isoformat()}
                if thing:
                    it["thing"] = thing
                if amount is not None:
                    it["amount"] = round(abs(amount), 2)
                    it["currency"] = _currency(p.get("currency"))
                items.append(it)
                store.save(FILE, data)
                return outcome.done("noted", summary=summary(items, known) or "settled")

            if action in ("settle", "returned", "paid"):
                if not person:
                    return outcome.ask("settle", "Who returned or paid?")
                mine = [i for i in _open(items) if _same(i["person"], person)]
                if thing:
                    t = thing.lower()
                    mine = [i for i in mine if t in i.get("thing", "").lower() or i.get("thing", "").lower() in t] \
                        or ([i for i in mine if i.get("amount")] if amount is not None else [])
                if not mine:
                    return outcome.failed("settle", f"nothing open with {person}" + (f" about {thing}" if thing else ""))
                if amount is not None and all(i.get("amount") for i in mine):
                    left = round(abs(amount), 2)
                    for i in sorted(mine, key=lambda x: x["date"]):
                        take = min(left, i["amount"])
                        i["amount"] = round(i["amount"] - take, 2)
                        left = round(left - take, 2)
                        if i["amount"] <= 0:
                            i["settled"] = _today().isoformat()
                        if left <= 0:
                            break
                else:
                    things = [i for i in mine if i.get("thing") and not i.get("amount")]
                    targets = things if (thing and things) else mine
                    for i in targets:
                        i["settled"] = _today().isoformat()
                store.save(FILE, data)
                return outcome.done("settled", person=person, still_open=summary(items, person) or "nothing")

            if action == "list":
                text = summary(items, person, str(p.get("direction") or "").lower())
                if not text:
                    return outcome.done("listed", open=0)
                store.show(player, "LENT AND OWED", text)
                return outcome.done("listed", items=text)

        return outcome.failed(action or "lent and owed", "unknown action", actions="lent borrowed settle list")
    except Exception as e:
        return outcome.failed(action or "lent and owed", f"{type(e).__name__}: {e}")
