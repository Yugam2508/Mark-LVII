"""
Offline tests for interjections:  python -m plugins._tests_interjections

Every input (clock, presence, idle time, battery, disk, CPU, weather, calendar,
deadlines, speech) is replaced through interjections._env, and the state file
goes to a temporary folder. Nothing is spoken and nothing real is read.
"""
from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from plugins import interjections as ij

FAILS: list[str] = []
ij.STATE_FILE = Path(tempfile.mkdtemp()) / "interjections.json"
SAID: list[str] = []
SHOWN: list[tuple] = []
ENV: dict = {}


def base_env(now: dt.datetime) -> dict:
    return {"clock": lambda: now.timestamp(), "presence": lambda: ("free", ""), "idle": lambda: 30.0,
            "policy": lambda: {"mode": "normal"}, "quiet": lambda: False, "battery": lambda: None,
            "disk": lambda: 50.0, "top_cpu": lambda: None, "weather": lambda: None,
            "calendar": lambda n: [], "deadlines": lambda ts: [], "missed": lambda: 0,
            "say": lambda text: SAID.append(text) or True, "show": lambda t, x: SHOWN.append((t, x)),
            "get_cfg": lambda: {}, "save_cfg": lambda v: None, "run_here": lambda: True}


def reset(now: dt.datetime, **over) -> None:
    ij._state = {"history": [], "dropped": {}}
    ij._loaded = True
    ij._pending.clear()
    ij.tracker.reset()
    SAID.clear()
    SHOWN.clear()
    env = base_env(now)
    env.update(over)
    ij._env.clear()
    ij._env.update(env)


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def ctx(now: dt.datetime, idle: float = 30.0) -> ij.Ctx:
    return ij.Ctx(now.timestamp(), now, idle, ij.cfg(), ij.tracker)


DAY = dt.datetime(2026, 12, 11, 14, 0)


def wx(now: dt.datetime, probs: list[int], hi: float = 30.0) -> dict:
    start = now.replace(minute=0)
    times = [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(len(probs))]
    return {"hourly": {"time": times, "precipitation_probability": probs},
            "current": {"time": now.strftime("%Y-%m-%dT%H:%M"), "temperature_2m": hi - 2},
            "daily": {"temperature_2m_max": [hi]}}


def test_moments():
    late = dt.datetime(2026, 12, 12, 2, 10)
    reset(late, calendar=lambda n: ["09:00 Lab meeting @ S16"])
    m = ij.m_late_night(ctx(late))
    check("late night fires", m is not None and "09:00" in m.facts and "Lab" in m.outside, str(m))
    check("late night not when away", ij.m_late_night(ctx(late, idle=600)) is None)
    reset(DAY)
    check("late night not at 2pm", ij.m_late_night(ctx(DAY)) is None)

    reset(DAY)
    ij.tracker.sample(DAY.timestamp() - 120 * 60, 1.0)
    check("long stretch fires", ij.m_long_stretch(ctx(DAY)) is not None)
    reset(DAY)
    ij.tracker.sample(DAY.timestamp() - 30 * 60, 1.0)
    check("short stretch quiet", ij.m_long_stretch(ctx(DAY)) is None)

    reset(DAY, battery=lambda: (8, False))
    m = ij.m_battery(ctx(DAY))
    check("battery critical = p3", m is not None and m.priority == 3, str(m))
    reset(DAY, battery=lambda: (8, True))
    check("battery charging quiet", ij.m_battery(ctx(DAY)) is None)

    now = DAY.replace(minute=25)
    reset(now, weather=lambda: wx(now, [10, 80, 90, 40]))
    m = ij.m_rain(ctx(now))
    check("rain in 35 min fires", m is not None and "15:00" in m.facts, str(m))
    reset(now, weather=lambda: wx(now, [70, 80, 90]))
    check("already raining quiet", ij.m_rain(ctx(now)) is None)
    night = dt.datetime(2026, 12, 11, 22, 25)
    reset(night, weather=lambda: wx(night, [10, 80]))
    check("rain not at night", ij.m_rain(ctx(night)) is None)

    reset(DAY, weather=lambda: wx(DAY, [0, 0], hi=35))
    check("hot day fires", ij.m_hot(ctx(DAY)) is not None)
    reset(DAY, disk=lambda: 1.5)
    m = ij.m_disk(ctx(DAY))
    check("disk nearly full = p3", m is not None and m.priority == 3, str(m))

    reset(DAY)
    ij.tracker.sample(DAY.timestamp() - 11 * 60, 1.0, (97.0, "blender.exe"))
    ij.tracker.sample(DAY.timestamp(), 1.0, (97.0, "blender.exe"))
    m = ij.m_cpu(ctx(DAY))
    check("cpu hog fires, name untrusted", m is not None and m.outside == "blender.exe"
          and "blender" not in m.facts, str(m))

    reset(DAY, deadlines=lambda ts: [("ab12", "ICML paper", 2.5)])
    m = ij.m_deadline(ctx(DAY))
    check("deadline <3h = p3", m is not None and m.priority == 3 and m.key == "deadline:ab12", str(m))

    reset(DAY, missed=lambda: 3)
    ij.tracker.sample(DAY.timestamp() - 3600, 3000.0)       # away
    ij.tracker.sample(DAY.timestamp(), 5.0)                 # back
    m = ij.m_welcome_back(ctx(DAY))
    check("welcome back with missed", m is not None and "3 notices" in m.facts, str(m))


