"""
Self-test for the always-on hub: one copy at a time (core/single.py), the watchdog's decisions,
who is the hub, and which settings may travel between computers (plugins/device_sync.py).

    python -m core._hub_tests

Temp folders only; no network, no window.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import hub_check, hub_role, single, watchdog  # noqa: E402
from memory import config_manager, memory_manager  # noqa: E402
from plugins import device_sync as ds  # noqa: E402

_ok = _fail = 0


def check(name: str, cond, detail="") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


HOLD = """
import sys, time
sys.path.insert(0, {root!r})
from pathlib import Path
from core import single
single.LOCK_FILE, single.SHOW_FILE = Path({lock!r}), Path({show!r})
assert single.claim()
print("held", flush=True)
end = time.time() + {secs}
while time.time() < end:
    if {answers} and single.take_show_request():
        print("shown", flush=True)
    time.sleep(0.05)
"""


def _holder(tmp: Path, secs: float, answers: bool) -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, "-c", HOLD.format(
        root=str(ROOT), lock=str(single.LOCK_FILE), show=str(single.SHOW_FILE), secs=secs, answers=answers)],
        stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    return p


def test_single() -> None:
    print("one copy at a time")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        single.LOCK_FILE, single.SHOW_FILE = tmp / "jarvis.lock", tmp / "jarvis.show"
        single._handle = None
        check("nothing running at first", not single.running())

        p = _holder(tmp, 30, answers=True)
        check("another copy is seen", single.running())
        check("the second copy leaves", single.claim(answer=5, wait=10) is False)
        p.kill()
        check("and the first was asked to show itself", "shown" in p.stdout.read())
        p.wait()
        check("a killed copy leaves no stale lock", not single.running())

        p = _holder(tmp, 2, answers=False)        # an old copy, saving and closing after an update
        t = time.monotonic()
        check("the new copy waits for a closing one", single.claim(answer=0.5, wait=20) is True)
        check("and then holds the lock itself", single._handle is not None and time.monotonic() - t < 15)
        check("no show request is left behind", not single.SHOW_FILE.exists())
        p.wait()
        p.stdout.close()
        single._handle.close()
        single._handle = None


def test_watchdog() -> None:
    print("watchdog")
    now, boot = 100_000.0, 50_000.0
    d = lambda state, watch=None, hub=True, alive=False: watchdog.decide(  # noqa: E731
        state, watch or {}, hub=hub, alive=alive, now=now, boot=boot)[0]
    check("starts a Jarvis that vanished", d({"pid": 1, "beat": now - 30}) == "start")
    check("starts it on a fresh PC", d({}) == "start")
    check("does nothing without hub mode", d({}, hub=False) == "leave")
    check("leaves it closed when the user quit", d({"exit": "quit", "at": now - 60}) == "leave")
    check("but not after the PC restarted", d({"exit": "quit", "at": boot - 60}) == "start")
    check("lets an update restart it", d({"exit": "restart", "at": now - 20}) == "wait")
    check("steps in when that never happened", d({"exit": "restart", "at": now - 900}) == "start")
    check("a healthy copy is left alone", d({"beat": now - 25}, alive=True) == "ok")
    check("one still waiting for its first key too", d({"pid": 1}, alive=True) == "ok")
    old = now - 1000
    check("a silent copy gets a second look", d({"beat": old}, alive=True) == "wait")
    check("and is restarted when still silent", d({"beat": old}, {"stale_beat": old}, alive=True) == "restart")
    check("waking from sleep is not frozen", d({"beat": now - 5}, {"stale_beat": old}, alive=True) == "ok")
    check("a crash loop is left alone", d({}, {"starts": [now - 60 * i for i in range(1, 7)]}) == "leave")

    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        watchdog.STATE, watchdog.WATCH, watchdog.LOG = tmp / "r.json", tmp / "w.json", tmp / "w.log"
        single.LOCK_FILE = tmp / "l"
        watchdog._hub_mode = lambda: True
        launched = []
        watchdog.check(launch=lambda: launched.append(1))
        check("a check launches and remembers it", launched == [1] and len(watchdog.last_check()["starts"]) == 1)
        check("a stranger's process is never closed", watchdog._stop_frozen(os.getpid()) is False)
        watchdog.beat()
        check("a beat is recorded", json.loads(watchdog.STATE.read_text())["pid"] == os.getpid())
        watchdog.note_exit()
        watchdog.beat()
        check("a late beat can't undo a quit", json.loads(watchdog.STATE.read_text())["exit"] == "quit")
        watchdog._closing = False


class Computer:
    """One install: its own config, memory and snapshot, sharing one data folder."""

    def __init__(self, root: Path, name: str, shared: Path, settings: dict):
        self.dir = root / name
        self.dir.mkdir()
        self.name = name
        settings = json.loads(json.dumps(settings))
        settings.setdefault("plugin_config", {})["device_sync"] = {
            "enabled": True, "method": "folder", "folder": str(shared), "passphrase": "four random words here"}
        (self.dir / "api_keys.json").write_text(json.dumps(settings), encoding="utf-8")

    def use(self) -> None:
        config_manager.CONFIG_DIR = self.dir
        config_manager.CONFIG_FILE = self.dir / "api_keys.json"
        ds.SNAPSHOT_FILE = self.dir / "base.json"
        ds._mem_dir = lambda: self.dir
        mem = self.dir / "mem.json"
        memory_manager.load_memory = lambda: json.loads(mem.read_text()) if mem.exists() else {}
        memory_manager.save_memory = lambda m: mem.write_text(json.dumps(m))
        hub_role.machine = lambda: self.name
        hub_role._probe.update(at=0.0, machine="")

    def sync(self) -> str:
        self.use()
        return ds.sync_once()

    def get(self, ns: str, key: str, default=None):
        self.use()
        return config_manager.get_plugin_setting(ns, key, default)

    def put(self, ns: str, **values) -> None:
        self.use()
        config_manager.save_plugin_config(ns, values)


def test_sync() -> None:
    print("what travels between computers")
    if not ds._crypto_ok():
        print("  SKIP  cryptography is not installed")
        return
    old_topic = "jarvis-cmd-readable"
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        shared = root / "shared"
        shared.mkdir()
        # The shared copy as an older Jarvis on the laptop left it: everything readable.
        lap_settings = {"voice_name": "Charon", "gemini_api_key": "AIza-test", "plugin_config": {
            "conversation": {"hub_mode": False, "pause_minutes": "15"},
            "agent_watch": {"run_here": True, "prep": "ask"},
            "claude_web": {"chrome_profile": "someone@example.com"},
            "phone_link": {"device_name": "laptop", "allow_power": True, "command_topic": old_topic,
                           "trust_tailnet": True}}}
        flat = ds.flatten_settings({k: v for k, v in lap_settings.items() if k != "gemini_api_key"})
        old_shared = {ds._k(p): v for p, v in flat.items()}
        (shared / ds.SETTINGS_NAME).write_text(json.dumps(old_shared), encoding="utf-8")
        (shared / ds.SHARED_NAME).write_text(json.dumps({"identity": {"name": {"value": "Y"}}}), encoding="utf-8")

        lap = Computer(root, "laptop", shared, lap_settings)
        lap.use()
        ds._write_atomic(ds.SNAPSHOT_FILE, {"v": 2, "where": ds._where(), "memory": {}, "settings": old_shared})
        desk = Computer(root, "desktop", shared, {})

        r = desk.sync()
        check("the new PC connects first", r.startswith("in sync"), r)
        check("and says the topics were replaced", "replaced" in r, r)
        text = (shared / ds.SETTINGS_NAME).read_text()
        check("the old topic is gone from the readable file", old_topic not in text and "topic" not in text, text)
        check("so is the email address", "example.com" not in text)
        check("ordinary settings still travel", desk.get("conversation", "pause_minutes") == "15")
        check("the new PC gets private settings, sealed",
              desk.get("claude_web", "chrome_profile") == "someone@example.com")
        check("it does not become 'laptop'", desk.get("phone_link", "device_name") is None)
        check("nor get the laptop's permissions", desk.get("phone_link", "allow_power") is None)
        new_topic = desk.get("phone_link", "command_topic")
        check("it has a new command topic", new_topic and new_topic.startswith("jarvis-cmd2-"), new_topic)

        r = lap.sync()
        check("the laptop arrives at the same topic", lap.get("phone_link", "command_topic") == new_topic, r)
        check("and keeps its own name and permissions", lap.get("phone_link", "device_name") == "laptop"
              and lap.get("phone_link", "allow_power") is True)
        desk.sync()
        r = lap.sync()
        check("it settles", "(0 from other devices, 0 sent)" in r and "replaced" not in r, r)
        check("the key travels sealed", "AIza-test" not in (shared / ds.SETTINGS_NAME).read_text()
              and config_manager.load_api_keys().get("gemini_api_key") == "AIza-test")

        print("hub and client")
        from core import tailnet
        tailnet.status = lambda refresh=False: {"ip": "100.64.1.2", "dns": "", "running": True, "installed": True}
        desk.put("phone_link", phone_link="home wi-fi")
        hub_role.set_hub(True)
        check("the desktop is the hub", hub_role.is_hub() and hub_role.background_here(False))
        check("its phone link goes over Tailscale", desk.get("phone_link", "phone_link") == "auto")
        desk.sync()
        lap.sync()
        check("the address never sits in the readable file", "100.64" not in (shared / ds.SETTINGS_NAME).read_text())
        lap.use()
        check("the laptop knows the hub", hub_role.other().get("ip") == "100.64.1.2", hub_role.record())
        check("and is not one itself", not hub_role.is_hub() and not hub_role.flag())
        hub_role._answers = lambda r, timeout=1.5: True
        hub_role._probe["at"] = 0.0
        check("the hub does the background work", hub_role.background_here(True) is False)
        hub_role._answers = lambda r, timeout=1.5: False
        hub_role.reachable(refresh=True)
        check("unless it can't be reached", hub_role.background_here(True) is True)

        hub_role.set_hub(True)                        # "this PC is my hub", said on the laptop
        lap.sync()
        desk.sync()
        check("moving the hub leaves one hub", hub_role.flag() and not hub_role.is_hub()
              and hub_role.other().get("machine") == "laptop", hub_role.record())
        lap.use()
        hub_role.set_hub(False)
        lap.sync()
        desk.sync()
        check("stopping clears it everywhere", hub_role.record() == {}, hub_role.record())


def test_checks() -> None:
    print("readiness")
    pc = ("Power Setting GUID: 29f6c1db (Sleep after)\n    Minimum Possible Setting: 0x00000000\n"
          "    Maximum Possible Setting: 0xffffffff\n    Possible Settings increment: 0x00000001\n"
          "  Current AC Power Setting Index: 0x00000708\n  Current DC Power Setting Index: 0x00000384\n")
    check("reads the plugged-in sleep time", hub_check.ac_timeout(pc) == 1800)
    check("never is zero", hub_check.ac_timeout(pc.replace("00000708", "00000000")) == 0)
    check("unknown output is unknown", hub_check.ac_timeout("nope") is None)
    script = (ROOT / "hub-setup.ps1").read_bytes()
    check("hub-setup.ps1 is plain ASCII (PowerShell 5.1 misreads anything else)",
          all(b < 128 for b in script))
    check("it registers the task the checks look for", hub_check.TASK_NAME.encode() in script)
    check("and the same start-up entry", hub_check.RUN_VALUE.encode() in script)


def test_windows() -> None:
    """The real thing, on Windows. The part that changes the machine only runs on a CI runner."""
    if sys.platform != "win32":
        return
    print("on Windows")
    ps = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    r = subprocess.run([*ps, "-Command",
                        "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                        f"'{ROOT / 'hub-setup.ps1'}', [ref]$null, [ref]$e); $e | % {{ $_.ToString() }}; exit $e.Count"],
                       capture_output=True, text=True)
    check("hub-setup.ps1 parses", r.returncode == 0, r.stdout + r.stderr)
    check("the readiness check runs", isinstance(hub_check.problems(), list))
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    who = subprocess.run(["whoami"], capture_output=True, text=True).stdout.strip()
    setup = [*ps, "-File", str(ROOT / "hub-setup.ps1"), "-AdminPart", "-ForUser", who]
    log = ROOT / "logs" / "hub-setup.log"
    subprocess.run(setup, capture_output=True, text=True, timeout=180)
    said = log.read_text(encoding="utf-8", errors="replace") if log.exists() else "no log"
    task = hub_check._run(["schtasks", "/Query", "/TN", hub_check.TASK_NAME, "/XML"]) or ""
    check("the restart task is registered", "watchdog.py" in task and "PT5M" in task, task[-1500:] + said[-3000:])
    waits = hub_check._run(["schtasks", "/Query", "/TN", "JARVIS hub waiting for sign-in", "/XML"]) or ""
    check("so is the one for a PC nobody has signed in to", "waiting" in waits and "BootTrigger" in waits
          and "S4U" in waits, waits[-1500:] + said[-3000:])
    check("at normal priority", "<Priority>5</Priority>" in task, task[-800:])
    ac = lambda s: hub_check.ac_timeout(hub_check._run(  # noqa: E731
        ["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", s]))
    check("sleep while plugged in is off", ac("STANDBYIDLE") == 0, ac("STANDBYIDLE"))
    rule = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=JARVIS Dashboard Port 8000"],
                          capture_output=True, text=True)
    check("the firewall rule is there", rule.returncode == 0, rule.stdout)
    subprocess.run([*setup, "-Undo"], capture_output=True, text=True, timeout=180)
    check("undo removes the sign-in one", hub_check._run(
        ["schtasks", "/Query", "/TN", "JARVIS hub waiting for sign-in"]) is None)
    check("undo removes the task", hub_check._run(["schtasks", "/Query", "/TN", hub_check.TASK_NAME]) is None)


if __name__ == "__main__":
    test_single()
    test_watchdog()
    test_sync()
    test_checks()
    test_windows()
    print(f"\n{_ok} passed, {_fail} failed")
    sys.exit(1 if _fail else 0)
