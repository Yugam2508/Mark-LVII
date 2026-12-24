"""
plugins/_study_phone.py — the study coach on the phone alone (android Study.kt), as far as this PC is concerned.

    carry()       a chapter or file goes to the phone, so it can ask from it with this PC off
    deliver()     what was asked for while no phone was linked
    known()       the topics and the coming revision sessions, for the phone's own copy
    from_phone()  the marks of quizzes and practice papers the phone held by itself
    papers()      the papers marked there, for the list of past papers here

The text of the user's files travels over the phone link only, never through the sync or the backup, and so do
topic names, because they come from those files. What waits for the phone is a request ("chapter 3, optics"),
not the text. The phone keeps a chapter in the app's private storage until it is removed there.

A mark carries a number that goes up. The last number heard from each phone is kept beside the topics it changed,
so marks that arrive twice, or at another PC with the same folder, count once.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from core import phone_files
from memory.sections import Section
from plugins import _life_store as store, _revision as revision, _study_quiz as sq

ABILITY = "study_material"
WAITING = Path(__file__).resolve().parent.parent / "memory" / "phone_study.json"
WAIT_SECONDS = 14 * 86400
MAX_CHARS = 1_500_000            # a whole textbook; the phone takes 3 MB
MAX_TOPICS, MAX_SESSIONS, MAX_MARKS, PHONES = 300, 60, 1000, 8
_lock = threading.RLock()


# ── material ──────────────────────────────────────────────────────────────────

def bundle(section: Section) -> dict:
    """What the phone needs to ask from a section. The same section again replaces the one it has."""
    name = Path(section.path).name
    passages = [{"file": Path(p.path).name, "where": p.where + (" (recognised text)" if p.recognised else ""), "text": p.text}
                for p in section.passages if p.text.strip()]
    size = sum(len(p["text"]) for p in passages)
    if not passages:
        raise ValueError("there is no text in that part")
    if size > MAX_CHARS:
        raise ValueError("that is too much for the phone at once; choose a chapter")
    return {"id": hashlib.sha256(f"{section.path}\n{section.title}".encode()).hexdigest()[:16], "title": section.title,
            "file": name, "at": int(time.time()), "passages": passages}


def _hand_over(section: Section) -> None:
    """Raises ValueError with the phone's reason, or RuntimeError when the link fails."""
    folder = Path(tempfile.mkdtemp(prefix="jarvis-study-"))
    path = folder / "material.json"
    try:
        path.write_text(json.dumps(bundle(section), ensure_ascii=False), encoding="utf-8")
        r = phone_files._link().call_phone_sync(ABILITY, phone_files.offer(path), 60.0)
        if not r.get("ok"):
            raise ValueError(str(r.get("text") or "the phone wouldn't take it")[:200])
    finally:                                   # the phone answers once it has it, so it isn't needed here any longer
        path.unlink(missing_ok=True)
        folder.rmdir()


def _can() -> bool:
    link = phone_files._link()
    info = link.phone_info() if link is not None else None
    return bool(info and ABILITY in info["abilities"])


def _read() -> list[dict]:
    try:
        rows = json.loads(WAITING.read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict) and time.time() - float(r.get("at", 0)) < WAIT_SECONDS]
    except (OSError, ValueError, TypeError):
        return []


def _write(rows: list[dict]) -> None:
    WAITING.parent.mkdir(parents=True, exist_ok=True)
    tmp = WAITING.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows[-20:]), encoding="utf-8")
    os.replace(tmp, WAITING)


def carry(section: Section, about: str, file: str) -> str:
    """'sent' or 'waiting'. Raises ValueError with the reason when it can't go. about, file: how to find it again."""
    bundle(section)                            # too long, or empty: say so now, not when the phone is back
    if phone_files._here():                    # not through the hub: the text goes straight to the phone or not at all
        if not _can():
            raise ValueError("the Jarvis app on the phone is too old for this; let it update first")
        try:
            _hand_over(section)
            return "sent"
        except (RuntimeError, TimeoutError, OSError):
            pass                               # the link dropped just now
    row = {"about": about, "file": file}
    with _lock:
        _write([r for r in _read() if {k: r.get(k) for k in row} != row] + [{**row, "at": time.time()}])
    return "waiting"


def deliver(find) -> int:
    """The phone linked: hand over what waited. find(about, file) gives the section again, or None."""
    if not _read() or not _can():
        return 0
    went = 0
    for r in _read():
        section = find(str(r.get("about") or ""), str(r.get("file") or ""))
        try:
            if section is not None:
                _hand_over(section)
                went += 1
        except ValueError as e:
            print(f"[study_phone] not taken: {e}")
        except Exception as e:                 # gone again: the rest keeps waiting
            print(f"[study_phone] {type(e).__name__}")
            break
        with _lock:
            _write([x for x in _read() if x != r])
    return went


