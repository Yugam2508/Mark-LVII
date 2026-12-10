"""
plugins/practice_log.py — practice and training sessions, streaks and weekly targets.

    "Log 30 minutes of guitar"                       action=log activity=guitar minutes=30
    "I swam 2 km today"                              action=log activity=swim amount=2 unit=km
    "I did 45 minutes of singing, worked on breath"  action=log activity=singing minutes=45 note=...
    "How's my guitar practice going?"                action=status activity=guitar
    "How much did I train this week?"                action=status
    "I want to practise guitar 4 times a week"       action=target activity=guitar per_week=4
    "Delete the last session"                        action=undo

Kept in "JARVIS Life/Practice Log.json" in the knowledge folder, beside the life
profile. Each session also goes into the life profile's log when an area for it
exists ("Music", "Fitness & Training"…), so "what do you know about my training?"
sees it too. The morning briefing mentions a streak about to break and a weekly
target that's behind.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Practice Log.json"
EMPTY = {"sessions": [], "targets": {}}

# activity → life profile area, for activities with an obvious home
_AREAS = {
    "Music": r"guitar|sing|vocal|piano|drum|bass|ukulele|violin|music",
    "Fitness & Training": r"swim|run|jog|bike|cycl|ride|gym|lift|yoga|stretch|brick|triathlon|ironman|train",
    "Comedy & Writing": r"comedy|stand.?up|joke|writ|open.?mic",
    "Studies": r"study|revis|homework|lecture|read",
}
_ALIASES = {"swimming": "swim", "running": "run", "jogging": "run", "cycling": "bike", "biking": "bike",
            "singing": "singing", "vocals": "singing", "guitar practice": "guitar", "riding": "bike"}


def _today() -> dt.date:
    return dt.date.today()


def _norm(activity: str, known: list[str]) -> str:
    a = re.sub(r"\s+", " ", (activity or "").strip().lower())
    a = re.sub(r"^(my |some |a )", "", a)
    a = _ALIASES.get(a, a)
    if not a:
        return ""
    if a in known:
        return a
    close = difflib.get_close_matches(a, known, n=1, cutoff=0.8)
    return close[0] if close else a


def _known(data: dict) -> list[str]:
    return sorted({s["activity"] for s in data["sessions"]} | set(data["targets"]))


def _days(data: dict, activity: str | None) -> set[dt.date]:
    out = set()
    for s in data["sessions"]:
        if activity is None or s["activity"] == activity:
            try:
                out.add(dt.date.fromisoformat(s["date"]))
            except ValueError:
                pass
    return out


def streak(days: set[dt.date], today: dt.date | None = None) -> int:
    """Days in a row ending today, or ending yesterday when today isn't logged yet."""
    today = today or _today()
    d = today if today in days else today - dt.timedelta(days=1)
    n = 0
    while d in days:
        n += 1
        d -= dt.timedelta(days=1)
    return n


def _week_start(today: dt.date) -> dt.date:
    return today - dt.timedelta(days=today.weekday())


def week_summary(data: dict, activity: str | None = None, today: dt.date | None = None) -> dict:
    """{activity: {"sessions": n, "minutes": m, "amounts": {unit: total}}} for this week (Mon–today)."""
    today = today or _today()
    start = _week_start(today)
    out: dict[str, dict] = {}
    for s in data["sessions"]:
        try:
            d = dt.date.fromisoformat(s["date"])
        except ValueError:
            continue
        if not (start <= d <= today) or (activity and s["activity"] != activity):
            continue
        row = out.setdefault(s["activity"], {"sessions": 0, "minutes": 0, "amounts": {}})
        row["sessions"] += 1
        row["minutes"] += int(s.get("minutes") or 0)
        if s.get("amount"):
            u = s.get("unit") or ""
            row["amounts"][u] = round(row["amounts"].get(u, 0) + float(s["amount"]), 2)
    return out


def _fmt_row(name: str, row: dict, target: dict | None) -> str:
    bits = [f"{row['sessions']} session{'s' if row['sessions'] != 1 else ''}"]
    if row["minutes"]:
        h, m = divmod(row["minutes"], 60)
        bits.append(f"{h} h {m} min" if h else f"{m} min")
    bits += [f"{v:g} {u}".strip() for u, v in row["amounts"].items()]
    line = f"{name}: " + ", ".join(bits)
    if target and target.get("per_week"):
        line += f" (target {target['per_week']} a week)"
    return line


def _area_for(activity: str) -> str | None:
    for area, pat in _AREAS.items():
        if re.search(pat, activity, re.I):
            return area
    return None


