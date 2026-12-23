"""
core/box.py — the hub without a screen: a Raspberry Pi, or any small Linux computer that stays on.

    python -m core.box               run it (what the service does; hub-setup.sh sets that up)
    python -m core.box join          first time: bring settings and codes over with the sync passphrase
    python -m core.box take-over     make this computer the hub; the present one hands the home over and stops
    python -m core.box pair          an address and a one-time key for a new phone
    python -m core.box check         can everything it needs be loaded?
    python -m core.box status        what still needs doing

It is the home part of Jarvis with no window, microphone or voice: the home page and phone link (dashboard/server.py),
routines, AC plans and timers, presence, reminders passed on to the phone, device sync and self-care. All of that is
the same code the PCs run. This file only stands in for main.py and the window, and needs requirements-hub.txt instead
of requirements.txt. What it can't do is in LIMITS, which the home page shows.

It keeps itself going: systemd starts it at boot and restarts it when it stops or no longer answers (`_alive`), and
at night it takes updates, going back to the old version if the new one doesn't load (`update`).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

TOOLS = ("aircon", "ac_comfort", "ir_remote", "home_routines", "home_assistant", "home_scenes", "home_energy",
         "home_health", "home_watch", "phone_control", "shopping_list")
OTHERS = ("device_sync", "phone_alerts", "backup", "hub")
LIMITS = (
    "Talking: this hub has no voice. Your phone and PCs answer you, and pass home requests on to it.",
    "Anything on a PC (lock, open apps, files). A timed routine leaves those steps out.",
    "Email, calendar, price watches and briefings. They run on your PCs, while those are on.",
    "The AC and remotes still go out through your phone, so it has to be in the room.",
    "While your phone is linked to this hub, a PC can't read its messages, make calls with it or swap files with it.",
)
ROUTINE = "run the home routine "
CLOCK_SECONDS = 180.0
UPDATE_HOUR = 4
ALIVE_SECONDS = 60.0
running = False                 # this process is the box (core/hub_role.is_box)


class Screen:
    """Stands in for the window. What would appear on it goes to the linked phones."""

    def __init__(self, box: "Box"):
        self._box = box

    def write_log(self, text, *_a, **_k) -> None:
        print(text, flush=True)

    def show_content(self, title, text, *_a, **_k) -> None:
        self._box.send({"type": "card", "title": str(title), "text": str(text)[:6000], "kind": "panel"})

    def show_notice(self, title, text, kind="info", *_a, **_k) -> None:
        self._box.send({"type": "card", "title": str(title), "text": str(text)[:6000], "kind": str(kind)})

    def show_confirm(self, title, detail, *_a, **_k) -> None:
        self._box.send({"type": "card", "title": str(title), "text": str(detail)[:6000], "kind": "confirm"})

    def hide_confirm(self, *_a, **_k) -> None:
        self._box.send({"type": "card", "title": "", "text": "", "kind": "confirm_done"})

    def run_tool(self, name: str, args: dict) -> str:
        from core import outcome
        if name not in TOOLS:
            return outcome.failed(name, "that needs a PC; this hub only looks after the home")
        return importlib.import_module(f"plugins.{name}").run(dict(args or {}), player=self, session_memory=None)

    def __getattr__(self, name):                    # anything else a tool does to a window does nothing here
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: None


class Box:
    """Stands in for JarvisLive (main.py) wherever the shared code asks for the running assistant."""

    session = None

    def __init__(self):
        self.ui = Screen(self)
        self._dashboard = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.stopped: asyncio.Event | None = None
        self.exit_code = 0

    def can_phrase(self) -> bool:
        return False

    def say_plain(self, text: str) -> bool:
        """A "say …" step: shown on the phone, since nothing here can speak."""
        if not getattr(self._dashboard, "_phones", None):
            return False
        self.ui.show_notice("Jarvis", text)
        return True

    def say_unprompted(self, _instruction, _plain, lost) -> bool:
        lost()
        return False

    def carry_on_here(self) -> None:
        pass

    def send(self, msg: dict) -> None:
        if self._loop is not None and self._dashboard is not None:
            self._loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self._dashboard.broadcast(msg)))

    def answer(self, text: str) -> str:
        """A line typed on the phone page. Home commands work by rule; for the rest it says who can."""
        from core import quick_commands as Q
        q = Q.match(text) if Q.allowed() else None
        if q is not None and (not q.tool or q.tool in TOOLS):
            result = self.ui.run_tool(q.tool, q.args) if q.tool else ""
            from core import outcome
            return Q.answer(q, result) or outcome.unwrap(result)[:300]
        name = text.strip()
        if name.lower().startswith(ROUTINE):            # what the phone sends for "goodnight" (Routines.kt)
            name = name[len(ROUTINE):].split(" (asked")[0].strip()
        from core.home import service, store
        k = store.find(name, store.load())
        if k or store.from_template(name):
            r = service.run_routine(name, source="phone")
            return f"Running {k or store.key(name)}." if r.get("ok") else str(r.get("error"))
        return ("This hub looks after the home: AC, remotes and routines. For anything else, ask the Jarvis on "
                "your phone or a PC.")

    # ── running ──────────────────────────────────────────────────────────────

    async def _commands(self) -> None:
        while True:
            text = await self._dashboard._command_queue.get()
            if not text:
                continue
            try:
                said = await asyncio.to_thread(self.answer, str(text))
            except Exception as e:
                said = f"That didn't work: {e}"
            await self._dashboard.broadcast({"type": "log", "speaker": "jarvis", "text": said,
                                             "ts": dt.datetime.now().isoformat()})

    async def _alive(self) -> None:
        """Tells systemd, and core/hub_care.py after a power cut, that this loop still turns."""
        from core import watchdog
        while True:
            await asyncio.to_thread(watchdog.beat)
            notify("WATCHDOG=1")
            await asyncio.sleep(ALIVE_SECONDS)

    async def _nightly(self) -> None:
        done = dt.date.today() if dt.datetime.now().hour >= UPDATE_HOUR else None
        while True:
            await asyncio.sleep(600)
            now = dt.datetime.now()
            if now.hour != UPDATE_HOUR or done == now.date() or not auto_update():
                continue
            done = now.date()
            changed, said = await asyncio.to_thread(update)
            print(f"[Update] {said}", flush=True)
            if changed:
                self.stop(0, restart=True)

    async def _right_time(self) -> None:
        """A Raspberry Pi has no battery for its clock: after a power cut it shows an old time until the internet
        tells it the right one. Nothing timed starts before that, or before three minutes without an answer."""
        end = time.monotonic() + CLOCK_SECONDS
        while time.monotonic() < end and not self.stopped.is_set():
            if await asyncio.to_thread(clock_set):
                return
            await asyncio.sleep(3)
        if not self.stopped.is_set():
            print("[Box] the clock was not set from the internet; going on with the time it shows", flush=True)

    def stop(self, code: int = 0, restart: bool = False) -> None:
        from core import watchdog
        if restart:
            watchdog.expect_restart()
        self.exit_code = code
        if self.stopped is not None:
            self.stopped.set()

    async def run(self) -> int:
        from core import addons, confirm, hub_role
        from dashboard.server import DashboardServer
        self._loop, self.stopped = asyncio.get_running_loop(), asyncio.Event()
        for s in (signal.SIGTERM, signal.SIGINT):
            try:
                self._loop.add_signal_handler(s, self.stop)
            except NotImplementedError:             # Windows, in tests
                pass
        name_it()
        self._dashboard = DashboardServer()
        addons.bind(player=self.ui, assistant=self)
        confirm.bind(show=self.ui.show_confirm, hide=self.ui.hide_confirm, log=self.ui.write_log)
        page = asyncio.create_task(self._dashboard.serve())
        tasks = [page, asyncio.create_task(self._alive())]
        notify("READY=1")
        print(f"[Box] the home page is at {self._dashboard.get_url()}/home", flush=True)
        await self._right_time()
        for name in (*OTHERS, *TOOLS):              # loading them starts their clocks: routines, timers, sync
            try:
                importlib.import_module(f"plugins.{name}")
            except Exception as e:
                print(f"[Box] {name} is not available: {type(e).__name__}: {e}", flush=True)
        hub_role.start(self._dashboard.get_url)
        tasks += [asyncio.create_task(t) for t in (self._commands(), self._nightly())]
        await self.stopped.wait()
        notify("STOPPING=1")
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        return self.exit_code


_systemd = ""


def notify(state: str) -> None:
    """sd_notify: one datagram to systemd. Nothing when it wasn't started by systemd."""
    global _systemd
    # Taken out of the environment, so that no program started from here answers in its place.
    where = _systemd = os.environ.pop("NOTIFY_SOCKET", "") or _systemd
    if not where:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(state.encode(), "\0" + where[1:] if where.startswith("@") else where)
    except OSError as e:
        print(f"[Box] systemd: {e}", flush=True)


