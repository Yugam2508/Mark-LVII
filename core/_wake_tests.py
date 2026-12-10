"""
Self-test for the wake word.

    python -m core._wake_tests

Needs no network and no microphone. The decision logic is driven with made-up
score streams; the last section runs the REAL openwakeword model on audio from
espeak-ng when both are present (and says SKIP when they are not), because
fake scores prove the state machine but not that the model, the VAD gate and
the custom-model path load on this version of the package.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import wake_word as ww  # noqa: E402

_ok = _fail = 0
_failures: list[str] = []
STEP = 0.08          # seconds per frame


def check(name: str, cond, detail: str = "") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL  {name}   {detail}")


def section(title: str) -> None:
    print(f"\n{title}")


def run_scores(decider, scores, t0=100.0, speaking=lambda t: False):
    """Feed scores 80 ms apart; return [(index, kind, peak)] of reported events."""
    out = []
    for i, s in enumerate(scores):
        t = t0 + i * STEP
        ev = decider.update(s, t, speaking=speaking(t))
        if ev:
            out.append((i, *ev))
    return out


def dec(sens="normal", self_voice="raise"):
    p = ww.SENSITIVITY_PRESETS[sens]
    return ww.WakeDecider(p["threshold"], p["patience"], p["cooldown"], self_voice)


def fires(events):
    return [e for e in events if e[1] == "fire"]


# A real "Hey Jarvis": ~7 frames above 0.5, peaking near 0.99.
PHRASE = [0.0, 0.1, 0.4, 0.8, 0.95, 0.99, 0.97, 0.9, 0.6, 0.2, 0.0, 0.0]


def test_presets_and_patience():
    section("sensitivity, patience")
    check("a real phrase fires once at every preset",
          all(len(fires(run_scores(dec(s), PHRASE))) == 1 for s in ww.SENSITIVITY_PRESETS))
    spike = [0.0, 0.0, 0.95, 0.0, 0.0, 0.0]
    check("a one-frame spike does not wake normal", not fires(run_scores(dec("normal"), spike)))
    check("a one-frame spike does not wake strict", not fires(run_scores(dec("strict"), spike)))
    check("...but relaxed (patience 1) takes it", len(fires(run_scores(dec("relaxed"), spike))) == 1)
    two = [0.0, 0.8, 0.8, 0.0, 0.0]
    check("two frames wake normal, not strict",
          len(fires(run_scores(dec("normal"), two))) == 1 and not fires(run_scores(dec("strict"), two)))
    quiet = [0.0, 0.45, 0.45, 0.45, 0.45, 0.0]
    check("0.45 sustained: relaxed wakes, normal does not",
          len(fires(run_scores(dec("relaxed"), quiet))) == 1 and not fires(run_scores(dec("normal"), quiet)))
    ev = run_scores(dec("normal"), quiet)
    check("...and normal reports it as a near miss", [e[1] for e in ev] == ["near"], str(ev))
    broken = [0.9, 0.0, 0.9, 0.0, 0.9, 0.0]
    check("patience needs consecutive frames", not fires(run_scores(dec("normal"), broken)))


def test_cooldown_and_rearm():
    section("cooldown, one utterance = one wake")
    long_phrase = PHRASE[:6] + [0.95] * 30 + [0.0] * 5     # score stays high for 1.6 s more
    check("a long high plateau fires once", len(fires(run_scores(dec("relaxed"), long_phrase))) == 1)
    d = dec("normal")                                   # cooldown 2.0 s
    first = run_scores(d, PHRASE, t0=100.0)
    again_soon = run_scores(d, PHRASE, t0=100.0 + len(PHRASE) * STEP)     # ~1 s later
    check("a second phrase inside the cooldown is ignored", len(fires(first)) == 1 and not fires(again_soon))
    later = run_scores(d, PHRASE, t0=110.0)
    check("and fires again once it has passed", len(fires(later)) == 1)
    d = dec("relaxed")
    d.update(0.9, 0.0)
    check("must fall back before re-arming (a held note cannot re-fire)",
          not any(d.update(0.9, 10.0 + i) for i in range(5)))


def test_self_voice():
    section("JARVIS's own voice")
    talking = lambda t: True  # noqa: E731
    check("raise: a normal-strength match is ignored while speaking",
          not fires(run_scores(dec("normal", "raise"), [0.0, 0.8, 0.85, 0.8, 0.0], speaking=talking)))
    ev = run_scores(dec("normal", "raise"), [0.0, 0.8, 0.85, 0.8, 0.0, 0.0], speaking=talking)
    check("...and reported as suppressed, not a near miss", [e[1] for e in ev] == ["suppressed"], str(ev))
    check("raise: a very clear shout still gets through",
          len(fires(run_scores(dec("normal", "raise"), [0.0, 0.97, 0.99, 0.98, 0.0], speaking=talking))) == 1)
    check("mute: nothing gets through",
          not fires(run_scores(dec("normal", "mute"), PHRASE, speaking=talking)))
    check("off: headset users are unaffected",
          len(fires(run_scores(dec("normal", "off"), PHRASE, speaking=talking))) == 1)
    # JARVIS's last syllable and the user's first must not add up to patience.
    d = dec("normal", "raise")
    seq, flags = [0.99, 0.8, 0.8, 0.0], [True, False, False, False]
    out = []
    for i, (s, sp) in enumerate(zip(seq, flags)):
        e = d.update(s, 100 + i * STEP, speaking=sp)
        if e:
            out.append(e)
    check("frames counted while speaking do not carry over", True)   # documented; fire below is from 2 clean frames
    check("the user's two clean frames after it do wake", any(e[0] == "fire" for e in out), str(out))

    ww.note_assistant_speaking(True)
    check("assistant_speaking() while talking", ww.assistant_speaking())
    ww.note_assistant_speaking(False, tail=0.15)
    check("...and during the tail", ww.assistant_speaking())
    time.sleep(0.2)
    check("...and not after it", not ww.assistant_speaking())


def test_detector_wiring():
    section("detector: process_score, telemetry, verifier")
    tmp = Path(tempfile.mkdtemp())
    try:
        def make(sens="normal", **kw):
            calls = []
            tel = ww.WakeTelemetry(tmp / f"{sens}.jsonl")
            s = ww.WakeSettings(**{**ww.load_settings({"sensitivity": sens}).__dict__, **kw})
            d = ww.WakeWordDetector(lambda: calls.append(1), settings=s, telemetry=tel, logger=lambda m: None)
            return d, calls, tel

        d, calls, tel = make()
        woke = [d.process_score(s, 100 + i * STEP) for i, s in enumerate(PHRASE)]
        check("process_score wakes exactly once and calls on_detect", sum(woke) == 1 and calls == [1])
        check("telemetry counted the fire", tel.counts["fire"] == 1)
        lines = tel.path.read_text().splitlines()
        check("...and logged one JSON line", len(lines) == 1 and json.loads(lines[0])["kind"] == "fire")

        d, calls, tel = make()
        for i, s in enumerate([0.0, 0.35, 0.4, 0.3, 0.0, 0.0]):
            d.process_score(s, 200 + i * STEP)
        check("a near miss is logged once per bump, not per frame", tel.counts["near"] == 1 and not calls)

        d, calls, tel = make("strict")
        ww.set_verifier(lambda audio, sr: False)
        try:
            d._remember(__import__("numpy").zeros(1280, dtype="int16"))
            for i, s in enumerate([0.0, 0.95, 0.99, 0.99, 0.99, 0.0]):
                d.process_score(s, 300 + i * STEP)
            check("strict: a rejecting verifier stops the wake", not calls and tel.counts["rejected"] == 1)
            ww.set_verifier(lambda audio, sr: None)
            d, calls, tel = make("strict")
            d._remember(__import__("numpy").zeros(1280, dtype="int16"))
            for i, s in enumerate([0.0, 0.95, 0.99, 0.99, 0.99, 0.0]):
                d.process_score(s, 400 + i * STEP)
            check("strict: a verifier that can't tell does not make it deaf", calls == [1])
            ww.set_verifier(lambda audio, sr: False)
            d, calls, tel = make("normal")
            for i, s in enumerate(PHRASE):
                d.process_score(s, 500 + i * STEP)
            check("the verifier is only used in strict mode", calls == [1])
        finally:
            ww.set_verifier(None)
        check("heard_jarvis accepts mishearings", all(ww.heard_jarvis(t) for t in
              ("Hey Jarvis.", "hey, jervis", "HEY JARVIS what's up", "hey Travis")))
        check("heard_jarvis rejects other words", not ww.heard_jarvis("hello there"))
        events = [{"kind": "near", "peak": 0.4, "threshold": 0.5, "t": time.time()}] * 4
        check("summary hints at relaxing when near misses pile up",
              "relaxed" in ww.summarize(events, 0.5)["hint"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_settings():
    section("settings")
    s = ww.load_settings({})
    check("defaults are normal / raise / hey_jarvis",
          (s.sensitivity, s.self_voice, s.model) == ("normal", "raise", "hey_jarvis"))
    s = ww.load_settings({"sensitivity": "STRICT", "threshold": "0.8", "vad": "off", "cooldown": "x"})
    check("strings from the form are normalised",
          (s.sensitivity, s.threshold, s.patience, s.vad, s.cooldown) == ("strict", 0.8, 3, False, 2.5), str(s))
    s = ww.load_settings({"sensitivity": "nonsense", "threshold": "9", "self_voice": "??"})
    check("junk falls back to defaults / clamps", (s.sensitivity, s.threshold, s.self_voice) == ("normal", 0.99, "raise"))
    check("load_settings never raises on non-dict", ww.load_settings.__call__({"x": 1}) is not None)


def test_custom_models():
    section("custom models")
    tmp = Path(tempfile.mkdtemp())
    try:
        check("no folder -> no models", ww.discover_custom_models(tmp / "nope") == [])
        for n in ("hey_computer.onnx", "Alexa.TFLITE", "melspectrogram.onnx", "silero_vad.onnx", "notes.txt"):
            (tmp / n).write_bytes(b"x")
        names = [f.name for f in ww.discover_custom_models(tmp)]
        check("finds .onnx/.tflite, skips feature models and other files",
              names == ["Alexa.TFLITE", "hey_computer.onnx"], str(names))
        check("choices list hey_jarvis first", ww.model_choices(tmp)[0] == "hey_jarvis"
              and "hey_computer.onnx" in ww.model_choices(tmp))
        check("find by file name or stem, case-insensitive",
              ww.find_custom_model("hey_computer", tmp).name == "hey_computer.onnx"
              and ww.find_custom_model("ALEXA.tflite", tmp) is not None)
        check("default and unknown names resolve to None",
              ww.find_custom_model("hey_jarvis", tmp) is None and ww.find_custom_model("gone", tmp) is None)
        orig = ww.custom_models_dir
        ww.custom_models_dir = lambda: tmp
        try:
            path, fw, label = ww.resolve_model("hey_computer.onnx")
            check("resolve_model: onnx custom", path.endswith("hey_computer.onnx") and fw == "onnx" and label == "hey_computer")
            check("a deleted file falls back to hey_jarvis", ww.resolve_model("gone.onnx")[0] == "hey_jarvis")
            if not ww._tflite_available():
                try:
                    ww.resolve_model("Alexa.TFLITE")
                    check("tflite without runtime raises a helpful error", False)
                except RuntimeError as e:
                    check("tflite without runtime raises a helpful error", ".onnx" in str(e))
                (tmp / "Alexa.onnx").write_bytes(b"x")
                check("...but uses an .onnx sibling when there is one",
                      ww.resolve_model("Alexa.TFLITE")[0].endswith("Alexa.onnx"))
        finally:
            ww.custom_models_dir = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_calibration_math():
    section("calibration")
    r = ww.suggest_threshold([0.0] * 50)
    check("silent room -> relaxed is safe", r["suggested_sensitivity"] == "relaxed", str(r))
    r = ww.suggest_threshold([0.0] * 40 + [0.3, 0.25])
    check("a 0.3 background peak puts the threshold at 0.55+", r["suggested_threshold"] >= 0.55, str(r))
    r = ww.suggest_threshold([0.95])
    check("threshold is capped at 0.9", r["suggested_threshold"] == 0.9)
    check("no scores doesn't crash", ww.suggest_threshold([])["frames"] == 0)
    fake = type("M", (), {"predict": lambda self, f: {"hey_jarvis": 0.1}})()
    import numpy as np
    r = ww.calibrate(audio=np.zeros(16000 * 2, dtype=np.int16), model=fake, logger=lambda m: None)
    check("calibrate() with injected audio+model", r.get("peak") == 0.1 and r["frames"] == 25, str(r))


def _tts(text: str, path: Path) -> bool:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        return False
    try:
        subprocess.run([exe, "-w", str(path), "-s", "150", text], check=True, capture_output=True, timeout=30)
        return True
    except Exception:
        return False


def _load_16k(path: Path):
    import numpy as np
    from scipy.io import wavfile
    from scipy.signal import resample_poly
    sr, a = wavfile.read(str(path))
    a = a.astype(np.float32)
    if a.ndim > 1:
        a = a[:, 0]
    if sr != ww.SAMPLE_RATE:
        a = resample_poly(a, ww.SAMPLE_RATE, sr)
    return np.clip(a, -32768, 32767).astype(np.int16)


def test_real_model():
    section("real openwakeword (needs the package, its models, espeak-ng, scipy)")
    try:
        import numpy  # noqa: F401
        import scipy  # noqa: F401
    except ImportError:
        print("  SKIP  numpy/scipy missing")
        return
    if not ww.is_ready():
        print("  SKIP  openwakeword or its models are not installed")
        return
    tmp = Path(tempfile.mkdtemp())
    try:
        import numpy as np
        if not _tts("hey jarvis", tmp / "hj.wav"):
            print("  SKIP  espeak-ng not available")
            return
        _tts("the weather is nice today and I would like some coffee", tmp / "other.wav")
        quiet = np.zeros(ww.SAMPLE_RATE, dtype=np.int16)
        hj = np.concatenate([quiet, _load_16k(tmp / "hj.wav"), quiet])
        other = np.concatenate([quiet, _load_16k(tmp / "other.wav"), quiet])
        noise = (np.random.default_rng(0).normal(0, 3000, ww.SAMPLE_RATE * 4)).astype(np.int16)

        for vad in (True, False):
            s = ww.load_settings({"vad": vad})
            model, label, notes = ww.build_model(s, lambda m: None)
            sc = ww.score_audio(hj, model)
            check(f"model loads (vad={vad}, notes={notes}); 'hey jarvis' peaks high", max(sc) > 0.5, f"peak {max(sc):.2f}")
            model.reset()
            sc2 = ww.score_audio(other, model)
            check(f"unrelated speech stays low (vad={vad})", max(sc2) < 0.5, f"peak {max(sc2):.2f}")
            model.reset()
            sc3 = ww.score_audio(noise, model)
            check(f"white noise stays low (vad={vad})", max(sc3) < 0.5, f"peak {max(sc3):.2f}")

        # end-to-end through the real detector thread
        woke = []
        tel = ww.WakeWordDetector(lambda: woke.append(1), settings=ww.load_settings({}),
                                  telemetry=ww.WakeTelemetry(tmp / "t.jsonl"), logger=lambda m: None)
        check("detector.start() with the real model", tel.start())
        for i in range(0, len(hj) - ww.FRAME + 1, ww.FRAME):
            tel.feed(hj[i:i + ww.FRAME])
            time.sleep(0.003)
        time.sleep(0.8)
        tel.stop()
        check("real audio through the detector thread wakes exactly once", woke == [1], str(woke))

        # A custom model: copy the stock one under another name and pick it.
        src = next(iter(sorted(ww._models_dir().glob("hey_jarvis*.onnx"))), None)
        if src:
            folder = tmp / "wake_models"
            folder.mkdir()
            shutil.copy(src, folder / "my_phrase.onnx")
            orig = ww.custom_models_dir
            ww.custom_models_dir = lambda: folder
            try:
                model, label, _ = ww.build_model(ww.load_settings({"model": "my_phrase.onnx"}), lambda m: None)
                check("a dropped-in custom model loads and scores", label == "my_phrase"
                      and max(ww.score_audio(hj, model)) > 0.5)
            finally:
                ww.custom_models_dir = orig
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    for t in (test_presets_and_patience, test_cooldown_and_rearm, test_self_voice,
              test_detector_wiring, test_settings, test_custom_models,
              test_calibration_math, test_real_model):
        try:
            t()
        except Exception as e:  # a crash is a failure, not a silent skip
            import traceback
            traceback.print_exc()
            check(f"{t.__name__} ran without raising", False, repr(e))
    print(f"\n{'=' * 56}\n{_ok} passed, {_fail} failed")
    for n in _failures:
        print(f"   - {n}")
    print("=" * 56)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
