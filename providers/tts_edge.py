"""
Microsoft Edge's neural voices, for free — no key, no account, no download.

WHY THIS IS HERE NEXT TO KOKORO
    Kokoro is the most natural voice that runs on this computer, and it costs a
    150 MB download and a CPU. Edge's online voices are the other end of the same
    trade: nothing to install but a small Python package, nothing to download,
    first sentence in a few hundred milliseconds even on a weak laptop, and a
    quality that is still ahead of every free local model — en-GB-RyanNeural is
    the closest thing to a calm British butler that needs no setup at all.

    The price is that every sentence goes to Microsoft's servers. That is why it
    is a choice in the panel rather than the default, and why the hint says so.
    (ElevenLabs is the same bargain with a key and a bill.)

HOW IT WORKS
    `edge-tts` speaks the protocol the Edge browser's "read aloud" uses. It
    answers MP3 at 24 kHz mono — 24 kHz being, by luck, exactly the rate the
    speaker is open at — and the only real work here is turning that MP3 into
    PCM WITHOUT making the user install ffmpeg. `miniaudio` does that: one small
    wheel with the decoder compiled in, on Windows, macOS and Linux. If it is
    missing, `av` (PyAV) and then an ffmpeg already on PATH are tried; if none
    exists the voice says so plainly instead of playing static.

LATENCY
    One MP3 cannot be decoded reliably from a half-received stream (frames split
    across chunks), so decoding is per sentence — the pipeline engine already
    hands this a sentence at a time. While sentence N plays, sentence N+1 is
    already being fetched, so only the FIRST sentence of an answer ever waits for
    the network.

IT IS ONLINE, SO IT CAN FAIL
    Offline, or when Microsoft's endpoint changes (it has, twice — edge-tts is
    updated each time, so `pip install -U edge-tts` is the first thing to try),
    speak() raises with a message the engine shows the user. Nothing here
    retries forever: edge-tts already retries once by itself.
"""
from __future__ import annotations

import asyncio
import shutil
import threading
import time
from importlib.util import find_spec
from typing import AsyncIterator

from . import audio
from .base import DEFAULT_CAPS, Field

DEFAULT_VOICE = "en-GB-RyanNeural"

# A short curated list so the panel has something to show offline and before
# the live list (≈400 voices) has been fetched. British male first.
VOICES: tuple[tuple[str, str], ...] = (
    ("en-GB-RyanNeural", "Ryan — British male, calm (default)"),
    ("en-GB-ThomasNeural", "Thomas — British male"),
    ("en-AU-WilliamMultilingualNeural", "William — Australian male, multilingual"),
    ("en-US-AndrewMultilingualNeural", "Andrew — American male, multilingual"),
    ("en-US-BrianMultilingualNeural", "Brian — American male, multilingual"),
    ("en-US-GuyNeural", "Guy — American male"),
    ("en-US-ChristopherNeural", "Christopher — American male"),
    ("en-US-EricNeural", "Eric — American male"),
    ("en-IN-PrabhatNeural", "Prabhat — Indian male"),
    ("en-SG-WayneNeural", "Wayne — Singaporean male"),
    ("en-GB-SoniaNeural", "Sonia — British female"),
    ("en-GB-LibbyNeural", "Libby — British female"),
    ("en-US-AriaNeural", "Aria — American female"),
    ("en-US-JennyNeural", "Jenny — American female"),
    ("en-US-EmmaMultilingualNeural", "Emma — American female, multilingual"),
    ("en-SG-LunaNeural", "Luna — Singaporean female"),
    ("ta-SG-AnbuNeural", "Anbu — Tamil (Singapore) male"),
    ("ms-MY-OsmanNeural", "Osman — Malay male"),
    ("zh-CN-YunxiNeural", "Yunxi — Mandarin male"),
    ("hi-IN-MadhurNeural", "Madhur — Hindi male"),
    ("es-ES-AlvaroNeural", "Alvaro — Spanish male"),
    ("fr-FR-HenriNeural", "Henri — French male"),
    ("de-DE-ConradNeural", "Conrad — German male"),
    ("it-IT-DiegoNeural", "Diego — Italian male"),
    ("pt-BR-AntonioNeural", "Antonio — Portuguese (BR) male"),
    ("ja-JP-KeitaNeural", "Keita — Japanese male"),
    ("ko-KR-InJoonNeural", "InJoon — Korean male"),
    ("ru-RU-DmitryNeural", "Dmitry — Russian male"),
    ("tr-TR-AhmetNeural", "Ahmet — Turkish male"),
    ("ar-SA-HamedNeural", "Hamed — Arabic male"),
)

