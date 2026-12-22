"""
Offline tests for pc_admin, dev_tools and _winps:

    python -m plugins._tests_pc_batch8

On Windows (CI runs there) the read-only queries also run against the real system.
"""
from __future__ import annotations

import socket
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

from core import confirm
from plugins import _winps as ps, dev_tools as dt, pc_admin as pa

FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(("ok   " if cond else "FAIL ") + name + (f"  ({detail})" if detail != "" and not cond else ""))
    if not cond:
        FAILS.append(name)


def winps() -> None:
    check("quote", ps.quote("a'b\u2019; rm") == "'a''b\u2019\u2019; rm'", ps.quote("a'b\u2019; rm"))
    try:
        ps.quote("a\nb")
        check("quote refuses a new line", False)
    except ValueError:
        check("quote refuses a new line", True)
    check("json shapes", ps.rows("") == [] and ps.rows('{"a":1}') == [{"a": 1}] and len(ps.rows('[{"a":1},{"a":2}]')) == 2)


class FakeWindows:
    """Answers the scripts pc_admin sends, and lets elevated ones change the state."""

    def __init__(self):
        self.services = [
            {"Name": "Spooler", "DisplayName": "Print Spooler", "State": "Running", "StartMode": "Auto"},
            {"Name": "RpcSs", "DisplayName": "Remote Procedure Call (RPC)", "State": "Running", "StartMode": "Auto"},
            {"Name": "RpcLocator", "DisplayName": "Remote Procedure Call (RPC) Locator", "State": "Stopped", "StartMode": "Manual"},
            {"Name": "WSearch", "DisplayName": "Windows Search", "State": "Stopped", "StartMode": "Disabled"}]
        self.tasks = [
            {"Name": "Backup Notes", "Path": "\\", "State": "Ready", "Last": "2026-12-20 09:00", "Next": "2026-12-23 09:00", "Result": 1},
            {"Name": "OneDrive Update", "Path": "\\", "State": "Disabled", "Last": None, "Next": None, "Result": 267011}]
        self.servers, self.elevated_log, self.works = "192.168.1.1", [], True

    def query(self, script, timeout=25):
        if "Where-Object Name -eq" in script:
            name = script.split("-eq '")[1].split("'")[0]
            return [{"State": s["State"]} for s in self.services if s["Name"] == name]
        if "Win32_Service" in script:
            return [dict(s) for s in self.services]
        if "Get-ScheduledTask" in script:
            return [dict(t) for t in self.tasks]
        if "Get-NetIPConfiguration" in script:
            return [{"Index": 7, "Name": "Wi-Fi", "Servers": self.servers}]
        raise AssertionError(script)

    def run(self, script, timeout=25):
        if "-ScheduledTask " in script and "Get-" not in script:
            t = next(t for t in self.tasks if f"'{t['Name']}'" in script)
            if self.works:
                t["State"] = {"Enable": "Ready", "Disabl": "Disabled", "Start-": "Running"}[script[:6]]
            return ""
        if ").State" in script:
            return next(t["State"] for t in self.tasks if f"'{t['Name']}'" in script) + "\n"
        return ""

    def elevated(self, script, timeout=90):
        self.elevated_log.append(script)
        if not self.works:
            return
        for s in self.services:
            if f"'{s['Name']}'" in script:
                s["State"] = "Stopped" if script.startswith("Stop") else "Running"
        if "Reset" in script:
            self.servers = "192.168.1.1"
        elif "-ServerAddresses" in script:
            self.servers = script.split("-ServerAddresses ")[1].split(";")[0].replace("'", "")


