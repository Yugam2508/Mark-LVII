"""
core/voice_rules.py — what this PC hears for itself, beside Gemini.

Speech goes straight to Gemini, which waits out a pause (over a second on the patient
setting) before it accepts that a sentence is over. It has only the length of the silence
to go by, so "What's the time?" waits as long as "Open Spotify and...". Here a small
recogniser on this PC (faster-whisper) reads each stretch of speech as soon as it stops,
and main.py uses the words for three things:

  * a short, clear command is run at once (core/quick_commands.py);
  * the turn is ended early when the sentence is finished, and later when it plainly is
    not (providers/stt_turn.silence_needed). main.py passes that on as `audio_stream_end`,
    which Google documents for exactly this ("hybrid VAD"); the server's own silence wait
    stays behind it as the backup;
  * core/addressee.py judges whether the words were for Jarvis at all.

It also answers "is the user talking right now?", so a reply never starts over them.

Only when faster-whisper is installed, on threads of its own, never in the audio callback.
Gemini still hears everything. If this PC is too slow for it to help (three recognitions
over SLOW_S in a row) it stops by itself and says so through `on_off`.
"""
from __future__ import annotations

import queue
import threading
import time
from collections import deque
from typing import Callable, Optional

import numpy as np

RATE = 16_000
EARLY_MS = 260          # quiet after which the words are looked at
END_MS = 420            # quiet that ends a stretch of speech; sooner, it is a gap between words
MIN_MS, MAX_S = 300, 4.5        # a command is this long
MIN_TURN_MS = 150       # "yes"
TAIL_S = 8.0            # of a longer stretch, only the end is recognised
LEAD_MS = 300           # kept from before the first sound, or the first consonant is lost
GAP_S = 0.7             # the microphone was elsewhere (Jarvis talking, asleep): start afresh
TALKING_S = 0.35        # a voice this recent is still talking
SLOW_S, STRIKES = 1.2, 3
MODEL = "base.en"
_HINT = "Jarvis, turn on the AC. Set the volume to 30 percent. Turn off the bedroom lights. Open Spotify."

# Milliseconds from the end of the user's sentence to the first sound of the reply
# (main.py adds them; core/voice_check.py reports them).
reply_times: deque = deque(maxlen=20)


