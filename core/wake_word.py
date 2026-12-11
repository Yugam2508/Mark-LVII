"""
Local wake-word detection for JARVIS ("Hey Jarvis").

Design goals:
  • ZERO cost when the feature is off — openwakeword is imported ONLY inside
    start()/install helpers, never at module load. If the user never enables
    wake word, none of this touches the app.
  • ZERO latency on the audio path — the microphone callback only ever does a
    cheap, non-blocking queue push (feed()); the actual model inference runs in
    this module's own background thread, so the real-time audio thread and the
    Gemini stream are never slowed.
  • Fully local & offline — audio fed here never leaves the machine; there is no
    network call except the one-time model download the user triggers from the UI.

openwakeword ships small ONNX models (a few MB each) and runs comfortably on a
CPU. The pretrained wake phrase used here is "Hey Jarvis".

RELIABILITY (Mark LXIII track "voice-wake")
    A raw score crossing 0.5 once is a poor trigger: one loud cough can do it,
    one "Hey Jarvis" crosses it six or seven frames in a row (measured on
    generated speech, 80 ms frames), and JARVIS saying its own name through the
    PC speakers crosses it too. So the decision is no longer "score >= 0.5" but
    a small state machine, `WakeDecider`, with:

      * a SENSITIVITY preset (relaxed / normal / strict) that sets the score
        threshold AND how many consecutive frames must clear it (patience) —
        patience is what stops a single-frame blip from waking it;
      * a COOLDOWN plus re-arm: after firing it ignores scores for a moment and
        until the score has fallen back, so one utterance fires exactly once;
      * a SELF-VOICE guard: while JARVIS is speaking (and for a short tail after,
        while the speakers finish) the threshold is raised — or detection muted —
        so it does not wake itself. main.py reports speaking through
        `note_assistant_speaking()`;
      * openwakeword's own Silero VAD gate (`vad_threshold`) so non-speech noise
        such as a fan, a keyboard or a game's explosions scores zero, and its
        Speex noise suppression where the `speexdsp_ns` package exists (Linux
        wheels only; on Windows it is skipped with one log line);
      * near-miss TELEMETRY: every bump in score that came close but did not
        fire, every fire, and every bump ignored because JARVIS was talking, is
        counted and appended to config/wake_word_log.jsonl, so "it never hears
        me" and "it wakes on the TV" become numbers the user can tune against;
      * `calibrate()`, which listens to the room for a few seconds and suggests a
        threshold above its loudest background score;
      * CUSTOM MODELS: any .onnx/.tflite file dropped into config/wake_models/
        can be chosen in ⚙ → PLUGIN SETTINGS → WAKE WORD ("hey_jarvis" stays the
        default);
      * an optional SECOND STAGE in strict mode: if something registered a
        verifier with `set_verifier()` (for example a faster-whisper model the
        pipeline already has loaded — see `make_whisper_verifier`), the last
        ~1.5 s of audio must also transcribe to something like "Jarvis".

    Every one of these is read from settings by the detector itself, so main.py
    and core/phone_wake.py construct it exactly as before.
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

# Pretrained openwakeword model that listens for "Hey Jarvis".
WAKE_MODEL = "hey_jarvis"
# Score in [0,1]; above this counts as a detection. Tunable per environment.
DEFAULT_THRESHOLD = 0.5
# Mic frames arrive at 16 kHz int16; this is just the detector's input rate.
SAMPLE_RATE = 16000
# openwakeword's natural step: 80 ms at 16 kHz. Scores come one per step.
FRAME = 1280

# ── Sensitivity presets ──────────────────────────────────────────────────────
# threshold: score a frame must reach. patience: how many frames in a row.
# cooldown: seconds after a wake in which nothing can wake it again.
# Measured on generated "Hey Jarvis" audio: the score sits above 0.5 for 6–7
# frames and peaks near 0.99, while a bare "Jarvis" peaks at ~0.33 — so even
# strict (0.7 × 3) leaves room for a real phrase, and relaxed (0.35 × 1) is the
# setting for a headset or a far-away phone mic that hears you quietly.
SENSITIVITY_PRESETS: dict[str, dict] = {
    "relaxed": {"threshold": 0.35, "patience": 1, "cooldown": 1.5},
    "normal":  {"threshold": 0.50, "patience": 2, "cooldown": 2.0},
    "strict":  {"threshold": 0.70, "patience": 3, "cooldown": 2.5},
}
DEFAULT_SENSITIVITY = "normal"

# What to do while JARVIS itself is talking:
#   raise — the threshold goes up to SPEAKING_THRESHOLD (a clear, loud "Hey
#           Jarvis" still gets through, its own voice through speakers does not)
#   mute  — nothing can wake it while it talks
#   off   — no special treatment (a headset user, where the mic never hears it)
SELF_VOICE_MODES = ("raise", "mute", "off")
SPEAKING_THRESHOLD = 0.9
# The speakers keep playing for a moment after the app stops sending audio
# (device buffers plus room echo); main.py uses ~0.25 s past the output latency
# for its own echo guard. A little more here costs nothing.
SPEAKING_TAIL_S = 0.8

# Feature models that live next to wake models and must never be offered as one.
_NOT_WAKE_MODELS = ("melspectrogram", "embedding_model", "silero_vad")

# Shown to and stored by the settings form under plugin_config["wake_word"].
SETTINGS_NAMESPACE = "wake_word"


def is_installed() -> bool:
    """True if the openwakeword package is importable (no model check)."""
    try:
        import importlib.util
        return importlib.util.find_spec("openwakeword") is not None
    except Exception:
        return False


def _models_dir() -> Optional[Path]:
    """openwakeword's own resources/models folder, without importing its model
    code (which pulls in onnxruntime — seconds on a cold start)."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("openwakeword")
        if spec is None or not spec.origin:
            return None
        return Path(spec.origin).resolve().parent / "resources" / "models"
    except Exception:
        return None


