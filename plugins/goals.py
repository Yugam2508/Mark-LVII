"""
plugins/goals.py — bigger goals with measurable key results, and whether
you're on pace for them.

    "Goal for this quarter: get race-ready for the 70.3"
        action=add goal="race-ready for the 70.3" by=2027-03-31
    "Key result: swim 40 km"                      action=add_kr goal=race kr="swim 40 km"
          → linked to the practice log: every swim logged in km counts by itself
    "Key result: 60 hours of guitar"              action=add_kr goal=music kr="guitar 60 hours"
    "Key result: meditation on 80% of days"       action=add_kr goal=calm kr="meditation 80%"
          → linked to the habits tracker
    "Key result: submit 2 papers"                 action=add_kr goal=research kr="submit papers" target=2
    "I submitted one paper"                       action=update goal=research kr=papers value=1 (adds)
    "How are my goals going?"                     action=status
    "Done with the race goal" / "drop it"         action=close goal=race (outcome=achieved|dropped)

A key result named after a practice-log activity ("swim 40 km", "run 300
km", "guitar 60 hours", "piano 20 sessions") is counted from the practice
log between the goal's start and end. One named after a habit ("meditation
80%") uses the share of scheduled days done. Anything else is a number you
update by voice.

"On pace" compares each key result's progress with how much of the goal's
time has passed. The morning briefing on Mondays names the goal that is
furthest behind.

Kept in "JARVIS Life/Goals.json" beside the life profile.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Goals.json"
EMPTY = {"goals": []}
_UNIT_ALIAS = {"kms": "km", "kilometres": "km", "kilometers": "km", "k": "km", "miles": "mi", "mile": "mi",
               "hours": "h", "hour": "h", "hrs": "h", "hr": "h", "minutes": "min", "mins": "min",
               "sessions": "sessions", "session": "sessions", "times": "sessions", "metres": "m", "meters": "m"}


def _today() -> dt.date:
    return dt.date.today()


def _quarter_end(d: dt.date) -> dt.date:
    q_end_month = ((d.month - 1) // 3 + 1) * 3
    nxt = dt.date(d.year + (q_end_month == 12), q_end_month % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)


def parse_by(text, today: dt.date | None = None) -> dt.date | None:
    today = today or _today()
    s = str(text or "").strip().lower()
    if not s or "quarter" in s:
        e = _quarter_end(today)
        return _quarter_end(e + dt.timedelta(days=1)) if "next" in s else e
    if "end of the year" in s or "end of year" in s or "this year" in s:
        return dt.date(today.year, 12, 31)
    if "end of the month" in s or "this month" in s:
        return (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    m = re.search(r"(\d+)\s*(week|month)s?", s)
    if m:
        n = int(m.group(1))
        return today + dt.timedelta(days=n * (7 if m.group(2) == "week" else 30))
    return None


def parse_kr(text: str, activities: list[str], habits: list[str]) -> dict:
    """'swim 40 km' → {'source': 'practice', 'activity': 'swim', 'unit': 'km', 'target': 40};
    'meditation 80%' → {'source': 'habit', 'habit': 'meditation', 'target': 80, 'unit': '%'};
    otherwise {'source': 'manual', 'target': number or 1, 'unit': ...}."""
    s = re.sub(r"\s+", " ", str(text or "").strip())
    low = s.lower()
    num = re.search(r"(\d+(?:\.\d+)?)\s*(%|[a-z]+)?", low)
    target = float(num.group(1)) if num else None
    unit = (num.group(2) or "") if num else ""
    unit = _UNIT_ALIAS.get(unit, unit)
    words = re.sub(r"\d+(?:\.\d+)?\s*(%|[a-z]+)?", " ", low, count=1) if num else low
    words = re.sub(r"\b(of|for|on|days?|the|a|an)\b", " ", words).strip()
    if unit == "%":
        h = _match_name(words, habits)
        if h:
            return {"source": "habit", "habit": h, "target": target, "unit": "%"}
    a = _match_name(words, activities) or _match_name(words.split()[0] if words.split() else "", activities)
    if a and unit in ("km", "mi", "m", "h", "min", "sessions"):
        return {"source": "practice", "activity": a, "unit": unit, "target": target}
    known_units = set(_UNIT_ALIAS.values()) | {"km", "papers", "pages", "chapters", "words", "kg", "$"}
    return {"source": "manual", "target": target or 1, "unit": unit if unit in known_units else "", "value": 0}


def _match_name(q: str, names: list[str]) -> str | None:
    q = q.strip().lower()
    if not q:
        return None
    for n in names:
        if n.lower() == q or n.lower() in q.split() or q in n.lower():
            return n
    for word in q.split():
        stem = word.rstrip("s")
        for n in names:
            if n.lower().startswith(stem[:4]) and len(stem) >= 3:
                return n
    close = difflib.get_close_matches(q, names, n=1, cutoff=0.8)
    return close[0] if close else None


def _practice_total(kr: dict, start: str, end: str) -> float:
    sessions = store.load("Practice Log.json", {"sessions": []})["sessions"]
    total = 0.0
    for s in sessions:
        if s.get("activity") != kr["activity"] or not (start <= s.get("date", "") <= end):
            continue
        u = kr["unit"]
        if u == "sessions":
            total += 1
        elif u == "h":
            total += (s.get("minutes") or 0) / 60
        elif u == "min":
            total += s.get("minutes") or 0
        else:
            su = _UNIT_ALIAS.get((s.get("unit") or "").lower(), (s.get("unit") or "").lower())
            amt = float(s.get("amount") or 0)
            conv = {("km", "km"): 1, ("mi", "km"): 1.609344, ("m", "km"): 0.001,
                    ("mi", "mi"): 1, ("km", "mi"): 1 / 1.609344, ("m", "m"): 1, ("km", "m"): 1000}
            total += amt * conv.get((su, u), 0)
    return round(total, 1)


def _habit_share(kr: dict, start: str, end: str) -> float | None:
    try:
        from plugins import habits
        data = store.load(habits.FILE, habits.EMPTY)
        h = data["habits"].get(kr["habit"])
        if not h:
            return None
        s, e = dt.date.fromisoformat(start), min(dt.date.fromisoformat(end), _today())
        days = (e - s).days + 1
        if days <= 0:
            return None
        c = habits.completion(h, data["log"].get(kr["habit"], {}), days, e)
        return None if c is None else round(c * 100, 1)
    except Exception:
        return None


def value(kr: dict, goal: dict) -> float | None:
    if kr["source"] == "practice":
        return _practice_total(kr, goal["start"], goal["end"])
    if kr["source"] == "habit":
        return _habit_share(kr, goal["start"], goal["end"])
    return float(kr.get("value") or 0)


def progress(goal: dict, today: dt.date | None = None) -> dict:
    today = today or _today()
    s, e = dt.date.fromisoformat(goal["start"]), dt.date.fromisoformat(goal["end"])
    elapsed = min(1.0, max(0.0, ((today - s).days + 1) / max(1, (e - s).days + 1)))
    rows = []
    for kr in goal["krs"]:
        v = value(kr, goal)
        share = None if v is None else min(1.0, v / max(1e-9, kr["target"] or 1))
        if kr["source"] == "habit":  # a rate, not a total: compare it with the target directly
            pace = share
        else:
            pace = None if share is None else (share / elapsed if elapsed else 1.0)
        rows.append({"kr": kr, "value": v, "share": share, "pace": pace})
    known = [r["share"] for r in rows if r["share"] is not None]
    return {"elapsed": elapsed, "rows": rows, "overall": round(sum(known) / len(known), 3) if known else None,
            "days_left": (e - today).days}


def _kr_text(kr: dict) -> str:
    label = kr.get("label") or kr.get("activity") or kr.get("habit") or "?"
    return f"{label}"


def status_text(goals: list[dict], today: dt.date | None = None) -> str:
    out = []
    for g in goals:
        if g.get("closed"):
            continue
        pr = progress(g, today)
        head = f"{g['title']} — {round(pr['elapsed'] * 100)}% of the time gone, {max(0, pr['days_left'])} days left"
        if pr["overall"] is not None:
            head += f", {round(pr['overall'] * 100)}% done"
        out.append(head)
        for r in pr["rows"]:
            kr = r["kr"]
            if r["value"] is None:
                out.append(f"   • {_kr_text(kr)}: no data")
                continue
            unit = f" {kr['unit']}" if kr.get("unit") and kr["unit"] != "%" else ("%" if kr.get("unit") == "%" else "")
            pace = ""
            if r["pace"] is not None:
                pace = " — on pace" if r["pace"] >= 0.95 else (" — a little behind" if r["pace"] >= 0.75 else " — behind")
            out.append(f"   • {_kr_text(kr)}: {r['value']:g}{unit} of {kr['target']:g}{unit}{pace}")
        if not pr["rows"]:
            out.append("   • no key results yet")
    return "\n".join(out)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    if today.weekday() != 0:
        return []
    try:
        goals = [g for g in store.load(FILE, EMPTY)["goals"] if not g.get("closed") and g["krs"]]
        worst = None
        for g in goals:
            pr = progress(g, today)
            for r in pr["rows"]:
                if r["pace"] is not None and r["pace"] < 0.75 and (worst is None or r["pace"] < worst[2]):
                    worst = (g, r, r["pace"])
        if worst:
            g, r, _ = worst
            return [f"Goal check: {g['title']} is behind on {_kr_text(r['kr'])} "
                    f"({r['value']:g} of {r['kr']['target']:g})."]
    except Exception:
        return []
    return []


PLUGIN = {
    "name": "goals",
    "description": (
        "Goals with measurable key results (OKR style) and whether the user is on pace. Use when the user sets a "
        "goal for the quarter/year/a date, adds a key result ('swim 40 km', 'guitar 60 hours', 'meditation 80%', "
        "'submit 2 papers'), reports progress on a manual key result, asks how their goals are going, or closes "
        "one. Key results named after a practice-log activity or a habit are counted automatically. Actions: add "
        "(goal, by), add_kr (goal, kr, target), update (goal, kr, value added, or set=true to set), status, close "
        "(goal, outcome achieved|dropped), remove_kr."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "add | add_kr | update | status | close | remove_kr"},
            "goal": {"type": "STRING", "description": "The goal title, or words from it"},
            "by": {"type": "STRING", "description": "add: end date: YYYY-MM-DD, 'end of the quarter' (default), 'end of the year', 'in 3 months'"},
            "kr": {"type": "STRING", "description": "add_kr/update/remove_kr: the key result, e.g. 'swim 40 km'"},
            "target": {"type": "NUMBER", "description": "add_kr: target number when not in the text"},
            "value": {"type": "NUMBER", "description": "update: amount to add (or the new value with set)"},
            "set": {"type": "BOOLEAN", "description": "update: true to set the value instead of adding"},
            "outcome": {"type": "STRING", "description": "close: achieved | dropped"},
        },
        "required": ["action"],
    },
}


def _pick_goal(name: str, goals: list[dict]) -> tuple[dict | None, list[dict]]:
    active = [g for g in goals if not g.get("closed")]
    if not name:
        return (active[0], []) if len(active) == 1 else (None, active)
    q = name.strip().lower()
    hits = [g for g in active if q in g["title"].lower() or g["title"].lower() in q]
    if not hits:
        hits = [g for g in active if any(w in g["title"].lower() for w in q.split() if len(w) > 3)]
    return (hits[0], []) if len(hits) == 1 else (None, hits or active)


def _pick_kr(name: str, goal: dict) -> dict | None:
    q = name.strip().lower()
    for kr in goal["krs"]:
        lab = (kr.get("label") or "").lower()
        if q and (q in lab or lab in q or any(w in lab for w in q.split() if len(w) > 3)):
            return kr
    manual = [k for k in goal["krs"] if k["source"] == "manual"]
    return manual[0] if len(manual) == 1 and not q else None


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").strip().lower()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            goals = data["goals"]

            if action == "add":
                title = str(p.get("goal") or "").strip()
                if not title:
                    return outcome.ask("add goal", "What's the goal?")
                end = parse_by(p.get("by"))
                if not end or end <= _today():
                    return outcome.ask("add goal", "By when? A date, 'end of the quarter' or 'end of the year'.")
                g = {"id": uuid.uuid4().hex[:8], "title": title, "start": _today().isoformat(),
                     "end": end.isoformat(), "krs": []}
                goals.append(g)
                store.save(FILE, data)
                return outcome.done("goal added", goal=title, by=g["end"],
                                    next="ask for 2-4 measurable key results")

            if action == "status":
                text = status_text(goals)
                if not text:
                    return outcome.done("goal status", active=0)
                store.show(player, "GOALS", text)
                return outcome.done("goal status", status=text)

            g, cands = _pick_goal(str(p.get("goal") or ""), goals)
            if not g:
                if not cands:
                    return outcome.failed(action, "no active goals", tip="add a goal first")
                return outcome.ask(action, "Which goal: " + "; ".join(c["title"] for c in cands) + "?")

            if action == "add_kr":
                text = str(p.get("kr") or "").strip()
                if not text:
                    return outcome.ask("add key result", "What's the key result, with a number?")
                try:
                    from plugins import practice_log
                    acts = practice_log._known(store.load(practice_log.FILE, practice_log.EMPTY))
                except Exception:
                    acts = []
                try:
                    from plugins import habits
                    hab = list(store.load(habits.FILE, habits.EMPTY)["habits"])
                except Exception:
                    hab = []
                kr = parse_kr(text, acts, hab)
                if p.get("target"):
                    kr["target"] = float(p["target"])
                if not kr.get("target"):
                    return outcome.ask("add key result", "What number would count as done?")
                kr["label"] = text
                kr["id"] = uuid.uuid4().hex[:6]
                g["krs"].append(kr)
                store.save(FILE, data)
                how = {"practice": f"counted from the practice log ({kr.get('activity')})",
                       "habit": f"from the habit '{kr.get('habit')}'", "manual": "updated by you"}[kr["source"]]
                return outcome.done("key result added", goal=g["title"], kr=text, target=kr["target"], tracked=how)

            if action in ("update", "remove_kr"):
                kr = _pick_kr(str(p.get("kr") or ""), g)
                if not kr:
                    return outcome.ask(action, "Which key result: " + "; ".join(_kr_text(k) for k in g["krs"]) + "?")
                if action == "remove_kr":
                    g["krs"] = [k for k in g["krs"] if k is not kr]
                    store.save(FILE, data)
                    return outcome.done("key result removed", kr=_kr_text(kr))
                if kr["source"] != "manual":
                    return outcome.failed("update", "this one is counted automatically",
                                          source=kr["source"], tip="log it with practice_log or habits")
                v = float(p.get("value") or 1)
                kr["value"] = v if p.get("set") else round(float(kr.get("value") or 0) + v, 2)
                store.save(FILE, data)
                return outcome.done("updated", kr=_kr_text(kr), value=kr["value"], target=kr["target"])

            if action == "close":
                res = str(p.get("outcome") or "achieved").lower()
                g["closed"] = _today().isoformat()
                g["outcome"] = "dropped" if res.startswith("drop") else "achieved"
                g["final"] = progress(g)["overall"]
                store.save(FILE, data)
                return outcome.done("goal closed", goal=g["title"], outcome=g["outcome"], final=g["final"])

        return outcome.failed(action, "unknown action", actions="add add_kr update status close remove_kr")
    except Exception as e:
        return outcome.failed(action or "goals", f"{type(e).__name__}: {e}")
