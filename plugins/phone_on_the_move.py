"""
plugins/phone_on_the_move.py — the phone's hands-free mode, switched from the PC.

    "Driving mode" / "I'm going for a run"     start (+ how)
    "Stop driving mode" / "I'm back"           stop
    "What did they say?"                       read (the message the phone read out last)
    "When should I leave?"                     leave (the next event with a place)

The phone does the work (android/.../GoMode.kt): it reads messages out, says when to leave and shows large buttons.
"""
from __future__ import annotations

from core import outcome

PLUGIN = {
    "name": "phone_on_the_move",
    "description": (
        "Hands-free mode on the user's phone for walking, running, cycling or driving: it reads messages out there and "
        "says when to leave. start (+ how), stop, status, read (the last message it read out, again), leave (when to "
        "leave for the next event with a place, also while the mode is off)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "stop", "status", "read", "leave"]},
            "how": {"type": "STRING", "enum": ["walk", "run", "cycle", "drive"], "description": "For start"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Driving / walking / running mode on the phone: messages read out, when to leave.",
}


def _phone(action: str, args: dict) -> dict:
    from plugins.phone_control import phone
    return phone(action, args)


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        r = _phone("on_the_move", {"action": action, "how": str(parameters.get("how") or "")})
    except Exception as e:
        return outcome.failed("phone_on_the_move", str(e))
    if not r.get("ok"):
        return outcome.failed("phone_on_the_move", r.get("text") or "no answer")
    if action in ("start", "stop"):
        return outcome.done("phone_on_the_move", result=r.get("text", ""))
    # What somebody wrote, or the name of an event somebody else may have sent.
    return outcome.done("phone_on_the_move") + "\n" + outcome.untrusted("phone", r.get("text", ""))
