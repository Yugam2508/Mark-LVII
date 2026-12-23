"""
Self-test for core/bigscreen.py: which panels the big screen shows, and the data in them.

    python -m core._bigscreen_tests

Invented data, injected clocks, temporary folders. No network, no plugins started, no real user data.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import bigscreen as bs  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _director():
    c = Clock()
    return bs.Director(c), c


# ── the Director: talk ────────────────────────────────────────────────────────

# Fragments are cut at "|". The kinds in the order-free set must be exactly what comes up.
SAYINGS = [
    ("What's on my calendar?", "today"), ("You have a meeting with | the lab at two.", "today"),
    ("Your next appointment is at four", "today"), ("The abstract deadline is | on Friday.", "today"),
    ("How does my day look?", "today"), ("Are you busy tomorrow?", "today"), ("It will be raining this | afternoon.", "today"),
    ("The weather is clear, sir.", "today"), ("I'll add it to your to-do list.", "today"), ("Your calen | dar is empty.", "today"),
    ("The air | con is on at 24.", "home"), ("Turn the AC off", "home"), ("Switch off the lights.", "home"),
    ("The bedroom light is still on", "home"), ("What's the temperature in | my room?", "home"), ("The A/C is off now.", "home"),
    ("The background task is halfway.", "tasks"), ("How are my missions going?", "tasks"),
    ("It is running in the background.", "tasks"), ("How's the research task going?", "tasks"),
    ("I found a paper you should read.", "research"), ("Two new papers | cite yours.", "research"),
    ("Anything new on arXiv?", "research"), ("The authors published it last week.", "research"),
    ("Play my workout playlist", "music"), ("This song is by an old band.", "music"), ("Pause the music.", "music"),
    ("Play some | Arctic Monkeys", "music"), ("Shall I skip this track?", "music"),
    ("Your meeting is at two, and the | air con is off.", "today home"),
    # traps
    ("They play a role in this.", ""), ("Buy some paper | towels.", ""), ("We need paper cups and toilet paper.", ""),
    ("There was light rain on the way home.", ""), ("The home page is broken.", ""), ("I'm running late.", ""),
    ("He has a good track record.", ""), ("Keep track of it, please.", ""), ("It works on paper.", ""),
    ("The printer is out of paper.", ""), ("Nice meeting you.", ""), ("It was a pleasure meeting | him.", ""),
    ("Good morning, how are you today?", ""), ("How was your day?", ""), ("Buy an advent calendar.", ""),
    ("The AC adapter is broken.", ""), ("Stuck at the traffic lights.", ""), ("Feel free to ask me later today.", ""),
    ("Open the task manager.", ""), ("He is up to the task.", ""), ("It's time to face the music.", ""),
    ("I'm a bit under the weather.", ""), ("Let's play a game of chess with the band.", ""), ("Mission accomplished.", ""),
    ("I'll be home soon.", ""), ("Research shows that coffee helps.", ""), ("Let's play rock paper scissors.", ""),
    ("We are ahead of schedule.", ""), ("You made my day.", ""), ("Your photo album is full.", ""),
    ("Close the calendar.", ""), ("Hide my to-do list, please.", ""), ("I play in the park; keep on track.", ""),
    ("We need to pay per hour.", ""),
]


def test_sayings():
    assert len(SAYINGS) >= 40 and sum(not w for _s, w in SAYINGS) * 2 >= len(SAYINGS)
    wrong = []
    for said, want in SAYINGS:
        for who in ("ai", "you"):
            d, c = _director()
            for piece in said.split("|"):
                d.heard(who, piece.strip())
                d.wanted()
                c.t += 0.4
            c.t += 1
            got = d.wanted()
            if set(got) != set(want.split()):
                wrong.append((said, got))
    assert not wrong, wrong


def test_word_by_word():
    """However finely it is cut, the answer is the same."""
    for said, want in SAYINGS:
        if "calen |" in said:
            continue
        d, c = _director()
        for piece in said.replace("|", " ").split():
            d.heard("ai", piece)
            d.wanted()
            c.t += 0.1
        c.t += 1
        assert set(d.wanted()) == set(want.split()), (said, d.wanted())


def test_talk_at_once_and_for_a_while():
    d, c = _director()
    d.heard("ai", "Your meeting is at two.")
    assert d.wanted() == ["today"]
    c.t += 20
    d.heard("ai", "That meeting is in room four.")
    c.t += 24
    assert d.wanted() == ["today"]
    c.t += 2
    assert d.wanted() == []


def test_speakers_are_not_mixed():
    d, c = _director()
    d.heard("ai", "fresh air")
    d.heard("you", "con artist")
    c.t += 1
    assert d.wanted() == []


def test_old_words_do_not_count_again():
    d, c = _director()
    d.heard("ai", "the calendar is")
    d.wanted()
    c.t += 5
    d.heard("ai", "quite empty indeed")
    c.t += 20.5
    assert d.wanted() == []


# ── the Director: tools, asking, events ───────────────────────────────────────

def _tool_names() -> set[str]:
    names = set(re.findall(r'^        "name": "(\w+)"', (ROOT / "main.py").read_text(encoding="utf-8"), re.M))
    for folder in ("plugins", "actions"):
        for p in (ROOT / folder).glob("*.py"):
            m = re.search(r'^(?:PLUGIN|TOOL)\b[^\n]*=\s*\{.*?"name":\s*"(\w+)"', p.read_text(encoding="utf-8"), re.M | re.S)
            if m and not p.name.startswith("_"):
                names.add(m.group(1))
    return names


def test_tools_exist():
    assert not set(bs.TOOLS) - _tool_names(), set(bs.TOOLS) - _tool_names()
    assert set(bs.TOOLS.values()) == set(bs.KINDS)


def test_tool_and_titles():
    for name, kind in (("aircon", "home"), ("CALENDAR — TODAY", "today"), ("TO-DO — 3 OPEN", "today"), ("RESEARCH BRIEF · 2026-12-23", "research"),
                       ("♪ Some song", "music"), ("▶ Playlist: chill", "music"), ("AC PLANS", "home"), ("BACKGROUND TASK", "tasks"),
                       ("PAGE — the paper calendar", ""), ("open_app", ""), ("", ""), ("HOMEWORK", "")):
        assert bs.kind_of(name) == kind, (name, bs.kind_of(name))
    d, c = _director()
    d.tool("aircon")
    d.tool("open_app")
    assert d.wanted() == ["home"]
    c.t += 26
    assert d.wanted() == []


def test_ask_and_dismiss():
    d, c = _director()
    d.ask("music")
    c.t += 9999
    assert d.wanted() == ["music"]                 # no data, but asked for
    d.ask("nonsense")
    d.ask("")
    assert d.wanted() == []
    d.ask("home")
    d.wanted()
    d.dismiss("home")
    assert d.wanted() == []
    d.heard("ai", "The air con is on.")
    assert d.wanted() == ["home"]
    d.dismiss("home")
    c.t += 1
    d.heard("ai", "Anything else, sir?")
    assert d.wanted() == []
    d.tool("aircon")
    assert d.wanted() == ["home"]
    d.ask("today")
    d.wanted()
    d.dismiss("")
    assert d.wanted() == []


def test_tasks_events():
    run = {"id": "a", "title": "A", "minutes": 0, "kind": "task"}
    d, c = _director()
    d.update("tasks", None)
    d.update("tasks", {"running": [run], "done": []})
    assert d.wanted() == ["tasks"]
    c.t += 21
    d.update("tasks", {"running": [{**run, "minutes": 1}], "done": []})
    assert d.wanted() == []                        # working away quietly
    d.update("tasks", {"running": [], "done": [{"id": "a", "title": "A", "ago": "failed just now"}]})
    assert d.wanted() == ["tasks"]
    d.dismiss("tasks")
    assert d.wanted() == []
    d.update("tasks", {"running": [{**run, "id": "b"}], "done": []})
    assert d.wanted() == ["tasks"]                 # something new
    d, c = _director()
    d.update("tasks", {"running": [run], "done": []})
    assert d.wanted() == []                        # it was already going when the screen opened


def test_new_song():
    d, c = _director()
    song = {"title": "One", "artist": "X", "playing": True}
    d.update("music", song)
    assert d.wanted() == ["music"]
    c.t += 13
    d.update("music", {**song, "position": 13})
    d.update("music", {**song, "playing": False})
    d.update("music", song)
    d.update("music", None)
    d.update("music", song)
    assert d.wanted() == []
    d.update("music", {**song, "title": "Two", "playing": False})
    assert d.wanted() == []
    d.update("music", {**song, "title": "Two"})
    assert d.wanted() == ["music"]


def _today(in_min=None, cond="GREEN", items=(), title="Lab"):
    return {"condition": cond, "items": list(items), "weather": "w",
            "next": None if in_min is None else {"time": "14:00", "title": title, "in_min": in_min}}


def test_event_soon():
    d, c = _director()
    d.update("today", _today(16))
    d.dismiss("today")                             # closing it an hour earlier doesn't silence this
    assert d.wanted() == []
    c.t += 61                                      # no new data needed
    assert d.wanted() == ["today"]
    d.dismiss("today")
    d.update("today", _today(14))
    assert d.wanted() == []
    d.update("today", _today(10, title="Another"))
    assert d.wanted() == ["today"]
    c.t += 13 * 60
    assert d.wanted() == []


def test_new_condition():
    d, c = _director()
    d.update("today", _today(cond="AMBER"))
    assert d.wanted() == []                        # it was so when the screen opened
    red = [{"text": "Leave in 10 min", "level": 3}]
    d.update("today", _today(cond="RED", items=red))
    assert d.wanted() == ["today"]
    c.t += 16
    d.update("today", _today(cond="RED", items=[{"text": "Leave in 9 min", "level": 3}]))
    assert d.wanted() == []
    d.update("today", _today(cond="GREEN"))
    d.update("today", _today(cond="RED", items=red))
    assert d.wanted() == []                        # to and fro isn't new
    d.update("today", _today(cond="RED", items=red + [{"text": "Battery", "level": 3}]))
    assert d.wanted() == ["today"]


def test_ac_change():
    d, c = _director()
    d.update("home", {"ac": {"on": True, "setpoint": 24, "mode": "cool", "room": 25.0}})
    d.update("home", {"ac": {"on": True, "setpoint": 24, "mode": "cool", "room": 24.0}})
    d.update("home", {"ac": None, "presence": "home"})
    d.update("home", {"ac": {"on": True, "setpoint": 24, "mode": "cool"}})
    assert d.wanted() == []
    d.update("home", {"ac": {"on": False, "setpoint": 24, "mode": "cool"}})
    assert d.wanted() == ["home"]


def test_no_flicker():
    d, c = _director()
    d.ask("home")
    assert d.wanted() == ["home"]
    c.t += 1
    d.heard("ai", "Two papers, sir.")
    assert d.wanted() == ["research", "home"]
    for said in ("The air con is on.", "That paper is good.", "The air con again."):
        d.heard("ai", said)
        c.t += 1
        assert d.wanted() == ["research", "home"]
    d, c = _director()
    d.TOOL = 1.0
    d.tool("aircon")
    assert d.wanted() == ["home"]
    c.t += 4
    assert d.wanted() == ["home"]
    c.t += 3
    assert d.wanted() == []


def test_empty_panel_and_at_most_four():
    d, c = _director()
    d.update("today", {"next": None, "items": [], "weather": "", "day": "Monday"})
    d.update("today", {"condition": "RED", "items": [], "weather": ""})
    assert d.wanted() == []
    d.heard("you", "what's on my calendar")
    assert d.wanted() == ["today"]
    for k in bs.KINDS:
        d.ask(k)
        c.t += 1
    assert len(d.wanted()) == 4
    c.t += 7
    assert len(d.wanted()) == 4


# ── putting the panels together ───────────────────────────────────────────────

def _at(h, m=0, day=23):
    return dt.datetime(2026, 12, day, h, m).astimezone()


def _ev(title, a, b, place=""):
    return {"title": title, "start": a, "end": b, "place": place}


def test_today():
    now = _at(13, 18)
    leave = {"title": "Lab", "start": _at(14), "leave_at": _at(13, 35), "minutes": 20, "mode": "transit"}
    v = {"events": [_ev("Over", _at(9), _at(10)), _ev("Course", _at(11), _at(17)), _ev("Lab", _at(14), _at(15), "Room 4"), _ev("Call", _at(16, 30), _at(17)),
                    {"title": "Holiday", "start": None, "end": None, "place": ""}, _ev("Train", _at(0, 30, 24), _at(3, 0, 24))],
         "leave": leave, "todos": ["Ink", "Books (overdue)"], "weather": [(1, "WEATHER", "London: rain, 7°C"), (2, "WEATHER", "Rain likely")],
         "deadlines": [{"title": "Gone", "due": _at(12), "kind": "x"}, {"title": "Abstract", "due": _at(23, 59), "kind": "x"},
                       {"title": "Rates", "due": _at(9, 0, 24), "kind": "release"}],
         "plan": [{"title": "Thesis", "start": _at(17), "end": _at(18)}, {"title": "Early", "start": _at(8), "end": _at(9)},
                  {"title": "Booked", "start": _at(19), "end": _at(20), "event_id": "1"}]}
    t = bs.make_today(v, now)
    assert t["day"] == "Wednesday 23 December" and t["weather"] == "London: rain, 7°C" and t["condition"] == "RED", t
    assert t["next"] == {"time": "14:00", "title": "Lab", "in_min": 42, "note": "Leave at 13:35 (transit, about 20 min)"}, t["next"]
    texts = [i["text"] for i in t["items"]]
    assert texts == ["Abstract", "Now, until 17:00: Course", "Call", "Thesis", "Train (tomorrow)", "Rates (Thursday 09:00)", "Rain likely",
                     "Books (overdue)", "Holiday", "Ink"], texts
    night = bs.make_today({"events": [_ev("Train", _at(0, 30, 24), _at(3, 0, 24))]}, _at(23, 50))
    assert night["next"]["in_min"] == 40 and night["next"]["note"] == "Tomorrow" and night["condition"] == "AMBER"
    empty = bs.make_today({}, now)
    assert empty["next"] is None and empty["items"] == [] and empty["condition"] == "GREEN"


def test_parse_events():
    now = _at(23)
    rows = [{"summary": "A", "start": {"dateTime": "2026-12-23T23:30:00Z"}, "end": {"dateTime": "2026-12-24T00:30:00Z"}},
            {"summary": "No", "start": {"dateTime": "2026-12-23T23:30:00Z"}, "end": {}, "attendees": [{"self": True, "responseStatus": "declined"}]},
            {"summary": "Day", "start": {"date": "2026-12-23"}, "end": {"date": "2026-12-24"}},
            {"summary": "Next day", "start": {"date": "2026-12-24"}, "end": {"date": "2026-12-25"}},
            {"summary": "Broken", "start": {"dateTime": "soon"}, "end": {}}, {"summary": "Empty"}]
    got = bs.parse_events(rows, now)
    assert [e["title"] for e in got] == ["A", "Day"] and got[0]["start"].tzinfo and got[1]["start"] is None, got


def test_home():
    now = _at(13)
    b = {"via": "self", "ac": {"power": "on", "setpoint": 24, "mode": "cool", "room": 25.26, "codes": 3,
                               "next": [{"at": "2026-12-23T12:00", "command": "off"}, {"at": "2026-12-24T07:00", "command": "temp_26"}]},
         "devices": {"items": [{"name": "Fan", "kind": "fan", "state": "off"}, {"name": "Lamp", "kind": "light", "state": "on", "level": 60},
                               {"name": "Movie", "kind": "scene", "state": "2026"}, {"name": "Gone", "kind": "light", "state": "unavailable"}]},
         "presence": "home for 12 min (phone off home Wi-Fi; 'leaving' pending)",
         "health": {"checks": [{"name": "Sync", "level": "ok", "text": "last at 12:00"}]},
         "problems": {"items": [{"what": "Sensor", "level": "warn", "text": "battery"}, {"what": "x", "level": "info", "text": ""}]}}
    h = bs.make_home({"home": b}, now)
    assert h["ac"] == {"on": True, "setpoint": 24, "room": 25.3, "mode": "cool", "next": "26° tomorrow 07:00"}, h["ac"]
    assert [d["name"] for d in h["devices"]] == ["Lamp", "Fan"] and h["presence"] == "home"
    assert [x["name"] for x in h["health"]] == ["Sensor", "Sync"]
    later = json.loads(json.dumps(h))
    later["health"][1]["text"] = "last at 12:05"
    assert bs.same("home", h, later)
    later["health"][0]["text"] = "flat"
    assert not bs.same("home", h, later)
    assert bs.make_home({"home": {**b, "via": "alone"}}, now)["ac"] is None
    assert bs.make_home({}, now) is None
    assert bs.make_home({"home": {"ac": None, "devices": None, "health": None, "problems": None, "presence": None}}, now)["devices"] == []


def _task(ident, status="running", **kw):
    return {"id": ident, "title": ident, "agent": "general", "origin": "desk", "status": status, "created": 1, "started": 1000.0,
            "finished": 0, "research": False, **kw}


def test_tasks_and_research():
    now = 1000.0 + 600
    qs = [{"q": f"q{i}", "done": i < 2, "gap": False} for i in range(4)]
    v = {"engine": [_task("w", "queued", started=0), _task("r", research=True, phase="investigate", subqs=qs), _task("later", "scheduled"),
                    _task("ok", "done", finished=now - 30), _task("bad", "failed", finished=now - 1300), _task("gone", "cancelled", finished=now)],
         "coder": {"folder": "app", "status": "writing", "phases": ["planning", "writing"], "started": now - 60, "finished": None, "steps": [[1, "a file"]]},
         "missions": [{"id": "m", "title": "Operation X", "done": 1, "total": 4, "left": "3 d left", "next": "book"}]}
    t = bs.make_tasks(v, now)
    assert [r["id"] for r in t["running"]] == ["r", "w", f"code-{now - 60}", "m"]
    r = t["running"][0]
    assert (r["progress"], r["note"], r["minutes"], r["kind"]) == (0.4, "q2", 10, "research"), r
    assert t["running"][2]["progress"] == 0.5 and t["running"][3]["status"] == "1 of 4 done, 3 d left"
    assert [(d["title"], d["ago"]) for d in t["done"]] == [("ok", "just now"), ("bad", "failed 20 min ago")]
    assert bs.make_tasks({}, now) is None
    more = [{**q, "done": True} for q in qs] + [{"q": "g", "done": False, "gap": True}]
    assert bs._research_state({"phase": "investigate", "subqs": more}) == (0.8, "g")
    v["brief"] = {"headline": "h", "papers": [{"title": "P", "authors": ["A", "B", "C"], "why": "w"}],
                  "sections": [{"title": "Papers", "lines": ["x"]}, {"title": "Markets", "lines": ["calm"]}]}
    s = bs.make_research(v, now)
    assert s["task"] == {"title": "r", "progress": 0.4, "note": "q2"} and s["papers"][0]["authors"] == "A, B et al."
    assert [x["title"] for x in s["sections"]] == ["Markets"]
    assert bs.make_research({"engine": [_task("x")]}, now) is None


def test_music():
    row = {"title": "S", "artist": "A", "app": "Chrome", "playing": True, "position": 10, "length": 200, "at": 100.0}
    web = {**row, "app": "Spotify"}
    paused = {**row, "playing": False}
    assert bs.make_music({"player": [row], "spotify": web})["app"] == "Chrome"
    assert bs.make_music({"player": [paused], "spotify": web})["app"] == "Spotify"
    assert bs.make_music({"player": [paused]})["app"] == "Chrome" and bs.make_music({}) is None
    assert bs.same("music", row, {**row, "position": 22, "at": 112.0})
    assert not bs.same("music", row, {**row, "position": 90, "at": 112.0})          # they jumped
    assert not bs.same("music", row, {**row, "playing": False})
    assert bs.same("music", paused, {**paused, "at": 500.0})


def test_demo():
    d = bs.demo()
    assert set(d) == set(bs.KINDS) and all(bs._has(k, v) for k, v in d.items())
    json.dumps(d)


# ── the Feed ──────────────────────────────────────────────────────────────────

class NoPlayer:
    made: list = []

    def __init__(self, send):
        self.send, self.on = send, None
        NoPlayer.made.append(self)

    def watch(self, _who, on):
        self.on = on

    def close(self):
        self.on = False


def _until(fn, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return False


def _ours() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("bigscreen")]


def test_feed_independent_and_restartable():
    got, calls, gate = [], {"hang": 0, "bad": 0}, threading.Event()

    def hang():
        calls["hang"] += 1
        gate.wait(5)
        return []

    def bad():
        calls["bad"] += 1
        raise OSError("no network")
    src = {"home": ("home", 0.05, 60, hang), "events": ("today", 0.05, 60, bad), "engine": ("tasks", 0.05, 60, lambda: [_task("a")]),
           "brief": ("research", 0.05, 60, lambda: {"headline": "h"})}
    clock = time.time
    feed = bs.Feed(lambda k, d: got.append((k, d)), sources=src, player=NoPlayer, clock=clock)
    try:
        with mock.patch("builtins.print") as said:
            feed.start()
            feed.start()
            assert _until(lambda: {"tasks", "research", "today"} <= {k for k, _ in got}), got
            time.sleep(0.4)
            assert calls["hang"] == 1 and calls["bad"] > 1 and "home" not in feed.latest
            assert sum("no network" in str(c) for c in said.call_args_list) == 1             # said once
        assert len([1 for k, _ in got if k == "tasks"]) == 1, got                            # it never changed
        t0 = time.monotonic()
        feed.stop()
        feed.stop()
        assert time.monotonic() - t0 < 1 and NoPlayer.made[-1].on is False
        n = len(got)
        time.sleep(0.2)
        assert len(got) == n
        with mock.patch("builtins.print"):
            feed.start()
            assert _until(lambda: len(got) >= n + 2)
            time.sleep(0.2)
            assert calls["hang"] == 1                      # still hanging from before
            gate.set()
            assert _until(lambda: calls["hang"] > 1)
            feed.stop()
    finally:
        gate.set()
        feed.stop()
    assert _until(lambda: not _ours()), _ours()


def _turns(src, on_data=lambda *_a: None):
    """A run without its loop: turn(now) reads what is due and waits for it."""
    clock = Clock()
    feed = bs.Feed(on_data, sources=src, player=NoPlayer, clock=clock)
    run = bs._Run(feed)

    def turn(seconds=0.0):
        clock.t += seconds
        run.launch(clock.t)
        assert _until(lambda: not feed._busy)
        run.turn(clock.t)
    return feed, run, turn, clock


def test_rates_and_backoff():
    calls, tasks = [], []

    def engine():
        calls.append("e")
        return list(tasks)
    _f, _r, turn, _c = _turns({"engine": ("tasks", bs._task_pace, 60, engine)})
    turn()
    turn(5)
    assert len(calls) == 1
    tasks.append(_task("a"))
    turn(5.1)
    assert len(calls) == 2
    turn(2.1)
    assert len(calls) == 3
    fails = []

    def bad():
        fails.append(1)
        raise ValueError("x")
    _f, run, turn, _c = _turns({"events": ("today", 60, 120, bad)})
    run.state["events"].update(value=[_ev("Old", _at(9), _at(10))], good=run.began)
    with mock.patch("builtins.print"):
        turn()
        turn(61)
        assert len(fails) == 2 and run.value("events")
        turn(61)
        assert len(fails) == 2                 # waits longer after the second failure
        turn(61)
        assert len(fails) == 3 and run.value("events") is None


def test_only_changes_are_sent():
    got = []
    start = Clock().t
    ev = dt.datetime.fromtimestamp(start + 3600).astimezone()
    feed, _r, turn, clock = _turns({"events": ("today", 60, 600, lambda: [_ev("Lab", ev, ev + dt.timedelta(hours=1))])},
                                   lambda k, d: got.append((k, d and d["next"]["in_min"])))
    turn()
    clock.t -= clock.t % 60
    for _ in range(20):
        turn(6)
    assert len(got) in (2, 3) and got[0][1] - got[-1][1] in (1, 2), got
    assert feed.latest["today"]["next"]["title"] == "Lab"


def test_slow_sources_do_not_make_news():
    """A half-filled day isn't sent while the rest is still being read."""
    got, gate = [], threading.Event()
    clock = Clock()
    feed = bs.Feed(lambda k, d: got.append(k), player=NoPlayer, clock=clock,
                   sources={"todos": ("today", 60, 60, lambda: ["x"]), "events": ("today", 60, 60, lambda: gate.wait(5) and [])})
    run = bs._Run(feed)
    run.turn(clock.t)
    assert _until(lambda: feed._busy == {"events"})
    run.turn(clock.t)
    assert got == []
    clock.t += 7
    run.turn(clock.t)
    assert got == ["today"]
    gate.set()
    assert _until(lambda: not feed._busy)


