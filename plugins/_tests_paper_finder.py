"""Offline tests for paper_finder, reference_check and _scholar.
Canned API answers stand in for Semantic Scholar, OpenAlex, Crossref, arXiv and
Unpaywall; no network, no model.

    python -m pytest -q plugins/_tests_paper_finder.py
    python -m plugins._tests_paper_finder
"""
import json
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from plugins import _paper_notes, _scholar as sch, _life_store as store  # noqa: E402
from plugins import paper_finder as pf, reference_check as rc, arxiv_watch  # noqa: E402
from core import gemini  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp(prefix="pf_tests_"))
store.folder = lambda: TMP
pf.papers_root = lambda: (TMP / "Papers").mkdir(exist_ok=True) or (TMP / "Papers")
sch.setting = lambda k, d="": {"email": "me@example.org"}.get(k, d)
gemini.as_json = lambda *a, **k: None          # model unavailable -> fallbacks
pf._say = lambda *a, **k: None
pf._notify = lambda *a, **k: None

S2_HIT = {"paperId": "abc", "title": "Squeezed light for gravitational-wave detectors", "year": 2019,
          "venue": "Phys. Rev. Lett.", "authors": [{"name": "Maggie Tse"}, {"name": "Lisa Barsotti"}],
          "externalIds": {"DOI": "10.1103/PhysRevLett.123.231107", "ArXiv": "1912.00001"},
          "citationCount": 500, "openAccessPdf": {"url": "https://arxiv.org/pdf/1912.00001"},
          "abstract": "We inject squeezed vacuum. Sensitivity improves by 3 dB.", "tldr": {"text": "Squeezing works."}}
OA_HIT = {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1103/physrevlett.123.231107",
          "title": "Squeezed Light for Gravitational-Wave Detectors", "publication_year": 2019,
          "authorships": [{"author": {"display_name": "Maggie Tse"}}], "cited_by_count": 520,
          "abstract_inverted_index": {"We": [0], "inject": [1], "squeezed": [2], "vacuum.": [3]},
          "best_oa_location": {"pdf_url": ""}, "locations": [{"landing_page_url": "https://arxiv.org/abs/1912.00001v2"}],
          "primary_location": {"source": {"display_name": "PRL"}, "landing_page_url": "https://doi.org/x"}}
OA_OTHER = {"id": "https://openalex.org/W2", "doi": "https://doi.org/10.1000/other", "title": "Frequency-dependent squeezing",
            "publication_year": 2020, "authorships": [{"author": {"display_name": "Lee McCuller"}}],
            "cited_by_count": 120, "best_oa_location": {"pdf_url": ""}, "locations": []}
CR_ITEM = {"DOI": "10.1000/paywalled", "title": ["A paywalled classic on squeezing"], "author": [
    {"given": "Carlton", "family": "Caves"}], "issued": {"date-parts": [[1981]]}, "container-title": ["Phys. Rev. D"],
           "is-referenced-by-count": 3000}
