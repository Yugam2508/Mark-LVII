"""
Self-test for one home across computers (core/home/link.py), reading remotes (ircodes.py) and the hub page
(board.py, /home).

    python -m core.home._link_tests

The link is tested for real: two copies of Jarvis's code in a temp folder, each with its own settings and
memory, one of them serving the phone page as the hub with a pretend phone, the other being the laptop. No
real settings are read, and nothing leaves this machine.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FAILS: list[str] = []
RAW_OFF = "38000,9000,4500,560,560,560,1690,560"
RAW = {t: f"38000,9000,4500,560,{t * 10},560,1690,560" for t in range(18, 29)}


def check(name: str, cond, detail="") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {str(detail)[:300]}" if not cond else ""))
    if not cond:
        FAILS.append(name)


# ── reading remotes ──────────────────────────────────────────────────────────

def _broadlink(us: list[int]) -> str:
    body = b""
    for x in us:
        v = round(x * 269 / 8192)
        body += bytes([v]) if v < 256 else b"\0" + v.to_bytes(2, "big")
    return base64.b64encode(b"\x26\0" + len(body).to_bytes(2, "little") + body).decode()


def test_codes() -> None:
    from core.home import ircodes as I
    print("reading remotes")
    us = [9000, 4500] + [560, 1690, 560, 560] * 8 + [560, 40000]
    back = [int(x) for x in I.broadlink(_broadlink(us)).split(",")]
    check("Broadlink timings survive", back[0] == 38000 and all(abs(a - b) <= 16 for a, b in zip(back[1:], us)), back)

    smart = {"manufacturer": "Example", "supportedModels": ["X1"], "commandsEncoding": "Base64", "commands": {
        "off": _broadlink(us), "cool": {"low": {"swing": {"18": "zzz"}},
                                        "auto": {str(t): _broadlink(us[:-1] + [t * 1000]) for t in (18, 24, 26)}},
        "dry": {"auto": {"24": _broadlink(us)}}, "heat": {"auto": {"24": _broadlink(us)}}}}
    r = I.parse(json.dumps(smart))
    check("SmartIR: temperatures, off, dry and an on", set(r.codes) == {"off", "on", "dry", "temp_18", "temp_24", "temp_26"}, r)
    check("on is the one nearest 25", r.codes["on"] == r.codes["temp_24"])
    check("the auto fan is preferred", r.codes["temp_18"].endswith(tuple(str(x) for x in range(17980, 18021))), r.codes["temp_18"][-9:])
    smart["temperatureUnit"] = "F"
    check("Fahrenheit files don't pass as Celsius", "temp_24" not in I.parse(json.dumps(smart)).codes)

    flip = ("Filetype: IR signals file\nVersion: 1\n#\nname: Off\ntype: raw\nfrequency: 38000\nduty_cycle: 0.33\n"
            "data: 9000 4500 560 560 560 1690 560\n#\nname: Cool_lo\ntype: raw\nfrequency: 38000\nduty_cycle: 0.33\n"
            "data: 9000 4500 560 1690 560 1690 560\n#\nname: Dh\ntype: raw\nfrequency: 38000\nduty_cycle: 0.33\n"
            "data: 9000 4500 560 560 560 560 560\n")
    check("Flipper AC file", set(I.parse(flip).codes) == {"off", "temp_23", "dry", "on"}, I.parse(flip))
    tv = ("Filetype: IR signals file\nVersion: 1\n# \nname: Power\ntype: parsed\nprotocol: NEC\naddress: 04 00 00 00\n"
          "command: 08 00 00 00\n# \nname: Vol_up\ntype: parsed\nprotocol: Kaseikyo\naddress: 01 00 00 00\ncommand: 02 00 00 00\n")
    r = I.parse(tv, ac=False)
    n = [int(x) for x in r.codes["power"].split(",")]
    bits = [1 if n[i] > 1000 else 0 for i in range(4, 68, 2)]
    byte = [sum(b << i for i, b in enumerate(bits[k:k + 8])) for k in range(0, 32, 8)]
    check("a NEC button is worked out", len(n) == 68 and byte == [0x04, 0xFB, 0x08, 0xF7], (len(n), byte))
    check("an unknown protocol is named, not guessed", "vol_up" not in r.codes and "Kaseikyo" in r.skipped[0], r)
    sony = [int(x) for x in I.protocol("SIRC", [1, 0, 0, 0], [0x15, 0, 0, 0]).split(",")]
    check("Sony goes out three times", sony[0] == 40000 and sony.count(2400) == 3, sony[:6])

    pronto = "0000 006D 0002 0000 0157 00AC 0016 0016"
    r = I.parse(f"off: {pronto}\n24°C = {RAW[24]}\nnot a code: hello there you\n")
    check("a pasted list", set(r.codes) == {"off", "temp_24", "on"} and len(r.skipped) == 1, r)
    check("one bare code takes the given name", I.parse(pronto, name="off").codes == {"off": pronto})
    for bad in ("", "hello", "{}", "38000,1,2", "0000 zzzz", json.dumps({"commands": {}}), "[1,2]"):
        try:
            I.parse(bad)
            check(f"refuses {bad!r}", False)
        except I.NotUnderstood:
            pass
    for url in ("http://192.168.1.1/x.ir", "https://example.com/a.ir", "https://github.com/a/b/tree/main/x",
                "https://raw.githubusercontent.com:8443/a", "https://raw.githubusercontent.com@evil.test/a"):
        try:
            I.fetch(url)
            check(f"won't open {url}", False)
        except I.NotUnderstood:
            pass
    check("nonsense and foreign links are refused", True)


# ── two computers ────────────────────────────────────────────────────────────

def _copy(to: Path) -> None:
    """Code only: whatever this computer's Jarvis knows stays out of the copy."""
    for part, keep in (("core", (".py", ".json")), ("plugins", (".py",)), ("dashboard", (".py", ".html", ".js")),
                       ("memory", (".py",)), ("config", (".py",)), ("actions", (".py",))):
        for p in (ROOT / part).rglob("*"):
            if p.is_file() and p.suffix in keep and "__pycache__" not in p.parts:
                q = to / p.relative_to(ROOT)
                q.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, q)


