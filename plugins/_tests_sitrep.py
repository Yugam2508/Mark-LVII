"""
Offline tests for sitrep:  python -m plugins._tests_sitrep

Sources are replaced with fakes (one slow, one broken) so nothing real is read.
"""
from __future__ import annotations

import time

from plugins import sitrep as sr

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def slow():
    time.sleep(3)
    return [(3, "SLOW", "never seen")]


def broken():
    raise RuntimeError("no network")


FAKE = {"weather": lambda: [(1, "WEATHER", "Singapore: partly cloudy, 31°C"),
                            (2, "WEATHER", "Rain likely from 16:00")],
        "leave": lambda: [(3, "TRAVEL", "Leave in 10 min for Lab meeting")],
        "slow": slow, "broken": broken, "empty": lambda: None}


def test_gather():
    t = time.monotonic()
    items = sr.gather(timeout=1.0, sources=FAKE)
    check("deadline respected", time.monotonic() - t < 2.0)
    check("slow and broken skipped", [i[1] for i in items] == ["TRAVEL", "WEATHER", "WEATHER"], str(items))
    check("ranked", items[0][0] == 3)
    check("condition red", sr.condition(items) == "RED")
    check("condition amber", sr.condition(items[1:]) == "AMBER")
    check("condition green", sr.condition([]) == "GREEN")
    b = sr.board(items)
    check("board", "CONDITION RED" in b and "Lab meeting" in b, b)


def test_run():
    sr.SOURCES = FAKE
    out = sr.run({})
    check("run says condition", "RED" in out and "Lab meeting" in out and "UNTRUSTED" in out, out)
    out = sr.run({"focus": "systems"})
    check("focus filters", "GREEN" in out, out)
    sr.SOURCES = {}
    out = sr.run(None)
    check("nothing = all quiet", "nothing needs attention" in out, out)
    snap = sr.snapshot(timeout=0.5)
    check("snapshot shape", set(snap) == {"time", "condition", "items"})


def test_real_leave_and_deadlines():
    import datetime as dt
    from unittest import mock

    from plugins import deadline_radar, travel_advisor
    trip = {"title": "Lab meeting", "mode": "transit", "rain": "",
            "leave_at": dt.datetime.now().astimezone() + dt.timedelta(minutes=10, seconds=30)}
    with mock.patch.object(travel_advisor, "next_leave", lambda **kw: trip):
        out = sr.src_leave()
    check("says when to leave", out[0][0] == 3 and "Leave in 10 min for Lab meeting" in out[0][2], str(out))
    now = deadline_radar._now()
    rows = [{"title": t, "due": now + dt.timedelta(hours=h)} for t, h in (("Past", -5.5), ("Soon", 5.5))]
    with mock.patch.object(deadline_radar, "upcoming", lambda **kw: rows), \
            mock.patch.object(deadline_radar, "_due", lambda r: r["due"]):
        past, soon = sr.src_deadlines()
    check("a passed deadline is no alarm", past == (2, "DEADLINE", "Past — was due 5 h ago"), str(past))
    check("one today is", soon[0] == 3 and soon[2].endswith(" left"), str(soon))


if __name__ == "__main__":
    for t in (test_gather, test_run, test_real_leave_and_deadlines):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    raise SystemExit(1 if FAILS else 0)
