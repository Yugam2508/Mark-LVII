"""
memory/checkup.py — keep the memory true: duplicates, stale facts, "is this still true?".

THE PROBLEM
    A memory that only grows goes wrong quietly. "city: Delft" and "lives_in: Singapore"
    both stay; "projects/gre_prep" from a year ago is still "active"; the same sister is
    saved as ayse_relation and sister_name. Jarvis then says confident, outdated things.

WHAT THIS DOES
    checkup()   finds
                  - duplicates: two facts in one category that say the same thing
                  - conflicts: two keys for one thing (identity city vs lives_in) with
                    different values
                  - stale: projects, wishes and plans not touched for STALE_DAYS, and
                    wishes whose date has passed
    question_of_the_day()
                one doubtful fact a day (a conflict first, then a stale one) for the morning
                briefing: "A while ago you told me <x>. Still true?" Each fact is asked once; "yes" marks it confirmed (its
                date moves to today), "no" / "not any more" removes it.
    confirm(q) / outdated(q) / merge_duplicates()

    Nothing is deleted without the user saying so, except duplicates on merge, whose wording stays
    in the history of the fact that is kept (memory/facts.py).
"""
from __future__ import annotations

import datetime as dt
import re

from memory import facts, memory_manager as mm

STALE_DAYS = {"projects": 120, "wishes": 180, "identity": 540, "relationships": 720,
              "preferences": 540, "notes": 365}
BOOK = "checkup"     # hidden category (memory_manager): {"<cat>/<key>": {"value": date asked}}
_WORD = re.compile(r"[a-z0-9]+")
_SAME = [("city", "lives_in", "home_city", "location"), ("job", "work", "occupation", "role"),
         ("school", "university", "uni", "college"), ("birthday", "dob", "date_of_birth"),
         ("name", "full_name", "preferred_name")]


def _words(t: str) -> set[str]:
    return {w for w in _WORD.findall((t or "").lower()) if len(w) > 2}


def _jac(a: str, b: str) -> float:
    x, y = _words(a), _words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def _rows(memory: dict) -> list[tuple[str, str, str, str]]:
    out = []
    for cat in STALE_DAYS:
        for key, e in (memory.get(cat) or {}).items():
            v = mm._entry_value(e)
            if v and not (cat == "notes" and key.startswith("word_")):      # how a name is said doesn't age (core/names.py)
                out.append((cat, key, v, e.get("updated", "") if isinstance(e, dict) else ""))
    return out


def duplicates(memory: dict | None = None) -> list[tuple[tuple, tuple]]:
    memory = mm.load_memory() if memory is None else memory
    out = []
    seen: dict[tuple, list] = {}        # only facts that share a category and a key word can match
    for b in _rows(memory):
        near = {}
        for w in set(facts.tokens(b[1])):
            for a in seen.setdefault((b[0], w), []):
                near[a] = None
            seen[(b[0], w)].append(b)
        out += [(a, b) for a in near if facts.same_statement(a[0], a[1], a[2], b[1], b[2])]
    return out


def conflicts(memory: dict | None = None) -> list[tuple[tuple, tuple]]:
    memory = mm.load_memory() if memory is None else memory
    out = []
    for cat in ("identity", "preferences", "notes"):
        items = memory.get(cat) or {}
        for group in _SAME:
            have = [(k, mm._entry_value(items[k]), items[k].get("updated", "") if isinstance(items[k], dict) else "")
                    for k in group if k in items and mm._entry_value(items[k])]
            for i, a in enumerate(have):
                for b in have[i + 1:]:
                    if a[1].strip().lower() != b[1].strip().lower() and _jac(a[1], b[1]) < 0.5:
                        out.append(((cat,) + a, (cat,) + b))
    return out


def _past_date(text: str, today: dt.date) -> bool:
    """A wish like 'visit Japan in March 2025' whose date is behind us."""
    day = facts.last_date(text)
    return bool(day) and day < today


def stale(memory: dict | None = None, today: dt.date | None = None) -> list[tuple[str, str, str, str]]:
    memory = mm.load_memory() if memory is None else memory
    today = today or dt.date.today()
    out = []
    for cat, key, val, upd in _rows(memory):
        try:
            age = (today - dt.date.fromisoformat(upd[:10])).days if upd else 0
        except ValueError:
            age = 0
        reason = ""
        if cat == "wishes" and _past_date(val, today):
            reason = "its date has passed"
        elif age >= STALE_DAYS[cat]:
            reason = f"not mentioned for {age // 30} months"
        if reason:
            out.append((cat, key, val, reason))
    order = {"wishes": 0, "projects": 1, "identity": 2, "notes": 3, "preferences": 4, "relationships": 5}
    out.sort(key=lambda r: order.get(r[0], 9))
    return out


