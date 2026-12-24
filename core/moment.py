"""
core/moment.py — how the user is speaking right now, and how loud the room is.

Jarvis answers a whisper quietly and briefly, keeps it short when the user sounds rushed, and
speaks up in a noisy place. Three cues, worked out here from the sound the model is sent anyway:

  whisper   the vocal cords rest, so the sound has no pitch. That doesn't depend on how loud the
            microphone is set, which the level alone would.
  rushed    syllables a second, against how this user usually speaks, or saying so ("I'm in a hurry").
  noisy     how far the voice stands out from the room, and a room that is not silent.

A sound counts only once the model has made words of it, so typing or a fan is never a whisper.
Only a few numbers for each stretch of speech are kept, in memory: no sound, nothing on disk.

main.py feeds it and tells the model when something has changed, after the answer, so nothing is
ever waited for: Gemini hears a whisper itself and has a standing instruction (core/voicectl.py),
and the volume is changed here. The phone does the same alone (Moment.kt); core/moment_cases.json
is checked by both, so change the two together.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Callable, Optional

import numpy as np

RATE = 16_000
FRAME = 640                     # 40 ms
VOICED = 0.55                   # this much like itself one pitch period later
ABOVE = 2.2                     # times the room's level: somebody is making a sound
RUN = 4                         # frames in a row; a key press is shorter
ENOUGH = 12                     # frames of sound before anything is judged
WHISPER_SHARE = 0.25            # fewer voiced frames than this: whispered
NOISY_FLOOR = 0.008             # of full scale; a quiet room is 0.001 to 0.004
NOISY_AT, CALM_AT = 3.5, 5.0    # the voice is so many times the room's level
FAST, FASTER = 7.0, 1.3         # syllables a second; times the usual
GAP_S = 1.2                     # silence that ends a stretch
PAUSE_S = 0.28                  # not counted as speaking time
KEEP_S = 600.0                  # without another word, a whisper or a noisy place is forgotten
HURRY_S = 300.0

_HURRY = re.compile(
    r"\b(?:in a (?:hurry|rush)|(?:i'?m|i am|we'?re|we are) (?:running )?late\b(?! (?:for|on) the (?:bus|rent))|no time|"
    r"(?:real|really|super) quick|make it quick|be quick|quickly|hurry up|(?:got|have) to (?:run|dash))\b", re.I)
_NO_HURRY = re.compile(r"\b(?:not|n'?t|no) (?:in a (?:hurry|rush)|(?:running )?late)\b|\bno (?:hurry|rush)\b|\btake your time\b", re.I)


def syllables(text: str) -> int:
    """Roughly. Digits count as two each."""
    n = 0
    for w in re.findall(r"[a-z']+|\d", text.lower()):
        if w.isdigit():
            n += 2
            continue
        v = len(re.findall(r"[aeiouy]+", w))
        if v > 1 and w.endswith("e") and not w.endswith("le"):
            v -= 1
        n += max(1, v)
    return n


def in_a_hurry(text: str) -> Optional[bool]:
    """True or False when the words say so, None when they don't."""
    if _NO_HURRY.search(text):
        return False
    return True if _HURRY.search(text) else None


def is_whisper(active: int, voiced: int, noisy: bool) -> bool:
    """In a loud room the noise hides the pitch, and nobody whispers there."""
    return not noisy and active >= ENOUGH and voiced < WHISPER_SHARE * active


def is_noisy(voice: float, floor: float, was: bool) -> bool:
    return floor > NOISY_FLOOR and voice < floor * (CALM_AT if was else NOISY_AT)


def is_rushed(count: int, seconds: float, usual: float) -> bool:
    """`usual`: this user's syllables a second, 0 when not known yet."""
    if count < 8 or seconds < 0.8:
        return False
    rate = count / seconds
    return rate >= FAST if not usual else rate >= max(5.5, usual * FASTER)


def voicing(x: np.ndarray) -> float:
    """0 to 1: how much 40 ms of sound at 8 kHz repeats itself at a voice's pitch (70 to 400 Hz)."""
    x = x - x.mean()
    n = x.size - 114
    head = x[:n]
    e0 = float(head @ head)
    if e0 <= 1e-9:
        return 0.0
    r = np.correlate(x[20:], head, "valid")                 # lags 20 to 114
    c = np.concatenate(([0.0], np.cumsum(x * x)))
    e = c[20 + n:20 + n + r.size] - c[20:20 + r.size]
    return float(np.max(r / np.sqrt(e0 * e + 1e-12)))


class _Stretch:
    def __init__(self):
        self.active = self.voiced = 0
        self.levels: list = []
        self.first = self.last = 0.0
        self.pauses = 0.0


