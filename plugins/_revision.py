"""
plugins/_revision.py — "plan my revision for the exam on the 12th".

A helper, not a skill. Four separate parts:

    find_exam()   which exam, and when: what was said, else Grades.json and Deadlines.json
    topics_for()  what to cover, from the chapters of the notes and the topics that went badly
    build()       fits sessions into the free time. No network and no clock of its own
    propose()     one card with every session on it, on the calendar after one yes

Every topic comes up once, weak ones again after 3, 7 and 14 days, and the last session before
the exam is a self-test over everything. The sessions are spread over the time there is, so an
exam in eight weeks doesn't fill eight weeks.

Sessions on the calendar carry a private mark, so a re-plan or a cancel only ever removes our
own. One moved by hand is the user's now: it stays, and its topic isn't planned twice.

Kept in "JARVIS Life/Revision Plan.json": exams, topic titles and times, nothing from the notes.
One plan per subject, because exams come several at a time.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import confirm, outcome
from plugins import _change_plans as cp, _life_store as store, calendar_control as cal
from plugins import deadline_radar as radar, grade_tracker as grades
from plugins._day_plan import LUNCH
from plugins._mail_actions import clean

FILE = "Revision Plan.json"
EMPTY = {"plans": []}
MARK = "jarvis_revision"         # extendedProperties.private: the start we gave it, to see if it was moved
SUBJECT = "jarvis_revision_for"  # and which plan it belongs to
PAUSE = dt.timedelta(minutes=10)
WANT = (10, 15, 19, 8)           # hours we like to start at: the first session of a day, the second, ...
JOIN = 3                         # topics in one session, at most, when there is too little time
AGAIN = (3, 7, 14)               # days until a weak topic comes back, each time longer
LOOK_DAYS = 56                   # an exam further off than this gets a plan for its last eight weeks

_EXAM = re.compile(r"\b(exam(?:ination)?s?|finals?|mid-?terms?|tests?|quiz(?:zes)?|viva|oral|prelims?|resit|paper \d)\b", re.I)
_MONTH = re.compile(r"\b(jan|feb|march|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b")
_NOT_A_TOPIC = re.compile(r"^(table of )?(contents|references|bibliography|index|preface|foreword|acknowledge?ments?)$", re.I)


# ── which exam ────────────────────────────────────────────────────────────────

def _date(said, today: dt.date) -> dt.date | None:
    """The next date that fits what was said. "The 12th" on the 12th is next month's: nobody plans
    revision for an exam they are about to sit."""
    s = re.sub(r"\b\d{1,2}([:.]\d{2})?\s*(am|pm)\b|\b\d{1,2}:\d{2}\b", " ", str(said or "").lower())
    s = re.sub(r"\bmar\b", "march", " ".join(s.split())).strip(" .,?")
    m = re.search(r"\bin (\d+|an?|one|two|three|four|five|six|seven|eight) weeks?\b", s)
    if m:
        n = {"a": 1, "an": 1, **{w: i for i, w in enumerate("one two three four five six seven eight".split(), 1)}}
        return today + dt.timedelta(weeks=n.get(m.group(1)) or int(m.group(1)))
    if _MONTH.search(s):
        if not re.search(r"\b\d{1,2}(st|nd|rd|th)?\b", s):
            return None                                 # "in January" is not a day
        try:
            d = grades.parse_date(s, today)
            if d and d < today and not re.search(r"\b\d{4}\b", s):
                d = d.replace(year=d.year + 1)
        except ValueError:                              # 29 February
            return None
        return d
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", s) or re.fullmatch(r"(?:on )?(?:the )?(\d{1,2})", s)
    if m:
        for n in range(1 if "next month" in s else 0, 13):
            y, mo = divmod(today.year * 12 + today.month - 1 + n, 12)
            try:
                d = dt.date(y, mo + 1, int(m.group(1)))
            except ValueError:                          # no 31st in this one
                continue
            if d > today:
                return d
        return None
    return None if "week" in s else grades.parse_date(s, today)


def _known(subject: str, today: dt.date) -> tuple[list[dict], str]:
    """(exams still to come that Jarvis was told about, the subject's proper name). `date` may be None."""
    bare = grades._clean(_EXAM.sub(" ", subject))
    out = []
    courses = store.load(grades.FILE, grades.EMPTY)["courses"]
    if bare:
        one, several = grades.match(bare, courses)
        courses = [one] if one else several
    for c in courses:
        for a in c.get("assessments", []):
            day = grades.parse_date(a.get("due"), today)
            if a.get("score") is None and _EXAM.search(a["name"]) and not (day and day < today):
                out.append({"title": clean(f"{c['name']} {a['name']}"), "subject": clean(c["name"]), "date": day,
                            "weight": a.get("weight"), "course": c["name"]})
    rows = [r for r in radar.upcoming(now=dt.datetime.combine(today, dt.time.min).astimezone())
            if r.get("kind") not in ("step", "release") and _EXAM.search(r["title"])]
    if bare:
        one, several = grades.match(bare, rows, "title")
        rows = [one] if one else several
    for r in rows:
        day = radar._due(r).astimezone().date()
        name = grades._clean(_EXAM.sub(" ", r["title"]))
        same = any(k["date"] == day and (bare or name.lower() in k["title"].lower()) for k in out)
        if day >= today and not same:                   # the same exam is often in both
            out.append({"title": clean(r["title"]), "subject": clean(name or r["title"]), "date": day, "weight": None,
                        "course": None})
    kind = re.search(r"\b(final|mid-?term|quiz|test|resit)", subject, re.I)
    named = [k for k in out if kind and kind.group(1).lower().replace("-", "") in k["title"].lower().replace("-", "")]
    name = courses[0]["name"] if bare and len(courses) == 1 else bare
    return named or out, clean(name[:1].upper() + name[1:])


def find_exam(subject: str, when: str, today: dt.date) -> dict | list[dict] | None:
    """{title, subject, date, weight, course}; a list when several fit; None when no date is known
    or the one said can't be read. What the user says about the date beats what is on file."""
    known, name = _known(str(subject or ""), today)
    if not str(when or "").strip():
        dated = sorted((k for k in known if k["date"]), key=lambda k: k["date"])
        return dated[0] if len(dated) == 1 else dated or None
    day = _date(when, today)
    if day is None:
        return None
    hits = [k for k in known if k["date"] == day]
    if len(hits) > 1:
        return hits
    if hits:
        return hits[0]
    undated = [k for k in known if k["date"] is None]
    if name and len(undated) == 1:
        return {**undated[0], "date": day}
    return {"title": f"{name} exam" if name else "Exam", "subject": name, "date": day, "weight": None, "course": None}


# ── what to cover ─────────────────────────────────────────────────────────────

def _words(title: str) -> str:
    """'Chapter 3: Diffraction' and 'diffraction' compare as the same thing."""
    s = " ".join(re.findall(r"\w+", title.lower()))
    return re.sub(r"^(chapter|lecture|week|section|unit|part|ch) \d+ (?=.)", "", s)


def _same(a: str, b: str) -> bool:
    a, b = _words(a), _words(b)
    return a == b or f" {b} " in f" {a} " or difflib.SequenceMatcher(None, a, b).ratio() > 0.85


def topics_for(outline_titles: list[str], weak: list[str], exam: dict) -> list[dict]:
    """The chapters in order, each marked weak when a topic that went badly is in its title. Weak topics
    no title mentions come after them. With neither, the exam itself is the one topic."""
    out: list[dict] = []
    for t in outline_titles:
        t = clean(t, 80)
        if t and not _NOT_A_TOPIC.match(t) and all(_words(t) != _words(o["title"]) for o in out):
            out.append({"title": t, "weak": False})
    for w in weak:
        hit = [o for o in out if _same(o["title"], w)]
        for o in hit:
            o["weak"] = True
        if not hit and clean(w, 80):
            out.append({"title": clean(w, 80), "weak": True})
    return out or [{"title": exam.get("subject") or exam["title"], "weak": False}]


# ── fitting it in ─────────────────────────────────────────────────────────────

def _places(slots: list, minutes: int, per_day: int) -> list[tuple[dt.datetime, dt.datetime]]:
    """Up to `per_day` sessions in one day's free time, near the hours we like, lunch left out."""
    def at(day, t):
        return dt.datetime.combine(day, t).astimezone()

    length = dt.timedelta(minutes=minutes)
    gaps = [g for a, b in slots for g in
            cal.free_slots([(at(a.date(), LUNCH[0]), at(a.date(), LUNCH[1]))], a, b, minutes)]
    out = []
    for i in range(per_day):
        if not gaps:
            break
        want = at(gaps[0][0].date(), dt.time(WANT[i % len(WANT)]))
        start = min((min(max(want, a), b - length) for a, b in gaps), key=lambda t: abs(t - want))
        out.append((start, start + length))
        gaps = [g for a, b in gaps for g in cal.free_slots([(start - PAUSE, start + length + PAUSE)], a, b, minutes)]
    return sorted(out)


def build(topics: list[dict], free: list, exam_date: dt.date, today: dt.date, minutes: int = 50,
          per_day: int = 2) -> tuple[list[dict], list[str]]:
    """(sessions in time order, titles there was no time for). `free` is as from calendar_control.free_by_day.
    A session is {title, topics, kind: first | again | test, start, end}. A topic with `seen` (a date) has had its
    first session already, so it only comes back if it is weak."""
    places = [p for day, slots in sorted(free) if today <= day < exam_date for p in _places(slots, minutes, per_day)]
    todo = [t for t in topics if not t.get("seen")]
    if not places:
        return [], [t["title"] for t in todo]
    days = [p[0].date() for p in places]
    test = len(places) - 1 if len(places) > 1 or not todo else None
    room = len(places) if test is None else test            # places before the self-test
    missed: list[str] = []
    if len(todo) > room * JOIN:
        todo.sort(key=lambda t: not t["weak"])
        missed = [t["title"] for t in todo[room * JOIN:]]
        todo = todo[:room * JOIN]

    # Neighbours share a session when there are more topics than places.
    n = min(len(todo), room)
    groups, i = [], 0
    for k in range(n):
        size = len(todo) // n + (k < len(todo) % n)
        groups.append(todo[i:i + size])
        i += size

    used: dict[int, dict] = {}

    def nearest(options, target: float) -> int:
        """The place whose day is closest to `target` days after the first one, on the emptiest day."""
        return min(options, key=lambda k: (abs((days[k] - days[0]).days - target), sum(days[u] == days[k] for u in used), k))

    # First time round: evenly over the days, but early enough for the weak ones to come back.
    span = (days[-1] - days[0]).days * (2 / 3 if any(t["weak"] for t in topics) else 1)
    seen = {t["title"]: (max(t["seen"], today - dt.timedelta(days=AGAIN[0])), 0) for t in topics if t.get("seen")}
    after = 0
    for k, group in enumerate(groups):
        p = nearest(range(after, room - (n - 1 - k)), k * span / n)
        used[p] = {"topics": [t["title"] for t in group], "kind": "first"}
        seen.update({t["title"]: (days[p], 0) for t in group})
        after = p + 1

    for turn, wait in enumerate(AGAIN):
        for t in topics:
            if not t["weak"] or t["title"] not in seen:
                continue
            last, gap = seen[t["title"]]
            options = [k for k in range(room) if k not in used and (days[k] - last).days > gap]
            if not options or (turn and last + dt.timedelta(days=wait) > days[-1]):
                continue
            p = nearest(options, (last - days[0]).days + wait)
            used[p] = {"topics": [t["title"]], "kind": "again"}
            seen[t["title"]] = (days[p], (days[p] - last).days)
    if test is not None:
        used[test] = {"topics": [t["title"] for t in topics if t["title"] in seen], "kind": "test"}
    return [{"title": "mixed self-test" if s["kind"] == "test" else " + ".join(s["topics"]), **s,
             "start": places[k][0], "end": places[k][1]} for k, s in sorted(used.items())], missed


# ── the calendar ──────────────────────────────────────────────────────────────

def _events(svc, first: dt.date, last: dt.date) -> list[dict]:
    """Every event from `first` to `last`, a week per request: Google gives at most 250 at a time."""
    out = {}
    while first <= last:
        end = min(first + dt.timedelta(days=7), last + dt.timedelta(days=1))
        out.update({e["id"]: e for e in cp._events(svc, cal._day_start(first), cal._day_start(end))})
        first = end
    return list(out.values())


def _ours(ev: dict, key: str) -> bool:
    """Put there by us for this plan, and not moved since."""
    private = (ev.get("extendedProperties") or {}).get("private") or {}
    if not private.get(MARK) or private.get(SUBJECT) != key:
        return False
    return cp._t(ev, "start") == dt.datetime.fromisoformat(private[MARK])


def _free(events: list[dict], first: dt.date, last: dt.date, now: dt.datetime) -> list:
    """Free time per day like calendar_control.free_by_day, with a pause around each event."""
    lo, hi = cal._hours()
    busy = [(a - PAUSE, b + PAUSE) for a, b in cal._busy(events)]
    out = []
    for n in range((last - first).days + 1):
        day = first + dt.timedelta(days=n)
        start, end = (dt.datetime.combine(day, t).astimezone() for t in (lo, hi))
        if day == now.date():
            start = max(start, cal._round_up(now + PAUSE))
        if start < end:
            out.append((day, cal.free_slots(busy, start, end, 15)))
    return out


def _insert(svc, s: dict, exam: dict) -> str:
    name = f"Revise: {s['title']}" + (f" ({exam['subject']})" if exam["subject"] else "")
    body = cal.event_body(name, s["start"], False, int((s["end"] - s["start"]).total_seconds() // 60),
                          description="Planned by Jarvis", reminder=10)
    body["extendedProperties"] = {"private": {MARK: s["start"].isoformat(), SUBJECT: _key(exam)}}
    ev = svc.events().insert(calendarId="primary", body=body).execute()
    if not ev.get("id"):
        raise RuntimeError("Google did not confirm a session")
    return ev["id"]


def _remove(svc, events: list[dict]) -> int:
    """How many went. Stops at the first that Google refuses."""
    for n, e in enumerate(events):
        try:
            svc.events().delete(calendarId="primary", eventId=e["id"]).execute()
        except Exception as err:
            print(f"[revision] remove: {err}")
            return n
    return len(events)


# ── keeping it ────────────────────────────────────────────────────────────────

def _key(exam: dict) -> str:
    return (exam["subject"] or exam["title"]).lower()


def _plans() -> list[dict]:
    out = []
    for p in store.load(FILE, EMPTY)["plans"]:
        try:
            out.append({**p, "exam": {**p["exam"], "date": dt.date.fromisoformat(p["exam"]["date"])},
                        "sessions": [{**s, "start": dt.datetime.fromisoformat(s["start"]),
                                      "end": dt.datetime.fromisoformat(s["end"])} for s in p["sessions"]]})
        except (KeyError, TypeError, ValueError):
            continue                                    # edited by hand into something else
    return sorted(out, key=lambda p: p["exam"]["date"])


def _save(key: str, plan: dict | None, today: dt.date) -> None:
    """Put `plan` in the place of the one for `key` (None = drop it). Plans for past exams go too."""
    with store.lock():
        plans = [p for p in _plans() if _key(p["exam"]) != key and p["exam"]["date"] >= today]
        store.save(FILE, {"plans": [
            {**p, "exam": {**p["exam"], "date": p["exam"]["date"].isoformat()},
             "sessions": [{**s, "start": s["start"].isoformat(), "end": s["end"].isoformat()} for s in p["sessions"]]}
            for p in [*plans, *([plan] if plan else [])]]})


def current(subject: str = "", today: dt.date | None = None) -> dict | None:
    """The plan for `subject`, or for the nearest exam: {exam, booked, sessions, not_covered}."""
    today = today or cal._local_now().date()
    plans = [p for p in _plans() if p["exam"]["date"] >= today]
    if subject:
        hit, _ = grades.match(subject, [{"name": _key(p["exam"]), "plan": p} for p in plans])
        return hit["plan"] if hit else None
    return plans[0] if plans else None


def next_session(now: dt.datetime) -> dict | None:
    """The session that is on or comes next, over all plans, with its `exam`."""
    rows = [{**s, "exam": p["exam"], "booked": bool(s.get("event_id"))} for p in _plans() for s in p["sessions"]
            if s["end"] > now]
    return min(rows, key=lambda s: s["start"], default=None)


def briefing_lines(today: dt.date) -> list[str]:
    """One line per exam that has a session today."""
    out = []
    for p in _plans():
        rows = [s for s in p["sessions"] if s["start"].date() == today]
        left = (p["exam"]["date"] - today).days
        if rows and left > 0:
            out.append(f"Revision today for {p['exam']['title']} (in {left} day{'s' if left != 1 else ''}): "
                       + ", ".join(f"{s['start']:%H:%M} {s['title']}" for s in rows))
    return out


# ── planning and booking ──────────────────────────────────────────────────────

def _carried(old: dict, events: list[dict], now: dt.datetime, missed) -> list[dict]:
    """Sessions of the old plan that stay in the new one: those that have been, unless the user says they didn't
    happen, and those they moved to a time of their own."""
    there = {e["id"]: e for e in events}
    out = []
    for s in old["sessions"]:
        ev = there.get(s.get("event_id"))
        if ev and not _ours(ev, _key(old["exam"])) and cp._t(ev, "start"):
            s = {**s, "start": cp._t(ev, "start"), "end": cp._t(ev, "end")}
            if s["end"] > now:
                out.append(s)
                continue
        if s["start"] <= now and (s.get("event_id") or not old["booked"]):
            topics = [t for t in s["topics"] if not any(_same(t, m) for m in missed)]
            if topics:
                out.append({**s, "topics": topics})
    return out


def _line(s: dict) -> str:
    return f"{s['start']:%a %d %b %H:%M}–{s['end']:%H:%M}  {s['title']}" + (" (again)" if s["kind"] == "again" else "")


def render(sessions: list[dict], not_covered: list[str]) -> str:
    return "\n".join([_line(s) for s in sessions]
                     + (["", "NO TIME FOR: " + ", ".join(not_covered)] if not_covered else []))


def propose(exam: dict, topics: list[dict], svc, now: dt.datetime, minutes: int = 50, per_day: int = 2,
            missed: list[str] = (), player=None) -> str:
    """Plan (or plan again) and put it on one card. `svc` is None without Google: then the plan is only kept in the
    file. `missed` are topics of earlier sessions the user says didn't happen; the others count as done."""
    today, day, key = now.date(), exam["date"], _key(exam)
    if day <= today:
        return outcome.failed("revision_plan", "the exam is today" if day == today else "that exam is already over")
    first = max(today, day - dt.timedelta(days=LOOK_DAYS))
    old = next((p for p in _plans() if _key(p["exam"]) == key), None)
    began = min([today, *(s["start"].date() for s in old["sessions"])]) if old else today
    until = max(day, old["exam"]["date"]) if old else day
    events: list[dict] = []
    read = False
    if svc is not None:
        try:
            events, read = _events(svc, began, until), True
        except Exception as e:
            print(f"[revision] calendar: {e}")
    if not read and old and any(s.get("event_id") and s["start"] > now for s in old["sessions"]):
        return outcome.failed("revision_plan", "the old plan is on the calendar and Google can't be reached right now, "
                                               "so I left it as it was")
    kept = _carried(old, events, now, missed) if old else []
    stale = [e for e in events if _ours(e, key) and cp._t(e, "start") > now]
    gone = {e["id"] for e in stale}
    seen: dict[str, dt.date] = {}
    for s in kept:
        if s["kind"] != "test" and s["start"].date() < day:
            seen.update({t: max(s["start"].date(), seen.get(t, dt.date.min)) for t in s["topics"]})
    topics = [{**t, "seen": seen.get(t["title"])} for t in topics]
    new, not_covered = build(topics, _free([e for e in events if e["id"] not in gone], first, day - dt.timedelta(days=1), now),
                             day, today, minutes, per_day)
    moved = [s for s in kept if s["end"] > now]
    if any(s["kind"] == "test" for s in moved):         # they gave the self-test a time of its own
        new = [s for s in new if s["kind"] != "test"]
    if not new:
        return outcome.failed("revision_plan", "there is no free time before the exam, or nothing left to plan",
                              exam_date=day.isoformat())
    plan = {"exam": dict(exam), "booked": False, "sessions": kept + new, "not_covered": not_covered}
    text = render(new, not_covered)
    facts = {"exam_date": day.isoformat(), "sessions": len(new), "not_covered": len(not_covered) or None,
             "earlier_sessions_counted_as_done": sum(s["end"] <= now for s in kept) or None}
    if not read:
        _save(key, plan, today)
        store.show(player, "REVISION — NOT ON THE CALENDAR", text + "\n\n(Calendar not read: this ignores your events.)")
        return outcome.done("revision_plan", **facts, booked=0, calendar_read=False,
                            note="the plan is kept, but NOT on the calendar; say plainly that the calendar couldn't be "
                                 "read, so sessions may clash with events") + "\n" + outcome.untrusted("plan", text)

    detail = f"{exam['title']}, {day:%a %d %b %Y}\n\n{text}"
    if moved:
        detail += "\n\nSTAYS WHERE YOU MOVED IT\n" + "\n".join(map(_line, moved))
    if stale:
        detail += f"\n\nReplaces {len(stale)} session{'s' if len(stale) != 1 else ''} of the old plan."
    ask = confirm.request(key=f"revision:{key}", detail=detail, run=lambda: _book(svc, plan, new, until, player),
                          title=f"Book {len(new)} revision session{'s' if len(new) != 1 else ''}")
    return ask + (" Before that, say in one or two short sentences how the sessions are spread and anything there is "
                  "no time for. " + " ".join(f"{k}={v}" for k, v in facts.items() if v is not None) + "\n") \
        + outcome.untrusted("plan", detail)


def _book(svc, plan: dict, new: list[dict], until: dt.date, player=None) -> str:
    """After the yes. The card may have been up for a while, so the calendar is read again first."""
    now, exam, key = cal._local_now(), plan["exam"], _key(plan["exam"])
    events = _events(svc, now.date(), until)            # raises = nothing changed yet
    stale = [e for e in events if _ours(e, key) and cp._t(e, "start") > now]
    gone = {e["id"] for e in stale}
    busy = cal._busy([e for e in events if e["id"] not in gone])
    good = [s for s in new if s["start"] > now and not any(a < s["end"] and b > s["start"] for a, b in busy)]
    if not good:
        return outcome.failed("revision_book", "every session clashes with something new on the calendar",
                              offer="plan it again")
    removed = _remove(svc, stale)
    if removed < len(stale):
        return outcome.unverified("revision_book", "Google stopped while the old plan was being taken off, so the new one "
                                  "isn't booked", removed=removed, old=len(stale), booked=0, offer="plan it again")
    why = ""
    for s in good:
        try:
            s["event_id"] = _insert(svc, s, exam)
        except Exception as e:
            why = str(e)[:120] or type(e).__name__
            break
    n = sum("event_id" in s for s in good)
    skipped = [s for s in new if s not in good]
    plan["booked"] = True
    plan["sessions"] = [s for s in plan["sessions"] if s not in skipped]
    _save(key, plan, now.date())
    store.show(player, "REVISION", "\n".join(("✓ " if s.get("event_id") else "✗ NOT BOOKED ") + _line(s) for s in new))
    if why:
        end = outcome.unverified if n else outcome.failed
        return end("revision_book", f"Google stopped part of the way: {why}", booked=n, planned=len(new),
                   offer="plan it again, which replaces what did go in")
    return outcome.done("revision_book", booked=n, clashed=len(skipped) or None, undo="say 'cancel my revision plan'",
                        note="some times were taken in the meantime and are NOT booked; offer to plan again" if skipped else None)


def cancel(svc, now: dt.datetime, subject: str = "") -> str:
    """Takes the coming sessions off the calendar and drops the plan. Past and hand-moved ones stay."""
    plans = [p for p in _plans() if p["exam"]["date"] >= now.date()]
    if not plans:
        return outcome.failed("revision_cancel", "there is no revision plan")
    plan = current(subject, now.date()) if subject else plans[0] if len(plans) == 1 else None
    if plan is None:
        return outcome.ask("revision_cancel", "Which revision plan?", plans=", ".join(p["exam"]["title"] for p in plans))
    key, removed = _key(plan["exam"]), 0
    if any(s.get("event_id") and s["start"] > now for s in plan["sessions"]):
        if svc is None:
            return outcome.failed("revision_cancel", "the plan is on your calendar and Google isn't connected right now")
        try:
            events = _events(svc, now.date(), plan["exam"]["date"])
        except Exception as e:
            return outcome.failed("revision_cancel", f"the calendar couldn't be read: {str(e)[:120]}")
        stale = [e for e in events if _ours(e, key) and cp._t(e, "start") > now]
        removed = _remove(svc, stale)
        if removed < len(stale):
            return outcome.unverified("revision_cancel", "Google stopped part of the way; the plan is kept so it can be "
                                      "tried again", removed=removed, planned=len(stale))
    _save(key, None, now.date())
    return outcome.done("revision_cancel", exam=plan["exam"]["title"], removed_from_calendar=removed,
                        note="sessions that already started, or that the user moved by hand, were left on the calendar")
