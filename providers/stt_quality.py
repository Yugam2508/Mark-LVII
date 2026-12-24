"""
Making Whisper hear THIS user better: vocabulary, junk filtering, model choice
and a light clean-up of the audio.

Pure helpers with no state and no heavy imports, so `stt_whisper` can use them
and the tests can check them without a model. numpy is the only thing imported,
and only inside the function that needs it.

WHY A VOCABULARY AT ALL
    Whisper has never heard of the user's name, their friends, or half the apps
    on their computer, and it spells what it does not know as the nearest common
    English word: "Yugam" becomes "You got him", "Jarvis" becomes "Jervis",
    "WhatsApp" becomes "what's up". The cheap cure is `initial_prompt`: text
    Whisper treats as what came just before, so it reaches for those spellings.
    It costs nothing measurable — the prompt is a few dozen tokens fed to the
    decoder once — and it is the documented way to do this.

    The prompt is a bare list of names, not an English sentence. A sentence
    nudges the decoder toward English, which for somebody who also speaks Hindi
    or Tamil is exactly the wrong nudge; a list of proper nouns has no grammar
    to copy.

WHY A JUNK FILTER
    Whisper was trained on subtitled video, so on silence, breath or fan noise
    it writes what subtitles say when nothing is being said: "Thank you for
    watching", "Subtitles by the Amara.org community", a lone "you". In a voice
    assistant each of those is a turn the user never took, answered out loud.
    The model reports how unsure it was (`no_speech_prob`, `avg_logprob`,
    `compression_ratio`) on every segment; those numbers plus a list of the
    phrases it is known to invent catch almost all of it.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterable, Optional

# ─────────────────────────────────────────────────────────────────────────────
#  Accuracy against latency
# ─────────────────────────────────────────────────────────────────────────────
# What each setting passes to `WhisperModel.transcribe`.
#
# The ENCODER dominates the cost of a short command — faster-whisper always
# encodes a padded 30 s window, whatever was said — and beam size multiplies
# only the DECODER, which for a ten-word command is a few dozen steps. So a
# moderate beam buys accuracy on accented speech and unusual names for a small
# share of the total. The temperature ladder costs nothing unless the greedy
# answer fails Whisper's own checks (too repetitive, too unlikely), and then it
# is what rescues the turn instead of returning the failure.
#
# These are reasoned from that structure, not measured on the user's PC; the
# `fast` row is exactly what this provider did before the setting existed.
ACCURACY = {
    "fast": {"beam_size": 1, "best_of": 1,
             "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)},
    "balanced": {"beam_size": 3, "best_of": 3,
                 "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)},
    "accurate": {"beam_size": 5, "best_of": 5, "patience": 1.5,
                 "temperature": (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)},
}
DEFAULT_ACCURACY = "balanced"


def decode_options(level: str) -> dict:
    return dict(ACCURACY.get((level or "").strip().lower(),
                             ACCURACY[DEFAULT_ACCURACY]))


# ─────────────────────────────────────────────────────────────────────────────
#  Vocabulary -> initial_prompt
# ─────────────────────────────────────────────────────────────────────────────
# Names Whisper reliably mangles and this assistant hears every day. Kept short:
# every word here competes for the same ~200-token prompt as the user's own
# names, and those matter more.
APP_NAMES = (
    "WhatsApp", "Spotify", "YouTube", "Chrome", "Discord", "Notion", "Gmail",
    "Telegram", "Instagram", "VS Code", "Claude Code", "Tailscale", "Steam",
    "Netflix", "Bluetooth", "Wi-Fi",
)

# Whisper's prompt window is 224 tokens and it keeps the LAST half of it for
# context; roughly four characters to a token, kept well inside that.
_PROMPT_MAX_CHARS = 400


def _clean_word(w: str) -> str:
    w = re.sub(r"\s+", " ", str(w or "")).strip(" ,;\n\t")
    return w if 1 < len(w) <= 40 else ""


def contact_names(base_dir: Optional[Path] = None, limit: int = 30) -> list[str]:
    """Names the user has already messaged, from the file the WhatsApp plugin
    keeps. Read as JSON rather than by importing the plugin, which would pull in
    the phone and confirmation machinery to read a dictionary. Missing or
    unreadable is an empty list — this is a nicety, never a reason to fail."""
    base = base_dir or Path(__file__).resolve().parent.parent
    try:
        data = json.loads((base / "config" / "whatsapp_contacts.json")
                          .read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    # Stored lower-case; Title Case is how a transcript should spell a name.
    out = [_clean_word(str(k).title()) for k in list(data)[:limit]]
    return [w for w in out if w]


def user_vocabulary(extra: str = "") -> list[str]:
    """The user's name, the assistant's name, contacts and anything typed into
    the provider's Vocabulary field, in that order of importance."""
    words: list[str] = []
    try:
        from memory.config_manager import get_assistant_name, get_user_name
        words += [get_assistant_name() or "JARVIS", get_user_name()]
    except Exception:
        words.append("JARVIS")
    words += re.split(r"[,;\n]", extra or "")
    try:
        from core import names
        words += [w["word"] for w in names.words()]
    except Exception:
        pass
    words += contact_names()
    return words