def checkup() -> dict:
    memory = mm.load_memory()
    return {"duplicates": duplicates(memory), "conflicts": conflicts(memory), "stale": stale(memory),
            "facts": len(mm._fact_rows(memory))}


def question_of_the_day(today: dt.date | None = None) -> str | None:
    """One stale fact to ask about, at most one a day, each fact once."""
    today = today or dt.date.today()
    with mm._rmw_lock:
        memory = mm.load_memory()
        book = memory.setdefault(BOOK, {})
        if any(isinstance(e, dict) and e.get("value") == today.isoformat() for e in book.values()):
            return None
        if (book.get("review") or {}).get("value") == today.isoformat():
            return None                               # the weekly review (memory/review.py) was brought up today
        # Two facts that can't both be true come first: the older one is asked about.
        doubts = []
        for a, b in conflicts(memory):
            old, new = sorted((a, b), key=lambda r: facts.stamp(memory[r[0]][r[1]]))
            doubts.append((*old[:3], f"you later told me {mm._pretty(new[1]).lower()}: {new[2]}"))
        for cat, key, val, reason in doubts + stale(memory, today):
            ref = f"{cat}/{key}"
            if ref in book:
                continue
            book[ref] = {"value": today.isoformat(), "updated": today.isoformat()}
            mm.save_memory(memory)
            return (f"Memory check ({reason}): you once told me {mm._pretty(key).lower()}: {val}. "
                    f"Still true? (yes / no, it's outdated)")
    return None


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        q = question_of_the_day(today)
        return [q] if q else []
    except Exception as e:
        print(f"[Checkup] {e}")
        return []


def _find(query: str, memory: dict) -> tuple[str, str] | None:
    """The fact best matching `query`; the one last asked about when the query is empty/'that'."""
    q = (query or "").strip().lower()
    book = memory.get(BOOK) or {}
    if q in ("", "that", "it", "yes", "no", "the last one"):
        asked = sorted(((e.get("value", ""), ref) for ref, e in book.items() if isinstance(e, dict)), reverse=True)
        for _d, ref in asked:
            cat, _, key = ref.partition("/")
            if key in (memory.get(cat) or {}):
                return cat, key
        return None
    best = mm.rank_facts(q, memory)
    return (best[0][1], best[0][2]) if best else None


def confirm(query: str = "") -> str | None:
    """Still true: move the fact's date to today."""
    with mm._rmw_lock:
        memory = mm.load_memory()
        hit = _find(query, memory)
        if not hit:
            return None
        cat, key = hit
        e = memory[cat][key]
        if isinstance(e, dict):
            e["updated"] = dt.date.today().isoformat()
            e["confirmed"] = dt.date.today().isoformat()
        mm.save_memory(memory)
        return f"{cat}/{key}"


def outdated(query: str = "") -> str | None:
    """No longer true: remove the fact (a fresh one can be saved as usual)."""
    with mm._rmw_lock:
        memory = mm.load_memory()
        hit = _find(query, memory)
        if not hit:
            return None
        cat, key = hit
        val = mm._entry_value(memory[cat].pop(key))
        mm.save_memory(memory)
    try:
        from memory import semantic
        semantic.forget_texts([mm.fact_text(cat, key, val)])
    except Exception:
        pass
    return f"{cat}/{key}: {val}"


def merge_duplicates() -> int:
    """Fold the OLDER of each pair that says the same thing into the newer one, which keeps any
    wording it didn't have. Returns how many went."""
    n = 0
    with mm._rmw_lock:
        memory = mm.load_memory()
        for a, b in duplicates(memory):
            box = memory[a[0]]
            if a[1] not in box or b[1] not in box:
                continue                          # one of them went with an earlier pair
            old, new = sorted((a[1], b[1]), key=lambda k: facts.stamp(box[k]))
            if isinstance(box[old], dict) and isinstance(box[new], dict):
                box[new] = facts.merge_entries(None, box[new], box[old])
            del box[old]
            n += 1
        if n:
            mm.save_memory(memory)
    return n
