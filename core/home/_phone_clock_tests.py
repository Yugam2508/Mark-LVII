"""
Self-test for timed routines on the phone (core/home/phone_clock.py and what uses it):

    python -m core.home._phone_clock_tests

Temp files and a pretend phone only. The timetable made here is kept in phone_clock_example.json, which the phone
app's RoutineBookTest.kt reads, so that both sides mean the same by it. After a wanted change, write it anew with
`python -m core.home._phone_clock_tests write`.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from core import addons, hub_care, hub_role, phone_brain
from core.home import ac_state, link, phone_clock as P, service, store

_tmp = Path(tempfile.mkdtemp())
EXAMPLE = Path(__file__).with_name("phone_clock_example.json")
P.PATH, hub_care.PATH, ac_state.PATH, store.PATH = (_tmp / n for n in ("ran.json", "care.json", "ac.json", "routines.json"))
hub_care.GATHER_SECONDS = 3600

from plugins import ac_comfort as C, aircon as A, phone_control  # noqa: E402

C.PATH = _tmp / "plans.json"
A._path = lambda: _tmp / "timers.json"
A.codes = lambda: {"on": "a", "off": "b", "temp_24": "c", "temp_26": "d"}
link.client = lambda: False
hub_role.other = lambda *a, **k: OTHER[0]
addons.notify = lambda *a, **k: None
service._log = lambda t: None
OTHER: list = [None]
ASKED: list = []                                # what reached the phone: (action, args)
PHONE_RAN: set = set()                          # timed runs the pretend phone has done by itself
FAILS: list = []
NOW = dt.datetime(2026, 12, 23, 12, 0)          # a Wednesday


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {str(detail)[:600]}" if not cond else ""))
    if not cond:
        FAILS.append(name)


def fresh():
    for p in _tmp.glob("*.json"):
        p.unlink()
    hub_care._written.clear()
    hub_care._told.clear()
    ASKED.clear()
    PHONE_RAN.clear()
    OTHER[0] = None


def example() -> dict:
    fresh()
    store.save({
        "goodnight": {"steps": [{"type": "tool", "text": "AC to 26", "tool": "aircon", "args": {"action": "send", "command": "temp_26"}},
                                {"type": "tool", "text": "TV off", "tool": "ir_remote", "args": {"action": "press", "device": "tv", "button": "power"}},
                                {"type": "wait", "text": "wait 10 minutes", "seconds": 600},
                                {"type": "tool", "text": "phone on do not disturb", "tool": "phone_control", "args": {"action": "dnd", "on": True}},
                                {"type": "say", "text": "say good night", "speech": "Good night."},
                                {"type": "tool", "text": "lock the pc", "tool": "computer_settings", "args": {"action": "lock_screen"}}],
                      "phrases": ["good night"], "at": "23:30", "days": [1, 2, 3, 4, 5, 6, 7], "enabled": True},
        "pc only": {"steps": [{"type": "tool", "text": "lock the pc", "tool": "computer_settings", "args": {"action": "lock_screen"}}],
                    "phrases": [], "at": "22:00", "days": [1], "enabled": True},
        "paused": {"steps": [{"type": "tool", "text": "AC off", "tool": "aircon", "args": {"action": "send", "command": "off"}}],
                   "phrases": [], "at": "08:00", "days": [1, 2, 3, 4, 5], "enabled": False},
    })
    plan = {"command": "off", "at": "07:00", "days": [], "date": "", "if_above": None, "off": False}
    C.PATH.write_text(json.dumps({"plans": [{**plan, "id": "p1", "days": [0, 1, 2, 3, 4]}, {**plan, "id": "p2", "date": "2026-12-24"},
                                            {**plan, "id": "hot", "days": [0], "if_above": 30}, {**plan, "id": "off", "days": [0], "off": True}]}))
    A._save([{"id": "t1", "command": "temp_24", "at": "2026-12-23T14:15"}, {"id": "gone", "command": "on", "at": "2026-12-23T11:00"}])
    t = P.timetable(NOW)
    t.update(offset=28800, home=["192.168.1.0/24"])                    # the only parts that depend on this computer
    t["items"] = [i for i in t["items"] if i["name"] not in store.TEMPLATES or i["id"] == "routine:goodnight"]
    return t


def test_timetable():
    print("the timetable")
    t = example()
    ids = {i["id"]: i for i in t["items"]}
    check("what the phone can do, and nothing else", {"routine:goodnight", "routine:paused", "plan:p1", "plan:p2", "ac:t1"} == set(ids), sorted(ids))
    check("a paused routine has no time", "at" not in ids["routine:paused"])
    check("a step only the PC can do is named", ids["routine:goodnight"]["steps"][-1] == {"text": "lock the pc", "pc": True}, ids["routine:goodnight"])
    check("Monday is 1 on the phone", ids["plan:p1"]["days"] == [1, 2, 3, 4, 5], ids["plan:p1"])
    check("the same as the phone's example", json.loads(EXAMPLE.read_text(encoding="utf-8")) == t, t)
    check("the phone gets it with its memory", "timed" in phone_brain._timed())
    OTHER[0] = "desktop"
    check("not from a laptop with a hub", P.timetable(NOW) is None and "timed" not in phone_brain._timed())


def phone(kind, args=None, _timeout=0):
    """The phone, as Routines.answer in the app: what it did itself it doesn't do again."""
    due = (args or {}).get("due", "")
    if due in PHONE_RAN:
        return {"ok": True, "text": "The phone did this by itself, on time", "data": {"already": True}}
    ASKED.append((kind, dict(args or {})))
    return {"ok": True, "text": "", "data": {}}


