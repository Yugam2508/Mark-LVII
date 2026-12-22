"""
plugins/_day_plan.py — "plan my day": what needs doing, fitted into the time you really have.

Used by plugins/my_day.py (action plan / book / replan / clear). Three separate parts:

    collect()   what could go in: what you just said, to-dos due, deadlines coming up,
                weekly practice targets you are behind on
    build()     fits them into the free stretches. No network and no clock of its own
    book()      puts the plan on your calendar, and unbook() takes it off again

Hard thinking goes into the first long stretch, training into the late afternoon when it
fits, lunch is left alone, and nothing is stacked back to back. What doesn't fit is said,
not squeezed in. Blocks Jarvis puts on the calendar carry a private mark, so re-planning
only ever removes his own; one you moved by hand is treated as yours and stays.

The plan is kept in "JARVIS Life/Day Plan.json".
"""
from __future__ import annotations

import datetime as dt
import re

from plugins import _life_store as store

FILE = "Day Plan.json"
EMPTY = {"date": "", "blocks": [], "left_out": []}
MARK = "jarvis_plan"             # extendedProperties.private key on our calendar events
BREAK = 10                       # minutes between blocks, and around calendar events
CHUNK = 90                       # longest stretch of one task before a break
MIN_CHUNK = 25
MAX_WORK = 7 * 60                # a plan with more than this in it isn't a plan
LUNCH = (dt.time(12, 30), dt.time(13, 15))
DEEP = 60                        # this long or longer counts as deep work
EXERCISE = re.compile(r"\b(swim|run|bike|cycl|gym|train|workout|lift|yoga|row|climb|football|tennis|badminton)", re.I)

_UNIT = r"(hours?|hrs?|h|minutes?|mins?|m)"
_LEN = re.compile(rf"(?:\bfor\s+|\()?\b(\d+(?:[.,]\d+)?)\s*{_UNIT}(?![a-z])"
                  r"(?:(\d{2})\b|\s*(\d{1,2})\s*(?:minutes?|mins?|m)\b)?\)?", re.I)
_HALF = re.compile(r"(?:\bfor\s+)?\b(an hour and a half|half an hour|an hour)\b", re.I)


def parse_tasks(text: str) -> list[dict]:
    """'thesis 2h; gym for 45 min, call mum' -> tasks. Unsaid lengths are guessed at 45 minutes."""
    out = []
    for part in re.split(r"[;\n]+|,\s*(?!\d)|\s+and then\s+|\s+then\s+", str(text or "")):
        part = part.strip(" .-•")
        if not part:
            continue
        mins, title = 0, part
        m = _HALF.search(part)
        if m:
            mins = {"an hour and a half": 90, "half an hour": 30, "an hour": 60}[m.group(1).lower()]
        else:
            m = _LEN.search(part)
            if m:
                n = float(m.group(1).replace(",", "."))
                hours = m.group(2).lower().startswith("h")
                mins = n * 60 + int(m.group(3) or m.group(4) or 0) if hours else n
        if m:
            title = (part[:m.start()] + " " + part[m.end():])
        title = " ".join(re.sub(r"\s+(for|of)\s*$|^\s*(of|on)\s+", " ", title).split()).strip(" ,-:")
        if title:
            out.append({"title": title[:120], "minutes": int(max(10, min(600, mins or 45))), "rank": 0,
                        "source": "you", "guessed": not mins})
    return out


# ── what could go in ──────────────────────────────────────────────────────────

def _todos(day: dt.date) -> list[dict]:
    from plugins import _google_auth as gauth, todo_list
    if not gauth.libraries_installed() or not gauth.has_access("tasks"):
        return []
    out = []
    for t in todo_list._open_tasks(gauth.service("tasks", "v1")):
        due = t.get("due", "")[:10]
        if due and due <= (day + dt.timedelta(days=1)).isoformat():
            found = parse_tasks(t["title"].replace(",", " ").replace(";", " "))
            mins = found[0]["minutes"] if found and not found[0]["guessed"] else 30
            out.append({"title": t["title"][:120], "minutes": mins, "rank": 1 if due <= day.isoformat() else 3,
                        "source": "to-do", "guessed": True})
    return out[:6]


