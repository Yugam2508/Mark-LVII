"""
plugins/performance_mode.py — "game mode": one command to free the PC up.

    "Performance mode on" / "game mode"          action=on
    "Game mode, also pause Steam"                action=on  pause="steam"
    "Performance mode off" / "back to normal"    action=off
    "Is performance mode on?"                    action=status

On: switches Windows to the Ultimate (or High) performance power plan and
pauses background sync programs (OneDrive, Dropbox, Google Drive, plus anything
in `pause`) that are actually running, using app_freeze. It then lists the five
biggest CPU / memory users so the assistant can OFFER to close them — this
plugin never closes anything itself.

Off: restores the previous power plan and unfreezes what it froze. What it
changed is saved in performance_mode.json, so "off" still works after JARVIS
restarts (frozen programs are resumed when JARVIS exits anyway).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")

DEFAULT_PAUSE = ("onedrive", "dropbox", "googledrivefs")
_EMPTY = {"on": False, "previous_plan": None, "performance_plan": None, "frozen": [], "since": None}


def _file() -> Path:
    from memory.config_manager import CONFIG_DIR
    return Path(CONFIG_DIR) / "performance_mode.json"


def _load() -> dict:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return {**_EMPTY, **d} if isinstance(d, dict) else dict(_EMPTY)
    except Exception:
        return dict(_EMPTY)


def _save(state: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, f)


# ── pure logic ───────────────────────────────────────────────────────────────

def best_plan(plans: list[dict]) -> dict | None:
    """Ultimate Performance, else High performance, else None."""
    for want in ("ultimate performance", "high performance"):
        for p in plans:
            if want in p["name"].lower():
                return p
    return None


def _norm(name: str) -> str:
    return (name or "").lower().removesuffix(".exe").replace(" ", "")


def to_pause(wanted: list[str], running: list[str]) -> list[str]:
    """Which of the wanted program names match a running process name (once each)."""
    out = []
    for w in wanted:
        k = _norm(w)
        if len(k) >= 2 and k not in out and any(k in _norm(r) for r in running):
            out.append(k)
    return out


def parse_pause(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        items = [str(v) for v in value]
    else:
        items = str(value or "").replace(";", ",").split(",")
    return [i.strip() for i in items if i.strip()]


def top_users(procs: list[dict], n: int = 5, skip=None) -> list[dict]:
    """procs: [{'pid','name','cpu','mem_mb'}] -> the n heaviest (CPU, then memory), skipping `skip(name, pid)`."""
    rows = [p for p in procs if not (skip and skip(p["name"], p["pid"]))]
    # one row per program name, summing its processes
    merged: dict[str, dict] = {}
    for p in rows:
        m = merged.setdefault(p["name"], {"name": p["name"], "cpu": 0.0, "mem_mb": 0})
        m["cpu"] += p.get("cpu") or 0.0
        m["mem_mb"] += p.get("mem_mb") or 0
    ranked = sorted(merged.values(), key=lambda m: (m["cpu"], m["mem_mb"]), reverse=True)
    return [m for m in ranked[:n] if m["cpu"] > 0 or m["mem_mb"] > 0]


# ── Windows side ─────────────────────────────────────────────────────────────

def _powercfg(args: list[str], timeout: int = 20) -> tuple[int, str]:
    from plugins.pc_care import _run
    return _run(["powercfg", *args], timeout)


def _plans() -> list[dict]:
    from plugins.pc_care import parse_plans
    return parse_plans(_powercfg(["/list"])[1])


def _running_names() -> list[str]:
    import psutil
    return [p.info.get("name") or "" for p in psutil.process_iter(["name"])]


def _freeze(app: str, unfreeze: bool = False) -> str:
    from plugins import app_freeze
    return app_freeze.run({"action": "unfreeze" if unfreeze else "freeze", "app": app})


def _skip(name: str, pid: int) -> bool:
    from plugins import app_freeze
    n = (name or "").lower()
    return bool(app_freeze.blocked(name, pid)) or "jarvis" in n or n in ("system", "system idle process", "registry")


def _usage() -> list[dict]:
    import psutil
    procs = list(psutil.process_iter(["pid", "name"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(0.5)
    rows = []
    for p in procs:
        try:
            rows.append({"pid": p.pid, "name": p.info.get("name") or "", "cpu": p.cpu_percent(None),
                         "mem_mb": int(p.memory_info().rss / 1048576)})
        except Exception:
            pass
    return top_users(rows, 5, _skip)


def _log(player, text: str) -> None:
    try:
        if player:
            player.write_log(text)
    except Exception:
        pass


# ── actions ──────────────────────────────────────────────────────────────────

def _on(p: dict, player) -> str:
    state = _load()
    facts: dict = {}
    plans = _plans()
    if not plans:
        facts["power_plan"] = "could not read power plans"
    else:
        active = next((x for x in plans if x["active"]), None)
        best = best_plan(plans)
        if best is None:
            facts["power_plan"] = "no High/Ultimate performance plan on this PC"
        elif best["active"]:
            facts["power_plan"] = f"already {best['name']}"
        else:
            rc, out = _powercfg(["/setactive", best["guid"]])
            if rc == 0:
                if not state["on"] or not state["previous_plan"]:
                    state["previous_plan"] = dict(active) if active else None
                state["performance_plan"] = best["name"]
                facts["power_plan"] = best["name"]
                facts["was"] = active["name"] if active else None
            else:
                facts["power_plan"] = "switch failed: " + out.strip()[:100]
    wanted = list(DEFAULT_PAUSE) + parse_pause(p.get("pause"))
    froze = list(state["frozen"])
    for app in to_pause(wanted, _running_names()):
        r = _freeze(app)
        if not outcome.is_problem(r) and app not in froze:
            froze.append(app)
    state["frozen"] = froze
    facts["paused"] = ", ".join(froze) or "nothing was running"
    heavy = _usage()
    state["on"] = True
    state["since"] = state["since"] or time.time()
    _save(state)
    _log(player, "Performance mode on")
    text = "\n".join(f"{u['name']}: {u['cpu']:.0f}% CPU, {u['mem_mb']} MB" for u in heavy) or "nothing heavy"
    return (outcome.done("performance_mode_on", **facts) + "\n"
            + outcome.untrusted("top resource users (offer to close, never close unasked)", text))


def _off(player) -> str:
    state = _load()
    if not state["on"]:
        return outcome.done("performance_mode_off", note="it was not on")
    facts: dict = {}
    prev = state["previous_plan"]
    if prev:
        rc, out = _powercfg(["/setactive", prev["guid"]])
        facts["power_plan"] = prev["name"] if rc == 0 else "restore failed: " + out.strip()[:100]
    resumed, stuck = [], []
    for app in state["frozen"]:
        (stuck if outcome.is_problem(_freeze(app, True)) else resumed).append(app)
    facts["resumed"] = ", ".join(resumed) or None
    facts["not_found"] = ", ".join(stuck) or None
    _save(dict(_EMPTY))
    _log(player, "Performance mode off")
    return outcome.done("performance_mode_off", **facts)


def _status() -> str:
    s = _load()
    if not s["on"]:
        return outcome.done("performance_mode_status", on=False)
    return outcome.done("performance_mode_status", on=True, power_plan=s["performance_plan"],
                        restores=(s["previous_plan"] or {}).get("name"), paused=", ".join(s["frozen"]) or "nothing",
                        minutes=int((time.time() - (s["since"] or time.time())) // 60))


PLUGIN = {
    "name": "performance_mode",
    "description": (
        "Game / performance mode. action=on: switch Windows to the Ultimate/High performance power plan, pause "
        "background sync apps (OneDrive, Dropbox, Google Drive, plus any in `pause`) and report the top 5 CPU/RAM "
        "users — offer to close them, this never closes anything. action=off: restore the previous plan and resume "
        "what was paused. action=status."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["on", "off", "status"]},
            "pause": {"type": "STRING", "description": "Extra programs to pause, comma separated, e.g. 'steam, teams'"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Game mode: max power plan, pause sync apps, show heavy apps.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").lower()
    try:
        if action == "status":
            return _status()
        if action not in ("on", "off"):
            return outcome.failed("performance_mode", f"unknown action {action}")
        if not WINDOWS:
            return outcome.failed(f"performance_mode_{action}", "this only works on Windows")
        return _on(parameters, player) if action == "on" else _off(player)
    except Exception as e:
        return outcome.failed(f"performance_mode_{action}", str(e)[:160])
