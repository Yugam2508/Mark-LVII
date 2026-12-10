"""
Self-test for speaker recognition (core/speaker_id.py).

    python -m core._speaker_tests

Part 1 needs nothing (logic with no voice print / no model). Part 2 uses the REAL
CAM++ model on speech from espeak-ng voices acting as "people" (and Kokoro voices
too when kokoro-onnx and its model are on this machine); it downloads the model
from GitHub if needed and prints SKIP when that, sherpa-onnx or espeak-ng is
missing. Everything runs against a temp folder: your real voice print and model
folder are never touched.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_tmp = Path(tempfile.mkdtemp(prefix="spk_test_"))
os.environ["XDG_DATA_HOME"] = str(_tmp / "xdg")          # model folder (non-Windows)
os.environ["LOCALAPPDATA"] = str(_tmp / "xdg")            # ... and Windows

from core import speaker_id as S  # noqa: E402

S.voiceprint_path = lambda: _tmp / "memory" / "voiceprint.json"   # never the real one
S.settings = lambda fresh=False: dict(S.DEFAULTS)                  # ignore the real config

_ok = _fail = 0


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


def say(voice: str, text: str, speed: int = 150):
    import numpy as np
    out = subprocess.run(["espeak-ng", "-v", voice, "-s", str(speed), "--stdout", text],
                         capture_output=True).stdout
    w = wave.open(io.BytesIO(out))
    a = np.frombuffer(w.readframes(w.getnframes()), "<i2")
    sr = w.getframerate()
    return np.interp(np.linspace(0, len(a) - 1, int(len(a) * 16000 / sr)),
                     np.arange(len(a)), a).astype("int16")


def feed_audio(mon, audio, speaking=False, pad_s=0.8, step=1024):
    import numpy as np
    audio = np.concatenate([audio, np.zeros(int(pad_s * 16000), "int16")])
    for i in range(0, len(audio), step):
        mon.feed(audio[i:i + step], speaking=speaking)


def settle(mon):
    """Let the worker finish everything queued so far, then clear its state."""
    wait_for(lambda: not mon._q, 10)
    time.sleep(0.3)
    mon.reset()


def wait_for(cond, timeout=8.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.05)
    return False


PHRASES = ["Please remind me to call my mother tomorrow evening.",
           "Turn the lights down a little and play some quiet music.",
           "What is the weather like in Singapore today.",
           "I would like to know how long the train takes to the airport.",
           "Add milk and eggs and bread to the shopping list.",
           "Open my calendar and tell me what is on tomorrow morning."]

print("\nPart 1: no voice print, no model")
check("not enrolled", not S.is_enrolled())
check("verify gives None", S.verify(b"\x00\x00" * 16000)[0] is None)
check("classify_turn gives None", S.classify_turn(b"\x00\x00" * 16000) is None)
check("barge not gated when not enrolled", S.monitor().gate_barge(lambda: None) is True)
check("recent_label unknown", S.recent_label() == "unknown")
check("presets ordered", S.PRESETS["relaxed"] < S.PRESETS["normal"] < S.PRESETS["strict"])
vp = {"loo_mean": 0.55, "centroid": [1.0]}
check("threshold lowered for a noisy mic", abs(S.threshold(vp) - 0.35) < 1e-6, S.threshold(vp))
check("threshold never below 0.30", S.threshold({"loo_mean": 0.2}) == 0.30)
check("threshold unchanged for a clean voice", S.threshold({"loo_mean": 0.9}) == 0.5)
_d = dict(S.DEFAULTS, threshold="0.42")
S.settings = lambda fresh=False: _d
check("override wins", S.threshold(vp) == 0.42)
S.settings = lambda fresh=False: dict(S.DEFAULTS)
check("model url table complete", all(v.endswith(".onnx") for v in S.MODELS.values()))
check("delete with nothing stored is fine", S.delete_voiceprint() is True)

print("\nPart 2: real model")
if not S.available():
    print("  SKIP  sherpa-onnx not installed")
elif not shutil.which("espeak-ng"):
    print("  SKIP  espeak-ng not installed")
else:
    src = Path("/tmp/spkm") / S.MODELS[S.DEFAULT_MODEL]       # offline convenience for the sandbox
    if src.exists() and not S.model_ready():
        shutil.copy(src, S.model_path())
    if not S.ensure_model():
        print("  SKIP  model could not be downloaded")
    else:
        import numpy as np
        OWNER = "en+f2"
        OTHERS = ["en+m1", "en+m3", "en+m5", "en-us+m7"]
        mon = S.monitor()

        # enrolment by tapping the live stream, exactly as main.py's callback feeds it
        import threading
        res = {}
        t = threading.Thread(target=lambda: res.update(r=S.enrol(seconds=10, timeout=60)))
        t.start()
        time.sleep(0.5)
        sp = [150, 135, 165, 150, 140, 160]
        for ph, s in zip(PHRASES, sp):
            if "r" in res:
                break
            feed_audio(mon, say(OWNER, ph, s), pad_s=0.7)
            time.sleep(0.05)
        t.join(30)
        ok, msg = res.get("r", (False, "no result"))
        check("enrolment succeeds", ok, msg)
        check("voice print stored", S.is_enrolled())
        raw = S.voiceprint_path().read_text()
        d = json.loads(raw)
        check("only an embedding is stored (no audio)", len(raw) < 20000 and "centroid" in d and len(d["centroid"]) in (192, 256, 512))
        check("stats recorded", 0 < d["loo_mean"] <= 1 and d["n"] >= 4, str(d.get("loo_mean")))

        # unseen sentence for each voice
        probe = "The train to the airport leaves in ten minutes."
        o_ok, o_sc = S.verify(say(OWNER, probe))
        check("owner verified", o_ok is True, f"score {o_sc:.2f}")
        for v in OTHERS:
            k, sc = S.verify(say(v, probe))
            check(f"{v} rejected", k is False, f"score {sc:.2f}")
        check("too-short clip is undecided", S.verify(say(OWNER, "hi")[:3000])[0] is None)
        c = S.classify_turn(say(OWNER, probe).tobytes())
        check("classify_turn owner", c and c["label"] == "owner", str(c))
        c = S.classify_turn(say("en+m1", probe).tobytes())
        check("classify_turn other", c and c["label"] == "other", str(c))

        # live monitor
        mon.reset()
        feed_audio(mon, say("en+m3", PHRASES[1]))
        check("live: stranger -> other", wait_for(lambda: S.recent_label() == "other"), str(S.last_speaker()))
        feed_audio(mon, say(OWNER, PHRASES[2]))
        check("live: owner -> owner", wait_for(lambda: S.recent_label() == "owner"), str(S.last_speaker()))
        check("window scoring is cheap (<150 ms)", 0 < mon.last_ms < 150, f"{mon.last_ms:.0f} ms")
        print(f"        window score time: {mon.last_ms:.0f} ms for 1.5 s of audio")

        # barge-in gate
        fired = threading.Event()
        settle(mon)
        check("barge is delegated when enrolled", mon.gate_barge(fired.set) is False)
        feed_audio(mon, say(OWNER, PHRASES[3]), speaking=True)
        check("barge: owner interrupts", fired.wait(4.0))
        fired.clear()
        settle(mon)
        mon.gate_barge(fired.set)
        feed_audio(mon, say("en+m1", PHRASES[3]), speaking=True)
        check("barge: stranger does not", not fired.wait(3.5))
        fired.clear()
        settle(mon)
        mon.gate_barge(fired.set)
        feed_audio(mon, say(OWNER, "stop")[:6000], speaking=True)
        check("barge: a short 'stop' from the owner gets through", fired.wait(3.5))

        # not interrupted by being muted / disabled
        S.settings = lambda fresh=False: dict(S.DEFAULTS, enabled=False)
        S.monitor()._wants_check = 0
        check("disabled -> no gating", S.monitor().gate_barge(lambda: None) is True)
        S.settings = lambda fresh=False: dict(S.DEFAULTS)

        # pipeline engine: flush tags the turn with the speaker verdict
        import asyncio
        from providers.engine_pipeline import PipelineEngine

        class _Stt:
            async def transcribe(self, pcm, sr):
                return "hello there"

        async def _flush(voice):
            eng = PipelineEngine(llm=None, stt=_Stt(), tts=None)
            eng._mic = [say(voice, probe).tobytes()]

            async def _noop(**kw):          # no model: only the tagging is under test
                return None
            eng.send_client_content = _noop
            await eng.flush_microphone()
            return eng.turn_speaker
        try:
            ts = asyncio.run(_flush("en+m1"))
            check("pipeline tags a stranger's turn", ts and ts["label"] == "other", str(ts))
            ts = asyncio.run(_flush(OWNER))
            check("pipeline tags the owner's turn", ts and ts["label"] == "owner", str(ts))
        except Exception as e:
            check("pipeline flush runs", False, repr(e))

        # optional extra: Kokoro voices as people
        km, kv = Path("/tmp/spkm/kokoro.onnx"), Path("/tmp/spkm/voices.bin")
        try:
            from kokoro_onnx import Kokoro
            if km.exists() and kv.exists():
                k = Kokoro(str(km), str(kv))
                def kk(v, t):
                    a, sr = k.create(t, voice=v, speed=1.0, lang="en-us")
                    return np.interp(np.linspace(0, len(a) - 1, int(len(a) * 16000 / sr)),
                                     np.arange(len(a)), a)
                S.delete_voiceprint()
                import numpy as _n
                en = S._Enroller(10)
                a = np.concatenate([(kk("af_heart", p) * 32767).astype("int16") for p in PHRASES])
                for i in range(0, len(a), 1024):
                    en.add(a[i:i + 1024])
                vp2, m2 = en.finish()
                S._save_voiceprint(vp2)
                r = {v: S.verify((kk(v, probe) * 32767).astype("int16"))[1]
                     for v in ("af_heart", "af_bella", "am_adam", "bf_emma", "bm_george")}
                print("        kokoro scores:", {a: round(b, 2) for a, b in r.items()})
                # af_bella is a sister voice of the same family: it scores ~0.6, i.e. it
                # passes "normal". Known limit; "strict" (0.60) is the answer for that.
                check("kokoro: owner above threshold, unlike voices below",
                      r["af_heart"] >= 0.5 and all(r[v] < 0.5 for v in r if v not in ("af_heart", "af_bella")), str(r))
        except ImportError:
            print("  SKIP  kokoro extras")

shutil.rmtree(_tmp, ignore_errors=True)
print(f"\n{_ok} passed, {_fail} failed")
sys.exit(1 if _fail else 0)
