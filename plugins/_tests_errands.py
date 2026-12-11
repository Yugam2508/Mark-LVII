"""
Offline tests for errands:  python -m plugins._tests_errands

A temporary folder stands in for "JARVIS Life/", geocoding returns fixed points,
the model is stubbed to return None (so the regex parser is tested) and the
clock is fixed. Nothing real is read, written or fetched.
"""
from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp                       # before the plugin touches the store

from plugins import errands as er                 # noqa: E402

FAILS: list[str] = []
NOW = dt.datetime(2026, 12, 11, 14, 0)            # a Friday
er._now = lambda: NOW
er.PREFETCH = False
er._model_parse = lambda phrase, today: None
er._cfg = lambda: {"home": "Home", "country": "sg", "speed_kmh": 25.0, "stop_min": 12.0}

# A line of places along the equator, about 1.1 km apart per 0.01 degree.
POINTS = {"home": (1.30, 103.80), "a mart": (1.30, 103.81), "b post": (1.30, 103.82),
          "c bank": (1.30, 103.83), "far shop": (1.30, 104.50), "jurong point": (1.30, 103.825)}
CALLS: list[str] = []


def fake_fetch(place, country="sg", near=None):
    CALLS.append(place)
    return POINTS.get(place.strip().lower())


er._fetch_geocode = fake_fetch


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def reset():
    er._save({"errands": [], "geocache": {}})


def test_parse():
    today = NOW.date()
    r = er.parse_errand_fallback("buy stamps at the post office before Friday", today)
    check("fallback text", "stamps" in r["text"].lower(), str(r))
    check("fallback place", "post office" in r["place"].lower(), str(r))
    check("fallback due", bool(r["due"]), str(r))
    r = er.parse_errand_fallback("urgent: return the parcel", today)
    check("fallback priority", r["priority"] == "high", str(r))
    check("parse_date tomorrow", er.parse_date("tomorrow", today) == today + dt.timedelta(days=1))


def test_hours():
    fri2pm = NOW
    check("simple hours open", er.open_state("09:00-21:00", fri2pm)[0] is True)
    check("weekday hours closed sat",
          er.open_state("Mon-Fri 08:30-17:00", dt.datetime(2026, 12, 12, 10, 0))[0] is False)
    check("9-5 means 5pm", er.open_state("9-5", dt.datetime(2026, 12, 11, 16, 30))[0] is True)
    check("overnight tail", er.open_state("18:00-02:00", dt.datetime(2026, 12, 12, 1, 0))[0] is True)
    check("24 hours", er.open_state("24 hours", dt.datetime(2026, 12, 12, 3, 0))[0] is True)
    check("unknown hours", er.open_state("whenever", fri2pm) == (None, None))
    st, left = er.open_state("09:00-14:30", fri2pm)
    check("minutes to close", st is True and left == 30, str(left))


def test_crud():
    reset()
    er.add(text="buy milk", place="A Mart")
    er.add(text="post letter", place="B Post", hours="09:00-17:00")
    er.add(text="renew domain")
    check("three open", len(er.open_errands()) == 3)
    out = er.run({"action": "done", "query": "milk"})
    check("done by fuzzy text", len(er.open_errands()) == 2, out)
    out = er.run({"action": "remove", "query": "domain"})
    check("remove", len(er.open_errands()) == 1 and len(er._load()["errands"]) == 2, out)
    out = er.run({"action": "list"})
    check("list mentions letter", "letter" in out, out)
    try:
        er.add(text="x", hours="banana o'clock")
        check("bad hours rejected", False)
    except ValueError:
        check("bad hours rejected", True)


def test_route():
    reset()
    er.add(text="c", place="C Bank")
    er.add(text="a", place="A Mart")
    er.add(text="b", place="B Post")
    res = er.plan(start="Home", now=NOW)
    order = [r["errand"]["place"] for r in res["stops"]]
    check("route is geometric order", order == ["A Mart", "B Post", "C Bank"], str(order))
    check("routed with km", res["routed"] and 2.5 < res["km"] < 4.0, str(res["km"]))
    # A shop that will have closed by the time we get there
    reset()
    er.add(text="a", place="A Mart")
    er.add(text="late", place="Far Shop", hours="09:00-14:30")
    res = er.plan(start="Home", now=NOW)
    flags = {r["errand"]["place"]: r["flag"] for r in res["stops"]}
    check("closed on arrival flagged", flags.get("Far Shop") in ("closed", "closing"), str(flags))
    # Nothing locatable: order kept, no crash
    reset()
    er.add(text="x", place="Nowhere Land")
    res = er.plan(start="Home", now=NOW)
    check("unlocated kept", len(res["stops"]) == 1 and res["note"], str(res))
    out = er.run({"action": "plan"})
    check("plan via run is a string", isinstance(out, str) and out, out)


def test_near():
    reset()
    er.add(text="post letter", place="B Post")
    er.add(text="far", place="Far Shop")
    hits, located = er.near("Jurong Point")
    places = [e["place"] for e, _ in hits]
    check("near finds within 1.5 km", located and places == ["B Post"], str(places))


def test_briefing():
    reset()
    er.add(text="pay bill", due="today")
    er.add(text="return book", place="Library", due="2026-12-09")
    er.add(text="someday", due="2027-01-30")
    lines = er.briefing_lines(NOW.date())
    check("briefing overdue first", lines and lines[0].startswith("Overdue"), str(lines))
    check("briefing two lines", len(lines) == 2, str(lines))
    ml = er.mission_line(NOW.date())
    check("mission line", ml and "3 open" in ml[0] and "1 overdue" in ml[0] and "1 due today" in ml[0], str(ml))
    reset()
    check("mission line empty", er.mission_line(NOW.date()) == [])


def test_never_raises():
    for p in (None, {}, {"action": None}, {"action": "add"}, {"action": "done"}, {"action": "near"},
              {"action": "teleport"}, {"action": "add", "text": "x", "due": "the 45th of Smarch"},
              {"action": "plan", "when": "yesterday-ish"}):
        try:
            out = er.run(p)
            check(f"run({p}) returns str", isinstance(out, str) and bool(out))
        except Exception as e:
            check(f"run({p}) returns str", False, repr(e))


if __name__ == "__main__":
    for t in (test_parse, test_hours, test_crud, test_route, test_near, test_briefing, test_never_raises):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    raise SystemExit(1 if FAILS else 0)
