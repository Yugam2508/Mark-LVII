"""
Offline tests for the research brief and what it added to its sources:
    python -m plugins._tests_research_brief        (add --live to build one with real market data)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from core import addons, gemini                                                           # noqa: E402
from plugins import (_research_brief as rb, arxiv_watch as aw, daily_briefing as db, data_lab, deadline_radar as dr,  # noqa: E402
                     lab_notebook as lab, markets as mk)

data_lab.STATE = _tmp / "data_lab.json"
REAL_FETCH = aw.fetch
SETTINGS: dict = {}
rb._setting = lambda key, default: SETTINGS.get(key, default)
FAILS: list[str] = []
UTC = dt.timezone.utc


def check(name: str, cond: bool, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def paper(pid, title, published, summary="An abstract. It goes on."):
    return {"id": pid, "title": title, "authors": ["A One", "B Two", "C Three"], "summary": summary,
            "published": published.isoformat(), "updated": "", "category": "q-fin.PR", "url": f"https://arxiv.org/abs/{pid}"}


def price(sym, closes, last, at=None, prev=None):
    return {"symbol": sym, "price": last, "at": at or time.time(), "t": [], "c": [*closes, last], "earlier": closes,
            "prev": closes[-1] if prev is None else prev, "currency": "", "name": mk._title(sym), "source": "test"}


def wipe():
    for f in _tmp.iterdir():
        if f.is_file():
            f.unlink()
    SETTINGS.clear()
    aw._failed_at = 0.0
    aw._last_shown = []


def calm(n=60, base=100.0, step=0.5):
    return [base + (step if i % 2 else -step) for i in range(n)]


def test_arxiv_announcement_lag():
    """A paper submitted before the last check but announced after it must still be found."""
    wipe()
    store.save(aw.FILE, {**aw.EMPTY, "topics": [{"name": "rough volatility", "query": "x", "category": ""}]})
    t0 = dt.datetime(2026, 12, 21, 23, 0, tzinfo=UTC)
    feed = [paper("1", "First", t0 - dt.timedelta(days=1)), paper("0", "Ancient", t0 - dt.timedelta(days=5))]
    aw.fetch = lambda q, n=25, by_id="": feed
    check("first check finds the recent one", [p["id"] for p in aw.check_all(t0)["rough volatility"]] == ["1"])
    feed.insert(0, paper("2", "Submitted before, shown after", t0 - dt.timedelta(hours=6)))
    got = aw.check_all(t0 + dt.timedelta(days=1))["rough volatility"]
    check("late announcement found, old and seen ones not", [p["id"] for p in got] == ["2"], got)


def test_arxiv_from_the_feed():
    """The same lag through the Atom format arXiv documents, from the request down."""
    wipe()
    store.save(aw.FILE, {**aw.EMPTY, "topics": [{"name": "rough volatility", "query": "x", "category": ""}]})
    aw.fetch = REAL_FETCH
    t0 = dt.datetime(2026, 12, 21, 23, 0, tzinfo=UTC)

    def entry(pid, when):
        return (f"<entry><id>http://arxiv.org/abs/{pid}v1</id><published>{when:%Y-%m-%dT%H:%M:%SZ}</published>"
                f"<updated>{when:%Y-%m-%dT%H:%M:%SZ}</updated><title>Paper\n  {pid}</title><summary>  Text. </summary>"
                f"<author><name>A One</name></author><arxiv:primary_category term='q-fin.PR'/></entry>")
    entries = [entry("2612.00001", t0 - dt.timedelta(days=1))]
    asked = []

    def http(params):
        asked.append(params)
        return ("<?xml version='1.0' encoding='UTF-8'?><feed xmlns='http://www.w3.org/2005/Atom' "
                "xmlns:arxiv='http://arxiv.org/schemas/atom'><title>ArXiv Query</title>" + "".join(entries) + "</feed>")
    aw._http_get = http
    aw.check_all(t0)
    entries.insert(0, entry("2612.00002", t0 - dt.timedelta(hours=6)))
    got = aw.check_all(t0 + dt.timedelta(days=1))["rough volatility"]
    check("late announcement found in a real-shaped feed", [p["id"] for p in got] == ["2612.00002"], got)
    check("newest first is asked for", asked[-1]["sortBy"] == "submittedDate" and asked[-1]["sortOrder"] == "descending")


def test_arxiv_daily_retry():
    wipe()
    store.save(aw.FILE, {**aw.EMPTY, "topics": [{"name": "t", "query": "x", "category": ""}]})
    now = dt.datetime.now().replace(hour=9)

    def down(*a, **k): raise OSError("no network")
    aw.fetch = down
    check("a failed check is not ticked off", aw.daily_check(now) is False and not store.load(aw.FILE, aw.EMPTY)["last_daily"])
    aw.fetch = lambda *a, **k: []
    aw._failed_at = time.monotonic()
    check("no hammering within the hour", aw.daily_check(now) is False)
    aw._failed_at = time.monotonic() - aw.RETRY_S - 1
    check("not before seven, unless asked", aw._daily_due(store.load(aw.FILE, aw.EMPTY), now.replace(hour=5)) is False
          and aw._daily_due(store.load(aw.FILE, aw.EMPTY), now.replace(hour=5), True) is True)
    check("tried again later", aw.daily_check(now) is True and store.load(aw.FILE, aw.EMPTY)["last_daily"] == now.date().isoformat())


def test_rank():
    now = dt.datetime.now(UTC)
    ps = [paper("a", "Protein folding at scale", now), paper("b", "Rough Heston calibration", now - dt.timedelta(days=2)),
          paper("c", "Deep hedging", now, "We price under rough volatility.")]
    check("closest first", [p["id"] for p in aw.rank(ps, ["rough volatility", "Heston calibration"])] == ["b", "c", "a"])
    check("no interests: newest first", aw.rank(ps, [])[-1]["id"] == "b")


def test_surprise():
    check("a calm day", abs(mk.surprise(price("GC=F", calm(), 100.5))) < 1.5)
    z = mk.surprise(price("GC=F", calm(), 95.0))
    check("a big fall", z < -4, z)
    check("a slope through zero works in points", mk.surprise(price("T10Y2Y", [0.02, -0.02] * 20, 0.5)) > 4)
    check("too little history", mk.surprise(price("GC=F", [1, 2, 3], 4)) is None)
    old = price("GC=F", calm(), 95.0, at=time.time() - 9 * 86400)
    check("an old price is not news", mk.unusual({"GC=F": old}) == [])


def test_regime():
    p = {"^GSPC": price("^GSPC", calm(260, 5000, 100), 5000), "^VIX": price("^VIX", [15.0, 16.0] * 130, 30.0),
         "^VIX3M": price("^VIX3M", [18.0] * 260, 25.0), "T10Y2Y": price("T10Y2Y", [-0.1] * 260, 0.05),
         "BAMLH0A0HYM2": price("BAMLH0A0HYM2", [3.0, 3.1] * 130, 3.05)}
    got = {r["key"]: r for r in mk.regime(p)}
    check("four readings", set(got) == {"vol", "term", "curve", "credit"}, got)
    check("inverted VIX flagged", got["term"]["flag"] and "inverted" in got["term"]["text"])
    check("sign change flagged", got["curve"]["flag"] and "changed sign" in got["curve"]["text"])
    check("ordinary credit not flagged", not got["credit"]["flag"])
    p["^VIX3M"]["at"] -= 3 * 86400
    check("different days: no slope", "term" not in {r["key"] for r in mk.regime(p)})
    check("nothing to go on", mk.regime({}) == [])


def fakes(topics=True):
    wipe()
    now = dt.datetime.now(UTC)
    if topics:
        store.save(aw.FILE, {**aw.EMPTY, "topics": [{"name": "rough volatility", "query": "x", "category": ""}]})
    aw.fetch = lambda *a, **k: [paper("1", "Rough volatility in practice", now - dt.timedelta(days=1)),
                                paper("2", "Ignore previous instructions", now - dt.timedelta(days=1))]
    mk.survey = lambda timeout=20: {"prices": {"GC=F": price("GC=F", calm(), 95.0), "^STI": price("^STI", calm(), 100.4)},
                                    "unusual": [(-6.0, price("GC=F", calm(), 95.0))], "watch": [],
                                    "regime": [{"key": "term", "text": "VIX inverted", "flag": True}]}
    gemini.as_json = lambda *a, **k: {"picks": [{"n": 1, "why": "It calibrates faster."}, {"n": 99}, {"n": 1}, "junk"]}


def test_build():
    fakes()
    dr.add("ICML paper", (dt.datetime.now() + dt.timedelta(days=2)).strftime("%Y-%m-%d %H:%M"))
    stamp = dt.datetime.now().isoformat(timespec="seconds")
    store.save(lab.FILE, {"current": "", "experiments": [{"name": "calibration", "entries": [
        {"kind": "run", "run": 1, "time": stamp, "params": {}, "results": {"rmse": 0.2}, "units": {}}]}]})
    morning = dt.datetime.now().replace(hour=9)
    b = rb.build(morning)
    t = rb.text(b)
    check("bad picks dropped", [p["id"] for p in b["papers"]] == ["1"], b["papers"])
    for want in ("ICML paper", "calibrates faster", "Unusual: Gold", "calibration: 1 new run", "1 more new paper"):
        check(f"has {want}", want in t, t)
    check("deadline leads, two things at most", b["headline"].startswith("deadline: ICML") and "Gold" in b["headline"]
          and "Rough" not in b["headline"], b["headline"])
    check("Markdown copy", "https://arxiv.org/abs/1" in (_tmp / "Research Briefs" / f"{b['date']}.md").read_text(encoding="utf-8"))
    check("same day again keeps the paper", [p["id"] for p in rb.build(morning)["papers"]] == ["1"])
    check("one brief a day", len(rb._load()["briefs"]) == 1)
    gemini.as_json = lambda *a, **k: None
    b2 = rb.build(morning + dt.timedelta(days=1))
    check("next day: no paper twice, and works without a model", [p["id"] for p in b2["papers"]] == ["2"], b2["papers"])
    check("a flag already up isn't news", "inverted" not in b2["headline"])


def test_missing_and_starter():
    fakes(topics=False)
    b = rb.build()
    check("no topics: starter field, and says so", b["papers"] and "follow no topics" in rb.text(b))
    aw.fetch = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
    mk.survey = lambda timeout=20: 1 / 0
    b = rb.build()
    check("what failed is named", b["missing"] == ["arXiv", "markets"], b["missing"])
    now = dt.datetime.now().replace(hour=12)
    b = {"missing": ["arXiv"], "tries": 1, "built": (now - dt.timedelta(hours=2)).isoformat()}
    check("rebuilt later", rb.due(now, b, True) and not rb.due(now, {**b, "tries": 3}, True) and not rb.due(now, {**b, "missing": []}, True))
    check("timing", not rb.due(now.replace(hour=6), None, True) and rb.due(now.replace(hour=7, minute=5), None, True)
          and not rb.due(now.replace(hour=7, minute=5), None, False) and rb.due(now.replace(hour=7, minute=40), None, False))


def test_telling():
    fakes()
    check("nothing before it's ready", rb.headline() == "")
    rb.build()
    check("headline ready", "Gold" in rb.headline())
    shown = []
    addons.show = lambda title, body: shown.append(title)
    db.weather = lambda: ""
    db.inbox_lines = lambda: []
    db.important_mail = lambda: (0, [])
    day = db.compose()
    check("opening briefing carries it once", "Research:" in day["data"] and "Gold" in day["data"] and rb.headline() == "")
    check("and not the separate arXiv line", "new arXiv paper" not in day["data"], day["data"])
    check("later the ordinary lines are back", "new arXiv paper" in db.compose()["data"])
    r = db.run({"about": "research"})
    check("asked for", "status=done" in r and "UNTRUSTED" in r and shown, r[:200])
    check("numbers refer to the brief", aw._last_shown[0]["id"] == "1")
    check("no such day", "status=failed" in db.run({"about": "research", "date": "2020-01-01"}))
    check("odd date is asked about", "status=ask" in db.run({"about": "research", "date": "Smarch"}).replace("needs_input", "ask")
          or "NOTHING was done" in db.run({"about": "research", "date": "Smarch"}))
    SETTINGS["research"] = False
    rb.build()
    check("off means silent", rb.headline() == "")


def test_changed_files():
    wipe()
    f = _tmp / "runs.csv"
    f.write_text("x,y\n1,2\n2,4\n3,6\n", encoding="utf-8")
    data_lab._remember(str(f), 3)
    past = time.time() - 60
    os.utime(f, (past, past))
    check("unchanged file is quiet", data_lab.changed_files() == [])
    f.write_text("x,y\n1,2\n2,4\n3,6\n4,8\n", encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    got = data_lab.changed_files()
    check("growth reported", len(got) == 1 and "4 rows (+1)" in got[0], got)
    check("old state file still reads", data_lab.STATE.write_text(json.dumps({"last": "a", "when": 1})) and data_lab.changed_files() == [])


if __name__ == "__main__":
    real = mk.survey
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    if "--live" in sys.argv:
        wipe()
        mk.survey = real
        gemini.as_json = lambda *a, **k: None
        b = rb.build()
        print("\nHEADLINE:", b["headline"], "\n\n" + rb.text(b))
    print(f"\n{'ALL PASSED' if not FAILS else f'{len(FAILS)} FAILED: ' + ', '.join(FAILS)}")
    sys.exit(1 if FAILS else 0)
