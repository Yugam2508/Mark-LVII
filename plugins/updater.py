"""
plugins/updater.py — "Jarvis, update yourself." Updates that check themselves and undo themselves.

    "Are there any updates?" / "What's new?"        action=check     (shows what's waiting)
    "Update yourself"                               action=update
    "Undo the last update" / "Roll back"            action=rollback

What an update does, in order:
    1. checks the Jarvis folder is on the `main` branch and fetches only `main`
       (never the jarvis-data sync branch, never any other);
    2. shows what's new: the new Marks' changelog and the list of changes;
    3. `git pull --ff-only`; then compiles every changed Python file, and if one
       doesn't even compile, puts the old code straight back;
    4. if requirements.txt changed, installs the new packages; if that fails, puts
       the old code back too;
    5. restarts through core/update_guard.py, a small watchdog that starts the new
       Jarvis and waits for it to report healthy. If the new version closes or
       crashes while starting, the watchdog rolls the code back to the commit it
       was on, reinstalls the old packages if they changed, starts that version and
       the restored Jarvis tells you what went wrong.

It never overwrites your own changes: if files in the Jarvis folder were edited
by hand, git refuses and Jarvis says so. Settings, keys and memory live in files
git does not track, and everything the updater keeps (state, history, logs) is in
.git/jarvis-update/, which git never tracks and device sync never copies.

It checks for updates on its own every few hours (⚙ → PLUGIN SETTINGS → UPDATES)
and puts a card on screen with what's new and an UPDATE NOW button — once per
new update, not every time it looks.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from core import addons, outcome
from memory.config_manager import get_plugin_setting

NAMESPACE = "updater"
REPO = Path(__file__).resolve().parent.parent
BRANCH = "main"
STATE_DIR = REPO / ".git" / "jarvis-update"
HEALTHY_AFTER = 45          # seconds a freshly updated Jarvis must run before it counts as healthy
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_lock = threading.Lock()
_state = {"last_check": None, "behind": 0, "busy": False}


def _git(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    exe = shutil.which("git")
    if exe is None:
        raise RuntimeError("git is not installed (run install-windows.ps1 once more)")
    return subprocess.run([exe, "-C", str(REPO), *args], capture_output=True, text=True,
                          timeout=timeout, creationflags=_NO_WINDOW,
                          env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))


def _python_console() -> str:
    """python.exe next to the running pythonw.exe — pip wants a console interpreter."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


# ── Small files in .git/jarvis-update/ ───────────────────────────────────────

