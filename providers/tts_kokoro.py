"""
Kokoro — the most natural voice that runs on this computer, and the closest
thing to JARVIS that costs nothing.

WHY ANOTHER LOCAL VOICE WHEN PIPER IS ALREADY HERE
    Piper is fast and speaks fifty languages, and it sounds like what it is: a
    small model reading text. Kokoro-82M is the model that changed what people
    expect from a free local voice — the intonation follows the sentence instead
    of reading each word at the same level, and its British male voices
    (bm_george, bm_fable, bm_lewis, bm_daniel) are the nearest a free model gets
    to a butler-ish film AI. For an assistant whose whole personality is "the
    calm voice in the room", that difference is the feature.

    It covers fewer languages than Piper (English US/UK, Spanish, French, Hindi,
    Italian, Portuguese, Japanese, Chinese), so Piper stays the choice for
    anybody who talks to the assistant in Turkish or Russian.

WHY THE ONNX BUILD AND NOT THE `kokoro` PACKAGE
    core/tts.py — the old, now unused, voice module — drove the official
    `kokoro` package. That route pulls in PyTorch and transformers: about two
    gigabytes of install, a version-mismatch dance with transformers that the
    old file had to auto-upgrade its way out of, and a CPU path that was slow
    enough for it to beg for CUDA.

    `kokoro-onnx` runs the same model on ONNX Runtime, which the app's other
    local voice (Piper) already uses. The install is a few megabytes of Python
    plus onnxruntime; the model is one file downloaded on first use. On a CPU it
    synthesises several times faster than real time, so — as with Piper — the
    voice is never what anybody is waiting for.

THE MODEL FILES
    Two files, fetched the first time they are needed (or the moment the voice
    is chosen in the panel, through `prepare()`), into the same folder Piper
    keeps its voices in:

        kokoro-v1.0.int8.onnx   114 MB   default — quantised, fastest on a CPU
        kokoro-v1.0.onnx        326 MB   full precision, marginally cleaner
        voices-v1.0.bin          28 MB   every voice's style vector, one file

    Into a ".part" file first and renamed into place only when the size matches
    what the server announced — the same lesson Piper learned the hard way: a
    download cut short and written straight to the final name is a broken model
    that every later check takes for an installed one.

LOW LATENCY
    * `warmup()` downloads, loads and runs one tiny synthesis at connect time.
      Building the ONNX session holds the GIL for a second or two; paying that
      before anybody speaks is the whole point.
    * `speak()` synthesises one sentence at a time (the pipeline engine already
      hands it one sentence at a time), and starts synthesising the NEXT
      sentence while the current one is being played out, so a multi-sentence
      answer has no gap between sentences on a slow CPU.
"""
from __future__ import annotations

import asyncio
import os
import threading
import time
from importlib.util import find_spec
from pathlib import Path
from typing import AsyncIterator, Optional

from . import audio
from .base import DEFAULT_CAPS, Field

_RELEASE = ("https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
            "model-files-v1.1/")

# model setting -> (file name, approximate size in MB for the progress message)
MODELS: dict[str, tuple[str, int]] = {
    "int8": ("kokoro-v1.0.int8.onnx", 114),
    "full": ("kokoro-v1.0.onnx", 326),
}
_VOICES_FILE = ("voices-v1.0.bin", 28)

DEFAULT_VOICE = "bm_george"

