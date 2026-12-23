"""
Offline tests for month / year reviews and patterns:  python -m plugins._tests_life_stats

A temporary folder stands in for "JARVIS Life/"; the numbers are made up with a known answer.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
from pathlib import Path

import numpy as np

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from core import screen_time                       # noqa: E402
from plugins import _life_stats as ls, _research_week as _rw   # noqa: E402
from plugins import focus_guard, money_tracker, study_timer, weekly_review as wr   # noqa: E402

screen_time.DIR = _tmp / "screen"
focus_guard._log_path = lambda: _tmp / "focus.json"
study_timer.LOG_FILE = _tmp / "study.json"
money_tracker.read_rows = lambda: [{"date": "2026-12-03", "amount": 30.0, "category": "food"},
                                   {"date": "2026-11-03", "amount": 20.0, "category": "food"}]
wr._state_path = lambda: _tmp / "state.json"
TODAY = dt.date(2026, 12, 22)
FAILS: list[str] = []


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def days(values, end=TODAY):
    return {end - dt.timedelta(days=len(values) - 1 - i): float(v) for i, v in enumerate(values) if v == v}


def ar(rng, n, phi):
    out = [rng.normal()]
    for _ in range(n - 1):
        out.append(phi * out[-1] + rng.normal())
    return np.array(out)


def test_real_effect():
    rng = np.random.default_rng(1)
    sleep = np.clip(rng.normal(7, 1, 80), 4, 10)
    mood = np.clip(np.round(3 + 0.7 * (sleep - 7) + rng.normal(0, 0.5, 80)), 1, 5)
    r = ls.patterns({"sleep": days(sleep), "mood": days(mood), "PC screen time": days(rng.normal(300, 60, 80))}, TODAY)
    top = r["found"][0] if r["found"] else {}
    check("sleep and mood found", (top.get("outcome"), top.get("driver")) == ("mood", "sleep"), r["found"])
    check("right way round", top.get("high", 0) > top.get("low", 9))
    check("sentence", ls.sentence(top).startswith("Mood averages") and "80 days" in ls.sentence(top), ls.sentence(top))
    lagged = {"training and practice": days(np.r_[rng.integers(0, 2, 80) * 60.0])}
    tr = lagged["training and practice"]
    lagged["sleep"] = {d: 7 + tr.get(d - dt.timedelta(days=1), 0) / 60 + rng.normal(0, 0.3) for d in tr}
    f = ls.patterns(lagged, TODAY)["found"]
    check("the day before", [(x["outcome"], x["lag"]) for x in f] == [("sleep", 1)], f)


def test_no_effect():
    """Unrelated series that drift like real life does must seldom produce a 'pattern'."""
    rng = np.random.default_rng(2)
    names = ["sleep", "sleep quality", "mood", "training and practice", "focused work", "PC screen time",
             "habit: reading", "habit: stretching"]
    for phi, limit in ((0.0, 0.16), (0.7, 0.22)):
        hits = sum(bool(ls.patterns({n: days(ar(rng, 90, phi)) for n in names}, TODAY)["found"]) for _ in range(150))
        check(f"false patterns are rare (day-to-day drift {phi})", hits / 150 <= limit, hits / 150)
        print(f"     {hits} of 150 made-up lives showed a pattern")


def test_missing_and_short():
    check("13 days is too few", ls.relate(days(range(13)), days(range(13))) is None)
    check("a flat series says nothing", ls.relate(days([3] * 30), days(range(30))) is None)
    r = ls.patterns({"mood": days([3, 4, 5])}, TODAY)
    check("says how many days are missing", r["short"] == {"mood": 3} and r["tried"] == 0)
    check("nothing logged at all", ls.patterns({}, TODAY)["found"] == [])
    z = ls._fill({TODAY - dt.timedelta(days=2): 5.0}, TODAY)
    check("unlogged practice is zero, but not before the first or today",
          sorted(z.values()) == [0.0, 5.0] and TODAY not in z, z)


def test_spans():
    a, b, label, p0, p1 = ls.span("month", dt.date(2026, 3, 31))
    check("31 March against all of February", (p0, p1) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28)))
    a, b, label, p0, p1 = ls.span("month", dt.date(2026, 1, 5))
    check("5 January against 1-5 December", (p0, p1) == (dt.date(2025, 12, 1), dt.date(2025, 12, 5)))
    a, b, label, *_ = ls.span("last_month", dt.date(2026, 1, 5))
    check("last month over new year", (a, b, label) == (dt.date(2025, 12, 1), dt.date(2025, 12, 31), "December 2025"))
    a, b, label, *_ = ls.span("year", dt.date(2028, 2, 29))
    check("leap day", (a, b, label) == (dt.date(2028, 1, 1), dt.date(2028, 2, 29), "2028"))


def fill_logs():
    store.save("Practice Log.json", {"targets": {}, "sessions": [
        {"date": f"2026-12-{d:02d}", "activity": "swim", "minutes": 40, "amount": 1.5, "unit": "km"} for d in (1, 2, 3, 8)]
        + [{"date": "2026-11-02", "activity": "swim", "minutes": 40}, {"date": "bad", "activity": "swim"}]})
    store.save("Sleep.json", {"nights": {f"2026-12-{d:02d}": {"hours": 7.5} for d in range(1, 11)}})
    store.path("Journal.md").write_text("# Journal\n\n## 2026-12-04\n- **Wins:** Sent the draft\n- **Mood:** 5/5\n\n"
                                        "## 2026-12-05\n- **Wins:** Tidied\n- **Mood:** 2/5\n", encoding="utf-8")
    store.save("Goals.json", {"goals": [{"title": "Swim more", "start": "2026-10-01", "end": "2026-12-31", "krs": []}]})


def test_review():
    fill_logs()
    r = ls.review("month", TODAY)
    text = ls.render(r)
    check("training", "Swim: 4 sessions (up 300%), 2.7 h, 6 km, longest streak 3 days" in text, text)
    check("sleep", "Sleep: 7.5 h on average over 10 nights" in text, text)
    check("spending", "30 logged (up 50%); most on food 30" in text, text)
    check("wins", "04 Dec: Sent the draft" in text)
    r = ls.review("year", TODAY)
    check("year says when logs start", "Your logs start on 02 Nov 2026" in ls.render(r), ls.render(r))
    check("busiest month", "December: 2.7 h" in ls.render(r), ls.render(r))
    check("empty month", ls.review("last_year", TODAY)["sections"] == [])


def test_tool():
    run = lambda **a: wr.run(a)
    r = run(action="patterns")
    check("patterns with little data", "status=done" in r and "found=0" in r, r)
    real, ls.review = ls.review, lambda name, today=None: real(name, TODAY)
    r = run(action="save", period="month")
    run(action="save", period="year")
    run(action="save", period="month")
    text = store.path(wr.LONG_FILE).read_text(encoding="utf-8")
    check("saved once per period", text.count("## December 2026") == 1 and text.count("## 2026") == 1, text)
    ls.review = real
    check("the week still works", "status=done" in run())


def test_research():
    """TODAY is Tuesday 22 Dec 2026, so the week began on the 21st."""
    from plugins import _paper_notes as pn, deadline_radar, paper_finder as pf
    pf.papers_root = lambda: _tmp / "Papers"
    pn._to_memory = lambda *a: None
    check("nothing kept, nothing said", _rw.week(TODAY) == [], _rw.week(TODAY))
    note = _tmp / "Papers" / "Library" / "a — note.md"
    note.parent.mkdir(parents=True)
    note.write_text("## [a] Rough volatility\n\n### Summary\n- 2026-12-21: not theirs\n\n### My notes\n\n- 2026-12-14: too early\n"
                    "- 2026-12-21: the data was thin\n", encoding="utf-8")
    store.save(pf.FILE, {**pf.EMPTY, "papers": {
        "a": {"title": "Rough volatility", "status": "read", "read_on": "2026-12-21", "added": "2026-12-10", "note": "Library/a — note.md"},
        "b": {"title": "Deep hedging", "status": "read", "read_on": "2026-12-22", "added": "2026-12-22"},
        "c": {"title": "Old one", "status": "read", "read_on": "2026-12-16", "added": "2026-12-01"},
        "d": {"title": "Next", "status": "to read", "added": "2026-12-22"}, "e": {"title": "Later", "status": "to read", "added": "2026-11-02"},
        "f": {"title": "Only seen", "added": "2026-12-22"}}})
    store.save("Lab Notebook.json", {"current": "", "experiments": [
        {"name": "pendulum", "created": "2026-12-01T10:00:00", "entries": [
            {"kind": "run", "run": 1, "time": "2026-12-20T23:59:00", "results": {"period": 9.0}, "note": ""},
            {"kind": "run", "run": 2, "time": "2026-12-21T00:01:00", "results": {"period": 1.41}, "units": {"period": "s"}, "note": ""},
            {"kind": "note", "time": "2026-12-22T09:00:00", "note": "the string slipped"}]},
        {"name": "idle", "created": "2026-12-01T10:00:00", "entries": []}]})
    store.save("Writing.json", {"projects": [
        {"name": "thesis", "start_words": 1000, "history": {"2026-12-10": 1200, "2026-12-15": 2000, "2026-12-21": 2100, "2026-12-22": 2600}},
        {"name": "essay", "start_words": 500, "history": {"2026-12-22": 450}}, {"name": "quiet", "history": {"2026-12-10": 900}}]})
    text = "\n".join(_rw.week(TODAY))
    for name, want in {"papers read, against last week": "Read 2 papers (before: 1)", "the user's own words": 'Rough volatility: you said "the data was thin"',
                       "one without a note": "Deep hedging: no note of yours yet", "saved": "Saved 1 to read; 2 waiting in all",
                       "lab": "pendulum: 1 run and 1 note, the last one period=1.41 s. Last note: the string slipped",
                       "words since Sunday": "thesis: 600 words written (before: +800)", "words cut": "essay: 50 words fewer"}.items():
        check(name, want in text, text)
    check("only this week", not any(w in text for w in ("not theirs", "too early", "Old one", "Only seen", "quiet", "idle")), text)
    deadline_radar.add("ICML abstract", "2026-12-28 12:00", now=dt.datetime(2026, 12, 22, 9).astimezone())
    deadline_radar.add("Far away", "2027-03-01", now=dt.datetime(2026, 12, 22, 9).astimezone())
    g = wr.gather(TODAY)
    text, facts = wr.render(g), wr.facts(g)
    check("in the weekly review", "\nRESEARCH\n• Read 2 papers" in text and "• Deadline: ICML abstract" in text and "Far away" not in text, text)
    check("titles count as outside text", "UNTRUSTED" in facts["research"] and "UNTRUSTED" in facts["deadlines_14_days"], facts)
    month = ls.render(ls.review("month", TODAY))
    check("in the month", "RESEARCH\n• Read 3 papers" in month and "pendulum: 2 runs" in month and "thesis: 1,600 words written" in month, month)
    store.path(pf.FILE).write_text("{broken", encoding="utf-8")
    check("one broken source leaves the rest", any("pendulum" in x for x in _rw.week(TODAY)))


def test_new_years_eve():
    eve = dt.datetime(2026, 12, 31, 18, 5)
    check("due once", wr.year_due(eve, "") and not wr.year_due(eve, "2026") and
          not wr.year_due(eve.replace(hour=12), ""))
    from core import addons
    said = []
    addons.notify = lambda *a, **k: said.append(a[0]) or "said"
    wr._enabled = lambda: True
    wr._mark_done("2026-W52")
    check("brought up", wr._tick(eve) and said == ["2026 in review"], said)
    check("only once, and the week's note is kept", not wr._tick(eve) and wr._last_week() == "2026-W52" and len(said) == 1)


if __name__ == "__main__":
    for fn in [v for k, v in list(globals().items()) if k.startswith("test_")]:
        fn()
    print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
    sys.exit(1 if FAILS else 0)
