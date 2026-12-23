"""
Offline tests for "plan my revision":  python -m plugins._tests_revision

A temporary folder stands in for "JARVIS Life/", a small fake for Google Calendar, and the clock is set by hand.
"""
from __future__ import annotations

import datetime as dt
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from core import confirm                     # noqa: E402
from plugins import _revision as rv          # noqa: E402
from plugins import calendar_control as cal  # noqa: E402
from plugins import deadline_radar as radar, grade_tracker as grades  # noqa: E402

TODAY = dt.date(2026, 12, 7)                 # a Monday
CLOCK = [dt.datetime(2026, 12, 7, 9, 0).astimezone()]
cal._hours = lambda: (dt.time(8, 0), dt.time(22, 0))
cal._local_now = lambda: CLOCK[0]
confirm.bind(lambda *a: None, lambda: None)
FAILS: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def day(n):
    return TODAY + dt.timedelta(days=n)


def at(n, h, m=0):
    return dt.datetime.combine(day(n), dt.time(h, m)).astimezone()


def topics(n, weak=()):
    return [{"title": f"T{i}", "weak": i in weak} for i in range(1, n + 1)]


def exam(n, subject="Optics"):
    return {"title": f"{subject} exam", "subject": subject, "date": day(n), "weight": None, "course": None}


def open_days(n):
    """Every day from today to the one before the exam, free all day."""
    return [(day(i), [(at(i, 8), at(i, 22))]) for i in range(n)]


class Google:
    """events() with the shapes and the 250-event limit Google has."""
    def __init__(self, events=()):
        self.store = {e["id"]: e for e in events}
        self.n, self.insert_limit, self.delete_limit, self.down = 0, None, None, False

    def events(self): return self
    def list(self, timeMin, timeMax, maxResults, **_kw):
        if self.down:
            raise OSError("network gone")
        lo, hi = dt.datetime.fromisoformat(timeMin), dt.datetime.fromisoformat(timeMax)
        t = dt.datetime.fromisoformat
        self._r = {"items": sorted((e for e in self.store.values() if t(e["start"]["dateTime"]) < hi
                                    and t(e["end"]["dateTime"]) > lo), key=lambda e: t(e["start"]["dateTime"]))[:maxResults]}
        return self
    def insert(self, calendarId, body):
        if self.insert_limit is not None:
            if not self.insert_limit:
                raise OSError("network gone")
            self.insert_limit -= 1
        self.n += 1
        self._r = self.store[f"new{self.n}"] = dict(body, id=f"new{self.n}")
        return self
    def delete(self, calendarId, eventId):
        if self.delete_limit is not None:
            if not self.delete_limit:
                raise OSError("network gone")
            self.delete_limit -= 1
        self._r = self.store.pop(eventId)
        return self
    def execute(self): return self._r

    def ours(self):
        return {i: e for i, e in self.store.items() if e["summary"].startswith("Revise")}


def event(i, a, b, title="Lecture"):
    return {"id": i, "summary": title, "start": {"dateTime": a.isoformat()}, "end": {"dateTime": b.isoformat()}}


def yes():
    card, confirm._pending = confirm._pending, None
    return card.run()


def fresh():
    store.save(rv.FILE, rv.EMPTY)
    CLOCK[0] = at(0, 9)
    confirm._pending = None


def problems(sessions, free, exam_date, per_day=2):
    """What build() must never do."""
    out = []
    slots = [s for _, ss in free for s in ss]
    for a, b in zip(sessions, sessions[1:]):
        if b["start"] - a["end"] < dt.timedelta(minutes=10):
            out.append("no pause")
    seen: dict = {}
    for s in sessions:
        if not any(a <= s["start"] and s["end"] <= b for a, b in slots):
            out.append("outside the free time")
        if s["start"].time() < dt.time(13, 15) and s["end"].time() > dt.time(12, 30):
            out.append("over lunch")
        if not TODAY <= s["start"].date() < exam_date:
            out.append("wrong day")
        if s["kind"] != "test":
            for t in s["topics"]:
                seen.setdefault(t, []).append(s["start"].date())
    if any(len(set(d)) < len(d) for d in seen.values()):
        out.append("a topic twice on one day")
    for d in seen.values():
        gaps = [(b - a).days for a, b in zip(d, d[1:])]
        if any(b <= a for a, b in zip(gaps, gaps[1:])):
            out.append("spacing doesn't grow")
    if sessions and max(Counter(s["start"].date() for s in sessions).values()) > per_day:
        out.append("too many in a day")
    return out


