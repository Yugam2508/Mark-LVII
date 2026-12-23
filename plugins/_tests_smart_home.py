"""
Offline tests for AC state/energy, AC comfort plans, home health and scenes:

    python -m plugins._tests_smart_home

No phone, no Home Assistant, no network: the IR send, HA and weather are fakes, files go to a temp folder.
"""
from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from core.home import ac_state
from core.home import steps as S

_tmp = Path(tempfile.mkdtemp())
ac_state.PATH = _tmp / "ac_state.json"
from core import hub_care  # noqa: E402
hub_care.PATH = _tmp / "hub_care.json"

from plugins import aircon, ac_comfort as C, home_health as H, home_scenes as SC  # noqa: E402

C.PATH = _tmp / "ac_plans.json"
H.PATH = _tmp / "home_health.json"
SC.PATH = _tmp / "home_scenes.json"

SENT: list[str] = []
CODES = {"on": "0000 1", "off": "0000 2", **{f"temp_{t}": f"0000 {t}" for t in (22, 23, 24, 25, 26, 27)}}
aircon.codes = lambda: dict(CODES)


def fake_send(cmd):
    SENT.append(cmd)
    ac_state.record(cmd)
    return "status=unverified action=aircon"


aircon.send = fake_send
C.send = fake_send
C.room_temp = lambda: ROOM[0]
C.outdoor_temp = lambda: OUT[0]
C.setting = lambda k: {**C.DEFAULTS, "room_sensor": "sensor.bed"}.get(k) if not isinstance(
    C.DEFAULTS.get(k), (int, float)) else float(C.DEFAULTS[k])
C._notify = lambda *a, **k: None
ROOM, OUT = [None], [None]
FAILS: list[str] = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


T0 = dt.datetime(2026, 12, 7, 22, 0)   # a Monday


def test_state_and_energy():
    ac_state.record("off", T0 - dt.timedelta(hours=1))
    ac_state.record("temp_24", T0)
    ac_state.record("temp_26", T0 + dt.timedelta(hours=2))          # midnight
    ac_state.record("off", T0 + dt.timedelta(hours=9))               # 07:00
    st = ac_state.state()
    check("state off after off", st["power"] == "off" and st["setpoint"] == 26, str(st))
    e = ac_state.energy(T0 - dt.timedelta(days=1), T0 + dt.timedelta(days=1), 1.0, 0.3, now=T0 + dt.timedelta(days=1))
    check("9 hours", e["hours"] == 9.0, str(e))
    # 2h at 24 (factor 1.04) + 7h at 26 (0.96) = 2.08 + 6.72 = 8.8 kWh
    check("kWh weighted by setpoint", abs(e["kwh"] - 8.8) < 0.01, str(e))
    check("split by day", list(e["days"]) == ["2026-12-07", "2026-12-08"] and e["days"]["2026-12-07"][0] == 2.0,
          str(e["days"]))
    check("cost", abs(e["cost"] - 2.64) < 0.01, str(e))
    check("interpret cool_24", ac_state.interpret("cool_24") == {"power": "on", "mode": "cool", "setpoint": 24})
    check("interpret junk", ac_state.interpret("swing") == {})
    s, e2, label = ac_state.period("last_month", dt.datetime(2026, 12, 11, 9))
    check("last month", s == dt.datetime(2026, 11, 1) and e2 == dt.datetime(2026, 12, 1) and label == "November")


def test_on_for():
    ac_state.record("on", T0)
    check("on_for", abs(ac_state.on_for(T0 + dt.timedelta(hours=3)) - 3) < 1e-6)
    ac_state.record("off", T0 + dt.timedelta(hours=3))
    check("on_for when off", ac_state.on_for(T0 + dt.timedelta(hours=4)) == 0)


def test_parsing():
    check("weekdays", C.parse_days("weekdays") == [0, 1, 2, 3, 4])
    check("weeknights", C.parse_days("every weeknight") == [0, 1, 2, 3, 4])
    check("weekends", C.parse_days("weekends") == [5, 6])
    check("named", C.parse_days("Tuesday and Thursday") == [1, 3])
    check("once", C.parse_days("once") == [])
    check("6pm", C.hhmm("6pm") == "18:00" and C.hhmm("22:30") == "22:30" and C.hhmm("25:00") is None)


