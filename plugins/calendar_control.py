"""
plugins/calendar_control.py — read and change your Google Calendar by voice.

    "What's on my calendar today?"            action=list   range=today
    "Anything on Friday?"                     action=list   range=2026-11-27
    "When is my dentist appointment?"         action=search query=dentist
    "What's next?"                            action=next
    "Add gym tomorrow at 6pm for an hour"     action=create title=Gym start="tomorrow 18:00"
    "Delete the second one"                   action=delete event_number=2
    "When am I free tomorrow?"                action=free   range=tomorrow
    "Find me an hour this week"               action=free   range=this_week duration_minutes=60
    "Move it to Friday at 3"                  action=move   event_number=1 start="2026-12-11 15:00"
    "I'm sick today" / "clear my afternoon"   action=change range=today (from_time=12:00)
    "Push everything after 3 by an hour"      action=change range=today from_time=15:00 by_minutes=60
    "Move today's things to Thursday"         action=change range=today to_day=thursday
    "Remind me 30 minutes before"             action=create ... reminder_minutes=30

Sign-in is shared with gmail_control — see plugins/_google_auth.py.
Deleting goes through the on-screen confirmation (core/confirm.py); creating
does not, because a new event is one sentence away from being removed again.
Moving one event does not either: the old time is said back, so "move it back" undoes it.
Changing a whole stretch of the day (plugins/_change_plans.py) shows one card first.
A new or moved event that overlaps another one says so, so Jarvis can mention it.
"""
from __future__ import annotations

import datetime as dt
import re
import threading

from core import confirm, outcome
from plugins import _google_auth as gauth

PLUGIN_SETTINGS = gauth.PLUGIN_SETTINGS
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

PLUGIN = {
    "name": "calendar_control",
    "description": (
        "Reads and edits the user's Google Calendar. Use for anything about their "
        "schedule, meetings, appointments or events: what is on today/tomorrow/this "
        "week or on a date, finding an event, what is next, adding an event (with an "
        "optional reminder), moving one to a new time, deleting one, or finding free "
        "time ('when am I free tomorrow', 'find me an hour this week'). change is for a whole stretch of a day at once: 'I'm "
        "sick today', 'clear my afternoon', 'push everything after 3 by an hour', 'I'm running 30 minutes late': one card, "
        "one yes, and drafts to the other people. For timed alerts that are not calendar events use `reminder` "
        "instead. Dates and times are the user's local time."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["list", "search", "next", "create", "delete", "free", "move", "change"],
                "description": "list = events in a range; search = find by words; "
                               "next = the next upcoming event; create; delete; "
                               "free = free time slots in a range; move = change an "
                               "event's start time (keeps its length); change = many events at once",
            },
            "range": {
                "type": "STRING",
                "description": "For list/free/change: today, tomorrow, this_week, next_7_days, "
                               "or a date YYYY-MM-DD. Default today.",
            },
            "query": {
                "type": "STRING",
                "description": "For search, or for delete when no event_number: words in the event title",
            },
            "title": {"type": "STRING", "description": "For create: the event title"},
            "start": {
                "type": "STRING",
                "description": "For create/move: 'YYYY-MM-DD HH:MM' (24h), 'YYYY-MM-DD' for an "
                               "all-day event, or 'today HH:MM' / 'tomorrow HH:MM' / "
                               "'friday HH:MM' (the next one)",
            },
            "duration_minutes": {"type": "INTEGER", "description": "For create: length, default 60. "
                                 "For free: the shortest slot wanted, default 30"},
            "reminder_minutes": {"type": "INTEGER", "description": "For create: a pop-up "
                                 "reminder this many minutes before (phone and PC)"},
            "location": {"type": "STRING", "description": "For create: optional place"},
            "description": {"type": "STRING", "description": "For create: optional notes"},
            "from_time": {"type": "STRING", "description": "For change: from this time on, HH:MM (24h). Empty = whole day"},
            "until_time": {"type": "STRING", "description": "For change: up to this time, HH:MM"},
            "by_minutes": {"type": "INTEGER", "description": "For change: push by this many minutes (negative = earlier). "
                           "Empty with no to_day = clear that time and find new times"},
            "to_day": {"type": "STRING", "description": "For change: the day to move them to, e.g. thursday or YYYY-MM-DD"},
            "event_number": {
                "type": "INTEGER",
                "description": "For delete/move: the number of the event in the list you last read out",
            },
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Google Calendar: list/search/next/create/move/delete events, find free time, change a whole day at once.",
}

