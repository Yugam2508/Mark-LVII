"""
plugins/privacy_check.py — "is anything using my camera?": which apps have the camera, mic or location, now and lately.

    "Is anything using my camera or mic?"          action=now
    "What used my webcam today?"                   action=history device=webcam
    "Who's been using my location?"                action=history device=location

Windows keeps a record of every app that turns on the webcam, the microphone or
location — the same record behind the little camera/mic icon in the taskbar
(Settings → Privacy & security → Recent activity). This reads it: an app with
a start time and no stop time is using the device right now. JARVIS's own
microphone use is listed as JARVIS, not hidden, so the answer is complete.

Read-only: it never turns anything off. To block an app, the answer points to
the Settings page that does it.
"""
from __future__ import annotations

import datetime as dt
import sys

from core import outcome

DEVICES = {"webcam": "webcam", "camera": "webcam", "mic": "microphone", "microphone": "microphone",
           "location": "location"}
_BASE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
_EPOCH_DIFF = 116444736000000000            # 1601 -> 1970 in 100 ns ticks


def filetime(v: int) -> dt.datetime | None:
    if not v:
        return None
    try:
        return dt.datetime.fromtimestamp((int(v) - _EPOCH_DIFF) / 1e7)
    except (OverflowError, OSError, ValueError):
        return None


def app_name(key: str) -> str:
    """'C:#Program Files#Zoom#bin#Zoom.exe' -> 'Zoom'; 'Microsoft.WindowsCamera_8wekyb3d8bbwe' -> 'WindowsCamera'."""
    tail = key.replace("#", "\\").split("\\")[-1]
    if tail.lower().endswith(".exe"):
        return tail[:-4]
    return tail.split("_")[0].split(".")[-1] or tail


def summarise(rows: list[dict], now: dt.datetime, since: dt.timedelta | None) -> tuple[list[str], list[str]]:
    """rows: [{'device','app','start','stop'}] -> (in use now, used within `since` (newest first))."""
    active, recent = [], []
    for r in sorted(rows, key=lambda r: r["start"] or dt.datetime.min, reverse=True):
        if r["start"] and not r["stop"]:
            active.append(f"{r['app']} is using the {r['device']}")
        elif since is not None and r["stop"] and now - r["stop"] <= since:
            recent.append(f"{r['app']} used the {r['device']} at {r['stop']:%H:%M}"
                          + ("" if r["stop"].date() == now.date() else f" on {r['stop']:%a %d %b}"))
    return active, recent


def _rows(devices: list[str]) -> list[dict]:
    import winreg
    out = []
    for dev in devices:
        base = f"{_BASE}\\{dev}"
        for path in (base + r"\NonPackaged", base):
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
            except OSError:
                continue
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                if name == "NonPackaged":
                    continue
                try:
                    with winreg.OpenKey(key, name) as sub:
                        start = winreg.QueryValueEx(sub, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(sub, "LastUsedTimeStop")[0]
                except OSError:
                    continue
                app = app_name(name)
                if app.lower() in ("python", "pythonw", "jarvis"):
                    app = "JARVIS (or another Python app)"
                out.append({"device": "camera" if dev == "webcam" else dev, "app": app,
                            "start": filetime(start), "stop": filetime(stop)})
    return out


PLUGIN = {
    "name": "privacy_check",
    "description": (
        "Which apps on this PC are using the camera, microphone or location: now ('is anything using my camera or "
        "mic?') or history ('what used my webcam today?', within hours, default 24). device = webcam, microphone, "
        "location, or empty for all. Read-only."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["now", "history"]},
            "device": {"type": "STRING", "enum": ["webcam", "microphone", "location"]},
            "hours": {"type": "NUMBER", "description": "For history: how far back (default 24)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "What's using my camera / mic / location, now or today.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "now")
    if not sys.platform.startswith("win"):
        return outcome.failed("privacy_check", "this reads Windows' privacy record")
    try:
        dev = DEVICES.get(str(parameters.get("device") or "").lower())
        devices = [dev] if dev else ["webcam", "microphone", "location"]
        now = dt.datetime.now()
        since = dt.timedelta(hours=float(parameters.get("hours") or 24)) if action == "history" else None
        active, recent = summarise(_rows(devices), now, since)
        if action == "now":
            return outcome.done("privacy_now", in_use="; ".join(active) or "nothing is using them",
                                checked=", ".join(devices))
        lines = active + recent
        if player and lines:
            try:
                player.show_content("PRIVACY — CAMERA · MIC · LOCATION", "\n".join(lines[:20]))
            except Exception:
                pass
        return outcome.done("privacy_history", hours=int(since.total_seconds() // 3600), count=len(lines),
                            block_in="Settings > Privacy & security > Camera / Microphone") + "\n" + \
            outcome.untrusted("activity", "\n".join(lines[:20]) or "no use recorded")
    except Exception as e:
        return outcome.failed("privacy_check", str(e)[:160])