# Every voice in voices-v1.0.bin, so the panel can offer a list before anything
# is downloaded. British male first — that is who this assistant is.
# (Grades from the model's own VOICES.md are why bm_george is the default: it is
# the best-rated British male.)
VOICES: tuple[tuple[str, str], ...] = (
    ("bm_george", "George — British male, measured (default)"),
    ("bm_fable", "Fable — British male, warm"),
    ("bm_lewis", "Lewis — British male, deep"),
    ("bm_daniel", "Daniel — British male, crisp"),
    ("bf_emma", "Emma — British female"),
    ("bf_isabella", "Isabella — British female"),
    ("bf_alice", "Alice — British female"),
    ("bf_lily", "Lily — British female"),
    ("am_michael", "Michael — American male"),
    ("am_fenrir", "Fenrir — American male"),
    ("am_puck", "Puck — American male"),
    ("am_onyx", "Onyx — American male, deep"),
    ("am_adam", "Adam — American male"),
    ("am_echo", "Echo — American male"),
    ("am_eric", "Eric — American male"),
    ("am_liam", "Liam — American male"),
    ("am_santa", "Santa — American male"),
    ("af_heart", "Heart — American female (the model's best)"),
    ("af_bella", "Bella — American female"),
    ("af_nicole", "Nicole — American female, whispery"),
    ("af_aoede", "Aoede — American female"),
    ("af_kore", "Kore — American female"),
    ("af_sarah", "Sarah — American female"),
    ("af_nova", "Nova — American female"),
    ("af_sky", "Sky — American female"),
    ("af_alloy", "Alloy — American female"),
    ("af_jessica", "Jessica — American female"),
    ("af_river", "River — American female"),
    ("em_alex", "Alex — Spanish male"),
    ("em_santa", "Santa — Spanish male"),
    ("ef_dora", "Dora — Spanish female"),
    ("ff_siwis", "Siwis — French female"),
    ("hm_omega", "Omega — Hindi male"),
    ("hm_psi", "Psi — Hindi male"),
    ("hf_alpha", "Alpha — Hindi female"),
    ("hf_beta", "Beta — Hindi female"),
    ("im_nicola", "Nicola — Italian male"),
    ("if_sara", "Sara — Italian female"),
    ("pm_alex", "Alex — Portuguese (BR) male"),
    ("pm_santa", "Santa — Portuguese (BR) male"),
    ("pf_dora", "Dora — Portuguese (BR) female"),
    ("jm_kumo", "Kumo — Japanese male"),
    ("jf_alpha", "Alpha — Japanese female"),
    ("jf_gongitsune", "Gongitsune — Japanese female"),
    ("jf_nezumi", "Nezumi — Japanese female"),
    ("jf_tebukuro", "Tebukuro — Japanese female"),
    ("zm_yunjian", "Yunjian — Mandarin male"),
    ("zm_yunxi", "Yunxi — Mandarin male"),
    ("zm_yunxia", "Yunxia — Mandarin male"),
    ("zm_yunyang", "Yunyang — Mandarin male"),
    ("zf_xiaobei", "Xiaobei — Mandarin female"),
    ("zf_xiaoni", "Xiaoni — Mandarin female"),
    ("zf_xiaoxiao", "Xiaoxiao — Mandarin female"),
    ("zf_xiaoyi", "Xiaoyi — Mandarin female"),
)

# The first letter of a voice name is its language, and the language decides
# how the text is turned into phonemes. A British voice fed American phonemes
# says "tomayto" in a British accent — so the phoneme language follows the
# voice, not a setting.
_PHONEME_LANG = {
    "a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi",
    "i": "it", "p": "pt-br", "j": "ja", "z": "cmn",
}

# Whisper's language code -> the voice to switch to when the user speaks it.
# Male where there is one, to stay in character. English is absent on purpose:
# an English speaker gets the chosen voice, whichever English it is.
_FOLLOW = {
    "es": "em_alex", "fr": "ff_siwis", "hi": "hm_omega", "it": "im_nicola",
    "pt": "pm_alex", "ja": "jm_kumo", "zh": "zm_yunjian",
}


# ─────────────────────────────────────────────────────────────────────────────
#  Where the files live, and fetching them
# ─────────────────────────────────────────────────────────────────────────────
def _data_dir() -> Path:
    """providers/voices/kokoro beside Piper's voices, so removing providers/
    removes the model too; the per-user data folder when the app is installed
    somewhere read-only. Same reasoning as tts_piper._voice_dir."""
    here = Path(__file__).resolve().parent / "voices" / "kokoro"
    try:
        here.mkdir(parents=True, exist_ok=True)
        probe = here / ".writable"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return here
    except Exception:
        pass
    import platform

    system = platform.system()
    if system == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA")
                    or Path.home() / "AppData" / "Local")
    elif system == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME")
                    or Path.home() / ".local" / "share")
    fallback = root / "MarkAssistant" / "kokoro"
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return fallback