def _deadlines(day: dt.date) -> list[dict]:
    from plugins import deadline_radar as dr
    out = []
    for r in dr.upcoming(14):
        left = (dr._due(r).astimezone().date() - day).days
        if left < 0:
            continue
        out.append({"title": r["title"] if r.get("kind") == "step" else f"Work on {r['title']}",
                    "minutes": 120 if left <= 3 else 90, "rank": 1 if left <= 3 else 2,
                    "source": f"due in {left} day{'s' if left != 1 else ''}" if left else "due today", "guessed": True})
    return out[:2]


def _practice(day: dt.date) -> list[dict]:
    """Weekly targets that need a session today to stay reachable, at your usual length."""
    from plugins import practice_log as pl
    data = store.load(pl.FILE, pl.EMPTY)
    week = pl.week_summary(data, today=day)
    out = []
    for act, target in data["targets"].items():
        need = int(target.get("per_week") or 0) - week.get(act, {}).get("sessions", 0)
        if need <= 0 or day in pl._days(data, act):
            continue
        days_left = 7 - day.weekday()
        if need < days_left - 2:                 # plenty of week left
            continue
        usual = [int(s["minutes"]) for s in data["sessions"] if s["activity"] == act and s.get("minutes")][-5:]
        out.append({"title": act.capitalize(), "minutes": round(sum(usual) / len(usual) / 5) * 5 if usual else 45,
                    "rank": 2, "source": f"{need} to go this week", "guessed": True})
    return out[:2]


def collect(day: dt.date, said: str = "") -> list[dict]:
    """Everything that wants time on `day`, most important first. Each source is optional."""
    tasks = parse_tasks(said)
    for fn in (_todos, _deadlines, _practice):
        try:
            tasks += fn(day)
        except Exception as e:
            print(f"[day_plan] {fn.__name__}: {e}")
    seen, out = [], []
    for t in sorted(tasks, key=lambda t: t["rank"]):
        words = {w for w in re.findall(r"[a-z0-9]+", t["title"].lower()) if len(w) > 2 and w != "work"}
        if any(words and w and (words <= w or w <= words) for w in seen):
            continue                             # you said "thesis", and a to-do says "thesis" too
        seen.append(words)
        out.append(t)
    return out


# ── fitting it in ─────────────────────────────────────────────────────────────

def usable(slots: list[tuple[dt.datetime, dt.datetime]], lunch=LUNCH) -> list[list[dt.datetime]]:
    """The free stretches, with lunch cut out of any that covers it."""
    out = []
    for a, b in slots:
        l0 = a.replace(hour=lunch[0].hour, minute=lunch[0].minute, second=0, microsecond=0)
        l1 = a.replace(hour=lunch[1].hour, minute=lunch[1].minute, second=0, microsecond=0)
        if a <= l0 and b >= l1:
            out += [[a, l0], [l1, b]]
        else:
            out.append([a, b])
    return [s for s in out if (s[1] - s[0]).total_seconds() >= 10 * 60]


