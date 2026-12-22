"""
Self-test for echo handling: the livekit canceller, delay measurement,
output-device classification.

    python -m core._audio_tests

Uses synthetic signals and a simulated clock (`now=`), so it needs no audio
hardware and runs in a few seconds. The room is modelled as a delay, a gain and
a little noise; "JARVIS" is syllable-modulated coloured noise and "the user" is
a harmonic tone with a vibrato — different enough in structure that a canceller
which only removed *loud* things would fail the test.

Skips (does not fail) the canceller checks when livekit is not installed, the
same way the app runs without it.
"""
from __future__ import annotations

import sys

import numpy as np

_SR = 16000
_ok = _fail = 0
_failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  ok    {name}")
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL  {name}  {detail}")


def _jarvis(seconds: float, seed: int = 1) -> np.ndarray:
    """Speech-like: coloured noise with a ~4 Hz syllable envelope."""
    rng = np.random.default_rng(seed)
    n = int(seconds * _SR)
    x = rng.standard_normal(n)
    # crude low-pass colouring so the energy sits where speech's does
    k = np.ones(4) / 4
    x = np.convolve(x, k, mode="same")
    t = np.arange(n) / _SR
    env = 0.55 + 0.45 * np.sin(2 * np.pi * 3.7 * t) ** 2
    return (x * env * 5000).astype(np.int16)


def _user(seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * _SR)) / _SR
    f0 = 140 + 12 * np.sin(2 * np.pi * 5 * t)
    ph = 2 * np.pi * np.cumsum(f0) / _SR
    x = sum(np.sin(h * ph) / h for h in range(1, 12))
    return (x * 2600).astype(np.int16)


def _room(far: np.ndarray, delay_s: float, gain: float = 0.5, seed: int = 7) -> np.ndarray:
    d = int(delay_s * _SR)
    out = np.concatenate([np.zeros(d), far.astype(np.float32)])[: len(far)] * gain
    out += np.random.default_rng(seed).standard_normal(len(far)) * 8
    return out.astype(np.int16)


def _rms(x) -> float:
    x = np.asarray(x, dtype=np.float32)
    return float(np.sqrt(np.mean(x * x))) if len(x) else 0.0


def _run(canc, far: np.ndarray, mic: np.ndarray, play_delay: float = 0.0,
         block: int = 1024, speaking: bool = True, t0: float = 1000.0):
    """Drive the canceller on a simulated clock; return (cleaned audio, fire time or None)."""
    outs, fired = [], None
    for i in range(0, len(mic) - block, block):
        now = t0 + i / _SR
        canc.feed_far(far[i:i + block].tobytes(), _SR, now=now - play_delay + play_delay)
        if speaking:
            hit = canc.barge(mic[i:i + block], now=now + block / _SR)
            if hit and fired is None:
                fired = i / _SR
        else:
            canc.process(mic[i:i + block], now=now + block / _SR)
        outs.append(canc.last_clean.copy())
    return np.concatenate(outs), fired


def test_delay_estimate() -> None:
    print("\n-- delay measurement (GCC-PHAT)")
    from core import aec
    far = _jarvis(4.0)
    for d in (0.0, 0.08, 0.3, 0.45, 0.8):
        got = aec.estimate_delay(far, _room(far, d))
        check(f"finds a {int(d*1000)} ms delay", got is not None and abs(got[0] - d) < 0.02,
              f"got {got}")
    check("silence gives no answer", aec.estimate_delay(far, np.zeros_like(far)) is None)
    check("unrelated audio gives no answer",
          aec.estimate_delay(far, _jarvis(4.0, seed=99)) is None)


