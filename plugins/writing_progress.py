"""
plugins/writing_progress.py — word counts over time for a thesis, paper or book.

    "Track my thesis, it's in Documents/thesis, target 60,000 words by 1 March"
                                                  action=add name=thesis path=... target=60000 due=2027-03-01
    "How's the thesis going?"                     action=status name=thesis
    "What am I writing?"                          action=list
    "Stop tracking the essay"                     action=remove name=essay

Counts LaTeX projects (main file plus \\input/\\include'd files, maths, commands
and comments left out: the same counter latex_doctor uses), Word .docx, and
Markdown/text files or folders of them. The count is taken every 30 minutes
while Jarvis runs and once a day is kept, so the history shows words per day,
a streak of days with progress, a 7-day average and — with a target and a
date — the words per day still needed and the date you'll finish at your
current pace. The morning briefing carries one line per project.

Kept in "JARVIS Life/Writing.json"; a path that only exists on one PC is
counted on that PC and the history is shared.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from pathlib import Path

from plugins import _life_store as store

FILE = "Writing.json"
EMPTY = {"projects": []}
TEXT_EXT = {".md", ".txt", ".markdown", ".rst"}
_lock = threading.Lock()

PLUGIN = {
    "name": "writing_progress",
    "description": (
        "Track the word count of a thesis, paper, book or essay over time: words written today, "
        "streak, 7-day average, words per day needed to reach a target by a date, projected finish "
        "date. Works on LaTeX projects, .docx, and Markdown/text files or folders. Actions: add "
        "(name, path, optional target words and due date), status, list, remove."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["add", "status", "list", "remove"]},
            "name": {"type": "STRING", "description": "Short name, e.g. 'thesis'"},
            "path": {"type": "STRING", "description": "For add: .tex/.docx/.md file or a folder"},
            "target": {"type": "NUMBER", "description": "For add: target word count"},
            "due": {"type": "STRING", "description": "For add: target date YYYY-MM-DD"},
        },
        "required": ["action"],
    },
    "brief": "Thesis and paper word counts: today, streak, pace to target.",
}


# ── Counting ──────────────────────────────────────────────────────────────────

def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9À-ÿ][A-Za-z0-9À-ÿ'’-]*", text))


def _md_words(text: str) -> int:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|\]\([^)]*\)|<[^>]+>|^#+\s*|[*_>`|]", " ", text, flags=re.M)
    return _words(text)


def count(path: str) -> int:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(str(p))
    if p.is_file() and p.suffix.lower() == ".docx":
        import docx
        d = docx.Document(str(p))
        n = sum(_words(par.text) for par in d.paragraphs)
        for t in d.tables:
            for row in t.rows:
                for cell in row.cells:
                    n += _words(cell.text)
        return n
    if p.is_file() and p.suffix.lower() in TEXT_EXT:
        return _md_words(p.read_text(encoding="utf-8", errors="replace"))
    tex = p if p.suffix.lower() == ".tex" else None
    if p.is_dir():
        if any(p.glob("*.tex")):
            tex = p
        else:
            files = [f for f in p.rglob("*") if f.suffix.lower() in TEXT_EXT | {".docx"}
                     and not any(part.startswith(".") for part in f.parts)]
            if not files:
                raise ValueError(f"no .tex, .docx, .md or .txt files in {p}")
            return sum(count(str(f)) for f in files)
    if tex is not None:
        from plugins import latex_doctor
        main = latex_doctor.find_main(str(tex))
        return latex_doctor.word_count(latex_doctor.collect(main))
    raise ValueError(f"I can't count words in {p.suffix or 'that'} files")


# ── Store ─────────────────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def _save(data: dict) -> None:
    store.save(FILE, data)


def _find(data: dict, name: str) -> dict | None:
    n = (name or "").strip().lower()
    projs = data["projects"]
    if not n:
        return projs[0] if len(projs) == 1 else None
    for p in projs:
        if p["name"].lower() == n:
            return p
    hits = [p for p in projs if n in p["name"].lower() or p["name"].lower() in n]
    return hits[0] if len(hits) == 1 else None


def snapshot(proj: dict, today: dt.date | None = None, words: int | None = None) -> int | None:
    """Count now and keep it as today's figure. Returns the count, or None if the path isn't here."""
    today = today or dt.date.today()
    if words is None:
        try:
            words = count(proj["path"])
        except FileNotFoundError:
            return None
    proj.setdefault("history", {})[today.isoformat()] = int(words)
    return int(words)


def stats(proj: dict, today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    hist = {dt.date.fromisoformat(k): v for k, v in (proj.get("history") or {}).items()}
    if not hist:
        return {"words": None}
    days = sorted(hist)
    now = hist[days[-1]]
    before = [d for d in days if d < today]
    prev = hist[before[-1]] if before else (proj.get("start_words", now))
    today_delta = now - prev if days[-1] == today else 0

    def at(d):  # count at the end of day d (last known on or before)
        k = [x for x in days if x <= d]
        return hist[k[-1]] if k else proj.get("start_words", hist[days[0]])

    week_ago = at(today - dt.timedelta(days=7))
    span = min(7, max(1, (today - days[0]).days))
    avg7 = (now - at(today - dt.timedelta(days=span))) / span
    streak, d = 0, today if today_delta > 0 else today - dt.timedelta(days=1)
    while at(d) > at(d - dt.timedelta(days=1)):
        streak += 1
        d -= dt.timedelta(days=1)
        if d < days[0]:
            break
    out = {"words": now, "today": today_delta, "week": now - week_ago, "avg7": avg7, "streak": streak}
    target, due = proj.get("target"), proj.get("due")
    if target:
        left = max(0, int(target) - now)
        out["left"] = left
        out["pct"] = min(100.0, 100.0 * now / int(target))
        if due:
            days_left = (dt.date.fromisoformat(due) - today).days
            out["days_left"] = days_left
            out["need_per_day"] = left / days_left if days_left > 0 else float("inf") if left else 0.0
        if avg7 > 0 and left:
            out["eta"] = today + dt.timedelta(days=int(left / avg7 + 0.999))
    return out


def summary_line(proj: dict, today: dt.date | None = None) -> str:
    s = stats(proj, today)
    if s.get("words") is None:
        return f"{proj['name']}: no count yet"
    parts = [f"{proj['name']}: {s['words']:,} words"]
    if s["today"]:
        parts.append(f"{s['today']:+,} today")
    if proj.get("target"):
        parts.append(f"{s['pct']:.0f}% of {int(proj['target']):,}")
    if "need_per_day" in s and s.get("left"):
        nd = s["need_per_day"]
        parts.append("past the date" if nd == float("inf") else f"need {nd:,.0f}/day")
    if s.get("eta") and proj.get("due"):
        late = (s["eta"] - dt.date.fromisoformat(proj["due"])).days
        parts.append(f"on pace for {s['eta']:%d %b}" + (f" ({late} days late)" if late > 0 else ""))
    if s["streak"] >= 2:
        parts.append(f"{s['streak']}-day streak")
    return ", ".join(parts)


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        data = _load()
    except Exception:
        return []
    return [summary_line(p, today) for p in data["projects"][:3] if p.get("history")]


# ── Background ────────────────────────────────────────────────────────────────

def snapshot_all() -> int:
    n = 0
    with _lock:
        data = _load()
        for p in data["projects"]:
            try:
                if snapshot(p) is not None:
                    n += 1
            except Exception as e:
                print(f"[writing_progress] {p['name']}: {e}")
        if n:
            _save(data)
    return n


def _loop() -> None:
    time.sleep(180)
    while True:
        try:
            snapshot_all()
        except Exception as e:
            print(f"[writing_progress] {e}")
        time.sleep(1800)


# ── Tool ──────────────────────────────────────────────────────────────────────

def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower()
    name = str(p.get("name") or "").strip()
    try:
        with _lock:
            data = _load()
            if action == "add":
                path = str(p.get("path") or "").strip().strip('"')
                if not path:
                    return "Sir, where is it? Give me the file or folder."
                words = count(path)
                proj = _find(data, name) if name else None
                if proj is None:
                    proj = {"name": name or Path(path).stem, "history": {}}
                    data["projects"].append(proj)
                proj["path"] = str(Path(path).expanduser())
                proj.setdefault("start_words", words)
                if p.get("target"):
                    proj["target"] = int(float(p["target"]))
                if p.get("due"):
                    proj["due"] = dt.date.fromisoformat(str(p["due"])[:10]).isoformat()
                snapshot(proj, words=words)
                _save(data)
                msg = f"Tracking {proj['name']}: {words:,} words now."
                s = stats(proj)
                if s.get("need_per_day") not in (None, float("inf")) and s.get("left") and s["need_per_day"] >= 1:
                    msg += f" To reach {proj['target']:,} by {proj['due']} you need about {s['need_per_day']:,.0f} words a day."
                return msg
            if action == "list":
                if not data["projects"]:
                    return "I'm not tracking any writing yet."
                for proj in data["projects"]:
                    snapshot(proj)
                _save(data)
                text = "\n".join(summary_line(x) for x in data["projects"])
                if player is not None:
                    try:
                        player.show_content("WRITING", text)
                    except Exception:
                        pass
                return text.replace("\n", ". ") + "."
            proj = _find(data, name)
            if proj is None:
                if not data["projects"]:
                    return "I'm not tracking any writing yet. Tell me the file and I'll start."
                return "Which one? " + ", ".join(x["name"] for x in data["projects"]) + "."
            if action == "remove":
                data["projects"] = [x for x in data["projects"] if x is not proj]
                _save(data)
                return f"Stopped tracking {proj['name']}."
            if snapshot(proj) is None:
                note = " (the file isn't on this PC, so this is the last count from the other one)"
            else:
                note = ""
                _save(data)
        line = summary_line(proj)
        s = stats(proj)
        detail = [line + note]
        if s.get("week") is not None:
            detail.append(f"Last 7 days: {s['week']:+,} words, average {s['avg7']:,.0f}/day")
        hist = sorted(proj.get("history", {}).items())[-14:]
        if len(hist) > 1:
            detail.append("Recent: " + ", ".join(f"{d[5:]} {w:,}" for d, w in hist))
        if player is not None:
            try:
                player.show_content(f"WRITING · {proj['name']}"[:48], "\n".join(detail))
            except Exception:
                pass
        return line + note + "."
    except FileNotFoundError as e:
        return f"Sir, I can't find {e}."
    except ValueError as e:
        return f"Sir, {e}."
    except Exception as e:
        return f"Sir, the word counter hit an error: {e}"


threading.Thread(target=_loop, name="writing_progress", daemon=True).start()