# Whisper's language code -> a male voice, to follow the user's language the way
# Piper and Kokoro do. English is absent: an English speaker keeps their voice.
_FOLLOW = {
    "es": "es-ES-AlvaroNeural", "fr": "fr-FR-HenriNeural",
    "de": "de-DE-ConradNeural", "it": "it-IT-DiegoNeural",
    "pt": "pt-BR-AntonioNeural", "ja": "ja-JP-KeitaNeural",
    "ko": "ko-KR-InJoonNeural", "zh": "zh-CN-YunxiNeural",
    "hi": "hi-IN-MadhurNeural", "ta": "ta-SG-AnbuNeural",
    "ms": "ms-MY-OsmanNeural", "ru": "ru-RU-DmitryNeural",
    "tr": "tr-TR-AhmetNeural", "ar": "ar-SA-HamedNeural",
}


# ─────────────────────────────────────────────────────────────────────────────
#  MP3 -> PCM without asking anybody to install ffmpeg
# ─────────────────────────────────────────────────────────────────────────────
def decoder_name() -> str:
    """Which MP3 decoder is usable, or "" for none. find_spec, not import."""
    if find_spec("miniaudio") is not None:
        return "miniaudio"
    if find_spec("av") is not None:
        return "av"
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    return ""


def decode_mp3(data: bytes, rate: int = audio.SPEAKER_RATE) -> bytes:
    """MP3 bytes -> mono 16-bit PCM at `rate`. Raises RuntimeError if there is
    no decoder, so the failure names the fix rather than playing noise."""
    if not data:
        return b""
    which = decoder_name()
    if which == "miniaudio":
        import miniaudio

        snd = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16,
                               nchannels=1, sample_rate=rate)
        return snd.samples.tobytes()
    if which == "av":
        import io

        import av

        out = []
        with av.open(io.BytesIO(data)) as c:
            rs = av.AudioResampler(format="s16", layout="mono", rate=rate)
            for frame in c.decode(audio=0):
                for f in rs.resample(frame):
                    out.append(bytes(f.planes[0])[:f.samples * 2])
        return b"".join(out)
    if which == "ffmpeg":
        import subprocess

        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le",
             "-ac", "1", "-ar", str(rate), "pipe:1"],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg could not decode the voice: "
                               + r.stderr.decode("utf-8", "replace")[:100])
        return r.stdout
    raise RuntimeError("no MP3 decoder - press INSTALL (adds miniaudio)")


