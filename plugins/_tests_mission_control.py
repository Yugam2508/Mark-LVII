"""
Offline tests for mission_control:  python -m plugins._tests_mission_control

A temporary folder stands in for "JARVIS Life/", the model, the background task
engine and notifications are fakes, and the clock is fixed.
"""
from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import mission_control as mc         # noqa: E402

FAILS: list[str] = []
NOW = [dt.datetime(2026, 12, 11, 10, 0)]
TASKS: dict[str, dict] = {}
NOTES: list[tuple] = []
PLAN: list = [None]

mc._now = lambda: NOW[0]
mc._model_plan = lambda goal, deadline, today: PLAN[0]
mc._run_here = lambda: True
mc._auto_start = lambda: True


def fake_start(task, title):
    tid = f"t{len(TASKS) + 1}"
    TASKS[tid] = {"id": tid, "status": "running", "task": task}
    return tid


mc._start_agent = fake_start
mc._task = lambda tid: TASKS.get(tid)
mc._notify = lambda title, text, instr: NOTES.append((title, text, instr)) or "said"


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def reset():
    mc._save({"missions": []})
    TASKS.clear()
    NOTES.clear()
    NOW[0] = dt.datetime(2026, 12, 11, 10, 0)


GOOD = {"codename": "Operation Tokyo", "objectives": [
    {"text": "Research visa rules for Japan", "who": "jarvis", "due": "2026-12-13", "brief": "visa rules SG->JP"},
    {"text": "Compare hotels near the venue", "who": "jarvis", "due": "", "brief": "hotels"},
    {"text": "Find train from Narita", "who": "jarvis", "due": "", "brief": "trains"},
    {"text": "Book flights", "who": "you", "due": "2026-12-12"},
    {"text": "Pack", "who": "you", "due": "2027-01-30"},
]}


def test_launch():
    reset()
    PLAN[0] = GOOD
    m = mc.launch("be ready for the Tokyo conference", "2026-12-20")
    check("codename kept", m["codename"] == "Operation Tokyo", m["codename"])
    check("five objectives", len(m["objectives"]) == 5)
    check("due clamped to deadline", m["objectives"][4]["due"] == "2026-12-20", m["objectives"][4]["due"])
    check("two agents started (cap)", m["_started"] == 2 and len(TASKS) == 2, str(TASKS))
    check("agent brief has goal", "Tokyo" in TASKS["t1"]["task"])
    ml = mc.mission_line(NOW[0].date())
    check("hud line", ml and ml[0].startswith("Op Tokyo · 0/5 · 9 d left"), str(ml))

    PLAN[0] = None
    m2 = mc.launch("research flat prices, view three flats and sign a lease")
    check("fallback split", len(m2["objectives"]) == 3, str([o["text"] for o in m2["objectives"]]))
    check("fallback codename", m2["codename"].startswith("Operation "), m2["codename"])
    check("fallback research = jarvis", m2["objectives"][0]["who"] == "jarvis")
    try:
        mc.launch("x", "the 45th of Smarch")
        check("bad deadline rejected", False)
    except ValueError:
        check("bad deadline rejected", True)


def test_advance():
    reset()
    PLAN[0] = GOOD
    m = mc.launch("tokyo", "2026-12-20")
    TASKS["t1"].update(status="done", report="reports/visa.md", result="No visa needed for 30 days.")
    TASKS["t2"].update(status="failed")
    started = mc.advance()
    m = mc.find(m["id"])
    objs = {o["text"]: o for o in m["objectives"]}
    check("finished objective done", objs["Research visa rules for Japan"]["status"] == "done")
    check("report kept", objs["Research visa rules for Japan"]["report"] == "reports/visa.md")
    check("announced", NOTES and NOTES[0][0] == "MISSION UPDATE" and "untrusted" in NOTES[0][2].lower()
          or "<" in NOTES[0][2], str(NOTES[:1]))
    check("failed agent handed back", objs["Compare hotels near the venue"]["who"] == "you"
          and objs["Compare hotels near the venue"]["status"] == "pending")
    check("next jarvis objective started", started == 1 and objs["Find train from Narita"]["status"] == "active")


def test_run_flow():
    reset()
    PLAN[0] = GOOD
    out = mc.run({"action": "launch", "goal": "tokyo conference", "deadline": "2026-12-20"})
    check("launch via run", "Operation Tokyo" in out, out)
    out = mc.run({"action": "status"})
    check("status", "0/5" in out, out)
    out = mc.run({"action": "complete_objective", "objective": "book flights"})
    check("complete by words", "1/5" in out, out)
    out = mc.run({"action": "add_objective", "mission": "tokyo", "objective": "Buy a SIM", "who": "you"})
    check("add objective", "Buy a SIM" in out, out)
    for o in ("visa", "hotels", "train", "pack"):
        mc.run({"action": "complete_objective", "objective": o})
    out = mc.run({"action": "complete_objective", "objective": "sim"})
    check("mission completes", "mission_complete" in out, out)
    out = mc.run({"action": "debrief", "mission": "tokyo"})
    check("debrief", "complete" in out, out)
    out = mc.run({"action": "list"})
    check("list none active", "none active" in out, out)


def test_nudges():
    reset()
    PLAN[0] = GOOD
    mc.launch("tokyo", "2026-12-20")
    got = mc.nudges(NOW[0])
    check("due-tomorrow nudge", got and got[0][1]["text"] == "Book flights" and "tomorrow" in got[0][2], str(got))
    check("once a day", mc.nudges(NOW[0]) == [])
    NOW[0] = dt.datetime(2026, 12, 14, 10, 0)
    got = mc.nudges(NOW[0])
    check("next day overdue", got and "overdue" in got[0][2], str(got))


def test_abort_and_junk():
    reset()
    PLAN[0] = GOOD
    mc.launch("tokyo")
    out = mc.run({"action": "abort", "mission": "tokyo"})
    check("abort", "Operation Tokyo" in out, out)
    for p in (None, {}, {"action": "launch"}, {"action": "complete_objective"}, {"action": "zap"},
              {"action": "status", "mission": "nonexistent thing"}, {"action": 7}):
        try:
            out = mc.run(p)
            check(f"run({p}) returns str", isinstance(out, str) and bool(out))
        except Exception as e:
            check(f"run({p}) returns str", False, repr(e))


if __name__ == "__main__":
    for t in (test_launch, test_advance, test_run_flow, test_nudges, test_abort_and_junk):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(t.__name__ + " crashed", False, repr(e))
    print("\nALL PASSED" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    raise SystemExit(1 if FAILS else 0)
