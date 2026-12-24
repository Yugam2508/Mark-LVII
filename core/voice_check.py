"""
core/voice_check.py — the voice setup checklist: "is my microphone, speaker and
room actually good enough for JARVIS to hear me and not hear itself?"

WHY THIS EXISTS
    The voice stack (AEC, wake word, voiceprint, barge-in, local STT/TTS) has
    many parts, each optional and each tuned on a developer's desk. Nobody can
    tell from the outside which of them is installed, which is working and which
    is quietly doing nothing. This module runs one pass over all of them and
    returns plain results: a status, a one-line detail and — when something is
    missing — the exact command or setting that fixes it.

DESIGN
    * Every check is a function returning a `Check`. None raises: a check that
      cannot run is a SKIP/WARN with the reason, because the user is standing at
      the desk waiting for an answer, not for a traceback.
    * Real audio goes through three injectable callables (`record`, `playrec`,
      `wake_calibrate`), so tests use fakes and a machine without sounddevice
      (CI, this sandbox) degrades to "no audio device" instead of crashing.
    * Heavy optional packages are only *looked for* (importlib.util.find_spec),
      never imported, so the check itself is fast and cannot break the app.
    * The analysis (`analyse_echo`, `noise_floor`) is pure numpy so it can be
      tested against synthetic signals with a known answer.

Nothing here touches Qt; callers run it on a worker thread and show the result
through `player`.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from importlib.util import find_spec
from typing import Callable, Optional

SR = 16000

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
_ICON = {OK: "[ok]  ", WARN: "[warn]", FAIL: "[FAIL]", SKIP: "[skip]"}


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""                      # exact command / setting when not OK
    data: dict = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
#  Packages
# ─────────────────────────────────────────────────────────────────────────────
# (label, import name, pip name, what it enables, how much it matters)
PACKAGES = (
    ("sounddevice", "sounddevice", "sounddevice", "microphone and speakers", True),
    ("livekit (echo cancel)", "livekit", "livekit", "echo cancellation, interrupting by voice on speakers", False),
    ("openwakeword", "openwakeword", "openwakeword", "the 'Hey Jarvis' wake word", False),
    ("faster-whisper", "faster_whisper", "faster-whisper", "local speech recognition, stop-word backup", False),
    ("sherpa-onnx", "sherpa_onnx", "sherpa-onnx", "recognising your voice vs others", False),
    ("kokoro-onnx", "kokoro_onnx", "kokoro-onnx", "the local Kokoro voice", False),
)


def has_module(import_name: str) -> bool:
    try:
        return find_spec(import_name) is not None
    except (ImportError, ValueError):
        return False


def check_packages(installed: Optional[Callable[[str], bool]] = None) -> list[Check]:
    """One Check per optional package, with the exact pip command if missing."""
    installed = installed or has_module
    out = []
    for label, mod, pip, why, required in PACKAGES:
        if installed(mod):
            out.append(Check(label, OK, f"installed ({why})"))
        else:
            out.append(Check(label, FAIL if required else WARN, f"not installed — {why} won't work",
                             fix=f"pip install {pip}"))
    return out


# ─────────────────────────────────────────────────────────────────────────────
#  Signals and analysis (pure numpy)
# ─────────────────────────────────────────────────────────────────────────────
def _np():
    import numpy as np
    return np


def db(x: float) -> float:
    """Linear 0..1 amplitude -> dBFS (floored so silence is a number, not -inf)."""
    return 20.0 * __import__("math").log10(max(float(x), 1e-6))


def rms(x) -> float:
    """RMS of int16 audio as a 0..1 fraction of full scale."""
    np = _np()
    a = np.asarray(x, dtype=np.float32).reshape(-1)
    return float(np.sqrt(np.mean(a * a)) / 32768.0) if a.size else 0.0


def chirp(seconds: float = 1.2, sr: int = SR, level: float = 0.35):
    """A speech-band sweep (300 Hz -> 3.4 kHz) with fades, int16.

    A sweep rather than a tone because a pure tone correlates with a delayed
    copy of itself at every period, so the delay estimate would be ambiguous;
    a sweep has a single sharp cross-correlation peak. Band-limited to where
    speech lives so a small speaker reproduces it faithfully.
    """
    np = _np()
    n = int(seconds * sr)
    t = np.arange(n) / sr
    f0, f1 = 300.0, 3400.0
    phase = 2 * np.pi * (f0 * t + (f1 - f0) * t * t / (2 * seconds))
    x = np.sin(phase) * level
    fade = int(0.03 * sr)
    env = np.ones(n)
    env[:fade] = np.linspace(0, 1, fade)
    env[-fade:] = np.linspace(1, 0, fade)
    return (x * env * 32767).astype(np.int16)


def noise_floor(audio) -> dict:
    """Room noise from a few seconds of 'nobody talking'.

    Verdict bands are in dBFS of the recording as the app will hear it:
    below -55 is a quiet room, above -35 something (fan, TV, street) is loud
    enough to confuse the wake word and speech recognition.
    """
    r = rms(audio)
    d = db(r)
    peak = float(abs(_np().asarray(audio, dtype=_np().int32)).max()) if len(audio) else 0.0
    if peak < 100 and r < 1e-4:
        return {"db": d, "rms": r, "status": FAIL,
                "detail": "No signal at all — the microphone is muted, unplugged or the wrong device."}
    if d <= -55:
        status, word = OK, "quiet"
    elif d <= -42:
        status, word = OK, "normal for a room"
    elif d <= -35:
        status, word = WARN, "noisy (fan, TV or street?)"
    else:
        status, word = WARN, "very noisy — a headset will work far better than speakers"
    return {"db": round(d, 1), "rms": r, "status": status,
            "detail": f"Room noise {d:.0f} dBFS: {word}."}


def analyse_echo(far, mic, floor_rms: float, cleaned=None, sr: int = SR) -> dict:
    """What the microphone heard of our own test sound.

    far      what was played (int16, 16 kHz, same time base as `mic`)
    mic      what the microphone recorded meanwhile
    floor_rms  room noise level (0..1) measured beforehand
    cleaned  optional: the same `mic` after echo cancellation, to report the gain

    Returns heard_db (mic level above the room's noise), delay_s / confidence
    (GCC-PHAT from core.aec, the same estimator the live canceller uses),
    aec_db (how many dB the canceller removed) and a status/detail.
    """
    np = _np()
    f = np.asarray(far, dtype=np.int16).reshape(-1)
    m = np.asarray(mic, dtype=np.int16).reshape(-1)
    n = min(len(f), len(m))
    f, m = f[:n], m[:n]
    heard = rms(m)
    above = db(heard) - db(max(floor_rms, 1e-5))
    res: dict = {"heard_db": round(db(heard), 1), "above_floor_db": round(above, 1),
                 "delay_s": None, "confidence": 0.0, "aec_db": None}
    delay = None
    try:
        from core import aec
        got = aec.estimate_delay(f, m, sr)
        if got:
            delay, conf = got
            res.update(delay_s=round(delay, 3), confidence=round(conf, 1))
    except Exception:
        pass
    if cleaned is not None:
        c = np.asarray(cleaned, dtype=np.int16).reshape(-1)[:n]
        # compare the loud middle of the sweep, after the canceller has settled
        a, b = n // 4, n
        raw_l, cl_l = rms(m[a:b]), rms(c[a:b])
        res["aec_db"] = round(db(raw_l) - db(max(cl_l, 1e-6)), 1)

    if above < 6:
        res.update(status=OK, level="none",
                   detail="The microphone barely hears the speakers (headset or very quiet playback) — "
                          "nothing to cancel, interrupting by voice will be easy.")
    else:
        bits = [f"The mic hears the speakers {above:.0f} dB above room noise"]
        if delay is not None:
            bits.append(f"delay about {delay * 1000:.0f} ms")
        if res["aec_db"] is not None:
            bits.append(f"echo cancellation removes {res['aec_db']:.0f} dB")
        res["detail"] = "; ".join(bits) + "."
        if res["aec_db"] is not None:
            res["status"] = OK if res["aec_db"] >= 15 else WARN
            if res["status"] == WARN:
                res["detail"] += " That is weak — use a headset or lower the speaker volume."
        else:
            res["status"] = WARN
            res["detail"] += " Echo cancellation isn't running, so JARVIS may hear itself — see the livekit fix."
    return res


def run_canceller(far, mic, sr: int = SR):
    """Feed a recorded (far, mic) pair through the real Canceller offline and
    return the cleaned mic, or None when livekit is missing.

    Uses the canceller's `now` parameters to replay the recording on a virtual
    clock (10 ms steps), so no real time passes. The canceller measures the
    speaker-to-mic delay itself, exactly as it does live.
    """
    try:
        from core import aec
        if not aec.available():
            return None
        np = _np()
        c = aec.Canceller()
        c.set_mode("speakers")
        f = np.asarray(far, dtype=np.int16).reshape(-1)
        m = np.asarray(mic, dtype=np.int16).reshape(-1)
        n = min(len(f), len(m)) // 160 * 160
        out = []
        t0 = time.monotonic()
        for i in range(0, n, 160):
            t = t0 + i / sr
            c.feed_far(f[i:i + 160], sr, now=t)
            c.process(m[i:i + 160], now=t + 0.01)
            out.append(c.last_clean)
        if not out:
            return None
        res = np.concatenate([np.asarray(o, dtype=np.int16) for o in out if len(o)])
        return res if len(res) else None
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
#  Real audio (lazy sounddevice; every function degrades to None / error text)
# ─────────────────────────────────────────────────────────────────────────────
def record(seconds: float, device=None, sr: int = SR):
    """Record `seconds` from the mic -> int16 array, or raise."""
    import sounddevice as sd
    np = _np()
    rec = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="int16", device=device)
    sd.wait()
    return np.asarray(rec, dtype=np.int16).reshape(-1)


def playrec(signal, in_device=None, out_device=None, sr: int = SR, tail: float = 0.6):
    """Play `signal` through the speakers while recording the mic -> mic array.

    Plays at 16 kHz and lets PortAudio resample; `tail` keeps recording after
    the sound ends so the room's reverb and the speaker latency are captured.
    """
    import sounddevice as sd
    np = _np()
    pad = np.concatenate([np.asarray(signal, dtype=np.int16), np.zeros(int(tail * sr), dtype=np.int16)])
    rec = sd.playrec(pad.reshape(-1, 1), samplerate=sr, channels=1, dtype="int16",
                     device=(in_device, out_device))
    sd.wait()
    return np.asarray(rec, dtype=np.int16).reshape(-1)


def audio_available() -> bool:
    return has_module("sounddevice")


# ─────────────────────────────────────────────────────────────────────────────
#  The individual checks
# ─────────────────────────────────────────────────────────────────────────────
def check_devices(get_input: Optional[Callable[[], str]] = None,
                  get_output: Optional[Callable[[], str]] = None,
                  override: str = "auto", phone_mic: bool = False) -> list[Check]:
    """Which mic and speakers, and what kind of output that is."""
    try:
        from memory import config_manager as cm
        get_input = get_input or cm.get_input_device
        get_output = get_output or cm.get_output_device
    except Exception:
        get_input = get_input or (lambda: "")
        get_output = get_output or (lambda: "")
    from core import audio_devices as ad
    try:
        mic, out = get_input() or "", get_output() or ""
    except Exception:
        mic, out = "", ""
    kind = ad.classify_output(out, override)
    mic_label = "phone (desk mic)" if phone_mic else (mic or "system default microphone")
    out_label = out or "system default speakers"
    checks = [Check("Microphone", OK, mic_label)]
    notes = {"headset": "headset: no echo, interrupting is easy",
             "speakerphone": "speakerphone: cancels its own echo, best for a desk",
             "speakers": "speakers: JARVIS must cancel its own echo (needs livekit)"}
    status = OK if kind != "speakers" else WARN
    fix = "" if kind != "speakers" else "pip install livekit  (and run the echo test below)"
    checks.append(Check("Speakers", status, f"{out_label} — {notes[kind]}", fix=fix, data={"kind": kind}))
    return checks


def check_noise(rec: Optional[Callable[[float], object]] = None, seconds: float = 3.0) -> Check:
    if rec is None:
        if not audio_available():
            return Check("Room noise", SKIP, "no audio device here (sounddevice not installed)",
                         fix="pip install sounddevice")
        rec = lambda s: record(s, _device_or_none("in"))      # noqa: E731
    try:
        res = noise_floor(rec(seconds))
    except Exception as e:
        return Check("Room noise", FAIL, f"could not record: {e}")
    return Check("Room noise", res["status"], res["detail"], data=res)


def _device_or_none(which: str):
    try:
        from core import audio_devices as ad
        from memory import config_manager as cm
        name = cm.get_input_device() if which == "in" else cm.get_output_device()
        return ad.resolve(name, "input" if which == "in" else "output") if name else None
    except Exception:
        return None


def check_echo(floor_rms: float, play_rec: Optional[Callable] = None, kind: str = "speakers",
               use_aec: bool = True) -> Check:
    """Play a sweep through the speakers; measure what the mic hears, with and
    without the echo canceller, and the speaker-to-mic delay."""
    if kind in ("headset",):
        return Check("Echo test", SKIP, "headset: the mic can't hear the speakers, nothing to test")
    if play_rec is None:
        if not audio_available():
            return Check("Echo test", SKIP, "no audio device here (sounddevice not installed)",
                         fix="pip install sounddevice")
        play_rec = lambda sig: playrec(sig, _device_or_none("in"), _device_or_none("out"))  # noqa: E731
    sig = chirp()
    try:
        mic = play_rec(sig)
    except Exception as e:
        return Check("Echo test", FAIL, f"could not play and record: {e}")
    np = _np()
    far = np.concatenate([sig, np.zeros(max(0, len(mic) - len(sig)), dtype=np.int16)])
    cleaned = run_canceller(far, mic) if use_aec else None
    res = analyse_echo(far, mic, floor_rms, cleaned)
    return Check("Echo test", res["status"], res["detail"], data=res,
                 fix="" if res["status"] == OK else "Use a headset/speakerphone, lower the speaker volume, "
                                                    "or pip install livekit")


def check_wake(calibrate: Optional[Callable[[], dict]] = None) -> Check:
    if not has_module("openwakeword"):
        return Check("Wake word", WARN, "openwakeword not installed — only push-to-talk or phone wake",
                     fix="pip install openwakeword")
    try:
        from core import wake_word as ww
        if calibrate is None:
            if not audio_available():
                return Check("Wake word", SKIP, "no audio device to measure with")
            calibrate = lambda: ww.calibrate(6.0)              # noqa: E731
        res = calibrate()
    except Exception as e:
        return Check("Wake word", WARN, f"could not measure: {e}")
    if "error" in res:
        return Check("Wake word", WARN, res["error"])
    status = OK if res.get("peak", 0) < 0.3 else WARN
    return Check("Wake word", status, res["message"], data=res,
                 fix=f"set Threshold override to {res['suggested_threshold']:.2f} (⚙ → WAKE WORD)")


def check_voiceprint(sid=None) -> Check:
    if sid is None:
        from core import speaker_id as sid
    if not sid.available():
        return Check("Voiceprint", WARN, "sherpa-onnx not installed — can't tell your voice from others'",
                     fix="pip install sherpa-onnx")
    if not sid.is_enrolled():
        return Check("Voiceprint", WARN, "not enrolled yet", fix="say 'Jarvis, learn my voice'")
    return Check("Voiceprint", OK, "enrolled — say something and ask 'is that me?' for a live check")


def check_speed() -> Check:
    """How long the last spoken replies took, from the end of your sentence to the first sound."""
    from core import voice_rules
    ms = sorted(voice_rules.reply_times)
    if not ms:
        return Check("Reply speed", SKIP, "nothing measured yet — ask me something by voice first"
                     + ("" if voice_rules.installed() else " (needs faster-whisper)"),
                     fix="" if voice_rules.installed() else "pip install faster-whisper")
    mid = ms[len(ms) // 2]
    return Check("Reply speed", OK if mid < 2500 else WARN,
                 f"first word {mid / 1000:.1f} s after you stop (last {len(ms)} replies, "
                 f"{ms[0] / 1000:.1f}-{ms[-1] / 1000:.1f} s)",
                 fix="say 'answer faster' to lower the patience, or check the internet connection",
                 data={"median_ms": mid})


def check_settings() -> Check:
    """Brevity, patience, addressee mode, quiet hours, volume — one line each."""
    parts, data = [], {}
    try:
        from core import manners
        m = manners.settings()
        parts += [f"brevity {m['verbosity']}", f"patience {m['patience']}"]
        data.update(verbosity=m["verbosity"], patience=m["patience"])
    except Exception:
        pass
    try:
        from core import addressee
        a = addressee.settings()
        parts.append(f"who-I'm-talking-to {a['mode']}")
        data["addressee"] = a["mode"]
    except Exception:
        pass
    try:
        from core import voicectl
        v = voicectl.settings()
        q = (f"quiet hours {v['quiet_start']}-{v['quiet_end']}" if v["quiet_hours"] else "quiet hours off")
        parts += [q, f"volume x{v['gain']:.2f}", f"speed x{v['speed']:.2f}"]
        data.update(gain=v["gain"], speed=v["speed"], quiet_hours=v["quiet_hours"])
    except Exception:
        pass
    return Check("Settings", OK if parts else SKIP, ", ".join(parts) or "settings unavailable", data=data)


# ─────────────────────────────────────────────────────────────────────────────
#  The whole checklist
# ─────────────────────────────────────────────────────────────────────────────
def run_all(*, deep: bool = True, hooks: Optional[dict] = None,
            on_progress: Optional[Callable[[str], None]] = None) -> list[Check]:
    """Run every check in order. `deep` includes the ones that make sound
    (noise, echo, wake calibration); `hooks` replaces the real audio/IO with
    fakes: record, play_rec, calibrate, installed, get_input, get_output, sid.
    Never raises."""
    h = hooks or {}
    say = on_progress or (lambda _m: None)
    out: list[Check] = []

    def add(fn, *a, **k):
        try:
            r = fn(*a, **k)
            out.extend(r if isinstance(r, list) else [r])
        except Exception as e:                                  # a check must never kill the report
            out.append(Check(getattr(fn, "__name__", "check"), WARN, f"check failed: {e}"))

    say("Checking devices…")
    add(check_devices, h.get("get_input"), h.get("get_output"))
    kind = (out[-1].data.get("kind") if out and out[-1].data else "speakers") or "speakers"
    say("Checking installed packages…")
    add(check_packages, h.get("installed"))
    floor = 0.003
    if deep:
        say("Listening to the room, stay quiet…")
        add(check_noise, h.get("record"))
        noise = out[-1]
        if noise.data.get("rms"):
            floor = max(1e-5, noise.data["rms"])
        say("Playing a test sound…")
        add(check_echo, floor, h.get("play_rec"), kind)
        say("Measuring the wake word…")
        add(check_wake, h.get("calibrate"))
    add(check_voiceprint, h.get("sid"))
    add(check_speed)
    add(check_settings)
    return out


def render(checks: list[Check]) -> str:
    """The detailed panel text."""
    lines = ["VOICE CHECK", ""]
    for c in checks:
        lines.append(f"{_ICON.get(c.status, '[?]')} {c.name}: {c.detail}")
        if c.fix and c.status != OK:
            lines.append(f"         fix: {c.fix}")
    n_bad = sum(c.status in (WARN, FAIL) for c in checks)
    lines += ["", ("Everything looks good." if not n_bad else f"{n_bad} thing(s) to look at."),
              "See docs/VOICE.md for what each fix means."]
    return "\n".join(lines)


def summary(checks: list[Check], name: str = "") -> str:
    """A short sentence for speech: how many are fine and the one or two that
    matter most (failures first), never a list of everything."""
    bad = [c for c in checks if c.status == FAIL] + [c for c in checks if c.status == WARN]
    who = f"{name}, " if name else ""
    if not bad:
        return f"{who}your voice setup looks good."
    top = bad[:2]
    first = "; ".join(f"{c.name}: {c.detail.split(' — ')[0].rstrip('.')}" for c in top)
    more = f" Plus {len(bad) - 2} more on screen." if len(bad) > 2 else " Details are on screen."
    return f"{who}{len(bad)} thing{'s' if len(bad) != 1 else ''} to fix. {first}.{more}"


# ─────────────────────────────────────────────────────────────────────────────
#  The guided wizard — a small state machine, one step per spoken turn
# ─────────────────────────────────────────────────────────────────────────────
STEPS = ("mic", "echo", "wake", "voice", "interrupt", "finish")

PROMPTS = {
    "mic": "Step 1 of 5, microphone. Say a sentence now and I'll check the level. Say 'go' when ready, or 'skip'.",
    "echo": "Step 2 of 5, echo. I'll play a short sweep through the speakers, so stay quiet for four seconds. "
            "Say 'go', or 'skip'.",
    "wake": "Step 3 of 5, wake word. Stay quiet for six seconds while I listen to the room. Say 'go', or 'skip'.",
    "voice": "Step 4 of 5, your voice. I'll listen for about 25 seconds while you talk normally. Say 'go', or 'skip'.",
    "interrupt": "Step 5 of 5, interrupting. I'll read a long sentence; say 'stop' in the middle and tell me "
                 "whether I stopped. Say 'go', or 'skip'.",
    "finish": "That's everything.",
}


class Wizard:
    """Walks the steps; each `go` runs the current step through the runner it
    was given, each `skip` moves on. Pure state — the plugin supplies runners
    and decides threading, so this is trivially testable."""

    def __init__(self, runners: dict[str, Callable[[], tuple]]):
        self.runners = runners
        self.i = 0
        self.results: dict[str, tuple] = {}
        self.skipped: list[str] = []

    @property
    def step(self) -> str:
        return STEPS[min(self.i, len(STEPS) - 1)]

    @property
    def done(self) -> bool:
        return self.i >= len(STEPS) - 1

    def prompt(self) -> str:
        return PROMPTS[self.step]

    def skip(self) -> str:
        if not self.done:
            self.skipped.append(self.step)
            self.i += 1
        return self.prompt()

    def go(self) -> tuple[bool, str]:
        """Run the current step (blocking — call from a worker thread), record
        the result and move on. -> (ok, message)."""
        if self.done:
            return True, self.prompt()
        step = self.step
        try:
            ok, msg = self.runners[step]()
        except Exception as e:
            ok, msg = False, f"that step failed: {e}"
        self.results[step] = (ok, msg)
        self.i += 1
        return ok, msg

    def summary(self) -> str:
        lines = ["VOICE SETUP", ""]
        for s in STEPS[:-1]:
            if s in self.results:
                ok, msg = self.results[s]
                lines.append(f"{'[ok]  ' if ok else '[warn]'} {s}: {msg}")
            elif s in self.skipped:
                lines.append(f"[skip] {s}: skipped")
            else:
                lines.append(f"[    ] {s}: not reached")
        return "\n".join(lines)
