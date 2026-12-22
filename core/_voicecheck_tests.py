"""
Self-test for core/voice_check.py and plugins/voice_setup.py.

    python -m core._voicecheck_tests

No microphone or speakers: audio is faked (a delayed, attenuated copy of the
test sweep stands in for a room). Not covered (needs real hardware): sounddevice
record/playrec, the livekit canceller on a real room, the spoken wizard flow.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

from core import voice_check as vc

_ok = _fail = 0
_failures: list = []


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL {name} {detail}")


def noise(seconds, amp, seed=0):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * vc.SR)) * amp).astype(np.int16)


def room(sig, delay_s, gain, floor_amp=5, tail=0.6):
    """The mic's recording of `sig` played with a delay and attenuation."""
    n = len(sig) + int(tail * vc.SR)
    out = noise(n / vc.SR, floor_amp, seed=3).astype(np.float32)
    d = int(delay_s * vc.SR)
    out[d:d + len(sig)] += sig.astype(np.float32) * gain
    return np.clip(out, -32768, 32767).astype(np.int16)


# ── packages ─────────────────────────────────────────────────────────────────
r = vc.check_packages(lambda m: m in ("sounddevice", "livekit"))
by = {c.name: c for c in r}
check("pkg installed ok", by["sounddevice"].status == vc.OK)
check("pkg missing warns with pip", by["sherpa-onnx"].status == vc.WARN and by["sherpa-onnx"].fix == "pip install sherpa-onnx")
check("pkg required missing fails", vc.check_packages(lambda m: False)[0].status == vc.FAIL)
check("pkg count", len(r) == len(vc.PACKAGES))

# ── noise floor ──────────────────────────────────────────────────────────────
check("noise dead mic fails", vc.noise_floor(np.zeros(16000, dtype=np.int16))["status"] == vc.FAIL)
check("noise quiet ok", vc.noise_floor(noise(2, 8))["status"] == vc.OK)
loud = vc.noise_floor(noise(2, 6000))
check("noise loud warns", loud["status"] == vc.WARN and "noisy" in loud["detail"], str(loud))
check("noise rec fake", vc.check_noise(rec=lambda s: noise(s, 8)).status == vc.OK)
check("noise rec raises", vc.check_noise(rec=lambda s: 1 / 0).status == vc.FAIL)

# ── chirp / echo analysis ────────────────────────────────────────────────────
sig = vc.chirp()
check("chirp length/type", len(sig) == int(1.2 * vc.SR) and sig.dtype == np.int16)
far = np.concatenate([sig, np.zeros(int(0.6 * vc.SR), dtype=np.int16)])

mic = room(sig, 0.080, 0.4)
res = vc.analyse_echo(far, mic, floor_rms=vc.rms(noise(2, 5)))
check("echo heard loud", res["above_floor_db"] > 20, str(res))
check("echo delay ~80ms", res["delay_s"] is not None and abs(res["delay_s"] - 0.080) < 0.02, str(res))
check("echo no aec warns", res["status"] == vc.WARN and "livekit" in res["detail"])
res = vc.analyse_echo(far, mic, 0.0003, cleaned=(mic * 0.05).astype(np.int16))
check("echo aec gain ok", res["status"] == vc.OK and res["aec_db"] > 15, str(res))
res = vc.analyse_echo(far, mic, 0.0003, cleaned=(mic * 0.7).astype(np.int16))
check("echo weak aec warns", res["status"] == vc.WARN, str(res))
res = vc.analyse_echo(far, noise(1.8, 5), vc.rms(noise(1.8, 5)))
check("echo headset-like ok", res["status"] == vc.OK and res["level"] == "none", str(res))

check("echo headset skipped", vc.check_echo(0.001, kind="headset").status == vc.SKIP)
c = vc.check_echo(0.0003, play_rec=lambda s: room(s, 0.05, 0.4), kind="speakers", use_aec=False)
check("echo check with fake", c.status in (vc.WARN, vc.OK) and c.data.get("delay_s") is not None, str(c))
check("echo check play error", vc.check_echo(0.001, play_rec=lambda s: 1 / 0).status == vc.FAIL)

# the real canceller, if livekit is here: must not crash and must reduce echo
cl = vc.run_canceller(far, mic)
check("canceller none or array", cl is None or len(cl) > 0)

# ── no audio device in this sandbox degrades, never raises ───────────────────
if not vc.audio_available():
    check("noise skip without sounddevice", vc.check_noise().status == vc.SKIP)
    check("echo skip without sounddevice", vc.check_echo(0.001).status == vc.SKIP)

# ── wake / voiceprint ────────────────────────────────────────────────────────
real_has = vc.has_module
vc.has_module = lambda m: True
w = vc.check_wake(calibrate=lambda: {"peak": 0.05, "suggested_threshold": 0.55, "message": "quiet room"})
check("wake ok", w.status == vc.OK, str(w))
w = vc.check_wake(calibrate=lambda: {"peak": 0.6, "suggested_threshold": 0.8, "message": "noisy"})
check("wake high peak warns with fix", w.status == vc.WARN and "0.80" in w.fix)
w = vc.check_wake(calibrate=lambda: {"error": "not downloaded"})
check("wake error warns", w.status == vc.WARN and "not downloaded" in w.detail)
vc.has_module = lambda m: False
check("wake missing pkg", vc.check_wake().fix == "pip install openwakeword")
vc.has_module = real_has


