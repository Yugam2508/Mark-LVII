"""
_research_week.py — the research part of "how did my week go?" and of the month and year (weekly_review).

From what is kept already: papers saved and read with the user's own words about them (paper_finder), runs and notes in
the lab notebook, words written (writing_progress), new papers citing saved ones (_citing). Each source is on its own,
so one that is missing or broken is left out.
"""
from __future__ import annotations

import datetime as dt
import re

from plugins import _life_store as store


def _n(n: int, what: str) -> str:
    return f"{n:,} {what}{'' if n == 1 else 's'}"


def _short(text, limit: int = 110) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def own_words(rec: dict) -> list[tuple[str, str]]:
    """[(date, what the user said)] from a paper's note."""
    from plugins import _paper_notes as pn
    own = pn._split(pn._read(pn._path(rec)))[2]
    return re.findall(r"^- (\d{4}-\d\d-\d\d): (.+)$", own, re.M)


def papers(a: str, b: str, before: tuple[str, str], limit: int) -> list[str]:
    from plugins import _paper_notes as pn, paper_finder as pf
    recs = [r for r in store.load(pf.FILE, pf.EMPTY)["papers"].values() if r.get("title")]
    read = sorted((r for r in recs if a <= (r.get("read_on") or "") <= b), key=lambda r: r["read_on"])
    old = sum(before[0] <= (r.get("read_on") or "") <= before[1] for r in recs)
    saved = [r for r in recs if r.get("status") == pn.TO_READ and a <= (r.get("added") or "") <= b]
    waiting = sum(r.get("status") == pn.TO_READ for r in recs)
    out = []
    if read:
        out.append(f"Read {_n(len(read), 'paper')} (before: {old})")
    for r in read[-limit:]:
        said = [w for d, w in own_words(r) if a <= d <= b]
        out.append(f"{_short(r['title'], 90)}: " + (f"you said \"{_short(said[-1])}\"" if said else "no note of yours yet"))
    if saved:
        out.append(f"Saved {len(saved)} to read; {waiting} waiting in all")
    elif waiting and read:
        out.append(f"{_n(waiting, 'paper')} still waiting to be read")
    return out


def lab(a: str, b: str, before: tuple[str, str], limit: int) -> list[str]:
    from plugins import lab_notebook as ln
    rows = []
    for e in store.load(ln.FILE, ln.EMPTY)["experiments"]:
        new = [x for x in e["entries"] if a <= str(x.get("time", ""))[:10] <= b]
        if not new:
            continue
        runs = [x for x in new if x.get("kind") == "run"]
        notes = [x for x in new if x.get("kind") != "run"]
        text = f"{e['name']}: " + " and ".join([_n(len(runs), "run")] * bool(runs) + [_n(len(notes), "note")] * bool(notes))
        if runs and runs[-1].get("results"):
            text += f", the last one {_short(ln._kv(runs[-1]['results'], runs[-1].get('units') or {}))}"
        said = [x["note"] for x in new if x.get("note")]
        if said:
            text += f". Last note: {_short(said[-1])}"
        rows.append((len(new), text))
    return [t for _c, t in sorted(rows, key=lambda r: -r[0])[:limit]]


def written(project: dict, a: str, b: str) -> int:
    """Words added from day a to day b, both included."""
    hist = {d: int(v) for d, v in (project.get("history") or {}).items() if d <= b}
    if not hist or max(hist) < a:
        return 0
    earlier = [d for d in hist if d < a]
    return hist[max(hist)] - (hist[max(earlier)] if earlier else int(project.get("start_words", hist[min(hist)])))


def writing(a: str, b: str, before: tuple[str, str], limit: int) -> list[str]:
    from plugins import writing_progress as wp
    out = []
    for p in store.load(wp.FILE, wp.EMPTY)["projects"]:
        n = written(p, a, b)
        if n:
            old = written(p, *before)
            out.append(f"{p['name']}: {_n(abs(n), 'word')} {'written' if n > 0 else 'fewer'}" + (f" (before: {old:+,})" if old else ""))
    return out[:limit]


def citing(a: str, b: str, before: tuple[str, str], limit: int) -> list[str]:
    from plugins import _citing
    today = dt.date.fromisoformat(b)
    new = [f for f in _citing.recent((today - dt.date.fromisoformat(a)).days, today=today) if f["found"] <= b]
    return [f"{_n(len(new), 'new paper')} citing ones you saved, such as {_short(new[0]['paper'].get('title'), 90)}"] if new else []


SOURCES = [papers, lab, writing, citing]


def lines(start: dt.date, end: dt.date, before: tuple[dt.date, dt.date], limit: int = 4) -> list[str]:
    """What happened from `start` to `end`; "before" is the stretch `before`."""
    out = []
    for fn in SOURCES:
        try:
            out += fn(start.isoformat(), end.isoformat(), (before[0].isoformat(), before[1].isoformat()), limit)
        except Exception as e:
            print(f"[research_week] {fn.__name__}: {type(e).__name__}: {e}")
    return out


def week(today: dt.date) -> list[str]:
    monday = today - dt.timedelta(days=today.weekday())
    return lines(monday, today, (monday - dt.timedelta(days=7), monday - dt.timedelta(days=1)))


def deadlines(today: dt.date) -> list[str]:
    """What is due within two weeks. Releases of economic data are in the research brief, not here."""
    from plugins import deadline_radar as dr
    now = dt.datetime.combine(today, dt.datetime.now().time()).astimezone()
    return [f"{r['title']}, due {dr.when_text(r)}" for r in dr.upcoming(14, now=now) if r.get("kind") != "release"][:4]
