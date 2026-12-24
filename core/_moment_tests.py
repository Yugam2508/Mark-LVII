"""Self-tests for core/moment.py:  python -m core._moment_tests   (made-up sound, no microphone)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import moment as m  # noqa: E402

CASES = json.loads((Path(__file__).parent / "moment_cases.json").read_text(encoding="utf-8"))
_ok = _fail = 0
_rng = np.random.default_rng(7)


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        print(f"  FAIL {name} {detail}")


def noise(s, level):
    return _rng.standard_normal(int(s * m.RATE)) * level


def voice(s, level=0.05, whisper=False):
    """A syllable every 200 ms: a buzz at 120 Hz with its overtones, or breath."""
    t = np.arange(int(s * m.RATE)) / m.RATE
    x = _rng.standard_normal(t.size) if whisper else sum(np.sin(2 * np.pi * 120 * k * t) / k for k in range(1, 12))
    x = x * (0.55 + 0.45 * np.sin(2 * np.pi * 5 * t))
    return x * level / np.sqrt(np.mean(x * x))


def clicks(s, level=0.2):
    x = np.zeros(int(s * m.RATE))
    for at in range(1000, x.size - 400, 3200):
        x[at:at + 320] = _rng.standard_normal(320) * level
    return x


def hear(ear, *parts, room=0.002, gated=False):
    x = np.concatenate(parts)
    x = x + noise(x.size / m.RATE, room)[:x.size]
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()
    for i in range(0, len(pcm), 2048):                  # as a sound card hands it over
        ear.feed(pcm[i:i + 2048], gated=gated)


def quiet(s):
    return np.zeros(int(s * m.RATE))


def fresh():
    now = [100.0]
    return m.Ear(clock=lambda: now[0]), now


def test_shared_cases():
    for text, n in CASES["syllables"]:
        check("syllables", m.syllables(text) == n, text)
    for text, want in CASES["hurry"]:
        check("hurry", m.in_a_hurry(text) is want, text)
    for key, judge in (("whisper", m.is_whisper), ("noisy", m.is_noisy), ("rushed", m.is_rushed)):
        for *args, want in CASES[key]:
            check(key, judge(*args) is want, args)


def test_whisper():
    for level in (0.01, 0.05, 0.2):                     # however the microphone is set
        ear, _ = fresh()
        hear(ear, quiet(2), voice(1.5, level, whisper=True), room=level / 20)
        check("sound alone is not judged", not ear.cues())
        ear.words("what time is it")
        check("a whisper", ear.cues() == {"whisper"}, (level, ear.cues()))
        ear.answered()
        check("it holds while Jarvis answers", ear.cues() == {"whisper"})
        hear(ear, quiet(2), voice(1.5, level), room=level / 20)
        ear.words("and tomorrow")
        check("until they speak up", not ear.cues(), (level, ear.cues()))


def test_what_is_no_whisper():
    ear, now = fresh()
    hear(ear, quiet(2), voice(1.5, 0.05, whisper=True))
    ear.words("good night then")
    hear(ear, quiet(1), voice(0.3))
    ear.answered()
    ear.words("yes")
    check("one word changes nothing", ear.cues() == {"whisper"})
    now[0] += m.KEEP_S + 1
    check("it is forgotten after a while", not ear.cues())
    ear, _ = fresh()
    hear(ear, quiet(2), voice(1.5), quiet(0.3), clicks(6))
    ear.words("open the kitchen window")
    check("typing after a question", not ear.cues(), ear.cues())
    ear, _ = fresh()
    hear(ear, quiet(2), voice(3, 0.05, whisper=True), quiet(1.5), voice(1.5))      # a kettle, then a voice
    ear.words("open the kitchen window")
    check("a hiss nobody made words of", not ear.cues(), ear.cues())


def test_noisy():
    ear, _ = fresh()
    hear(ear, quiet(3), voice(2, 0.09), room=0.03)
    ear.words("where is my gate")
    check("a voice in a loud room", ear.cues() == {"noisy"}, ear.cues())
    ear, _ = fresh()
    hear(ear, quiet(3), voice(2, 0.03), room=0.05)
    ear.words("where is my gate please")
    check("a voice the room nearly covers", ear.cues() == {"noisy"}, ear.cues())
    ear, _ = fresh()
    hear(ear, quiet(3), voice(2, 0.005), room=0.002)
    ear.words("where is my gate")
    check("far away in a quiet room", not ear.cues(), ear.cues())
    ear, _ = fresh()
    hear(ear, voice(4, 0.05), room=0.002, gated=True)
    ear.words("where is my gate")
    check("a phone that leaves the silence out", not ear.cues(), ear.cues())


def test_rushed():
    ear, now = fresh()
    line = "could you tell me when the next train to the city leaves"                # 15 syllables or so
    for _ in range(6):
        hear(ear, quiet(1.5), voice(3))
        ear.words(line)
        check("the usual pace", not ear.cues(), ear.cues())
        ear.answered()
    hear(ear, quiet(1.5), voice(1.6))
    ear.words(line)
    check("much faster than usual", ear.cues() == {"rushed"}, (m.syllables(line), ear._spoken(), ear._usual()))
    ear.answered()
    hear(ear, quiet(1.5), voice(1.5), quiet(1), voice(1.5))
    ear.words(line)
    check("a pause to think doesn't count as slow or fast", not ear.cues(), ear.cues())
    ear.answered()
    ear.words("I'm in ")
    ear.words("a hurry")
    ear.answered()
    check("saying so counts, in pieces too", ear.cues() == {"rushed"})
    now[0] += m.HURRY_S + 1
    check("for five minutes", not ear.cues())


def test_news():
    ear, _ = fresh()
    check("nothing new", ear.news() == "")
    ear.words("I'm in a hurry")
    check("said once", "hurry" in ear.news() and ear.news() == "")
    ear.words("no rush now")
    check("and when it is over", "usual manner" in ear.news())
    ear, _ = fresh()
    ear.begin(late=True)
    check("the instructions already said it is late", ear.news(late=True) == "")
    check("morning", "usual manner" in ear.news(late=False))
    check("it got late", "late at night" in ear.news(late=True))


def test_nothing_is_kept():
    ear, _ = fresh()
    for _ in range(3):
        hear(ear, quiet(1), voice(20))
        ear.words("a long story")
    kept = len(ear._rest) + 8 * (len(ear._room) + len(ear._now.levels) + len(ear._run))
    check("a few numbers, no sound", kept < 8000, kept)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print(f"{_ok} passed, {_fail} failed")
    sys.exit(1 if _fail else 0)