# ── the exam ──────────────────────────────────────────────────────────────────

def test_dates():
    D = dt.date
    for said, today, want in [
            ("the 12th", D(2027, 1, 11), D(2027, 1, 12)), ("the 12th", D(2027, 1, 12), D(2027, 2, 12)),
            ("the 12th", D(2027, 1, 13), D(2027, 2, 12)), ("the 12th", D(2026, 12, 20), D(2027, 1, 12)),
            ("the 12th", D(2026, 12, 3), D(2026, 12, 12)), ("12", D(2026, 12, 20), D(2027, 1, 12)),
            ("the 31st", D(2027, 2, 1), D(2027, 3, 31)), ("Friday the 12th", D(2027, 3, 1), D(2027, 3, 12)),
            ("the 12th of next month", D(2026, 12, 3), D(2027, 1, 12)),
            ("12 January", D(2026, 12, 20), D(2027, 1, 12)), ("January 12th at 9am", D(2027, 1, 13), D(2028, 1, 12)),
            ("9:30 on 12 Mar", D(2027, 1, 13), D(2027, 3, 12)), ("2027-01-12", D(2026, 12, 20), D(2027, 1, 12)),
            ("next Friday", D(2026, 12, 7), D(2026, 12, 11)), ("in 3 weeks", D(2026, 12, 7), D(2026, 12, 28)),
            ("in January", D(2026, 12, 7), None), ("next week", D(2026, 12, 7), None), ("the 45th", D(2026, 12, 7), None),
            ("29 February", D(2027, 3, 1), None), ("whenever", D(2026, 12, 7), None)]:
        got = rv._date(said, today)
        check(f"'{said}' said on {today}", got == want, got)


def test_find_exam():
    store.save(grades.FILE, {"courses": [
        {"name": "Quantum Mechanics", "assessments": [
            {"name": "midterm", "weight": 30, "due": day(20).isoformat(), "score": None},
            {"name": "final", "weight": 50, "due": day(60).isoformat(), "score": None},
            {"name": "problem sets", "weight": 20, "due": day(5).isoformat(), "score": None}]},
        {"name": "Optics", "assessments": [{"name": "midterm", "weight": 40, "due": day(-9).isoformat(), "score": 71},
                                           {"name": "final exam", "weight": 60, "due": None, "score": None}]}]})
    store.save(radar.FILE, radar.EMPTY)
    now = at(0, 9).astimezone(dt.timezone.utc)
    radar.add("Quantum mechanics midterm", day(20).isoformat(), now=now)
    radar.add("Statistics exam", day(12).isoformat(), now=now)
    radar.add("ICML paper", day(9).isoformat(), now=now)
    got = rv.find_exam("quantum", "", TODAY)
    check("two exams in one course: a list, soonest first, none twice, no homework",
          [k["title"] for k in got] == ["Quantum Mechanics midterm", "Quantum Mechanics final"], got)
    got = rv.find_exam("quantum final", "", TODAY)
    check("'the quantum final' picks one", got["date"] == day(60) and got["weight"] == 50, got)
    got = rv.find_exam("statistics", "", TODAY)
    check("from the deadlines", got["title"] == "Statistics exam" and got["date"] == day(12), got)
    check("every exam when none is named", len(rv.find_exam("", "", TODAY)) == 3)
    got = rv.find_exam("optics", "", TODAY)
    check("no date known", got is None, got)
    got = rv.find_exam("optics", day(30).isoformat(), TODAY)
    check("the date said, the weight on file", got == {"title": "Optics final exam", "subject": "Optics", "date": day(30),
                                                       "weight": 60, "course": "Optics"}, got)
    got = rv.find_exam("", day(20).isoformat(), TODAY)
    check("only a date: the exam on that day", got["title"] == "Quantum Mechanics midterm", got)
    got = rv.find_exam("biology exam", "the 12th", TODAY)
    check("one nobody told us about", got == {"title": "Biology exam", "subject": "Biology", "date": dt.date(2026, 12, 12),
                                              "weight": None, "course": None}, got)
    check("without a name", rv.find_exam("", "the 13th", TODAY)["title"] == "Exam")
    check("a date that can't be read is not replaced by a guess", rv.find_exam("statistics", "whenever", TODAY) is None)


