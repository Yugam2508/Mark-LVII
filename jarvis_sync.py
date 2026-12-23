"""
jarvis_sync.py — connect this computer to your private Jarvis data repository.

Run it once on every computer, from the Mark LVII folder, with Jarvis closed:

    python jarvis_sync.py connect https://github.com/<you>/jarvis-data.git

On the first computer it pushes this Jarvis's memory, settings and (with a passphrase)
encrypted keys to the repository. On every other computer it pulls them in, so Jarvis opens
already set up. After that Jarvis keeps both in step by itself every minute while it runs.

    python jarvis_sync.py now       sync once, now
    python jarvis_sync.py status    show how this computer is set up
    python jarvis_sync.py off       stop syncing on this computer (nothing is deleted)
    python jarvis_sync.py backup    make an encrypted backup now and check that it opens
    python jarvis_sync.py backups   list the backups and open every one of them to check
    python jarvis_sync.py restore --day 2026-12-21
                                    put the memory back to how it was that day (it shows what would
                                    change and asks first); --everything also brings back settings,
                                    lists and the conversation log, for a new PC
    python jarvis_sync.py open-backup FILE FOLDER
                                    unpack one backup into readable files
    python jarvis_sync.py change-passphrase
                                    a new sync passphrase: run it on one computer, then again on
                                    each of the others, and type the same new one
    python jarvis_sync.py scrub-history
                                    after memory is encrypted, replace the data branch's
                                    history with one commit, so older plain-text copies of
                                    your memory stop being served by GitHub. The old history is
                                    kept on this computer first, encrypted and checked

The repository must be PRIVATE (connect checks with GitHub and refuses a public one). It can
be a repository of its own, or the code repository itself once that is private, in which case
the data goes to a separate `jarvis-data` branch that shares no history with the code:

    python jarvis_sync.py connect https://github.com/<you>/Mark-LVII.git
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

os.environ["JARVIS_SYNC_NO_THREAD"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    from core import private_env
    private_env.hop(__file__)

from core import gitsync  # noqa: E402
from memory import backups  # noqa: E402
from memory.config_manager import get_plugin_config, save_plugin_config  # noqa: E402
from plugins import device_sync  # noqa: E402

CODE_REPO_NAMES = ("mark-lvii",)
DATA_BRANCH = device_sync.JOIN_BRANCH


def _looks_public_code_repo(url: str) -> bool:
    tail = url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].lower()
    return tail in CODE_REPO_NAMES


def connect(url: str, folder: str | None, passphrase: str | None, branch: str | None = None,
            allow_public: bool = False) -> int:
    if not gitsync.available():
        print("git is not installed. Install it from https://git-scm.com/download/win and run again.")
        return 1
    code_repo = _looks_public_code_repo(url)
    if code_repo and not branch:
        branch = DATA_BRANCH          # never mix data into the code's own branches
    if branch in ("main", "master") and code_repo:
        print("Use a branch of its own for the data, e.g. --branch jarvis-data.")
        return 1
    public = gitsync.is_public_github(url)
    if public and allow_public:
        print("Note: the repository is PUBLIC. Your memory, settings, conversation handoffs and keys\n"
              "are encrypted with the sync passphrase, so make it a long one.")
    elif public:
        print("GitHub says that repository is PUBLIC. Your memory and keys would be readable by\n"
              "anyone. Make it private (GitHub > the repository > Settings > General > Danger\n"
              "Zone > Change visibility), then run this again. A fork can't be made private: use a\n"
              "private repository of its own, or add --allow-public to store it there encrypted.")
        return 1
    cfg = get_plugin_config(device_sync.NAMESPACE)
    typed = passphrase is None
    for tries_left in (2, 1, 0) if typed else (0,):
        code, again = _connect_once(url, folder, passphrase, branch, cfg, public)
        if not again or not tries_left:
            return code
        print("Try again.\n")
    return 1


def _connect_once(url, folder, passphrase, branch, cfg, public) -> tuple[int, bool]:
    """(exit code, is it worth asking for the passphrase again)."""
    if passphrase is None:
        have = " (Enter keeps the one already set)" if cfg.get("passphrase") else ""
        print("A sync passphrase lets your API keys and tokens travel too, encrypted.\n"
              "Use the SAME passphrase on every computer. Leave blank to keep keys local." + have)
        passphrase = getpass.getpass("Sync passphrase: ")
        if passphrase:
            again = getpass.getpass("Again: ")
            if again != passphrase:
                print("The two did not match; nothing changed.")
                return 1, True
        else:
            passphrase = str(cfg.get("passphrase") or "")
    if public and len(passphrase) < 12:
        print("The repository is public, so the passphrase is all that guards your data.\n"
              "Use at least 12 characters (a few random words works well).")
        return 1, True
    values = {"method": "git", "remote": url.strip(), "branch": branch or "main",
              "folder": folder or cfg.get("folder") or device_sync._default_folder("git"),
              "passphrase": passphrase}
    print(f"Data: {url} (branch {values['branch']}), local copy in {values['folder']}")
    print("Syncing (a browser window may open to sign in to GitHub the first time)…")
    ok, result = device_sync.turn_on(values)
    print(result)
    return (0 if ok else 1), device_sync.wrong_passphrase(result)


def status() -> int:
    cfg = get_plugin_config(device_sync.NAMESPACE)
    if not cfg.get("enabled"):
        print("Device sync is off on this computer.")
        return 0
    print(f"Through:    {device_sync._method()}")
    if device_sync._method() == "git":
        print(f"Repository: {device_sync._remote()} (branch {device_sync._branch()})")
    print(f"Folder:     {device_sync._folder()}")
    print(f"Keys:       {'shared, encrypted' if cfg.get('passphrase') else 'kept on this computer'}")
    print(f"Memory:     {'shared, encrypted' if cfg.get('passphrase') else 'shared in PLAIN TEXT'}")
    return 0


def _still_on_github(first: str, last: str) -> str:
    """What GitHub's own page on removing sensitive data says is left, and what helps."""
    repo = device_sync._remote().rstrip("/").removesuffix(".git")
    if "github.com" not in repo:
        return "The server may keep the old commits for a while for whoever knows their address."
    return f"""
NOT GONE YET: GitHub keeps the old commits, and anyone who has a commit's address can still open it.
The addresses are listed on {repo}/activity
Your Mark-LVII is also a fork, so the project it was forked from may show them too.
Only GitHub can clear them. Open a ticket at https://support.github.com/request and paste:

  Please remove cached views of, and garbage-collect, commits that are no longer on any branch of
  {repo}
  They hold personal data about me (private notes, not a password I could change). I have already
  rewritten the branch {device_sync._branch()}. The old commits run from {first}
  to {last}. Affected pull requests: 0.
  The repository is a fork, so please check the whole fork network.

Don't put any of the personal data itself in the ticket. GitHub decides whether it helps. What was
readable there may have been seen; the new passphrase protects everything saved from now on."""