def _to_life_profile(activity: str, text: str) -> None:
    try:
        from plugins import life_profile
        area = _area_for(activity)
        name = life_profile.resolve(area, create=False) if area else None
        if name:
            life_profile.remember(name, text, kind="log")
    except Exception as e:
        print(f"[practice_log] life profile: {e}")


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def log(activity: str, minutes=0, amount=0, unit: str = "", note: str = "", date: str = "") -> tuple[dict, str]:
    with store.lock():
        data = store.load(FILE, EMPTY)
        act = _norm(activity, _known(data))
        if not act:
            raise ValueError("which activity?")
        day = date[:10] if re.match(r"\d{4}-\d{2}-\d{2}", date or "") else _today().isoformat()
        s = {"date": day, "activity": act, "minutes": int(_num(minutes)),
             "amount": _num(amount), "unit": (unit or "").strip().lower()[:12], "note": (note or "").strip()[:300]}
        data["sessions"].append(s)
        data["sessions"] = data["sessions"][-5000:]
        store.save(FILE, data)
    return data, act


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """Morning briefing: a streak (3+ days) that breaks unless you practise today; weekly targets behind."""
    today = today or _today()
    data = store.load(FILE, EMPTY)
    out = []
    for act in _known(data):
        days = _days(data, act)
        n = streak(days, today)
        if n >= 3 and today not in days:
            out.append(f"{n}-day {act} streak: practise today to keep it")
    left = 6 - today.weekday()  # days left this week after today
    week = week_summary(data, today=today)
    for act, t in data["targets"].items():
        need = int(t.get("per_week") or 0) - week.get(act, {}).get("sessions", 0)
        if need > 0 and need > left:  # can't make it without doubling up
            out.append(f"{act}: {need} more session{'s' if need != 1 else ''} needed this week")
    return out[:3]


def _status(data: dict, activity: str) -> str:
    acts = [activity] if activity else _known(data)
    if not acts:
        return "Nothing logged yet."
    week = week_summary(data)
    lines = []
    for a in acts:
        days = _days(data, a)
        last = max(days).isoformat() if days else "never"
        row = week.get(a, {"sessions": 0, "minutes": 0, "amounts": {}})
        lines.append(_fmt_row(a, row, data["targets"].get(a)) + f" this week · streak {streak(days)} · last {last}")
        # four-week trend
        mins = []
        for w in range(3, -1, -1):
            end = _today() - dt.timedelta(days=7 * w)
            r = week_summary(data, a, end).get(a, {})
            mins.append(str(r.get("sessions", 0)))
        lines.append(f"   sessions per week, last 4 weeks: {' → '.join(mins)}")
    return "\n".join(lines)


PLUGIN = {
    "name": "practice_log",
    "description": (
        "Log practice and training sessions and report progress: guitar, singing, swimming, running, "
        "cycling, gym, studying, comedy writing or anything else. Use when the user says they practised or "
        "trained ('log 30 minutes of guitar', 'I swam 2 km today', 'did 45 min of singing'), asks how their "
        "practice or training is going, their streak, or how much they did this week, or sets a weekly "
        "target ('I want to practise guitar 4 times a week'). For things about their life that are not a "
        "session (lesson times, goals with a date) use life_profile instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "log | status | target | undo"},
            "activity": {"type": "STRING", "description": "What was practised: guitar, singing, swim, run, bike, gym…"},
            "minutes": {"type": "NUMBER", "description": "Duration in minutes"},
            "amount": {"type": "NUMBER", "description": "Distance or count, e.g. 2 for 2 km"},
            "unit": {"type": "STRING", "description": "Unit of amount: km, m, laps, songs, reps…"},
            "note": {"type": "STRING", "description": "What was worked on, how it felt"},
            "date": {"type": "STRING", "description": "YYYY-MM-DD when not today (e.g. yesterday)"},
            "per_week": {"type": "INTEGER", "description": "For target: sessions per week (0 removes it)"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower().strip()
    try:
        if action == "log":
            data, act = log(p.get("activity", ""), p.get("minutes") or 0, p.get("amount") or 0,
                            p.get("unit", ""), p.get("note", ""), p.get("date", ""))
            s = data["sessions"][-1]
            what = " ".join(x for x in (
                f"{s['minutes']} min" if s["minutes"] else "",
                f"{s['amount']:g} {s['unit']}".strip() if s["amount"] else "") if x) or "a session"
            _to_life_profile(act, f"{act}: {what}" + (f" — {s['note']}" if s["note"] else ""))
            n = streak(_days(data, act))
            row = week_summary(data, act).get(act, {"sessions": 0, "minutes": 0, "amounts": {}})
            summary = _fmt_row(act, row, data["targets"].get(act))
            store.show(player, "PRACTICE LOG", f"Logged {act}: {what}\n\nThis week — {summary}\nStreak: {n} day(s)")
            return outcome.done("logged practice", activity=act, session=what, streak_days=n, this_week=summary)

        if action == "target":
            with store.lock():
                data = store.load(FILE, EMPTY)
                act = _norm(p.get("activity", ""), _known(data))
                if not act:
                    return outcome.ask("set a practice target", "For which activity?")
                per = int(_num(p.get("per_week")))
                if per <= 0:
                    data["targets"].pop(act, None)
                else:
                    data["targets"][act] = {"per_week": per}
                store.save(FILE, data)
            return outcome.done("set weekly target", activity=act, per_week=per or "removed")

        if action == "undo":
            with store.lock():
                data = store.load(FILE, EMPTY)
                if not data["sessions"]:
                    return outcome.failed("remove last session", "nothing is logged")
                s = data["sessions"].pop()
                store.save(FILE, data)
            return outcome.done("removed last session", activity=s["activity"], date=s["date"])

        data = store.load(FILE, EMPTY)
        act = _norm(p.get("activity", ""), _known(data)) if p.get("activity") else ""
        if act and act not in _known(data):
            return outcome.failed("practice status", f"nothing logged for {act} yet")
        text = _status(data, act)
        store.show(player, "PRACTICE & TRAINING", text)
        return outcome.done("practice status", report=text)
    except Exception as e:
        return outcome.failed(f"practice log {action}", str(e))