def test_next_fire():
    p = {"at": "22:30", "days": [0, 1, 2, 3, 4]}
    sat = dt.datetime(2026, 12, 12, 10, 0)
    check("skips weekend", C.next_fire(p, sat) == dt.datetime(2026, 12, 14, 22, 30))
    p2 = dict(p, last="2026-12-14T22:30")
    check("not twice", C.next_fire(p2, dt.datetime(2026, 12, 14, 22, 31)) == dt.datetime(2026, 12, 15, 22, 30))
    check("just missed still due", C.next_fire(p, dt.datetime(2026, 12, 14, 22, 40)) == dt.datetime(2026, 12, 14, 22, 30))


def test_tick_plans():
    C.save({"plans": [{"id": "a", "at": "22:30", "days": [0], "command": "temp_25"},
                      {"id": "b", "at": "18:00", "days": [0], "command": "on", "if_above": 30},
                      {"id": "c", "at": "07:00", "days": [], "date": "2026-12-15", "command": "off"}],
            "hold": None, "paused": False, "warned_since": None})
    SENT.clear()
    OUT[0] = 28.0
    did = C.tick(dt.datetime(2026, 12, 14, 18, 1))
    check("condition blocks", SENT == [] and any("skipped" in x for x in did), str(did))
    ROOM[0] = 31.0
    C.tick(dt.datetime(2026, 12, 14, 18, 2))
    check("fires once per day", SENT == [], str(SENT))
    C.tick(dt.datetime(2026, 12, 14, 22, 31))
    check("weekly plan fires", SENT == ["temp_25"], str(SENT))
    C.tick(dt.datetime(2026, 12, 15, 8, 0))
    check("missed once-plan skipped", "off" not in SENT, str(SENT))
    check("once-plan removed", [p["id"] for p in C.load()["plans"]] == ["a", "b"], str(C.load()["plans"]))
    ROOM[0] = None


def test_hold_step():
    have = {22, 23, 24, 25, 26, 27}
    check("warm room -> colder", C.hold_step(26.5, 25, 25, have) == 24)
    check("cold room -> warmer", C.hold_step(23.8, 25, 24, have) == 25)
    check("in band -> nothing", C.hold_step(25.3, 25, 25, have) is None)
    check("skips missing codes", C.hold_step(27, 25, 25, {22, 25}) == 22)
    check("respects floor", C.hold_step(30, 25, 20, have, lo=20) is None)


def test_hold_tick():
    ac_state.record("temp_25", dt.datetime(2026, 12, 14, 21, 0))
    C.save({"plans": [], "hold": {"target": 25, "until": "2026-12-15T07:00", "checked": None},
            "paused": False, "warned_since": None})
    SENT.clear()
    ROOM[0] = 27.0
    C.tick(dt.datetime(2026, 12, 14, 23, 0))
    check("hold nudges down", SENT == ["temp_24"], str(SENT))
    C.tick(dt.datetime(2026, 12, 14, 23, 5))
    check("waits 10 min", SENT == ["temp_24"], str(SENT))
    C.tick(dt.datetime(2026, 12, 15, 7, 1))
    check("hold ends", C.load()["hold"] is None)
    ROOM[0] = None


def test_long_run():
    ac_state.record("off", dt.datetime(2026, 12, 14, 0, 0))
    ac_state.record("on", dt.datetime(2026, 12, 14, 9, 0))
    C.save({"plans": [], "hold": None, "paused": False, "warned_since": None})
    did = C.tick(dt.datetime(2026, 12, 14, 17, 30))
    check("warns after 8h", "long-run warning" in did, str(did))
    did = C.tick(dt.datetime(2026, 12, 14, 18, 0))
    check("warns once", "long-run warning" not in did, str(did))


