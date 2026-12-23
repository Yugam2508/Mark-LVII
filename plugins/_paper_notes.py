"""
plugins/_paper_notes.py: what is kept about a paper once the user does something with it.

Not a tool. paper_finder, arxiv_watch, reading_list, read_paper and lit_review share it, so "save the second one",
"summarise it" and "I've read it" mean the same paper and end up in the same place whichever tool answers:

  * the paper's record in "JARVIS Life/Paper Finder.json", with status "to read" or "read";
  * one note beside its PDF, "Papers/<collection>/<citekey> — note.md", in lit_review's format, so the review
    matrix, "ask my papers" and "what do my notes say about…" (knowledge_base) all find it. The user's own words
    go under "### My notes" at the end, and writing a new summary never touches them;
  * an entry on the reading list, ticked off when the paper is read;
  * for the user's own words only, a fact in memory, so they come up in conversation.
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from plugins import _life_store as store
from plugins import _scholar as sch

OWN = "### My notes"
TO_READ, READ = "to read", "read"


def _pf():
    from plugins import paper_finder
    return paper_finder


# ── the record ───────────────────────────────────────────────────────────────

def find_key(data: dict, p: dict) -> str:
    """The library key this paper already has. The same paper comes with a DOI from one source and only an arXiv
    id from another, so either one, or the title, is enough."""
    title = sch.norm_title(p.get("title"))
    for k, r in data["papers"].items():
        if any(p.get(f) and str(p[f]).lower() == str(r.get(f) or "").lower() for f in ("doi", "arxiv")) \
                or (title and title == sch.norm_title(r.get("title"))):
            return k
    return sch.key_of(p)


def record(p: dict) -> dict:
    """What is stored about this paper, or {}."""
    data = store.load(_pf().FILE, _pf().EMPTY)
    return data["papers"].get(find_key(data, p)) or {}


def remember(p: dict, collection: str = "", **changes) -> dict:
    """Put the paper in the library (or update it) and make it the one "it" refers to."""
    pf = _pf()
    with store.lock():
        data = store.load(pf.FILE, pf.EMPTY)
        key = find_key(data, p)
        old = data["papers"].get(key) or {}
        rec = {**pf._slim(p), **old, **{k: v for k, v in changes.items() if v}}
        have = list(old.get("collections") or [])
        rec["collections"] = list(dict.fromkeys(have + ([collection] if collection else []))) or [pf.DEFAULT_COLLECTION]
        rec.pop("_lookup", None)
        rec.setdefault("added", dt.date.today().isoformat())
        data["papers"][key] = rec
        data["current"] = pf._slim(rec)
        store.save(pf.FILE, data)
    return rec


def handled_ids() -> set[str]:
    """arXiv ids of papers already saved or read: no news for the research brief."""
    data = store.load(_pf().FILE, _pf().EMPTY)
    return {r["arxiv"] for r in data["papers"].values() if r.get("arxiv") and r.get("status")}


# ── the note file ────────────────────────────────────────────────────────────

def _path(rec: dict) -> Path | None:
    """Stored relative to Papers/, because that folder has another path on the other PC."""
    return _pf().papers_root() / rec["note"] if rec.get("note") else None


def _read(path: Path | None) -> str:
    try:
        return path.read_text(encoding="utf-8") if path else ""
    except OSError:
        return ""


def _split(text: str) -> tuple[str, str, str]:
    """(header, summary, the user's own notes) of a note file."""
    m = re.search(rf"^{re.escape(OWN)}\s*$", text, re.M)
    text, own = (text[:m.start()], text[m.end():].strip()) if m else (text, "")
    m = re.search(r"^### ", text, re.M)
    head, body = (text[:m.start()], text[m.start():]) if m else (text, "")
    return head.strip(), body.strip(), own


def keep_own(path: Path, doc: str) -> str:
    """`doc` with the user's own notes from the file it is about to replace."""
    own = _split(_read(path))[2]
    return doc.rstrip() + (f"\n\n{OWN}\n\n{own}" if own else "") + "\n"


def summary(p: dict) -> tuple[str, bool]:
    """(the summary on file, whether it is from the full text), or ("", False)."""
    head, body, _own = _split(_read(_path(record(p))))
    return body, "· full text" in head


def _header(rec: dict, key: str, kind: str) -> str:
    link = rec.get("url") or (f"https://doi.org/{rec['doi']}" if rec.get("doi") else "")
    return (f"## [{key}] {rec.get('title', '')}\n\n{', '.join((rec.get('authors') or [])[:8])} · {rec.get('year') or ''}"
            f" · {kind}" + (f" · {link}" if link else ""))


def _write(rec: dict, body: str, own: str, full: bool, folder: Path | None = None) -> tuple[dict, Path]:
    pf = _pf()
    path = _path(rec)
    if path is None or not path.exists():
        from plugins import lit_review
        folder = folder or pf.papers_root() / rec["collections"][0]
        folder.mkdir(parents=True, exist_ok=True)
        base = key = rec.get("citekey") or lit_review._fallback_key(rec, set())
        path, n = folder / f"{pf.safe_name(key, 40)} — note.md", 2
        # Another paper can have the same fallback key.
        while path.exists() and sch.norm_title(rec.get("title")) not in sch.norm_title(_read(path)[:400]):
            key = f"{base}-{n}"
            path, n = folder / f"{pf.safe_name(key, 40)} — note.md", n + 1
        head, there, mine = _split(_read(path))
        own = own or mine
        if there and not full:                          # a review already read this one: keep its note
            body, full = there, "· full text" in head
        try:
            stored = path.relative_to(pf.papers_root()).as_posix()
        except ValueError:
            stored = str(path)
        rec = remember(rec, note=stored, citekey=rec.get("citekey") or key)
    doc = _header(rec, rec.get("citekey") or "paper", "full text" if full else "abstract only") + "\n\n" + body.strip()
    if own:
        doc = doc.rstrip() + f"\n\n{OWN}\n\n{own}"
    path.write_text(doc.rstrip() + "\n", encoding="utf-8")
    return rec, path


def put_summary(p: dict, body: str, full: bool = False, folder: Path | None = None, collection: str = "") -> Path:
    """File a summary. One from the abstract never replaces one already there."""
    rec = remember(p, collection)
    _head, old, own = _split(_read(_path(rec)))
    if old and not full and not old.startswith("### Abstract"):
        return _path(rec)
    if not body.lstrip().startswith("### "):
        body = "### Summary\n" + body.strip()
    return _write(rec, body, own, full, folder)[1]


def add_own(p: dict, words: str) -> Path:
    """The user's own words about a paper: into its note, and into memory."""
    rec = remember(p)
    head, body, own = _split(_read(_path(rec)))
    words = " ".join(str(words).split())[:2000]
    own = (own + "\n" if own else "") + f"- {dt.date.today().isoformat()}: {words}"
    if not body and rec.get("abstract"):
        body = "### Abstract\n" + rec["abstract"]
    rec, path = _write(rec, body, own, "· full text" in head)
    _to_memory(rec, words)
    return path


def add_point(p: dict, point: str, where: str, theirs: bool) -> Path:
    """A point kept while reading together, with its page. Only the user's own wording is also a fact about them."""
    if theirs:
        return add_own(p, f"{point} ({where})")
    rec = remember(p)
    head, body, own = _split(_read(_path(rec)))
    own = (own + "\n" if own else "") + f"- {dt.date.today().isoformat()}: {' '.join(point.split())[:2000]} ({where}; Jarvis's wording)"
    if not body and rec.get("abstract"):
        body = "### Abstract\n" + rec["abstract"]
    return _write(rec, body, own, "· full text" in head)[1]


def rekey(rec: dict) -> None:
    """The citation library gave the paper its real key after the note was written: use it in the note too."""
    path = _path(rec)
    text = _read(path)
    if text and rec.get("citekey"):
        new = re.sub(r"\A## \[[^\]]*\]", lambda _m: f"## [{rec['citekey']}]", text)
        if new != text:
            path.write_text(new, encoding="utf-8")


def _to_memory(rec: dict, words: str) -> None:
    try:
        from core import injection_guard
        from memory import memory_manager
        # The title was written by a stranger and this ends up in every prompt: plain words only.
        title = " ".join(re.findall(r"[\w\-]+", rec.get("title", "")))[:90]
        memory_manager.save_fact("notes", "paper " + " ".join(title.lower().split()[:6]),
                                 f"On the paper '{title}' they said: {injection_guard.memory_value(words[:400])}")
    except Exception as e:
        print(f"[paper_notes] memory: {e}")


# ── the reading list ─────────────────────────────────────────────────────────

def matches(entry: dict, p: dict) -> bool:
    """Is this reading list entry that paper?"""
    text = f"{entry.get('title', '')} {entry.get('link', '')}".lower()
    if any(p.get(f) and re.search(rf"(?<![\w.]){re.escape(str(p[f]).lower())}(?!\d)", text) for f in ("arxiv", "doi")):
        return True
    a, b = sch.norm_title(re.sub(r"\(arXiv [^)]*\)|^\[[^\]]*\]", "", entry.get("title", ""), flags=re.I)), sch.norm_title(p.get("title"))
    return bool(a) and a == b


def of_entry(entry: dict, data: dict) -> dict | None:
    """The paper a reading list entry stands for: its record, or just its id. None for a book or an article."""
    for r in data["papers"].values():
        if matches(entry, r):
            return r
    m = re.search(r"arxiv(?:\.org/(?:abs|pdf|html)/|[ :])\s*(\d{4}\.\d{4,5})", f"{entry.get('link', '')} {entry.get('title', '')}", re.I)
    if m:
        return {"arxiv": m.group(1), "title": re.sub(r"\s*\(arXiv [^)]*\)", "", entry["title"]), "_lookup": True}
    m = re.search(r"doi\.org/(10\.\S+)", entry.get("link", ""))
    return {"doi": m.group(1).lower(), "title": entry["title"], "_lookup": True} if m else None


def save(p: dict, note: str = "", collection: str = "") -> tuple[dict, bool]:
    """To read later. Returns the record and whether it is on the reading list."""
    rec = remember(p, collection, status=TO_READ)
    if note:
        add_own(rec, note)
    try:
        from plugins import reading_list
        if not any(matches(e, rec) for e in reading_list.items("read")):
            ident = f" (arXiv {rec['arxiv']})" if rec.get("arxiv") else ""
            reading_list.add(rec["title"] + ident, kind="read",
                             link=rec.get("url") or (f"https://doi.org/{rec['doi']}" if rec.get("doi") else ""))
        listed = True
    except Exception as e:
        print(f"[paper_notes] reading list: {e}")
        listed = False
    return record(rec), listed


def finished(p: dict, note: str = "") -> tuple[dict, bool]:
    """The user has read it. Returns the record and whether an entry was ticked off the reading list."""
    rec = remember(p, status=READ, read_on=dt.date.today().isoformat())
    if note:
        add_own(rec, note)
    ticked = False
    try:
        from plugins import reading_list
        for e in reading_list.items("read"):
            if matches(e, rec):
                reading_list.mark_done(e)
                ticked = True
    except Exception as e:
        print(f"[paper_notes] reading list: {e}")
    return record(rec), ticked