class Ear:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._rest = b""
            self._room: deque = deque(maxlen=250)           # 10 s of levels
            self._floor = 0.0
            self._n = 0
            self._t = 0.0                                   # seconds of sound heard
            self._run: list = []
            self._now = _Stretch()
            self._text = ""
            self._rates: deque = deque(maxlen=20)
            self._whisper = self._noisy = self._rushed = False
            self._at = -1e9
            self._hurry_until = -1e9
            self._gated = False
            self._told: tuple = ()

    # ── sound ────────────────────────────────────────────────────────────────
    def feed(self, pcm: bytes, gated: bool = False) -> None:
        """int16 mono 16 kHz. `gated`: the silence was left out (a phone saving data), so
        nothing can be said about the room."""
        with self._lock:
            self._gated = gated
            data = self._rest + pcm
            size = FRAME * 2
            for i in range(0, len(data) - size + 1, size):
                self._frame(np.frombuffer(data[i:i + size], np.int16).astype(np.float32) / 32768.0)
            self._rest = data[len(data) // size * size:]

    def _frame(self, x: np.ndarray) -> None:
        self._t += 0.04
        level = float(np.sqrt(np.mean(x * x)))
        self._room.append(level)
        self._n += 1
        if self._n % 5 == 1:
            self._floor = max(1e-5, sorted(self._room)[len(self._room) * 15 // 100])
        if level > self._floor * ABOVE:
            self._run.append((level, voicing((x[::2] + x[1::2]) / 2) > VOICED))
            if len(self._run) == RUN:
                self._begin(self._t - RUN * 0.04)
                for f in self._run:
                    self._count(f)
            elif len(self._run) > RUN:
                self._count(self._run[-1])
                del self._run[1:-1]
                self._run += [self._run[0]] * (RUN - 1)     # stays "long enough" without growing
        else:
            self._run = []

    def _begin(self, at: float) -> None:
        s = self._now
        gap = at - s.last
        if s.active and gap > GAP_S and not self._text:
            s = self._now = _Stretch()                      # nobody made words of that
        if not s.active:
            s.first = at
        elif gap > PAUSE_S:
            s.pauses += gap

    def _count(self, f: tuple) -> None:
        s = self._now
        s.active += 1
        s.voiced += f[1]
        s.last = self._t
        if len(s.levels) < 500:
            s.levels.append(f[0])

    # ── words ────────────────────────────────────────────────────────────────
    def words(self, text: str) -> None:
        """A piece of what the user said, as the model or the recogniser understood it."""
        with self._lock:
            self._text = " ".join(f"{self._text} {text}".split())
            said = in_a_hurry(self._text)
            if said is not None:
                self._hurry_until = self._clock() + (HURRY_S if said else -1.0)
            self._judge()

    def _judge(self) -> None:
        s = self._now
        if s.active < ENOUGH:
            # "Yes" says nothing about how. A sentence that hardly stands out from the room does.
            if not self._gated and self._floor > NOISY_FLOOR and len(self._text.split()) >= 4:
                self._at, self._noisy, self._whisper = self._clock(), True, False
            return
        self._at = self._clock()
        self._noisy = not self._gated and is_noisy(float(np.median(s.levels)), self._floor, self._noisy)
        self._whisper = is_whisper(s.active, s.voiced, self._noisy)
        self._rushed = is_rushed(syllables(self._text), self._spoken(), self._usual())

    def _spoken(self) -> float:
        return self._now.last - self._now.first - self._now.pauses

    def _usual(self) -> float:
        return float(np.median(self._rates)) if len(self._rates) >= 5 else 0.0

    def answered(self) -> None:
        """The exchange is over: what comes next is judged afresh. The cues hold until then."""
        with self._lock:
            n, secs = syllables(self._text), self._spoken()
            if self._text and n >= 8 and secs >= 0.8 and not self._whisper:
                self._rates.append(n / secs)
            if self._text:
                self._now, self._text = _Stretch(), ""

    # ── what follows from it ─────────────────────────────────────────────────
    def cues(self) -> frozenset:
        """Of "whisper", "rushed" and "noisy"."""
        now = self._clock()
        fresh = now - self._at < KEEP_S
        out = set()
        if fresh and self._whisper:
            out.add("whisper")
        if fresh and self._noisy:
            out.add("noisy")
        if now < self._hurry_until or (fresh and self._rushed):
            out.add("rushed")
        return frozenset(out)

    def begin(self, late: bool = False) -> None:
        """A conversation opens whose instructions already say whether it is `late`."""
        self._told = ("late",) if late else ()

    def news(self, late: bool = False, fit: bool = True) -> str:
        """A line for the model when how to speak has changed since the last one, else ""."""
        state = tuple(sorted((self.cues() if fit else set()) | ({"late"} if late else set())))
        if state == self._told:
            return ""
        self._told = state
        return "[HOW TO SPEAK NOW - no reply needed] " + (say(state) or "Back to your usual manner.")


_SAY = {
    "whisper": "They are whispering: speak very softly, one short sentence.",
    "late": "It is late at night: speak softly, one short sentence unless they ask for more.",
    "rushed": "They are in a hurry: only the answer, in as few words as it takes, and no question you can do without.",
    "noisy": "It is noisy where they are: speak clearly, in short sentences.",
}


def say(cues) -> str:
    return " ".join(_SAY[c] for c in _SAY if c in cues)


ear = Ear()
