"""
core/gitsync.py — the git half of device sync: a private repository as the shared folder.

plugins/device_sync.py merges this computer with a shared copy in a folder. With OneDrive
that folder moves between machines by itself. With git it is a clone of a PRIVATE repository
of your own (never the public code repository), and each round is:

    fetch  ->  reset the shared files to what GitHub has  ->  merge  ->  commit  ->  push

Resetting first is safe because nothing here is the only copy of anything: your side lives in
memory/ and config/ on this computer, and the merge decides what changes. If the push is
refused because the other computer pushed a moment earlier, device_sync simply runs the round
again on top of that.

Git does the signing in. On Windows, Git for Windows' credential manager asks once (a browser
window for GitHub) the first time you run `python jarvis_sync.py connect …` and remembers it.
The background loop never prompts: it runs with prompts switched off, and a missing sign-in
shows up as "could not reach the data repository" in the status.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

BRANCH = "main"
TIMEOUT = 60

DATA_README = """# Jarvis data (private)

Jarvis's memory and settings, kept in step between your computers by
`plugins/device_sync.py` in the Mark LVII code. Keep this repository **private**.

| File | What it is |
| --- | --- |
| `long_term.json` | what Jarvis knows about you (merged entry by entry) |
| `settings.json` | shared settings: names, voice, plugins on/off, plugin options |
| `secrets.enc` | API keys and tokens, encrypted with your sync passphrase |
| `files/` | places, protocols and other small memory files |
| `handoff_*.json` | each computer's last few turns, so the other can carry on |

Not here, on purpose: microphone and speaker choices, window scale, folders and paths, the
routines (they would run twice), the word-for-word conversation log and screen time.

Edit nothing here by hand while Jarvis is running; change things in Jarvis instead.
"""

DATA_GITIGNORE = "*.tmp\n.jarvis_write_test\n"


class GitError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("git") is not None


def _run(args: list[str], cwd: Path | None, interactive: bool = False,
         check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if not interactive:
        env["GIT_TERMINAL_PROMPT"] = "0"     # never hang the background loop on a password prompt
        env.setdefault("GCM_INTERACTIVE", "never")
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        # stderr is always captured, so a failure can say what git said; in interactive use
        # stdin stays the console, and git's browser sign-in works as usual.
        p = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, env=env,
                           stdout=None if interactive else subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, timeout=TIMEOUT, **kwargs)
    except FileNotFoundError:
        raise GitError("git is not installed (https://git-scm.com/download/win)")
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took longer than {TIMEOUT}s")
    if check and p.returncode != 0:
        text = ((p.stderr or "") + (p.stdout or "")).strip()
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        detail = " / ".join(lines[-3:]) if lines else f"exit code {p.returncode}"
        low = text.lower()
        if "not found" in low or "does not exist" in low or "access rights" in low:
            detail += (" -- check the repository exists at that address (create it empty and "
                       "private at https://github.com/new) and that you are signed in as its owner")
        elif "authentication" in low or "could not read username" in low or "403" in low:
            detail += " -- git is not signed in to GitHub; run the command again and sign in"
        raise GitError(f"git {args[0]} failed: {detail}")
    return p


class DataRepo:
    """A clone of the private data repository at `folder`."""

    def __init__(self, folder: Path, remote: str = ""):
        self.folder = Path(folder)
        self.remote = remote.strip()

    # ── setting up ────────────────────────────────────────────────────────────
    def is_repo(self) -> bool:
        return (self.folder / ".git").exists()

    def ensure(self, interactive: bool = False) -> None:
        """Clone the repository, or start one in the folder, so the folder is ready to use."""
        if self.is_repo():
            if self.remote and self.remote_url() != self.remote:
                if self.remote_url():
                    _run(["remote", "set-url", "origin", self.remote], self.folder)
                else:
                    _run(["remote", "add", "origin", self.remote], self.folder)
            return
        if not self.remote:
            raise GitError("no data repository address set")
        if self.folder.exists() and any(self.folder.iterdir()):
            # A folder that already holds files (say an old OneDrive sync folder copied over):
            # turn it into a clone in place rather than refuse.
            _run(["init", "-b", BRANCH], self.folder)
            _run(["remote", "add", "origin", self.remote], self.folder)
        else:
            self.folder.parent.mkdir(parents=True, exist_ok=True)
            _run(["clone", self.remote, str(self.folder)], None, interactive=interactive)
        self._identity()
        self._seed_files()

    def _identity(self) -> None:
        # Commits need a name. Use the one git already has, or a plain one local to this clone.
        for key, val in (("user.name", "Jarvis"), ("user.email", "jarvis@localhost")):
            if not _run(["config", key], self.folder, check=False).stdout.strip():
                _run(["config", key, val], self.folder)

    def _seed_files(self) -> None:
        for name, text in (("README.md", DATA_README), (".gitignore", DATA_GITIGNORE)):
            p = self.folder / name
            if not p.exists():
                p.write_text(text, encoding="utf-8")

    def remote_url(self) -> str:
        return _run(["remote", "get-url", "origin"], self.folder, check=False).stdout.strip()

    # ── one round ─────────────────────────────────────────────────────────────
    def fetch(self, interactive: bool = False) -> bool:
        """True when GitHub answered. False means offline or not signed in: try again later."""
        p = _run(["fetch", "--quiet", "origin"], self.folder, interactive=interactive, check=False)
        return p.returncode == 0

    def has_remote_branch(self) -> bool:
        return _run(["rev-parse", "--verify", "--quiet", f"origin/{BRANCH}"],
                    self.folder, check=False).returncode == 0

    def reset_to_remote(self) -> None:
        """Make the shared files exactly what GitHub has (no local commit is ever the only copy)."""
        if self.has_remote_branch():
            _run(["checkout", "--quiet", "-B", BRANCH, f"origin/{BRANCH}"], self.folder)
            _run(["reset", "--quiet", "--hard", f"origin/{BRANCH}"], self.folder)
        self._seed_files()

    def commit(self, message: str) -> bool:
        """Commit every change in the folder. False when there was nothing to commit."""
        _run(["add", "-A"], self.folder)
        if _run(["diff", "--cached", "--quiet"], self.folder, check=False).returncode == 0:
            return False
        _run(["commit", "--quiet", "-m", message], self.folder)
        return True

    def ahead(self) -> bool:
        """True when there are local commits GitHub does not have yet."""
        if not self.has_remote_branch():
            return _run(["rev-parse", "--verify", "--quiet", "HEAD"], self.folder,
                        check=False).returncode == 0
        p = _run(["rev-list", "--count", f"origin/{BRANCH}..HEAD"], self.folder, check=False)
        return p.returncode == 0 and p.stdout.strip() not in ("", "0")

    def push(self, interactive: bool = False) -> bool:
        """False when GitHub refused (usually: the other computer pushed first)."""
        p = _run(["push", "--quiet", "-u", "origin", f"HEAD:{BRANCH}"], self.folder,
                 interactive=interactive, check=False)
        return p.returncode == 0
