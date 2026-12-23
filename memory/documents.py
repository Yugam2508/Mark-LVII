"""
memory/documents.py — the text of the user's own files, searchable by words and by meaning.

Used by plugins/knowledge_base.py ("what does my lease say about pets?"). It knows WHERE each
passage stands (page, slide, heading or line), copes with folders of thousands of files, and
works without internet.

HOW
    A background thread walks the chosen folders, reads what changed and cuts it into passages
    of about 60 words. They go into config/documents.db: SQLite's full-text index for the
    words, and one vector a passage for the meaning (memory/semantic.py: EmbeddingGemma in
    Ollama or fastembed; without either, words only). A search ranks both ways and merges the
    two lists; what comes back is the passage with the ones around it. Nothing waits for the reading to finish: a search uses what is there so far.

SCANS
    A PDF page that is only a picture, and photos of notes, are queued and read by core/ocr.py: one
    at a time behind everything else, not on battery. That text can have mistakes, so its passages
    are marked, and the answer says it was recognised.

PRIVATE
    The database stays on this computer: config/ is git-ignored, device sync does not carry it
    and the backup takes only .json files. Files that look like keys or passwords are never
    read (core/path_guard.py). What does leave the PC while the Gemini voice is in use is the
    few passages that answer a question; offline, nothing does.
"""
from __future__ import annotations

import math
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Optional

import numpy as np

from memory.config_manager import CONFIG_DIR

DB_FILE = CONFIG_DIR / "documents.db"
TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".json", ".py", ".js", ".ts", ".html", ".htm", ".xml",
            ".yaml", ".yml", ".ini", ".log", ".java", ".c", ".cpp", ".cs", ".tex", ".rst", ".ino", ".h"}
DOC_EXT = {".pdf", ".docx", ".pptx"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
MIN_IMAGE_BYTES = 30_000            # smaller is an icon, not a page
SCAN_WORDS = 8                      # a PDF page with fewer words and a picture on it is read as a scan
MAX_TEXT_BYTES = 5_000_000          # a longer text file is data, not something written
MAX_DOC_BYTES = 80_000_000
MAX_PASSAGES = 14_000                 # a file; about 1,500 pages
MAX_FILES = 30_000
# One vector for 220 words found 11 of 24 single facts in mixed documents, one for 60 words 19 of 24.
PASSAGE_WORDS = 60
OVERLAP_WORDS = 20
RANK_K, WORDS_POWER = 10, 2         # on 24 rephrased and 24 keyword questions over mixed documents
VECTOR_DIM = 256                    # EmbeddingGemma keeps its order when cut to this (23 of 24 against 24)
IN_CLOUD = "only in the cloud"
WAITING = "a scan, still to be read"
NO_WORDS = "no readable text in it"
_SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env", "site-packages", "appdata", "$recycle.bin",
              "system volume information"}
# OneDrive and others keep files that are downloaded when something reads them.
_NOT_HERE = 0x1000 | 0x400000       # OFFLINE | RECALL_ON_DATA_ACCESS

_STOP = set("""a about an and any are as at be but by can could did do does every for from had has have how i if in into
is it its me my of on or our say says should so some tell than that the their them then there these they this to was we were
what when where which who why will with would you your""".split())
_WORD = re.compile(r"\w+", re.UNICODE)

_scan_lock = threading.Lock()
_worker: Optional[threading.Thread] = None
_vector_worker: Optional[threading.Thread] = None
_scan_worker: Optional[threading.Thread] = None
_urgent = ""                        # the document the user just asked about: its scans go first
state = {"reading": False, "done": 0, "found": 0, "scanned_at": 0.0, "for": "", "full": False}
_generation = 0                     # goes up when passages or vectors change
_matrix: dict = {"key": None}


@dataclass(frozen=True)
class Hit:
    score: float
    path: str
    where: str          # "page 12", "slide 3", 'under "Results"', "line 40", or ""
    page: int           # to open a PDF there; 0 when it has none
    text: str
    recognised: bool = False    # read from a picture, so it can have mistakes


