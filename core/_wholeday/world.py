"""
core/_wholeday/world.py — the world around the simulated computers (pc.py): a Gemini that follows
a script, the clock, the shared data repository, and the phone.

    with World(datetime(2027, 1, 4, 6, 50)) as w:
        pc = w.pc("aftershock")
        pc.start()
        pc.type("remind me at 18:00 to call Mum")
        w.until(18, 5)
        assert pc.said("call Mum")
"""

import asyncio
import base64
import json
import os
import re
import shutil
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KEY = "AIza-simulated-key-0123456789"
PASSPHRASE = "correct horse battery staple"
SILENCE = base64.b64encode(b"\0" * 2400).decode()
PATIENCE = 90.0             # real seconds to wait for something that should happen at once
SESSION_LIFE = 10 * 60      # Google ends a Live connection after about ten minutes
GO_AWAY = 60


def _get(d: dict, *names, default=None):
    """A field, spelled either way the protocol allows (turnComplete, turn_complete)."""
    for n in names:
        if n in d:
            return d[n]
    return default


def _texts(x) -> list[str]:
    if isinstance(x, dict):
        return ([x["text"]] if isinstance(x.get("text"), str) else []) + [
            t for k, v in x.items() if k != "text" for t in _texts(v)]
    return [t for v in x for t in _texts(v)] if isinstance(x, list) else []


class Live:
    """One Live connection, as Google sees it."""

    def __init__(self, gemini, pc: str, ws, setup: dict):
        self.gemini, self.pc, self.ws = gemini, pc, ws
        self.opened = gemini.world.now()
        self.leaving = None
        self.handle = _get(_get(setup, "sessionResumption", "session_resumption", default={}) or {}, "handle")
        self.instructions = "\n".join(_texts(_get(setup, "systemInstruction", "system_instruction", default={})))
        tools = [f for t in _get(setup, "tools", default=[]) or []
                 for f in _get(t, "functionDeclarations", "function_declarations", default=[])]
        self.tools = {f["name"] for f in tools}
        self.model = str(setup.get("model") or "")
        self.turns: asyncio.Queue = asyncio.Queue()
        self.answers: asyncio.Queue = asyncio.Queue()
        # Every quiet note it is given, also on the connection it continues.
        resumed = _get(setup, "sessionResumption", "session_resumption", default={}) or {}
        self.notes = gemini.resumable.get(resumed.get("handle"), "")
        self.busy = 0
        self.closed = False

    async def send(self, **msg) -> None:
        if self.gemini.world.pcs[self.pc].online and not self.closed:
            await self.ws.send_bytes(json.dumps(msg).encode())

    async def content(self, **c) -> None:
        await self.send(serverContent=c)

    async def call(self, name: str, args: dict) -> str:
        if name not in self.tools:           # as the real model does (core/toolset.py)
            assert "use_ability" in self.tools, f"{name} is not offered to the model"
            name, args = "use_ability", {"name": name, "arguments": json.dumps(args)}
        self.gemini.calls += 1
        cid = f"call-{self.gemini.calls}"
        await self.send(toolCall={"functionCalls": [{"id": cid, "name": name, "args": args}]})
        while True:
            r = await self.answers.get()
            if r.get("id") == cid:
                return str((r.get("response") or {}).get("result"))

    async def say(self, text: str) -> None:
        await self.content(modelTurn={"parts": [{"inlineData": {
            "mimeType": "audio/pcm;rate=24000", "data": SILENCE}}]})
        await self.content(outputTranscription={"text": text})

    @property
    def known(self) -> str:
        return self.instructions + self.notes

    async def remember(self) -> None:
        """A new handle: the next connection that shows it knows what this one knows now."""
        self.gemini.handles += 1
        handle = f"{self.pc}-{self.gemini.handles}"
        self.gemini.resumable[handle] = self.notes
        await self.send(sessionResumptionUpdate={"newHandle": handle, "resumable": True})

    async def talk(self) -> None:
        """Answer the turns one after the other."""
        while True:
            text, spoken = await self.turns.get()
            try:
                if spoken:
                    await self.content(inputTranscription={"text": text})
                reply = await self.gemini.answer(self, text)
                if reply:
                    await self.say(reply)
                await self.content(turnComplete=True)
                await self.remember()
            finally:
                self.busy -= 1