def _settings(folder: Path, d: dict) -> None:
    (folder / "config").mkdir(parents=True, exist_ok=True)
    (folder / "config" / "api_keys.json").write_text(json.dumps(d), encoding="utf-8")


class _Dash:
    """The part of the dashboard the tools use, with a pretend phone that writes down what it is asked."""

    def __init__(self, log: Path, phone: bool):
        self.log, self._phones = log, {1: {"name": "OnePlus", "abilities": ["ir_info", "ir_send", "ringer", "text", "take_over"]}} \
            if phone else {}

    def phone_info(self):
        return next(iter(self._phones.values()), None)

    def call_phone_sync(self, action, args=None, timeout=25.0):
        if not self._phones:
            raise RuntimeError("no phone is connected — open the Jarvis app on it")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps([action, args]) + "\n")
        return {"ok": True, "text": "Sent"}


class _Assistant:
    session = object()


def _be(name: str, phone: bool):
    from core import addons, hub_role, tailnet
    hub_role.machine = lambda: name
    tailnet.status = lambda refresh=False: {"installed": True, "running": True, "ip": "127.0.0.1"}
    a = _Assistant()
    a._dashboard = _Dash(Path("phone.log"), phone)
    addons.bind(assistant=a)
    return a


def hub_main(port: int) -> None:
    _be("desktop", True)
    from core import hub_check, hub_role
    from plugins import _ntfy
    _ntfy.publish = lambda *a, **k: True          # nothing leaves this computer
    hub_check.problems = lambda: []
    hub_role.PORT = port
    hub_role.set_hub(True)
    import uvicorn
    from dashboard.server import DashboardServer
    d = DashboardServer()
    d._tokens["test-token"] = time.time()
    uvicorn.run(d.app, host="127.0.0.1", port=port, log_level="error")