# ── topics and dates ──────────────────────────────────────────────────────────

def known(now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now().astimezone()
    topics = sorted(store.load(sq.FILE, sq.EMPTY)["topics"], key=lambda t: t["last"], reverse=True)[:MAX_TOPICS]
    rows = [{"title": s["title"], "topics": s["topics"], "start": s["start"].isoformat(), "end": s["end"].isoformat(),
             "exam": p["exam"]["title"], "exam_date": p["exam"]["date"].isoformat(), "booked": bool(s.get("event_id"))}
            for p in revision._plans() for s in p["sessions"] if s["end"] > now and p["exam"]["date"] >= now.date()]
    return {"topics": topics, "sessions": sorted(rows, key=lambda s: s["start"])[:MAX_SESSIONS]}


def _question(m: dict, who: str) -> dict:
    name = Path(" ".join(str(m["file"]).split())[:200]).name
    topic, place = (" ".join(str(m.get(k) or "").split())[:80] for k in ("topic", "place"))
    if not name or not topic:
        raise ValueError("a mark without a file or a topic")
    return {"id": f"{who}:{str(m['q'])[:40]}", "question": topic, "topic": topic, "path": name, "where": f"{name}, {place}" if place else name}


def from_phone(data: dict) -> int | None:
    """Count the marks in {"from": phone, "marks": [...], "last": number}. Returns the number heard up to."""
    who, last = str(data.get("from") or "")[:40], data.get("last")
    if not who or not isinstance(last, int):
        return None
    today = dt.date.today()
    with store.lock():
        phones = store.load(sq.FILE, sq.EMPTY).get("phones") or {}
        heard = phones.get(who, 0)
        marks = data.get("marks") or []
        for m in marks[:MAX_MARKS]:
            try:
                n = int(m["id"])
                if n <= heard:
                    continue
                sq.record(_question(m, who), m["verdict"], min(today, dt.date.fromisoformat(m["day"])))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue                       # it would be as wrong the next time
            _heard(who, n)
            heard = n
        if len(marks) > MAX_MARKS:
            return heard                       # the rest comes with the next message
        if last > heard:
            _heard(who, last)
    return last


def _heard(who: str, n: int) -> None:
    data = store.load(sq.FILE, sq.EMPTY)
    phones = {k: v for k, v in (data.get("phones") or {}).items() if k != who}
    data["phones"] = {**dict(list(phones.items())[-PHONES + 1:]), who: n}
    store.save(sq.FILE, data)


def _paper(row: dict) -> dict:
    """One paper as plugins/_paper_sitting.py files it. Raises when it doesn't hold together."""
    def text(value, most):
        return " ".join(str(value or "").split())[:most]

    def marks(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1000:
            raise ValueError("not a number of marks")
        return float(value)
    id = str(row["id"])
    if not re.fullmatch(r"[0-9a-f]{8}", id) or marks(row["of"]) == 0:
        raise ValueError("not a paper")
    used = row.get("used")
    return {"id": id, "title": text(row["title"], 80) or "Practice paper", "subject": text(row.get("subject"), 40), "date": dt.date.fromisoformat(row["date"]).isoformat(),
            "minutes": int(marks(row["minutes"])), "used": int(marks(used)) if used is not None else None, **{k: marks(row[k]) for k in ("got", "low", "high", "of")},
            "with_scheme": row.get("with_scheme") is True, "phone": True,
            "questions": [{"q": text(q["q"], 20), "topic": text(q["topic"], 80), "got": marks(q["got"]), "of": marks(q["of"])} for q in row["questions"][:200]]}


def papers(rows) -> list[list]:
    """File the papers marked on the phone. Returns [id, change number] of each, so the phone stops sending them; one sent again after
    a mark was changed there replaces the first."""
    from plugins import _paper_sitting as sitting
    good, heard = [], []
    for row in rows[:100] if isinstance(rows, list) else []:
        try:
            heard.append([str(row["id"])[:20], int(row["rev"])])        # one that makes no sense wouldn't make any the next time either
            good.append(_paper(row))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if good:
        ids = {g["id"] for g in good}
        with store.lock():
            data = store.load(sitting.FILE, sitting.EMPTY)
            old = [d for d in data["done"] if isinstance(d, dict) and d.get("id") not in ids]
            data["done"] = sorted(old + good, key=lambda d: str(d.get("date")))[-sitting.KEEP:]
            store.save(sitting.FILE, data)
    return heard


def exchange(data: dict | None) -> dict:
    """What core/phone_brain.py adds to its answer. Nothing when this can't be read or saved: the phone then keeps
    its marks for the next time."""
    ack = from_phone(data) if isinstance(data, dict) else None
    heard = papers(data.get("papers")) if isinstance(data, dict) else []
    return {"study": known(), **({} if ack is None else {"study_ack": ack}), **({"paper_ack": heard} if heard else {})}