class Gemini:
    """The fake service. What it answers:

        rules   [(pattern, function(session, match) -> reply)], tried on what the user says.
                The function may `await session.call(tool, args)`.
        app     turns Jarvis itself sends ([REMINDER ...], a briefing): their start repeated back, so a
                test can look for them in what was said.
        else    "I heard: ..."
        refuse  {part of a model's name: (close code, reason)}: what it says instead of opening a
                conversation, such as a used-up quota. "" is every model.
    """

    def __init__(self, world):
        self.world = world
        self.rules: list = []
        self.sessions: list[Live] = []       # every conversation ever opened
        self.heard: list = []                # (time, pc, text) every turn that reached the model
        self.asked: list = []                # (time, pc, prompt) one-off questions
        self.calls = self.handles = self.cut_off = 0
        self.port = 0
        self.errors: list[str] = []
        self.resumable: dict = {}            # handle -> what that conversation knew
        self.refuse: dict = {}
        self.refused: list = []              # (time, pc, model)

    def live(self, pc: str) -> Live | None:
        return next((s for s in reversed(self.sessions) if s.pc == pc and not s.closed), None)

    def on(self, pattern: str):
        def add(fn):
            self.rules.insert(0, (re.compile(pattern, re.I), fn))
            return fn
        return add

    async def answer(self, session: Live, text: str) -> str:
        self.heard.append((self.world.now(), session.pc, text))
        if text.startswith("["):
            return "(" + " ".join(text.split())[:600] + ")"
        for pattern, fn in self.rules:
            if m := pattern.search(text):
                return await fn(session, m)
        return f"I heard: {text}"

    def one_off(self, pc: str, prompt: str) -> str:
        """Side questions: session summaries, facts to remember, classifications."""
        self.asked.append((self.world.now(), pc, prompt))
        return "They talked about the day." if "summar" in prompt.lower() else "[]"

    # ── the service ──────────────────────────────────────────────────────────
    def app(self):
        from fastapi import FastAPI, Request, WebSocket
        from fastapi.responses import JSONResponse
        app = FastAPI()

        @app.websocket("/{pc}/ws/{method}")
        async def talk(ws: WebSocket, pc: str, method: str):
            await ws.accept()
            await self._conversation(ws, pc)

        @app.post("/{pc}/{version}/models/{call}")
        async def rest(pc: str, version: str, call: str, req: Request):
            body = await req.json()
            if call.endswith("mbedContents"):
                return {"embeddings": [{"values": [1.0, 0.0, 0.0]} for _ in body.get("requests", [])]}
            if not call.endswith(":generateContent"):
                return JSONResponse({"error": {"code": 404, "message": call, "status": "NOT_FOUND"}}, 404)
            return {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
                {"text": self.one_off(pc, "\n".join(_texts(body)))}]}}]}
        return app

    async def _conversation(self, ws, pc: str) -> None:
        from starlette.websockets import WebSocketDisconnect

        async def read():
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(m.get("code") or 1000)
            return json.loads(m.get("text") or m["bytes"])
        try:
            first = await read()
        except WebSocketDisconnect:
            return
        s = Live(self, pc, ws, first["setup"])
        side = not s.tools
        if no := next((v for k, v in self.refuse.items() if k in s.model), None):
            self.refused.append((self.world.now(), pc, s.model))
            await ws.close(*no)
            return
        await s.send(setupComplete={})
        worker = None
        if not side:
            self.sessions.append(s)
            worker = asyncio.create_task(s.talk())
        try:
            while True:
                m = await read()
                if not self.world.pcs[pc].online:
                    continue                                # the cable is out: nothing arrives
                if c := _get(m, "clientContent", "client_content"):
                    text = "\n".join(_texts(c.get("turns") or []))
                    if side:
                        await s.content(outputTranscription={"text": self.one_off(pc, text)})
                        await s.content(turnComplete=True)
                    elif _get(c, "turnComplete", "turn_complete", default=False):
                        s.busy += 1
                        s.turns.put_nowait((text, False))
                    else:
                        self.heard.append((self.world.now(), pc, text))
                        s.notes += "\n" + text
                        await s.remember()
                if r := _get(m, "toolResponse", "tool_response"):
                    for one in _get(r, "functionResponses", "function_responses", default=[]):
                        s.answers.put_nowait(one)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            s.closed = True
            s.busy = 0
            if worker:
                worker.cancel()
                e = (await asyncio.gather(worker, return_exceptions=True))[0]
                if isinstance(e, Exception):
                    self.errors.append(f"{pc}: {type(e).__name__}: {e}")

    async def rotate(self) -> bool:
        """Connections grow old, as with Google: a warning, and a minute later the end. True
        while a warned one is still open."""
        now = self.world.now()
        for s in self.sessions:
            if s.closed or not self.world.pcs[s.pc].online:
                continue
            age = (now - s.opened).total_seconds()
            if s.leaving is None and age >= SESSION_LIFE:
                s.leaving = now
                await s.send(goAway={"timeLeft": f"{GO_AWAY}s"})
            elif s.leaving and (now - s.leaving).total_seconds() > GO_AWAY:
                s.closed = True
                self.cut_off += 1
                await s.ws.close(1008, "The connection reached its maximum duration")
        return any(s.leaving and not s.closed and self.world.pcs[s.pc].online for s in self.sessions)


