"""
Self-test for better hearing: neural VAD, adaptive end of turn, vocabulary,
junk filter.   python -m providers._tests_stt

No network and no model download. Speech is synthesised with espeak-ng when
present (those checks are skipped, loudly, when it is not) and Whisper itself is
replaced by a fake that returns scripted text — what is under test is the
decision logic around it, not Whisper.
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from providers._tests import check, section  # noqa: E402  (shared counters)
import providers._tests as T  # noqa: E402
from providers import audio, stt_quality, stt_turn  # noqa: E402


class Seg:
    def __init__(self, text, lp=-0.3, ns=0.01, cr=1.2):
        self.text, self.avg_logprob = text, lp
        self.no_speech_prob, self.compression_ratio = ns, cr


def speech_pcm(text: str) -> bytes | None:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        return None
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "s.wav"
        subprocess.run([exe, "-w", str(f), text], check=True,
                       capture_output=True)
        return audio.wav_to_pcm(f.read_bytes(), want_rate=16000)


def silence(sec: float) -> bytes:
    return b"\x00\x00" * int(16000 * sec)


def test_filter_and_prompt():
    section("[1] junk filter, prompt, repeats")
    ct = stt_quality.clean_transcript
    check("subtitle credit dropped", ct([Seg("Thank you for watching!")]) == "")
    check("amara dropped", ct([Seg("Subtitles by the Amara.org community")]) == "")
    check("no-speech + low logprob dropped",
          ct([Seg("hello there", lp=-1.2, ns=0.8)]) == "")
    check("lone 'you' on shaky segment dropped",
          ct([Seg("you", lp=-0.9, ns=0.4)]) == "")
    check("real sentence kept", ct([Seg("open spotify please")]) == "open spotify please")
    check("accented-but-real sentence kept (-1.0 logprob)",
          ct([Seg("what's the weather today", lp=-1.0, ns=0.1)]) != "")
    check("watching inside a sentence kept",
          "watching" in ct([Seg("I was watching a film last night")]))
    check("looping transcript collapsed",
          ct([Seg("go go go go go go go")]).split().count("go") <= 2)
    check("never an empty-string turn from empty segments", ct([Seg("  ")]) == "")
    check("prompt echo dropped",
          ct([Seg("Spotify, YouTube, Chrome.")], prompt="Spotify, YouTube, Chrome.") == "")
    check("single prompt word kept",
          ct([Seg("Spotify.")], prompt="Spotify, YouTube.") == "Spotify.")
    p = stt_quality.build_prompt(["Yugam", "JARVIS", "yugam", ""])
    check("prompt: deduped, ordered, user first", p.startswith("Yugam, JARVIS"), p)
    check("prompt: bounded", len(stt_quality.build_prompt(["x" * 30] * 100)) <= 410)
    check("prompt: empty when nothing", stt_quality.build_prompt([], apps=[]) == "")
    check("decode options default is balanced",
          stt_quality.decode_options("bogus")["beam_size"] == 3)


def test_models_and_preprocess():
    section("[2] model advice, audio clean-up")
    check("gpu -> turbo", stt_quality.recommend_model(8, 16, True)[0] == "large-v3-turbo")
    check("big cpu -> small", stt_quality.recommend_model(12, 16, False)[0] == "small")
    check("mid cpu -> base", stt_quality.recommend_model(4, 8, False)[0] == "base")
    check("weak -> tiny", stt_quality.recommend_model(2, 2, False)[0] == "tiny")
    import numpy as np
    t = np.arange(16000) / 16000
    x = (0.02 * np.sin(2 * np.pi * 300 * t) + 0.05 * np.sin(2 * np.pi * 20 * t)).astype("float32")
    y = stt_quality.preprocess(x)
    spec = np.abs(np.fft.rfft(y))
    check("hum removed, voice band kept",
          spec[20] < 0.2 * spec[300], f"{spec[20]:.1f} vs {spec[300]:.1f}")
    check("quiet voice is lifted", float(np.max(np.abs(y))) > 0.1)
    check("silence not blown up", float(np.max(np.abs(stt_quality.preprocess(x * 0)))) == 0.0)


def test_end_of_turn_policy():
    section("[3] how long to wait for what was said")
    n = stt_turn.silence_needed
    check("complete sentence is quick", n("Open Spotify.") == stt_turn.QUICK_MS)
    check("question is quick", n("What time is it?") == stt_turn.QUICK_MS)
    for t in ("Open Spotify and", "I think, um", "Play it because", "call mum,"):
        check(f"unfinished waits: {t!r}", n(t) == stt_turn.HOLD_MS)
    check("mid-number waits", n("My number is 9 1 2") == stt_turn.NUMBER_MS)
    check("number word waits", n("set a timer for twenty") == stt_turn.NUMBER_MS)
    check("unpunctuated is the middle", n("open spotify") == stt_turn.NORMAL_MS)
    check("no text is the middle", n("") == stt_turn.NORMAL_MS)
    check("detector choice falls back", stt_turn.pick_detector("neural", False) == "energy")
    check("explicit energy honoured", stt_turn.pick_detector("energy", True) == "energy")
    check("auto prefers neural", stt_turn.pick_detector("auto", True) == "neural")


def test_neural_vad():
    section("[4] neural VAD on synthetic audio")
    import numpy as np
    v = stt_turn.NeuralVAD()
    if not stt_turn.NeuralVAD.available() or not v.load():
        print("  SKIP  silero model not available here")
        return
    noise = (np.random.RandomState(0).randn(16000 * 2) * 0.01).astype("float32")
    hits = [v.feed(noise[i:i + 1024]) for i in range(0, len(noise), 1024)]
    check("hiss is not speech", not any(hits))
    sp = speech_pcm("Open the browser and play some music")
    if sp is None:
        print("  SKIP  no espeak-ng for speech samples")
        return
    v.reset()
    x = audio.to_float32(sp + silence(1.0))
    flags = [v.feed(x[i:i + 1024]) for i in range(0, len(x) - 1023, 1024)]
    check("speech detected", any(flags))
    check("ends as silence returns", not flags[-1])
    check("chunk size does not matter",
          (lambda: (v.reset(), any(v.feed(x[i:i + 700]) for i in range(0, len(x) - 699, 700)))[1])())


class ScriptSTT:
    """Fake recogniser: scripted text, counts calls."""
    caps = {}
    backend = "local"
    end_of_turn = "adaptive"
    vad_mode = "auto"
    detected_language = ""

    def __init__(self, texts):
        self.texts, self.calls = list(texts), 0

    async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
        self.calls += 1
        await asyncio.sleep(0.001)
        return self.texts.pop(0) if self.texts else ""

    async def warmup(self, log=None):
        pass


async def drive(eng, pcm: bytes, chunk=1024):
    for i in range(0, len(pcm), chunk * 2):
        await eng.send_realtime_input(audio=pcm[i:i + chunk * 2])
        await asyncio.sleep(0.004)   # let a background recognition finish
    await asyncio.sleep(0.05)


async def test_engine_turns():
    section("[5] engine: adaptive end of turn")
    from providers.engine_pipeline import PipelineEngine

    sp = speech_pcm("Open the browser and play some music")
    if sp is None:
        print("  SKIP  no espeak-ng")
        return

    def make(texts, **attrs):
        stt = ScriptSTT(texts)
        for k, v in attrs.items():
            setattr(stt, k, v)
        eng = PipelineEngine(T.FakeLLM([]), stt=stt, tts=T.FakeTTS(), config=T.Cfg())
        eng.auto_turn = True
        heard = []
        orig = eng.send_client_content

        async def spy(*, turns, turn_complete=True):
            heard.append(turns["parts"][0]["text"])
        eng.send_client_content = spy
        return eng, stt, heard

    for mode in ("auto", "energy"):
        eng, stt, heard = make(["Open the browser."], vad_mode=mode)
        await drive(eng, silence(0.3) + sp + silence(1.0))
        check(f"[{mode}] complete sentence ends the turn once", heard == ["Open the browser."],
              str(heard))
        check(f"[{mode}] recognised once, not twice", stt.calls == 1, str(stt.calls))

    eng, stt, heard = make(["Open the browser and"])
    await drive(eng, silence(0.3) + sp + silence(1.0))
    check("trailing 'and' is NOT sent after 1.0s quiet", heard == [], str(heard))
    await drive(eng, silence(1.5))
    check("...but is after the long hold", heard == ["Open the browser and"], str(heard))

    class ByLength(ScriptSTT):
        async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
            self.calls += 1
            await asyncio.sleep(0.001)
            # What was heard depends on how much audio there was, not on call order.
            return "Open the browser." if len(pcm) > len(sp) * 1.1 else "Open the"

    eng, stt, heard = make([])
    eng._stt = stt = ByLength([])
    await drive(eng, silence(0.3) + sp[:len(sp) // 6 * 2] + silence(0.6) + sp + silence(1.0))
    check("speech resuming cancels the early pass",
          heard and heard[-1] == "Open the browser.", str(heard))

    eng, stt, heard = make([""])
    await drive(eng, silence(0.3) + sp + silence(1.2))
    check("junk recognition yields no turn", heard == [], str(heard))
    check("buffer is cleared afterwards", eng._mic_bytes < 20000, str(eng._mic_bytes))

    eng, stt, heard = make(["hello"], end_of_turn="fixed")
    await drive(eng, silence(0.3) + sp + silence(1.0))
    check("fixed mode uses the old silence rule", heard == ["hello"] and stt.calls == 1,
          f"{heard} {stt.calls}")

    eng, stt, heard = make(["hello"], backend="api")
    await drive(eng, silence(0.3) + sp + silence(1.0))
    check("hosted recogniser: no speculative passes", stt.calls == 1)


def test_provider_schema():
    section("[6] whisper provider")
    from providers.stt_whisper import PROVIDER, WhisperSTT
    names = {f.key for f in PROVIDER["needs"]}
    check("new settings are declared",
          {"accuracy", "vocabulary", "vad", "end_of_turn", "preprocess"} <= names)
    w = WhisperSTT({"vocabulary": "Zyxel, Quibble"})
    check("vocabulary reaches the prompt", "Zyxel" in w.prompt(), w.prompt())

    class M:
        def transcribe(self, samples, **kw):
            M.kw = kw
            return iter([Seg("Thank you for watching")]), type(
                "I", (), {"language": "en", "language_probability": 0.9})()
    w._model = M()
    import numpy as np
    out = w._transcribe_blocking(np.zeros(16000, dtype="float32"))
    check("hallucination filtered at the provider", out == "")
    check("prompt + beam passed to whisper",
          M.kw.get("initial_prompt") and M.kw.get("beam_size") == 3, str(M.kw.keys()))


async def main() -> int:
    test_filter_and_prompt()
    test_models_and_preprocess()
    test_end_of_turn_policy()
    test_neural_vad()
    await test_engine_turns()
    test_provider_schema()
    print(f"\n{T._ok} passed, {T._fail} failed")
    for f in T._failures:
        print("   -", f)
    return 1 if T._fail else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
