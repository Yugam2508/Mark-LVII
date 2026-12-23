"""
plugins/sitrep.py — "Status report." / "Sitrep." / "Anything I should know?"

FRIDAY's answer to "what am I walking into": not the whole day (that is my_day and the
morning briefing) but what matters in the next few hours, ranked. Every source runs
in parallel with a short deadline and is skipped quietly when it is not set up or too
slow, so a sitrep always comes back in a few seconds:

    leave-by       when to leave for the next event with a place (travel_advisor)
    weather        now, and when rain comes in the next hours
    calendar       the next event today
    deadlines      tracked deadlines in the next 72 hours (deadline_radar)
    missions       active missions and what is next (mission_control)
    errands        due today or overdue (errands)
    inbox          important unread mail (Gmail, when connected)
    while away     notices that came in as cards while you were busy or away
    systems        CPU, memory, system drive, battery

Each item gets a level: 3 act now, 2 soon, 1 for information. The overall
condition is GREEN, AMBER or RED from the highest level. The full board goes on
screen; the assistant says the top three in a couple of sentences.

snapshot() returns the same data as a dict for the holographic dashboard (/holo).
"""
from __future__ import annotations

import datetime as dt
import threading
import time

from core import outcome

NAMESPACE = "sitrep"


# ── Sources: each returns [(level, category, text)] ───────────────────────────

def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def src_leave() -> list[tuple[int, str, str]]:
    from plugins import travel_advisor
    p = travel_advisor.next_leave(hours=6)
    if not p:
        return []
    # The travel times carry a time zone and _now() doesn't; subtracting the two raises.
    mins = int((p["leave_at"].timestamp() - _now().timestamp()) // 60)
    when = "now" if mins <= 0 else f"in {mins} min" if mins < 90 else f"at {p['leave_at']:%H:%M}"
    lvl = 3 if mins <= 15 else 2 if mins <= 60 else 1
    rain = f" · {p['rain']}" if p.get("rain") else ""
    return [(lvl, "TRAVEL", f"Leave {when} for {p['title']} ({p.get('label') or p['mode']}){rain}")]


def src_weather() -> list[tuple[int, str, str]]:
    from core import weather
    city = weather.home_city()
    if not city:
        return []
    g = weather.geocode(city)
    d = weather.forecast(g["lat"], g["lon"])
    cur = d.get("current") or {}
    out = [(1, "WEATHER", f"{g['name']}: {weather.words(cur.get('weather_code'))}, "
            f"{round(cur.get('temperature_2m', 0))}°C")]
    rw = weather.rain_window(d, hours=6)
    if rw:
        out.append((2, "WEATHER", rw[:1].upper() + rw[1:]))
    return out


def src_calendar() -> list[tuple[int, str, str]]:
    from plugins import daily_briefing
    now = _now()
    for line in daily_briefing.calendar_today():
        hhmm = line[:5]
        if hhmm[:2].isdigit() and hhmm[2:3] == ":":
            start = now.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:5]), second=0)
            mins = (start - now).total_seconds() / 60
            if mins >= -5:
                return [(2 if mins <= 60 else 1, "CALENDAR", ("Now: " if mins <= 0 else "Next: ") + line)]
    return []


def src_deadlines() -> list[tuple[int, str, str]]:
    from plugins import deadline_radar as dr
    out = []
    now = dr._now()
    for r in dr.upcoming(days=3)[:3]:
        left = dr._due(r) - now
        h = left.total_seconds() / 3600
        if h < 0:                                   # passed: worth a line, no longer an alarm
            out.append((2, "DEADLINE", f"{r['title']} — was due {dr.left_text(left)}"))
        else:
            out.append((3 if h <= 24 else 2, "DEADLINE", f"{r['title']} — {dr.left_text(left)} left"))
    return out


def src_missions() -> list[tuple[int, str, str]]:
    from plugins import mission_control
    return [(1, "MISSION", line) for line in mission_control.mission_line()]


def src_errands() -> list[tuple[int, str, str]]:
    from plugins import errands
    return [(2 if ln.startswith("Overdue") else 1, "ERRAND", ln) for ln in errands.briefing_lines()]


def src_inbox() -> list[tuple[int, str, str]]:
    from plugins import _google_auth as gauth
    from plugins import daily_briefing
    said = gauth.trouble("calendar", "gmail")
    if said:
        return [(2, "GOOGLE", said[0])]
    try:
        n, who = daily_briefing.important_mail()
    except Exception as e:
        return [(2, "GOOGLE", str(gauth.explain(e, "gmail")))]
    if not n:
        return []
    return [(2 if n >= 3 else 1, "INBOX", f"{n} important unread" + (f" — {who[0]}" if who else ""))]


def src_missed() -> list[tuple[int, str, str]]:
    from core import addons
    missed = addons.missed()
    if not missed:
        return []
    return [(1, "MISSED", f"{len(missed)} notice{'s' if len(missed) != 1 else ''} while you were away — "
             f"latest: {missed[-1][:80]}")]


