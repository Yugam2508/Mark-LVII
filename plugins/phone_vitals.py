"""
plugins/phone_vitals.py — the phone's day and health, asked from the PC.

    "How long was I on my phone today?" / "How long on Instagram?"   screen_time (+ app)
    "How many steps have I done today?"                               steps
    "How's my phone's battery health?" / "Is my phone's storage full?" / "How much battery do you use on my phone?" phone_health
    "What were my last photos?" / "my last screenshots"               photos (+ kind)
    "Send me the last photo I took" / "the second-last screenshot"    get_photo (+ index, kind)
    "Tell me when the phone is charged to 80%"                         charge_alert (+ level; 0 = off)

The phone answers (android/.../PhoneVitals.kt). Photos arrive scaled to fit 1600 px as JPEG and are saved
to Pictures/From phone on this PC, then opened. Screen time and steps need a one-time grant in the app
(PROTOCOLS: "Screen time", "Step counter", "Photos").
"""
from __future__ import annotations

import base64
import os
import re
import time
from pathlib import Path

from core import outcome

PLUGIN = {
    "name": "phone_vitals",
    "description": (
        "The user's Android phone's day and health: screen time today by app and how often it was unlocked "
        "(screen_time; app = one app, e.g. 'Instagram'), steps walked today (steps), battery health, "
        "temperature, charge cycles, free storage and RAM, and how much battery the phone uses with the screen off, "
        "with and without Jarvis listening (phone_health), list the latest photos or "
        "screenshots on the phone (photos; kind = camera / screenshots), bring one to the PC and open it "
        "(get_photo; index 1 = newest), and tell the user when the phone has charged to a level "
        "(charge_alert + level, 0 cancels). For battery % alone use phone_control status."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["screen_time", "steps", "phone_health", "photos", "get_photo",
                                                    "charge_alert"]},
            "app": {"type": "STRING", "description": "For screen_time: one app's name"},
            "kind": {"type": "STRING", "enum": ["any", "camera", "screenshots"],
                     "description": "For photos / get_photo: camera roll, screenshots, or any image"},
            "index": {"type": "INTEGER", "description": "For get_photo: 1 = newest, 2 = the one before, ..."},
            "level": {"type": "INTEGER", "description": "For charge_alert: battery percent to be told at; 0 = cancel"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Phone screen time, steps, battery health, photos to PC, charge alert.",
}


def _phone(action: str, args: dict | None = None, timeout: float = 25.0) -> dict:
    from plugins.phone_control import phone
    return phone(action, args or {}, timeout)


def _photo_dir() -> Path:
    home = Path(os.path.expanduser("~"))
    pics = home / "Pictures"
    return (pics if pics.is_dir() else home) / "From phone"


def _safe_name(name: str) -> str:
    stem = re.sub(r"[^\w.-]+", "_", Path((name or "photo").replace("/", "_").replace("\\", "_")).stem)[:60] or "photo"
    return stem + ".jpg"


def save_photo(data: dict, folder: Path | None = None) -> Path:
    """Write the phone's base64 JPEG to the photo folder, never over an existing file; returns the path."""
    raw = base64.b64decode(str(data.get("jpeg_b64") or ""), validate=False)
    if not raw.startswith(b"\xff\xd8"):
        raise ValueError("the phone didn't send a JPEG")
    folder = folder or _photo_dir()
    folder.mkdir(parents=True, exist_ok=True)
    first = folder / _safe_name(str(data.get("name") or "photo"))
    path, n = first, 2
    while path.exists():
        path = first.with_name(f"{first.stem}-{n}.jpg")
        n += 1
    path.write_bytes(raw)
    return path


def _open(path: Path) -> None:
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(path))          # type: ignore[attr-defined]
        else:
            import subprocess
            import sys
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except Exception as e:
        print(f"[phone_vitals] couldn't open {path}: {e}")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "screen_time")
    kind = str(parameters.get("kind") or "")
    kind = "" if kind == "any" else kind
    try:
        if action == "screen_time":
            r = _phone("screen_time", {"app": str(parameters.get("app") or "").strip()})
            return (outcome.done("phone_screen_time") + "\n" + outcome.untrusted("phone usage", r.get("text", ""))) \
                if r.get("ok") else outcome.failed("phone_screen_time", r.get("text") or "no answer")
        if action in ("steps", "phone_health"):
            r = _phone(action)
            return outcome.done(f"phone_{action}", result=r.get("text", "")) if r.get("ok") else \
                outcome.failed(f"phone_{action}", r.get("text") or "no answer")
        if action == "photos":
            r = _phone("photos", {"kind": kind, "limit": 8})
            return (outcome.done("phone_photos") + "\n" + outcome.untrusted("phone photos", r.get("text", ""))) \
                if r.get("ok") else outcome.failed("phone_photos", r.get("text") or "no answer")
        if action == "get_photo":
            index = max(1, min(20, int(parameters.get("index") or 1)))
            r = _phone("photo_send", {"kind": kind, "index": index, "size": 1600}, timeout=40)
            if not r.get("ok"):
                return outcome.failed("phone_get_photo", r.get("text") or "no answer")
            path = save_photo(r.get("data") or {})
            _open(path)
            if player is not None:
                try:
                    player.write_log(f"Photo from phone: {path}")
                except Exception:
                    pass
            return outcome.done("phone_get_photo", saved=str(path), opened=True)
        if action == "charge_alert":
            level = int(parameters.get("level") if parameters.get("level") is not None else 80)
            r = _phone("charge_alert", {"level": level})
            return outcome.done("phone_charge_alert", result=r.get("text", "")) if r.get("ok") else \
                outcome.failed("phone_charge_alert", r.get("text") or "no answer")
        return outcome.failed(action, "unknown action")
    except Exception as e:
        msg = str(e)
        if "Unknown" in msg or "unknown" in msg:
            msg += " (update the Jarvis app on the phone)"
        return outcome.failed(f"phone_{action}", msg)