def test_canceller() -> None:
    print("\n-- echo cancellation")
    from core import aec
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = _jarvis(6.0)
    echo_only = _room(far, 0.06)
    c = aec.Canceller()
    clean, fired = _run(c, far, echo_only)
    tail = clean[-3 * _SR:]
    ratio = _rms(tail) / max(_rms(echo_only[-3 * _SR:]), 1)
    check("echo alone is cut by at least 12 dB", ratio < 0.25, f"residual {ratio:.2f}")
    check("echo alone never interrupts", fired is None, f"fired at {fired}")

    # The user talks over it from 3 s.
    user = np.zeros(len(far), dtype=np.int16)
    u = _user(3.0)
    user[3 * _SR:3 * _SR + len(u)] = u
    mic = np.clip(echo_only.astype(np.int32) + user, -32768, 32767).astype(np.int16)
    c = aec.Canceller()
    clean, fired = _run(c, far, mic)
    check("talking over it interrupts", fired is not None and fired >= 3.0, f"fired {fired}")
    check("...within a second of starting", fired is not None and fired - 3.0 < 1.0, f"fired {fired}")
    pre = np.frombuffer(c.take_preroll(), dtype=np.int16)
    check("the start of the interruption is kept", 0 < len(pre) <= int(0.9 * _SR) + 1024,
          f"{len(pre)} samples")
    check("pre-roll holds the user, not the echo", len(pre) > 0 and _rms(pre[-4000:]) > 300,
          f"rms {_rms(pre[-4000:]):.0f}")
    check("pre-roll is emptied by taking it", c.take_preroll() == b"")

    # Cleaned signal keeps the user (so it is worth sending upstream).
    seg = clean[int(3.5 * _SR):int(5.5 * _SR)]
    ref = user[int(3.5 * _SR):int(5.5 * _SR)]
    keep = _rms(seg) / max(_rms(ref), 1)
    check("cleaned audio still carries the user's voice (>= 30% of its level)", keep > 0.3,
          f"kept {keep:.2f}")
    check("...and is much quieter than raw while only JARVIS talks",
          _rms(clean[2 * _SR:int(2.9 * _SR)]) < 0.3 * _rms(echo_only[2 * _SR:int(2.9 * _SR)]))


def test_long_delay() -> None:
    print("\n-- long speaker-to-mic delay (Bluetooth / phone mic)")
    from core import aec
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = _jarvis(12.0)
    for d in (0.35, 0.7):
        echo = _room(far, d)
        c = aec.Canceller()
        clean, fired = _run(c, far, echo)
        late = clean[-4 * _SR:]
        ratio = _rms(late) / max(_rms(echo[-4 * _SR:]), 1)
        check(f"{int(d*1000)} ms: echo cancelled after it is measured", ratio < 0.3,
              f"residual {ratio:.2f}, measured {c.measured_delay}")
        check(f"{int(d*1000)} ms: measured about right",
              c.measured_delay is not None and abs(c.measured_delay - d) < 0.04,
              f"measured {c.measured_delay}")
        check(f"{int(d*1000)} ms: it does not cut itself off after warm-up",
              fired is None or fired < 4.0, f"fired {fired}")


def test_modes() -> None:
    print("\n-- headset mode")
    from core import aec
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = _jarvis(6.0)
    u = _user(2.0)
    user = np.zeros(len(far), dtype=np.int16)
    user[2 * _SR:2 * _SR + len(u)] = u            # headset: no echo, only the user
    c = aec.Canceller()
    c.set_mode("headset")
    clean, fired = _run(c, far, user)
    check("headset: interrupts on the user", fired is not None and fired >= 2.0, f"fired {fired}")
    check("headset: within half a second", fired is not None and fired - 2.0 < 0.5, f"fired {fired}")
    # (Noise suppression off here: it rightly takes a perfectly steady
    # synthetic tone for noise. What is checked is that no echo reference
    # means no echo removal.)
    c = aec.Canceller(noise_suppression=False)
    c.set_mode("headset")
    clean, _ = _run(c, far, user)
    check("headset: the voice is not eaten by the canceller",
          _rms(clean[int(2.2 * _SR):int(3.8 * _SR)]) > 0.8 * _rms(user[int(2.2 * _SR):int(3.8 * _SR)]))
    # Speakers: echo plus the user starting at the same moment.
    echo = _room(far, 0.06)
    mic = np.clip(echo.astype(np.int32) + user, -32768, 32767).astype(np.int16)
    c = aec.Canceller()
    _, fired_sp = _run(c, far, mic)
    check("speakers wait for more evidence than a headset",
          fired_sp is not None and fired is not None and fired_sp - 2.0 > fired - 2.0,
          f"speakers {fired_sp}, headset {fired}")
    c = aec.Canceller()
    c.set_mode("speakerphone")
    check("speakerphone mode is accepted", c.mode == "speakerphone")
    c = aec.Canceller()
    c.set_mode("nonsense")
    check("unknown mode means speakers", c.mode == "speakers")


