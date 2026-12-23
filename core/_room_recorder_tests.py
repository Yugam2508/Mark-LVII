"""Offline tests for recording a room and turning it into text on this PC.

    python -m core._room_recorder_tests

The speech model is a stand-in that says how much it was given; the sound is made up.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import traceback
import wave
from pathlib import Path

import numpy as np

from core import dictation, room_recorder as rr

_tmp = Path(tempfile.mkdtemp())
rr.FOLDER = _tmp / "recordings"
dictation.folder = lambda name="Dictations": (_tmp / name).mkdir(exist_ok=True) or _tmp / name
_rng = np.random.default_rng(1)


def noise(seconds: float, level: float) -> list[bytes]:
    x = (_rng.standard_normal(int(seconds * rr.RATE)) * level).clip(-32000, 32000).astype(np.int16)
    return [x[i:i + 1024].tobytes() for i in range(0, len(x), 1024)]


def talk(s): return noise(s, 900)
def hush(s): return noise(s, 12)


def record(blocks, model=None, **kw):
    heard, sizes = [], []

    def listen(pcm):
        sizes.append(len(pcm) / 2 / rr.RATE)
        return f"piece {len(sizes)}"
    r = rr.Recording("t", {"title": "x"}, heard.append, load=lambda: model or listen, **kw).begin()
    for b in blocks:
        rr.feed(b)
    return r, heard, sizes


def test_pieces_end_at_pauses_and_nothing_is_lost():
    blocks = talk(4) + hush(1) + talk(3) + hush(1) + talk(50) + hush(1)
    r, heard, sizes = record(blocks)
    assert rr.active()
    r.close()
    assert not rr.active() and rr.current() is None
    total = sum(map(len, blocks)) / 2 / rr.RATE
    assert abs(sum(sizes) - total) < 0.01, (sum(sizes), total)
    assert 4.5 < sizes[0] < 5.2 and 3.5 < sizes[1] < 4.3, sizes
    assert max(sizes) <= rr.MAX_PIECE_S + 0.1 and len(heard) == len(sizes), sizes
    with wave.open(str(r.path)) as w:
        assert w.getnframes() == r.samples == r.note["done"] and w.getframerate() == rr.RATE
    rr.settle(r.path, False)


def test_short_words_in_a_long_silence_and_a_noisy_room():
    for level in (12, 150):
        r, _, sizes = record(noise(20, level) + noise(1.5, 900) + noise(1.2, level))
        r.close()
        rr.settle(r.path, False)
        assert sizes[-1] < 1 and sum(sizes) > 22, (level, sizes)      # the piece ended soon after the words


def test_the_text_is_of_the_right_sound():
    got = []
    r, _, _ = record(talk(2) + hush(1) + talk(2) + hush(1), model=lambda pcm: got.append(pcm) or "x")
    r.close()
    with wave.open(str(r.path)) as w:
        assert b"".join(got) == w.readframes(w.getnframes())
    rr.settle(r.path, False)


def test_a_file_cut_off_by_a_crash_opens_and_is_finished_later():
    gate = threading.Event()
    r, _, _ = record(talk(5) + hush(1), model=lambda pcm: gate.wait() and "")
    end = time.monotonic() + 5
    while r.samples < 5.9 * rr.RATE and time.monotonic() < end:
        time.sleep(0.01)
    copy = r.path.with_name("crashed.wav")
    copy.write_bytes(r.path.read_bytes())                   # what is on disk while it still records
    rr.save_note(copy, {"title": "y", "done": 2 * rr.RATE})
    with wave.open(str(copy)) as w:
        assert w.getnframes() >= 5.9 * rr.RATE
    (path, note), = rr.leftovers()
    assert path == copy, "the one being recorded is not a leftover"
    heard, given = [], []
    rr.finish_text(path, note, heard.append, load=lambda: lambda pcm: given.append(len(pcm)) or "rest")
    assert heard == ["rest"] and abs(sum(given) / 2 / rr.RATE - 4) < 0.1, given
    rr.finish_text(path, note, heard.append, load=lambda: 1 / 0)      # nothing left: no model is loaded
    assert rr.settle(path, keep=False) and not path.exists() and not rr.leftovers()
    gate.set()
    r.close()
    assert rr.settle(r.path, keep=True) and r.path.exists() and not r.path.with_suffix(".json").exists()


def test_what_is_not_words():
    for x in ("(silence)", " [BLANK_AUDIO] ", "(buzzing) [buzz", "*coughs*", "", " . "):
        assert rr._words(x) == "" or x == " . ", x
    for x in ("(a+b) squared", "Take f(x) = 2", "Yes."):
        assert rr._words(x) == x


def test_no_speech_model_keeps_the_sound():
    def no():
        raise RuntimeError("no internet")
    r = rr.Recording("t", {}, print, load=no).begin()
    for b in talk(3):
        rr.feed(b)
    r.close()
    assert "no internet" in r.error and r.note["done"] == 0 and r.path.stat().st_size > 90_000
    assert any(p == r.path for p, _ in rr.leftovers())
    rr.settle(r.path, False)


def test_a_broken_disk_ends_it_and_says_so():
    why = []
    r, _, _ = record([], broke=why.append)
    r._wav.writeframes = lambda b: (_ for _ in ()).throw(OSError("No space left"))
    rr.feed(b"\0\0" * 1024)
    end = time.monotonic() + 3
    while not why and time.monotonic() < end:
        time.sleep(0.01)
    assert "No space left" in why[0] and not rr.active()
    r.close()


def test_quiet_is_only_known_once_it_has_caught_up():
    gate = threading.Event()
    r, _, _ = record(talk(40), model=lambda pcm: gate.wait() and "words")
    end = time.monotonic() + 5
    while r.samples < 39 * rr.RATE and time.monotonic() < end:
        time.sleep(0.01)
    r._heard_at -= 1000
    assert r.quiet_for() == 0.0
    gate.set()
    r.close()
    assert r.quiet_for() < 5


def test_which_words_end_it():
    def ends(text, **kw):
        dictation.start("t", **kw)
        got = dictation.feed(text)
        dictation.stop_now()
        return got, dictation.read().split("\n\n", 1)[1].strip()
    room = dict(room=True, whole=True)
    for yes in ("Stop taking notes.", " Stop taking notes", "Okay, stop taking notes, thank you.", "Jarvis, stop recording.", "Jarvis, please stop taking notes",
                "That's it for today. Stop taking notes.", "Jarvis stop the recording now please"):
        assert ends(yes, **room)[0], yes
    for no in ("You can stop taking notes now, this is not in the exam.", "I'll finish the lecture notes tonight.",
               "Then we stop.", "Don't stop recording the temperature.", "Jarvis was the name of a butler"):
        assert not ends(no, **room)[0], no
    assert ends("That's it for today. Stop taking notes.", **room)[1].startswith("That's it for today")
    assert ends("and so on. stop taking notes", room=True)[0], "fragments from the live voice, as before"
    assert ends("It is 5 volts.")[1] == "It is 5 volts.", "the full stop stays"


def test_jarvis_may_speak_first_and_typing_ends_it():
    done = threading.Event()
    dictation.start("t", on_stop=done.set, room=True, whole=True, talk_s=0.2)
    assert dictation.active() and not dictation.silent()
    time.sleep(0.25)
    assert dictation.silent() and dictation.room()
    assert not dictation.end_by_words("what is entropy") and dictation.end_by_words("stop taking notes")
    assert done.wait(2) and not dictation.active() and not dictation.end_by_words("stop taking notes")


def test_the_sound_stays_out_of_git_the_backup_and_the_sync():
    import subprocess
    from memory.config_manager import CONFIG_DIR
    root = Path(__file__).resolve().parent.parent
    import importlib
    folder = CONFIG_DIR / "recordings"
    if (root / ".git").exists():
        r = subprocess.run(["git", "check-ignore", "-q", "config/recordings/x.wav"], cwd=root)
        assert r.returncode == 0, "git would take it"
    folder.mkdir(parents=True, exist_ok=True)
    mark = folder / "_test_only.wav"
    mark.write_bytes(b"RIFF")
    try:
        backup = importlib.import_module("memory.backups")
        names = [str(p) for p, _arc in backup._files()]
        assert not any("recordings" in n for n in names), names
    finally:
        mark.unlink()
        if not any(folder.iterdir()):
            folder.rmdir()


if __name__ == "__main__":
    passed = failed = 0
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            try:
                _fn()
                passed += 1
                print("  PASS ", _name)
            except Exception:
                failed += 1
                print("  FAIL ", _name)
                traceback.print_exc()
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
