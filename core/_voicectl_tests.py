"""
Self-test for core/voicectl.py, plugins/voice_control.py and the pipeline hooks
(repeat-that, slow-tool filler, pace).

    python -m core._voicectl_tests

No microphone, network or model; the config is an in-memory dict. Not covered
(needs a real session): main.py's playback loop applying gain and feeding the
cache, and whether Gemini Live follows the "speak slower" instruction.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_ok = _fail = 0
_failures: list = []
STORE: dict = {}


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        _failures.append(name)
        print(f"  FAIL {name} {detail}")


def fake_config(values=None):
    import memory.config_manager as cm
    STORE.clear()
    STORE.update(values or {})
    cm.get_plugin_config = lambda ns: dict(STORE) if ns == "voicectl" else {}

    def _save(ns, vals):
        if ns == "voicectl":
            STORE.update(vals)
    cm.save_plugin_config = _save
    from core import voicectl
    voicectl.invalidate()


def at(h, m=0, day=10):
    return datetime(2026, 12, day, h, m)


def test_window_and_override():
    from core import voicectl as v
    check("23:30 quiet", v.in_window(at(23, 30), "23:00", "07:00"))
    check("03:00 quiet", v.in_window(at(3), "23:00", "07:00"))
    check("07:00 not quiet", not v.in_window(at(7), "23:00", "07:00"))
    check("noon not quiet", not v.in_window(at(12), "23:00", "07:00"))
    check("same-day window", v.in_window(at(13), "12:00", "14:00") and not v.in_window(at(15), "12:00", "14:00"))
    check("equal bounds = never", not v.in_window(at(1), "07:00", "07:00"))
    check("garbage time -> default", v.in_window(at(2), "xx", "yy"))
    fake_config()
    check("clock drives it", v.quiet_active(at(2)) and not v.quiet_active(at(12)))
    v.set_quiet(False, now=at(1))        # "quiet mode off" at 1 a.m.
    check("off holds at 1:01", not v.quiet_active(at(1, 1)))
    check("off ends at 07:00, back on clock next night",
          v.quiet_active(at(23, 30)))
    fake_config()
    v.set_quiet(True, now=at(12))        # noon
    check("on at noon", v.quiet_active(at(12, 5)))
    check("on lasts until 07:00 only", not v.quiet_active(at(8, day=11)))
    fake_config({"quiet_hours": False})
    check("disabled: no clock quiet", not v.quiet_active(at(2)))
    fake_config()
    check("seconds until end", abs(v.seconds_until_quiet_ends(at(5), v.settings()) - 7200) < 1)
    check("gain halves when quiet", abs(v.effective_gain(v.settings(), at(2)) - 0.5) < 1e-6
          and abs(v.effective_gain(v.settings(), at(12)) - 1.0) < 1e-6)


def test_the_moment():
    from core import moment, voicectl as v
    from plugins import voice_control as vc
    fake_config()
    cfg = v.settings()
    g = lambda now, *cues: round(v.effective_gain(v.settings(), now, frozenset(cues)), 3)
    check("a whisper is answered quietly", g(at(12), "whisper") == 0.5)
    check("at night it isn't halved twice", g(at(2), "whisper") == 0.5)
    check("a noisy place gets it louder, not at night", g(at(12), "noisy") == 1.5 and g(at(2), "noisy") == 0.5)
    check("a hurry changes no volume", g(at(12), "rushed") == 1.0)
    check("the model is told to fit in", "[THE MOMENT]" in v.prompt_block(cfg, at(12)))
    out = vc.run({"action": "fit", "on": False})
    check("speak normally", "done" in out and not v.settings()["fit"], out)
    check("...ends all of it, at night too", g(at(12), "whisper") == g(at(12), "noisy") == g(at(2)) == 1.0
          and "[THE MOMENT]" not in v.prompt_block(now=at(2)) and "[QUIET MODE]" not in v.prompt_block(now=at(2)))
    check("...but announcements still wait for morning", v.quiet_active(at(2)))
    v.set_quiet(True, now=at(12))
    check("quiet mode asked for still counts", g(at(12, 5)) == 0.5)
    vc.run({"action": "fit", "on": False})
    check("...until 'speak normally'", g(at(12, 5)) == 1.0)
    vc.run({"action": "fit", "on": True})
    check("and back", v.settings()["fit"] and g(at(12), "whisper") == 0.5)
    check("fit needs on or off", "?" in vc.run({"action": "fit"}))
    fake_config({"quiet_hours": False})
    old, moment.ear = moment.ear, moment.Ear()
    try:
        check("nothing to say at first", v.moment_news() == "" and v.current_gain() == 1.0)
        moment.ear._at, moment.ear._whisper = moment.ear._clock(), True
        check("the volume follows at once", v.current_gain() == 0.5)
        check("the model hears of it once", "whispering" in v.moment_news() and v.moment_news() == "")
        check("an engine that reads is told each time", "whispering" in v.moment_now())
        v.save({"fit": False})
        check("speak normally in the middle of it", "usual" in v.moment_news() and v.moment_now() == "" and v.current_gain() == 1.0)
    finally:
        moment.ear = old


def test_steps_and_gain():
    from core import voicectl as v
    check("faster steps up", v.step(1.0, +1) == 1.15 and v.step(1.3, +1) == 1.3)
    check("slower steps down", v.step(1.0, -1) == 0.88 and v.step(0.75, -1) == 0.75)
    check("louder/quieter", v.step_gain(1.0, +1) == 1.25 and v.step_gain(1.0, -1) == 0.85)
    import struct
    pcm = struct.pack("<4h", 1000, -1000, 30000, -30000)
    out = struct.unpack("<4h", v.apply_gain(pcm, 0.5))
    check("gain halves", out[:2] == (500, -500), str(out))
    out = struct.unpack("<4h", v.apply_gain(pcm, 2.0))
    check("louder never wraps", 32000 < out[2] <= 32767 and -32768 <= out[3] < -32000 and out[:2] == (2000, -2000), str(out))
    check("unity untouched", v.apply_gain(pcm, 1.0) is pcm)


def test_apply_speed():
    from core import voicectl as v

    class Kokoro:
        speed = 0.9

    class Edge:
        rate = "-10%"

    class Sapi:
        rate = 2

    class Nothing:
        pass
    k, e, s = Kokoro(), Edge(), Sapi()
    v.apply_speed(k, 1.15); v.apply_speed(e, 1.15); v.apply_speed(s, 1.15)
    check("kokoro multiplies", abs(k.speed - 0.9 * 1.15) < 1e-6, str(k.speed))
    check("edge percent", e.rate == "+5%", e.rate)
    check("sapi steps", s.rate == 3, str(s.rate))
    v.apply_speed(k, 1.0); v.apply_speed(e, 1.0); v.apply_speed(s, 1.0)
    check("normal restores the user's own setting",
          abs(k.speed - 0.9) < 1e-6 and e.rate == "-10%" and s.rate == 2)
    v.apply_speed(Nothing(), 1.3); v.apply_speed(None, 1.3)
    check("unknown voice is left alone", True)


def test_repeat_phrases():
    from core import voicectl as v
    for t in ["repeat that", "Say that again.", "What did you say?", "Jarvis, repeat that please",
              "could you repeat that", "come again", "what", "I didn't catch that", "one more time"]:
        check(f"repeat: {t}", v.is_repeat_phrase(t))
    for t in ["what is the weather", "repeat the alarm every day", "say hello again to mum",
              "what time is it", "", "play that again on spotify"]:
        check(f"not repeat: {t}", not v.is_repeat_phrase(t))


def test_cache():
    from core import voicectl as v
    c = v.ReplyCache()
    c.add(b"aa"); c.add(b"bb")
    check("nothing until the reply ends", c.last() == b"")
    c.end()
    check("reply stored", c.last() == b"aabb")
    c.add(b"cc"); c.end()
    check("new reply replaces", c.last() == b"cc")
    c.expect_replay(4)
    c.add(b"cc")                 # the replay coming back through playback
    c.end()
    check("replay is not re-recorded", c.last() == b"cc")
    c.add(b"zz"); c.end()
    check("after a replay the cache records again", c.last() == b"zz")
    c.add(b"x" * (c.max_bytes + 100)); c.end()
    check("bounded", len(c.last()) <= c.max_bytes + 100 and len(c.last()) >= c.max_bytes)
    # replay wiring
    got = []
    v.set_player(got.append)
    v.cache.clear()
    check("nothing to repeat", not v.replay())
    v.cache.add(b"hello"); v.cache.end()
    check("replay plays", v.replay() and got == [b"hello"])
    check("try_repeat only on the phrase", v.try_repeat("repeat that") and not v.try_repeat("weather"))
    v.set_player(None)
    check("no player, no replay", not v.replay())
    v.cache.clear()


def test_prompt_and_plugin():
    from core import voicectl as v
    fake_config({"speed": 1.3})
    b = v.prompt_block(now=at(12))
    check("prompt names the pace", "much faster" in b and "QUIET" not in b)
    check("prompt has quiet block at night", "[QUIET MODE]" in v.prompt_block(now=at(2)))
    import plugins.voice_control as p
    fake_config()
    r = p.run({"action": "speed", "direction": "faster"})
    check("plugin faster saves", STORE.get("speed") == 1.15, r)
    p.run({"action": "speed", "direction": "normal"})
    check("plugin normal", STORE.get("speed") == 1.0)
    p.run({"action": "volume", "direction": "quieter"})
    check("plugin quieter", STORE.get("gain") == 0.85)
    r = p.run({"action": "quiet_mode", "on": True})
    check("plugin quiet on", STORE.get("quiet_override") == "on" and "short" in r, r)
    check("plugin ask on bad input", "?" in p.run({"action": "speed"}))
    got = []
    v.set_player(got.append)
    v.cache.clear()
    check("plugin repeat with nothing fails", "repeat" in p.run({"action": "repeat"}).lower())
    v.cache.add(b"hi"); v.cache.end()
    r = p.run({"action": "repeat"})
    check("plugin repeat replays + silences model", got == [b"hi"] and "[SILENT]" in r, r)
    v.set_player(None)
    v.cache.clear()
    check("status never raises", "voice_control" in p.run({"action": "status"}))


class TTS:
    caps = {}
    speed = 1.0

    def __init__(self):
        self.said = []

    async def speak(self, text, voice="", language=""):
        self.said.append((text, self.speed))
        yield b"\x00\x01" * 16


class STT:
    caps = {}
    detected_language = "en"

    async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
        return "repeat that"


class LLM:
    caps = {"tools": True, "tool_format": "openai", "vision": False}

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools=None, **kw):
        self.calls += 1
        yield {"text": "ok."}


async def test_engine():
    from core import voicectl as v
    from providers.engine_pipeline import PipelineEngine
    fake_config({"speed": 1.15, "tool_filler_after_s": 0.05})
    llm, tts = LLM(), TTS()
    eng = PipelineEngine(llm, stt=STT(), tts=tts, config=type("C", (), {"system_instruction": "x", "tools": []})())

    await eng._speak("Hello there.")
    check("pace reaches the voice", abs(tts.said[-1][1] - 1.15) < 1e-6, str(tts.said))

    # repeat-that: no model call
    got = []
    v.set_player(got.append)
    v.cache.add(b"last answer"); v.cache.end()
    eng._mic, eng._mic_bytes = [b"\x00\x00" * 160], 320
    txt = await eng.flush_microphone(16000, text="repeat that")
    await asyncio.sleep(0.05)
    check("repeat replays without asking the model", got == [b"last answer"] and llm.calls == 0,
          f"{got} {llm.calls}")
    eng._mic, eng._mic_bytes = [b"\x00\x00" * 160], 320
    v.cache.clear()
    await eng.flush_microphone(16000, text="repeat that")
    await asyncio.sleep(0.05)
    check("nothing cached falls through to the model", llm.calls == 1, str(llm.calls))
    v.set_player(None)

    # slow tool filler
    tts.said.clear()
    eng._awaiting = {"1": "slow_tool"}
    eng._start_tool_filler({"1"})
    await asyncio.sleep(0.2)
    check("slow tool: one short line", len(tts.said) == 1 and tts.said[0][0] in v.TOOL_FILLERS, str(tts.said))
    tts.said.clear()
    eng._awaiting = {"2": "fast_tool"}
    eng._start_tool_filler({"2"})
    eng._awaiting.clear()                      # the result came back in time
    await asyncio.sleep(0.2)
    check("fast tool: silent", not tts.said)
    eng._awaiting = {"3": "t"}
    eng._start_tool_filler({"3"})
    await eng._speak_lock.acquire()            # already talking
    await asyncio.sleep(0.2)
    eng._speak_lock.release()
    check("not while talking", not tts.said)
    STT.detected_language = "tr"
    eng._awaiting = {"4": "t"}
    eng._start_tool_filler({"4"})
    await asyncio.sleep(0.2)
    STT.detected_language = "en"
    check("English only", not tts.said)
    fake_config({"tool_filler": False})
    eng._awaiting = {"5": "t"}
    eng._start_tool_filler({"5"})
    await asyncio.sleep(0.2)
    check("setting turns it off", not tts.said)
    fake_config()


async def main() -> int:
    print("voicectl self-test")
    test_window_and_override()
    test_steps_and_gain()
    test_apply_speed()
    test_repeat_phrases()
    test_cache()
    test_prompt_and_plugin()
    await test_engine()
    print(f"\n{_ok} passed, {_fail} failed")
    for n in _failures:
        print("   -", n)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