def test_sleep_curve():
    b = dt.datetime(2026, 12, 14, 23, 0)
    s = C.sleep_curve(24, 1, 60, 27, {24, 25, 27}, b, dt.datetime(2026, 12, 15, 7, 0))
    check("curve", [c for _, c in s] == ["temp_24", "temp_25", "temp_27", "off"], str(s))
    check("curve times", s[2][0] == dt.datetime(2026, 12, 15, 2, 0))


def test_steps():
    st = S.parse("keep the room at 25")
    check("step hold", st.get("tool") == "ac_comfort" and st["args"] == {"action": "hold", "target": 25}, str(st))
    st = S.parse("AC sleep curve from 24")
    check("step sleep curve", st.get("tool") == "ac_comfort" and st["args"].get("start") == 24, str(st))
    check("AC to 24 unchanged", S.parse("AC to 24")["tool"] == "aircon")


NOW = dt.datetime(2026, 12, 11, 9, 0, tzinfo=dt.timezone.utc)
STATES = [
    {"entity_id": "light.desk", "state": "unavailable", "attributes": {"friendly_name": "Desk lamp"}},
    {"entity_id": "sensor.door_battery", "state": "12", "attributes": {"device_class": "battery",
                                                                       "friendly_name": "Door battery"}},
    {"entity_id": "sensor.remote_battery", "state": "80", "attributes": {"device_class": "battery"}},
    {"entity_id": "sensor.bed_temp", "state": "26.1", "last_reported": "2026-12-05T09:00:00+00:00",
     "attributes": {"device_class": "temperature", "friendly_name": "Bedroom temperature"}},
    {"entity_id": "scene.movie", "state": "unknown", "attributes": {}},
    {"entity_id": "button.restart", "state": "unavailable", "attributes": {}},
    {"entity_id": "binary_sensor.window_battery", "state": "on",
     "attributes": {"device_class": "battery", "friendly_name": "Window battery"}},
]


def test_health():
    probs = H.assess(STATES, NOW)
    keys = sorted(p["key"] for p in probs)
    check("health finds offline, battery, stale", keys == ["battery:binary_sensor.window_battery",
                                                           "battery:sensor.door_battery", "offline:light.desk",
                                                           "stale:sensor.bed_temp"], str(keys))
    probs = H.assess(STATES, NOW, ignored=["light.desk"])
    check("ignored left out", not any("desk" in p["key"] for p in probs))


def test_daily_only_new():
    H.check_all = lambda now=None: (H.assess(STATES, NOW), "7 entities")
    sent = []
    H.addons.notify = lambda *a, **k: sent.append(a[0])
    new = H.daily()
    check("first daily reports warnings", len(new) == 3 and len(sent) == 1, str(new))
    new = H.daily()
    check("second daily quiet", new == [] and len(sent) == 1)


def test_scenes():
    st = [{"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk", "brightness": 128,
                                                                    "color_mode": "color_temp",
                                                                    "color_temp_kelvin": 2700}},
          {"entity_id": "light.strip", "state": "on", "attributes": {"brightness": 255, "color_mode": "hs",
                                                                     "rgb_color": [0, 0, 255]}},
          {"entity_id": "light.ceiling", "state": "off", "attributes": {}},
          {"entity_id": "switch.kettle", "state": "on", "attributes": {}}]
    snap = SC.snapshot(st, SC.DOMAINS_LIGHTS)
    check("snapshot lights only", sorted(snap) == ["light.ceiling", "light.desk", "light.strip"])
    c = SC.calls({"entities": snap})
    check("restore warm", ("light", "turn_on", {"entity_id": "light.desk", "brightness": 128,
                                                 "color_temp_kelvin": 2700}) in c, str(c))
    check("restore colour", ("light", "turn_on", {"entity_id": "light.strip", "brightness": 255,
                                                   "rgb_color": [0, 0, 255]}) in c, str(c))
    check("restore off", ("homeassistant", "turn_off", {"entity_id": "light.ceiling"}) in c)
    SC._save({"movie night": {"entities": snap, "ac": "temp_24"}})
    check("find by phrase", SC.find("Movie night scene") == "movie night" and SC.find("movie") == "movie night")
    import plugins.home_assistant as HA
    calls = []
    HA._call = lambda d, s, data: calls.append((d, s))
    SENT.clear()
    r = SC.apply("movie night")
    check("apply runs all", len(calls) == 3 and SENT == ["temp_24"] and "status=done" in r, r)