def _db() -> sqlite3.Connection:
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_FILE), timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.executescript("""
        CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, path TEXT UNIQUE, mtime REAL, size INTEGER,
                                          error TEXT, passages INTEGER);
        CREATE TABLE IF NOT EXISTS passages (id INTEGER PRIMARY KEY AUTOINCREMENT, file INTEGER, place TEXT, page INTEGER);
        CREATE INDEX IF NOT EXISTS passages_file ON passages(file);
        CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(text, name, tokenize='porter unicode61 remove_diacritics 2');
        CREATE TABLE IF NOT EXISTS vectors (passage INTEGER, engine TEXT, v BLOB, PRIMARY KEY (passage, engine))
            WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS scans (file INTEGER, page INTEGER, PRIMARY KEY (file, page)) WITHOUT ROWID;
    """)
    if c.execute("PRAGMA user_version").fetchone()[0] < 2:
        with c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("PRAGMA user_version").fetchone()[0] < 2:
                c.execute("ALTER TABLE passages ADD COLUMN recognised INTEGER DEFAULT 0")
                c.execute("UPDATE files SET mtime=0 WHERE path LIKE '%.pdf'")       # look at them again for scans
                c.execute("PRAGMA user_version=2")
    return c


# ── reading files ─────────────────────────────────────────────────────────────

def _joined(text: str) -> str:
    """PDFium marks a hyphen at the end of a line with \\x02: "calcu\\x02lation", but also "low\\x02cost"."""
    if "\x02" not in text:
        return text
    words = set(re.findall(r"\w+", re.sub(r"\w+\x02\s*\w+", " ", text.lower())))

    def join(m: re.Match) -> str:
        a, b = m[1], m[2]
        whole = (a + b).lower() in words or not (a.lower() in words and b.lower() in words) and a.isalpha()
        return a + b if whole else f"{a}-{b}"
    return re.sub(r"(\w+)\x02\s*(\w+)", join, text).replace("\x02", "-")


def _pdf(path: Path) -> list[tuple[str, int, str]]:
    try:
        import pypdfium2                # comes with pdfplumber, and reads some 50 times faster
        doc = pypdfium2.PdfDocument(str(path))
        try:
            out = []
            for i in range(len(doc)):
                page = doc[i]
                text = page.get_textpage()
                out.append((f"page {i + 1}", i + 1, _joined(text.get_text_bounded() or "")))
                text.close()
                page.close()
            return out
        finally:
            doc.close()
    except ImportError:
        pass
    try:
        import pdfplumber
        with pdfplumber.open(str(path)) as pdf:
            return [(f"page {i}", i, p.extract_text() or "") for i, p in enumerate(pdf.pages, 1)]
    except ImportError:
        from PyPDF2 import PdfReader
        return [(f"page {i}", i, p.extract_text() or "") for i, p in enumerate(PdfReader(str(path)).pages, 1)]


def _scanned_pages(path: Path, parts: list[tuple[str, int, str]]) -> list[int]:
    """The pages of a PDF that are a picture of text."""
    bare = [page for _place, page, text in parts if len(text.split()) < SCAN_WORDS]
    if not bare:
        return []
    try:
        import pypdfium2
        from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE
    except ImportError:
        return []
    doc = pypdfium2.PdfDocument(str(path))
    try:
        return [n for n in bare if any(True for _ in doc[n - 1].get_objects(filter=[FPDF_PAGEOBJ_IMAGE]))]
    finally:
        doc.close()


def _docx(path: Path) -> list[tuple[str, int, str]]:
    import docx
    d = docx.Document(str(path))
    out, place = [], ""
    for p in d.paragraphs:
        if p.text.strip() and str(getattr(p.style, "name", "") or "").lower().startswith(("heading", "title")):
            place = f'under "{p.text.strip()[:80]}"'
        out.append((place, 0, p.text))
    for i, table in enumerate(d.tables, 1):
        out += [(f"table {i}", 0, " | ".join(c.text for c in row.cells)) for row in table.rows]
    return out


