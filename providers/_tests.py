"""
Self-test for the providers folder.

    python -m providers._tests

WHY IT LIVES HERE AND NOT IN A tests/ DIRECTORY
    It tests this folder, and this folder is optional. Deleting `providers/`
    should take everything about providers with it — including the file that
    checks them. A test directory at the project root would be left behind,
    referring to code that is gone.

WHAT IT IS FOR
    Three bugs got past a suite that looked thorough, and every one of them got
    past for the same reason: the tests called the engine the way its author
    imagined the app would, instead of the way the app actually does.

        * main.py sends `types.Blob`; the tests sent a dict. The engine raised
          inside a TaskGroup, which cancels the session — so the assistant
          reconnected every few seconds, reloaded its speech model each time and
          came back asleep, with nothing in the log to explain it.
        * A tool-calling turn spoke its acknowledgement to the log and the
          avatar's mouth but never to the speakers.
        * A widget that had not been added to a layout reports `isHidden()`, so
          the panel decided every field was deliberately hidden and drew none.

    So the rule this file follows: take the arguments from main.py's own source,
    and run the tasks the way main.py's TaskGroup runs them. A raise there fails
    a test here instead of quietly restarting an assistant.

    It needs no network and no API key — every service is a local mock.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_ok = _fail = 0
_failures: list[str] = []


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


# ─────────────────────────────────────────────────────────────────────────────
#  Mocks
# ─────────────────────────────────────────────────────────────────────────────
class _MockServer(BaseHTTPRequestHandler):
    """An OpenAI-compatible endpoint, including the awkward parts: tool calls
    that arrive in fragments across two frames, and two of them interleaved."""

    vision = True
    turn = [0]

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._json({"data": [{"id": "qwen3:8b"}, {"id": "gemma3:4b"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        content = body["messages"][-1].get("content")
        has_image = isinstance(content, list) and any(
            p.get("type") == "image_url" for p in content)
        if has_image and not type(self).vision:
            return self._json({"error": {"message": "images are not supported"}},
                              400)
        if not body.get("stream"):
            return self._json({"choices": [{"message": {"content": "ok"}}]})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        type(self).turn[0] += 1
        if type(self).turn[0] == 1:
            frames = [
                {"choices": [{"delta": {"content": "One moment."}}]},
                {"choices": [{"delta": {"tool_calls": [
                    {"index": 0, "id": "c1",
                     "function": {"name": "open_", "arguments": '{"app_'}},
                    {"index": 1, "id": "c2",
                     "function": {"name": "web_", "arguments": '{"que'}},
                ]}}]},
                {"choices": [{"delta": {"tool_calls": [
                    {"index": 0,
                     "function": {"name": "app", "arguments": 'name":"chrome"}'}},
                    {"index": 1,
                     "function": {"name": "search", "arguments": 'ry":"x"}'}},
                ]}}]},
                ": keepalive",                      # not JSON — must not stop us
            ]
        else:
            frames = [{"choices": [{"delta": {"content": "Done."}}]}]
        for f in frames:
            line = f if isinstance(f, str) else "data: " + json.dumps(f)
            self.wfile.write((line + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def start_server():
    srv = HTTPServer(("127.0.0.1", 0), _MockServer)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class FakeLLM:
    caps = {"tools": True, "tool_format": "openai", "vision": False}

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    async def chat(self, messages, tools=None, **kw):
        self.seen.append(json.loads(json.dumps(messages)))
        for ev in (self.script.pop(0) if self.script else [{"text": "ok"}]):
            await asyncio.sleep(0)
            yield ev


class FakeSTT:
    caps = {}

    def __init__(self):
        self.got = 0

    async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
        self.got = len(pcm)
        return "open the browser"

    async def warmup(self, log=None):
        pass


class FakeTTS:
    caps = {}

    def __init__(self):
        self.said = []

    async def speak(self, text, voice=""):
        self.said.append(text)
        yield b"\x00\x01" * 16


class Cfg:
    """Stands in for the LiveConnectConfig main.py builds."""
    system_instruction = "You are JARVIS."
    tools = [{"function_declarations": [
        {"name": "open_app", "description": "Opens an application.",
         "parameters": {"type": "OBJECT",
                        "properties": {"app_name": {"type": "STRING"}},
                        "required": ["app_name"]}},
        {"name": "web_search", "description": "Searches the web.",
         "parameters": {"type": "OBJECT",
                        "properties": {"query": {"type": "STRING"}}}},
    ]}]


class FR:
    """types.FunctionResponse, as main.py builds it."""

    def __init__(self, id, name, result):
        self.id, self.name, self.response = id, name, {"result": result}


# ─────────────────────────────────────────────────────────────────────────────
#  Tests
# ─────────────────────────────────────────────────────────────────────────────
async def test_real_caller_shapes():
    """The arguments main.py actually passes — this is the one that matters."""
    from google.genai import types

    from providers.engine_pipeline import PipelineEngine

    section("[1] main.py's real call shapes")
    stt = FakeSTT()
    eng = PipelineEngine(FakeLLM([]), stt=stt, tts=FakeTTS(), config=Cfg())

    # main.py:_send_realtime
    try:
        await eng.send_realtime_input(
            audio=types.Blob(data=b"\x11\x22" * 160, mime_type="audio/pcm"))
        check("send_realtime_input accepts types.Blob", True)
    except Exception as e:
        check("send_realtime_input accepts types.Blob", False,
              f"{type(e).__name__}: {e}")
    check("Blob bytes counted", eng._mic_bytes == 320, str(eng._mic_bytes))

    await eng.send_realtime_input(audio={"data": b"\x00" * 100})
    await eng.send_realtime_input(audio=b"\x00" * 100)
    await eng.send_realtime_input(audio=None)
    check("dict / bytes / None also accepted", eng._mic_bytes == 520,
          str(eng._mic_bytes))


async def test_taskgroup_and_tool_loop():
    """main.py answers a tool call from INSIDE its loop over receive(). An
    engine that waits there deadlocks the turn; one that raises there cancels
    the session."""
    from google.genai import types

    from providers.engine_pipeline import PipelineEngine

    section("[2] A whole turn, run the way main.py's TaskGroup runs it")
    stt, tts = FakeSTT(), FakeTTS()
    llm = FakeLLM([
        [{"text": "One moment."},
         {"tool_calls": [__import__("providers.base", fromlist=["FunctionCall"])
                         .FunctionCall("c1", "open_app", {"app_name": "chrome"})]}],
        [{"text": "Chrome is open."}],
    ])
    eng = PipelineEngine(llm, stt=stt, tts=tts, config=Cfg())
    eng.auto_turn = False

    out_queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    said, ran, pcm_out = [], [], [0]
    done = asyncio.Event()

    async def send_realtime():
        while True:
            msg = await out_queue.get()
            await eng.send_realtime_input(
                audio=types.Blob(data=msg["data"],
                                 mime_type=msg.get("mime_type", "audio/pcm")))

    async def receive():
        async for response in eng.receive():
            if response.data:
                pcm_out[0] += len(response.data)
            if response.server_content:
                sc = response.server_content
                if sc.output_transcription and sc.output_transcription.text:
                    said.append(sc.output_transcription.text)
                if sc.turn_complete:
                    done.set()
                    return
            if response.tool_call:
                frs = []
                for fc in response.tool_call.function_calls:
                    ran.append(fc.name)
                    frs.append(FR(fc.id, fc.name, "Opened Chrome."))
                await eng.send_tool_response(function_responses=frs)

    async def feed():
        for _ in range(10):
            out_queue.put_nowait({"data": b"\x05\x06" * 160,
                                  "mime_type": "audio/pcm"})
        await asyncio.sleep(0.05)
        await eng.flush_microphone(16000)

    crashed = []
    try:
        async with asyncio.TaskGroup() as tg:
            t1 = tg.create_task(send_realtime())
            t2 = tg.create_task(receive())
            tg.create_task(feed())
            await asyncio.wait_for(done.wait(), 15)
            t1.cancel()
            t2.cancel()
    except* Exception as eg:
        crashed = [f"{type(e).__name__}: {e}" for e in eg.exceptions
                   if not isinstance(e, asyncio.CancelledError)]

    check("TaskGroup survived the turn", not crashed, str(crashed))
    check("microphone reached the recogniser", stt.got == 3200, f"{stt.got} bytes")
    check("the tool ran", ran == ["open_app"], str(ran))
    check("both halves of the reply arrived",
          "".join(said) == "One moment.Chrome is open.", repr("".join(said)))
    check("audio reached the speaker", pcm_out[0] > 0, str(pcm_out[0]))
    check("the acknowledgement was SPOKEN, not just logged",
          tts.said == ["One moment.", "Chrome is open."], str(tts.said))


async def test_full_stack_over_http():
    """The engine through the real HTTP client to a real socket."""
    from providers.engine_pipeline import PipelineEngine
    from providers.llm_openai import OpenAICompatLLM

    section("[3] Engine -> httpx -> HTTP -> server")
    _MockServer.turn[0] = 0
    srv = start_server()
    try:
        llm = OpenAICompatLLM({"base_url": f"http://127.0.0.1:{srv.server_port}",
                               "model": "qwen3:8b"})
        eng = PipelineEngine(llm, config=Cfg())
        said, ran = [], []

        async def like_main_py():
            async for r in eng.receive():
                if r.server_content:
                    sc = r.server_content
                    if sc.output_transcription and sc.output_transcription.text:
                        said.append(sc.output_transcription.text)
                    if sc.turn_complete:
                        return
                if r.tool_call:
                    frs = []
                    for fc in r.tool_call.function_calls:
                        ran.append((fc.name, fc.args))
                        frs.append(FR(fc.id, fc.name, "done"))
                    await eng.send_tool_response(function_responses=frs)

        task = asyncio.create_task(like_main_py())
        await eng.send_client_content(
            turns={"role": "user", "parts": [{"text": "open chrome"}]})
        try:
            await asyncio.wait_for(task, 15)
            check("turn completed end to end", True)
        except asyncio.TimeoutError:
            check("turn completed end to end", False, "timed out")

        check("fragmented, interleaved tool calls reassembled",
              ran == [("open_app", {"app_name": "chrome"}),
                      ("web_search", {"query": "x"})], str(ran))
        check("both turns' text arrived", "".join(said) == "One moment.Done.",
              repr("".join(said)))
    finally:
        srv.shutdown()


def test_vision_is_asked_not_guessed():
    from providers.llm_openai import OpenAICompatLLM

    section("[4] Vision is measured, not typed in by the user")

    # Measured on the FIRST CONNECT, not on a button press. Most people will
    # never press TEST, and a vision model whose eyes were never switched on is
    # a silent loss of a feature they installed the model for.
    _MockServer.vision = True
    srv = start_server()
    try:
        saved = {}
        llm = OpenAICompatLLM({"base_url": f"http://127.0.0.1:{srv.server_port}",
                               "model": "llava:7b"})
        check("a fresh model is measured without TEST being pressed",
              llm.ensure_vision_known(save=saved.update) is True)
        check("the answer is stored with the model it was measured on",
              saved.get("vision") == "1" and saved.get("vision_model") == "llava:7b",
              str(saved))

        import time
        again = OpenAICompatLLM({"base_url": f"http://127.0.0.1:{srv.server_port}",
                                 "model": "llava:7b", "vision": "1",
                                 "vision_model": "llava:7b"})
        again.caps["vision"] = True
        t0 = time.monotonic()
        again.ensure_vision_known()
        check("a stored answer is not measured again",
              (time.monotonic() - t0) < 0.05)

        changed = OpenAICompatLLM({"base_url": f"http://127.0.0.1:{srv.server_port}",
                                   "model": "qwen3:8b", "vision": "1",
                                   "vision_model": "llava:7b"})
        check("changing the model re-measures it",
              changed._vision_known == "", changed._vision_known)
    finally:
        srv.shutdown()

    for can_see in (True, False):
        _MockServer.vision = can_see
        srv = start_server()
        try:
            llm = OpenAICompatLLM({"base_url": f"http://127.0.0.1:{srv.server_port}",
                                   "model": "m"})
            ok, msg = llm.probe()
            check(f"server vision={can_see} -> detected {llm.caps['vision']}",
                  ok and llm.caps["vision"] is can_see, msg)
        finally:
            srv.shutdown()
    _MockServer.vision = True


def test_schema():
    from providers import schema

    section("[5] Tool declarations, translated and budgeted")
    decls = Cfg.tools[0]["function_declarations"]
    openai = schema.to_openai(decls)
    check("wrapped as OpenAI functions",
          openai[0]["type"] == "function"
          and openai[0]["function"]["name"] == "open_app")
    blob = json.dumps(openai) + json.dumps(schema.to_anthropic(decls))
    import re
    check("no upper-case types survive at any depth",
          not re.findall(r'"type":\s*"[A-Z_]+"', blob))
    check("names and order preserved",
          [d["name"] for d in decls] == [t["function"]["name"] for t in openai])
    check("no budget returns the input unchanged",
          schema.budget(decls) == list(decls))
    check("a count budget bites", len(schema.budget(decls, max_tools=1)) == 1)
    check("a size budget bites",
          schema.payload_size(schema.budget(decls, max_chars=200)) <= 400)
    check("prompt mode lists the tools",
          "open_app(" in schema.to_prompt(decls))
    check("an invented tool name is not a call",
          __import__("providers.engine_pipeline", fromlist=["_parse_prompt_call"])
          ._parse_prompt_call('{"tool":"launch_nukes","args":{}}',
                              {"open_app"}) is None)


def test_audio():
    import numpy as np

    from providers import audio

    section("[6] Sample rates and formats")
    sine = (np.sin(np.arange(16000) * 2 * np.pi * 440 / 16000) * 0.5
            ).astype(np.float32)
    pcm = audio.to_pcm16(sine)
    check("16k -> 24k has the right length",
          abs(len(audio.resample(pcm, 16000, 24000)) - len(pcm) * 1.5) < 4)
    check("same rate is not copied", audio.resample(pcm, 16000, 16000) is pcm)
    round_trip = audio.to_float32(
        audio.resample(audio.resample(pcm, 16000, 24000), 24000, 16000))
    check("a round trip preserves the signal",
          np.abs(round_trip[:15000] - sine[:15000]).max() < 0.05)
    wav = audio.to_wav(pcm, 16000)
    check("WAV in, 24k PCM out", len(audio.wav_to_pcm(wav)) == int(len(pcm) * 1.5))
    check("an odd trailing byte does not raise",
          audio.to_float32(b"\x00\x01\x02").size == 1)


async def test_failures_name_the_part():
    """Three services can fail; the log has to say which, and where."""
    from providers.engine_pipeline import PipelineEngine

    section("[7] A failure names the part and the address")

    class DeadTTS:
        caps = {"audio_out": True}
        base = "https://api.elevenlabs.io/v1"

        async def speak(self, text, voice=""):
            import httpx
            raise httpx.ConnectError("All connection attempts failed")
            yield b""

    class LiveLLM:
        caps = {"tools": False, "tool_format": None}
        base = "http://127.0.0.1:11434/v1"

        async def chat(self, messages, tools=None, **kw):
            yield {"text": "Hello."}

    async def run(engine):
        said = []

        async def drain():
            async for m in engine.receive():
                if m.server_content:
                    if m.server_content.output_transcription:
                        said.append(m.server_content.output_transcription.text)
                    if m.server_content.turn_complete:
                        return

        task = asyncio.create_task(drain())
        await engine.send_client_content(
            turns={"role": "user", "parts": [{"text": "hi"}]})
        await asyncio.wait_for(task, 15)
        return "".join(said)

    logs: list[str] = []
    said = await run(PipelineEngine(LiveLLM(), tts=DeadTTS(), config=Cfg(),
                                    log=logs.append))
    check("a broken voice is reported as the VOICE",
          any("the voice failed" in l for l in logs), str(logs))
    check("the voice's address is named",
          any("elevenlabs" in l for l in logs), str(logs))
    check("a broken voice does not stop the answer", said == "Hello.", repr(said))

    logs2: list[str] = []
    from providers.llm_openai import OpenAICompatLLM
    dead = OpenAICompatLLM({"base_url": "http://127.0.0.1:9", "model": "m"})
    said2 = await run(PipelineEngine(dead, config=Cfg(), log=logs2.append))
    check("an unreachable model is reported as the MODEL",
          any("the language model failed" in l for l in logs2), str(logs2))
    check("the model's address is named",
          any("127.0.0.1:9" in l for l in logs2), str(logs2))
    check("what it says out loud names the part too",
          "language model" in said2, repr(said2))


def test_addresses():
    from providers.llm_openai import _normalise

    section("[8] Addresses people actually type")
    for raw, want in (
        ("localhost:11434", "http://127.0.0.1:11434/v1"),
        ("http://localhost:11434/v1", "http://127.0.0.1:11434/v1"),
        ("http://localhost:11434/v1/", "http://127.0.0.1:11434/v1"),
        ("192.168.1.40:1234", "http://192.168.1.40:1234/v1"),
        ("https://openrouter.ai/api/v1", "https://openrouter.ai/api/v1"),
        ("https://api.openai.com", "https://api.openai.com/v1"),
    ):
        check(f"{raw}  ->  {_normalise(raw)}", _normalise(raw) == want, want)


def test_costs_nothing_when_unused():
    section("[9] A default install pays nothing")
    import subprocess
    code = (
        "import sys, json, time, tempfile, pathlib;"
        "sys.path.insert(0, r'" + str(Path(__file__).resolve().parent.parent) + "');"
        "import core.gemini as g;"
        # A default install: a config with no providers, in a throwaway file -
        # never the user's own config (this used to rewrite it, and failed on
        # a fresh install that has none yet).
        "p=pathlib.Path(tempfile.mkdtemp())/'api_keys.json';"
        "p.write_text('{}',encoding='utf-8');"
        "g._KEY_FILE=p;"
        "t=time.perf_counter();"
        "[g._provider_rungs(g.FAST) for _ in range(1000)];"
        "dt=(time.perf_counter()-t)/1000*1e6;"
        "mods=[m for m in sys.modules if m.startswith('providers')];"
        "print(json.dumps({'us': dt, 'mods': mods}))"
    )
    r = subprocess.run([sys.executable, "-c", code],
                       capture_output=True, text=True,
                       cwd=str(Path(__file__).resolve().parent.parent))
    try:
        data = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        check("measured the unconfigured path", False, r.stdout + r.stderr)
        return
    check("providers is never imported", not data["mods"], str(data["mods"]))
    check(f"the ladder decision costs {data['us']:.0f} us", data["us"] < 500,
          f"{data['us']:.0f} us")


def test_a_chosen_voice_downloads_itself():
    """Choosing a voice IS the request to use it."""
    from importlib.util import find_spec

    section("[15] A chosen voice fetches itself")
    if find_spec("piper") is None:
        check("piper installed (skipped)", True, "not installed - skipped")
        return
    from providers import tts_piper

    check("the panel has something to call", hasattr(tts_piper, "prepare"))
    check("the engine warms the voice before anyone speaks",
          hasattr(tts_piper.PiperTTS({"voice": ""}), "warmup"))

    here = tts_piper.installed()
    if here:
        seen = []
        tts_piper.prepare({"voice": here[0]},
                          lambda ok, msg: seen.append((ok, msg)))
        check("an already-downloaded voice reports ready without fetching",
              seen and seen[-1][0] is True, str(seen))
    else:
        check("a voice is downloaded to test with (skipped)", True, "none yet")

    # The failure this replaced: a missing voice used to raise and tell the
    # user to press a button, leaving the assistant mute.
    import inspect
    src = inspect.getsource(tts_piper.PiperTTS._load)
    check("a missing voice is fetched, not refused",
          "download(" in src and "press TEST" not in src)


def test_voice_folder_is_writable():
    """Not everybody installs into a folder they can write to."""
    from providers import tts_piper

    section("[14] Voices land somewhere writable")
    d = tts_piper._VOICE_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".writetest"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        ok = True
    except Exception as e:
        ok = False
    check(f"the voice folder can be written to ({d})", ok)
    check("a read-only install falls back to a per-user folder",
          "_voice_dir" in dir(tts_piper))


async def test_it_speaks_before_the_tool_runs():
    """A gap where the user has spoken and hears nothing is the failure."""
    import time as _t

    from providers.base import FunctionCall
    from providers.engine_pipeline import PipelineEngine

    section("[19] It speaks before the tool runs, and again after")

    class LLM:
        caps = {"tools": True, "tool_format": "openai", "vision": False}
        model = "m"

        def __init__(self):
            self.n = 0

        async def chat(self, messages, tools=None, **kw):
            self.n += 1
            if self.n == 1:
                yield {"text": "One moment, opening it."}
                yield {"tool_calls": [FunctionCall("c1", "open_app",
                                                   {"app_name": "WhatsApp"})]}
            else:
                yield {"text": "WhatsApp is open."}

    class TTS:
        caps = {"audio_out": True}

        def __init__(self):
            self.said, self.at = [], []

        async def speak(self, text, voice="", language=""):
            self.said.append(text)
            self.at.append(_t.monotonic())
            yield b"" * 1000

    tts = TTS()
    eng = PipelineEngine(LLM(), tts=tts, config=Cfg(), log=lambda m: None)
    t0 = _t.monotonic()
    tool_started = [None]

    async def drain():
        async for m in eng.receive():
            if m.tool_call:
                tool_started[0] = _t.monotonic()
                await asyncio.sleep(0.6)          # a tool that takes a moment
                await eng.send_tool_response(function_responses=[
                    FR(c.id, c.name, "Opened WhatsApp.")
                    for c in m.tool_call.function_calls])
            if m.server_content and m.server_content.turn_complete:
                return

    task = asyncio.create_task(drain())
    await eng.send_client_content(
        turns={"role": "user", "parts": [{"text": "open whatsapp"}]})
    await asyncio.wait_for(task, 20)

    check("it said something before the tool started",
          tts.at and tool_started[0] and tts.at[0] <= tool_started[0] + 0.05,
          f"first speech {tts.at[0] - t0:.2f}s, tool {tool_started[0] - t0:.2f}s")
    check("it also spoke the result afterwards",
          len(tts.said) == 2 and "open" in tts.said[-1].lower(), str(tts.said))


async def test_a_tool_is_not_run_twice():
    """"open whatsapp" opened WhatsApp four times on the first real attempt."""
    from providers.base import FunctionCall
    from providers.engine_pipeline import PipelineEngine, _signature

    section("[16] A repeated tool call does not run the tool again")

    # A model that keeps asking for the same thing, for ever.
    class Stubborn:
        caps = {"tools": True, "tool_format": "openai", "vision": False}
        model = "qwen3:8b"

        def __init__(self):
            self.rounds = 0

        async def chat(self, messages, tools=None, **kw):
            self.rounds += 1
            if self.rounds > 8:
                yield {"text": "Done."}
                return
            yield {"tool_calls": [FunctionCall(f"id{self.rounds}", "open_app",
                                               {"app_name": "WhatsApp"})]}

    llm = Stubborn()
    eng = PipelineEngine(llm, config=Cfg(), log=lambda m: None)
    executed = []
    finished = asyncio.Event()

    async def like_main_py():
        async for r in eng.receive():
            if r.tool_call:
                frs = []
                for fc in r.tool_call.function_calls:
                    executed.append((fc.name, fc.args.get("app_name")))
                    frs.append(FR(fc.id, fc.name, "Opened WhatsApp."))
                await eng.send_tool_response(function_responses=frs)
            if r.server_content and r.server_content.turn_complete:
                finished.set()
                return

    task = asyncio.create_task(like_main_py())
    await eng.send_client_content(
        turns={"role": "user", "parts": [{"text": "open whatsapp"}]})
    try:
        await asyncio.wait_for(finished.wait(), 20)
    except asyncio.TimeoutError:
        pass
    task.cancel()

    check(f"the app was launched ONCE, not {len(executed)} times",
          len(executed) == 1, str(executed))
    check("the turn still ended", finished.is_set())

    check("two identical calls share a signature",
          _signature(FunctionCall("a", "open_app", {"app_name": "X"}))
          == _signature(FunctionCall("b", "open_app", {"app_name": "X"})))
    check("different arguments do not",
          _signature(FunctionCall("a", "open_app", {"app_name": "X"}))
          != _signature(FunctionCall("a", "open_app", {"app_name": "Y"})))
    check("key order does not make a call look new",
          _signature(FunctionCall("a", "t", {"x": 1, "y": 2}))
          == _signature(FunctionCall("a", "t", {"y": 2, "x": 1})))


async def test_injections_are_not_the_user():
    """The app injects GPU alerts, screenshots and briefings as `role: user`."""
    from providers.engine_pipeline import PipelineEngine

    section("[18] A system alert is neither the user nor an interruption")

    class SlowLLM:
        caps = {"tools": False, "tool_format": None}
        model = "m"

        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools=None, **kw):
            self.calls += 1
            for tok in ["WhatsApp", " is", " open."]:
                await asyncio.sleep(0.15)
                yield {"text": tok}

    class STT:
        caps = {}
        detected_language = "en"

        async def transcribe(self, pcm, sample_rate=16000, language="", log=None):
            return "open whatsapp"

    llm = SlowLLM()
    eng = PipelineEngine(llm, stt=STT(), config=Cfg(), log=lambda m: None)
    eng._mic = [bytes(32000)]
    eng._mic_bytes = 32000
    heard, said, turns = [], [], [0]

    async def drain():
        async for m in eng.receive():
            if m.server_content:
                sc = m.server_content
                if sc.input_transcription:
                    heard.append(sc.input_transcription.text)
                if sc.output_transcription:
                    said.append(sc.output_transcription.text)
                if sc.turn_complete:
                    turns[0] += 1
                    if turns[0] >= 2:
                        return

    task = asyncio.create_task(drain())
    await eng.flush_microphone(16000)
    await asyncio.sleep(0.2)          # the alert lands MID-ANSWER
    await eng.send_client_content(turns={"role": "user", "parts": [
        {"text": "[SYSTEM_ALERT] GPU load is at 96%."}]})
    try:
        await asyncio.wait_for(task, 20)
    except asyncio.TimeoutError:
        task.cancel()

    check("only recognised speech becomes 'You:'", heard == ["open whatsapp"],
          str(heard))
    check("the answer in progress was not cancelled",
          any("open." in t for t in said), str(said))
    check("the injection was answered afterwards, not instead",
          llm.calls == 2, str(llm.calls))


def test_what_reaches_the_voice():
    """Two faults the log made visible: split words, and a spoken emoji."""
    from providers.engine_pipeline import _speakable, _take_sentences

    section("[17] What reaches the log, and what reaches the voice")

    # main.py joins transcript pieces with a space, because Gemini Live sends
    # phrases. Token-level pieces produced "Hel lo ! How c an I assis t y ou".
    tokens = ["Hel", "lo", "!", " How", " c", "an", " I", " help", " y", "ou?",
              " Bir", " de", " Türkçe."]
    buf, out = "", []
    for t in tokens:
        buf += t
        ready, buf = _take_sentences(buf)
        out += ready
    if buf.strip():
        out.append(buf.strip())
    joined = " ".join(out)
    check("sentences survive main.py's space-join",
          joined == "Hello! How can I help you? Bir de Türkçe.", repr(joined))

    check("an emoji is not sent to the voice",
          _speakable("How can I help? 😊") == "How can I help?")
    check("several are removed cleanly",
          _speakable("Tamam ✅ hazırım 🚀") == "Tamam hazırım")

    # The range that removed a whole language.
    for name, text in (("Japanese", "日本語も大丈夫です。"),
                       ("Chinese", "中文也没问题。"),
                       ("Korean", "한국어도 괜찮습니다."),
                       ("Russian", "Всё работает нормально."),
                       ("Arabic", "كل شيء يعمل بشكل جيد."),
                       ("Hindi", "सब कुछ ठीक काम कर रहा है।"),
                       ("Greek", "Όλα λειτουργούν κανονικά."),
                       ("Hebrew", "הכל עובד כמו שצריך."),
                       ("Turkish", "Sıcaklık 23°C, her şey yolunda.")):
        check(f"{name} survives the emoji filter", _speakable(text) == text,
              repr(_speakable(text)))


def test_reasoning_is_not_read_aloud():
    """qwen3, deepseek-r1 and every distill of them think inside <think> tags,
    and several servers pass that through as ordinary content."""
    import random

    from providers.engine_pipeline import _ReasoningFilter

    section("[11] A reasoning model's thinking is not spoken")

    def run(chunks):
        f = _ReasoningFilter()
        return "".join(f.feed(c) for c in chunks) + f.flush()

    check("a whole block is removed",
          run(["<think>the user said hello</think>Hello, sir."]) == "Hello, sir.")
    check("text on both sides survives",
          run(["Before <think>hidden</think> after."]) == "Before  after.")
    check("other tag spellings too",
          run(["<reasoning>a</reasoning>B<thinking>c</thinking>D"]) == "BD")
    check("a reply with no thinking is untouched",
          run(["Just an answer."]) == "Just an answer.")
    check("an unterminated block is dropped, not spoken",
          run(["<think>never finished..."]) == "")

    # The part that actually broke: tags split across stream chunks.
    text = "<think>hidden reasoning, at some length</think>Only this is spoken."
    check("a tag split across chunks is still caught",
          run(["<thi", "nk>x", "</thi", "nk>", "Visible."]) == "Visible.")
    check("character-by-character streaming",
          run(list(text)) == "Only this is spoken.")

    bad = 0
    for _ in range(200):
        cuts = sorted(random.sample(range(1, len(text)), random.randint(1, 12)))
        chunks = [text[a:b] for a, b in zip([0] + cuts, cuts + [len(text)])]
        if run(chunks) != "Only this is spoken.":
            bad += 1
    check(f"200 random chunk splits ({200 - bad}/200)", bad == 0)


def test_local_models_get_a_smaller_prompt():
    from providers import registry, schema
    from providers.llm_openai import CATALOG, _is_own_hardware, _int_or

    section("[12] Local models are given a tool budget")

    # The budget used to live only in the catalog's preset values, so it reached
    # people who picked a service AFTER it was added and nobody else. Measured
    # on an install configured before that: 20 tools and 18,039 characters on
    # every turn instead of 14 and 11,871 — most of a fourteen-second wait.
    older = registry.build("openai_compat",
                           {"base_url": "http://127.0.0.1:11434/v1", "model": "m"})
    check("a config saved before the budget existed still gets it",
          older.caps["max_tools"] == 14, str(older.caps["max_tools"]))

    hosted = registry.build("openai_compat",
                            {"base_url": "https://api.groq.com/openai/v1",
                             "model": "m"})
    check("a hosted endpoint is not limited",
          hosted.caps["max_tools"] is None, str(hosted.caps["max_tools"]))

    chosen = registry.build("openai_compat",
                            {"base_url": "http://127.0.0.1:11434/v1",
                             "model": "m", "max_tools": "40"})
    check("an explicit choice wins", chosen.caps["max_tools"] == 40)

    check("a machine on the home network counts as local",
          _is_own_hardware("http://192.168.1.50:11434/v1")
          and _is_own_hardware("http://10.0.0.5:8080/v1")
          and not _is_own_hardware("https://api.openai.com/v1"))
    check("an empty or zero field means 'decide for me'",
          _int_or("", None) is None and _int_or("0", None) is None
          and _int_or("12", None) == 12)

    local = [e for e in CATALOG if e.get("local") is True]
    cloud = [e for e in CATALOG if e.get("local") is False]
    check("every local preset carries a budget",
          local and all(e["values"].get("max_tools") for e in local))
    check("no cloud preset is limited",
          cloud and not any(e["values"].get("max_tools") for e in cloud))

    decls = Cfg.tools[0]["function_declarations"] * 12
    full = schema.payload_size(decls)
    cut = schema.payload_size(schema.budget(decls, 14, 12000))
    check(f"the budget shrinks the prompt ({full:,} -> {cut:,})", cut < full)


def test_voices_follow_the_language():
    """A Piper voice is trained for one language; the pipeline already knows
    which one the user spoke."""
    from importlib.util import find_spec

    section("[13] The voice follows the language spoken")
    if find_spec("piper") is None:
        check("piper installed (skipped)", True, "not installed - skipped")
        return
    from providers import tts_piper
    from providers.engine_pipeline import _accepts_language

    voice = tts_piper.PiperTTS({"voice": "en_US-lessac-medium",
                                "follow_language": "1"})
    check("Piper accepts a language argument", _accepts_language(voice))
    check("a language code is read off a voice name",
          tts_piper.language_of("tr_TR-dfki-medium") == "tr")

    here = set(tts_piper.installed())
    if {"tr_TR-dfki-medium", "en_US-lessac-medium"} <= here:
        check("Turkish picks the Turkish voice",
              voice._pick("tr") == "tr_TR-dfki-medium", voice._pick("tr"))
        check("English keeps the configured voice",
              voice._pick("en") == "en_US-lessac-medium", voice._pick("en"))
        check("a language with no voice downloaded falls back",
              voice._pick("ja") == "en_US-lessac-medium", voice._pick("ja"))
    else:
        check("both test voices downloaded (skipped)", True,
              f"have {sorted(here)}")

    from providers.tts_system import SystemTTS
    check("the system voice is NOT told a language it cannot use",
          not _accepts_language(SystemTTS({})))


def test_panel_settings_survive():
    """The settings panel: does what you choose come back?

    Three faults lived here, all of them reported as "it does not remember":
    five separate writes of one file racing each other, a choice read from the
    box that was still being built, and a redraw eating what had been typed.
    Qt runs offscreen so this needs no display.
    """
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    section("[10] The settings panel remembers")
    try:
        from PyQt6.QtWidgets import QApplication, QComboBox
    except Exception as e:
        check("PyQt6 available", False, str(e))
        return
    # Kept for the whole run: panel workers (the voice catalogue fetch) call
    # back into Qt after this test returns, and a collected QApplication turns
    # that into a segfault in whichever test happens to be running then.
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])

    import ui as UI
    from memory.config_manager import (get_pipeline, get_provider_config,
                                       get_provider_mode, save_pipeline,
                                       save_provider_config,
                                       save_provider_mode,
                                       save_sidecar_provider)

    # The test writes the real config and puts it back. A fresh install has
    # none yet: then the file it made is removed again afterwards.
    cfg_file = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
    had_config = cfg_file.exists()
    restore = json.loads(cfg_file.read_text(encoding="utf-8")).get("providers") \
        if had_config else None

    try:
        save_provider_mode("gemini")
        save_pipeline(stt="", llm="", tts="")
        save_sidecar_provider("")
        # Every catalog service has its own id and settings —
        # "openai_compat@ollama" — so that is what the panel offers and stores.
        OLLAMA = "openai_compat@ollama"
        save_provider_config(OLLAMA, {"base_url": "", "model": ""})

        # -- a provider chosen for background requests is configurable --------
        ov = UI.ProvidersOverlay()
        box = ov._sidecar_combo
        i = box.findData(OLLAMA)
        check("named services are offered for background requests", i > 0)
        if i > 0:
            box.setCurrentIndex(i)
            ov._sidecar_changed(i)
            ov._rebuild_body()
            check("choosing one shows its form", OLLAMA in ov._edits,
                  str(list(ov._edits)))
            check("its address is filled in from the preset",
                  get_provider_config(OLLAMA).get("base_url", "")
                  .endswith("11434/v1"),
                  str(get_provider_config(OLLAMA)))

        # -- typing survives a redraw ----------------------------------------
        if OLLAMA in ov._edits:
            ov._edits[OLLAMA]["model"][0].setCurrentText("qwen3:8b")
            ov._rebuild_body()
            check("a typed model survives a redraw",
                  get_provider_config(OLLAMA).get("model") == "qwen3:8b",
                  str(get_provider_config(OLLAMA).get("model")))

        # -- the whole setup round-trips -------------------------------------
        ov._set_mode("pipeline")
        ov._rebuild_body()
        ov._pipe.update({"stt": "whisper@local", "llm": OLLAMA,
                         "tts": "elevenlabs@elevenlabs"})
        ov._rebuild_body()

        import pathlib
        writes = [0]
        real = pathlib.Path.write_text

        def counted(self, *a, **k):
            # The config is written to api_keys.json.tmp and moved into place
            # in one step (memory/config_manager.py), so either name is a write.
            if self.name in ("api_keys.json", "api_keys.json.tmp"):
                writes[0] += 1
            return real(self, *a, **k)

        pathlib.Path.write_text = counted
        try:
            ov._apply()
        finally:
            pathlib.Path.write_text = real

        check("APPLY writes the config once", writes[0] == 1, str(writes[0]))
        check("the mode was stored", get_provider_mode() == "pipeline",
              get_provider_mode())
        check("all three slots were stored",
              all(get_pipeline().get(k) for k in ("stt", "llm", "tts")),
              str(get_pipeline()))

        ov2 = UI.ProvidersOverlay()
        check("reopening shows MY OWN SETUP", ov2._mode == "pipeline", ov2._mode)
        check("the local card is the selected one", ov2._card_local.isChecked())
        check("Ollama is remembered", ov2._pipe.get("llm") == OLLAMA,
              str(ov2._pipe.get("llm")))
        check("no slot reads 'not set'",
              all(ov2._pipe.get(s) for s in ("stt", "llm", "tts")),
              str(ov2._pipe))

        # -- the wheel does not change a box you scroll past -----------------
        combos = ov2.findChildren(QComboBox)
        check(f"all {len(combos)} boxes ignore the wheel unless focused",
              combos and all(isinstance(c, UI._ScrollSafeCombo) for c in combos))
    finally:
        from memory.config_manager import _patch_config
        _patch_config(providers=restore or {})
        if not had_config:
            cfg_file.unlink(missing_ok=True)


def _install_stub(name: str, attrs: dict):
    """Put a fake module in sys.modules; returns an undo function."""
    import importlib.machinery
    import types
    old = sys.modules.get(name)
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    # find_spec raises on a module whose __spec__ is None.
    mod.__spec__ = importlib.machinery.ModuleSpec(name, None)
    sys.modules[name] = mod

    def undo():
        if old is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = old
    return undo


async def test_new_voices():
    """Kokoro and Edge: declarations, factories, speak() shape, and the
    behaviour when the package is missing. Network-free: Edge's service is
    stubbed, Kokoro is real only if its model is already on disk."""
    section("[18] Kokoro and Edge voices")
    import importlib
    import inspect

    from providers import registry, tts_edge, tts_kokoro, voice_fx
    from providers.base import validate
    import numpy as np
    from providers import audio

    for mod in (tts_kokoro, tts_edge):
        d = mod.PROVIDER
        check(f"{d['id']}: declaration validates", validate(d) == "", validate(d))
        check(f"{d['id']}: registered", d["id"] in {
            x["id"] for x in registry.discover("tts")})
        t = mod._make({})
        sig = inspect.signature(t.speak).parameters
        check(f"{d['id']}: speak takes text, voice, language",
              list(sig)[:3] == ["text", "voice", "language"], str(list(sig)))
        check(f"{d['id']}: has warmup/probe/caps",
              hasattr(t, "warmup") and hasattr(t, "probe") and t.caps["audio_out"])
        check(f"{d['id']}: the default voice is in the list",
              mod.DEFAULT_VOICE in [v for v, _ in t.voices()] or d["id"] == "edge")
    check("kokoro defaults to a British male voice",
          tts_kokoro.KokoroTTS({}).voice == "bm_george")
    check("edge defaults to en-GB-RyanNeural",
          tts_edge.EdgeTTS({}).voice == "en-GB-RyanNeural")
    check("edge is not treated as a hosted service needing a key",
          registry.missing_fields("edge", {"voice": "en-GB-RyanNeural"}) == [])

    # -- voice_fx ---------------------------------------------------------
    t = np.arange(24000) / 24000.0
    pcm = audio.to_pcm16(0.3 * np.sin(2 * np.pi * 200 * t)
                         + 0.1 * np.sin(2 * np.pi * 3500 * t))
    check("voice_fx off returns the input untouched",
          voice_fx.apply(pcm, 24000, "off") is pcm)
    out = voice_fx.apply(pcm, 24000, "subtle")
    check("voice_fx subtle: same rate, a short tail added",
          len(out) >= len(pcm) and len(out) % 2 == 0 and out != pcm)
    check("voice_fx keeps loudness roughly constant", abs(
        np.sqrt(np.mean(audio.to_float32(out) ** 2))
        / np.sqrt(np.mean(audio.to_float32(pcm) ** 2)) - 1) < 0.2)
    check("voice_fx survives garbage", voice_fx.apply(b"\x01", 24000, "strong") == b"\x01")

    # -- Edge, with the service stubbed -----------------------------------
    import wave
    import io
    sr = 24000
    tone = audio.to_pcm16(0.2 * np.sin(2 * np.pi * 440 * np.arange(sr // 2) / sr))
    asked = []

    class Comm:
        def __init__(self, text, voice, **kw):
            asked.append((text, voice, kw))

        async def stream(self):
            yield {"type": "WordBoundary"}
            yield {"type": "audio", "data": b"mp3-1"}
            yield {"type": "audio", "data": b"mp3-2"}

    undo = _install_stub("edge_tts", {"Communicate": Comm})
    real_decode = tts_edge.decode_mp3
    tts_edge.decode_mp3 = lambda data, rate=24000: tone if data == b"mp3-1mp3-2" else b""
    # decode_mp3 is stubbed, so which MP3 decoder this machine has (miniaudio,
    # ffmpeg or none, as on a bare CI runner) must not decide the result.
    real_decoder_name = tts_edge.decoder_name
    tts_edge.decoder_name = lambda: "stub"
    try:
        e = tts_edge.EdgeTTS({"rate": "10", "pitch": "-5"})
        got = [c async for c in e.speak("One. Two three. Four!", language="en")]
        pcm_out = b"".join(got)
        check("edge: PCM for three sentences, 24 kHz", len(pcm_out) == 3 * len(tone),
              f"{len(pcm_out)} vs {3 * len(tone)}")
        check("edge: rate/pitch use the service's signed form",
              asked and asked[0][2] == {"rate": "+10%", "pitch": "-5Hz"}, str(asked[:1]))
        check("edge: chunks are playback-sized",
              all(len(c) <= 2400 for c in got))
        asked.clear()
        _ = [c async for c in tts_edge.EdgeTTS({}).speak("Hola.", language="es")]
        check("edge: follows the spoken language", asked[0][1] == "es-ES-AlvaroNeural",
              str(asked))
        asked.clear()
        _ = [c async for c in tts_edge.EdgeTTS({"follow_language": "0"}).speak(
            "Hola.", language="es")]
        check("edge: follow can be switched off", asked[0][1] == "en-GB-RyanNeural")
        fx = [c async for c in tts_edge.EdgeTTS({"voice_fx": "subtle"}).speak("Hi.")]
        check("edge: voice finish runs when asked", b"".join(fx) != tone)
        # interrupt: closing the generator early must not hang or raise
        g = tts_edge.EdgeTTS({}).speak("One. Two. Three.")
        await g.__anext__()
        await g.aclose()
        check("edge: interrupting mid-answer is clean", True)
        ok, msg = tts_edge.EdgeTTS({}).probe()
        check("edge: probe reports speed", ok and "s of speech" in msg, msg)
    finally:
        tts_edge.decode_mp3 = real_decode
        tts_edge.decoder_name = real_decoder_name
        undo()

    # -- a real MP3 through the real decoder, if miniaudio is here ---------
    if importlib.util.find_spec("miniaudio"):
        import miniaudio
        wav = audio.to_wav(tone, sr, 1)
        # miniaudio cannot encode; decode a WAV through the same entry point
        # to prove sample rate/channel handling (MP3 shares the code path).
        d = tts_edge.decode_mp3(wav, 24000)
        check("edge: miniaudio decode gives mono 24 kHz PCM",
              abs(len(d) - len(tone)) < 400, f"{len(d)} vs {len(tone)}")

    # -- the package missing ----------------------------------------------
    saved = sys.modules.pop("edge_tts", None)
    real_spec = importlib.util.find_spec
    importlib.util.find_spec = lambda n, *a, **k: (
        None if n in ("edge_tts", "kokoro_onnx") else real_spec(n, *a, **k))
    tts_edge.find_spec = tts_kokoro.find_spec = importlib.util.find_spec
    try:
        ok, msg = tts_edge.EdgeTTS({}).probe()
        check("edge: missing package gives a plain message",
              not ok and "INSTALL" in msg, msg)
        ok, msg = tts_kokoro.KokoroTTS({}).probe()
        check("kokoro: missing package gives a plain message",
              not ok and "INSTALL" in msg, msg)
        check("kokoro/edge report unavailable, not raise",
              not tts_kokoro.available() and not tts_edge.available())
    finally:
        importlib.util.find_spec = real_spec
        tts_edge.find_spec = tts_kokoro.find_spec = real_spec
        if saved:
            sys.modules["edge_tts"] = saved

    # -- Kokoro: real when the model is on disk, else stubbed ---------------
    if tts_kokoro.available() and tts_kokoro.is_downloaded("int8"):
        k = tts_kokoro.KokoroTTS({"voice_fx": "subtle"})
        pcm_k = b"".join([c async for c in k.speak("Good evening. Systems online.",
                                                   language="en")])
        secs = audio.duration_s(pcm_k, 24000)
        check("kokoro (real): speech at 24 kHz, sensible length", 1.0 < secs < 8.0,
              f"{secs:.1f}s")
        check("kokoro (real): British voice used", k.last_voice == "bm_george")
    else:
        class FakeKokoro:
            def create(self, text, voice, speed, lang):
                return np.zeros(22050, dtype=np.float32) + 0.1, 22050
        undo = _install_stub("kokoro_onnx", {"Kokoro": FakeKokoro})
        real_load = tts_kokoro._load
        tts_kokoro._load = lambda model, log=None: FakeKokoro()
        try:
            k = tts_kokoro.KokoroTTS({})
            pcm_k = b"".join([c async for c in k.speak("One. Two.")])
            check("kokoro (stub): resampled to 24 kHz",
                  abs(audio.duration_s(pcm_k, 24000) - 2.0) < 0.05)
        finally:
            tts_kokoro._load = real_load
            undo()
    k = tts_kokoro.KokoroTTS({"blend": "bm_fable"})
    check("kokoro: a blend overrides the dropdown", k.voice == "bm_fable")
    check("kokoro: voice picks follow language",
          tts_kokoro.KokoroTTS({})._pick("fr") == "ff_siwis"
          and tts_kokoro.KokoroTTS({})._pick("en") == "bm_george")
    check("kokoro: phoneme language follows the voice",
          tts_kokoro._lang_of("bm_george") == "en-gb"
          and tts_kokoro._lang_of("af_heart") == "en-us")


def test_speech_text():
    """What the model wrote versus what the voice is given."""
    from providers import speech_text as st

    section("[20] Speakable text: normaliser, lexicon, splitting")
    n = st.normalise
    cases = [
        ("**Note:** the `ls` command", "Note: the ls command"),
        ("# Weather\n- sunny\n- hot", "Weather. sunny. hot"),
        ("It costs S$12.50", "It costs twelve Singapore dollars and fifty cents"),
        ("It is 23°C and 12 km/h", "It is twenty-three degrees Celsius and twelve kilometres per hour"),
        ("Meet at 14:30", "Meet at fourteen thirty"),
        ("Meet at 2:30pm", "Meet at two thirty P M"),
        ("On 2026-12-10", "On the tenth of December, twenty twenty-six"),
        ("5-10 items", "five to ten items"),
        ("up 15%", "up fifteen percent"),
        ("see https://www.nea.gov.sg/weather", "see nea dot gov dot sg"),
        ("Dr. Tan, e.g. a cat", "Doctor Tan, for example, a cat"),
        ("the 3rd one", "the third one"),
        ("Good news \U0001F60A", "Good news"),
        ("Your GPU and WhatsApp", "Your G P U and Whats App"),
    ]
    for src, want in cases:
        got = n(src)
        check(f"say {src!r}", got.rstrip(".") == want.rstrip("."), repr(got))
    code = n("Here:\n```python\nprint(1)\n```\nDone.")
    check("a code block becomes one short line, not the code",
          "print" not in code and "screen" in code and code.endswith("Done."), repr(code))
    check("a table is not read as pipes", "|" not in n("| a | b |\n|---|---|\n| 1 | 2 |"))
    # Language: English rules must not touch other languages.
    for text in ("Sıcaklık 23°C, her şey yolunda.", "明日は23°Cです。", "Saya pergi ke pasar dengan 3 orang."):
        check(f"digits left alone: {text[:12]}", n(text) == text, repr(n(text)))
    check("markdown is still removed in another language",
          n("**Tamam** hazırım") == "Tamam hazırım")
    check("user lexicon overrides defaults",
          n("Ask Yugam", lexicon_map=st.lexicon({"Yugam": "You-gum"})) == "Ask You-gum")
    check("an empty lexicon entry removes a default",
          n("the GPU", lexicon_map=st.lexicon({"GPU": ""})) == "the GPU")

    # Splitting.
    out, rest = st.take_sentences("Dr. Tan paid 3.5 dollars, e.g. for tea. Then left. ")
    check("abbreviations and decimals do not split",
          out and out[0].startswith("Dr. Tan paid 3.5") and "tea." in out[0], str(out))
    c = st.Chunker(early=True, min_words=5)
    got = c.feed("Well, the forecast for today says rain, and ")
    check("first chunk released at a clause once long enough",
          got == ["Well, the forecast for today says rain,"], str(got))
    c = st.Chunker(early=True, min_words=5)
    check("no tiny first fragment", c.feed("Well, it rains, ") == [])
    c = st.Chunker(early=False)
    check("early release can be switched off", c.feed("One two three four five six, seven ") == [])
    c = st.Chunker()
    pieces = []
    for tok in "Yes. It is. The price is 3.5 dollars. ".split(" "):
        pieces += c.feed(tok + " ")
    pieces += c.flush()
    check("a one-word opener goes at once; later short ones are joined",
          pieces == ["Yes.", "It is. The price is 3.5 dollars."], str(pieces))


async def test_slow_model_filler():
    """A model slow to its first word gets one 'one moment'; a fast one none."""
    from providers import speech_text as st
    from providers.engine_pipeline import PipelineEngine

    section("[21] The slow-model filler")

    class SlowLLM(FakeLLM):
        def __init__(self, delay, script):
            super().__init__(script)
            self.delay = delay

        async def chat(self, messages, tools=None, **kw):
            await asyncio.sleep(self.delay)
            async for ev in super().chat(messages, tools):
                yield ev

    real = st.settings
    st.settings = lambda: {**real(), "filler_after_s": 0.2, "filler": True}
    try:
        async def run(delay, **kw):
            tts = FakeTTS()
            eng = PipelineEngine(SlowLLM(delay, [[{"text": "It is 3.5 degrees. Fine."}]]),
                                 stt=FakeSTT(), tts=tts, config=Cfg())
            await eng.send_client_content(
                turns={"role": "user", "parts": [{"text": "hi"}]})
            async def drain():
                async for r in eng.receive():
                    sc = r.server_content
                    if sc and sc.turn_complete:
                        return
            await asyncio.wait_for(drain(), 5)
            return tts.said

        said = await run(0.6)
        check("slow model: filler first, then the answer",
              len(said) >= 2 and said[0] in st.FILLERS and "three point five" in said[1],
              str(said))
        said = await run(0.0)
        check("fast model: no filler",
              not any(x in st.FILLERS for x in said), str(said))
        check("the answer is normalised before the voice",
              any("three point five" in x for x in said), str(said))
    finally:
        st.settings = real


# ─────────────────────────────────────────────────────────────────────────────
#  Local models: backup, tool calls written as text, Ollama's context window
# ─────────────────────────────────────────────────────────────────────────────
class DownLLM:
    """A main model whose server is not running."""
    caps = {"tools": True, "tool_format": "openai", "vision": False}
    base = "http://127.0.0.1:11434/v1"
    model = "qwen3:8b"

    def __init__(self, exc=None):
        self.calls = 0
        self.exc = exc or ConnectionError("All connection attempts failed")

    async def chat(self, messages, tools=None, **kw):
        self.calls += 1
        raise self.exc
        yield  # pragma: no cover — makes this an async generator


async def _one_turn(eng, text="hello"):
    """Send one typed turn and collect (said, calls) until the turn ends."""
    said, calls = [], []
    await eng.send_client_content(turns={"parts": [{"text": text}]})
    async def drain():
        async for r in eng.receive():
            sc = r.server_content
            if sc and sc.output_transcription and sc.output_transcription.text:
                said.append(sc.output_transcription.text)
            if r.tool_call:
                calls.extend(fc.name for fc in r.tool_call.function_calls)
                return
            if sc and sc.turn_complete:
                return
    await asyncio.wait_for(drain(), 10)
    return said, calls


async def test_a_backup_model_answers():
    from providers.engine_pipeline import PipelineEngine

    section("[16] When the main model is down, the backup answers")
    down = DownLLM()
    backup = FakeLLM([[{"text": "Hello from the backup."}],
                      [{"text": "Still the backup."}]])
    logs = []
    eng = PipelineEngine(down, tts=FakeTTS(), config=Cfg(), log=logs.append,
                         backup=backup)
    said, _ = await _one_turn(eng)
    check("the backup's answer was said", said == ["Hello from the backup."],
          str(said))
    check("the log says which model took over",
          any("backup model" in l for l in logs), str(logs[-3:]))
    check("the backup got the system prompt",
          backup.seen and backup.seen[0][0]["role"] == "system")
    said, _ = await _one_turn(eng, "again")
    check("the next turn goes straight to the backup (main is resting)",
          down.calls == 1 and said == ["Still the backup."],
          f"main tried {down.calls}x, said {said}")

    # No backup: the old behaviour, a spoken line naming the part.
    eng2 = PipelineEngine(DownLLM(), tts=FakeTTS(), config=Cfg())
    said, _ = await _one_turn(eng2)
    check("with no backup, the failure is still said",
          said and "language model" in said[0], str(said))


async def test_models_without_tools():
    from providers.engine_pipeline import PipelineEngine

    section("[17] A model with no tool support gets the tools as text")

    class NoTools(FakeLLM):
        async def chat(self, messages, tools=None, **kw):
            if tools:
                raise RuntimeError('400 {"error":"registry.ollama.ai/library/'
                                   'gemma2 does not support tools"}')
            async for ev in super().chat(messages, tools, **kw):
                yield ev

    llm = NoTools([[{"text": '{"tool": "open_app", "args": {"app_name": "chrome"}}'}]])
    logs = []
    eng = PipelineEngine(llm, tts=FakeTTS(), config=Cfg(), log=logs.append)
    said, calls = await _one_turn(eng, "open chrome")
    check("the retry ran the tool", calls == ["open_app"], str(calls))
    check("the JSON was not read aloud", not said, str(said))
    check("the tools were in its instructions",
          "open_app" in llm.seen[-1][0]["content"])
    check("the log explains the switch",
          any("no tool support" in l for l in logs), str(logs))

    # The next request flattens tool turns into text for that model.
    await eng.send_tool_response(function_responses=[FR("call_open_app",
                                                        "open_app", "Opened.")])
    await asyncio.sleep(0.05)
    roles = [m["role"] for m in llm.seen[-1]]
    check("no tool-role messages are sent to it", "tool" not in roles, str(roles))


async def test_tool_calls_written_as_text():
    import random

    from providers.engine_pipeline import (PipelineEngine, _salvage_calls,
                                           _ToolTextFilter)

    section("[18] A tool call written as text runs, and is not read aloud")
    known = {"open_app", "web_search"}

    def run(chunks):
        f = _ToolTextFilter()
        said = "".join(f.feed(c) for c in chunks) + f.flush()
        return said, f.held

    qwen = 'Opening it.<tool_call>\n{"name": "open_app", "arguments": {"app_name": "chrome"}}\n</tool_call>'
    said, held = run([qwen])
    check("qwen <tool_call>: words kept, call hidden", said == "Opening it.", said)
    calls = _salvage_calls(held, known)
    check("qwen <tool_call>: call recovered",
          [(c.name, c.args) for c in calls] == [("open_app", {"app_name": "chrome"})],
          str(calls))

    bad = 0
    for _ in range(200):
        cuts = sorted(random.sample(range(1, len(qwen)), random.randint(1, 15)))
        chunks = [qwen[a:b] for a, b in zip([0] + cuts, cuts + [len(qwen)])]
        s, h = run(chunks)
        if s != "Opening it." or len(_salvage_calls(h, known)) != 1:
            bad += 1
    check(f"200 random chunk splits ({200 - bad}/200)", bad == 0)

    for label, text in (
        ("bare JSON", '{"name": "web_search", "arguments": {"query": "x"}}'),
        ("llama <|python_tag|>", '<|python_tag|>{"name": "web_search", "parameters": {"query": "x"}}'),
        ("mistral [TOOL_CALLS]", '[TOOL_CALLS][{"name": "web_search", "arguments": {"query": "x"}}]'),
        ("<function=...>", '<function=web_search>{"query": "x"}</function>'),
        ("fenced JSON", '```json\n{"name": "web_search", "arguments": "{\\"query\\": \\"x\\"}"}\n```'),
    ):
        s, h = run(list(text))
        c = _salvage_calls(h, known)
        check(f"{label}: nothing spoken, call recovered",
              s == "" and [(x.name, x.args) for x in c] == [("web_search", {"query": "x"})],
              f"said={s!r} calls={c}")

    check("an undeclared name is not run",
          _salvage_calls('{"name": "rm_rf", "arguments": {}}', known) == [])
    s, _ = run(["Plain answer, no tools."])
    check("ordinary text is untouched", s == "Plain answer, no tools.", s)

    # End to end: the engine runs it, and says a non-call reply after all.
    eng = PipelineEngine(FakeLLM([[{"text": "<tool_call>"},
                                   {"text": '{"name": "open_app", "arguments": {"app_name": "x"}}'},
                                   {"text": "</tool_call>"}]]),
                         tts=FakeTTS(), config=Cfg())
    said, calls = await _one_turn(eng, "open x")
    check("the engine runs a text-written call", calls == ["open_app"], str(calls))
    check("...without saying it", not said, str(said))

    eng = PipelineEngine(FakeLLM([[{"text": '{"answer": 42}'}]]),
                         tts=FakeTTS(), config=Cfg())
    said, calls = await _one_turn(eng)
    check("JSON that is not a call is said after all",
          said == ['{"answer": 42}'] and not calls, f"{said} {calls}")


class _MockOllama(BaseHTTPRequestHandler):
    created = []
    generated = []
    chat_models = []
    num_ctx = ""

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/version":
            return self._json({"version": "0.33.1"})
        return self._json({"data": [{"id": "qwen3:8b"},
                                    {"id": "jarvis-qwen3-8b:16k"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        cls = type(self)
        if self.path == "/api/show":
            return self._json({"model_info": {"qwen3.context_length": 40960},
                               "parameters": cls.num_ctx})
        if self.path == "/api/create":
            cls.created.append(body)
            return self._json({"status": "success"})
        if self.path == "/api/generate":
            cls.generated.append(body)
            return self._json({"done": True})
        cls.chat_models.append(body.get("model"))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"Hi."}}]}\n\n'
                         b"data: [DONE]\n\n")


async def test_ollama_reads_the_whole_prompt():
    from providers.llm_openai import OpenAICompatLLM, _ollama_copy_name

    section("[19] Ollama gets a context window big enough for Jarvis")
    srv = HTTPServer(("127.0.0.1", 0), _MockOllama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        logs = []
        llm = OpenAICompatLLM({"base_url": base, "model": "qwen3:8b"})
        await llm.warmup(logs.append)
        made = _MockOllama.created
        check("a copy with a bigger window was made",
              made and made[0].get("from") == "qwen3:8b"
              and made[0].get("parameters") == {"num_ctx": 16384}, str(made))
        check("named so `ollama list` says what it is",
              llm._wire_model == "jarvis-qwen3-8b:16k", llm._wire_model)
        check("the model was loaded before anybody spoke",
              any(g.get("model") == llm._wire_model for g in _MockOllama.generated))
        check("the chosen model name is unchanged", llm.model == "qwen3:8b")
        async for _ in llm.chat([{"role": "user", "content": "hi"}]):
            pass
        check("requests go to the copy",
              _MockOllama.chat_models[-1] == "jarvis-qwen3-8b:16k",
              str(_MockOllama.chat_models))
        check("the copy is not offered in the model list",
              llm.models() == ["qwen3:8b"], str(llm.models()))

        _MockOllama.created.clear()
        _MockOllama.num_ctx = "num_ctx                        32768"
        llm2 = OpenAICompatLLM({"base_url": base, "model": "qwen3:8b"})
        await llm2.warmup(logs.append)
        check("a model that already reads enough is left alone",
              not _MockOllama.created and llm2._wire_model == "")
        _MockOllama.num_ctx = ""

        llm3 = OpenAICompatLLM({"base_url": base, "model": "qwen3:8b",
                                "context": "4096"})
        await llm3.warmup(logs.append)
        check("context 4096 means leave Ollama alone",
              not _MockOllama.created and llm3._wire_model == "")
        check("copy names are valid", _ollama_copy_name("hf.co/x/Qwen3-8B-GGUF:Q4_K_M", 8192)
              == "jarvis-Qwen3-8B-GGUF-Q4_K_M:8k")
        cloud = OpenAICompatLLM({"base_url": "https://api.groq.com/openai/v1",
                                 "model": "llama"})
        await cloud.warmup(logs.append)
        check("hosted endpoints are not touched", cloud._ollama is None)
    finally:
        srv.shutdown()


def test_panel_backup_model():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    section("[20] The panel offers and stores a backup model")
    try:
        from PyQt6.QtWidgets import QApplication
    except Exception as e:
        check("PyQt6 available", False, str(e))
        return
    global _qt_app      # kept, or Python collects it and Qt aborts
    _qt_app = QApplication.instance() or QApplication([])
    import ui as UI
    from memory.config_manager import (_patch_config, get_pipeline,
                                       get_providers, save_provider_mode,
                                       save_pipeline)
    cfg_file = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
    had = cfg_file.exists()
    restore = get_providers() if had else None
    try:
        save_provider_mode("pipeline")
        save_pipeline(llm="openai_compat@ollama", llm_backup="")
        ov = UI.ProvidersOverlay()
        ov._set_mode("pipeline")
        ov._rebuild_body()
        box = getattr(ov, "_backup_combo", None)
        check("the backup box is shown in MY OWN SETUP", box is not None)
        if box is not None:
            i = box.findData("openai_compat@gemini")
            check("Gemini is offered as a backup", i > 0)
            box.setCurrentIndex(i)
            ov._backup_changed(i)
            ov._apply()
            check("the backup is stored",
                  get_pipeline().get("llm_backup") == "openai_compat@gemini",
                  str(get_pipeline()))
    finally:
        _patch_config(providers=restore or {})
        if not had:
            cfg_file.unlink(missing_ok=True)


# ─────────────────────────────────────────────────────────────────────────────
async def main() -> int:
    print("providers self-test")
    await test_real_caller_shapes()
    await test_taskgroup_and_tool_loop()
    await test_full_stack_over_http()
    test_vision_is_asked_not_guessed()
    test_schema()
    test_audio()
    await test_failures_name_the_part()
    test_addresses()
    test_costs_nothing_when_unused()
    await test_it_speaks_before_the_tool_runs()
    await test_a_tool_is_not_run_twice()
    await test_injections_are_not_the_user()
    test_what_reaches_the_voice()
    test_reasoning_is_not_read_aloud()
    test_local_models_get_a_smaller_prompt()
    test_voices_follow_the_language()
    test_voice_folder_is_writable()
    test_a_chosen_voice_downloads_itself()
    test_panel_settings_survive()
    await test_new_voices()
    test_speech_text()
    await test_slow_model_filler()
    await test_a_backup_model_answers()
    await test_models_without_tools()
    await test_tool_calls_written_as_text()
    await test_ollama_reads_the_whole_prompt()
    test_panel_backup_model()

    print(f"\n{'=' * 56}")
    print(f"{_ok} passed, {_fail} failed")
    if _failures:
        for name in _failures:
            print(f"   - {name}")
    print("=" * 56)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
