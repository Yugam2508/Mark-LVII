"""
plugins/job_watch.py — "tell me when it's done": a long job on this PC, watched for you.

    "Tell me when the training script finishes"     kind=process target="train.py"
    "Let me know when Blender's done rendering"     kind=process target=blender
    "Tell me when my downloads finish"              kind=downloads
    "Tell me when results.csv shows up"             kind=file    target="results.csv"
    "Tell me when the GPU's free"                   kind=gpu_idle
    "What are you watching?" / "stop watching"      action=list / cancel

process: every program whose name OR command line contains the words (so
"train.py" finds `python train.py --epochs 50`); done when all of them have
exited. file: a path, or a bare name looked for in Downloads, Desktop and
Documents; done when it exists and has stopped growing for 10 s. downloads:
done when the Downloads folder has no unfinished .crdownload / .part / .tmp /
.partial file and nothing in it has grown for 30 s. gpu_idle: done when the
NVIDIA GPU stays under 10% for a minute.

When it happens JARVIS says so (or, if you're busy or away, puts a card up
and sends it to your phone — core/addons.notify). Watches are checked every
5 seconds, give up after 24 hours, and end if JARVIS closes.
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from core import outcome

POLL_S = 5.0
MAX_HOURS = 24
_PARTIAL = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")

_lock = threading.Lock()
_watches: dict[int, dict] = {}
_next_id = [1]


# ── what "finished" means, one small testable function each ───────────────────

def find_processes(query: str, procs: list[dict], own_pid: int) -> list[dict]:
    """procs: [{'pid','name','cmdline'}]. Name or command line contains the query (case-insensitive)."""
    q = (query or "").lower().strip()
    if not q:
        return []
    words = [w for w in re.split(r"\s+", q) if w]
    out = []
    for p in procs:
        if p["pid"] == own_pid:
            continue
        hay = f"{p.get('name') or ''} {p.get('cmdline') or ''}".lower()
        if all(w in hay for w in words):
            out.append(p)
    return out


class Settled:
    """True once a measured size (bytes, count…) has stayed the same for `quiet_s` seconds."""

    def __init__(self, quiet_s: float):
        self.quiet_s, self.last, self.since = quiet_s, None, None

    def feed(self, t: float, value) -> bool:
        if value != self.last:
            self.last, self.since = value, t
            return False
        return self.since is not None and t - self.since >= self.quiet_s


def downloads_state(folder: Path) -> tuple[int, int]:
    """(unfinished files, total bytes) in a folder, top level only."""
    unfinished, total = 0, 0
    try:
        for e in os.scandir(folder):
            if not e.is_file():
                continue
            if e.name.lower().endswith(_PARTIAL):
                unfinished += 1
            try:
                total += e.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return unfinished, total


def resolve_file(target: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(target.strip().strip('"'))))
    if p.is_absolute():
        return p
    home = Path.home()
    for base in (home / "Downloads", home / "Desktop", home / "Documents", Path.cwd()):
        if (base / p).exists():
            return base / p
    return home / "Downloads" / p


def _snapshot() -> list[dict]:
    import psutil
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            out.append({"pid": p.info["pid"], "name": p.info.get("name") or "",
                        "cmdline": " ".join(p.info.get("cmdline") or [])})
        except Exception:
            continue
    return out


def _gpu_util() -> int | None:
    try:
        from plugins import system_insight
        u = system_insight._gpu_totals().get("util")
        return None if u is None else int(u)
    except Exception:
        return None


def _alive(psutil, pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except Exception:
        return False


def _human(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}h {s % 3600 // 60}m" if s >= 3600 else f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


# ── the watcher thread ────────────────────────────────────────────────────────

def _finished(w: dict, title: str, text: str) -> None:
    with _lock:
        _watches.pop(w["id"], None)
    if w["stop"].is_set():
        return
    try:
        from core import addons
        addons.notify(title, text, "Tell the user, in one short sentence in their language: "
                      + outcome.untrusted("job", f"{title}. {text}"), kind="success")
    except Exception:
        pass
    player = w.get("player")
    if player:
        try:
            player.write_log(f"JOB WATCH: {title}. {text}")
        except Exception:
            pass


def _loop(w: dict) -> None:
    started = time.time()
    deadline = started + MAX_HOURS * 3600
    kind = w["kind"]
    settled = Settled({"file": 10, "downloads": 30, "gpu_idle": 60}.get(kind, 0))
    try:
        while not w["stop"].wait(POLL_S):
            now = time.time()
            if now > deadline:
                _finished(w, f"Stopped watching {w['label']}", "it was still going after 24 hours")
                return
            if kind == "process":
                import psutil
                alive = [p for p in w["pids"] if _alive(psutil, p)]
                if not alive:
                    took = _human(now - w.get("proc_started", started))
                    _finished(w, f"{w['label']} has finished", f"It ran for {took}.")
                    return
            elif kind == "file":
                p = w["path"]
                size = p.stat().st_size if p.exists() else None
                if size is not None and settled.feed(now, size):
                    _finished(w, f"{p.name} is ready", f"{size / 1e6:.1f} MB in {p.parent}")
                    return
            elif kind == "downloads":
                unfinished, total = downloads_state(w["path"])
                if unfinished == 0 and settled.feed(now, total):
                    _finished(w, "Downloads finished", f"Nothing is still downloading in {w['path']}.")
                    return
                if unfinished:
                    settled.feed(now, ("busy", total))
            elif kind == "gpu_idle":
                u = _gpu_util()
                if u is None:
                    _finished(w, "Can't read the GPU", "no NVIDIA GPU reading, so I stopped watching it")
                    return
                if settled.feed(now, u < 10) and u < 10:
                    _finished(w, "The GPU is free", f"It has been under 10% for a minute (now {u}%).")
                    return
    except Exception as e:
        _finished(w, f"Stopped watching {w['label']}", f"something went wrong: {str(e)[:120]}")


def _start(kind: str, label: str, player, **extra) -> dict:
    with _lock:
        wid = _next_id[0]
        _next_id[0] += 1
        w = {"id": wid, "kind": kind, "label": label, "stop": threading.Event(), "player": player,
             "since": time.time(), **extra}
        _watches[wid] = w
    threading.Thread(target=_loop, args=(w,), name=f"job_watch_{wid}", daemon=True).start()
    return w


PLUGIN = {
    "name": "job_watch",
    "description": (
        "Watches a long job on this PC and tells the user when it is done: kind=process (a running program or "
        "script — target = words of its name or command line, e.g. 'train.py', 'blender', 'ffmpeg'), "
        "kind=downloads (the Downloads folder finishes), kind=file (target = a file that should appear and stop "
        "growing), kind=gpu_idle (the GPU stays under 10% for a minute). action=list shows the watches; "
        "action=cancel stops one (target = words of it) or all."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["watch", "list", "cancel"]},
            "kind": {"type": "STRING", "enum": ["process", "downloads", "file", "gpu_idle"]},
            "target": {"type": "STRING", "description": "Program/script words, or a file name/path"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Tell me when a script, render, download or file is done.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "watch")
    kind = str(parameters.get("kind") or "process")
    target = str(parameters.get("target") or "").strip()
    try:
        if action == "list":
            with _lock:
                ws = list(_watches.values())
            if not ws:
                return outcome.done("job_watch_list", watching="nothing")
            return outcome.done("job_watch_list", watching="; ".join(
                f"{w['label']} ({_human(time.time() - w['since'])} so far)" for w in ws))
        if action == "cancel":
            with _lock:
                hits = [w for w in _watches.values() if not target or target.lower() in w["label"].lower()]
                for w in hits:
                    w["stop"].set()
                    _watches.pop(w["id"], None)
            return outcome.done("job_watch_cancel", stopped=", ".join(w["label"] for w in hits) or "nothing")

        if kind == "process":
            if not target:
                return outcome.ask("job_watch", "Which program or script should I watch?")
            procs = find_processes(target, _snapshot(), os.getpid())
            if not procs:
                return outcome.failed("job_watch", f"nothing running matches '{target}'")
            import psutil
            try:
                began = min(psutil.Process(p["pid"]).create_time() for p in procs)
            except Exception:
                began = time.time()
            names = sorted({p["name"] for p in procs})
            w = _start("process", target, player, pids=[p["pid"] for p in procs], proc_started=began)
            return outcome.done("job_watch", watching=target, processes=len(procs), programs=", ".join(names),
                                running_for=_human(time.time() - began), id=w["id"])
        if kind == "downloads":
            folder = Path.home() / "Downloads"
            unfinished, _ = downloads_state(folder)
            _start("downloads", "downloads", player, path=folder)
            return outcome.done("job_watch", watching="Downloads", unfinished_now=unfinished)
        if kind == "file":
            if not target:
                return outcome.ask("job_watch", "Which file should I wait for?")
            p = resolve_file(target)
            _start("file", p.name, player, path=p)
            return outcome.done("job_watch", watching=str(p), exists_now=p.exists())
        if kind == "gpu_idle":
            u = _gpu_util()
            if u is None:
                return outcome.failed("job_watch", "I can't read an NVIDIA GPU on this PC")
            _start("gpu_idle", "the GPU", player)
            return outcome.done("job_watch", watching="GPU", busy_now=f"{u}%")
        return outcome.failed("job_watch", f"unknown kind {kind}")
    except Exception as e:
        return outcome.failed("job_watch", str(e)[:160])