def _pptx(path: Path) -> list[tuple[str, int, str]]:
    from pptx import Presentation
    out = []
    for i, slide in enumerate(Presentation(str(path)).slides, 1):
        texts = [sh.text_frame.text for sh in slide.shapes if getattr(sh, "has_text_frame", False)]
        texts += [" | ".join(c.text for c in row.cells) for sh in slide.shapes
                  if getattr(sh, "has_table", False) for row in sh.table.rows]
        if slide.has_notes_slide:
            texts.append(slide.notes_slide.notes_text_frame.text)
        out.append((f"slide {i}", 0, "\n".join(texts)))
    return out


def _plain(path: Path) -> list[tuple[str, int, str]]:
    out, place = [], ""
    headed = path.suffix.lower() in (".md", ".markdown", ".tex")
    fenced = False
    for i, line in enumerate(path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
        if headed:
            fenced ^= line.lstrip().startswith("```")
            m = None if fenced else re.match(r"#{1,6}\s+(.+)|\\(?:sub)*section\*?\{(.+?)\}", line.strip())
            if m:
                place = f'under "{(m[1] or m[2]).strip(" #")[:80]}"'
        out.append((place if headed else f"line {i}", 0, line))
    return out


def blocks(path: Path) -> list[tuple[str, int, str]]:
    """[(where it stands, page, text)] in reading order. Raises when the file is damaged."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path)
    if ext == ".pptx":
        return _pptx(path)
    return _plain(path) if ext in TEXT_EXT else []


def passages(parts: Iterable[tuple[str, int, str]]) -> Iterator[tuple[str, int, str]]:
    """About 60 words each, overlapping. A new heading or slide starts a new one; pages and lines run on."""
    run: list[tuple[str, int, str]] = []
    for part in parts:
        if run and part[0] != run[-1][0] and not (part[1] and part[0].startswith("page ")) \
                and not part[0].startswith("line ") \
                or run and part[1] and not part[2].strip():     # a scan: what is read there later goes in between
            yield from _cut(run)
            run = []
        run.append(part)
    yield from _cut(run)


def _cut(run: list[tuple[str, int, str]]) -> Iterator[tuple[str, int, str]]:
    words: list[str] = []
    places: list[tuple[str, int]] = []
    for place, page, text in run:
        w = text.split()
        words += w
        places += [(place, page)] * len(w)
    for i in range(0, len(words), PASSAGE_WORDS - OVERLAP_WORDS):
        here = places[i:i + PASSAGE_WORDS]
        if i and len(here) <= OVERLAP_WORDS:
            return                                      # all of it was in the last one
        (place, page), last = here[0], here[-1]
        if page and last[1] != page and place.startswith("page "):      # say both, open the first
            place = f"pages {page}-{last[1]}"
        yield place, page, " ".join(words[i:i + PASSAGE_WORDS])


# ── keeping up with the folders ───────────────────────────────────────────────

def _walk(roots: list[Path]) -> Iterator[tuple[str, os.stat_result]]:
    seen: set[str] = set()
    for root in roots:
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in _SKIP_DIRS)
            for name in sorted(names):
                if name.startswith(("~$", ".")) or os.path.splitext(name)[1].lower() not in TEXT_EXT | DOC_EXT | IMAGE_EXT:
                    continue
                path = os.path.join(folder, name)
                key = os.path.normcase(path)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if st.st_size < MIN_IMAGE_BYTES and os.path.splitext(name)[1].lower() in IMAGE_EXT:
                    continue
                yield path, st
                if len(seen) >= MAX_FILES:
                    state["full"] = True
                    return


def _drop(c: sqlite3.Connection, file_id: int) -> None:
    ids = [r[0] for r in c.execute("SELECT id FROM passages WHERE file=?", (file_id,))]
    for table, col in (("words", "rowid"), ("vectors", "passage"), ("passages", "id")):
        c.executemany(f"DELETE FROM {table} WHERE {col}=?", ((i,) for i in ids))
    c.execute("DELETE FROM scans WHERE file=?", (file_id,))
    c.execute("DELETE FROM files WHERE id=?", (file_id,))


def _add(c: sqlite3.Connection, file_id: int, path: str, rows: list[tuple[str, int, str]], recognised: bool = False) -> None:
    name = re.sub(r"[\W_]+", " ", Path(path).stem)
    for place, page, text in rows:
        pid = c.execute("INSERT INTO passages(file,place,page,recognised) VALUES(?,?,?,?)",
                        (file_id, place, page, int(recognised))).lastrowid
        c.execute("INSERT INTO words(rowid,text,name) VALUES(?,?,?)", (pid, text, name))


def _read(path: str, st: os.stat_result, fetch: bool) -> tuple[str, list[tuple[str, int, str]], list[int]]:
    """(why it can't be searched, its passages, the pages that are pictures; 0 is a whole photo)."""
    from core import path_guard
    p = Path(path)
    if path_guard.why_not(p):
        return "private", [], []
    if not fetch and getattr(st, "st_file_attributes", 0) & _NOT_HERE:
        return IN_CLOUD, [], []
    if st.st_size > (MAX_DOC_BYTES if p.suffix.lower() in DOC_EXT | IMAGE_EXT else MAX_TEXT_BYTES):
        return "too large", [], []
    if p.suffix.lower() in IMAGE_EXT:
        return WAITING, [], [0]
    try:
        out, parts = [], blocks(p)
        scanned = _scanned_pages(p, parts) if p.suffix.lower() == ".pdf" else []
        for row in passages(parts):
            out.append(row)
            if len(out) >= MAX_PASSAGES:
                break
        return ("" if out else WAITING if scanned else "no text in it"), out, scanned
    except Exception as e:              # a damaged or locked file must not stop the others
        return type(e).__name__, [], []


def refresh(roots: list[Path], fetch: Iterable[Path] = ()) -> None:
    """Read what changed and forget what is gone. Takes minutes the first time.

    `fetch`: folders whose cloud-only files may be downloaded to read them. Only the knowledge
    folder: a whole Documents folder kept in OneDrive would come down with it."""
    global _generation
    with _scan_lock, closing(_db()) as c:
        state.update(reading=True, done=0, found=0, full=False)
        try:
            known = {p: (i, m, s, e) for i, p, m, s, e in c.execute("SELECT id,path,mtime,size,error FROM files")}
            here = [r for r in roots if r.is_dir()]
            found = list(_walk(here))
            state["found"] = len(found)
            fetchable = tuple(os.path.normcase(str(f)) + os.sep for f in fetch)
            for path, st in found:
                state["done"] += 1
                old = known.pop(path, None)
                if old and old[1] == st.st_mtime and old[2] == st.st_size and not (
                        old[3] == IN_CLOUD and not getattr(st, "st_file_attributes", 0) & _NOT_HERE):
                    continue
                error, rows, scanned = _read(path, st, os.path.normcase(path).startswith(fetchable) if fetchable else False)
                with c:
                    if old:
                        _drop(c, old[0])
                    fid = c.execute("INSERT INTO files(path,mtime,size,error,passages) VALUES(?,?,?,?,?)",
                                    (path, st.st_mtime, st.st_size, error, len(rows))).lastrowid
                    _add(c, fid, path, rows)
                    c.executemany("INSERT INTO scans VALUES(?,?)", ((fid, n) for n in scanned))
                _generation += 1
            # A drive that isn't plugged in is not a folder that was emptied.
            away = [os.path.normcase(str(r)) + os.sep for r in roots if r not in here]
            gone = [i for p, (i, *_x) in known.items() if not os.path.normcase(p).startswith(tuple(away))] \
                if away else [i for i, *_x in known.values()]
            if gone:
                with c:
                    for fid in gone:
                        _drop(c, fid)
                _generation += 1
            state.update(scanned_at=time.time(), **{"for": _key(roots)})
        finally:
            state["reading"] = False
    _fill_vectors()
    read_scans()


def _key(roots: list[Path]) -> str:
    return ";".join(str(r) for r in roots)


def keep_fresh(roots: list[Path], fetch: Iterable[Path] = (), wait: float = 3.0, max_age: float = 60.0) -> None:
    """Start reading what changed unless that was done a moment ago, and give it `wait` seconds:
    enough for a changed note, while a first look at a big folder carries on behind the answer."""
    global _worker
    if state["for"] == _key(roots) and time.time() - state["scanned_at"] < max_age:
        return
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_refresh_quietly, args=(list(roots), tuple(fetch)), daemon=True,
                                   name="documents")
        _worker.start()
    _worker.join(wait)


def _refresh_quietly(roots, fetch) -> None:
    try:
        refresh(roots, fetch)
    except Exception as e:
        print(f"[Documents] reading stopped: {type(e).__name__}: {e}")


# ── scans and photos ──────────────────────────────────────────────────────────

def read_scans() -> None:
    """Carry on with the pictures of text, behind everything else."""
    global _scan_worker
    from core import ocr
    if not ocr.engine() or (_scan_worker is not None and _scan_worker.is_alive()):
        return
    _scan_worker = threading.Thread(target=_scans_quietly, daemon=True, name="documents-scans")
    _scan_worker.start()


def read_scans_again() -> None:
    """A better engine was installed: what the old one read, or could not read, is read once more."""
    if DB_FILE.exists():
        with closing(_db()) as c, c:
            c.execute("UPDATE files SET mtime=0 WHERE error=? OR id IN (SELECT file FROM passages WHERE recognised)",
                      (NO_WORDS,))
        state["scanned_at"] = 0.0


def _on_battery() -> bool:
    try:
        import psutil
        b = psutil.sensors_battery()
        return bool(b and b.power_plugged is False)
    except Exception:
        return False


def _next_scan(c: sqlite3.Connection) -> Optional[tuple[int, str, int]]:
    """What was asked about, then documents, then photos, the newest first."""
    rows = c.execute("SELECT DISTINCT f.id, f.path, f.mtime FROM scans s JOIN files f ON f.id=s.file").fetchall()
    if not rows:
        return None
    wanted = _terms(_urgent) if _urgent else []
    fid, path, _m = min(rows, key=lambda r: (not (wanted and _named(r[1], wanted)),
                                             os.path.splitext(r[1])[1].lower() in IMAGE_EXT, -r[2]))
    return fid, path, c.execute("SELECT MIN(page) FROM scans WHERE file=?", (fid,)).fetchone()[0]


def _scans_quietly() -> None:
    from core import ocr
    try:
        with closing(_db()) as c, ocr.Reader() as reader:
            if _next_scan(c) is None or not reader.works():
                return
            while (job := _next_scan(c)) is not None:
                if _on_battery():
                    reader.close()
                    time.sleep(60)
                    continue
                fid, path, page = job
                t0 = time.monotonic()
                try:
                    text = reader.read(path, page).text
                except RuntimeError as e:
                    print(f"[Documents] a scan could not be read: {e}")
                    text = ""
                _keep_scan(c, fid, path, page, text)
                time.sleep(min(time.monotonic() - t0, 20.0))        # half of the time is for everything else
        _fill_vectors()
    except Exception as e:
        print(f"[Documents] reading scans stopped: {type(e).__name__}: {str(e)[:120]}")


def _keep_scan(c: sqlite3.Connection, fid: int, path: str, page: int, text: str) -> None:
    global _generation
    with c:
        # The file may have changed or gone meanwhile; then its pages are queued anew under another number.
        if not c.execute("DELETE FROM scans WHERE file=? AND page=?", (fid, page)).rowcount:
            return
        _add(c, fid, path, list(passages([(f"page {page}" if page else "", page, text)])), recognised=True)
        n = c.execute("SELECT COUNT(*) FROM passages WHERE file=?", (fid,)).fetchone()[0]
        more = c.execute("SELECT 1 FROM scans WHERE file=? LIMIT 1", (fid,)).fetchone()
        c.execute("UPDATE files SET passages=?, error=? WHERE id=?",
                  (n, "" if n else WAITING if more else NO_WORDS, fid))
        if n and not more and page:
            _in_order(c, fid)
    _generation += 1
    if not more:
        _fill_vectors()


def _in_order(c: sqlite3.Connection, fid: int) -> None:
    """Number a file's passages anew, by page. The recognised pages came last, with other files' passages in
    between, and memory/sections.py needs a chapter to be one run of numbers."""
    old = c.execute("SELECT p.id, p.place, p.page, p.recognised, w.text, w.name FROM passages p JOIN words w "
                    "ON w.rowid=p.id WHERE p.file=? ORDER BY p.page, p.id", (fid,)).fetchall()
    for pid, place, page, recognised, text, name in old:
        new = c.execute("INSERT INTO passages(file,place,page,recognised) VALUES(?,?,?,?)",
                        (fid, place, page, recognised)).lastrowid
        c.execute("INSERT INTO words(rowid,text,name) VALUES(?,?,?)", (new, text, name))
        c.execute("UPDATE vectors SET passage=? WHERE passage=?", (new, pid))
        c.execute("DELETE FROM words WHERE rowid=?", (pid,))
        c.execute("DELETE FROM passages WHERE id=?", (pid,))


# ── meaning ───────────────────────────────────────────────────────────────────

def _shorten(v: np.ndarray) -> np.ndarray:
    """Unit length, and cut where the model was trained to be cut."""
    v = np.asarray(v, dtype=np.float32)
    if v.shape[1] == 768:
        v = v[:, :VECTOR_DIM]
    return v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)