def test_energy():
    from plugins import home_energy as E
    st = [{"entity_id": "sensor.pc_power", "state": "120", "attributes": {"device_class": "power",
                                                                          "friendly_name": "PC plug power"}},
          {"entity_id": "sensor.pc_energy", "state": "10.5", "attributes": {"device_class": "energy",
                                                                            "unit_of_measurement": "kWh",
                                                                            "friendly_name": "PC plug energy"}},
          {"entity_id": "sensor.tv_power", "state": "0.4", "attributes": {"device_class": "power",
                                                                          "unit_of_measurement": "kW"}},
          {"entity_id": "sensor.temp", "state": "26", "attributes": {"device_class": "temperature"}}]
    ms = E.meters(st)
    check("meters", len(ms) == 3 and next(m for m in ms if m["entity_id"] == "sensor.tv_power")["value"] == 400)
    t0 = dt.datetime(2026, 12, 1, 0, 0)
    pts = [(t0, 100.0), (t0 + dt.timedelta(hours=2), 0.0), (t0 + dt.timedelta(hours=3), 1000.0)]
    k = E.integrate_power(pts, t0, t0 + dt.timedelta(hours=4))
    check("integrate power", abs(k - 1.2) < 1e-9, str(k))
    check("meter rise with reset", abs(E.meter_rise([10, 11, 12.5, 0.2, 1.0]) - 3.5) < 1e-9)
    check("pick prefers meter", E._pick(ms, "pc plug")[0]["entity_id"] == "sensor.pc_energy")
    fake = lambda e, s, en: {"sensor.pc_energy": [(t0, 10.0), (t0 + dt.timedelta(hours=5), 12.0)]}
    check("usage", E.usage([ms[1]], t0, t0 + dt.timedelta(days=1), history=fake) == {"sensor.pc_energy": 2.0})


def test_watch():
    from plugins import home_watch as W
    W.PATH = _tmp / "home_watch.json"
    since = dt.datetime(2026, 12, 11, 9, 0, tzinfo=dt.timezone.utc)
    st = [{"entity_id": "binary_sensor.front_door", "state": "on", "last_changed": "2026-12-11T09:05:00+00:00",
           "attributes": {"device_class": "door", "friendly_name": "Front door"}},
          {"entity_id": "binary_sensor.hall_motion", "state": "on", "last_changed": "2026-12-11T08:55:00+00:00",
           "attributes": {"device_class": "motion"}},
          {"entity_id": "binary_sensor.kettle", "state": "on", "last_changed": "2026-12-11T09:05:00+00:00",
           "attributes": {"device_class": "power"}}]
    check("tripped only new watch sensors", [t["entity_id"] for t in W.tripped(st, since)] == ["binary_sensor.front_door"])
    check("armed rules", W.armed("auto", True) and not W.armed("auto", False) and W.armed("on", False)
          and not W.armed("off", True))
    check("vacation window", W.in_window(dt.datetime(2026, 1, 1, 19, 0)) and not W.in_window(dt.datetime(2026, 1, 1, 23, 45)))
    n = dt.datetime(2026, 12, 11, 12, 0)
    pts = [(n - dt.timedelta(hours=4), 75.0), (n - dt.timedelta(hours=2), 78.0), (n, 72.0)]
    check("damp", W.damp(pts, n))
    check("not damp if a dip", not W.damp(pts[:2] + [(n - dt.timedelta(hours=1), 65.0), (n, 72.0)], n))
    check("not damp without 3h of data", not W.damp([(n - dt.timedelta(hours=1), 80.0), (n, 80.0)], n))
    pushed = []
    W._push = lambda t, x: pushed.append(t)
    W.setting = lambda k, d=None: {"mode": "on"}.get(k, d)
    W.away = lambda: True
    W.save({"watch_since": "2026-12-11T09:00:00+00:00"})
    did = W.tick(dt.datetime(2026, 12, 11, 9, 6, tzinfo=dt.timezone.utc), st)
    check("alert sent", pushed == ["Home: Front door"], str(did))
    W.tick(dt.datetime(2026, 12, 11, 9, 7, tzinfo=dt.timezone.utc), st)
    check("not twice", len(pushed) == 1)