def test_never_twice():
    print("never twice")
    now = dt.datetime.now().replace(second=0, microsecond=0)
    soon = (now - dt.timedelta(minutes=5)).isoformat(timespec="minutes")
    real, A.send_raw = A.send_raw, lambda code, command="": phone("ir_send", {"code": code, "ac": command, "due": P.current()})
    try:
        for by_phone in (False, True):
            fresh()
            A._save([{"id": "t", "command": "temp_24", "at": soon}])
            if by_phone:
                PHONE_RAN.add(f"ac:t@{soon}")
            A._tick(now)
            check(f"an AC timer, phone {'did it' if by_phone else 'did not'}", len(ASKED) == (0 if by_phone else 1) and A._load() == [], (ASKED, A._load()))
            check("  its name goes along", by_phone or ASKED[0][1]["due"] == f"ac:t@{soon}", ASKED)
            check("  and the AC's state isn't dated now", not by_phone or ac_state.state()["since"] is None, ac_state.state())
        fresh()
        A._save([{"id": "t", "command": "temp_24", "at": soon}])
        P.mark(f"ac:t@{soon}")
        A._tick(now)
        check("known from the phone's report: not even asked", ASKED == [] and A._load() == [], ASKED)
    finally:
        A.send_raw = real


def test_report():
    print("what the phone reports")
    fresh()
    due = "routine:goodnight@2026-12-22T23:30"
    hub_care.missed("goodnight", "'goodnight' was missed", None, due=due)
    at = dt.datetime(2026, 12, 22, 23, 30, 5).timestamp()
    run = {"due": due, "finished": True, "results": [{"text": "AC to 26", "ok": True, "note": "", "ac": "temp_26", "at": at},
                                                     {"text": "lock the pc", "ok": False, "note": "needs your PC", "at": at}]}
    said = []
    before, service.record_run = service.record_run, lambda *a: said.append(a)
    try:
        P.heard([{**run, "finished": False, "results": []}])
        check("begun: nothing was missed after all", hub_care.notes() == [] and P.ran(due) and said == [], (hub_care.notes(), said))
        P.heard([run])
        check("finished: in the history", len(said) == 1 and said[0][0] == "goodnight" and "phone" in said[0][1], said)
        check("the AC is known to be on 26 since then", ac_state.state().get("temp") == 26 or "26" in str(ac_state.state()), ac_state.state())
        P.heard([run])
        check("the same report again is no news", len(said) == 1, said)
        P.heard([None, "x", {"due": 5}, {"due": "delete:all@x"}, {"due": "routine:x@2026", "results": "no"}] * 30)
        P.heard("nonsense")
        check("nonsense is ignored", not P.ran("delete:all@x"))
    finally:
        service.record_run = before


def test_due_goes_along():
    print("every request of a timed run carries its name")
    check("nothing outside one", P.current() == "")
    before, phone_control._dashboard = phone_control._dashboard, lambda: SimpleNamespace(call_phone_sync=phone)
    try:
        ASKED.clear()
        phone_control.phone("dnd", {"on": True})
        with P.during("routine:x@2026-12-23T23:30"):
            phone_control.phone("dnd", {"on": True})
        check("the phone is told which run it is", [a[1].get("due") for a in ASKED] == [None, "routine:x@2026-12-23T23:30"], ASKED)
    finally:
        phone_control._dashboard = before
    with P.during("a@1"):
        with P.during("b@2"):
            check("the inner one", P.current() == "b@2")
        check("and back", P.current() == "a@1")
        other = []
        t = threading.Thread(target=lambda: other.append(P.current()))
        t.start()
        t.join()
        check("other threads have nothing to do with it", other == [""])


if __name__ == "__main__":
    if sys.argv[1:] == ["write"]:
        EXAMPLE.write_text(json.dumps(example(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        sys.exit(0)
    for f in (test_timetable, test_never_twice, test_report, test_due_goes_along):
        f()
    for t in threading.enumerate():
        if isinstance(t, threading.Timer):
            t.cancel()
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' failed'}")
    sys.exit(1 if FAILS else 0)
