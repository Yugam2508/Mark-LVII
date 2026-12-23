"""
Self-test for installing, updating, first run and help: install-windows.ps1 (its code part, really run,
where PowerShell exists), core/private_env.py, joining from another PC (plugins/device_sync.py), the
first-run cards, the setup checklist and core/abilities.py.

    python -m core._setup_tests

Temp folders and local git repositories only; no network, no visible window.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import abilities, doctor, edition, gitsync, private_env  # noqa: E402
from plugins import _tests_device_sync as two_pcs  # noqa: E402
from plugins import about_jarvis, device_sync as ds  # noqa: E402

_ok = _fail = 0
PHRASE = "correct horse battery"


def check(name: str, cond, detail="") -> None:
    global _ok, _fail
    if cond:
        _ok += 1
        print(f"  PASS  {name}")
    else:
        _fail += 1
        print(f"  FAIL  {name}   {detail}")


def git(folder: Path, *args: str) -> str:
    p = subprocess.run(["git", "-C", str(folder), "-c", "user.name=T", "-c", "user.email=t@localhost", *args],
                       capture_output=True, text=True)
    assert p.returncode == 0, (args, p.stderr)
    return p.stdout.strip()


# ── the installer ────────────────────────────────────────────────────────────

def _upstream(root: Path) -> Path:
    """A stand-in for the GitHub repository: Mark 62, then Mark 108."""
    up = root / "Mark-LVII"
    (up / "core").mkdir(parents=True)
    git(root, "init", "--quiet", "-b", "main", str(up))
    (up / ".gitignore").write_text("config/*\nmemory/*.json\n")
    (up / "main.py").write_text("print('old')\n")
    (up / "core" / "edition.py").write_text("MARK_NUMBER = 62\n")
    git(up, "add", "-A")
    git(up, "commit", "--quiet", "-m", "old")
    return up


def _release(up: Path) -> None:
    (up / "main.py").write_text("print('new')\n")
    (up / "core" / "edition.py").write_text("MARK_NUMBER = 108   # x\n")
    (up / "taken.py").write_text("theirs\n")
    git(up, "add", "-A")
    git(up, "commit", "--quiet", "-m", "new")


def test_installer() -> None:
    print("installer")
    for name in ("install-windows.ps1", "hub-setup.ps1"):
        check(f"{name} is plain ASCII (PowerShell 5.1 misreads the rest)", (ROOT / name).read_bytes().isascii())
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        print("  SKIP  no PowerShell here; Windows CI runs this part")
        return

    def run(folder: Path, up: Path, *extra: str):
        p = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "install-windows.ps1"), "-Repo", str(up), "-Dir", str(folder),
                            "-Yes", "-CodeOnly", *extra], capture_output=True, text=True, timeout=180)
        return p.returncode, p.stdout + p.stderr

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        root = Path(d)
        up = _upstream(root)
        old = root / "old laptop"                       # a space in the path, as in many user names
        git(root, "clone", "--quiet", str(up), str(old))
        (old / "config").mkdir()
        (old / "config" / "api_keys.json").write_text('{"gemini_api_key": "k"}')
        (old / "main.py").write_text("print('mine')\n")
        (old / "taken.py").write_text("mine too\n")
        _release(up)

        code, out = run(old, up)
        check("an old install updates", code == 0 and "from Mark number 62 to 108" in out, out[-600:])
        check("to the new code", "new" in (old / "main.py").read_text())
        check("settings and keys are untouched", "gemini_api_key" in (old / "config" / "api_keys.json").read_text())
        aside = [f.read_text() for f in (old / "config").glob("set-aside-*/taken.py")]
        check("so was a file of yours whose name the new version uses",
              aside == ["mine too\n"] and "theirs" in (old / "taken.py").read_text(), out[-600:])
        check("settings have a spare copy", (old / "config" / "before-update" / "api_keys.json").exists())
        check("a changed file was set aside, not lost", "mine" in git(old, "stash", "show", "-p"))
        code, out = run(old, up)
        check("running it again changes nothing", code == 0 and "Already the newest" in out, out[-400:])

        (old / "extra.py").write_text("x = 1\n")
        git(old, "add", "extra.py")
        git(old, "commit", "--quiet", "-m", "my own")
        (up / "main.py").write_text("print('newer')\n")
        git(up, "commit", "--quiet", "-am", "newer")
        code, out = run(old, up)
        kept = [b for b in git(old, "branch", "--format=%(refname:short)").split() if b.startswith("before-update")]
        check("own commits are kept on a branch", code == 0 and len(kept) == 1
              and "extra.py" in git(old, "ls-tree", "--name-only", kept[0]), out[-400:])
        check("and the update still goes in", "newer" in (old / "main.py").read_text())

        fresh = root / "new pc"
        code, out = run(fresh, up)
        check("a new PC gets the newest", code == 0 and (fresh / "main.py").exists() and "Downloaded" in out, out[-400:])

        other = root / "other"
        other.mkdir()
        (other / "thesis.txt").write_text("x")
        code, out = run(other, up)
        check("a folder that isn't Jarvis is refused and left alone",
              code != 0 and "not a JARVIS download" in out and (other / "thesis.txt").exists(), out[-400:])

        fork = root / "somebody-else"
        git(root, "clone", "--quiet", str(up), str(fork))
        git(fork, "remote", "set-url", "origin", str(root / "elsewhere"))
        code, out = run(fork, up)
        check("a copy from another repository is not touched", code != 0 and "set-url" in out, out[-400:])

        # The way it is really run: text piped into iex, where param() gets its defaults.
        piped = root / "piped"
        script = (f"$t = Get-Content -Raw '{ROOT / 'install-windows.ps1'}'; "
                  f"$t = $t.Replace('[switch]$CodeOnly', '[switch]$CodeOnly = $true').Replace('[switch]$Yes', '[switch]$Yes = $true')"
                  f".Replace('https://github.com/Yugam2508/Mark-LVII.git', '{up}')"
                  f".Replace('$env:USERPROFILE\\Jarvis', '{piped}'); $t | iex; "
                  "Write-Host \"after:$ErrorActionPreference\"")
        p = subprocess.run([shell, "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=180)
        check("the one-line form works", (piped / "main.py").exists(), (p.stdout + p.stderr)[-600:])
        check("and leaves the PowerShell window's settings alone", "after:Continue" in p.stdout, p.stdout[-200:])


def test_private_env() -> None:
    print("the right Python")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        root = Path(d)
        script = root / "tool.py"
        script.write_text(f"import sys; sys.path.insert(0, {str(ROOT)!r})\n"
                          "from core import private_env\nfrom pathlib import Path\n"
                          "private_env.hop(__file__, Path(__file__).parent)\n"
                          "print(sys.prefix, *sys.argv[1:]); sys.exit(7)\n")
        plain = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        check("without a private environment nothing changes",
              plain.returncode == 7 and sys.prefix in plain.stdout, plain.stderr)
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root / ".venv")], check=True)
        r = subprocess.run([sys.executable, str(script), "now", "a b"], capture_output=True, text=True)
        check("with one, the script runs in it, arguments and exit code intact",
              r.returncode == 7 and ".venv" in r.stdout and r.stdout.strip().endswith("now a b"), r.stdout + r.stderr)
        exe = private_env.python(root)
        exe.unlink()
        exe.write_text("broken")
        r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        check("a broken one is said, not a dead end", r.returncode == 7 and "no longer works" in r.stdout,
              r.stdout + r.stderr)


# ── bringing Jarvis over ─────────────────────────────────────────────────────

def test_quick_replies() -> None:
    print("faster-whisper")
    import contextlib
    import io
    import subprocess
    from unittest import mock

    import setup
    asked: list[list[str]] = []

    def run(args, **_):
        asked.append(args)
        if "faster-whisper" in args:
            raise subprocess.CalledProcessError(1, args)

    out = io.StringIO()
    with mock.patch.object(setup.subprocess, "run", run), mock.patch.object(setup, "_wait_until_closed"), \
            mock.patch.object(setup, "_checklist"), contextlib.redirect_stdout(out):
        setup.main()
    check("the reader for scans comes along, without a second OpenCV",
          any("--no-deps" in a and a[-1].startswith("rapidocr") for a in asked)
          and not any("headless" in x for a in asked for x in a))
    check("setup installs it", any("faster-whisper" in a for a in asked))
    check("a failed install doesn't stop the rest", any("playwright" in a for a in asked[-1:]) and "Setup complete" in out.getvalue())
    check("and is said at the end", "faster-whisper did not install" in out.getvalue().split("Setup complete")[1])


def test_join() -> None:
    print("joining from another PC")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        root = Path(d)
        remote = root / "remote.git"
        gitsync._run(["init", "--bare", "--quiet", str(remote)], None)
        blank = {"plugin_config": {}}
        laptop, desk = (two_pcs.PC(root, n, root / "x") for n in ("laptop", "desk"))
        for pc in (laptop, desk):
            pc.config.write_text(json.dumps(blank))
        folders = mock.patch.object(ds, "_default_folder", lambda method=None: str(root / f"data-{current[0]}"))
        current = ["desk"]
        with folders:
            with desk.on():
                ok, msg = ds.join(PHRASE, str(remote))
            check("before the laptop has shared anything, it says so", not ok and "hasn't saved anything" in msg, msg)

            current[0] = "laptop"
            laptop.learn(sister="Mina")
            with laptop.on():
                two_pcs.cm.save_api_keys(two_pcs.KEY)
                ok, msg = ds.turn_on({"method": "git", "remote": str(remote), "branch": ds.JOIN_BRANCH,
                                      "folder": str(root / "data-laptop"), "passphrase": PHRASE})
            check("the laptop shares", ok, msg)

            current[0] = "desk"
            with desk.on():
                ok, msg = ds.join("wrong passphrase!", str(remote))
                off = not two_pcs.cm.get_plugin_config("device_sync").get("enabled")
            check("a wrong passphrase is named", not ok and "isn't the passphrase" in msg, msg)
            check("and not remembered as connected", off)
            with desk.on():
                ok, msg = ds.join(PHRASE, str(remote))
            check("the right one connects after that", ok, msg)
            check("memory came over", desk.notes().get("sister") == "Mina")
            check("the Gemini key too", desk.setting("gemini_api_key") == two_pcs.KEY)

            import jarvis_sync
            typed = iter(["wrong passphrase!", "wrong passphrase!", PHRASE, PHRASE])
            third = two_pcs.PC(root, "third", root / "x")
            third.config.write_text(json.dumps(blank))
            current[0] = "third"
            with third.on(), mock.patch.object(jarvis_sync.getpass, "getpass", lambda _p: next(typed)), \
                    mock.patch("builtins.print"):
                code = jarvis_sync.connect(str(remote), None, None, ds.JOIN_BRANCH)
            check("the command line asks again instead of stopping", code == 0 and "sister" in third.notes())

        repo = gitsync.DataRepo(root / "data-laptop", str(remote), ds.JOIN_BRANCH)
        check("an encrypted history is not reported as readable", repo.readable_history() is False)
        (root / "plain.git").mkdir()
        gitsync._run(["init", "--bare", "--quiet", str(root / "plain.git")], None)
        plain = gitsync.DataRepo(root / "plain", str(root / "plain.git"), "data")
        plain.ensure()
        for text in ('{"notes": {"sister": {"value": "Mina"}}}', ds.MEMORY_STUB):
            (plain.folder / "long_term.json").write_text(text)
            plain.commit("sync")
            assert plain.push()
        check("a readable copy in an older commit is found", plain.readable_history() is True)

        refused = subprocess.CompletedProcess([], 128, "", "fatal: Authentication failed for 'https://…'")
        with mock.patch.object(gitsync, "_run", lambda *a, **k: refused):
            try:
                plain.push()
                said = ""
            except gitsync.GitError as e:
                said = str(e)
        check("not being signed in to GitHub is named", "sign in" in said, said)


# ── help ─────────────────────────────────────────────────────────────────────

def test_abilities() -> None:
    print("what Jarvis can do")
    names = {}
    import importlib
    for p in sorted((ROOT / "plugins").glob("[!_]*.py")):
        try:
            m = importlib.import_module(f"plugins.{p.stem}")
        except ImportError:
            continue                    # a Windows-only package missing here
        if isinstance(getattr(m, "PLUGIN", None), dict):
            names[m.PLUGIN["name"]] = m.PLUGIN
    tools = [(n, d.get("description") or "", d.get("brief") or "") for n, d in names.items()]
    check("plugins were found", len(tools) > 100, len(tools))
    listed = {w for _, _, w in abilities.entries(tools)}
    missing = [n for n in names if n not in abilities.covered()]
    print(f"        {len(abilities.entries(tools))} phrases; shown from their own description: {missing or 'none'}")
    check("every plugin can be found in F1",
          all(any(n.replace("_", " ") in w for w in listed) for n in names))
    # An action (core tools such as reminders) or a plugin: a renamed one must not leave a dead line behind.
    actions = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "actions").glob("*.py"))
    dead = [n for n in abilities.covered() if n not in names and f'"{n}"' not in actions]
    check("no phrase points at something that is gone", not dead, dead)
    check("a new plugin without a line shows up by itself",
          ("freeze the thing now", "zz") in abilities.uncovered([("zz", "Use for 'freeze the thing now'.", "")]))
    check("examples that would record something go to the box first",
          abilities.edit_first("I spent 12 on lunch") and abilities.edit_first("never seen before")
          and not abilities.edit_first("brief me"))
    for q, want in (("my phone", "find my phone"), ("air conditioning", "AC on"), ("wi-fi", "is the internet down?")):
        found = [p for _, p in abilities.search(q, tools)]
        check(f"“{q}” finds “{want}”", want in found, found)
    shown = []

    class Player:
        def show_content(self, title, text):
            shown.append((title, text))
    out = about_jarvis.run({"action": "capabilities"}, Player())
    check("the whole list is on screen, a short one goes to the model",
          len(shown[0][1]) > 2 * len(out) and "find my phone" in shown[0][1], (len(shown[0][1]), len(out)))
    out = about_jarvis.run({"action": "capabilities", "about": "papers"}, Player())
    check("a topic gives that topic", "RESEARCH & PAPERS" in out and "AC on" not in out)


# ── the cards ────────────────────────────────────────────────────────────────

def _until(app, cond, seconds=5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_cards() -> None:
    print("first-run cards and checklist")
    from PyQt6.QtWidgets import QApplication, QPushButton
    app = QApplication.instance() or QApplication([])
    from gui import overlays, palette

    good = "AIza" + "x" * 35
    done = []
    ov = overlays.SetupOverlay()
    ov.done.connect(lambda k, o: done.append((k, o)))
    ov._key_input.setText("AIza short")
    ov._submit()
    check("half a key is caught at once", _until(app, lambda: "whole Gemini key" in ov._status.text()) and not done)
    with mock.patch("requests.get", lambda *a, **k: mock.Mock(status_code=400)):
        ov._key_input.setText(good)
        ov._submit()
        check("a key Google refuses is said on the card", _until(app, lambda: "refused" in ov._status.text())
              and not done and ov._go.isEnabled())
    with mock.patch("requests.get", side_effect=OSError("offline")):
        ov._submit()
        check("offline does not block a key", _until(app, lambda: bool(done)) and done[0][0] == good, done)
    asked = []
    ov.join.connect(lambda: asked.append(1))
    [b for b in ov.findChildren(QPushButton) if "BRING EVERYTHING" in b.text()][0].click()
    check("the other-PC button opens the passphrase card", asked == [1])

    joined = []
    j = overlays.JoinOverlay(join=lambda p: (p == PHRASE, "in sync" if p == PHRASE else "That isn't the passphrase"))
    j.joined.connect(joined.append)
    j._pass.setText("nope")
    j._submit()
    check("a wrong passphrase leaves the card open to try again",
          _until(app, lambda: "isn't" in j._status.text()) and j._go.isEnabled() and not joined)
    j._pass.setText(PHRASE)
    j._submit()
    check("the right one finishes", _until(app, lambda: joined == ["in sync"]))

    ran = []
    card = palette.ChecklistOverlay([("todo", "Updates", "3 waiting", "say update"), ("todo", "Crashes", "1", "run x"),
                                     ("ok", "Python", "3.12", "")], "2 optional steps.",
                                    actions={"Updates": ("UPDATE NOW", lambda: ran.append(1)),
                                             "Python": ("NO", lambda: None)})
    labels = [b.text() for b in card.findChildren(QPushButton)]
    check("a fix button only where a click can fix it", labels == ["UPDATE NOW", "CLOSE"], labels)
    card.findChildren(QPushButton)[0].click()
    check("and it does it", ran == [1])

    helped = []
    with mock.patch.object(edition, "marks_since_seen", lambda: 3):
        w = overlays.WhatsNewOverlay(on_help=lambda: helped.append(1))
    [b for b in w.findChildren(QPushButton) if "SAY" in b.text()][0].click()
    check("What's new leads to what you can say", helped == [1])


def test_checklist() -> None:
    print("setup checklist")
    names = {r[1]: r for r in doctor.run_checks(network=False)}
    check("it shows the version", str(edition.MARK_NUMBER) in names["Version"][2], names.get("Version"))
    with mock.patch("memory.config_manager.get_plugin_setting", lambda *a: edition.CHANGELOG[4]["version"]):
        check("What's new counts the updates since last time", edition.marks_since_seen() == 4)


if __name__ == "__main__":
    for t in (test_installer, test_private_env, test_quick_replies, test_join, test_abilities, test_cards, test_checklist):
        try:
            t()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(t.__name__, False, repr(e))
    print(f"\n{_ok} passed, {_fail} failed")
    sys.stdout.flush()
    os._exit(1 if _fail else 0)
