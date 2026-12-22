"""
core/stop_words.py — hear "stop" / "wait" even when acoustic barge-in is unsure.

WHY A BACKUP
    main.py cuts JARVIS off when the echo-cancelled microphone is clearly louder
    than the room (core/aec.py `barge`). That needs ~0.3 s of confident voice,
    and a single quiet "wait" or "stop" can be shorter and softer than that.
    This module catches those: while JARVIS is talking, whenever the canceller
    sees SOMETHING voice-like but not enough to fire, the last ~1.5 s of
    cleaned audio goes to a small local speech model, and if the words are a
    stop word the answer is cut.

COST AND HONESTY
    It needs a local recogniser (faster-whisper, "tiny" by default), which
    downloads a model once; main.py lends it the one core/voice_rules.py already has
    loaded when it can. `manners.stop_word_check` switches it off, and it does
    nothing if the package is missing. Recognition runs on one worker
    thread, at most one in flight and at most once per second, never in the
    audio callback. The pure parts (the phrase test and the buffering) are unit
    tested with a fake recogniser; the real model is not run in tests.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Callable, Optional

SAMPLE_RATE = 16000

# Whole-utterance stop words. An utterance that is ONLY these (plus filler like
# "please", "jarvis") means stop; a long sentence that merely contains "stop"
# ("don't stop the music") does not.
_STOP = {
    "stop", "wait", "hold on", "hang on", "pause", "quiet", "silence", "enough",
    "shut up", "cancel", "never mind", "nevermind", "one second", "one moment",
    "just a second", "just a moment", "hold up", "okay stop", "stop talking",
    "that's enough", "thats enough", "be quiet", "stop it", "wait wait",
    "stop stop", "hold on a second", "hold on a minute", "give me a second",
    "give me a moment", "let me speak", "let me talk", "hang on a second",
    # Hindi / Hinglish, the user's other language
    "ruko", "ruk jao", "bas", "bas karo", "chup", "ek minute", "ek second",
}
_FILLER = {"please", "jarvis", "hey", "ok", "okay", "um", "uh", "yeah", "sorry",
           "sir", "just", "now", "yugam"}


def normalise(text: str) -> str:
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9' ऀ-ॿ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_stop_phrase(text: str, extra: Optional[list] = None) -> bool:
    """True when the whole utterance is a stop word (fillers ignored)."""
    t = normalise(text)
    if not t:
        return False
    stops = _STOP | {normalise(x) for x in (extra or []) if normalise(x)}
    if t in stops:
        return True
    words = [w for w in t.split() if w not in _FILLER]
    if not words or len(words) > 4:
        return False
    return " ".join(words) in stops


class StopSpotter:
    """Feed it every cleaned mic block while JARVIS speaks.

    `feed(block, candidate)`: `block` is int16 mono 16 kHz bytes; `candidate` is
    "this looked like voice". A candidate starts a short wait (so the whole word
    is in the buffer) and then one recognition on a worker thread. `on_stop` is
    called from that thread - main.py's own `interrupt` already runs off-thread.
    """

    def __init__(self, transcribe: Callable[[bytes], str], on_stop: Callable[[], None],
                 extra_words: Optional[list] = None, window_s: float = 1.5,
                 settle_s: float = 0.35, min_gap_s: float = 1.0,
                 clock: Callable[[], float] = time.monotonic, threaded: bool = True):
        self._transcribe = transcribe
        self._on_stop = on_stop
        self._extra = extra_words or []
        self._max = int(SAMPLE_RATE * window_s) * 2
        self._settle = settle_s
        self._gap = min_gap_s
        self._clock = clock
        self._threaded = threaded
        self._buf = bytearray()
        self._armed_at: Optional[float] = None
        self._last_run = -1e9
        self._busy = False
        self.fired = 0

    def reset(self) -> None:
        """JARVIS stopped talking: drop audio from before and any pending check."""
        self._buf = bytearray()
        self._armed_at = None

    def feed(self, block: bytes, candidate: bool) -> None:
        self._buf += block
        if len(self._buf) > self._max:
            del self._buf[:len(self._buf) - self._max]
        now = self._clock()
        if self._armed_at is None:
            if candidate and not self._busy and now - self._last_run >= self._gap:
                self._armed_at = now
            return
        if now - self._armed_at >= self._settle:
            self._armed_at = None
            self._last_run = now
            pcm = bytes(self._buf)
            if self._threaded:
                self._busy = True
                threading.Thread(target=self._run, args=(pcm,), daemon=True).start()
            else:
                self._run(pcm)

    def _run(self, pcm: bytes) -> None:
        try:
            text = self._transcribe(pcm)
            if is_stop_phrase(text, self._extra):
                self.fired += 1
                self._on_stop()
        except Exception as e:
            print(f"[StopWords] {e}")
        finally:
            self._busy = False


def local_transcriber(model: str = "tiny") -> Optional[Callable[[bytes], str]]:
    """A recogniser built on faster-whisper, loaded on first use; None when the
    package is not installed (the feature then simply stays off)."""
    try:
        from importlib.util import find_spec
        if find_spec("faster_whisper") is None:
            return None
    except Exception:
        return None
    holder: dict = {}

    def run(pcm: bytes) -> str:
        import numpy as np
        if "m" not in holder:
            from faster_whisper import WhisperModel
            holder["m"] = WhisperModel(model, device="cpu", compute_type="int8")
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segs, _ = holder["m"].transcribe(x, beam_size=1, vad_filter=False,
                                         condition_on_previous_text=False)
        return " ".join(s.text for s in segs).strip()

    return run
