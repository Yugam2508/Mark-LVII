"""
plugins/voice_control.py — "speak faster", "quieter", "quiet mode", "repeat that".

The logic and settings live in core/voicectl.py; this is the voice and panel
front. Pace and volume apply to the very next sentence (volume is applied in
main.py's playback path, pace by the pipeline's TTS or, for Gemini Live, by
asking the model — Live has no speaking-rate setting).
"""
from __future__ import annotations

from core import outcome, voicectl

PLUGIN = {
    "name": "voice_control",
    "description": (
        "Controls how the assistant's own voice sounds. action='speed' with direction "
        "faster/slower/normal ('speak faster', 'slow down', 'normal speed'); action='volume' "
        "with direction louder/quieter/normal ('louder', 'turn it down'); action='quiet_mode' "
        "with on=true/false ('quiet mode on', 'night mode off'); action='fit' with on=false for "
        "'speak normally' or 'stop whispering', on=true to fit whispers, hurry and noise again; action='repeat' for 'repeat "
        "that', 'say that again', 'what did you say' - call it immediately and, when it "
        "succeeds, say nothing: the last answer is replayed from memory. action='status'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["speed", "volume", "quiet_mode", "fit", "repeat", "status"]},
            "direction": {"type": "STRING", "enum": ["faster", "slower", "louder", "quieter", "normal"]},
            "on": {"type": "BOOLEAN", "description": "For quiet_mode and fit"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Voice pace, volume, quiet mode, repeat that.",
}

PLUGIN_SETTINGS = {
    "namespace": voicectl.NAMESPACE,
    "title": "VOICE CONTROLS",
    "fields": [
        {"key": "quiet_hours", "label": "Quiet hours (softer, briefer, no non-urgent announcements)",
         "type": "toggle", "default": True},
        {"key": "quiet_start", "label": "Quiet from (HH:MM)", "type": "text", "default": "23:00"},
        {"key": "quiet_end", "label": "Quiet until (HH:MM)", "type": "text", "default": "07:00"},
        {"key": "fit", "label": "Fit the moment (quiet when you whisper or it's late, brief when you're rushed, "
                                "louder in noise)", "type": "toggle", "default": True},
        {"key": "tool_filler", "label": "Say 'Still on it.' when a tool is slow (pipeline engine)",
         "type": "toggle", "default": True},
    ],
}


def _status() -> dict:
    cfg = voicectl.settings()
    return {"speed": round(cfg["speed"], 2), "volume": round(cfg["gain"], 2),
            "quiet_mode": voicectl.quiet_active(cfg=cfg), "fits_the_moment": cfg["fit"]}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters or {}
        action = str(p.get("action") or "status")
        d = str(p.get("direction") or "").lower()
        cfg = voicectl.settings()
        if action == "repeat":
            if voicectl.replay():
                return "[SILENT] Replaying your last answer. Say nothing yourself."
            return outcome.failed("voice_control", "I have no earlier answer to repeat")
        if action == "speed":
            if d == "faster":
                new = voicectl.step(cfg["speed"], +1)
            elif d == "slower":
                new = voicectl.step(cfg["speed"], -1)
            elif d == "normal":
                new = 1.0
            else:
                return outcome.ask("voice_control", "Faster, slower or normal?")
            voicectl.save({"speed": new})
            return outcome.done("voice_control", speed=new,
                                note=f"from now on speak {voicectl.speed_words(new)}; "
                                     "confirm in two or three words")
        if action == "volume":
            if d in ("louder", "quieter"):
                new = voicectl.step_gain(cfg["gain"], +1 if d == "louder" else -1)
            elif d == "normal":
                new = 1.0
            else:
                return outcome.ask("voice_control", "Louder, quieter or normal?")
            voicectl.save({"gain": new})
            return outcome.done("voice_control", volume=new,
                                note="your voice level has changed already; confirm in two words")
        if action == "quiet_mode":
            on = p.get("on")
            if on is None:
                return outcome.ask("voice_control", "Quiet mode on or off?")
            voicectl.set_quiet(bool(on))
            return outcome.done("voice_control", quiet_mode=bool(on),
                                note=("speak softly and in one short sentence; only urgent things "
                                      "will be announced until morning") if on
                                else "back to normal volume and length")
        if action == "fit":
            on = p.get("on")
            if on is None:
                return outcome.ask("voice_control", "Fit how you speak to the moment, or speak normally?")
            voicectl.save({"fit": True} if on else {"fit": False, "quiet_override": ""})
            return outcome.done("voice_control", fits_the_moment=bool(on),
                                note="from now on whisper back, be short in a hurry; confirm in two words" if on else
                                "normal voice, volume and length from now on, whatever the hour; confirm in two words")
        return outcome.done("voice_control", **_status())
    except Exception as e:
        return outcome.failed("voice_control", f"could not change the voice: {e}")
