"""
Self-test for the home moving between hubs (core/home/move.py): desktop to Raspberry Pi and back.

    python -m core.home._move_tests

Two real copies of Jarvis's code in a temp folder, each with its own files and its own address on this machine
(127.0.0.1 and 127.0.0.2), talk to each other over the real link. No real settings are read, nothing leaves here.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.home._link_tests import _copy, _http, _settings  # noqa: E402

FAILS: list[str] = []
IPS = {"desktop": "127.0.0.1", "pi": "127.0.0.2"}
ALL = {**IPS, "laptop": "127.0.0.3"}               # the third one is for _relay_tests.py


def check(name: str, cond, detail="") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {str(detail)[:600]}" if not cond else ""))
    if not cond:
        FAILS.append(name)


# ── one computer ─────────────────────────────────────────────────────────────

def computer(name: str, port: int) -> None:
    """Runs until stdin closes: each line is Python to run here; the value of `out` is the answer."""
    import asyncio
    import threading

    import uvicorn

    from core import addons, hub_check, hub_role, tailnet
    from core.home import link, move, phone_clock, service, store  # noqa: F401
    from dashboard.server import DashboardServer
    from plugins import _ntfy, ac_comfort, aircon, device_link
    ip = ALL[name]
    hub_role.machine = lambda: name
    hub_role.PORT = port
    tailnet.status = lambda refresh=False: {"installed": True, "running": True, "ip": ip}
    device_link.me = lambda: name
    hub_check.problems = lambda: []
    _ntfy.publish = lambda *a, **k: True
    if name == "pi":
        from core import box
        box.running = True

    class Assistant:
        session = None
    a = Assistant()
    a._dashboard = d = DashboardServer()
    d.sent = []

    async def broadcast(msg):
        d.sent.append(msg)
    d.broadcast = broadcast
    addons.bind(assistant=a)
    started: list = []
    service.run_routine = lambda k, source="", due=None, **_: started.append(k) or {"ok": True}

    async def serve():
        d._loop = asyncio.get_running_loop()
        await uvicorn.Server(uvicorn.Config(d.app, host=ip, port=port, log_level="error")).serve()
    threading.Thread(target=lambda: asyncio.run(serve()), daemon=True).start()
    space = {**globals(), **locals()}
    print("READY", flush=True)
    for line in sys.stdin:
        space["out"] = None
        try:
            exec(json.loads(line), space)
            print("OUT " + json.dumps(space["out"]), flush=True)
        except Exception as e:
            print("OUT " + json.dumps(f"ERROR {type(e).__name__}: {e}"), flush=True)


class Computer:
    def __init__(self, tmp: Path, name: str, port: int):
        self.dir, self.name = tmp / name, name
        env = {**os.environ, "JARVIS_SYNC_NO_THREAD": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
               "HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",      # nothing leaves this computer
               "NO_PROXY": ",".join(ALL.values()), "no_proxy": ",".join(ALL.values())}
        self.log = open(tmp / f"{name}.log", "w", encoding="utf-8")
        self.p = subprocess.Popen([sys.executable, "-m", "core.home._move_tests", name, str(port)], cwd=self.dir, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True, encoding="utf-8")
        self._read("READY")

    def _read(self, word: str) -> str:
        for line in self.p.stdout:
            if line.startswith(word):
                return line[len(word):].strip()
            self.log.write(line)
        raise RuntimeError(f"{self.name} stopped")

    def do(self, code: str):
        self.p.stdin.write(json.dumps(code) + "\n")
        self.p.stdin.flush()
        return json.loads(self._read("OUT"))

    def hub_settings(self) -> dict:
        return json.loads((self.dir / "config" / "api_keys.json").read_text(encoding="utf-8"))["plugin_config"]["hub"]

    def sync(self, other: "Computer") -> None:
        """What device sync does with the shared record: the other computer's copy arrives here."""
        self.do(f"from memory.config_manager import save_plugin_config; save_plugin_config('hub', {other.hub_settings()!r})")

    def close(self) -> None:
        self.p.kill()
        self.p.wait()
        self.p.stdin.close()
        self.p.stdout.close()
        self.log.close()


ROUTINES = "out = {k: bool(r.get('from_hub')) for k, r in store.load().items()}"
# At one moment five minutes from now "goodnight" is due. Each computer looks at the clock just before and just after.
DUE = "started.clear(); t = {at}; service.tick(t - 40); service.tick(t + 5); service.tick(t + 25); out = started"