class Listener:
    """`on_text(words)`: one short stretch of speech ended.
    `on_end(words, lost, at)`: the user's turn is over. `words` is all of it, "" when nothing
    was recognised; `lost` says the start of a long one is missing; `at` is when the voice stopped.
    `patience()` multiplies the waits of providers/stt_turn.py."""

    def __init__(self, on_text: Callable[[str], None], transcribe: Callable[[np.ndarray], str], vad,
                 clock: Callable[[], float] = time.monotonic, threaded: bool = True,
                 on_end: Optional[Callable[[str, bool, float], None]] = None,
                 patience: Callable[[], float] = lambda: 1.0,
                 on_off: Callable[[], None] = lambda: None):
        self._on_text, self.transcribe, self._vad, self._clock = on_text, transcribe, vad, clock
        self._on_end, self._patience, self._on_off = on_end, patience, on_off
        self._strikes = 0
        self.off = False
        self._last_fed = self.voice_at = -1e9
        self._job = 0                   # the recognition whose answer is still wanted
        self._new_segment()
        self._new_turn()
        # Bounded: if this thread falls behind, old audio is worth nothing.
        self._q: queue.Queue = queue.Queue(maxsize=200)
        self._jobs: queue.Queue = queue.Queue()
        self._threaded = threaded
        if threaded:
            threading.Thread(target=self._loop, name="voice-rules", daemon=True).start()
            threading.Thread(target=self._recognise_loop, name="voice-rules-words", daemon=True).start()

    # ── from the event loop ──────────────────────────────────────────────────
    def feed(self, pcm: bytes) -> None:
        """int16 mono 16 kHz, exactly what the model is sent."""
        if self.off or not pcm:
            return
        item = (pcm, self._clock())
        if not self._threaded:
            return self._step(*item)
        try:
            self._q.put_nowait(item)
        except queue.Full:
            pass

    def talking(self) -> bool:
        """The user's voice is in the microphone now, or was a moment ago."""
        return not self.off and self._clock() - self.voice_at < TALKING_S

    # ── threads ──────────────────────────────────────────────────────────────
    def _loop(self) -> None:
        while not self.off:
            item = self._q.get()
            try:
                self._step(*item)
            except Exception as e:
                self._stop(f"{type(e).__name__}: {e}")

    def _recognise_loop(self) -> None:
        while not self.off:
            job, audio = self._jobs.get()
            if job == self._job:        # not withdrawn meanwhile
                try:
                    self._recognise(job, audio)
                except Exception as e:
                    self._stop(f"{type(e).__name__}: {e}")

    def _stop(self, why: str) -> None:
        if not self.off:
            self.off = True
            print(f"[VoiceRules] off: {why}")
            self._on_off()

    def _recognise(self, job: int, audio: bytes) -> None:
        t0 = self._clock()
        text = self.transcribe(np.frombuffer(audio, np.int16).astype(np.float32) / 32768.0).strip()
        slow = self._clock() - t0 > SLOW_S
        self._strikes = self._strikes + 1 if slow else 0
        if self._strikes >= STRIKES:
            self._stop("speech recognition is too slow on this PC to help")
        self._heard = (job, text, slow)

    # ── the audio thread ─────────────────────────────────────────────────────
    def _new_segment(self) -> None:
        """One stretch of speech: what a rule is matched against."""
        self._buf = bytearray()
        self._speech_ms = 0.0
        self._too_long = False
        self._heard: Optional[tuple] = None     # (job, words, came too late to act on)

    def _new_turn(self) -> None:
        """Everything said up to a pause long enough to be the end."""
        self._texts: list[str] = []
        self._turn_ms = self._quiet_ms = 0.0
        self._lost = False
        self._closed = False            # the last segment is over and its words are in _texts

    def _withdraw(self) -> None:
        self._job += 1
        self._heard = None

    def _step(self, pcm: bytes, at: float) -> None:
        if at - self._last_fed > GAP_S:
            self._withdraw()
            self._new_segment()
            self._new_turn()
            getattr(self._vad, "reset", lambda: None)()
        self._last_fed = at
        pcm = pcm[:len(pcm) // 2 * 2]
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        ms = samples.size / RATE * 1000.0
        speaking = self._vad.feed(samples)
        self._buf += pcm
        if speaking:
            self.voice_at = at
            if self._quiet_ms >= EARLY_MS and not self._closed and self._speech_ms:
                self._withdraw()                # they went on: those words were half of it
            self._closed = False
            self._speech_ms += ms
            self._turn_ms += ms
            self._quiet_ms = 0.0
            if len(self._buf) > (MAX_S * 1000 + LEAD_MS) * RATE * 2 / 1000:
                self._too_long = True           # a sentence, not a command
            extra = len(self._buf) - int(TAIL_S * RATE) * 2
            if extra > 0:
                del self._buf[:extra]
                self._lost = True
            return
        if not self._speech_ms:
            keep = int(LEAD_MS * RATE / 1000) * 2
            del self._buf[:max(0, len(self._buf) - keep)]
        if not self._turn_ms:
            return
        before, self._quiet_ms = self._quiet_ms, self._quiet_ms + ms
        if self._speech_ms:
            if before < EARLY_MS <= self._quiet_ms:
                self._look()
            if self._quiet_ms >= END_MS:
                self._close_segment()
        if self._closed or not self._speech_ms:
            self._maybe_end()

    def _look(self) -> None:
        """Have the words so far recognised, unless nobody would use them."""
        self._withdraw()
        command = not self._too_long and self._speech_ms >= MIN_MS
        if not command and (self._on_end is None or self._speech_ms < MIN_TURN_MS):
            return
        job, audio = self._job, bytes(self._buf)
        if self._threaded:
            self._jobs.put((job, audio))
        else:
            self._recognise(job, audio)

    def _close_segment(self) -> None:
        """The stretch is over. Waits for its words if they are still being recognised."""
        wanted = (not self._too_long and self._speech_ms >= MIN_MS) or (
            self._on_end is not None and self._speech_ms >= MIN_TURN_MS)
        words, slow = "", False
        if wanted:
            if self._heard is None or self._heard[0] != self._job:
                if self._quiet_ms < 4000:
                    return                      # not yet; asked again with the next block
            else:
                _, words, slow = self._heard
        command = words and not slow and not self._too_long and self._speech_ms >= MIN_MS
        if words:
            self._texts.append(words)
        self._new_segment()
        self._closed = True
        if command and not self.off:
            self._on_text(words)

    def _maybe_end(self) -> None:
        from providers import stt_turn
        last = self._texts[-1] if self._texts else ""
        if self._quiet_ms < stt_turn.silence_needed(last) * self._patience():
            return
        text, lost, ms = " ".join(self._texts), self._lost, self._turn_ms
        self._new_turn()
        if self._on_end is not None and ms >= MIN_TURN_MS and not self.off:
            self._on_end(text, lost, self.voice_at)


def _whisper() -> Callable[[np.ndarray], str]:
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, device="cpu", compute_type="int8")

    from core import names

    def run(audio: np.ndarray) -> str:
        taught = [w["word"] for w in names.words()[:20]]
        hint = _HINT + (" Call " + ", ".join(taught) + "." if taught else "")
        segments, _ = model.transcribe(audio, language="en", beam_size=1, vad_filter=False,
                                       condition_on_previous_text=False, initial_prompt=hint)
        segments = list(segments)
        # Whisper invents words for noise; it also says when it doubts there was speech.
        if any(s.no_speech_prob > 0.5 or s.avg_logprob < -1.0 for s in segments):
            return ""
        return names.fix(" ".join(s.text.strip() for s in segments))
    return run