def scrub_history(yes: bool = False) -> int:
    cfg = get_plugin_config(device_sync.NAMESPACE)
    if not cfg.get("enabled") or device_sync._method() != "git":
        print("Git sync is not set up on this computer.")
        return 1
    if not device_sync._seal_memory(device_sync._passphrase()):
        print("Set a sync passphrase first (python jarvis_sync.py connect ...): without one the\n"
              "scrubbed branch would hold your memory in plain text again.")
        return 1
    from core import single
    if single.running():                  # its own sync round could put the old history back
        print("Jarvis is running on this computer. Close it (tray icon, Quit), then run this again.")
        return 1
    result = device_sync.sync_once(interactive=True)      # make sure what's there now is sealed
    print(result)
    if not result.startswith("in sync"):
        return 1
    folder = device_sync._folder()
    for name in (device_sync.SHARED_NAME, device_sync.SETTINGS_NAME):
        if device_sync._read_json(folder / name) is not None:
            print(f"{name} in the data folder is still readable; not scrubbing.")
            return 1
    # The old commits may hold something that exists nowhere else, and GitHub's copy is about to go.
    repo = gitsync.DataRepo(folder, device_sync._remote(), device_sync._branch())
    try:
        with device_sync._lock:
            now = backups.make("before scrub-history", before=True)
            history, commits = backups.keep_history(repo)
            kept, first = repo.tip(), repo.first()
    except Exception as e:
        print(f"Not scrubbed: no backup could be made and checked first ({e}). Nothing changed.")
        return 1
    print(f"Kept here first, encrypted with your sync passphrase and opened again to check:\n"
          f"  {now}   (Jarvis as he is now)\n  {history}   (the old history, {commits} commits)")
    print(f"This replaces ALL history of branch {device_sync._branch()} on\n"
          f"{device_sync._remote()} with one commit of the current, encrypted files.\n"
          "Close Jarvis on your other computers first. It cannot be undone.")
    if not yes and input("Type yes to go ahead: ").strip().lower() != "yes":
        print("Nothing changed.")
        return 1
    try:
        with device_sync._lock:
            if repo.tip() != kept:
                print("Another computer has just saved something. Close Jarvis there too, then run this again.")
                return 1
            repo.squash_history("Jarvis data (history scrubbed; memory encrypted)", interactive=True)
    except gitsync.GitError as e:
        print(f"Not scrubbed: {e}")
        return 1
    left = repo.remote_commits()
    if left != 1:
        print(f"Not finished: GitHub now has {left if left else 'an unknown number of'} commits on that branch "
              "instead of 1.\nClose Jarvis on every computer, check the connection, and run this again.")
        return 1
    print("Done: the branch holds one commit, and nobody who downloads it gets the old ones.\n" + _still_on_github(first, kept))
    return 0


