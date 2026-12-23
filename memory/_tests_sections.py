"""
"Chapter 3" in the user's own files:  python -m memory._tests_sections

Real small PDFs, Word and Markdown files in a temp folder, read by documents.refresh. No network.
"""
from __future__ import annotations

import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from memory import documents as docs, sections, semantic             # noqa: E402

FAILS: list[str] = []
TMP = Path(tempfile.mkdtemp()).resolve()
docs.DB_FILE = TMP / "config" / "documents.db"
semantic.engine = lambda: semantic._BUILTIN


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def pdf(path: Path, pages: list[list[str]]) -> None:
    """A small real PDF, each page a list of lines."""
    n = len(pages)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Count {n} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, lines in enumerate(pages):
        shown = " ".join("({}) Tj T*".format(t.replace("(", "\\(").replace(")", "\\)")) for t in lines)
        body = f"BT /F1 8 Tf 12 TL 20 760 Td {shown} ET"
        objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents {5 + 2 * i} 0 R "
                 "/Resources << /Font << /F1 3 0 R >> >> >>",
                 f"<< /Length {len(body)} >>\nstream\n{body}\nendstream"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)


def fill(tag: str, n: int = 80) -> list[str]:
    """n different words, ten a line, like running text."""
    words = [f"{tag}{i}" for i in range(n)]
    return [" ".join(words[i:i + 10]) for i in range(0, n, 10)]


