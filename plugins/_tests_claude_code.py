"""Offline tests for coding jobs handed to Claude Code: real git, a real test program, and a stand-in for `claude`.

    python -m plugins._tests_claude_code
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from core import addons, confirm
from plugins import _code_work as work, claude_code as cc

TMP = Path(tempfile.mkdtemp(prefix="jarvis claude ")).resolve()
FAKE = TMP / "fake"
FAKE.mkdir()
(FAKE / "claude.py").write_text(r'''
import json, os, sys, time
from pathlib import Path
d = Path(__file__).parent
if sys.argv[1:3] == ["auth", "status"]:
    print((d / "auth.json").read_text()); sys.exit(0)
runs = json.loads((d / "runs.json").read_text())
log = d / "log.json"
seen = json.loads(log.read_text()) if log.exists() else []
me = runs[min(len(seen), len(runs) - 1)]
seen.append({"args": sys.argv[1:], "prompt": sys.stdin.read(), "cwd": os.getcwd(), "key": os.environ.get("ANTHROPIC_API_KEY")})
log.write_text(json.dumps(seen))
def say(**e): print(json.dumps(e), flush=True)
say(type="system", subtype="init", session_id="s1", model="m", apiKeySource=me.get("key", "none"))
if me.get("overage"): say(type="rate_limit_event", rate_limit_info={"isUsingOverage": True}); time.sleep(30)
if me.get("key"): time.sleep(30)
for name, text in me.get("edits", {}).items():
    p = Path(name); p.parent.mkdir(exist_ok=True); p.write_bytes(text.encode())
if me.get("hang"): time.sleep(60)
say(type="result", subtype="success", is_error=me.get("error", False), session_id="s1", result=me.get("result", "Fixed it."))
''', encoding="utf-8")
if sys.platform == "win32":
    EXE = FAKE / "claude.cmd"
    EXE.write_text(f'@"{sys.executable}" "%~dp0claude.py" %*\n')
else:
    EXE = FAKE / "claude"
    EXE.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}/claude.py" "$@"\n')
    EXE.chmod(0o755)

SET: dict = {}
CARDS: list = []
TOLD: list = []
SHOWN: list = []
cc._claude = lambda: str(EXE)
cc._s = lambda key, default: SET.get(key, default) if SET.get(key) not in (None, "") else default
cc.get_plugin_config = lambda ns: dict(SET)
cc.save_plugin_config = lambda ns, cfg: SET.update(cfg)
addons.notify = lambda title, text, instruction="", **k: TOLD.append((title, text, instruction, k)) or "said"
addons.show = lambda title, text: SHOWN.append((title, text))
confirm.request = lambda key, title, detail, run, **k: CARDS.append((key, title, detail, run)) or "[CONFIRMATION_PENDING] "


def g(folder, *a):
    return subprocess.run(["git", "-c", "user.name=Y", "-c", "user.email=y@example.com", *a], cwd=folder, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


def fresh(name="Quant Júlia", runs=None, auth=None, git=True):
    for box in (SET, CARDS, TOLD, SHOWN, cc._jobs):
        box.clear()
    (FAKE / "log.json").unlink(missing_ok=True)
    (FAKE / "runs.json").write_text(json.dumps(runs or [{"edits": {"calc.py": "X = 2\n"}}]))
    (FAKE / "auth.json").write_text(json.dumps(auth or {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}))
    d = Path(tempfile.mkdtemp(dir=TMP)) / name
    d.mkdir()
    (d / "calc.py").write_bytes(b"X = 1\n")
    (d / "notes.txt").write_bytes(b"one\n")
    (d / "check.py").write_bytes(b"import calc, sys\nprint('X is', calc.X)\nsys.exit(calc.X != 2)\n")
    (d / ".gitignore").write_bytes(b"__pycache__/\n")
    if git:
        g(d, "init", "-q", "-b", "main")
        g(d, "config", "core.autocrlf", "false")
        g(d, "add", "-A")
        g(d, "commit", "-q", "-m", "first")
    SET.update(projects=f"quant={d}", test_commands=f'quant="{sys.executable}" check.py')
    return d


def calls():
    f = FAKE / "log.json"
    text = f.read_text() if f.exists() else ""
    return json.loads(text) if text.endswith("]") else []      # it may be half written just now


def wait(n=1, limit=60):
    end = time.time() + limit
    while len(TOLD) < n:
        assert time.time() < end, f"no answer: {cc._jobs}"
        time.sleep(0.02)
    return cc._jobs[-1]


def ask(**p):
    return cc.run({"action": "run", "project": "quant", "task": "fix the failing test", **p})


def yes():
    return CARDS.pop()[3]()


def job(**p):
    ask(**p)
    yes()
    return wait()


def test_reads_it_back_and_waits():
    d = fresh()
    said = ask()
    key, title, detail, _ = CARDS[0]
    assert "fix the failing test" in said and "quant" in title
    assert "fix the failing test" in detail and str(d) in detail and "check.py" in detail and "can't push" in detail
    time.sleep(0.2)
    assert not calls() and g(d, "branch", "--show-current") == "main", "nothing before the yes"


def test_fixes_on_a_branch_with_tests():
    d = fresh(runs=[{"edits": {"calc.py": "X = 3\n"}}, {"edits": {"calc.py": "X = 2\n", "new/a b.txt": "hi\n"}, "result": "It was 1."}])
    j = job()
    assert j["state"] == "done" and g(d, "branch", "--show-current") == "jarvis/fix-failing-test"
    assert g(d, "log", "--oneline", "main..HEAD") == "", "nothing is committed by itself"
    assert g(d, "show", "main:calc.py") == "X = 1"
    first, second = calls()
    assert "X is 1" in first["prompt"] and "X is 3" in second["prompt"] and "--resume" in second["args"]
    title, text, told, k = TOLD[0]
    assert "The tests pass. They failed before." in told and "2 files changed" in text, text
    k["show"]()
    assert "+X = 2" in SHOWN[-1][1] and "a b.txt" in SHOWN[-1][1]


def test_says_when_tests_still_fail():
    fresh(runs=[{"edits": {"calc.py": "X = 5\n"}}])
    job()
    assert "still fail" in TOLD[0][2] and len(calls()) == 2, "the same failure twice is not tried again"


def test_broken_by_the_job():
    d = fresh(runs=[{"edits": {"calc.py": "X = 7\n"}}])
    (d / "calc.py").write_bytes(b"X = 2\n")
    job()
    assert "The tests FAIL. They passed before too." in TOLD[0][1]


def test_what_the_job_is_given():
    os.environ["ANTHROPIC_API_KEY"] = "dummy"
    try:
        d = fresh()
        SET["allowed_commands"] = "git push, rm, bash -c x, /bin/rm, npm run lint; rm x, C:\\Windows\\cmd.exe, npm run lint"
        job()
    finally:
        del os.environ["ANTHROPIC_API_KEY"]
    c = calls()[0]
    a = c["args"]
    get = lambda flag: a[a.index(flag) + 1]
    assert c["key"] is None and Path(c["cwd"]).resolve() == d.resolve()
    assert get("--permission-mode") == "dontAsk" and get("--setting-sources") == "" and "--strict-mcp-config" in a
    assert "--dangerously-skip-permissions" not in a and "Read(.env)" in get("--disallowedTools")
    assert get("--allowedTools") == ("Edit(/**),Bash(npm run lint),Bash(npm run lint *),"
                                     "PowerShell(npm run lint),PowerShell(npm run lint *)")
    SET["allowed_commands"] = ""
    assert "Bash" not in " ".join(cc._command("x", {"permission": "edits", "project": "quant"}))


def test_full_is_not_for_projects():
    fresh()
    SET["allow_full"] = True
    job(permission="full")
    assert "dontAsk" in calls()[0]["args"]


def test_undo_gives_back_everything():
    d = fresh(runs=[{"edits": {"calc.py": "X = 2\n", "notes.txt": "one\nmine\njob\n", "new.txt": "n"}}])
    (d / "notes.txt").write_bytes(b"one\nmine\n")            # not committed
    (d / "draft.txt").write_bytes(b"draft")                  # not even known to git
    (d / "staged.txt").write_bytes(b"s")
    g(d, "add", "staged.txt")
    ask()
    assert "3 uncommitted changes stay" in CARDS[0][2], CARDS[0][2]
    before = g(d, "status", "--porcelain")
    yes(); j = wait()
    assert {c["path"] for c in j["changed"]} == {"calc.py", "notes.txt", "new.txt"}, "only the job's own changes"
    cc.run({"action": "undo"})
    assert (d / "new.txt").exists(), "asks first"
    assert "status=done" in yes()
    assert g(d, "branch", "--show-current") == "main" and g(d, "status", "--porcelain") == before
    assert (d / "notes.txt").read_bytes() == b"one\nmine\n" and (d / "draft.txt").exists() and not (d / "new.txt").exists()
    assert g(d, "branch", "--list", "jarvis/*") == "" and g(d, "for-each-ref", "refs/jarvis"), "and can be got back"
    assert "status=failed" in cc.run({"action": "undo"})


def test_undo_never_loses_later_work():
    d = fresh()
    job()
    (d / "calc.py").write_bytes(b"X = 2  # mine\n")
    cc.run({"action": "undo"})
    assert "status=failed" in yes() and b"mine" in (d / "calc.py").read_bytes()


def test_keep_commits_only_the_jobs_files():
    d = fresh(runs=[{"edits": {"calc.py": "X = 2\n", "new [1].txt": "n"}}])
    (d / "notes.txt").write_bytes(b"mine\n")
    job()
    assert "files=2" in cc.run({"action": "keep"})
    assert g(d, "status", "--porcelain") == "M notes.txt" and g(d, "rev-list", "--count", "main..HEAD") == "1"
    cc.run({"action": "undo"})
    assert "committed" in yes()


def test_follow_up_stays_on_the_branch():
    d = fresh(runs=[{"edits": {"calc.py": "X = 2\n"}}, {"edits": {"notes.txt": "two\n"}}])
    job()
    cc.run({"action": "reply", "task": "also change the notes"})
    yes(); j = wait(2)
    assert g(d, "branch", "--show-current") == "jarvis/fix-failing-test" and "--resume" in calls()[1]["args"]
    assert {c["path"] for c in j["changed"]} == {"calc.py", "notes.txt"}


def test_plan_then_go_ahead():
    d = fresh(runs=[{"result": "1. Change X."}, {"edits": {"calc.py": "X = 2\n"}}])
    ask(permission="plan")
    assert not CARDS, "a plan changes nothing"
    wait()
    assert g(d, "branch", "--show-current") == "main" and "plan" in calls()[0]["args"]
    cc.run({"action": "approve"})
    assert "Change X" in CARDS[0][2]
    yes(); wait(2)
    assert "pass" in TOLD[1][1] and g(d, "branch", "--show-current").startswith("jarvis/")


def test_a_folder_is_allowed_once():
    d = fresh()
    SET.update(projects="", code_roots=str(d.parent), test_commands="")
    cc.run({"action": "run", "project": d.name, "task": "look around", "permission": "plan"})
    assert "first time here" in CARDS[0][2] and not calls()
    yes(); wait()
    assert cc.allowed(str(d)) and not cc.allowed(str(d.parent))
    cc.run({"action": "run", "project": d.name, "task": "look around", "permission": "plan"})
    assert not CARDS
    wait(2)


def test_places_it_never_works_in():
    fresh()
    for folder in (Path.home(), Path(Path.home().anchor)):
        assert "status=failed" in ask(project=str(folder), permission="edits")
        assert "status=failed" in cc.run({"action": "add_project", "project": "all", "folder": str(folder)})
    assert "running now" in ask(project=str(cc._HERE)) and not CARDS
    d = fresh()
    SET["projects"] = ""
    cc.run({"action": "add_project", "project": "q", "folder": str(d)})
    assert not cc.allowed(str(d)), "asks first"
    yes()
    assert cc.allowed(str(d))


def test_money_and_sign_in():
    for auth, words in (({"loggedIn": False, "authMethod": "none"}, "not signed in"),
                        ({"loggedIn": True, "authMethod": "api_key"}, "charged"),
                        ({"loggedIn": True, "authMethod": "third_party", "apiProvider": "bedrock"}, "charged")):
        fresh(auth=auth)
        said = ask()
        assert words in said and not CARDS, said
    SET["allow_paid"] = True
    ask()
    assert CARDS
    for run in ({"overage": True}, {"key": "user"}):
        fresh(runs=[run])
        t0 = time.time()
        assert job()["state"] == "failed" and time.time() - t0 < 25
        assert "money" in TOLD[0][1] or "charged" in TOLD[0][1], TOLD[0][1]
    fresh()
    old, cc._claude = cc._claude, lambda: None
    try:
        assert "not installed" in ask() and not CARDS
    finally:
        cc._claude = old


def test_failure_words_count_only_in_a_failure():
    fresh(runs=[{"edits": {"calc.py": "X = 2\n"}, "result": "Added /login and a usage limit reached page; not logged in shows it."}])
    assert job()["state"] == "done"
    fresh(runs=[{"error": True, "result": "You've hit your session limit · resets 3pm"}])
    job()
    assert "used up" in TOLD[0][1]
    fresh(runs=[{"error": True, "result": "Not logged in · Please run /login"}])
    job()
    assert "not signed in" in TOLD[0][1]


def test_one_that_hangs_is_stopped():
    d = fresh(runs=[{"hang": True, "edits": {"calc.py": "X = 9\n"}}])
    SET["max_minutes"] = 4 / 60
    t0 = time.time()
    assert job()["state"] == "failed" and time.time() - t0 < 25
    assert "time limit" in TOLD[0][1] and "calc.py" in TOLD[0][1], "what it had already changed is said"
    cc.run({"action": "undo"})
    assert "status=done" in yes() and (d / "calc.py").read_bytes() == b"X = 1\n"


def test_stop():
    fresh(runs=[{"hang": True}])
    ask(); yes()
    while not calls():
        time.sleep(0.02)
    assert "status=done" in cc.run({"action": "stop"})
    end = time.time() + 20
    while cc._jobs[-1]["state"] != "stopped":
        assert time.time() < end
        time.sleep(0.02)
    assert not TOLD


def test_folder_without_git():
    d = fresh(git=False)
    said = ask()
    assert "start_git" in said and not CARDS and not (d / ".git").exists()
    ask(start_git=True)
    assert not (d / ".git").exists()
    (d / ".env").write_text("SECRET=1")
    yes(); wait()
    assert ".env" not in g(d, "ls-files") and "calc.py" in g(d, "ls-files") and "pass" in TOLD[0][1]


def test_half_done_merge():
    d = fresh()
    (d / ".git" / "MERGE_HEAD").write_text(g(d, "rev-parse", "HEAD"))
    assert "half-finished merge" in ask() and not CARDS


def test_hooks_do_not_run():
    if sys.platform == "win32":
        return                                       # a shell hook needs Git Bash's own path rules
    d = fresh()
    for h in ("post-checkout", "pre-commit", "post-index-change"):
        f = d / ".git" / "hooks" / h
        f.parent.mkdir(exist_ok=True)
        f.write_text(f"#!/bin/sh\ntouch '{TMP}/hooked'\n")
        f.chmod(0o755)
    job()
    cc.run({"action": "keep"})
    assert not (TMP / "hooked").exists()


def test_finds_the_tests():
    d = fresh()
    assert work.test_command(str(d)) == []
    (d / "package.json").write_text('{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}')
    assert work.test_command(str(d)) == []
    (d / "package.json").write_text('{"scripts": {"test": "jest"}}')
    assert work.test_command(str(d)) == ["npm", "test"]
    (d / "test").mkdir()
    (d / "test" / "runtests.jl").write_text("")
    (d / "Project.toml").write_text("")
    assert work.test_command(str(d))[0] == "julia"
    got = work.run_tests(str(d), ["no-such-program"], 5)
    assert not got["ran"] and "not found" in got["out"]


def main() -> int:
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
            print(f"  ok   {n}")
        except Exception:
            bad += 1
            print(f"  FAIL {n}")
            traceback.print_exc()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f"{len(tests) - bad} of {len(tests)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
