"""
plugins/trips.py — trips you're planning: countdowns, packing lists, passport check.

    "I'm going to Tokyo from 3 to 10 March"         action=add destination=Tokyo start=2027-03-03 end=2027-03-10
    "How long until Tokyo?" / "what trips are coming up?"   action=list
    "Make me a packing list for Tokyo"              action=pack destination=Tokyo
    "I've packed the charger and passport"          action=packed destination=Tokyo items="charger, passport"
    "Add sunscreen to the Tokyo list"               action=add_item destination=Tokyo items=sunscreen
    "What's left to pack?"                          action=left
    "My passport expires on 2028-05-01"             action=passport date=2028-05-01
    "Cancel the Tokyo trip"                         action=remove destination=Tokyo

Kept in "JARVIS Life/Trips.json" beside the life profile, so both PCs see it.
The morning briefing counts down the last two weeks, says what's left to pack,
and warns when the passport has less than six months left on a trip's return
date (many countries refuse entry then).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Trips.json"
EMPTY = {"trips": [], "passport_expiry": ""}

_BASE = ["Passport", "Phone charger", "Power bank", "Travel adapter", "Wallet and cards", "Some local cash",
         "Toothbrush and toothpaste", "Deodorant", "Medicines", "Sunglasses", "Earphones",
         "Boarding pass / booking confirmations", "Travel insurance details"]
_PER_DAY = ["T-shirts", "Underwear", "Socks"]


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _find(data: dict, query: str) -> dict | None:
    trips = data["trips"]
    if not trips:
        return None
    q = (query or "").strip().lower()
    if not q:
        upcoming = [t for t in trips if (_date(t.get("end")) or dt.date.max) >= dt.date.today()]
        return min(upcoming or trips, key=lambda t: t.get("start") or "9999")
    for t in trips:
        if q in t["destination"].lower():
            return t
    names = [t["destination"].lower() for t in trips]
    close = difflib.get_close_matches(q, names, n=1, cutoff=0.6)
    return trips[names.index(close[0])] if close else None


def _nights(t: dict) -> int:
    s, e = _date(t.get("start")), _date(t.get("end"))
    return max(1, (e - s).days) if s and e else 4


def default_list(t: dict) -> list[str]:
    n = min(_nights(t), 10)
    items = list(_BASE) + [f"{x} ×{n + 1}" for x in _PER_DAY] + ["Trousers / shorts ×" + str(max(2, n // 2))]
    return items


def _model_list(t: dict) -> list[str] | None:
    try:
        from core import gemini
        prompt = (f"Packing list for a {_nights(t)}-night trip to {t['destination']} starting {t.get('start') or 'soon'}"
                  + (f" ({t['note']})" if t.get("note") else "") +
                  ". Think about the weather there at that time of year and anything specific to the place "
                  "(plug type, visa printouts, swimwear, warm layers). Reply as JSON: {\"items\": [short strings]}, "
                  "25 items at most, no categories.")
        data = gemini.as_json(prompt, tier=gemini.FAST)
        items = [str(i).strip()[:60] for i in (data or {}).get("items", []) if str(i).strip()]
        return items[:30] or None
    except Exception:
        return None


def _countdown(t: dict, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    s, e = _date(t.get("start")), _date(t.get("end"))
    if s is None:
        return f"{t['destination']} (no date yet)"
    days = (s - today).days
    if days > 1:
        when = f"in {days} days ({s.strftime('%a %d %b')})"
    elif days == 1:
        when = "tomorrow"
    elif days == 0:
        when = "today"
    elif e and today <= e:
        when = f"happening now, until {e.strftime('%a %d %b')}"
    else:
        when = "done"
    packing = t.get("packing") or []
    left = sum(1 for i in packing if not i.get("packed"))
    pack = f" · {left} of {len(packing)} to pack" if packing else ""
    return f"{t['destination']} {when}{pack}"


def passport_warning(data: dict, today: dt.date | None = None) -> str:
    exp = _date(data.get("passport_expiry"))
    if not exp:
        return ""
    today = today or dt.date.today()
    if exp < today:
        return "Your passport has expired"
    for t in data["trips"]:
        back = _date(t.get("end")) or _date(t.get("start"))
        if back and back >= today and (exp - back).days < 183:
            return f"Passport expires {exp.isoformat()}: less than 6 months after the {t['destination']} trip — check entry rules"
    if (exp - today).days < 270:
        return f"Passport expires {exp.isoformat()} — renewals take weeks"
    return ""


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or dt.date.today()
    data = store.load(FILE, EMPTY)
    out = []
    for t in sorted(data["trips"], key=lambda t: t.get("start") or "9999"):
        s = _date(t.get("start"))
        if s and 0 <= (s - today).days <= 14:
            out.append(_countdown(t, today))
    w = passport_warning(data, today)
    if w:
        out.append(w)
    return out[:3]


def _render(t: dict) -> str:
    lines = [_countdown(t)]
    if t.get("note"):
        lines.append(t["note"])
    packing = t.get("packing") or []
    if packing:
        lines.append("")
        lines += [("☑ " if i.get("packed") else "☐ ") + i["item"] for i in packing]
    return "\n".join(lines)


def _split(items) -> list[str]:
    if isinstance(items, list):
        raw = items
    else:
        raw = re.split(r",|;|\band\b|\n", str(items or ""))
    return [r.strip(" .") for r in raw if r and r.strip(" .")]


def _match_item(packing: list[dict], name: str) -> dict | None:
    n = name.lower()
    for i in packing:
        if n in i["item"].lower() or i["item"].lower() in n:
            return i
    names = [i["item"].lower() for i in packing]
    close = difflib.get_close_matches(n, names, n=1, cutoff=0.6)
    return packing[names.index(close[0])] if close else None


PLUGIN = {
    "name": "trips",
    "description": (
        "Trips the user is planning: add a trip with dates, countdowns ('how long until Tokyo?', 'what "
        "trips are coming up?'), a packing list for a trip, ticking off packed items, what's left to pack, "
        "and the passport expiry date. For flight prices use flight_finder; for travel goals without dates "
        "use life_profile."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "add | list | pack | packed | unpack | add_item | left | passport | remove"},
            "destination": {"type": "STRING", "description": "Where the trip goes (also used to pick a trip)"},
            "start": {"type": "STRING", "description": "First day, YYYY-MM-DD"},
            "end": {"type": "STRING", "description": "Last day, YYYY-MM-DD"},
            "note": {"type": "STRING", "description": "Purpose or details: 'hiking', 'cousin's wedding'"},
            "items": {"type": "STRING", "description": "Comma-separated items for packed / unpack / add_item"},
            "date": {"type": "STRING", "description": "For passport: expiry date YYYY-MM-DD"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)

            if action == "add":
                dest = str(p.get("destination") or "").strip()
                if not dest:
                    return outcome.ask("add a trip", "Where to?")
                s, e = _date(p.get("start")), _date(p.get("end"))
                if s and e and e < s:
                    s, e = e, s
                t = _find(data, dest) if dest else None
                if t is None or t["destination"].lower() != dest.lower():
                    t = {"destination": dest, "packing": []}
                    data["trips"].append(t)
                t.update({k: v for k, v in (("start", s.isoformat() if s else t.get("start", "")),
                                            ("end", e.isoformat() if e else t.get("end", "")),
                                            ("note", p.get("note") or t.get("note", "")))})
                store.save(FILE, data)
                store.show(player, "TRIPS", _render(t))
                warn = passport_warning(data)
                return outcome.done("saved trip", trip=_countdown(t), **({"passport": warn} if warn else {}))

            if action == "passport":
                d = _date(p.get("date"))
                if not d:
                    return outcome.ask("save passport expiry", "What's the expiry date on the passport?")
                data["passport_expiry"] = d.isoformat()
                store.save(FILE, data)
                return outcome.done("saved passport expiry", expires=d.isoformat(),
                                    warning=passport_warning(data) or "none")

            if action == "list":
                today = dt.date.today()
                trips = sorted([t for t in data["trips"] if (_date(t.get("end")) or _date(t.get("start")) or dt.date.max) >= today],
                               key=lambda t: t.get("start") or "9999")
                if not trips:
                    return outcome.done("listed trips", trips="none planned")
                text = "\n".join(_countdown(t) for t in trips)
                w = passport_warning(data)
                store.show(player, "TRIPS", text + (f"\n\n⚠ {w}" if w else ""))
                return outcome.done("listed trips", trips=text, **({"passport": w} if w else {}))

            t = _find(data, p.get("destination", ""))
            if t is None:
                return outcome.failed(f"trip {action}", "no trip like that is saved — add it with its dates first")

            if action == "remove":
                data["trips"].remove(t)
                store.save(FILE, data)
                return outcome.done("removed trip", destination=t["destination"])

            if action == "pack":
                if not t.get("packing"):
                    items = _model_list(t) or default_list(t)
                    t["packing"] = [{"item": i, "packed": False} for i in items]
                    store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("packing list ready", destination=t["destination"], items=len(t["packing"]),
                                    shown_on_screen=True)

            if action == "add_item":
                added = []
                for name in _split(p.get("items")):
                    if not _match_item(t.setdefault("packing", []), name):
                        t["packing"].append({"item": name[:60], "packed": False})
                        added.append(name)
                store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("added to packing list", added=", ".join(added) or "already there")

            if action in ("packed", "unpack"):
                done, missing = [], []
                for name in _split(p.get("items")):
                    i = _match_item(t.get("packing") or [], name)
                    if i:
                        i["packed"] = action == "packed"
                        done.append(i["item"])
                    else:
                        missing.append(name)
                store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                left = [i["item"] for i in t.get("packing") or [] if not i.get("packed")]
                return outcome.done("updated packing list", ticked=", ".join(done) or "nothing",
                                    not_on_list=", ".join(missing) or "none", left=len(left))

            if action == "left":
                left = [i["item"] for i in t.get("packing") or [] if not i.get("packed")]
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("what's left to pack", destination=t["destination"],
                                    left=", ".join(left) if left else "everything is packed")

        return outcome.failed("trips", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"trips {action}", str(e))