def test_gate():
    m = ij.Moment("hot_day", 1, "hot", 20.0)
    p3 = ij.Moment("battery_low", 3, "low", 1.0)
    reset(DAY)
    conf = ij.cfg()
    ts = DAY.timestamp()
    check("gate open", ij.gate(m, ts, 30, conf)[0])
    check("typing waits", ij.gate(m, ts, 2, conf) == (False, "typing right now"))
    check("no recent input", not ij.gate(m, ts, 600, conf)[0])
    reset(DAY, presence=lambda: ("busy", "on a call"))
    check("busy blocks", not ij.gate(p3, ts, 30, conf)[0])
    reset(DAY, quiet=lambda: True)
    check("quiet hours block", ij.gate(m, ts, 30, conf, True) == (False, "quiet hours"))
    reset(DAY, policy=lambda: {"mode": "study"})
    check("study blocks p1", not ij.gate(m, ts, 30, conf)[0])
    check("study lets p3", ij.gate(p3, ts, 30, conf)[0])
    reset(DAY, policy=lambda: {"mode": "gaming"})
    check("gaming blocks p3", not ij.gate(p3, ts, 30, conf)[0])
    reset(DAY)
    ij._state["history"] = [{"ts": ts - 600, "key": "x", "kind": "x"}]
    check("20 min gap", ij.gate(m, ts, 30, conf) == (False, "spoke less than 20 minutes ago"))
    check("p3 bypasses gap", ij.gate(p3, ts, 30, conf)[0])
    ij._state["history"] = [{"ts": ts - 3000, "key": "x", "kind": "x"}, {"ts": ts - 1500, "key": "y", "kind": "y"}]
    check("hourly cap", ij.gate(p3, ts, 30, conf) == (False, "hourly limit reached"))


def test_tick():
    reset(DAY, battery=lambda: (15, False))
    said = ij.tick()
    check("tick speaks battery", said is not None and said.kind == "battery_low" and len(SAID) == 1)
    check("instruction names Yugam", "Yugam" in SAID[0] and "ONE" in SAID[0])
    check("shown on screen", SHOWN and SHOWN[0][0] == "JARVIS")
    check("cooldown: not again", ij.tick() is None and len(SAID) == 1)

    reset(DAY, battery=lambda: (15, False), idle=lambda: 2.0)
    check("typing: held", ij.tick() is None and "battery_low" in ij._pending)
    later = DAY + dt.timedelta(minutes=31)
    ij._env["clock"] = lambda: later.timestamp()
    ij._env["idle"] = lambda: 30.0
    ij._env["battery"] = lambda: (90, True)
    check("stale moment dropped", ij.tick() is None and "battery_low" not in ij._pending
          and "battery_low" in ij._state["dropped"])

    reset(DAY, battery=lambda: (15, False), say=lambda t: False)
    check("say fails: no card, stays pending", ij.tick() is None and not SHOWN and "battery_low" in ij._pending)

    reset(DAY, battery=lambda: (15, False), get_cfg=lambda: {"enabled": False})
    check("disabled: silent", ij.tick() is None and not SAID)


def test_no_repeat_hint():
    reset(DAY)
    ij._state["history"] = [{"ts": DAY.timestamp() - 9000, "key": "hot_day", "kind": "hot_day"}]
    text = ij.instruction(ij.Moment("hot_day", 1, "hot", 20.0))
    check("instruction asks for a fresh angle", "fresh angle" in text, text)


def test_run():
    reset(DAY)
    for p in (None, {}, {"action": "status"}, {"action": "why"}, {"action": "quieter"},
              {"action": "chattier"}, {"action": "turn_off"}, {"action": "turn_on"}, {"action": "test"},
              {"action": "explode"}, {"action": 5}):
        try:
            out = ij.run(p)
            check(f"run({p}) returns str", isinstance(out, str) and bool(out))
        except Exception as e:
            check(f"run({p}) returns str", False, repr(e))
    check("summary line is str", isinstance(ij.summary_line(), str))


if __name__ == "__main__":
    for t in (test_moments, test_gate, test_tick, test_no_repeat_hint, test_run):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    raise SystemExit(1 if FAILS else 0)
