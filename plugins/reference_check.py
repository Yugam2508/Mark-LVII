"""
plugins/reference_check.py — check a reference list before anyone else does.

    "Check the references in my draft" (a file)       action=check path="C:/.../draft.docx"
    "Check these references" (pasted / clipboard)     action=check text=... | source=clipboard
    "Check my citation library" / "...the thesis tag" action=check source=library [tag=thesis]
    "Has 10.1234/abcd been retracted?"                action=retraction id=10.1234/abcd
    "How did the reference check go?"                 action=status

For every reference it finds the real record (Crossref, then OpenAlex; arXiv
and Semantic Scholar for preprints) and reports:

    ✔ verified          the paper exists and matches (title, year, first author)
    ≈ check details     a close match, but the year / author / title differ
    ✘ not found         nothing like it exists: a typo, or a reference that
                        was invented (AI-written drafts do this a lot)
    ⚠ retracted / corrected / expression of concern  (Crossref + Retraction Watch)
    ↑ published since   a preprint you cite now has a journal version to cite

The report is shown on screen and saved to "Papers/Reference checks/".
Reads .bib, .txt, .md, .docx and .pdf (the references section of a paper).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import outcome
from plugins import _scholar as sch

_state = {"busy": False, "done": 0, "total": 0, "last": "", "report": ""}
_lock = threading.Lock()
MAX_REFS = 150
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"a", "an", "the", "of", "and", "in", "on", "for", "to", "with", "by", "from", "at", "is", "via", "its"}


# ── reading reference lists (pure) ───────────────────────────────────────────

def _bib_field(body: str, name: str) -> str:
    m = re.search(rf"\b{name}\s*=\s*(\{{(?:[^{{}}]|\{{[^{{}}]*\}})*\}}|\"[^\"]*\"|\d+)", body, re.I)
    if not m:
        return ""
    v = m.group(1).strip()
    if v[:1] in "{\"":
        v = v[1:-1]
    return re.sub(r"[{}]", "", re.sub(r"\s+", " ", v)).strip()


def parse_bib(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)(?=\n\s*@\w+\s*\{|\Z)", text, re.S):
        if m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        body = m.group(3)
        title = _bib_field(body, "title")
        authors = [a.strip() for a in re.split(r"\s+and\s+", _bib_field(body, "author")) if a.strip()]
        first = authors[0].split(",")[0].strip() if authors and "," in authors[0] else \
            (authors[0].split()[-1] if authors else "")
        doi = sch.clean_doi(_bib_field(body, "doi"))
        arx = _bib_field(body, "eprint") if "arxiv" in body.lower() else ""
        out.append({"raw": f"{first} ({_bib_field(body, 'year')}). {title}", "key": m.group(2), "title": title,
                    "year": _int(_bib_field(body, "year")), "first_author": first, "doi": doi, "arxiv": arx})
    return out


def _int(v) -> int | None:
    m = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(v or ""))
    return int(m.group(1)) if m else None


def references_section(text: str) -> str:
    """The part after a 'References' / 'Bibliography' heading, when there is one."""
    m = None
    for m in re.finditer(r"(?im)^\s*(?:\d+\.?\s*)?(references|bibliography|works cited|literature cited|"
                         r"reference list)\s*:?\s*$", text):
        pass
    return text[m.end():] if m else text


def split_refs(text: str) -> list[str]:
    body = references_section(text).strip()
    if re.search(r"(?m)^\s*\[\d+\]", body):
        parts = re.split(r"(?m)^\s*\[\d+\]\s*", body)
    elif len(re.findall(r"(?m)^\s*\d{1,3}\.\s+\S", body)) >= 2:
        parts = re.split(r"(?m)^\s*\d{1,3}\.\s+", body)
    elif "\n\n" in body.strip():
        parts = re.split(r"\n\s*\n", body)
    else:
        # one per line, but join hanging lines (a line that doesn't start like a new reference)
        parts, cur = [], ""
        for ln in body.splitlines():
            if not ln.strip():
                continue
            starts_new = re.match(r"^\s*[A-Z][\w'\-]+,\s*(?:[A-Z]\.|[A-Z][a-z]+)", ln) or \
                re.match(r"^\s*[A-Z][\w'\-]+\s+[A-Z]{1,3}[,\s]", ln)
            if cur and starts_new:
                parts.append(cur)
                cur = ln.strip()
            else:
                cur = (cur + " " + ln.strip()).strip()
        if cur:
            parts.append(cur)
    out = [re.sub(r"\s+", " ", p).strip() for p in parts]
    return [p for p in out if len(p) > 25 and re.search(r"\b(1[89]\d{2}|20\d{2})\b|doi|arxiv", p, re.I)]


def parse_ref(raw: str) -> dict:
    kind, val = sch.identify(raw)
    first = ""
    m = re.match(r"\s*([A-Z][\w'\-]+(?:\s[A-Z][\w'\-]+)?)\s*,", raw) or re.match(r"\s*([A-Z][\w'\-]+)\s", raw)
    if m:
        first = m.group(1)
    title = ""
    q = re.search(r"[\"“]([^\"”]{12,})[\"”]", raw)
    if q:
        title = q.group(1)
    else:
        after_year = re.split(r"\(\s*(?:1[89]\d{2}|20\d{2})[a-z]?\s*\)\.?", raw, maxsplit=1)
        if len(after_year) == 2:
            title = after_year[1].strip().split(". ")[0]
    return {"raw": raw, "title": title.strip(" .,"), "year": _int(raw), "first_author": first,
            "doi": val if kind == "doi" else "", "arxiv": val if kind == "arxiv" else ""}


def read_source(path: str) -> tuple[list[dict], str]:
    """(references, error) from a file."""
    f = Path(str(path).strip().strip('"')).expanduser()
    if not f.exists():
        return [], f"no file at {f}"
    ext = f.suffix.lower()
    try:
        if ext == ".bib":
            return parse_bib(f.read_text(encoding="utf-8", errors="replace")), ""
        if ext == ".pdf":
            text = sch.pdf_text(f, max_chars=400_000)
        elif ext == ".docx":
            import docx
            text = "\n".join(p.text for p in docx.Document(str(f)).paragraphs)
        else:
            text = f.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return [], f"couldn't read {f.name} ({type(e).__name__})"
    return [parse_ref(r) for r in split_refs(text)], ""


# ── matching (pure) ──────────────────────────────────────────────────────────

def _toks(s: str) -> list[str]:
    return [w for w in _WORD.findall(str(s or "").lower()) if w not in _STOP]


def title_match(candidate_title: str, ref: dict) -> float:
    """How well a real title matches a reference: 1.0 = every word of it is there, in order."""
    ct = _toks(candidate_title)
    if not ct:
        return 0.0
    if ref.get("title"):
        a, b = " ".join(ct), " ".join(_toks(ref["title"]))
        return difflib.SequenceMatcher(None, a, b).ratio()
    hay = set(_toks(ref.get("raw", "")))
    return sum(1 for w in ct if w in hay) / len(ct)


def judge(ref: dict, cand: dict | None) -> dict:
    """Verdict for one reference against the best real record."""
    if not cand:
        return {"verdict": "not found", "why": "no paper like this exists in Crossref or OpenAlex"}
    score = title_match(cand.get("title", ""), ref)
    issues = []
    if ref.get("year") and cand.get("year") and abs(int(ref["year"]) - int(cand["year"])) > 1:
        issues.append(f"year {ref['year']} vs {cand['year']}")
    fa = (ref.get("first_author") or "").lower()
    names = " ".join(cand.get("authors") or []).lower()
    if fa and names and fa.split()[-1] not in names:
        issues.append(f"first author '{ref['first_author']}' not among the authors")
    if score < 0.6:
        return {"verdict": "not found", "why": f"closest real paper is '{cand.get('title', '')[:90]}'"}
    if score < 0.85:
        issues.insert(0, "title differs")
    return {"verdict": "check details" if issues else "verified", "why": "; ".join(issues)}


# ── checking (network) ───────────────────────────────────────────────────────

def _candidates(ref: dict) -> list[dict]:
    if ref.get("doi"):
        try:
            d = sch._get(f"{sch.CROSSREF}/works/{sch.quote(ref['doi'], safe='/:;()')}", sch._polite({}))
            p = sch.from_crossref((d or {}).get("message") or {})
            if p:
                return [p]
        except Exception as e:
            print(f"[reference_check] doi {ref['doi']}: {e}")
        p = sch.lookup(ref["doi"])
        return [p] if p else []
    if ref.get("arxiv"):
        p = sch.lookup("arXiv:" + ref["arxiv"])
        return [p] if p else []
    q = ref.get("raw") or ref.get("title")
    out = []
    try:
        d = sch._get(sch.CROSSREF + "/works", sch._polite({
            "query.bibliographic": q[:300], "rows": 3,
            "select": "DOI,title,author,issued,container-title,is-referenced-by-count,URL,type"})) or {}
        out += [p for p in (sch.from_crossref(i) for i in (d.get("message") or {}).get("items") or []) if p]
    except Exception as e:
        print(f"[reference_check] crossref: {e}")
    if not out or max(title_match(c["title"], ref) for c in out) < 0.85:
        try:
            out += sch.search_openalex(ref.get("title") or q[:200], 3)
        except Exception as e:
            print(f"[reference_check] openalex: {e}")
    return out


def check_one(ref: dict) -> dict:
    try:
        cands = _candidates(ref)
    except Exception as e:
        return {**ref, "verdict": "unchecked", "why": f"lookup failed ({str(e)[:60]})"}
    best = max(cands, key=lambda c: title_match(c.get("title", ""), ref)) if cands else None
    if ref.get("doi") and cands:
        best = cands[0]
        if ref.get("title") and title_match(best.get("title", ""), ref) < 0.6:
            return {**ref, "verdict": "check details", "match": best,
                    "why": f"the DOI belongs to a different paper: '{best.get('title', '')[:90]}'"}
    elif ref.get("doi") and not cands:
        return {**ref, "verdict": "not found", "why": "that DOI does not exist"}
    res = {**ref, **judge(ref, best), "match": best}
    if res["verdict"] == "not found":
        return res
    doi = (best or {}).get("doi") or ref.get("doi")
    if doi:
        try:
            ups = sch.updates_for(doi)
            bad = [u for u in ups if any(w in u["type"] for w in ("retract", "withdraw", "concern", "removal"))]
            if bad or ups:
                res["updates"] = ups
                res["flag"] = bad[0]["type"] if bad else ups[0]["type"]
        except Exception as e:
            print(f"[reference_check] updates {doi}: {e}")
    arx = (best or {}).get("arxiv") or ref.get("arxiv")
    if arx and not ref.get("doi"):
        try:
            p = sch.lookup("arXiv:" + arx)
            if p and p.get("doi") and not p["doi"].startswith("10.48550"):
                res["published"] = {"doi": p["doi"], "venue": p.get("venue", "")}
        except Exception as e:
            print(f"[reference_check] preprint {arx}: {e}")
    return res


ICON = {"verified": "✔", "check details": "≈", "not found": "✘", "unchecked": "?"}


def report_text(results: list[dict], source: str) -> str:
    counts: dict[str, int] = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    flagged = [r for r in results if r.get("flag")]
    moved = [r for r in results if r.get("published")]
    head = [f"# Reference check — {source}", "", f"{dt.datetime.now():%Y-%m-%d %H:%M} · {len(results)} references: "
            + ", ".join(f"{v} {k}" for k, v in counts.items())
            + (f", {len(flagged)} with a retraction/correction notice" if flagged else "")
            + (f", {len(moved)} preprints now published" if moved else ""), ""]
    order = {"not found": 0, "check details": 1, "unchecked": 2, "verified": 3}
    body = []
    for i, r in sorted(enumerate(results, 1), key=lambda x: (0 if x[1].get("flag") else 1, order.get(x[1]["verdict"], 9))):
        line = f"{ICON.get(r['verdict'], '?')} [{i}] {r['raw'][:220]}"
        if r.get("flag"):
            line += f"\n   ⚠ {r['flag'].upper()} — notice {r['updates'][0].get('notice', '')}"
        if r.get("why"):
            line += f"\n   {r['why']}"
        m = r.get("match") or {}
        if r["verdict"] != "not found" and m.get("doi") and not r.get("doi"):
            line += f"\n   DOI: {m['doi']}"
        if r.get("published"):
            line += f"\n   ↑ published since: doi {r['published']['doi']} {r['published'].get('venue', '')}".rstrip()
        body.append(line)
    return "\n".join(head + body) + "\n"


def _library_refs(tag: str) -> list[dict]:
    from plugins import citations
    data = citations.store.load(citations.FILE, citations.EMPTY)
    out = []
    for e in data["entries"]:
        if tag and tag.lower() not in [t.lower() for t in e.get("tags") or []]:
            continue
        a = (e.get("author") or [{}])[0]
        first = a.get("family") or a.get("literal") or ""
        year = ((e.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        out.append({"raw": f"{first} ({year}). {e.get('title', '')}", "key": e.get("citekey"), "title": e.get("title", ""),
                    "year": year, "first_author": first, "doi": (e.get("DOI") or "").lower(),
                    "arxiv": e.get("arxiv", "")})
    return out


def _job(refs: list[dict], source: str, player) -> None:
    try:
        results: list[dict] = [None] * len(refs)   # type: ignore

        def one(i):
            results[i] = check_one(refs[i])
            _state["done"] += 1
        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(one, range(len(refs))))
        text = report_text(results, source)
        try:
            from plugins.paper_finder import papers_root
            folder = papers_root() / "Reference checks"
            folder.mkdir(parents=True, exist_ok=True)
            out = folder / f"{dt.datetime.now():%Y-%m-%d %H%M} {re.sub(r'[^\w .-]', '', source)[:40]}.md"
            out.write_text(text, encoding="utf-8")
            _state["report"] = str(out)
        except Exception as e:
            print(f"[reference_check] save: {e}")
        _state["last"] = text
        try:
            from core import addons
            if player is not None:
                player.show_content("REFERENCE CHECK", text)
            else:
                addons.show("REFERENCE CHECK", text)
            bad = sum(1 for r in results if r["verdict"] == "not found")
            fixes = sum(1 for r in results if r["verdict"] == "check details")
            flags = sum(1 for r in results if r.get("flag"))
            moved = sum(1 for r in results if r.get("published"))
            addons.notify("Reference check done",
                          f"{len(results)} checked: {bad} not found, {fixes} to fix, {flags} retraction/correction",
                          f"[SYSTEM] The reference check finished: {len(results)} references, {bad} could not be "
                          f"found anywhere (typos or invented), {fixes} need details fixed, {flags} have a "
                          f"retraction or correction notice, {moved} preprints have a published version. The report "
                          "is on screen. Tell the user in one or two sentences, worst news first.", asked=True)
        except Exception as e:
            print(f"[reference_check] notify: {e}")
    except Exception as e:
        print(f"[reference_check] job: {e}")
        try:
            from core import addons
            addons.notify("Reference check failed", str(e)[:160],
                          f"[SYSTEM] The reference check failed: {str(e)[:120]}. Tell the user in one sentence.",
                          kind="warning", asked=True)
        except Exception:
            pass
    finally:
        _state["busy"] = False


PLUGIN = {
    "name": "reference_check",
    "description": (
        "Verify a reference list: finds the real record of each reference (Crossref, OpenAlex, arXiv, Semantic "
        "Scholar) and flags references that don't exist (typos or invented by AI), wrong year/author/title or a "
        "DOI that points to another paper, retracted or corrected papers, and preprints that now have a "
        "published version to cite instead. Works on a file (.bib, .docx, .pdf, .md, .txt), pasted text, the "
        "clipboard, or the citation library (optionally one tag). Also answers 'has this paper been retracted?'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "check | retraction | status"},
            "path": {"type": "STRING", "description": "check: a file with the references"},
            "text": {"type": "STRING", "description": "check: pasted references"},
            "source": {"type": "STRING", "description": "check: 'clipboard' or 'library'"},
            "tag": {"type": "STRING", "description": "check source=library: only this citation tag"},
            "id": {"type": "STRING", "description": "retraction: a DOI"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Verify a reference list: invented refs, wrong details, retractions, published preprints.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "check").lower().strip()
    try:
        if action == "status":
            if _state["busy"]:
                return outcome.done("reference check status", running=True,
                                    checked=f"{_state['done']}/{_state['total']}")
            return outcome.done("reference check status", running=False, last_report=_state["report"] or None)
        if action == "retraction":
            kind, doi = sch.identify(p.get("id") or p.get("text") or "")
            if kind != "doi":
                return outcome.ask("retraction check", "Which DOI?")
            ups = sch.updates_for(doi)
            if not ups:
                return outcome.done("retraction check", doi=doi, notices=0,
                                    note="Crossref (incl. Retraction Watch data) has no retraction or correction")
            return outcome.done("retraction check", doi=doi, notices=len(ups),
                                types=", ".join(sorted({u["type"] for u in ups})),
                                notice_doi=ups[0].get("notice"))
        if action != "check":
            return outcome.failed("reference check", f"unknown action {action}")

        src = str(p.get("source") or "").lower().strip()
        refs, err, label = [], "", "pasted list"
        if p.get("path"):
            refs, err = read_source(str(p["path"]))
            label = Path(str(p["path"]).strip('"')).name
        elif src == "library":
            tag = str(p.get("tag") or "").strip()
            refs, label = _library_refs(tag), f"library{' · ' + tag if tag else ''}"
        else:
            text = str(p.get("text") or "")
            if not text.strip() and src in ("clipboard", "", "paste"):
                try:
                    import pyperclip
                    text = pyperclip.paste() or ""
                    label = "clipboard"
                except Exception:
                    text = ""
            if "@" in text and re.search(r"@\w+\s*\{", text):
                refs = parse_bib(text)
            else:
                refs = [parse_ref(r) for r in split_refs(text)]
        if err:
            return outcome.failed("reference check", err)
        if not refs:
            return outcome.ask("reference check", "I couldn't find any references there. Give me a file, paste "
                               "them, or copy them and say 'check the clipboard'.")
        refs = refs[:MAX_REFS]
        with _lock:
            if _state["busy"]:
                return outcome.failed("reference check", "a check is already running; ask for its status")
            _state.update(busy=True, done=0, total=len(refs))
        threading.Thread(target=_job, args=(refs, label, player), daemon=True, name="reference-check").start()
        return outcome.started("reference check", references=len(refs), source=label,
                               note=f"about {max(1, len(refs) // 6)} minute(s); the report appears on screen")
    except Exception as e:
        _state["busy"] = False
        return outcome.failed("reference check", f"{type(e).__name__}: {str(e)[:160]}")