def _running() -> bool:
    from core import single
    if single.running():                  # it keeps writing its own memory
        print("Jarvis is running on this computer. Close it (tray icon, Quit), or just ask Jarvis to do this.")
        return True
    return False


def _phrases(path=None) -> list[str]:
    """The passphrases this computer knows; asks for one when they don't open `path` (a new PC)."""
    known = backups._passphrases()
    if path is None or path.suffix != ".enc":
        return known
    try:
        backups.read(path, known)
        return known
    except backups.CannotOpen:
        typed = getpass.getpass("Sync passphrase of the computer that made the backup: ")
        return [typed, *known] if typed else known


def change_passphrase() -> int:
    if _running():
        return 1
    print("Type the NEW sync passphrase: at least 12 characters, a few random words works well.\n"
          "If you already changed it on another computer, type that same one.")
    new = getpass.getpass("New sync passphrase: ")
    if new != getpass.getpass("Again: "):
        print("The two did not match; nothing changed.")
        return 1
    ok, result = device_sync.change_passphrase(new)
    print(result)
    if ok:
        print("\nWrite it down somewhere safe: without it, a dead computer's backups can't be opened.\n"
              "Next:\n"
              "  1. On each other computer: Ctrl+K, Bring Jarvis over, and type the new one.\n"
              "  2. On the phone: PROTOCOLS, Phone brain, type it where it says sync passphrase, and save.\n"
              "  3. Here: python jarvis_sync.py scrub-history. Older commits on GitHub still open with the old one.")
    return 0 if ok else 1


def list_backups() -> int:
    found = backups.backups()
    print(f"{len(found)} backup(s) in {backups.folder()}")
    if not found:
        return 1
    bad = backups.check()["bad"]
    for p in found:
        print(f"  {backups.made(p):%a %d %b %Y %H:%M}  {'DOES NOT OPEN: ' + bad[p.name] if p.name in bad else 'opens'}  {p.name}")
    return 1 if bad else 0


