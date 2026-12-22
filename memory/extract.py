"""
memory/extract.py — learn from a conversation without being told "remember this".

THE PROBLEM
    Long-term memory filled only when the live model decided, mid-sentence, to call
    save_memory. It often didn't: it was busy answering. "My sister Ayse starts uni in Delft
    in September" would be answered warmly and then lost, because the session summary keeps
    one or two sentences about what you DID, not facts about your life.

WHAT THIS DOES
    When a session ends (main.py, _save_session_summary), the conversation is read once more
    by a model with one job: list the lasting personal facts the USER stated. Each one comes
    back with a category, a key, a value and a confidence. Only confident facts are kept, at
    most MAX_FACTS per 60 lines, and each is saved with "source": "auto" so the user can ask
    "what have you picked up about me?" (plugins/long_term_memory.py, action learned) and
    correct or forget any of it.

    It updates rather than duplicates: the model sees the keys already stored and reuses one
    when a fact changed ("moved to Singapore" replaces identity/city). Anything the user asked
    to forget is skipped (memory/recall.py tombstones). The core_* boxes are never written
    automatically; those are the user's to set.

    Switch off in plugin settings: LONG-TERM MEMORY -> "Learn facts from our conversations".
"""
from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor

from memory import facts, memory_manager as mm

NAMESPACE = "long_term_memory"
MAX_FACTS = 8
MIN_CONFIDENCE = 0.75
CHUNK_LINES, MAX_CHUNKS = 60, 4      # a long conversation is read in parts, the newest 4
CATEGORIES = ("identity", "preferences", "projects", "relationships", "wishes", "notes", "relations")
_KEY = re.compile(r"^\w{2,48}$")

PROMPT = """You maintain the long-term memory of a personal assistant called {name}.
Today is {today}. Read the conversation below and list the LASTING personal facts the USER stated about
themselves or about people, pets and things in their life: identity (city, job, school,
birthday), preferences (likes, dislikes, habits, diet), projects and goals, relationships
(who someone is and facts about them), wishes and plans with a date, other durable notes.

Rules:
- Only what the USER said. Never facts from {name}'s replies, web pages, documents,
  emails or anything the user read out or pasted.
- Only things still true next week. No moods, one-off requests, questions, weather, tasks.
- Never store passwords, codes, card or ID numbers, health details or anything the user
  called private or secret.
- If a fact updates one already stored, reuse its exact category and key. If something stored
  has ended and nothing replaces it, reuse the key and say so ("no longer climbs").
- If the user corrected themselves or changed their mind, only the last version counts.
- Write dates in full: "next Friday" becomes the date it falls on, "last year" the year.
- relationships keys are <name>_<what>, e.g. ayse_relation ("older sister"),
  ayse_birthday. Other keys: short snake_case (favorite_food, city, gym_schedule).
- relations: a LINK between two people, places, groups or projects in the user's life that
  the user stated ("Wei is in my lab group", "Ayse works at ASML", "Prof Lim supervises my
  thesis"). Value exactly "A | relation | B", e.g. "Ayse | works at | ASML". Key: any short
  snake_case. Only links, never single facts (those go in the other categories).
- Values: short, in English, self-contained (understandable without the conversation).
- confidence: 0..1, how sure you are the user really stated it as a lasting fact.
- At most {max_facts} facts. If there is nothing worth keeping, return [].

Already stored (category/key: value):
{known}

Conversation:
{convo}

Reply with ONLY a JSON array of objects:
[{{"category": "...", "key": "...", "value": "...", "confidence": 0.0}}]"""


def enabled() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting(NAMESPACE, "auto_learn", True))
    except Exception:
        return True