def _engine():
    """The embedding model, or None while there is no real one."""
    from memory import semantic
    eng = semantic.engine()
    return None if eng is semantic._BUILTIN else eng


def _fill_vectors() -> None:
    """Work out the missing vectors behind everything else."""
    global _vector_worker
    if _engine() is None or (_vector_worker is not None and _vector_worker.is_alive()):
        return
    _vector_worker = threading.Thread(target=_vectors_now, daemon=True, name="documents-meaning")
    _vector_worker.start()


def _vectors_now(batch: int = 16) -> None:
    global _generation
    eng = _engine()
    if eng is None:
        return
    try:
        with closing(_db()) as c:
            c.execute("DELETE FROM vectors WHERE engine<>?", (eng.name,))
            c.commit()
            while True:
                rows = c.execute("SELECT w.rowid, w.text FROM words w WHERE NOT EXISTS (SELECT 1 FROM vectors v "
                                 "WHERE v.passage=w.rowid AND v.engine=?) LIMIT ?", (eng.name, batch * 16)).fetchall()
                if not rows:
                    return
                for i in range(0, len(rows), batch):
                    part = rows[i:i + batch]
                    t0 = time.monotonic()
                    vecs = _shorten(eng.embed([t for _i, t in part])).astype(np.float16)
                    with c:
                        # A file may have been read again meanwhile; its old passages are gone.
                        c.executemany("INSERT OR REPLACE INTO vectors SELECT ?,?,? WHERE EXISTS "
                                      "(SELECT 1 FROM passages WHERE id=?)",
                                      ((pid, eng.name, v.tobytes(), pid) for (pid, _t), v in zip(part, vecs)))
                    _generation += 1
                    took = time.monotonic() - t0
                    if took > 0.4:              # on the processor: leave half of it to everything else
                        time.sleep(took)
    except Exception as e:
        print(f"[Documents] search by meaning is not complete: {type(e).__name__}: {str(e)[:120]}")


