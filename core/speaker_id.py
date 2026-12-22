"""
core/speaker_id.py — is this the owner's voice, or somebody else's?

WHY
    A headset-less desk setup hears the whole room: a flatmate on the phone, the
    TV, a visitor. Without this, any voice can interrupt JARVIS or give it
    orders. This module answers one question about a stretch of microphone
    audio: "is that Yugam?" — locally, for free, on the CPU.

HOW
    A small speaker-embedding network (sherpa-onnx + a ~30 MB WeSpeaker/CAM++
    ONNX model; no PyTorch) turns ~1 s of speech into a 512-number voice print.
    Two prints of the same person point the same way (cosine similarity high),
    different people do not. Enrolment averages the prints of ~25 s of the owner
    talking; live checks compare against that average.

    Only embeddings are ever stored (memory/voiceprint.json) — never audio.
    The embedding cannot be turned back into speech.

PUBLIC API (everything is thread-safe and never raises)
    verify(pcm16, sr=16000)      -> (is_owner: bool|None, score: float)
    last_speaker()               -> (label, timestamp, score); label is
                                    "owner" | "other" | "unknown"
    recent_label(within=3.0)     -> that label, or "unknown" once it is stale
    monitor()                    -> the live SpeakerMonitor (see below)
    is_enrolled(), enrol(...), delete_voiceprint(), settings(), status_text()

    The live path: main.py's mic callback calls `monitor().feed(block)` (a
    queue push, nothing else, and only when a voiceprint exists or enrolment is
    running). A worker thread finds speech, scores rolling ~1.5 s windows and
    updates `last_speaker()`. `monitor().gate_barge(fire)` is the barge-in
    hook: it runs `fire` only if the voice interrupting is the owner's.

"UNKNOWN" IS THE SAFE ANSWER
    Not enrolled, model missing, sherpa-onnx not installed, clip too short:
    all give "unknown"/None, and every consumer treats that as "behave exactly
    as before". Nothing in here can make JARVIS deafer than it is today unless
    a voiceprint exists AND the model scored a voice as clearly not the owner.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional

NAMESPACE = "voice_profile"         # plugin_config key; see plugins/voice_profile.py
RATE = 16000

# Embedding models hosted on the sherpa-onnx GitHub releases (GitHub is reachable
# where Hugging Face often is not). CAM++ is the default: smallest and fastest
# of the three while scoring as well in our tests (core/_speaker_tests.py).
_REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
MODELS = {
    "campplus": "wespeaker_en_voxceleb_CAM++.onnx",
    "resnet34": "wespeaker_en_voxceleb_resnet34.onnx",
    "titanet":  "nemo_en_titanet_small.onnx",
}
DEFAULT_MODEL = "campplus"

# Cosine-similarity thresholds for "this is the owner". Real microphones and
# real people score lower than the studio-clean evaluation sets, so these are
# deliberately modest; enrolment also measures how consistent YOUR voice is on
# YOUR mic and lowers the effective threshold if it needs to (see _effective).
PRESETS = {"relaxed": 0.40, "normal": 0.50, "strict": 0.60}
DEFAULT_PRESET = "normal"
_AMBIGUOUS_BAND = 0.10     # within this far below the threshold = "not sure", not "someone else"

DEFAULTS = {
    "enabled": True,
    "model": DEFAULT_MODEL,
    "sensitivity": DEFAULT_PRESET,
    "threshold": "",           # optional override, e.g. "0.45"
    "adapt": True,             # refine the print from confidently-verified turns
    "barge_unsure": "allow",   # "allow" = a voice we can't judge still interrupts; "ignore"
    "enrol_seconds": 25,
}

ENROL_PHRASES = (
    "Jarvis, what's on my calendar for tomorrow, and do I need to leave early?",
    "Please turn the volume down a bit, then play something quiet while I work.",
    "Remind me on Friday afternoon to send the report and call my family.",
    "The quick brown fox jumps over the lazy dog near the old river bridge.",
)

_MIN_VERIFY_S = 0.4         # shorter than this is not enough to judge
_WINDOW_S = 1.5             # rolling window scored during speech
_FIRST_EVAL_S = 1.0         # speech needed before the first live score
_STEP_S = 0.5               # re-score every this much new speech
_RUN_GAP_S = 0.5            # this much quiet ends a run of speech
_STATE_TTL_S = 3.0          # recent_label() goes "unknown" after this
_BARGE_DEADLINE_S = 1.3
_BARGE_FIRST_EVAL_S = 0.5   # "stop" is only ~0.4 s long; judge early, re-judge as it grows


# ─────────────────────────────────────────────────────────────────────────────
#  Settings and paths
# ─────────────────────────────────────────────────────────────────────────────
_cfg_cache: tuple = (0.0, dict(DEFAULTS))


def settings(fresh: bool = False) -> dict:
    """Plugin settings merged over DEFAULTS, cached for 3 s so callers on hot
    paths (and the worker's housekeeping tick) cost nothing."""
    global _cfg_cache
    now = time.monotonic()
    if not fresh and now - _cfg_cache[0] < 3.0:
        return _cfg_cache[1]
    cfg = dict(DEFAULTS)
    try:
        from memory.config_manager import get_plugin_config
        cfg.update({k: v for k, v in (get_plugin_config(NAMESPACE) or {}).items() if v not in (None, "")
                    or k == "threshold"})
    except Exception:
        pass
    _cfg_cache = (now, cfg)
    return cfg


def _base_dir() -> Path:
    try:
        from memory.config_manager import BASE_DIR
        return Path(BASE_DIR)
    except Exception:
        return Path(__file__).resolve().parent.parent


def voiceprint_path() -> Path:
    """memory/voiceprint.json — beside the other small per-user memory files so
    the existing device sync could carry it (see report; it is NOT added to
    device_sync's list automatically: a voice print is biometric data and that
    sync is unencrypted unless the user set a passphrase)."""
    return _base_dir() / "memory" / "voiceprint.json"


def _model_dir() -> Path:
    """Per-user app-data folder, same convention as providers/tts_kokoro."""
    import platform
    system = platform.system()
    if system == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif system == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = root / "MarkAssistant" / "speaker"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def _model_key(name=None) -> str:
    k = str(name or settings().get("model") or DEFAULT_MODEL).lower()
    return k if k in MODELS else DEFAULT_MODEL


def model_path(key=None) -> Path:
    return _model_dir() / MODELS[_model_key(key)]


def available() -> bool:
    """sherpa-onnx (and numpy) importable? Without them the feature is off."""
    try:
        import numpy  # noqa: F401
        import sherpa_onnx  # noqa: F401
        return True
    except Exception:
        return False


def model_ready(key=None) -> bool:
    try:
        return model_path(key).is_file() and model_path(key).stat().st_size > 1_000_000
    except Exception:
        return False


def ensure_model(key=None, log: Callable[[str], None] = print) -> bool:
    """Download the model once (~30 MB). True when it is on disk afterwards."""
    key = _model_key(key)
    if model_ready(key):
        return True
    import urllib.request
    target = model_path(key)
    tmp = target.with_suffix(".part")
    try:
        log(f"[speaker_id] downloading {MODELS[key]} ...")
        with urllib.request.urlopen(_REL + MODELS[key], timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        if tmp.stat().st_size < 1_000_000:
            raise OSError("download was truncated")
        tmp.replace(target)
        return True
    except Exception as e:
        log(f"[speaker_id] could not download the voice model: {e}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


# ─────────────────────────────────────────────────────────────────────────────
#  Embedding
# ─────────────────────────────────────────────────────────────────────────────
class _Embedder:
    """One sherpa-onnx extractor, loaded on first use, serialised by a lock
    (the extractor is not documented as thread-safe; one extra core is cheap)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ex = None
        self._key = None

    def _load(self, key: str):
        import sherpa_onnx
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_path(key)), num_threads=1)
        if hasattr(cfg, "validate") and not cfg.validate():
            raise RuntimeError("model rejected by sherpa-onnx")
        self._ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self._key = key

    def embed(self, samples, key=None):
        """float32 mono 16 kHz -> unit vector (numpy), or None."""
        import numpy as np
        key = _model_key(key)
        with self._lock:
            try:
                if self._ex is None or self._key != key:
                    if not model_ready(key):
                        return None
                    self._load(key)
                st = self._ex.create_stream()
                st.accept_waveform(RATE, np.asarray(samples, dtype="float32"))
                st.input_finished()
                if not self._ex.is_ready(st):
                    return None
                v = np.asarray(self._ex.compute(st), dtype="float32")
            except Exception as e:
                print(f"[speaker_id] embedding failed: {e}")
                self._ex = None
                return None
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else None


_embedder = _Embedder()


def _to_float(pcm16) -> "object":
    import numpy as np
    if isinstance(pcm16, (bytes, bytearray, memoryview)):
        a = np.frombuffer(pcm16, dtype="<i2")
    else:
        a = np.asarray(pcm16)
        if a.dtype.kind == "f":
            return a.astype("float32").reshape(-1)
    return a.astype("float32").reshape(-1) / 32768.0


def embed(pcm16, key=None):
    try:
        return _embedder.embed(_to_float(pcm16), key)
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
#  The stored voice print
# ─────────────────────────────────────────────────────────────────────────────
_vp_lock = threading.Lock()
_vp_cache: tuple = (None, None)      # (mtime, dict|None)


def load_voiceprint() -> Optional[dict]:
    """{'model', 'centroid': [..], 'n', 'loo_mean', 'loo_min', ...} or None.
    Re-read when the file changes, so a sync from another computer (or a
    re-enrolment by the plugin) is picked up without a restart."""
    global _vp_cache
    p = voiceprint_path()
    try:
        mt = p.stat().st_mtime
    except OSError:
        _vp_cache = (None, None)
        return None
    with _vp_lock:
        if _vp_cache[0] == mt:
            return _vp_cache[1]
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d.get("centroid"), list) or not d["centroid"]:
                d = None
        except Exception:
            d = None
        _vp_cache = (mt, d)
        return d


def _save_voiceprint(d: dict) -> None:
    global _vp_cache
    p = voiceprint_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(p)
    with _vp_lock:
        _vp_cache = (None, None)       # force a re-read (mtime may not change within a tick)


def is_enrolled() -> bool:
    d = load_voiceprint()
    return bool(d) and d.get("model") == _model_key()


def delete_voiceprint() -> bool:
    global _vp_cache
    try:
        voiceprint_path().unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    with _vp_lock:
        _vp_cache = (None, None)
    monitor()._set_state("unknown", 0.0)
    return True


def threshold(vp: Optional[dict] = None) -> float:
    """The cosine score at or above which a voice counts as the owner."""
    cfg = settings()
    try:
        raw = str(cfg.get("threshold") or "").strip()
        if raw:
            return min(0.95, max(0.1, float(raw)))
    except ValueError:
        pass
    base = PRESETS.get(str(cfg.get("sensitivity")), PRESETS[DEFAULT_PRESET])
    vp = vp if vp is not None else load_voiceprint()
    # If the owner's OWN clips only agreed with each other at 0.55 on this mic,
    # a 0.60 bar would lock the owner out. Stay 0.2 under their typical score,
    # never below 0.30 (where strangers start to pass).
    if vp and vp.get("loo_mean"):
        base = min(base, max(0.30, float(vp["loo_mean"]) - 0.20))
    return base


def _score(emb, vp: dict) -> float:
    import numpy as np
    c = np.asarray(vp["centroid"], dtype="float32")
    n = float(np.linalg.norm(c))
    return float(emb @ c / n) if n else 0.0


def verify(pcm16, sr: int = RATE) -> tuple:
    """(is_owner, score). is_owner is None when it cannot be judged: no voice
    print, model or package missing, or under 0.4 s of audio. `pcm16` is bytes
    or an int16 numpy array; other rates are resampled."""
    try:
        vp = load_voiceprint()
        if not vp or vp.get("model") != _model_key() or not available():
            return None, 0.0
        x = _to_float(pcm16)
        if sr != RATE:
            import numpy as np
            x = np.interp(np.linspace(0, len(x) - 1, int(len(x) * RATE / sr)),
                          np.arange(len(x)), x).astype("float32")
        if len(x) < _MIN_VERIFY_S * RATE:
            return None, 0.0
        e = _embedder.embed(x, vp.get("model"))
        if e is None:
            return None, 0.0
        s = _score(e, vp)
        return s >= threshold(vp), s
    except Exception:
        return None, 0.0


def _adapt(emb, score: float) -> None:
    """Fold a confidently-verified owner clip into the stored average.

    Voices drift (cold, tired, different mic); a fixed print slowly gets worse.
    Guarded against poisoning: only clips scoring well above the threshold,
    and the weight of any one clip shrinks as the average accrues evidence
    (n is capped so it never freezes)."""
    try:
        if not settings().get("adapt", True):
            return
        vp = load_voiceprint()
        if not vp or score < threshold(vp) + 0.12:
            return
        import numpy as np
        c = np.asarray(vp["centroid"], dtype="float32")
        n = min(int(vp.get("n", 1)), 60)
        c = c / np.linalg.norm(c) * n + emb
        c = c / np.linalg.norm(c)
        vp = dict(vp, centroid=[round(float(x), 6) for x in c], n=n + 1,
                  updated=time.time(), adapted=int(vp.get("adapted", 0)) + 1)
        # Writing on every turn would hammer the disk and the sync folder.
        if vp["adapted"] % 5 == 0:
            _save_voiceprint(vp)
        else:
            global _vp_cache
            with _vp_lock:
                _vp_cache = (_vp_cache[0], vp)
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  Voice-activity gate shared by the live monitor and enrolment
# ─────────────────────────────────────────────────────────────────────────────
class _Gate:
    """Energy gate with a tracked noise floor. Deliberately simple: it only
    needs to keep silence and keyboard noise out of the embedding, and the
    embedding itself is what judges the voice."""

    def __init__(self) -> None:
        self.floor = 150.0

    def voiced(self, block) -> bool:
        import numpy as np
        rms = float(np.sqrt(np.mean(block.astype("float32") ** 2))) if len(block) else 0.0
        if rms < self.floor * 1.5 or rms < 120:      # quiet: learn the room, slowly
            self.floor = 0.97 * self.floor + 0.03 * max(rms, 20.0)
        return rms > max(260.0, self.floor * 3.0)


# ─────────────────────────────────────────────────────────────────────────────
#  Enrolment
# ─────────────────────────────────────────────────────────────────────────────
class _Enroller:
    def __init__(self, seconds: float) -> None:
        self.target = float(seconds)
        self.gate = _Gate()
        self.chunks: list = []
        self.voiced_s = 0.0
        self._hang = 0.0

    def add(self, block) -> None:
        """Keep voiced blocks plus a 0.25 s hangover so word endings survive."""
        if self.gate.voiced(block):
            self._hang = 0.25
            self.chunks.append(block.copy())
            self.voiced_s += len(block) / RATE
        elif self._hang > 0 and self.chunks:
            self._hang -= len(block) / RATE
            self.chunks.append(block.copy())
        elif self.chunks and len(self.chunks[-1]) != 0:
            self.chunks.append(block[:0])               # marker: a pause

    @property
    def done(self) -> bool:
        return self.voiced_s >= self.target

    def finish(self) -> tuple:
        """-> (voiceprint dict | None, message)."""
        import numpy as np
        segs, cur = [], []
        for b in self.chunks:
            if len(b) == 0:
                if cur:
                    segs.append(np.concatenate(cur))
                    cur = []
            else:
                cur.append(b)
        if cur:
            segs.append(np.concatenate(cur))
        pieces = []
        for s in segs:                                  # ~3 s pieces; the tail joins the last piece
            step = 3 * RATE
            i = 0
            while len(s) - i >= 1.5 * RATE:
                j = i + step if len(s) - (i + step) >= 1.5 * RATE else len(s)
                pieces.append(s[i:j])
                i = j
        embs = [e for e in (embed(p) for p in pieces) if e is not None]
        if len(embs) < 4:
            return None, ("I didn't catch enough clear speech to learn your voice. "
                          "Try again closer to the microphone in a quiet room.")
        m = np.stack(embs)
        sims = m @ m.T
        mean_pair = float((sims.sum() - len(embs)) / (len(embs) * (len(embs) - 1)))
        if mean_pair < 0.35:
            return None, ("The recordings didn't sound like one steady voice — maybe someone else "
                          "spoke or there was a lot of noise. Please try again on your own.")
        c = m.mean(0)
        c /= np.linalg.norm(c)
        loo = []
        for i in range(len(embs)):
            rest = np.delete(m, i, 0).mean(0)
            loo.append(float(embs[i] @ (rest / np.linalg.norm(rest))))
        vp = {
            "version": 1, "model": _model_key(), "centroid": [round(float(x), 6) for x in c],
            "n": len(embs), "loo_mean": round(float(np.mean(loo)), 4),
            "loo_min": round(float(np.min(loo)), 4), "created": time.time(),
            "updated": time.time(), "adapted": 0,
        }
        return vp, f"Done. I learned your voice from {self.voiced_s:.0f} seconds of speech."


_enrol_lock = threading.Lock()
_enrol_status = {"active": False, "progress": 0.0, "message": ""}


def enrol_status() -> dict:
    return dict(_enrol_status)


def enrol(seconds: Optional[float] = None, timeout: float = 120.0,
          on_progress: Optional[Callable[[float], None]] = None) -> tuple:
    """Record the owner and store the voice print. BLOCKS up to `timeout`
    seconds — call from a worker thread. -> (ok, message).

    Taps the app's own cleaned mic stream when it is flowing (no second
    microphone handle, echo-cancelled), else opens the mic directly."""
    if not available():
        return False, "Voice recognition needs the sherpa-onnx package (pip install sherpa-onnx)."
    if not ensure_model():
        return False, "I couldn't download the voice model. Check the internet connection and try again."
    if not _enrol_lock.acquire(blocking=False):
        return False, "I'm already listening to learn your voice."
    try:
        secs = float(seconds or settings().get("enrol_seconds") or 25)
        en = _Enroller(max(10.0, min(secs, 90.0)))
        _enrol_status.update(active=True, progress=0.0, message="listening")
        mon = monitor()
        mon._begin_enrol(en)
        try:
            t0 = time.monotonic()
            direct = None
            last = -1.0
            while time.monotonic() - t0 < timeout and not en.done:
                if direct is None and time.monotonic() - t0 > 2.0 and not mon.fed_recently():
                    direct = _DirectMic(en)             # the app is not streaming (asleep/muted)
                    if not direct.start():
                        return False, "I couldn't open the microphone to learn your voice."
                time.sleep(0.2)
                p = min(1.0, en.voiced_s / en.target)
                _enrol_status["progress"] = p
                if on_progress and p - last >= 0.1:
                    last = p
                    try:
                        on_progress(p)
                    except Exception:
                        pass
            if direct:
                direct.stop()
        finally:
            mon._end_enrol()
        if not en.done:
            return False, "I only heard part of it. Say a few sentences without long pauses and try again."
        _enrol_status.update(message="processing", progress=1.0)
        vp, msg = en.finish()
        if vp is None:
            return False, msg
        _save_voiceprint(vp)
        monitor().reset()
        return True, msg
    except Exception as e:
        return False, f"Learning your voice failed: {e}"
    finally:
        _enrol_status.update(active=False, message="")
        try:
            _enrol_lock.release()
        except RuntimeError:
            pass


class _DirectMic:
    """Fallback recorder for enrolment when main.py is not feeding the monitor."""

    def __init__(self, en: _Enroller) -> None:
        self.en, self.stream = en, None

    def start(self) -> bool:
        try:
            import sounddevice as sd
            from core import audio_devices
            dev = None
            try:
                from memory.config_manager import get_input_device
                dev = audio_devices.resolve(get_input_device(), "input")
            except Exception:
                pass

            def cb(indata, frames, t, status):
                self.en.add(indata[:, 0].copy() if indata.ndim > 1 else indata.copy())
            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                         blocksize=1024, device=dev, callback=cb)
            self.stream.start()
            return True
        except Exception as e:
            print(f"[speaker_id] cannot open the microphone: {e}")
            return False

    def stop(self) -> None:
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
#  The live monitor
# ─────────────────────────────────────────────────────────────────────────────
class SpeakerMonitor:
    """Scores the live mic in a background thread; see the module docstring."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._q: deque = deque(maxlen=200)       # ~13 s of 64 ms blocks; oldest dropped, never blocks
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._label, self._ts, self._score = "unknown", 0.0, 0.0
        self._enroller: Optional[_Enroller] = None
        self._last_feed = 0.0
        self._wants = False
        self._wants_check = 0.0
        self._barge = None                        # pending gate request
        self._reset_run()
        self._gate = _Gate()
        self.turns_scored = 0
        self.last_ms = 0.0

    # ----- called from the audio callback ------------------------------------
    @property
    def wants_audio(self) -> bool:
        """Cheap check for the audio callback: is anyone going to use a block?
        Re-evaluated at most every 3 s (touches settings and the file)."""
        now = time.monotonic()
        if self._enroller is not None:
            return True
        if now - self._wants_check > 3.0:
            self._wants_check = now
            try:
                self._wants = bool(settings().get("enabled", True)) and is_enrolled() and available()
            except Exception:
                self._wants = False
        return self._wants

    def feed(self, block, speaking: bool = False) -> None:
        """One mic block (int16 array or bytes, 16 kHz mono). Never blocks, never raises.
        `speaking`: JARVIS is talking — scored (for barge-in) but never used to learn."""
        try:
            if not self.wants_audio:
                return
            import numpy as np
            if isinstance(block, (bytes, bytearray, memoryview)):
                block = np.frombuffer(block, dtype="<i2")
            self._last_feed = time.monotonic()
            self._q.append((block.reshape(-1).copy(), bool(speaking)))
            self._wake.set()
            if self._thread is None or not self._thread.is_alive():
                self._start()
        except Exception:
            pass

    def fed_recently(self, within: float = 1.0) -> bool:
        return time.monotonic() - self._last_feed < within

    def gate_barge(self, fire: Callable[[], None],
                   reject: Optional[Callable[[], None]] = None) -> bool:
        """Barge-in hook. Returns True when the caller should interrupt NOW
        (nothing to judge with: not enrolled, disabled, model missing); False
        when the decision was taken over — `fire()` will be called from the
        worker thread only if the voice turns out to be the owner's (or can't
        be told apart and the 'barge_unsure' setting allows it), and `reject()`
        when it is decided that it will not be."""
        if not self.wants_audio or self._enroller is not None:
            return True
        with self._lock:
            if self._barge is None:
                # The detector that called us needed ~0.3 s of speech to fire, so
                # that much of the current run already belongs to this request.
                self._barge = {"fire": fire, "reject": reject or (lambda: None), "t0": time.monotonic(), "evals": 0,
                               "mark": max(0, self._run_len - int(0.3 * RATE))}
        self._wake.set()
        return False

    # ----- state --------------------------------------------------------------
    def last_speaker(self) -> tuple:
        with self._lock:
            return self._label, self._ts, self._score

    def reset(self) -> None:
        with self._lock:
            self._barge = None
        self._reset_run()
        self._set_state("unknown", 0.0)
        self._wants_check = 0.0

    def _set_state(self, label: str, score: float) -> None:
        with self._lock:
            self._label, self._ts, self._score = label, time.time(), score

    # ----- worker -------------------------------------------------------------
    def _start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="speaker-id", daemon=True)
            self._thread.start()

    def _reset_run(self) -> None:
        self._run: list = []            # voiced samples of the current stretch of speech
        self._run_len = 0
        self._quiet_s = 0.0
        self._since_eval = 0.0
        self._scores: deque = deque(maxlen=3)
        self._run_speaking = False
        self._run_evals = 0

    def _begin_enrol(self, en: _Enroller) -> None:
        self._enroller = en

    def _end_enrol(self) -> None:
        self._enroller = None

    def _loop(self) -> None:
        import numpy as np
        while True:
            self._wake.wait(0.1 if self._barge is not None else 1.0)
            self._wake.clear()
            while self._q:
                try:
                    block, speaking = self._q.popleft()
                except IndexError:
                    break
                try:
                    en = self._enroller
                    if en is not None:
                        if not speaking:                 # never learn from JARVIS's own voice
                            en.add(block)
                        continue
                    self._on_block(block, speaking, np)
                    self._service_barge()
                except Exception as e:
                    print(f"[speaker_id] worker: {e}")
            self._service_barge()
            if not self.wants_audio and not self._q and time.monotonic() - self._last_feed > 30:
                with self._lock:
                    self._thread = None
                return

    def _on_block(self, block, speaking: bool, np) -> None:
        dur = len(block) / RATE
        if self._gate.voiced(block):
            self._run.append(block)
            self._run_len += len(block)
            self._quiet_s = 0.0
            self._since_eval += dur
            self._run_speaking = self._run_speaking or speaking
            if self._run_len > 20 * RATE:               # a monologue: keep the tail only
                del self._run[:len(self._run) // 2]
                self._run_len = sum(len(b) for b in self._run)
            if self._run_len >= _FIRST_EVAL_S * RATE and (self._run_evals == 0
                                                          or self._since_eval >= _STEP_S):
                self._evaluate(final=False)
            return
        if not self._run:
            return
        self._quiet_s += dur
        self._run.append(block)             # keep the gap so words don't fuse
        if self._quiet_s >= _RUN_GAP_S:
            self._service_barge(final=True)     # a short "stop" ends before the 0.5 s mark
            if self._run_len >= _MIN_VERIFY_S * RATE:
                self._evaluate(final=True)
            self._reset_run()
            if self._barge is not None:         # still undecided: judge the next stretch from its start
                self._barge["mark"] = 0

    def _window(self, seconds: float):
        import numpy as np
        a = np.concatenate(self._run) if self._run else np.zeros(0, "int16")
        return a[-int(seconds * RATE):]

    def _evaluate(self, final: bool) -> Optional[float]:
        vp = load_voiceprint()
        if not vp:
            return None
        t0 = time.perf_counter()
        win = self._window(_WINDOW_S if not final else 6.0)
        e = _embedder.embed(win.astype("float32") / 32768.0, vp.get("model"))
        self.last_ms = (time.perf_counter() - t0) * 1000
        self._since_eval = 0.0
        self._run_evals += 1
        if e is None:
            return None
        s = _score(e, vp)
        self._scores.append(s)
        smooth = sum(self._scores) / len(self._scores)
        thr = threshold(vp)
        label = "owner" if smooth >= thr else "other"
        self._set_state(label, smooth)
        if final:
            self.turns_scored += 1
            if label == "owner" and not self._run_speaking and len(win) >= 2 * RATE:
                _adapt(e, s)
        return s

    def _service_barge(self, final: bool = False) -> None:
        req = self._barge
        if req is None:
            return
        now = time.monotonic()
        vp = load_voiceprint()
        if not vp:
            self._barge = None
            req["fire"]()
            return
        thr = threshold(vp)
        have = max(0, self._run_len - req["mark"])
        # Judge as soon as there is a half second of speech, and again as it grows.
        if final and have >= _MIN_VERIFY_S * RATE:
            due = True
        else:
            due = (have >= _BARGE_FIRST_EVAL_S * RATE and req["evals"] < 3
                   and have >= (req["evals"] * 0.35 + 0.5) * RATE)
        if due:
            e = _embedder.embed(self._window(_WINDOW_S).astype("float32") / 32768.0, vp.get("model"))
            req["evals"] += 1
            if e is not None:
                s = _score(e, vp)
                req["best"] = max(s, req.get("best", -1.0))
                if s >= thr:
                    self._barge = None
                    self._set_state("owner", s)
                    req["fire"]()
                    return
                if (s < thr - _AMBIGUOUS_BAND and have >= 1.0 * RATE
                        and (req["evals"] >= 2 or final)):
                    # Clearly someone else, on at least a second of speech (half a
                    # second scores low even for the owner): stay quiet.
                    self._barge = None
                    self._set_state("other", s)
                    print(f"[speaker_id] not the owner (score {s:.2f} < {thr:.2f}): not interrupting")
                    req["reject"]()
                    return
        if now - req["t0"] >= _BARGE_DEADLINE_S:
            self._barge = None
            best = req.get("best")
            unsure_ok = str(settings().get("barge_unsure", "allow")) == "allow"
            if best is None:
                # Never got enough speech to judge: a short "stop"/"wait". Let it through.
                req["fire" if unsure_ok else "reject"]()
            elif best >= thr - _AMBIGUOUS_BAND and unsure_ok:
                req["fire"]()
            else:
                req["reject"]()


_monitor: Optional[SpeakerMonitor] = None
_monitor_lock = threading.Lock()


def monitor() -> SpeakerMonitor:
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = SpeakerMonitor()
        return _monitor


def last_speaker() -> tuple:
    """(label, wall-clock timestamp, score) of the most recent speech judged."""
    return monitor().last_speaker()


def recent_label(within: float = _STATE_TTL_S) -> str:
    label, ts, _ = last_speaker()
    return label if label != "unknown" and time.time() - ts <= within else "unknown"


def classify_turn(pcm16, sr: int = RATE) -> Optional[dict]:
    """For the pipeline engine: judge a whole finished turn. None when not
    enrolled or unavailable (callers then do exactly what they did before).
    {'label': 'owner'|'other'|'unknown', 'score': float, 'ts': float}."""
    try:
        if not settings().get("enabled", True) or not is_enrolled() or not available():
            return None
        x = _to_float(pcm16)
        if sr != RATE and sr:
            import numpy as np
            x = np.interp(np.linspace(0, len(x) - 1, int(len(x) * RATE / sr)),
                          np.arange(len(x)), x).astype("float32")
        # The longest stretch is not needed; the loudest ~6 s carries the voice.
        x = x[-6 * RATE:]
        ok, score = verify(x, RATE)
        label = "unknown" if ok is None else ("owner" if ok else "other")
        if label == "owner" and len(x) >= 2 * RATE:
            e = _embedder.embed(x, load_voiceprint().get("model"))
            if e is not None:
                _adapt(e, score)
        if label != "unknown":
            monitor()._set_state(label, score)
        return {"label": label, "score": round(score, 3), "ts": time.time()}
    except Exception:
        return None


def status_text() -> str:
    if not available():
        return "Voice recognition isn't installed (needs the sherpa-onnx package)."
    if not is_enrolled():
        return "I haven't learned your voice yet. Say 'learn my voice' to set it up."
    vp = load_voiceprint() or {}
    label, ts, score = last_speaker()
    return (f"I know your voice (from {vp.get('n', '?')} samples, "
            f"{vp.get('adapted', 0)} refinements, sensitivity {settings().get('sensitivity')}). "
            f"Threshold {threshold(vp):.2f}.")