def clock_set() -> bool:
    """False only when the system says the clock isn't right yet."""
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], capture_output=True, text=True,
                           timeout=10)
        return r.returncode != 0 or r.stdout.strip() != "no"
    except (OSError, subprocess.SubprocessError):
        return True


def name_it() -> None:
    """The first time: what your other computers call this one, and nothing here for them to open or lock."""
    from memory.config_manager import get_plugin_setting, save_plugin_config
    if get_plugin_setting("phone_link", "device_name", ""):
        return
    try:
        pi = "raspberry" in Path("/proc/device-tree/model").read_text(errors="replace").lower()
    except OSError:
        pi = False
    save_plugin_config("phone_link", {"device_name": "pi hub" if pi else "home hub", "accept_remote": False})


# ── updates ──────────────────────────────────────────────────────────────────

def auto_update() -> bool:
    from memory.config_manager import get_plugin_setting
    return bool(get_plugin_setting("box", "auto_update", True))


def _cmd(*args: str, timeout: float = 900) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=REPO, capture_output=True, text=True, timeout=timeout)


def update() -> tuple[bool, str]:
    """(is there a new version to start, what happened). The old one stays when the new one doesn't load."""
    def git(*a):
        return _cmd("git", *a, timeout=300)
    if git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip() != "main":
        return False, "not on the main version, so left alone"
    old = git("rev-parse", "HEAD").stdout.strip()
    if git("fetch", "--quiet", "origin", "main").returncode:
        return False, "GitHub didn't answer"
    if git("merge", "--ff-only", "--quiet", "FETCH_HEAD").returncode:
        return False, "files here were changed by hand, so nothing was updated"
    new = git("rev-parse", "HEAD").stdout.strip()
    if new == old:
        return False, "up to date"
    pip = (sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", "requirements-hub.txt")
    needs = bool(git("diff", "--name-only", old, new, "--", "requirements-hub.txt").stdout.strip())
    bad = ""
    if needs and _cmd(*pip).returncode:
        bad = "its packages didn't install"
    elif _cmd(sys.executable, "-m", "core.box", "check", timeout=120).returncode:
        bad = "it doesn't load here"
    if not bad:
        return True, f"updated from {old[:7]} to {new[:7]}"
    git("reset", "--keep", old)
    if needs:
        _cmd(*pip)
    return False, f"version {new[:7]} was not used: {bad}. Still on {old[:7]}"


# ── the command line ─────────────────────────────────────────────────────────

def check() -> int:
    os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
    bad = 0
    for name in ("dashboard.server", "core.home.board", "core.home.service", "core.phone_brain", "core.hub_check",
                 *(f"plugins.{p}" for p in (*OTHERS, *TOOLS))):
        try:
            importlib.import_module(name)
        except Exception as e:
            bad += 1
            print(f"{name}: {type(e).__name__}: {e}")
    from dashboard import server
    if not server._DEPS_OK:
        bad += 1
        print("the home page needs fastapi and uvicorn: pip install -r requirements-hub.txt")
    print("Everything loads." if not bad else f"{bad} part(s) don't load.")
    return 1 if bad else 0


def join(passphrase: str = "") -> int:
    os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
    from plugins import device_sync
    if device_sync._folder() is not None:
        print("Device sync is on already: " + device_sync.sync_once())
        return 0
    if not passphrase:
        import getpass
        passphrase = getpass.getpass("Sync passphrase (the one your PCs use; nothing shows while you type): ").strip()
    ok, text = device_sync.join(passphrase)
    print(text)
    return 0 if ok else 1


def _move(anyway: bool) -> tuple[bool, str]:
    from core.home import move
    from plugins import device_sync
    if device_sync._folder() is None and not anyway:
        return False, ("This computer doesn't know your others yet, so there could be two hubs. Bring your settings over "
                       "first: .venv/bin/python -m core.box join")
    ok, text = move.take(anyway)
    if ok and device_sync._folder() is not None:    # the other computers hear about it
        text += "\nDevice sync: " + str(device_sync.sync_once())
    return ok, text


def take_over(anyway: bool = False) -> int:
    from core import single
    if single.running():                            # the service does it: two copies must not write the same files
        d = _ask({"do": "take-over", "anyway": anyway}, 150)
        ok, text = (d["ok"], d["text"]) if d else (False, "The hub doesn't answer.")
    else:
        os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
        global running
        running = True                              # so that the record says what kind of hub this is
        name_it()
        ok, text = _move(anyway)
    print(text)
    if not ok:
        print("Then try again, or add --anyway to be the hub without it.")
    return 0 if ok else 1


# ── asking the running service ───────────────────────────────────────────────
# `pair` and `take-over` are typed in a terminal, but only the service can do them. The question is a file only this
# user can write (config/ holds the keys too).

def _file(end: str) -> Path:
    return REPO / "config" / f"box.{end}"


def _put(p: Path, d: dict) -> None:
    import json
    tmp = p.with_name(p.name + ".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(d, f)
    tmp.replace(p)


def _ask(d: dict, seconds: float) -> dict | None:
    import json
    _file("answer").unlink(missing_ok=True)
    _put(_file("ask"), d)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.3)
        if _file("answer").exists():
            got = json.loads(_file("answer").read_text(encoding="utf-8"))
            _file("answer").unlink(missing_ok=True)
            return got
    _file("ask").unlink(missing_ok=True)
    return None


def _answers(box: Box) -> None:
    import json
    _file("ask").unlink(missing_ok=True)            # one from before a restart: whoever asked has gone
    while True:
        time.sleep(0.5)
        if box._dashboard is None or not _file("ask").exists():
            continue
        try:
            d = json.loads(_file("ask").read_text(encoding="utf-8"))
            _file("ask").unlink(missing_ok=True)
            if d.get("do") == "take-over":
                ok, text = _move(bool(d.get("anyway")))
                _put(_file("answer"), {"ok": ok, "text": text})
            else:
                _put(_file("answer"), {"address": box._dashboard.get_url(), "key": box._dashboard.new_key()})
        except Exception as e:
            print(f"[Box] {type(e).__name__}: {e}", flush=True)
            _put(_file("answer"), {"ok": False, "text": f"That didn't work: {e}", "address": "", "key": ""})


def pair() -> int:
    d = _ask({"do": "pair"}, 15)
    if not d or not d.get("key"):
        print("The hub isn't running. Start it with: sudo systemctl start jarvis-hub")
        return 1
    print(f"On the phone: PROTOCOLS, Pair.  Address: {d['address']}   Key: {d['key']}   (good for 10 minutes)")
    print(f"In a browser: {d['address']}/auto-login?key={d['key']}&next=home")
    return 0


def status() -> int:
    global running
    running = True
    from core import hub_check, hub_role
    print("This is the hub." if hub_role.is_hub() else
          f"'{hub_role.other().get('name')}' is the hub." if hub_role.other() else "No hub is set up.")
    for what, fix in hub_check.problems():
        print(f"TODO  {what}\n      -> {fix}")
    return 0


def serve() -> int:
    global running
    from core import single, watchdog
    if not single.claim():
        print("Jarvis is already running on this computer.")
        return 1
    running = True
    watchdog.started()
    watchdog.listen_for_second_copy(lambda: None)
    import logging
    logging.getLogger("uvicorn.error").addFilter(lambda r: not (r.exc_info and isinstance(r.exc_info[1], asyncio.CancelledError)
                                                                or "CancelledError" in r.getMessage()))
    box = Box()
    threading.Thread(target=_answers, args=(box,), name="box-ask", daemon=True).start()
    code = asyncio.run(box.run())
    watchdog.note_exit()
    return code


def main(argv: list[str]) -> int:
    word = argv[0].lower() if argv else "run"
    return {"run": serve, "check": check, "join": lambda: join(*argv[1:2]), "pair": pair, "status": status,
            "take-over": lambda: take_over("--anyway" in argv)}.get(word, lambda: print(__doc__) or 2)()


if __name__ == "__main__":
    from core import box as _me                     # the module everything else sees, not this __main__ copy
    _code = _me.main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(_code)                                 # plugin clocks are daemon threads: don't wait for one mid-sleep
