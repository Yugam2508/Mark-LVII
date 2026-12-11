"""
plugins/race_plan.py — a periodised training plan for a race, tied to the practice log.

    "My IRONMAN 70.3 is on 2027-06-13, I can train 10 hours a week"
                                    action=set name="IRONMAN 70.3" race_date=2027-06-13 hours_per_week=10
    "What's today's workout?"       action=today
    "What's this week's plan?"      action=week
    "How far to the race?"          action=countdown
    "Am I on track this week?"      action=progress
    "Show me the whole plan"        action=overview
    "I'm sick this week"            action=adjust reason=sick
    "I missed the long ride"        action=adjust reason=missed
    "Yes, set those as my targets"  action=apply_targets
    "Delete the race plan"          action=clear

The plan is built without a model, so it is the same every time and works
offline: the weeks from now to race day are split into base, build, peak and
taper; volume rises towards a peak with every 4th week a recovery week (~30 %
less), never more than +10 % over the last normal week; long sessions are
capped (long run 2 h, long ride 4 h). Only the race settings and adjustments
are stored ("JARVIS Life/Race Plan.json"); the weeks are recomputed from them.

Planned minutes are compared with what the practice log holds for swim, bike
and run this week. Weekly session targets go into the practice log only when
the user agrees (action=apply_targets).
"""
from __future__ import annotations

import datetime as dt
import re

from core import outcome
from plugins import _life_store as store

FILE = "Race Plan.json"
EMPTY = {"race": {}, "adjust": {}}

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_LEVELS = ("beginner", "intermediate", "advanced")
LONG_RUN_CAP = 120
LONG_RIDE_CAP = 240
MAX_RISE = 1.10          # a normal week is at most +10 % on the last normal week
RECOVERY = 0.70          # every 4th week
MIN_WEEKS = 4            # fewer than this: no real build possible

# start / peak weekly hours by level, taper weeks, distances, long-session caps
TYPES = {
    "70.3": {"label": "IRONMAN 70.3", "tri": True, "taper": 2,
             "start": (4.5, 6, 8), "peak": (9, 11, 13), "ride_cap": LONG_RIDE_CAP, "run_cap": LONG_RUN_CAP,
             "race": "1.9 km swim · 90 km bike · 21.1 km run"},
    "olympic": {"label": "Olympic triathlon", "tri": True, "taper": 1,
                "start": (3.5, 5, 6.5), "peak": (7, 8.5, 10), "ride_cap": 150, "run_cap": 90,
                "race": "1.5 km swim · 40 km bike · 10 km run"},
    "marathon": {"label": "Marathon", "tri": False, "taper": 3,
                 "start": (3, 4, 5), "peak": (6, 7.5, 9), "run_cap": LONG_RUN_CAP, "race": "42.2 km run"},
    "half marathon": {"label": "Half marathon", "tri": False, "taper": 2,
                      "start": (2.5, 3.5, 4.5), "peak": (4.5, 5.5, 7), "run_cap": 105, "race": "21.1 km run"},
    "10k": {"label": "10k", "tri": False, "taper": 1,
            "start": (2, 3, 4), "peak": (3.5, 4.5, 6), "run_cap": 80, "race": "10 km run"},
}
_TAPER = {1: [0.5], 2: [0.7, 0.45], 3: [0.8, 0.65, 0.45]}

# Week templates with Monday as the rest day; another rest day swaps with Monday.
# (sport, kind, weight, optional) — optional sessions are dropped in low-volume weeks.
_TRI = {
    1: [("swim", "technique", 1, False), ("run", "intervals", 1, False)],
    2: [("bike", "intervals", 1, False), ("run", "easy", 0.8, True)],
    3: [("swim", "endurance", 1, False), ("brick", "brick", 0, False)],
    4: [("swim", "threshold", 1, True), ("bike", "z2", 0.9, False)],
    5: [("bike", "long", 1.8, False)],
    6: [("run", "long", 1.5, False)],
}
_RUN = {
    1: [("run", "intervals", 1, False)],
    2: [("run", "easy", 0.8, True)],
    3: [("run", "tempo", 1, False)],
    5: [("run", "easy", 0.7, True)],
    6: [("run", "long", 1.6, False)],
}