def test_move(desk: Computer, pi: Computer, port: int) -> None:
    at = time.time() + 300
    hhmm = time.strftime("%H:%M", time.localtime(at))
    at = time.mktime(time.strptime(time.strftime("%Y-%m-%d ", time.localtime(at)) + hhmm, "%Y-%m-%d %H:%M"))
    print("desktop to Raspberry Pi")
    desk.do(f"""
hub_role.set_hub(True)
store.save({{"goodnight": store.make("goodnight", "AC off; lock the pc", at={hhmm!r}), "movie": store.make("movie", "AC to 24"),
            "weekday apps": {{**store.make("weekday apps", "open chrome", at="08:00"), "this_pc": True}}}})
aircon._save([{{"id": "t1", "command": "off", "at": "2099-01-01T07:00"}}])
c = ac_comfort.load(); c["plans"] = [{{"id": "p1", "at": "22:30", "days": [0], "command": "temp_25"}}]; ac_comfort.save(c)
d._device_sessions["phone-token"] = {{"session_key": "k", "name": "OnePlus", "at": time.time()}}; d._save_devices()
hub_role.keep_reminders("laptop", [{{"what": "call the bank", "at": time.time() + 9999}}])
""")
    pi.sync(desk)
    check("before: the desktop runs it, the Pi doesn't", desk.do(DUE.format(at=at)) == ["goodnight"]
          and pi.do(DUE.format(at=at)) == [], (desk.do("out = started"), pi.do("out = started")))
    check("the Pi knows the hub", pi.do("out = [hub_role.is_hub(), hub_role.other().get('machine')]") == [False, "desktop"])
    r = pi.do("""
real, tries = link._post, []
def lossy(url, body, timeout):
    a = real(url, body, timeout); tries.append(url)
    if len(tries) <= 1: raise RuntimeError("ReadTimeout")
    return a
link._post = lossy
out = [*move.take(pause=0.1), len(tries)]
link._post = real
""")
    check("the move works, though the first answer got lost", r[0] is True and "2 routines" in r[1] and r[2] >= 2, r)
    check("one hub", desk.do("out = hub_role.is_hub()") is False and pi.do("out = hub_role.is_hub()") is True)
    check("routines, timers and plans are on the Pi", pi.do(ROUTINES) == {"goodnight": False, "movie": False}
          and pi.do("out = [len(aircon._load()), len(ac_comfort.load()['plans'])]") == [1, 1], pi.do(ROUTINES))
    check("and only there", desk.do(ROUTINES) == {"goodnight": True, "movie": True, "weekday apps": False}
          and desk.do("out = [len(aircon._load()), len(ac_comfort.load()['plans'])]") == [0, 0], desk.do(ROUTINES))
    runs = desk.do(DUE.format(at=at)), pi.do(DUE.format(at=at))
    check("the timed routine runs once, on the Pi", runs == ([], ["goodnight"]), runs)
    got = pi.do("from core import phone_brain; out = [r['what'] for r in phone_brain._reminders()]")
    check("reminders of the other computers came along", got == ["call the bank"], got)
    code, text = _http(f"http://127.0.0.2:{port}/api/device-login", body={"device_token": "phone-token"})
    check("the phone can log in at the Pi without pairing again", code == 200 and json.loads(text).get("token"), text)
    where = desk.do("from core import phone_brain; out = phone_brain._hub()")
    check("the desktop tells the phone where the home is", where.get("hub_moved", {}).get("url") == f"http://127.0.0.2:{port}", where)
    check("the Pi says it doesn't talk", pi.do("from core import phone_brain; out = phone_brain._hub()") == {"talks": False, "files": True})
    check("nobody else can ask for the parcel", "ERROR Unavailable" in str(pi.do("""
hub_role.machine = lambda: "laptop"
real_other = hub_role.other; hub_role.other = lambda: {"machine": "desktop", "url": "http://127.0.0.1:%d"}
try: out = link.ask("hand_home", record=hub_role.describe())
finally: hub_role.machine = lambda: "pi"; hub_role.other = real_other
""" % port)))
    time.sleep(8.5)
    sent = desk.do("out = [m for m in d.sent if m.get('type') == 'hub_moved']")
    check("and said so to a linked phone at once", len(sent) == 1, sent)

    print("later")
    check("a restarted Pi is still the hub", pi.do("hub_role.settle(); hub_role.publish(); out = hub_role.is_hub()") is True)
    desk.do("store.save({**store.load(), 'reading': store.make('reading', 'AC to 25')}); hub_role._as_client()")
    check("a routine saved on the desktop moves to the Pi", "reading" in pi.do(ROUTINES) and desk.do(ROUTINES)["reading"], pi.do(ROUTINES))
    desk.do("""
from core import phone_brain
phone_brain.own_reminders = lambda now=None: [{"what": "stretch", "at": int(time.time()) + 500}]
hub_role._as_client()
""")
    got = pi.do("from core import phone_brain; out = [r['what'] for r in phone_brain._reminders()]")
    check("so do its reminders", got == ["stretch", "call the bank"], got)

    print("and back")
    pi.do("r = store.load(); del r['movie']; store.save(r)")
    r = desk.do("out = list(move.take())")
    check("the desktop takes it back", r[0] is True and desk.do("out = hub_role.is_hub()") and not pi.do("out = hub_role.is_hub()"), r)
    check("a routine deleted meanwhile stays deleted", desk.do(ROUTINES) == {"goodnight": False, "reading": False, "weekday apps": False}, desk.do(ROUTINES))
    runs = desk.do("service._next.clear(); " + DUE.format(at=at)), pi.do(DUE.format(at=at))
    check("and it runs once, on the desktop", runs == (["goodnight"], []), runs)
    check("the Pi no longer points elsewhere wrongly", pi.do("out = move.new_address()['name']") == "desktop"
          and desk.do("out = move.new_address()") is None)


