"""
plugins/_scholar.py — one shape for papers from five free scholarly APIs.

    Semantic Scholar  search, TLDRs, references / cited-by, "papers like this"
    OpenAlex          search, open-access links, counts per year, top authors
    Crossref          the DOI registry: search, retractions and corrections
    arXiv             preprints (through plugins/arxiv_watch, which is polite)
    Unpaywall         a legal free copy of a paywalled DOI

Every function that parses a response is pure, so the tests feed it canned
JSON. Every network call goes through `_get`, which the tests replace.

A paper is a plain dict:

    {"title", "authors": [str], "year": int|None, "venue", "doi", "arxiv",
     "s2": Semantic Scholar id, "openalex": "W…", "abstract", "tldr",
     "cited": int, "pdf": url or "", "url", "sources": [str]}

Optional settings (plugin settings "paper_finder", synced between PCs):
    email            sent to Unpaywall (required by it), OpenAlex and Crossref
                     (their "polite pool"). Without it Unpaywall is skipped.
    s2_api_key       Semantic Scholar key: fewer "too many requests" answers.
    openalex_api_key OpenAlex key: OpenAlex gives keyless callers a small
                     daily budget, a free key ten times more.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

NAMESPACE = "paper_finder"
UA = "JARVIS-paper-finder/1.0 (personal research assistant)"
TIMEOUT = 12

S2 = "https://api.semanticscholar.org/graph/v1"
S2_REC = "https://api.semanticscholar.org/recommendations/v1"
S2_FIELDS = ("paperId,title,abstract,year,venue,authors,externalIds,citationCount,"
             "openAccessPdf,tldr,url")
S2_LIST_FIELDS = "paperId,title,abstract,year,venue,authors,externalIds,citationCount,openAccessPdf,url"
OPENALEX = "https://api.openalex.org"
CROSSREF = "https://api.crossref.org"
UNPAYWALL = "https://api.unpaywall.org/v2"

_s2_lock = threading.Lock()
_s2_last = 0.0
S2_GAP = 1.1          # keyless Semantic Scholar: about one request a second


# ── settings ─────────────────────────────────────────────────────────────────

def setting(key: str, default: str = "") -> str:
    try:
        from memory.config_manager import get_plugin_setting
        return str(get_plugin_setting(NAMESPACE, key, default) or default).strip()
    except Exception:
        return default


# ── network (replaced in tests) ──────────────────────────────────────────────

class HttpError(RuntimeError):
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} from {url.split('/')[2] if '//' in url else url}")
        self.status = status


def _get(url: str, params: dict | None = None, headers: dict | None = None, timeout: float = TIMEOUT):
    """JSON from a GET. None on 404. Raises HttpError / requests errors otherwise."""
    import requests
    r = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": UA, **(headers or {})})
    if r.status_code == 404:
        return None
    if r.status_code >= 400:
        raise HttpError(r.status_code, url)
    return r.json()


def _s2_get(path: str, params: dict | None = None, base: str = S2):
    global _s2_last
    key = setting("s2_api_key")
    with _s2_lock:
        if not key:
            wait = S2_GAP - (time.monotonic() - _s2_last)
            if wait > 0:
                time.sleep(wait)
        try:
            return _get(base + path, params, headers={"x-api-key": key} if key else None)
        finally:
            _s2_last = time.monotonic()


def _polite(params: dict, key_name: str = "") -> dict:
    out = dict(params)
    email = setting("email")
    if email:
        out["mailto"] = email
    if key_name:
        k = setting(key_name)
        if k:
            out["api_key"] = k
    return out


# ── identifiers ──────────────────────────────────────────────────────────────

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_ARXIV = re.compile(r"(?:arxiv[:\s]*|arxiv\.org/(?:abs|pdf)/)?\b(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?\b",
                    re.I)


def clean_doi(s: str) -> str:
    s = str(s or "").strip()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s.rstrip(".,;:)]}'\"").lower()


def identify(text: str) -> tuple[str, str]:
    """('doi', '10.x/y') | ('arxiv', '2101.00001') | ('', '')."""
    t = str(text or "").strip()
    m = _DOI.search(t)
    if m and "arxiv.org" not in t.lower():
        d = clean_doi(m.group(1))
        if d.startswith("10.48550/arxiv."):
            return "arxiv", d[len("10.48550/arxiv."):]
        return "doi", d
    m = _ARXIV.search(t)
    if m and ("arxiv" in t.lower() or re.fullmatch(r"\s*\d{4}\.\d{4,5}(v\d+)?\s*", t)):
        return "arxiv", m.group(1)
    return "", ""


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(t or "").lower())[:90]


def key_of(p: dict) -> str:
    if p.get("doi"):
        return "doi:" + p["doi"].lower()
    if p.get("arxiv"):
        return "arxiv:" + p["arxiv"]
    return "t:" + norm_title(p.get("title", ""))


def _blank(**kw) -> dict:
    p = {"title": "", "authors": [], "year": None, "venue": "", "doi": "", "arxiv": "", "s2": "",
         "openalex": "", "abstract": "", "tldr": "", "cited": 0, "pdf": "", "url": "", "sources": []}
    p.update({k: v for k, v in kw.items() if v not in (None, "")})
    return p


def _ws(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _strip_tags(s: str) -> str:
    return _ws(re.sub(r"<[^>]+>", " ", str(s or "")))


# ── parsers (pure) ───────────────────────────────────────────────────────────

def from_s2(d: dict) -> dict | None:
    if not isinstance(d, dict) or not d.get("title"):
        return None
    ext = d.get("externalIds") or {}
    oa = d.get("openAccessPdf") or {}
    arx = str(ext.get("ArXiv") or "")
    pdf = str(oa.get("url") or "") or (f"https://arxiv.org/pdf/{arx}" if arx else "")
    return _blank(title=_ws(d["title"]), authors=[_ws(a.get("name")) for a in d.get("authors") or [] if a.get("name")],
                  year=d.get("year"), venue=_ws(d.get("venue")), doi=clean_doi(ext.get("DOI") or ""), arxiv=arx,
                  s2=d.get("paperId") or "", abstract=_ws(d.get("abstract")),
                  tldr=_ws((d.get("tldr") or {}).get("text")), cited=int(d.get("citationCount") or 0), pdf=pdf,
                  url=d.get("url") or "", sources=["semantic scholar"])


def openalex_abstract(inv) -> str:
    if not isinstance(inv, dict):
        return ""
    words: dict[int, str] = {}
    for w, idxs in inv.items():
        for i in idxs or []:
            words[int(i)] = w
    return " ".join(words[i] for i in sorted(words))


def from_openalex(w: dict) -> dict | None:
    if not isinstance(w, dict) or not (w.get("title") or w.get("display_name")):
        return None
    arx, pdf = "", ""
    best = w.get("best_oa_location") or {}
    pdf = str(best.get("pdf_url") or "")
    for loc in w.get("locations") or []:
        m = re.search(r"arxiv\.org/(?:abs|pdf)/([\w.\-/]+?)(?:v\d+)?(?:\.pdf)?$",
                      str((loc or {}).get("landing_page_url") or ""))
        if m:
            arx = m.group(1)
        if not pdf and (loc or {}).get("pdf_url"):
            pdf = str(loc["pdf_url"])
    if not pdf and arx:
        pdf = f"https://arxiv.org/pdf/{arx}"
    venue = ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    return _blank(title=_ws(w.get("title") or w.get("display_name")),
                  authors=[_ws((a.get("author") or {}).get("display_name")) for a in w.get("authorships") or []
                           if (a.get("author") or {}).get("display_name")],
                  year=w.get("publication_year"), venue=_ws(venue), doi=clean_doi(w.get("doi") or ""), arxiv=arx,
                  openalex=str(w.get("id") or "").rsplit("/", 1)[-1],
                  abstract=openalex_abstract(w.get("abstract_inverted_index")),
                  cited=int(w.get("cited_by_count") or 0), pdf=pdf,
                  url=(w.get("primary_location") or {}).get("landing_page_url") or w.get("id") or "",
                  sources=["openalex"])


def from_crossref(it: dict) -> dict | None:
    if not isinstance(it, dict):
        return None
    title = _ws((it.get("title") or [""])[0] if isinstance(it.get("title"), list) else it.get("title"))
    if not title:
        return None
    year = None
    for k in ("issued", "published-print", "published-online", "created"):
        parts = ((it.get(k) or {}).get("date-parts") or [[None]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    authors = []
    for a in it.get("author") or []:
        name = _ws(f"{a.get('given', '')} {a.get('family', '')}") or _ws(a.get("name"))
        if name:
            authors.append(name)
    ct = it.get("container-title") or []
    # No PDF from Crossref: publisher links are usually paywalled; Unpaywall decides what is free.
    return _blank(title=title, authors=authors, year=year, venue=_ws(ct[0] if ct else ""),
                  doi=clean_doi(it.get("DOI") or ""), abstract=_strip_tags(it.get("abstract")),
                  cited=int(it.get("is-referenced-by-count") or 0),
                  url=it.get("URL") or "", sources=["crossref"])


def from_arxiv(a: dict) -> dict | None:
    if not isinstance(a, dict) or not a.get("title"):
        return None
    year = int(str(a.get("published") or "0")[:4] or 0) or None
    return _blank(title=a["title"], authors=list(a.get("authors") or []), year=year, venue="arXiv",
                  arxiv=a.get("id", ""), abstract=a.get("summary", ""), pdf=f"https://arxiv.org/pdf/{a.get('id')}",
                  url=a.get("url") or f"https://arxiv.org/abs/{a.get('id')}", sources=["arxiv"])


def from_unpaywall(d: dict) -> dict:
    """{'is_oa', 'pdf', 'landing', 'status', 'version'} from an Unpaywall record."""
    d = d if isinstance(d, dict) else {}
    best = d.get("best_oa_location") or {}
    pdf = best.get("url_for_pdf") or ""
    if not pdf:
        for loc in d.get("oa_locations") or []:
            if loc.get("url_for_pdf"):
                best, pdf = loc, loc["url_for_pdf"]
                break
    return {"is_oa": bool(d.get("is_oa")), "pdf": pdf or "", "landing": best.get("url") or "",
            "status": d.get("oa_status") or "", "version": best.get("version") or "",
            "host": best.get("host_type") or ""}


# ── merging and ranking ──────────────────────────────────────────────────────

def merge_into(a: dict, b: dict) -> dict:
    """Fill a's gaps from b (same paper, other source)."""
    for k in ("doi", "arxiv", "s2", "openalex", "venue", "tldr", "pdf", "url", "year"):
        if not a.get(k) and b.get(k):
            a[k] = b[k]
    if len(b.get("abstract") or "") > len(a.get("abstract") or ""):
        a["abstract"] = b["abstract"]
    if len(b.get("authors") or []) > len(a.get("authors") or []):
        a["authors"] = b["authors"]
    a["cited"] = max(int(a.get("cited") or 0), int(b.get("cited") or 0))
    a["sources"] = list(dict.fromkeys((a.get("sources") or []) + (b.get("sources") or [])))
    return a