ARXIV_XML = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/2301.00002v1</id><title>New squeezing results</title>
<author><name>Ada Lovelace</name></author><summary>Fresh.</summary><published>2023-01-02T00:00:00Z</published>
<arxiv:primary_category term="quant-ph"/></entry></feed>"""

calls = []


def fake_get(url, params=None, headers=None, timeout=0):
    calls.append((url, dict(params or {})))
    if "api.openalex.org/works" in url:
        if params and params.get("group_by") == "publication_year":
            return {"group_by": [{"key": str(y), "count": c} for y, c in
                                 [(2016, 10), (2017, 12), (2018, 15), (2019, 30), (2020, 35), (2021, 40)]]}
        if params and params.get("group_by"):
            return {"group_by": [{"key": "A1", "key_display_name": "Lisa Barsotti", "count": 44}]}
        return {"results": [OA_HIT, OA_OTHER]}
    if url.endswith("api.crossref.org/works"):
        if params and str(params.get("filter", "")).startswith("updates:"):
            if "retracted" in params["filter"]:
                return {"message": {"items": [{"DOI": "10.1000/notice", "update-to": [
                    {"DOI": "10.1000/retracted", "type": "retraction", "updated": {"date-parts": [[2022, 5, 1]]}}]}]}}
            return {"message": {"items": []}}
        q = (params or {}).get("query.bibliographic", "")
        if "Unicorn" in q:
            return {"message": {"items": [{"DOI": "10.1/zz", "title": ["Something else entirely about cats"],
                                           "issued": {"date-parts": [[2010]]}}]}}
        if "retracted" in q.lower() or "Fraud" in q:
            return {"message": {"items": [{"DOI": "10.1000/retracted", "title": ["Fraudulent results on squeezing"],
                                           "author": [{"family": "Bad"}], "issued": {"date-parts": [[2020]]}}]}}
        return {"message": {"items": [CR_ITEM]}}
    if "api.crossref.org/works/" in url:
        doi = url.split("/works/", 1)[1]
        if doi == "10.9999/nope":
            return None
        if doi == "10.1000/paywalled":
            return {"message": CR_ITEM}
        return {"message": {"DOI": doi, "title": ["Fraudulent results on squeezing"], "author": [{"family": "Bad"}],
                            "issued": {"date-parts": [[2020]]}}}
    if "api.unpaywall.org" in url:
        assert params["email"] == "me@example.org"
        return {"is_oa": True, "oa_status": "green", "best_oa_location": {
            "url_for_pdf": "https://repo.example.edu/caves.pdf", "url": "https://repo.example.edu/caves",
            "version": "acceptedVersion", "host_type": "repository"}}
    raise AssertionError("unexpected url " + url)


def fake_s2(path, params=None, base=sch.S2):
    calls.append((base + path, dict(params or {})))
    if path == "/paper/search":
        return {"data": [S2_HIT]}
    if path.endswith("/references"):
        return {"data": [{"citedPaper": dict(CR_ITEM, title="Ref A", paperId="r1", year=1981, citationCount=3000,
                                             externalIds={})}]}
    if path.endswith("/citations"):
        return {"data": [{"citingPaper": {"paperId": "c1", "title": "Citing B", "year": 2024, "authors": []}}]}
    if path.startswith("/papers/forpaper/"):
        return {"recommendedPapers": [{"paperId": "s1", "title": "Similar C", "year": 2022}]}
    if path.startswith("/paper/ARXIV:1912.00001"):
        return S2_HIT
    if path.startswith("/paper/ARXIV:2002.11111"):
        return dict(S2_HIT, title="Old preprint", externalIds={"DOI": "10.1103/published.1", "ArXiv": "2002.11111"})
    if path.startswith("/paper/"):
        return None
    raise AssertionError("unexpected s2 " + path)


sch._get = fake_get
sch._s2_get = fake_s2
arxiv_watch._http_get = lambda params: ARXIV_XML
sch.fetch_pdf = lambda url, timeout=60: b"%PDF-1.4 fake " + url.encode() + b" " * 20_000


class FakeCitations:          # stands in for plugins.citations (no network)
    FILE, EMPTY = "Citations.json", {"entries": []}
    store = store

    @staticmethod
    def _add(p, player):
        data = store.load("Citations.json", {"entries": []})
        data["entries"].append({"citekey": f"key{len(data['entries'])}", "title": "x", "DOI": "",
                                "arxiv": "", "tags": [p.get("tag")], "q": p["query"]})
        store.save("Citations.json", data)

    @staticmethod
    def _save(d):
        store.save("Citations.json", d)


sys.modules["plugins.citations"] = FakeCitations
import plugins  # noqa: E402
plugins.citations = FakeCitations


def wait_done(res, seconds=10):
    t = time.time()
    while res.startswith("status=started") and time.time() - t < seconds:
        time.sleep(0.05)
    return res


# ── tests ────────────────────────────────────────────────────────────────────

def test_identify():
    assert sch.identify("https://doi.org/10.1103/PhysRevLett.123.231107.") == ("doi", "10.1103/physrevlett.123.231107")
    assert sch.identify("arXiv:2101.00001v3") == ("arxiv", "2101.00001")
    assert sch.identify("2101.00001") == ("arxiv", "2101.00001")
    assert sch.identify("10.48550/arXiv.2101.00001") == ("arxiv", "2101.00001")
    assert sch.identify("just words") == ("", "")


def test_parsers_and_merge():
    a = sch.from_s2(S2_HIT)
    b = sch.from_openalex(OA_HIT)
    assert b["abstract"] == "We inject squeezed vacuum." and b["arxiv"] == "1912.00001"
    c = sch.from_crossref(CR_ITEM)
    assert c["year"] == 1981 and c["authors"] == ["Carlton Caves"] and not c["pdf"]
    merged = sch.merge([[a], [b, sch.from_openalex(OA_OTHER)], [c]])
    assert len(merged) == 3, [m["title"] for m in merged]
    top = merged[0]
    assert top["doi"] == "10.1103/physrevlett.123.231107"
    assert set(top["sources"]) == {"semantic scholar", "openalex"} and top["cited"] == 520 and top["tldr"]


def test_search_logs_and_lists():
    res = wait_done(pf.run({"action": "search", "query": "squeezed light", "since": 1980}))
    assert res.startswith("status=done"), res
    data = store.load(pf.FILE, pf.EMPTY)
    assert data["last"] and data["searches"][-1]["query"] == "squeezed light"
    per = data["searches"][-1]["per_source"]
    assert per["semantic scholar"] == 1 and per["arxiv"] == 1, per
    titles = [p["title"] for p in data["last"]]
    assert sum("Squeezed" in t or "squeezed" in t.lower() and "light" in t.lower() for t in titles) == 1, titles
    s2_call = [c for c in calls if c[0].endswith("/paper/search")][-1][1]
    assert s2_call["year"] == "1980-"


def test_pick():
    data = {"last": [{"title": f"T{i}"} for i in range(1, 8)], "papers": {}}
    assert [p["title"] for p in pf.pick(data, "1, 3 and 5")] == ["T1", "T3", "T5"]
    assert [p["title"] for p in pf.pick(data, "2-4")] == ["T2", "T3", "T4"]
    assert len(pf.pick(data, "top 3")) == 3 and len(pf.pick(data, "all")) == 7
    assert pf.pick(data, "10.1000/abc")[0]["_lookup"]


def test_get_downloads_and_unpaywall():
    pf.set_last([sch.from_s2(S2_HIT), sch.from_crossref(CR_ITEM)], "t")
    res = wait_done(pf.run({"action": "get", "id": "1,2", "collection": "thesis"}))
    deadline = time.time() + 10
    while time.time() < deadline and len(store.load(pf.FILE, pf.EMPTY)["papers"]) < 2:
        time.sleep(0.05)
    lib = store.load(pf.FILE, pf.EMPTY)["papers"]
    assert len(lib) == 2, (res, lib)
    caves = lib["doi:10.1000/paywalled"]
    assert caves["pdf_status"].startswith("Unpaywall") and pathlib.Path(caves["pdf_path"]).exists()
    assert pathlib.Path(caves["pdf_path"]).parent.name == "thesis"
    cits = store.load("Citations.json", {"entries": []})["entries"]
    assert any(e["q"] == "10.1000/paywalled" and e["tags"] == ["thesis"] for e in cits)


def test_free_pdf_and_chase():
    r = wait_done(pf.run({"action": "free_pdf", "id": "10.1000/paywalled"}))
    assert "repo.example.edu/caves.pdf" in r, r
    pf.set_last([sch.from_s2(S2_HIT)], "t")
    for d, want in (("references", "Ref A"), ("who cites it", "Citing B"), ("similar", "Similar C")):
        pf.set_last([sch.from_s2(S2_HIT)], "t")
        r = wait_done(pf.run({"action": "chase", "id": "1", "direction": {"who cites it": "cited_by"}.get(d, d)}))
        assert r.startswith("status=done") and want in r, r
        assert store.load(pf.FILE, pf.EMPTY)["last"][0]["title"] == want


def test_map_and_growth():
    r = wait_done(pf.run({"action": "map", "query": "squeezed light"}))
    assert r.startswith("status=done") and "Lisa Barsotti" in r, r
    assert pf.growth([(2016, 10), (2017, 10), (2018, 10), (2019, 20), (2020, 20), (2021, 20)]).startswith("up 100%")


def test_matrix_from_lit_review_notes():
    folder = TMP / "Papers" / "Squeezing review"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tse2019squeezed — note.md").write_text(
        "## [tse2019squeezed] Squeezed light in LIGO\n\nMaggie Tse, Lisa Barsotti · 2019 · full text\n\n"
        "### Main results\n3 dB of squeezing.\n", encoding="utf-8")
    gemini.as_json = lambda *a, **k: {"aim": "inject squeezing", "method": "interferometer", "data": "O3",
                                      "findings": "3 dB", "limitations": "loss", "relevance": "core",
                                      "theme": "quantum noise"}
    try:
        r = wait_done(pf.run({"action": "matrix", "collection": "squeezing review"}), 15)
    finally:
        gemini.as_json = lambda *a, **k: None
    assert r.startswith("status=done"), r
    csv_text = (folder / "squeezing review - lit review matrix.csv").read_text(encoding="utf-8-sig")
    assert "Tse" in csv_text and "quantum noise" in csv_text and "3 dB" in csv_text, csv_text
    assert (folder / "squeezing review - lit review matrix.md").exists()


def test_search_log_export():
    r = pf.run({"action": "search_log"})
    assert r.startswith("status=done"), r
    text = (TMP / "Papers" / "Search log.md").read_text(encoding="utf-8")
    assert "squeezed light" in text and "records identified" in text


def test_split_and_parse_refs():
    text = """Intro text 2020.

