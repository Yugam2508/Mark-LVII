"""
Offline tests for the world clock:  python -m plugins._tests_world_clock

The rules' sentences are checked by the shared cases (core/quick_commands_cases.json, core/_speed_tests.py);
these cover the places, daylight saving, the plugin's conversions and saving the home time zone.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from unittest import mock
from zoneinfo import ZoneInfo

from core import world_time as wt
from plugins import world_clock as wc

FAILS: list[str] = []
SG = ZoneInfo("Asia/Singapore")


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def test_every_place_is_a_real_zone():
    places, names = wt._table()
    bad = [k for k, z in places.items() if wt.find(k) is None or wt.find(k).zone != z]
    check("every place in world_places.json resolves to its zone", not bad and len(places) > 150, bad)
    check("every name belongs to a place", set(names) <= set(places), set(names) - set(places))
    check("keys are lower case and plain", all(k == wt._key(k, suffix=False) for k in places), [k for k in places if k != wt._key(k, suffix=False)])


def test_finding_places():
    check("words around a place", wt.find("the UK time").name == "the UK" and wt.find("Mumbai's").zone == "Asia/Kolkata")
    check("an IANA city", wt.find("Reykjavik").zone == "Atlantic/Reykjavik" and wt.find("ho chi minh").zone == "Asia/Ho_Chi_Minh")
    check("accents", wt.find("São Paulo").zone == "America/Sao_Paulo")
    check("not a place", wt.find("a mess") is None and wt.find("") is None and wt.find("x" * 60) is None)
    check("a zone's friendly name", wt.name_for("Asia/Kolkata") == "India" and wt.name_for("Atlantic/Reykjavik") == "Reykjavik")


def test_gaps():
    check("whole, half and odd hours", [wt.gap(m) for m in (60, 480, -150, 30, 345, 45)] ==
          ["1 hour", "8 hours", "2 and a half hours", "half an hour", "5 hours 45 minutes", "45 minutes"])


def test_daylight_saving():
    july = dt.datetime(2026, 7, 1, 14, 30)
    check("London is 7 hours behind in summer", wt.time_in(wt.find("London"), july, SG) == "It's 7:30 AM in London, 7 hours behind.")
    check("Sydney is 2 hours ahead in winter", wt.time_in(wt.find("Sydney"), july, SG) == "It's 4:30 PM in Sydney, 2 hours ahead.")


def test_plugin():
    now = dt.datetime.now()
    with mock.patch.object(wt, "home", return_value=wt.find("Singapore")):
        got = wc.run({"action": "convert", "time": "01:00", "from": "Singapore", "to": "Ahmedabad", "date": "2026-12-25"})
        check("between two places", got == "1 AM in Singapore is 10:30 PM the day before in Ahmedabad.", got)
        got = wc.run({"action": "convert", "time": "9pm", "from": "home", "to": "Zurich", "date": "2027-06-01"})
        check("from home, in summer time", got == "9 PM in Singapore is 3 PM in Zurich.", got)
        check("home is said", wc.run({"action": "home"}) == "Home is Singapore (Asia/Singapore).")
        check("time at home", "Singapore" in wc.run({"action": "time", "place": "home"}))
        check("unknown place", "don't know the time zone of Narnia" in wc.run({"action": "time", "place": "Narnia"}))
        check("bad time", "couldn't read the time" in wc.run({"action": "convert", "time": "teatime", "to": "London"}))
        check("time now in a place", wc.run({"action": "time", "place": "Tokyo"}).startswith("It's "), now)
    with mock.patch.object(wt, "home", return_value=None):
        check("no home yet", wc.run({"action": "time", "place": "home"}) == wt.NO_HOME)


def test_saving_home():
    store: dict = {}
    with mock.patch("memory.config_manager.get_plugin_config", side_effect=lambda ns: dict(store.get(ns, {}))), \
         mock.patch("memory.config_manager.save_plugin_config", side_effect=lambda ns, v: store.setdefault(ns, {}).update(v)):
        got = wc.run({"action": "home", "place": "Ahmedabad"})
        check("saved and read back", got == "Home is Ahmedabad now (Asia/Kolkata)." and wt.home() == wt.Place("Ahmedabad", "Asia/Kolkata"),
              json.dumps(store))
        check("a bad place saves nothing", "don't know" in wc.run({"action": "home", "place": "Narnia"}) and wt.home().name == "Ahmedabad")


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed: {FAILS}" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