def test_topics():
    got = rv.topics_for(["Contents", "Chapter 1: Waves", "Chapter 2: Diffraction", "Diffraction", "References"],
                        ["diffraction", "Bragg's law", "Braggs law"], exam(9))
    check("weak ones marked, or added after the chapters", got == [
        {"title": "Chapter 1: Waves", "weak": False}, {"title": "Chapter 2: Diffraction", "weak": True},
        {"title": "Bragg's law", "weak": True}], got)
    check("no notes: the subject", rv.topics_for([], [], exam(9)) == [{"title": "Optics", "weak": False}])


# ── fitting it in ─────────────────────────────────────────────────────────────

def test_three_days():
    free = open_days(3)
    got, missed = rv.build(topics(4, {2}), free, day(3), TODAY)
    check("3 days, 4 topics: all covered", not missed and [s["topics"] for s in got if s["kind"] == "first"]
          == [["T1"], ["T2"], ["T3"], ["T4"]], got)
    check("3 days: rules kept", not problems(got, free, day(3)), problems(got, free, day(3)))
    check("3 days: self-test last, the day before", got[-1]["kind"] == "test" and got[-1]["start"].date() == day(2))
    got, missed = rv.build(topics(9), free, day(3), TODAY)
    check("9 topics: neighbours share", not missed and [s["topics"] for s in got[:-1]]
          == [["T1", "T2"], ["T3", "T4"], ["T5", "T6"], ["T7", "T8"], ["T9"]], got)
    got, missed = rv.build(topics(20, {19, 20}), free, day(3), TODAY)
    check("20 topics: weak first, the rest is said", got[0]["topics"] == ["T19", "T20", "T1"]
          and missed == ["T14", "T15", "T16", "T17", "T18"], (got[0], missed))


def test_three_weeks():
    free = open_days(21)
    got, missed = rv.build(topics(6, {1, 4}), free, day(21), TODAY)
    check("3 weeks: rules kept", not missed and not problems(got, free, day(21)), problems(got, free, day(21)))
    firsts = [s for s in got if s["kind"] == "first"]
    check("3 weeks: in order, one a day", [s["title"] for s in firsts] == [f"T{i}" for i in range(1, 7)]
          and len({s["start"].date() for s in firsts}) == 6)
    check("3 weeks: spread, not all at the start", (firsts[-1]["start"] - firsts[0]["start"]).days >= 9, firsts)
    again = [(s["start"].date() - TODAY).days for s in got if s["title"] == "T1"]
    check("weak one comes back after 3 and 7 days", again == [0, 3, 10], again)
    check("strong ones don't", sum(s["title"] == "T2" for s in got) == 1)


