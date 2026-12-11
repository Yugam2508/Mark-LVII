"""
plugins/voice_profile.py — teach JARVIS your voice, so other people's voices
don't interrupt it (and, with the addressed-to-me track, don't give it orders).

    "Jarvis, learn my voice"          action=enroll   (about 25 s of you talking)
    "Forget my voice"                 action=delete
    "Do you know my voice?"           action=status
    "Who am I talking to?" / "Is that me?"   action=who  (current speaker verdict + score)
    "Be stricter about my voice"      action=set sensitivity=strict

The work is in core/speaker_id.py (local sherpa-onnx speaker model, ~30 MB,
fetched the first time you enrol). Only a 256-number voice print is stored in
memory/voiceprint.json — never audio. Not enrolled, or sherpa-onnx not
installed: nothing changes from how JARVIS behaves today.

Settings: ⚙ → PLUGIN SETTINGS → VOICE PROFILE, with a LEARN MY VOICE button.
"""
from __future__ import annotations

import threading

from core import outcome, speaker_id as sid
from memory.config_manager import get_plugin_config, save_plugin_config

NAMESPACE = sid.NAMESPACE

PLUGIN = {
    "name": "voice_profile",
    "description": (
        "Learns the owner's voice so JARVIS can tell the owner from other people. "
        "Use when the user says 'learn my voice', 'recognise my voice', 'forget my "
        "voice', asks if you know their voice, or wants voice recognition stricter "
        "or more relaxed. Also for 'who am I talking to', 'is that me', 'do you know "
        "who's speaking' (action=who)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["enroll", "status", "delete", "set", "who"]},
            "sensitivity": {"type": "STRING", "enum": list(sid.PRESETS),
                            "description": "strict = fewest strangers pass, relaxed = fewest misses"},
            "enabled": {"type": "BOOLEAN"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Learn and check the owner's voice.",
}


def _enroll_blocking(values: dict | None = None):
    """The settings button: runs on a worker thread, so blocking is fine."""
    ok, msg = sid.enrol()
    return ok, msg


PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "VOICE PROFILE",
    "fields": [
        {"key": "enabled", "label": "Recognise my voice (only acts once you have taught it)",
         "type": "toggle", "default": True},
        {"key": "sensitivity", "label": "Sensitivity (strict = fewest strangers get through, relaxed = fewest misses)",
         "type": "choice", "options": list(sid.PRESETS), "default": sid.DEFAULT_PRESET},
        {"key": "threshold", "label": "Threshold override, 0.10-0.95 (empty = use sensitivity)",
         "type": "text", "placeholder": "0.50"},
        {"key": "barge_unsure", "label": "A voice I can't judge while I'm talking (e.g. just 'stop')",
         "type": "choice", "options": ["allow", "ignore"], "default": "allow"},
        {"key": "adapt", "label": "Keep learning from turns I'm sure are you", "type": "toggle", "default": True},
        {"key": "model", "label": "Voice model (downloaded once, ~30 MB)",
         "type": "choice", "options": list(sid.MODELS), "default": sid.DEFAULT_MODEL},
        {"key": "enrol_seconds", "label": "Seconds of speech to learn from", "type": "text",
         "placeholder": "25"},
    ],
    "action": {"label": "LEARN MY VOICE (about 25 s, talk normally)", "run": _enroll_blocking},
}


def _background_enroll(player) -> None:
    ok, msg = sid.enrol()
    try:
        if player is not None:
            player.write_log(("Voice profile: " if ok else "Voice profile failed: ") + msg)
    except Exception:
        pass


def who_text(now: float | None = None) -> str:
    """The latest speaker verdict in words, for 'is that me?'. Reports the score
    so the owner can tune sensitivity while testing; says plainly when nothing
    can be judged (not enrolled, nobody spoke lately) rather than guessing."""
    import time as _t
    if not sid.is_enrolled():
        return outcome.done("voice_profile", verdict="cannot_tell",
                            detail="no voice print yet, so I can't tell voices apart; say 'learn my voice'")
    label, ts, score = sid.last_speaker()
    age = (now if now is not None else _t.time()) - ts
    if label == "unknown" or ts <= 0 or age > 60:
        return outcome.done("voice_profile", verdict="nobody_recent",
                            detail="I haven't judged anyone's voice in the last minute; say something and ask again")
    who = "the owner (you)" if label == "owner" else "someone else, not the owner"
    return outcome.done("voice_profile", verdict=label, score=f"{score:.2f}",
                        threshold=f"{sid.threshold():.2f}", seconds_ago=int(age),
                        detail=f"The last voice I heard sounded like {who}.")


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str((parameters or {}).get("action") or "status")
        if action == "enroll":
            if not sid.available():
                return outcome.failed("voice_profile", "voice recognition needs the sherpa-onnx package; "
                                      "it isn't installed")
            if sid.enrol_status()["active"]:
                return outcome.done("voice_profile", note="already listening")
            threading.Thread(target=_background_enroll, args=(player,), daemon=True).start()
            return outcome.started(
                "voice_profile", note="listening to the user now for about 25 seconds",
                instruction=("Tell the user in one short sentence to just talk normally, for example by "
                             "reading these aloud: " + " / ".join(sid.ENROL_PHRASES[:3])
                             + ". Say nothing else until they finish; the result is logged on screen."))
        if action == "who":
            return who_text()
        if action == "delete":
            return (outcome.done("voice_profile", deleted=True) if sid.delete_voiceprint()
                    else outcome.failed("voice_profile", "could not delete the voice print"))
        if action == "set":
            values = {}
            if parameters.get("sensitivity") in sid.PRESETS:
                values["sensitivity"] = parameters["sensitivity"]
            if parameters.get("enabled") is not None:
                values["enabled"] = bool(parameters["enabled"])
            if not values:
                return outcome.ask("voice_profile", "Strict, normal or relaxed?")
            save_plugin_config(NAMESPACE, values)
            sid.settings(fresh=True)
        st = sid.enrol_status()
        if st["active"]:
            return outcome.done("voice_profile", listening=True, progress=f"{st['progress']:.0%}")
        return outcome.done("voice_profile", enrolled=sid.is_enrolled(), detail=sid.status_text(),
                            sensitivity=get_plugin_config(NAMESPACE).get("sensitivity", sid.DEFAULT_PRESET))
    except Exception as e:
        return outcome.failed("voice_profile", f"something went wrong: {e}")
