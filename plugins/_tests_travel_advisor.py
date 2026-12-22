"""
Offline tests for travel_advisor:  python -m plugins._tests_travel_advisor

A temporary folder stands in for "JARVIS Life/", settings live in a dict, and
geocoding, routing, weather, calendar and notify are all stubs, so nothing real
is read, written, fetched or said.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
import types
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp                       # before the plugin touches the store

from plugins import travel_advisor as ta          # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8), "SGT")
NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=TZ)
FAILS: list[str] = []

SETTINGS: dict = {}
ta._setting = lambda key, default: SETTINGS.get(key, default)
ta._save_setting = lambda key, value: SETTINGS.__setitem__(key, value)
ta._now = lambda: NOW

PLACES = {"home": {"lat": 1.3150, "lon": 103.7650, "name": "Home"},
          "lab": {"lat": 1.2966, "lon": 103.7764, "name": "NUS Lab"}}
CALLS = {"nominatim": 0, "osrm": 0, "notify": []}
RAIN: dict = {"prob": 10}
EVENTS: list = []


def fake_nominatim(address):
    CALLS["nominatim"] += 1
    return dict(PLACES[address.lower()]) if address.lower() in PLACES else None


def fake_osrm(a, b, profile="driving"):
    CALLS["osrm"] += 1
    return 900.0, 6000.0                          # 15 min, 6 km by road


def broken(*a, **k):
    raise OSError("network blocked")


ta.nominatim = fake_nominatim
ta.osrm = fake_osrm
ta.rain_prob = lambda lat, lon, when: RAIN["prob"]
ta.calendar_events = lambda start, end: [e for e in EVENTS if start <= e["start"] < end]

fake_addons = types.ModuleType("core.addons")
fake_addons.notify = lambda title, text, instruction, **kw: CALLS["notify"].append((title, text, instruction, kw)) or "said"
import core  # noqa: E402
sys.modules["core.addons"] = fake_addons
core.addons = fake_addons
fake_watch = types.ModuleType("plugins.agent_watch")
fake_watch._cfg = lambda: {"run_here": True}
import plugins  # noqa: E402
sys.modules["plugins.agent_watch"] = fake_watch
plugins.agent_watch = fake_watch


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def reset():
    SETTINGS.clear()
    SETTINGS["home"] = "home"
    RAIN["prob"] = 10
    EVENTS.clear()
    CALLS["notify"].clear()
    store.save(ta.STATE_FILE, {"sent": {}})
    store.save(ta.CACHE_FILE, {"geo": {}})


def test_math():
    reset()
    check("transit estimate 15 min drive -> 32", ta.transit_minutes(15) == 32, str(ta.transit_minutes(15)))
    arrive = dt.datetime(2026, 12, 11, 14, 0, tzinfo=TZ)
    p = ta.plan("home", "lab", arrive, "transit")
    check("transit minutes", p["minutes"] == 32, str(p["minutes"]))
    check("leave-by = arrive - travel - buffer", p["leave_at"] == dt.datetime(2026, 12, 11, 13, 18, tzinfo=TZ),
          str(p["leave_at"]))
    check("transit labelled estimate", p["travel"]["estimate"] and not p["travel"]["rough"])
    p = ta.plan("home", "lab", arrive, "drive", buffer=0)
    check("drive uses OSRM time", p["minutes"] == 15 and p["leave_at"].strftime("%H:%M") == "13:45", str(p))
    p = ta.plan("home", "lab", arrive, "walk", buffer=0)
    check("walk = road km at 4.8 km/h", p["minutes"] == 75, str(p["minutes"]))
    p = ta.plan("home", "lab", arrive, "cycle", buffer=0)
    check("cycle = road km at 15 km/h", p["minutes"] == 24, str(p["minutes"]))
    check("geocode is cached", CALLS["nominatim"] == 2, str(CALLS["nominatim"]))
    check("lat,lon accepted without lookup", ta.geocode("1.3, 103.8")["lat"] == 1.3)


def test_rain():
    reset()
    RAIN["prob"] = 80
    arrive = dt.datetime(2026, 12, 11, 14, 0, tzinfo=TZ)
    p = ta.plan("home", "lab", arrive, "transit")
    check("rain adds 5 min on transit", p["leave_at"].strftime("%H:%M") == "13:13", str(p["leave_at"]))
    check("rain note mentions umbrella", "umbrella" in p["rain"] and "80%" in p["rain"], p["rain"])
    p = ta.plan("home", "lab", arrive, "drive")
    check("no extra minutes by car", p["leave_at"].strftime("%H:%M") == "13:35" and "umbrella" in p["rain"], str(p))
    RAIN["prob"] = None
    p = ta.plan("home", "lab", arrive, "transit")
    check("unknown weather = no note", p["rain"] == "")


def test_fallback():
    reset()
    ta.osrm = broken
    try:
        t = ta.travel(PLACES["home"], PLACES["lab"], "drive")
        km = ta.haversine_km(PLACES["home"], PLACES["lab"])
        check("haversine sane", 2.3 < km < 2.6, str(km))
        check("fallback is rough straight-line", t["rough"] and t["source"] == "straight-line", str(t))
        check("fallback minutes from 30 km/h", t["minutes"] == 7, str(t))
        check("label says rough", "rough" in ta.label(t))
        out = ta.run({"action": "eta", "destination": "lab", "mode": "drive"})
        check("eta still answers offline", out.startswith("status=done") and "rough" in out, out)
    finally:
        ta.osrm = fake_osrm
    ta.nominatim = broken
    try:
        store.save(ta.CACHE_FILE, {"geo": {}})
        out = ta.run({"action": "eta", "destination": "lab"})
        check("geocode offline = failed, no raise", out.startswith("status=failed"), out)
    finally:
        ta.nominatim = fake_nominatim


def test_parse():
    check("6pm", ta.parse_arrive("6pm", NOW).strftime("%d %H:%M") == "11 18:00")
    check("18:30", ta.parse_arrive("18:30", NOW).strftime("%d %H:%M") == "11 18:30")
    check("past time = tomorrow", ta.parse_arrive("9am", NOW).strftime("%d %H:%M") == "12 09:00")
    check("ISO", ta.parse_arrive("2026-12-13 08:15", NOW).strftime("%d %H:%M") == "13 08:15")
    for bad in ("", "whenever"):
        try:
            ta.parse_arrive(bad, NOW)
            check(f"rejects {bad!r}", False)
        except ValueError:
            check(f"rejects {bad!r}", True)


def test_calendar_and_alerts():
    reset()
    EVENTS.append({"id": "e1", "title": "Lab meeting", "location": "lab",
                   "start": dt.datetime(2026, 12, 11, 14, 0, tzinfo=TZ)})
    EVENTS.append({"id": "e0", "title": "Call", "location": "",
                   "start": dt.datetime(2026, 12, 11, 13, 0, tzinfo=TZ)})
    nl = ta.next_leave(NOW)
    check("next_leave finds located event", nl and nl["title"] == "Lab meeting"
          and nl["leave_at"].strftime("%H:%M") == "13:18" and nl["mode"] == "transit", str(nl))
    lines = ta.briefing_lines(NOW)
    check("briefing line", lines == ["Leave 13:18 for Lab meeting (transit ~32 min est.)"], str(lines))
    out = ta.run({"action": "leave_by"})
    check("leave_by uses calendar", "leave_at=13:18" in out and "UNTRUSTED" in out, out)

    check("no alert too early", ta.check_once(NOW) == 0 and not CALLS["notify"])
    RAIN["prob"] = 70
    at = dt.datetime(2026, 12, 11, 13, 5, tzinfo=TZ)     # leave-by 13:13 with rain, alert 10 min before
    check("alert fires", ta.check_once(at) == 1 and len(CALLS["notify"]) == 1)
    title, text, instr, kw = CALLS["notify"][0]
    check("alert content", title == "TIME TO LEAVE" and kw.get("kind") == "leave" and kw.get("urgent") and "Yugam" in instr
          and "UNTRUSTED" in instr and "umbrella" in instr, instr)
    check("dedupe: not twice", ta.check_once(at + dt.timedelta(minutes=3)) == 0 and len(CALLS["notify"]) == 1)
    SETTINGS["leave_alerts"] = False
    EVENTS[0]["start"] += dt.timedelta(minutes=30)       # moved event would re-alert...
    check("...but alerts off = silent", ta.check_once(at + dt.timedelta(minutes=30)) == 0)
    SETTINGS["leave_alerts"] = True
    fake_watch._cfg = lambda: {"run_here": False}
    check("other PC stays quiet", ta.check_once(at + dt.timedelta(minutes=30)) == 0)
    fake_watch._cfg = lambda: {"run_here": True}
    check("moved event alerts again", ta.check_once(at + dt.timedelta(minutes=30)) == 1)
    ta.calendar_events = broken
    try:
        check("calendar failure never crashes", ta.check_once(at) == 0 and ta.next_leave(at) is None
              and ta.briefing_lines(at) == [])
    finally:
        ta.calendar_events = lambda start, end: [e for e in EVENTS if start <= e["start"] < end]


def test_flight():
    reset()
    PLACES["airport terminal 3"] = PLACES["lab"]
    EVENTS.append({"id": "f", "title": "Flight SQ322 to London", "location": "Airport Terminal 3",
                   "start": dt.datetime(2026, 12, 11, 14, 0, tzinfo=TZ)})
    nl = ta.next_leave(NOW)
    check("two hours at the airport", nl and nl["leave_at"].strftime("%H:%M") == "11:28", str(nl))
    check("the alert comes in time", ta.check_once(dt.datetime(2026, 12, 11, 11, 20, tzinfo=TZ)) == 1)
    check("not every 'flight'", ta._early({"title": "Flight simulator night", "location": "Ben's place"}) == ta.buffer_minutes())


def test_run():
    reset()
    out = ta.run({"action": "leave_by", "destination": "lab", "arrive": "2pm"})
    check("leave_by explicit", "leave_at=13:18" in out and "travel_min=32" in out, out)
    out = ta.run({"action": "set_home", "home": "lab"})
    check("set_home saves", SETTINGS["home"] == "lab" and "found_on_map=true" in out, out)
    SETTINGS.pop("home")
    out = ta.run({"action": "eta", "destination": "lab"})
    check("no home = ask", out.startswith("status=ask"), out)
    SETTINGS["home"] = "home"
    out = ta.run({"action": "status"})
    check("status", out.startswith("status=done") and "home=home" in out, out)
    out = ta.run({"action": "leave_by", "destination": "atlantis", "arrive": "2pm"})
    check("unknown place = failed", out.startswith("status=failed"), out)
    out = ta.run({"action": "leave_by", "destination": "lab", "arrive": "sometime"})
    check("bad time = ask", out.startswith("status=ask"), out)
    out = ta.run({"action": "fly"})
    check("unknown action = failed", out.startswith("status=failed"), out)
    for params in (None, {}, {"action": None}, {"action": "eta", "destination": 5, "mode": "hovercraft"},
                   {"action": "leave_by", "mode": "rocket"}):
        try:
            r = ta.run(params)
            check(f"run({params}) returns str", isinstance(r, str))
        except Exception as e:
            check(f"run({params}) never raises", False, repr(e))
    ta.geocode, keep = broken, ta.geocode
    try:
        r = ta.run({"action": "eta", "destination": "lab"})
        check("crash inside = failed sentence", r.startswith("status=failed"), r)
    finally:
        ta.geocode = keep


if __name__ == "__main__":
    test_math()
    test_rain()
    test_fallback()
    test_parse()
    test_calendar_and_alerts()
    test_flight()
    test_run()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
