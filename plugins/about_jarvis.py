"""
plugins/about_jarvis.py — "what's new?", "which Mark are you?", "what can you do?"

The assistant has no memory of being updated, so without this it guesses — and
usually says nothing changed. This answers from core/edition.py, the same list
the WHAT'S NEW panel shows, and opens that panel. What it can do comes from
core/abilities.py, the same list F1 shows.
"""
from __future__ import annotations

from core import abilities, edition, outcome

PLUGIN = {
    "name": "about_jarvis",
    "description": (
        "Answers questions about the assistant itself: what's new since the last update, "
        "which Mark is running (releases are named by Mark, e.g. Mark LXI — never call it a "
        "'version'), and what it can do. Use for 'what's new', 'did you update', 'what changed', "
        "'which Mark are you', 'what version are you', 'what can you do', 'what can you do with my "
        "phone?' (about='phone'), 'can you…?' when unsure. Always use "
        "this instead of guessing — you do not otherwise know what was added."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["whats_new", "mark", "capabilities"]},
            "about": {"type": "STRING", "description": "capabilities: the topic they asked about, in English"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "What's new / which Mark / capabilities of the assistant.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "whats_new")
    try:
        if action == "capabilities":
            about = str(parameters.get("about") or "").strip()
            found = abilities.search(about) if about else []
            if found:
                text = abilities.as_text(found)
                if player:
                    player.show_content(f"WHAT I CAN DO · {about.upper()[:40]}", text)
                return outcome.done("capabilities", about=about,
                                    note="these are on screen; mention the two or three that fit best") + "\n" + text
            if player:
                player.show_content(f"WHAT I CAN DO · {edition.tag()}",
                                    abilities.as_text() + "\n\nKEYS\n" + abilities.KEYS)
            # The whole list is long, and it is on screen: the model gets the topics and one example of each.
            text = "\n".join(f'{t}: "{rows[0][0]}"' for t, rows in abilities.ABILITIES)
            return outcome.done("capabilities", mark=edition.tag(), nothing_listed_for=about or None,
                                note="the full list is on screen, and F1 searches it; mention three or four things "
                                     "that fit what they seem to want, then offer to go into one topic") + "\n" + text
        if action in ("mark", "version"):
            return outcome.done("mark", mark=edition.tag(), date=edition.DATE,
                                edition=edition.edition_name())
        if player:
            player.show_content(f"WHAT'S NEW · {edition.tag()}", edition.whats_new_text())
        return outcome.done("whats_new", mark=edition.tag(), date=edition.DATE,
                            note="summarise the top items in a sentence or two; the full list "
                                 "is on screen") + "\n" + edition.whats_new_text()
    except Exception as e:
        return outcome.failed("about", str(e)[:150])
