"""
plugins/citations.py — a citation manager for research and essays.

    "Add 10.1103/PhysRevLett.116.061102 to my library"      action=add query=10.1103/PhysRevLett.116.061102
    "Save arxiv 2101.00001"                                 action=add query=2101.00001
    "Add the paper 'Attention is all you need'"             action=add query="Attention is all you need"
    "Cite the LIGO paper in APA" / "...in IEEE"             action=cite query=LIGO style=apa
    "Give me the BibTeX for abbott2016observation"          action=cite query=abbott2016observation style=bibtex
    "What's in my library?" / "find papers by Abbott"       action=list | action=search query=Abbott
    "Tag the LIGO paper 'thesis'"                           action=tag query=LIGO tag=thesis
    "Bibliography for my thesis tag in IEEE"                action=export tag=thesis style=ieee
    "Remove the LIGO paper"                                 action=remove query=LIGO

Kept in "JARVIS Life/Citations.json" beside the life profile, and every change
rewrites "JARVIS Library.bib" next to it, so LaTeX / Overleaf / Zotero can use
the same library directly.

WHY THE FETCH IS SYNCHRONOUS
    One add is at most two small HTTP requests (a Crossref search and, for
    DOIs, doi.org content negotiation), and the answer decides what the
    assistant says next: saved, not found, or "which of these did you mean?".
    A background thread could not ask that question. So the whole add runs
    under one hard 8-second budget: each request's timeout is whatever is
    left of it, and when it runs out the tool answers `failed` with that
    reason instead of hanging the turn.

Metadata from the network (titles, abstracts, author names) is someone
else's text, so it reaches the model inside outcome.untrusted().
"""
from __future__ import annotations

import datetime as dt
import difflib
import html
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from urllib.parse import quote

from core import outcome
from plugins import _life_store as store

FILE = "Citations.json"
BIB_FILE = "JARVIS Library.bib"
EMPTY = {"entries": []}

BUDGET_S = 8.0
_UA = "JARVIS-citations/1.0 (desktop assistant; python-requests)"
_STYLES = ("apa", "ieee", "bibtex")
_MAX_AUTHORS = 30          # stored; long collaborations keep first 19 + last (APA 7 needs both)

_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"]
_IEEE_MONTHS = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.",
                "Aug.", "Sep.", "Oct.", "Nov.", "Dec."]
_STOP = {"a", "an", "the", "on", "of", "in", "for", "to", "and", "with", "at", "by",
         "from", "is", "are", "via", "towards", "toward", "into", "as"}

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)
_ARXIV_NEW = re.compile(r"(?:arxiv[:\s]*|arxiv\.org/(?:abs|pdf)/)?\b(\d{4}\.\d{4,5})(v\d+)?\b", re.I)
_ARXIV_OLD = re.compile(r"(?:arxiv[:\s]*|arxiv\.org/(?:abs|pdf)/)\s*([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)


# ─────────────────────────────────────────────────────────────────────────────
#  Identifiers
# ─────────────────────────────────────────────────────────────────────────────
def parse_identifier(text: str) -> tuple[str, str]:
    """('doi', '10.x/y') | ('arxiv', '2101.00001') | ('title', text) | ('', '')."""
    t = str(text or "").strip()
    if not t:
        return "", ""
    m = _DOI_RE.search(t)
    if m and "arxiv.org" not in t.lower():
        doi = m.group(1).rstrip(".,;:)]}'")
        if doi.lower().startswith("10.48550/arxiv."):
            return "arxiv", doi.split(".", 2)[-1] if False else doi[len("10.48550/arXiv."):]
        return "doi", doi
    m = _ARXIV_OLD.search(t)
    if m:
        return "arxiv", m.group(1)
    m = _ARXIV_NEW.search(t)
    if m and (re.fullmatch(r"\s*(arxiv[:\s]*)?\d{4}\.\d{4,5}(v\d+)?\s*", t, re.I) or "arxiv" in t.lower()):
        return "arxiv", m.group(1)
    return "title", t


# ─────────────────────────────────────────────────────────────────────────────
#  Normalising metadata into one stored shape (CSL-JSON-ish)
# ─────────────────────────────────────────────────────────────────────────────
def _first(v) -> str:
    if isinstance(v, list):
        v = v[0] if v else ""
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _strip_tags(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(s or "")))).strip()


