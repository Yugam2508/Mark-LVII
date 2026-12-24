"""
core/handoff.py — start a conversation on one device and carry on on another.

Each running JARVIS writes its last few turns to a small file in the shared sync folder
(the same OneDrive folder that already shares memory — plugins/device_sync.py). When a
JARVIS connects and another device was talking to you more recently, those turns go into
its instructions: "the user was just talking to you on their desktop; this is what was
said". So you walk to the laptop, say "where were we?" or just carry on, and it knows.

A JARVIS that is already connected looks every few seconds (main.py, _watch_handoff), so a
PC that stayed on hears about it too.

Needs device sync switched on (that is what makes the folder shared). Files hold only the
last turns, are overwritten, and are ignored after 30 minutes. With a sync passphrase the
turns are encrypted (core/vault.py), so a public data branch never shows what was said; only
the device name and the time stay readable, which is what freshness is judged by.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

KEEP_TURNS = 12
FRESH_SECONDS = 30 * 60
_PREFIX = "handoff_"
_writing = threading.Lock()
_written: dict[Path, float] = {}  # when the turns in each file were said
_here: dict[str, dict] = {}       # what a phone linked to this PC left, so it needs no shared folder


def device_name() -> str:
    try:
        from memory.config_manager import get_plugin_setting
        n = str(get_plugin_setting("phone_link", "device_name", "") or "").strip().lower()
    except Exception:
        n = ""
    return n or socket.gethostname().lower()


def _folder() -> Path | None:
    try:
        from plugins import device_sync
        return device_sync._folder()
    except Exception:
        return None


def _safe(name: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in "-_") or "device"


def _passphrase() -> str:
    try:
        from plugins import device_sync
        if device_sync._seal_memory(device_sync._passphrase()):
            return device_sync._passphrase()
    except Exception:
        pass
    return ""


def _must_seal() -> bool:
    try:
        from plugins import device_sync
        return bool(device_sync._passphrase())
    except Exception:
        return False


def publish(turns: list[str], folder: Path | None = None, name: str | None = None,
            passphrase: str | None = None, at: float | None = None) -> bool:
    at = time.time() if at is None else at
    if turns and name and folder is None and _safe(name) != _safe(device_name()):
        _here[_safe(name)] = {"device": name, "at": at, "turns": [t[:500] for t in turns[-KEEP_TURNS:]]}
    folder = folder or _folder()
    if folder is None or not turns:
        return False
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{_PREFIX}{_safe(name or device_name())}.json"
        tmp = path.with_suffix(".tmp")
        body = {"device": name or device_name(), "at": at}
        kept = [t[:500] for t in turns[-KEEP_TURNS:]]
        pw = _passphrase() if passphrase is None else passphrase
        if not pw and passphrase is None and _must_seal():
            return False                      # a passphrase is set but nothing can encrypt with it
        if pw:
            from core import vault
            body["sealed"] = vault.seal(kept, pw)
        else:
            body["turns"] = kept
        with _writing:                        # one thread per turn: a slow one must not put back older turns
            if 0 < _written.get(path, 0.0) - at < 60:      # more is a clock set back
                return False
            tmp.write_text(json.dumps(body), encoding="utf-8")
            os.replace(tmp, path)
            _written[path] = at
        return True
    except OSError:
        return False


def latest_other(folder: Path | None = None, me: str | None = None,
                 now: float | None = None, passphrase: str | None = None) -> dict | None:
    """The freshest conversation another device left, or None."""
    own = folder is None
    folder = folder or _folder()
    me = _safe(me or device_name())
    now = time.time() if now is None else now
    best = None
    for k, d in _here.items() if own else ():
        if k != me and now - d["at"] <= FRESH_SECONDS and (best is None or d["at"] > best["at"]):
            best = dict(d)
    if folder is None or not folder.exists():
        return best
    for p in folder.glob(f"{_PREFIX}*.json"):
        if p.stem[len(_PREFIX):] == me:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "sealed" in d:
            pw = _passphrase() if passphrase is None else passphrase
            if not pw:
                continue
            try:
                from core import vault
                d["turns"] = vault.open_(d.pop("sealed"), pw)
            except Exception:
                continue                      # another passphrase, or half-written
        if not d.get("turns") or now - float(d.get("at", 0)) > FRESH_SECONDS:
            continue
        if best is None or d["at"] > best["at"]:
            best = d
    return best


def linked_here(device: str) -> bool:
    """Did this device (a phone) leave its turns over the link to this PC?"""
    return _safe(device) in _here


def note(other: dict) -> str:
    """What the model is told about a conversation from latest_other()."""
    return (f"[CONVERSATION ON ANOTHER DEVICE]\nThe user was just talking to you on their "
            f"{other['device']} and has moved to this one. The last turns there, oldest "
            f"first, are below. Carry on from them if they continue it; if they ask where "
            f"you were, tell them. Do not greet again or recap unprompted.\n"
            + "\n".join(other["turns"]))
