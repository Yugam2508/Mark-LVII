"""
plugins/updater.py — "Jarvis, update yourself." No more reinstalling.

    "Update yourself" / "Are there any updates?"     action=update / check

What an update does, in order:
    1. `git pull --ff-only` from your fork's main branch (the same thing the
       installer did, without the installer);
    2. if requirements.txt changed, installs the new packages into Jarvis's own
       Python environment;
    3. restarts Jarvis: a fresh copy is scheduled to start a few seconds later and
       this one closes the normal way (session summary saved, engines stopped).

It never overwrites your own changes: if files in the Jarvis folder were edited
by hand, git refuses and Jarvis says so. Your settings, keys and memory live in
files git does not track, so they are never touched.

Once a day it also checks quietly whether an update is waiting and mentions it
(⚙ → PLUGIN SETTINGS → UPDATES; it can also install automatically at start-up
or overnight). The window shows an UPDATE badge in the header when one is waiting.

A bad update can't strand you: core/update_guard.py watches the restart and puts
the previous version back if the new one won't start, and "roll back the update"
does the same by hand.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from core import addons, outcome, update_guard
from memory.config_manager import get_plugin_setting

NAMESPACE = "updater"
REPO = Path(__file__).resolve().parent.parent
BRANCH = "main"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_lock = threading.Lock()
_state = {"last_check": None, "behind": 0, "busy": False}


def _git(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    exe = shutil.which("git")
    if exe is None:
        raise RuntimeError("git is not installed (run install-windows.ps1 once more)")
    return subprocess.run([exe, "-C", str(REPO), *args], capture_output=True, text=True,
                          timeout=timeout, creationflags=_NO_WINDOW)


def _python_console() -> str:
    """python.exe next to the running pythonw.exe — pip wants a console interpreter."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def _preflight() -> None:
    """Only a normal install sitting on main updates itself. Device sync's
    jarvis-data branch, or any branch checked out by hand, is never touched."""
    if not (REPO / ".git").exists():
        raise RuntimeError("this copy of Jarvis was not installed with git")
    br = _git("symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    if br != BRANCH:
        raise RuntimeError(
            f"the Jarvis folder is on {('branch ' + br) if br else 'a detached commit'}, not "
            f"{BRANCH}, so it won't update itself. Run `git switch {BRANCH}` in the Jarvis "
            "folder first")
    for marker in ("MERGE_HEAD", "rebase-merge", "rebase-apply"):
        if (REPO / ".git" / marker).exists():
            raise RuntimeError("a git merge or rebase is half-finished in the Jarvis folder")


def _edition_at(ref: str) -> tuple[int, list]:
    """(MARK_NUMBER, CHANGELOG) as core/edition.py has them at a commit, read
    without running it. (0, []) when it can't be read."""
    src = _git("show", f"{ref}:core/edition.py").stdout
    mark, log = 0, []
    try:
        for node in ast.parse(src).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == "MARK_NUMBER":
                    mark = int(ast.literal_eval(node.value))
                elif node.targets[0].id == "CHANGELOG":
                    log = list(ast.literal_eval(node.value))
    except (SyntaxError, ValueError, TypeError):
        pass
    return mark, log


def _roman(n: int) -> str:
    from core.edition import roman
    return roman(n) if n else "?"


def whats_new() -> dict:
    """What an update would bring, after fetching main (and only main)."""
    _preflight()
    f = _git("fetch", "--quiet", "origin",
             f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}")
    if f.returncode != 0:
        raise RuntimeError("could not reach GitHub: " + (f.stderr.strip()[:120] or "fetch failed"))
    target = f"origin/{BRANCH}"
    behind = int((_git("rev-list", "--count", f"HEAD..{target}").stdout or "0").strip() or 0)
    ahead = int((_git("rev-list", "--count", f"{target}..HEAD").stdout or "0").strip() or 0)
    commits = [c for c in _git("log", "--no-merges", "--format=%s", f"HEAD..{target}",
                               "-n", "12").stdout.splitlines() if c.strip()]
    files = _git("diff", "--name-only", "HEAD", target).stdout.split() if behind else []
    have, _ = _edition_at("HEAD")
    new_mark, changelog = _edition_at(target)
    marks = []
    if new_mark > have:
        newer = {_roman(n) for n in range(have + 1, new_mark + 1)}
        marks = [e for e in changelog if e.get("version") in newer]
    _state.update(last_check=time.strftime("%H:%M"), behind=behind)
    return {"behind": behind, "ahead": ahead, "commits": commits, "files": len(files),
            "packages": "requirements.txt" in files, "mark_now": have, "mark_new": new_mark,
            "marks": marks, "target": _git("rev-parse", target).stdout.strip()}


def check() -> tuple[int, str]:
    """(commits behind, one-line summary of what's new)."""
    w = whats_new()
    return w["behind"], "; ".join(w["commits"][:5])


def summary_text(w: dict) -> str:
    """What's new, for a card: the new Marks' changelog first, else the changes."""
    from core.edition import entry_tag
    out = []
    if w["mark_new"] > w["mark_now"]:
        out.append(f"Mark {_roman(w['mark_now'])} → Mark {_roman(w['mark_new'])}")
    for e in w["marks"]:
        out.append(f"\n{entry_tag(e['version'])} — {e.get('date', '')}")
        out += [f"  • {i}" for i in e.get("items", [])[:8]]
    if w["commits"] and not w["marks"]:
        out.append("Changes:")
        out += [f"  • {c}" for c in w["commits"][:8]]
    out.append(f"\n{w['behind']} change{'s' if w['behind'] != 1 else ''}, {w['files']} file"
               f"{'s' if w['files'] != 1 else ''}"
               + (", new packages to install" if w["packages"] else "")
               + ". Jarvis restarts by itself and goes back if the new version won't start.")
    return "\n".join(out).strip()


def _broken_python(before: str) -> list[str]:
    """Changed .py files that don't even compile — checked before any restart."""
    bad = []
    for rel in _git("diff", "--name-only", "--diff-filter=AM", before, "HEAD").stdout.split():
        if rel.endswith(".py"):
            try:
                compile((REPO / rel).read_text(encoding="utf-8"), rel, "exec")
            except SyntaxError as e:
                bad.append(f"{rel} line {e.lineno}: {e.msg}")
            except (OSError, UnicodeDecodeError) as e:
                bad.append(f"{rel}: {e}")
    return bad


def _blocking_files(err: str) -> list[str]:
    """The paths git lists (tab-indented) under 'would be overwritten'."""
    return [ln.strip() for ln in err.splitlines() if ln.startswith(("\t", "        ")) and ln.strip()]


def _is_own_file(rel: str) -> bool:
    """A file Jarvis itself writes (settings, keys, state): anything in config/
    or memory/ except the icon, or anything .gitignore says is not code."""
    rel = rel.replace("\\", "/")
    if rel.startswith(("config/", "memory/")) and not rel.endswith((".ico", ".py")):
        return True
    return _git("check-ignore", "-q", "--no-index", rel).returncode == 0


def _pull_keeping_own_files(err: str) -> tuple[bool, str]:
    """git refused because files would be overwritten. When every one of them is
    Jarvis's own (ignored) data — which happens when an old version tracked a
    settings file by mistake — keep a copy, let git update, put the copy back.
    Anything else is a real hand edit and is left alone."""
    files = _blocking_files(err) or [
        ln[3:].strip() for ln in _git("status", "--porcelain").stdout.splitlines()
        if ln[:2].strip() in ("M", "D", "MM", "AM")]
    if not files or not all(_is_own_file(f) for f in files):
        return False, ", ".join(files[:6])
    saved: dict[str, bytes] = {}
    for f in files:
        try:
            saved[f] = (REPO / f).read_bytes()
        except OSError:
            pass
    backup = REPO.parent / f"jarvis-update-backup-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        backup.mkdir(parents=True, exist_ok=True)
        for f, data in saved.items():
            (backup / f.replace("/", "__")).write_bytes(data)
    except OSError:
        pass
    _git("checkout", "--", *files)
    for f in files:      # untracked files git would have to overwrite
        if (REPO / f).exists() and f in saved and \
                _git("ls-files", "--error-unmatch", f).returncode != 0:
            (REPO / f).unlink()
    pull = _git("pull", "--ff-only", "origin", BRANCH, timeout=300)
    for f, data in saved.items():
        (REPO / f).parent.mkdir(parents=True, exist_ok=True)
        (REPO / f).write_bytes(data)
    if pull.returncode != 0:
        return False, (pull.stderr or pull.stdout).strip()[:160]
    return True, ""


def update(restart: bool = True) -> tuple[bool, str]:
    """Pull, install new requirements, restart. (ok, message)."""
    with _lock:
        if _state["busy"]:
            return False, "An update is already running."
        _state["busy"] = True
    try:
        w = whats_new()
        behind, summary = w["behind"], "; ".join(w["commits"][:5])
        if behind == 0:
            return True, "Jarvis is already up to date (Mark " + _roman(w["mark_now"]) + ")."
        if w["ahead"]:
            return False, (f"This copy has {w['ahead']} commit(s) of its own that aren't on GitHub, "
                           "so it won't pull over them. Push or drop them first.")
        before = _git("rev-parse", "HEAD").stdout.strip()
        update_guard.begin(before)      # so a bad update can be taken back
        pull = _git("pull", "--ff-only", "origin", BRANCH, timeout=300)
        if pull.returncode != 0:
            err = (pull.stderr or pull.stdout)
            if "local changes" in err or "would be overwritten" in err:
                ok, which = _pull_keeping_own_files(err)
                if not ok:
                    update_guard.cancel()
                    return False, ("Files in the Jarvis folder were changed by hand, so the update "
                                   "stopped without touching them" + (f" ({which})" if which else "")
                                   + ". Ask for help to merge them.")
            else:
                update_guard.cancel()
                return False, "The update failed: " + err.strip()[:160]
        bad = _broken_python(before)
        if bad:
            update_guard.roll_back("a file in it was broken: " + bad[0])
            update_guard.take_notice()      # said here already
            return False, ("The new version has a broken file (" + bad[0] + "), so Jarvis stayed "
                           "on the version it had.")
        changed = _git("diff", "--name-only", before, "HEAD").stdout.split()
        if "requirements.txt" in changed:
            pip = subprocess.run([_python_console(), "-m", "pip", "install", "-q", "-r",
                                  str(REPO / "requirements.txt")], capture_output=True, text=True,
                                 timeout=900, cwd=str(REPO), creationflags=_NO_WINDOW)
            if pip.returncode != 0:
                update_guard.roll_back("its new packages would not install")
                update_guard.take_notice()      # said here already
                return False, ("The new code is in place but installing its packages failed: "
                               + (pip.stderr or pip.stdout).strip()[-200:]
                               + " So Jarvis went back to the version it was on.")
        msg = (f"Updated to Mark {_roman(w['mark_new'])}." if w["mark_new"] > w["mark_now"]
               else f"Updated ({behind} change{'s' if behind != 1 else ''}: {summary[:160]}).")
        if restart:
            threading.Thread(target=_restart, daemon=True).start()
            msg += " Restarting in a few seconds."
        return True, msg
    except Exception as e:
        return False, f"Update failed: {e}"
    finally:
        _state["busy"] = False


def _restart() -> None:
    """Start a fresh Jarvis a few seconds from now, then close this one.

    The fresh start goes through core/update_guard.py's watcher: if the new
    version crashes on start-up, the previous one is put back and started."""
    time.sleep(2.5)  # let the assistant finish its sentence
    try:
        from core import watchdog
        watchdog.expect_restart()        # not the user quitting: the hub watchdog may step in
    except Exception:
        pass
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200 | _NO_WINDOW   # DETACHED | NEW_PROCESS_GROUP | NO_WINDOW
    subprocess.Popen(update_guard.restart_command(), cwd=str(REPO), creationflags=flags,
                     start_new_session=(sys.platform != "win32"), close_fds=True)
    p = addons.player()
    if p is not None and hasattr(p, "request_quit"):
        p.request_quit()
    else:
        os._exit(0)


def roll_back(restart: bool = True) -> tuple[bool, str]:
    """Undo the last update and restart on the version from before it."""
    with _lock:
        if _state["busy"]:
            return False, "An update is running; try again when it has finished."
        _state["busy"] = True
    try:
        ok, msg = update_guard.roll_back("by request")
        if ok:
            update_guard.take_notice()        # the user asked; no need to tell them again
            _state["behind"] = 0
            if restart:
                threading.Thread(target=_restart, daemon=True).start()
                msg += " Restarting in a few seconds."
        return ok, msg
    except Exception as e:
        return False, f"Roll back failed: {e}"
    finally:
        _state["busy"] = False


def status() -> dict:
    """For the window's UPDATE badge and the command palette. Never touches the network."""
    return {"behind": _state["behind"], "busy": _state["busy"],
            "last_check": _state["last_check"], "can_roll_back": update_guard.can_roll_back()}


def check_async() -> None:
    def work():
        try:
            check()
        except Exception as e:
            print(f"[Updater] check skipped: {e}")
    threading.Thread(target=work, daemon=True, name="update-check").start()


def _interval_hours() -> float:
    try:
        return max(1.0, float(get_plugin_setting(NAMESPACE, "check_every", "6") or 6))
    except (TypeError, ValueError):
        return 6.0


def _rolled_back_commit() -> str:
    """The update that was rolled back last; offered again only when main moves on."""
    try:
        return str(update_guard._read().get("bad_commit") or "")
    except Exception:
        return ""


_OFFERED = REPO / "config" / "update_offered.json"


def _offer(w: dict) -> None:
    """A card with what's new and an UPDATE NOW button — once per new update,
    not every time it looks."""
    if w["target"] == _rolled_back_commit():
        return
    try:
        if json.loads(_OFFERED.read_text(encoding="utf-8")).get("target") == w["target"]:
            return
    except (OSError, ValueError):
        pass
    try:
        _OFFERED.parent.mkdir(parents=True, exist_ok=True)
        _OFFERED.write_text(json.dumps({"target": w["target"],
                                        "at": time.strftime("%Y-%m-%d %H:%M")}), encoding="utf-8")
    except OSError:
        pass
    text = summary_text(w)
    title = (f"Mark {_roman(w['mark_new'])} is ready" if w["mark_new"] > w["mark_now"]
             else "An update is ready")
    shown = addons.edit(title, [], [
        {"label": "UPDATE NOW", "primary": True, "busy": "Updating…", "close": True,
         "run": lambda _values: update(restart=True)},
    ], note=text + "\n\nOr later: say \"update yourself\", press the UPDATE badge, or Ctrl+K → Update.")
    if shown:
        addons.say("[SYSTEM] An update is ready and its card is on screen. In one short sentence, "
                   "tell the user they can press UPDATE NOW or say 'update yourself'.")
    else:
        addons.notify(title, text + '\nSay "update yourself" to install it.',
                      "[SYSTEM] An update for you is ready. In one short sentence, tell the user "
                      "and that they can say 'update yourself'.", phone=False)


def _daily() -> None:
    time.sleep(120)
    if get_plugin_setting(NAMESPACE, "auto_install", False):
        try:
            skip = whats_new()["target"] == _rolled_back_commit()
        except Exception:
            skip = False
        ok, msg = (False, "skipped") if skip else update(restart=True)
        if ok and "Updated" in msg:
            return
    last_check = 0.0
    while True:
        try:
            now = time.time()
            nightly = get_plugin_setting(NAMESPACE, "auto_nightly", False)
            hour = time.localtime().tm_hour
            if get_plugin_setting(NAMESPACE, "check_daily", True) and \
                    now - last_check > _interval_hours() * 3600:
                last_check = now
                w = whats_new()
                if w["behind"] and not nightly:
                    _offer(w)
            if nightly and hour == 3:
                w = whats_new()
                if w["behind"] and w["target"] != _rolled_back_commit():
                    ok, msg = update(restart=True)
                    print(f"[Updater] overnight: {msg}")
                    if ok and "Updated" in msg:
                        return
        except Exception as e:
            print(f"[Updater] check skipped: {e}")
        time.sleep(3600)


PLUGIN = {
    "name": "updater",
    "description": (
        "Updates the assistant itself to the newest Mark and restarts it, checks whether an "
        "update is available, or rolls the last update back. Use for 'update yourself', 'are "
        "there updates', 'get the latest version', and 'undo the update' / 'roll back the "
        "update' / 'go back to the previous version'. A bad update rolls itself back."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"action": {"type": "STRING", "enum": ["check", "update", "rollback"]}},
        "required": ["action"],
    },
    "behavior": "NON_BLOCKING",
    "scheduling": "WHEN_IDLE",
    "tier": "extra",
    "brief": "Update the assistant: check / update / rollback.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "UPDATES",
    "fields": [
        {"key": "check_daily", "label": "Tell me when an update is ready", "type": "toggle",
         "default": True},
        {"key": "check_every", "label": "Look for updates every (hours)", "type": "choice",
         "options": ["1", "3", "6", "12", "24"], "default": "6"},
        {"key": "auto_install", "label": "Install updates by itself when Jarvis starts",
         "type": "toggle", "default": False},
        {"key": "auto_nightly", "label": "Install updates by itself overnight (around 3 AM)",
         "type": "toggle", "default": False},
    ],
    "action": {"label": "UPDATE NOW", "run": lambda values: update(restart=True)},
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        if parameters.get("action") == "rollback":
            ok, msg = roll_back(restart=True)
            return (outcome.done("rollback", result=msg) if ok
                    else outcome.failed("rollback", msg))
        if parameters.get("action") == "update":
            if player is not None:
                try:
                    w = whats_new()
                    if w["behind"]:
                        player.show_content("Updating Jarvis", summary_text(w))
                except Exception:
                    pass
            ok, msg = update(restart=True)
            return (outcome.done("update", result=msg) if ok
                    else outcome.failed("update", msg))
        w = whats_new()
        if w["behind"] and player is not None:
            player.show_content("Update ready", summary_text(w))
        return outcome.done("update_check", updates_waiting=w["behind"],
                            new_mark=_roman(w["mark_new"]) if w["mark_new"] > w["mark_now"] else None,
                            whats_new=outcome.untrusted("git log", "; ".join(w["commits"][:6])[:400])
                            if w["commits"] else None,
                            new_packages=w["packages"] or None)
    except Exception as e:
        return outcome.failed("update", str(e)[:200])


threading.Thread(target=_daily, name="updater", daemon=True).start()