def merge(lists: list[list[dict]]) -> list[dict]:
    """De-duplicate across sources (DOI, arXiv id, then title) and rank.

    Rank = reciprocal-rank fusion of each source's own relevance order, plus a
    small bonus for citations, for being found by several sources and for a
    free PDF. A paper three engines agree on beats one engine's 1st hit."""
    by: dict[str, dict] = {}
    alias: dict[str, str] = {}
    score: dict[str, float] = {}
    for lst in lists:
        for rank, p in enumerate(lst or []):
            if not p or not p.get("title"):
                continue
            ids = [x for x in ("doi:" + p["doi"] if p.get("doi") else "",
                               "arxiv:" + p["arxiv"] if p.get("arxiv") else "",
                               "t:" + norm_title(p["title"])) if x]
            hit = next((alias[i] for i in ids if i in alias), None)
            if hit is None:
                hit = ids[0]
                by[hit] = dict(p)
                score[hit] = 0.0
            else:
                merge_into(by[hit], p)
            for i in ids:
                alias[i] = hit
            score[hit] += 1.0 / (rank + 8)
    out = []
    for k, p in by.items():
        s = score[k] + 0.02 * math.log10(1 + int(p.get("cited") or 0)) \
            + 0.01 * (len(p.get("sources") or []) - 1) + (0.005 if p.get("pdf") else 0)
        out.append((s, p))
    out.sort(key=lambda x: -x[0])
    return [p for _, p in out]


