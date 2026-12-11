"""
plugins/virtual_desktops.py — Windows virtual desktops by voice.

    "New desktop"                          action=new      (Win+Ctrl+D, switches to it)
    "Next desktop" / "previous desktop"    action=next / previous   (Win+Ctrl+Right / Left)
    "Go to desktop 3" / "the last one"     action=goto  target="3"
    "Go to the Work desktop"               action=goto  target="Work"   (by its name)
    "Close this desktop"                   action=close    (Win+Ctrl+F4; its windows move to the
                                                            neighbouring desktop, nothing closes)
    "How many desktops? Which am I on?"    action=info

The desktop list is read from the registry (HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\
VirtualDesktops: VirtualDesktopIDs = 16-byte GUIDs back to back, CurrentVirtualDesktop = 16 bytes, names under
Desktops\\{GUID}\\Name). Some Windows builds keep CurrentVirtualDesktop under Explorer\\SessionInfo\\<session>\\
VirtualDesktops; both places are tried. After every key press the current desktop is read again to verify.
"""
from __future__ import annotations

import re
import sys
import time
import uuid

from core import outcome

WINDOWS = sys.platform.startswith("win")

_BASE = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10,
}


# ── pure logic ───────────────────────────────────────────────────────────────
def split_guids(blob: bytes) -> list[bytes]:
    """16-byte chunks of the VirtualDesktopIDs blob (a trailing partial chunk is ignored)."""
    blob = bytes(blob or b"")
    return [blob[i:i + 16] for i in range(0, len(blob) - len(blob) % 16, 16)]


def fmt_guid(raw: bytes) -> str:
    """Registry GUID bytes -> '{XXXXXXXX-...}' (upper case, as the Desktops subkeys are named)."""
    return "{" + str(uuid.UUID(bytes_le=bytes(raw))).upper() + "}"


def current_index(ids: list[bytes], current: bytes | None) -> int | None:
    """0-based index of the current desktop, or None if unknown."""
    if not current:
        return None
    cur = bytes(current)[:16]
    for i, g in enumerate(ids):
        if g == cur:
            return i
    return None


def steps(current: int, target: int, count: int) -> tuple[str, int]:
    """('right'|'left', presses) to go from current to target (0-based). ('none', 0) if there already
    or if target is out of range. Windows does not wrap, so it is never shorter to go the other way."""
    if not (0 <= target < count) or not (0 <= current < count) or target == current:
        return ("none", 0)
    return ("right", target - current) if target > current else ("left", current - target)


def _norm(s: str) -> str:
    return re.sub(r"[^\w ]", "", str(s or "").lower()).strip()


def resolve_target(spoken, names: list[str], current: int | None = None):
    """Spoken target -> 0-based index, or None. Accepts '3', 'third', 'desktop 3', 'last', 'first',
    'next', 'previous', or (part of) a desktop's name. Names win over numbers only if they match exactly."""
    count = len(names)
    text = _norm(spoken)
    if not text or not count:
        return None
    for i, n in enumerate(names):
        if _norm(n) == text:
            return i
    t = re.sub(r"\b(the|desktop|number|no|on|to|go)\b", " ", text)
    t = " ".join(t.split())
    if t in ("last", "final", "end"):
        return count - 1
    if t in ("next", "right") and current is not None:
        return current + 1 if current + 1 < count else None
    if t in ("previous", "prev", "left", "back") and current is not None:
        return current - 1 if current > 0 else None
    if t in _ORDINALS:
        n = _ORDINALS[t]
    elif t.isdigit():
        n = int(t)
    else:
        n = 0
    if n:
        return n - 1 if 1 <= n <= count else None
    if t:
        hits = [i for i, nm in enumerate(names) if t in _norm(nm) or _norm(nm) in t and _norm(nm)]
        if len(hits) == 1:
            return hits[0]
    return None


def display_name(name: str | None, index: int) -> str:
    return name.strip() if name and name.strip() else f"Desktop {index + 1}"


# ── registry (Windows only) ──────────────────────────────────────────────────
def _read_value(path: str, value: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, value)[0]
    except OSError:
        return None


def _session_id() -> int | None:
    try:
        import ctypes
        import os
        sid = ctypes.c_ulong()
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            return int(sid.value)
    except Exception:
        pass
    return None


def _read_current_raw() -> bytes | None:
    cur = _read_value(_BASE + r"\VirtualDesktops", "CurrentVirtualDesktop")
    if cur:
        return bytes(cur)
    sid = _session_id()
    if sid is not None:
        cur = _read_value(_BASE + rf"\SessionInfo\{sid}\VirtualDesktops", "CurrentVirtualDesktop")
        if cur:
            return bytes(cur)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _BASE + r"\SessionInfo") as k:
            subs = []
            i = 0
            while True:
                try:
                    subs.append(winreg.EnumKey(k, i))
                except OSError:
                    break
                i += 1
        if len(subs) == 1:
            cur = _read_value(_BASE + rf"\SessionInfo\{subs[0]}\VirtualDesktops", "CurrentVirtualDesktop")
            if cur:
                return bytes(cur)
    except OSError:
        pass
    return None


