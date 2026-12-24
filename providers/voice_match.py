"""
Which backup voice sounds most like the live one.

Gemini's voices can't be had on this computer, so a backup never sounds the same. It can be the same kind of person:
British, and a man or a woman like the live voice. The phone goes by the same rule for its built-in voice
(android/, Announcer.kt), so Jarvis doesn't change character between devices. A voice the user chose is never replaced.
"""
from __future__ import annotations

WOMEN = frozenset({"Kore", "Aoede", "Leda", "Zephyr"})         # Google's own table lists the others as male

_KOKORO = {False: "bm_george", True: "bf_emma"}
_EDGE = {False: "en-GB-RyanNeural", True: "en-GB-SoniaNeural"}
_PIPER = {False: ("en_GB-alan", "en_GB-northern_english_male", "en_US-ryan", "en_US-joe", "en_US-hfc_male", "en_US-john"),
          True: ("en_GB-jenny_dioco", "en_GB-cori", "en_GB-alba", "en_US-amy", "en_US-hfc_female", "en_US-lessac")}


def woman() -> bool:
    try:
        from memory.config_manager import get_voice
        return get_voice() in WOMEN
    except Exception:
        return False


def pick(kind: str, have=()) -> str:
    """The voice for a backup of this kind; for Piper out of the downloaded ones. "" leaves it to the backup."""
    w = woman()
    if kind == "kokoro":
        return _KOKORO[w]
    if kind == "edge_tts" or kind == "edge":
        return _EDGE[w]
    if kind == "piper" and have:
        near = [v for name in _PIPER[w] for v in have if v.startswith(name)]
        return (near + [v for v in have if v.startswith("en_GB")] + [v for v in have if v.startswith("en")] + list(have))[0]
    return ""