_PURPOSE = {
    ("swim", "technique"): {"base": "technique: drills + 8×50 m easy", "build": "technique + 10×100 m steady",
                            "peak": "technique + 5×200 m race pace", "taper": "drills + 6×50 m quick, rest easy"},
    ("swim", "endurance"): {"base": "Z2 endurance, long continuous sets", "build": "Z2 endurance: 3×500 m",
                            "peak": "open water if you can: 3×400 m race pace", "taper": "easy 2×400 m, sighting practice"},
    ("swim", "threshold"): {"base": "Z2 aerobic swim", "build": "threshold: 8×100 m, 15 s rest",
                            "peak": "threshold: 4×300 m", "taper": "easy swim + 4×50 m fast"},
    ("bike", "intervals"): {"base": "high cadence: 6×1 min at 100+ rpm in Z2", "build": "intervals 5×4 min threshold",
                            "peak": "3×12 min race pace", "taper": "3×5 min race pace, rest easy"},
    ("bike", "z2"): {"*": "Z2 endurance"},
    ("bike", "long"): {"base": "long ride, Z2", "build": "long ride, Z2 with 3×10 min tempo",
                       "peak": "long ride with 2×30 min race pace", "taper": "shorter long ride, 20 min race pace"},
    ("run", "intervals"): {"base": "Z2 + 6×20 s strides", "build": "intervals 5×4 min threshold",
                           "peak": "tempo 3×10 min race pace", "taper": "4×2 min race pace"},
    ("run", "tempo"): {"base": "Z2 + 6×20 s strides", "build": "tempo 20 min at threshold",
                       "peak": "2×15 min race pace", "taper": "10 min race pace"},
    ("run", "easy"): {"*": "easy Z2 run"},
    ("run", "long"): {"base": "long run, Z2", "build": "long run, Z2", "peak": "long run, last 20 min at race pace",
                      "taper": "shorter long run, easy"},
}
_EASY = {("swim", "threshold"): "easy technique swim", ("bike", "intervals"): "easy spin Z2",
         ("run", "intervals"): "easy Z2 + 4×20 s strides", ("run", "tempo"): "easy Z2 + 4×20 s strides"}


def _today() -> dt.date:
    return dt.date.today()


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v or "").strip()[:10])
    except ValueError:
        return None


def _num(v) -> float:
    try:
        return float(re.sub(r"[^\d.,]", "", str(v)).replace(",", ".") or 0)
    except (TypeError, ValueError):
        return 0.0


def _monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def _r5(x: float) -> int:
    return int(round(x / 5.0)) * 5


def _fmt_min(m: int) -> str:
    h, mm = divmod(int(m), 60)
    return f"{h} h {mm:02d}" if h and mm else f"{h} h" if h else f"{mm} min"


# ── settings ──────────────────────────────────────────────────────────────────

def race_type(text: str) -> str:
    t = (text or "").lower()
    if re.search(r"half.?marathon|\bhalf\b|21(\.1)?\s*k", t):
        return "half marathon"
    if "marathon" in t or re.search(r"\b42", t):
        return "marathon"
    if re.search(r"olympic|standard|51\.5", t):
        return "olympic"
    if re.search(r"\b10\s*k|10\s*km", t):
        return "10k"
    return "70.3"


def _level(fitness: str, recent_hours: float) -> tuple[int, float | None]:
    f = (fitness or "").lower()
    if recent_hours <= 0:
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:h|hours?)", f)
        recent_hours = _num(m.group(1)) if m else 0.0
    for i, name in enumerate(_LEVELS):
        if name[:5] in f:
            return i, recent_hours or None
    if "novice" in f or "new" in f:
        return 0, recent_hours or None
    if "experienced" in f or "fit" in f:
        return 2, recent_hours or None
    if recent_hours:
        return (0 if recent_hours < 5 else 1 if recent_hours < 8 else 2), recent_hours
    return 1, None