def read_state() -> dict | None:
    """{'names': [...], 'current': index|None} or None when the registry has no desktop list."""
    blob = _read_value(_BASE + r"\VirtualDesktops", "VirtualDesktopIDs")
    ids = split_guids(blob) if blob else []
    if not ids:
        # Windows keeps no list until a second desktop was ever created: exactly one desktop.
        return {"names": ["Desktop 1"], "current": 0}
    names = []
    for i, g in enumerate(ids):
        nm = _read_value(_BASE + rf"\VirtualDesktops\Desktops\{fmt_guid(g)}", "Name")
        names.append(display_name(nm if isinstance(nm, str) else None, i))
    return {"names": names, "current": current_index(ids, _read_current_raw())}


# ── key presses ──────────────────────────────────────────────────────────────
def _press(*keys: str) -> None:
    import pyautogui
    pyautogui.hotkey(*keys)


def _settle(want, tries: int = 6, delay: float = 0.25):
    """Poll read_state() until want(state) is true; returns the last state."""
    st = None
    for _ in range(tries):
        time.sleep(delay)
        st = read_state()
        if st and want(st):
            return st, True
    return st, False


def _announce(player, text: str) -> None:
    try:
        if player:
            player.write_log(text)
    except Exception:
        pass


PLUGIN = {
    "name": "virtual_desktops",
    "description": (
        "Windows virtual desktops: new (create and switch to a new desktop), next / previous, goto (a desktop by "
        "number 'three', 'last' or by its name 'Work'), close (closes the current desktop; its windows move to the "
        "neighbouring one, nothing is closed), info (how many desktops and which one the user is on)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["new", "next", "previous", "goto", "close", "info"]},
            "target": {"type": "STRING", "description": "For goto: a number ('3'), 'third', 'last' or the desktop's name"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Virtual desktops: new / next / previous / go to N or name / close / how many.",
}


def _info(st: dict) -> dict:
    cur = st.get("current")
    return {"count": len(st["names"]),
            "current": (cur + 1) if cur is not None else None,
            "current_name": st["names"][cur] if cur is not None else None,
            "names": ", ".join(st["names"])}


def _goto_index(st: dict, target: int, player) -> str:
    cur = st["current"]
    if cur is None:
        return outcome.failed("desktop_goto", "cannot tell which desktop is current")
    direction, n = steps(cur, target, len(st["names"]))
    if n == 0:
        return outcome.done("desktop_goto", already_there=True, **_info(st))
    for _ in range(n):
        _press("win", "ctrl", direction)
        time.sleep(0.25)
    new, ok = _settle(lambda s: s["current"] == target)
    if ok:
        return outcome.done("desktop_goto", **_info(new))
    return outcome.unverified("desktop_goto", "pressed the shortcut but could not confirm the desktop changed",
                              wanted=target + 1)


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "info").lower()
    try:
        if not WINDOWS:
            return outcome.failed("virtual_desktops", "virtual desktops are only available on Windows")
        st = read_state()
        if action == "info":
            if not st:
                return outcome.failed("desktop_info", "could not read the desktop list")
            return outcome.done("desktop_info", **_info(st))

        if action == "new":
            before = len(st["names"]) if st else None
            _press("win", "ctrl", "d")
            new, ok = _settle(lambda s: before is not None and len(s["names"]) > before)
            if ok:
                return outcome.done("desktop_new", **_info(new))
            return outcome.unverified("desktop_new", "pressed Win+Ctrl+D but could not confirm a new desktop")

        if action in ("next", "previous"):
            if not st or st["current"] is None:
                _press("win", "ctrl", "right" if action == "next" else "left")
                return outcome.unverified("desktop_" + action, "could not read which desktop is current")
            cur, count = st["current"], len(st["names"])
            target = cur + 1 if action == "next" else cur - 1
            if not 0 <= target < count:
                return outcome.failed("desktop_" + action,
                                      "already on the last desktop" if action == "next" else "already on the first desktop",
                                      **_info(st))
            return _goto_index(st, target, player)

        if action == "goto":
            spoken = str(parameters.get("target") or "").strip()
            if not spoken:
                return outcome.ask("desktop_goto", "Which desktop? A number or its name.", **(_info(st) if st else {}))
            if not st:
                return outcome.failed("desktop_goto", "could not read the desktop list")
            idx = resolve_target(spoken, st["names"], st["current"])
            if idx is None:
                return outcome.failed("desktop_goto", "no desktop matches that", target=spoken, **_info(st))
            return _goto_index(st, idx, player)

        if action == "close":
            if not st or len(st["names"]) <= 1:
                return outcome.failed("desktop_close", "there is only one desktop")
            before = len(st["names"])
            _press("win", "ctrl", "f4")
            new, ok = _settle(lambda s: len(s["names"]) < before)
            if ok:
                return outcome.done("desktop_close", windows_moved_to_neighbour=True, **_info(new))
            return outcome.unverified("desktop_close", "pressed Win+Ctrl+F4 but could not confirm the desktop closed")

        return outcome.failed("virtual_desktops", "unknown action", got=action)
    except Exception as e:
        return outcome.failed("virtual_desktops", f"{type(e).__name__}: {e}"[:200])
