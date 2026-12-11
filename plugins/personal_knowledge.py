"""
plugins/personal_knowledge.py — how the things in your life connect, what you talked about when,
and what you said you'd do.

    related      "What's connected to my thesis?" / "What do you know links to Ayse?"
    connect      "How do I know Wei?" / "How is Wei connected to the hackathon?"
    relate       "Remember that Wei is in my lab group."  (a stated link, synced)
    unrelate     "Wei isn't in my lab group any more."
    map          "Who and what matters most in my life?"  the most connected things
    when         "When did we last talk about the internship?"  days, newest first, every computer
    recap        "What did we talk about last Tuesday / this week?"
    followups    "What did I say I'd do?"  plans you mentioned, with when they're due
    done / drop  "I did the Prof Lim email" / "forget the gym one"
    add_followup "Follow up with me about the visa form on Friday"
    everything   "Search everything for 'GPU'": memory, past conversations, and your documents
    checkup      "Is my memory up to date?"  duplicates, conflicts, stale facts
    still_true / outdated   answer to "you told me X, still true?" (or name the fact)
    tidy         "Merge the duplicates"

Logic: memory/graph.py, memory/episodes.py, memory/mentions.py, plugins/knowledge_base.py.
"""
from __future__ import annotations

from core import outcome

PLUGIN = {
    "name": "personal_knowledge",
    "description": (
        "The user's personal knowledge graph, conversation timeline and follow-ups. Use for: what is "
        "connected/related to a person, project or place (related); how two things are connected, "
        "'how do I know X' (connect, query=a, other=b; b defaults to the user); 'remember that X is "
        "my/works at/part of Y' as a LINK between two things (relate: query, relation, other) and "
        "removing one (unrelate); who/what matters most in their life (map); 'when did we last talk "
        "about X' (when); 'what did we talk about yesterday/last Tuesday/this week' (recap, "
        "day=...); 'what did I say I'd do', open follow-ups (followups), marking one done or "
        "dropping it (done/drop, query=words of it or its number), adding one (add_followup, "
        "query=task, day=when); and one search across memory, past conversations and their "
        "documents at once (everything); a memory check-up for duplicates, conflicts and stale facts "
        "(checkup); the user's answer to 'still true?' (still_true, or outdated to remove it; query empty "
        "means the fact last asked about); removing duplicate facts (tidy). Single facts still go to save_memory/long_term_memory."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["related", "connect", "relate", "unrelate", "map",
                                                  "when", "recap", "followups", "done", "drop",
                                                  "add_followup", "everything", "checkup",
                                                  "still_true", "outdated", "tidy"]},
            "query": {"type": "STRING", "description": "The person/thing/topic, or the follow-up"},
            "other": {"type": "STRING", "description": "connect/relate/unrelate: the second thing"},
            "relation": {"type": "STRING",
                         "description": "relate: how query relates to other, e.g. 'works at', "
                                        "'is in', 'supervises', 'sister of'"},
            "day": {"type": "STRING",
                    "description": "recap: today, yesterday, last tuesday, this week, last week, "
                                   "last 7 days, YYYY-MM-DD. add_followup: when it is due"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Knowledge graph (related/connect/relate), when/recap of past chats, follow-ups.",
}


def _show(player, title: str, text: str) -> None:
    if player and text:
        try:
            player.show_content(title, text[:4000])
        except Exception:
            pass


def _ago(day: str) -> str:
    from memory import mentions
    return mentions._ago(day)


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "related").lower()
    q = str(parameters.get("query") or "").strip()
    other = str(parameters.get("other") or "").strip()
    try:
        if action in ("related", "connect", "relate", "unrelate", "map"):
            from memory import graph
            if action == "relate":
                if not q or not other:
                    return outcome.ask("graph_relate", "Which two things should I link?")
                rel = str(parameters.get("relation") or "related to").strip()
                graph.relate(q, rel, other)
                return outcome.done("graph_relate", link=f"{q} {rel} {other}", synced=True)
            if action == "unrelate":
                if not q or not other:
                    return outcome.ask("graph_unrelate", "Which link should I remove?")
                n = graph.unrelate(q, other, str(parameters.get("relation") or ""))
                return outcome.done("graph_unrelate", removed=n,
                                    note=None if n else "no stated link between them; links from "
                                    "facts go when the fact is forgotten")
            g = graph.build()
            if action == "map":
                rows = graph.hubs(12, g)
                st = graph.stats(g)
                if not rows:
                    return outcome.done("graph_map", nodes=st["nodes"], note="nothing linked yet")
                body = "\n".join(f"{r['name']} ({r['kind']}): {r['links']} links" for r in rows)
                _show(player, "YOUR WORLD", body)
                return outcome.done("graph_map", **{k: v for k, v in st.items() if k != "as_of"}) + \
                    "\n" + outcome.untrusted("memory", body)
            if not q:
                return outcome.ask(f"graph_{action}", "About whom or what?")
            if action == "related":
                r = graph.neighbors(q, 12, g)
                if not r["found"]:
                    return outcome.done("graph_related", name=q, found=False,
                                        note="not in memory; try long_term_memory about")
                body = "\n".join(f"{l['name']} ({l['kind']}): {l['how']}" for l in r["links"])
                _show(player, f"LINKED · {r['name'].upper()}", body)
                return outcome.done("graph_related", name=r["name"], kind=r["kind"], links=r["total"]) + \
                    ("\n" + outcome.untrusted("memory", body) if body else "")
            # connect
            r = graph.path(q, other or "you", g)
            if not r["found"]:
                return outcome.done("graph_connect", found=False, unknown=", ".join(r["missing"]))
            if r["steps"] is None:
                return outcome.done("graph_connect", a=q, b=other or "you", connected=False)
            body = "\n".join(f"{s['from']} → {s['to']}: {s['how']}" for s in r["steps"])
            _show(player, "HOW IT CONNECTS", body)
            return outcome.done("graph_connect", a=q, b=other or "you", hops=len(r["steps"])) + \
                ("\n" + outcome.untrusted("memory", body) if body else "")

        if action == "when":
            from memory import episodes
            if not q:
                return outcome.ask("history_when", "Talk about what?")
            hits = episodes.when(q)
            if not hits:
                return outcome.done("history_when", topic=q, days=0)
            body = "\n".join(f"{h['day']} ({_ago(h['day'])}, {h['device']})" +
                             (f": {h['line']}" if h["line"] else "") for h in hits)
            _show(player, f"WHEN · {q.upper()}", body)
            return outcome.done("history_when", topic=q, days=len(hits), last=hits[0]["day"]) + \
                "\n" + outcome.untrusted("conversation memory", body)

        if action == "recap":
            from memory import episodes
            day = str(parameters.get("day") or q or "today")
            try:
                r = episodes.recap(day)
            except ValueError:
                return outcome.ask("history_recap", "Which day? (yesterday, last Tuesday, this week, a date)")
            if not r["episodes"] and not r["sessions"]:
                return outcome.done("history_recap", range=f"{r['from']}..{r['to']}", found=0)
            lines = [f"{e['day']} on {e['device']}, {e.get('start')}-{e.get('end')}: "
                     f"{', '.join(e.get('topics', [])[:8])}" +
                     ("\n   " + "\n   ".join(e.get("highlights", [])) if e.get("highlights") else "")
                     for e in sorted(r["episodes"], key=lambda e: e["day"])]
            lines += [f"Session {s.get('date', '')[:16]}: {s.get('summary', '')}" for s in r["sessions"][-6:]]
            body = "\n".join(lines)
            _show(player, f"RECAP · {r['from']}" + ("" if r["from"] == r["to"] else f" → {r['to']}"), body)
            return outcome.done("history_recap", range=f"{r['from']}..{r['to']}",
                                days=len({e['day'] for e in r['episodes']}), sessions=len(r["sessions"])) + \
                "\n" + outcome.untrusted("conversation memory", body)

        if action in ("followups", "done", "drop", "add_followup"):
            from memory import mentions
            if action == "add_followup":
                if not q:
                    return outcome.ask("followup_add", "Follow up on what?")
                r = mentions.add(q, str(parameters.get("day") or ""))
                return outcome.done("followup_add", task=r["task"], due=r["due"])
            if action in ("done", "drop"):
                hit = mentions.set_status(q, "done" if action == "done" else "dropped")
                if not hit:
                    rows = mentions.open_followups()
                    return outcome.ask(f"followup_{action}", "Which one?",
                                       open=" | ".join(f"{i}. {r['value']}" for i, r in enumerate(rows[:8], 1))
                                       or "none")
                return outcome.done(f"followup_{action}", task=hit["value"])
            rows = mentions.open_followups()
            if not rows:
                return outcome.done("followups", open=0)
            body = "\n".join(f"{i}. {r['value']} — said {_ago(r.get('said', ''))}, due {r.get('due')}"
                             for i, r in enumerate(rows, 1))
            _show(player, "YOU SAID YOU'D…", body)
            return outcome.done("followups", open=len(rows)) + "\n" + outcome.untrusted("memory", body)

        if action == "everything":
            if not q:
                return outcome.ask("search_everything", "Search for what?")
            parts = []
            from memory import recall
            r = recall.about(q, days=365, limit=6)
            if r["facts"]:
                parts.append("Memory:\n" + "\n".join(r["facts"]))
            if r["said"] or r["sessions"]:
                parts.append("Conversations:\n" + "\n".join(r["sessions"] + r["said"]))
            try:
                from memory import episodes
                other_pc = [h for h in episodes.when(q) if h["device"] != episodes._device()]
                if other_pc:
                    parts.append("On your other computers:\n" + "\n".join(
                        f"{h['day']} ({h['device']}): {h['line']}" for h in other_pc))
            except Exception:
                pass
            try:
                from plugins import knowledge_base as kb
                kb._ensure_fresh()
                hits = kb.search(q, k=3)
                if hits:
                    parts.append("Documents:\n" + "\n".join(f"[{n}] {p[:500]}" for _s, n, p in hits))
            except Exception as e:
                print(f"[Knowledge] {e}")
            if not parts:
                return outcome.done("search_everything", query=q, matches=0)
            body = "\n\n".join(parts)
            _show(player, f"EVERYTHING · {q.upper()}", body)
            return outcome.done("search_everything", query=q, sections=len(parts)) + "\n" + \
                outcome.untrusted("memory, conversations and documents", body)

        if action in ("checkup", "still_true", "outdated", "tidy"):
            from memory import checkup
            if action == "still_true":
                ref = checkup.confirm(q)
                return outcome.done("memory_confirm", fact=ref) if ref else \
                    outcome.ask("memory_confirm", "Which fact?")
            if action == "outdated":
                gone = checkup.outdated(q)
                return outcome.done("memory_outdated", removed=gone,
                                    note="ask if there is a new value to save") if gone else \
                    outcome.ask("memory_outdated", "Which fact is out of date?")
            if action == "tidy":
                return outcome.done("memory_tidy", removed_duplicates=checkup.merge_duplicates())
            r = checkup.checkup()
            lines = [f"Duplicate: {a[0]}/{a[1]} = {a[2]}  ~  {b[1]} = {b[2]}" for a, b in r["duplicates"][:8]]
            lines += [f"Conflict: {a[0]}/{a[1]} = {a[2]}  vs  {b[1]} = {b[2]}" for a, b in r["conflicts"][:8]]
            lines += [f"Maybe outdated ({why}): {c}/{k} = {v}" for c, k, v, why in r["stale"][:12]]
            body = "\n".join(lines)
            _show(player, "MEMORY CHECK-UP", body or "All good.")
            return outcome.done("memory_checkup", facts=r["facts"], duplicates=len(r["duplicates"]),
                                conflicts=len(r["conflicts"]), stale=len(r["stale"]),
                                note="offer to tidy duplicates; ask about conflicts/stale one at a time"
                                if lines else None) + ("\n" + outcome.untrusted("memory", body) if body else "")

        return outcome.failed("personal_knowledge", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"personal_knowledge_{action}", f"{type(e).__name__}: {str(e)[:150]}")