def test_off(desk: Computer, pi: Computer) -> None:
    print("the old hub is off")
    r = pi.do("""
real = link._post
def dead(url, body, timeout): raise RuntimeError("NewConnectionError")
link._post = dead
out = [move.take(), hub_role.is_hub()]
""")
    check("without --anyway nothing changes", r[0][0] is False and "Nothing was changed" in r[0][1] and r[1] is False, r)
    r = pi.do("out = [*move.take(anyway=True), hub_role.is_hub()]\nlink._post = real")
    check("with it, the Pi is the hub", r[0] is True and r[2] is True, r)
    check("its copies are its own now", pi.do(ROUTINES).get("goodnight") is False, pi.do(ROUTINES))
    desk.do("store.save({**store.load(), 'only here': store.make('only here', 'AC to 26')})")
    check("the desktop comes back and still thinks it is the hub", desk.do("out = hub_role.flag()") is True)
    # Its own older record reaches the Pi first: the Pi was made hub later, so it stays.
    mine = pi.hub_settings()
    pi.sync(desk)
    check("an older record doesn't unseat the Pi", pi.do("hub_role.settle(); out = hub_role.is_hub()") is True)
    check("and the Pi's record is out again", pi.hub_settings()["private_record"]["machine"] == mine["private_record"]["machine"] == "pi")
    desk.sync(pi)
    r = desk.do("hub_role.settle(); out = [hub_role.is_hub(), hub_role.flag()]; hub_role.reachable(refresh=True); hub_role._as_client()")
    check("the desktop stops by itself", r == [False, False], r)
    check("what only it had goes to the Pi", "only here" in pi.do(ROUTINES), pi.do(ROUTINES))
    check("nothing starts by itself on the desktop", all(v for k, v in desk.do(ROUTINES).items() if k != "weekday apps"), desk.do(ROUTINES))


def main() -> int:
    try:
        import cryptography, fastapi, requests, uvicorn  # noqa: F401, E401
    except ImportError as e:
        print(f"  SKIP  moving the home ({e.name} is not installed)")
        return 0
    if sys.platform == "darwin":
        print("  SKIP  moving the home (a Mac has only one address of its own)")
        return 0
    with socket.socket() as s:
        s.bind(("127.0.0.2", 0))
        port = s.getsockname()[1]
    tmp = Path(tempfile.mkdtemp())
    both: list[Computer] = []
    try:
        for n in IPS:
            _copy(tmp / n)
            _settings(tmp / n, {})
            both.append(Computer(tmp, n, port))
        for ip in IPS.values():
            for _ in range(100):
                try:
                    if _http(f"http://{ip}:{port}/home")[0] == 200:
                        break
                except OSError:
                    time.sleep(0.1)
        test_move(*both, port)
        test_off(*both)
    finally:
        for c in both:
            c.close()
        if FAILS:
            for n in IPS:
                print(f"--- {n}\n" + (tmp / f"{n}.log").read_text(encoding="utf-8")[-2500:])
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' failed'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    if len(sys.argv) == 3:
        computer(sys.argv[1], int(sys.argv[2]))
        sys.exit(0)
    sys.exit(main())
