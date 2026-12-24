"""
core/room_recorder.py — records a lecture or meeting on this PC and turns it into text here.

While it is on, main.py hands every microphone block (this PC's, or the phone's when that is the
microphone) to feed() and sends none of it to the voice model. Three things then happen apart from
each other, so a slow PC loses nothing:

    feed()      called on the audio thread: only puts the block in a queue
    _write      puts the sound in a .wav file and marks where people paused
    _listen     reads those pieces back and gives them to the speech model, in order

The sound is on disk before anything listens to it. When the speech model is still loading, slower than
the speaker, or Jarvis is closed half-way, the rest is read from the file later (leftovers()).

WHERE THE SOUND IS
    config/recordings, which git ignores, device sync does not carry and the backup does not take
    (core/_room_recorder_tests.py checks the last two). Each recording has a small .json note beside it
    until its notes are made; plugins/lecture_notes.py then deletes the sound unless asked to keep it.
"""
from __future__ import annotations

import asyncio
import collections
import json
import os
import queue
import re
import threading
import time
import wave
from importlib.util import find_spec
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from memory.config_manager import CONFIG_DIR

RATE = 16_000
FOLDER = CONFIG_DIR / "recordings"
PAUSE_S = 0.7               # quiet this long ends a piece, so "stop taking notes" is heard soon after it is said
LONG_S, SHORT_PAUSE_S = 15.0, 0.2
MAX_PIECE_S = 28.0          # Whisper hears 30 seconds at a time
MIN_PIECE_S = 1.0
MAX_HOURS = 6
_BEHIND_S = 30.0

_current: Optional["Recording"] = None


def current() -> Optional["Recording"]:
    return _current


def active() -> bool:
    """Is the room being recorded right now? Read on the audio thread."""
    r = _current
    return r is not None and r.open


def feed(pcm: bytes) -> None:
    r = _current
    if r is not None and r.open:
        r.feed(pcm)


def can_listen_here() -> bool:
    """Is there a speech model that runs on this PC (or can be fetched for it)?"""
    return find_spec("faster_whisper") is not None


def load_listener() -> Callable[[bytes], str]:
    """The local speech model as pcm -> text. Slow: loads it, and downloads it the first time."""
    from core import offline
    stt, name = offline._find_stt(print)
    if stt is None:
        if not can_listen_here():
            raise RuntimeError("faster-whisper is not installed")
        from providers import registry, stt_quality
        model = stt_quality.recommend_model()[0]
        stt, name = registry.build("whisper@local", {"backend": "local", "model": model, "log": print}), f"Whisper {model}"
    loop = asyncio.new_event_loop()
    loop.run_until_complete(stt._ensure_model(print))
    print(f"[Recorder] listening with {name}")
    return lambda pcm: loop.run_until_complete(stt.transcribe(pcm, RATE))


def _words(text: str) -> str:
    """Whisper writes "(silence)" or "[buzzing]" where nobody spoke."""
    text = (text or "").strip()
    return "" if re.fullmatch(r"\W*(?:[\[(*][^\])*]*[\])*]?\W*)+", text) else text