def _by_meaning(c: sqlite3.Connection, question: str, among: Optional[set[int]], k: int) -> list[int]:
    eng = _engine()
    if eng is None:
        return []
    from memory import semantic
    key = (eng.name, _generation, str(DB_FILE))
    if _matrix.get("key") != key:
        rows = c.execute("SELECT passage, v FROM vectors WHERE engine=?", (eng.name,)).fetchall()
        _matrix.update(key=key, ids=np.array([r[0] for r in rows], dtype=np.int64),
                       vecs=np.stack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)
                       if rows else np.zeros((0, 1), np.float32))
    ids, vecs = _matrix["ids"], _matrix["vecs"]
    if not len(ids):
        return []
    q = _shorten(semantic.query_vector(question, eng))
    if q.shape[1] != vecs.shape[1]:             # the engine went away in the middle of this
        return []
    sims = vecs @ q[0]
    if among is not None:
        sims = np.where(np.isin(ids, list(among)), sims, -1.0)
    best = np.argsort(-sims)[:k]
    return [int(ids[i]) for i in best if sims[i] >= semantic._floor(eng) - 0.12]   # the order decides, not the number


# ── searching ─────────────────────────────────────────────────────────────────

def _terms(question: str) -> list[str]:
    words = list(dict.fromkeys(w for w in _WORD.findall(question.lower()) if len(w) > 1 or w.isdigit()))
    return [w for w in words if w not in _STOP] or words


