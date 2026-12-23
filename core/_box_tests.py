"""
Self-test for the hub without a screen (core/box.py).

    python -m core._box_tests

Runs in a temp copy of the code with no settings. The update is tried on real git repositories in a temp folder.
Installing it as a service is tried by .github/workflows/pi-hub.yml.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FAILS: list[str] = []


def check(name: str, cond, detail="") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {str(detail)[:400]}" if not cond else ""))
    if not cond:
        FAILS.append(name)


class _Dash:
    def __init__(self, phone=True):
        self._phones = {1: {"name": "OnePlus"}} if phone else {}


def test_answers() -> None:
    from core import addons, box, hub_role
    from core.home import board, service, store
    from memory.config_manager import get_plugin_setting
    print("without a window")
    b = box.Box()
    b._dashboard = _Dash()
    addons.bind(player=b.ui, assistant=b)
    ran: list = []
    service.run_routine = lambda k, source="", due=None, **_: ran.append((k, source)) or {"ok": True}
    store.save({"movie": store.make("movie", "AC to 24")})
    check("a routine by its name", b.answer("movie") == "Running movie." and ran == [("movie", "phone")], ran)
    check("the way the phone asks for one", "movie" in b.answer(
        "Run the home routine movie (asked on the phone on 3 Jan 10:00, while this PC was away)") and len(ran) == 2, ran)
    check("anything else is turned down, saying who can", "phone or a PC" in b.answer("what's on my calendar"))
    check("a PC tool doesn't run", "status=failed" in b.ui.run_tool("system_control", {"action": "lock"}))
    b.ui.set_state("LISTENING")
    b.ui.start_speaking()
    check("window calls it has no window for do nothing", True)
    check("a 'say' step needs a phone", b.say_plain("hello") is True and setattr(b, "_dashboard", _Dash(False)) is None
          and b.say_plain("hello") is False)
    check("a PC shows no limits", board._limits() == [])
    box.running = True
    check("the home page lists what it can't do", board._limits() == list(box.LIMITS) and hub_role.is_box())
    check("and says it has no voice", board._voice()[0] == "info", board._voice())
    box.name_it()
    check("it has a name and takes no PC commands", get_plugin_setting("phone_link", "device_name", "").endswith("hub")
          and get_plugin_setting("phone_link", "accept_remote", True) is False)


def test_update(tmp: Path) -> None:
    from core import box
    print("updating itself")

    def git(where: Path, *a: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                               *a], cwd=where, capture_output=True, text=True, check=True).stdout.strip()

    def release(text: str) -> str:
        (src / "core" / "box.py").write_text(text, encoding="utf-8")
        git(src, "add", "-A")
        git(src, "commit", "-qm", "release")
        return git(src, "rev-parse", "HEAD")
    src, hub = tmp / "src", tmp / "hub"
    (src / "core").mkdir(parents=True)
    git(src, "init", "-q", "-b", "main")
    git(src, "config", "core.autocrlf", "false")
    (src / "core" / "__init__.py").write_text("")
    release("print('one')\n")
    git(tmp, "clone", "-q", "src", "hub")
    box.REPO = hub
    check("nothing new", box.update() == (False, "up to date"))
    two = release("print('two')\n")
    check("a good version is taken", box.update()[0] is True and git(hub, "rev-parse", "HEAD") == two)
    release("raise SystemExit('broken')\n")
    r = box.update()
    check("one that doesn't load is not", r[0] is False and "doesn't load" in r[1] and git(hub, "rev-parse", "HEAD") == two, r)
    four = release("print('four')\n")
    check("the next good one is", box.update()[0] is True and git(hub, "rev-parse", "HEAD") == four)
    (hub / "core" / "box.py").write_text("print('mine')\n")
    release("print('five')\n")
    r = box.update()
    check("files changed by hand are left alone", r[0] is False and "by hand" in r[1]
          and (hub / "core" / "box.py").read_text() == "print('mine')\n", r)
    git(hub, "checkout", "-q", "-B", "other")
    check("so is another branch", "left alone" in box.update()[1])


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    try:
        if len(sys.argv) > 1:                              # in the copy
            test_answers()
            test_update(tmp)
            return 1 if FAILS else 0
        from core.home._link_tests import _copy, _settings
        _copy(tmp / "copy")
        _settings(tmp / "copy", {})
        env = {**os.environ, "JARVIS_SYNC_NO_THREAD": "1", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        code = subprocess.run([sys.executable, "-m", "core._box_tests", "here"], cwd=tmp / "copy", env=env, timeout=120).returncode
        print("\nall passed" if not code else "\nsomething failed")
        return code
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    _code = main()
    sys.stdout.flush()
    os._exit(_code)                                        # the tools' clocks may still be asleep
