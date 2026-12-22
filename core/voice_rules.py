"""
core/voice_rules.py — hear short commands on this PC, beside Gemini.

Speech normally goes straight to Gemini, which waits out a pause (over a second on the
patient setting), thinks, and then asks for the tool. For "Jarvis, AC off" that wait is
the whole job. Here a small recogniser on this PC (faster-whisper) reads each short
utterance as soon as it ends, and hands the words to main.py, which runs a rule when one
matches completely (core/quick_commands.py). Gemini still hears everything and answers.

Only when faster-whisper is installed, only for utterances under MAX_S, on one thread of
its own, never in the audio callback. If this PC is too slow for it to help (three
recognitions over SLOW_S in a row) it stops by itself.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Optional

import numpy as np

RATE = 16_000
END_MS = 420            # quiet that ends an utterance
MIN_MS, MAX_S = 300, 4.5
LEAD_MS = 300           # kept from before the first sound, or the first consonant is lost
SLOW_S, STRIKES = 1.2, 3
MODEL = "base.en"
_HINT = "Jarvis, turn on the AC. Set the volume to 30 percent. Turn off the bedroom lights. Open Spotify."


class Listener:
    def __init__(self, on_text: Callable[[str], None], transcribe: Callable[[np.ndarray], str], vad,
                 clock: Callable[[], float] = time.monotonic, threaded: bool = True):
        self._on_text, self._transcribe, self._vad, self._clock = on_text, transcribe, vad, clock
        self._buf = bytearray()
        self._speech_ms = self._quiet_ms = 0.0
        self._too_long = False
        self._strikes = 0
        self.off = False
        # Bounded: if recognition falls behind, old audio is worth nothing.
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._threaded = threaded
        if threaded:
            threading.Thread(target=self._loop, name="voice-rules", daemon=True).start()

    def feed(self, pcm: bytes) -> None:
        """int16 mono 16 kHz, exactly what the model is sent."""
        if self.off or not pcm:
            return
        if not self._threaded:
            return self._step(pcm)
        try:
            self._q.put_nowait(pcm)
        except queue.Full:
            pass

    def _loop(self) -> None:
        while not self.off:
            pcm = self._q.get()
            try:
                self._step(pcm)
            except Exception as e:
                print(f"[VoiceRules] off: {type(e).__name__}: {e}")
                self.off = True
        self._buf = bytearray()

    def _reset(self) -> None:
        self._buf = bytearray()
        self._speech_ms = self._quiet_ms = 0.0
        self._too_long = False

    def _step(self, pcm: bytes) -> None:
        samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
        ms = samples.size / RATE * 1000.0
        speaking = self._vad.feed(samples)
        if not self._too_long:
            self._buf += pcm
        if speaking:
            self._speech_ms += ms
            self._quiet_ms = 0.0
            if len(self._buf) > (MAX_S * 1000 + LEAD_MS) * RATE * 2 / 1000:
                self._too_long, self._buf = True, bytearray()       # a sentence, not a command
            return
        if not self._speech_ms:
            keep = int(LEAD_MS * RATE / 1000) * 2
            del self._buf[:max(0, len(self._buf) - keep)]
            return
        self._quiet_ms += ms
        if self._quiet_ms < END_MS:
            return
        audio, heard, long = bytes(self._buf), self._speech_ms, self._too_long
        self._reset()
        if long or heard < MIN_MS:
            return
        t0 = self._clock()
        text = self._transcribe(np.frombuffer(audio[:len(audio) // 2 * 2], np.int16).astype(np.float32) / 32768.0)
        self._strikes = self._strikes + 1 if self._clock() - t0 > SLOW_S else 0
        if self._strikes >= STRIKES:
            print("[VoiceRules] off: speech recognition is too slow on this PC to help")
            self.off = True
        elif text.strip() and self._strikes == 0:       # a slow one is too late to act on
            self._on_text(text.strip())


def _whisper() -> Callable[[np.ndarray], str]:
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, device="cpu", compute_type="int8")

    def run(audio: np.ndarray) -> str:
        segments, _ = model.transcribe(audio, language="en", beam_size=1, vad_filter=False,
                                       condition_on_previous_text=False, initial_prompt=_HINT)
        segments = list(segments)
        # Whisper invents words for noise; it also says when it doubts there was speech.
        if any(s.no_speech_prob > 0.5 or s.avg_logprob < -1.0 for s in segments):
            return ""
        return " ".join(s.text.strip() for s in segments)
    return run


class _Loading:
    """Swallows audio until the model has loaded, on a thread, then is the Listener."""

    def __init__(self, on_text):
        self._real: Optional[Listener] = None
        threading.Thread(target=self._load, args=(on_text,), name="voice-rules-load", daemon=True).start()

    def _load(self, on_text) -> None:
        try:
            from providers.stt_turn import NeuralVAD
            vad = NeuralVAD()
            if not vad.load():
                raise RuntimeError("no voice detector")
            self._real = Listener(on_text, _whisper(), vad)
            print("[VoiceRules] ready: short commands run at once")
        except Exception as e:
            print(f"[VoiceRules] not available: {type(e).__name__}: {e}")

    def feed(self, pcm: bytes) -> None:
        if self._real is not None:
            self._real.feed(pcm)


def make(on_text: Callable[[str], None]):
    """A listener that starts working once its model is loaded, or None when this PC can't."""
    from core import quick_commands
    s = quick_commands.settings()
    if not (s["enabled"] and s["voice"]):
        return None
    try:
        from importlib.util import find_spec
        if find_spec("faster_whisper") is None:
            return None
    except Exception:
        return None
    return _Loading(on_text)