def test_batch3():
    have = {22, 24, 25, 26}
    check("nudge cooler skips gap", C.nudge_target(25, -1, have) == 24 and C.nudge_target(24, -1, have) == 22)
    check("nudge warmer", C.nudge_target(24, 1, have) == 25)
    check("nudge unknown", C.nudge_target(None, -1, have) is None)
    for txt, d in (("make it a bit cooler", -1), ("AC warmer", 1), ("colder", -1)):
        st = S.parse(txt)
        check(f"step {txt!r}", st.get("tool") == "ac_comfort" and st["args"] == {"action": "nudge", "delta": d}, str(st))
    C.save({"plans": [], "hold": None, "paused": False, "warned_since": None})
    now = dt.datetime(2026, 12, 20, 10, 0)
    h = C.filter_hours(now)
    check("filter hours from log", h > 9, str(h))
    d = C.load()
    d["filter_cleaned"] = "2026-12-19T00:00"
    C.save(d)
    check("filter hours since clean", C.filter_hours(now) < h)
    ac_state.record("off", dt.datetime(2026, 12, 19, 0, 0))
    ac_state.record("on", dt.datetime(2026, 12, 19, 20, 0))
    ac_state.record("off", dt.datetime(2026, 12, 19, 23, 0))
    lines = C.briefing_lines(now)
    check("briefing yesterday", any("AC yesterday: 3.0 h" in x for x in lines), str(lines))


def test_ir_remote():
    from plugins import ir_remote as R
    import plugins.home_assistant as HA
    store = {"tv": {"power": "0000 1", "volume_up": "0000 2"}, "bedroom_fan": {"on": "0000 3", "off": "0000 4",
                                                                            "speed_up": "0000 5"}}
    R.devices = lambda: {k: dict(v) for k, v in store.items()}
    sent = []
    import plugins.phone_control as PC
    PC.phone = lambda a, args, t=0: (sent.append(args["code"]), {"ok": True})[1]
    check("find fuzzy", R.find_device("the bedroom fan") == "bedroom_fan" and R.find_device("fan") == "bedroom_fan")
    check("resolve toggle", R.resolve("off", store["tv"]) == ("power", True))
    check("resolve alias", R.resolve("louder", store["tv"]) == ("volume_up", False))
    r = R.press("tv", "louder", 3)
    check("press repeat", sent == ["0000 2"] * 3 and "unverified" in r, r)
    sent.clear()
    r = R.press("tv", "off")
    check("toggle note", sent == ["0000 1"] and "toggle" in r, r)
    def no_ha(*a, **k):
        raise RuntimeError("Home Assistant is not set up")
    HA._entities = no_ha
    sent.clear()
    r = HA.run({"action": "turn_off", "target": "bedroom fan"})
    check("HA falls back to IR", sent == ["0000 4"], r)
    st = S.parse("TV volume up 3 times")
    check("step ir", st.get("tool") == "ir_remote" and st["args"] == {"action": "press", "device": "tv",
                                                                       "button": "volume up", "repeat": 3}, str(st))
    check("tv off stays HA", S.parse("tv off").get("tool") == "home_assistant")
    check("fan scene not IR", S.parse("scene movie").get("tool") == "home_assistant")
    r = HA.run({"action": "turn_off", "target": "kitchen light"})
    check("no IR -> HA error kept", "not set up" in r, r)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{'ALL OK' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    raise SystemExit(1 if FAILS else 0)
