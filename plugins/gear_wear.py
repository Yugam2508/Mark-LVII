"""
plugins/gear_wear.py — how worn your running shoes, bike chain, tyres and
wetsuit are, counted from the practice log, so you replace them before they
cause an injury or a race-day failure.

    "Track my new running shoes, Pegasus 41"      action=add gear="Pegasus 41" activity=run kind=shoes
    "New bike chain today"                        action=add gear="chain" activity=bike kind=chain
    "My tyres already have 1200 km"               action=add gear=tyres activity=bike kind=tyres start_km=1200
    "How worn is my gear?"                        action=status
    "I replaced the chain"                        action=replace gear=chain
    "Retire the old Pegasus"                      action=retire gear=Pegasus

Distance comes from practice-log sessions of that activity logged in km
(or miles, converted) since the gear was added. Each kind has a usual life:
running shoes 650 km, bike chain 3,000 km, road tyres 4,000 km, cassette
9,000 km, wetsuit 300 hours … a custom life can be given (life_km / life_hours).
The morning briefing says when something passes 90 % of its life, at most once
a week per item.

Kept in "JARVIS Life/Gear.json" beside the life profile.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Gear.json"
EMPTY = {"gear": []}
# kind: (life, unit) — unit "km" uses session distance, "h" uses session minutes
LIFE = {
    "shoes": (650, "km"), "chain": (3000, "km"), "tyres": (4000, "km"), "tires": (4000, "km"),
    "cassette": (9000, "km"), "brake pads": (2500, "km"), "bar tape": (5000, "km"),
    "wetsuit": (300, "h"), "goggles": (100, "h"), "cleats": (5000, "km"), "other": (1000, "km"),
}
_ACT = {"running": "run", "jogging": "run", "cycling": "bike", "biking": "bike", "ride": "bike",
        "swimming": "swim", "triathlon": "tri"}
MI = 1.609344


def _today() -> dt.date:
    return dt.date.today()


def _kind(text, name: str) -> str:
    s = f"{text or ''} {name}".lower()
    for k in LIFE:
        if k in s or k.rstrip("s") in s:
            return "tyres" if k == "tires" else k
    if re.search(r"shoe|trainer|pegasus|vaporfly|clifton|novablast|ghost|kayano|sneaker", s):
        return "shoes"
    if "tyre" in s or "tire" in s:
        return "tyres"
    return "other"


def _activity(text, kind: str) -> str:
    a = str(text or "").strip().lower()
    a = _ACT.get(a, a)
    if a:
        return a
    return {"shoes": "run", "wetsuit": "swim", "goggles": "swim"}.get(kind, "bike")


def usage(g: dict, sessions: list[dict]) -> float:
    """km (or hours) used since it was added, plus its starting value."""
    unit = g.get("unit", "km")
    total = float(g.get("start", 0))
    since = g["since"]
    for s in sessions:
        if s.get("activity") != g["activity"] or s.get("date", "") < since:
            continue
        if unit == "h":
            total += (s.get("minutes") or 0) / 60
        else:
            u = (s.get("unit") or "").lower()
            amt = float(s.get("amount") or 0)
            if u in ("km", "kms", "kilometres", "kilometers"):
                total += amt
            elif u in ("mi", "mile", "miles"):
                total += amt * MI
            elif u in ("m", "metres", "meters"):
                total += amt / 1000
    return round(total, 1)


def _sessions() -> list[dict]:
    return store.load("Practice Log.json", {"sessions": []}).get("sessions", [])


def rows(gear: list[dict], sessions: list[dict]) -> list[tuple[dict, float, float]]:
    """[(gear, used, share of life)] for active gear, most worn first."""
    out = []
    for g in gear:
        if g.get("retired"):
            continue
        used = usage(g, sessions)
        out.append((g, used, used / max(1, g["life"])))
    return sorted(out, key=lambda r: -r[2])


def _line(g: dict, used: float, share: float) -> str:
    u = g.get("unit", "km")
    unit = "h" if u == "h" else "km"
    flag = " — past its life, replace it" if share >= 1 else (" — replace soon" if share >= 0.9 else "")
    return f"{g['name']} ({g['kind']}, {g['activity']}): {used:g} of {g['life']:g} {unit}, {round(share * 100)}%{flag}"


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            due = []
            for g, used, share in rows(data["gear"], _sessions()):
                last = g.get("nudged")
                if share >= 0.9 and not (last and (today - dt.date.fromisoformat(last)).days < 7):
                    g["nudged"] = today.isoformat()
                    due.append(f"{g['name']} at {round(share * 100)}% of its life")
            if due:
                store.save(FILE, data)
        return ["Gear: " + "; ".join(due) + "."] if due else []
    except Exception:
        return []


PLUGIN = {
    "name": "gear_wear",
    "description": (
        "Tracks wear on sports gear (running shoes, bike chain, tyres, cassette, brake pads, wetsuit, goggles) "
        "from distance or time logged in the practice log. Use when the user gets new gear ('new running shoes', "
        "'new chain'), asks how worn their shoes or bike parts are or when to replace them, says they replaced "
        "or retired something. Actions: add (gear, activity run/bike/swim, kind, start_km, life_km/life_hours), "
        "status, replace (same gear, counter back to 0), retire. Sessions are logged with practice_log."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | status | replace | retire"},
            "gear": {"type": "STRING", "description": "Name, e.g. 'Pegasus 41', 'chain', 'tyres'"},
            "kind": {"type": "STRING", "description": "shoes | chain | tyres | cassette | brake pads | wetsuit | goggles | other"},
            "activity": {"type": "STRING", "description": "Practice-log activity it is used for: run, bike, swim"},
            "start_km": {"type": "NUMBER", "description": "add: distance (or hours) it already has"},
            "life_km": {"type": "NUMBER", "description": "add: custom life in km"},
            "life_hours": {"type": "NUMBER", "description": "add: custom life in hours"},
        },
        "required": ["action"],
    },
}


def _find(name: str, gear: list[dict]) -> list[dict]:
    q = name.strip().lower()
    active = [g for g in gear if not g.get("retired")]
    exact = [g for g in active if g["name"].lower() == q]
    return exact or [g for g in active if q in g["name"].lower() or g["name"].lower() in q
                     or q in g["kind"]]


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").strip().lower()
    name = re.sub(r"\s+", " ", str(p.get("gear") or "").strip())
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            gear = data["gear"]

            if action == "add":
                if not name:
                    return outcome.ask("add gear", "What gear is it?")
                kind = _kind(p.get("kind"), name)
                life, unit = LIFE[kind]
                if p.get("life_hours"):
                    life, unit = float(p["life_hours"]), "h"
                elif p.get("life_km"):
                    life, unit = float(p["life_km"]), "km"
                g = {"id": uuid.uuid4().hex[:8], "name": name, "kind": kind,
                     "activity": _activity(p.get("activity"), kind), "unit": unit, "life": life,
                     "since": _today().isoformat(), "start": float(p.get("start_km") or 0)}
                gear.append(g)
                store.save(FILE, data)
                same = [x["name"] for x in gear if x is not g and not x.get("retired")
                        and x["activity"] == g["activity"] and x["kind"] == kind]
                extra = {"tip": f"retire {', '.join(same)} if this replaces it"} if same else {}
                return outcome.done("tracking gear", gear=name, kind=kind, activity=g["activity"],
                                    life=f"{life:g} {'hours' if unit == 'h' else 'km'}", **extra)

            if action == "status":
                r = rows(gear, _sessions())
                if not r:
                    return outcome.done("gear status", tracked=0, tip="say 'track my new running shoes'")
                text = "\n".join(_line(*x) for x in r)
                store.show(player, "GEAR WEAR", text)
                return outcome.done("gear status", gear=text)

            if action in ("replace", "retire"):
                if not name:
                    return outcome.ask(action, "Which gear?")
                found = _find(name, gear)
                if not found:
                    return outcome.failed(action, f"no active gear called '{name}'",
                                          active=[g["name"] for g in gear if not g.get("retired")])
                if len(found) > 1:
                    return outcome.ask(action, "Which one: " + ", ".join(g["name"] for g in found) + "?")
                g = found[0]
                used = usage(g, _sessions())
                if action == "replace":
                    g.setdefault("history", []).append({"until": _today().isoformat(), "used": used})
                    g.update(since=_today().isoformat(), start=0, nudged="")
                else:
                    g.update(retired=_today().isoformat(), final=used)
                store.save(FILE, data)
                return outcome.done("replaced" if action == "replace" else "retired", gear=g["name"],
                                    final_distance=used)

        return outcome.failed(action, "unknown action", actions="add status replace retire")
    except Exception as e:
        return outcome.failed(action or "gear", f"{type(e).__name__}: {e}")