def _quiet_below(levels) -> float:
    """The level under which this room is quiet, from the last ten seconds: a hall's own noise and a far
    microphone move it. A steady sound says nothing about where its pauses are."""
    order = sorted(levels)
    low, high = order[len(order) // 20], order[int(len(order) * 0.95)]
    return max(40.0, low + 0.2 * (high - low) if high > 2 * low else 0.0)


class Recording:
    """One recording. `hear(text)` gets each recognised piece in order, on the listening thread."""

    def __init__(self, stem: str, note: dict, hear: Callable[[str], None],
                 load: Callable[[], Callable[[bytes], str]] = load_listener,
                 broke: Callable[[str], None] = lambda why: None):
        FOLDER.mkdir(parents=True, exist_ok=True)
        self.path = _free(FOLDER / f"{stem}.wav")
        self.note = {**note, "done": 0}
        self.error = ""                         # why there is no text, when the speech model failed
        self._hear, self._load, self._broke = hear, load, broke
        self._in: queue.SimpleQueue = queue.SimpleQueue()
        self._pieces: queue.SimpleQueue = queue.SimpleQueue()
        self._drop_rest = False
        self._heard_at = time.monotonic()       # when the last words that were recognised were said
        self.samples = 0
        self.piece = (0, 0, self._heard_at)     # while hear() runs: from which sample to which, and when it ended
        self._wav = wave.open(str(self.path), "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(RATE)
        self.save_note()
        self.open = True
        self._threads = [threading.Thread(target=f, name=f"recorder-{f.__name__.strip('_')}", daemon=True)
                         for f in (self._write, self._listen)]

    def begin(self) -> "Recording":
        global _current
        _current = self
        for t in self._threads:
            t.start()
        return self

    # ── sound in ─────────────────────────────────────────────────────────────
    def feed(self, pcm: bytes) -> None:
        self._in.put(pcm)

    def seconds(self) -> float:
        return self.samples / RATE

    def behind(self) -> float:
        """Seconds of sound that are not text yet."""
        return max(0.0, (self.samples - self.note["done"]) / RATE)

    def quiet_for(self) -> float:
        """Seconds since anybody said something; 0 while that can't be known yet."""
        return 0.0 if self.behind() > _BEHIND_S else time.monotonic() - self._heard_at

    def _write(self) -> None:
        start, quiet, levels = 0, 0.0, collections.deque(maxlen=160)      # about ten seconds of blocks
        try:
            while True:
                try:
                    pcm = self._in.get(timeout=PAUSE_S)
                except queue.Empty:             # a phone sends nothing while nobody talks
                    if self.samples - start >= MIN_PIECE_S * RATE:
                        self._pieces.put((start, self.samples, time.monotonic()))
                        start, quiet = self.samples, 0.0
                    continue
                if pcm is None:
                    break
                self._wav.writeframes(pcm)      # also keeps the header right, so a crash leaves a file that opens
                n = len(pcm) // 2
                self.samples += n
                x = np.frombuffer(pcm[:n * 2], dtype=np.int16).astype(np.float32)
                level = float(np.sqrt(np.mean(x * x))) if n else 0.0
                levels.append(level)
                quiet = quiet + n / RATE if level < _quiet_below(levels) else 0.0
                took = (self.samples - start) / RATE
                if (took >= MIN_PIECE_S and quiet >= PAUSE_S) or (took >= LONG_S and quiet >= SHORT_PAUSE_S) \
                        or took >= MAX_PIECE_S:
                    self._pieces.put((start, self.samples, time.monotonic()))
                    start, quiet = self.samples, 0.0
                if self.samples > MAX_HOURS * 3600 * RATE and self.open:
                    self.open = False
                    self._broke(f"it had been recording for {MAX_HOURS} hours")
        except Exception as e:                  # the disk is full, most likely
            self.open = False
            print(f"[Recorder] writing stopped: {e}")
            self._broke(f"the sound could not be saved any more: {str(e)[:120]}")
        finally:
            if self.samples > start:
                self._pieces.put((start, self.samples, time.monotonic()))
            self._pieces.put(None)
            try:
                self._wav.close()
            except Exception as e:
                print(f"[Recorder] closing: {e}")

    # ── text out ─────────────────────────────────────────────────────────────
    def _listen(self) -> None:
        try:
            listen = self._load()
        except Exception as e:
            self.error = f"the speech model did not load: {str(e)[:160]}"
            print(f"[Recorder] {self.error}")
            from core import addons
            addons.notice("STILL RECORDING", "The sound is being saved, but this PC can't turn it into text right now "
                          f"({self.error}). I'll try again when you stop.", "error")
            return
        while (piece := self._pieces.get()) is not None:
            if self._drop_rest:
                continue
            start, end, at = piece
            try:
                text = _words(listen(read(self.path, start, end)))
            except Exception as e:
                self.error = f"the speech model stopped: {str(e)[:160]}"
                print(f"[Recorder] {self.error}")
                return                          # `done` stays here; the rest is read later
            if text.strip():
                self._heard_at = at
                self.piece = piece
                self._hear(text)
            self.note["done"] = end
            self.save_note()

    def close(self, rest: bool = True) -> None:
        """Stops recording at once; returns when all of it is text. rest=False: what is left doesn't matter."""
        global _current
        self.open = False
        self._drop_rest = self._drop_rest or not rest
        self._in.put(None)
        for t in self._threads:
            t.join()
        if _current is self:
            _current = None
        self.note["ended"] = self.note.get("ended") or time.time()
        if self._drop_rest and not self.error:
            self.note["done"] = self.samples
        self.save_note()

    def save_note(self) -> None:
        save_note(self.path, self.note)


# ── files ────────────────────────────────────────────────────────────────────
def _free(path: Path) -> Path:
    n, p = 1, path
    while p.exists() or p.with_suffix(".json").exists():
        n += 1
        p = path.with_name(f"{path.stem} ({n}){path.suffix}")
    return p


_note_lock = threading.Lock()


def save_note(path: Path, note: dict) -> None:
    """The recording and the writing-up both save it, each on its own thread."""
    p = path.with_suffix(".json")
    tmp = p.with_suffix(".tmp")
    with _note_lock:
        tmp.write_text(json.dumps(note, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


def read(path: Path, start: int, end: int) -> bytes:
    """Samples start..end. By place in the file, not through its header, which is being rewritten."""
    with open(path, "rb") as f:
        f.seek(44 + start * 2)
        return f.read((end - start) * 2)


def finish_text(path: Path, note: dict, hear: Callable[[str], None],
                load: Callable[[], Callable[[bytes], str]] = load_listener) -> None:
    """Turn what is left of an earlier recording into text. Raises when the model can't."""
    if note.get("text_only"):
        return
    total = max(0, (path.stat().st_size - 44) // 2)
    if note["done"] >= total:
        return
    listen = load()
    step = int(MAX_PIECE_S * RATE)
    while note["done"] < total:
        end = min(total, note["done"] + step)
        text = _words(listen(read(path, note["done"], end)))
        if text.strip():
            hear(text)
        note["done"] = end
        save_note(path, note)


def leftovers(kind: str = "") -> list[tuple[Path, dict]]:
    """Recordings whose notes were never made, oldest first. kind="rehearsal": the user's own talks instead (plugins/talk_coach.py)."""
    out = []
    mine = _current.path if _current is not None else None
    for j in sorted(FOLDER.glob("*.json")) if FOLDER.is_dir() else []:
        wav = j.with_suffix(".wav")
        if wav == mine:
            continue
        try:
            note = {"done": 0, **json.loads(j.read_text(encoding="utf-8"))}
            if (note.get("kind") == "rehearsal") != (kind == "rehearsal"):
                continue
            if wav.exists() or note.get("text_only"):       # that one never had a sound file
                out.append((wav, note))
        except (OSError, ValueError) as e:
            print(f"[Recorder] {j.name}: {e}")
    return out


def settle(path: Path, keep: bool) -> bool:
    """The notes are made: delete the sound, or keep it when asked. False when it is still there but shouldn't be."""
    if not keep:
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            print(f"[Recorder] not deleted: {e}")
            return False
    path.with_suffix(".json").unlink(missing_ok=True)
    return True