def is_ready() -> bool:
    """True if openwakeword is installed AND its model files are present on disk.

    This is a cheap, DETERMINISTIC file-existence check. It deliberately does NOT
    construct a Model to probe readiness — doing that is slow and, worse, can clash
    with the detector's own Model when it's already running, which intermittently
    returned False and made the UI flicker to 'not downloaded'. Never raises.

    A custom wake model chosen in settings counts as the wake model when its
    file exists; the two shared feature models are needed either way.
    """
    if not is_installed():
        return False
    try:
        models_dir = _models_dir()
        if models_dir is None or not models_dir.is_dir():
            return False
        has_wake = (any(models_dir.glob(f"{WAKE_MODEL}*.onnx"))
                    or any(models_dir.glob(f"{WAKE_MODEL}*.tflite")))
        if not has_wake:
            try:
                has_wake = find_custom_model(load_settings().model) is not None
            except Exception:
                has_wake = False
        has_mel = (any(models_dir.glob("melspectrogram*.onnx"))
                   or any(models_dir.glob("melspectrogram*.tflite")))
        has_emb = (any(models_dir.glob("embedding_model*.onnx"))
                   or any(models_dir.glob("embedding_model*.tflite")))
        return bool(has_wake and has_mel and has_emb)
    except Exception:
        return False


def vad_available() -> bool:
    """True when openwakeword's Silero VAD model is on disk (it is downloaded
    with the wake model by `download_models`)."""
    d = _models_dir()
    try:
        return bool(d and any(d.glob("silero_vad*.onnx")))
    except Exception:
        return False


def noise_suppression_available() -> bool:
    """True when the `speexdsp_ns` package openwakeword uses is importable.
    It only ships wheels for Linux, so on Windows this is normally False and the
    setting is skipped rather than failing the model load."""
    try:
        import importlib.util
        return importlib.util.find_spec("speexdsp_ns") is not None
    except Exception:
        return False


