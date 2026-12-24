"""
Writing together:  python -m plugins._tests_co_writer

The files, the PDF reader and the Word copy are real; what is said, the writing model and the papers are made up.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp(prefix="co_writer_")).resolve()
store.folder = lambda: TMP

from core import dictation, injection_guard, private_talk, undo             # noqa: E402
from plugins import _draft as D, _paper_notes as notes, _tests_read_paper as papers, _writing     # noqa: E402
from plugins import citations, co_writer as cw, paper_finder as pf          # noqa: E402

store.folder = lambda: TMP
pf.papers_root = lambda: (TMP / "Papers").mkdir(exist_ok=True) or (TMP / "Papers")
dictation.folder = lambda name="Dictations": (TMP / name).mkdir(exist_ok=True) or (TMP / name)
cw.time.sleep = lambda s: None


def fresh() -> None:
    for f in (TMP / "Writing").glob("*") if (TMP / "Writing").exists() else ():
        f.unlink()
    store.save(cw.FILE, json.loads(json.dumps(cw.EMPTY)))
    store.save(pf.FILE, json.loads(json.dumps(pf.EMPTY)))
    store.save(citations.FILE, {"entries": []})
    injection_guard._said.clear()
    undo.clear()
    cw._found.clear()


def do(action: str, **p) -> str:
    return cw.run({"action": action, **p})


def hear(text: str) -> None:
    injection_guard.user_said(text)
    injection_guard.turn_ended()


def draft() -> str:
    return cw._path().read_text(encoding="utf-8")


def begin(*outline: str) -> None:
    fresh()
    r = do("start", title="Optical trapping", kind="essay", outline=list(outline) or ["Introduction: why it matters", "Methods", "Conclusion"])
    assert "status=done" in r, r


def test_whose_words():
    said = "um so I think the the delay of the loop sets the limit and we reached 0.56 quanta in march"
    assert D.is_own("I think the delay of the loop sets the limit.", said)
    assert D.is_own("We reached 0.56 quanta in March.", said)
    assert not D.is_own("We reached 0.65 quanta in March.", said)                  # another number
    assert not D.is_own("The delay of the loop does not set the limit.", said)     # another meaning
    assert not D.is_own("The limit sets the delay in the loop of March.", said)    # the same words, shuffled
    assert not D.is_own("This has profound implications for quantum sensing.", said)
    assert D.is_own("It doesn't work.", "it does not work") and D.is_own("There are three beams.", "there are 3 beams")
    text, n = D.mark("I think the delay sets the limit. It is a deep result (Smith et al., 2019). It is remarkable.", said)
    assert n == 2 and text == "I think the delay sets the limit. {++It is a deep result [source?]. It is remarkable.++}", text


def test_sentences_stay_whole():
    got = D.sentences("As shown by Aspelmeyer et al. 2014, it works [@a2014, p. 3]. See Fig. 2 for more. Done!")
    assert got == ["As shown by Aspelmeyer et al. 2014, it works [@a2014, p. 3].", "See Fig. 2 for more.", "Done!"], got


def test_the_file_survives():
    text = "# T\n\nA line of mine.\n\n## One\n\n<!-- plan: say why -->\n\nPara one\nwraps.\n\n- a\n- b\n\n## Two\n"
    assert D.dump(D.parse(text)) == text, D.dump(D.parse(text))


def test_start_and_arrange():
    begin()
    assert "<!-- plan: why it matters -->" in draft() and "## Methods" in draft()
    assert "status=done" in do("section", change="add", section="Noise", after="methods")
    do("section", change="move", section="Conclusion", after="intro")
    do("section", change="rename", section="noise", text="Sources of noise")
    assert [s.title for s in D.parse(draft()).sections] == ["Introduction", "Conclusion", "Methods", "Sources of noise"]
    undo.undo_last()
    undo.undo_last()
    assert [s.title for s in D.parse(draft()).sections] == ["Introduction", "Methods", "Noise", "Conclusion"]
    assert "Which section" in do("section", change="remove", section="appendix")
    before = draft()
    assert "carry" not in do("start", title="Optical trapping") and draft() == before    # the same name opens it, never empties it


def test_their_words_and_mine():
    begin()
    hear("okay so put in the introduction that um light can hold a glass sphere")
    hear("and that the hold is gentle enough to see quantum motion")
    r = do("write", section="intro", text="Light can hold a glass sphere. The hold is gentle enough to see quantum motion. "
                                          "This opens many exciting avenues.")
    assert "sentences_not_theirs=1" in r and "marked_as_yours=1" in r, r
    assert "quantum motion. {++This opens many exciting avenues.++}" in draft(), draft()
    r = do("read")
    assert "YOURS, NOT THEIRS:\nThis opens" in r and "{++" not in r, r
    assert "marked_as_yours" not in do("accept") and "{++" not in draft() and "This opens many" in draft()
    hear("and the beam is infrared")
    do("write", text="The beam is infrared.", carry_on=True)
    assert len(D.parse(draft()).sections[0].paras) == 1 and draft().count("The beam is infrared.") == 1
    r = do("write", text="As others showed [@made2020up, p. 4], it works.")
    assert "citations_taken_out=made2020up" in r and "made2020up" not in draft(), r


def test_a_dictation_goes_in_word_for_word():
    begin()
    (dictation.folder() / "2026-12-24 a.md").write_text("# Dictation 2026\n\nWe took ten runs \nand none failed. \n\nThen we stopped. ", encoding="utf-8")
    assert "status=done" in do("write", section="methods", dictated=True)
    assert D.parse(draft()).sections[1].paras == ["We took ten runs and none failed.", "Then we stopped."] and "{++" not in draft()


def test_edit_and_undo():
    begin()
    hear("light can hold a glass sphere very very firmly in a vacuum chamber. we used one beam")
    do("write", section="intro", text="Light can hold a glass sphere very very firmly in a vacuum chamber. We used one beam [source?].")
    before = draft()
    asked: list = []
    _writing.write = lambda prompt, **k: asked.append(prompt) or (
        "Light can hold a glass sphere in a vacuum chamber. It holds 3 spheres [@fake2000]. We used one beam [source?].", "gemini")
    r = do("edit", instruction="shorter")
    now = D.parse(draft()).sections[0].paras[0]
    assert now == "Light can hold a glass sphere in a vacuum chamber. {++It holds 3 spheres [source?].++} We used one beam [source?].", now
    assert "sentences_not_theirs=1" in r and "shorter" in asked[0], r
    assert "Undone" in undo.undo_last() and draft() == before

    def busy(prompt, **k):                          # the user types in the file while the model thinks
        cw._path().write_text(before.replace("one beam", "two beams"), encoding="utf-8")
        return "Short.", "gemini"
    _writing.write = busy
    assert "left it alone" in do("edit", instruction="shorter") and "two beams" in draft()

    def down(prompt, **k):
        raise RuntimeError("no model")
    _writing.write = down
    assert "nothing was changed" in do("edit", instruction="shorter") and "two beams" in draft()


def test_undo_never_overwrites_typing():
    begin()
    hear("light holds a sphere")
    do("write", text="Light holds a sphere.")
    p = cw._path()
    p.write_text(draft() + "\nTyped by hand.\n", encoding="utf-8")
    assert "Could not undo" in undo.undo_last() and "Typed by hand." in draft()


def test_exact_words():
    begin()
    hear("big spheres are hard. the effect is big. small ones are easy. make it substantial")
    do("write", text="Big spheres are hard. The effect is big.")
    do("write", text="Small ones are easy.")
    r = do("replace", find="big", text="substantial")               # not in the paragraph just written: the other one
    assert "places=2" in r and "Substantial spheres are hard. The effect is substantial." in draft(), draft()
    assert "aren't in" in do("replace", find="enormous", text="x")
    do("replace", paragraph="small ones", text="")
    assert len(D.parse(draft()).sections[0].paras) == 1


def with_paper() -> None:
    begin()
    notes.remember({"title": "Cooling a glass sphere with feedback", "authors": ["Ana Sol", "Ben Ito", "Cy Lee"], "year": 2021,
                    "doi": "10.1/x", "abstract": "We cool a sphere."}, pdf_path=str(papers.PDF))


def test_sources_only_from_saved_papers():
    with_paper()
    hear("the mean occupation is 0.56 quanta at a pressure of 3e-9 mbar. bananas are yellow fruit from ecuador")
    do("write", text="The mean occupation is 0.56 quanta at a pressure of 3e-9 mbar. Bananas are yellow fruit from Ecuador.")
    r = do("cite", find="mean occupation quanta")
    page = papers.reader.page_of(papers.reader.read(papers.PDF), "The mean occupation is 0.56 quanta, reached")
    assert "found=1" in r and f"page {page} of the PDF" in r and "Sol et al. 2021" in r, r
    assert "[@" not in draft()                                      # nothing goes in before they choose
    assert "status=done" in do("use", number="the first one")
    key = next(iter(store.load(pf.FILE, pf.EMPTY)["papers"].values()))["citekey"]
    assert f"3e-9 mbar [@{key}, p. {page}]. Bananas" in draft(), draft()
    r = do("cite", find="bananas")
    assert "found=0" in r and "from Ecuador [source?]." in draft(), draft()
    undo.undo_last()
    assert "[source?]" not in draft()


def test_word_copy():
    with_paper()
    hear("the mean occupation is 0.56 quanta at a pressure of 3e-9 mbar")
    do("write", text="The mean occupation is 0.56 quanta at a pressure of 3e-9 mbar. It is splendid.")
    do("cite", find="mean occupation")
    do("use")
    r = do("export")
    import docx
    doc = docx.Document(str(TMP / "Writing" / "Optical trapping.docx"))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "(Sol et al., 2021, p. " in text and "References" in text and "Cooling a glass sphere" in text and "{++" not in text, text
    yellow = [x.text for p in doc.paragraphs for x in p.runs if x.font.highlight_color]
    assert yellow == ["It is splendid."] and "empty_sections=" in r, (yellow, r)
    r = do("export", style="ieee")
    assert "(2).docx" in r and "[1, p. " in "\n".join(p.text for p in docx.Document(str(TMP / "Writing" / "Optical trapping (2).docx")).paragraphs)


def test_nothing_open_and_opening():
    fresh()
    assert "Nothing is open" in do("write", text="x") and "no drafts yet" in do("open")
    begin()
    store.save(cw.FILE, {"current": "C:\\Users\\other\\Knowledge\\Writing\\Optical trapping.md", "section": 0, "para": -1})
    assert "status=done" in do("outline")                           # the other PC's folder
    assert "status=done" in do("open", title="my essay on trapping") and "Which one" in do("open", title="bees")


def test_a_draft_stays_on_this_pc():
    begin()
    private_talk._until = 0.0
    private_talk.note(do("outline"))
    assert private_talk._until > 0


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                import traceback
                traceback.print_exc()
                failed += 1
                print("FAIL", name, e)
    print("all passed" if not failed else f"{failed} failed")
    sys.exit(bool(failed))
