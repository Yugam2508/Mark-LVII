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
import tempfile
from pathlib import Path

BRANCH = "main"
TIMEOUT = 60
SIGN_IN_TIMEOUT = 300        # a first push waits while you sign in to GitHub in the browser

DATA_README = """# Jarvis data

Jarvis's memory and settings, kept in step between your computers by
`plugins/device_sync.py` in the Mark LVII code. With a sync passphrase everything here is encrypted; without one, keep
this repository **private**.

| File | What it is |
| --- | --- |
| `long_term.enc` | what Jarvis knows about you, encrypted with your sync passphrase |
| `long_term.json` | the same, in plain text, only when no passphrase is set |
| `secrets.enc` | settings, API keys and tokens, encrypted with your sync passphrase |
| `settings.json` | the settings in plain text, only when no passphrase is set |
| `files/` | places, protocols and other small memory files (`.enc` with a passphrase) |
| `repaired.json` | a random number, changed when a damaged file here was mended from one of the computers |
| `handoff_*.json` | each computer's last few turns, so the other can carry on (encrypted with a passphrase) |

This can be its own repository, or a `jarvis-data` branch of a private code repository.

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
         check: bool = True, want_output: bool = False) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}      # see DataRepo._identity
    if not interactive:
        env["GIT_TERMINAL_PROMPT"] = "0"     # never hang the background loop on a password prompt
        env.setdefault("GCM_INTERACTIVE", "never")
    limit = SIGN_IN_TIMEOUT if interactive else TIMEOUT
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        # stderr is always captured, so a failure can say what git said; in interactive use
        # stdin stays the console, and git's browser sign-in works as usual.
        p = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None, env=env,
                           stdout=None if interactive and not want_output else subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, timeout=limit, **kwargs)
    except FileNotFoundError:
        raise GitError("git is not installed (https://git-scm.com/download/win)")
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} took longer than {limit}s")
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
    """A local copy of ONE branch of the data repository at `folder`.

    The branch can be `main` of a repository of its own, or a branch of any private
    repository, the code repository included (`jarvis-data`, say). Only that branch is ever
    fetched, and it starts with no parent, so data history never mixes with code history and
    the folder never holds a copy of the code."""

    def __init__(self, folder: Path, remote: str = "", branch: str = BRANCH):
        self.folder = Path(folder)
        self.remote = remote.strip()
        self.branch = (branch or BRANCH).strip()
        self._remote_has_branch = False

    # ── setting up ────────────────────────────────────────────────────────────
    def is_repo(self) -> bool:
        return (self.folder / ".git").exists()

    def ensure(self, interactive: bool = False) -> None:
        """Make the folder a git copy that tracks only the data branch."""
        if not self.is_repo():
            if not self.remote:
                raise GitError("no data repository address set")
            self.folder.mkdir(parents=True, exist_ok=True)
            _run(["init", "--quiet"], self.folder)
            _run(["symbolic-ref", "HEAD", f"refs/heads/{self.branch}"], self.folder)
        url = self.remote_url()
        if self.remote and url != self.remote:
            _run(["remote", "set-url" if url else "add", "origin", self.remote], self.folder)
        _run(["config", "remote.origin.fetch",
              f"+refs/heads/{self.branch}:refs/remotes/origin/{self.branch}"], self.folder)
        self._identity()
        self._seed_files()

    def _identity(self) -> None:
        # Commits carry a name and an email address, and this history can be public: always this
        # plain one, never the owner's own from the global git settings.
        for key, val in (("user.name", "Jarvis"), ("user.email", "jarvis@localhost")):
            _run(["config", "--local", key, val], self.folder)

    def _seed_files(self) -> None:
        for name, text in (("README.md", DATA_README), (".gitignore", DATA_GITIGNORE)):
            p = self.folder / name
            if not p.exists() or p.read_text(encoding="utf-8", errors="replace") != text:
                p.write_text(text, encoding="utf-8")

    def remote_url(self) -> str:
        return _run(["remote", "get-url", "origin"], self.folder, check=False).stdout.strip()

    # ── one round ─────────────────────────────────────────────────────────────
    def check(self, interactive: bool = False) -> None:
        """Raise GitError with git's own words when the repository cannot be reached."""
        _run(["ls-remote", "--heads", "origin", self.branch], self.folder, interactive=interactive)

    def fetch(self, interactive: bool = False) -> bool:
        """True when GitHub answered. False means offline or not signed in: try again later."""
        p = _run(["ls-remote", "--heads", "origin", self.branch], self.folder,
                 interactive=interactive, check=False, want_output=True)
        if p.returncode != 0:
            return False
        self._remote_has_branch = bool((p.stdout or "").strip())
        if not self._remote_has_branch:
            return True                       # first computer: nothing there yet
        return _run(["fetch", "--quiet", "origin"], self.folder, interactive=interactive,
                    check=False).returncode == 0

    def has_remote_branch(self) -> bool:
        return _run(["rev-parse", "--verify", "--quiet", f"origin/{self.branch}"],
                    self.folder, check=False).returncode == 0

    def reset_to_remote(self) -> None:
        """Make the shared files exactly what GitHub has (no local commit is ever the only copy)."""
        if self.has_remote_branch():
            _run(["checkout", "--quiet", "-f", "-B", self.branch, f"origin/{self.branch}"], self.folder)
            _run(["reset", "--quiet", "--hard", f"origin/{self.branch}"], self.folder)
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
        p = _run(["rev-list", "--count", f"origin/{self.branch}..HEAD"], self.folder, check=False)
        return p.returncode == 0 and p.stdout.strip() not in ("", "0")

    def push(self, interactive: bool = False) -> bool:
        """False when the other computer pushed first. GitError when GitHub won't take it from
        this computer at all, which trying again can't change."""
        p = _run(["push", "--quiet", "-u", "origin", f"HEAD:refs/heads/{self.branch}"],
                 self.folder, interactive=interactive, check=False)
        low = (p.stderr or "").lower()
        if p.returncode != 0 and any(w in low for w in (
                "authentication", "could not read username", "error: 403", "permission to", "permission denied")):
            raise GitError("GitHub needs you to sign in on this computer before it can save anything. " + (
                "In PowerShell, in the Jarvis folder, run: python jarvis_sync.py now" if sys.platform == "win32" else
                "Run: gh auth login, then: gh auth setup-git"))
        return p.returncode == 0


    def squash_history(self, message: str, interactive: bool = False) -> None:
        """Replace the whole history of the data branch on GitHub with ONE commit of what is
        in the folder now. Used by `jarvis_sync.py scrub-history` after memory is encrypted,
        so the plain-text copies in older commits stop being served. Refuses (GitError) if the
        other computer pushed in the meantime."""
        lease = ""
        if self.has_remote_branch():
            lease = _run(["rev-parse", f"origin/{self.branch}"], self.folder,
                         want_output=True).stdout.strip()
        tmp = "jarvis-scrub-tmp"
        _run(["checkout", "--quiet", "--orphan", tmp], self.folder)
        _run(["add", "-A"], self.folder)
        _run(["commit", "--quiet", "-m", message], self.folder)
        _run(["branch", "-D", self.branch], self.folder, check=False)
        _run(["branch", "-m", self.branch], self.folder)
        _run(["push", "--quiet", f"--force-with-lease=refs/heads/{self.branch}:{lease}",
              "origin", f"HEAD:refs/heads/{self.branch}"], self.folder, interactive=interactive)
        _run(["fetch", "--quiet", "origin"], self.folder, interactive=interactive, check=False)

    def tip(self) -> str:
        """The newest commit on the remote, asked now."""
        out = _run(["ls-remote", "--heads", "origin", self.branch], self.folder, want_output=True).stdout.split()
        return out[0] if out else ""

    def first(self) -> str:
        """The oldest commit of the data branch, as last fetched."""
        return (_run(["rev-list", "--reverse", f"origin/{self.branch}"], self.folder).stdout.split() or [""])[0]

    def bundle(self) -> tuple[bytes, str, int]:
        """The whole history of the data branch as one file: (bytes, newest commit, how many commits)."""
        ref = f"origin/{self.branch}"
        _run(["fetch", "--quiet", "origin"], self.folder)
        if _run(["rev-parse", "--is-shallow-repository"], self.folder).stdout.strip() == "true":
            raise GitError("this copy doesn't have the whole history")
        with tempfile.TemporaryDirectory() as d:
            _run(["bundle", "create", "--quiet", str(Path(d) / "b"), f"refs/remotes/{ref}"], self.folder)
            data = (Path(d) / "b").read_bytes()
        return data, _run(["rev-parse", ref], self.folder).stdout.strip(), \
            int(_run(["rev-list", "--count", ref], self.folder).stdout.strip())

    @staticmethod
    def unbundle(data: bytes, folder: Path) -> tuple[str, int]:
        """Unpack bundle() into a new repository at `folder`, every object checked: (newest commit, commits)."""
        folder.mkdir(parents=True, exist_ok=True)
        _run(["init", "--quiet"], folder)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b").write_bytes(data)
            b = str(Path(d) / "b")
            ref = _run(["bundle", "list-heads", b], folder).stdout.split()[1]
            _run(["fetch", "--quiet", b, f"+{ref}:refs/heads/history"], folder)
        _run(["fsck", "--full", "--no-dangling"], folder)
        _run(["checkout", "--quiet", "history"], folder)
        return _run(["rev-parse", "history"], folder).stdout.strip(), \
            int(_run(["rev-list", "--count", "history"], folder).stdout.strip())

    def readable_history(self, names=("long_term.json", "settings.json")) -> bool:
        """Does the history of the data branch, as last fetched, still hold a plain-text copy of one
        of these? With a passphrase set they are stubs now, but older commits keep the real ones."""
        import json
        for name in names:
            p = _run(["log", "--reverse", "--format=%H", f"origin/{self.branch}", "--", name],
                     self.folder, check=False)
            first = (p.stdout or "").split()[:1]
            if not first:
                continue
            old = _run(["show", f"{first[0]}:{name}"], self.folder, check=False)
            try:
                data = json.loads(old.stdout or "")
            except ValueError:
                continue
            if isinstance(data, dict) and data:
                return True
        return False

    def remote_commits(self) -> int:
        """How many commits the data branch has on the remote, asked now. 0 when it can't tell."""
        try:
            _run(["fetch", "--quiet", "origin"], self.folder)
            return int(_run(["rev-list", "--count", f"origin/{self.branch}"], self.folder,
                            want_output=True).stdout.strip())
        except (GitError, ValueError):
            return 0


def is_public_github(url: str) -> bool | None:
    """True when GitHub says anyone can see this repository, None when it can't tell."""
    import re
    m = re.match(r"(?:https://|git@)github\.com[/:]([^/]+)/([^/]+?)(?:\.git)?/?$", url.strip())
    if not m:
        return None
    try:
        import requests
        r = requests.get(f"https://api.github.com/repos/{m.group(1)}/{m.group(2)}", timeout=10)
    except Exception:
        return None
    if r.status_code == 200:
        return not bool(r.json().get("private"))
    if r.status_code == 404:
        return False                          # private (or missing): not visible to the world
    return None
