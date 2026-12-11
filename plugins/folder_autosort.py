"""
plugins/folder_autosort.py — Downloads that keep themselves tidy.

    "Keep my Downloads sorted"                    action=on   folder=downloads
    "Stop sorting Downloads"                      action=off
    "Where did my file go?" / "where's the invoice PDF?"   action=where query=invoice
    "Undo today's sorting"                        action=undo
    "Is auto-sort on?"                            action=status

system_tools "organise my Downloads" sorts a folder once, when you ask. This
keeps doing it: every minute, a NEW file that has landed in the folder (and has
been finished for two minutes, so a download in progress is never touched) is
moved into the same sub-folders — Images, Videos, Documents, Installers,
Archives, Code… Files that were already there when you turned it on are left
where they are.

Every move is written down, so "where did my file go?" finds it and "undo" puts
today's moves back. On by folder, per PC, in config/autosort.json; it starts
again by itself when JARVIS starts.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

from core import outcome

CHECK_EVERY_S = 60.0
_lock = threading.Lock()
_running: dict[str, threading.Event] = {}


def _file() -> Path:
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "autosort.json"


def load() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return {"folders": {}, "moves": []}


def save(data: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    data["moves"] = data.get("moves", [])[-500:]
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(f)


def new_moves(folder: Path, baseline: set[str]) -> list[tuple[Path, Path]]:
    """system_tools' plan for the folder, minus files that were there when auto-sort was turned on."""
    from plugins.system_tools import plan_organise
    return [(s, d) for s, d in plan_organise(folder) if s.name not in baseline]


def _sort_once(folder: Path) -> int:
    with _lock:
        data = load()
        cfg = data.get("folders", {}).get(str(folder))
    if not cfg:
        return 0
    moved = []
    for src, dst in new_moves(folder, set(cfg.get("baseline", []))):
        try:
            dst.parent.mkdir(exist_ok=True)
            shutil.move(str(src), str(dst))
            moved.append({"at": time.time(), "from": str(src), "to": str(dst)})
        except OSError:
            continue
    if moved:
        with _lock:
            data = load()
            data.setdefault("moves", []).extend(moved)
            save(data)
    return len(moved)


def _loop(folder: Path, stop: threading.Event) -> None:
    while not stop.wait(CHECK_EVERY_S):
        try:
            _sort_once(folder)
        except Exception as e:
            print(f"[autosort] {folder}: {e}")


def _start(folder: Path) -> None:
    key = str(folder)
    with _lock:
        if key in _running:
            return
        stop = threading.Event()
        _running[key] = stop
    threading.Thread(target=_loop, args=(folder, stop), name=f"autosort:{folder.name}", daemon=True).start()


def _stop(folder: Path) -> None:
    with _lock:
        ev = _running.pop(str(folder), None)
    if ev:
        ev.set()


def _folder(name: str) -> Path:
    from plugins.system_tools import _folder as resolve
    return resolve(name or "downloads")


PLUGIN = {
    "name": "folder_autosort",
    "description": (
        "Keeps a folder (Downloads by default) sorted automatically: on (new files are moved into Images, "
        "Documents, Installers… sub-folders a couple of minutes after they finish; existing files are left alone), "
        "off, status, where (find where a sorted file went: query = words of its name), undo (put today's moves "
        "back). For a one-off tidy-up use system_tools organise."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["on", "off", "status", "where", "undo"]},
            "folder": {"type": "STRING", "description": "downloads (default), desktop, documents, or a path"},
            "query": {"type": "STRING", "description": "For where: words of the file name"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Auto-sort Downloads as files arrive; find where a file went.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        folder = _folder(str(parameters.get("folder") or "downloads"))
        if action == "on":
            if not folder.is_dir():
                return outcome.failed("autosort_on", f"no folder {folder}")
            try:
                from plugins import file_finder
                why = file_finder.protected_reason(folder)
                if why:
                    return outcome.failed("autosort_on", why)
            except Exception:
                pass
            baseline = [f.name for f in folder.iterdir() if f.is_file()]
            with _lock:
                data = load()
                data.setdefault("folders", {})[str(folder)] = {"since": time.strftime("%Y-%m-%d %H:%M"),
                                                               "baseline": baseline}
                save(data)
            _start(folder)
            return outcome.done("autosort_on", folder=folder.name, left_alone=len(baseline),
                                note="new files are sorted about two minutes after they finish")
        if action == "off":
            _stop(folder)
            with _lock:
                data = load()
                was = data.get("folders", {}).pop(str(folder), None)
                save(data)
            return outcome.done("autosort_off", folder=folder.name, was_on=bool(was))
        data = load()
        if action == "status":
            on = list(data.get("folders", {}))
            today = [m for m in data.get("moves", []) if time.time() - m["at"] < 86400]
            return outcome.done("autosort_status", folders=", ".join(Path(f).name for f in on) or "none",
                                moved_last_24h=len(today))
        if action == "where":
            words = [w for w in str(parameters.get("query") or "").lower().split() if w]
            hits = [m for m in reversed(data.get("moves", []))
                    if all(w in Path(m["to"]).name.lower() for w in words)]
            if not hits:
                return outcome.failed("autosort_where", "auto-sort hasn't moved a file like that")
            m = hits[0]
            return outcome.done("autosort_where", file=Path(m["to"]).name, now_in=str(Path(m["to"]).parent),
                                moved=time.strftime("%a %H:%M", time.localtime(m["at"])))
        if action == "undo":
            cutoff = time.time() - 86400
            back, keep = 0, []
            for m in reversed(data.get("moves", [])):
                if m["at"] >= cutoff and Path(m["to"]).exists() and not Path(m["from"]).exists():
                    try:
                        shutil.move(m["to"], m["from"])
                        back += 1
                        # Stop it being sorted straight back: it is part of the folder's baseline now.
                        cfg = data.get("folders", {}).get(str(Path(m["from"]).parent))
                        if cfg is not None:
                            cfg.setdefault("baseline", []).append(Path(m["from"]).name)
                        continue
                    except OSError:
                        pass
                keep.append(m)
            with _lock:
                data["moves"] = list(reversed(keep))
                save(data)
            return outcome.done("autosort_undo", put_back=back)
        return outcome.failed("autosort", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"autosort_{action}", str(e)[:160])


def _resume() -> None:
    try:
        for f in load().get("folders", {}):
            if Path(f).is_dir():
                _start(Path(f))
    except Exception:
        pass


_resume()