def test_refresh_and_spotify_gate():
    calls = []
    feed, run, turn, clock = _turns({"spotify": ("music", 30, 90, lambda: calls.append("s")), "missions": ("tasks", 60, 60, lambda: calls.append("m") or [])})
    run.post("player", [{"title": "S", "artist": "", "app": "Chrome", "playing": True, "position": 1, "length": 9}])
    run.drain(clock.t)
    turn()
    assert calls == ["m"] and feed.latest["music"]["title"] == "S"
    run.post("player", [])
    run.drain(clock.t)
    turn(31)
    assert calls == ["m", "s"]
    feed._run = run
    feed.refresh("tasks")
    turn(1)
    assert calls == ["m", "s", "m"]


def test_player_leaves_nothing_behind():
    """The real watcher with a harmless program in place of PowerShell."""
    row = [{"app": "Spotify.exe", "title": "Song", "artist": "A", "status": "Playing", "current": True, "position": 3, "length": 9}]
    code = f"import time; print({json.dumps(json.dumps(row))}, flush=True); time.sleep(60)"
    started, real = [], subprocess.Popen

    def popen(*a, **k):
        started.append(real(*a, **k))
        return started[-1]
    got = []
    with mock.patch.object(bs._Player, "_command", staticmethod(lambda: [sys.executable, "-c", code])), \
            mock.patch("core.pc_media.subprocess.Popen", popen):
        feed = bs.Feed(lambda k, d: got.append((k, d)), sources={})
        for n in (1, 2):
            feed.start()
            assert _until(lambda: len(got) == n and got[-1][1], 8), got
            assert got[-1][0] == "music" and got[-1][1]["title"] == "Song" and got[-1][1]["app"] == "Spotify"
            t0 = time.monotonic()
            feed.stop()
            assert time.monotonic() - t0 < 1 and len(started) == n and started[-1].poll() is not None
            got[:] = got[:n]
    assert _until(lambda: not _ours() and not any(t.name == "pc_media" for t in threading.enumerate()))


