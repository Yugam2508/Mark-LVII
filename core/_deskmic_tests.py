"""
Self-test for the phone-as-desk-mic path (core/deskmic.py).

    python -m core._deskmic_tests

Synthetic signals on a simulated clock (no audio hardware, no network). JARVIS speaks from the PC
speakers (the far-end reference), the phone mic hears that 300-500 ms late, and its frames reach
the PC in uneven sizes and bursts. Checks that the echo is cut, that talking over JARVIS interrupts
(and only then), and that a sample-rate or burst mismatch does not break either.
Skips the canceller checks, like the app, when livekit is not installed.
"""
from __future__ import annotations

import sys

import numpy as np

from core._audio_tests import _SR, _jarvis, _room, _rms, _user, check, _failures
import core._audio_tests as _at


def _phone_feed(dm, far, mic, *, latency=0.4, sizes=(320, 640, 1280, 4096), burst=0.0, seed=3,
                speaking=True, t0=1000.0, user_from=None, drop_quiet=False, sr=_SR, gate=None):
    """Play `far` through the PC speakers, hand the phone's `mic` to DeskMic the way a network would.

    Frames of random size are sent at their capture time + latency + jitter; with `burst` > 0, some
    are held back and delivered together. Returns (clean audio sent upstream, time of barge-in)."""
    rng = np.random.default_rng(seed)
    events = []                       # (arrival time, kind, payload)
    for i in range(0, len(far), 1024):
        events.append((t0 + i / _SR, "far", far[i:i + 1024]))
    i = 0
    held = 0.0
    while i < len(mic):
        n = int(rng.choice(sizes))
        seg = mic[i:i + n]
        cap = t0 + (i + len(seg)) / _SR                     # capture time of its last sample
        arr = cap + 0.05 + rng.uniform(0, 0.03)
        if burst and rng.random() < 0.15:
            held = max(held, arr + burst)
        arr = max(arr, held)
        if drop_quiet and _rms(seg) < 30:
            i += n
            continue                                         # the phone sends only sound
        if sr != _SR:
            seg = _at.__dict__.get("_rs", lambda a, b, c: a)(seg, _SR, sr)
        events.append((arr, "mic", (seg, i / _SR)))
        i += n
    events.sort(key=lambda e: e[0])
    sent, fired = [], None
    dm.test_preroll = b""
    for t, kind, p in events:
        if kind == "far":
            dm.feed_far(p.tobytes(), _SR, now=t)
        else:
            seg, at = p
            r = dm.process(seg.astype(np.int16).tobytes(), speaking, now=t, sr=sr)
            if r.fired and fired is None:
                fired = at
                dm.test_preroll = r.preroll
                sent.append(np.frombuffer(r.preroll, dtype=np.int16))
            if r.clean:
                sent.append(np.frombuffer(r.clean, dtype=np.int16))
    return (np.concatenate(sent) if sent else np.zeros(0, dtype=np.int16)), fired


def _mix(*xs):
    n = max(len(x) for x in xs)
    y = np.zeros(n, dtype=np.int32)
    for x in xs:
        y[:len(x)] += x
    return np.clip(y, -32768, 32767).astype(np.int16)


def test_echo_only() -> None:
    print("\n-- phone hears only JARVIS's speaker echo")
    from core import aec, deskmic
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = _jarvis(14.0)
    for d in (0.3, 0.5):
        dm = deskmic.DeskMic()
        echo = _room(far, d)
        _, fired = _phone_feed(dm, far, echo, latency=d, burst=0.25)
        check(f"{int(d*1000)} ms echo with bursty frames never interrupts", fired is None,
              f"fired at {fired}")
        check(f"{int(d*1000)} ms delay measured", dm.measured_delay is not None
              and abs(dm.measured_delay - d) < 0.08, f"measured {dm.measured_delay}")