def _rest_day(v: str) -> int:
    v = (v or "").strip().lower()
    for i, d in enumerate(DAYS):
        if v and d.startswith(v[:3]):
            return i
    return 0


# ── the plan ──────────────────────────────────────────────────────────────────

def _phases(n: int, taper: int) -> list[str]:
    """Phase per week. Too-soon races (< 4 weeks) get 'race prep' then taper."""
    taper = min(taper, max(1, n - 1)) if n > 1 else 1
    m = n - taper
    if n < MIN_WEEKS:
        return ["race prep"] * m + ["taper"] * taper
    peak = max(1, min(4, round(m * 0.2)))
    build = max(1, min(12, round(m * 0.4)))
    base = max(0, m - peak - build)
    return ["base"] * base + ["build"] * build + ["peak"] * peak + ["taper"] * taper


def _volumes(race: dict, phases: list[str], adjust: dict) -> list[dict]:
    """Target minutes per week: ramp to peak, recovery every 4th week, +10 % cap, taper."""
    start, peak = race["start_hours"] * 60, race["peak_hours"] * 60
    pre = [p for p in phases if p != "taper"]
    ramp = max(1, sum(1 for p in pre if p in ("base", "build")))
    last = start / MAX_RISE      # so week 1 may be at "start"
    out = []
    prev_reduced = False
    taper_i = 0
    for i, ph in enumerate(phases):
        adj = adjust.get(str(i + 1)) or {}
        factor = float(adj.get("factor") or 1.0)
        recovery = False
        if ph == "taper":
            steps = _TAPER.get(sum(1 for p in phases if p == "taper"), _TAPER[2])
            target = last * steps[min(taper_i, len(steps) - 1)]
            taper_i += 1
        elif ph == "race prep":
            target = start
        else:
            recovery = (i + 1) % 4 == 0 and not prev_reduced
            if recovery:
                target = last * RECOVERY
            else:
                want = peak if ph == "peak" else start + (peak - start) * min(1.0, i / ramp)
                target = min(want, last * MAX_RISE)
        actual = target * factor
        if not recovery and ph != "taper":
            last = target if factor >= 1 else actual
        elif factor < 1 and ph != "taper":
            last = min(last, actual / RECOVERY)
        out.append({"phase": ph, "recovery": recovery, "target": round(target), "minutes_goal": round(actual),
                    "reduced": factor if factor < 1 else None, "reason": adj.get("reason", "")})
        prev_reduced = factor < 1
    return out


