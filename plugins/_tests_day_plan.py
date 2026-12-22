"""
Offline tests for "plan my day":  python -m plugins._tests_day_plan

A temporary folder stands in for "JARVIS Life/" and a small fake for Google Calendar.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import _day_plan as dp          # noqa: E402
from plugins import calendar_control as cal  # noqa: E402
from plugins import my_day                   # noqa: E402

cal._hours = lambda: (dt.time(8, 0), dt.time(22, 0))
FAILS: list[str] = []
DAY = dt.date.today() + dt.timedelta(days=1)


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def at(h, m=0, day=DAY):
    return dt.datetime.combine(day, dt.time(h, m)).astimezone()


def task(title, minutes, rank=0):
    return {"title": title, "minutes": minutes, "rank": rank, "source": "you"}


class Google:
    """events().list/insert/delete with the same shapes Google returns."""
    def __init__(self, events=()):
        self.store = {e["id"]: e for e in events}
        self.n, self.fail_after = 0, None

    def events(self): return self
    def list(self, timeMin, timeMax, **_kw):
        lo, hi = dt.datetime.fromisoformat(timeMin), dt.datetime.fromisoformat(timeMax)
        self._r = {"items": sorted((e for e in self.store.values()
                                    if lo <= dt.datetime.fromisoformat(e["start"]["dateTime"]) < hi),
                                   key=lambda e: e["start"]["dateTime"])}
        return self
    def insert(self, calendarId, body):
        if self.fail_after is not None and self.n >= self.fail_after:
            raise OSError("network gone")
        self.n += 1
        ev = dict(body, id=f"new{self.n}")
        self.store[ev["id"]] = ev
        self._r = ev
        return self
    def delete(self, calendarId, eventId):
        self._r = self.store.pop(eventId)
        return self
    def execute(self): return self._r


def event(i, title, a, b):
    return {"id": i, "summary": title, "start": {"dateTime": a.isoformat()}, "end": {"dateTime": b.isoformat()}}


def no_overlap(blocks):
    return all(a["end"] <= b["start"] for a, b in zip(blocks, blocks[1:]))


def test_parse():
    got = [(t["title"], t["minutes"]) for t in dp.parse_tasks(
        "thesis 2h; gym for 45 min, call Mum; 1.5 hours of reading; half an hour of guitar; 1h30 lab report; email 3 people; read 2h 3 papers")]
    check("tasks", got == [("thesis", 120), ("gym", 45), ("call Mum", 45), ("reading", 90), ("guitar", 30),
                           ("lab report", 90), ("email 3 people", 45), ("read 3 papers", 120)], got)


def test_build():
    slots = [(at(8), at(10)), (at(11), at(22))]
    blocks, left = dp.build([task("Email", 20, 1), task("Thesis", 180), task("Gym", 60, 2), task("Call", 15, 1)], slots)
    check("everything fits", not left, left)
    check("nothing overlaps", no_overlap(blocks), blocks)
    check("deep work first", blocks[0]["title"] == "Thesis" and blocks[0]["start"] == at(8))
    check("long work is split at 90 min", [int((b["end"] - b["start"]).total_seconds() / 60)
                                           for b in blocks if b["title"] == "Thesis"] == [90, 90])
    gym = next(b for b in blocks if b["title"] == "Gym")
    check("training at 17:00", gym["start"] == at(17), gym)
    check("lunch is kept free", all(b["end"] <= at(12, 30) or b["start"] >= at(13, 15) for b in blocks), blocks)
    inside = all(any(a <= b["start"] and b["end"] <= z for a, z in slots) for b in blocks)
    check("inside the free time", inside)
    blocks, left = dp.build([task("Big", 300), task("Bigger", 300, 1)], slots)
    total = sum((b["end"] - b["start"]).total_seconds() / 60 for b in blocks)
    check("no more than seven hours", total == dp.MAX_WORK and left == [{**task("Bigger", 300, 1), "minutes": 180}],
          (total, left))
    blocks, left = dp.build([task("Meeting prep", 45)], [(at(9), at(9, 30))])
    check("a short job isn't cut up", not blocks and left[0]["minutes"] == 45)
    blocks, left = dp.build([task("Thesis", 120)], [(at(9), at(9, 50))])
    check("long work takes what there is, and says the rest", len(blocks) == 1 and left[0]["minutes"] == 70, left)
    check("no time at all", dp.build([task("x", 30)], []) == ([], [task("x", 30)]))


def test_random():
    import random
    rnd = random.Random(3)
    bad = 0
    for _ in range(400):
        slots, t = [], at(8)
        while t < at(21):
            a = t + dt.timedelta(minutes=rnd.randrange(0, 90, 5))
            b = a + dt.timedelta(minutes=rnd.randrange(15, 240, 5))
            if b > at(22):
                break
            slots.append((a, b))
            t = b
        tasks = [task(f"{rnd.choice(['Run', 'Write', 'Read'])} {i}", rnd.randrange(10, 240, 5), rnd.randrange(3))
                 for i in range(rnd.randrange(1, 9))]
        blocks, left = dp.build(tasks, slots)
        placed = sum((b["end"] - b["start"]).total_seconds() / 60 for b in blocks)
        ok = no_overlap(blocks) and all(any(a <= b["start"] and b["end"] <= z for a, z in slots) for b in blocks) \
            and placed + sum(t["minutes"] for t in left) == sum(t["minutes"] for t in tasks)
        bad += not ok
    check("400 random days: no overlap, no lost minutes", bad == 0, bad)


def test_tool():
    dp._todos = dp._deadlines = dp._practice = lambda day: []
    g = Google([event("m", "Lecture", at(9), at(11))])
    dp._svc = lambda: g
    run = lambda **a: my_day.run({"day": "tomorrow", **a})
    check("nothing to plan: asks", "status=ask" in run(action="plan"))
    r = run(action="plan", tasks="thesis 2h; call Mum 15 min")
    blocks, _ = dp.load(DAY)
    check("planned", "status=done" in r and "calendar_read=true" in r and len(blocks) == 3, r)
    check("around the lecture, with a gap", all(b["end"] <= at(8, 50) or b["start"] >= at(11, 10) for b in blocks), blocks)
    check("nothing booked until asked", len(g.store) == 1)
    r = run(action="book")
    check("booked", "booked=3" in r and len(g.store) == 4, r)
    check("booking twice doesn't double", "booked=0" in run(action="book") and len(g.store) == 4)
    mine = next(e for e in g.store.values() if e["summary"] == "call Mum")
    mine["start"]["dateTime"], mine["end"]["dateTime"] = at(20).isoformat(), at(20, 15).isoformat()
    run(action="replan", tasks="gym 1h")
    names = sorted(e["summary"] for e in g.store.values())
    check("replan keeps what the user moved, and the lecture",
          mine["id"] in g.store and "Lecture" in names and "gym" in names and names.count("thesis") == 2 and names.count("call Mum") == 1, names)
    blocks, _ = dp.load(DAY)
    check("moved block counts as busy", all(b["end"] <= at(19, 50) or b["start"] >= at(20, 25) for b in blocks), blocks)
    r = run(action="clear")
    check("clear removes only ours", sorted(e["summary"] for e in g.store.values()) == ["Lecture", "call Mum"], r)

    run(action="plan", tasks="a 30 min; b 30 min; c 30 min")
    g.fail_after = g.n + 1
    r = run(action="book")
    check("half-booked is not called done", "status=failed" in r, r)
    g.fail_after = None
    r = run(action="book")
    check("and carries on without doubles", "booked=2" in r and len(g.store) == 5, r)
    dp._svc = lambda: None
    check("replan without Google leaves a booked plan alone", "status=failed" in run(action="replan", tasks="d 1h"))
    dp.save(DAY, [], [])
    r = run(action="plan", tasks="d 1h")
    check("without a calendar it says so", "calendar_read=false" in r and "clash" in r, r)


def test_carry_over():
    now = at(12)
    blocks = [{"title": "Thesis", "start": at(9), "end": at(10, 30)}, {"title": "Email", "start": at(10, 40), "end": at(11)},
              {"title": "Thesis", "start": at(11, 30), "end": at(13)}, {"title": "Gym", "start": at(17), "end": at(18)}]
    keep, again = dp.carry_over(blocks, [], now)
    check("ended = done, running = what's left", len(keep) == 2 and [(t["title"], t["minutes"]) for t in again]
          == [("Thesis", 60), ("Gym", 60)], again)
    keep, again = dp.carry_over(blocks, [task("Call", 15)], now, "email")
    check("what they say didn't happen comes back", {t["title"]: t["minutes"] for t in again}
          == {"Email": 20, "Thesis": 60, "Gym": 60, "Call": 15}, again)
    keep, again = dp.carry_over(blocks, [], now, "everything")
    check("everything", not keep and sum(t["minutes"] for t in again) == 260, again)


def test_sources():
    import importlib
    importlib.reload(dp)
    from plugins import practice_log as pl
    d = dt.date(2026, 12, 25)   # Friday
    store.save(pl.FILE, {"targets": {"swim": {"per_week": 3}, "guitar": {"per_week": 1}}, "sessions": [
        {"date": "2026-12-22", "activity": "swim", "minutes": 42}, {"date": "2026-12-23", "activity": "guitar", "minutes": 30}]})
    got = dp._practice(d)
    check("targets you're behind on, at your usual length", [(t["title"], t["minutes"]) for t in got] == [("Swim", 40)], got)
    dp._todos = lambda day: [dict(task("Finish the thesis chapter", 30, 1), source="to-do")]
    dp._deadlines = lambda day: 1 / 0
    got = [t["title"] for t in dp.collect(d, "thesis 2h")]
    check("said twice, planned once; a broken source is skipped", got == ["thesis", "Swim"], got)


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
