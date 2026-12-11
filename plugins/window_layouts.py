"""
plugins/window_layouts.py — "set up my coding layout": named window arrangements, saved and put back.

    "Save this as my coding layout"            action=save    name=coding
    "Coding layout" / "set up for coding"      action=restore name=coding   (opens what's missing)
    "What layouts do I have?"                  action=list
    "Delete the gaming layout"                 action=delete  name=gaming

Saving records every normal window on screen: which program it is (the .exe
path), its title, where it sits and whether it is maximised. Restoring moves
the matching open windows back, and with open_missing (on by default) starts
the programs that aren't running and places them as they appear, for up to
20 seconds, in the background.

    "Use the coding layout whenever I dock"    action=link    name=coding
    "Stop auto-arranging"                      action=unlink

link ties a layout to the screens connected right now (how many, and their
sizes). Whenever the screens change to that setup — a laptop docked, a second
monitor switched on — the layout is put back by itself a few seconds later,
without opening apps that aren't running.

Layouts are kept per PC in config/window_layouts.json, because they depend on
that PC's screens.
"""
from __future__ import annotations

import json
import ntpath
import sys
import threading
import time

from core import outcome

WINDOWS = sys.platform.startswith("win")
_lock = threading.Lock()


def _file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "window_layouts.json"