def _sessions(race: dict, wk: dict, monday: dt.date, race_day: dt.date) -> list[dict]:
    cfg = TYPES[race["type"]]
    tmpl = _TRI if cfg["tri"] else _RUN
    phase = "build" if wk["phase"] == "race prep" else wk["phase"]
    total = wk["minutes_goal"]
    low = total < (360 if cfg["tri"] else 180)
    days = {d: [s for s in tmpl.get(d, []) if not (low and s[3])] for d in range(7)}
    rest = race.get("rest_day", 0)
    if rest:
        days[0], days[rest] = days[rest], days[0]
    if phase == "base" or wk["recovery"] and phase != "peak":
        for d in days:   # no brick in base / recovery weeks
            days[d] = [s for s in days[d] if s[0] != "brick"]
    shares = {"swim": 0.2, "bike": 0.5, "run": 0.3} if cfg["tri"] else {"run": 1.0}
    brick_run = 15 if phase in ("build", "base") else 20 if phase == "peak" else 10
    flat = [(d, s) for d in range(7) for s in days[d]]
    has_brick = any(s[0] == "brick" for _, s in flat)
    budget = {k: total * v for k, v in shares.items()}
    if has_brick:
        budget["run"] -= brick_run
    weights = {k: sum(s[2] for _, s in flat if s[0] == k) + (0.9 if has_brick and k == "bike" else 0)
               for k in shares}
    out = []
    for d, (sport, kind, w, _opt) in flat:
        day = monday + dt.timedelta(days=d)
        if sport == "brick":
            bike = max(30, _r5(budget["bike"] * 0.9 / max(weights["bike"], 0.1)))
            out.append({"day": day.isoformat(), "sport": "brick", "kind": "brick", "bike": bike, "run": brick_run,
                        "minutes": bike + brick_run,
                        "purpose": f"brick: {bike} min bike + {brick_run} min run off the bike"
                                   + (" at race pace" if phase == "peak" else "")})
            continue
        mins = budget[sport] * w / max(weights[sport], 0.1)
        if kind == "long":
            mins = min(mins, cfg["ride_cap"] if sport == "bike" else cfg["run_cap"])
        mins = max(25 if sport == "swim" else 20, _r5(mins))
        if wk["recovery"] and (sport, kind) in _EASY:
            purpose = _EASY[(sport, kind)]
        else:
            p = _PURPOSE[(sport, kind)]
            purpose = p.get(phase) or p.get("*") or p.get("base")
        out.append({"day": day.isoformat(), "sport": sport, "kind": kind, "minutes": mins, "purpose": purpose})
    # race week: nothing hard in the last two days, the race itself, rest after
    if monday <= race_day <= monday + dt.timedelta(days=6):
        eve = (race_day - dt.timedelta(days=1)).isoformat()
        out = [s for s in out if s["day"] < eve]
        if race_day > monday:
            out.append({"day": eve, "sport": "run", "kind": "shakeout", "minutes": 20,
                        "purpose": "pre-race: 10 min easy spin or jog with 3 strides, pack your race bag"})
        out.append({"day": race_day.isoformat(), "sport": "race", "kind": "race", "minutes": 0,
                    "purpose": f"RACE DAY — {race.get('name') or cfg['label']}: {cfg['race']}"})
    return sorted(out, key=lambda s: s["day"])


def build(data: dict) -> list[dict]:
    """All weeks of the plan, recomputed from the stored race and adjustments."""
    race = data.get("race") or {}
    if not race.get("date"):
        return []
    start, race_day = _date(race["start"]), _date(race["date"])
    n = (_monday(race_day) - start).days // 7 + 1
    phases = _phases(max(1, n), TYPES[race["type"]]["taper"])
    weeks = _volumes(race, phases, data.get("adjust") or {})
    for i, wk in enumerate(weeks):
        monday = start + dt.timedelta(days=7 * i)
        wk["n"], wk["of"], wk["start"] = i + 1, len(weeks), monday.isoformat()
        wk["sessions"] = _sessions(race, wk, monday, race_day)
        wk["minutes"] = sum(s["minutes"] for s in wk["sessions"])
    return weeks


def _week_for(weeks: list[dict], day: dt.date) -> dict | None:
    for wk in weeks:
        if _date(wk["start"]) <= day <= _date(wk["start"]) + dt.timedelta(days=6):
            return wk
    return None


def _session_line(s: dict, with_day: bool = True) -> str:
    d = _date(s["day"])
    head = d.strftime("%a %d %b") + "  " if with_day else ""
    if s["sport"] == "race":
        return head + s["purpose"]
    if s["sport"] == "brick":
        return head + s["purpose"]
    return head + f"{s['sport']} {_fmt_min(s['minutes'])} — {s['purpose']}"


def today_sessions(weeks: list[dict], day: dt.date) -> list[dict] | None:
    wk = _week_for(weeks, day)
    if wk is None:
        return None
    return [s for s in wk["sessions"] if s["day"] == day.isoformat()]


def planned_by_sport(wk: dict, upto: dt.date | None = None) -> dict:
    out = {"swim": 0, "bike": 0, "run": 0}
    for s in wk["sessions"]:
        if upto and s["day"] > upto.isoformat():
            continue
        if s["sport"] == "brick":
            out["bike"] += s["bike"]
            out["run"] += s["run"]
        elif s["sport"] in out:
            out[s["sport"]] += s["minutes"]
    return out