def install_and_download(logger: Callable[[str], None] = print,
                         notify: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """
    One-click setup for the UI button: pip-install openwakeword if missing, then
    download the wake model. Returns (ok, message). Never raises — every failure
    is reported through the returned message and the logger.
    """
    _tell = notify or (lambda _msg: None)
    try:
        if not is_installed():
            logger("Wake word: installing openwakeword (one-time)…")
            _tell("Wake word: installing openwakeword (one-time)…")
            r = subprocess.run(
                [sys.executable, "-m", "pip", "install", "openwakeword"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if r.returncode != 0:
                tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
                return False, f"pip install failed: {tail[0][:160]}"
        # Download the pretrained melspectrogram/embedding + wake models.
        logger("Wake word: downloading models…")
        _tell("Wake word: downloading models…")
        try:
            import openwakeword.utils as _u
            # Name the folder explicitly: openwakeword 0.6 computes its default
            # from a "dist-packages" path, which on some Python layouts is not
            # where the package lives — the download then "succeeds" into a
            # folder nothing reads, and is_ready() stays False forever.
            target = _models_dir()
            try:
                if target is not None:
                    target.mkdir(parents=True, exist_ok=True)
                    _u.download_models([WAKE_MODEL], target_directory=str(target))
                else:
                    _u.download_models([WAKE_MODEL])
            except TypeError:
                _u.download_models()   # older signature downloads the default set
        except Exception as e:
            return False, f"model download failed: {e}"

        if not is_ready():
            return False, "installed, but the wake model could not be loaded."
        logger("Wake word: ready.")
        return True, "Wake word installed and ready."
    except Exception as e:
        return False, f"setup error: {e}"


# ─────────────────────────────────────────────────────────────────────────────
#  Settings
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class WakeSettings:
    """Everything the detector reads from ⚙ → PLUGIN SETTINGS → WAKE WORD.

    Built by `load_settings()` from loosely-typed stored values (the settings
    form saves text fields as strings), so every field is normalised here and
    a typo falls back to the default instead of breaking detection."""
    sensitivity: str = DEFAULT_SENSITIVITY
    threshold: float = SENSITIVITY_PRESETS[DEFAULT_SENSITIVITY]["threshold"]
    patience: int = SENSITIVITY_PRESETS[DEFAULT_SENSITIVITY]["patience"]
    cooldown: float = SENSITIVITY_PRESETS[DEFAULT_SENSITIVITY]["cooldown"]
    model: str = WAKE_MODEL
    vad: bool = True
    noise_suppression: bool = False
    self_voice: str = "raise"
    verify: bool = True             # only consulted in strict mode, and only with a verifier
    verify_always: bool = False     # also confirm in normal/relaxed mode (costs ~0.2 s per wake)
    telemetry: bool = True

    def model_key(self) -> tuple:
        """The fields that need a new openwakeword Model when they change."""
        return (self.model, self.vad, self.noise_suppression)


def _as_bool(v, default: bool) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "on"):
            return True
        if t in ("0", "false", "no", "off"):
            return False
    return default


def _as_float(v, lo: float, hi: float) -> Optional[float]:
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        f = float(v)
    except (TypeError, ValueError):
        return None
    return min(hi, max(lo, f))


def load_settings(raw: Optional[dict] = None) -> WakeSettings:
    """Current wake-word settings. `raw` is the stored dict (for tests); by
    default it is read from config through memory/config_manager. Never raises."""
    if raw is None:
        try:
            from memory.config_manager import get_wake_word_settings
            raw = get_wake_word_settings()
        except Exception:
            raw = {}
    raw = raw if isinstance(raw, dict) else {}
    sens = str(raw.get("sensitivity") or DEFAULT_SENSITIVITY).strip().lower()
    if sens not in SENSITIVITY_PRESETS:
        sens = DEFAULT_SENSITIVITY
    p = SENSITIVITY_PRESETS[sens]
    s = WakeSettings(sensitivity=sens, threshold=p["threshold"],
                     patience=p["patience"], cooldown=p["cooldown"])
    # An explicit threshold (e.g. one calibrate() suggested) overrides the preset's,
    # keeping the preset's patience and cooldown.
    t = _as_float(raw.get("threshold"), 0.05, 0.99)
    if t is not None:
        s.threshold = t
    c = _as_float(raw.get("cooldown"), 0.0, 30.0)
    if c is not None:
        s.cooldown = c
    m = str(raw.get("model") or "").strip()
    s.model = m or WAKE_MODEL
    s.vad = _as_bool(raw.get("vad"), True)
    s.noise_suppression = _as_bool(raw.get("noise_suppression"), False)
    sv = str(raw.get("self_voice") or "raise").strip().lower()
    s.self_voice = sv if sv in SELF_VOICE_MODES else "raise"
    s.verify = _as_bool(raw.get("verify"), True)
    s.verify_always = _as_bool(raw.get("verify_always"), False)
    s.telemetry = _as_bool(raw.get("telemetry"), True)
    return s


def _config_dir() -> Path:
    try:
        from memory.config_manager import CONFIG_DIR
        return Path(CONFIG_DIR)
    except Exception:
        return Path(__file__).resolve().parent.parent / "config"


# ─────────────────────────────────────────────────────────────────────────────
#  Custom wake models
# ─────────────────────────────────────────────────────────────────────────────
def custom_models_dir() -> Path:
    """Where the user drops their own models: config/wake_models/.

    Inside config/ because that folder is already the user's (git-ignored,
    backed up with their settings), so a model trained for them is never
    committed nor wiped by an update."""
    return _config_dir() / "wake_models"


def discover_custom_models(folder: Optional[Path] = None, create: bool = False) -> list[Path]:
    """Every .onnx/.tflite wake model in the custom folder, sorted by name.
    The feature models openwakeword needs alongside (melspectrogram, embedding,
    silero VAD) are skipped — choosing one as a wake model can only fail."""
    folder = Path(folder) if folder is not None else custom_models_dir()
    try:
        if create:
            folder.mkdir(parents=True, exist_ok=True)
        if not folder.is_dir():
            return []
        out = [f for f in folder.iterdir()
               if f.is_file() and f.suffix.lower() in (".onnx", ".tflite")
               and not any(f.stem.lower().startswith(x) for x in _NOT_WAKE_MODELS)]
        return sorted(out, key=lambda f: f.name.lower())
    except Exception:
        return []


def model_choices(folder: Optional[Path] = None) -> list[str]:
    """Names for the settings dropdown: the built-in phrase first, then every
    custom file by its file name (the stored value)."""
    return [WAKE_MODEL] + [f.name for f in discover_custom_models(folder)]


def find_custom_model(name: str, folder: Optional[Path] = None) -> Optional[Path]:
    """The custom model file for a stored choice (file name or stem), or None."""
    if not name or name == WAKE_MODEL:
        return None
    want = name.strip().lower()
    for f in discover_custom_models(folder):
        if f.name.lower() == want or f.stem.lower() == want:
            return f
    return None


def _tflite_available() -> bool:
    try:
        import importlib.util
        return any(importlib.util.find_spec(m) is not None
                   for m in ("tflite_runtime", "ai_edge_litert"))
    except Exception:
        return False


def resolve_model(name: str, folder: Optional[Path] = None) -> tuple[str, str, str]:
    """(what to pass in wakeword_models, inference_framework, human label).

    A custom .tflite needs the TFLite runtime, which openwakeword does not
    install on Windows; there, an .onnx sibling with the same name is used if
    present, otherwise this raises with a sentence telling the user what to do.
    A chosen file that has gone missing falls back to "hey_jarvis" — a deleted
    file must not leave the user with no wake word at all."""
    f = find_custom_model(name, folder)
    if f is None:
        return WAKE_MODEL, "onnx", "Hey Jarvis"
    if f.suffix.lower() == ".tflite" and not _tflite_available():
        sib = f.with_suffix(".onnx")
        if sib.exists():
            f = sib
        else:
            raise RuntimeError(f"{f.name} is a TFLite model and this PC has no TFLite runtime — "
                               f"use the .onnx version of the model instead")
    fw = "tflite" if f.suffix.lower() == ".tflite" else "onnx"
    return str(f), fw, f.stem


def build_model(settings: WakeSettings, logger: Callable[[str], None] = print):
    """An openwakeword Model for these settings, degrading gracefully:
    no noise suppression where speexdsp is missing, no VAD if its model is
    missing or fails to load. Returns (model, label, notes)."""
    from openwakeword.model import Model
    path, fw, label = resolve_model(settings.model)
    notes: list[str] = []
    kwargs: dict = {"wakeword_models": [path], "inference_framework": fw}
    if settings.noise_suppression:
        if noise_suppression_available():
            kwargs["enable_speex_noise_suppression"] = True
            notes.append("noise suppression")
        else:
            logger("Wake word: noise suppression needs the speexdsp-ns package "
                   "(Linux only) — skipped.")
    if settings.vad:
        if vad_available():
            kwargs["vad_threshold"] = 0.5
            notes.append("voice gate")
        else:
            logger("Wake word: the Silero voice-activity model isn't downloaded — "
                   "running without the voice gate.")
    try:
        model = Model(**kwargs)
    except Exception as e:
        if "vad_threshold" in kwargs or "enable_speex_noise_suppression" in kwargs:
            # Older openwakeword, or an extra that fails to load on this machine:
            # a plain wake word is still far better than none.
            logger(f"Wake word: extras failed to load ({e}) — using the plain model.")
            kwargs.pop("vad_threshold", None)
            kwargs.pop("enable_speex_noise_suppression", None)
            notes = []
            model = Model(**kwargs)
        else:
            raise
    return model, label, notes


# ─────────────────────────────────────────────────────────────────────────────
#  JARVIS's own voice
# ─────────────────────────────────────────────────────────────────────────────
# Module-level rather than per-detector because the speaking state belongs to
# the app, not to a detector: the PC-mic detector and the phone's detector must
# both know, and main.py should not have to keep a list of them. One call in
# main.py's set_speaking() feeds it.
_speaking = False
_speaking_until = 0.0


def note_assistant_speaking(value: bool, tail: float = SPEAKING_TAIL_S) -> None:
    """main.py calls this whenever JARVIS starts or stops talking."""
    global _speaking, _speaking_until
    _speaking = bool(value)
    if not value:
        _speaking_until = time.monotonic() + max(0.0, tail)


def assistant_speaking(now: Optional[float] = None) -> bool:
    """True while JARVIS talks and for a short tail after (speakers draining)."""
    if _speaking:
        return True
    return (now if now is not None else time.monotonic()) < _speaking_until


# ─────────────────────────────────────────────────────────────────────────────
#  The decision: threshold × patience, cooldown, re-arm, self-voice
# ─────────────────────────────────────────────────────────────────────────────
class WakeDecider:
    """Turns a stream of scores (one per 80 ms frame) into wake events.

    Pure logic — no model, no audio, no clock of its own — so it is tested with
    made-up score streams. `update()` returns one of:

        ("fire", peak)        wake now
        ("near", peak)        a bump that came close (>= near_ratio × threshold)
                              but did not fire — too low, or too short for patience
        ("suppressed", peak)  a bump that would have fired had JARVIS not been talking
        None                  nothing worth reporting

    A "bump" is a run of frames at or above the near-miss floor; it is reported
    once, when it ends, so one utterance is one telemetry line however many
    frames it lasted.
    """

    def __init__(self, threshold: float = DEFAULT_THRESHOLD, patience: int = 1,
                 cooldown: float = 2.0, self_voice: str = "raise",
                 near_ratio: float = 0.6, rearm_ratio: float = 0.5):
        self.near_ratio = near_ratio
        self.rearm_ratio = rearm_ratio
        self.configure(threshold, patience, cooldown, self_voice)
        self._streak = 0
        self._armed = True
        self._cooldown_until = 0.0
        self._bump_peak = 0.0
        self._bump_fired = False
        self._bump_spoken = False
        self._was_speaking = False

    def configure(self, threshold: float, patience: int, cooldown: float, self_voice: str) -> None:
        self.threshold = float(threshold)
        self.patience = max(1, int(patience))
        self.cooldown = max(0.0, float(cooldown))
        self.self_voice = self_voice if self_voice in SELF_VOICE_MODES else "raise"

    def effective_threshold(self, speaking: bool) -> float:
        if not speaking or self.self_voice == "off":
            return self.threshold
        if self.self_voice == "mute":
            return float("inf")
        return max(self.threshold, SPEAKING_THRESHOLD)

    def reset(self) -> None:
        """Forget the current run (the model was reset; the assistant slept)."""
        self._streak = 0
        self._armed = True
        if self._bump_fired:
            # reset() runs right after a fire, while the same utterance's high
            # scores may still be arriving; keep the "this bump already fired"
            # mark so its tail is not logged as a separate near miss.
            return
        self._bump_peak = 0.0
        self._bump_spoken = False

    def update(self, score: float, now: float, speaking: bool = False):
        score = float(score)
        if speaking != self._was_speaking:
            # Frames counted under one regime must not complete patience under
            # the other: JARVIS's last syllables + the user's first would add up.
            self._streak = 0
            self._was_speaking = speaking
        floor = self.threshold * self.near_ratio
        thr = self.effective_threshold(speaking)

        if not self._armed and score < self.threshold * self.rearm_ratio:
            self._armed = True

        event = None
        if score >= floor:
            self._bump_peak = max(self._bump_peak, score)
            if speaking:
                self._bump_spoken = True
        elif self._bump_peak > 0.0:
            event = self._end_bump()

        if score >= thr:
            self._streak += 1
        else:
            self._streak = 0

        if (self._streak >= self.patience and self._armed and now >= self._cooldown_until):
            peak = self._bump_peak or score
            self._streak = 0
            self._armed = False
            self._cooldown_until = now + self.cooldown
            self._bump_fired = True
            return ("fire", peak)
        return event

    def _end_bump(self):
        peak, fired, spoken = self._bump_peak, self._bump_fired, self._bump_spoken
        self._bump_peak, self._bump_fired, self._bump_spoken = 0.0, False, False
        if fired:
            return None
        if spoken and peak >= self.threshold:
            return ("suppressed", peak)
        return ("near", peak)


# ─────────────────────────────────────────────────────────────────────────────
#  Telemetry
# ─────────────────────────────────────────────────────────────────────────────
class WakeTelemetry:
    """Counts fires / near misses / self-voice suppressions and appends each to
    config/wake_word_log.jsonl (one line per event, not per frame — a bump is a
    single line). The file is capped at ~256 KB with one rotated copy, so it
    can be left on forever. Everything stays on this machine."""

    MAX_BYTES = 256 * 1024

    def __init__(self, path: Optional[Path] = None):
        self._path = path
        self._lock = threading.Lock()
        self.counts: dict[str, int] = {"fire": 0, "near": 0, "suppressed": 0, "rejected": 0}
        self.recent: deque = deque(maxlen=100)

    @property
    def path(self) -> Path:
        return self._path or (_config_dir() / "wake_word_log.jsonl")

    def record(self, kind: str, peak: float, threshold: float, source: str = "pc",
               model: str = WAKE_MODEL, write: bool = True) -> None:
        ev = {"t": round(time.time(), 1), "kind": kind, "peak": round(float(peak), 3),
              "threshold": round(float(threshold), 3), "source": source, "model": model}
        with self._lock:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.recent.append(ev)
            if not write:
                return
            try:
                p = self.path
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.exists() and p.stat().st_size > self.MAX_BYTES:
                    p.replace(p.with_suffix(".jsonl.1"))
                with p.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev) + "\n")
            except Exception:
                pass

    def load(self, since_s: float = 7 * 86400) -> list[dict]:
        """Events from the log file in the last `since_s` seconds (for reports
        that should survive a restart)."""
        cutoff = time.time() - since_s
        out: list[dict] = []
        try:
            with self.path.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        ev = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(ev, dict) and float(ev.get("t", 0)) >= cutoff:
                        out.append(ev)
        except Exception:
            pass
        return out


