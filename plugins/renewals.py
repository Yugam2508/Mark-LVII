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
    "What am I subscribed to, what does it cost?"      action=costs
    "Look for subscriptions in my email"               action=scan   (plugins/_bills.py)
    "I renewed the domain, next year same day"         action=renewed item=domain
    "I cancelled Netflix"                              action=remove item=Netflix
    "Show everything"                                  action=list

A repeating item (monthly / yearly) rolls forward by itself once its date
passes, so subscriptions never show as "expired". A one-off item (warranty,
passport) stays and is shown as expired until removed.

Warnings: the morning briefing names anything that ends today, tomorrow, in a
week or in 30 days (60 for documents like passports and visas, since renewing
those takes time). A subscription renewal is mentioned the day before, as a
chance to cancel it; a yearly one also two weeks and three days before, and a free
trial three days, one day and on the day it ends. Those are also said by themselves,
once, at a good moment (core/attention.py), unless that is switched off.

action=scan reads receipts and renewal emails and shows what it found on one card;
nothing is kept before a yes. Jarvis never pays or cancels anything. With "Look for
new ones once a day" on (off by default) he looks once a day and offers what is new.
Prices found in email stay on this PC (memory/bills.json).

Kept in "JARVIS Life/Renewals.json" beside the life profile. The passport for
trips stays in plugins/trips.py; this file is for everything else.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import threading
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Renewals.json"
NAMESPACE = "renewals"
EMPTY = {"items": []}
KINDS = ("warranty", "document", "insurance", "subscription", "membership", "trial", "other")
WARN_DAYS = {"document": (60, 30, 7, 1, 0), "subscription": (1,), "trial": (3, 1, 0), "yearly": (14, 3, 1),
             "default": (30, 7, 1, 0)}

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
        if it.get("kind") == "trial" and it.get("then") and it.get("expires", "9999") < today.isoformat():
            it.update(kind="subscription", repeat=it.pop("then"))       # it was not cancelled, so now it costs money
            changed = True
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
        bits.append(f"{it['cost']:g}" + (f" {it['currency']}" if it.get("currency") else "")
                    + (f"/{it['repeat']}" if it.get("repeat") else " after that" if it["kind"] == "trial" else ""))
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


def monthly_costs(items: list[dict]) -> tuple[dict[str, float], list[tuple[str, float, str]]]:
    """({currency: total a month}, [(name, a month, currency)]), dearest first. "" is a price without a currency."""
    rows = [(it["item"], it["cost"] / _step(it), it.get("currency", "")) for it in items if it.get("cost") and _step(it)]
    rows.sort(key=lambda r: -r[1])
    total: dict[str, float] = {}
    for _, c, cur in rows:
        total[cur] = total.get(cur, 0) + c
    return total, rows


def due_warnings(items: list[dict], today: dt.date | None = None) -> list[tuple[dict, int, str]]:
    """(item, days left, what to say) for everything with a warning today."""
    out = []
    for it in sorted(items, key=lambda i: i.get("expires", "")):
        n = days_left(it, today)
        yearly = it["kind"] in ("subscription", "membership") and _step(it) == 12
        if n not in WARN_DAYS["yearly" if yearly else it["kind"] if it["kind"] in WARN_DAYS else "default"]:
            continue
        cost = f" ({it['cost']:g}{' ' + it['currency'] if it.get('currency') else ''})" if it.get("cost") else ""
        if it["kind"] == "trial":
            out.append((it, n, f"the free trial of {it['item']} ends {_when(n)}, then it costs money{cost}; cancel it before "
                               "that if you don't want it"))
        elif it["kind"] == "subscription" or yearly:
            out.append((it, n, f"{it['item']} renews {_when(n)}{cost}, cancel "
                               + ("today" if n <= 1 else "before that") + " if you don't need it"))
        else:
            out.append((it, n, f"{it['item']} {it['kind']} ends {_when(n)}"))
    return out


def warnings(items: list[dict], today: dt.date | None = None) -> list[str]:
    return [text for _, _, text in due_warnings(items, today)]


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            if roll_forward(data["items"], today):
                store.save(FILE, data)
        from plugins import _bills
        w = warnings(_bills.priced(data["items"]), today)
    except Exception:
        return []
    return ["Renewals: " + "; ".join(w) + "."] if w else []


# ── looking in the mail, and speaking up ──────────────────────────────────────

def _setting(key: str, default):
    from memory.config_manager import get_plugin_setting
    return get_plugin_setting(NAMESPACE, key, default)


def _tracked() -> list[dict]:
    from plugins import _bills
    with store.lock():
        data = store.load(FILE, EMPTY)
        if roll_forward(data["items"]):
            store.save(FILE, data)
    return _bills.priced(data["items"])


