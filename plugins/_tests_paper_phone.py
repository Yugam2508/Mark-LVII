"""
Practice papers on the phone, the PC's side:  python -m plugins._tests_paper_phone

core/paper_cases.json holds the rules both sides follow; the phone's PaperTest.kt reads the same file.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

from plugins import _life_store as store

TMP = Path(tempfile.mkdtemp()).resolve()
store.folder = lambda: TMP

from core import hub_role, phone_brain                                                        # noqa: E402
from plugins import _paper as reader, _paper_marks as marks, _paper_sitting as sitting, _study_phone as phone, _study_quiz as sq  # noqa: E402

CASES = json.loads((Path(__file__).resolve().parent.parent / "core" / "paper_cases.json").read_text(encoding="utf-8"))
FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def test_rules() -> None:
    for said, want in CASES["qid"]:
        check(f"question number: {said!r}", reader.qid(said) == want, reader.qid(said))
    for id, label, main in CASES["label"]:
        check(f"label: {id}", (reader.label(id), reader.main(id)) == (label, main))
    for said, ids, want in CASES["match"]:
        check(f"which question: {said!r}", reader.match(said, ids) == want)
    for value, want in CASES["number"]:
        check(f"marks: {value!r}", reader.number(value) == want)
    for c in CASES["papers"]:
        with mock.patch.object(reader, "_in_runs", lambda *_a, **_k: ([(run, reply) for run, reply in c["found"]], [])):
            got = reader.read([reader.Page([], "", "file.pdf", "")])
        check(f"paper: {c['name']}", got["paper"] == c["paper"], got["paper"])
    for c in CASES["paper_prompt"]:
        check("what is asked about a paper", reader._paper_prompt(c["run"], c["known"]) == c["prompt"])


def test_scheme() -> None:
    c, asked = CASES["scheme"], []

    def ask(prompt, some=(), **_k):
        asked.append(prompt)
        return c["found"][len(asked) - 1]
    with mock.patch.object(reader, "ask", ask), mock.patch.object(reader, "each", lambda work, items: [work(i) for i in items]):
        got, _unread = reader.read_scheme([reader.Page([], "", "", "")] * 5, c["questions"])
    check("mark scheme", got == c["entries"], got)
    check("what is asked about a mark scheme", asked[1] == c["prompt"])


def test_sums() -> None:
    paper = CASES["papers"][CASES["sums"]["paper"]]["paper"]
    for n, c in enumerate(CASES["sums"]["cases"]):
        results = {r["id"]: r for r in c["results"]}
        total = marks.total(paper, results)
        check(f"sum {n}", {k: total[k] for k in c["total"]} == c["total"], total)
        check(f"what counts {n}", sorted(marks.counted(paper, results)) == c["counted"])
        check(f"not reached {n}", marks.not_reached(paper, results) == c["not_reached"])
    for r, hints, want in CASES["verdict"]:
        check(f"topic after {r['got']} of {r['marks']}", marks.verdict(r, hints) == want)


def row(**change) -> dict:
    return {"id": "0a1b2c3d", "rev": 1, "title": "Mechanics 2023", "subject": "Physics", "date": "2026-12-20", "minutes": 90, "used": 80, "got": 7, "low": 6, "high": 8.5, "of": 10,
            "with_scheme": True, "questions": [{"q": "1(a)", "topic": "Free fall", "got": 7, "of": 10}], **change}


def test_papers() -> None:
    check("nothing to file, nothing said", "paper_ack" not in phone.exchange({"from": "p", "marks": [], "last": 0}))
    check("filed", phone.papers([row()]) == [["0a1b2c3d", 1]] and sitting.done()[0]["got"] == 7 and sitting.done()[0]["phone"] is True, sitting.done())
    check("sent again after a change, it takes the first one's place", phone.papers([row(rev=2, got=8, low=8, high=8)]) == [["0a1b2c3d", 2]] and [d["got"] for d in sitting.done()] == [8])
    phone.papers([row(id="11111111", date="2026-12-01", used=None)])
    check("in the order they were sat", [d["date"] for d in sitting.done()] == ["2026-12-01", "2026-12-20"])
    bad = [row(id="../x"), row(id="22222222", got="7"), row(id="33333333", got=float("nan")), row(id="44444444", date="soon"), row(id="55555555", questions=None), {"id": "66666666"}, "x"]
    phone.papers(bad)
    check("what makes no sense isn't filed", len(sitting.done()) == 2, sitting.done())
    check("but it isn't sent for ever", ["33333333", 1] in phone.papers(bad))
    check("no list at all", phone.papers(None) == [] and phone.papers({"a": 1}) == [])
    said = sitting.run({"do": "result"}, None)
    check("how the last papers went", "Mechanics 2023" in said and "8" in said, said)
    said += sitting.run({"do": "review", "file": "Mechanics 2023", "which": "1"}, None)
    check("going through one points to the phone, where its answers are", "(on the phone)" in said and "Practice papers in the phone app" in said, said)

    with mock.patch.object(hub_role, "is_box", lambda: False):
        out = phone_brain._study({"study": {"from": "abc", "last": 1, "papers": [row(id="77777777")], "marks": [
            {"id": 1, "q": "77777777-1.a", "file": "Physics papers", "topic": "Free fall", "place": "", "verdict": "partly", "day": "2026-12-20"}]}})
    check("over the link", out.get("study_ack") == 1 and out.get("paper_ack") == [["77777777", 1]], out)
    topic = store.load(sq.FILE, sq.EMPTY)["topics"][0]
    check("its topic counts beside those of papers sat here", topic["topic"] == "Free fall" and topic["file"] == "Physics papers" and topic["partly"] == 1, topic)


def main() -> int:
    for test in (test_rules, test_scheme, test_sums, test_papers):
        test()
    print("all passed" if not FAILS else f"{len(FAILS)} FAILED: " + ", ".join(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
