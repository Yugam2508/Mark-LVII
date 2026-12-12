"""
Offline tests for sky_tonight (_astro) and writing_progress:  python -m plugins._tests_sky_writing

Astronomy reference values were taken from PyEphem (not a dependency) for fixed
dates and places and are hard-coded here, so the test needs nothing installed.
"""
from __future__ import annotations

import datetime as dt
import math
import tempfile
from pathlib import Path

from plugins import _life_store as store

_tmp = Path(tempfile.mkdtemp())
store.folder = lambda: _tmp

from plugins import _astro as A                    # noqa: E402
from plugins import writing_progress as wp         # noqa: E402

UTC = dt.timezone.utc
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def sep(ra1, d1, ra2, d2):
    r = math.radians
    c = math.sin(r(d1)) * math.sin(r(d2)) + math.cos(r(d1)) * math.cos(r(d2)) * math.cos(r(ra1 - ra2))
    return math.degrees(math.acos(min(1.0, c)))


def test_astro():
    t = dt.datetime(2026, 12, 11, 14, tzinfo=UTC)
    # PyEphem astrometric J2000 RA/Dec (deg) at 2026-12-11 14:00 UT
    ref = {"Jupiter": (149.1614, 13.4288), "Saturn": (7.9378, 0.659), "Mars": (157.9324, 12.0618),
           "Venus": (213.3494, -10.6792)}
    for name, (ra, dec) in ref.items():
        mra, mdec, _ = A.planet_radec(name, t)
        s = sep(mra, mdec, ra, dec) * 60
        check(f"{name} within 6 arcmin", s < 6, f"{s:.1f}'")
    lat, lon = 1.3521, 103.8198
    t0 = dt.datetime(2026, 12, 11, tzinfo=UTC)
    sun = dict((k, v) for v, k in A.crossings("Sun", t0, t0 + dt.timedelta(days=1), lat, lon))
    check("Singapore sunset ±3 min", abs((sun["set"] - dt.datetime(2026, 12, 11, 11, 0, 25, tzinfo=UTC)).total_seconds()) < 180,
          str(sun.get("set")))
    check("Singapore sunrise ±3 min", abs((sun["rise"] - dt.datetime(2026, 12, 11, 22, 55, 40, tzinfo=UTC)).total_seconds()) < 180,
          str(sun.get("rise")))
    moon = dict((k, v) for v, k in A.crossings("Moon", t0, t0 + dt.timedelta(days=1), lat, lon))
    check("moonset ±5 min", abs((moon["set"] - dt.datetime(2026, 12, 11, 12, 51, 57, tzinfo=UTC)).total_seconds()) < 300,
          str(moon.get("set")))
    full = A.next_phase(t0, 180)
    check("next full moon ±30 min", abs((full - dt.datetime(2026, 12, 24, 1, 28, 9, tzinfo=UTC)).total_seconds()) < 1800,
          str(full))
    ph = A.moon_phase(t0)
    check("thin waxing crescent", ph["waxing"] and ph["illuminated"] < 0.08 and "crescent" in ph["name"], str(ph))
    check("polar night has no sunrise", A.crossings("Sun", t0, t0 + dt.timedelta(days=1), 78.2, 15.6) == [])
    check("compass", A.compass(0) == "north" and A.compass(100) == "east" and A.compass(225) == "south-west")


def test_writing():
    d = _tmp / "thesis"
    d.mkdir()
    (d / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nOne two three four five.\n"
                                "% a comment with words\n$E = mc^2$\n\\input{ch1}\n\\end{document}\n", encoding="utf-8")
    (d / "ch1.tex").write_text("Six seven eight nine ten.\n", encoding="utf-8")
    check("latex count", wp.count(str(d)) == 11, str(wp.count(str(d))))      # 10 words + one 'x' for the maths
    md = _tmp / "notes.md"
    md.write_text("# Title here\n\nSome *bold* text and a [link](http://x.y).\n```\ncode is not counted\n```\n", encoding="utf-8")
    check("markdown count", wp.count(str(md)) == 8, str(wp.count(str(md))))
    out = wp.run({"action": "add", "name": "thesis", "path": str(d), "target": 1000, "due": "2099-01-01"})
    check("add", out.startswith("Tracking thesis: 11 words"), out)
    proj = wp._load()["projects"][0]
    base = dt.date(2027, 1, 1)
    proj["history"] = {}
    for i, w in enumerate([100, 150, 150, 230, 300, 360, 420, 500]):
        wp.snapshot(proj, base + dt.timedelta(days=i), words=w)
    s = wp.stats(proj, base + dt.timedelta(days=7))
    check("today delta", s["today"] == 80, str(s))
    check("streak", s["streak"] == 5, str(s))
    check("7-day average", abs(s["avg7"] - 400 / 7) < 1e-9, str(s))
    proj["due"] = "2027-01-18"
    s = wp.stats(proj, base + dt.timedelta(days=7))
    check("need per day", abs(s["need_per_day"] - 50) < 1e-9 and s["eta"] == dt.date(2027, 1, 17), str(s))
    line = wp.summary_line(proj, base + dt.timedelta(days=7))
    check("summary", "500 words" in line and "+80 today" in line and "50% of 1,000" in line, line)
    check("missing path", wp.run({"action": "add", "name": "x", "path": str(_tmp / "nope.tex")}).startswith("Sir, I can't find"))


if __name__ == "__main__":
    test_astro()
    test_writing()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
