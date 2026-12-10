"""
plugins/wake_word_settings.py — the ⚙ → PLUGIN SETTINGS → WAKE WORD form, plus a
small voice tool to check how the wake word is doing.

WHY A PLUGIN
    The plugin settings form already renders and persists fields under
    plugin_config[<namespace>] without any core edit, so the wake-word tuning
    (core/wake_word.py `load_settings`) gets a UI by declaring a schema here —
    no change to the Qt code. Delete this file and the wake word still works,
    with the defaults.

    The "model" dropdown lists the files in config/wake_models/ as they were
    when the app started; drop a new model in and restart to see it.
"""
from __future__ import annotations

from core import wake_word as ww


def _measure(values: dict | None = None):
    """The form's MEASURE ROOM button: listen ~6 s and suggest a threshold.
    Runs on a worker thread (the form does that), never the Qt thread."""
    res = ww.calibrate(6.0, settings=ww.load_settings(values or None))
    if "error" in res:
        return False, res["error"]
    return True, (f"{res['message']} Type {res['suggested_threshold']:.2f} into "
                  f"'Threshold override' to use it.")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "report").lower()
    if action == "calibrate":
        ok, msg = _measure()
        return msg if ok else f"Couldn't measure the room: {msg}"
    return ww.report()


PLUGIN = {
    "name": "wake_word_settings",
    "description": (
        "How well the 'Hey Jarvis' wake word is working: wakes, near misses and "
        "times it ignored itself, with a tuning hint; or measure the room's "
        "background noise to suggest a threshold. Use for 'how is the wake word "
        "doing', 'it doesn't hear me', 'it keeps waking up by itself'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["report", "calibrate"],
                       "description": "report = last week's numbers; calibrate = listen to the room for 6 seconds"},
        },
    },
    "run": run,
}

PLUGIN_SETTINGS = {
    "namespace": ww.SETTINGS_NAMESPACE,
    "title": "WAKE WORD",
    "fields": [
        {"key": "sensitivity", "label": "Sensitivity (relaxed = hears quiet / far mics, strict = fewest false wakes)",
         "type": "choice", "options": list(ww.SENSITIVITY_PRESETS), "default": ww.DEFAULT_SENSITIVITY},
        {"key": "threshold", "label": "Threshold override, 0.05-0.99 (empty = use sensitivity)",
         "type": "text", "placeholder": "0.5"},
        {"key": "self_voice", "label": "While JARVIS is talking (raise = needs a clear shout, mute = deaf, off = headset)",
         "type": "choice", "options": list(ww.SELF_VOICE_MODES), "default": "raise"},
        {"key": "model", "label": "Wake model (put your own .onnx/.tflite in config/wake_models/)",
         "type": "choice", "options": ww.model_choices(), "default": ww.WAKE_MODEL},
        {"key": "vad", "label": "Ignore non-speech noise (voice gate)", "type": "toggle", "default": True},
        {"key": "noise_suppression", "label": "Noise suppression (Linux only, skipped elsewhere)",
         "type": "toggle", "default": False},
        {"key": "verify", "label": "Strict mode: confirm 'Jarvis' with the local speech model when one is loaded",
         "type": "toggle", "default": True},
        {"key": "verify_always", "label": "Also confirm in normal/relaxed mode (adds ~0.2 s to each wake)",
         "type": "toggle", "default": False},
        {"key": "telemetry", "label": "Keep a local log of wakes and near misses", "type": "toggle", "default": True},
    ],
    "action": {"label": "MEASURE ROOM (6 s, stay quiet)", "run": _measure},
}