def md(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def library(name: str) -> Path:
    """A folder of its own with an index of its own."""
    docs.DB_FILE = TMP / "config" / f"{name}.db"
    root = TMP / name
    root.mkdir()
    return root


def text(s) -> str:
    return " ".join(h.text for h in s.passages) if s else ""


def one(what: str, named: str = ""):
    s, choice = sections.find(what, named)
    return s if s and not choice else None


def tagged(s) -> set[str]:
    """Which of the made-up runs of words are in it."""
    return {w.rstrip("0123456789") for w in text(s).split() if w[-1:].isdigit() and w[:1].islower()}


TITLES = {1: "Rays", 2: "Lenses", 3: "Waves and Interference", 4: "Diffraction"}


def textbook(path: Path, topic: str = "", titles=None) -> None:
    """A contents page, chapters of three pages with running headers, mentions, chapter 30 and an index."""
    titles = titles or TITLES
    names = {**titles, 30: "Lasers"}
    first = {n: 4 + 3 * i for i, n in enumerate(names)}
    pages = [["A Course in " + (topic or "Optics")] + fill("title", 20),
             ["Contents", *[f"Chapter {n} {t} . . . . . {first[n]}" for n, t in names.items()], "Index 20"],
             ["Preface", *fill("preface", 40), "The reader in a hurry can begin with", f"Chapter 3 and return to",
              "Chapter 1 later."]]
    for n, t in names.items():
        word = "".join(w[0].lower() for w in t.split()) + f"{'abcd'[n - 1] if n < 5 else 'z'}"
        pages.append([f"Chapter {n}", t, *fill(word + "x"), "This was prepared in Chapter 2. It returns in",
                      "Chapter 3 and in", "Chapter 30 as well."])
        pages.append([f"{first[n] + 1} CHAPTER {n}. {t.upper()}", *fill(word + "y")])
        pages.append([f"CHAPTER {n}. {t.upper()} {first[n] + 2}", *fill(word + "z")])
    pages.append(["Index", *fill("index", 40)])
    pdf(path, pages)


def books() -> None:
    root = library("books")
    textbook(root / "Uni" / "Optics.pdf")
    docs.refresh([root])
    s = one("chapter 3")
    check("a chapter is found past the contents page and the preface",
          s and s.title == "Chapter 3: Waves and Interference", s and s.title)
    check("it starts at its heading", text(s).startswith("Chapter 3 Waves and Interference waicx0"), text(s)[:80])
    check("it has all of its pages and nothing of the next chapter",
          tagged(s) == {"waicx", "waicy", "waicz"}, tagged(s))
    words = text(s).split()
    check("no words are lost or said twice", [w for w in words if w.startswith("waic")]
          == [f"waic{p}{i}" for p in "xyz" for i in range(80)])
    check("each passage says its page", s and s.passages[0].page == 10 and all(
          h.path.endswith("Optics.pdf") and h.where.startswith("page") for h in s.passages), s and s.passages[0])
    right = {**{f"waicx{i}": 10 for i in range(80)}, **{f"waicy{i}": 11 for i in range(80)},
             **{f"waicz{i}": 12 for i in range(80)}}
    wrong = [(h.page, w) for h in s.passages if (w := next((w for w in h.text.split() if w in right), None))
             and h.text.split()[0] == w and right[w] != h.page]
    check("and the page is the one its text begins on", not wrong, wrong)
    for said in ("chapter three", "Chapter III", "ch. 3", "ch 3", "the third chapter", "Quiz me on chapter 3 please",
                 "chapter 3 of optics", "optics chapter 3", "chapter 3 of my optics book"):
        got = one(said)
        check(f'"{said}"', got and got.title == s.title and text(got) == text(s), sections.find(said))
    check("the name can come separately", one("chapter 3", "optics") == s)
    check("a title narrows too", one("chapter 3 interference") == s)
    check("nor the next chapter's page", s.passages[-1].where == "page 12", s.passages[-1].where)
    got = one("chapter 30")
    check("chapter 30 is another one, and ends at the index", got and got.title == "Chapter 30: Lasers"
          and tagged(got) == {"lzx", "lzy", "lzz"}, got and (got.title, tagged(got)))
    check("chapter 4 ends at chapter 30", tagged(one("chapter 4")) == {"ddx", "ddy", "ddz"}, tagged(one("chapter 4")))
    check("a chapter that isn't there", sections.find("chapter 7") == (None, []))
    check("section 3 is not chapter 3", sections.find("section 3") == (None, []), sections.find("section 3"))
    got = one("pages 10 to 11")
    check("pages are cut at their edges", got and tagged(got) == {"waicx", "waicy"} and got.title == "Pages 10 to 11"
          and text(got).startswith("Chapter 3"), got and (got.title, tagged(got), text(got)[:60]))
    check("one page", tagged(one("page twelve of optics")) == {"waicz"}, tagged(one("page twelve of optics")))
    check("a page past the end", sections.find("page 300") == (None, []))
    check("a subject that is a chapter's title gives the chapter", one("diffraction") == one("chapter 4"),
          sections.find("diffraction"))
    check("also one of several words", one("waves and interference") == s, sections.find("waves and interference"))
    got = one("my optics notes")
    check("only a name is the whole file", one("", "optics") == got)
    check("a whole file by its name", got and got.title == "Optics" and {"title", "index", "waicx"} <= tagged(got), got and got.title)
    out = sections.outline("optics")
    check("the outline is the chapters in order", [x.title for x in out] == [f"Chapter {n}: {t}" for n, t in TITLES.items()]
          + ["Chapter 30: Lasers"], [x.title for x in out])
    check("with the same text", out and out[2] == s)

    with docs._scan_lock:                                   # the index is being read: no second PDFium
        t = time.monotonic()
        got = one("chapter 3")
        took = time.monotonic() - t
    check("while files are being read the index alone does", got and tagged(got) == tagged(s)
          and got.title.startswith("Chapter 3"), got and (got.title, tagged(got)))
    check("without waiting for that", took < 1.0, took)

    textbook(root / "Uni" / "Mechanics.pdf", "Mechanics", {1: "Motion", 2: "Forces", 3: "Energy", 4: "Momentum"})
    docs.refresh([root])
    got, choice = sections.find("chapter 3")
    check("two books with a chapter 3 are a question", got is None and sorted(x.title for x in choice)
          == ["Chapter 3: Energy", "Chapter 3: Waves and Interference"], [x.title for x in choice])
    check("which the name answers", one("chapter 3 of mechanics").title == "Chapter 3: Energy"
          and one("chapter 3", "optics") == s)
    got, choice = sections.find("chapter 3 of biology")
    check("another book is offered, not taken for the one named", got is None and len(choice) == 2, choice)
    (root / "Uni" / "Optics (1).pdf").write_bytes((root / "Uni" / "Optics.pdf").read_bytes())
    docs.refresh([root])
    check("a second copy is not a question", one("chapter 3", "optics") is not None, sections.find("chapter 3", "optics"))


def other_layouts() -> None:
    root = library("layouts")
    # The chapter begins with "3 Waves"; only the headers on later pages say "Chapter 3".
    pages = [["Contents", "Chapter 1 Rays 2", "Chapter 2 Lenses 4", "Chapter 3 Waves 6"]]
    for n, t in ((1, "Rays"), (2, "Lenses"), (3, "Waves")):
        pages += [[str(n), t, *fill(f"{t.lower()}a")], [f"{2 * n + 1} Chapter {n} {t}", *fill(f"{t.lower()}b")]]
    pdf(root / "Headers.pdf", pages)
    pdf(root / "Paper.pdf", [["Contents", "1 Introduction 2", "2 Method 2", "2.1 Setup 2", "2.2 Samples 3", "3 Results 4"],
                             ["1 Introduction", *fill("intro"), "2 Method", *fill("method", 30), "2.1 Setup",
                              "As shown in Section 2.2 the value is 2.2 Volts.", *fill("setup")],
                             ["2.2 Samples", *fill("samples"), "1. Find the mean of the samples.", "3. Find the error of it."],
                             ["3 Results", *fill("results")]])
    pdf(root / "Short.pdf", [["Lecture 1: Heat", *fill("heat", 30), "Lecture 2: Work", *fill("work", 30),
                              "Lecture 3: Entropy", *fill("entropy", 30), "The CH3 group and Lecture 2 again."]])
    md(root / "plain.txt", "Module 1 Cells\n" + "\n".join(fill("cells")) + "\nModule 2 Genes\n" + "\n".join(fill("genes"))
       + "\nas we said in Module 1 Cells matter\nModule 3 Plants\n" + "\n".join(fill("plants")))
    docs.refresh([root])
    got = one("chapter 2", "headers")
    check("a chapter that opens without the word", got and got.title == "Chapter 2: Lenses"
          and tagged(got) == {"lensesa", "lensesb"} and got.passages[0].page == 4, got and (got.title, tagged(got)))
    got = one("section two point one")
    check("section 2.1", got and got.title == "Section 2.1: Setup" and tagged(got) == {"setup"},
          got and (got.title, tagged(got)))
    got = one("section 2", "paper")
    check("section 2 holds 2.1 and 2.2", got and tagged(got) == {"method", "setup", "samples"}, got and tagged(got))
    check("section 2.2 ends at 3", tagged(one("section 2.2")) == {"samples"}, tagged(one("section 2.2")))
    check("a paper's outline", [x.title for x in sections.outline("paper")]
          == ["Section 1: Introduction", "Section 2: Method", "Section 3: Results"], [x.title for x in sections.outline("paper")])
    got = one("lecture 2")
    check("several lectures on one page", got and got.title == "Lecture 2: Work" and tagged(got) == {"work"},
          got and (got.title, tagged(got)))
    check("a methyl group is not chapter 3", all("Short" not in x.path for x in
          [*filter(None, [sections.find("chapter 3")[0]]), *sections.find("chapter 3")[1]]))
    got = one("module 2")
    check("plain text", got and got.title == "Module 2: Genes" and tagged(got) == {"genes"}, got and (got.title, tagged(got)))


def notes() -> None:
    root = library("notes")
    md(root / "waves.md", "# My notes\nhello\n\n## Chapter 2: Rays\n" + " ".join(fill("rays")) + "\n\n## Chapter 3: Waves\n"
       + " ".join(fill("waves")) + "\n### Phase\n" + " ".join(fill("phase")) + "\n### Why chapter 2 matters\nmatters1\n"
       "\n## Chapter 30: Lasers\n" + " ".join(fill("lasers")) + "\n### Section 3\nsect1\n\n## Chapter 31: World War 2\nwar1\n\n## Reading\nreading1\n")
    md(root / "JARVIS Life" / "Flashcards.json", '{"cards": ["' + "\nChapter 5 Polarisation polarisation filter ".join(
        str(i) for i in range(400)) + '"]}')
    md(root / "JARVIS Life" / "Chapter 5.md", "# Chapter 5: Polarisation\nours\n")
    md(root / "misc.md", "# Light\nPolarisation filter passes one direction of light; see note1.\n\n# Sound\nsound1 waves\n")
    docs.refresh([root])
    s = one("chapter 3")
    check("a heading in Markdown with what is under it", s and s.title == "Chapter 3: Waves"
          and tagged(s) == {"waves", "phase", "matters"}, s and (s.title, tagged(s)))
    check("each passage keeps its own heading", s and {h.where for h in s.passages}
          == {'under "Chapter 3: Waves"', 'under "Phase"', 'under "Why chapter 2 matters"'}, s and {h.where for h in s.passages})
    check("chapter 30 in Markdown", tagged(one("chapter 30")) == {"lasers", "sect"}, tagged(one("chapter 30")))
    check("the last chapter ends at a heading of its level", tagged(one("chapter 31")) == {"war"}, tagged(one("chapter 31")))
    got = one("phase")
    check("a subject that is a heading", got and got.title == "Phase" and tagged(got) == {"phase"}, got and tagged(got))
    check("Jarvis's own folder holds no chapter", sections.find("chapter 5") == (None, []), sections.find("chapter 5"))
    got = one("polarisation filter")
    check("nor subjects, and does not crowd out the notes", got and got.path.endswith("misc.md")
          and all("JARVIS Life" not in h.path for h in got.passages) and "sound1" not in text(got), got and got.path)
    check("nor an outline", sections.outline("flashcards") == [] and sections.outline("jarvis life") == [])
    check("nothing about it", sections.find("zeppelin maintenance") == (None, []))
    check("one shared word is not enough", sections.find("direction of medieval trade policy") == (None, []),
          sections.find("direction of medieval trade policy"))
    check("nothing said", sections.find("") == (None, []) and sections.find("my notes") == (None, [])
          and sections.outline("") == [])
    check("the outline of notes", [x.title for x in sections.outline("waves")]
          == ["Chapter 2: Rays", "Chapter 3: Waves", "Chapter 30: Lasers", "Chapter 31: World War 2"],
          [x.title for x in sections.outline("waves")])
    check("without chapters the highest headings", [x.title for x in sections.outline("misc")] == ["Light", "Sound"],
          [x.title for x in sections.outline("misc")])

    class Fake:
        name = "fake"

        def embed(self, texts):
            out = np.array([[("light" in t.lower()), ("sound" in t.lower()), 0.3] for t in texts], np.float32)
            return out / np.linalg.norm(out, axis=1, keepdims=True)
    fake = Fake()
    fake.query = lambda t: fake.embed(["light" if t == "brightness" else ""])
    old, semantic.engine = semantic.engine, lambda: fake
    docs._vectors_now()
    got = one("brightness")
    check("a subject in other words, by meaning", got and "Polarisation" in text(got) and "sound1" not in text(got), got)
    semantic.engine = old


def word() -> None:
    try:
        import docx
    except ImportError:
        print("skip  python-docx is not installed")
        return
    root = library("word")
    d = docx.Document()
    d.add_heading("Thermodynamics", 0)
    for n, t in ((2, "Heat"), (3, "Work"), (4, "Entropy"), (30, "Engines")):
        d.add_heading(f"Chapter {n}: {t}", 1)
        d.add_paragraph("As we saw in Chapter 3. " + " ".join(fill(t.lower())))
        d.add_heading(f"{t} in practice", 2)
        d.add_paragraph(" ".join(fill(t.lower() + "sub", 30)))
    d.add_heading("Exercises", 1)
    d.add_paragraph("exercises1")
    d.save(str(root / "Thermo.docx"))
    d = docx.Document()
    d.add_paragraph("Lecture four without any heading style. " + " ".join(fill("four")))
    d.save(str(root / "Lecture 04 - Fields.docx"))
    docs.refresh([root])
    s = one("chapter 3")
    check("a Word chapter with its subheadings", s and s.title == "Chapter 3: Work" and tagged(s) == {"work", "worksub"},
          s and (s.title, tagged(s)))
    check("the last Word chapter ends at its level", tagged(one("chapter 30")) == {"engines", "enginessub"},
          tagged(one("chapter 30")))
    got = one("entropy in practice")
    check("a subheading ends at the next chapter", got and tagged(got) == {"entropysub"}, got and tagged(got))
    got = one("lecture 4")
    check("a file that is a lecture", got and got.title == "Lecture 4: Fields" and tagged(got) == {"four"}, got and got.title)
    check("a Word outline", [x.title for x in sections.outline("thermo")]
          == ["Chapter 2: Heat", "Chapter 3: Work", "Chapter 4: Entropy", "Chapter 30: Engines"],
          [x.title for x in sections.outline("thermo")])


def files_and_folders() -> None:
    root = library("files")
    for n, t in ((1, "rays"), (3, "waves"), (10, "lasers"), (30, "quanta")):
        pdf(root / "Optics" / f"ch{n:02}_{t}.pdf", [[t.capitalize(), *fill(t)], ["More", *fill(t + "more")]])
    md(root / "Bio" / "Week 2" / "a slides.md", "# Cells\ncells1\n")
    md(root / "Bio" / "Week 2" / "b reading.md", "# Membranes\nmembranes1\n")
    md(root / "Bio" / "Week 3" / "a slides.md", "# Genes\ngenes1\n")
    md(root / "Bio" / "Chapters 1-5 summary.md", "# All\nsummary1\n")
    try:
        from pptx import Presentation
        pr = Presentation()
        for title in ("Lecture 1: Fields", "Charge and field lines", "Lecture 2: Currents", "Ohm and Lecture 1"):
            pr.slides.add_slide(pr.slide_layouts[5]).shapes.title.text = title
        pr.save(str(root / "Physics.pptx"))
        slides = True
    except ImportError:
        slides = False
    docs.refresh([root])
    s = one("chapter 3")
    check("a file that is a chapter", s and s.title == "Chapter 3: Waves" and tagged(s) == {"waves", "wavesmore"},
          s and (s.title, tagged(s)))
    check("a file for chapters 1-5 is not chapter 1", one("chapter 1") and one("chapter 1").title == "Chapter 1: Rays")
    s = one("week 2")
    check("a folder that is a week", s and s.title == "Week 2" and tagged(s) == {"cells", "membranes"}, s and tagged(s))
    check("a folder's outline, 10 after 3", [x.title for x in sections.outline("optics")]
          == ["Chapter 1: Rays", "Chapter 3: Waves", "Chapter 10: Lasers", "Chapter 30: Quanta"],
          [x.title for x in sections.outline("optics")])
    got = one("my optics notes")
    check("a whole folder by its name", got and got.title == "Optics" and {"rays", "quanta"} <= tagged(got), got and got.title)
    check("a subject that is in a file's name", one("lasers") and one("lasers").path.endswith("ch10_lasers.pdf"))
    if slides:
        s = one("lecture 1")
        check("a lecture in a deck", s and s.title == "Lecture 1: Fields" and [h.where for h in s.passages]
              == ["slide 1", "slide 2"], s and [(h.where, h.text) for h in s.passages])
        check("slides by number", [h.where for h in one("slides 2 to 3").passages] == ["slide 2", "slide 3"])
    (root / "Optics" / "ch03_waves.pdf").unlink()
    docs.refresh([root])
    check("a deleted file is gone from it", sections.find("chapter 3") == (None, []))


def big() -> None:
    """About 30,000 passages: thick books with a header on every page, and thousands of notes."""
    root = library("big")
    for b in range(4):
        pages = [["Contents", *[f"Chapter {n} Topic{n} {n * 40}" for n in range(1, 26)]]]
        for n in range(1, 26):
            for p in range(40):
                pages.append([f"Chapter {n}", f"Topic{n}"] if p == 0 else [f"{len(pages) + 1} CHAPTER {n}. TOPIC{n}"])
                pages[-1] += fill(f"b{b}c{n}p{p}w", 190) + ["The grating is treated in Chapter 3 as well."]
        pdf(root / f"Book {'ABCD'[b]}.pdf", pages)
    for i in range(250):
        md(root / "notes" / f"n{i}.md", "\n".join(f"# Head {i} {j}\n" + " ".join(fill(f"n{i}h{j}w", 90)) for j in range(16)))
    docs.refresh([root])
    with closing(docs._db()) as c:
        n = c.execute("SELECT COUNT(*) FROM passages").fetchone()[0]
    print(f"      {n} passages")
    check("there are about 30,000", n >= 28_000, n)
    for what, named in (("chapter 3", "book b"), ("chapter 3", ""), ("chapter 25", "book c"), ("section 2.1", ""),
                        ("pages 100 to 120", "book a"), ("grating", ""), ("topic7", "book a"), ("head 7 3", "")):
        t = time.monotonic()
        got, choice = sections.find(what, named)
        took = time.monotonic() - t
        print(f"      {what!r} {named!r}: {took:.2f} s, {len(got.passages) if got else len(choice)}")
        check(f"{what} {named} is quick", took < 2.0, took)      # 0.4 s at most on a free PC; other suites run beside this one
    got = one("chapter 3", "book b")
    check("and right", got and len({h.page for h in got.passages}) == 40 and got.passages[0].page == 82, got and got.passages[0].page)
    t = time.monotonic()
    out = sections.outline("book b")
    print(f"      outline: {time.monotonic() - t:.2f} s")
    check("a thick book's outline", len(out) == 25 and out[24].title == "Chapter 25: Topic25", len(out))


def scans() -> None:
    """Pages that are pictures are read later, one by one, while other files come in between."""
    root = library("scans")
    pages = [["Chapter 1: Rays", *fill("ray")], [""], ["Chapter 3: Waves", *fill("wave")], [""], ["Chapter 4: Heat", *fill("heat")]]
    pdf(root / "Optics.pdf", pages)
    docs.refresh([root])
    with closing(docs._db()) as c:
        fid = c.execute("SELECT id FROM files").fetchone()[0]
        with c:
            c.executemany("INSERT INTO scans VALUES(?,?)", ((fid, 2), (fid, 4)))
        docs._keep_scan(c, fid, "Optics.pdf", 2, "Chapter 2: Lenses\n" + " ".join(fill("lens")))
        md(root / "Other.md", "# Chapter 9: Cells\n" + " ".join(fill("cell")))
        docs.refresh([root])
        got, _ = sections.find("chapter 3", "optics")
        check("a scan half read: the typed pages", got and "wave0" in text(got) and "lens" not in text(got) and "cell" not in text(got))
        docs._keep_scan(c, fid, "Optics.pdf", 4, " ".join(fill("deep")))
    got, _ = sections.find("chapter 3", "optics")
    check("all read: a scanned page is in its chapter", got and "deep5" in text(got) and "heat" not in text(got)
          and "cell" not in text(got) and "lens" not in text(got), got and text(got)[:200])
    check("and is marked", got and {h.recognised for h in got.passages if "deep5" in h.text} == {True}
          and not got.passages[0].recognised)
    got, _ = sections.find("chapter 2", "optics")
    check("a chapter that starts on a scan", got and got.title == "Chapter 2: Lenses" and "wave0" not in text(got), got and got.title)
    check("the search still works", any("deep5" in h.text and h.page == 4 for h in docs.search("deep5")))


def main() -> int:
    for part in (books, other_layouts, notes, word, files_and_folders, scans, big):
        part()
    print(f"\n{len(FAILS)} FAILED: {', '.join(FAILS)}" if FAILS else "\nALL PASSED")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