def in_years(p: dict, since: int | None, until: int | None) -> bool:
    y = p.get("year")
    if not y:
        return True
    return (since is None or y >= since) and (until is None or y <= until)


# ── searches ─────────────────────────────────────────────────────────────────

def search_s2(q: str, n: int, since=None, until=None, oa_only=False) -> list[dict]:
    params = {"query": q, "limit": min(100, n), "fields": S2_FIELDS.replace(",tldr", "")}
    if since or until:
        params["year"] = f"{since or ''}-{until or ''}"
    if oa_only:
        params["openAccessPdf"] = ""
    d = _s2_get("/paper/search", params) or {}
    return [p for p in (from_s2(x) for x in d.get("data") or []) if p]


def search_openalex(q: str, n: int, since=None, until=None, oa_only=False) -> list[dict]:
    flt = []
    if since:
        flt.append(f"from_publication_date:{since}-01-01")
    if until:
        flt.append(f"to_publication_date:{until}-12-31")
    if oa_only:
        flt.append("is_oa:true")
    params = {"search": q, "per-page": min(50, n)}
    if flt:
        params["filter"] = ",".join(flt)
    d = _get(OPENALEX + "/works", _polite(params, "openalex_api_key")) or {}
    return [p for p in (from_openalex(w) for w in d.get("results") or []) if p]


