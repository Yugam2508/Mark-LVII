"""
core/closing.py — "goodnight", "shut yourself down", "turn the PC off": what the user's own words asked for.

A model may take "goodnight" for the end of the session and close Jarvis, or think that a download should end
with the PC off. So what may switch something off by itself is decided from the words, not from the model's
choice: asked for in so many words, it happens; otherwise it waits for a yes (core/confirm.py).

Words in another language aren't recognised here, which only means that Jarvis asks first.
"""
from __future__ import annotations

import re
import time

from core import offline_brain

# CommandRules.kt on the phone has the same line; core/quick_commands_cases.json holds both to it.
GOODNIGHT = (r"(?:good ?night|night[ -]night|nighty[ -]night)(?: then| everyone)?(?:,? jarvis)?"
             r"(?:[,.!]? (?:i'?m|i am) (?:going|off) to (?:bed|sleep)|[,.!]? sleep well|[,.!]? see you (?:tomorrow|in the morning))?")
_GOODNIGHT = re.compile(GOODNIGHT, re.I)

_ME = r"(?:jarvis|yourself|you|the assistant|this assistant|the app|the session|this session|the conversation|this conversation)"
_CLOSE = re.compile(
    rf"(?:shut ?down|exit|quit|close down|power (?:off|down)|go offline|(?:good)?bye(?:[ -]?bye)?)"
    rf"|(?:shut ?down|close(?: down)?|quit|exit|end|kill|turn off|switch off|power (?:off|down)) {_ME}"
    rf"|(?:shut|turn|switch|close|power) {_ME} (?:off|down)", re.I)

_PC = r"(?:(?:the |my |this )?(?:\w+ )?(?:pc|computer|laptop|desktop|machine))"
_POWER = re.compile(
    rf"\b(?:shut(?:ting)?[ -]?(?:it |everything )?(?:down|off)|shut {_PC} (?:down|off)|power(?:ing)? {_PC} (?:off|down)"
    rf"|power(?:ing)?[ -](?:off|down)|(?:turn|switch)(?:ing)? {_PC} off|(?:turn|switch)(?:ing)? off {_PC}|restart|reboot)\b", re.I)
_NOT = re.compile(r"\b(?:don'?t|do not|not|never|without|cancel|abort|stop)\b", re.I)


def _clean(words: str) -> str:
    return offline_brain.clean((words or "").replace("\u2019", "'"))


def is_goodnight(words: str) -> bool:
    """Goodnight and nothing else: the goodnight routine's, and never a reason to close Jarvis."""
    return bool(_GOODNIGHT.fullmatch(_clean(words)))


def asks_to_close(words: str) -> bool:
    """Were these words, as a whole, a request to close Jarvis? "Shut down the PC" and "how do I close you" aren't."""
    # "Close Jarvis" names what to close; in "stop, Jarvis" the name is only who is spoken to.
    words = re.sub(r"\b(close(?: down)?|end|kill|turn off|switch off) jarvis\b", r"\1 yourself", words or "", flags=re.I)
    t = re.sub(r"(?: (?:now|then|for (?:today|tonight|now)))+$", "", _clean(words), flags=re.I)
    return bool(_CLOSE.fullmatch(t))


def asks_for_power(words: str) -> bool:
    """Did these words ask for a computer to be switched off or restarted?"""
    t = _clean(words)
    return bool(_POWER.search(t)) and not _NOT.search(t)


def power_was_asked(within: float = 90.0) -> bool:
    """Has the user themselves just asked for that, rather than the model thinking of it?"""
    from core import injection_guard
    return asks_for_power(injection_guard.words_since(time.monotonic() - within))