class PC:
    """One computer: its own copy of the code, its own memory and settings, one running Jarvis."""

    def __init__(self, world, name: str, settings: dict | None = None):
        self.world, self.name = world, name
        self.root = world.dir / name / "jarvis"
        self.online = True
        self.port = world.free_port()
        self.shown: list = []        # (time, kind, text) log lines, cards and panels
        self.proc = None
        self.output = self.root.parent / "output-0.txt"
        self.runs = 0
        self._sock = None
        self._answers: dict = {}
        self._n = 0
        self._lock = threading.Lock()
        world.copy_code(self.root)
        cfg = {"gemini_api_key": KEY, "assistant_name": "JARVIS", "user_name": "Yugam",
               "os_system": {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux"),
               **(settings or {})}
        cfg.setdefault("plugin_config", {}).setdefault("phone_link", {}).setdefault("device_name", name)
        self.config = self.root / "config" / "api_keys.json"
        self.config.write_text(json.dumps(cfg), encoding="utf-8")

    # ── on and off ───────────────────────────────────────────────────────────
    def start(self, wait: bool = True) -> None:
        assert self.proc is None or self.proc.poll() is not None, f"{self.name} is already running"
        self.runs += 1
        listener = socket.create_server(("127.0.0.1", 0))
        spec = {"name": self.name, "root": str(self.root), "control": listener.getsockname()[1],
                "gemini": self.world.gemini.port, "online": self.online, "port": self.port,
                "hub_port": self.world.hub_port(), "clock": self.world.moves}
        spec_file = self.root.parent / "spec.json"
        spec_file.write_text(json.dumps(spec), encoding="utf-8")
        home = self.root.parent / "home"
        home.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.lower().endswith("_proxy") and k not in ("JARVIS_SYNC_NO_THREAD", "OneDrive")}
        (home / ".gitconfig").write_text("[safe]\n\tdirectory = *\n", encoding="utf-8")
        env["HTTPS_PROXY"] = "http://127.0.0.1:9"        # for a client that finds hosts without Python (ddgs)
        env.update(HOME=str(home), USERPROFILE=str(home), QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1",
                   PYTHONUNBUFFERED="1", APPDATA=str(home), LOCALAPPDATA=str(home))
        self.output = self.root.parent / f"output-{self.runs}.txt"
        with open(self.output, "wb") as out:
            self.proc = subprocess.Popen([sys.executable, str(self.root / "core/_wholeday/pc.py"), str(spec_file)],
                                         stdout=out, stderr=subprocess.STDOUT, env=env, cwd=self.root)
        listener.settimeout(90)
        self._sock, _ = listener.accept()
        listener.close()
        up = threading.Event()
        threading.Thread(target=self._listen, args=(self._sock, up), daemon=True).start()
        self.world.check(up.wait(90), f"{self.name} did not start:\n{self.tail()}")
        if wait:
            self.world.eventually(self.ready, f"{self.name} to be ready to talk")

    def ready(self) -> bool:
        return bool(self.run("a = addons.assistant(); out = bool(a and a.session)"))

    def _listen(self, sock, up) -> None:
        try:
            for line in sock.makefile("r", encoding="utf-8"):
                m = json.loads(line)
                if "shown" in m:
                    when, kind, text = m["shown"]
                    self.shown.append((datetime.fromtimestamp(when), kind, text))
                elif "up" in m:
                    up.set()
                else:
                    slot = self._answers.pop(m["id"], None)
                    if slot:
                        slot.append(m)
                        slot[0].set()
        except (OSError, ValueError):
            pass

    def _ask(self, **m):
        with self._lock:
            self._n += 1
            m["id"] = self._n
            slot = self._answers[self._n] = [threading.Event()]
            self._sock.sendall((json.dumps(m) + "\n").encode())
        assert slot[0].wait(PATIENCE), f"{self.name} did not answer {m}:\n{self.tail()}"
        assert slot[1]["ok"], f"{self.name}: {slot[1]['out']} in {m.get('code')}"
        return slot[1]["out"]

    def run(self, code: str):
        """Python run inside that Jarvis; it hands back `out`. Knows ui, addons, time, clock."""
        return self._ask(do="run", code=code)

    @property
    def spoken(self) -> list:
        """(time, text) of every answer that arrived. What Gemini said into a connection that
        was just closing is not in it: nobody heard that."""
        return [(t, s.partition(": ")[2]) for t, k, s in list(self.shown)
                if k == "log" and s.startswith("JARVIS: ")]

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def quit(self) -> None:
        """Tray, Quit."""
        self.run("ui.request_quit()")
        try:
            self.proc.wait(PATIENCE)
        except subprocess.TimeoutExpired:
            self.crash()
            raise AssertionError(f"{self.name} did not close:\n{self.tail()}")

    def crash(self) -> None:
        """The power goes."""
        if self.running:
            self.proc.kill()
            self.proc.wait(PATIENCE)

    def internet(self, on: bool) -> None:
        self.online = on
        if self.running:
            self._ask(do="net", online=on)

    def sit_down(self) -> None:
        """Yugam uses this computer from now on, and leaves the others. (Until somebody sits down, no
        computer knows whether it is used, as on Linux.)"""
        for pc in self.world.pcs.values():
            if pc.running:
                pc.run("from core import attention, presence\nleft = time.monotonic()\n"
                       f"presence.idle_seconds = attention.env['idle'] = lambda: {pc is self and '60.0' or 'time.monotonic() - left'}")

    # ── talking to it, and what came of it ───────────────────────────────────
    def type(self, text: str) -> None:
        self.run(f"ui.on_text_command({text!r})")

    def speak(self, text: str) -> None:
        """Said into the microphone: Gemini hears it and sends back what it heard."""
        s = self.world.gemini.live(self.name)
        assert s, f"{self.name} has no conversation to speak into"
        s.busy += 1
        self.world.loop.call_soon_threadsafe(s.turns.put_nowait, (text, True))

    def ask(self, text: str, spoken: bool = False) -> str:
        """Say something and wait for the answer that shows up in the log (not something Jarvis
        brought up by himself just then, see Gemini.answer)."""
        self.world.eventually(self.ready, f"{self.name} to be ready to talk")
        n = len(self.shown)
        (self.speak if spoken else self.type)(text)

        def answer():
            return next((t.partition(": ")[2] for _, k, t in list(self.shown[n:])
                         if k == "log" and t.startswith("JARVIS: ") and not t.startswith("JARVIS: ([")), None)
        return self.world.eventually(answer, f"{self.name} to answer {text!r}")

    def said(self, text: str, since: datetime | None = None) -> list:
        """When it said something containing `text` aloud."""
        return [t for t, s in self.spoken if text in s and (since is None or t >= since)]

    def reminded(self, text: str, since: datetime | None = None) -> list:
        """When it reminded the user of `text`: aloud, or on screen while offline."""
        return [t for t, s in self.spoken if (since is None or t >= since) and (
            s == f"Reminder: {text}" or s.startswith(("([REMINDER", "([SYSTEM] Say exactly")) and text in s)]

    def saw(self, text: str, since: datetime | None = None) -> list:
        return [t for t, _, s in list(self.shown) if text in s and (since is None or t >= since)]

    def memory(self) -> dict:
        """{key: value} of everything it knows about the user."""
        p = self.root / "memory" / "long_term.json"
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return {k: v.get("value") if isinstance(v, dict) else v
                for c in data.values() if isinstance(c, dict) for k, v in c.items()}

    def synced(self) -> str:
        """How its last round of device sync went."""
        return self.run("from plugins import device_sync as d\nout = repr(d._status)")

    def tail(self, n: int = 40) -> str:
        try:
            lines = self.output.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join([x[:300] for x in lines if "HTTPSConnectionPool" not in x][-n:])
        except OSError:
            return ""

    def tracebacks(self) -> list[str]:
        out = []
        for i in range(1, self.runs + 1):
            text = (self.root.parent / f"output-{i}.txt").read_text(encoding="utf-8", errors="replace")
            out += re.findall(r"Traceback \(most recent call last\):\n(?:.*\n)*?\S.*", text)
        return out