def search_crossref(q: str, n: int, since=None, until=None, oa_only=False) -> list[dict]:
    params = {"query.bibliographic": q, "rows": min(40, n),
              "select": "DOI,title,author,issued,container-title,is-referenced-by-count,abstract,URL,type"}
    flt = []
    if since:
        flt.append(f"from-pub-date:{since}")
    if until:
        flt.append(f"until-pub-date:{until}")
    if flt:
        params["filter"] = ",".join(flt)
    d = _get(CROSSREF + "/works", _polite(params)) or {}
    return [p for p in (from_crossref(i) for i in (d.get("message") or {}).get("items") or []) if p]


def search_arxiv(q: str, n: int, since=None, until=None, oa_only=False) -> list[dict]:
    from plugins import arxiv_watch
    papers = arxiv_watch.parse_feed(arxiv_watch._http_get(
        {"search_query": arxiv_watch.build_query(q), "max_results": min(50, n), "sortBy": "relevance"}))
    return [p for p in (from_arxiv(a) for a in papers) if p]


SOURCES = {"semantic scholar": search_s2, "openalex": search_openalex,
           "crossref": search_crossref, "arxiv": search_arxiv}


def search_all(q: str, n: int = 15, since=None, until=None, oa_only=False,
               sources: list[str] | None = None) -> tuple[list[dict], dict]:
    """Every source at once. (merged ranked papers, {source: count or 'error: …'})."""
    names = [s for s in (sources or list(SOURCES)) if s in SOURCES]
    report: dict[str, object] = {}
    lists: list[list[dict]] = []
    per = max(10, n)

    def one(name):
        try:
            return name, SOURCES[name](q, per, since, until, oa_only)
        except Exception as e:
            return name, e

    with ThreadPoolExecutor(max_workers=len(names) or 1) as ex:
        for name, got in ex.map(one, names):
            if isinstance(got, Exception):
                report[name] = f"error: {str(got)[:80]}"
            else:
                report[name] = len(got)
                lists.append(got)
    merged = [p for p in merge(lists) if in_years(p, since, until)]
    if oa_only:
        merged = [p for p in merged if p.get("pdf")]
    return merged[:n], report


# ── one paper, its neighbours ────────────────────────────────────────────────

def s2_id_for(p: dict) -> str:
    if p.get("s2"):
        return p["s2"]
    if p.get("doi"):
        return "DOI:" + p["doi"]
    if p.get("arxiv"):
        return "ARXIV:" + p["arxiv"]
    return ""