def test_noise_suppression() -> None:
    print("\n-- noise suppression switch")
    from core import aec
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    rng = np.random.default_rng(3)
    noise = (rng.standard_normal(_SR * 5) * 900).astype(np.int16)
    for ns in (True, False):
        c = aec.Canceller(noise_suppression=ns)
        clean, _ = _run(c, np.zeros(len(noise), dtype=np.int16), noise, speaking=False)
        check(f"noise_suppression={ns} runs and returns audio", len(clean) > 4 * _SR)
    c = aec.Canceller()
    c.set_noise_suppression(False)
    check("switch can be changed at run time", c.noise_suppression is False)
    clean, _ = _run(c, np.zeros(len(noise), dtype=np.int16), noise, speaking=False)
    check("still works after the switch", len(clean) > 4 * _SR)


def test_flush() -> None:
    print("\n-- flush")
    from core import aec
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    c = aec.Canceller()
    c.feed_far(_jarvis(1.0).tobytes(), _SR)
    c.flush_far()
    check("flush forgets queued playback", c._pending == [])


def test_device_kinds() -> None:
    print("\n-- output device classification")
    from core import audio_devices as ad
    cases = {
        "Headset Earphone (Jabra Evolve2 65)": "headset",
        "Headphones (Realtek(R) Audio)": "headset",
        "Hands-Free AG Audio (WH-1000XM4)": "headset",
        "AirPods Pro": "headset",
        "Speakers (Jabra SPEAK 510 USB)": "speakerphone",
        "Anker PowerConf S3": "speakerphone",
        "eMeet Luna": "speakerphone",
        "Speakers (Realtek(R) Audio)": "speakers",
        "LG ULTRAWIDE (NVIDIA High Definition Audio)": "speakers",
        "": "speakers",
        "Bluetooth Speaker JBL Flip": "speakers",
    }
    for name, want in cases.items():
        got = ad.classify_output(name)
        check(f"{name or '(empty)'} -> {want}", got == want, f"got {got}")
    check("an override wins", ad.classify_output("Speakers", override="headset") == "headset")
    check("'auto' does not override", ad.classify_output("AirPods", override="auto") == "headset")


def test_fast_stop() -> None:
    print("\n-- playback abort survives (main.py's _write_out)")
    import ast
    import textwrap
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    ns: dict = {}
    for fn in ast.walk(ast.parse(src)):
        if isinstance(fn, ast.FunctionDef) and fn.name in ("_write_out", "_restart_speakers"):
            exec(textwrap.dedent(ast.get_source_segment(src, fn)), ns)
    write_out = ns["_write_out"]

    class Stream:
        def __init__(self, fail=False, on_purpose=False):
            self.active, self.fail, self.started, self.wrote = True, fail, 0, 0
            self.on_purpose = on_purpose

        def write(self, d):
            if self.fail:
                self.active = False
                me._flush_req = self.on_purpose
                raise RuntimeError("aborted")
            self.wrote += 1

        def start(self):
            self.active = True
            self.started += 1

    import threading
    me = type("Me", (), {"_flush_req": False, "_paused_until": 0.0, "_reply_gen": 0,
                         "_spk_lock": threading.Lock(), "_restart_speakers": ns["_restart_speakers"]})()
    st = Stream()
    write_out(me, st, b"x")
    check("normal write passes through", st.wrote == 1 and st.started == 0)
    st = Stream(fail=True, on_purpose=True)
    write_out(me, st, b"x")
    check("an aborted write is swallowed and the stream restarted",
          st.started == 1 and st.active and me._flush_req is False)
    me._flush_req, st = False, Stream(fail=True)
    try:
        write_out(me, st, b"x")
        check("a real device error still raises", False)
    except RuntimeError:
        check("a real device error still raises", True)


def main() -> int:
    test_fast_stop()
    test_device_kinds()
    test_delay_estimate()
    test_canceller()
    test_long_delay()
    test_modes()
    test_noise_suppression()
    test_flush()
    print(f"\n{'=' * 56}\n{_ok} passed, {_fail} failed")
    for n in _failures:
        print(f"   - {n}")
    print("=" * 56)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
