"""
Self-test for core/manners.py, core/stop_words.py and the interrupt follow-through
in providers/engine_pipeline.py.

    python -m core._manners_tests

No microphone, network or model: the language model, voice and recogniser are
fakes. Not covered (needs a real session): main.py's own Live receive loop and
the Gemini server's behaviour; the rule it follows is replayed here by `Main`.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


def with_settings(values):
    """Run manners against an in-memory config instead of the user's file."""
    from core import manners
    import memory.config_manager as cm
    cm.get_plugin_config = lambda ns: dict(values) if ns == manners.NAMESPACE else {}


def test_settings_and_name():
    from core import manners
    with_settings({})
    s = manners.settings()
    check("defaults: brief + patient + one voice",
          s["verbosity"] == "brief" and s["patience"] == "patient" and s["keep_one_voice"])
    with_settings({"verbosity": "chatty", "patience": "x", "announce_quiet_s": "abc",
                   "keep_one_voice": "off"})
    s = manners.settings()
    check("bad values fall back", s["verbosity"] == "brief" and s["patience"] == "patient"
          and s["announce_quiet_s"] == 2.0 and s["keep_one_voice"] is False, str(s))
    cfg = manners.DEFAULTS
    check("name: setting beats config", manners.user_name("Sam", "Pat", {"address_as": "Yugam"}) == "Yugam")
    check("name: 'sir' in setup is not a name",
          manners.user_name("sir", "Yugam", cfg) == "Yugam")
    check("name: nothing known -> empty, prompt falls back to the title",
          manners.user_name("sir", "", cfg) == "" and "sir" in manners.address_line(""))
    check("name known: never 'sir' by default",
          "Yugam" in manners.address_line("Yugam") and "never \"sir\"" in manners.address_line("Yugam"))
    check("error lead uses the name", manners.error_lead("Yugam") == "Yugam, "
          and manners.error_lead("") == "Sir, ")


def test_brevity_and_patience():
    from core import manners
    check("brief block is short-answer", "ONE sentence" in manners.verbosity_block("brief"))
    check("detailed has no one-sentence rule", "ONE sentence" not in manners.verbosity_block("detailed"))
    check("unknown level -> brief", manners.verbosity_block("??") == manners.verbosity_block("brief"))
    a, b, c = (manners.live_patience(x) for x in manners.PATIENCES)
    check("patience: longer silence each step",
          a["silence_ms"] < b["silence_ms"] < c["silence_ms"])
    check("patience: end sensitivity LOW", b["end_sensitivity"] == "low")
    check("pipeline scale grows",
          manners.pipeline_patience_scale("normal") < manners.pipeline_patience_scale("patient")
          < manners.pipeline_patience_scale("very_patient"))
    from google.genai import types
    d = types.AutomaticActivityDetection(
        silence_duration_ms=b["silence_ms"], prefix_padding_ms=b["prefix_ms"],
        end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW)
    check("SDK accepts the realtime config", types.RealtimeInputConfig(
        automatic_activity_detection=d) is not None)


async def test_announcements_wait():
    from core import manners
    check("not while speaking", not manners.quiet_for(10, 0, True, False, 2))
    check("not while user mid-turn", not manners.quiet_for(10, 0, False, True, 2))
    check("not right after the user spoke", not manners.quiet_for(10, 9, False, False, 2))
    check("after 2 s of quiet", manners.quiet_for(10, 7.9, False, False, 2))

    t = [0.0]
    states = iter([(0.0, True, False), (0.0, False, True), (0.0, False, False)])
    last = [(0.0, False, False)]

    def get():
        try:
            last[0] = next(states)
        except StopIteration:
            pass
        return last[0]

    async def sleep(dt):
        t[0] += dt
    t[0] = 5.0
    ok = await manners.wait_until_quiet(get, 2.0, 30, 0.5, sleep, lambda: t[0])
    check("waits through speech and mid-turn, then goes", ok and t[0] > 5.0, str(t))
    t[0] = 0.0
    ok = await manners.wait_until_quiet(lambda: (t[0], False, False), 2.0, 3, 0.5, sleep, lambda: t[0])
    check("user keeps talking: gives up at max_wait", ok is False)


def test_stop_phrases():
    from core.stop_words import is_stop_phrase as p
    for t in ["Stop.", "wait", "Hold on!", "Jarvis, stop", "ok wait please", "never mind",
              "bas karo", "Hang on a second", "shut up"]:
        check(f"stop phrase: {t!r}", p(t))
    for t in ["don't stop the music", "what is the weather", "wait for the bus to arrive tomorrow",
              "", "open stopwatch"]:
        check(f"not a stop phrase: {t!r}", not p(t))
    check("user-added word", p("zip it", ["zip it"]))


