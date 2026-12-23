"""
What plugins/claude_code.py uses around a coding job: the git branch it works on, the project's own tests,
and whether Claude Code is signed in to a plan or would be paid for by the request.

Jarvis does these parts himself. Claude Code only reads and edits files, so what is said about a finished job
(what changed, whether the tests pass) is looked up here and not taken from Claude's own report.

A SNAPSHOT is a git tree of the folder as it is on disk, unsaved-to-git work included. It is made through an
index of its own, so nothing the user staged is touched. One before the job and one after give exactly what the
job changed, and putting the first one back undoes exactly that.

Nothing here pushes, merges, or deletes a branch that holds work.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PREFIX = "jarvis/"
# A first commit bigger than this is probably a data folder, not a project.
MAX_FILES, MAX_BYTES = 3000, 200 * 1024 * 1024

# Any of these in the environment would make Claude Code bill an account instead of using the plan.
_PAID_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID",
             "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")


def clean_env() -> dict:
    return {k: v for k, v in os.environ.items() if k.upper() not in _PAID_ENV}


# ── sign-in and cost ──────────────────────────────────────────────────────────

NOT_INSTALLED = ("Claude Code is not installed on this PC. To install it, open PowerShell and run: "
                 "irm https://claude.ai/install.ps1 | iex   then run `claude` once and sign in.")
NOT_SIGNED_IN = "Claude Code is not signed in on this PC: run `claude` once in a terminal and sign in with your Claude account."
COSTS = ("Claude Code is signed in with an API key or a company account here, so each job would be charged by use "
         "instead of using a Claude plan. Nothing was started. Run `claude auth login` in a terminal to use the plan, or "
         "switch on 'Allow jobs that cost money' in the CLAUDE CODE CONTROL settings.")


def account(exe: str) -> str:
    """'plan', 'paid', 'none' (signed out) or 'unknown' (a version too old to say)."""
    try:
        p = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, stdin=subprocess.DEVNULL, env=clean_env(),
                           creationflags=_NO_WINDOW)
        text = p.stdout or ""
        data = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unknown"
    if not data.get("loggedIn"):
        return "none"
    if data.get("apiProvider") not in (None, "firstParty"):
        return "paid"
    method = data.get("authMethod")
    if method is None:
        return "unknown"
    return "plan" if method in ("claude.ai", "oauth_token") else "paid"


# ── git ───────────────────────────────────────────────────────────────────────

class GitError(RuntimeError):
    pass


def git(folder: str, *args: str, index: str = "", check: bool = True, data: str | None = None,
        timeout: float = 120) -> str:
    """Runs git in the folder with the project's hooks off: a hook is a program, and could push."""
    exe = shutil.which("git")
    if not exe:
        raise GitError("git is not installed on this PC, and I only let Claude Code edit on a git branch")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    if index:
        env["GIT_INDEX_FILE"] = index
    p = subprocess.run([exe, "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
                        "-c", "core.quotepath=false", "-c", "commit.gpgsign=false", *args],
                       cwd=folder, env=env, input=data, stdin=subprocess.DEVNULL if data is None else None,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=_NO_WINDOW)
    if check and p.returncode:
        raise GitError(" ".join((p.stderr or p.stdout or "git failed").split())[:300])
    return p.stdout.strip("\n")


def has_history(folder: str) -> bool:
    return bool(git(folder, "rev-parse", "--verify", "-q", "HEAD", check=False))


def state(folder: str) -> dict:
    """Where the folder stands: branch ('' when no branch is checked out), commit, unsaved files, a half-done merge."""
    gitdir = Path(git(folder, "rev-parse", "--absolute-git-dir"))
    busy = next((w for f, w in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                                ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"))
                 if (gitdir / f).exists()), "")
    changed = [ln[3:] for ln in git(folder, "status", "--porcelain", "--", ".").splitlines()]
    return {"branch": git(folder, "symbolic-ref", "--short", "-q", "HEAD", check=False),
            "head": git(folder, "rev-parse", "HEAD"), "unsaved": changed, "busy": busy}


def countable(folder: str) -> tuple[int, int]:
    """Files and bytes a first commit would hold; stops counting once it is too much."""
    n = size = 0
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "venv", "__pycache__")]
        for f in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
        if n > MAX_FILES or size > MAX_BYTES:
            break
    return n, size


def _identity(folder: str) -> list[str]:
    """Git wants a name on a commit; Jarvis's is used only where the user has set none."""
    if git(folder, "config", "user.email", check=False) and git(folder, "config", "user.name", check=False):
        return []
    return ["-c", "user.name=Jarvis", "-c", "user.email=jarvis@localhost"]