def lookup(ident: str) -> dict | None:
    """A paper from a DOI or arXiv id: Semantic Scholar first (TLDR), else OpenAlex/Crossref."""
    kind, val = identify(ident)
    if not kind:
        return None
    pid = ("DOI:" if kind == "doi" else "ARXIV:") + val
    try:
        p = from_s2(_s2_get("/paper/" + quote(pid, safe=":/"), {"fields": S2_FIELDS}) or {})
        if p:
            return p
    except Exception as e:
        print(f"[scholar] s2 lookup {pid}: {e}")
    if kind == "doi":
        try:
            p = from_openalex(_get(f"{OPENALEX}/works/doi:{val}", _polite({}, "openalex_api_key")) or {})
            if p:
                return p
        except Exception as e:
            print(f"[scholar] openalex lookup {val}: {e}")
        d = _get(f"{CROSSREF}/works/{quote(val, safe='/:;()')}", _polite({})) or {}
        return from_crossref(d.get("message") or {})
    from plugins import arxiv_watch
    got = arxiv_watch.fetch("", by_id=val)
    return from_arxiv(got[0]) if got else None


def references(p: dict, n: int = 50) -> list[dict]:
    pid = s2_id_for(p)
    if not pid:
        return []
    d = _s2_get(f"/paper/{quote(pid, safe=':/')}/references", {"fields": S2_LIST_FIELDS, "limit": min(100, n)}) or {}
    return [x for x in (from_s2(r.get("citedPaper") or {}) for r in d.get("data") or []) if x]


def cited_by(p: dict, n: int = 50) -> list[dict]:
    pid = s2_id_for(p)
    if not pid:
        return []
    d = _s2_get(f"/paper/{quote(pid, safe=':/')}/citations", {"fields": S2_LIST_FIELDS, "limit": min(100, n)}) or {}
    return [x for x in (from_s2(r.get("citingPaper") or {}) for r in d.get("data") or []) if x]


def citing_since(p: dict, since: dt.date) -> list[dict] | None:
    """Papers published since that day which cite this one. None when Semantic Scholar doesn't know the paper."""
    path = f"/paper/{quote(s2_id_for(p), safe=':/')}/citations"
    params = {"fields": S2_LIST_FIELDS + ",publicationDate", "limit": 1000, "publicationDateOrYear": f"{since}:"}
    try:
        d = _s2_get(path, params)
    except HttpError as e:
        if e.status != 400:
            raise
        params.pop("publicationDateOrYear")                 # the date filter is newer than the endpoint
        d = _s2_get(path, params)
    if d is None:
        return None
    out = []
    for row in d.get("data") or []:
        raw = row.get("citingPaper") or {}
        q = from_s2(raw)
        day = str(raw.get("publicationDate") or "")
        if q and q["s2"] and (day >= since.isoformat() if day else (raw.get("year") or 0) >= since.year):
            out.append(q)
    return out


def similar(p: dict, n: int = 15) -> list[dict]:
    pid = s2_id_for(p)
    if not pid:
        return []
    d = _s2_get(f"/papers/forpaper/{quote(pid, safe=':/')}", {"fields": S2_LIST_FIELDS, "limit": min(50, n)},
                base=S2_REC) or {}
    return [x for x in (from_s2(r) for r in d.get("recommendedPapers") or []) if x]


def unpaywall(doi: str) -> dict | None:
    """Where a free, legal copy of this DOI lives. None when no email is set."""
    email = setting("email")
    if not email or not doi:
        return None
    d = _get(f"{UNPAYWALL}/{quote(clean_doi(doi), safe='/:;()')}", {"email": email})
    return from_unpaywall(d) if d else {"is_oa": False, "pdf": "", "landing": "", "status": "unknown doi",
                                        "version": "", "host": ""}