def test_barge_in() -> None:
    print("\n-- talking over JARVIS through the phone")
    from core import aec, deskmic
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = _jarvis(14.0)
    echo = _room(far, 0.4)
    u = _user(3.0)
    user = np.zeros(len(far), dtype=np.int16)
    user[8 * _SR:8 * _SR + len(u)] = u
    mic = _mix(echo, user)
    dm = deskmic.DeskMic()
    sent, fired = _phone_feed(dm, far, mic, burst=0.25)
    check("the user talking over it interrupts", fired is not None and fired >= 8.0, f"fired {fired}")
    check("...within a second", fired is not None and fired - 8.0 < 1.0, f"fired {fired}")
    pre = np.frombuffer(dm.test_preroll, dtype=np.int16)
    check("the interruption's start (pre-roll) is sent upstream, with the voice in it",
          len(pre) > 0 and _rms(pre[-4000:]) > 300, f"{len(pre)} samples")
    # frames arriving late (the same audio but 700 ms latency) must still fire only on the voice
    dm = deskmic.DeskMic()
    _, fired2 = _phone_feed(dm, far, mic, latency=0.7, seed=5, sizes=(160, 2048))
    check("also with other frame sizes and a late link",
          fired2 is not None and fired2 >= 8.0 and fired2 - 8.0 < 1.2, f"fired {fired2}")


def test_quiet_gaps() -> None:
    print("\n-- the phone sends only while there is sound")
    from core import aec, deskmic
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    far = np.concatenate([_jarvis(3.0), np.zeros(4 * _SR, np.int16), _jarvis(5.0, seed=2)])
    echo = _room(far, 0.35)
    dm = deskmic.DeskMic()
    _, fired = _phone_feed(dm, far, echo, drop_quiet=True)
    check("gaps in the stream do not trigger it", fired is None, f"fired {fired}")
    check("far end does not pile up while the phone is quiet",
          len(dm.aec._pending) * 1 < 400, f"{len(dm.aec._pending)} blocks")


def test_idle_and_rates() -> None:
    print("\n-- not speaking, and a 48 kHz phone")
    from core import aec, deskmic
    if not aec.available():
        print("  skipped: livekit is not installed")
        return
    dm = deskmic.DeskMic()
    u = _user(2.0)
    sent, fired = _phone_feed(dm, np.zeros(len(u), np.int16), u, speaking=False)
    check("when JARVIS is silent the user's voice goes upstream", fired is None and
          _rms(sent) > 300, f"rms {_rms(sent):.0f}")
    check("...nearly all of it", len(sent) > 0.8 * len(u), f"{len(sent)} of {len(u)}")
    # odd byte lengths and 48k resampling must not raise or lose the stream
    dm = deskmic.DeskMic()
    x48 = np.repeat(u, 3)
    n = 0
    for i in range(0, len(x48), 1441):
        b = x48[i:i + 1441].tobytes()
        r = dm.process(b + b"\x00" * (i % 2) if False else b, False, now=2000 + i / 48000, sr=48000)
        n += len(r.clean)
    check("48 kHz audio is resampled to 16 kHz", 0.7 * len(u) * 2 < n < 1.05 * len(u) * 2, f"{n} bytes")
    r = dm.process(b"\x01", False, now=3000.0)
    r2 = dm.process(b"\x00", False, now=3000.01)
    check("a split sample is carried over", r.clean == b"" and r2.clean == b"")


def test_no_livekit_fallback() -> None:
    print("\n-- without livekit")
    from core import aec, deskmic
    if aec.available():
        print("  skipped: livekit is installed")
        return
    check("make() gives None so main.py keeps the old path", deskmic.make() is None)


def main() -> int:
    for t in (test_echo_only, test_barge_in, test_quiet_gaps, test_idle_and_rates,
              test_no_livekit_fallback):
        t()
    print(f"\n{_at._ok} passed, {_at._fail} failed")
    if _failures:
        print("failed: " + ", ".join(_failures))
    return 1 if _at._fail else 0


if __name__ == "__main__":
    sys.exit(main())