_dir: Optional[Path] = None


def data_dir() -> Path:
    """Resolved on first use, not at import: importing this module to list it
    in the panel must not create folders."""
    global _dir
    if _dir is None:
        _dir = _data_dir()
    return _dir


def _model_key(name) -> str:
    s = str(name or "").strip().lower()
    return s if s in MODELS else "int8"


def files_for(model: str) -> tuple[Path, Path]:
    d = data_dir()
    return d / MODELS[_model_key(model)][0], d / _VOICES_FILE[0]


def is_downloaded(model: str = "int8") -> bool:
    return all(p.exists() and p.stat().st_size > 0 for p in files_for(model))


def _fetch(name: str, size_mb: int, report=None) -> Path:
    """One file from the release, streamed to disk with progress. Blocking."""
    target = data_dir() / name
    if target.exists() and target.stat().st_size > 0:
        return target
    import httpx

    part = target.with_suffix(target.suffix + ".part")
    url = _RELEASE + name
    t0 = time.monotonic()
    if report:
        report(None, f"downloading {name} (about {size_mb} MB, once)...")
    # follow_redirects: GitHub release assets 302 to a CDN, and httpx does not
    # follow redirects unless told — the download would "succeed" with an empty
    # body. trust_env so a system proxy is honoured.
    with httpx.Client(timeout=httpx.Timeout(30.0, read=60.0),
                      follow_redirects=True, trust_env=True) as cl:
        with cl.stream("GET", url) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            got = 0
            shown = -1
            with open(part, "wb") as f:
                for block in r.iter_bytes(1 << 20):
                    f.write(block)
                    got += len(block)
                    if report and total:
                        pct = int(got * 100 / total) // 10 * 10
                        if pct != shown:
                            shown = pct
                            report(None, f"downloading {name}: {pct}%")
    if total and part.stat().st_size != total:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"{name} download was cut short "
                           f"({got} of {total} bytes) - try again")
    os.replace(part, target)
    if report:
        report(None, f"{name} downloaded in {time.monotonic() - t0:.1f}s")
    return target


def download(model: str = "int8", report=None) -> tuple[Path, Path]:
    """Both files the chosen model needs. Blocking — callers run it off the
    interface thread and off the event loop."""
    key = _model_key(model)
    m = _fetch(*MODELS[key], report=report)
    v = _fetch(*_VOICES_FILE, report=report)
    return m, v


_engines: dict = {}             # model path -> loaded kokoro_onnx.Kokoro
_engine_lock = threading.Lock()


def _load(model: str, log=None):
    """The loaded model, shared by every instance — a provider is rebuilt when
    a setting changes, and reloading 100 MB of ONNX because the speed slider
    moved would be absurd."""
    m, v = files_for(model)
    key = str(m)
    with _engine_lock:
        if key in _engines:
            return _engines[key]
    if not is_downloaded(model):
        # Choosing the voice IS the request to use it (see tts_piper._load):
        # fetch rather than refuse. warmup() normally did this already.
        download(model, (lambda ok, msg: log(f"SYS: Kokoro - {msg}"))
                 if log else None)
    from kokoro_onnx import Kokoro

    eng = Kokoro(str(m), str(v))
    with _engine_lock:
        _engines[key] = eng
    return eng