def _date_parts(csl: dict) -> list[int]:
    for k in ("issued", "published-print", "published-online", "published", "created"):
        parts = ((csl.get(k) or {}).get("date-parts") or [[None]])[0]
        parts = [int(p) for p in parts if isinstance(p, (int, str)) and str(p).isdigit()]
        if parts:
            return parts[:3]
    return []


def _authors(raw) -> tuple[list[dict], int]:
    out = []
    for a in raw or []:
        if not isinstance(a, dict):
            continue
        fam, giv, lit = (str(a.get(k) or "").strip() for k in ("family", "given", "literal"))
        if fam or giv:
            out.append({"family": fam or giv, "given": giv if fam else ""})
        elif lit:
            out.append({"literal": lit})
        elif a.get("name"):
            out.append({"literal": str(a["name"]).strip()})
    n = len(out)
    if n > _MAX_AUTHORS:
        out = out[:19] + [out[-1]]
    return out, n


def normalize(csl: dict, source: str = "") -> dict:
    """A CSL-JSON record (doi.org, Crossref) into the stored entry shape."""
    authors, count = _authors(csl.get("author"))
    if not authors:
        authors, count = _authors(csl.get("editor"))
    e = {
        "type": str(csl.get("type") or "article-journal"),
        "title": _strip_tags(_first(csl.get("title")))[:400],
        "author": authors,
        "author_count": count,
        "issued": {"date-parts": [_date_parts(csl)]},
        "container-title": _strip_tags(_first(csl.get("container-title")))[:200],
        "volume": _first(csl.get("volume"))[:20],
        "issue": _first(csl.get("issue"))[:20],
        "page": _first(csl.get("page") or csl.get("article-number"))[:30],
        "publisher": _first(csl.get("publisher"))[:120],
        "DOI": _first(csl.get("DOI")).lower()[:200],
        "URL": _first(csl.get("URL"))[:300],
        "abstract": _strip_tags(csl.get("abstract") or "")[:1500],
        "arxiv": _first(csl.get("arxiv"))[:40],
        "source": source,
        "tags": [],
        "added": dt.date.today().isoformat(),
    }
    if e["DOI"] and not e["URL"]:
        e["URL"] = "https://doi.org/" + e["DOI"]
    return e


_ATOM = "{http://www.w3.org/2005/Atom}"
_ARX = "{http://arxiv.org/schemas/atom}"


def _split_name(name: str) -> dict:
    name = re.sub(r"\s+", " ", name or "").strip()
    if not name:
        return {}
    if "," in name:
        fam, giv = name.split(",", 1)
        return {"family": fam.strip(), "given": giv.strip()}
    parts = name.split(" ")
    # Keep lowercase particles with the family name: "Ludwig van Beethoven".
    i = len(parts) - 1
    while i > 1 and parts[i - 1].lower() in ("van", "von", "de", "der", "den", "da", "di", "del", "la", "le"):
        i -= 1
    return {"family": " ".join(parts[i:]), "given": " ".join(parts[:i])}


