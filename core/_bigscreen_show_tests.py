"""
Self-test for core/bigscreen_show.py: the presentations made from what Jarvis knows.

    python -m core._bigscreen_show_tests

Invented data, injected clocks, a temporary folder. No network, no real user data.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import bigscreen as bs  # noqa: E402
from core import bigscreen_show as show  # noqa: E402

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 23, 13, 18, tzinfo=UTC)
KINDS = {"opening", "agenda", "weather", "list", "mission", "papers", "moves", "message"}


def _at(h: int, m: int = 0, days: int = 0) -> dt.datetime:
    return NOW.replace(hour=h, minute=m) + dt.timedelta(days=days)


def _ev(title: str, start=None, end=None, place: str = "") -> dict:
    return {"title": title, "place": place, "start": start, "end": end}


def _forecast(now: dt.datetime = NOW, wet: dict | None = None, code: int = 3, offset: int = 0, hour_code: int = 61) -> dict:
    """An Open-Meteo answer for a city `offset` seconds from UTC. `wet` is {hours from now: chance}."""
    here = now.astimezone(dt.timezone(dt.timedelta(seconds=offset)))
    first = here.replace(hour=0, minute=0)
    times = [first + dt.timedelta(hours=i) for i in range(96)]
    base = here.hour
    return {"name": "Exampleville", "data": {
        "utc_offset_seconds": offset, "current": {"time": f"{here:%Y-%m-%dT%H:%M}", "temperature_2m": 7.2, "apparent_temperature": 4.1,
                                                  "weather_code": code, "wind_speed_10m": 12},
        "hourly": {"time": [f"{t:%Y-%m-%dT%H:%M}" for t in times], "temperature_2m": [i / 10 for i in range(96)],
                   "precipitation_probability": [(wet or {}).get(i - base, 0) for i in range(96)], "weather_code": [hour_code] * 96},
        "daily": {"time": [f"{first + dt.timedelta(days=i):%Y-%m-%d}" for i in range(4)], "weather_code": [3, 61, 0, 0], "temperature_2m_max": [9.4, 6, 5, 5],
                  "temperature_2m_min": [3.6, -2, 1, 1], "precipitation_probability_max": [80, 40, 0, 0],
                  "sunrise": [f"{first + dt.timedelta(days=i):%Y-%m-%d}T08:05" for i in range(4)],
                  "sunset": [f"{first + dt.timedelta(days=i):%Y-%m-%d}T15:55" for i in range(4)]}}}


def _brief() -> dict:
    return {"date": "2026-12-23", "built": "2026-12-23T08:10:00", "headline": "paper to read: A sample paper on rough volatility", "missing": ["citations"],
            "papers": [{"id": "1", "title": "A sample paper on rough volatility", "authors": ["A. Example", "B. Sample", "C. Third"],
                        "why": "It calibrates in seconds.", "summary": "We study an invented model."},
                       {"id": "2", "title": "Another invented title about option pricing", "authors": ["C. Placeholder"], "why": "It uses the same data."}],
            "sections": [{"title": "Deadlines and writing", "lines": ["Workshop paper [EXMP] — 2 days 9 h left · Fri 25 Dec, 23:59 your time"]},
                         {"title": "Markets", "lines": ["Unusual: Index A: 4,812.00 USD  -2.40%, 2.5× its usual daily move",
                                                        "Index B: 1,204.50  +0.60%; 10-year yield: 4.12%  +0.03  (yesterday)", "VIX is 0.90 of its 3-month version: calm"]},
                         {"title": "Economy", "lines": ["Coming up: Sample CPI, today 14:30"]},
                         {"title": "Your data", "lines": ["Finished: Compare calibrations (C:\\Users\\x\\report.md)"]}]}


def _full(**kw) -> dict:
    return {"events": [_ev("Reading group", _at(13), _at(13, 30)), _ev("Supervisor meeting", _at(14), _at(15), "Room 5"),
                       _ev("Call with the lab", _at(16, 30), _at(17)), _ev("Open day")],
            "leave": {"title": "Supervisor meeting", "start": _at(14), "leave_at": _at(13, 35), "mode": "transit", "minutes": 20, "location": "Room 5"},
            "deadlines": [{"title": "Conference abstract", "due": _at(23, 59), "kind": "abstract"}],
            "todos": ["Return the library books (overdue)", "Order printer ink"], "errands": ["Errand due today: Collect the parcel (Post office)"],
            "weather": _forecast(wet={2: 60, 3: 80, 4: 55}), "inbox": [(2, "INBOX", "3 important unread — Quentin Secretson: about the pact")],
            "missed": [(1, "MISSED", "2 notices while you were away — latest: Zelda wrote something")], "systems": [], "brief": _brief(), "plan": [], **kw}


def _by_id(scenes: list[dict]) -> dict:
    return {s["id"]: s for s in scenes}


def _check(scenes: list[dict]) -> None:
    """What every show must hold to, whatever is in it."""
    assert 1 <= len(scenes) <= show.MAX_SCENES or scenes[0]["say"] == show.demo()[0]["say"], len(scenes)
    assert len({s["id"] for s in scenes}) == len(scenes)
    json.dumps(scenes, allow_nan=False)
    for i, s in enumerate(scenes):
        assert s["kind"] in KINDS and s["tone"] in ("", "amber", "red"), s
        assert all(isinstance(s[k], str) for k in ("label", "title", "note", "say", "more")) and s["say"], s
        assert len(s.get("items") or []) <= (12 if s["kind"] == "agenda" else 4 if s["kind"] == "papers" else 8)
        assert 3 <= len(s["cues"]) <= 10 or s["kind"] == "message", (s["id"], s["cues"])
        for c in s["cues"]:
            assert c == c.lower() and c.strip()
            words = [show._stem(w) for w in bs._words(c)]
            for j, o in enumerate(scenes):
                if j != i:
                    assert not show._within(words, show._heard(f"{o['title']} . {o['say']}")), (c, s["id"], o["id"])


# ── time in words ─────────────────────────────────────────────────────────────

def test_relative_times_around_midnight():
    late = _at(23, 50)
    assert show._when(_at(0, 0, 1), late) == "tonight at midnight"
    assert show._when(_at(0, 30, 1), late) == "tomorrow at 00:30" and show._in(_at(0, 30, 1), late) == "in 40 minutes"
    assert show._when(_at(23, 59), late) == "today at 23:59"
    just_after = _at(0, 10, 1)
    assert show._when(_at(23, 59), just_after) == "yesterday at 23:59" and show._when(_at(9, 0, 1), just_after) == "today at 09:00"
    assert show._when(_at(9, 0, 2), NOW) == "Friday at 09:00" and show._when(_at(9, 0, 7), NOW) == "30 December at 09:00"
    assert [show._in(NOW + dt.timedelta(seconds=x), NOW) for x in (-5, 0, 30, 61, 5940, 6000, 86400)] == \
        ["now", "now", "in 1 minute", "in 2 minutes", "in 99 minutes", "in about 2 hours", ""]


def test_when_the_clocks_change():
    """The same zone on both sides of a change: wall clocks differ by three hours, two have passed."""
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("Europe/Berlin")
    except Exception:                    # Windows has no zone data of its own
        return
    now, later = dt.datetime(2026, 3, 29, 1, 0, tzinfo=zone), dt.datetime(2026, 3, 29, 4, 0, tzinfo=zone)
    assert show._minutes(later, now) == 120


# ── cues ──────────────────────────────────────────────────────────────────────

def test_spoken_times():
    assert {"14:00", "two o'clock", "2 pm", "2 p.m.", "at two", "fourteen hundred", "14 hundred"} <= set(show.spoken_times("14:00"))
    assert {"half past two", "two thirty", "2:30", "fourteen thirty"} <= set(show.spoken_times("14:30"))
    assert "quarter to nine" in show.spoken_times("08:45") and "nine oh five" in show.spoken_times("09:05")
    assert "midnight" in show.spoken_times("00:00") and "noon" in show.spoken_times("12:00") and "12 pm" in show.spoken_times("12:00")
    assert "quarter to midnight" not in show.spoken_times("11:45") and "quarter to one" in show.spoken_times("12:45")
    assert show.spoken_times("25:00") == show.spoken_times("nonsense") == []


def _three(*says: str) -> list[dict]:
    return show.with_cues([show._scene("list", f"s{i}", "", "", t, cues=c, items=[]) for i, (t, c) in enumerate(says)])


def test_a_cue_heard_elsewhere_is_dropped():
    a, b = _three(("Rain is likely this evening in Exampleville.", ["rain", "umbrella"]), ("The raining season paper is by Example.", ["paper", "umbrella"]))
    assert "rain" not in a["cues"] and "exampleville" in a["cues"]           # "raining" would sound like it
    assert "umbrella" not in a["cues"] + b["cues"]                           # neither may claim it
    assert "paper" in b["cues"]
    a, b = _three(("Supervisor meeting at 14:00.", []), ("The abstract closes at 14:00.", []))
    assert not {"14:00", "two o'clock", "2 pm", "at two"} & set(a["cues"] + b["cues"]) and "supervisor" in a["cues"] and "abstract" in b["cues"]
    a, b = _three(("Supervisor meeting at 14:00.", []), ("2 papers to look at.", []))
    assert "at two" not in a["cues"] and "two o'clock" in a["cues"]          # "...look at two papers"
    a, b = _three(("Supervisor meeting at 14:00.", []), ("The abstract closes at 02:00.", []))
    assert "14:00" in a["cues"] and "two o'clock" not in a["cues"]
    assert _three(("مرحبا بكم في العرض", []), ("概要 发布会", []))[0]["cues"]


def test_demo_is_complete():
    scenes = show.demo()
    _check(scenes)
    assert {s["kind"] for s in scenes} == KINDS


# ── the day ───────────────────────────────────────────────────────────────────

def test_a_full_day():
    scenes = show.make_day(_full(), NOW)
    _check(scenes)
    s = _by_id(scenes)
    assert [x["id"] for x in scenes] == ["opening", "agenda", "due", "weather", "waiting", "reading"]
    assert s["opening"]["title"] == "Wednesday 23 December"
    assert s["opening"]["stats"] == [{"value": "4", "label": "events ahead"}, {"value": "4", "label": "due"}, {"value": "7°", "label": "outside"},
                                     {"value": "3", "label": "unread"}]
    a = s["agenda"]
    assert a["now"] == "13:18" and a["note"] == "Leave at 13:35 (transit, about 20 minutes)" and a["title"] == "Next: Supervisor meeting, 14:00"
    assert a["items"][0] == {"time": "13:00", "end": "13:30", "text": "Reading group", "place": "", "now": True, "level": 1}
    assert a["items"][1]["level"] == 2 and a["items"][3]["text"] == "Open day" and a["items"][3]["time"] == ""
    assert "Reading group is on now, until 13:30. Next is Supervisor meeting at 14:00, in 42 minutes, place: Room 5." in a["say"]
    assert "Then Call with the lab at 16:30." in a["say"]
    assert "The deadline for Conference abstract is today at 23:59, in about 11 hours" in s["due"]["say"]
    assert [i["text"] for i in s["due"]["items"]] == ["Conference abstract", "Return the library books", "Order printer ink", "Collect the parcel (Post office)"]
    assert s["due"]["items"][0]["time"] == "23:59" and "1 more on the list" in s["due"]["say"]
    assert s["reading"]["first"] == 0 and "by A. Example, B. Sample et al" in s["reading"]["say"]
    for x in scenes:
        assert len(x["say"]) < 420, (x["id"], len(x["say"]))


def test_an_empty_day_is_one_honest_scene():
    scenes = show.make_day({"events": []}, NOW)
    _check(scenes)
    assert len(scenes) == 1 and scenes[0]["say"] == "It is Wednesday 23 December. Nothing on the calendar and nothing due." and scenes[0]["stats"] == []
    say = show.make_day({"events": None}, NOW)[0]["say"]
    assert "No calendar is connected" in say and "on the calendar" not in say
    scenes = show.make_day({}, NOW, missing={"events", "todos", "weather", "inbox"})
    assert len(scenes) == 1 and "Nothing" not in scenes[0]["say"] and scenes[0]["tone"] == "amber"
    assert "The calendar, the to-do list and the forecast couldn't be reached." in scenes[0]["say"].replace(", the to-do list and", ", the to-do list and")


def test_one_odd_value_costs_one_scene():
    scenes = show.make_day(_full(weather={"name": "X", "data": {"current": {"temperature_2m": "warm"}}}), NOW)
    assert "weather" not in _by_id(scenes) and "The forecast couldn't be reached" in scenes[0]["say"] and len(scenes) == 5


def test_the_agenda_around_midnight():
    late = _at(23, 40)
    v = {"events": [_ev("Late shift", _at(22), _at(1, 0, 1)), _ev("Night train", _at(0, 30, 1), _at(6, 0, 1)), _ev("Over", _at(20), _at(21))]}
    s = _by_id(show.make_day(v, late))["agenda"]
    assert s["items"][0] == {"time": "22:00", "end": "", "text": "Late shift (until tomorrow at 01:00)", "place": "", "now": True, "level": 1}
    assert s["items"][1]["time"] == "" and s["items"][1]["text"] == "Tomorrow at 00:30: Night train" and s["items"][1]["level"] == 2
    assert "Night train tomorrow at 00:30, in 50 minutes" in s["say"] and len(s["items"]) == 2
    s = _by_id(show.make_day(v, _at(0, 10, 1)))["agenda"]
    assert s["items"][0]["text"] == "Until 01:00: Late shift" and s["items"][0]["time"] == "" and s["items"][0]["now"]
    assert s["items"][1]["time"] == "00:30" and "Night train at 00:30, in 20 minutes" in s["say"]


def test_what_is_urgent_comes_first():
    v = {"events": [_ev("Seminar", _at(18), _at(19))], "deadlines": [{"title": "Workshop form", "due": _at(15), "kind": "other"}]}
    assert [s["id"] for s in show.make_day(v, NOW)] == ["opening", "due", "agenda"]
    assert [s["id"] for s in show.make_day({**v, "events": [_ev("Seminar", _at(13, 25), _at(14))]}, NOW)] == ["opening", "agenda", "due"]
    s = _by_id(show.make_day({"events": [_ev("Seminar", _at(15), _at(16), "Hall")], "leave": {
        "title": "Seminar", "start": _at(15), "leave_at": _at(13, 10), "mode": "drive", "minutes": 100, "location": "Hall"}}, NOW))["agenda"]
    assert s["tone"] == "red" and "Leave now (drive, about 100 minutes)." in s["say"]


def test_deadlines_in_words():
    rows = [{"title": "Passed form", "due": _at(23, 59, -1), "kind": "other"}, {"title": "Midnight form", "due": _at(0, 0, 1), "kind": "other"},
            {"title": "Friday form", "due": _at(12, 0, 2), "kind": "other"}, {"title": "Sample CPI", "due": _at(14, 30), "kind": "release"},
            {"title": "Old CPI", "due": _at(12), "kind": "release"}]
    s = _by_id(show.make_day({"deadlines": rows}, NOW))
    notes = {i["text"]: i["note"] for i in s["due"]["items"]}
    assert notes == {"Passed form": "was due yesterday at 23:59", "Midnight form": "due tonight at midnight", "Friday form": "due Friday at 12:00",
                     "Sample CPI": "comes out today at 14:30"}
    assert s["opening"]["stats"][0] == {"value": "2", "label": "due"} and "2 things need doing today" in s["opening"]["say"]


def test_booked_plan_blocks_are_not_doubled():
    naive = dt.datetime(2026, 12, 23, 15, 0)
    plan = [{"title": "Write section 2", "start": naive, "end": naive + dt.timedelta(hours=1)}, {"title": "Seminar", "start": _at(18), "end": _at(19), "event_id": "x"}]
    v = {"events": [_ev("Seminar", _at(18), _at(19))], "plan": plan}
    scenes = show.make_day(v, NOW)
    assert [i["text"] for i in _by_id(scenes)["agenda"]["items"]] == ["Write section 2", "Seminar"] and scenes[0]["stats"][0]["value"] == "1"


def test_meeting_links_stay_off_the_wall():
    v = {"events": [_ev("Call https://meet.example/abc", _at(14), _at(15), "https://meet.example/j/1?pwd=planted")]}
    for private in (True, False):
        s = show.make_day(v, NOW, private)
        assert "meet.example" not in json.dumps(s) and "planted" not in json.dumps(s) and s[1]["items"][0]["place"] == "online"


# ── the weather ───────────────────────────────────────────────────────────────

def _w(now: dt.datetime = NOW, **kw) -> dict:
    return show._weather(_forecast(now, **kw), now)[1]


def test_weather():
    w = _w(wet={2: 60, 3: 80, 4: 55})
    assert w["now"] == {"temp": 7.2, "words": "overcast"} and (w["low"], w["high"]) == (3.6, 9.4)
    assert w["text"] == "Rain likely from 15:00 until about 18:00" and w["tone"] == "amber"
    assert w["hours"][0] == {"t": "13:00", "temp": 1.3, "rain": 0} and w["hours"][2]["rain"] == 60 and len(w["hours"]) == 13
    assert w["say"] == "7 degrees and overcast in Exampleville now, from 4 to 9 today. Rain likely from 15:00 until about 18:00."
    assert "minus 2 to 6 degrees" in w["more"] and "Sunset at 15:55" in w["more"]
    assert "No rain expected" in _w()["say"] and "No rain" not in _w(code=61)["say"]
    assert _w(wet={0: 90, 1: 80}, code=61)["text"] == "Rain likely until about 15:00"          # raining already: not "from 14:00"
    assert _w(wet={1: 80}, code=73, hour_code=73)["text"] == "Snow likely until about 15:00"
    assert _w(wet={8: 80})["tone"] == ""


def test_weather_is_on_the_citys_clock_and_knows_tomorrow():
    w = _w(_at(22, 18), wet={4: 70})
    assert w["text"] == "Rain likely from 02:00 tomorrow until about 03:00" and [h["t"] for h in w["hours"][1:3]] == ["23:00", "00:00"]
    w = _w(offset=8 * 3600, wet={2: 70})                     # 21:18 there
    assert w["hours"][0]["t"] == "21:00" and w["text"].startswith("Rain likely from 23:00 until") and "Sunset" not in w["more"]
    data = _forecast(offset=12 * 3600)                       # 01:18 there: tomorrow's date, so tomorrow's highs
    assert show._weather(data, NOW)[1]["high"] == 9.4
    old = _forecast()
    old["data"]["saved_at"] = (NOW - dt.timedelta(days=1)).timestamp()
    s = show._weather(old, NOW)[1]
    assert s["note"] == "The weather service can't be reached. Forecast from yesterday at 13:18" and "feels like" not in s["more"]
    after = show._weather(_forecast(), _at(9, 0, 1))[1]      # a cached answer from yesterday still finds its own day
    assert (after["low"], after["high"]) == (-2, 6)


# ── what a room may not read ──────────────────────────────────────────────────

PLANTED = ["Quentin", "Secretson", "pact", "Zelda", "Smithereens", "Fracture", "450", "Loanshark", "Kidney", "Implant", "Oversea", "Wortex", "Cashcow", "Mole"]


def _planted() -> dict:
    return {"events": [_ev("Dentist: Implant", _at(14), _at(15), "Smithereens Street"), _ev("Follow-up Kidney", _at(16), _at(17), "Oversea Clinic"), _ev("Bank Loanshark")],
            "leave": {"title": "Follow-up Kidney", "start": _at(16), "leave_at": _at(15, 30), "mode": "drive", "minutes": 25, "location": "Oversea Clinic"},
            "deadlines": [{"title": "Mortgage Loanshark", "due": _at(18), "kind": "other"}, {"title": "Invoice Cashcow", "due": _at(9), "kind": "other"}],
            "todos": ["Pay rent to Smithereens (overdue)", "Transfer €450 to Zelda", "Prescription Wortex"],
            "errands": ["Errand due today: Collect medicine Wortex (Smithereens pharmacy)"],
            "plan": [{"title": "Therapy Mole", "start": _at(19), "end": _at(20)}],
            "inbox": [(2, "INBOX", "3 important unread — Quentin Secretson: the pact"), (2, "GOOGLE", "Quentin Secretson said 450")],
            "missed": [(1, "MISSED", "2 notices while you were away — latest: Zelda: your Fracture result")], "systems": [], "weather": None, "brief": None}


def _none_of(words: list[str], scenes: list[dict]) -> None:
    text = json.dumps(scenes, ensure_ascii=False).lower()
    assert not [w for w in words if w.lower() in text], [w for w in words if w.lower() in text]


def test_nothing_private_in_any_field_of_the_day():
    scenes = show.make_day(_planted(), NOW)
    _check(scenes)
    _none_of(PLANTED, scenes)
    s = _by_id(scenes)
    assert s["agenda"]["items"][0]["text"] == "Private appointment" and s["agenda"]["items"][0]["time"] == "14:00" and s["agenda"]["items"][0]["place"] == ""
    assert "Leave at 15:30 (drive, about 25 minutes) for Private appointment" in s["agenda"]["say"]
    assert {i["text"] for i in s["due"]["items"]} == {"A private deadline", "A private to-do", "A private errand"} and len(s["due"]["items"]) == 6
    assert [i["text"] for i in s["waiting"]["items"]] == ["3 important unread emails", "Google needs a look: mail or calendar may be missing", "2 notices from while you were away"]
    told = json.dumps(show.make_day(_planted(), NOW, private=True), ensure_ascii=False)
    for w in ("Quentin", "Kidney", "Loanshark", "€450", "Fracture"):
        assert w in told, w


def test_the_word_list():
    for t in ("Dentist", "GP appointment", "City Clinic", "Pay the electricity", "bill due", "phone bill", "Tax return", "Send 200 euros", "£30 to a friend", "Blood test", "X-ray",
              "Physiotherapy", "Bank call", "Loan repayment"):
        assert show.sensitive(t), t
    for t in ("GP regression meeting", "Dr Example: supervision", "Bank holiday", "Call Bill", "Payoff functions seminar", "Banksy exhibition", "Current draft", "Billing-free tea",
              "Taxonomy workshop", "Parent evening", "Paper on 2026 data", "Run 10 km", "Room 5"):
        assert not show.sensitive(t), t


def test_nothing_private_in_the_other_shows():
    items = [(3, "TRAVEL PRIVATE", "Leave now (drive, about 25 minutes) for Follow-up Kidney"), (2, "CALENDAR", "Next: 16:00 Follow-up Kidney @ Oversea Clinic"),
             (2, "TRAVEL", "Leave in 9 min for Follow-up Kidney (drive)"),
             (2, "DEADLINE", "Mortgage — Loanshark — 5 h left"), (2, "DEADLINE", "Invoice Cashcow — was due 3 h ago"), (2, "ERRAND", "Overdue errand: Collect medicine Wortex"),
             (2, "INBOX", "Quentin Secretson — the pact"), (2, "GOOGLE", "Quentin 450"), (1, "MISSED", "2 notices while you were away — latest: Zelda Fracture"),
             (1, "MISSION", "Op Kestrel · 1/3 · 9 d left · next: Pay Smithereens"), (1, "SOMETHING", "Therapy Mole")]
    scenes = show.make_situation(items, NOW)
    _check(scenes)
    _none_of(PLANTED, scenes)
    text = " ".join(i["text"] for s in scenes for i in s["items"])
    assert "Next: 16:00 Private appointment" in text and "A private deadline, 5 h left" in text and "Op Kestrel · 1/3 · 9 d left" in text
    assert "Quentin" in json.dumps(show.make_situation(items, NOW, private=True))
    b = _brief()
    b["sections"][0]["lines"].append("Loan Loanshark — 2 days left · Fri 25 Dec, 23:59 your time")
    b["sections"][3]["lines"].append("Finished: Kidney therapy options")
    b["headline"] = "deadline: Loan Loanshark — 2 days left"
    for scenes in (show.make_research(b, NOW), show.make_day({"brief": b}, NOW)):
        _none_of(PLANTED, scenes)
    m = _mission(goal="Pay off Loanshark loan", objectives=[_obj("Call the bank about Cashcow"), _obj("Doctor Kidney", "jarvis")])
    _none_of(PLANTED, show.make_mission(m, NOW.date()))
    assert "Cashcow" in json.dumps(show.make_mission(m, NOW.date(), private=True))


# ── research ──────────────────────────────────────────────────────────────────

def test_research():
    scenes = show.make_research(_brief(), NOW)
    _check(scenes)
    s = _by_id(scenes)
    assert [x["id"] for x in scenes] == ["opening", "paper1", "paper2", "markets", "also"]
    assert s["paper2"]["first"] == 1 and s["paper2"]["items"] == s["paper1"]["items"] and s["paper1"]["more"] == "We study an invented model."
    assert s["markets"]["items"] == [{"name": "Index A", "change": -2.4, "text": "4,812.00 USD, 2.5× its usual daily move"}, {"name": "Index B", "change": 0.6, "text": "1,204.50"},
                                     {"name": "10-year yield", "change": None, "text": "4.12%, +0.03, (yesterday)"}]
    assert s["markets"]["say"] == "Index A is down 2.4 percent, 2.5 times its usual daily move." and s["markets"]["lines"] == ["VIX is 0.90 of its 3-month version: calm"]
    lines = [i["text"] for i in s["also"]["items"]]
    assert lines[0] == "Workshop paper [EXMP] · Fri 25 Dec, 23:59" and lines[1] == "Finished: Compare calibrations"        # "2 days left" was this morning
    assert s["also"]["note"] == "as of 08:10" and "citations" in s["opening"]["note"]


def test_research_with_little_or_nothing():
    assert show.make_research(None, NOW)[0]["kind"] == "message" and "isn't ready" in show.make_research(None, NOW)[0]["text"]
    empty = {"built": "2026-12-23T08:10:00", "papers": [], "sections": [], "missing": ["arXiv"]}
    assert "Nothing new" in show.make_research(empty, NOW)[0]["say"] and "arXiv" in show.make_research(empty, NOW)[0]["say"]
    quiet = show.make_research({**empty, "missing": [], "sections": [{"title": "Markets", "lines": ["Nothing moved more than usual", "Index B: 1,204.50  +0.60%"]}]}, NOW)
    _check(quiet)
    assert len(quiet) == 1 and quiet[0]["say"] == "Nothing moved more than usual. Index B is up 0.6 percent."


# ── missions ──────────────────────────────────────────────────────────────────

def _obj(text: str, who: str = "you", status: str = "pending", due: str = "") -> dict:
    return {"id": text[:6], "text": text, "who": who, "due": due, "brief": "", "status": status, "task_id": "", "report": "", "touched": "2026-12-20T10:00"}


def _mission(name: str = "Operation Kestrel", **kw) -> dict:
    return {"id": name[-4:], "codename": name, "goal": "Submit the workshop paper", "deadline": "2027-01-01", "status": "active", "created": "2026-12-01T10:00", "finished": "",
            "objectives": [_obj("Choose the venue", status="done"), _obj("Run the experiment", status="active", due="2026-12-24"), _obj("Check the references", "jarvis"),
                           _obj("Send it in", due="2027-01-01")], "log": [], "nudged": "", **kw}


def test_mission():
    scenes = show.make_mission(_mission(), NOW.date(), [_mission("Operation Basalt", goal="Tidy the archive", deadline="2026-12-22")])
    _check(scenes)
    assert [s["id"] for s in scenes] == ["mission", "next", "others"]
    m = scenes[0]
    assert (m["done"], m["total"], m["left"], m["goal"], m["tone"]) == (1, 4, "9 days left", "Submit the workshop paper", "")
    assert m["items"][1] == {"text": "Run the experiment", "who": "you", "status": "active", "due": "tomorrow"}
    assert m["say"] == "Operation Kestrel: Submit the workshop paper. 1 of 4 steps are done, 9 days left."
    assert scenes[1]["say"] == "For you: Run the experiment (due tomorrow); Send it in (due 1 January). For me: Check the references."
    assert scenes[2]["items"][0] == {"text": "Operation Basalt", "note": "1 of 4 done, 1 day overdue", "level": 2, "done": False, "time": ""}
    late = show.make_mission(_mission(objectives=[_obj("Send it in", due="2026-12-20")]), NOW.date())
    assert len(late) == 1 and late[0]["tone"] == "red" and "What remains for you: Send it in (was due 20 December)." in late[0]["say"]
    done = show.make_mission(_mission(status="complete", objectives=[_obj("Send it in", status="done")]), NOW.date())
    assert len(done) == 1 and done[0]["left"] == "complete" and done[0]["tone"] == ""
    many = show.make_mission(_mission(objectives=[_obj(f"Old {i}", status="done") for i in range(6)] + [_obj(f"New {i}") for i in range(5)]), NOW.date())[0]
    assert [i["text"] for i in many["items"]] == ["Old 3", "Old 4", "Old 5", "New 0", "New 1", "New 2", "New 3", "New 4"] and many["done"] == 6
    assert show.make_mission(None, NOW.date())[0]["kind"] == "message"


# ── the situation ─────────────────────────────────────────────────────────────

def test_situation():
    items = [(3, "SYSTEMS", "CPU 12% · memory 40% · drive 30% free · battery 9%"), (2, "DEADLINE", "Workshop form — 5 h left"), (1, "WEATHER", "Exampleville: overcast, 7°C")]
    scenes = show.make_situation(items, NOW)
    _check(scenes)
    assert [s["id"] for s in scenes] == ["situation", "rest"] and scenes[0]["tone"] == "red" and scenes[0]["title"] == "Condition red"
    assert scenes[0]["say"] == "CPU 12 percent, memory 40 percent, drive 30 percent free, battery 9 percent. Workshop form, 5 hours left."
    assert "7 degrees" in scenes[1]["say"]
    green = show.make_situation(items[2:], NOW, missing={"calendar"})
    assert len(green) == 1 and green[0]["tone"] == "" and green[0]["say"].startswith("Nothing is pressing.") and "Couldn't be reached: the calendar." in green[0]["say"]
    assert "All quiet" in show.make_situation([], NOW)[0]["say"] and "All quiet" not in show.make_situation([], NOW, missing={"calendar"})[0]["say"]


# ── gathering ─────────────────────────────────────────────────────────────────

def test_a_slow_and_a_broken_source_are_left_out():
    gate, active = threading.Event(), threading.active_count()

    def broken():
        raise OSError("planted")
    sources = {"events": gate.wait, "todos": broken, "deadlines": lambda: [], "brief": _brief}
    t = time.monotonic()
    with mock.patch.object(show, "_day_sources", lambda: sources):
        scenes = show.day(timeout=0.3)
    assert time.monotonic() - t < 5 and threading.active_count() == active + 1
    gate.set()
    assert "The calendar and the to-do list couldn't be reached" in scenes[0]["say"] and scenes[1]["id"] == "reading"


def test_all_sources_run_at_once():
    meet = threading.Barrier(4)                             # passes only if all four are running together
    got, missing = show._gather({str(i): lambda: meet.wait(20) for i in range(4)}, 25)
    assert len(got) == 4 and not missing


def test_public_functions_never_raise():
    def boom(*_a, **_k):
        raise RuntimeError("planted secret")
    with mock.patch.object(show, "_gather", boom), mock.patch.object(bs, "_brief", boom), mock.patch.object(bs, "_sound", boom), \
            mock.patch.object(show, "_situation_sources", boom):
        for fn in (show.day, show.research, show.mission, show.situation):
            s = fn()
            assert len(s) == 1 and s[0]["kind"] == "message" and "planted" not in json.dumps(s), s


def test_a_broken_calendar_sign_in_is_not_an_empty_day():
    said, bad = ["sign in again"], None
    gauth = types.SimpleNamespace(trouble=lambda *_a: said, libraries_installed=lambda: True, check=lambda _a: bad)
    import plugins
    with mock.patch.dict(sys.modules, {"plugins._google_auth": gauth}), mock.patch.object(plugins, "_google_auth", gauth, create=True), \
            mock.patch.object(bs, "_events", lambda: []), mock.patch.object(bs, "_todos", lambda: []):
        for fn in (show._events, show._todos):
            try:
                fn()
                raise AssertionError("must raise")
            except RuntimeError:
                pass
        said = []
        assert show._events() == [] and show._todos() == []
        bad = "setup"
        assert show._events() is None


def test_the_next_event_for_the_situation():
    for rows, want in (([_ev("Seminar", _at(14), _at(15), "Hall")], [(2, "CALENDAR", "Next: 14:00 Seminar @ Hall")]), ([_ev("Train", _at(0, 30, 1), _at(2, 0, 1))],
                       [(1, "CALENDAR", "Next: 00:30 tomorrow Train")]), ([_ev("Open day")], []), (None, [])):
        with mock.patch.object(show, "_events", lambda rows=rows: rows):
            assert show._event_item(NOW) == want


def test_files_are_only_read():
    """Real stores in a temporary folder: same bytes afterwards, a damaged file still where it was."""
    from plugins import _life_store
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(_life_store, "folder", lambda: Path(tmp)):
        from plugins import _research_brief as rb
        from plugins import errands, mission_control
        from plugins import sitrep
        real = show._now().date()
        files = {rb.FILE: {"briefs": [{**_brief(), "date": real.isoformat()}], "told": ""}, mission_control.FILE: {"missions": [_mission(), _mission("Operation Basalt")]}}
        for name, data in files.items():
            (Path(tmp) / name).write_text(json.dumps(data), encoding="utf-8")
        (Path(tmp) / errands.FILE).write_text("{ damaged", encoding="utf-8")
        before = {p.name: p.read_bytes() for p in Path(tmp).iterdir()}
        assert show.research()[1]["id"] == "paper1"
        assert show.mission("kestrel")[0]["title"] == "Operation Kestrel".upper() or show.mission("kestrel")[0]["label"] == "OPERATION KESTREL"
        assert [s["id"] for s in show.mission()][-1] == "others" and show.mission()[0]["label"] == "OPERATION BASALT"
        assert show.mission("completely unknown")[0]["kind"] == "message"
        with mock.patch.object(show, "_events", lambda: []), mock.patch.object(show, "_leave", lambda: None), \
                mock.patch.dict(sitrep.SOURCES, {n: (lambda: []) for n in ("weather", "inbox", "missed", "systems", "deadlines")}):
            s = show.situation(timeout=20)
        assert "the errands" in s[0]["note"] and "Op Kestrel" in json.dumps(s), s
        (Path(tmp) / rb.FILE).write_text("[1]", encoding="utf-8")
        assert show.research()[0]["kind"] == "message"
        (Path(tmp) / rb.FILE).write_bytes(before[rb.FILE])
        assert {p.name: p.read_bytes() for p in Path(tmp).iterdir()} == before


def _main() -> int:
    failed = 0
    tests = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