References
[1] Caves, C. M. (1981). A paywalled classic on squeezing. Phys. Rev. D, 23, 1693.
[2] Unicorn, A. (2021). Quantum telepathy in unicorns. Journal of Imaginary Physics, 1, 1-2.
[3] Bad, B. (2020). Fraudulent results on squeezing. Nature. https://doi.org/10.1000/retracted
"""
    refs = [rc.parse_ref(r) for r in rc.split_refs(text)]
    assert len(refs) == 3, refs
    assert refs[0]["first_author"] == "Caves" and refs[0]["year"] == 1981
    assert refs[0]["title"].startswith("A paywalled classic")
    assert refs[2]["doi"] == "10.1000/retracted"
    bib = """@article{caves1981, title={A paywalled classic on {S}queezing}, author={Caves, Carlton M.}, year={1981}}
@misc{old, title={Old preprint}, author={Someone, A}, year=2020, eprint={2002.11111}, archivePrefix={arXiv}}"""
    b = rc.parse_bib(bib)
    assert b[0]["title"] == "A paywalled classic on Squeezing" and b[0]["first_author"] == "Caves"
    assert b[1]["arxiv"] == "2002.11111"


def test_reference_check_verdicts():
    text = """References
[1] Caves, C. M. (1981). A paywalled classic on squeezing. Phys. Rev. D, 23, 1693.
[2] Unicorn, A. (2021). Quantum telepathy in unicorns. Journal of Imaginary Physics, 1, 1-2.
[3] Bad, B. (2020). Fraudulent results on squeezing. Nature. https://doi.org/10.1000/retracted
[4] Caves, C. M. (1995). A paywalled classic on squeezing. Phys. Rev. D.
[5] Someone, A. (2020). Old preprint. arXiv:2002.11111
"""
    results = [rc.check_one(rc.parse_ref(r)) for r in rc.split_refs(text)]
    v = [r["verdict"] for r in results]
    assert v[0] == "verified", results[0]
    assert v[1] == "not found", results[1]
    assert results[2].get("flag") == "retraction", results[2]
    assert v[3] == "check details" and "year" in results[3]["why"], results[3]
    assert results[4].get("published", {}).get("doi") == "10.1103/published.1", results[4]
    rep = rc.report_text(results, "draft")
    assert rep.index("RETRACTION") < rep.index("Unicorn") < rep.index("Caves, C. M. (1981)")


def test_retraction_action_and_missing_doi():
    assert "retraction" in rc.run({"action": "retraction", "id": "doi:10.1000/retracted"})
    assert "notices=0" in rc.run({"action": "retraction", "id": "10.1000/paywalled"})
    r = rc.check_one(rc.parse_ref("Nobody, N. (2020). Ghost paper. https://doi.org/10.9999/nope"))
    assert r["verdict"] == "not found" and "DOI" in r["why"], r


# ── acting on a paper by voice ───────────────────────────────────────────────

def fresh():
    """An empty reading list, library and Papers folder, and the brief's two papers just shown."""
    import shutil
    from memory import memory_manager
    from plugins import reading_list as rl
    shutil.rmtree(TMP / "Papers", ignore_errors=True)
    store.save(pf.FILE, json.loads(json.dumps(pf.EMPTY)))
    rl._tasks = lambda: None
    rl._md_path = lambda: TMP / "JARVIS Reading List.md"
    rl._md_path().unlink(missing_ok=True)
    memory_manager.save_fact = lambda cat, key, value, source="": FACTS.append((cat, key, value))
    FACTS.clear()
    fetched.clear()
    pf._fetch_later = lambda papers, collection: fetched.extend(p["title"] for p in papers)
    gemini.as_json = lambda *a, **k: {"gist": "Roughness is a mirage.", "method": "Simulation."}
    arxiv_watch.set_shown([axv("2612.00001", "Rough volatility revisited"),
                           {**axv("2612.00002", "Deep hedging with frictions"), "why": "You trade with costs."}], "research brief")
    return rl