def src_systems() -> list[tuple[int, str, str]]:
    import os
    import shutil

    import psutil
    out = []
    cpu = psutil.cpu_percent(interval=0.3)
    mem = psutil.virtual_memory().percent
    root = os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
    du = shutil.disk_usage(root)
    free = du.free / du.total * 100
    lvl = 2 if cpu > 90 or mem > 92 or free < 5 else 1
    line = f"CPU {cpu:.0f}% · memory {mem:.0f}% · drive {free:.0f}% free"
    b = psutil.sensors_battery()
    if b is not None:
        line += f" · battery {b.percent:.0f}%" + (" charging" if b.power_plugged else "")
        if not b.power_plugged and b.percent < 15:
            lvl = 3
        elif not b.power_plugged and b.percent < 30:
            lvl = max(lvl, 2)
    out.append((lvl, "SYSTEMS", line))
    return out


SOURCES = {"leave": src_leave, "weather": src_weather, "calendar": src_calendar,
           "deadlines": src_deadlines, "missions": src_missions, "errands": src_errands,
           "inbox": src_inbox, "missed": src_missed, "systems": src_systems}


# ── Gather and rank ───────────────────────────────────────────────────────────

def gather(timeout: float = 6.0, sources: dict | None = None) -> list[tuple[int, str, str]]:
    """Run every source in parallel; whatever answers within `timeout` seconds."""
    sources = sources or SOURCES
    got: dict[str, list] = {}

    def one(name, fn):
        try:
            got[name] = list(fn() or [])
        except Exception as e:
            print(f"[sitrep] {name}: {type(e).__name__}: {e}")

    threads = [threading.Thread(target=one, args=(n, f), daemon=True, name=f"sitrep-{n}")
               for n, f in sources.items()]
    for t in threads:
        t.start()
    end = time.monotonic() + timeout
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    items = []
    for name in sources:                                    # stable order within a level
        items += got.get(name, [])
    return sorted(items, key=lambda x: -x[0])


def condition(items: list) -> str:
    top = max((i[0] for i in items), default=0)
    return "RED" if top >= 3 else "AMBER" if top == 2 else "GREEN"


def board(items: list, now: dt.datetime | None = None) -> str:
    now = now or _now()
    mark = {3: "▲", 2: "◆", 1: "·"}
    lines = [f"{now:%H:%M} · CONDITION {condition(items)}", ""]
    lines += [f"{mark.get(lvl, '·')} {cat:<9} {text}" for lvl, cat, text in items] or ["All quiet."]
    return "\n".join(lines)


def snapshot(timeout: float = 6.0) -> dict:
    """For the holographic dashboard: {time, condition, items: [{level, category, text}]}."""
    items = gather(timeout)
    return {"time": _now().isoformat(timespec="minutes"), "condition": condition(items),
            "items": [{"level": lvl, "category": cat, "text": text} for lvl, cat, text in items]}


# ── Tool ──────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "sitrep",
    "description": (
        "Situation report: what matters in the next few hours, ranked — when to leave, rain, the next "
        "event, deadlines within 72 h, missions, errands, important mail, notices missed while away, and "
        "PC health. Use for 'status report', 'sitrep', 'anything I should know?', 'what's the situation', "
        "'what did I miss'. For the whole day's overview use my_day; for the morning briefing use "
        "daily_briefing."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "focus": {"type": "STRING", "enum": ["all", "travel", "systems", "work"],
                      "description": "optional: only part of the report"},
        },
        "required": [],
    },
    "tier": "extra",
    "brief": "Sitrep: ranked next-few-hours picture (travel, rain, deadlines, missions, systems).",
}

FOCUS = {"travel": ("TRAVEL", "WEATHER", "CALENDAR", "ERRAND"), "systems": ("SYSTEMS",),
         "work": ("DEADLINE", "MISSION", "INBOX", "CALENDAR", "MISSED")}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        focus = str(p.get("focus") or "all").lower()
        items = gather()
        if focus in FOCUS:
            items = [i for i in items if i[1] in FOCUS[focus]]
        if player is not None:
            try:
                player.show_content("SITREP", board(items))
            except Exception:
                pass
        if not items:
            return outcome.done("sitrep", condition="GREEN", items="nothing needs attention",
                                note="say it in one dry sentence")
        top = [f"{cat.lower()}: {text}" for _lvl, cat, text in items[:4]]
        return outcome.done("sitrep", condition=condition(items), count=len(items),
                            shown_on_screen=player is not None,
                            note="Say the top items in two or three short sentences, most urgent first, "
                                 "address Yugam by name; skip GREEN information unless nothing else") + \
            "\n" + outcome.untrusted("sitrep items", "\n".join(top))
    except Exception as e:
        print(f"[sitrep] {type(e).__name__}: {e}")
        return outcome.failed("sitrep", f"internal error: {e}")