class Phone:
    """The Jarvis app as far as the PC can tell: pairs once, keeps its socket, comes back by itself."""

    def __init__(self, pc: PC, name: str = "OnePlus 13"):
        self.pc, self.name = pc, name
        self.token = self.device = ""
        self.ws = None
        self.got: list[dict] = []
        self.does = lambda action, args: "done"

    @property
    def _url(self) -> str:
        return f"http://127.0.0.1:{self.pc.port}"

    def _post(self, path: str, body: dict) -> dict:
        import requests
        with requests.Session() as s:
            s.trust_env = False
            r = s.post(self._url + path, json=body, timeout=15,
                       headers={"Authorization": f"Bearer {self.token}"})
        r.raise_for_status()
        return r.json()

    def pair(self) -> None:
        key = self.pc.run("out = addons.assistant()._dashboard.new_key()")
        a = self._post("/api/pair", {"pin": key, "name": self.name})
        self.token, self.device = a["token"], a["device_token"]
        self.connect()

    def connect(self) -> None:
        """What the app does when its link is down: sign in with the device token, open the socket."""
        from websockets.sync.client import connect
        self.close()
        self.token = self._post("/api/device-login", {"device_token": self.device})["token"]
        self.ws = connect(self._url.replace("http", "ws") + f"/ws?token={self.token}", proxy=None)
        threading.Thread(target=self._listen, args=(self.ws,), daemon=True).start()
        self.send(type="hello", name=self.name, abilities=["notify", "aircon"])
        self.pc.world.eventually(lambda: self.pc.run(
            "out = addons.assistant()._dashboard.phone_info()"), "the phone to be linked")

    def close(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None

    @property
    def linked(self) -> bool:
        return self.ws is not None and self.ws.state.name == "OPEN"

    def send(self, **m) -> None:
        self.ws.send(json.dumps(m))

    def _listen(self, ws) -> None:
        try:
            for raw in ws:
                m = json.loads(raw)
                self.got.append(m)
                if m.get("type") == "phone_action":
                    text = self.does(m["action"], m.get("args") or {})
                    ws.send(json.dumps({"type": "result", "id": m["id"], "ok": True, "text": text}))
        except Exception:
            pass

    def ask(self, text: str) -> str:
        n = len(self.got)
        self._post("/api/command", {"text": text})
        return self.pc.world.eventually(lambda: next(
            (m["text"] for m in self.got[n:] if m.get("type") == "log" and m.get("speaker") == "jarvis"
             and not m["text"].startswith("([")),          # something Jarvis brought up himself just then
            None), f"the phone to get an answer to {text!r}")

    def exchange(self, changes=(), turns=()) -> dict:
        """What the app sends when its link comes up: what it learned and said without the PC."""
        n = len(self.got)
        self.send(type="phone_memory", changes=list(changes), turns=list(turns), last=len(changes))
        return self.pc.world.eventually(lambda: next(
            (m for m in self.got[n:] if m.get("type") == "phone_memory"), None), "the memory exchange")


class World:
    def __init__(self, start: datetime):
        self.dir = Path(tempfile.mkdtemp(prefix="jarvis-days-")).resolve()     # not RUNNER~1: plugins are found by their full path
        self._start = start
        self.pcs: dict[str, PC] = {}
        self.gemini = Gemini(self)
        self.hub: PC | None = None
        self._ports: list = []

    def __enter__(self):
        import uvicorn
        self.moves = [(time.time(), self._start.timestamp() - time.time())]
        # Code files are older than the first day; without this they'd count as just written.
        self.gemini.port = self.free_port()
        self.data = self.dir / "data.git"
        subprocess.run(["git", "init", "--bare", "--quiet", str(self.data)], check=True)
        ready = threading.Event()
        self._server = uvicorn.Server(uvicorn.Config(
            self.gemini.app(), host="127.0.0.1", port=self.gemini.port, log_level="error"))

        async def serve():
            self.loop = asyncio.get_running_loop()
            ready.set()
            await self._server.serve()
        threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start()
        assert ready.wait(20)
        self.eventually(lambda: self._server.started, "the fake Gemini")
        return self

    def __exit__(self, kind, e, tb):
        for pc in self.pcs.values():
            pc.crash()
        self._server.should_exit = True
        if kind is None or not os.environ.get("JARVIS_KEEP_DAYS"):
            shutil.rmtree(self.dir, ignore_errors=True)
        else:
            print(f"kept for a look: {self.dir}")

    def free_port(self) -> int:
        """Below the ports the system hands out itself, and at random: other days run beside this one."""
        while True:
            port = random.SystemRandom().randrange(10000, 30000, 2)
            if port in self._ports:
                continue
            try:
                for p in (port, port + 1):
                    with socket.socket() as s:
                        s.bind(("127.0.0.1", p))
            except OSError:
                continue
            self._ports += [port, port + 1]
            return port

    def hub_port(self) -> int:
        return self.hub.port if self.hub else 9

    def copy_code(self, to: Path) -> None:
        skip = shutil.ignore_patterns(".git", ".github", "android", "docs", "__pycache__", "logs", "reports",
                                      "*.md", ".venv", "venv", "env", "voices", "*.enc", "_tests*", "_*_tests.py")
        shutil.copytree(REPO, to, ignore=lambda d, names: set(skip(d, names)) | (
            {n for n in names if n not in ("__init__.py", "jarvis.ico")} if Path(d) == REPO / "config" else
            {n for n in names if not n.endswith(".py")} if Path(d) == REPO / "memory" else set()))

    def pc(self, name: str, hub: bool = False, sync: bool = True, **settings) -> PC:
        plug = settings.setdefault("plugin_config", {})
        if hub:
            plug.setdefault("conversation", {})["hub_mode"] = True
        if sync:
            plug["device_sync"] = {"enabled": True, "method": "git", "remote": str(self.data),
                                   "branch": "jarvis-data", "passphrase": PASSPHRASE,
                                   "folder": str(self.dir / name / "data")}
        pc = self.pcs[name] = PC(self, name, settings)
        if hub:
            self.hub = pc
        return pc

    # ── time ─────────────────────────────────────────────────────────────────
    def now(self) -> datetime:
        return datetime.fromtimestamp(time.time() + self.moves[-1][1])

    def check(self, ok, what: str) -> None:
        assert ok, what

    def eventually(self, probe, what: str, seconds: float = PATIENCE):
        """Wait (real time) for something that needs no simulated time to pass."""
        end, nap = time.monotonic() + seconds, 0.002
        while True:
            if (r := probe()) not in (None, False, [], {}):
                return r
            if time.monotonic() > end:
                raise AssertionError(f"at {self.now():%a %H:%M}, waited in vain for {what}\n" + "\n".join(
                    f"--- {p.name}\n{p.tail(15)}" for p in self.pcs.values() if p.running))
            time.sleep(nap)
            nap = min(nap * 1.5, 0.05)

    def live_until(self, probe, what: str, minutes: float = 10) -> None:
        """Live on in small steps until this happens. For what takes both kinds of time: a slow
        machine is still at the real part when the simulated minutes it should need are over."""
        end = self.now() + timedelta(minutes=minutes)
        while not probe() and self.now() < end:
            self.step(5)
            time.sleep(0.1)
        self.eventually(probe, what)

    def settle(self, seconds: float = PATIENCE) -> None:
        """Let answers that are under way finish."""
        self.eventually(lambda: not any(
            s.busy for s in self.gemini.sessions if not s.closed and self.pcs[s.pc].online),
            "Gemini to finish answering", seconds)
        self.eventually(lambda: not any(pc.running and pc._ask(do="busy") for pc in self.pcs.values()),
                        "every Jarvis to have its answer, and a connection or a reason to wait", seconds)

    def activity(self) -> int:
        return len(self.gemini.heard) + sum(len(pc.shown) for pc in self.pcs.values())

    def _move(self, seconds: float) -> None:
        self.moves.append((time.time(), self.moves[-1][1] + seconds))
        for pc in self.pcs.values():
            if pc.running:
                pc._ask(do="clock", offset=self.moves[-1][1])

    def step(self, seconds: float) -> None:
        """One jump, after which everything that became due gets the real time it needs."""
        before = self.activity()
        self._move(seconds)
        time.sleep(0.015)
        self.settle()
        for _ in range(int(GO_AWAY)):            # told to reconnect: a minute to do it in
            if not asyncio.run_coroutine_threadsafe(self.gemini.rotate(), self.loop).result(PATIENCE):
                break
            time.sleep(0.05)
            self._move(1.0)
            self.settle()
        while self.activity() != before:         # something came of it: let it run its course
            before = self.activity()
            time.sleep(0.15)
            self.settle()

    def until(self, hour: int, minute: int = 0, each: float = 300.0) -> None:
        """Live on until the next time the clock shows this."""
        at = self.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= self.now():
            at += timedelta(days=1)
        while (left := (at - self.now()).total_seconds()) > 0:
            self.step(min(left, each))

    def minutes(self, n: float, each: float = 30.0) -> None:
        end = self.now() + timedelta(minutes=n)
        while (left := (end - self.now()).total_seconds()) > 0:
            self.step(min(left, each))

    def sync(self, rounds: int = 3) -> None:
        """Until every running PC has had this many more rounds of device sync. git takes real time,
        on Windows seconds of it, so counting minutes instead would be a race."""
        left = {pc: rounds for pc in self.pcs.values() if pc.running}
        last = {pc: pc.synced() for pc in left}
        for _ in range(200):
            self.step(10)
            time.sleep(0.05)
            for pc in list(left):
                if (now := pc.synced()) != last[pc]:
                    last[pc], left[pc] = now, left[pc] - 1
                    if left[pc] <= 0:
                        del left[pc]
            if not left:
                return
        raise AssertionError("no round of device sync: " + ", ".join(f"{pc.name} {last[pc]}" for pc in left))