def _read_json(name: str, default):
    try:
        return json.loads((STATE_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(name: str, data) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_DIR / (name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_DIR / name)


def _head() -> str:
    return _git("rev-parse", "HEAD").stdout.strip()


def _short(sha: str) -> str:
    return (sha or "")[:7]


# ── Checking ─────────────────────────────────────────────────────────────────

def _preflight() -> None:
    """Refuse anything but a normal install sitting on main."""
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


def _fetch() -> None:
    f = _git("fetch", "--quiet", "origin",
             f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}", timeout=120)
    if f.returncode != 0:
        raise RuntimeError("could not reach GitHub: " + (f.stderr.strip()[:120] or "fetch failed"))


def _edition_at(ref: str) -> tuple[int, list]:
    """(MARK_NUMBER, CHANGELOG) as core/edition.py has them at a commit, read
    without running it. (0, []) when it can't be read."""
    src = _git("show", f"{ref}:core/edition.py").stdout
    mark, log = 0, []
    try:
        for node in ast.parse(src).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if name == "MARK_NUMBER":
                    mark = int(ast.literal_eval(node.value))
                elif name == "CHANGELOG":
                    log = list(ast.literal_eval(node.value))
    except (SyntaxError, ValueError, TypeError):
        pass
    return mark, log


def whats_new() -> dict:
    """What an update would bring, after a fresh fetch."""
    _preflight()
    _fetch()
    target = f"origin/{BRANCH}"
    behind = int((_git("rev-list", "--count", f"HEAD..{target}").stdout or "0").strip() or 0)
    ahead = int((_git("rev-list", "--count", f"{target}..HEAD").stdout or "0").strip() or 0)
    commits = [s for s in _git("log", "--no-merges", "--format=%s", f"HEAD..{target}",
                               "-n", "12").stdout.splitlines() if s.strip()]
    files = _git("diff", "--name-only", "HEAD", target).stdout.split() if behind else []
    have, _ = _edition_at("HEAD")
    new_mark, changelog = _edition_at(target)
    marks = []
    if new_mark > have:
        from core.edition import roman
        newer = {roman(n) for n in range(have + 1, new_mark + 1)}
        marks = [e for e in changelog if e.get("version") in newer]
    _state.update(last_check=time.strftime("%H:%M"), behind=behind)
    return {"behind": behind, "ahead": ahead, "commits": commits, "files": len(files),
            "packages": "requirements.txt" in files, "mark_now": have, "mark_new": new_mark,
            "marks": marks, "target": _git("rev-parse", target).stdout.strip()}


def check() -> tuple[int, str]:
    """(commits behind, one-line summary of what's new) — kept for older callers."""
    w = whats_new()
    return w["behind"], "; ".join(w["commits"][:5])


def _summary_text(w: dict) -> str:
    """The card's body: the new Marks' changelog first, then the raw changes."""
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
               + ". Jarvis restarts by itself and rolls back if the new version won't start.")
    return "\n".join(out).strip()


def _roman(n: int) -> str:
    from core.edition import roman
    return roman(n) if n else "?"


# ── Updating ─────────────────────────────────────────────────────────────────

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


def _changed_py_problems(before: str) -> list[str]:
    """Changed .py files that don't even compile — the cheap check before a restart."""
    bad = []
    for rel in _git("diff", "--name-only", "--diff-filter=AM", before, "HEAD").stdout.split():
        if not rel.endswith(".py"):
            continue
        try:
            src = (REPO / rel).read_text(encoding="utf-8")
            compile(src, rel, "exec")
        except SyntaxError as e:
            bad.append(f"{rel} line {e.lineno}: {e.msg}")
        except (OSError, UnicodeDecodeError) as e:
            bad.append(f"{rel}: {e}")
    return bad


def _pip_install() -> tuple[bool, str]:
    pip = subprocess.run([_python_console(), "-m", "pip", "install", "-q",
                          "--disable-pip-version-check", "-r", str(REPO / "requirements.txt")],
                         capture_output=True, text=True, timeout=900, cwd=str(REPO),
                         creationflags=_NO_WINDOW)
    return pip.returncode == 0, (pip.stderr or pip.stdout).strip()[-200:]


def _undo_pull(before: str, reinstall: bool) -> str:
    """Put the code back where it was. '' on success, else why not."""
    r = _git("reset", "--keep", before)
    if r.returncode != 0:
        return (r.stderr or r.stdout).strip()[:160]
    if reinstall:
        _pip_install()
    return ""


def _remember(before: str, after: str, kind: str) -> None:
    hist = _read_json("history.json", [])
    hist.append({"before": before, "after": after, "kind": kind,
                 "at": time.strftime("%Y-%m-%d %H:%M")})
    _write_json("history.json", hist[-20:])


def update(restart: bool = True) -> tuple[bool, str]:
    """Pull, check, install new requirements, restart under the guard. (ok, message)."""
    with _lock:
        if _state["busy"]:
            return False, "An update is already running."
        _state["busy"] = True
    try:
        w = whats_new()
        if w["behind"] == 0:
            return True, "Jarvis is already up to date (Mark " + _roman(w["mark_now"]) + ")."
        if w["ahead"]:
            return False, (f"This copy has {w['ahead']} commit(s) of its own that aren't on GitHub, "
                           "so it won't pull over them. Push or drop them first.")
        addons.log(f"SYS: Updating — {w['behind']} change(s)…")
        before = _head()
        pull = _git("pull", "--ff-only", "origin", BRANCH, timeout=300)
        if pull.returncode != 0:
            err = (pull.stderr or pull.stdout)
            if "local changes" in err or "would be overwritten" in err:
                ok, which = _pull_keeping_own_files(err)
                if not ok:
                    return False, ("Files in the Jarvis folder were changed by hand, so the update "
                                   "stopped without touching them" + (f" ({which})" if which else "")
                                   + ". Ask for help to merge them.")
            else:
                return False, "The update failed: " + err.strip()[:160]
        after = _head()
        if after == before:
            return False, "git said it updated, but the code did not change."

        bad = _changed_py_problems(before)
        if bad:
            undo = _undo_pull(before, False)
            return False, ("The new version has a broken file (" + bad[0] + "), so Jarvis stayed on "
                           "the version it had." + (f" Putting it back also failed: {undo}" if undo else ""))

        packages = w["packages"]
        if packages:
            addons.log("SYS: Installing the new packages…")
            ok, err = _pip_install()
            if not ok:
                undo = _undo_pull(before, True)
                return False, ("Installing the new version's packages failed (" + err + "), so Jarvis "
                               "stayed on the version it had." + (f" Putting it back also failed: {undo}"
                                                                  if undo else ""))

        _remember(before, after, "update")
        msg = (f"Updated to Mark {_roman(w['mark_new'])}." if w["mark_new"] > w["mark_now"]
               else f"Updated ({w['behind']} change{'s' if w['behind'] != 1 else ''}).")
        if restart:
            if _start_guard(before, after, packages):
                msg += " Restarting in a few seconds; if the new version won't start, it rolls back by itself."
            else:
                msg += " Restart Jarvis to use it."
        return True, msg
    except Exception as e:
        return False, f"Update failed: {e}"
    finally:
        _state["busy"] = False


def rollback(restart: bool = True) -> tuple[bool, str]:
    """Go back to the commit before the last update this computer installed."""
    with _lock:
        if _state["busy"]:
            return False, "An update is already running."
        _state["busy"] = True
    try:
        _preflight()
        hist = _read_json("history.json", [])
        head = _head()
        last = next((h for h in reversed(hist) if h.get("after") == head and h.get("kind") == "update"),
                    None)
        if last is None:
            return False, ("There's no update of this computer's to undo: the last one Jarvis "
                           "installed isn't the version running now.")
        before = last["before"]
        packages = "requirements.txt" in _git("diff", "--name-only", before, head).stdout.split()
        r = _git("reset", "--keep", before)
        if r.returncode != 0:
            return False, "Couldn't go back: " + (r.stderr or r.stdout).strip()[:160]
        if packages:
            _pip_install()
        _remember(head, before, "rollback")
        msg = f"Went back to the version before the last update ({_short(before)})."
        msg += (" It stays there until you say \"update yourself\"; automatic installs are paused "
                "until then.")
        _write_json("hold.json", {"skip": _git("rev-parse", f"origin/{BRANCH}").stdout.strip()})
        if restart and _start_guard(head, before, packages, rollback_ok=False):
            msg += " Restarting in a few seconds."
        return True, msg
    except Exception as e:
        return False, f"Rollback failed: {e}"
    finally:
        _state["busy"] = False


def _start_guard(before: str, after: str, packages: bool, rollback_ok: bool = True) -> bool:
    """Hand the restart to core/update_guard.py, then close this Jarvis. False when
    there is no window to close (the update stays installed for the next start)."""
    p = addons.player()
    if p is None or not hasattr(p, "request_quit"):
        return False
    _write_json("state.json", {
        "repo": str(REPO), "before": before, "after": after, "requirements_changed": packages,
        "python": sys.executable, "pip_python": _python_console(), "old_pid": os.getpid(),
        "no_rollback": not rollback_ok, "result": "pending",
        "started": time.strftime("%Y-%m-%d %H:%M:%S"), "announced": False})
    guard = Path(tempfile.gettempdir()) / "jarvis-update-guard.py"
    shutil.copyfile(REPO / "core" / "update_guard.py", guard)   # outside the folder it may reset
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200 | _NO_WINDOW   # DETACHED | NEW_PROCESS_GROUP | NO_WINDOW
    subprocess.Popen([sys.executable, "-I", str(guard), str(STATE_DIR / "state.json")],
                     cwd=str(STATE_DIR), creationflags=flags,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,   # it logs to guard.log
                     start_new_session=(sys.platform != "win32"), close_fds=True)

    def close():
        time.sleep(2.5)      # let the assistant finish its sentence
        p.request_quit()
    threading.Thread(target=close, name="updater-quit", daemon=True).start()
    return True


# ── After a restart ──────────────────────────────────────────────────────────

def _after_restart() -> None:
    """Report healthy to the guard, and say how the last update went."""
    st = _read_json("state.json", None)
    if not st:
        return
    if os.environ.get("JARVIS_UPDATE_GUARD") == "1" and st.get("result") == "starting" \
            and st.get("after") == _head():
        time.sleep(HEALTHY_AFTER)
        try:
            (STATE_DIR / "healthy").write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        except OSError as e:
            print(f"[Updater] could not report healthy: {e}")
        return
    if st.get("announced"):
        return
    result = st.get("result")
    if result in ("rolled_back", "rollback_failed", "failed"):
        time.sleep(20)       # let the voice session connect first
        reason = st.get("reason", "it would not start")
        tail = st.get("boot_tail", "")
        if result == "rolled_back":
            title = "Update rolled back"
            text = (f"The update to {_short(st.get('after'))} didn't start ({reason}), so Jarvis went "
                    f"back to the version it had. Automatic installs are paused for that update.")
            _write_json("hold.json", {"skip": st.get("after", "")})
        else:
            title = "Update problem"
            text = f"The new version didn't start ({reason}) and going back failed too: " \
                   f"{st.get('rollback_error', '')}"
        if tail:
            text += "\n\nLast lines it printed:\n" + tail[-900:]
        addons.notify(title, text, f"[SYSTEM] {title}. In one short sentence tell the user what "
                      "happened: " + outcome.untrusted("update log", text[:300]),
                      kind="warn", phone=False)
        _remember(st.get("after", ""), st.get("before", ""), "auto-rollback")
    elif result == "ok":
        addons.log(f"SYS: Update {_short(st.get('before'))} → {_short(st.get('after'))} started fine.")
    else:
        return
    st["announced"] = True
    _write_json("state.json", st)


# ── Background checks ────────────────────────────────────────────────────────

def _offer(w: dict) -> None:
    """A card with what's new and an UPDATE NOW button; once per new update."""
    seen = _read_json("offered.json", {})
    if seen.get("target") == w["target"]:
        return
    _write_json("offered.json", {"target": w["target"], "at": time.strftime("%Y-%m-%d %H:%M")})
    text = _summary_text(w)
    title = ("Mark " + _roman(w["mark_new"]) + " is ready") if w["mark_new"] > w["mark_now"] \
        else "An update is ready"
    shown = addons.edit(title, [], [
        {"label": "UPDATE NOW", "primary": True, "busy": "Updating…", "close": True,
         "run": lambda _values: update(restart=True)},
    ], note=text)
    if not shown:
        addons.notify(title, text + '\nSay "update yourself" to install it.',
                      "[SYSTEM] An update for you is ready. In one short sentence, tell the "
                      "user and that they can say 'update yourself'.", phone=False)
        return
    addons.say("[SYSTEM] An update is ready and its card is on screen. In one short sentence, "
               "tell the user they can press UPDATE NOW or say 'update yourself'.")


def _interval_hours() -> float:
    try:
        return max(1.0, float(get_plugin_setting(NAMESPACE, "check_every", "6") or 6))
    except (TypeError, ValueError):
        return 6.0


def _background() -> None:
    try:
        _after_restart()
    except Exception as e:
        print(f"[Updater] after-restart step skipped: {e}")
    time.sleep(120)
    first = True
    while True:
        try:
            on = get_plugin_setting(NAMESPACE, "check_daily", True)
            auto = get_plugin_setting(NAMESPACE, "auto_install", False)
            if on or (auto and first):
                w = whats_new()
                held = _read_json("hold.json", {}).get("skip")
                if w["behind"] and w["target"] != held:
                    if auto and first and not _state["busy"]:
                        ok, msg = update(restart=True)
                        if ok:
                            addons.log("SYS: " + msg)
                            return
                        addons.log("SYS: Automatic update skipped — " + msg)
                    elif on:
                        _offer(w)
        except Exception as e:
            print(f"[Updater] check skipped: {e}")
        first = False
        time.sleep(_interval_hours() * 3600)


# ── The tool ─────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "updater",
    "description": (
        "Updates the assistant itself to the newest Mark and restarts it, checks what an "
        "update would bring, or undoes the last update. Use for 'update yourself', 'are there "
        "updates', 'what's new in the update', 'get the latest version', 'undo the last "
        "update', 'roll back'. Updating restarts the assistant; a version that won't start is "
        "rolled back automatically."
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
    ],
    "action": {"label": "UPDATE NOW", "run": lambda values: update(restart=True)},
}