def load() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_all(data: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(f)


def _app(exe: str) -> str:
    """'C:\\Program Files\\Google\\Chrome\\chrome.exe' -> 'chrome'."""
    base = ntpath.basename(exe or "")
    return base[:-4] if base.lower().endswith(".exe") else base


def _key(name: str) -> str:
    return " ".join((name or "").lower().replace("layout", "").split()).lstrip("_") or "default"


DOCKS = "_docks"                       # {screen signature: layout name}; not a layout itself


def signature(areas: list[tuple[int, int, int, int]]) -> str:
    """The connected screens, as a stable key: their sizes and positions, sorted."""
    return ";".join(f"{l},{t},{r - l}x{b - t}" for l, t, r, b in sorted(areas))


def layouts(data: dict) -> dict:
    return {k: v for k, v in data.items() if not k.startswith("_")}


def _screens() -> str:
    from plugins.windows_control import win
    return signature(win().monitors())


_dock_started = [False]


def _dock_watch() -> None:
    """Every 5 s: when the screens change to a linked setup, put its layout back."""
    last = None
    while True:
        try:
            sig = _screens()
            if last is not None and sig != last:
                name = load().get(DOCKS, {}).get(sig)
                if name:
                    time.sleep(4.0)                # let Windows finish moving windows itself
                    run({"action": "restore", "name": name, "open_missing": False})
            last = sig
        except Exception as e:
            print(f"[window_layouts] dock watch: {e}")
        time.sleep(5.0)


def _start_dock_watch() -> None:
    if WINDOWS and not _dock_started[0]:
        _dock_started[0] = True
        threading.Thread(target=_dock_watch, name="dock_layouts", daemon=True).start()


def assign(saved: list[dict], open_wins: list[dict]) -> tuple[list[tuple[dict, dict]], list[dict]]:
    """Pair saved entries with open windows: same exe, the closest title first.
    Returns (pairs, saved entries with no open window)."""
    free = list(open_wins)
    pairs, missing = [], []
    for entry in saved:
        same = [w for w in free if w["exe"].lower() == entry["exe"].lower()]
        if not same:
            missing.append(entry)
            continue
        words = set(entry.get("title", "").lower().split())
        best = max(same, key=lambda w: len(words & set(w["title"].lower().split())))
        free.remove(best)
        pairs.append((entry, best))
    return pairs, missing


class _Desk:
    """Visible top-level windows with their exe, via windows_control's user32 helper."""

    def __init__(self):
        from plugins.windows_control import _IGNORE, win
        import ctypes
        self.w, self.ignore, self.c = win(), _IGNORE, ctypes

    def _pid(self, h: int) -> int:
        pid = self.c.c_ulong(0)
        self.c.windll.user32.GetWindowThreadProcessId(h, self.c.byref(pid))
        return int(pid.value)

    def windows(self) -> list[dict]:
        import psutil
        from core import screenview
        out = []
        u = self.c.windll.user32
        for h, title in self.w.list():
            if not title or self.ignore.match(title.strip()) or u.IsIconic(h):
                continue
            pid = self._pid(h)
            if screenview.is_own_pid(pid):
                continue
            try:
                exe = psutil.Process(pid).exe()
            except Exception:
                continue
            l, t, r, b = self.w.rect(h)
            if r - l < 120 or b - t < 80:
                continue
            out.append({"hwnd": h, "exe": exe, "title": title, "rect": [l, t, r - l, b - t],
                        "max": bool(u.IsZoomed(h))})
        return out

    def place(self, h: int, entry: dict) -> None:
        from plugins.windows_control import _Win
        x, y, w, ht = entry["rect"]
        self.w.place(h, x, y, w, ht)
        if entry.get("max"):
            self.w.show(h, _Win.SW_MAXIMIZE)


def _restore_missing(desk: _Desk, missing: list[dict], player) -> None:
    import os
    started = []
    for entry in missing:
        try:
            os.startfile(entry["exe"])
            started.append(entry)
        except Exception:
            continue
    deadline = time.monotonic() + 20
    placed: set[int] = set()
    while started and time.monotonic() < deadline:
        time.sleep(1.0)
        pairs, _ = assign(started, [w for w in desk.windows() if w["hwnd"] not in placed])
        for entry, w in pairs:
            desk.place(w["hwnd"], entry)
            placed.add(w["hwnd"])
            started.remove(entry)
    if player:
        try:
            msg = "Layout ready." if not started else \
                "Layout: couldn't place " + ", ".join(ntpath.basename(e["exe"]) for e in started)
            player.write_log(msg)
        except Exception:
            pass


PLUGIN = {
    "name": "window_layouts",
    "description": (
        "Named window layouts on this PC: save (remember where every open window is, e.g. 'save this as my coding "
        "layout'), restore (put the windows back and open the missing apps: 'coding layout', 'set up for "
        "streaming'), list, delete, link (apply this layout automatically whenever the screens connected now are "
        "connected again, e.g. when docking), unlink. name = the layout's name."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["save", "restore", "list", "delete", "link", "unlink"]},
            "name": {"type": "STRING", "description": "The layout's name, e.g. 'coding', 'study', 'gaming'"},
            "open_missing": {"type": "BOOLEAN", "description": "For restore: start apps that aren't open (default true)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Save / restore named window layouts.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    name = _key(str(parameters.get("name") or ""))
    try:
        with _lock:
            data = load()
        if action == "list":
            if not layouts(data):
                return outcome.done("layouts_list", layouts="none yet")
            linked = set(data.get(DOCKS, {}).values())
            return outcome.done("layouts_list", layouts="; ".join(
                f"{n} ({len(v.get('windows', []))} windows{', auto on docking' if n in linked else ''})"
                for n, v in sorted(layouts(data).items())))
        if action == "unlink":
            with _lock:
                docks = data.get(DOCKS, {})
                gone = [s for s, n in docks.items() if not parameters.get("name") or n == name]
                for sig in gone:
                    docks.pop(sig)
                data[DOCKS] = docks
                _save_all(data)
            return outcome.done("layout_unlink", unlinked=len(gone))
        if action == "delete":
            if name not in data:
                return outcome.failed("layout_delete", f"there's no layout called {name}")
            with _lock:
                data.pop(name)
                data[DOCKS] = {s: n for s, n in data.get(DOCKS, {}).items() if n != name}
                _save_all(data)
            return outcome.done("layout_delete", name=name)
        if not WINDOWS:
            return outcome.failed("window_layouts", "window layouts are built for Windows")
        if action == "link":
            if name not in layouts(data):
                return outcome.failed("layout_link", f"there's no layout called {name}; save it first")
            sig = _screens()
            with _lock:
                data.setdefault(DOCKS, {})[sig] = name
                _save_all(data)
            _start_dock_watch()
            return outcome.done("layout_link", name=name, screens=sig.count(";") + 1)
        desk = _Desk()
        if action == "save":
            wins = desk.windows()
            if not wins:
                return outcome.failed("layout_save", "no windows are open to save")
            with _lock:
                data[name] = {"saved": time.strftime("%Y-%m-%d %H:%M"),
                              "windows": [{k: w[k] for k in ("exe", "title", "rect", "max")} for w in wins]}
                _save_all(data)
            apps = sorted({_app(w["exe"]) for w in wins})
            return outcome.done("layout_save", name=name, windows=len(wins), apps=", ".join(apps))
        if action == "restore":
            if name not in layouts(data):
                have = ", ".join(sorted(layouts(data))) or "none"
                return outcome.failed("layout_restore", f"there's no layout called {name} (saved: {have})")
            saved = data[name].get("windows", [])
            pairs, missing = assign(saved, desk.windows())
            for entry, w in pairs:
                desk.place(w["hwnd"], entry)
            opening = []
            if missing and parameters.get("open_missing", True) is not False:
                opening = [_app(e["exe"]) for e in missing]
                threading.Thread(target=_restore_missing, args=(desk, missing, player), daemon=True).start()
            return outcome.done("layout_restore", name=name, placed=len(pairs),
                                opening=", ".join(opening) or None)
        return outcome.failed("window_layouts", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"layout_{action}", str(e)[:160])


try:
    if load().get(DOCKS):
        _start_dock_watch()
except Exception:
    pass