def start_history(folder: str) -> None:
    """A first commit of what is there, on this PC only."""
    if git(folder, "rev-parse", "--git-dir", check=False) == "":
        git(folder, "init", "-q")
        exclude = Path(git(folder, "rev-parse", "--absolute-git-dir")) / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as f:
            f.write("\n.env\n.env.*\n*.pem\nnode_modules/\n.venv/\nvenv/\n__pycache__/\n")
    git(folder, "add", "-A", "--", ".")
    git(folder, *_identity(folder), "commit", "-q", "--allow-empty", "-m", "Before Claude Code's first change")


def new_branch(folder: str, task: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", task.lower())
             if w not in ("the", "a", "an", "in", "my", "to", "and", "of", "please", "it", "that")]
    base = PREFIX + ("-".join(words[:5])[:40].strip("-") or "work")
    name, n = base, 2
    while git(folder, "rev-parse", "--verify", "-q", f"refs/heads/{name}", check=False):
        name, n = f"{base}-{n}", n + 1
    git(folder, "checkout", "-q", "-b", name)
    return name


def too_big(folder: str) -> bool:
    """Data files git was never told about: a snapshot would copy them all."""
    size = 0
    for f in git(folder, "ls-files", "-o", "--exclude-standard", "-z", "--", ".").split("\0"):
        try:
            size += (Path(folder) / f).stat().st_size if f else 0
        except OSError:
            pass
    return size > MAX_BYTES


def snapshot(folder: str) -> str:
    """The folder as it is on disk, as a git tree. The user's own index is left alone."""
    fd, idx = tempfile.mkstemp(prefix="jarvis_idx_")
    os.close(fd)
    os.unlink(idx)                                   # git wants to make it itself
    try:
        git(folder, "read-tree", "HEAD", index=idx)
        git(folder, "add", "-A", "--", ".", index=idx, timeout=300)
        return git(folder, "write-tree", index=idx)
    finally:
        for f in (idx, idx + ".lock"):
            try:
                os.unlink(f)
            except OSError:
                pass


def changes(folder: str, before: str, after: str) -> list[dict]:
    """[{path, what, added, removed}] between two snapshots, paths from the top of the repository."""
    flags = ("diff-tree", "-r", "--no-renames", "--no-ext-diff", "--no-textconv", "-z")
    kinds = git(folder, *flags, "--name-status", before, after).split("\0")
    out = {p: {"path": p, "what": {"A": "new", "D": "deleted"}.get(k[:1], "changed"), "added": 0, "removed": 0}
           for k, p in zip(kinds[::2], kinds[1::2]) if p}
    for row in git(folder, *flags, "--numstat", before, after).split("\0"):
        bits = row.split("\t", 2)
        if len(bits) == 3 and bits[2] in out:
            out[bits[2]].update(added=int(bits[0]) if bits[0].isdigit() else 0,
                                removed=int(bits[1]) if bits[1].isdigit() else 0)
    return list(out.values())


