"""
plugins/_draft.py: an essay or paper as a Markdown file, for plugins/co_writer.py. Not a tool.

The file is the whole truth: it is read again before every change, so it can be edited in any program in between.

    # Title
    ## Section
    <!-- plan: what this section should say -->
    A paragraph. {++A sentence Jarvis wrote.++} A claim [@abbott2016, p. 3]. Another one [source?].

{++ ++} is CriticMarkup's sign for an insertion and [@key, p. 3] is pandoc's for a citation, so other programs know both.
What is marked as Jarvis's is decided by comparing each sentence with what the user really said, not by asking the model.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ADDED = re.compile(r"\{\+\+(.*?)\+\+\}", re.S)
CITE = re.compile(r"\[@([\w:.\-]+)(?:, ([^\]]+))?\]")
NO_SOURCE = "[source?]"
_PLAN = re.compile(r"\A<!-- plan: (.*?) -->\Z", re.S)


@dataclass
class Section:
    title: str
    plan: str = ""
    paras: list[str] = field(default_factory=list)


@dataclass
class Draft:
    head: str                               # everything above the first section, the title included
    sections: list[Section] = field(default_factory=list)

    @property
    def title(self) -> str:
        m = re.search(r"^# (.+)$", self.head, re.M)
        return m[1].strip() if m else "Untitled"


def parse(text: str) -> Draft:
    parts = re.split(r"^## +(.+?)[ \t]*$", text.replace("\r\n", "\n"), flags=re.M)
    d = Draft(parts[0].strip())
    for title, body in zip(parts[1::2], parts[2::2]):
        s = Section(title.strip())
        for block in re.split(r"\n[ \t]*\n", body.strip("\n")):
            block = block.strip()
            m = _PLAN.match(block)
            if m and not s.plan:
                s.plan = m[1].strip()
            elif block:
                s.paras.append(block)
        d.sections.append(s)
    return d


def dump(d: Draft) -> str:
    out = [d.head]
    for s in d.sections:
        out.append(f"## {s.title}")
        if s.plan:
            out.append(f"<!-- plan: {s.plan} -->")
        out += s.paras
    return "\n\n".join(x for x in out if x) + "\n"


def load(path: Path) -> Draft:
    return parse(path.read_text(encoding="utf-8-sig"))


def write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ── finding a place in it ─────────────────────────────────────────────────────

_ORDER = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4, "sixth": 5, "last": -1, "final": -1}


def _flat(s: str) -> str:
    return " ".join(re.findall(r"\w+", s.lower()))


def _place(said: str, n: int) -> int | None:
    """"2", "the second one", "last"."""
    s = _flat(said)
    m = re.fullmatch(r"(?:the )?(?:(?:section|paragraph) )?(?:number )?(\d+|" + "|".join(_ORDER) + r")(?: (?:one|section|paragraph))?", s)
    if not m:
        return None
    i = int(m[1]) - 1 if m[1].isdigit() else _ORDER[m[1]]
    i = n + i if i < 0 else i
    return i if 0 <= i < n else None


def find_section(d: Draft, said: str) -> int | None:
    titles = [_flat(s.title) for s in d.sections]
    want = _flat(re.sub(r"\b(?:the|section|part|my)\b", " ", said.lower()))
    if not want:
        return _place(said, len(titles))
    if want in titles:
        return titles.index(want)
    hits = [i for i, t in enumerate(titles) if want in t or (t and t in want)]
    if not hits:                            # "intro" and "introduction", "concluding" and "conclusion"
        hits = [i for i, t in enumerate(titles) if any(a[:5] == b[:5] for a in want.split() for b in t.split() if len(a) > 4)]
    return hits[0] if len(hits) == 1 else _place(said, len(titles))


def find_para(s: Section, said: str) -> int | None:
    """A paragraph by number or by some of its words."""
    at = _place(said, len(s.paras))
    if at is not None:
        return at
    want = set(_flat(said).split())
    scored = sorted(((len(want & set(_flat(p).split())), i) for i, p in enumerate(s.paras)), reverse=True)
    return scored[0][1] if scored and want and scored[0][0] >= max(1, len(want) * 0.6) \
        and (len(scored) == 1 or scored[0][0] > scored[1][0]) else None


# ── whose words ───────────────────────────────────────────────────────────────

_END = re.compile(r"(?<=[.!?])[\"”')\]]*(?:\+\+\})?\s+(?=(?:\{\+\+)?[\"“'(\[]*[A-Z0-9])")
_SHORT = re.compile(r"(?:\b(?:et al|e\.g|i\.e|cf|vs|Fig|Figs|Eq|Eqs|Ref|Refs|Dr|Prof|Mr|Ms|Mrs|St|No|pp?)|\b[A-Z])\.$|\[source\?\]$")
_NUMBERS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_NOT = {"not", "no", "never", "none", "without", "nor", "neither", "cannot"}
_FAKE_CITE = re.compile(r"\((?:see )?[A-Z][\w'’-]+(?: et al\.?| (?:and|&) [A-Z][\w'’-]+)?,? (?:19|20)\d\d[a-z]?(?:, pp?\. ?\d+)?\)")


def sentences(text: str) -> list[str]:
    out: list[str] = []
    at = 0
    for m in _END.finditer(text):
        piece = text[at:m.end()].strip()
        if _SHORT.search(piece):
            continue
        out.append(piece)
        at = m.end()
    if text[at:].strip():
        out.append(text[at:].strip())
    return out


def _words(text: str) -> list[str]:
    text = re.sub(r"(\w)n['’]t\b", r"\1 not", CITE.sub(" ", text.replace(NO_SOURCE, " ")).lower().replace("cannot", "can not"))
    return [_NUMBERS.get(w, w) for w in re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+", text)]


def is_own(sentence: str, said: str) -> bool:
    """Did the user say this? Tidied speech counts (fillers gone, punctuation, a word mended); a new number, a new
    "not" or words in another order don't."""
    want, have = _words(sentence), _words(said)
    if not want:
        return True
    pool = set(have)
    if any((w[0].isdigit() or w in _NOT) and w not in pool for w in want):
        return False
    if sum(w in pool for w in want) < 0.8 * len(want):
        return False
    pairs = {(a, b) for i, a in enumerate(have) for b in have[i + 1:i + 5]}
    mine = list(zip(want, want[1:]))
    return not mine or sum(p in pairs for p in mine) >= 0.6 * len(mine)