def test_player_gives_up():
    sent = []
    p = bs._Player(sent.append)
    p._who.add("x")
    with mock.patch.object(bs.Watcher, "_again") as again:
        for _ in range(5):
            p._again()
    assert again.call_count == 2 and sent[-1] == []


# ── reading without leaving a trace ───────────────────────────────────────────

@contextmanager
def _modules(**fakes):
    """Stand-ins for plugins, so no real one (and its background thread) is loaded."""
    import plugins
    names = {f"plugins.{k}": v for k, v in fakes.items()}
    with mock.patch.dict(sys.modules, names):
        with mock.patch.multiple(plugins, create=True, **fakes):
            yield


def test_engine_is_never_made():
    from core.tasks import desktop
    with mock.patch.object(desktop, "_engine", None):
        assert bs._engine() == [] and desktop._engine is None


def test_engine_reading():
    from core.tasks import desktop
    from core.tasks.engine import TaskEngine
    with tempfile.TemporaryDirectory() as tmp:
        eng = TaskEngine(Path(tmp) / "t", Path(tmp) / "r", [ROOT / "agents"], autostart=False, log=lambda *_a: None)
        t = eng.start("compare things", agent="researcher")
        eng.store.mutate(t["id"], lambda x: x.update(status="running", started=time.time(), research={
            "phase": "investigate", "plan": {"subqs": [{"id": 1, "q": "one", "status": "done"}, {"id": 2, "q": "two", "status": "pending"}]}}))
        old = eng.start("old one", agent="general")
        eng.store.update(old["id"], status="done", finished=time.time() - 3 * 86400)
        before = {p.name: p.read_bytes() for p in (Path(tmp) / "t").glob("*.json")}
        with mock.patch.object(desktop, "_engine", eng):
            rows = bs._engine()
        assert len(rows) == 1 and rows[0]["research"] is True, rows
        assert bs.make_tasks({"engine": rows}, time.time())["running"][0]["progress"] == 0.4
        assert before == {p.name: p.read_bytes() for p in (Path(tmp) / "t").glob("*.json")}