def build_prompt(words: Iterable[str], apps: Iterable[str] = APP_NAMES,
                 max_chars: int = _PROMPT_MAX_CHARS) -> str:
    """A comma-separated list for `initial_prompt`, most important first,
    without duplicates, cut to fit. Empty if there is nothing to say."""
    seen: set[str] = set()
    out: list[str] = []
    size = 0
    for w in list(words) + list(apps):
        w = _clean_word(w)
        if not w or w.lower() in seen:
            continue
        if size + len(w) + 2 > max_chars:
            break
        seen.add(w.lower())
        out.append(w)
        size += len(w) + 2
    return ", ".join(out) + ("." if out else "")


# ─────────────────────────────────────────────────────────────────────────────
#  Junk filter
# ─────────────────────────────────────────────────────────────────────────────
# Phrases Whisper writes over silence and noise, collected from its issue
# tracker and from this app's own logs. Matched against the WHOLE segment after
# normalising, so "thank you for watching" in the middle of a real sentence is
# left alone.
_ALWAYS_JUNK = (
    "thanks for watching", "thank you for watching",
    "thank you so much for watching", "thank you very much for watching",
    "please subscribe", "like and subscribe", "dont forget to subscribe",
    "subscribe to my channel", "see you in the next video",
    "see you next time", "subtitles by the amara.org community",
    "subtitles by", "subtitles made by", "transcribed by", "translated by",
    "transcription by castingwords", "amara.org",
    "字幕由amara.org社区提供", "ご視聴ありがとうございました",
    "시청해주셔서 감사합니다", "продолжение следует",
    "sous-titres réalisés par la communauté damara.org",
    "untertitel der amara.org-community", "untertitelung des zdf",
    "copyright", "music", "applause", "laughter", "silence", "inaudible",
)
# Real things to say to an assistant, and ALSO Whisper's favourite inventions.
# Dropped only when the segment's own numbers say it was unsure.
_SUSPECT = ("thank you", "thanks", "you", "bye", "bye bye", "okay", "ok",
            "so", "uh", "um", "hmm", "oh", "ah", "the end", "i", "yeah")

_JUNK_SUBSTRINGS = ("amara.org", "subtitles by", "thanks for watching",
                    "thank you for watching", "please subscribe")


def _norm(text: str) -> str:
    t = (text or "").lower().strip()
    t = re.sub(r"[\[\]\(\)♪♫*#…\"“”'’`~_]", "", t)
    t = re.sub(r"[\s.,!?;:¡¿。，！？-]+", " ", t)
    return t.strip()


def collapse_repeats(text: str, max_repeats: int = 2) -> str:
    """Cut a looping transcript ("I I I I I", "go to go to go to go to") down to
    at most `max_repeats` copies. Whisper's decoder falls into these loops on
    noise; a person repeats a word twice for emphasis, never five times."""
    words = (text or "").split()
    if len(words) < 4:
        return text
    for n in range(1, 5):          # n-gram length
        i = 0
        out: list[str] = []
        while i < len(words):
            gram = [w.lower().strip(".,!?") for w in words[i:i + n]]
            j = i + n
            reps = 1
            while (j + n <= len(words)
                   and [w.lower().strip(".,!?") for w in words[j:j + n]] == gram):
                reps += 1
                j += n
            if reps > max_repeats and len(gram) == n:
                out.extend(words[i:i + n * max_repeats])
                i = j
            else:
                out.append(words[i])
                i += 1
        words = out
    return " ".join(words)


def segment_is_junk(text: str, avg_logprob: float = 0.0,
                    no_speech_prob: float = 0.0,
                    compression_ratio: float = 1.0) -> bool:
    """One segment: is this the model talking to itself?

    Thresholds follow Whisper's own (no_speech 0.6 with logprob -1.0, which is
    how the reference implementation decides a window was silent), loosened on
    the logprob side alone: accented English legitimately scores lower than the
    American English the model was mostly trained on, and dropping a real
    sentence for sounding Singaporean would be the worse failure.
    """
    n = _norm(text)
    if not n:
        return True
    if no_speech_prob > 0.6 and avg_logprob < -0.8:
        return True
    if avg_logprob < -1.6:
        return True
    if compression_ratio > 2.6:
        return True
    if n in _ALWAYS_JUNK or any(s in n for s in _JUNK_SUBSTRINGS):
        return True
    if n in _SUSPECT and (no_speech_prob > 0.3 or avg_logprob < -0.7):
        return True
    return False