# ─────────────────────────────────────────────────────────────────────────────
#  The provider
# ─────────────────────────────────────────────────────────────────────────────
def _num(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _signed(value: float, unit: str) -> str:
    """edge-tts wants "+10%" / "-5Hz" — an explicit sign is mandatory, and a
    bare "10%" is rejected with a message that does not say why."""
    return f"{int(round(value)):+d}{unit}"


def _locale_lang(voice: str) -> str:
    return (voice or "").split("-")[0].lower()


class EdgeTTS:
    def __init__(self, cfg: dict):
        self.voice = str(cfg.get("voice") or "").strip() or DEFAULT_VOICE
        # Rate as a percentage change (-50..+100), pitch in Hz (-50..+50): what
        # the service takes, so the panel numbers mean what they say.
        self.rate = _signed(max(-50.0, min(100.0, _num(cfg.get("rate"), 0.0))), "%")
        self.pitch = _signed(max(-50.0, min(50.0, _num(cfg.get("pitch"), 0.0))), "Hz")
        self.follow = str(cfg.get("follow_language", "1")) not in (
            "", "0", "False", "false")
        self.fx = str(cfg.get("voice_fx") or "off")
        self.caps = dict(DEFAULT_CAPS)
        self.caps["audio_out"] = True
        self.last_voice = ""
        self._log = cfg.get("log") or (lambda m: None)
        self._live: list = []

    def _pick(self, language: str) -> str:
        if not (self.follow and language):
            return self.voice
        code = language.split("-")[0].split("_")[0].lower()
        # Multilingual voices already read other languages; switching away from
        # one would lose the voice the user chose for nothing.
        if code == "en" or "Multilingual" in self.voice:
            return self.voice
        other = _FOLLOW.get(code)
        if other and _locale_lang(self.voice) != code:
            return other
        return self.voice

    async def _fetch(self, text: str, voice: str) -> bytes:
        """One sentence from the service, as the MP3 it sends."""
        import edge_tts

        comm = edge_tts.Communicate(text, voice, rate=self.rate, pitch=self.pitch)
        parts = []
        async for item in comm.stream():
            if item.get("type") == "audio":
                parts.append(item["data"])
        return b"".join(parts)

    async def _sentence(self, text: str, voice: str) -> bytes:
        mp3 = await self._fetch(text, voice)
        pcm = await asyncio.to_thread(decode_mp3, mp3)
        if self.fx and self.fx != "off":
            from . import voice_fx
            pcm = voice_fx.apply(pcm, audio.SPEAKER_RATE, self.fx)
        return pcm

    async def warmup(self, log=None) -> None:
        """Open one connection and synthesise a word, so the first real
        sentence does not also pay for DNS, TLS and the service's own cold
        start. Never raises: offline is reported and speak() will say it again."""
        if log:
            self._log = log
        try:
            t0 = time.monotonic()
            await self._sentence("Ready.", self.voice)
            self._log(f"SYS: voice ready in {time.monotonic() - t0:.1f}s "
                      f"(Edge {self.voice})")
        except Exception as e:
            self._log(f"SYS: voice not ready - {type(e).__name__}: {str(e)[:100]}")

    async def speak(self, text: str, voice: str = "",
                    language: str = "") -> AsyncIterator[bytes]:
        """24 kHz mono PCM, a sentence at a time; the next sentence is being
        fetched while the current one plays."""
        chosen = voice or self._pick(language)
        sentences = _split(text)
        if not sentences:
            return
        self.last_voice = chosen

        nxt = asyncio.ensure_future(self._sentence(sentences[0], chosen))
        try:
            for i in range(len(sentences)):
                pcm = await nxt
                if i + 1 < len(sentences):
                    nxt = asyncio.ensure_future(self._sentence(sentences[i + 1], chosen))
                for piece in audio.chunk(pcm):
                    yield piece
        finally:
            if not nxt.done():
                nxt.cancel()

    # -- for the panel ------------------------------------------------------
    def voices(self) -> list[tuple[str, str]]:
        """The full live list when the service answers, else the curated one.
        Blocking network call; the panel only asks on demand."""
        live = _live_voices()
        if not live:
            return list(VOICES)
        return live

    def probe(self) -> tuple[bool, str]:
        if not available():
            return False, _missing()
        t0 = time.monotonic()
        try:
            pcm = _run(self._sentence("Good evening. All systems are online.",
                                      self.voice))
        except Exception as e:
            return False, (f"{type(e).__name__}: {str(e)[:110]} - Edge voices "
                           "need an internet connection; if it is connected, "
                           "try: pip install -U edge-tts")
        took = time.monotonic() - t0
        secs = audio.duration_s(pcm, audio.SPEAKER_RATE)
        if secs <= 0:
            return False, "Edge returned no audio."
        return True, (f"{self.voice}: {secs:.1f}s of speech in {took:.2f}s "
                      f"(decoder: {decoder_name()}, online)")


def _run(coro):
    """Run a coroutine from sync code that may or may not be inside a loop
    (probe() is called from the panel's worker thread, but be safe)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: dict = {}

    def work():
        try:
            box["v"] = asyncio.run(coro)
        except BaseException as e:      # noqa: BLE001 - re-raised below
            box["e"] = e

    t = threading.Thread(target=work)
    t.start()
    t.join()
    if "e" in box:
        raise box["e"]
    return box["v"]


_voice_cache: list = []


def _live_voices() -> list[tuple[str, str]]:
    """Every neural voice Edge offers, cached for the session. Empty on any
    failure — the caller falls back to the curated list."""
    if _voice_cache:
        return _voice_cache
    if find_spec("edge_tts") is None:
        return []
    try:
        import edge_tts

        raw = _run(edge_tts.list_voices())
    except Exception:
        return []
    rows = []
    for v in raw:
        name = v.get("ShortName", "")
        if not name:
            continue
        gender = v.get("Gender", "")
        rows.append((name, f"{name} - {gender}, {v.get('Locale', '')}"))
    # British and other English male voices first: who this assistant is.
    rows.sort(key=lambda r: (not r[0].startswith("en-GB"),
                             not r[0].startswith("en-"), r[0]))
    _voice_cache.extend(rows)
    return _voice_cache


def _split(text: str, max_chars: int = 300) -> list[str]:
    from .tts_system import _split as _shared
    return _shared(text, max_chars)


def _missing() -> str:
    if find_spec("edge_tts") is None:
        return "edge-tts is not installed - press INSTALL."
    return ("No MP3 decoder - press INSTALL (adds miniaudio), or put "
            "ffmpeg on PATH.")


def available() -> bool:
    return find_spec("edge_tts") is not None and bool(decoder_name())


def choices_for(field_key: str) -> tuple:
    if field_key == "voice":
        return tuple(v for v, _ in VOICES)
    return ()


def _make(cfg: dict) -> EdgeTTS:
    return EdgeTTS(cfg)


PROVIDER = {
    "id": "edge",
    "kind": "tts",
    "label": "Edge (Microsoft)",
    "hint": "Free neural voices, no key - online, sentences go to Microsoft",
    "requires": ("edge_tts", "miniaudio"),
    # Two wheels, one button: the panel splits this on spaces for pip.
    "install": "edge-tts miniaudio",
    "catalog": (
        {"id": "edge", "label": "Edge neural voices (free, online)",
         "note": "free - no key - nothing to download - needs internet",
         # None, not False: False means "hosted, needs an API key" to
         # registry.missing_fields, and Edge has no key.
         "local": None, "values": {}},
    ),
    "needs": (
        Field("voice", "Voice", kind="choice",
              choices=tuple(v for v, _ in VOICES), default=DEFAULT_VOICE,
              hint="en-GB-RyanNeural is the calm British one"),
        Field("rate", "Speed (%)", kind="number", default=0, required=False,
              hint="0 is normal; -10 sounds more deliberate"),
        Field("pitch", "Pitch (Hz)", kind="number", default=0, required=False,
              advanced=True, hint="0 is normal; -5 a little deeper"),
        Field("voice_fx", "Voice finish", kind="choice",
              choices=("off", "subtle", "strong"), default="off",
              required=False,
              hint="A touch of presence and room - the film-assistant sound"),
        Field("follow_language", "Follow the language you speak", kind="bool",
              default="1", required=False, advanced=True,
              hint="Switches to a Spanish, French, Tamil... voice when you "
                   "speak one"),
    ),
    "caps": {"audio_out": True},
    "factory": _make,
}
