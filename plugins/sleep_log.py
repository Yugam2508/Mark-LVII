"""
plugins/sleep_log.py — how much you sleep, how regular it is, and a nudge to
wind down on time.

    "I slept from 11:30 to 7"                     action=log bed=23:30 wake=07:00
    "Slept badly, about 5 hours"                  action=log hours=5 quality=2
    "Went to bed at 1, up at 8:15, felt great"    action=log bed=01:00 wake=08:15 quality=5
    "How's my sleep?" / "sleep this week"         action=report days=7
    "I want 8 hours, in bed by 11"                action=goal hours=8 bedtime=23:00
    "Stop the bedtime reminder"                   action=goal bedtime=none

The report shows the average, sleep debt against your goal (the hours you
are short over the period), how regular bedtime is (the spread in minutes —
irregular bedtimes hurt more than one short night), and, when the practice log
has sessions on the same days, whether you train longer after a good night.

With a bedtime goal, Jarvis says "time to wind down" 30 minutes before it, at
most once a night, on whichever PC is on (which nights already got the
reminder is kept per computer in memory/sleep_reminder.json).

Kept in "JARVIS Life/Sleep.json" beside the life profile. The night is filed
under the date you woke up. The morning briefing mentions last night when it
was short, or the debt when it has built up over the week.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics
import threading
import time

from core import addons, outcome
from plugins import _life_store as store

FILE = "Sleep.json"
EMPTY = {"nights": {}, "goal_hours": 8.0, "bedtime": ""}
WIND_DOWN = dt.timedelta(minutes=30)
WINDOW = dt.timedelta(minutes=45)       # reminder missed by more than this (PC asleep) is skipped


def _today() -> dt.date:
    return dt.date.today()


def parse_clock(text) -> dt.time | None:
    """'23:30', '11:30 pm', '7', '7am', '1' → time. Bare hours 7-11 without am/pm are read as given;
    use parse_bed for a bedtime, which treats 9-11 as pm."""
    s = str(text or "").strip().lower().replace(".", ":")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap and ap.startswith("p") and h < 12:
        h += 12
    if ap and ap.startswith("a") and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return dt.time(h, mi)


def parse_bed(text) -> dt.time | None:
    t = parse_clock(text)
    if t and not re.search(r"[ap]", str(text).lower()) and 7 <= t.hour <= 11:
        t = dt.time(t.hour + 12, t.minute)  # "in bed by 11" means 23:00
    return t


def duration(bed: dt.time, wake: dt.time) -> float:
    b = bed.hour * 60 + bed.minute
    w = wake.hour * 60 + wake.minute
    mins = (w - b) % (24 * 60)
    return round(mins / 60, 2)


def _bed_minutes(t: str) -> int:
    """Minutes relative to midnight, so 23:30 → -30 and 01:00 → 60 (for the spread)."""
    h, m = map(int, t.split(":"))
    v = h * 60 + m
    return v - 1440 if v >= 12 * 60 else v


def stats(data: dict, days: int, today: dt.date | None = None) -> dict:
    today = today or _today()
    start = today - dt.timedelta(days=days - 1)
    nights = {d: n for d, n in data["nights"].items() if start.isoformat() <= d <= today.isoformat()}
    if not nights:
        return {"n": 0}
    hours = [n["hours"] for n in nights.values()]
    goal = float(data.get("goal_hours") or 8)
    beds = [_bed_minutes(n["bed"]) for n in nights.values() if n.get("bed")]
    q = [n["quality"] for n in nights.values() if n.get("quality")]
    return {
        "n": len(nights), "avg": round(sum(hours) / len(hours), 1), "min": min(hours), "max": max(hours),
        "debt": round(sum(max(0, goal - h) for h in hours), 1), "goal": goal,
        "spread": round(statistics.pstdev(beds)) if len(beds) >= 3 else None,
        "quality": round(sum(q) / len(q), 1) if q else None,
    }


def training_link(data: dict, days: int = 60, today: dt.date | None = None) -> str:
    """Average practice minutes on days after >= goal sleep vs after short sleep (needs 4+ of each)."""
    today = today or _today()
    try:
        sessions = store.load("Practice Log.json", {"sessions": []})["sessions"]
    except Exception:
        return ""
    per_day: dict[str, int] = {}
    for s in sessions:
        per_day[s["date"]] = per_day.get(s["date"], 0) + int(s.get("minutes") or 0)
    goal = float(data.get("goal_hours") or 8)
    good, short = [], []
    start = (today - dt.timedelta(days=days)).isoformat()
    for d, n in data["nights"].items():
        if d < start:
            continue
        (good if n["hours"] >= goal - 0.5 else short).append(per_day.get(d, 0))
    if len(good) < 4 or len(short) < 4:
        return ""
    g, s = sum(good) / len(good), sum(short) / len(short)
    if abs(g - s) < 10:
        return ""
    return (f"After a full night you train about {round(g)} minutes, after a short one about {round(s)}.")


def report_text(data: dict, days: int) -> str:
    st = stats(data, days)
    if not st["n"]:
        return ""
    lines = [f"Last {days} days: {st['n']} nights logged, average {st['avg']} h (goal {st['goal']:g} h), "
             f"shortest {st['min']} h."]
    if st["debt"] >= 1:
        lines.append(f"Sleep debt: {st['debt']} h short over the period.")
    if st["spread"] is not None:
        verdict = "regular" if st["spread"] <= 30 else ("a bit irregular" if st["spread"] <= 60 else "irregular")
        lines.append(f"Bedtime varies by about {st['spread']} min ({verdict}).")
    if st["quality"]:
        lines.append(f"Average quality {st['quality']}/5.")
    link = training_link(data)
    if link:
        lines.append(link)
    return "\n".join(lines)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or _today()
    try:
        data = store.load(FILE, EMPTY)
        goal = float(data.get("goal_hours") or 8)
        last = data["nights"].get(today.isoformat())
        if last and last["hours"] < goal - 1.5:
            return [f"You slept {last['hours']:g} h last night; go easy and aim for an early night."]
        st = stats(data, 7, today)
        if st["n"] >= 4 and st["debt"] >= 5:
            return [f"Sleep debt this week: {st['debt']:g} h. An earlier bedtime would help."]
    except Exception:
        return []
    return []


# ── bedtime reminder ────────────────────────────────────────────────────────
def _fired_path():
    from memory.memory_manager import get_base_dir
    d = get_base_dir() / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d / "sleep_reminder.json"


def reminder_due(bedtime: str, last_fired: str, now: dt.datetime) -> bool:
    t = parse_clock(bedtime)
    if not t:
        return False
    for day_offset in (0, 1):  # a bedtime after midnight belongs to the evening before
        bed = dt.datetime.combine(now.date() + dt.timedelta(days=day_offset), t)
        at = bed - WIND_DOWN
        night = (bed - dt.timedelta(hours=12)).date().isoformat()
        if at <= now <= at + WINDOW and last_fired != night:
            return True
    return False


def _tick(now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now()
    data = store.load(FILE, EMPTY)
    if not data.get("bedtime"):
        return False
    p = _fired_path()
    try:
        last = json.loads(p.read_text(encoding="utf-8")).get("night", "")
    except Exception:
        last = ""
    if not reminder_due(data["bedtime"], last, now):
        return False
    t = parse_clock(data["bedtime"])
    bed = dt.datetime.combine(now.date(), t)
    if bed < now:
        bed += dt.timedelta(days=1)
    p.write_text(json.dumps({"night": (bed - dt.timedelta(hours=12)).date().isoformat()}), encoding="utf-8")
    addons.notify("Wind down", f"Bedtime goal {data['bedtime']} in 30 minutes.",
                  f"[SYSTEM] Bedtime reminder: the user's bedtime goal is {data['bedtime']}, 30 minutes from now. "
                  "Suggest winding down (screens off, lights low) in one short, friendly sentence.")
    return True


def _loop() -> None:
    time.sleep(45)
    while True:
        try:
            _tick()
        except Exception as e:
            print(f"[sleep_log] {e}")
        time.sleep(60)


PLUGIN = {
    "name": "sleep_log",
    "description": (
        "Sleep log and bedtime reminder. Use when the user says when they slept or woke, how long or how well "
        "they slept ('slept 11:30 to 7', 'only 5 hours', 'slept badly'), asks how their sleep has been, their "
        "sleep debt or how regular their bedtime is, or sets a sleep goal or bedtime reminder. Actions: log "
        "(bed, wake, hours, quality 1-5, date = the morning woken up, default today), report (days), goal "
        "(hours, bedtime HH:MM or 'none')."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "log | report | goal"},
            "bed": {"type": "STRING", "description": "log: bedtime, e.g. 23:30 or 1am"},
            "wake": {"type": "STRING", "description": "log: wake time, e.g. 07:00"},
            "hours": {"type": "NUMBER", "description": "log: hours slept when no times are given; goal: target hours"},
            "quality": {"type": "INTEGER", "description": "log: 1 (awful) to 5 (great)"},
            "date": {"type": "STRING", "description": "log: the morning woken up, YYYY-MM-DD or 'yesterday'"},
            "days": {"type": "INTEGER", "description": "report: how many days back (default 7)"},
            "bedtime": {"type": "STRING", "description": "goal: bedtime for the wind-down reminder, or 'none'"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "log").strip().lower()
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)

            if action == "log":
                ds = str(p.get("date") or "").strip().lower()
                day = _today() - dt.timedelta(days=1) if ds == "yesterday" else None
                if day is None:
                    try:
                        day = dt.date.fromisoformat(ds[:10]) if ds else _today()
                    except ValueError:
                        return outcome.ask("log sleep", "Which morning was that?")
                bed, wake = parse_bed(p.get("bed")), parse_clock(p.get("wake"))
                if p.get("bed") and not bed or p.get("wake") and not wake:
                    return outcome.ask("log sleep", "I didn't catch the times. When did you go to bed and wake up?")
                night: dict = {}
                if bed and wake:
                    night.update(bed=bed.strftime("%H:%M"), wake=wake.strftime("%H:%M"), hours=duration(bed, wake))
                elif p.get("hours"):
                    night["hours"] = round(float(p["hours"]), 2)
                    if bed:
                        night["bed"] = bed.strftime("%H:%M")
                else:
                    return outcome.ask("log sleep", "When did you go to bed and wake up, or roughly how many hours?")
                if not 0 < night["hours"] <= 16:
                    return outcome.ask("log sleep", f"That's {night['hours']} hours. Did I get the times right?")
                q = p.get("quality")
                if q not in (None, ""):
                    night["quality"] = max(1, min(5, int(q)))
                data["nights"][day.isoformat()] = night
                store.save(FILE, data)
                st = stats(data, 7)
                return outcome.done("logged sleep", night=day.isoformat(), hours=night["hours"],
                                    week_average=st.get("avg"), week_debt=st.get("debt"))

            if action == "goal":
                if p.get("hours"):
                    data["goal_hours"] = max(4.0, min(12.0, float(p["hours"])))
                if p.get("bedtime") not in (None, ""):
                    b = str(p["bedtime"]).strip().lower()
                    if b in ("none", "off", "no", "stop"):
                        data["bedtime"] = ""
                    else:
                        t = parse_bed(b)
                        if not t:
                            return outcome.ask("sleep goal", "What time do you want to be in bed?")
                        data["bedtime"] = t.strftime("%H:%M")
                store.save(FILE, data)
                return outcome.done("sleep goal set", hours=data["goal_hours"],
                                    bedtime=data["bedtime"] or "no reminder",
                                    reminder="30 minutes before" if data["bedtime"] else None)

            if action == "report":
                days = max(3, min(90, int(p.get("days") or 7)))
                text = report_text(data, days)
                if not text:
                    return outcome.done("sleep report", nights=0, tip="say 'I slept from 11:30 to 7' each morning")
                store.show(player, "SLEEP", text)
                return outcome.done("sleep report", report=text)

        return outcome.failed(action, "unknown action", actions="log report goal")
    except Exception as e:
        return outcome.failed(action or "sleep", f"{type(e).__name__}: {e}")


threading.Thread(target=_loop, daemon=True, name="sleep-reminder").start()
