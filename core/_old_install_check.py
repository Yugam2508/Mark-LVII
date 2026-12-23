"""
Does the one-line update work on an old install? Run by .github/workflows/install.yml, on Windows:

    python core/_old_install_check.py

It rebuilds a laptop as it was on 29 November 2026 (Mark 62, no .venv, sync set up, a few edits of
its own), lets that version write its own settings, memory and encrypted keys, and then runs
install-windows.ps1 as it is in this checkout. It installs real packages into the Python that runs it
and takes several minutes, so it is not one of run_tests.py's suites. Everything it writes is made up
and stays in a temporary folder.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = "955829762321028c3f3e7ac2a34d9073699aa6b0"
PHRASE = "correct horse battery staple"
KEY = "AIza" + "FAKE-old-laptop-key-0123456789abcdef"   # in two parts, or the Android build takes it for a real key
ENV = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1", "JARVIS_SYNC_NO_THREAD": "1"}
failed: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else f"   {str(detail)[-1500:]}"), flush=True)
    if not ok:
        failed.append(name)


def run(*args, cwd=None, timeout=1500, must=False) -> tuple[int, str]:
    p = subprocess.run([str(a) for a in args], cwd=cwd, env=ENV, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    out = p.stdout + p.stderr
    if must and p.returncode:
        raise SystemExit(f"{args} failed:\n{out}")
    return p.returncode, out


def git(folder: Path, *args) -> str:
    return run("git", "-C", folder, "-c", "user.name=T", "-c", "user.email=t@localhost", *args, must=True)[1].strip()


def py(folder: Path, code: str) -> str:
    return run(sys.executable, "-c", code, cwd=folder, must=True)[1]


MAKE = f'''
import json
from pathlib import Path
from memory import config_manager as c, memory_manager as m
c.save_api_keys({KEY!r}); c.save_assistant_config("JARVIS", "Sam"); c.save_voice("Puck")
c.save_ui_scale(1.2); c.save_input_device("Headset (Test)")
c.save_plugin_config("home_assistant", {{"url": "http://ha.test:8123", "token": "ha-token-0123456789"}})
c.save_plugin_config("notion", {{"api_key": "notion-key-0123456789"}})
m.remember("home_town", "Lakeside", "identity"); m.remember("favourite_tea", "oolong", "preferences")
m.remember("thesis", "lattice vibrations", "projects")
Path("memory/places.json").write_text(json.dumps({{"gym": "12 River Road"}}))
Path("memory/routines.json").write_text("[]")
Path("memory/conversations").mkdir(exist_ok=True)
Path("memory/conversations/2026-11-28.jsonl").write_text("{{}}\\n")
Path("config/token_google.json").write_text('{{"refresh_token": "g-0123456789"}}')
'''
FACTS = ("Lakeside", "oolong", "lattice vibrations")


def snapshot(lap: Path) -> dict:
    """Everything that belongs to the person, byte for byte."""
    files = [f for d in ("config", "memory") for f in (lap / d).rglob("*")
             if f.is_file() and f.suffix in (".json", ".jsonl", ".db") and "before-update" not in f.parts]
    return {str(f.relative_to(lap)): f.read_bytes() for f in files}


def leaves(d, path=()):
    if isinstance(d, dict) and d:
        for k, v in d.items():
            yield from leaves(v, path + (k,))
    else:
        yield path, d


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="old laptop ")).resolve()     # C:\\Users\\RUNNER~1 is not what processes show
    hub = root / "Mark-LVII.git"                    # stands in for GitHub; the name makes sync use jarvis-data
    lap, data = root / "jarvis", root / "JARVIS Data"
    run("git", "clone", "--quiet", "--bare", ROOT, hub, must=True)
    new = git(ROOT, "rev-parse", "HEAD")
    git(hub, "update-ref", "refs/heads/main", new)
    git(hub, "symbolic-ref", "HEAD", "refs/heads/main")
    run("git", "clone", "--quiet", hub, lap, must=True)
    git(lap, "reset", "--quiet", "--hard", OLD)
    print("the old laptop", flush=True)
    py(lap, MAKE)
    code, out = run(sys.executable, "jarvis_sync.py", "connect", hub.as_posix(), "--folder", data, "--passphrase", PHRASE,
                    "--allow-public", cwd=lap)
    if code:
        raise SystemExit(f"Mark 62 could not sync: {out}")
    check("Mark 62 syncs, with its memory readable in the repository", "Lakeside" in git(hub, "show", "jarvis-data:long_term.json"))
    with open(lap / "main.py", "a", encoding="utf-8") as f:
        f.write("# an edit of mine\n")
    (lap / "core" / "update_guard.py").write_text("mine = True\n")      # the new version has this file too
    (lap / "plugins" / "my_lamp.py").write_text("# my own plugin\n")
    status, before = git(lap, "status", "--porcelain"), snapshot(lap)

    def install() -> tuple[int, str]:
        t = time.time()
        r = run("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ROOT / "install-windows.ps1",
                "-Repo", hub, "-Dir", lap, "-Yes")
        print(f"        (installer: {time.time() - t:.0f}s, exit {r[0]})", flush=True)
        return r

    def publish(change) -> None:
        """A release on 'GitHub' made from this version plus `change(folder)`."""
        w = root / f"work{time.time():.0f}"
        run("git", "clone", "--quiet", hub, w, must=True)
        git(w, "checkout", "--quiet", "-B", "main", new)
        change(w)
        git(w, "commit", "--quiet", "-am", "a bad release")
        git(w, "push", "--quiet", "--force", "origin", "main")

    def as_before(what: str) -> None:
        check(f"{what}: the old version is back", git(lap, "rev-parse", "HEAD") == OLD)
        check(f"{what}: with your edits where they were", git(lap, "status", "--porcelain") == status
              and "an edit of mine" in (lap / "main.py").read_text(encoding="utf-8")
              and "mine" in (lap / "core" / "update_guard.py").read_text(), git(lap, "status", "--porcelain"))
        now = snapshot(lap)
        check(f"{what}: settings, keys and memory are the same", now == before,
              [k for k in set(now) | set(before) if now.get(k) != before.get(k)])
        code, out = run(sys.executable, "-c", "import main", cwd=lap)
        check(f"{what}: and it starts", code == 0, out)

    print("a release whose packages can't be installed", flush=True)
    publish(lambda w: open(w / "requirements.txt", "a").write("\nno-such-package-for-jarvis==9.9\n"))
    code, out = install()
    check("it says so", code != 0 and "back on Mark number 62" in out, out)
    as_before("packages")

    print("a release that doesn't start", flush=True)
    publish(lambda w: open(w / "main.py", "a").write("\nraise RuntimeError('broken on purpose')\n"))
    code, out = install()
    check("it says so", code != 0 and "broken on purpose" in out and "back on Mark number 62" in out, out)
    as_before("start")

    print("the real update", flush=True)
    git(hub, "update-ref", "refs/heads/main", new)
    code, out = install()
    check("it finishes", code == 0 and "JARVIS is ready: Mark number" in out, out)
    check("and syncs", "in sync" in out, out)
    check("on the newest version", git(lap, "rev-parse", "HEAD") == new)
    check("no second Python was made", not (lap / ".venv").exists())
    was = dict(leaves(json.loads(before[os.path.join("config", "api_keys.json")])))
    now = dict(leaves(json.loads((lap / "config" / "api_keys.json").read_text(encoding="utf-8"))))
    check("every setting and key has its old value", all(now.get(k) == v for k, v in was.items()),
          [".".join(k) for k, v in was.items() if now.get(k) != v])
    got = py(lap, "import json\nfrom memory import memory_manager as m\nprint(json.dumps(m.load_memory()))")
    check("the new version knows every fact", all(f in got for f in FACTS), got)
    kept = snapshot(lap)
    same = [k for k in before if k.endswith((".jsonl",)) or "token_" in k or "places" in k or "routines" in k]
    check("other files of yours are untouched", len(same) == 4 and all(kept.get(k) == before[k] for k in same),
          [k for k in same if kept.get(k) != before[k]])
    check("your own plugin is still there", (lap / "plugins" / "my_lamp.py").exists())
    check("your edit is in the stash", "an edit of mine" in git(lap, "stash", "show", "-p"))
    aside = list((lap / "config").glob("set-aside-*/core/update_guard.py"))
    check("your file with a taken name is set aside", len(aside) == 1 and "mine" in aside[0].read_text())
    code, out = run(sys.executable, "jarvis_sync.py", "status", cwd=lap)
    check("sync is still set up", code == 0 and "jarvis-data" in out, out)
    tip = "".join(git(hub, "show", f"jarvis-data:{f}") for f in
                  git(hub, "ls-tree", "-r", "--name-only", "jarvis-data").splitlines())
    check("nothing about you is readable in the repository's newest copy",
          not any(x in tip for x in (*FACTS, KEY, "12 River Road", "notion-key")), "a fact is readable")

    print("a new PC joins it", flush=True)
    pc = root / "new pc"
    run("git", "clone", "--quiet", hub, pc, must=True)
    code, out = run(sys.executable, "jarvis_sync.py", "connect", hub.as_posix(), "--folder", root / "PC Data",
                    "--passphrase", PHRASE, "--allow-public", cwd=pc)
    got = py(pc, "import json\nfrom memory import config_manager as c, memory_manager as m\n"
                 "print(json.dumps(m.load_memory()), c.get_gemini_key())")
    check("and gets the memory and the key", code == 0 and all(f in got for f in FACTS) and KEY in got, out + got)

    print("starting it for real", flush=True)
    state = lap / "config" / "update_state.json"
    pending = lambda: json.loads(state.read_text(encoding="utf-8")).get("pending")          # noqa: E731
    check("the update is on trial", pending())
    with open(root / "jarvis.log", "w", encoding="utf-8") as log:
        p = subprocess.Popen([sys.executable, str(lap / "main.py")], cwd=lap, env=ENV, stdout=log, stderr=log)
        end = time.time() + 240
        while time.time() < end and p.poll() is None and pending():
            time.sleep(2)
        alive = p.poll() is None
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        p.wait()
    text = (root / "jarvis.log").read_text(encoding="utf-8", errors="replace")
    check("it stays up for two minutes and passes the trial", alive and not pending(), text)

    print("a release that crashes only once it is running", flush=True)
    good = git(lap, "rev-parse", "HEAD")

    def crash(w: Path) -> None:
        s = (w / "main.py").read_text(encoding="utf-8")
        assert s.count("\ndef main():\n") == 1
        (w / "main.py").write_text(s.replace("\ndef main():\n", "\ndef main():\n    raise RuntimeError('late')\n"),
                                   encoding="utf-8", newline="\n")
    publish(crash)
    code, out = install()
    check("the installer can't see that", code == 0 and git(lap, "rev-parse", "HEAD") != good, out)
    for _ in range(3):
        run(sys.executable, lap / "main.py", cwd=lap, timeout=300)
    check("the third start puts the last good version back", git(lap, "rev-parse", "HEAD") == good)
    ps = (f"Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | Where-Object {{ $_.CommandLine -like '*{lap}*' }}"
          " | ForEach-Object { $_.ProcessId }")
    up = []
    for _ in range(30):
        up = run("powershell", "-NoProfile", "-Command", ps)[1].split()
        if up:
            break
        time.sleep(1)
    check("and starts it by itself", up)
    for pid in up:
        subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True)

    print(f"\n{len(failed)} failed" if failed else "\nAll passed")
    return 1 if failed else 0


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