def laptop_main(port: int) -> None:
    a = _be("laptop", False)
    from core import hub_role
    from core.home import ac_state, board, link, runner, service, store
    from plugins import ac_comfort, aircon, home_routines, ir_remote
    hub_role.PORT = port
    hub = Path("..") / "hub"
    sent = lambda: [json.loads(x) for x in (hub / "phone.log").read_text(encoding="utf-8").splitlines()] \
        if (hub / "phone.log").exists() else []                                                          # noqa: E731

    def on_hub(name: str) -> dict:
        for left in range(20, -1, -1):
            try:
                return json.loads((hub / "memory" / name).read_text(encoding="utf-8"))
            except PermissionError:               # Windows: the hub is putting a new one in its place right now
                if not left:
                    raise
                time.sleep(0.05)
    service.DesktopHost.say = lambda self, t: True
    service.DesktopHost.ask = lambda self, t: True

    check("the laptop sees the hub", link.client())
    # saved here before there was a hub
    aircon._save([{"id": "old1", "command": "off", "at": "2099-01-01T07:00"}])
    d = ac_comfort.load()
    d["plans"] = [{"id": "p1", "at": "22:30", "days": [0, 1], "command": "temp_25"}]
    ac_comfort.save(d)
    store.save({"movie": store.make("movie", "AC to 24; phone silent; say enjoy")})

    r = aircon.run({"action": "set_code", "code": json.dumps({"off": RAW_OFF, **{f"temp_{t}": c for t, c in RAW.items()}})})
    check("codes saved on the laptop", "status=done" in r, r)
    saved = json.loads((hub / "config" / "api_keys.json").read_text(encoding="utf-8"))["plugin_config"]
    check("are on the hub at once", len(saved.get("aircon", {}).get("codes", {})) == 13, saved.get("aircon"))

    r = aircon.run({"action": "send", "temperature": 24})
    check("AC to 24 from the laptop goes out through the hub's phone", "status=unverified" in r
          and sent()[-1] == ["ir_send", {"code": RAW[24], "repeat": 1, "ac": "temp_24"}], (r, sent()))
    check("and the hub keeps the state", on_hub("ac_state.json")["setpoint"] == 24)
    r = ac_comfort.run({"action": "nudge", "delta": -1})
    check("a bit cooler works from the hub's state", "setpoint=23" in r and sent()[-1][1]["ac"] == "temp_23", r)
    check("'is the AC on' is the hub's answer", "setpoint=23" in ac_comfort.run({"action": "status"}))
    aircon.run({"action": "schedule", "command": "off", "in_minutes": 60})
    items = on_hub("aircon_schedule.json")
    check("a timer goes to the hub, with the one saved here earlier", len(items) == 2 and not aircon._load(), items)
    check("so do plans", on_hub("ac_plans.json")["plans"][0]["id"] == "p1" and not ac_comfort.load()["plans"])

    ir_remote.run({"action": "save_code", "device": "tv", "button": "power", "code": RAW_OFF})
    n = len(sent())
    r = ir_remote.run({"action": "press", "device": "tv", "button": "power", "repeat": 2})
    check("TV power twice, once each", "status=unverified" in r and len(sent()) == n + 2, (r, len(sent()) - n))

    # routines: one set, run where you are
    check("the laptop's routine moved to the hub", "movie" in on_hub("home_routines.json"))
    r = home_routines.run({"action": "add_step", "name": "movie", "steps": "TV power"})
    check("a change is made on the hub", "steps=4" in r and len(on_hub("home_routines.json")["movie"]["steps"]) == 4, r)
    r = home_routines.run({"action": "run", "name": "movie"})
    check("running it here uses the hub's version and phone", "status=done" in r and "steps=4" in r
          and [x[0] for x in sent()[-3:]] == ["ir_send", "ringer", "ir_send"], (r, sent()[-3:]))
    for _ in range(50):
        last = on_hub("home_routines.json")["movie"]
        if last["last_run"]:
            break
        time.sleep(0.1)
    check("and the hub knows it ran", last["last_source"] == "voice on laptop" and len(last["last_results"]) == 4, last)
    copy = store.load()["movie"]
    check("the copy here never starts by itself", copy.get("from_hub") is True)
    copy.update(at="00:00", on="leave")
    store.save({"movie": copy})
    fired = []
    real, service.run_routine = service.run_routine, lambda *a, **k: fired.append(a)
    service.tick(time.time())
    service.tick(time.time() + 86400)
    service._fire_presence("leave")
    service.run_routine = real
    check("not by the clock and not on leaving", fired == [], fired)
    check("a routine nobody has is said to be missing", "status=failed" in home_routines.run({"action": "run", "name": "zzz"}))

    # what the phone did by itself
    from core import phone_events
    was = on_hub("ac_state.json")
    phone_events.handle({"type": "phone_event", "event": "ac_sent", "command": "off", "at": time.time() - 86400})
    check("an old AC press from the phone changes nothing", on_hub("ac_state.json") == was)
    for command in ("off", "temp_24"):
        phone_events.handle({"type": "phone_event", "event": "ac_sent", "command": command, "at": time.time() + 5})
        for _ in range(50):
            if on_hub("ac_state.json")["power"] == ("off" if command == "off" else "on"):
                break
            time.sleep(0.1)
    check("a new one reaches the hub", on_hub("ac_state.json")["setpoint"] == 24 and on_hub("ac_state.json")["power"] == "on",
          on_hub("ac_state.json"))
    heard, ask = [], link.ask
    link.ask = lambda op, timeout=8, **d: (time.sleep(0.3 if d["command"] == "off" else 0), heard.append(d["command"]))
    link.ac_sent("off")
    link.ac_sent("temp_24")
    for _ in range(50):
        if len(heard) == 2:
            break
        time.sleep(0.1)
    link.ask = ask
    check("what the hub is told keeps its order", heard == ["off", "temp_24"], heard)
    phone_events.handle({"type": "phone_event", "event": "ir_saved", "device": "Fan", "button": "speed up", "code": RAW_OFF})
    phone_events.handle({"type": "phone_event", "event": "ir_saved", "device": "Fan", "button": "bad", "code": "rm -rf"})
    saved = json.loads((hub / "config" / "api_keys.json").read_text(encoding="utf-8"))["plugin_config"]["ir_remote"]
    check("so does a button saved on the phone", "speed_up" in json.dumps(saved) and "bad" not in json.dumps(saved), saved)

    # the page
    b = board.board()
    check("the laptop's page shows the hub's home", b["via"] == "hub" and b["ac"]["setpoint"] == 24
          and {r["device"] for r in b["remotes"]} == {"tv", "fan"} and b["phones"] == ["OnePlus"], b)
    check("and its own health as well", b["here"]["name"] == "laptop" or b["here"]["is_hub"] is False, b["here"])
    r = board.do({"do": "codes_try", "code": RAW[20]})
    check("trying a code sends it and changes no record", r["ok"] and sent()[-1][1] == {"code": RAW[20], "repeat": 1}
          and on_hub("ac_state.json")["setpoint"] == 24, r)
    from core import hub_care
    care = lambda: [n["id"] for n in on_hub("hub_care.json").get("notes") or []]                          # noqa: E731
    d = on_hub("hub_care.json") if (hub / "memory" / "hub_care.json").exists() else {}
    d["notes"] = [{"id": "missed:x", "at": time.time(), "level": "warn", "text": "The x routine was skipped."}]
    (hub / "memory" / "hub_care.json").write_text(json.dumps(d), encoding="utf-8")
    check("the hub's notes are on the laptop's page", [n["id"] for n in board.board()["notes"]] == ["missed:x"]
          and hub_care.notes() == [])
    check("and are pressed away from there", board.do({"do": "note_done", "id": "missed:x"})["ok"] and care() == [], care())
    check("a bad press answers in words", board.do({"do": "remote", "device": "radio", "button": "x"})["ok"] is False
          and board.do({"do": "nope"})["ok"] is False and board.do([])["ok"] is False)

    # what can't be asked for
    try:
        link.ask("tool", tool="file_controller", args={"action": "delete"})
        check("other tools are refused", False)
    except link.Unavailable:
        check("other tools are refused", True)
    try:
        link.ask("phone", action="receive_file", args={}, wait=5)
        check("a made-up file offer is refused", False)
    except link.Unavailable:
        check("a made-up file offer is refused", True)
    n = len(sent())
    url = f"http://127.0.0.1:{port}"
    body = link.seal("ask", {"op": "tool", "tool": "ir_remote", "args": {"action": "press", "device": "tv", "button": "power"},
                             "nonce": "a" * 32, "at": time.time(), "from": "laptop"})
    one, two = link._post(url, body, 10), link._post(url, body, 10)
    check("a repeated message is done once and answered twice", one[0] == two[0] == 200 and len(sent()) == n + 1,
          (one[0], two[0], len(sent()) - n))
    import requests
    real, tries, k = requests.post, [], len(sent())

    def dropped(*a, **kw):                 # the hub did it, but Windows dropped the line before the answer
        tries.append(real(*a, **kw))
        if len(tries) == 1:
            raise requests.ConnectionError("('Connection aborted.', ConnectionAbortedError(10053, 'dropped'))")
        return tries[-1]
    requests.post = dropped
    link.ask("tool", tool="ir_remote", args={"action": "press", "device": "tv", "button": "power"})
    requests.post = real
    check("a dropped connection is asked again and done once", len(tries) == 2 and len(sent()) == k + 1, (len(tries), len(sent()) - k))
    late = link.seal("ask", {"op": "snapshot", "nonce": "b" * 32, "at": time.time() - 3600, "from": "laptop"})
    check("an old one is refused", link._post(url, late, 10)[0] == 403)
    check("an answer can't be used as a question", link._post(url, one[1], 10)[0] == 403)

    # the hub's phone went to the laptop
    a._dashboard._phones = {1: {"name": "OnePlus"}}
    real_ask = link.ask
    link.ask = lambda op, **k: ({"result": "status=failed action=aircon reason=\"no phone is connected\""}
                                if op == "tool" else real_ask(op, **k))
    r = aircon.run({"action": "send", "command": "off"})
    link.ask = real_ask
    for _ in range(50):
        if on_hub("ac_state.json")["power"] == "off":
            break
        time.sleep(0.1)
    check("a phone linked here is used when the hub has none, and the hub hears of it",
          "status=unverified" in r and on_hub("ac_state.json")["power"] == "off", r)

    # nobody answers
    lost = [0]

    def no_answer(url, body, timeout):
        lost[0] += 1
        raise RuntimeError("ReadTimeout")
    real_post, link._post = link._post, no_answer
    r = aircon.run({"action": "send", "command": "off"})
    check("a lost answer is not repeated here", "status=failed" in r and "may have been done" in r, r)
    n = lost[0]

    def refused(url, body, timeout):
        raise RuntimeError("NewConnectionError")
    link._post = refused
    r = aircon.run({"action": "send", "temperature": 22})
    check("with the hub off, the laptop does it itself", "status=unverified" in r and ac_state.state()["setpoint"] == 22, r)
    check("and doesn't wait for the hub next time", not link.client() and n > 0)
    check("the page says so", board.board()["via"] == "alone")
    link._post = real_post
    print("LAPTOP DONE")