# The events read out last, so "delete the second one" means something.
_last: list[dict] = []
_last_lock = threading.Lock()


# ── time helpers ──────────────────────────────────────────────────────────────

def _local_now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _day_start(d: dt.date) -> dt.datetime:
    return dt.datetime.combine(d, dt.time.min).astimezone()


def _range(spec: str) -> tuple[dt.datetime, dt.datetime, str] | None:
    """(start, end, spoken label) for a list range, or None if not understood."""
    spec = (spec or "today").strip().lower().replace(" ", "_")
    today = _local_now().date()
    if spec == "today":
        return _day_start(today), _day_start(today + dt.timedelta(days=1)), "today"
    if spec == "tomorrow":
        t = today + dt.timedelta(days=1)
        return _day_start(t), _day_start(t + dt.timedelta(days=1)), "tomorrow"
    if spec in ("this_week", "week"):
        end = today + dt.timedelta(days=7 - today.weekday())  # through Sunday
        return _local_now(), _day_start(end), "this week"
    if spec in ("next_7_days", "week_ahead", "upcoming"):
        return _local_now(), _day_start(today + dt.timedelta(days=7)), "the next 7 days"
    try:
        d = dt.date.fromisoformat(spec)
    except ValueError:
        return None
    return _day_start(d), _day_start(d + dt.timedelta(days=1)), d.strftime("%A %d %B")


def _parse_start(text: str) -> tuple[dt.datetime | dt.date, bool] | None:
    """(when, all_day) from 'YYYY-MM-DD HH:MM', 'YYYY-MM-DD', 'today 18:00', ..."""
    text = re.sub(r"^(\d{4}-\d{2}-\d{2})t", r"\1 ", (text or "").strip().lower())
    text = re.sub(r"\s+", " ", text)
    today = _local_now().date()
    words = {"today": today, "tomorrow": today + dt.timedelta(days=1)}
    for i, name in enumerate(_WEEKDAYS):   # "friday" = the next Friday, a week away if today
        ahead = (i - today.weekday()) % 7 or 7
        words[name] = words[name[:3]] = today + dt.timedelta(days=ahead)
    text = re.sub(r"^(next|this|on)\s+", "", text)
    m = re.match(r"^(today|tomorrow|[a-z]{3,9}|\d{4}-\d{2}-\d{2})(?:\s+(?:at\s+)?(\d{1,2})[:.](\d{2}))?$",
                 text)
    if not m:
        return None
    day_word, hh, mm = m.groups()
    try:
        day = words.get(day_word) or dt.date.fromisoformat(day_word)
        if hh is None:
            return day, True
        return dt.datetime.combine(day, dt.time(int(hh), int(mm))).astimezone(), False
    except ValueError:
        return None


def _event_when(ev: dict) -> str:
    start = ev.get("start", {})
    if "dateTime" in start:
        t = dt.datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone()
        return t.strftime("%a %d %b %H:%M")
    if "date" in start:
        return dt.date.fromisoformat(start["date"]).strftime("%a %d %b") + " (all day)"
    return "?"


def _describe(events: list[dict]) -> str:
    lines = []
    for i, ev in enumerate(events, 1):
        line = f"{i}. {_event_when(ev)} — {ev.get('summary') or '(no title)'}"
        if ev.get("location"):
            line += f" @ {ev['location']}"
        lines.append(line)
    return "\n".join(lines)


def _remember(events: list[dict]) -> None:
    with _last_lock:
        _last[:] = [{"id": e["id"], "summary": e.get("summary", ""),
                     "when": _event_when(e)} for e in events]


