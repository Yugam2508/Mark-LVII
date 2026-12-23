"""
Reading a paper together:  python -m plugins._tests_read_paper

A two-column PDF made here, read by the real reader; only the model and the network are made up.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp(prefix="read_paper_")).resolve()
store.folder = lambda: TMP

from core import gemini, private_talk                                       # noqa: E402
from memory import memory_manager                                           # noqa: E402
from plugins import _paper_notes as notes, _paper_reader as reader          # noqa: E402
from plugins import knowledge_base, paper_finder as pf, read_paper as rp, reading_list as rl      # noqa: E402

pf.papers_root = lambda: (TMP / "Papers").mkdir(exist_ok=True) or (TMP / "Papers")
rl._tasks = lambda: None
rl._md_path = lambda: TMP / "JARVIS Reading List.md"
FACTS: list = []
memory_manager.save_fact = lambda cat, key, value, source="": FACTS.append(value)
pf._cite = lambda p, tag: ""
opened: list = []
knowledge_base._open = lambda hit: opened.append(hit.page)

FILLER = ("The sphere is held by a focused beam in vacuum and its motion is read out from the scattered light. "
          "Every run was repeated ten times and the scatter between runs is smaller than the error bars shown. ")
PAPER = [("Abstract", "We cool a glass sphere close to its ground state with feedback alone and reach 0.56 quanta. " + FILLER),
         ("1 Introduction", "Quantum mechanics has not been tested with heavy objects. " + FILLER * 5),
         ("2 Methods", "The laser has a wavelength of 1064 nm. " + FILLER * 3 + "=F = m a + g v (1)=where g is the friction and v the speed. "
          + FILLER * 3 + "=n = k T / h f (2)=The occupation n falls as the feedback gain grows. " + FILLER * 2),
         ("3 Results", "The mean occupation is 0.56 quanta, reached at a pressure of 3e-9 mbar. " + FILLER * 7),
         ("4 Conclusion", "What stops us going lower is the delay of the loop. As shown by Eq. (2) the gain matters. " + FILLER * 3),
         ("Acknowledgments", "We thank the workshop for its patience over many years. " + FILLER),
         ("References", "[1] A. Author, Phys. Rev. Lett. 1, 23 (2020). [2] C. Other, Science 367, 892 (2020). " * 3)]


def make_pdf(path: Path, paper=PAPER, columns=2) -> Path:
    """A PDF written by hand, so that the test needs no library: bold headings, a header on each page, columns."""
    width = 235 if columns == 2 else 480
    chars = width // 5
    pages: list[list[str]] = []
    state = {"col": columns, "y": 0}

    def put(text: str, font: str, size: int, dx=0.0) -> None:
        if state["y"] < 80:
            state["col"] += 1
            state["y"] = 700
            if state["col"] >= columns:
                state["col"] = 0
                pages.append([f"BT /F1 8 Tf 60 775 Td (Journal of Tests, vol. 7, page {len(pages) + 1}) Tj ET",
                              f"BT /F1 8 Tf 300 30 Td ({len(pages) + 1}) Tj ET"])
                if len(pages) == 1:
                    pages[-1].append("BT /F2 16 Tf 60 740 Td (Cooling a glass sphere with feedback) Tj ET")
                    pages[-1].append("BT /F1 10 Tf 60 722 Td (A. Author and B. Writer) Tj ET")
        x = 60 + state["col"] * 255 + dx
        safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        pages[-1].append(f"BT /{font} {size} Tf {x} {state['y']} Td ({safe}) Tj ET")
        state["y"] -= 12

    for title, text in paper:
        state["y"] -= 8
        if title:
            put(title, "F2", 12)
        for n, piece in enumerate(text.split("=", 2) if text.count("=") == 0 else _formulas(text)):
            if piece.startswith("\0"):
                state["y"] -= 6
                put(piece[1:], "F1", 10, 40)
                state["y"] -= 6
                continue
            line = ""
            for w in piece.split():
                if len(line) + len(w) >= chars:
                    put(line, "F1", 10)
                    line = ""
                line = f"{line} {w}".strip()
            if line:
                put(line, "F1", 10)
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"]
    kids = []
    for page in pages:
        stream = "\n".join(page)
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 800] /Contents {len(objects)} 0 R "
                       "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, at = "%PDF-1.4\n", []
    for i, o in enumerate(objects, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{a:010d} 00000 n \n" for a in at)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out.encode("latin-1"))
    return path


def _formulas(text: str) -> list[str]:
    """'text =F = m a (1)= text' -> the formula on a line of its own."""
    import re
    return [("\0" + m[1]) if (m := re.fullmatch(r"=(.+\(\d\))=", x)) else x for x in re.split(r"(=[A-Za-z] = .+?\(\d\)=)", text)]


class Player:
    current_file = None

    def __init__(self):
        self.shown, self.images = [], []

    def show_content(self, title, text):
        self.shown.append((title, text))

    def show_image(self, path, title=""):
        self.images.append((Path(path).read_bytes()[:4], title))


PDF = make_pdf(TMP / "Papers" / "Library" / "Author 2026 Cooling.pdf")
PAPER_REC = {"title": "Cooling a glass sphere with feedback", "arxiv": "2612.00007", "authors": ["A. Author"], "year": 2026,
             "url": "https://arxiv.org/abs/2612.00007"}


def fresh(pdf=True) -> Player:
    store.save(pf.FILE, json.loads(json.dumps(pf.EMPTY)))
    rl._md_path().unlink(missing_ok=True)
    for f in (TMP / "Papers").rglob("* — note.md"):
        f.unlink()
    rp._now.update(paper=None, rec={}, at=0, private=False)
    FACTS.clear()
    gemini.as_json = lambda *a, **k: None
    pf.sch.fetch_pdf = lambda url: (_ for _ in ()).throw(RuntimeError("offline"))
    notes.save(PAPER_REC)
    if pdf:
        notes.remember(PAPER_REC, pdf_path=str(PDF))
    return Player()


def say(player, action, **p) -> str:
    return rp.run({"action": action, **p}, player)


def test_the_paper_is_taken_apart():
    p = reader.read(PDF)
    assert [s.title for s in p.sections] == ["Abstract", "1 Introduction", "2 Methods", "3 Results", "4 Conclusion", "Acknowledgments",
                                             "References"], [s.title for s in p.sections]
    assert not any("Journal of Tests" in x.text for x in p.lines)
    assert [s.title for s in p.parts if s.number == 1] == ["Abstract", "1 Introduction", "2 Methods", "3 Results", "4 Conclusion"]
    assert list(p.equations) == ["1", "2"], p.equations              # and not "Eq. (2)" in the conclusion
    assert all(len(s.text) <= reader.PART_CHARS * 1.5 for s in p.parts)
    assert reader.picture(p, "1")[:4] == b"\x89PNG"
    everything = " ".join(s.text for s in p.parts)
    assert "1064 nm" in everything and "workshop" not in everything


def test_pages_are_real():
    p = reader.read(PDF)
    import pypdfium2
    doc = pypdfium2.PdfDocument(str(PDF))
    text = [doc[i].get_textpage().get_text_bounded() for i in range(len(doc))]
    for words in ("1064 nm", "3e-9 mbar"):
        [(page, _s, passage), *_] = [h for h in reader.search(p, words)[0] if words in h[2]]
        assert words in passage and words in text[page - 1], (words, page)
    assert reader.page_of(p, "What stops us going lower is the delay") and not reader.page_of(p, "We used a cavity of high finesse")


def test_going_through_it():
    pl = fresh()
    rl._remember_shown(rl.items())
    r = say(pl, "open", paper="1")
    assert "status=done" in r and "Abstract" in r and "0.56 quanta" in r and "<<<UNTRUSTED source=paper>>>" in r, r
    assert "READING TOGETHER" in pl.shown[-1][0] and "2 Methods" in pl.shown[-1][1]
    assert "Introduction" in say(pl, "next")
    assert "Abstract" in say(pl, "back") and "status=failed" in say(pl, "back")
    r = say(pl, "goto", section="the methods")
    assert "1064 nm" in r and 'equations_here' in r, r
    assert "3e-9" in say(pl, "goto", section="section 3") and "status=failed" in say(pl, "goto", section="the zebra part")
    while "read_paper_end" not in (r := say(pl, "next")):
        assert "status=done" in r
    assert "workshop" not in r
    say(pl, "page")
    say(pl, "page", section="page 1")
    assert opened[-1] == 1 and opened[-2] > 1


def test_words_of_a_title_and_carrying_on():
    pl = fresh()
    assert "status=done" in say(pl, "open", paper="glass sphere")
    say(pl, "goto", section="results")
    say(pl, "stop")
    rp._now.update(paper=None, rec={}, at=0)                # another day
    r = say(pl, "resume")
    assert "3e-9" in r, r
    say(pl, "stop")
    r = say(pl, "open", paper="it")
    assert "carrying_on_from" in r and "3e-9" in r, r
    assert "Abstract" in say(pl, "open", paper="it", from_start=True)


def test_the_pdf_of_the_other_pc():
    pl = fresh()
    notes.remember(PAPER_REC, pdf_path="C:\\Users\\other\\OneDrive\\Papers\\Library\\" + PDF.name)
    assert "status=done" in say(pl, "open", paper="it")


def test_no_paper_no_pdf_no_text():
    pl = fresh(pdf=False)
    assert "status=needs_input" in say(Player(), "next") or "Which one" in say(pl, "next")
    r = say(pl, "open", paper="it")
    assert "status=failed" in r and "no free PDF" in r, r
    scan = make_pdf(TMP / "scan.pdf", [("", "x")])
    assert "scan" in say(pl, "open", paper=str(scan))
    (TMP / "not.pdf").write_text("hello")
    assert "status=failed" in say(pl, "open", paper=str(TMP / "not.pdf"))


def test_questions():
    pl = fresh()
    say(pl, "open", paper="it")
    r = say(pl, "ask", question="What wavelength does the laser have?")
    assert "1064 nm" in r and "[page " in r, r
    asked: list = []

    def whole(contents, **k):
        asked.append(contents)
        return {"answer": "The delay.", "quotes": [{"quote": "What stops us going lower is the delay of the loop."},
                                                   {"quote": "A cavity of high finesse was used throughout."}]}
    gemini.as_json = whole
    r = say(pl, "ask", question="Which bottleneck prevents colder temperatures?")
    assert asked and "[page 1]" in asked[0] and "delay of the loop" in r and "finesse" not in r, r
    gemini.as_json = lambda *a, **k: {"answer": "not in the paper", "quotes": []}
    r = say(pl, "ask", question="Who won the football?")
    assert "found=false" in r and "UNTRUSTED" not in r, r
    gemini.as_json = lambda *a, **k: None
    assert "status=failed" in say(pl, "ask", question="Who won the football?")


def test_equations():
    pl = fresh()
    say(pl, "open", paper="it")
    seen: list = []

    def look(contents, **k):
        seen.append(contents)
        return {"found": True, "reads": "Force is mass times acceleration plus friction.", "why": "It drives the sphere.", "check": "Newtons.",
                "terms": [{"symbol": "m", "meaning": "the mass", "said_in_paper": False},
                          {"symbol": "g", "meaning": "the friction", "said_in_paper": True}]}
    gemini.as_json = look
    r = say(pl, "equation", number="equation 1")
    assert "g: the friction\n" in r and "m: the mass  (usual meaning" in r, r
    assert pl.images == [(b"\x89PNG", "Equation 1")] and "g is the friction" in seen[0][1], seen
    assert "numbered_equations" in say(pl, "equation", number="9") and len(seen) == 1
    say(pl, "goto", section="methods")
    assert "1, 2" in say(pl, "equation") or "equation=" in say(pl, "equation")
    gemini.as_json = lambda *a, **k: None
    r = say(pl, "equation", number="2")
    assert "no model could look at it" in r and "occupation n falls" in r, r


def test_points_to_keep():
    pl = fresh()
    say(pl, "open", paper="it")
    say(pl, "goto", section="conclusion")
    assert "status=done" in say(pl, "keep", point="The delay sets the limit", their_words=True)
    assert any("The delay sets the limit" in f for f in FACTS)
    FACTS.clear()
    say(pl, "keep", point="They reach 0.56 quanta", section="page 1")
    assert not FACTS                                        # Jarvis's words are no fact about the user
    [note] = (TMP / "Papers").rglob("* — note.md")
    text = note.read_text(encoding="utf-8")
    assert "The delay sets the limit (4 Conclusion, p. " in text and "They reach 0.56 quanta (p. 1; Jarvis's wording)" in text, text
    notes.put_summary(PAPER_REC, "### In one sentence\nCold.", full=True)
    text = note.read_text(encoding="utf-8")
    assert "Cold." in text and "The delay sets the limit" in text and "They reach 0.56" in text


def test_a_draft_of_ones_own_is_private():
    pl = fresh()
    store.save(pf.FILE, json.loads(json.dumps(pf.EMPTY)))
    draft = make_pdf(TMP / "draft.pdf")
    pl.current_file = str(draft)
    r = say(pl, "open")
    assert "source=documents" in r and "Cooling a glass sphere" in r, r
    private_talk._until = 0.0
    private_talk.note(r)
    assert private_talk._until > 0


def test_one_column_without_headings():
    letter = make_pdf(TMP / "letter.pdf", [("", (PAPER[0][1] + PAPER[2][1] + PAPER[3][1]))], columns=1)
    p = reader.read(letter)
    assert p.parts[0].title in ("Opening", "The paper") and "1064 nm" in " ".join(x.text for x in p.parts), p.parts


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except Exception as e:
                failed += 1
                print(f"FAIL  {name}: {type(e).__name__}: {str(e)[:700]}")
    print("all passed" if not failed else f"{failed} failed")
    sys.exit(bool(failed))