FACTS: list = []
fetched: list = []


def axv(pid, title):
    return {"id": pid, "title": title, "authors": ["Ada Lovelace"], "summary": "An abstract.",
            "published": "2026-12-20T00:00:00Z", "category": "q-fin.PR", "url": f"https://arxiv.org/abs/{pid}"}


def library():
    return store.load(pf.FILE, pf.EMPTY)["papers"]


def test_spoken_references():
    for said, want in {"it": "it", "": "it", "That paper.": "it", "the second one": "2", "second": "2", "2nd": "2",
                       "number two": "2", "no. 2": "2", "#2": "2", "paper 3": "3", "the third paper": "3", 2: "2",
                       "the last one": "last", "the second one on my reading list": "2", "one": "1",
                       "deep hedging": "", "the kernel paper": "", "2401.01234": "", "1,3": "", "top 5": ""}.items():
        assert pf.spoken_ref(said) == want, (said, pf.spoken_ref(said))
    data = {"last": [{"title": x} for x in "abc"], "papers": {}, "current": None}
    assert [p["title"] for p in pf.pick(data, "first two")] == ["a", "b"]
    assert pf.pick(data, "it") == [] and pf.pick(data, "the ninth") == [] and pf.pick(data, "0") == []


def test_brief_to_read():
    """The whole conversation: save, summarise, list, read, and the note where the other tools look."""
    rl = fresh()
    r = pf.run({"action": "save", "id": "the second one"})
    assert "status=done" in r and "on_reading_list=true" in r and "Deep hedging" in r, r
    assert fetched == ["Deep hedging with frictions"]
    assert "https://arxiv.org/abs/2612.00002" in rl._md_path().read_text()
    pf.run({"action": "save", "id": "it"})
    assert len(rl.items()) == 1, "saved twice, listed once"
    assert _paper_notes.handled_ids() == {"2612.00002"}

    r = arxiv_watch.run({"action": "summarize", "id": "it"})           # the other tool, the same paper
    assert "mirage" in r and "note_kept=true" in r, r
    [note] = (TMP / "Papers").rglob("* — note.md")
    text = note.read_text()
    assert "You trade with costs." in text and "abstract only" in text and "https://arxiv.org/abs/2612.00002" in text
    gemini.as_json = lambda *a, **k: 1 / 0
    assert "mirage" in pf.run({"action": "summarize", "id": "it"}), "the second time comes from the note"

    rl.add("Dune", kind="read")
    r = rl.run({"action": "list"})
    assert "count=2" in r and "Dune" in r, r
    assert "isn't a paper" in pf.run({"action": "summarize", "id": "2"})
    r = rl.run({"action": "done", "number": 1, "note": "The friction model is the useful bit"})
    assert "status=done" in r and "off_the_reading_list=1" in r and "their_note_kept=true" in r, r
    assert [e["title"] for e in rl.items()] == ["Dune"]
    [rec] = library().values()
    assert rec["status"] == "read" and rec["read_on"]
    text = note.read_text()
    assert "friction model" in text and "mirage" in text and len(list((TMP / "Papers").rglob("* — note.md"))) == 1
    assert FACTS and FACTS[-1][0] == "notes" and "friction model" in FACTS[-1][2]
    [(paper, body)] = pf.notes_from_review(note.parent)
    assert paper["title"] == "Deep hedging with frictions" and paper["year"] == 2026 and "friction model" in body
    assert "papers=1" in pf.run({"action": "library", "status": "read"})
    r = rl.run({"action": "done", "query": "dune"})
    assert "status=done" in r and rl.items() == []
    assert "Deep hedging" in arxiv_watch.run({"action": "saved"})