def _show(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _fetch(svc, **kw) -> list[dict]:
    resp = svc.events().list(calendarId="primary", singleEvents=True,
                             orderBy="startTime", maxResults=25, **kw).execute()
    return [e for e in resp.get("items", []) if e.get("status") != "cancelled"]


def _listing(action: str, events: list[dict], label: str, player) -> str:
    _remember(events)
    if not events:
        _show(player, "CALENDAR", f"Nothing on {label}.")
        return outcome.done(action, range=label, count=0)
    text = _describe(events)
    _show(player, f"CALENDAR — {label.upper()}", text)
    # Event titles can be written by whoever invited you, so they are data.
    return outcome.done(action, range=label, count=len(events)) + "\n" + \
        outcome.untrusted("calendar", text)


# ── actions ───────────────────────────────────────────────────────────────────

def _list(svc, p, player) -> str:
    r = _range(p.get("range") or "today")
    if r is None:
        return outcome.failed("calendar_list", "range not understood; use today, tomorrow, "
                              "this_week, next_7_days or YYYY-MM-DD", range=p.get("range"))
    start, end, label = r
    events = _fetch(svc, timeMin=start.isoformat(), timeMax=end.isoformat())
    return _listing("calendar_list", events, label, player)


def _search(svc, p, player) -> str:
    q = (p.get("query") or "").strip()
    if not q:
        return outcome.ask("calendar_search", "What should I look for in the calendar?")
    now = _local_now()
    events = _fetch(svc, q=q, timeMin=(now - dt.timedelta(days=30)).isoformat(),
                    timeMax=(now + dt.timedelta(days=365)).isoformat())
    return _listing("calendar_search", events, f"'{q}'", player)


def _next(svc, p, player) -> str:
    events = _fetch(svc, timeMin=_local_now().isoformat())[:1]
    return _listing("calendar_next", events, "next", player)


def times(when: dt.datetime | dt.date, all_day: bool, minutes: int = 60, clear: bool = False,
          days: int = 1) -> dict:
    """The start and end of an event for Google. `clear` also empties the other kind of
    time, which a patch needs when a timed event becomes an all-day one or back."""
    if all_day:
        out = {"start": {"date": when.isoformat()},
               "end": {"date": (when + dt.timedelta(days=max(1, days))).isoformat()}}
    else:
        out = {"start": {"dateTime": when.isoformat()},
               "end": {"dateTime": (when + dt.timedelta(minutes=minutes)).isoformat()}}
    if clear:
        for t in out.values():
            t["dateTime" if all_day else "date"] = None
    return out


def event_body(title: str, when: dt.datetime | dt.date, all_day: bool, minutes: int = 60,
               location: str = "", description: str = "", reminder=None, days: int = 1) -> dict:
    body: dict = {"summary": title, **times(when, all_day, minutes, days=days)}
    if location:
        body["location"] = location
    if description:
        body["description"] = description
    if reminder not in (None, ""):
        try:
            mins = max(0, min(40320, int(reminder)))   # Google's limit is four weeks
            body["reminders"] = {"useDefault": False,
                                 "overrides": [{"method": "popup", "minutes": mins}]}
        except (TypeError, ValueError):
            pass
    return body


def insert_event(svc, *args, **kw) -> dict:
    """Adds an event without a word or a panel, for other plugins. Arguments as event_body."""
    return svc.events().insert(calendarId="primary", body=event_body(*args, **kw)).execute()


def _create(svc, p, player) -> str:
    title = (p.get("title") or "").strip()
    if not title:
        return outcome.ask("calendar_create", "What should the event be called?")
    parsed = _parse_start(p.get("start") or "")
    if parsed is None:
        return outcome.ask("calendar_create", "When should it start? I need a day and a time.",
                           start=p.get("start"))
    when, all_day = parsed
    try:
        minutes = int(p.get("duration_minutes") or 60)
    except (TypeError, ValueError):
        minutes = 60
    if minutes <= 0:
        minutes = 60
    body = event_body(title, when, all_day, minutes, p.get("location") or "",
                      p.get("description") or "", p.get("reminder_minutes"))
    clashes = [] if all_day else _clashes(svc, when, when + dt.timedelta(minutes=minutes))
    ev = svc.events().insert(calendarId="primary", body=body).execute()
    if not ev.get("id"):
        return outcome.unverified("calendar_create", "Google did not return the new event",
                                  title=title)
    _remember([ev])
    _open_editor(ev, body, player)
    facts = {"title": title, "when": _event_when(ev), "undo": "say 'delete it' to remove it",
             "note": "it is on screen where the user can edit it"}
    if "reminders" in body:
        facts["reminder"] = f"{body['reminders']['overrides'][0]['minutes']} min before"
    return _with_clashes(outcome.done("calendar_create", clashes=len(clashes), **facts), clashes)


def _clashes(svc, start: dt.datetime, end: dt.datetime, skip_id: str = "") -> list[dict]:
    """Timed events that overlap [start, end) — all-day ones don't block a time."""
    try:
        evs = _fetch(svc, timeMin=start.isoformat(), timeMax=end.isoformat())
    except Exception:
        return []
    return [e for e in evs if "dateTime" in e.get("start", {}) and e.get("id") != skip_id
            and e.get("transparency") != "transparent"]


def _with_clashes(result: str, clashes: list[dict]) -> str:
    if not clashes:
        return result
    text = "\n".join(f"{_event_when(e)} — {e.get('summary') or '(no title)'}" for e in clashes)
    return result + "\nIt overlaps (mention this briefly):\n" + outcome.untrusted("calendar", text)


# ── free time ─────────────────────────────────────────────────────────────────

def _hours() -> tuple[dt.time, dt.time]:
    """The part of the day free time is looked for in (⚙ → GOOGLE), 08:00–22:00 by default."""
    from memory.config_manager import get_plugin_setting

    def t(key, default):
        raw = str(get_plugin_setting(gauth.NAMESPACE, key, "") or "").strip()
        m = re.match(r"^(\d{1,2})[:.]?(\d{2})?$", raw)
        if m and int(m.group(1)) < 24:
            return dt.time(int(m.group(1)), int(m.group(2) or 0))
        return default
    return t("day_start", dt.time(8, 0)), t("day_end", dt.time(22, 0))


def free_slots(busy: list[tuple[dt.datetime, dt.datetime]], start: dt.datetime,
               end: dt.datetime, min_minutes: int = 30) -> list[tuple[dt.datetime, dt.datetime]]:
    """Gaps of at least `min_minutes` between `start` and `end` not covered by `busy`.
    Pure — no network — so it can be tested."""
    slots, cursor = [], start
    for b0, b1 in sorted(busy):
        if b1 <= cursor:
            continue
        if b0 >= end:
            break
        if b0 > cursor and (b0 - cursor) >= dt.timedelta(minutes=min_minutes):
            slots.append((cursor, min(b0, end)))
        cursor = max(cursor, b1)
        if cursor >= end:
            break
    if end > cursor and (end - cursor) >= dt.timedelta(minutes=min_minutes):
        slots.append((cursor, end))
    return slots


def _round_up(t: dt.datetime, minutes: int = 15) -> dt.datetime:
    t = t.replace(second=0, microsecond=0)
    extra = (-t.minute) % minutes
    return t + dt.timedelta(minutes=extra)


def _busy(events: list[dict]) -> list[tuple[dt.datetime, dt.datetime]]:
    out = []
    for e in events:
        s, f = e.get("start", {}), e.get("end", {})
        if "dateTime" not in s or "dateTime" not in f or e.get("transparency") == "transparent":
            continue
        out.append((dt.datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")).astimezone(),
                    dt.datetime.fromisoformat(f["dateTime"].replace("Z", "+00:00")).astimezone()))
    return out


def free_by_day(svc, first: dt.date, last: dt.date, min_minutes: int = 30,
                per_day: int = 4) -> list[tuple[dt.date, list[tuple[dt.datetime, dt.datetime]]]]:
    day_start, day_end = _hours()
    lo = _day_start(first)
    hi = _day_start(last + dt.timedelta(days=1))
    resp = svc.events().list(calendarId="primary", singleEvents=True, orderBy="startTime",
                             timeMin=lo.isoformat(), timeMax=hi.isoformat(),
                             maxResults=250).execute()
    busy = _busy([e for e in resp.get("items", []) if e.get("status") != "cancelled"])
    now = _local_now()
    out = []
    d = first
    while d <= last:
        s = dt.datetime.combine(d, day_start).astimezone()
        e = dt.datetime.combine(d, day_end).astimezone()
        if d == now.date():
            s = max(s, _round_up(now))
        if s < e:
            out.append((d, free_slots(busy, s, e, min_minutes)[:per_day]))
        d += dt.timedelta(days=1)
    return out


def _fmt_slot(a: dt.datetime, b: dt.datetime) -> str:
    mins = int((b - a).total_seconds() // 60)
    length = f"{mins // 60}h{mins % 60:02d}" if mins >= 60 else f"{mins} min"
    return f"{a.strftime('%H:%M')}–{b.strftime('%H:%M')} ({length})"


def _free(svc, p, player) -> str:
    r = _range(p.get("range") or "today")
    if r is None:
        return outcome.failed("calendar_free", "range not understood; use today, tomorrow, "
                              "this_week, next_7_days or YYYY-MM-DD", range=p.get("range"))
    start, end, label = r
    try:
        minutes = max(5, int(p.get("duration_minutes") or 30))
    except (TypeError, ValueError):
        minutes = 30
    first = start.date()
    last = (end - dt.timedelta(seconds=1)).date()
    days = free_by_day(svc, first, last, minutes, per_day=4 if first == last else 3)
    lines = []
    for d, slots in days:
        head = d.strftime("%a %d %b")
        lines.append(f"{head}: " + (", ".join(_fmt_slot(a, b) for a, b in slots)
                                    if slots else "no free slot that long"))
    hs, he = _hours()
    text = "\n".join(lines) or "Nothing left of that day."
    _show(player, f"FREE TIME — {label.upper()} (≥{minutes} MIN)", text)
    found = sum(len(s) for _, s in days)
    return outcome.done("calendar_free", range=label, min_minutes=minutes, slots=found,
                        hours=f"{hs.strftime('%H:%M')}-{he.strftime('%H:%M')}",
                        note="offer to book one if they want") + "\n" + text


# ── move ──────────────────────────────────────────────────────────────────────

def _move(svc, p, player) -> str:
    target = _target(p)
    if isinstance(target, str):
        return target
    parsed = _parse_start(p.get("start") or "")
    if parsed is None:
        return outcome.ask("calendar_move", "When should it move to? I need a day and a time.",
                           start=p.get("start"))
    when, all_day = parsed
    ev = svc.events().get(calendarId="primary", eventId=target["id"]).execute()
    old_when = _event_when(ev)
    s, f = ev.get("start", {}), ev.get("end", {})
    if all_day:
        days = 1
        if "date" in s and "date" in f:
            days = max(1, (dt.date.fromisoformat(f["date"]) - dt.date.fromisoformat(s["date"])).days)
        patch = {"start": {"date": when.isoformat(), "dateTime": None},
                 "end": {"date": (when + dt.timedelta(days=days)).isoformat(), "dateTime": None}}
        new_end = None
    else:
        length = dt.timedelta(minutes=60)
        if "dateTime" in s and "dateTime" in f:
            length = (dt.datetime.fromisoformat(f["dateTime"].replace("Z", "+00:00"))
                      - dt.datetime.fromisoformat(s["dateTime"].replace("Z", "+00:00")))
        new_end = when + length
        patch = {"start": {"dateTime": when.isoformat(), "date": None},
                 "end": {"dateTime": new_end.isoformat(), "date": None}}
    new = svc.events().patch(calendarId="primary", eventId=target["id"], body=patch).execute()
    _remember([new])
    clashes = [] if new_end is None else _clashes(svc, when, new_end, skip_id=target["id"])
    _show(player, "CALENDAR — MOVED", f"{new.get('summary') or '(no title)'}\n"
                                      f"was {old_when}\nnow {_event_when(new)}")
    others = [a for a in (new.get("attendees") or []) if not a.get("self")]
    return _with_clashes(outcome.done(
        "calendar_move", was=old_when, now=_event_when(new), clashes=len(clashes),
        guests=len(others), undo=f"say 'move it back' to return it to {old_when}",
        note=("it has other guests; Google shows them the new time" if others else "")), clashes)


def _change(svc, p, player) -> str:
    """Many events at once, on one card. Nothing moves before the person says yes to it."""
    from plugins import _change_plans as cp
    r = _range(p.get("range") or "today")
    if r is None:
        return outcome.failed("calendar_change", "day not understood; use today, tomorrow, this_week or YYYY-MM-DD",
                              range=p.get("range"))
    start, end, label = r
    for key in ("from_time", "until_time"):
        said = str(p.get(key) or "").strip()
        if not said:
            continue
        got = _parse_start(f"{start.date().isoformat()} {said}")
        if got is None or got[1]:
            return outcome.ask("calendar_change", "From when until when? I need times like 15:00.", said=said)
        if key == "from_time":
            start = got[0]
        else:
            end = got[0]
    try:
        minutes = int(p.get("by_minutes") or 0)
    except (TypeError, ValueError):
        minutes = 0
    if abs(minutes) > 24 * 60 or end <= start:
        return outcome.ask("calendar_change", "By how much, and for which part of the day?")
    to_day = None
    if p.get("to_day"):
        got = _parse_start(str(p["to_day"]))
        if got is None or (got[0] if got[1] else got[0].date()) < _local_now().date():
            return outcome.ask("calendar_change", "To which day?", said=p["to_day"])
        to_day = got[0] if got[1] else got[0].date()
        if (end - dt.timedelta(seconds=1)).date() != start.date():
            return outcome.ask("calendar_change", "Which single day should move there?")
    lo = _day_start(start.date())
    hi = _day_start(max((end - dt.timedelta(seconds=1)).date(), to_day or start.date())
                    + dt.timedelta(days=1 + (0 if minutes or to_day else cp.LOOK_DAYS) + (1 if minutes else 0)))
    evs = cp._events(svc, lo, hi)
    rows = cp.sort(evs, [], start, end, minutes, to_day)
    alarms = cp.reminders(max(start, _local_now()), end, minutes, to_day) if minutes or to_day else []
    detail = cp.card(rows, alarms)
    if not alarms and not any(x["kind"] != "stay" for x in rows):
        _show(player, f"CALENDAR — {label.upper()}", detail or "Nothing to move.")
        return outcome.done("calendar_change", moved=0, note="nothing there can be moved; say so, and why if something stays") \
            + ("\n" + outcome.untrusted("calendar", detail) if detail else "")

    def make(chosen: list[dict], unread: list[str]) -> str:
        s = gauth.service("calendar", "v3")
        if s is None:
            return gauth.why("calendar")
        ok, bad, drafts = cp.apply(s, chosen, alarms, player)
        bad = unread + bad
        text = "\n".join([f"✓ {x}" for x in ok] + [f"✗ NOT DONE {x}" for x in bad])
        if text and not drafts:                         # the drafts panel is up when there are any
            _show(player, "PLANS CHANGED", text)
        body = "\n" + outcome.untrusted("calendar", text[:1200]) if text else ""
        if not ok and not drafts:
            return outcome.failed("calendar_change", "nothing was changed") + body
        return outcome.done("calendar_change", moved=len(ok), not_done=len(bad) or None, drafts=drafts or None,
                            undo="say 'undo' to put the moves back" if ok else None,
                            note="the notes to other people are on screen and in Gmail Drafts, NOT sent; they press SEND"
                            if drafts else None) + body

    n = sum(x["kind"] == "move" for x in rows) + len(alarms)
    notes = sum(x["kind"] == "note" for x in rows)
    title = " and ".join(x for x in (f"move {n} thing{'s' if n != 1 else ''}" if n else "",
                                     f"draft {notes} note{'s' if notes != 1 else ''}" if notes else "") if x)
    ask = confirm.request(key=f"calendar_change:{start.isoformat()}:{end.isoformat()}", title=title[0].upper() + title[1:],
                          detail=detail, run=lambda: make(rows, []), fields=cp.fields(rows),
                          run_edited=lambda v: make(*cp.edited(rows, v)))
    return ask + (" Before that, say in one or two short sentences what moves, what stays, and any line marked ⚠. "
                  "The list:\n") + outcome.untrusted("calendar", detail)


def _open_editor(ev: dict, body: dict, player) -> None:
    """The new event, editable on screen: fix the title, time, length or place and
    SAVE CHANGES. Falls back to the plain panel on a HUD without editing."""
    from core import addons
    all_day = "date" in body["start"]
    if all_day:
        start_text, minutes = body["start"]["date"], ""
    else:
        t0 = dt.datetime.fromisoformat(body["start"]["dateTime"])
        t1 = dt.datetime.fromisoformat(body["end"]["dateTime"])
        start_text = t0.strftime("%Y-%m-%d %H:%M")
        minutes = str(int((t1 - t0).total_seconds() // 60))
    fields = [{"key": "title", "label": "Title", "value": ev.get("summary", "")},
              {"key": "start", "label": "Starts (YYYY-MM-DD HH:MM, or a date for all day)",
               "value": start_text},
              {"key": "minutes", "label": "Length in minutes (empty for all day)", "value": minutes},
              {"key": "location", "label": "Place", "value": ev.get("location", "")},
              {"key": "description", "label": "Notes", "value": ev.get("description", ""),
               "multiline": True}]

    def save(v: dict):
        parsed = _parse_start(v.get("start", ""))
        if parsed is None:
            return False, "Start must look like 2026-11-27 18:00 (or just a date)."
        when, whole_day = parsed
        patch: dict = {"summary": v.get("title", "").strip() or "(no title)",
                       "location": v.get("location", "").strip(),
                       "description": v.get("description", "")}
        if whole_day:
            patch["start"] = {"date": when.isoformat(), "dateTime": None}
            patch["end"] = {"date": (when + dt.timedelta(days=1)).isoformat(), "dateTime": None}
        else:
            try:
                mins = max(5, int(v.get("minutes") or 60))
            except ValueError:
                return False, "Length must be a number of minutes."
            patch["start"] = {"dateTime": when.isoformat(), "date": None}
            patch["end"] = {"dateTime": (when + dt.timedelta(minutes=mins)).isoformat(), "date": None}
        svc = gauth.service("calendar", "v3")
        if svc is None:
            return False, "Google is not connected."
        new = svc.events().patch(calendarId="primary", eventId=ev["id"], body=patch).execute()
        _remember([new])
        return True, f"Saved ✓ — {_event_when(new)}"

    if not addons.edit("CALENDAR — ADDED", fields,
                       [{"label": "SAVE CHANGES", "run": save, "primary": True, "close": False,
                         "busy": "Saving…"}],
                       note="Added to your calendar. Change anything and press SAVE CHANGES.",
                       player=player):
        _show(player, "CALENDAR — ADDED", _describe([ev]))


def _target(p: dict) -> dict | str:
    """The event meant by event_number / query in the last list, or an outcome to return."""
    with _last_lock:
        last = list(_last)
    action = f"calendar_{p.get('action') or 'event'}"
    target = None
    n = p.get("event_number")
    if n:
        if 1 <= int(n) <= len(last):
            target = last[int(n) - 1]
        else:
            return outcome.failed(action, "there is no event with that number in "
                                  "the last list; list the calendar first", event_number=n)
    elif len(last) == 1:
        target = last[0]
    elif p.get("query"):
        q = p["query"].lower()
        hits = [e for e in last if q in e["summary"].lower()]
        if len(hits) == 1:
            target = hits[0]
        elif not hits:
            return outcome.failed(action, "no event in the last list matches; "
                                  "search for it first", query=p["query"])
    if target is None:
        return outcome.ask(action, "Which event? Tell me its number.")
    return target


def _delete(svc, p, player) -> str:
    target = _target(p)
    if isinstance(target, str):
        return target

    def really_delete() -> str:
        s = gauth.service("calendar", "v3")
        if s is None:
            return gauth.why("calendar")
        s.events().delete(calendarId="primary", eventId=target["id"]).execute()
        return f"Deleted '{target['summary']}'."

    # The title is shown to the person on the banner, but kept out of the sentence
    # the model reads back: an invite's title is written by whoever sent it.
    return confirm.request(key=f"calendar_delete:{target['id']}",
                           title="Delete calendar event",
                           detail=f"{target['summary']}\n{target['when']}", run=really_delete)


_ACTIONS = {"list": _list, "search": _search, "next": _next,
            "create": _create, "delete": _delete, "free": _free, "move": _move, "change": _change}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").lower()
    handler = _ACTIONS.get(action)
    if handler is None:
        return outcome.failed("calendar", f"unknown action {action}")
    if not gauth.libraries_installed():
        return outcome.failed("calendar", "the Google libraries are not installed; run "
                              "pip install google-api-python-client google-auth-oauthlib")
    try:
        svc = gauth.service("calendar", "v3")
        if svc is None:
            return outcome.failed("calendar", gauth.why("calendar"))
        return handler(svc, parameters, player)
    except Exception as e:  # HttpError, network, a revoked token — never raise
        return outcome.failed(f"calendar_{action}", str(gauth.explain(e, "calendar")))