# ─────────────────────────────────────────────────────────────────────────────
#  The provider
# ─────────────────────────────────────────────────────────────────────────────
class KokoroTTS:
    def __init__(self, cfg: dict):
        # A blend, when one is written, overrides the dropdown: the dropdown
        # cannot hold free text, and a blend is by definition not in it.
        self.voice = (str(cfg.get("blend") or "").strip()
                      or str(cfg.get("voice") or "").strip() or DEFAULT_VOICE)
        self.model = _model_key(cfg.get("quality"))
        self.speed = max(0.5, min(2.0, _num(cfg.get("speed"), 1.0)))
        self.follow = str(cfg.get("follow_language", "1")) not in (
            "", "0", "False", "false")
        self.fx = str(cfg.get("voice_fx") or "off")
        self.caps = dict(DEFAULT_CAPS)
        self.caps["audio_out"] = True
        self.last_voice = ""
        self._log = cfg.get("log") or (lambda m: None)

    # -- choosing -----------------------------------------------------------
    def _pick(self, language: str) -> str:
        if not (self.follow and language):
            return self.voice
        code = language.split("-")[0].split("_")[0].lower()
        if code == "en":
            return self.voice
        other = _FOLLOW.get(code)
        if other and _lang_of(self.voice) != _lang_of(other):
            return other
        return self.voice

    def _style(self, eng, voice: str):
        """A voice name, or a blend: "bm_george+bm_fable" mixes them equally,
        "bm_george:0.7+bm_lewis:0.3" by weight. Kokoro's voices are style
        vectors, so a weighted average of two is a new voice between them —
        a cheap way to find a JARVIS that is not quite any stock voice."""
        if "+" not in voice and ":" not in voice:
            return voice
        import numpy as np

        parts = []
        for item in voice.split("+"):
            name, _, w = item.strip().partition(":")
            parts.append((name.strip(), _num(w, 1.0) if w else 1.0))
        total = sum(w for _, w in parts) or 1.0
        return sum(eng.get_voice_style(n) * (w / total) for n, w in parts
                   ).astype(np.float32)

    def _synth(self, eng, voice: str, sentence: str) -> bytes:
        samples, rate = eng.create(sentence, voice=self._style(eng, voice),
                                   speed=self.speed, lang=_lang_of(voice))
        pcm = audio.to_pcm16(samples)
        pcm = audio.resample(pcm, int(rate), audio.SPEAKER_RATE)
        if self.fx and self.fx != "off":
            from . import voice_fx
            pcm = voice_fx.apply(pcm, audio.SPEAKER_RATE, self.fx)
        return pcm

    # -- lifecycle ----------------------------------------------------------
    async def warmup(self, log=None) -> None:
        """Download, load and run once before anybody speaks — see the module
        docstring. Never raises: a voice that is not ready yet is logged, and
        speak() will try again."""
        if log:
            self._log = log
        try:
            t0 = time.monotonic()
            eng = await asyncio.to_thread(_load, self.model, self._log)
            await asyncio.to_thread(self._synth, eng, self.voice, "Ready.")
            self._log(f"SYS: voice ready in {time.monotonic() - t0:.1f}s "
                      f"(Kokoro {self.voice}, {self.model})")
        except Exception as e:
            self._log(f"SYS: voice not ready - {type(e).__name__}: {str(e)[:100]}")

    # -- the contract -------------------------------------------------------
    async def speak(self, text: str, voice: str = "",
                    language: str = "") -> AsyncIterator[bytes]:
        """24 kHz mono PCM, a sentence at a time, the next sentence synthesised
        while the current one plays."""
        chosen = voice or self._pick(language)
        sentences = _split(text)
        if not sentences:
            return
        eng = await asyncio.to_thread(_load, self.model, self._log)
        self.last_voice = chosen

        nxt = asyncio.ensure_future(
            asyncio.to_thread(self._synth, eng, chosen, sentences[0]))
        try:
            for i in range(len(sentences)):
                pcm = await nxt
                if i + 1 < len(sentences):
                    nxt = asyncio.ensure_future(asyncio.to_thread(
                        self._synth, eng, chosen, sentences[i + 1]))
                for piece in audio.chunk(pcm):
                    yield piece
        finally:
            # Interrupted mid-answer: the sentence being made ahead is not
            # wanted. The thread finishes on its own; nobody waits for it.
            if not nxt.done():
                nxt.cancel()

    def voices(self) -> list[tuple[str, str]]:
        return list(VOICES)

    def probe(self) -> tuple[bool, str]:
        if not available():
            return False, "Kokoro is not installed - press INSTALL kokoro-onnx."
        try:
            fetched = not is_downloaded(self.model)
            t0 = time.monotonic()
            eng = _load(self.model)
            loaded = time.monotonic() - t0
            t1 = time.monotonic()
            pcm = self._synth(eng, self.voice, "Good evening. All systems are online.")
            took = time.monotonic() - t1
        except Exception as e:
            return False, f"{type(e).__name__}: {str(e)[:120]}"
        secs = audio.duration_s(pcm, audio.SPEAKER_RATE)
        if secs <= 0:
            return False, "Kokoro produced no audio."
        return True, (f"{self.voice}: {secs:.1f}s of speech in {took:.2f}s "
                      f"({secs / max(took, 1e-3):.0f}x real time)"
                      f"{', downloaded and' if fetched else ''} loaded in "
                      f"{loaded:.1f}s")


