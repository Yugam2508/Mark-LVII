"""
memory/browse.py — look through the memory, correct one fact, forget one fact.

Behind the MEMORY panel (gui/overlays.py, MemoryOverlay). No Qt in here.

    rows(search)      every fact, newest first, with where it came from and what it was before
    origin()          the line of conversation a fact probably came from, and how many lines repeat it
    correct()         a new value: either it CHANGED (the old one becomes history) or the old one was
                      WRONG (it goes, and is not learnt again)
    forget()          one fact with its history, by the rules of "forget X" (memory/recall.py): gone from
                      the search cache and the backup copy too, and not learnt again by itself
    forget_earlier()  one older value out of a fact's history

Everything is written to the memory file the usual way, so device sync carries it to the other
computers within a minute, deletions included.
"""
from __future__ import annotations

import datetime as dt
import re

from memory import facts, memory_manager as mm, recall

SOURCES = {"auto": "picked up from a conversation", "phone": "told to the phone", "user": "you told Jarvis"}
LABELS = {"core_self": "how Jarvis should be", "core_user": "essentials", "identity": "about you",
          "preferences": "preferences", "projects": "projects", "relationships": "people", "wishes": "plans",
          "notes": "notes", "relations": "connections"}


def rows(search: str = "") -> list[dict]:
    """[{category, key, title, label, value, updated, source, earlier, editable, replaced_by_newer}]

    With a search, only facts that have every word of it, whole or begun ("pott" finds pottery),
    in the name, the value, an older value or the category."""
    memory, out = mm.load_memory(), []
    words = [w.lower() for w in re.findall(r"[^\W_]+", search or "")]
    for cat, items in memory.items():
        if not isinstance(items, dict) or cat in mm.HIDDEN_CATEGORIES:
            continue
        for key, entry in items.items():
            value = facts.value_of(entry)
            if not value:
                continue
            title, label = mm._pretty(key), LABELS.get(cat, mm._pretty(cat))
            editable = cat != "relations"
            if not editable:                               # "Ayse | works at | ASML", its key is a code
                value, title = value.replace(" | ", " "), "connection"
            earlier = facts.was(entry)
            if words:
                hay = re.findall(r"[^\W_]+", " ".join(
                    [title, value, label, cat, *(r["value"] for r in earlier)]).lower())
                if not all(any(h.startswith(w) or (not w.isascii() and w in h) for h in hay) for w in words):
                    continue
            source = str(entry.get("source") or "") if isinstance(entry, dict) else ""
            out.append({"category": cat, "key": key, "title": title, "label": label, "value": value,
                        "updated": facts.stamp(entry)[0], "source": SOURCES.get(source, "told to Jarvis"),
                        "earlier": earlier, "editable": editable, "order": facts.stamp(entry),
                        "replaced_by_newer": not facts.current(memory, cat, key)})
    out.sort(key=lambda r: r["title"])
    out.sort(key=lambda r: r.pop("order"), reverse=True)
    return out


def _entry(memory: dict, cat: str, key: str):
    return (memory.get(cat) or {}).get(key)


def _topic(value: str) -> list[str]:
    """The words a line must all have to count as repeating this fact."""
    return recall._content_words(value)


def origin(cat: str, key: str) -> dict:
    """{"said": "2026-12-01 10:02  You: …" or "", "lines": how many logged lines repeat the fact}

    The log is kept by this computer only, and the fact may have been put in other words, so this is
    a likely origin, never a certain one."""
    value = facts.value_of(_entry(mm.load_memory(), cat, key))
    words = _topic(value.replace("|", " "))
    if not words:
        return {"said": "", "lines": 0}
    hits = [(d, l) for d, l in recall._log_lines(3650, cap=10 ** 7) if recall._mentions(l, words)]
    mine = [f"{d} {l}" for d, l in hits if re.match(r"\d\d:\d\d\s+(You|User)\b[^:]*:", l)]
    return {"said": mine[-1] if mine else "", "lines": len(hits)}       # newest first: the last is the oldest


def forget(cat: str, key: str, conversations: bool = False, at: float = 0) -> bool:
    """Forget one fact and its history. With `conversations`, also every line, day digest and session
    note that repeats it. `at` (epoch seconds) is when that was asked, if it was a while ago on a phone
    out of reach: a fact that has changed since stays."""
    entry = _entry(mm.load_memory(), cat, key)
    value = facts.value_of(entry)
    if not value or (at and facts.stamp(entry) > (dt.date.fromtimestamp(at).isoformat(), float(at))):
        return False
    earlier = [(cat, key, r["value"]) for r in facts.was(entry)]
    terms = [f"key:{key.lower()}"] + [f"fact:{key.lower()}={v.lower()}"
                                      for v in (value, *(v for _c, _k, v in earlier))]
    words = _topic(value.replace("|", " ")) if conversations else []
    if words:
        terms += recall.tombstone_terms(value)
    recall._erase({"facts": [(cat, key, value)], "earlier": earlier, "words": words,
                   "lines": [(d, l) for d, l in recall._log_lines(3650, cap=10 ** 7)
                             if recall._mentions(l, words)] if words else []},
                  terms, include_conversations=conversations, at=at)
    return True


def forget_earlier(cat: str, key: str, value: str, at: float = 0) -> None:
    recall._erase({"facts": [], "earlier": [(cat, key, value)], "words": [], "lines": []},
                  [f"fact:{key.lower()}={value.lower()}"], include_conversations=False, at=at)


def correct(cat: str, key: str, value: str, was_wrong: bool = False) -> bool:
    """Give a fact a new value. False when there is nothing to change."""
    value = (value or "").strip()
    with mm._rmw_lock:
        old = facts.value_of(_entry(mm.load_memory(), cat, key))
        if not value or not old or cat == "relations" or value == old:
            return False
        mm.update_memory({cat: {key: {"value": value, "source": "user"}}})
        now = mm.load_memory()
        if facts.value_of(_entry(now, *facts.resolve(now, cat, key))) != value[:mm.MAX_VALUE_LENGTH]:
            raise ValueError("the memory didn't take the new value")
        if was_wrong:
            cat, key = facts.resolve(mm.load_memory(), cat, key)
            forget_earlier(cat, key, old)
    return True


def from_phone(change: dict, at: float = 0) -> bool:
    """Apply one change made on the phone (core/phone_brain.py). It may come twice, or days late."""
    cat, key = change["cat"], change["key"]
    old = str(change.get("old") or "").strip()
    with mm._rmw_lock:
        op = change.get("op")
        value = str(change.get("value") or "").strip()
        if op == "set" and value:
            mm.update_memory({cat: {key: {"value": value, "source": "phone", "updated": change.get("updated"), "at": change.get("at")}}})
        elif op not in ("del", "del_was"):
            return False
        memory = mm.load_memory()
        if key not in (memory.get(cat) or {}):
            cat, key = facts.resolve(memory, cat, key)             # filed under the name it already had
        if op == "del" and forget(cat, key, conversations=bool(change.get("lines")), at=at):
            return True
        # What the user threw out goes from the history too, also when the fact has moved on since.
        if old and facts.value_of(_entry(mm.load_memory(), cat, key)) != old:
            forget_earlier(cat, key, old, at)
    return True
