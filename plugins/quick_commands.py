"""
plugins/quick_commands.py — the switch for instant commands.

    "Which commands are instant?"                 action=status
    "Turn off instant commands"                   action=set enabled=false
    "Only do instant commands when I type"        action=set voice=false
    "Load all your tools at once"                 action=set all_tools=true   (from the next start)

The rules are in core/quick_commands.py, the listening in core/voice_rules.py, and which tools
Gemini is given in full in core/toolset.py.
"""
from __future__ import annotations

from core import outcome, quick_commands as qc, toolset
from memory.config_manager import save_plugin_config, update_config

PLUGIN = {
    "name": "quick_commands",
    "description": (
        "Instant commands: clear requests (volume, AC, lights, timers, reminders, opening apps, the time) run by "
        "fixed rules without the AI model. Use to turn them on or off, for typing or for voice, to say which "
        "exist, or to load every tool in full at the start instead of on demand (all_tools)."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "set"]},
            "enabled": {"type": "BOOLEAN", "description": "All instant commands"},
            "voice": {"type": "BOOLEAN", "description": "Instant commands by voice"},
            "all_tools": {"type": "BOOLEAN", "description": "Declare every tool in full (slower)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Instant commands switch.",
}

PLUGIN_SETTINGS = {
    "namespace": qc.NAMESPACE,
    "title": "INSTANT COMMANDS",
    "fields": [
        {"key": "enabled", "label": "Run clear, common commands at once, without the AI model", "type": "toggle",
         "default": True},
        {"key": "voice", "label": "Also by voice (needs faster-whisper; applies after a restart)", "type": "toggle",
         "default": True},
    ],
}

EXAMPLES = ("volume to 30, mute, brightness 40, AC on or off, AC to 24, AC off in 2 hours, bedroom lights off, "
            "a timer for 10 minutes, remind me at 5pm to call mum, open Spotify, next song, lock the PC, "
            "what time is it, 12% of 340, add milk to the shopping list")


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    try:
        if p.get("action") == "set":
            changed = {k: bool(p[k]) for k in ("enabled", "voice") if p.get(k) is not None}
            if changed:
                save_plugin_config(qc.NAMESPACE, changed)
            if p.get("all_tools") is not None:
                update_config(tool_loading="all" if p["all_tools"] else "smart")
                changed["all_tools"] = bool(p["all_tools"])
            if not changed:
                return outcome.ask("quick_commands", "Turn instant commands on or off?")
            return outcome.done("quick_commands", **changed, note="voice and all_tools apply after a restart")
        s = qc.settings()
        from importlib.util import find_spec
        voice = ("off" if not s["voice"] else "on" if find_spec("faster_whisper") else
                 "waiting for faster-whisper (pip install faster-whisper)")
        return outcome.done("quick_commands", enabled=s["enabled"], voice=voice,
                            all_tools=not toolset.smart(), examples=EXAMPLES)
    except Exception as e:
        return outcome.failed("quick_commands", str(e)[:160])