def _lang_of(voice: str) -> str:
    first = (voice or DEFAULT_VOICE).split("+")[0].strip()[:1].lower()
    return _PHONEME_LANG.get(first, "en-us")


def _num(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _split(text: str, max_chars: int = 300) -> list[str]:
    from .tts_system import _split as _shared
    return _shared(text, max_chars)


# ─────────────────────────────────────────────────────────────────────────────
#  Panel hooks
# ─────────────────────────────────────────────────────────────────────────────
def prepare(values: dict, report=None) -> None:
    """Fetch the model the moment Kokoro is chosen, on the panel's background
    thread — so SAVE never produces an assistant with no voice."""
    if not available():
        if report:
            report(False, "kokoro-onnx is not installed - press INSTALL first.")
        return
    model = _model_key((values or {}).get("quality"))
    if is_downloaded(model):
        if report:
            report(True, "Kokoro is ready.")
        return
    try:
        t0 = time.monotonic()
        download(model, report)
        if report:
            report(True, f"Kokoro downloaded in {time.monotonic() - t0:.0f}s.")
    except Exception as e:
        if report:
            report(False, f"{type(e).__name__}: {str(e)[:120]}")


def choices_for(field_key: str) -> tuple:
    if field_key == "voice":
        return tuple(v for v, _ in VOICES)
    return ()


def _make(cfg: dict) -> KokoroTTS:
    return KokoroTTS(cfg)


PROVIDER = {
    "id": "kokoro",
    "kind": "tts",
    "label": "Kokoro",
    "hint": "The most natural free voice on this computer — British JARVIS voices",
    "requires": ("kokoro_onnx",),
    "install": "kokoro-onnx",
    "catalog": (
        {"id": "kokoro", "label": "Kokoro (on this computer)",
         "note": "free - private - most natural - ~140 MB once",
         "local": True, "values": {}},
    ),
    "needs": (
        Field("voice", "Voice", kind="choice",
              choices=tuple(v for v, _ in VOICES), default=DEFAULT_VOICE,
              hint="bm_ voices are British male"),
        Field("speed", "Speed", kind="number", default=1.0, required=False,
              hint="1.0 is normal; 0.9 sounds more deliberate"),
        Field("voice_fx", "Voice finish", kind="choice",
              choices=("off", "subtle", "strong"), default="off",
              required=False,
              hint="A touch of presence and room - the film-assistant sound"),
        Field("follow_language", "Follow the language you speak", kind="bool",
              default="1", required=False, advanced=True,
              hint="Switches to a Spanish, French, Hindi... voice when you "
                   "speak one"),
        Field("blend", "Blend voices", required=False, advanced=True,
              hint="e.g. bm_george:0.7+bm_lewis:0.3 - overrides Voice"),
        # "quality", not "model": the panel makes any field called "model"
        # free-text, because for a language model it is.
        Field("quality", "Model size", kind="choice", choices=tuple(MODELS),
              default="int8", required=False, advanced=True,
              hint="int8 is 114 MB and fastest; full is 326 MB"),
    ),
    "caps": {"audio_out": True},
    "factory": _make,
}


def available() -> bool:
    return find_spec("kokoro_onnx") is not None
