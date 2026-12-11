"""
memory/recall.py — the questions people actually ask a memory.

    "What did I say about the GPU?"         about()       facts + session notes + the log
    "What do you know about Ayse?"          person()      everything that mentions her
    "What do I like?"                       preferences() likes, dislikes, habits, how to help
    "Forget everything about my ex."        forget()      preview first, then really gone
    "What have you picked up about me?"     learned()     facts Jarvis saved on its own

Backs plugins/long_term_memory.py. Everything here is local: the facts (memory/long_term.json),
the word-for-word log (memory/conversations/, core/transcript.py) and the embedding cache
(memory/semantic.py) all live on this computer.

FORGETTING, PROPERLY
    Deleting the fact was never enough. The same sentence is still in the conversation log, in a
    session summary, in the embedding cache, and — the one that bites — the next automatic
    extraction reads the log and learns it straight back. forget() removes it from all four and
    leaves a TOMBSTONE in memory["forgotten"]: salted hashes of the forgotten words, never the
    words themselves, which memory/extract.py checks before saving anything. Tombstones sync, so
    the other computer forgets it too. Telling Jarvis the thing again on purpose (save_memory)
    still works; only automatic learning is blocked.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re

from memory import memory_manager as mm

_WORD = re.compile(r"[a-zA-Z0-9\u00c0-\uffff]+")
_STOP = {"the", "and", "for", "you", "what", "did", "about", "that", "this", "with", "told",
         "said", "tell", "everything", "anything", "all", "my", "me", "i", "a", "an", "of", "to",
         "know", "remember", "forget", "please", "stuff", "things", "thing"}
_SALT = "jarvis-forget-v1:"
FORGET_TAG = "[forgotten at the user's request]"


def _content_words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "") if len(w) > 2 and w.lower() not in _STOP]


def _hash(term: str) -> str:
    return hashlib.sha256((_SALT + term.strip().lower()).encode("utf-8")).hexdigest()[:16]


def _mentions(text: str, words: list[str]) -> bool:
    """All topic words appear (as words or word starts) in text."""
    low = (text or "").lower()
    return bool(words) and all(re.search(r"(?<![a-z0-9])" + re.escape(w[:max(4, len(w) - 2)]), low)
                               for w in words)


# ── tombstones ────────────────────────────────────────────────────────────────
def tombstone_terms(topic: str, keys: list[str] = ()) -> list[str]:
    terms = [" ".join(_content_words(topic))]
    terms += [w for w in _content_words(topic) if len(w) >= 4]
    terms += [f"key:{k.lower()}" for k in keys]
    return [t for t in dict.fromkeys(terms) if t]


def is_forgotten(memory: dict, key: str, value: str) -> bool:
    stones = memory.get(mm.FORGOTTEN) or {}
    if not stones:
        return False
    if _hash(f"key:{key.lower()}") in stones:
        return True
    words = _content_words(f"{key.replace('_', ' ')} {value}")
    cands = set(words) | {" ".join(words)}
    # phrases: every run of 2-3 consecutive words, so "ex girlfriend" matches inside a sentence
    for n in (2, 3):
        cands |= {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}
    return any(_hash(c) in stones for c in cands)


# ── what did I say about X ────────────────────────────────────────────────────
def _log_lines(days: int, cap: int = 3000) -> list[tuple[str, str]]:
    """(date, line) from the conversation log, newest first."""
    try:
        from core import transcript
    except Exception:
        return []
    out = []
    today = dt.date.today()
    for i in range(days):
        day = today - dt.timedelta(days=i)
        p = transcript._file(day)
        if not p.exists():
            continue
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if line.strip() and FORGET_TAG not in line:
                out.append((day.isoformat(), line))
        if len(out) >= cap:
            break
    return out[:cap]


def about(query: str, days: int = 90, limit: int = 8) -> dict:
    """Facts, session notes and conversation lines about `query`, best first."""
    memory = mm.load_memory()
    facts = [f"{c}/{mm._pretty(k)}: {v}" for _s, c, k, v in mm.rank_facts(query, memory)[:6]]

    words = _content_words(query)
    sessions = [f"{s.get('date', '')}: {s.get('summary', '')}"
                for s in (memory.get("sessions") or []) if isinstance(s, dict)
                and any(w[:5] in str(s.get("summary", "")).lower() for w in words)]

    said: list[str] = []
    lines = _log_lines(days)
    if lines and words:
        texts = [l for _d, l in lines]
        try:
            from memory import semantic
            rel = semantic.similarities(query, texts, max_new=400)
        except Exception as e:
            print(f"[Memory] semantic log search unavailable: {e}")
            rel = [0.0] * len(texts)
        scored = []
        for i, (day, line) in enumerate(lines):
            low = line.lower()
            lex = sum(1 for w in words if w[:max(4, len(w) - 2)] in low) / len(words)
            score = lex + float(rel[i])
            if lex >= 0.5 or rel[i] >= 0.3:
                # what the user said counts a little more than what Jarvis said back
                if re.match(r"\d\d:\d\d\s+User:", line):
                    score += 0.15
                scored.append((score, day, line))
        scored.sort(key=lambda t: -t[0])
        said = [f"{d} {l}" for _s, d, l in scored[:limit]]
    return {"facts": facts, "sessions": sessions[:3], "said": said}


# ── people ────────────────────────────────────────────────────────────────────
def person(name: str, days: int = 180) -> dict:
    name = (name or "").strip()
    first = name.split()[0].lower() if name else ""
    memory = mm.load_memory()
    if not first:
        return {"name": "", "facts": [], "mentions": 0, "last_mentioned": None, "recent": []}
    pat = re.compile(r"(?<![a-z0-9])" + re.escape(first) + r"(?![a-z0-9])")
    facts = []
    for cat, key, val in mm._fact_rows(memory):
        if pat.search(key.lower().replace("_", " ")) or pat.search(val.lower()):
            facts.append((0 if cat == "relationships" else 1, f"{cat}/{mm._pretty(key)}: {val}"))
    facts.sort()
    mentions, last, recent = 0, None, []
    for day, line in _log_lines(days, cap=20000):
        if pat.search(line.lower()):
            mentions += 1
            last = last or day
            if len(recent) < 5:
                recent.append(f"{day} {line}")
    return {"name": name, "facts": [f for _p, f in facts], "mentions": mentions,
            "last_mentioned": last, "recent": recent}


def people() -> list[str]:
    """Names Jarvis knows as people: the first part of each relationships key."""
    memory = mm.load_memory()
    names = []
    for key in (memory.get("relationships") or {}):
        n = re.split(r"__|_", key)[0]
        if n and n not in names:
            names.append(n)
    return names


# ── preferences ───────────────────────────────────────────────────────────────
_LIKE = re.compile(r"\b(like|love|enjoy|prefer|favou?rite|hate|dislike|can't stand|allergic|"
                   r"vegetarian|vegan|always|never|usually)\b", re.I)


def preferences() -> dict:
    memory = mm.load_memory()
    out = {"likes_and_habits": [], "how_to_help": [], "other": []}
    for k, e in (memory.get("preferences") or {}).items():
        v = mm._entry_value(e)
        if v:
            out["likes_and_habits"].append(f"{mm._pretty(k)}: {v}")
    for k, e in (memory.get("core_user") or {}).items():
        v = mm._entry_value(e)
        if v:
            out["how_to_help"].append(f"{mm._pretty(k)}: {v}")
    for k, e in (memory.get("notes") or {}).items():
        v = mm._entry_value(e)
        if v and _LIKE.search(f"{k} {v}"):
            out["other"].append(f"{mm._pretty(k)}: {v}")
    return out


# ── learned on its own ────────────────────────────────────────────────────────
def learned(days: int = 14) -> list[str]:
    memory = mm.load_memory()
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict) or cat in mm.HIDDEN_CATEGORIES:
            continue
        for key, e in items.items():
            if isinstance(e, dict) and e.get("source") == "auto" and e.get("updated", "") >= since:
                rows.append((e.get("updated", ""), f"{cat}/{mm._pretty(key)}: {e.get('value')}"))
    rows.sort(reverse=True)
    return [f"{d} {t}" for d, t in rows]


# ── forget ────────────────────────────────────────────────────────────────────
def find_to_forget(topic: str) -> dict:
    """What forget(topic) would remove. Changes nothing."""
    memory = mm.load_memory()
    words = _content_words(topic)
    facts = []
    for score, cat, key, val in mm.rank_facts(topic, memory):
        # Stricter than recall: every topic word in the fact, or a strong semantic match.
        if _mentions(f"{key.replace('_', ' ')} {val}", words) or score >= 9:
            facts.append((cat, key, val))
    sessions = [s for s in (memory.get("sessions") or [])
                if isinstance(s, dict) and _mentions(str(s.get("summary", "")), words)]
    lines = [(d, l) for d, l in _log_lines(3650, cap=10 ** 7) if _mentions(l, words)]
    return {"facts": facts, "sessions": sessions, "lines": lines, "words": words}


def forget(topic: str, include_conversations: bool = True) -> dict:
    """Remove everything about `topic`. Returns counts of what went."""
    found = find_to_forget(topic)
    if not found["words"]:
        return {"facts": 0, "sessions": 0, "lines": 0}
    with mm._rmw_lock:
        memory = mm.load_memory()
        texts = []
        for cat, key, val in found["facts"]:
            if key in (memory.get(cat) or {}):
                del memory[cat][key]
                texts.append(mm.fact_text(cat, key, val))
        gone_sessions = [s for s in (memory.get("sessions") or [])
                         if isinstance(s, dict) and _mentions(str(s.get("summary", "")), found["words"])]
        if gone_sessions:
            memory["sessions"] = [s for s in memory["sessions"] if s not in gone_sessions]
        stones = memory.setdefault(mm.FORGOTTEN, {})
        today = dt.date.today().isoformat()
        for term in tombstone_terms(topic, [k for _c, k, _v in found["facts"]]):
            stones[_hash(term)] = {"value": "1", "updated": today}
        mm.save_memory(memory)

    try:   # day digests and follow-ups that mention it go too
        from memory import episodes, mentions
        episodes.forget_matching(found["words"])
        with mm._rmw_lock:
            memory = mm.load_memory()
            fu = memory.get(mentions.CATEGORY) or {}
            gone = [k for k, e in fu.items() if isinstance(e, dict)
                    and _mentions(f"{e.get('value', '')} {e.get('line', '')}", found["words"])]
            for k in gone:
                del fu[k]
            if gone:
                mm.save_memory(memory)
    except Exception as e:
        print(f"[Memory] could not clear episodes/follow-ups: {e}")

    redacted = 0
    if include_conversations and found["lines"]:
        redacted = _redact_log(found["words"])
        texts += [l for _d, l in found["lines"]]
    try:
        from memory import semantic
        semantic.forget_texts(texts)
    except Exception as e:
        print(f"[Memory] could not clear embedding cache: {e}")
    return {"facts": len(found["facts"]), "sessions": len(gone_sessions), "lines": redacted}


def _redact_log(words: list[str]) -> int:
    try:
        from core import transcript
    except Exception:
        return 0
    if not transcript.DIR.exists():
        return 0
    n = 0
    with transcript._lock:
        for p in sorted(transcript.DIR.glob("*.md")):
            try:
                lines = p.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            changed = False
            for i, line in enumerate(lines):
                if FORGET_TAG not in line and _mentions(line, words):
                    m = re.match(r"(\d\d:\d\d)\s+", line)
                    lines[i] = f"{m.group(1) if m else '--:--'}  {FORGET_TAG}"
                    changed, n = True, n + 1
            if changed:
                tmp = p.with_suffix(".tmp")
                tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                tmp.replace(p)
    return n
