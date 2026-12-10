"""
core/wake_verify.py — the wake word's second opinion, from a tiny local Whisper.

WHY
    openwakeword is fast but fires on look-alikes (a TV saying "service", a
    laugh). core/wake_word.py already has a seam for a second stage
    (`set_verifier`) and a transcript matcher (`heard_jarvis`); nothing plugged a
    recogniser into it. This module does, without making the wake word any
    heavier for people who don't have faster-whisper.

DESIGN RULES (each is about never making the assistant deaf or laggy)
    - Lazy: nothing is imported or downloaded until the first wake that needs
      checking. The first call kicks off the load on a worker thread and answers
      None ("couldn't tell" = the wake goes through, as before). Later wakes use
      the loaded model.
    - Never on the audio thread: the verifier runs on the detector's own worker
      thread (`WakeWordDetector._loop`), and the mic callback only enqueues.
    - Fail open: no faster-whisper, a failed model download, an exception while
      transcribing, or a transcription slower than `max_s` all give None.
    - After a slow check the verifier backs off (`slow_strikes`) so a weak CPU
      doesn't add latency to every wake for little gain.

`install()` is called by main.py once the wake detector exists. It only does
anything when faster-whisper is importable.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

MODEL_NAME = "tiny.en"
MAX_CHECK_S = 1.2          # a check slower than this counts as a strike
MAX_STRIKES = 3            # ...and this many in a row switches the check off


class LazyVerifier:
    def __init__(self, loader: Optional[Callable[[], object]] = None,
                 logger: Callable[[str], None] = print, max_s: float = MAX_CHECK_S):
        self._loader = loader or _default_loader
        self._log = logger
        self._max_s = max_s
        self._model = None
        self._state = "idle"          # idle | loading | ready | failed
        self._lock = threading.Lock()
        self._strikes = 0
        self.last_ms = 0.0

    @property
    def state(self) -> str:
        return self._state

    def _load(self) -> None:
        try:
            self._model = self._loader()
            self._state = "ready"
            self._log("Wake word: second-stage check ready.")
        except Exception as e:
            self._state = "failed"
            self._log(f"Wake word: second-stage check unavailable ({e}) — wakes go through unchecked.")

    def warm(self) -> None:
        """Start loading in the background (idempotent, returns at once)."""
        with self._lock:
            if self._state != "idle":
                return
            self._state = "loading"
        threading.Thread(target=self._load, name="wake-verify-load", daemon=True).start()

    def __call__(self, audio_int16, sample_rate: int = 16000):
        if self._state == "idle":
            self.warm()
        if self._state != "ready" or self._strikes >= MAX_STRIKES:
            return None                      # not loaded yet / gave up: don't hold the wake
        from core import wake_word as ww
        t0 = time.monotonic()
        res = ww.make_whisper_verifier(self._model)(audio_int16, sample_rate)
        self.last_ms = (time.monotonic() - t0) * 1000
        self._strikes = self._strikes + 1 if self.last_ms / 1000 > self._max_s else 0
        return res


def _default_loader():
    from faster_whisper import WhisperModel   # ImportError -> state "failed", wake unchanged
    return WhisperModel(MODEL_NAME, device="cpu", compute_type="int8")


def available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


_installed: Optional[LazyVerifier] = None


def install(logger: Callable[[str], None] = print, warm: bool = False) -> bool:
    """Register the lazy verifier with core.wake_word. False when faster-whisper
    is missing (nothing registered, so nothing changes). `warm=True` starts the
    model load now instead of at the first wake."""
    global _installed
    if not available():
        return False
    from core import wake_word as ww
    if _installed is None:
        _installed = LazyVerifier(logger=logger)
    if ww.get_verifier() is None:
        ww.set_verifier(_installed)
    if warm:
        _installed.warm()
    return True