def plain(text: str) -> str:
    """Without the marks for what Jarvis added."""
    return ADDED.sub(lambda m: m[1], text)


def own_part(text: str) -> str:
    return ADDED.sub(" ", text)


def mark(text: str, said: str) -> tuple[str, int]:
    """The text with every sentence the user didn't say marked, and how many those are."""
    blocks, n = [], 0
    for block in re.split(r"\n[ \t]*\n", plain(text).strip()):
        out = []
        for s in sentences(block):
            if is_own(s, said):
                out.append(s)
            else:
                n += 1
                if _FAKE_CITE.search(s) and NO_SOURCE not in s:     # a reference out of a model's memory
                    s = _FAKE_CITE.sub(NO_SOURCE, s)
                out.append("{++" + s + "++}")
        blocks.append(" ".join(out).replace("++} {++", " "))
    return "\n\n".join(b for b in blocks if b), n


def only_known(text: str, keys: set[str]) -> tuple[str, list[str]]:
    """Without citations of papers that aren't saved. Returns those that were taken out."""
    gone = [m[1] for m in CITE.finditer(text) if m[1] not in keys]
    return CITE.sub(lambda m: m[0] if m[1] in keys else NO_SOURCE, text), gone


def add_cite(para: str, i: int, cite: str) -> str:
    """The paragraph with `cite` at the end of its sentence i, before the full stop."""
    all_ = sentences(para)
    s = all_[i].replace(" " + NO_SOURCE, "").replace(NO_SOURCE, "")
    m = re.search(r"([.!?]?[\"”')]*)((?:\+\+\})?)$", s)
    all_[i] = f"{s[:m.start()].rstrip()} {cite}{m[1]}{m[2]}"
    return " ".join(all_)


def count(d: Draft) -> dict:
    text = "\n".join(p for s in d.sections for p in s.paras)
    return {"words": len(re.findall(r"[^\W_][\w'’-]*", CITE.sub(" ", plain(text)).replace(NO_SOURCE, " "))),
            "added": sum(len(sentences(m[1])) for m in ADDED.finditer(text)), "unsourced": text.count(NO_SOURCE),
            "cited": list(dict.fromkeys(m[1] for m in CITE.finditer(text)))}