def test_spotter():
    from core.stop_words import StopSpotter
    now = [0.0]
    heard, stops = [], []
    sp = StopSpotter(lambda pcm: (heard.append(len(pcm)), "wait")[1], lambda: stops.append(1),
                     clock=lambda: now[0], threaded=False)
    blk = b"\x01\x00" * 160
    for i in range(10):          # no candidate: nothing is recognised
        now[0] += 0.01
        sp.feed(blk, False)
    check("no voice-like audio, no recognition", not heard)
    for i in range(60):
        now[0] += 0.01
        sp.feed(blk, i < 5)
    check("one recognition after the settle time", len(heard) == 1, str(heard))
    check("a stop word fires the callback", stops == [1])
    for i in range(60):          # inside the min gap: no second run straight away
        now[0] += 0.001
        sp.feed(blk, True)
    check("rate limited", len(heard) == 1)
    sp2 = StopSpotter(lambda pcm: "tell me a story", lambda: stops.append(2),
                      clock=lambda: now[0], threaded=False)
    for i in range(60):
        now[0] += 0.01
        sp2.feed(blk, i < 5)
    check("ordinary speech does not fire (acoustic barge-in handles that)", 2 not in stops)
    sp.reset()
    check("reset clears the buffer", len(sp._buf) == 0 and sp._armed_at is None)


class Cfg:
    system_instruction = "You are JARVIS."
    tools = [{"function_declarations": [
        {"name": "slow_tool", "description": "A tool.",
         "parameters": {"type": "OBJECT", "properties": {}}}]}]


class LLM:
    caps = {"tools": True, "tool_format": "openai", "vision": False}

    def __init__(self, script):
        self.script, self.seen = list(script), []

    async def chat(self, messages, tools=None, **kw):
        self.seen.append(json.loads(json.dumps(messages)))
        for ev in (self.script.pop(0) if self.script else [{"text": "ok."}]):
            await asyncio.sleep(0)
            if ev.get("pause"):
                await asyncio.sleep(ev["pause"])
                continue
            yield ev


class TTS:
    """Each sentence yields several chunks with a pause, so an interrupt can land mid-speech."""
    caps = {}

    def __init__(self, delay: float = 0.01):
        self.said, self.langs = [], []
        # Windows' event-loop clock ticks every ~15.6 ms, so 10 ms sleeps can
        # finish almost at once there; tests that must land an interrupt
        # mid-answer pass a longer delay.
        self.delay = delay

    async def speak(self, text, voice="", language=""):
        self.said.append(text)
        self.langs.append(language)
        for _ in range(3):
            await asyncio.sleep(self.delay)
            yield b"\x00\x01" * 16


class STT:
    caps = {}
    detected_language = "en"

    async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
        return "hi"


class Main:
    """main.py's receive-loop rules, replayed: discard audio while `interrupted`
    until the engine says interrupted/turn_complete; play the rest."""

    def __init__(self, eng):
        self.eng, self.played, self.interrupted, self.turn_open = eng, [], False, False
        self.calls = []

    def interrupt(self):         # main.interrupt(): flag + engine.interrupt()
        self.interrupted = self.turn_open
        self.played.append("<flush>")
        self.eng.interrupt()

    async def pump(self, stop_after=None, timeout=3):
        async def go():
            async for m in self.eng.receive():
                if m.data:
                    self.turn_open = True
                    if not self.interrupted:
                        self.played.append(m.data)
                    continue
                if m.tool_call:
                    self.calls.extend(m.tool_call.function_calls)
                sc = m.server_content
                if sc and sc.output_transcription and not self.interrupted:
                    self.played.append(("said", sc.output_transcription.text))
                if sc and sc.interrupted:
                    self.interrupted = self.turn_open = False
                if sc and sc.turn_complete:
                    self.turn_open = False
                    self.interrupted = False
                    if stop_after is None:
                        return
        try:
            await asyncio.wait_for(go(), timeout)
        except asyncio.TimeoutError:
            pass