def find(days: int, only_new: bool = False) -> tuple[list[dict], list[str], list[str], int, bool]:
    """(rows for the card, already tracked, cancelled ones still tracked, emails read, did a model answer)."""
    from plugins import _bills, _google_auth as gauth
    svc = gauth.service("gmail", "v1")
    if svc is None:
        raise RuntimeError(gauth.SETUP_STEPS)
    mine = _bills.local()
    mails = _bills.collect(svc, days, set(mine["seen"]) if only_new else frozenset())
    found, gone, ok = _bills.read(mails, dt.datetime.now().astimezone()) if mails else ([], [], True)
    if ok:
        with store.lock():
            mine = _bills.local()
            mine["seen"] += [m["id"] for m in mails if m["id"] not in mine["seen"]]
            mine["looked"] = _today().isoformat()
            _bills.save_local(mine)
    tracked = _tracked()
    rows, same = _bills.compare(found, tracked)
    return rows, same, [t["item"] for t in tracked if t["item"].lower() in gone], len(mails), ok


def _scan_now(days: int, player) -> str:
    """Reads the mail and puts what it found on one card. Returns what Jarvis should say."""
    from core import confirm
    from plugins import _bills, gmail_control as gm
    rows, same, gone, read, ok = find(days)
    if not ok:
        return "Tell the user in one short sentence that no model could read the emails just now, so nothing was found or kept."
    notes = ([f"Already tracked: {', '.join(same)}"] if same else []) + \
            ([f"Seems cancelled, but still tracked: {', '.join(gone)}"] if gone else [])
    facts = "\n" + outcome.untrusted("email", "\n".join(notes)) if notes else ""
    if not rows:
        return (f"Tell the user in one or two short sentences that you read {read} emails about payments and found nothing new "
                "to track." + facts)
    detail = _bills.card(rows) + ("\n\n" + "\n".join(notes) if notes else "") + "\n\nJarvis only keeps track. He never pays or cancels anything."

    def make(chosen: list[dict], unread: list[str]) -> str:
        done, bad = _bills.apply(chosen)
        bad = unread + bad
        text = "\n".join([f"✓ {x}" for x in done] + [f"✗ NOT DONE {x}" for x in bad])
        store.show(player, "SUBSCRIPTIONS AND BILLS", text or "Nothing was added.")
        body = "\n" + outcome.untrusted("email", text[:1200])
        if not done:
            return outcome.failed("renewals_scan", "nothing was added") + body
        return outcome.done("renewals_scan", added=len(done), not_done=len(bad) or None, undo="say 'undo'") + body

    gm._wait_for_banner()
    ask = confirm.request(key="renewals_scan", title=f"Track {len(rows)} subscription{'s' if len(rows) != 1 else ''} or bills",
                          detail=detail, run=lambda: make(rows, []), fields=_bills.fields(rows),
                          run_edited=lambda v: make(*_bills.edited(rows, v)))
    return ask + (" Before that, say in two short sentences what was found: how many, the dearest, any free trial about to end or "
                  "bill due, and any line marked ⚠. The list, taken from emails:\n") + outcome.untrusted("email", detail)


def _scan(p: dict, player) -> str:
    from plugins import _google_auth as gauth
    if not gauth.libraries_installed() or gauth.load_credentials() is None:
        return outcome.failed("renewals_scan", gauth.SETUP_STEPS)
    days = max(1, min(800, int(p.get("days") or 400)))

    def work():
        from core import addons
        try:
            say = _scan_now(days, player)
        except Exception as e:
            say = "Tell the user in one short sentence that looking through the email did not work, and why: " \
                  + outcome.untrusted("email", str(e)[:200])
        addons.say("[SYSTEM] " + say)

    threading.Thread(target=work, daemon=True, name="renewals_scan").start()
    return outcome.started("renewals_scan", note="say in a few words that you're looking through the receipts, which takes up to a "
                                                 "minute; what is found comes up on screen for the user's yes")


def speak_up(now: dt.datetime | None = None) -> int:
    """A renewal or trial end worth a word today. Called every few minutes by proactive_alerts."""
    from core import addons
    now = now or dt.datetime.now()
    if not 9 <= now.hour < 21 or not _setting("warn", True):
        return 0
    n = 0
    items = _tracked()
    plain = {it["id"]: text for it, _, text in due_warnings([{**i, "cost": 0} for i in items], now.date())}
    for it, left, text in due_warnings(items, now.date()):
        if it["kind"] not in ("subscription", "trial", "membership"):
            continue                                    # those are for the morning briefing
        how = addons.notify("RENEWS SOON" if it["kind"] != "trial" else "TRIAL ENDS SOON", text[0].upper() + text[1:] + ".",
                            "[SYSTEM] Tell the user this in one short sentence. You can't cancel it for them; offer to open the "
                            "page or set a reminder only if they ask:\n" + outcome.untrusted("email", text),
                            kind="renewal", key=f"renewal:{it['id']}#{left}", expires_min=12 * 60,
                            phone_text=plain[it["id"]])           # prices don't leave this PC
        n += how != "dropped"
    return n