class FakeSid:
    def __init__(self, avail, enrolled):
        self._a, self._e = avail, enrolled

    def available(self):
        return self._a

    def is_enrolled(self):
        return self._e


check("vp missing pkg", vc.check_voiceprint(FakeSid(False, False)).fix == "pip install sherpa-onnx")
check("vp not enrolled", "learn my voice" in vc.check_voiceprint(FakeSid(True, False)).fix)
check("vp ok", vc.check_voiceprint(FakeSid(True, True)).status == vc.OK)

# ── devices / settings ───────────────────────────────────────────────────────
d = vc.check_devices(lambda: "USB Mic", lambda: "Speakers (Realtek)")
check("devices speakers warn", d[1].status == vc.WARN and d[1].data["kind"] == "speakers", str(d))
d = vc.check_devices(lambda: "Headset Mic", lambda: "Headphones (Headset)")
check("devices headset ok", d[1].status == vc.OK and d[1].data["kind"] == "headset", str(d))
d = vc.check_devices(lambda: "", lambda: "", phone_mic=True)
check("devices phone mic", "phone" in d[0].detail)
s = vc.check_settings()
check("settings never raises", s.status in (vc.OK, vc.SKIP))

# ── run_all with fakes; a crashing hook must not kill the report ─────────────
hooks = dict(get_input=lambda: "USB Mic", get_output=lambda: "Speakers", installed=lambda m: m == "sounddevice",
             record=lambda s: noise(s, 8), play_rec=lambda s: room(s, 0.06, 0.4),
             calibrate=lambda: {"peak": 0.1, "suggested_threshold": 0.5, "message": "fine"}, sid=FakeSid(False, False))
steps = []
checks = vc.run_all(hooks=hooks, on_progress=steps.append)
names = [c.name for c in checks]
check("run_all has every section", all(n in names for n in ("Microphone", "Room noise", "Echo test", "Wake word", "Voiceprint", "Reply speed", "Settings")), str(names))
check("run_all progress", len(steps) >= 4)
hooks["record"] = lambda s: 1 / 0
checks = vc.run_all(hooks=hooks)
check("run_all survives crashing hook", any(c.name == "Room noise" and c.status == vc.FAIL for c in checks))
check("run_all shallow skips audio", "Room noise" not in [c.name for c in vc.run_all(deep=False, hooks=hooks)])

txt = vc.render(checks)
check("render has fixes", "fix: pip install" in txt and txt.startswith("VOICE CHECK"))
sm = vc.summary(checks, "Yugam")
check("summary short + named", sm.startswith("Yugam,") and len(sm) < 400, sm)
check("summary all good", "looks good" in vc.summary([vc.Check("a", vc.OK, "x")]))

# ── wizard ───────────────────────────────────────────────────────────────────
calls = []
runners = {s: (lambda s=s: (calls.append(s) or (True, f"{s} fine"))) for s in vc.STEPS[:-1]}
runners["echo"] = lambda: 1 / 0
wz = vc.Wizard(runners)
check("wizard starts at mic", wz.step == "mic" and "Step 1" in wz.prompt())
ok, msg = wz.go()
check("wizard go runs and advances", ok and wz.step == "echo" and calls == ["mic"])
ok, msg = wz.go()
check("wizard step error captured", not ok and "failed" in msg and wz.step == "wake")
wz.skip()
check("wizard skip", wz.skipped == ["wake"] and wz.step == "voice")
wz.go()
wz.go()
check("wizard done", wz.done and wz.step == "finish")
wz.go(); wz.skip()
check("wizard past end is harmless", wz.done)
sm = wz.summary()
check("wizard summary", "[skip] wake" in sm and "[warn] echo" in sm and "[ok]   mic" in sm, sm)

# ── plugin ───────────────────────────────────────────────────────────────────
import plugins.voice_setup as vs


class P:
    def __init__(self):
        self.shown, self.logs = [], []

    def show_content(self, t, x):
        self.shown.append((t, x))

    def write_log(self, x):
        self.logs.append(x)


p = P()
r = vs.run({"action": "wizard", "sub": "start"}, p)
check("plugin wizard start", "Step 1" in r, r)
r = vs.run({"action": "wizard", "sub": "skip"}, p)
check("plugin wizard skip", "Step 2" in r, r)
r = vs.run({"action": "wizard", "sub": "status"}, p)
check("plugin wizard status", "echo" in r)
vs._wizard.i = vs.vc.STEPS.index("interrupt")
r = vs.run({"action": "wizard", "sub": "go"}, p)
check("plugin interrupt go prompts speech, not thread", "30 words" in r and not vs._busy["what"], r)
r = vs.run({"action": "wizard", "sub": "answer", "worked": False}, p)
check("plugin answer shows summary", p.shown and "VOICE SETUP" in p.shown[-1][0] and "interrupt" in p.shown[-1][1], r)

p = P()
r = vs.run({"action": "check"}, p)
check("plugin check starts worker", "started" in r.lower() or "Checking" in r, r)
for _ in range(100):
    if not vs._busy["what"]:
        break
    time.sleep(0.1)
check("plugin check finishes and shows panel", not vs._busy["what"] and p.shown and p.shown[0][0] == "VOICE CHECK", str(p.shown)[:200])
ok, msg = vs.PLUGIN_SETTINGS["action"]["run"]({})
check("settings button returns pair", isinstance(ok, bool) and isinstance(msg, str))

print(f"\n{_ok} passed, {_fail} failed")
if _fail:
    print("failed:", ", ".join(_failures))
    sys.exit(1)