def test_eight_weeks():
    free = open_days(56)
    got, _ = rv.build(topics(1), free, day(56), TODAY)
    check("8 weeks, one chapter: two sessions", [s["kind"] for s in got] == ["first", "test"], got)
    got, _ = rv.build(topics(1, {1}), free, day(56), TODAY)
    check("8 weeks, one weak chapter: five", len(got) == 5 and not problems(got, free, day(56)), got)
    got, missed = rv.build(topics(12, {3, 5, 8}), free, day(56), TODAY)
    weeks = Counter((s["start"].date() - TODAY).days // 7 for s in got)
    check("8 weeks, 12 chapters: light and even", not missed and len(got) == 22 and max(weeks.values()) <= 5
          and not problems(got, free, day(56)), (len(got), weeks))


def test_day_before():
    free = [(TODAY, [(at(0, 9, 15), at(0, 22))])]
    got, missed = rv.build(topics(5, {5}), free, day(1), TODAY)
    check("exam tomorrow: weak first, then the self-test", [s["kind"] for s in got] == ["first", "test"]
          and got[0]["topics"] == ["T5", "T1", "T2"] and missed == ["T3", "T4"], (got, missed))
    got, missed = rv.build(topics(2), [(TODAY, [(at(0, 20), at(0, 21))])], day(1), TODAY)
    check("one hour left: the topics", len(got) == 1 and got[0]["topics"] == ["T1", "T2"] and not missed, got)
    check("no time at all", rv.build(topics(2), [(TODAY, [])], day(1), TODAY) == ([], ["T1", "T2"]))
    check("only lunch is free", rv.build(topics(1), [(TODAY, [(at(0, 12, 20), at(0, 13, 30))])], day(1), TODAY)[0] == [])


def test_random():
    rnd, bad = random.Random(5), Counter()
    for _ in range(500):
        n, per_day = rnd.randrange(1, 40), rnd.randrange(1, 4)
        free = []
        for i in range(n):
            slots, t = [], at(i, 8)
            while t < at(i, 21) and rnd.random() < 0.7:
                a = t + dt.timedelta(minutes=rnd.randrange(0, 200, 5))
                b = min(a + dt.timedelta(minutes=rnd.randrange(15, 300, 5)), at(i, 22))
                if a < b:
                    slots.append((a, b))
                t = b + dt.timedelta(minutes=5)
            free.append((day(i), slots))
        ts = topics(rnd.randrange(1, 30))
        for t in ts:
            t["weak"] = rnd.random() < 0.3
        order = [t["title"] for t in ts]
        got, missed = rv.build(ts, free, day(n), TODAY, 50, per_day)
        bad.update(problems(got, free, day(n), per_day))
        firsts = [t for s in got if s["kind"] == "first" for t in s["topics"]]
        if sorted(firsts + missed) != sorted(order) or (not missed and firsts != order):
            bad["topic lost or out of order"] += 1
        if len(got) > 1 and [s["kind"] for s in got].index("test") != len(got) - 1:
            bad["self-test isn't last"] += 1
    check("500 random calendars", not bad, dict(bad))


# ── the calendar ──────────────────────────────────────────────────────────────

def test_book():
    fresh()
    g = Google([event("l", at(1, 9), at(1, 12))])
    r = rv.propose(exam(10), topics(3, {2}), g, CLOCK[0])
    check("a card first, nothing booked or kept", r.startswith("[CONFIRMATION_PENDING]") and not g.ours()
          and rv.current() is None, r)
    r = yes()
    plan = rv.current(today=TODAY)
    n = len(plan["sessions"])
    check("booked after the yes", "status=done" in r and f"booked={n}" in r and len(g.ours()) == n
          and all(s["event_id"] in g.store for s in plan["sessions"]), r)
    ev = g.store[plan["sessions"][0]["event_id"]]
    check("title and reminder", ev["summary"] == "Revise: T1 (Optics)"
          and ev["reminders"]["overrides"] == [{"method": "popup", "minutes": 10}], ev)
    check("a pause after the lecture", all(s["start"] >= at(1, 12, 10) or s["end"] <= at(1, 8, 50)
                                           for s in plan["sessions"] if s["start"].date() == day(1)))
    check("nothing before now", plan["sessions"][0]["start"] >= CLOCK[0])
    nxt = rv.next_session(CLOCK[0])
    check("next session", nxt["title"] == "T1" and nxt["booked"] and nxt["exam"]["title"] == "Optics exam", nxt)
    line = rv.briefing_lines(TODAY)
    check("briefing", len(line) == 1 and "T1" in line[0] and "in 10 days" in line[0], line)
    check("briefing on a day off, and after the exam", rv.briefing_lines(day(-1)) == [] and rv.briefing_lines(day(11)) == [])

    rv.propose(exam(12, "Biology"), topics(1), g, CLOCK[0])
    yes()
    check("a second exam leaves the first alone", len(g.ours()) == n + 2 and len(rv._plans()) == 2)
    check("cancel asks which", "status=ask" in rv.cancel(g, CLOCK[0]) and len(g.ours()) == n + 2)
    check("cancel without Google keeps it", "status=failed" in rv.cancel(None, CLOCK[0], "optics"))
    CLOCK[0] = at(1, 7)
    r = rv.cancel(g, CLOCK[0], "optics")
    left = [e["summary"] for e in g.store.values()]
    check("cancel: only ours, only what is to come", "status=done" in r and "Lecture" in left
          and left.count("Revise: T1 (Optics)") == 1 and sum("(Optics)" in t for t in left) == 1
          and sum("(Biology)" in t for t in left) == 2, left)
    check("and the plan is gone", rv.current("optics", TODAY) is None and rv.current(today=TODAY)["exam"]["subject"] == "Biology")


def test_full_calendar():
    fresh()
    g = Google([event(f"b{i}", at(i, 7), at(i, 23)) for i in range(10)])
    r = rv.propose(exam(10), topics(3), g, CLOCK[0])
    check("full calendar: says so, no card", "status=failed" in r and "no free time" in r and confirm._pending is None, r)
    # Seven a day for eight weeks is more than one request returns.
    g = Google([event(f"b{i}-{h}", at(i, h), at(i, h + 2)) for i in range(56) for h in range(8, 22, 2)])
    r = rv.propose(exam(56), topics(3), g, CLOCK[0])
    check("full for 8 weeks: every event is seen", len(g.store) > 250 and "status=failed" in r, r)


def test_exam_today():
    fresh()
    check("exam today", "the exam is today" in rv.propose(exam(0), topics(3), Google(), CLOCK[0]))
    check("exam over", "already over" in rv.propose(exam(-1), topics(3), Google(), CLOCK[0]))
    g = Google()
    rv.propose(exam(1), topics(3), g, CLOCK[0])
    yes()
    check("exam tomorrow: all of it today", len(g.ours()) == 2 and all(s["start"].date() == TODAY
                                                                        for s in rv.current(today=TODAY)["sessions"]))


def test_far_away():
    fresh()
    g = Google()
    rv.propose(exam(150), topics(3), g, CLOCK[0])
    yes()
    first = rv.current(today=TODAY)["sessions"][0]["start"].date()
    check("five months off: the last eight weeks", first == day(150 - 56), first)


def test_no_google():
    fresh()
    r = rv.propose(exam(10), topics(3), None, CLOCK[0])
    plan = rv.current(today=TODAY)
    check("no Google: kept, not called booked", "status=done" in r and "booked=0" in r and "calendar_read=false" in r
          and "clash" in r and confirm._pending is None and not plan["booked"] and len(plan["sessions"]) == 4, r)
    check("and next_session says it isn't", rv.next_session(CLOCK[0])["booked"] is False)
    check("it can be cancelled", "status=done" in rv.cancel(None, CLOCK[0]) and rv.current(today=TODAY) is None)
    g = Google()
    g.down = True
    check("Google that doesn't answer is the same", "calendar_read=false" in rv.propose(exam(10), topics(3), g, CLOCK[0]))
    g.down = False
    rv.propose(exam(10), topics(3), g, CLOCK[0])
    yes()
    r = rv.propose(exam(10), topics(3), None, CLOCK[0])
    check("a booked plan isn't replaced blind", "status=failed" in r and rv.current(today=TODAY)["booked"], r)


def test_google_fails_half_way():
    fresh()
    g = Google()
    rv.propose(exam(10), topics(4), g, CLOCK[0])
    g.insert_limit = 2
    r = yes()
    ids = [s.get("event_id") for s in rv.current(today=TODAY)["sessions"]]
    check("says how many went in", r.startswith("status=unverified") and "booked=2" in r and "planned=5" in r, r)
    check("and keeps their ids", ids == ["new1", "new2", None, None, None], ids)
    g.insert_limit = None
    rv.propose(exam(10), topics(4), g, CLOCK[0])
    r = yes()
    check("again: all of it, nothing twice", "booked=5" in r and len(g.ours()) == 5, r)

    rv.propose(exam(10), topics(4), g, CLOCK[0])
    g.delete_limit = 1
    r = yes()
    check("stops while clearing the old plan: nothing new on top", r.startswith("status=unverified") and "removed=1" in r
          and len(g.ours()) == 4, r)
    g.delete_limit = 0
    r = rv.cancel(g, CLOCK[0])
    check("cancel that fails keeps the plan", r.startswith("status=unverified") and rv.current(today=TODAY) is not None, r)
    g.delete_limit = None
    rv.propose(exam(10), topics(4), g, CLOCK[0])
    g.insert_limit = 0
    check("none went in: failed", yes().startswith("status=failed"))
    rv.propose(exam(10), topics(4), g, CLOCK[0])
    g.down, before = True, dict(g.store)
    try:
        yes()
        check("unreachable at the yes", False)
    except OSError:                          # core.confirm turns it into status=failed
        check("unreachable at the yes: nothing touched", g.store == before)


def test_clash_at_the_yes():
    fresh()
    g = Google()
    rv.propose(exam(10), topics(4), g, CLOCK[0])
    first = rv.build(topics(4), rv._free([], TODAY, day(9), CLOCK[0]), day(10), TODAY)[0][0]
    g.store["x"] = event("x", first["start"], first["end"], "Dentist")
    r = yes()
    check("a time taken since is left out and said", "booked=4" in r and "clashed=1" in r and len(g.ours()) == 4
          and len(rv.current(today=TODAY)["sessions"]) == 4, r)


def test_moved_by_hand():
    fresh()
    g = Google()
    rv.propose(exam(14), topics(5, {3}), g, CLOCK[0])
    yes()
    plan = rv.current(today=TODAY)
    s = next(s for s in plan["sessions"] if s["topics"] == ["T4"])
    ev = g.store[s["event_id"]]
    ev["start"], ev["end"] = {"dateTime": at(9, 20).isoformat()}, {"dateTime": at(9, 20, 50).isoformat()}
    CLOCK[0] = at(1, 7)                      # T1 has been
    r = rv.propose(exam(14), topics(5, {3}), g, CLOCK[0])
    check("the card says it stays", "STAYS WHERE YOU MOVED IT" in r and "Replaces" in r
          and "earlier_sessions_counted_as_done=1" in r, r)
    yes()
    names = Counter(e["summary"] for e in g.ours().values())
    check("moved one stays, once", ev["id"] in g.store and names["Revise: T4 (Optics)"] == 1, names)
    check("what has been isn't planned again", names["Revise: T1 (Optics)"] == 1, names)
    check("the rest is there once", names["Revise: T2 (Optics)"] == names["Revise: T5 (Optics)"] == 1
          and names["Revise: mixed self-test (Optics)"] == 1, names)
    spans = sorted((dt.datetime.fromisoformat(e["start"]["dateTime"]), dt.datetime.fromisoformat(e["end"]["dateTime"]))
                   for e in g.ours().values())
    check("nothing overlaps it", all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), spans)
    stored = [s["start"] for s in rv.current(today=TODAY)["sessions"] if s["topics"] == ["T4"]]
    check("the plan knows its new time", stored == [at(9, 20)], stored)
    rv.propose(exam(14), topics(5, {3}), g, CLOCK[0], missed=["T1"])
    yes()
    coming = [s for s in rv.current(today=TODAY)["sessions"] if s["start"] > CLOCK[0] and s["topics"] == ["T1"]]
    check("'I didn't do the first one' brings it back", len(coming) == 1, coming)
    rv.cancel(g, CLOCK[0])
    check("cancel leaves the moved one", ev["id"] in g.store and len(g.ours()) == 2, list(g.ours()))


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