def daily_look(state: dict, now: dt.datetime | None = None) -> str:
    """Once a day, only when switched on: new receipts, trials and bills. Offers them, keeps nothing."""
    from core import addons
    now = now or dt.datetime.now()
    if not _setting("daily_look", False) or not 9 <= now.hour < 21 or state.get("bills_day") == now.date().isoformat():
        return ""
    state["bills_day"] = now.date().isoformat()
    from plugins import _bills
    rows, _, _, _, ok = find(5, only_new=True)
    if not ok or not rows:
        return ""
    text = "\n".join(_bills._line(r) for r in rows[:5])
    return addons.notify("NEW SUBSCRIPTIONS OR BILLS", text, "[SYSTEM] These are new in the user's email. In one or two short "
                         "sentences say what they are and offer to keep track of them (if they say yes: renewals with action=scan "
                         "and days=6, which shows them for a yes).\n" + outcome.untrusted("email", text),
                         kind="renewal", phone=False, key=f"bills:{now.date().isoformat()}")


PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "SUBSCRIPTIONS AND BILLS",
    "fields": [
        {"key": "warn", "label": "Tell me before a subscription renews or a free trial ends", "type": "toggle", "default": True},
        {"key": "daily_look", "label": "Look for new ones in my email once a day", "type": "toggle", "default": False},
    ],
}

PLUGIN = {
    "name": "renewals",
    "description": (
        "Tracks things that expire or renew: product warranties (with receipt file), IDs and visas, insurance, "
        "subscriptions with cost, memberships, domains. Use when the user mentions a warranty, an expiry or "
        "renewal date, a subscription and its price, asks whether something is still under warranty, what's "
        "expiring soon, what they are subscribed to and what it costs a month, wants subscriptions, trials and bills found "
        "in their email (scan), says they renewed or cancelled one. It only keeps track: never pays or cancels. Actions: add "
        "(item, kind, expires OR bought+term, repeat monthly/yearly, cost, file), scan, check, upcoming (days), costs, "
        "renewed, remove, list. The trips passport is handled by the trips tool."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | scan | check | upcoming | costs | renewed | remove | list"},
            "item": {"type": "STRING", "description": "What it is: 'laptop', 'Spotify', 'student visa'"},
            "kind": {"type": "STRING", "description": "warranty | document | insurance | subscription | membership | trial | other"},
            "expires": {"type": "STRING", "description": "End or next renewal date: YYYY-MM-DD, '3 March 2027', 'the 5th'"},
            "bought": {"type": "STRING", "description": "Warranty: purchase date, used with term"},
            "term": {"type": "STRING", "description": "Warranty length, e.g. '2 years', '18 months'"},
            "repeat": {"type": "STRING", "description": "monthly | quarterly | yearly for subscriptions"},
            "cost": {"type": "NUMBER", "description": "Price per renewal"},
            "file": {"type": "STRING", "description": "Path to the receipt or document"},
            "days": {"type": "INTEGER", "description": "upcoming: look-ahead in days (default 60); scan: how far back (default 400)"},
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
    from plugins import _bills
    try:
        if action == "scan":
            return _scan(p, player)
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
                        mine = _bills.local()
                        if mine["costs"].pop(it["id"], None):       # what the user says beats what an email said
                            _bills.save_local(mine)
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
                rows = [it for it in sorted(_bills.priced(items), key=lambda i: i["expires"]) if days_left(it) <= look]
                if not rows:
                    return outcome.done("checked renewals", count=0, within_days=look if action == "upcoming" else None)
                text = "\n".join("• " + _fmt(it) for it in rows)
                store.show(player, "RENEWALS", text)
                return outcome.done("listed renewals", count=len(rows), items=text)

            if action == "costs":
                shown = _bills.priced(items)
                total, rows = monthly_costs(shown)
                known = {r[0] for r in rows}
                unpriced = [i["item"] for i in shown if i["kind"] in ("subscription", "membership") and i["item"] not in known]
                looked = _bills.local()["looked"] or "never"
                if not rows and not unpriced:
                    return outcome.done("subscription costs", count=0, email_looked_through=looked,
                                        note="nothing is tracked yet; offer to look through their email for subscriptions (action=scan)")

                def each(t: dict[str, float], times: int = 1) -> str:
                    return " + ".join(f"{v * times:.2f}{' ' + c if c else ''}" for c, v in t.items()) or "0"
                text = "\n".join([f"{n}: {c:.2f}{' ' + cur if cur else ''}/month" for n, c, cur in rows]
                                 + [f"{n}: price unknown" for n in unpriced]
                                 + [f"{i['item']}: free trial until {i['expires']}" for i in shown if i["kind"] == "trial"])
                text += f"\nTotal: {each(total)} a month, {each(total, 12)} a year"
                store.show(player, "SUBSCRIPTIONS", text)
                return outcome.done("subscription costs", monthly=each(total), yearly=each(total, 12),
                                    email_looked_through=looked, breakdown=text)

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
                mine = _bills.local()
                if mine["costs"].pop(it["id"], None):
                    _bills.save_local(mine)
                return outcome.done("removed", item=it["item"])

        return outcome.failed(action or "renewals", "unknown action",
                              actions="add scan check upcoming costs renewed remove list")
    except Exception as e:
        return outcome.failed(action or "renewals", f"{type(e).__name__}: {e}")
