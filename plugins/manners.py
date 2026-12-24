"""
plugins/manners.py — "call me Yugam", "be briefer", "give me more time to finish".

The settings behind how JARVIS talks to you live in core/manners.py; this is
the voice/panel front for them. A change to the name or brevity applies from
the next connect (main.py rebuilds the prompt then) and the tool result says
so; patience reaches the Gemini Live session at the next connect too, while the
pipeline engine reads it on every turn.
"""
from __future__ import annotations

from core import manners, names, outcome

PLUGIN = {
    "name": "manners",
    "description": (
        "Sets how the assistant talks to the user: the name to call them, how brief its "
        "answers are (brief/normal/detailed), how patient it is before deciding they have "
        "finished speaking (normal/patient/very_patient), and whether it keeps one voice. "
        "Use for 'call me Yugam', 'always be brief', 'give more detail', 'wait longer before "
        "answering', 'stop cutting me off'. learn_word keeps how a name or word is said and "
        "what it was misheard as, on every device: 'it's pronounced...', 'no, I said...'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["set", "status", "learn_word"]},
            "address_as": {"type": "STRING", "description": "Name to call the user"},
            "verbosity": {"type": "STRING", "enum": list(manners.VERBOSITIES)},
            "patience": {"type": "STRING", "enum": list(manners.PATIENCES)},
            "keep_one_voice": {"type": "BOOLEAN"},
            "word": {"type": "STRING", "description": "learn_word: the name or word, spelled correctly"},
            "sounds_like": {"type": "STRING", "description": "learn_word: respelled for an English reader, e.g. shiv-awn"},
            "heard_as": {"type": "STRING", "description": "learn_word: what it was wrongly taken for"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Name, brevity, patience.",
}

PLUGIN_SETTINGS = {
    "namespace": manners.NAMESPACE,
    "title": "MANNERS",
    "fields": [
        {"key": "address_as", "label": "Call me (blank = name from Settings)", "type": "text",
         "default": ""},
        {"key": "verbosity", "label": "Answer length", "type": "choice",
         "options": list(manners.VERBOSITIES), "default": "brief"},
        {"key": "patience", "label": "Patience before answering", "type": "choice",
         "options": list(manners.PATIENCES), "default": "patient"},
        {"key": "keep_one_voice", "label": "Keep one voice (only switch if it can't speak the language)",
         "type": "toggle", "default": True},
        {"key": "stop_word_check", "label": "Recognise 'stop' / 'wait' locally (needs faster-whisper)",
         "type": "toggle", "default": True},
        {"key": "quick_reply", "label": "Answer finished sentences sooner, wait longer on unfinished ones "
                                        "(needs faster-whisper)",
         "type": "toggle", "default": True},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        if parameters.get("action") == "learn_word":
            got = names.learn(parameters.get("word"), parameters.get("sounds_like"), parameters.get("heard_as") or ())
            if not got:
                return outcome.ask("manners", "Which name or word?")
            return outcome.done("manners", word=got["word"], say=got["say"], heard=", ".join(got["heard"]),
                                note="kept for every device; say it this way from now on")
        if str(parameters.get("action") or "status") == "set":
            values = {}
            name = str(parameters.get("address_as") or "").strip()
            if name:
                values["address_as"] = name[:40]
            if parameters.get("verbosity") in manners.VERBOSITIES:
                values["verbosity"] = parameters["verbosity"]
            if parameters.get("patience") in manners.PATIENCES:
                values["patience"] = parameters["patience"]
            if parameters.get("keep_one_voice") is not None:
                values["keep_one_voice"] = bool(parameters["keep_one_voice"])
            if not values:
                return outcome.ask("manners", "What should I change?")
            manners.save(values)
        cfg = manners.settings()
        return outcome.done("manners", address_as=manners.current_name(),
                            verbosity=cfg["verbosity"], patience=cfg["patience"],
                            keep_one_voice=cfg["keep_one_voice"],
                            note="applies from the next reconnect for the live voice; "
                                 "behave this way yourself from now on")
    except Exception as e:
        return outcome.failed("manners", f"could not change the setting: {e}")
