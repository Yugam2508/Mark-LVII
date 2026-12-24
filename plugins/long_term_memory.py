"""
plugins/long_term_memory.py — ask the memory real questions, and make it forget for real.

    about        "What did I say about the GPU?"  facts + session notes + the conversation
                 log, ranked by meaning (memory/semantic.py), not only by matching words
    person       "What do you know about Ayse?" / "Tell me about Priya before I see her"
                 how you know them, what was last talked about, promises both ways, dates, gift
                 ideas (memory/people.py)
    people       "Who do you know in my life?"
    preferences  "What do I like?" / "How do I like to be helped?"
    learned      "What have you picked up about me lately?"  facts saved on its own
    forget       "Forget everything about my ex." First call previews, second (confirm=true)
                 removes it from facts, session notes, the log and the search cache, and
                 stops automatic learning from picking it up again (memory/recall.py)
    show         "Show me what you remember."  opens the MEMORY panel to search, correct or forget
    review       "Let's go through my memory."  the few facts that contradict each other, look out of
                 date or are there twice (memory/review.py). Offered once a week by itself
    review_answer  the user's answer to one of them; only that changes anything
    status       which search engine is running

The logic lives in memory/recall.py, memory/extract.py and memory/semantic.py.
"""
from __future__ import annotations

import datetime as dt
import threading
import time

from core import outcome