def build(tasks: list[dict], slots: list[tuple[dt.datetime, dt.datetime]],
          max_work: int = MAX_WORK) -> tuple[list[dict], list[dict]]:
    """(blocks in time order, what didn't fit). A block is {title, start, end, source}."""
    free = usable(slots)
    blocks: list[dict] = []
    left: list[dict] = []
    budget = max_work

    def gap(s):
        return int((s[1] - s[0]).total_seconds() // 60)

    def take(s, minutes, task, at=None):
        start = at or s[0]
        end = start + dt.timedelta(minutes=minutes)
        blocks.append({"title": task["title"], "start": start, "end": end, "source": task.get("source", "")})
        free.remove(s)
        pause = dt.timedelta(minutes=BREAK)
        for a, b in ((s[0], start - pause), (end + pause, s[1])):
            if b - a >= dt.timedelta(minutes=10):
                free.append([a, b])
        free.sort()

    # Order: what matters first; among equals the long ones, because they are hardest to place.
    for task in sorted(tasks, key=lambda t: (t.get("rank", 2), -t["minutes"])):
        need = min(task["minutes"], max(0, budget))
        short = task["minutes"] - need
        if EXERCISE.search(task["title"]):
            fits = [s for s in free if gap(s) >= need]
            late = [s for s in fits if s[1].hour * 60 + s[1].minute - need >= 17 * 60]
            if need and fits and not short:
                s = (late or fits)[0]
                five = s[0].replace(hour=17, minute=0, second=0, microsecond=0)
                take(s, need, task, at=max(s[0], five) if late else None)
                budget -= need
            else:
                left.append(dict(task))
            continue
        while need > 0:
            piece = min(need, CHUNK)
            if 0 < need - piece < MIN_CHUNK:
                piece = need                     # no ten-minute scraps
            whole = [s for s in free if gap(s) >= piece]
            if whole:
                # Short jobs go into the smallest gap that takes them and leave the long stretches whole.
                s = whole[0] if task["minutes"] >= DEEP else min(whole, key=lambda s: (gap(s) >= 120, s[0]))
            else:
                s = max(free, key=gap, default=None)
                if s is None or gap(s) < MIN_CHUNK or task["minutes"] < DEEP:
                    break                        # only long work is cut up to fit
                piece = gap(s)
            take(s, piece, task)
            need -= piece
            budget -= piece
        if need + short > 0:
            left.append({**task, "minutes": need + short})
    return sorted(blocks, key=lambda b: b["start"]), left


# ── the calendar ──────────────────────────────────────────────────────────────

def _svc():
    from plugins import _google_auth as gauth
    return gauth.service("calendar", "v3") if gauth.libraries_installed() else None


def _is_ours_unmoved(ev: dict) -> bool:
    mark = ((ev.get("extendedProperties") or {}).get("private") or {}).get(MARK)
    start = (ev.get("start") or {}).get("dateTime")
    if not mark or not start:
        return False
    try:
        return dt.datetime.fromisoformat(start.replace("Z", "+00:00")) == dt.datetime.fromisoformat(mark)
    except ValueError:
        return False


def _day_events(svc, day: dt.date) -> list[dict]:
    from plugins import calendar_control as cal
    lo = cal._day_start(day)
    resp = svc.events().list(calendarId="primary", singleEvents=True, orderBy="startTime", maxResults=250,
                             timeMin=lo.isoformat(),
                             timeMax=cal._day_start(day + dt.timedelta(days=1)).isoformat()).execute()
    return [e for e in resp.get("items", []) if e.get("status") != "cancelled"]


def free_time(day: dt.date, now: dt.datetime, svc=None) -> tuple[list[tuple[dt.datetime, dt.datetime]], bool]:
    """(free stretches, whether the calendar could be read). Our own unmoved blocks count as free."""
    from plugins import calendar_control as cal
    h0, h1 = cal._hours()
    start = dt.datetime.combine(day, h0).astimezone()
    end = dt.datetime.combine(day, h1).astimezone()
    if day == now.date():
        start = max(start, cal._round_up(now))
    if start >= end:
        return [], True
    busy, read = [], False
    try:
        svc = svc or _svc()
        if svc is not None:
            pad = dt.timedelta(minutes=BREAK)
            busy = [(a - pad, b + pad) for a, b in
                    cal._busy([e for e in _day_events(svc, day) if not _is_ours_unmoved(e)])]
            read = True
    except Exception as e:
        print(f"[day_plan] calendar: {e}")
    return cal.free_slots(busy, start, end, 15), read


def book(blocks: list[dict], svc) -> int:
    """Put the blocks on the calendar. Returns how many Google confirmed; sets event_id on those."""
    n = 0
    for b in blocks:
        if b.get("event_id"):
            continue
        body = {"summary": b["title"], "description": "Planned by Jarvis",
                "start": {"dateTime": b["start"].isoformat()}, "end": {"dateTime": b["end"].isoformat()},
                "extendedProperties": {"private": {MARK: b["start"].isoformat()}}}
        ev = svc.events().insert(calendarId="primary", body=body).execute()
        if ev.get("id"):
            b["event_id"] = ev["id"]
            n += 1
    return n


def taken_over(blocks: list[dict], day: dt.date, svc) -> list[dict]:
    """Booked blocks the user has since moved or deleted on the calendar: theirs now, not to be planned again."""
    unmoved = {e["id"] for e in _day_events(svc, day) if _is_ours_unmoved(e)}
    return [b for b in blocks if b.get("event_id") and b["event_id"] not in unmoved]


def unbook(day: dt.date, svc, after: dt.datetime | None = None) -> int:
    """Take our own blocks off that day: only marked ones, not moved by hand, starting after `after`."""
    n = 0
    for e in _day_events(svc, day):
        if not _is_ours_unmoved(e):
            continue
        if after and dt.datetime.fromisoformat(e["start"]["dateTime"].replace("Z", "+00:00")) < after:
            continue
        svc.events().delete(calendarId="primary", eventId=e["id"]).execute()
        n += 1
    return n


# ── keeping it ────────────────────────────────────────────────────────────────

def save(day: dt.date, blocks: list[dict], left: list[dict]) -> None:
    store.save(FILE, {"date": day.isoformat(), "left_out": left,
                      "blocks": [{**b, "start": b["start"].isoformat(), "end": b["end"].isoformat()} for b in blocks]})


def load(day: dt.date) -> tuple[list[dict], list[dict]]:
    d = store.load(FILE, EMPTY)
    if d.get("date") != day.isoformat():
        return [], []
    try:
        return [{**b, "start": dt.datetime.fromisoformat(b["start"]), "end": dt.datetime.fromisoformat(b["end"])}
                for b in d["blocks"]], list(d["left_out"])
    except (KeyError, TypeError, ValueError):
        return [], []


def carry_over(blocks: list[dict], left: list[dict], now: dt.datetime, not_done: str = "") -> tuple[list[dict], list[dict]]:
    """(blocks that stay as history, tasks for the rest of the day). A block that has ended counts as done
    unless its name is in `not_done`; one that is running, or still to come, is planned again."""
    missed = [w for w in re.split(r"[;,\n]+", not_done.lower()) if w.strip()]
    everything = bool(re.search(r"\b(nothing|everything|all of it|none)\b", not_done.lower()))
    keep, again = [], {}
    for b in blocks:
        behind = everything or any(m.strip() in b["title"].lower() or b["title"].lower() in m for m in missed)
        if b["end"] <= now and not behind:
            keep.append(b)
            continue
        # The part already worked on counts, unless they say it didn't happen.
        start = max(b["start"], now) if b["end"] > now and not behind else b["start"]
        mins = int((b["end"] - start).total_seconds() // 60)
        t = again.setdefault(b["title"], {"title": b["title"], "minutes": 0, "rank": 1,
                                          "source": b.get("source", ""), "guessed": False})
        t["minutes"] += mins
    for t in left:
        if t["title"] in again:
            again[t["title"]]["minutes"] += t["minutes"]
        else:
            again[t["title"]] = {**t, "rank": 2}
    return keep, [t for t in again.values() if t["minutes"] >= 5]


def render(blocks: list[dict], left: list[dict], now: dt.datetime | None = None) -> str:
    lines = []
    for b in blocks:
        done = "✓ " if now and b["end"] <= now else ""
        why = f"  ({b['source']})" if b.get("source") and b["source"] != "you" else ""
        lines.append(f"{done}{b['start']:%H:%M}–{b['end']:%H:%M}  {b['title']}{why}")
    if left:
        lines += ["", "Didn't fit: " + ", ".join(f"{t['title']} ({t['minutes']} min)" for t in left)]
    return "\n".join(lines) or "Nothing planned."