def updates_for(doi: str) -> list[dict]:
    """Retractions, corrections and expressions of concern that Crossref (which
    now carries the Retraction Watch data) records against this DOI."""
    doi = clean_doi(doi)
    if not doi:
        return []
    out = []
    d = _get(CROSSREF + "/works", _polite({"filter": f"updates:{doi}", "rows": 20,
                                           "select": "DOI,update-to,title"})) or {}
    for it in (d.get("message") or {}).get("items") or []:
        for u in it.get("update-to") or []:
            if clean_doi(u.get("DOI")) == doi:
                out.append({"type": str(u.get("type") or "update").lower(), "notice": clean_doi(it.get("DOI")),
                            "date": "-".join(str(x) for x in ((u.get("updated") or {}).get("date-parts") or [[]])[0])})
    rec = _get(f"{CROSSREF}/works/{quote(doi, safe='/:;()')}", _polite({})) or {}
    for u in (rec.get("message") or {}).get("updated-by") or []:
        t = str(u.get("type") or "update").lower()
        if not any(x["type"] == t for x in out):
            out.append({"type": t, "notice": clean_doi(u.get("DOI")),
                        "date": "-".join(str(x) for x in ((u.get("updated") or {}).get("date-parts") or [[]])[0])})
    return out


def year_counts(q: str, since: int | None = None) -> list[tuple[int, int]]:
    """[(year, works)] for a topic, from OpenAlex's group_by (one request)."""
    params = {"search": q, "group_by": "publication_year"}
    if since:
        params["filter"] = f"from_publication_date:{since}-01-01"
    d = _get(OPENALEX + "/works", _polite(params, "openalex_api_key")) or {}
    out = []
    for g in d.get("group_by") or []:
        try:
            out.append((int(g["key"]), int(g["count"])))
        except Exception:
            pass
    return sorted(out)


def top_authors(q: str, n: int = 10) -> list[tuple[str, int]]:
    d = _get(OPENALEX + "/works", _polite({"search": q, "group_by": "authorships.author.id"},
                                          "openalex_api_key")) or {}
    out = []
    for g in (d.get("group_by") or [])[:n]:
        name = g.get("key_display_name") or ""
        if name:
            out.append((name, int(g.get("count") or 0)))
    return out


def top_venues(q: str, n: int = 8) -> list[tuple[str, int]]:
    d = _get(OPENALEX + "/works", _polite({"search": q, "group_by": "primary_location.source.id"},
                                          "openalex_api_key")) or {}
    out = []
    for g in (d.get("group_by") or [])[:n]:
        name = g.get("key_display_name") or ""
        if name and name.lower() != "unknown":
            out.append((name, int(g.get("count") or 0)))
    return out


# ── PDFs ─────────────────────────────────────────────────────────────────────

MAX_PDF = 80 * 1024 * 1024


def fetch_pdf(url: str, timeout: float = 60) -> bytes:
    """The bytes of a PDF, or an error saying why not (a login page, too big…)."""
    import requests
    r = requests.get(url, timeout=timeout, stream=True, allow_redirects=True,
                     headers={"User-Agent": UA, "Accept": "application/pdf,*/*;q=0.5"})
    if r.status_code >= 400:
        raise HttpError(r.status_code, url)
    buf = bytearray()
    for chunk in r.iter_content(64 * 1024):
        buf += chunk
        if len(buf) > MAX_PDF:
            raise RuntimeError("the PDF is over 80 MB")
    data = bytes(buf)
    if not data.lstrip()[:5].startswith(b"%PDF"):
        raise RuntimeError("the link gave a web page, not a PDF (probably a paywall or a login)")
    return data


def pdf_text(path, max_chars: int = 120_000) -> str:
    try:
        import pdfplumber
        out, total = [], 0
        with pdfplumber.open(str(path)) as pdf:
            for page in pdf.pages[:80]:
                t = page.extract_text() or ""
                out.append(t)
                total += len(t)
                if total > max_chars:
                    break
        text = "\n".join(out).strip()
        if text:
            return text[:max_chars]
    except Exception as e:
        print(f"[scholar] pdfplumber: {e}")
    try:
        from PyPDF2 import PdfReader
        r = PdfReader(str(path))
        return "\n".join((pg.extract_text() or "") for pg in r.pages[:80])[:max_chars]
    except Exception as e:
        print(f"[scholar] PyPDF2: {e}")
        return ""