def admin() -> None:
    fake = FakeWindows()
    asked: list = []
    saved = (ps.query, ps.run, ps.elevated, confirm.request, pa.time.sleep, pa.lookup)
    ps.query, ps.run, ps.elevated = fake.query, fake.run, fake.elevated
    confirm.request = lambda key, title, detail, run, **k: (asked.append((title, detail, run)), "[CONFIRMATION_PENDING]")[1]
    pa.time.sleep = lambda s: None
    try:
        r = lambda **p: pa.run(p)  # noqa: E731
        check("service status", "state=running" in r(action="services", what="status", name="print spooler"))
        out = r(action="services", what="restart", name="the print spooler service")
        check("restart waits for a yes", "PENDING" in out and not fake.elevated_log and "restart" in asked[-1][0].lower(), out)
        check("restart, confirmed", asked[-1][2]().startswith("status=done") and "Restart-Service" in fake.elevated_log[-1])
        n = len(asked)
        out = r(action="services", what="stop", name="RpcSs")
        check("vital service refused", out.startswith("status=failed") and len(asked) == n, out)
        check("ambiguous service asks", "Which one" in r(action="services", what="stop", name="remote procedure"))
        check("unknown service", r(action="services", what="stop", name="zzz").startswith("status=failed"))
        check("disabled service", "disabled" in r(action="services", what="start", name="windows search"))
        fake.works = False
        r(action="services", what="stop", name="spooler")
        check("a stop that didn't happen isn't claimed", asked[-1][2]().startswith("status=unverified"))
        fake.works = True

        out = r(action="tasks", what="list")
        check("tasks list", "count=2" in out and "last_run_failed=1" in out and "Backup Notes" in out, out)
        out = r(action="tasks", what="disable", name="backup notes")
        check("task disable", out.startswith("status=done") and fake.tasks[0]["State"] == "Disabled", out)
        from core import undo
        undo.undo_last()
        check("task disable undone", fake.tasks[0]["State"] == "Ready", fake.tasks[0])
        fake.works = False
        check("task change that didn't take", r(action="tasks", what="disable", name="backup").startswith("status=unverified"))
        fake.works = True
        check("run a disabled task", r(action="tasks", what="run", name="onedrive").startswith("status=failed"))

        def denied(script, timeout=25):
            raise ps.PSError("Enable-ScheduledTask : Access is denied.")
        ps.run = denied
        check("task denied", "administrator" in r(action="tasks", what="enable", name="onedrive"))
        ps.run = fake.run

        pa.lookup = lambda n: "status=done"
        r(action="dns", what="set", name="Cloudflare")
        check("dns set", asked[-1][2]().startswith("status=done") and fake.servers == "1.1.1.1,1.0.0.1", fake.servers)
        pa.lookup = lambda n: "status=failed"
        r(action="dns", what="set", name="quad 9")
        out = asked[-1][2]()
        check("dns that doesn't resolve is said", out.startswith("status=unverified") and "automatic" in out, out)
        pa.lookup = lambda n: "status=done"
        r(action="dns", what="set", name="router")
        check("dns automatic", asked[-1][2]().startswith("status=done") and "Reset" in fake.elevated_log[-1])
        check("dns unknown provider asks", "Cloudflare" in r(action="dns", what="set", name="my own"))
    finally:
        ps.query, ps.run, ps.elevated, confirm.request, pa.time.sleep, pa.lookup = saved
    check("host clean-up", [pa._host(x) for x in ("https://a.com/x?y", "a.com:80", "::1")] == ["a.com", "a.com", "::1"])
    check("lookup", "127.0.0.1" in pa.lookup("localhost") or "::1" in pa.lookup("localhost"), pa.lookup("localhost"))
    check("lookup refuses odd text", pa.lookup("a b;c").startswith("status=") and "Which host" in pa.lookup("a b;c"))
    check("disk ok", pa.judge({"Health": "Healthy", "Type": "SSD", "Temp": 45, "Wear": 3})[0] == "ok")
    check("disk worn", pa.judge({"Health": "Healthy", "Type": "SSD", "Wear": 91})[0] == "watch")
    check("disk failing", pa.judge({"Health": "Warning", "Wear": 91})[0] == "failing")
    ls = [(1, "English (Singapore)"), (2, "Tamil (India)"), (3, "English (United States)")]
    check("layout by name", pa.choose_layout(ls, 1, "tamil") == ls[1])
    check("layout next wraps", pa.choose_layout(ls, 3, "") == ls[0])
    check("layout other english", pa.choose_layout(ls, 1, "english") == ls[2])
    check("layout missing", pa.choose_layout(ls, 1, "french") is None)
    check("bad action", pa.run({"action": "x"}).startswith("status=failed") and pa.run(None).startswith("status=failed"))


