"""
core/private_talk.py — what Jarvis read out of the user's own files stays on this PC.

An answer from a document quotes it. The conversation it is part of is then handed to the other
devices (core/handoff.py), summed up into memory and searched for facts, and memory is synced.
So answers given while a document is being discussed are marked here, and everything that leaves
this PC gets a line saying there was one instead of what it said. The word-for-word log
(core/transcript.py) never leaves the PC and keeps them. What the user says is not touched, and
"remember that the deposit is 2,000" still saves it: that is their decision.
"""
from __future__ import annotations

import re
import threading
import time

_SOURCE = re.compile(r"<<<UNTRUSTED source=(?:documents|memoryconversationsanddocuments)>>>")
LASTS_S = 600.0             # follow-up questions are answered from the same passages, without a new search
INSTEAD = "(answered from the user's own files; not kept outside that PC)"

_lock = threading.Lock()
_until = 0.0
_lines: list[str] = []


def note(result: str) -> None:
    """A tool result on its way to the model."""
    global _until
    if _SOURCE.search(str(result or "")):
        _until = time.monotonic() + LASTS_S


def answered(line: str) -> None:
    """A line Jarvis just said, as it stands in the session log."""
    if line and time.monotonic() < _until:
        with _lock:
            _lines.append(line)
            del _lines[:-500]


def shareable(lines: list[str]) -> list[str]:
    """The same conversation, fit to leave this PC."""
    with _lock:
        private = set(_lines)
    return [f"{l.partition(':')[0]}: {INSTEAD}" if l in private else l for l in lines]