async def test_interrupt_flush():
    from providers.engine_pipeline import PipelineEngine
    from providers.base import FunctionCall

    # 1. user cuts in mid-answer from ANOTHER THREAD (as main.py does)
    tts = TTS(delay=0.06)          # one sentence ≈ 180 ms: the cut-in lands inside the first
    eng = PipelineEngine(LLM([[{"text": "First sentence here. Second sentence here. Third sentence here."}],
                              [{"text": "New answer."}]]), stt=STT(), tts=tts, config=Cfg())
    m = Main(eng)
    loop = asyncio.get_running_loop()
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "talk"}]})
    pump = asyncio.ensure_future(m.pump(stop_after=False, timeout=2.0))
    await asyncio.sleep(0.05)
    await loop.run_in_executor(None, m.interrupt)       # worker thread
    await asyncio.sleep(0.05)
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "stop. new question"}]})
    await pump
    said = [x[1] for x in m.played if isinstance(x, tuple)]
    check("old answer's remaining sentences never spoken",
          not any("Third" in t for t in tts.said), str(tts.said))
    check("new answer IS heard after the interrupt (flag cleared)",
          any("New answer" in t for t in said), str(m.played)[:200])
    flush_at = m.played.index("<flush>")
    after = m.played[flush_at + 1:]
    first_new = next((i for i, x in enumerate(after) if isinstance(x, tuple) and "New" in x[1]), None)
    stale = [x for x in after[:first_new if first_new is not None else len(after)]
             if isinstance(x, bytes)]
    check("no audio of the cancelled turn after the flush", first_new is not None and not stale,
          f"{first_new} {len(stale)}")

    # 2. a tool still running when the user interrupts must not resume the old answer
    tts = TTS()
    call = FunctionCall(id="c1", name="slow_tool", args={}) if True else None
    llm = LLM([[{"text": "Checking. "}, {"tool_calls": [call]}], [{"text": "Fresh reply."}],
               [{"text": "RESUMED OLD ANSWER."}]])
    eng = PipelineEngine(llm, stt=STT(), tts=tts, config=Cfg())
    m = Main(eng)
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "do it"}]})
    pump = asyncio.ensure_future(m.pump(stop_after=False, timeout=1.5))
    await asyncio.sleep(0.2)
    check("tool call reached main", len(m.calls) == 1)
    m.interrupt()
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "forget it, other thing"}]})
    await asyncio.sleep(0.2)

    class FR:
        id, name, response = "c1", "slow_tool", {"result": "done"}
    await eng.send_tool_response(function_responses=[FR()])      # the stale result
    await pump
    check("stale tool result does not start another generation", len(llm.script) == 1
          and not any("RESUMED" in t for t in tts.said), str(tts.said))
    roles = [h.get("role") for h in eng._history]
    check("history stays valid: the call is closed with a result",
          "tool" in roles and roles.index("tool") < len(roles) - 1)

    # 3. a queued injected alert does not start its own turn after an interrupt
    tts = TTS()
    eng = PipelineEngine(LLM([[{"text": "Long. Long. Long. Long."}, {"pause": 0.1}]]),
                         stt=STT(), tts=tts, config=Cfg())
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "a"}]})
    await asyncio.sleep(0.02)
    await eng.send_client_content(turns={"role": "user", "parts": [{"text": "[ALERT]"}]})
    check("alert queued behind the answer", eng._followup)
    eng._interrupt_now()
    check("interrupt drops the queued followup", not eng._followup)

    # 4. interrupt emits `interrupted`, keeps what the user said
    tts = TTS()
    eng = PipelineEngine(LLM([]), stt=STT(), tts=tts, config=Cfg())
    from providers.base import Msg
    await eng._emit(Msg.heard("keep me"))
    await eng._emit(Msg.audio(b"xx"))
    await eng._emit(Msg.said("drop me"))
    eng._interrupt_now()
    got = []
    while not eng._queue.empty():
        got.append(eng._queue.get_nowait())
    check("stale audio and text dropped, speech kept, 'interrupted' sent",
          len(got) == 2 and got[0].server_content.input_transcription
          and got[1].server_content.interrupted, str(got))


async def test_one_voice():
    from providers.engine_pipeline import PipelineEngine
    with_settings({"keep_one_voice": True})
    eng = PipelineEngine(LLM([]), stt=STT(), tts=TTS(), config=Cfg())

    def turn(lang):
        eng._speech_turns += 1
        return eng._tts_language(lang)
    out = [turn("en"), turn("es"), turn("en"), turn("es"), turn("es"), turn("en")]
    check("one stray foreign turn keeps the voice", out[1] == "en", str(out))
    check("sustained language switches", out[4] == "es", str(out))
    check("returns home", out[5] == "en")
    eng._speech_turns += 1
    a = eng._tts_language("fr")
    b = eng._tts_language("fr")
    check("same turn, same decision across sentences", a == b)
    with_settings({"keep_one_voice": False})
    eng2 = PipelineEngine(LLM([]), stt=STT(), tts=TTS(), config=Cfg())
    eng2._speech_turns = 1
    check("off: follows immediately", eng2._tts_language("es") == "es")
    with_settings({})


async def test_patience_and_speaking_flag():
    from providers.engine_pipeline import PipelineEngine
    with_settings({"patience": "very_patient"})
    eng = PipelineEngine(LLM([]), stt=STT(), tts=TTS(), config=Cfg())
    check("pipeline waits longer when patient", eng._patience() > 2.0)
    with_settings({})
    eng._patience_at = -1e9
    check("default patience 1.5x", abs(eng._patience() - 1.5) < 1e-6)
    check("user_speaking flag mirrors VAD", eng.user_speaking is False)
    eng._vad_started = True
    check("…and turns on mid-turn", eng.user_speaking is True)


def test_plugin():
    import plugins.manners as pm
    from core import manners
    saved = {}
    manners.save = lambda v: saved.update(v)
    with_settings({})
    r = pm.run({"action": "set", "address_as": "Yugam", "verbosity": "normal", "bogus": 1})
    check("plugin saves name + verbosity", saved == {"address_as": "Yugam", "verbosity": "normal"}, str(saved))
    check("plugin asks when nothing given", "What should I change" in pm.run({"action": "set"}))


async def main() -> int:
    print("manners self-test")
    test_settings_and_name()
    test_brevity_and_patience()
    await test_announcements_wait()
    test_stop_phrases()
    test_spotter()
    await test_interrupt_flush()
    await test_one_voice()
    await test_patience_and_speaking_flag()
    test_plugin()
    print(f"\n{_ok} passed, {_fail} failed")
    for n in _failures:
        print("   -", n)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