class _Loading:
    """Swallows audio until the model has loaded, on a thread, then is the Listener."""

    def __init__(self, on_text, **kw):
        self._real: Optional[Listener] = None
        self.settled = threading.Event()        # loaded, or known not to load
        threading.Thread(target=self._load, args=(on_text, kw), name="voice-rules-load", daemon=True).start()

    def _load(self, on_text, kw) -> None:
        try:
            from providers.stt_turn import NeuralVAD
            vad = NeuralVAD()
            if not vad.load():
                raise RuntimeError("no voice detector")
            hear = _whisper()
            hear(np.zeros(RATE, np.float32))    # the first run is the slow one
            self._real = Listener(on_text, hear, vad, **kw)
            print("[VoiceRules] ready: this PC follows along with what you say")
        except Exception as e:
            print(f"[VoiceRules] not available: {type(e).__name__}: {e}")
        finally:
            self.settled.set()

    @property
    def ready(self) -> bool:
        return self._real is not None and not self._real.off

    def feed(self, pcm: bytes) -> None:
        if self._real is not None:
            self._real.feed(pcm)

    def talking(self) -> bool:
        return self._real is not None and self._real.talking()

    def words(self, pcm: bytes) -> str:
        """Recognise a clip now (blocking). For core/stop_words.py."""
        return self._real.transcribe(np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768.0)


def installed() -> bool:
    try:
        from importlib.util import find_spec
        return find_spec("faster_whisper") is not None
    except Exception:
        return False


def make(on_text: Callable[[str], None], **kw):
    """A listener that starts working once its model is loaded, or None when this PC can't
    or nothing wants it. Keywords go to Listener."""
    from core import manners, quick_commands
    s = quick_commands.settings()
    if not (s["enabled"] and s["voice"]) and not manners.settings()["quick_reply"]:
        return None
    return _Loading(on_text, **kw) if installed() else None