PLUGIN = {
    "name": "long_term_memory",
    "description": (
        "The user's long-term memory beyond single facts. Use for: 'what did I say/tell you about X' "
        "(action about; searches stored facts, past session notes and the full conversation log by "
        "meaning); 'what do you know about <person>', 'tell me about <person> before I see them' (person: how the user "
        "knows them, what was last talked about, promises both ways, birthday, gift ideas; asked before a meeting, "
        "say the open promises and the last talk first, briefly); 'who do you know in my life' "
        "(people); 'what do I like', 'what are my preferences' (preferences); 'what have you "
        "learned/picked up about me' (learned); 'forget X', 'delete everything about X', 'never "
        "remember X' (forget: call FIRST without confirm to see what would go, tell the user, and "
        "call again with confirm=true only after they say yes); 'show me what you remember', 'let me correct what "
        "you know' (show: opens the memory panel on the PC, query = what to search it for); 'go through / tidy up / review my memory' "
        "(review: ask about the items ONE at a time, then review_answer with that item's id as query and the "
        "choice the user made; never answer for them); which search engine is used "
        "(status). Prefer this over saying you don't remember."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["about", "person", "people", "preferences",
                                                  "learned", "forget", "show", "review",
                                                  "review_answer", "status"]},
            "query": {"type": "STRING",
                      "description": "about/forget: the topic in a few words. person: the name. review_answer: the item's id"},
            "confirm": {"type": "BOOLEAN",
                        "description": "forget only: true once the user agreed to the preview"},
            "choice": {"type": "STRING", "enum": ["newer", "older", "merge", "keep", "gone"],
                       "description": "review_answer only: what the user answered"},
            "keep_conversations": {"type": "BOOLEAN",
                                   "description": "forget only: true to keep the word-for-word "
                                                  "log lines (default removes them too)"},
            "days": {"type": "INTEGER", "description": "about/learned: how far back (days)"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Memory: what did I say about X, person profiles, preferences, forget X.",
}

PLUGIN_SETTINGS = {
    "namespace": "long_term_memory",
    "title": "LONG-TERM MEMORY",
    "fields": [
        {"key": "auto_learn", "label": "Learn facts from our conversations (after each chat)",
         "type": "toggle", "default": True},
        {"key": "mention_hints", "label": "\"You mentioned…\": give Jarvis what you said on earlier "
                                          "days when it comes up again (quiet, never interrupts)",
         "type": "toggle", "default": True},
        {"key": "weekly_review", "label": "Once a week, offer to go through facts that contradict each other or look "
                                          "out of date (nothing changes without your answer)",
         "type": "toggle", "default": True},
        {"key": "engine", "label": "Search engine: auto, fastembed (pip install fastembed), "
                                   "ollama (with EmbeddingGemma or nomic-embed-text) or builtin",
         "type": "choice", "options": ["auto", "fastembed", "ollama", "builtin"],
         "default": "auto"},
        {"key": "ollama_model", "label": "Ollama embedding model", "type": "text",
         "placeholder": "the best one installed"},
    ],
}


def _show(player, title: str, text: str) -> None:
    if player and text:
        try:
            player.show_content(title, text[:4000])
        except Exception:
            pass


def about_person(name: str, player=None) -> str:
    """Everything kept about one person, or which of two people is meant. keep_in_touch answers with it too."""
    from memory import people
    c = people.card(name)
    if c["which"]:
        return outcome.ask("memory_person", f"Which one: {', '.join(c['which'])}?")
    if people.empty(c):
        return outcome.done("memory_person", name=name, known="nothing")
    body = people.text(c)
    _show(player, f"PERSON · {c['name'].upper()}", body)
    return (outcome.done("memory_person", name=c["name"], open_promises=len(c["yours"]) + len(c["theirs"]))
            + "\n" + outcome.untrusted("memory", body))


def run(parameters: dict, player=None, session_memory=None) -> str:
    from memory import recall
    action = str(parameters.get("action") or "about").lower()
    q = str(parameters.get("query") or "").strip()
    try:
        if action == "about":
            if not q:
                return outcome.ask("memory_about", "About what?")
            r = recall.about(q, days=int(parameters.get("days") or 90))
            if not (r["facts"] or r["sessions"] or r["said"]):
                return outcome.done("memory_about", matches=0, query=q)
            body = "\n".join(
                (["Stored facts:"] + r["facts"] if r["facts"] else [])
                + (["Past sessions:"] + r["sessions"] if r["sessions"] else [])
                + (["Said in conversation (newest and closest first):"] + r["said"] if r["said"] else []))
            _show(player, f"MEMORY · {q.upper()}", body)
            return (outcome.done("memory_about", facts=len(r["facts"]), sessions=len(r["sessions"]),
                                 lines=len(r["said"]))
                    + "\n" + outcome.untrusted("memory and conversation log", body))

        if action == "person":
            if not q:
                return outcome.ask("memory_person", "Who?")
            return about_person(q, player)

        if action == "people":
            names = recall.people()
            return outcome.done("memory_people", count=len(names), names=", ".join(names) or "none")

        if action == "preferences":
            p = recall.preferences()
            body = "\n".join(
                (["Likes and habits:"] + p["likes_and_habits"] if p["likes_and_habits"] else [])
                + (["How they want to be helped:"] + p["how_to_help"] if p["how_to_help"] else [])
                + (["Other:"] + p["other"] if p["other"] else []))
            if not body:
                return outcome.done("memory_preferences", count=0)
            _show(player, "PREFERENCES", body)
            return outcome.done("memory_preferences") + "\n" + outcome.untrusted("memory", body)

        if action == "learned":
            rows = recall.learned(int(parameters.get("days") or 14))
            if not rows:
                return outcome.done("memory_learned", count=0)
            body = "\n".join(rows)
            _show(player, "LEARNED ON MY OWN", body)
            return (outcome.done("memory_learned", count=len(rows),
                                 note="user can say 'forget <x>' to remove any of these")
                    + "\n" + outcome.untrusted("memory", body))

        if action == "forget":
            if not q:
                return outcome.ask("memory_forget", "What should I forget?")
            keep_log = bool(parameters.get("keep_conversations"))
            if not parameters.get("confirm"):
                f = recall.find_to_forget(q)
                n_lines = 0 if keep_log else len(f["lines"])
                if not (f["facts"] or f["earlier"] or f["sessions"] or f["people"] or n_lines):
                    return outcome.done("memory_forget_preview", topic=q, found=0)
                preview = "\n".join(f"{c}/{k}: {v}" for c, k, v in f["facts"][:10])
                preview += "".join(f"\n{c}/{k}, earlier value: {v}" for c, k, v in f["earlier"][:5])
                preview += "".join(f"\n{line}" for line in f["people"][:10])
                return (outcome.ask("memory_forget",
                                    "Tell the user what will be forgotten and ask to confirm; then "
                                    "call again with confirm=true",
                                    topic=q, facts=len(f["facts"]) + len(f["earlier"]), session_notes=len(f["sessions"]),
                                    promises_dates_and_notes=len(f["people"]),
                                    conversation_lines=n_lines)
                        + ("\n" + outcome.untrusted("memory", preview) if preview else ""))
            r = recall.forget(q, include_conversations=not keep_log)
            if player:
                try:
                    player.write_log(f"SYS: Forgot '{q}': {r['facts']} facts, {r['sessions']} "
                                     f"session notes, {r['lines']} conversation lines")
                except Exception:
                    pass
            return outcome.done("memory_forget", topic=q, facts=r["facts"],
                                session_notes=r["sessions"], conversation_lines=r["lines"],
                                promises_dates_and_notes=r["people"],
                                will_not_relearn=True)

        if action == "show":
            if not hasattr(player, "show_memory"):
                return outcome.failed("memory_show", "the memory panel is only on the PC's own window")
            from memory import browse
            player.show_memory(q)
            return outcome.done("memory_show", facts=len(browse.rows(q)), search=q or None)

        if action == "review":
            from memory import review
            todo = review.items()
            if not todo:
                return outcome.done("memory_review", to_look_at=0, note="everything looks fine")
            body = "\n".join(f"id {i['id']}: {i['question']} "
                             + " | ".join(f"{f['title']}: {f['value']} ({f['updated'] or 'no date'})" for f in i["facts"])
                             + f" | choices: {', '.join(c for c, _l in i['choices'])}" for i in todo)
            return (outcome.done("memory_review", to_look_at=len(todo),
                                 note="ask about the first in your own words, wait for the answer, call review_answer, "
                                      "then the next; stop when the user has had enough. newer/older = which one is right, "
                                      "keep = both right or still true, gone = no longer true")
                    + "\n" + outcome.untrusted("memory", body))

        if action == "review_answer":
            from memory import review
            choice = str(parameters.get("choice") or "").lower()
            if not q or not choice:
                return outcome.ask("memory_review_answer", "Which one, and what is right?")
            try:
                review.settle(q, choice)
            except (LookupError, ValueError) as e:
                return outcome.failed("memory_review_answer", str(e))
            return outcome.done("memory_review_answer", choice=choice, left=len(review.items()))

        if action == "status":
            from memory import extract, semantic
            return outcome.done("memory_status", search_engine=semantic.engine_name(),
                                auto_learn=extract.enabled())

        return outcome.failed("memory", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"memory_{action}", str(e)[:160])


def _loop() -> None:
    time.sleep(600)
    while True:
        try:
            if 9 <= dt.datetime.now().hour < 21:
                from memory import review
                review.offer()
        except Exception as e:
            print(f"[Memory] weekly review: {type(e).__name__}: {e}")
        time.sleep(2 * 3600)                    # low priority: when there was no good moment, another try


threading.Thread(target=_loop, name="memory_review", daemon=True).start()