def _http(url: str, token: str = "", body: dict | None = None, **headers) -> tuple[int, str]:
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **headers,
                                          **({"Authorization": "Bearer " + token} if token else {})})
    for left in (2, 1, 0):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
        except (ConnectionAbortedError, ConnectionResetError):
            # The hub refuses a POST without reading its body, and Windows may then drop the
            # connection before the answer is read. Ask again; the answer itself is still checked.
            if not left:
                raise


def test_two_computers() -> None:
    try:
        import cryptography, fastapi, requests, uvicorn  # noqa: F401, E401
    except ImportError as e:
        print(f"  SKIP  two computers ({e.name} is not installed)")
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tmp = Path(tempfile.mkdtemp())
    env = {**os.environ, "JARVIS_SYNC_NO_THREAD": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
           "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    hub = None
    try:
        for n in ("hub", "laptop"):
            _copy(tmp / n)
            _settings(tmp / n, {})
        run = lambda n, mode: [sys.executable, "-m", "core.home._link_tests", mode, str(port)]            # noqa: E731
        log = open(tmp / "hub.log", "w", encoding="utf-8")
        hub = subprocess.Popen(run("hub", "hub"), cwd=tmp / "hub", env=env, stdout=log, stderr=log)
        url = f"http://127.0.0.1:{port}"
        for _ in range(240):
            try:
                if _http(url + "/home")[0] == 200:
                    break
            except OSError:
                pass
            if hub.poll() is not None:
                break
            time.sleep(0.25)
        else:
            check("the hub starts", False, (tmp / "hub.log").read_text(encoding="utf-8")[-1500:])
            return
        print("the hub page")
        check("the page needs no login, what's on it does", _http(url + "/home")[0] == 200
              and _http(url + "/api/home/board")[0] == 401 and _http(url + "/api/home/do", body={"do": "ac"})[0] == 401)
        code, text = _http(url + "/api/home/board", "test-token")
        b = json.loads(text)
        check("the board", code == 200 and b["via"] == "self" and b["ac"]["codes"] == 0
              and {r["name"] for r in b["routines"]} >= {"home", "goodnight"} and b["health"]["checks"], text)
        check("another site can't press buttons", _http(url + "/api/home/do", "test-token", {"do": "ac"},
                                                        Origin="https://evil.test")[0] == 403)
        code, text = _http(url + "/api/home/do", "test-token", {"do": "device", "id": "lock.front_door", "on": True})
        check("nor can the page unlock a door", json.loads(text)["ok"] is False, text)

        print("two computers")
        cfg = json.loads((tmp / "hub" / "config" / "api_keys.json").read_text(encoding="utf-8"))
        check("the hub made a key", len(cfg["plugin_config"]["hub"]["private_link_key"]) > 30)
        _settings(tmp / "laptop", {"plugin_config": {"hub": cfg["plugin_config"]["hub"]}})   # what device sync brings
        r = subprocess.run(run("laptop", "laptop"), cwd=tmp / "laptop", env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180)
        print("\n".join(x for x in r.stdout.splitlines() if x.startswith(("  PASS", "  FAIL"))))
        FAILS.extend(x for x in r.stdout.splitlines() if x.startswith("  FAIL"))
        check("the laptop finished", "LAPTOP DONE" in r.stdout, (r.stdout + r.stderr)[-1500:])
        if FAILS:
            print((tmp / "hub.log").read_text(encoding="utf-8")[-2000:])
    finally:
        if hub is not None:
            hub.kill()
            hub.wait()
            log.close()
        shutil.rmtree(tmp, ignore_errors=True)


def test_sync() -> None:
    from plugins import device_sync as ds
    print("the key")
    p = ("plugin_config", "hub", "private_link_key")
    check("travels only encrypted", ds._is_secret(p, "x" * 40) and not ds._is_per_machine(p))


if __name__ == "__main__":
    if len(sys.argv) == 3:
        {"hub": hub_main, "laptop": laptop_main}[sys.argv[1]](int(sys.argv[2]))
        sys.exit(0)
    test_codes()
    test_sync()
    test_two_computers()
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' failed'}")
    sys.exit(1 if FAILS else 0)
