"""
plugins/stay_silent.py — lets the model choose silence, and sets "who am I talking to".

    (speech clearly meant for someone else)   action=silent
    "Only answer when I say your name"        action=mode mode=strict
    "Stop ignoring me" / "answer everything"  action=mode mode=off
    "Back to normal listening"                action=mode mode=smart

WHY A TOOL: Gemini Live hears raw audio, so nothing can pre-filter its text the way
providers/engine_pipeline.py does. The model needs a deliberate way to say "that was
not for me" that is not an empty reply (which looks like a dropped connection).
The decision logic for everything else lives in core/addressee.py.
"""
from __future__ import annotations

from core import addressee
from memory.config_manager import save_plugin_config

PLUGIN = {
    "name": "stay_silent",
    "description": (
        "Call with action='silent' when the user's speech is clearly NOT addressed to you "
        "(talking to another person, on a call, to themselves, a sentence ABOUT you in the "
        "third person such as 'Jarvis is so slow'). After it returns, say nothing at all. "
        "Never use it when you were named, asked a question, or are unsure: when unsure, answer. "
        "Use action='mode' to change how strictly you ignore others: 'smart' (default), "
        "'strict' (answer only when called by name) or 'off' (answer everything). For 'I'm "
        "talking to someone' / 'I'm on a call' use the conversation tool's pause instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["silent", "mode", "status"]},
            "mode": {"type": "STRING", "enum": ["off", "smart", "strict"]},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Stay silent when speech isn't for me; set how strictly I ignore others.",
}

PLUGIN_SETTINGS = {
    "namespace": addressee.NAMESPACE,
    "title": "WHO I'M TALKING TO",
    "fields": [
        {"key": "mode", "label": "Ignore speech not meant for JARVIS (off / smart / strict = only when named)",
         "type": "choice", "options": ["off", "smart", "strict"], "default": "smart"},
        {"key": "window_s", "label": "After JARVIS speaks, treat replies as for it for (seconds)",
         "type": "choice", "options": ["10", "20", "30", "60"], "default": "20"},
        {"key": "calls", "label": "Be warier while another app is using the microphone (calls)",
         "type": "toggle", "default": True},
        {"key": "ask_model", "label": "Pipeline engine: let a fast model settle unclear cases",
         "type": "toggle", "default": True},
        {"key": "gate_mic", "label": "Live engine: stop streaming the mic when I'm clearly not talking to it",
         "type": "choice", "options": ["off", "private", "calls"], "default": "private"},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = (parameters or {}).get("action", "silent")
        if action == "silent":
            try:
                from core import presence
                presence.note_not_addressed()   # so proactive alerts become cards
            except Exception:
                pass
            if player is not None:
                try:
                    player.write_log("SYS: ignored speech not meant for me")
                except Exception:
                    pass
            return "[SILENT] Not addressed to you. Say nothing, not even an acknowledgement."
        if action == "mode":
            m = str((parameters or {}).get("mode") or "").lower()
            if m not in addressee.MODES:
                return "Say which mode: off, smart or strict."
            save_plugin_config(addressee.NAMESPACE, {"mode": m})
            return {"off": "Okay, I'll answer everything I hear.",
                    "smart": "Back to normal: I'll answer when it sounds meant for me.",
                    "strict": "Understood, I'll only answer when you say my name."}[m]
        s = addressee.settings()
        return f"Ignoring others: {s['mode']}."
    except Exception as e:
        return f"Couldn't change that: {e}"
