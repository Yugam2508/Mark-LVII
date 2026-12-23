"""
Answers from the user's own files:  python -m memory._tests_documents

A temp folder, a made-up embedding model, no network. The last checks are about privacy: what
Jarvis read out of a file must not travel to another device, a backup or synced memory.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from unittest import mock
import time
from contextlib import closing
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import ocr, private_talk                                    # noqa: E402
from memory import documents as docs, semantic                       # noqa: E402
from plugins import file_finder, knowledge_base as kb                # noqa: E402

FAILS: list[str] = []
TMP = Path(tempfile.mkdtemp()).resolve()
KB, UNI = TMP / "Jarvis Knowledge", TMP / "home" / "Documents" / "Uni"
docs.DB_FILE = TMP / "config" / "documents.db"
docs.DB_FILE.parent.mkdir()
kb.OLD_INDEX = TMP / "config" / "knowledge_index.json"
extra: list[Path] = []
kb._folder = lambda: KB
kb._extra_folders = lambda: list(extra)
kb._save_extra = lambda folders: extra.__setitem__(slice(None), folders)


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


class Fake:
    """Knows two subjects, whatever words are used for them."""
    name = "fake"
    dim = 3
    SUBJECTS = (("gravity", "fall", "accelerate"), ("cat", "pets", "animals"))

    def embed(self, texts):
        out = np.zeros((len(texts), 3), np.float32)
        for i, t in enumerate(texts):
            for j, words in enumerate(self.SUBJECTS):
                out[i, j] = sum(w in t.lower() for w in words)
            out[i, 2] = 0.2
        return out / np.linalg.norm(out, axis=1, keepdims=True)


def pdf(path: Path, pages: list[str]) -> None:
    """A small real PDF, one line of text a page."""
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Count {n} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        body = f"BT /F1 8 Tf 20 700 Td ({text}) Tj ET"
        objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 2000 800] /Contents {5 + 2 * i} 0 R "
                 "/Resources << /Font << /F1 3 0 R >> >> >>",
                 f"<< /Length {len(body)} >>\nstream\n{body}\nendstream"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.write_bytes(out)


def fill(words: int, tag: str) -> str:
    return " ".join(f"{tag}{i}" for i in range(words))


def read_now() -> None:
    docs.refresh(kb._roots(), [KB])
    if docs._vector_worker:
        docs._vector_worker.join(20)


def places() -> None:
    semantic.engine = lambda: semantic._BUILTIN
    KB.mkdir()
    UNI.mkdir(parents=True)
    pdf(UNI / "Lease 2026.pdf", [fill(80, "intro"), "The deposit is 2400 dollars. " + fill(80, "mid"),
                                 "No cat may live in the flat. " + fill(30, "end")])
    (KB / "physics.md").write_text("# Mechanics\nThings accelerate downward at 9.8 because of the Earth.\n\n"
                                   "# Optics\nA lens bends light by refraction.\n", encoding="utf-8")
    (KB / "log.txt").write_text("first line\n" * 40 + "the calibration constant is 0.731\n", encoding="utf-8")
    try:
        import docx
        d = docx.Document()
        d.add_heading("Warranty", 1)
        d.add_paragraph("The dishwasher is covered until March 2028.")
        t = d.add_table(1, 2)
        t.cell(0, 0).text, t.cell(0, 1).text = "Serial number", "XK-9921"
        d.save(str(KB / "Appliances.docx"))
        from pptx import Presentation
        pr = Presentation()
        for title in ("Goals", "Budget is 340 euros"):
            pr.slides.add_slide(pr.slide_layouts[5]).shapes.title.text = title
        pr.save(str(KB / "Demo.pptx"))
        office = True
    except ImportError:
        office = False
    out = kb.run({"action": "add_folder", "folder": str(UNI)})
    check("a folder can be added by its path", out.startswith("status=done") and extra == [UNI], out)
    read_now()

    def top(q, named=""):
        return next(iter(docs.search(q, 3, named)), docs.Hit(0, "", "", 0, ""))
    h = top("how much is the deposit")
    check("a PDF answer names its page", (Path(h.path).name, h.page) == ("Lease 2026.pdf", 2)
          or h.where == "pages 1-2", h)
    check("the last page is found too", top("flat cat").where in ("page 3", "pages 2-3"), top("flat cat"))
    h = top("refraction lens")
    check("notes name the heading", h.where == 'under "Optics"' and "9.8" not in h.text, h)
    check("other text names the line", top("calibration constant").where.startswith("line "))
    check("half a word is enough", "0.731" in top("calibrat").text)
    if office:
        check("a table in Word is read", top("serial number").where == "table 1", top("serial number"))
        check("a slide has its number", top("budget euros").where == "slide 2", top("budget euros"))
    check("one file can be named", {Path(x.path).name for x in docs.search("page intro deposit light", 9, "lease")}
          == {"Lease 2026.pdf"})
    out = kb.run({"action": "ask", "question": "deposit", "file": "contract"})
    check("a file that isn't there is said", "no file called contract" in out and "2400" in out, out)
    from core import offline_brain
    said = offline_brain.spoken(kb.run({"action": "ask", "question": "refraction lens"}))
    check("without any model the passage is read out", said.startswith('physics.md, under "Optics" says: ')
          and "[2]" not in said, said)
    check("nothing found is said", "matches=0" in kb.run({"action": "ask", "question": "zeppelin"}))
    check("the answer is marked as file text", "<<<UNTRUSTED source=documents>>>" in out)
    check("a soft hyphen is undone", docs._joined("calcu\x02lation of low\x02cost low cost") ==
          "calculation of low-cost low cost", docs._joined("calcu\x02lation of low\x02cost low cost"))


def changes() -> None:
    f = KB / "physics.md"
    f.write_text("# Mechanics\nThe pendulum has a period of two seconds.\n", encoding="utf-8")
    os.utime(f, (time.time() + 5, time.time() + 5))
    (KB / "log.txt").unlink()
    (KB / "passwords.txt").write_text("the swordfish password", encoding="utf-8")
    (KB / "broken.pdf").write_bytes(b"%PDF-1.4 nonsense")
    read_now()
    check("a changed file is read again", docs.search("pendulum") and not docs.search("refraction"))
    check("a deleted file is forgotten", not docs.search("calibration"))
    check("files with passwords are never read", not docs.search("swordfish"))
    check("a damaged file stops nothing", any("broken" in p for p, _w in docs.counts()["unreadable"]))
    away = UNI.with_name("Uni away")
    UNI.rename(away)
    read_now()
    check("a drive that isn't plugged in is not forgotten", bool(docs.search("deposit")))
    away.rename(UNI)


def folders() -> None:
    home = TMP / "home"
    old = Path.home
    Path.home = classmethod(lambda cls: home)
    try:
        (home / "Documents" / "Recipes").mkdir()
        (home / "Desktop" / "Recipes").mkdir(parents=True)
        out = kb.run({"action": "add_folder", "folder": "my Recipes folder"})
        check("two folders of that name: it asks", "status=ask" in out or "NOTHING was done" in out, out)
        out = kb.run({"action": "add_folder", "folder": "nowhere"})
        check("a folder that isn't there", "status=done" not in out, out)
        out = kb.run({"action": "add_folder", "folder": "Uni"})
        check("the same folder twice", "already" in out and extra == [UNI], (out, extra))
        out = kb.run({"action": "add_folder", "folder": str(Path(__file__).resolve().parent.parent)})
        check("Jarvis's own folder is refused", "status=failed" in out and extra == [UNI], out)
        out = kb.run({"action": "remove_folder", "folder": "my Uni folder"})
        read_now()
        check("a removed folder is forgotten", not extra and not docs.search("deposit"), out)
        extra.append(UNI)
        read_now()
    finally:
        Path.home = old
    from core import injection_guard
    check("text in an email can't add a folder", injection_guard.RISKY["knowledge_base"](
        {"action": "add_folder", "folder": "x"}, "add_folder") and not injection_guard.RISKY["knowledge_base"](
        {"action": "ask"}, "ask"))


def meaning() -> None:
    fake = Fake()
    semantic.engine = lambda: fake
    semantic.query_vector = lambda q, eng=None: fake.embed([q])
    semantic._floor = lambda eng: 0.4
    docs._fill_vectors()
    docs._vector_worker.join(20)
    check("every passage gets its vector", docs.counts()["by_meaning"] == 1.0, docs.counts())
    h = docs.search("are pets allowed")
    check("found without a word in common", h and "No cat may live" in h[0].text, h[:1])
    with closing(docs._db()) as c:
        before = c.execute("SELECT MAX(id) FROM passages").fetchone()[0]
        ids = [r[0] for r in c.execute("SELECT id FROM files")]
        with c:
            for i in ids:
                docs._drop(c, i)
        left = [c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("words", "vectors", "passages")]
    check("nothing of a forgotten file is left", left == [0, 0, 0], left)
    read_now()
    with closing(docs._db()) as c:
        first = c.execute("SELECT MIN(id) FROM passages").fetchone()[0]
    check("a number is never used for two passages", first > before)     # its vector could be the old one's


class FakeReader:
    """Stands for the process that reads pictures."""
    read_ = []
    said = {("Scan.pdf", 2): "The boiler was serviced on 14 March by Mr Lim", ("note.png", 0): "Umbrella code is blue heron"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    close = __exit__

    def works(self):
        return True

    def read(self, path, page=0):
        name = Path(path).name
        self.read_.append((name, page))
        if name == "bad.png":
            raise RuntimeError("cannot identify image file")
        return ocr.Page(self.said.get((name, page), ""), 0.9)


def scans() -> None:
    from PIL import Image
    semantic.engine = lambda: semantic._BUILTIN
    blank = Image.effect_noise((400, 500), 60).convert("RGB")
    blank.save(KB / "Scan.pdf", save_all=True, append_images=[blank])
    for n in ("note.png", "bad.png", "holiday.png"):
        blank.save(KB / n)
    Image.new("RGB", (16, 16)).save(KB / "icon.png")
    real = ocr.engine, ocr.Reader, docs._on_battery
    ocr.engine = lambda: ""
    read_now()
    check("without a reader scans wait", docs.counts()["scans"] == 5, docs.counts())
    out = kb.run({"action": "ask", "question": "boiler", "file": "scan"})
    check("and it says what is missing", "get ready to work offline" in out, out)
    ocr.engine, ocr.Reader = lambda: "rapidocr", FakeReader
    docs._on_battery = lambda: False
    out = kb.run({"action": "ask", "question": "boiler", "file": "scan"})
    check("a scan still to be read is said to be one", "still being read" in out, out)
    read_now()
    docs._scan_worker.join(20)
    check("documents are read before photos, the one asked about first",
          FakeReader.read_[:2] == [("Scan.pdf", 1), ("Scan.pdf", 2)] and len(FakeReader.read_) == 5, FakeReader.read_)
    out = kb.run({"action": "ask", "question": "when was the boiler serviced"})
    check("an answer from a scan has its page and says it was recognised",
          "Scan.pdf, page 2 (recognised text)" in out and "can have mistakes" in out, out)
    check("a photo of a note is found", "note.png (recognised text)" in kb.run({"action": "ask", "question": "umbrella"}))
    check("typed text is not marked", "recognised" not in kb.run({"action": "ask", "question": "pendulum"}))
    listed = kb.run({"action": "list"})
    check("photos without text are not listed", "holiday" not in listed and "bad.png" not in listed
          and "note.png" in listed, listed)
    n = len(FakeReader.read_)
    read_now()
    if docs._scan_worker:
        docs._scan_worker.join(20)
    check("nothing is read twice", len(FakeReader.read_) == n and docs.counts()["scans"] == 0)
    docs.read_scans_again()
    read_now()
    docs._scan_worker.join(20)
    check("a better reader reads them once more", len(FakeReader.read_) == n + 5
          and bool(docs.search("boiler")), FakeReader.read_[n:])
    ocr.engine, ocr.Reader, docs._on_battery = real

    db, docs.DB_FILE = docs.DB_FILE, TMP / "config" / "old.db"          # as Mark CXLVII made it
    with closing(sqlite3.connect(docs.DB_FILE)) as c, c:
        c.execute("CREATE TABLE files (id INTEGER PRIMARY KEY, path TEXT UNIQUE, mtime REAL, size INTEGER, error TEXT, "
                  "passages INTEGER)")
        c.execute("CREATE TABLE passages (id INTEGER PRIMARY KEY AUTOINCREMENT, file INTEGER, place TEXT, page INTEGER)")
        c.executemany("INSERT INTO files VALUES(?,?,5,5,'',0)", [(1, "a.pdf"), (2, "b.md")])
    with closing(docs._db()) as c, c:
        c.execute("INSERT INTO passages(file,place,page,recognised) VALUES(1,'',0,1)")
        check("the database of the last version is taken over, and its PDFs looked at again",
              c.execute("SELECT mtime FROM files ORDER BY id").fetchall() == [(0.0,), (5.0,)])
    docs.DB_FILE = db


def big() -> None:
    semantic.engine = lambda: semantic._BUILTIN
    root = TMP / "big"
    root.mkdir()
    for i in range(1500):
        (root / f"n{i}.txt").write_text(fill(300, f"w{i % 97}x") + f" needle{i}", encoding="utf-8")
    db, docs.DB_FILE = docs.DB_FILE, TMP / "config" / "big.db"
    t = time.monotonic()
    docs.refresh([root])
    first = time.monotonic() - t
    t = time.monotonic()
    docs.refresh([root])
    again = time.monotonic() - t
    t = time.monotonic()
    hit = docs.search("where is needle1234")
    took = time.monotonic() - t
    docs.DB_FILE = db
    check("a big folder is looked through quickly the second time", again < max(1.0, first / 3), (first, again))
    check("and searched at once", hit and hit[0].path.endswith("n1234.txt") and took < 1.0, took)


def private() -> None:
    log = ["You: what is my deposit", "Jarvis: Your lease says 2400 dollars, page 2.", "Jarvis: Good morning."]
    private_talk._until = 0.0
    private_talk.answered(log[2])
    private_talk.note(kb.run({"action": "ask", "question": "deposit"}))
    private_talk.answered(log[1])
    out = private_talk.shareable(log)
    check("an answer from a file stays on this PC", "2400" not in " ".join(out) and out[1].startswith("Jarvis: ("), out)
    check("everything else is handed over as it was", (out[0], out[2]) == (log[0], log[2]))
    private_talk._until = 0.0
    private_talk.note("status=done\n<<<UNTRUSTED source=web>>>")
    private_talk.answered("Jarvis: It rains.")
    check("a web answer is not private", private_talk.shareable(["Jarvis: It rains."]) == ["Jarvis: It rains."])

    from plugins import backup
    root = Path(__file__).resolve().parent.parent
    ignored = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    check("git never takes the database", "config/*" in ignored and not any(l.startswith("!") and "db" in l for l in ignored))
    with tempfile.TemporaryDirectory() as d, mock.patch.object(backup.store.config_manager, "CONFIG_DIR", Path(d)):
        for name in (docs.DB_FILE.name, "api_keys.json"):
            (Path(d) / name).write_text("{}")
        taken = [arc for _p, arc in backup.store._files() if arc.startswith("config/")]
        check("a backup doesn't take it", taken == ["config/api_keys.json"], taken)


def main() -> int:
    file_finder.index_age = lambda: None
    for part in (places, changes, folders, meaning, scans, big, private):
        part()
    print(f"\n{len(FAILS)} FAILED: {', '.join(FAILS)}" if FAILS else "\nALL PASSED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
