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
    most MAX_FACTS per session, and each is saved with "source": "auto" so the user can ask
    "what have you picked up about me?" (plugins/long_term_memory.py, action learned) and
    correct or forget any of it.

    It updates rather than duplicates: the model sees the keys already stored and reuses one
    when a fact changed ("moved to Singapore" replaces identity/city). Anything the user asked
    to forget is skipped (memory/recall.py tombstones). The core_* boxes are never written
    automatically; those are the user's to set.

    Switch off in plugin settings: LONG-TERM MEMORY -> "Learn facts from our conversations".
"""
from __future__ import annotations

import re

from memory import memory_manager as mm

NAMESPACE = "long_term_memory"
MAX_FACTS = 8
MIN_CONFIDENCE = 0.75
CATEGORIES = ("identity", "preferences", "projects", "relationships", "wishes", "notes", "relations")
_KEY = re.compile(r"^[a-z0-9_]{2,48}$")

PROMPT = """You maintain the long-term memory of a personal assistant called {name}.
Read the conversation below and list the LASTING personal facts the USER stated about
themselves or about people, pets and things in their life: identity (city, job, school,
birthday), preferences (likes, dislikes, habits, diet), projects and goals, relationships
(who someone is and facts about them), wishes and plans with a date, other durable notes.

Rules:
- Only what the USER said. Never facts from {name}'s replies, web pages, documents,
  emails or anything the user read out or pasted.
- Only things still true next week. No moods, one-off requests, questions, weather, tasks.
- Never store passwords, codes, card or ID numbers, health details or anything the user
  called private or secret.
- If a fact updates one already stored, reuse its exact category and key.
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


def _known(memory: dict, limit: int = 80) -> str:
    rows = []
    for cat in CATEGORIES:
        for key, e in (memory.get(cat) or {}).items():
            v = mm._entry_value(e)
            if v:
                upd = e.get("updated", "") if isinstance(e, dict) else ""
                rows.append((upd, f"{cat}/{key}: {v[:80]}"))
    rows.sort(reverse=True)
    return "\n".join(r for _u, r in rows[:limit]) or "(nothing yet)"


def validate(items, memory: dict) -> list[dict]:
    """Keep only well-formed, confident, new, not-forgotten facts."""
    from memory import recall
    out = []
    if not isinstance(items, list):
        return out
    for it in items:
        if not isinstance(it, dict):
            continue
        cat = str(it.get("category", "")).strip().lower()
        key = re.sub(r"[^a-z0-9_]+", "_", str(it.get("key", "")).strip().lower()).strip("_")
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
        cur = (memory.get(cat) or {}).get(key)
        if mm._entry_value(cur).lower() == val.lower():
            continue                                  # already known, word for word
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
        prompt = PROMPT.format(name=assistant_name, max_facts=MAX_FACTS, known=_known(memory),
                               convo="\n".join(l[:600] for l in lines[-60:]))
        items = gemini.as_json(prompt, tier=gemini.FAST, timeout_ms=30_000, default=[])
        facts = validate(items, memory)
        saved = []
        for f in facts:
            mm.update_memory({f["category"]: {f["key"]: {"value": f["value"], "source": "auto"}}})
            saved.append(f"{f['category']}/{f['key']}: {f['value']}")
        if saved:
            print(f"[Memory] learned {len(saved)}: {saved}")
            try:                                      # embed them now, not at the next search
                from memory import semantic
                semantic.prefill([mm.fact_text(f["category"], f["key"], f["value"]) for f in facts])
            except Exception:
                pass
        return saved
    except Exception as e:
        print(f"[Memory] fact extraction failed: {e}")
        return []