def developer() -> None:
    for text, want in (("Python 3.12.3", "3.12.3"), ("git version 2.45.1.windows.1", "2.45.1"), ("v20.11.0", "20.11.0"),
                       ('openjdk version "21.0.2" 2024', "21.0.2"), ("go version go1.22.1 windows/amd64", "1.22.1"),
                       ("Cuda compilation tools, release 12.4, V12.4.131", "12.4"),
                       ("pdfTeX 3.141592653-2.6-1.40.25 (TeX Live)", "3.141592653"), ("nothing", "")):
        check(f"version in {text[:20]}", dt.version_in(text) == want, dt.version_in(text))
    check("versions git", "git=" in dt.run({"action": "versions", "name": "git"}), dt.run({"action": "versions", "name": "git"}))
    check("versions all", dt.run({"action": "versions"}).startswith("status=done"))

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        (home / ".ssh").mkdir()
        (home / ".ssh" / "more").write_text("Host gpu-box\n  HostName 10.0.0.9\n", encoding="utf-8")
        srv = socket.create_server(("127.0.0.1", 0))
        port = srv.getsockname()[1]

        def serve():
            c, _ = srv.accept()
            c.sendall(b"SSH-2.0-test\r\n")
            c.close()
        threading.Thread(target=serve, daemon=True).start()
        (home / ".ssh" / "config").write_text(
            f"# mine\nInclude more\nHost lab-server lab\n  HostName 127.0.0.1\n  User me\n  Port {port}\n"
            "Host far\n  HostName=far.example\n  ProxyJump lab\nHost *\n  User nobody\nHost -oProxyCommand=x\n", encoding="utf-8")
        real_home = Path.home
        Path.home = classmethod(lambda cls: home)
        try:
            hosts = dt.parse_ssh(home / ".ssh" / "config")
            check("ssh config", [h["name"] for h in hosts] == ["gpu-box", "lab-server", "lab", "far"], hosts)
            check("ssh fields", hosts[1]["user"] == "me" and hosts[1]["port"] == port and hosts[0]["user"] == "", hosts)
            out = dt.run({"action": "ssh", "what": "check", "name": "the lab server"})
            check("ssh check", "answers=true" in out and "is_ssh=true" in out, out)
            srv.close()
            out = dt.run({"action": "ssh", "what": "check", "name": "lab"})
            check("ssh down", "answers=false" in out, out)
            check("ssh behind a jump", dt.run({"action": "ssh", "what": "check", "name": "far"}).startswith("status=unverified"))
            check("ssh unknown asks", "Which server" in dt.run({"action": "ssh", "what": "connect", "name": "zzz"}))
        finally:
            Path.home = real_home

        from actions import file_controller as fc
        roots, fc._SAFE_ROOTS = fc._SAFE_ROOTS, [home]
        try:
            d = home / "thesis"
            (d / "figs").mkdir(parents=True)
            (d / "empty").mkdir()
            (d / "a.tex").write_text("x" * 5000)
            (d / "figs" / "b.png").write_bytes(b"\x00" * 10)
            out = dt.run({"action": "zip", "path": str(d)})
            with zipfile.ZipFile(home / "thesis.zip") as z:
                names = sorted(z.namelist())
            check("zip", out.startswith("status=done") and "files=2" in out
                  and names == ["thesis/a.tex", "thesis/empty/", "thesis/figs/b.png"], (out, names))
            dt.run({"action": "zip", "path": str(d)})
            check("zip never replaces", (home / "thesis (2).zip").exists() and not list(home.glob("*.part")))
            out = dt.run({"action": "zip", "path": str(d), "to": str(d)})
            with zipfile.ZipFile(d / "thesis.zip") as z:
                check("zip into itself", not any("zip" in n for n in z.namelist()), out)
            check("zip outside is refused", dt.run({"action": "zip", "path": str(Path(__file__))}).startswith("status=failed"))
            check("zip missing", dt.run({"action": "zip", "path": str(home / "no")}).startswith("status=failed"))
            (home / "none").mkdir()
            check("zip empty", dt.run({"action": "zip", "path": str(home / "none")}).startswith("status=failed"))
        finally:
            fc._SAFE_ROOTS = roots

    s = socket.create_server(("127.0.0.1", 0))
    try:
        mine = [r for r in dt.listeners() if r["port"] == s.getsockname()[1]]
        check("listening port found, this PC only", mine and mine[0]["open"] is False, mine)
    finally:
        s.close()


def live_windows() -> None:
    """The real thing, reading only."""
    print("-- on this Windows")
    for p in ({"action": "services"}, {"action": "services", "what": "status", "name": "RpcSs"}, {"action": "tasks"},
              {"action": "disk_health"}, {"action": "keyboard"}, {"action": "dns", "what": "show"},
              {"action": "dns", "what": "flush"}):
        out = pa.run(p)
        print("    ", out[:300])
        check("live " + " ".join(p.values()), out.startswith("status=done"), out)
    # What the elevated path hands over must survive the encoding.
    script = "Write-Output " + ps.quote("it's \u00e9")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-EncodedCommand", ps._encoded(ps._UTF8 + script)],
                       capture_output=True, timeout=60)
    check("live encoded command", r.stdout.decode("utf-8", "replace").strip().endswith("it's \u00e9"), r.stdout)


if __name__ == "__main__":
    winps()
    admin()
    developer()
    if ps.WINDOWS:
        live_windows()
    print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + ', '.join(FAILS)}")
    raise SystemExit(1 if FAILS else 0)