TELEMETRY = WakeTelemetry()


def summarize(events: list[dict], threshold: Optional[float] = None) -> dict:
    """Counts plus a tuning hint from a list of telemetry events."""
    by = {"fire": [], "near": [], "suppressed": [], "rejected": []}
    for ev in events:
        by.setdefault(str(ev.get("kind")), []).append(float(ev.get("peak", 0.0)))
    thr = threshold if threshold is not None else (
        float(events[-1].get("threshold", DEFAULT_THRESHOLD)) if events else DEFAULT_THRESHOLD)
    near = by["near"]
    close = [p for p in near if p >= thr * 0.8]
    hint = ""
    if len(close) >= 3 and len(close) >= len(by["fire"]):
        # Many bumps just under the line, at least as many as real wakes: it is
        # probably missing the user. Suggest a threshold just under their median.
        close.sort()
        suggestion = round(max(0.2, close[len(close) // 2] - 0.05), 2)
        hint = (f"{len(close)} near misses were just under the threshold — if those were you, "
                f"try 'relaxed' or a threshold of {suggestion}.")
    elif by["suppressed"]:
        hint = (f"It ignored itself {len(by['suppressed'])} time(s) while speaking — the self-voice "
                f"guard is doing its job.")
    return {
        "fires": len(by["fire"]), "near_misses": len(near), "close_near_misses": len(close),
        "suppressed": len(by["suppressed"]), "rejected": len(by["rejected"]),
        "best_near_miss": round(max(near), 3) if near else 0.0,
        "threshold": thr, "hint": hint,
    }


def report(since_s: float = 7 * 86400) -> str:
    """One short paragraph about the last week of wake-word activity."""
    s = load_settings()
    st = summarize(TELEMETRY.load(since_s), threshold=s.threshold)
    days = max(1, int(round(since_s / 86400)))
    text = (f"Wake word ({s.sensitivity}, threshold {s.threshold:.2f}, patience {s.patience}) — "
            f"last {days} day(s): {st['fires']} wake(s), {st['near_misses']} near miss(es)"
            f"{' (closest ' + str(st['best_near_miss']) + ')' if st['near_misses'] else ''}, "
            f"{st['suppressed']} ignored while speaking"
            f"{', ' + str(st['rejected']) + ' rejected by the second check' if st['rejected'] else ''}.")
    return text + (" " + st["hint"] if st["hint"] else "")


# ─────────────────────────────────────────────────────────────────────────────
#  Optional second stage (strict mode)
# ─────────────────────────────────────────────────────────────────────────────
# fn(audio_int16_1d, sample_rate) -> True (confirmed) / False (rejected) /
# None (couldn't tell — treated as confirmed, so a broken verifier can never
# make the wake word deaf).
_verifier: Optional[Callable] = None
VERIFY_SECONDS = 1.5


def set_verifier(fn: Optional[Callable]) -> None:
    """Register (or clear with None) the strict-mode second check.

    Meant to be called by whatever already has a local recogniser loaded — for
    example the local voice pipeline once its faster-whisper model is ready:

        wake_word.set_verifier(wake_word.make_whisper_verifier(whisper_model))

    Nothing here loads a recogniser itself: doing that just for the wake word
    would cost hundreds of MB and seconds of start-up for a safety net."""
    global _verifier
    _verifier = fn


def get_verifier() -> Optional[Callable]:
    return _verifier


_JARVIS_LIKE = ("jarvis", "jarvas", "jervis", "jarvus", "jarviss", "javis", "jarbis", "travis")


def heard_jarvis(text: str) -> bool:
    """Whether a transcript plausibly contains the wake word. Whisper spells a
    clipped or accented "Jarvis" many ways; these are the ones seen in practice."""
    t = "".join(c if c.isalpha() else " " for c in (text or "").lower())
    if any(w in t.split() or w in t for w in _JARVIS_LIKE):
        return True
    # Whole-word fuzzy match for spellings not listed ("yarvis", "charvis",
    # "jarvice"). 0.75 keeps "service" (0.46), "harvest" (0.62) and "marvin"
    # (0.67) out while letting one wrong letter through; short words are never
    # fuzzy-matched.
    import difflib
    return any(5 <= len(w) <= 8 and difflib.SequenceMatcher(None, "jarvis", w).ratio() >= 0.75
               for w in t.split())


def make_whisper_verifier(whisper_model, language: str = "en") -> Callable:
    """A verifier from an already-loaded faster-whisper `WhisperModel` (or any
    object with the same `transcribe(float32_samples, ...)` method)."""
    def verify(audio_int16, sample_rate: int = SAMPLE_RATE):
        import numpy as np
        samples = np.asarray(audio_int16, dtype=np.float32) / 32768.0
        segments, _info = whisper_model.transcribe(
            samples, language=language, beam_size=1, vad_filter=False,
            condition_on_previous_text=False)
        return heard_jarvis(" ".join(getattr(s, "text", "") for s in segments))
    return verify


# ─────────────────────────────────────────────────────────────────────────────
#  Calibration
# ─────────────────────────────────────────────────────────────────────────────
def suggest_threshold(background_scores) -> dict:
    """From scores measured while nobody said the phrase, a threshold that the
    room's own sound will not reach, and the preset closest to it.

    Rule: at least 0.25 above the loudest background score, never below the
    relaxed preset (below that the model fires on ordinary speech) and never
    above 0.9 (above that a real "Hey Jarvis" from across the room is missed)."""
    scores = [float(x) for x in (background_scores or [])]
    peak = max(scores) if scores else 0.0
    mean = (sum(scores) / len(scores)) if scores else 0.0
    srt = sorted(scores)
    p99 = srt[min(len(srt) - 1, int(len(srt) * 0.99))] if srt else 0.0
    suggested = round(min(0.9, max(SENSITIVITY_PRESETS["relaxed"]["threshold"], peak + 0.25)), 2)
    if suggested <= SENSITIVITY_PRESETS["relaxed"]["threshold"] and peak < 0.05:
        preset = "relaxed"
    elif suggested <= SENSITIVITY_PRESETS["normal"]["threshold"]:
        preset = "normal"
    else:
        preset = "strict"
    if peak < 0.05:
        msg = (f"The room is quiet (loudest background score {peak:.2f}). "
               f"'{preset}' is safe; threshold {suggested:.2f}.")
    elif peak < 0.3:
        msg = (f"Some background sound (loudest score {peak:.2f}). "
               f"Suggested: '{preset}', threshold {suggested:.2f}.")
    else:
        msg = (f"Noisy room — the background alone reached {peak:.2f}. "
               f"Suggested: '{preset}', threshold {suggested:.2f}; "
               f"consider a headset or turning on noise suppression.")
    return {"peak": round(peak, 3), "mean": round(mean, 4), "p99": round(p99, 3),
            "frames": len(scores), "suggested_threshold": suggested,
            "suggested_sensitivity": preset, "message": msg}


def score_audio(audio_int16, model) -> list[float]:
    """Run a model over 16 kHz int16 audio frame by frame; one score per frame."""
    import numpy as np
    a = np.asarray(audio_int16, dtype=np.int16).reshape(-1)
    out: list[float] = []
    for i in range(0, len(a) - FRAME + 1, FRAME):
        s = model.predict(a[i:i + FRAME])
        out.append(max((float(v) for v in s.values()), default=0.0) if isinstance(s, dict) else 0.0)
    return out


def _record(seconds: float):
    """Record from the configured microphone (lazy sounddevice import)."""
    import numpy as np
    import sounddevice as sd
    device = None
    try:
        from memory.config_manager import get_input_device
        device = get_input_device() or None
    except Exception:
        pass
    try:
        rec = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1,
                     dtype="int16", device=device)
    except Exception:
        # A saved device name that is not present right now: the default mic is
        # a better measurement than none.
        rec = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    return np.asarray(rec, dtype=np.int16).reshape(-1)


def calibrate(seconds: float = 6.0, audio=None, settings: Optional[WakeSettings] = None,
              model=None, logger: Callable[[str], None] = print) -> dict:
    """Measure the room's background wake score and suggest a threshold.

    Stay quiet (or carry on normally, without saying the phrase) while it
    listens. Uses its own short-lived model with the current settings, so it
    works whether the assistant is awake or asleep and never disturbs the live
    detector. `audio` (16 kHz int16) and `model` are for tests.
    Returns suggest_threshold()'s dict, or {"error": "..."}; never raises."""
    try:
        settings = settings or load_settings()
        if model is None:
            if not is_ready():
                return {"error": "the wake word isn't downloaded yet — set it up first"}
            model, _label, _notes = build_model(settings, logger)
        if audio is None:
            logger(f"Wake word: measuring the room for {seconds:.0f} s…")
            audio = _record(seconds)
        res = suggest_threshold(score_audio(audio, model))
        res["current_threshold"] = settings.threshold
        return res
    except Exception as e:
        return {"error": f"calibration failed: {e}"}


# ─────────────────────────────────────────────────────────────────────────────
#  The detector
# ─────────────────────────────────────────────────────────────────────────────
class WakeWordDetector:
    """
    Runs the wake model in a dedicated thread. The mic thread calls feed() with
    raw int16 frames; detections invoke on_detect() (called from this thread —
    the callback must marshal to whatever loop/UI it needs).

    `threshold` given explicitly overrides the settings' threshold (kept for
    callers that tuned it themselves); left as None, everything comes from
    ⚙ → WAKE WORD and is re-read every SETTINGS_REFRESH_S seconds, so a change
    there applies without restarting the assistant.
    """

    SETTINGS_REFRESH_S = 10.0

    def __init__(self, on_detect: Callable[[], None],
                 threshold: Optional[float] = None,
                 logger: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None,
                 source: str = "pc",
                 settings: Optional[WakeSettings] = None,
                 telemetry: Optional[WakeTelemetry] = None):
        self._on_detect = on_detect
        self._threshold_override = threshold
        self._logger    = logger
        # See PluginRegistry: `logger` is the console and gets everything,
        # `notify` is the activity log and gets only what the user must act on.
        self._notify    = notify or (lambda _msg: None)
        self.source = source            # "pc" or "phone" — only labels telemetry
        self._fixed_settings = settings  # tests pass settings; the app reads config
        self._telemetry = telemetry or TELEMETRY
        self._settings = settings or load_settings()
        self._decider = WakeDecider()
        self._apply_settings(self._settings)
        self._queue: queue.Queue = queue.Queue(maxsize=50)
        self._thread: threading.Thread | None = None
        self._running = False
        self._model = None
        self._model_key: tuple = ()
        self._label = "Hey Jarvis"
        self._ready = False
        self._reset_pending = False
        self._next_refresh = 0.0
        # The last ~2 s of audio, for the optional second-stage check.
        self._recent: deque = deque()
        self._recent_samples = 0
        self._recent_max = int(SAMPLE_RATE * max(2.0, VERIFY_SECONDS + 0.5))

    # ── settings ─────────────────────────────────────────────────────────────
    @property
    def _threshold(self) -> float:
        """Kept for anything that read the old attribute."""
        return self._decider.threshold

    def _apply_settings(self, s: WakeSettings) -> None:
        thr = self._threshold_override if self._threshold_override is not None else s.threshold
        self._decider.configure(thr, s.patience, s.cooldown, s.self_voice)
        self._settings = s

    def _maybe_refresh(self, now: float) -> None:
        if self._fixed_settings is not None or now < self._next_refresh:
            return
        self._next_refresh = now + self.SETTINGS_REFRESH_S
        try:
            s = load_settings()
        except Exception:
            return
        old_key = self._settings.model_key()
        self._apply_settings(s)
        if s.model_key() != old_key:
            try:
                model, label, notes = build_model(s, self._logger)
                self._model, self._model_key, self._label = model, s.model_key(), label
                self._decider.reset()
                self._logger(f"Wake word: now listening for '{label}'"
                             + (f" ({', '.join(notes)})" if notes else "") + ".")
            except Exception as e:
                self._logger(f"Wake word: could not switch model — {e}; keeping the current one.")

    def start(self) -> bool:
        """Load the model and spawn the inference thread. Returns True on success.
        Safe to call again — a no-op if already running. Never raises."""
        if self._running:
            return True
        try:
            if self._fixed_settings is None:
                self._apply_settings(load_settings())
            try:
                self._model, self._label, notes = build_model(self._settings, self._logger)
            except Exception as e:
                if self._settings.model == WAKE_MODEL:
                    raise
                # A broken custom model must not cost the user their wake word.
                self._logger(f"Wake word: custom model '{self._settings.model}' failed ({e}) "
                             f"— using 'Hey Jarvis'.")
                self._notify("Your custom wake model didn't load — listening for 'Hey Jarvis' instead.")
                fallback = WakeSettings(**{**self._settings.__dict__, "model": WAKE_MODEL})
                self._model, self._label, notes = build_model(fallback, self._logger)
            self._model_key = self._settings.model_key()
        except Exception as e:
            self._logger(f"Wake word: could not load model — {e}")
            self._notify("Wake word unavailable — use the WAKE NOW button.")
            self._model = None
            return False
        self._running = True
        self._ready = True
        self._next_refresh = time.monotonic() + self.SETTINGS_REFRESH_S
        self._thread = threading.Thread(target=self._loop, daemon=True, name="WakeWordThread")
        self._thread.start()
        s = self._settings
        self._logger(f"Wake word: listening for '{self._label}' — {s.sensitivity}, "
                     f"threshold {self._decider.threshold:.2f} × {s.patience} frame(s)"
                     + (f", {', '.join(notes)}" if notes else "") + ".")
        return True

    def stop(self) -> None:
        self._running = False
        # unblock the thread if it's waiting on the queue
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        self._model = None
        self._ready = False

    @property
    def ready(self) -> bool:
        return self._ready

    def reset(self) -> None:
        """Forget what was heard so far — call it when the assistant goes to sleep.
        Done on the detector's own thread, which is the only one that touches
        the model."""
        self._reset_pending = True

    def _reset_model(self) -> None:
        # The model keeps its recent audio features and scores. Left alone, one
        # "Hey Jarvis" fired a dozen times in a row (measured: 12), and audio
        # from before the assistant woke was still in there when it went back
        # to sleep — so it could wake again on words said minutes earlier.
        try:
            self._model.reset()
        except Exception:
            pass
        self._decider.reset()
        self._recent.clear()
        self._recent_samples = 0

    def feed(self, frame_int16) -> None:
        """Called from the mic callback (real-time thread). Must stay cheap and
        never block — the frame is copied and dropped if the queue is backed up."""
        if not self._running:
            return
        try:
            # frame_int16 is a numpy int16 array (possibly 2-D mono) — flatten to 1-D
            data = frame_int16[:, 0].copy() if getattr(frame_int16, "ndim", 1) > 1 else frame_int16.copy()
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def _remember(self, frame) -> None:
        self._recent.append(frame)
        self._recent_samples += len(frame)
        while self._recent_samples > self._recent_max and self._recent:
            self._recent_samples -= len(self._recent.popleft())

    def _score(self, scores) -> float:
        # One wake model is loaded, so its score is the max; the "jarvis" key
        # match of old is kept for a model file carrying several classes.
        if not isinstance(scores, dict) or not scores:
            return 0.0
        named = [float(v) for k, v in scores.items() if "jarvis" in str(k).lower()]
        return max(named) if named else max(float(v) for v in scores.values())

    def _verify(self) -> Optional[bool]:
        """Strict mode's second check. True/None = go ahead, False = reject."""
        fn = _verifier
        st = self._settings
        if fn is None or not st.verify or (st.sensitivity != "strict" and not st.verify_always):
            return None
        try:
            import numpy as np
            if not self._recent:
                return None
            audio = np.concatenate(list(self._recent))[-int(SAMPLE_RATE * VERIFY_SECONDS):]
            res = fn(audio, SAMPLE_RATE)
            return None if res is None else bool(res)
        except Exception as e:
            self._logger(f"Wake word: second check failed ({e}) — accepting the wake.")
            return None

    def process_score(self, score: float, now: Optional[float] = None) -> bool:
        """Feed one frame's score through the decision, telemetry and (strict)
        verification. Returns True when it woke. Split out of the loop so tests
        can drive it with made-up scores."""
        now = now if now is not None else time.monotonic()
        speaking = assistant_speaking(now)
        ev = self._decider.update(score, now, speaking=speaking)
        if ev is None:
            return False
        kind, peak = ev
        if kind == "fire":
            ok = self._verify()
            if ok is False:
                self._record("rejected", peak)
                self._logger(f"Wake word: score {peak:.2f} but the second check didn't hear 'Jarvis'.")
                return False
            self._record("fire", peak)
            # drain any backlog and clear the model, so one utterance is one wake
            self._drain()
            self._reset_model()
            try:
                self._on_detect()
            except Exception as e:
                self._logger(f"Wake word: on_detect error — {e}")
            return True
        self._record(kind, peak)
        return False

    def _record(self, kind: str, peak: float) -> None:
        if not self._settings.telemetry:
            return
        try:
            self._telemetry.record(kind, peak, self._decider.threshold, source=self.source,
                                   model=self._settings.model)
        except Exception:
            pass

    def _loop(self) -> None:
        import numpy as np
        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                if self._reset_pending:
                    self._reset_pending = False
                    self._reset_model()
                now = time.monotonic()
                self._maybe_refresh(now)
                arr = np.asarray(frame, dtype=np.int16)
                self._remember(arr)
                scores = self._model.predict(arr)
                self.process_score(self._score(scores), now)
            except Exception as e:
                self._logger(f"Wake word: inference error — {e}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass
