"""
core/_wholeday/pc.py — one simulated computer: the real main.py in a world that isn't real.

    python core/_wholeday/pc.py <spec.json>          (started by world.py, never by hand)

Everything of Jarvis runs as it is: the window (offscreen), the engine, every plugin's
background thread, the phone page, device sync through git. Only what surrounds it is replaced,
before main.py is imported:

    the clock     time, datetime and the app's own waits follow the simulation, so "tomorrow
                  at 08:00" comes when the test says so. Libraries (sockets, asyncio, uvicorn)
                  keep real time, or every open connection would time out at each jump.
    the network   only this computer, plus Google's address, which leads to the fake Gemini.
                  `online` false makes names stop resolving and git fail, as with no internet.
    the sound     no microphone; what is played is thrown away.
    programs      only git runs. Schedulers (schtasks, systemd-run, launchctl) say yes and do
                  nothing: running the tests must never change the computer they run on.

The test steers it over one local connection, one JSON object per line (see `Remote`).
"""
from __future__ import annotations

import heapq
import json
import os
import sys
import threading
import time
import types

GEMINI_HOST = "generativelanguage.googleapis.com"
SHORT = 0.2                 # seconds; shorter waits are left to real time
SCHEDULERS = ("schtasks", "systemd-run", "launchctl")


class Clock:
    """Simulated time = real time + an offset the test moves forward."""

    def __init__(self, root: str, moves: list):
        self.root = os.path.normcase(os.path.abspath(root)) + os.sep
        self.real_time, self.real_mono, self.real_sleep = time.time, time.monotonic, time.sleep
        self.moves = [tuple(m) for m in moves]        # (real time, offset from then on)
        self.offset = self.first = self.moves[-1][1]
        self.moved = threading.Condition()
        self.after_move: list = []                    # called at once, e.g. by the microphone
        self.pausing: dict = {}                       # function -> how many of it wait for time to pass
        self.waiting: list = []                       # events somebody waits on with a time limit
        self.wakes: dict = {}                         # each pause under way -> when it is over
        self.working: dict = {}                       # work handed to a thread -> [real start, its thread]
        self.asleep: set = set()                      # threads that wait for time to pass
        self._timers: list = []                       # (simulated monotonic, n, loop, future)
        self._n = 0

    def time(self) -> float:
        return self.real_time() + self.offset

    def mono(self) -> float:
        return self.real_mono() + self.offset - self.first

    def move(self, offset: float) -> None:
        with self.moved:
            self.offset = offset
            self.moves.append((self.real_time(), offset))
            for fn in list(self.after_move):
                fn()
            now, due = self.mono(), []
            while self._timers and self._timers[0][0] <= now:
                due.append(heapq.heappop(self._timers))
            self.moved.notify_all()
            waiting = list(self.waiting)
        for event in waiting:
            with event._cond:
                event._cond.notify_all()
        for _, _, loop, fut in due:
            try:
                loop.call_soon_threadsafe(lambda f=fut: f.done() or f.set_result(None))
            except RuntimeError:
                pass                                   # that loop has ended

    def at_work(self) -> bool:
        """Is something done in a thread that is over in a moment of real time (a look at whether
        the internet is there, a file)? Time that moves on meanwhile would cut it short. What takes
        longer is a listener, or stuck, and isn't waited for."""
        now = self.real_mono()
        return (any(now - start < 3 and thread not in self.asleep
                    for start, thread in list(self.working.values()))
                or any(t.name == "net-probe" for t in threading.enumerate()))

    def waking(self) -> bool:
        """Did the last move end a pause whose code has not gone on yet? On a busy machine a thread
        can take longer to wake than the test needs to move on by an hour."""
        if self.real_time() - self.moves[-1][0] > 2:
            return False                              # it never will (its loop has ended)
        now = self.mono()
        return any(end <= now for end in list(self.wakes.values()))

    def at(self, real: float) -> float:
        """What the simulated clock said at that real moment (file times)."""
        offset = self.moves[0][1]
        for when, value in self.moves:
            if when > real:
                break
            offset = value
        return real + offset

    def mine(self, frame) -> bool:
        """Is this Jarvis's own code (rather than a library's)?"""
        name = os.path.normcase(frame.f_code.co_filename)
        return name.startswith(self.root) or not os.path.isabs(name)

    # ── replacements ─────────────────────────────────────────────────────────
    def install(self) -> None:
        import asyncio
        import datetime
        import pydantic.v1  # noqa: F401  (its own date classes can't be built on the simulated ones)
        import queue  # noqa: F401  (takes its own reference to the real clock first)
        import selectors  # noqa: F401
        import socket  # noqa: F401
        import subprocess  # noqa: F401
        clock = self

        def monotonic():
            return clock.mono() if clock.mine(sys._getframe(1)) else clock.real_mono()

        def sleep(seconds):
            if seconds < SHORT or not clock.mine(sys._getframe(1)):
                return clock.real_sleep(seconds)
            end, who = clock.mono() + seconds, sys._getframe(1).f_code.co_name
            with clock.moved:
                clock.pausing[who] = clock.pausing.get(who, 0) + 1
                me = object()
                clock.wakes[me] = end
                clock.asleep.add(threading.get_ident())
                while (left := end - clock.mono()) > 0:
                    clock.moved.wait(left)
                clock.asleep.discard(threading.get_ident())
                del clock.wakes[me]
                clock.pausing[who] -= 1

        for name in ("localtime", "gmtime", "ctime"):
            real = getattr(time, name)
            setattr(time, name, lambda s=None, _r=real: _r(clock.time() if s is None else s))
        real_strftime = time.strftime
        time.strftime = lambda f, t=None: real_strftime(f, time.localtime() if t is None else t)
        time.time, time.monotonic, time.sleep = self.time, monotonic, sleep
        time.time_ns = lambda: int(clock.time() * 1e9)

        # Event.wait and Timer: most background loops pause on one.
        real_wait = threading.Event.wait

        def wait(event, timeout=None):
            f = sys._getframe(1)
            timer = f.f_code.co_name == "run" and isinstance(f.f_locals.get("self"), threading.Timer)
            if timeout is None or timeout < SHORT or not (timer or clock.mine(f)):
                return real_wait(event, timeout)
            end = clock.mono() + timeout
            me = object()
            with clock.moved:
                clock.wakes[me] = end
                clock.asleep.add(threading.get_ident())
                clock.waiting.append(event)
            try:
                while (left := end - clock.mono()) > 0 and not event.is_set():
                    real_wait(event, min(left, 0.05))        # move() cuts this short
            finally:
                with clock.moved:
                    clock.waiting.remove(event)
                    clock.asleep.discard(threading.get_ident())
                    del clock.wakes[me]
            return event.is_set()
        threading.Event.wait = wait

        real_to_thread = asyncio.to_thread

        def to_thread(fn, /, *a, **k):
            if not clock.mine(sys._getframe(1)):
                return real_to_thread(fn, *a, **k)

            def work():
                me = object()
                clock.working[me] = (clock.real_mono(), threading.get_ident())
                try:
                    return fn(*a, **k)
                finally:
                    del clock.working[me]
            return real_to_thread(work)
        asyncio.to_thread = asyncio.threads.to_thread = to_thread

        real_asleep = asyncio.sleep

        async def pause(seconds, result, who):
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            with clock.moved:
                clock._n += 1
                clock.pausing[who] = clock.pausing.get(who, 0) + 1
                heapq.heappush(clock._timers, (clock.mono() + seconds, clock._n, loop, fut))
                clock.wakes[fut] = clock.mono() + seconds
            fallback = loop.call_later(seconds, lambda: fut.done() or fut.set_result(None))
            try:
                await fut
            finally:
                fallback.cancel()
                fut.cancel()
                with clock.moved:
                    clock.wakes.pop(fut, None)
                    clock.pausing[who] -= 1
            return result

        def asleep(delay, result=None):
            if delay < SHORT or not clock.mine(sys._getframe(1)):
                return real_asleep(delay, result)
            return pause(delay, result, sys._getframe(1).f_code.co_name)
        asyncio.sleep = asyncio.tasks.sleep = asleep

        # datetime
        real_dt, real_date = datetime.datetime, datetime.date

        class LikeReal(type):
            def __instancecheck__(cls, x):
                return isinstance(x, cls._real)

            def __subclasscheck__(cls, c):
                return issubclass(c, cls._real)

        class SimDatetime(real_dt, metaclass=LikeReal):
            _real = real_dt

            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(clock.time(), tz)

            @classmethod
            def today(cls):
                return cls.now()

            @classmethod
            def utcnow(cls):
                return cls.now(datetime.timezone.utc).replace(tzinfo=None)

        class SimDate(real_date, metaclass=LikeReal):
            _real = real_date

            @classmethod
            def today(cls):
                return cls.fromtimestamp(clock.time())

        for cls, name in ((SimDatetime, "datetime"), (SimDate, "date")):
            cls.__module__, cls.__qualname__, cls.__name__ = "datetime", name, name
        datetime.datetime, datetime.date = SimDatetime, SimDate

        # File times are compared with the clock ("changed since the last round?").
        real_stat = os.stat

        def stat(path, *a, **kw):
            s = real_stat(path, *a, **kw)
            try:
                times = {n: clock.at(getattr(s, n)) for n in ("st_atime", "st_mtime", "st_ctime")}
                extra = {n: getattr(s, n) for n in dir(s) if n.startswith("st_")}
                extra.update(times)
                extra.update({n + "_ns": int(v * 1e9) for n, v in times.items()})
                return os.stat_result(tuple(s)[:10], extra)
            except Exception:
                return s
        os.stat = stat


class Net:
    """The network card: this computer always, the internet when `online`."""

    def __init__(self, port: int, online: bool):
        self.port, self.online = port, online

    def install(self) -> None:
        import socket
        import subprocess
        real = socket.getaddrinfo
        try:                                    # this computer's own address: the home Wi-Fi
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as k:
                k.connect(("10.255.255.255", 1))
                own = k.getsockname()[0]
        except OSError:
            own = "127.0.0.1"
        here = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "::", "", own}

        def getaddrinfo(host, port, *a, **kw):
            name = host.decode() if isinstance(host, bytes) else host
            if name is None or name in here:
                return real(host, port, *a, **kw)
            if self.online and name == GEMINI_HOST:
                return real("127.0.0.1", self.port, *a, **kw)
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        socket.getaddrinfo = getaddrinfo

        real_popen = subprocess.Popen.__init__

        def popen(proc, args, *a, **kw):
            words = [str(w) for w in args] if isinstance(args, (list, tuple)) else str(args).split()
            program = os.path.basename(words[0]).lower().removesuffix(".exe") if words else ""
            if program in SCHEDULERS:
                args, kw["shell"] = [sys.executable, "-c", ""], False
            elif program != "git":
                raise FileNotFoundError(2, "not in this simulated computer", program)
            real_popen(proc, args, *a, **kw)
        subprocess.Popen.__init__ = popen
        import shutil
        which = shutil.which
        shutil.which = lambda cmd, *a, **kw: (
            which(cmd, *a, **kw) if cmd == "git" else str(cmd) if cmd in SCHEDULERS else None)


def fake_sound(clock: Clock) -> None:
    class PortAudioError(Exception):
        pass

    class Stream:
        active, latency, device = True, 0.05, None

        def __init__(self, *a, **kw): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def start(self): ...
        def stop(self): ...
        def abort(self): ...
        def close(self): ...
        def write(self, data): ...

    class Microphone(Stream):
        """A quiet room: silence, at least once a second and after every jump of the clock."""

        def __init__(self, *a, callback=None, blocksize=1024, **kw):
            self.callback, self.frames, self.open = callback, blocksize or 1024, False

        def start(self):
            self.open = True
            clock.after_move.append(self.frame)
            threading.Thread(target=self.run, daemon=True, name="simulated-mic").start()

        def close(self):
            self.open = False
            if self.frame in clock.after_move:
                clock.after_move.remove(self.frame)

        stop = abort = close

        def __enter__(self):
            self.start()
            return self

        def __exit__(self, *a):
            self.close()

        def frame(self):
            import numpy as np
            if self.open and self.callback:
                try:
                    self.callback(np.zeros((self.frames, 1), dtype="int16"), self.frames, None, None)
                except Exception as e:
                    print(f"[simulated mic] {type(e).__name__}: {e}")

        def run(self):
            while self.open:
                self.frame()
                clock.real_sleep(1.0)

    sd = types.ModuleType("sounddevice")
    sd.PortAudioError = PortAudioError
    sd.InputStream = sd.RawInputStream = Microphone
    sd.OutputStream = sd.RawOutputStream = Stream
    sd.default = types.SimpleNamespace(device=(-1, -1), samplerate=None, hostapi=0)
    sd.query_devices = lambda *a, **kw: []
    sd.query_hostapis = lambda *a, **kw: []
    sd.play = sd.stop = sd.wait = sd._terminate = sd._initialize = lambda *a, **kw: None
    sys.modules["sounddevice"] = sd


class Remote:
    """The test's hand on this computer. In: {"id", "do": "clock"|"net"|"run", ...}. Out:
    {"id", "ok", "out"} for each, and {"shown": [simulated time, kind, text]} for all it shows."""

    def __init__(self, port: int, clock: Clock, net: Net):
        import socket
        self.clock, self.net = clock, net
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.lock = threading.Lock()
        self.names: dict = {}

    def send(self, msg: dict) -> None:
        with self.lock:
            self.sock.sendall((json.dumps(msg, default=str) + "\n").encode())

    def shown(self, kind: str, text: str) -> None:
        try:
            self.send({"shown": [self.clock.time(), kind, text]})
        except OSError:
            pass

    def _do(self, m: dict):
        if m["do"] == "clock":
            self.clock.move(m["offset"])
        elif m["do"] == "net":
            self.net.online = m["online"]
        elif m["do"] == "busy":
            if self.clock.waking() or self.clock.at_work():
                return True
            a = sys.modules["core.addons"].assistant()
            if a is None:
                return False
            sync = sys.modules.get("plugins.device_sync")
            if sync is not None and sync._lock.locked():
                return True
            if a.session is None:               # on its way to a session, unless it waits to try again
                return not any(self.clock.pausing.get(f) for f in ("run", "confirm_down"))
            return self.net.online and (a._rx_deadline is not None or a._tools_running > 0)
        elif m["do"] == "run":
            names = dict(self.names)
            exec(m["code"], names)
            return names.get("out")

    def serve(self) -> None:
        def handle(m):
            try:
                self.send({"id": m["id"], "ok": True, "out": self._do(m)})
            except Exception as e:
                self.send({"id": m["id"], "ok": False, "out": f"{type(e).__name__}: {e}"})
        for line in self.sock.makefile("r", encoding="utf-8"):
            m = json.loads(line)
            if m["do"] == "run":
                threading.Thread(target=handle, args=(m,), daemon=True).start()
            else:
                handle(m)
        os._exit(3)                              # the test is gone; don't stay behind


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") as f:
        spec = json.load(f)
    root = spec["root"]
    sys.path[0] = root
    os.chdir(root)
    clock = Clock(root, spec["clock"])
    net = Net(spec["gemini"], spec["online"])
    clock.install()
    net.install()
    fake_sound(clock)
    import traceback                             # in one piece, or another thread's line lands in the middle of it

    def print_exception(*error, file=None, **kw):       # print_exc goes through it too
        (file or sys.stderr).write("".join(traceback.format_exception(*error, **kw)))
    traceback.print_exception = print_exception
    import platform
    import socket
    platform.node = socket.gethostname = lambda: spec["name"]
    remote = Remote(spec["control"], clock, net)

    # Gemini over an ordinary socket: the SDK insists on wss.
    os.environ["GOOGLE_GEMINI_BASE_URL"] = f"http://{GEMINI_HOST}:{spec['gemini']}/{spec['name']}"
    import google.genai.live as live
    connect = live.ws_connect

    def ws_connect(uri, **kw):
        kw.pop("ssl", None)
        kw["proxy"] = None
        return connect(uri.replace("wss://", "ws://", 1), **kw)
    live.ws_connect = ws_connect

    import psutil                                # how busy the test machine is isn't part of the day
    psutil.cpu_percent = lambda interval=None, percpu=False: [5.0] * (psutil.cpu_count() or 1) if percpu else 5.0
    from core import attention, gitsync, hub_role, offline, presence
    # Whether somebody uses the test machine isn't either: nobody knows, as on Linux.
    presence.idle_seconds, attention.env["idle"] = (lambda: 0.0), (lambda: 1e9)
    from plugins import phone_alerts
    phone_alerts.idle_seconds = lambda: 0.0
    # ... nor what else runs on it, such as the window the tests are started from.
    presence.full_screen, presence.mic_in_use_by = (lambda: False), (lambda: "")
    offline._behind_proxy = lambda: False       # world.py names a dead one, for what goes past Net
    git = gitsync._run

    def run_git(args, *a, **kw):
        if args[0] in ("ls-remote", "fetch", "push") and not net.online:
            if kw.get("check", True):
                raise gitsync.GitError(f"git {args[0]} failed: could not resolve host")
            import subprocess
            return subprocess.CompletedProcess(args, 128, "", "could not resolve host")
        return git(args, *a, **kw)
    gitsync._run = run_git
    import dashboard.server as server
    server.PORT, server.SECURE_PORT = spec["port"], spec["port"] + 1
    server.report_network_access = lambda *ports: True      # never touch the firewall
    hub_role.PORT = spec["hub_port"]

    import ui
    for method, kind in (("write_log", "log"), ("show_notice", "notice"), ("show_content", "panel")):
        real = getattr(ui.JarvisUI, method)

        def show(self, *a, _real=real, _kind=kind, **kw):
            remote.shown(_kind, "\n".join(str(x) for x in a[:2]))
            return _real(self, *a, **kw)
        setattr(ui.JarvisUI, method, show)
    init = ui.JarvisUI.__init__

    def made(self, *a, **kw):
        init(self, *a, **kw)
        remote.names["ui"] = self
        threading.Thread(target=remote.serve, daemon=True, name="simulation").start()
        remote.send({"up": os.getpid()})
    ui.JarvisUI.__init__ = made

    from core import addons
    remote.names.update(addons=addons, time=time, threading=threading, clock=clock)
    sys.argv = ["main.py"]
    import runpy
    runpy.run_path(os.path.join(root, "main.py"), run_name="__main__")


if __name__ == "__main__":
    main()
