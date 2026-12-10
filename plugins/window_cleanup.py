"""
plugins/window_cleanup.py — clear the desk in one sentence.

    "Close everything except Chrome and VS Code"     action=close_except keep=["chrome", "vs code"]
    "Close all the browsers"                         action=close        apps=["browsers"]
    "Close every Explorer window"                    action=close        apps=["explorer"]
    "What would you close?"                          action=preview      (keep=... or apps=...)

Several apps at once can mean unsaved work, so the list of what will close
goes up on the HUD and nothing happens until you CONFIRM. Each window is then
asked to close the polite way (the same as its X button), so an app with
unsaved changes still gets to ask "save?". JARVIS itself, the taskbar and the
desktop are never touched. A few seconds later JARVIS reads back which windows
are still open (usually one waiting on a save question).
"""
from __future__ import annotations

import re
import time

from core import outcome

GROUPS = {
    "browsers": {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"},
    "browser": {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"},
    "chat": {"discord", "whatsapp", "telegram", "slack", "ms-teams", "teams"},
    "office": {"winword", "excel", "powerpnt", "onenote", "outlook"},
}
ALIASES = {"vs code": "code", "vscode": "code", "visual studio code": "code", "edge": "msedge", "word": "winword",
           "powerpoint": "powerpnt", "file explorer": "explorer", "files": "explorer", "teams": "ms-teams"}
_NEVER = {"explorer.exe:shell", "textinputhost", "searchhost", "startmenuexperiencehost", "shellexperiencehost",
          "applicationframehost", "systemsettings"}


def _exe_key(exe: str) -> str:
    base = re.split(r"[\\/]", exe or "")[-1].lower()
    return base[:-4] if base.endswith(".exe") else base


def expand(names: list[str]) -> set[str]:
    """Spoken app names -> exe keys ('vs code' -> 'code', 'browsers' -> {'chrome', 'msedge', …})."""
    out: set[str] = set()
    for n in names or []:
        k = (n or "").strip().lower()
        if not k:
            continue
        if k in GROUPS:
            out |= GROUPS[k]
        else:
            out.add(ALIASES.get(k, k.replace(" ", "")))
    return out


def plan(windows: list[dict], keep: set[str] | None = None, close: set[str] | None = None) -> list[dict]:
    """Which windows go. windows: [{'hwnd','exe','title'}]. Exactly one of keep / close is used."""
    out = []
    for w in windows:
        k = _exe_key(w["exe"])
        if k in _NEVER:
            continue
        hit = lambda names: any(n == k or (len(n) > 2 and n in k) for n in names)  # noqa: E731
        if keep is not None:
            if not hit(keep):
                out.append(w)
        elif close and hit(close):
            out.append(w)
    return out


def summary(windows: list[dict]) -> str:
    by: dict[str, int] = {}
    for w in windows:
        by[_exe_key(w["exe"])] = by.get(_exe_key(w["exe"]), 0) + 1
    return ", ".join(f"{k} ×{n}" if n > 1 else k for k, n in sorted(by.items()))


def _desk_windows() -> list[dict]:
    from plugins.window_layouts import _Desk
    d = _Desk()
    # Minimised windows count too: "close everything" means everything.
    out = []
    import psutil
    from core import screenview
    from plugins.windows_control import _IGNORE
    for h, title in d.w.list():
        if not title or _IGNORE.match(title.strip()):
            continue
        pid = d._pid(h)
        if screenview.is_own_pid(pid):
            continue
        try:
            exe = psutil.Process(pid).exe()
        except Exception:
            continue
        out.append({"hwnd": h, "exe": exe, "title": title})
    return out


def _close_and_report(targets: list[dict], player) -> str:
    from plugins.windows_control import win
    w = win()
    for t in targets:
        try:
            w.close(t["hwnd"])
        except Exception:
            pass
    time.sleep(3.0)
    still = {h for h, _ in w.list()}
    left = [t for t in targets if t["hwnd"] in still]
    if left and player:
        try:
            player.write_log("Still open (probably asking to save): " + ", ".join(t["title"][:40] for t in left))
        except Exception:
            pass
    closed = len(targets) - len(left)
    return f"Closed {closed} of {len(targets)} windows." + (
        f" Still open, probably asking to save: {summary(left)}." if left else "")


PLUGIN = {
    "name": "window_cleanup",
    "description": (
        "Closes many windows at once on this PC: close_except (keep = apps to leave open, e.g. ['chrome', 'vs "
        "code']; everything else closes), close (apps = what to close, e.g. ['browsers'], ['explorer'], "
        "['discord']), preview (says what would close). Groups: browsers, chat, office. A CONFIRM goes on the HUD "
        "first; never say windows are closed before the user confirms."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["close_except", "close", "preview"]},
            "keep": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Apps to keep open"},
            "apps": {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Apps or groups to close"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Close everything except…, or all browsers etc. (confirms first).",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    import sys
    action = str(parameters.get("action") or "preview")
    if not sys.platform.startswith("win"):
        return outcome.failed("window_cleanup", "window cleanup is built for Windows")
    try:
        keep_raw = parameters.get("keep")
        apps_raw = parameters.get("apps")
        if isinstance(keep_raw, str):
            keep_raw = [keep_raw]
        if isinstance(apps_raw, str):
            apps_raw = [apps_raw]
        if action == "close_except" or (action == "preview" and keep_raw):
            targets = plan(_desk_windows(), keep=expand(keep_raw or []))
        else:
            if not apps_raw:
                return outcome.ask("window_cleanup", "Which apps should I close?")
            targets = plan(_desk_windows(), close=expand(apps_raw))
        if not targets:
            return outcome.done("window_cleanup", closing="nothing matches; no windows to close")
        what = summary(targets)
        if action == "preview":
            return outcome.done("window_cleanup_preview", would_close=what, windows=len(targets))
        from core import confirm
        snapshot = list(targets)
        return confirm.request("window_cleanup", f"Close {len(targets)} windows",
                               f"{what}. Apps with unsaved work will still ask to save.",
                               lambda: _close_and_report(snapshot, player))
    except Exception as e:
        return outcome.failed("window_cleanup", str(e)[:160])