def test_read_without_saving():
    rl = fresh()
    rl.run({"action": "done", "query": "it"})
    assert not library(), "two papers on screen: which one is asked, not guessed"
    pf.run({"action": "summarize", "id": "1"})
    r = rl.run({"action": "done", "query": "it"})
    assert "marked" in r and "off_the_reading_list=0" in r, r
    assert [x["status"] for x in library().values()] == ["read"] and not FACTS
    rl.add("Dune", kind="watch")
    rl.run({"action": "list", "kind": "watch"})
    assert "Dune" in rl.run({"action": "done", "number": 1, "kind": "watch"}) and rl.items() == []


def test_model_down_keeps_no_poor_summary():
    fresh()
    gemini.as_json = lambda *a, **k: None
    r = pf.run({"action": "summarize", "id": "1"})
    assert "note_kept=false" in r and not list((TMP / "Papers").rglob("* — note.md")), r


def test_full_read_keeps_own_words():
    from plugins import lit_review as lr
    fresh()
    lr.papers_root = pf.papers_root
    pf.run({"action": "summarize", "id": "1"})
    pf.run({"action": "note", "id": "it", "note": "compare with ours"})
    assert lr._resolve_ref("the first one", None) == "2612.00001"
    lr.download = lambda p, folder: folder / "x.pdf"
    lr.pdf_text = lambda path: "Full text " * 500
    lr._model = lambda prompt, timeout_ms=0: "### In one sentence\nH is 0.1.\n### Method\nAll of it."
    lr._notify = lambda *a, **k: None
    arxiv_watch.fetch = lambda q, n=1, by_id="": [axv(by_id, "Rough volatility revisited")]
    lr.read_job("2612.00001")
    [note] = (TMP / "Papers").rglob("* — note.md")
    text = note.read_text()
    assert "H is 0.1" in text and "compare with ours" in text and "mirage" not in text and "full text" in text, text
    assert "H is 0.1" in pf.run({"action": "summarize", "id": "it"}), "the abstract never replaces the full read"
    lr._state["corpus"] = []                                             # after a restart
    r = lr.run({"action": "ask", "question": "what did the rough volatility paper find?"})
    assert "from_earlier_notes=true" in r and "status=done" in r, r
    pf.get_one({**_paper_notes.record({"arxiv": "2612.00001"})}, "Library")
    assert len(library()) == 1 and "compare with ours" in note.read_text()


def test_same_paper_two_ids():
    """Saved from arXiv, found again by a search that also knows its DOI: still one record."""
    fresh()
    pf.run({"action": "save", "id": "1"})
    _paper_notes.remember({"title": "Rough Volatility, revisited", "doi": "10.1/rv", "arxiv": "2612.00001"})
    [rec] = library().values()
    assert rec["status"] == "to read"


def test_two_papers_one_fallback_key():
    fresh()
    for t in ("Volatility is rough", "Volatility is smooth"):
        _paper_notes.put_summary({"title": t, "authors": ["Ann Bee"], "year": 2026, "url": "u"}, "Sum of " + t)
    assert len(list((TMP / "Papers").rglob("* — note.md"))) == 2


def test_run_never_raises():
    for p in ({}, {"action": "bogus"}, {"action": "get"}, {"action": "chase"}, {"action": "matrix", "collection": "zz"},
              {"action": "setup", "email": "nope"}):
        r = pf.run(p)
        assert isinstance(r, str) and r, p
    assert rc.run({"action": "check", "text": "nothing here"}).startswith("status=ask")


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print(f"{n} tests passed")