def _in_background(fn, player) -> None:
    def work():
        ok, msg = fn(restart=True)
        if not ok:
            addons.notify("Update", msg, "[SYSTEM] The update did not go through. Tell the user "
                          "briefly why: " + outcome.untrusted("updater", msg),
                          kind="warn", phone=False)
        elif player is not None:
            try:
                player.write_log("SYS: " + msg)
            except Exception:
                pass
    threading.Thread(target=work, name="updater-run", daemon=True).start()


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = parameters.get("action")
        if action in ("update", "rollback"):
            if _state["busy"]:
                return outcome.failed(action, "an update is already running")
            if action == "update":
                w = whats_new()
                if w["behind"] == 0:
                    return outcome.done("update_check", up_to_date=True,
                                        mark=_roman(w["mark_now"]))
                if player is not None:
                    player.show_content("Updating Jarvis", _summary_text(w))
            _in_background(update if action == "update" else rollback, player)
            return outcome.unverified(
                action, "started in the background: it downloads, checks the new code, then "
                        "restarts by itself. Tell the user it will be back in under a minute")
        w = whats_new()
        if w["behind"] and player is not None:
            player.show_content("Update ready", _summary_text(w))
        return outcome.done("update_check", updates_waiting=w["behind"],
                            new_mark=_roman(w["mark_new"]) if w["mark_new"] > w["mark_now"] else None,
                            whats_new=outcome.untrusted("git log", "; ".join(w["commits"][:6])[:400])
                            if w["commits"] else None,
                            new_packages=w["packages"] or None)
    except Exception as e:
        return outcome.failed(parameters.get("action") or "update", str(e)[:200])


threading.Thread(target=_background, name="updater", daemon=True).start()
