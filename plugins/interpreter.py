"""
plugins/interpreter.py — "Jarvis, interpret between me and her in Mandarin."

Everything said in one language is said in the other, out loud and on screen, both ways, until "stop". This only
switches it on and off. While it is on the conversation runs in a session of its own, without tools, memory or
anything about the user (core/interpreting.py, main.py), so the other person's words can only be translated.
"""
from __future__ import annotations

from core import dictation, interpreting, outcome


def active() -> bool:
    return interpreting.active()


PLUGIN = {
    "name": "interpreter",
    "description": (
        "Live interpreter between the user and somebody who speaks another language: both ways, out loud, until the "
        "user says stop. Use for 'interpret for me', 'interpret between me and her in Mandarin', 'be my translator'. "
        "Not for translating one sentence or a text: do that yourself. If you don't know the other person's language, ask."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "stop", "status"]},
            "language_a": {"type": "STRING", "description": "The user's own language; English if not said"},
            "language_b": {"type": "STRING", "description": "The other person's language, e.g. Mandarin"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Live two-way interpreter: start / stop.",
}


def _offline() -> bool:
    from core import addons
    return getattr(addons.assistant(), "_offline_plan", None) is not None


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    if action == "start":
        a = interpreting.language(parameters.get("language_a") or "English")
        b = interpreting.language(parameters.get("language_b") or "")
        if not b or a == b:
            return outcome.ask("interpreter", "Which language does the other person speak?")
        if _offline():
            return outcome.failed("interpreter_start", "interpreting needs the internet and Gemini, and neither answers right now")
        if dictation.active():      # the recording has the microphone, so nobody would be heard
            return outcome.failed("interpreter_start", "notes are being taken; say 'stop taking notes' first")
        interpreting.start(a, b)
        return outcome.done("interpreter_start", between=f"{a} and {b}",
                            note="say nothing now: the interpreter introduces itself to both people in a moment")
    if action == "stop":
        return outcome.done("interpreter_stop", was_on=interpreting.stop(), note="answer normally again")
    on = interpreting.active()
    return outcome.done("interpreter_status", on=on, between=" and ".join(interpreting.pair()) if on else None)