def diff(folder: str, before: str, after: str, limit: int = 40000) -> str:
    text = git(folder, "diff-tree", "-r", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", before, after)
    return text if len(text) <= limit else text[:limit] + "\n\n… (the rest is on the branch)"


def _top(folder: str) -> Path:
    return Path(git(folder, "rev-parse", "--show-toplevel"))


def keep_safe(folder: str, tree: str, note: str) -> None:
    """Holds on to a snapshot, so that undoing the job can itself be taken back."""
    commit = git(folder, *_identity(folder), "commit-tree", tree, "-p", "HEAD", "-m", note)
    git(folder, "update-ref", f"refs/jarvis/{note.split('/')[-1]}-{int(time.time())}", commit)


def undo(folder: str, work: dict) -> str:
    """Puts back what the job changed, and goes back to the branch it started from. Returns that branch."""
    now = state(folder)
    if now["branch"] != work["branch"]:
        raise GitError(f"the folder is on {now['branch'] or 'another commit'} now, not on {work['branch']}")
    if now["head"] != work["head"]:
        raise GitError(f"it has been committed on {work['branch']}; your own branch, {work['from']}, never changed")
    if snapshot(folder) != work["after"]:
        raise GitError("files there have changed since Claude Code finished, and undoing would lose that")
    keep_safe(folder, work["after"], work["branch"])
    top = _top(folder)
    back = []
    for c in changes(folder, work["before"], work["after"]):
        if c["what"] == "new":
            (top / c["path"]).unlink(missing_ok=True)
        else:
            back.append(c["path"])
    if back:
        fd, idx = tempfile.mkstemp(prefix="jarvis_idx_")
        os.close(fd)
        os.unlink(idx)
        try:
            git(str(top), "read-tree", work["before"], index=idx)
            git(str(top), "checkout-index", "-f", "-z", "--stdin", index=idx, data="\0".join(back) + "\0")
        finally:
            Path(idx).unlink(missing_ok=True)
    if work["from"].startswith("commit "):
        git(folder, "checkout", "-q", "--detach", work["head"])
    else:
        git(folder, "checkout", "-q", work["from"])
    git(folder, "branch", "-d", work["branch"], check=False)       # empty: -d refuses one that holds work
    return work["from"]


def commit(folder: str, work: dict, task: str) -> int:
    """Commits the job's own files on its branch. Returns how many."""
    if git(folder, "symbolic-ref", "--short", "-q", "HEAD", check=False) != work["branch"]:
        raise GitError(f"the folder is no longer on {work['branch']}")
    top = _top(folder)
    paths = [c["path"] for c in changes(folder, work["before"], work["after"])]
    if not paths:
        raise GitError("nothing was changed")
    names = "\0".join(paths) + "\0"
    git(str(top), "--literal-pathspecs", "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul", data=names)
    title = " ".join(task.split())
    git(str(top), "--literal-pathspecs", *_identity(folder), "commit", "-q", "-m",
        title if len(title) <= 72 else title[:69] + "...", "-m", "Written by Claude Code, started from Jarvis.",
        "--only", "--pathspec-from-file=-", "--pathspec-file-nul", data=names)
    return len(paths)


# ── the project's tests ───────────────────────────────────────────────────────

def _python(folder: Path) -> str:
    for rel in (".venv/Scripts/python.exe", "venv/Scripts/python.exe", ".venv/bin/python", "venv/bin/python"):
        if (folder / rel).is_file():
            return str(folder / rel)
    return shutil.which("python") or shutil.which("python3") or shutil.which("py") or "python"


def test_command(folder: str, configured: str = "") -> list[str]:
    """How this project runs its tests, or [] when there are none to be found."""
    if configured.strip():
        parts = shlex.split(configured, posix=sys.platform != "win32")
        return [p.strip('"') for p in parts]
    d = Path(folder)
    if (d / "Project.toml").is_file() and (d / "test" / "runtests.jl").is_file():
        return ["julia", "--project=.", "-e", "using Pkg; Pkg.test()"]
    try:
        script = json.loads((d / "package.json").read_text(encoding="utf-8")).get("scripts", {}).get("test", "")
        if script and "no test specified" not in script:
            return ["npm", "test"]
    except (OSError, ValueError, AttributeError):
        pass
    if (d / "Cargo.toml").is_file():
        return ["cargo", "test"]
    if (d / "go.mod").is_file():
        return ["go", "test", "./..."]
    if (d / "pytest.ini").is_file() or (d / "conftest.py").is_file() or any(
            next(iter((d / t).glob(g)), None) for t in ("tests", "test", ".") for g in ("test_*.py", "*_test.py")):
        return [_python(d), "-m", "pytest", "-q"]
    return []


def say_command(cmd: list[str]) -> str:
    return " ".join([Path(cmd[0]).stem if os.sep in cmd[0] else cmd[0], *cmd[1:]]) if cmd else ""


def kill_tree(proc) -> None:
    """The program and everything it started: a test runner left behind would go on changing files."""
    try:
        import psutil
        kids = psutil.Process(proc.pid).children(recursive=True)
    except Exception:
        kids = []
    for p in (*kids, proc):
        try:
            p.kill()
        except Exception:
            pass


def run_tests(folder: str, cmd: list[str], timeout: float, started=lambda proc: None) -> dict:
    """{ran, ok, out}. ran is False when the tests could not be started or did not finish."""
    exe = shutil.which(cmd[0])
    if not exe:
        return {"ran": False, "ok": False, "out": f"{cmd[0]} was not found on this PC"}
    with tempfile.TemporaryFile() as f:              # a file, so a full pipe can't stop the tests
        try:
            proc = subprocess.Popen([exe, *cmd[1:]], cwd=folder, stdout=f,
                                    env=dict(clean_env(), CI="1", PYTHONDONTWRITEBYTECODE="1"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        except OSError as e:
            return {"ran": False, "ok": False, "out": f"the tests could not be started: {e}"}
        started(proc)
        late = False
        try:
            proc.wait(timeout=max(1.0, timeout))
        except subprocess.TimeoutExpired:
            late = True
            kill_tree(proc)
            proc.wait()
        f.seek(max(0, f.seek(0, os.SEEK_END) - 12000))
        out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", f.read().decode("utf-8", "replace")).strip()
    if late:
        return {"ran": False, "ok": False, "out": "the tests took too long and were stopped\n" + out}
    # pytest says 5 when it found nothing to run
    if proc.returncode == 5 and "pytest" in cmd:
        return {"ran": False, "ok": False, "out": "there are no tests in it"}
    if "No module named pytest" in out:
        return {"ran": False, "ok": False, "out": "pytest is not installed for this project"}
    return {"ran": True, "ok": proc.returncode == 0, "out": out}