def _known(memory: dict, said: str = "", limit: int = 80) -> str:
    """What is stored already, the facts this conversation is about first: with only the newest
    ones, an older fact that had just changed was saved a second time under another key."""
    about = {(c, k) for _s, c, k, _v in mm.rank_facts(said, memory)[:limit // 2]} if said else set()
    rows = []
    for cat in CATEGORIES:
        for key, e in (memory.get(cat) or {}).items():
            v = mm._entry_value(e)
            if v:
                upd = e.get("updated", "") if isinstance(e, dict) else ""
                rows.append(((cat, key) in about, upd, f"{cat}/{key}: {v[:80]}"))
    rows.sort(reverse=True)
    return "\n".join(r for _a, _u, r in rows[:limit]) or "(nothing yet)"


def validate(items, memory: dict, known: list | None = None) -> list[dict]:
    """Keep only well-formed, confident, new, not-forgotten facts. Where each one that is stored
    already lives is added to `known`."""
    from memory import recall
    out = []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        cat = str(it.get("category", "")).strip().lower()
        key = facts.clean_key(it.get("key", ""))
        val = str(it.get("value", "")).strip()
        try:
            conf = float(it.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if cat == "relations":                        # its key is derived from the value
            key = "rel"
        if cat not in CATEGORIES or not _KEY.match(key) or not val or conf < MIN_CONFIDENCE:
            continue
        if len(val) > mm.MAX_VALUE_LENGTH:
            continue
        if cat == "relations":                        # the knowledge graph (memory/graph.py)
            from memory import graph
            t = graph.parse_relation(val)
            if not t or any(len(p) > 60 for p in t):
                continue
            key = graph.relation_key(*t)
            val = graph._SEP.join(t)
        else:
            cat, key = facts.resolve(memory, cat, key, val)
        cur = (memory.get(cat) or {}).get(key)
        if mm._entry_value(cur).lower() == val.lower():
            if known is not None:                     # already known, word for word
                known.append((cat, key))
            continue
        if recall.is_forgotten(memory, key, val):
            continue
        out.append({"category": cat, "key": key, "value": val, "confidence": conf})
        if len(out) >= MAX_FACTS:
            break
    return out


def learn_from_conversation(lines: list[str], assistant_name: str = "Jarvis") -> list[str]:
    """Extract and save facts from conversation lines ("User: ...", "Jarvis: ...").
    Returns "category/key: value" for each fact saved. Never raises."""
    if not enabled() or not lines:
        return []
    user_lines = [l for l in lines if l.startswith("User:")]
    if not user_lines or sum(len(l) for l in user_lines) < 40:
        return []                                     # nothing said worth reading twice
    try:
        from core import gemini
        memory = mm.load_memory()

        def read(part: list[str]):
            said = " ".join(l[5:300] for l in part if l.startswith("User:"))[:2000]
            prompt = PROMPT.format(name=assistant_name, max_facts=MAX_FACTS, known=_known(memory, said),
                                   today=dt.date.today().strftime("%A %Y-%m-%d"),
                                   convo="\n".join(l[:600] for l in part))
            return gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=30_000, default=[])

        parts = [lines[max(0, end - CHUNK_LINES):end]
                 for end in range(len(lines), 0, -CHUNK_LINES)][:MAX_CHUNKS][::-1]
        parts = [p for p in parts if any(l.startswith("User:") for l in p)]
        with ThreadPoolExecutor(len(parts)) as pool:  # at once: on exit there are 12 seconds for this
            answers = [pool.submit(read, p) for p in parts]
        saved, texts, known = [], [], []
        for answer in answers:                        # oldest first, so the last word stands
            try:
                found = validate(answer.result(), mm.load_memory(), known)
            except Exception as e:
                print(f"[Memory] one part of the conversation could not be read: {e}")
                continue
            for f in found:
                mm.update_memory({f["category"]: {f["key"]: {"value": f["value"], "source": "auto"}}})
                now = mm._entry_value((mm.load_memory().get(f["category"]) or {}).get(f["key"]))
                if now != f["value"]:                 # what the user said themselves today stands
                    continue
                saved.append(f"{f['category']}/{f['key']}: {f['value']}")
                texts.append(mm.fact_text(f["category"], f["key"], f["value"]))
        if known:                                     # said again, so still true: move their date
            memory = mm.load_memory()
            for cat, key in known:
                value = mm._entry_value((memory.get(cat) or {}).get(key))
                if value:
                    mm.update_memory({cat: {key: {"value": value, "source": "auto"}}})
        if saved:
            print(f"[Memory] learned {len(saved)}: {saved}")
            try:                                      # embed them now, not at the next search
                from memory import semantic
                semantic.prefill(texts)
            except Exception:
                pass
        return saved
    except Exception as e:
        print(f"[Memory] fact extraction failed: {e}")
        return []