def parse_arxiv_atom(xml_text: str) -> dict | None:
    """The first <entry> of an arXiv API answer as a stored entry, or None."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    entry = root.find(f"{_ATOM}entry")
    if entry is None:
        return None
    eid = (entry.findtext(f"{_ATOM}id") or "").strip()
    title = (entry.findtext(f"{_ATOM}title") or "").strip()
    if not eid or "api/errors" in eid or title.lower() == "error":
        return None
    m = re.search(r"arxiv\.org/abs/(.+?)(v\d+)?$", eid)
    arxiv_id = m.group(1) if m else eid
    published = (entry.findtext(f"{_ATOM}published") or "")[:10]
    parts = [int(x) for x in published.split("-") if x.isdigit()]
    names = [_split_name(a.findtext(f"{_ATOM}name") or "") for a in entry.findall(f"{_ATOM}author")]
    cat = entry.find(f"{_ARX}primary_category")
    csl = {
        "type": "article",
        "title": title,
        "author": [n for n in names if n],
        "issued": {"date-parts": [parts]},
        "container-title": "",
        "DOI": (entry.findtext(f"{_ARX}doi") or "").strip(),
        "URL": f"https://arxiv.org/abs/{arxiv_id}",
        "abstract": (entry.findtext(f"{_ATOM}summary") or "").strip(),
        "arxiv": arxiv_id,
        "publisher": "arXiv",
    }
    e = normalize(csl, source="arxiv")
    e["URL"] = f"https://arxiv.org/abs/{arxiv_id}"
    e["journal_ref"] = (entry.findtext(f"{_ARX}journal_ref") or "").strip()[:200]
    e["primary_class"] = cat.get("term", "") if cat is not None else ""
    return e


# ─────────────────────────────────────────────────────────────────────────────
#  Citekeys
# ─────────────────────────────────────────────────────────────────────────────
def _ascii(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()


def _year(e: dict) -> str:
    parts = ((e.get("issued") or {}).get("date-parts") or [[]])[0]
    return str(parts[0]) if parts else ""


def make_citekey(e: dict, taken) -> str:
    a = (e.get("author") or [{}])[0]
    fam = a.get("family") or a.get("literal") or "anon"
    fam = re.sub(r"[^a-z]", "", _ascii(fam.split()[-1] if a.get("literal") else fam).lower()) or "anon"
    words = [w for w in re.findall(r"[a-z0-9]+", _ascii(e.get("title", "")).lower()) if w not in _STOP]
    base = f"{fam}{_year(e) or 'nd'}{words[0] if words else ''}"[:60]
    taken = set(taken)
    if base not in taken:
        return base
    for i in range(26 * 27):
        suffix = chr(97 + i % 26) if i < 26 else chr(97 + i // 26 - 1) + chr(97 + i % 26)
        if base + suffix not in taken:
            return base + suffix
    return base + str(int(time.time()))


# ─────────────────────────────────────────────────────────────────────────────
#  Formatting
# ─────────────────────────────────────────────────────────────────────────────
def _initials(given: str, spaced: bool = True) -> str:
    out = []
    for word in (given or "").replace(".", ". ").split():
        sub = [p for p in word.split("-") if p]
        if not sub:
            continue
        out.append("-".join(p[0].upper() + "." for p in sub))
    return (" " if spaced else "").join(out)


def _apa_name(a: dict) -> str:
    if a.get("literal"):
        return a["literal"]
    ini = _initials(a.get("given", ""))
    return f"{a['family']}, {ini}" if ini else a["family"]


def _ieee_name(a: dict) -> str:
    if a.get("literal"):
        return a["literal"]
    ini = _initials(a.get("given", ""))
    return f"{ini} {a['family']}".strip()


def _truncated(e: dict) -> bool:
    return int(e.get("author_count") or 0) > len(e.get("author") or [])


def _doi_url(e: dict) -> str:
    if e.get("DOI"):
        return "https://doi.org/" + e["DOI"]
    if e.get("arxiv"):
        return "https://doi.org/10.48550/arXiv." + e["arxiv"]
    return e.get("URL", "")


def format_apa(e: dict) -> str:
    authors = e.get("author") or []
    names = [_apa_name(a) for a in authors]
    if _truncated(e) or len(names) > 20:
        who = ", ".join(names[:19]) + ", . . . " + names[-1]
    elif len(names) == 1:
        who = names[0]
    elif len(names) == 2:
        who = f"{names[0]}, & {names[1]}"
    elif names:
        who = ", ".join(names[:-1]) + ", & " + names[-1]
    else:
        who = ""
    year = _year(e) or "n.d."
    title = e.get("title", "").rstrip(".")
    if e.get("arxiv") and not e.get("container-title"):
        body = f"{title} (arXiv:{e['arxiv']}). arXiv."
    else:
        body = f"{title}."
        jour = e.get("container-title", "")
        if jour:
            jour_part = jour
            if e.get("volume"):
                jour_part += f", {e['volume']}"
                if e.get("issue"):
                    jour_part += f"({e['issue']})"
            if e.get("page"):
                jour_part += f", {e['page'].replace('-', '–')}"
            body += f" {jour_part}."
        elif e.get("publisher"):
            body += f" {e['publisher']}."
    head = f"{who.rstrip('.')}." if who and not who.endswith(".") else who
    start = f"{head} ({year}). " if head else f"{title}. ({year}). "
    if not head:
        body = body[len(title) + 1:].lstrip()
    link = _doi_url(e)
    return re.sub(r"\s+", " ", f"{start}{body} {link}").strip()


def format_ieee(e: dict, number: int | None = None) -> str:
    names = [_ieee_name(a) for a in e.get("author") or []]
    if _truncated(e) or len(names) > 6:
        who = f"{names[0]} et al." if names else ""
    elif len(names) <= 2:
        who = " and ".join(names)
    else:
        who = ", ".join(names[:-1]) + ", and " + names[-1]
    parts = ((e.get("issued") or {}).get("date-parts") or [[]])[0]
    year = str(parts[0]) if parts else "n.d."
    month = _IEEE_MONTHS[parts[1] - 1] + " " if len(parts) > 1 and 1 <= parts[1] <= 12 else ""
    title = e.get("title", "").rstrip(".")
    bits = [f"{who}," if who else "", f"“{title},”"]
    if e.get("arxiv") and not e.get("container-title"):
        bits.append(f"arXiv:{e['arxiv']}, {month}{year}.")
    else:
        if e.get("container-title"):
            bits.append(f"{e['container-title']},")
        if e.get("volume"):
            bits.append(f"vol. {e['volume']},")
        if e.get("issue"):
            bits.append(f"no. {e['issue']},")
        if e.get("page"):
            pg = e["page"].replace("-", "–")
            bits.append(f"{'pp.' if '–' in pg else 'Art. no.' if pg.isdigit() and len(pg) > 4 else 'p.'} {pg},")
        bits.append(f"{month}{year}" + (f", doi: {e['DOI']}." if e.get("DOI") else "."))
    text = re.sub(r"\s+", " ", " ".join(b for b in bits if b)).strip()
    return f"[{number}] {text}" if number else text


_TEX_ESC = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&", "%": r"\%", "$": r"\$",
            "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def tex_escape(s: str) -> str:
    return "".join(_TEX_ESC.get(ch, ch) for ch in str(s or ""))


def _bib_name(a: dict) -> str:
    if a.get("literal"):
        return "{" + tex_escape(a["literal"]) + "}"
    fam, giv = tex_escape(a.get("family", "")), tex_escape(a.get("given", ""))
    if " " in fam:
        fam = "{" + fam + "}"
    return f"{fam}, {giv}" if giv else fam


def format_bibtex(e: dict) -> str:
    is_arxiv = bool(e.get("arxiv")) and not e.get("container-title")
    kind = "misc" if is_arxiv else {"article-journal": "article", "journal-article": "article",
                                    "paper-conference": "inproceedings", "proceedings-article": "inproceedings",
                                    "book": "book", "chapter": "incollection", "book-chapter": "incollection",
                                    "thesis": "phdthesis", "report": "techreport"}.get(e.get("type", ""), "article")
    authors = [_bib_name(a) for a in e.get("author") or []]
    if _truncated(e):
        authors = authors[:-1] + ["others"]
    fields: list[tuple[str, str]] = []
    if authors:
        fields.append(("author", " and ".join(authors)))
    fields.append(("title", "{" + tex_escape(e.get("title", "")) + "}"))
    venue = {"article": "journal", "inproceedings": "booktitle", "incollection": "booktitle"}.get(kind)
    if venue and e.get("container-title"):
        fields.append((venue, tex_escape(e["container-title"])))
    if kind in ("book", "incollection", "techreport") and e.get("publisher"):
        fields.append(("publisher" if kind != "techreport" else "institution", tex_escape(e["publisher"])))
    parts = ((e.get("issued") or {}).get("date-parts") or [[]])[0]
    if parts:
        fields.append(("year", str(parts[0])))
        if len(parts) > 1 and 1 <= parts[1] <= 12:
            fields.append(("month", _MONTHS[parts[1] - 1][:3].lower()))
    for k, f in (("volume", "volume"), ("issue", "number")):
        if e.get(k):
            fields.append((f, tex_escape(e[k])))
    if e.get("page"):
        fields.append(("pages", tex_escape(e["page"]).replace("-", "--").replace("–", "--")))
    if e.get("arxiv"):
        fields += [("eprint", tex_escape(e["arxiv"])), ("archivePrefix", "arXiv")]
        if e.get("primary_class"):
            fields.append(("primaryClass", tex_escape(e["primary_class"])))
    if e.get("DOI"):
        fields.append(("doi", tex_escape(e["DOI"])))
    if e.get("URL"):
        fields.append(("url", e["URL"].replace("{", "%7B").replace("}", "%7D")))
    if e.get("tags"):
        fields.append(("keywords", tex_escape(", ".join(e["tags"]))))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@{kind}{{{e['citekey']},\n{body}\n}}"


def format_entry(e: dict, style: str, number: int | None = None) -> str:
    style = (style or "apa").lower()
    if style == "ieee":
        return format_ieee(e, number)
    if style == "bibtex":
        return format_bibtex(e)
    return format_apa(e)


def write_bib(data: dict) -> None:
    text = "% JARVIS Library — generated from Citations.json; edits here are overwritten.\n\n"
    text += "\n\n".join(format_bibtex(e) for e in data["entries"]) + "\n"
    with store.lock():
        p = store.path(BIB_FILE)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(text.encode("utf-8"))
        tmp.replace(p)


def _save(data: dict) -> None:
    store.save(FILE, data)
    try:
        write_bib(data)
    except Exception as e:
        print(f"[citations] could not write {BIB_FILE}: {e}")


# ─────────────────────────────────────────────────────────────────────────────
#  Network (each call gets whatever is left of the 8 s budget)
# ─────────────────────────────────────────────────────────────────────────────
class _Timeout(Exception):
    pass


def _left(deadline: float) -> float:
    rest = deadline - time.monotonic()
    if rest < 0.5:
        raise _Timeout()
    return rest


def _get(url: str, deadline: float, **kw):
    import requests
    headers = {"User-Agent": _UA, **kw.pop("headers", {})}
    try:
        return requests.get(url, headers=headers, timeout=(min(4.0, _left(deadline)), _left(deadline)), **kw)
    except requests.Timeout:
        raise _Timeout()


def fetch_doi(doi: str, deadline: float) -> dict | None:
    r = _get(f"https://doi.org/{quote(doi, safe='/:;()')}", deadline,
             headers={"Accept": "application/vnd.citationstyles.csl+json"})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    try:
        csl = r.json()
    except ValueError:
        raise RuntimeError("doi.org answered with something that is not citation data")
    return normalize(csl, source="doi")


def fetch_arxiv(arxiv_id: str, deadline: float) -> dict | None:
    r = _get("https://export.arxiv.org/api/query", deadline, params={"id_list": arxiv_id, "max_results": 1})
    r.raise_for_status()
    return parse_arxiv_atom(r.text)


def search_crossref(title: str, deadline: float) -> list[dict]:
    r = _get("https://api.crossref.org/works", deadline,
             params={"query.bibliographic": title, "rows": 3,
                     "select": "DOI,title,author,issued,published-print,published-online,container-title,"
                               "volume,issue,page,publisher,type,URL,abstract"})
    r.raise_for_status()
    return [normalize(i, source="crossref") for i in (r.json().get("message") or {}).get("items") or []]


def best_match(query: str, found: list[dict]) -> tuple[dict | None, float]:
    q = re.sub(r"\W+", " ", query.lower()).strip()
    scored = []
    for e in found:
        t = re.sub(r"\W+", " ", e.get("title", "").lower()).strip()
        if not t:
            continue
        r = difflib.SequenceMatcher(None, q, t).ratio()
        if q and (q in t or t in q) and min(len(q), len(t)) > 15:
            r = max(r, 0.9)
        scored.append((r, e))
    scored.sort(key=lambda x: -x[0])
    return (scored[0][1], scored[0][0]) if scored else (None, 0.0)


# ─────────────────────────────────────────────────────────────────────────────
#  Library lookups
# ─────────────────────────────────────────────────────────────────────────────
def _label(e: dict) -> str:
    a = (e.get("author") or [{}])[0]
    who = a.get("family") or a.get("literal") or "?"
    if (e.get("author_count") or 0) > 1:
        who += " et al."
    return f"{e['citekey']} — {who} ({_year(e) or 'n.d.'}) {e.get('title', '')[:90]}"


def _haystack(e: dict) -> str:
    names = " ".join(a.get("family") or a.get("literal") or "" for a in e.get("author") or [])
    return " ".join([e.get("citekey", ""), e.get("title", ""), names, e.get("container-title", ""),
                     e.get("DOI", ""), e.get("arxiv", ""), _year(e), " ".join(e.get("tags") or [])]).lower()


def search(data: dict, query: str) -> list[dict]:
    words = [w for w in re.findall(r"\w+", (query or "").lower()) if w]
    if not words:
        return list(data["entries"])
    return [e for e in data["entries"] if all(w in _haystack(e) for w in words)]


def find(data: dict, query: str) -> list[dict]:
    q = str(query or "").strip()
    if not q:
        return []
    ql = q.lower()
    for e in data["entries"]:
        if ql == e["citekey"].lower():
            return [e]
    kind, ident = parse_identifier(q)
    if kind in ("doi", "arxiv"):
        hits = [e for e in data["entries"] if ident.lower() in (e.get("DOI", ""), e.get("arxiv", "").lower())]
        if hits:
            return hits
    hits = search(data, q)
    if hits:
        return hits
    titles = [e.get("title", "").lower() for e in data["entries"]]
    close = difflib.get_close_matches(ql, titles, n=1, cutoff=0.6)
    return [data["entries"][titles.index(close[0])]] if close else []


def _copy(text: str) -> bool:
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        return False


def _keys(v) -> list[str]:
    raw = v if isinstance(v, list) else re.split(r"[,;\s]+", str(v or ""))
    return [k.strip() for k in raw if k and k.strip()]


# ─────────────────────────────────────────────────────────────────────────────
#  Actions
# ─────────────────────────────────────────────────────────────────────────────
def _add(p: dict, player) -> str:
    query = str(p.get("query") or p.get("key") or "").strip()
    kind, ident = parse_identifier(query)
    if not kind:
        return outcome.ask("add citation", "Which paper? Give me a DOI, an arXiv id or its title.")
    data = store.load(FILE, EMPTY)
    if kind in ("doi", "arxiv"):
        for e in data["entries"]:
            if ident.lower() in (e.get("DOI", ""), e.get("arxiv", "").lower()):
                return outcome.done("citation already in library", citekey=e["citekey"]) + "\n" + \
                    outcome.untrusted("library", _label(e))
    deadline = time.monotonic() + BUDGET_S
    try:
        if kind == "doi":
            entry = fetch_doi(ident, deadline)
            if entry is None:
                return outcome.failed("add citation", "doi.org has no record of that DOI — check it for typos",
                                      doi=ident)
        elif kind == "arxiv":
            entry = fetch_arxiv(ident, deadline)
            if entry is None:
                return outcome.failed("add citation", "arXiv has no paper with that id", arxiv=ident)
        else:
            found = search_crossref(ident, deadline)
            entry, score = best_match(ident, found)
            if entry is None:
                return outcome.failed("add citation", "Crossref found nothing with that title — try the DOI")
            if score < 0.85 and not p.get("confirm"):
                listing = "\n".join(f"{i + 1}. {e.get('title', '')[:120]} ({_year(e) or 'n.d.'}) DOI {e.get('DOI')}"
                                    for i, e in enumerate(found))
                return outcome.ask("add citation", "None of these is a sure match. Which one, if any? "
                                   "Call again with its DOI.", candidates=len(found)) + "\n" + \
                    outcome.untrusted("crossref", listing)
    except _Timeout:
        return outcome.failed("add citation", "the lookup took longer than 8 seconds — the site is slow or "
                              "unreachable; try again", query=ident)
    except Exception as e:
        return outcome.failed("add citation", f"the lookup failed ({type(e).__name__}: {str(e)[:120]})",
                              query=ident)
    if not entry.get("title"):
        return outcome.failed("add citation", "the record came back without a title", query=ident)

    with store.lock():
        data = store.load(FILE, EMPTY)
        for e in data["entries"]:
            if (entry.get("DOI") and e.get("DOI") == entry["DOI"]) or \
                    (entry.get("arxiv") and e.get("arxiv") == entry["arxiv"]):
                return outcome.done("citation already in library", citekey=e["citekey"])
        entry["citekey"] = make_citekey(entry, (e["citekey"] for e in data["entries"]))
        entry["tags"] = [t for t in _keys(p.get("tag"))]
        data["entries"].append(entry)
        _save(data)
    apa = format_apa(entry)
    store.show(player, "CITATION SAVED", f"{entry['citekey']}\n\n{apa}")
    return outcome.done("citation saved", citekey=entry["citekey"], library_size=len(data["entries"]),
                        bib_file=BIB_FILE) + "\n" + outcome.untrusted(entry.get("source") or "web", apa)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    style = str(p.get("style") or "").lower().strip()
    if style and style not in _STYLES:
        style = {"bib": "bibtex", "latex": "bibtex", "apa7": "apa"}.get(style, "apa")
    try:
        if action == "add":
            return _add(p, player)

        with store.lock():
            data = store.load(FILE, EMPTY)

            if action in ("list", "search"):
                q = str(p.get("query") or p.get("tag") or "").strip()
                hits = search(data, q) if q else list(data["entries"])
                if not hits:
                    return outcome.done("searched library", found=0, library_size=len(data["entries"]))
                text = "\n".join(_label(e) for e in hits[:40])
                store.show(player, "CITATIONS", text)
                return outcome.done("searched library", found=len(hits), shown_on_screen=True) + "\n" + \
                    outcome.untrusted("library", text)

            if action == "export":
                keys = _keys(p.get("keys"))
                tag = str(p.get("tag") or "").strip().lower()
                if keys:
                    chosen, missing = [], []
                    for k in keys:
                        hit = find(data, k)
                        (chosen.append(hit[0]) if hit else missing.append(k))
                elif tag:
                    chosen = [e for e in data["entries"] if tag in [t.lower() for t in e.get("tags") or []]]
                    missing = []
                else:
                    chosen, missing = list(data["entries"]), []
                if not chosen:
                    return outcome.failed("export bibliography", "nothing in the library matches those keys or tag")
                st = style or "bibtex"
                if st == "apa":
                    chosen = sorted(chosen, key=lambda e: format_apa(e).lower())
                    text = "\n\n".join(format_apa(e) for e in chosen)
                else:
                    text = "\n\n".join(format_entry(e, st, i + 1) for i, e in enumerate(chosen))
                copied = _copy(text)
                store.show(player, f"BIBLIOGRAPHY · {st.upper()}", text)
                return outcome.done("bibliography ready", entries=len(chosen), style=st, copied_to_clipboard=copied,
                                    shown_on_screen=True, **({"not_found": ", ".join(missing)} if missing else {}))

            hits = find(data, p.get("query") or p.get("key") or "")
            if not hits:
                return outcome.failed(f"citation {action}", "no paper in the library matches that",
                                      library_size=len(data["entries"]))
            if len(hits) > 1 and action in ("remove", "cite", "tag", "untag"):
                text = "\n".join(_label(e) for e in hits[:10])
                return outcome.ask(f"citation {action}", "Several papers match — which citekey?",
                                   matches=len(hits)) + "\n" + outcome.untrusted("library", text)
            e = hits[0]

            if action == "cite":
                st = style or "apa"
                text = format_entry(e, st)
                copied = _copy(text)
                store.show(player, f"CITE · {st.upper()} · {e['citekey']}", text)
                return outcome.done("citation formatted", citekey=e["citekey"], style=st,
                                    copied_to_clipboard=copied, shown_on_screen=True) + "\n" + \
                    outcome.untrusted("library", text)

            if action == "remove":
                data["entries"].remove(e)
                _save(data)
                return outcome.done("citation removed", citekey=e["citekey"], library_size=len(data["entries"]))

            if action in ("tag", "untag"):
                tags = [t.lower() for t in _keys(p.get("tag"))]
                if not tags:
                    return outcome.ask(f"citation {action}", "Which tag?")
                cur = [t.lower() for t in e.get("tags") or []]
                if action == "tag":
                    e["tags"] = cur + [t for t in tags if t not in cur]
                else:
                    e["tags"] = [t for t in cur if t not in tags]
                _save(data)
                return outcome.done(f"citation {action}ged", citekey=e["citekey"], tags=", ".join(e["tags"]) or "none")

            if action == "show":
                text = f"{_label(e)}\n\n{format_apa(e)}" + (f"\n\nAbstract: {e['abstract']}" if e.get("abstract") else "")
                store.show(player, f"CITATION · {e['citekey']}", text)
                return outcome.done("citation shown", citekey=e["citekey"]) + "\n" + outcome.untrusted("library", text)

        return outcome.failed("citations", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"citations {action}", str(e)[:200])


PLUGIN = {
    "name": "citations",
    "description": (
        "The user's citation library for research and essays. add: save a paper from a DOI, a doi.org or "
        "arXiv link/id, or its title (looked up on Crossref). cite: format one saved paper in APA 7, IEEE or "
        "BibTeX and copy it. list/search the library, show one paper's details and abstract, tag/untag, "
        "remove, and export a bibliography for given citekeys or a tag. Everything is also kept as a .bib "
        "file for LaTeX. For finding papers to read use web search; for 'read later' links use reading_list."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "add | cite | list | search | show | tag | untag | remove | export"},
            "query": {"type": "STRING",
                      "description": "For add: DOI, arXiv id/URL or paper title. Otherwise a citekey, DOI, "
                                     "author or title words that pick the paper"},
            "style": {"type": "STRING", "description": "apa | ieee | bibtex (cite default apa, export default bibtex)"},
            "tag": {"type": "STRING", "description": "Tag(s) for tag/untag/add, or the tag to export"},
            "keys": {"type": "STRING", "description": "For export: comma-separated citekeys"},
            "confirm": {"type": "BOOLEAN",
                        "description": "For add by title: true to accept the best Crossref match even if unsure"},
        },
        "required": ["action"],
    },
}