def _by_words(c: sqlite3.Connection, question: str, among: Optional[set[int]], k: int) -> list[tuple[int, float]]:
    """[(passage, how much of the question's weight its words carry, 0-1)], best first."""
    terms = _terms(question)[:24]
    if not terms:
        return []

    def ask(parts: list[str]) -> list[int]:
        rows = c.execute("SELECT rowid FROM words WHERE words MATCH ? ORDER BY bm25(words, 1.0, 0.6) LIMIT ?",
                         (" OR ".join(parts), k if among is None else 100_000)).fetchall()
        return [r[0] for r in rows if among is None or r[0] in among][:k]

    parts = [f'"{t}"' for t in terms]
    found = ask(parts)
    if not found:                       # a typo or a longer form: "calib" finds "calibration"
        parts = [f'"{t[:max(4, len(t) - 3)]}"*' for t in terms if len(t) > 4]
        found = ask(parts) if parts else []
    if not found:
        return []
    total = c.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
    weight, covered = 0.0, dict.fromkeys(found, 0.0)
    for part in parts:                  # a rare word says more than a common one; one that is nowhere says most
        n = c.execute("SELECT COUNT(*) FROM words WHERE words MATCH ?", (part,)).fetchone()[0]
        idf = math.log(1 + total / (n + 0.5))
        weight += idf
        if n:
            marks = ",".join("?" * len(found))
            for (pid,) in c.execute(f"SELECT rowid FROM words WHERE words MATCH ? AND rowid IN ({marks})",
                                    (part, *found)):
                covered[pid] += idf
    return [(pid, covered[pid] / weight) for pid in found]