def test_a_busy_file_is_left_alone():
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "Research Brief.json"
        store = types.SimpleNamespace(path=lambda name: Path(tmp) / name)
        brief = types.SimpleNamespace(FILE=f.name, get=lambda: {"headline": "h"}, mark_told=None, build=None)
        with _modules(_life_store=store, _research_brief=brief):
            assert bs._brief() == {"headline": "h"}              # no file yet is fine
            f.write_text('{"briefs": [', encoding="utf-8")
            try:
                bs._brief()
                raise AssertionError("read a broken file")
            except ValueError:
                pass
            assert [p.name for p in Path(tmp).iterdir()] == [f.name]


def test_spotify_needs_a_sign_in():
    from memory import config_manager as cm
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cm, "CONFIG_DIR", Path(tmp)):
        with _modules(spotify_control=types.SimpleNamespace()):
            assert bs._spotify() is None
            (Path(tmp) / "token_spotify.json").write_text("{}", encoding="utf-8")
            api = {"is_playing": True, "progress_ms": 5000, "item": {"name": "S", "artists": [{"name": "A"}], "duration_ms": 9000}}
            sys.modules["plugins.spotify_control"]._api = lambda *_a: api
            assert bs._spotify()["position"] == 5


def test_real_functions_exist():
    """The plugin functions the sources lean on, looked up in the source so nothing is started."""
    for path, names in {"plugins/daily_briefing.py": ("todos_due",), "plugins/_day_plan.py": ("load",), "plugins/errands.py": ("briefing_lines",),
                        "plugins/deadline_radar.py": ("upcoming", "_due"), "plugins/calendar_control.py": ("_fetch", "_day_start"),
                        "plugins/sitrep.py": ("src_missed", "src_systems", "src_weather", "src_inbox"), "plugins/_research_brief.py": ("get",),
                        "plugins/travel_advisor.py": ("next_leave",), "plugins/spotify_control.py": ("_api",), "plugins/_life_store.py": ("path",),
                        "plugins/mission_control.py": ("_load", "_progress", "_next_obj", "_days_left"), "actions/dev_agent.py": ("_job_snapshot",),
                        "core/home/board.py": ("board", "forget")}.items():
        text = (ROOT / path).read_text(encoding="utf-8")
        assert not [n for n in names if not re.search(rf"^def {n}\(", text, re.M)], path


# ── settings ──────────────────────────────────────────────────────────────────

def test_settings():
    from memory import config_manager as cm
    kept: dict = {}
    with mock.patch.object(cm, "get_plugin_config", lambda ns: dict(kept)), \
            mock.patch.object(cm, "save_plugin_config", lambda ns, v: kept.update(v) if ns == "big_screen" else 1 / 0):
        assert bs.settings() == {"screen": "auto", "motion": "auto", "last": None}
        with mock.patch.object(bs, "_windows_animations", lambda: False):
            assert bs.reduced_motion() is True
            bs.save_setting("motion", "full")
            assert bs.reduced_motion() is False
        with mock.patch.object(bs, "_windows_animations", side_effect=OSError):
            kept["motion"] = "nonsense"
            assert bs.settings()["motion"] == "auto" and bs.reduced_motion() is False
        bs.save_setting("motion", "reduced")
        bs.save_setting("screen", "DELL")
        assert bs.reduced_motion() is True and bs.settings()["screen"] == "DELL"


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