def echoes_prompt(text: str, prompt: str) -> bool:
    """A transcript that is nothing but words from the prompt list.

    The known price of `initial_prompt`: on silence the decoder sometimes just
    continues the list it was given — "Spotify, YouTube, Chrome." Three or more
    words, every one of them from the prompt, and nothing else, is that. One
    word ("Jarvis") is a real thing to say and is kept.
    """
    if not prompt:
        return False
    vocab = {_norm(w) for w in prompt.split(",") if _norm(w)}
    parts = [p for p in re.split(r"[,.;]\s*", text or "") if p.strip()]
    if len(parts) < 3:
        return False
    return all(_norm(p) in vocab for p in parts)


def clean_transcript(segments, prompt: str = "") -> str:
    """Join the segments worth keeping. Takes faster-whisper Segment objects or
    anything with the same attributes; returns "" when nothing real was said —
    and an empty result means no turn, never an empty one."""
    kept: list[str] = []
    for s in segments:
        text = str(getattr(s, "text", "") or "").strip()
        if segment_is_junk(text,
                           float(getattr(s, "avg_logprob", 0.0) or 0.0),
                           float(getattr(s, "no_speech_prob", 0.0) or 0.0),
                           float(getattr(s, "compression_ratio", 1.0) or 1.0)):
            if text:
                print(f"[STT] dropped as noise: {text[:60]!r}")
            continue
        kept.append(text)
    out = collapse_repeats(" ".join(kept).strip())
    if echoes_prompt(out, prompt):
        print(f"[STT] dropped prompt echo: {out[:60]!r}")
        return ""
    # Only punctuation or a music note is not something said.
    return out if _norm(out) else ""


# ─────────────────────────────────────────────────────────────────────────────
#  Which model for this computer
# ─────────────────────────────────────────────────────────────────────────────
def recommend_model(cores: Optional[int] = None, ram_gb: Optional[float] = None,
                    cuda: Optional[bool] = None) -> tuple[str, str]:
    """(model, reason) for the hardware — detected when not given.

    The ladder, all multilingual (the `.en` and distil models are English-only,
    and this user speaks more than English):
      * an NVIDIA GPU: large-v3-turbo — near large-v3 accuracy, a fraction of
        its decoding cost, and comfortably real-time on any recent card;
      * 8+ cores and 8+ GB: small — the first size that handles accented
        English and names well, at about twice base's wait;
      * 4+ cores: base — the long-standing default;
      * less: tiny, because a slow answer is worse than a slightly wrong one.
    """
    if cores is None:
        cores = os.cpu_count() or 2
    if ram_gb is None:
        try:
            import psutil
            ram_gb = psutil.virtual_memory().total / 2 ** 30
        except Exception:
            ram_gb = 8.0
    if cuda is None:
        cuda = _has_cuda()
    if cuda:
        return "large-v3-turbo", "NVIDIA GPU found"
    if cores >= 8 and ram_gb >= 8:
        return "small", f"{cores} CPU threads, {ram_gb:.0f} GB"
    if cores >= 4 and ram_gb >= 4:
        return "base", f"{cores} CPU threads"
    return "tiny", f"only {cores} CPU threads"


_cuda_cache: Optional[bool] = None


def _has_cuda() -> bool:
    global _cuda_cache
    if _cuda_cache is None:
        try:
            import ctranslate2
            _cuda_cache = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            _cuda_cache = False
    return _cuda_cache


# ─────────────────────────────────────────────────────────────────────────────
#  Audio clean-up before recognition (opt-in)
# ─────────────────────────────────────────────────────────────────────────────
def preprocess(samples, rate: int = 16_000, cutoff_hz: float = 80.0,
               target_peak: float = 0.5, max_gain: float = 8.0):
    """High-pass and normalise float32 samples. numpy only.

    The high-pass removes mains hum, desk thumps and the DC offset cheap headset
    and phone-as-microphone links add — energy below 80 Hz carries no speech
    but does raise the noise floor every threshold is measured from. Done in the
    frequency domain with a short ramp instead of a hard edge, so it rings less
    than a brick wall and needs no scipy.

    The gain lifts a quiet, distant voice to a consistent level, capped so a
    near-silent recording is not turned into amplified hiss.

    Opt-in: Whisper normalises its own log-mel input, so on a clean close
    microphone this changes little; it is for the hum and the far-away voice.
    """
    import numpy as np

    x = np.asarray(samples, dtype=np.float32)
    if x.size < 64:
        return x
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(x.size, 1.0 / rate)
    ramp = np.clip((freqs - cutoff_hz * 0.5) / (cutoff_hz * 0.5), 0.0, 1.0)
    y = np.fft.irfft(spec * ramp, n=x.size).astype(np.float32)
    peak = float(np.max(np.abs(y))) if y.size else 0.0
    if peak > 1e-6:
        y *= min(max_gain, target_peak / peak) if peak < target_peak else 1.0
    return np.clip(y, -1.0, 1.0).astype(np.float32)