def _named(path: str, want: list[str]) -> bool:
    low = re.sub(r"[\W_]+", " ", path.lower())
    return all(w in low for w in want)


def _in_files(c: sqlite3.Connection, named: str) -> set[int]:
    """The passages of files whose name or folder has these words."""
    want = _terms(named)
    rows = c.execute("SELECT id, path FROM files WHERE passages>0").fetchall()
    ids = [i for i, p in rows if want and _named(p, want)]
    out: set[int] = set()
    for i in ids:
        out.update(r[0] for r in c.execute("SELECT id FROM passages WHERE file=?", (i,)))
    return out


def search(question: str, k: int = 5, named: str = "") -> list[Hit]:
    """The passages that answer this best, by words and by meaning. `named`: only in files called so."""
    if not (question or "").strip() or not DB_FILE.exists():
        return []
    global _urgent
    _urgent = named.strip()
    with closing(_db()) as c:
        among = _in_files(c, named) if named.strip() else None
        if among is not None and not among:
            return []
        fused: dict[int, float] = {}
        # Reciprocal rank: high on either list counts. Sharing one word of the question counts for little.
        for place, (pid, share) in enumerate(_by_words(c, question, among, 50)):
            fused[pid] = share ** WORDS_POWER / (RANK_K + place)
        for place, pid in enumerate(_by_meaning(c, question, among, 50)):
            fused[pid] = fused.get(pid, 0.0) + 1.0 / (RANK_K + place)
        out: list[Hit] = []
        shown: set[int] = set()
        for pid, score in sorted(fused.items(), key=lambda t: -t[1]):
            if len(out) >= k:
                break
            if pid not in shown:
                found = _with_neighbours(c, pid)
                if found:
                    path, place, page, text, recognised, ids = found
                    shown |= ids
                    out.append(Hit(round(score * 1000, 2), path, place, page, text, recognised))
        return out


