"""
Deciding that the user has finished speaking — from the audio and, when it is
cheap, from the words.

Pure logic with lazy imports, so the engine can use it and the tests can drive
it with synthetic audio and no model.

TWO QUESTIONS, TWO TOOLS
    "Is somebody talking right now?"  -> a voice-activity detector. The old one
    was energy over a tracked noise floor; this adds a neural one and keeps the
    old one as the fallback.
    "Have they finished their THOUGHT?" -> silence alone cannot say. A pause
    after "open Spotify and" is a person thinking; the same pause after
    "open Spotify." is a person waiting. So the wait is decided by the text.

WHY SILERO, AND WHY FROM faster-whisper
    The energy detector confuses a fan, keyboard clatter or a TV with speech
    (all of them are louder than the floor) and misses quiet consonants. Silero
    VAD is a ~2 MB model trained for exactly this. faster-whisper already ships
    it inside its wheel (`faster_whisper/assets/silero_vad_*.onnx`) and runs it
    through onnxruntime, which it already depends on — so it is a second use of
    files already on disk, not a download. Measured here: ~0.5 ms per 64 ms of
    audio on one CPU core, i.e. under 1% of real time.

    faster-whisper's wrapper evaluates frames independently (it resets the LSTM
    state for each call), which is all this needs: a probability per 32 ms frame
    that we smooth ourselves with hysteresis.
"""
from __future__ import annotations

import re
from typing import Optional

FRAME = 512                 # samples per Silero frame at 16 kHz = 32 ms
RATE = 16_000

# ─────────────────────────────────────────────────────────────────────────────
#  Voice activity
# ─────────────────────────────────────────────────────────────────────────────
# Silero's own recommended thresholds: enter speech at 0.5, leave it below 0.35.
# The gap is hysteresis — without it a syllable that dips to 0.45 chops a word
# in two and restarts the "quiet" clock.
SPEECH_ON = 0.5
SPEECH_OFF = 0.35


class NeuralVAD:
    """Streaming wrapper: feed float32 chunks of any size, get "speech now?"."""

    def __init__(self, model=None):
        self._model = model
        self._carry = None          # samples left over from the last chunk
        self.speaking = False
        self.last_prob = 0.0

    @staticmethod
    def available() -> bool:
        """Can the model be loaded? Cheap: checks the wheel, not onnxruntime."""
        try:
            from importlib.util import find_spec
            return (find_spec("faster_whisper") is not None
                    and find_spec("onnxruntime") is not None)
        except Exception:
            return False

    def load(self) -> bool:
        """Load the bundled model. False (never an exception) if it cannot be."""
        if self._model is not None:
            return True
        try:
            from faster_whisper.vad import get_vad_model
            self._model = get_vad_model()
            return True
        except Exception as e:
            print(f"[VAD] neural detector unavailable ({type(e).__name__}: "
                  f"{str(e)[:80]}) - using the energy one")
            return False

    def reset(self) -> None:
        self._carry = None
        self.speaking = False
        self.last_prob = 0.0

    def feed(self, samples) -> bool:
        """True while the user is speaking, as of the end of `samples`."""
        import numpy as np

        x = np.asarray(samples, dtype=np.float32)
        if self._carry is not None and self._carry.size:
            x = np.concatenate([self._carry, x])
        n = (x.size // FRAME) * FRAME
        self._carry = x[n:]
        if n == 0:
            return self.speaking
        probs = np.asarray(self._model(x[:n])).reshape(-1)
        # Walk the frames in order so hysteresis sees them in time order.
        for p in probs:
            p = float(p)
            if self.speaking:
                if p < SPEECH_OFF:
                    self.speaking = False
            elif p >= SPEECH_ON:
                self.speaking = True
        self.last_prob = float(probs[-1])
        return self.speaking


# ─────────────────────────────────────────────────────────────────────────────
#  How long to wait, given what was said
# ─────────────────────────────────────────────────────────────────────────────
# Whisper punctuates, and that is the cheapest signal there is: a full stop or
# question mark means it heard a finished sentence; nothing at all, or a comma,
# means the audio ended mid-flow.
QUICK_MS = 450          # looks complete: do not make the user wait
NORMAL_MS = 800         # cannot tell
HOLD_MS = 1600          # clearly unfinished: they are still thinking
NUMBER_MS = 1300        # mid-number: digits come with pauses ("five... two...")

# Words a sentence cannot end on. Conjunctions, prepositions, articles and the
# hesitation noises; "so" and "like" are included because as the LAST word they
# are almost always a fumble for the next one.
_TRAILING = frozenset("""
um uh uhm er erm ah hmm mm like so and but or because cause since if then
the a an to of for with in on at from by about into as that which who
my your his her their our this these those is are was be can could would
should will please also plus than when while although though however
""".split())

_NUMBER_WORDS = frozenset("""
zero one two three four five six seven eight nine ten eleven twelve thirteen
fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty
sixty seventy eighty ninety hundred thousand point
""".split())


# Words nobody finishes on, even when Whisper puts a full stop after them. It does
# that to a voice that merely paused: "I was thinking that maybe we could."
_HANGING = frozenset("""
um uh uhm er erm hmm and or but because cause the a an my your his their our
could saying called named whether
""".split())
_THINKING = re.compile(r"\b(?:let me (?:think|see)|give me a (?:second|moment)|hold on|hang on|"
                       r"what i (?:want|need|mean)(?: you to do)? is|the thing is)\W*$", re.I)

# Whole answers that Whisper often leaves without punctuation.
_ANSWERS = frozenset("""
yes yeah yep yup no nope nah sure okay ok thanks correct right exactly please
""".split())


def silence_needed(text: Optional[str]) -> int:
    """How many ms of quiet should end a turn that sounded like `text`.

    "" or None means no recognition was available: the middle setting."""
    t = (text or "").strip()
    if not t:
        return NORMAL_MS
    last = t[-1]
    words = re.findall(r"[\w']+", t.lower())
    last_word = words[-1] if words else ""

    if _THINKING.search(t):
        return HOLD_MS
    if len(words) == 1 and last_word in _ANSWERS and last not in ",;:-–—…" and not t.endswith("..."):
        return QUICK_MS
    if t.endswith("...") or (last == "." and last_word in _HANGING):
        return HOLD_MS
    if last in ".?!。？！":
        # "Open Spotify." is done. A decimal or abbreviation ("version 2.") is
        # not worth special-casing: it just ends the turn at the quick wait.
        return QUICK_MS
    if last in ",;:-–—…":
        return HOLD_MS
    if last_word in _TRAILING:
        return HOLD_MS
    if last_word.isdigit() or last_word in _NUMBER_WORDS:
        return NUMBER_MS
    # Whisper left no punctuation: usually a clipped end, so lean patient.
    return NORMAL_MS


def looks_unfinished(text: Optional[str]) -> bool:
    return silence_needed(text) >= NUMBER_MS


# ─────────────────────────────────────────────────────────────────────────────
#  Settings
# ─────────────────────────────────────────────────────────────────────────────
def pick_detector(setting: str, neural_ok: bool) -> str:
    """"neural" or "energy" from the user's setting and what is possible.

    "auto"/"" prefers neural; an explicit "neural" that cannot load still falls
    back, because a silent microphone is worse than a worse detector."""
    s = (setting or "auto").strip().lower()
    if s == "energy":
        return "energy"
    return "neural" if neural_ok else "energy"
