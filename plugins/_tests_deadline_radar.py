"""
Offline tests for deadline_radar:  python -m plugins._tests_deadline_radar

Uses a temporary folder in place of "JARVIS Life/" and fixed clock values, so
nothing real is read or written and no nudge is sent.
"""
from __future__ import annotations

import datetime as dt
import tempfile
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp                       # before the plugin touches the store

from plugins import deadline_radar as dr          # noqa: E402

UTC = dt.timezone.utc
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def reset():
    dr._save({"deadlines": []})


def test_parse():
    today = dt.date(2026, 12, 10)
    d, lab = dr.parse_due("2027-01-23 23:59", "AoE", today)
    check("AoE is UTC-12", d == dt.datetime(2027, 1, 24, 11, 59, tzinfo=UTC) and lab == "AoE", str(d))
    d, lab = dr.parse_due("23 Jan 2027 AoE", "", today)
    check("date only = end of day, zone in text", d == dt.datetime(2027, 1, 24, 11, 59, tzinfo=UTC), str(d))
    d, _ = dr.parse_due("Jan 23rd, 5pm", "UTC+1", today)
    check("12h clock, no year", d == dt.datetime(2027, 1, 23, 16, 0, tzinfo=UTC), str(d))
    d, _ = dr.parse_due("March 3 at 17:00 PST", "", today)
    check("abbreviation PST", d == dt.datetime(2027, 3, 4, 1, 0, tzinfo=UTC), str(d))
    d, _ = dr.parse_due("2027-02-01T12:00:00", "UTC", today)
    check("ISO with T", d == dt.datetime(2027, 2, 1, 12, 0, tzinfo=UTC), str(d))
    d, _ = dr.parse_due("15/02/2027 09:30", "UTC+5:30", today)
    check("d/m/y with half-hour zone", d == dt.datetime(2027, 2, 15, 4, 0, tzinfo=UTC), str(d))
    for bad in ("someday", ""):
        try:
            dr.parse_due(bad, "", today)
            check(f"rejects {bad!r}", False)
        except ValueError:
            check(f"rejects {bad!r}", True)
    try:
        dr.parse_tz("Mars/Olympus")
        check("unknown zone", False)
    except ValueError:
        check("unknown zone", True)


def test_flow():
    reset()
    now = dt.datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    rec = dr.add("ICML full paper", "2027-01-30 23:59", "AoE", venue="ICML", now=now)
    check("kind guessed", rec["kind"] == "paper")
    check("nothing pre-used 51 days out", rec["nudged"] == [], str(rec["nudged"]))
    data = dr._load()
    check("no nudge yet", dr.due_nudges(data, now) == [])
    later = dt.datetime(2027, 1, 2, 0, 0, tzinfo=UTC)
    fire = dr.due_nudges(data, later)
    check("30-day nudge fires once", len(fire) == 1 and fire[0][1] == 720, str(fire))
    check("not twice", dr.due_nudges(data, later) == [])
    jump = dt.datetime(2027, 1, 30, 12, 0, tzinfo=UTC)                         # skipped days: one nudge, smallest
    fire = dr.due_nudges(data, jump)
    check("catch-up sends one nudge", len(fire) == 1 and fire[0][1] == 24, str(fire))
    dr._save(data)
    steps = dr.plan(rec, now)
    check("plan adds 5 steps", len(steps) == 5, str(len(steps)))
    check("plan is idempotent", dr.plan(rec, now) == [])
    check("briefing has the near step", any("ICML" in ln for ln in dr.briefing_lines(
        dt.datetime(2027, 1, 20, 8, 0, tzinfo=UTC))))
    check("mission line", dr.mission_line(dt.datetime(2027, 1, 29, 8, 0, tzinfo=UTC))[0].startswith("ICML"))
    before = next(dr._due(r) for r in dr._load()["deadlines"] if "proofread" in r["title"])
    out = dr.run({"action": "move", "query": "ICML full paper", "due": "2027-02-06 23:59"})
    check("move speaks", out.startswith("Moved ICML full paper"), out)
    data = dr._load()
    main = next(r for r in data["deadlines"] if r["title"] == "ICML full paper")
    check("move keeps AoE", main["tz"] == "AoE" and dr._due(main) == dt.datetime(2027, 2, 7, 11, 59, tzinfo=UTC))
    step = next(r for r in data["deadlines"] if r.get("parent") == main["id"] and "proofread" in r["title"])
    check("steps move with it", dr._due(step) - before == dt.timedelta(days=7), str(dr._due(step)))
    out = dr.run({"action": "done", "query": "ICML full paper"})
    check("done", "submitted" in out)
    check("done closes steps", all(r["done"] for r in dr._load()["deadlines"]))
    out = dr.run({"action": "list"})
    check("empty list", out == "No deadlines on the radar.", out)
    out = dr.run({"action": "add", "title": "APS abstract", "due": "nonsense"})
    check("bad add is a sentence", out.startswith("Sir,"), out)
    out = dr.run({"action": "remove", "query": "ICML full paper"})
    check("remove with steps", out.startswith("Removed") and dr._load()["deadlines"] == [], out)


if __name__ == "__main__":
    test_parse()
    test_flow()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
