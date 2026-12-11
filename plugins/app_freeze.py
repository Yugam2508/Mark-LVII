"""
plugins/app_freeze.py — pause a whole program and carry on later, like pausing time.

    "Freeze the game, I've got a call"            action=freeze   app=eldenring
    "Pause the render for 20 minutes"             action=freeze   app=blender minutes=20
    "Unfreeze it" / "resume Blender"              action=unfreeze (app empty = everything frozen)
    "What's frozen?"                              action=list

Freezing suspends every process of that program: it stops using the CPU and
GPU instantly but keeps everything in memory, so a game that can't be paused,
a long render or a compile picks up exactly where it was. Its window won't
redraw while frozen — that's expected.

Safety: Windows' own processes, the desktop shell, audio and JARVIS itself are
never frozen. With minutes set it resumes by itself, and everything frozen is
resumed when JARVIS closes, so nothing is left stuck.
"""
from __future__ import annotations

import atexit
import os
import threading
import time

from core import outcome

_NEVER = {"explorer.exe", "dwm.exe", "audiodg.exe", "svchost.exe", "lsass.exe", "services.exe", "fontdrvhost.exe",
          "sihost.exe", "ctfmon.exe", "taskmgr.exe", "searchhost.exe", "startmenuexperiencehost.exe",
          "shellexperiencehost.exe", "runtimebroker.exe", "conhost.exe", "textinputhost.exe"}
_lock = threading.Lock()
_frozen: dict[str, dict] = {}            # label -> {"pids": [...], "at": t, "timer": Timer|None}


def blocked(name: str, pid: int) -> str:
    n = (name or "").lower()
    if n in _NEVER:
        return f"{name} is part of Windows"
    try:
        from plugins.system_insight import critical_reason
        why = critical_reason(name, pid)
        if why:
            return why
    except Exception:
        pass
    if pid in (os.getpid(), os.getppid()):
        return "that's JARVIS itself"
    return ""


def matching(app: str, procs: list[dict]) -> tuple[list[dict], list[str]]:
    """(processes to freeze, reasons some were refused). procs: [{'pid','name'}]."""
    a = (app or "").lower().replace(" ", "").removesuffix(".exe")
    ok, refused = [], []
    if len(a) < 2:
        return ok, refused
    for p in procs:
        n = (p["name"] or "").lower().removesuffix(".exe").replace(" ", "")
        if a == n or a in n:
            why = blocked(p["name"], p["pid"])
            (refused.append(why) if why else ok.append(p))
    return ok, sorted(set(refused))


def _resume(label: str) -> int:
    import psutil
    with _lock:
        entry = _frozen.pop(label, None)
    if not entry:
        return 0
    if entry.get("timer"):
        entry["timer"].cancel()
    n = 0
    for pid in entry["pids"]:
        try:
            psutil.Process(pid).resume()
            n += 1
        except Exception:
            pass
    return n


def _resume_all() -> None:
    for label in list(_frozen):
        _resume(label)


atexit.register(_resume_all)


PLUGIN = {
    "name": "app_freeze",
    "description": (
        "Freezes (suspends) a whole program on this PC so it stops using CPU/GPU but keeps its state — a game that "
        "can't be paused, a render, a compile — and unfreezes it later: freeze (app = program name, minutes = resume "
        "automatically after), unfreeze (app, or empty for everything), list. Windows' own processes and JARVIS are "
        "never frozen."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["freeze", "unfreeze", "list"]},
            "app": {"type": "STRING", "description": "The program, e.g. 'blender', 'eldenring', 'chrome'"},
            "minutes": {"type": "NUMBER", "description": "For freeze: resume by itself after this long"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Pause / resume a whole program (game, render).",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    app = str(parameters.get("app") or "").strip()
    try:
        if action == "list":
            with _lock:
                rows = [f"{k} ({len(v['pids'])} processes, {int((time.time() - v['at']) // 60)} min)"
                        for k, v in _frozen.items()]
            return outcome.done("frozen_list", frozen="; ".join(rows) or "nothing")
        if action == "unfreeze":
            with _lock:
                labels = [k for k in _frozen if not app or app.lower() in k.lower()]
            if not labels:
                return outcome.failed("unfreeze", "nothing like that is frozen")
            n = sum(_resume(k) for k in labels)
            return outcome.done("unfreeze", resumed=", ".join(labels), processes=n)
        if action != "freeze":
            return outcome.failed("app_freeze", f"unknown action {action}")
        if not app:
            return outcome.ask("app_freeze", "Which program should I freeze?")
        import psutil
        procs = [{"pid": p.info["pid"], "name": p.info.get("name") or ""}
                 for p in psutil.process_iter(["pid", "name"])]
        targets, refused = matching(app, procs)
        if not targets:
            return outcome.failed("freeze", "; ".join(refused) if refused else f"nothing running matches {app}")
        done = []
        for p in targets:
            try:
                psutil.Process(p["pid"]).suspend()
                done.append(p["pid"])
            except Exception:
                pass
        if not done:
            return outcome.failed("freeze", "Windows refused (it may need JARVIS to run as administrator)")
        label = app.lower()
        timer = None
        minutes = parameters.get("minutes")
        if minutes:
            timer = threading.Timer(float(minutes) * 60, _resume, args=(label,))
            timer.daemon = True
            timer.start()
        with _lock:
            old = _frozen.get(label, {"pids": []})
            _frozen[label] = {"pids": sorted(set(old["pids"]) | set(done)), "at": time.time(), "timer": timer}
        # psutil.suspend raises when Windows refuses, so a pid in `done` was suspended.
        return outcome.done("freeze", app=app, processes=len(done),
                            resumes_in=f"{minutes} min" if minutes else None,
                            refused="; ".join(refused) or None)
    except Exception as e:
        return outcome.failed(f"app_{action}", str(e)[:160])