def _with_neighbours(c: sqlite3.Connection, pid: int) -> Optional[tuple[str, str, int, str, bool, set[int]]]:
    """A passage with the one before and after it, as long as its label still holds for them."""
    rows = c.execute("SELECT p.id, f.path, p.place, p.page, w.text, p.recognised FROM passages p JOIN files f ON f.id=p.file "
                     "JOIN words w ON w.rowid=p.id WHERE p.id BETWEEN ? AND ? AND "
                     "p.file=(SELECT file FROM passages WHERE id=?) ORDER BY p.id", (pid - 1, pid + 1, pid)).fetchall()
    here = next((r for r in rows if r[0] == pid), None)
    if here is None:
        return None
    place = here[2]
    rows = [r for r in rows if r[5] == here[5] and (r[2] == place or place.startswith(("pages ", "line ")))]
    words: list[str] = []
    for r in rows:
        more = r[4].split()
        words += more[OVERLAP_WORDS:] if words[-OVERLAP_WORDS:] == more[:OVERLAP_WORDS] else more
    return here[1], place, here[3], " ".join(words), bool(here[5]), {r[0] for r in rows}


def counts() -> dict:
    """{files, passages, by_meaning (0..1), scans (pages still to be read), unreadable: [(path, why)]}"""
    if not DB_FILE.exists():
        return {"files": 0, "passages": 0, "by_meaning": 0.0, "scans": 0, "unreadable": []}
    eng = _engine()
    with closing(_db()) as c:
        n = c.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
        v = c.execute("SELECT COUNT(*) FROM vectors WHERE engine=?", (eng.name,)).fetchone()[0] if eng else 0
        return {"files": c.execute("SELECT COUNT(*) FROM files WHERE passages>0").fetchone()[0], "passages": n,
                "by_meaning": v / n if n else 0.0,
                "scans": c.execute("SELECT COUNT(*) FROM scans").fetchone()[0],
                "unreadable": [r for r in c.execute("SELECT path, error FROM files WHERE error NOT IN "
                                                    "('','private',?) ORDER BY path", (WAITING,)) if not _just_a_photo(*r)]}


def names() -> list[tuple[str, str]]:
    """[(path, why it can't be searched or '')]"""
    if not DB_FILE.exists():
        return []
    with closing(_db()) as c:
        return [r for r in c.execute("SELECT path, error FROM files WHERE error<>'private' ORDER BY path")
                if not _just_a_photo(*r)]


def waiting(named: str) -> bool:
    """Whether a file called so still has scanned pages to be read."""
    want = _terms(named)
    if not want or not DB_FILE.exists():
        return False
    with closing(_db()) as c:
        return any(_named(p, want) for (p,) in c.execute("SELECT DISTINCT f.path FROM scans s JOIN files f ON f.id=s.file"))


def _just_a_photo(path: str, why: str) -> bool:
    return why == NO_WORDS and os.path.splitext(path)[1].lower() in IMAGE_EXT
