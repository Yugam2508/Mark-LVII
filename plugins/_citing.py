"""
plugins/_citing.py: new papers that cite the ones the user saved or read.

Not a tool. The research brief shows what it finds, and paper_finder action=citing answers "anyone citing my papers?".

Semantic Scholar knows who cites what. Each saved paper is asked about at most once a day, the longest unasked first and
within a time limit, because without a key there is one request a second for everybody. The first answer for a paper only
sets the starting point: what already cited it is not news. After that, whatever wasn't there before is.

"New" goes by what is new to Semantic Scholar, not by the publication date, because it lists a paper days or weeks after
it came out. Only papers from the last 120 days count, so an old one it digs up later stays out.

Kept in "JARVIS Life/Citing Papers.json".
"""
from __future__ import annotations

import datetime as dt
import threading
import time

from plugins import _life_store as store
from plugins import _paper_notes as notes
from plugins import _scholar as sch

FILE = "Citing Papers.json"
EMPTY = {"checked": {}, "found": []}
WINDOW = 120                # days since publication
MAX_CHECKS = 25             # papers asked about in one go
MAX_SEEN = 1000
KEEP_DAYS = 60

_busy = threading.Lock()


def paper_id(p: dict) -> str:
    """What the brief calls it: its arXiv id, or the library's key for one that isn't on arXiv."""
    return p.get("arxiv") or sch.key_of(p)


def tracked() -> dict[str, dict]:
    """Saved and read papers Semantic Scholar can be asked about."""
    from plugins import paper_finder as pf
    return {k: r for k, r in store.load(pf.FILE, pf.EMPTY)["papers"].items() if r.get("status") and sch.s2_id_for(r)}


def check(now: dt.datetime | None = None, budget: float = 60) -> bool:
    """Ask about the papers not asked about today. False when none of them could be."""
    now = now or dt.datetime.now()
    today = now.date().isoformat()
    with _busy:
        mine = tracked()
        checked = store.load(FILE, EMPTY)["checked"]
        due = sorted((k for k in mine if (checked.get(k) or {}).get("at") != today),
                     key=lambda k: (checked.get(k) or {}).get("at", ""))[:MAX_CHECKS]
        since = now.date() - dt.timedelta(days=WINDOW)
        end, answered = time.monotonic() + budget, 0
        for key in due:
            if time.monotonic() > end:
                break
            try:
                got = sch.citing_since(mine[key], since)
            except Exception as e:
                print(f"[citing] {mine[key].get('title', '')[:60]}: {type(e).__name__}: {str(e)[:100]}")
                if getattr(e, "status", 0) in (0, 429):           # refused or unreachable: the next one would be too
                    break
                continue
            answered += 1
            _note(key, mine[key], got, today)
    return bool(answered or not due)


def _note(key: str, cited: dict, got: list[dict] | None, today: str) -> None:
    """File one answer. None means Semantic Scholar doesn't know the paper yet, so there is no starting point."""
    with store.lock():
        data = store.load(FILE, EMPTY)
        row = data["checked"].setdefault(key, {})
        row["at"] = today
        if got is not None:
            seen = row.get("seen")
            ids = [p["s2"][:16] for p in got]
            for p, i in zip(got, ids):
                if seen is not None and i not in seen:
                    _add(data["found"], p, cited.get("title", ""), today)
            row["seen"] = list(dict.fromkeys([*(seen or []), *ids]))[-MAX_SEEN:]
        old = (dt.date.fromisoformat(today) - dt.timedelta(days=KEEP_DAYS)).isoformat()
        data["found"] = [f for f in data["found"] if f["found"] >= old]
        store.save(FILE, data)


def _add(found: list[dict], p: dict, title: str, today: str) -> None:
    for f in found:
        if f["paper"]["s2"] == p["s2"]:
            if title not in f["cites"]:
                f["cites"].append(title)
            return
    from plugins import paper_finder
    found.append({"paper": paper_finder._slim(p), "cites": [title], "found": today})


def recent(days: int = 7, skip: set[str] = frozenset(), today: dt.date | None = None) -> list[dict]:
    """What the checks found lately, those citing most of the user's papers first. Papers the user already has,
    and those in `skip`, are left out."""
    from plugins import paper_finder as pf
    since = ((today or dt.date.today()) - dt.timedelta(days=days)).isoformat()
    library = store.load(pf.FILE, pf.EMPTY)
    out = [f for f in store.load(FILE, EMPTY)["found"] if f["found"] >= since and paper_id(f["paper"]) not in skip
           and not (library["papers"].get(notes.find_key(library, f["paper"])) or {}).get("status")]
    return sorted(sorted(out, key=lambda f: f["found"], reverse=True), key=lambda f: -len(f["cites"]))


def why(f: dict) -> str:
    more = len(f["cites"]) - 1
    return f"Cites \"{f['cites'][0][:110]}\"" + (f" and {more} more you saved" if more else ", which you saved")