def sessions_by_sport(wk: dict) -> dict:
    out: dict[str, int] = {}
    for s in wk["sessions"]:
        if s["sport"] in ("swim", "bike", "run", "brick") and s.get("kind") != "shakeout":
            out[s["sport"]] = out.get(s["sport"], 0) + 1
    return out


def progress(wk: dict, today: dt.date) -> tuple[dict, list[str], bool]:
    """(numbers, lines, behind) — planned vs done this week from the practice log."""
    from plugins import practice_log
    log = store.load(practice_log.FILE, practice_log.EMPTY)
    done = practice_log.week_summary(log, today=today)
    got = {k: int(done.get(k, {}).get("minutes", 0)) for k in ("swim", "bike", "run")}
    brick = int(done.get("brick", {}).get("minutes", 0))
    if brick:
        got["bike"] += round(brick * 0.75)
        got["run"] += brick - round(brick * 0.75)
    plan_to_date = planned_by_sport(wk, today)
    plan_week = planned_by_sport(wk)
    lines, short = [], []
    for k in ("swim", "bike", "run"):
        if not plan_week[k] and not got[k]:
            continue
        n = done.get(k, {}).get("sessions", 0)
        lines.append(f"{k}: {_fmt_min(got[k])} done of {_fmt_min(plan_week[k])} planned "
                     f"({_fmt_min(plan_to_date[k])} due by today, {n} session{'s' if n != 1 else ''} logged)")
        if plan_to_date[k] and got[k] < 0.7 * plan_to_date[k]:
            short.append(k)
    due, did = sum(plan_to_date.values()), sum(got.values())
    behind = bool(due) and did < 0.8 * due
    nums = {"done_min": did, "due_by_today_min": due, "week_planned_min": sum(plan_week.values()),
            "behind_in": ",".join(short) or "none"}
    return nums, lines, behind


# ── storage / actions ─────────────────────────────────────────────────────────

def set_race(name: str, date: str, rtype: str = "", fitness: str = "", recent_hours=0,
             hours_per_week=0, rest_day: str = "", today: dt.date | None = None) -> dict:
    today = today or _today()
    d = _date(date)
    if not d:
        raise ValueError("race date must be YYYY-MM-DD")
    if d < today:
        raise ValueError(f"{d.isoformat()} is in the past")
    kind = rtype if rtype in TYPES else race_type(rtype or name)
    cfg = TYPES[kind]
    lvl, recent = _level(fitness, _num(recent_hours))
    avail = _num(hours_per_week)
    start = recent if recent else cfg["start"][lvl]
    peak = max(cfg["peak"][lvl], min(start * 1.5, cfg["peak"][2] * 1.2)) if recent else cfg["peak"][lvl]
    if avail > 0:
        avail = max(2.0, avail)
        start, peak = min(start, avail), min(peak, avail)
    peak = max(peak, start)
    race = {"name": (name or "").strip()[:80] or cfg["label"], "date": d.isoformat(), "type": kind,
            "level": _LEVELS[lvl], "recent_hours": recent or 0, "hours_per_week": avail or 0,
            "start_hours": round(start, 2), "peak_hours": round(peak, 2),
            "rest_day": _rest_day(rest_day), "start": _monday(today).isoformat(), "set_on": today.isoformat()}
    with store.lock():
        data = store.load(FILE, EMPTY)
        data["race"], data["adjust"] = race, {}
        store.save(FILE, data)
    return data


def _goal_to_life_profile(race: dict) -> str:
    try:
        from plugins import life_profile
        area = life_profile.resolve("Fitness & Training", create=False)
        if not area:
            return "no Fitness & Training area"
        label = TYPES[race["type"]]["label"]
        what = race["name"] if label.lower() in race["name"].lower() else f"{race['name']} ({label})"
        life_profile.remember(area, f"Finish {what}",
                              kind="goal", target_date=race["date"])
        return area
    except Exception as e:
        print(f"[race_plan] life profile: {e}")
        return "skipped"