def restore(day: str, only_missing: bool, everything: bool, yes: bool) -> int:
    if _running():
        return 1
    try:
        found = backups.backups()
        path, data = backups.pick(day, _phrases(found[-1] if found else None))
    except LookupError as e:
        print(f"Nothing restored: {e}")
        return 1
    plan = backups.plan(json.loads(data[backups.MEMORY_ARC]), only_missing)
    print(f"Backup of {backups.made(path):%A %d %B %Y, %H:%M}")
    print(backups.describe(plan, most=40) or "The memory already matches it.")
    if everything:
        print("Settings, lists and the conversation log are put back too.")
    elif not backups.size(plan):
        return 0
    if not yes and input("Type yes to go ahead: ").strip().lower() != "yes":
        print("Nothing changed.")
        return 1
    try:
        print(f"How it is now is kept in {backups.make('before going back', before=True)}")
    except Exception as e:
        print(f"Nothing restored: how it is now could not be backed up first ({e}).")
        return 1
    n = backups.apply(plan)
    if everything:
        backups.restore_files(data, backups.mine([path]) == [path])
    print(f"Done: {n} facts." + (" Start Jarvis to use it." if everything else ""))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Keep Jarvis the same on every computer.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("connect", help="connect this computer to your private data repository")
    c.add_argument("url", help="e.g. https://github.com/<you>/jarvis-data.git")
    c.add_argument("--folder", help="where the local copy lives (default ~/JARVIS Data)")
    c.add_argument("--branch", help="branch for the data (default: main, or jarvis-data when the "
                                    "address is the code repository)")
    c.add_argument("--allow-public", action="store_true",
                   help="sync even though the repository is public (needs a passphrase)")
    c.add_argument("--passphrase", help="sync passphrase (asked for when left out)")
    sub.add_parser("now", help="sync once, now")
    sub.add_parser("status", help="show the setup on this computer")
    sub.add_parser("off", help="stop syncing on this computer")
    sub.add_parser("backup", help="make a backup now and check that it opens")
    sub.add_parser("backups", help="list the backups and check that each one opens")
    r = sub.add_parser("restore", help="put the memory back to how it was on a day")
    r.add_argument("--day", default="", help="2026-12-21, '2026-12-21 09:00', monday, yesterday, before (default: the newest)")
    r.add_argument("--only-missing", action="store_true", help="only bring back what is gone")
    r.add_argument("--everything", action="store_true", help="settings, lists and the conversation log too")
    r.add_argument("--yes", action="store_true", help="don't ask")
    o = sub.add_parser("open-backup", help="unpack one backup into readable files")
    o.add_argument("file")
    o.add_argument("folder")
    sub.add_parser("change-passphrase", help="use a new sync passphrase (run it on each computer)")
    sc = sub.add_parser("scrub-history", help="squash the data branch to one encrypted commit")
    sc.add_argument("--yes", action="store_true", help="don't ask")
    a = ap.parse_args(argv)
    if a.cmd == "connect":
        return connect(a.url, a.folder, a.passphrase, a.branch, a.allow_public)
    if a.cmd == "now":
        r = device_sync.sync_once(interactive=True)
        print(r)
        return 0 if r.startswith("in sync") else 1
    if a.cmd == "off":
        save_plugin_config(device_sync.NAMESPACE, {"enabled": False})
        print("Device sync is off on this computer. Your data repository is untouched.")
        return 0
    if a.cmd == "backup":
        try:
            print(f"Saved and checked: {backups.make('asked for')}")
            return 0
        except Exception as e:
            print(f"No backup was made: {e}")
            return 1
    if a.cmd == "change-passphrase":
        return change_passphrase()
    if a.cmd == "backups":
        return list_backups()
    if a.cmd == "restore":
        return restore(a.day, a.only_missing, a.everything, a.yes)
    if a.cmd == "open-backup":
        try:
            n = backups.unpack(Path(a.file), Path(a.folder), _phrases(Path(a.file)))
        except Exception as e:
            print(f"Not opened: {e}")
            return 1
        print(f"Opened into {a.folder} ({n} {'commits' if 'history' in Path(a.file).name else 'files'}). They are readable by anyone "
              "who uses this computer: delete the folder when you're done.")
        return 0
    if a.cmd == "scrub-history":
        return scrub_history(a.yes)
    return status()


if __name__ == "__main__":
    sys.exit(main())