def adjust(reason: str, week: int = 0, days_off=0, today: dt.date | None = None) -> tuple[dict, int, float]:
    today = today or _today()
    with store.lock():
        data = store.load(FILE, EMPTY)
        weeks = build(data)
        if not weeks:
            raise ValueError("no race plan yet")
        wk = weeks[week - 1] if 1 <= week <= len(weeks) else _week_for(weeks, today)
        if wk is None:
            raise ValueError("that week is not in the plan")
        r = (reason or "").lower()
        off = int(_num(days_off))
        if off > 0:
            factor = max(0.3, 1 - off / 6)
        elif re.search(r"sick|ill|flu|cold|injur|covid|fever", r):
            factor = 0.5
        elif re.search(r"miss|skip|couldn.?t|didn.?t", r):
            factor = 0.8
        elif re.search(r"busy|travel|work|exam", r):
            factor = 0.7
        else:
            factor = 0.75
        prev = (data["adjust"].get(str(wk["n"])) or {}).get("factor", 1.0)
        factor = round(min(factor, prev * factor) if prev < 1 and off == 0 else factor, 2)
        data["adjust"][str(wk["n"])] = {"factor": factor, "reason": (reason or "").strip()[:120] or "reduced",
                                        "on": today.isoformat()}
        store.save(FILE, data)
    return data, wk["n"], factor


def apply_targets(today: dt.date | None = None) -> dict:
    """Set the practice log's weekly session targets (swim/bike/run/brick) from this week's plan."""
    from plugins import practice_log
    today = today or _today()
    weeks = build(store.load(FILE, EMPTY))
    if not weeks:
        raise ValueError("no race plan yet")
    wk = _week_for(weeks, today) or weeks[0]
    # a recovery or reduced week undercounts — use the next normal week when there is one
    i = wk["n"] - 1
    while i < len(weeks) - 1 and (weeks[i]["recovery"] or weeks[i]["reduced"]) and weeks[i]["phase"] != "taper":
        i += 1
    counts = sessions_by_sport(weeks[i])
    with store.lock():
        log = store.load(practice_log.FILE, practice_log.EMPTY)
        for sport in ("swim", "bike", "run", "brick"):
            if counts.get(sport):
                log["targets"][sport] = {"per_week": counts[sport]}
            else:
                log["targets"].pop(sport, None) if sport == "brick" else None
        store.save(practice_log.FILE, log)
    return counts


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """At most one line: today's session or rest day, plus a countdown in the final 3 weeks."""
    try:
        today = today or _today()
        data = store.load(FILE, EMPTY)
        weeks = build(data)
        if not weeks:
            return []
        race_day = _date(data["race"]["date"])
        left = (race_day - today).days
        if left < 0:
            return []
        if left == 0:
            return [f"Race day — {data['race']['name']}. Good luck."]
        todays = today_sessions(weeks, today)
        if todays is None:
            return []
        what = " + ".join(_session_line(s, with_day=False) for s in todays) if todays else "rest day"
        line = f"Training today: {what}"
        if left <= 21:
            line += f" · {left} day{'s' if left != 1 else ''} to {data['race']['name']}"
        return [line[:220]]
    except Exception as e:
        print(f"[race_plan] briefing: {e}")
        return []


def _week_text(data: dict, wk: dict, today: dt.date) -> str:
    race = data["race"]
    head = f"{wk['phase'].upper()}" + (" · recovery week" if wk["recovery"] else "") + \
        (f" · reduced to {round(wk['reduced'] * 100)} % ({wk['reason']})" if wk["reduced"] else "")
    lines = [head, f"Planned: {_fmt_min(wk['minutes'])} · race {race['name']} on {race['date']} "
                   f"({(_date(race['date']) - today).days} days)", ""]
    monday = _date(wk["start"])
    for d in range(7):
        day = monday + dt.timedelta(days=d)
        todays = [s for s in wk["sessions"] if s["day"] == day.isoformat()]
        mark = "▶ " if day == today else "  "
        if not todays:
            lines.append(mark + day.strftime("%a %d %b") + "  rest")
        for j, s in enumerate(todays):
            line = _session_line(s)
            lines.append((mark if j == 0 else "  ") + (line if j == 0 else " " * 12 + line[12:]))
    return "\n".join(lines)


PLUGIN = {
    "name": "race_plan",
    "description": (
        "Periodised training plan for a race — IRONMAN 70.3 (default), olympic triathlon, marathon, half "
        "marathon or 10k. Use when the user sets a race ('my 70.3 is on 13 June, I can train 10 hours a "
        "week'), asks for today's workout, this week's plan, the whole plan, how far it is to the race, or "
        "whether they are on track this week (planned vs what the practice log holds), says they were sick, "
        "busy or missed a session (action=adjust), or agrees to set the plan's weekly sessions as practice "
        "targets (action=apply_targets — only after the user says yes). To LOG a finished session use "
        "practice_log, not this tool."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "set | today | week | overview | countdown | progress | adjust | "
                                      "apply_targets | clear"},
            "name": {"type": "STRING", "description": "For set: race name, e.g. 'IRONMAN 70.3 Goa'"},
            "race_date": {"type": "STRING", "description": "For set: race date YYYY-MM-DD"},
            "race_type": {"type": "STRING", "description": "For set: 70.3 | olympic | marathon | half marathon | 10k"},
            "fitness": {"type": "STRING", "description": "For set: beginner | intermediate | advanced"},
            "recent_hours": {"type": "NUMBER", "description": "For set: hours a week trained recently"},
            "hours_per_week": {"type": "NUMBER", "description": "For set: most hours a week available to train"},
            "rest_day": {"type": "STRING", "description": "For set: preferred rest day, e.g. monday"},
            "date": {"type": "STRING", "description": "For today/week: YYYY-MM-DD when not today"},
            "reason": {"type": "STRING", "description": "For adjust: 'sick', 'missed the long ride', 'busy week'…"},
            "days_off": {"type": "INTEGER", "description": "For adjust: days that can't be trained this week"},
            "week": {"type": "INTEGER", "description": "For adjust: plan week number when not this week"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "today").lower().strip()
    try:
        today = _today()
        if action == "set":
            if not p.get("race_date"):
                return outcome.ask("set race", "What is the race date?")
            try:
                data = set_race(p.get("name", ""), p.get("race_date", ""), str(p.get("race_type") or ""),
                                str(p.get("fitness") or ""), p.get("recent_hours") or 0,
                                p.get("hours_per_week") or 0, str(p.get("rest_day") or ""), today)
            except ValueError as e:
                return outcome.failed("set race", str(e))
            race, weeks = data["race"], build(data)
            area = _goal_to_life_profile(race)
            phases = {}
            for wk in weeks:
                phases[wk["phase"]] = phases.get(wk["phase"], 0) + 1
            peak = max(wk["minutes"] for wk in weeks)
            facts = dict(race=race["name"], date=race["date"], weeks=len(weeks),
                         phases=", ".join(f"{k} {v} wk" for k, v in phases.items()),
                         start_hours=race["start_hours"], peak_week=_fmt_min(peak), rest_day=DAYS[race["rest_day"]],
                         life_profile_goal=area,
                         offer="ask whether to set the plan's weekly swim/bike/run sessions as practice log targets")
            if len(weeks) < MIN_WEEKS:
                facts["warning"] = "under 4 weeks to go: no time to build fitness, this plan only keeps you sharp and tapers"
            store.show(player, f"TRAINING · WEEK 1/{len(weeks)}", _week_text(data, weeks[0], today))
            return outcome.done("race plan built", **facts)

        data = store.load(FILE, EMPTY)
        if action == "clear":
            with store.lock():
                data = store.load(FILE, EMPTY)
                had = data["race"].get("name")
                data["race"], data["adjust"] = {}, {}
                store.save(FILE, data)
            return outcome.done("race plan cleared", race=had or "none")

        weeks = build(data)
        if not weeks:
            return outcome.ask("race plan", "There's no race set yet. Which race, on what date, and how many "
                                            "hours a week can you train?")
        race = data["race"]
        race_day = _date(race["date"])
        left = (race_day - today).days

        if action == "apply_targets":
            counts = apply_targets(today)
            return outcome.done("practice targets set", **{k: f"{v} a week" for k, v in counts.items()})

        if action == "adjust":
            data, n, factor = adjust(str(p.get("reason") or ""), int(_num(p.get("week"))), p.get("days_off") or 0,
                                     today)
            weeks = build(data)
            wk = weeks[n - 1]
            nxt = weeks[n] if n < len(weeks) else None
            store.show(player, f"TRAINING · WEEK {n}/{len(weeks)}", _week_text(data, wk, today))
            return outcome.done("plan adjusted", week=n, reduced_to=f"{round(factor * 100)} %",
                                week_now=_fmt_min(wk["minutes"]),
                                next_week=_fmt_min(nxt["minutes"]) if nxt else "race",
                                rule="following weeks rise at most 10 % a week from here")

        if left < 0:
            return outcome.done("race plan", race=race["name"], status=f"race was {-left} days ago",
                                hint="set a new race to start a new plan")

        if action == "countdown":
            wk = _week_for(weeks, today)
            return outcome.done("race countdown", race=race["name"], date=race["date"], days=left,
                                weeks=round(left / 7, 1), week=f"{wk['n']}/{wk['of']}" if wk else "-",
                                phase=wk["phase"] if wk else "-")

        if action == "overview":
            lines = [f"{race['name']} — {race['date']} ({TYPES[race['type']]['race']})", ""]
            for wk in weeks:
                tag = " recovery" if wk["recovery"] else ""
                tag += f" reduced {round(wk['reduced'] * 100)} %" if wk["reduced"] else ""
                lines.append(f"Wk {wk['n']:>2}  {_date(wk['start']).strftime('%d %b')}  "
                             f"{wk['phase']:<9} {_fmt_min(wk['minutes']):>8}{tag}")
            store.show(player, f"TRAINING PLAN · {len(weeks)} WEEKS", "\n".join(lines))
            return outcome.done("race plan overview", weeks=len(weeks), race=race["name"], days_left=left,
                                peak_week=_fmt_min(max(w["minutes"] for w in weeks)))

        day = _date(p.get("date")) or today
        wk = _week_for(weeks, day)
        if wk is None:
            return outcome.failed("training plan", f"{day.isoformat()} is outside the plan "
                                                   f"({weeks[0]['start']} to {race['date']})")
        title = f"TRAINING · WEEK {wk['n']}/{wk['of']}"

        if action == "progress":
            if day != today:
                day = today
                wk = _week_for(weeks, today) or wk
            nums, lines, behind = progress(wk, today)
            store.show(player, title, _week_text(data, wk, today) + "\n\nPlanned vs done\n" +
                       ("\n".join(lines) or "nothing planned or logged yet"))
            return outcome.done("training progress", behind=("yes" if behind else "no"), **nums)

        if action == "week":
            store.show(player, title, _week_text(data, wk, day))
            return outcome.done("this week's training", week=f"{wk['n']}/{wk['of']}", phase=wk["phase"],
                                recovery=("yes" if wk["recovery"] else "no"), planned=_fmt_min(wk["minutes"]),
                                sessions="; ".join(_session_line(s) for s in wk["sessions"]))

        # today (default)
        todays = today_sessions(weeks, day) or []
        what = " + ".join(_session_line(s, with_day=False) for s in todays) if todays else "rest day"
        store.show(player, title, _week_text(data, wk, day))
        facts = dict(date=day.isoformat(), workout=what, phase=wk["phase"], week=f"{wk['n']}/{wk['of']}")
        if left <= 21:
            facts["days_to_race"] = left
        return outcome.done("today's workout", **facts)
    except Exception as e:
        return outcome.failed(f"race plan {action}", str(e))
