"""
plugins/usb_watch.py — USB flash drives and external removable drives.

    "What USB drives are plugged in?"          action=list
    "What's on the USB?" / "what's in Photos on the stick"   action=contents (path = optional folder on it)
    "Copy report.docx to the USB"              action=copy source="report.docx"  (Downloads/Desktop/Documents by name, or a full path)
    "Back up the USB"                          action=backup   -> ~/Documents/USB Backups/<label> <date>/
    "Tell me when I plug in a USB" / "stop watching USB"   action=watch_on / watch_off / status

Removable = Windows says DRIVE_REMOVABLE (GetDriveTypeW == 2) or psutil lists 'removable' in the mount options.
Copies and backups run on a background thread and a notice appears when they finish; both are refused up front
when the target doesn't have enough free space. Watching polls every 5 s; a drive that wasn't there before
(serials remembered in CONFIG_DIR/usb_watch.json) triggers a proactive notice offering to list or back it up.
Ejecting a drive is NOT done here: that is pc_care's "eject" action.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import threading
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")
POLL_SECONDS = 5
_lock = threading.Lock()
_watch: dict = {"stop": None}


def _state_file() -> Path:
    from memory.config_manager import CONFIG_DIR
    return Path(CONFIG_DIR) / "usb_watch.json"


def _load() -> dict:
    try:
        d = json.loads(_state_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    f = _state_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def fmt_size(n) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def is_removable(opts: str, drive_type: int | None) -> bool:
    return drive_type == 2 or "removable" in (opts or "").lower()


def _drive_type(mount: str) -> int | None:
    if not WINDOWS:
        return None
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetDriveTypeW(mount))
    except Exception:
        return None


def _label_serial(mount: str) -> tuple[str, str]:
    """(volume label, serial as hex) via GetVolumeInformationW; ('', '') if unreadable."""
    if not WINDOWS:
        return "", ""
    try:
        import ctypes
        name = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(mount), name, 261, ctypes.byref(serial), None, None, None, 0)
        return (name.value, f"{serial.value:08X}") if ok else ("", "")
    except Exception:
        return "", ""


def list_drives() -> list[dict]:
    """Removable drives right now: [{mount, letter, label, serial, total, free}]."""
    import psutil
    out = []
    for part in psutil.disk_partitions(all=False):
        mount = part.mountpoint or part.device
        if not is_removable(part.opts, _drive_type(mount)):
            continue
        try:
            u = psutil.disk_usage(mount)
        except Exception:
            continue                       # empty card reader
        label, serial = _label_serial(mount)
        out.append({"mount": mount, "letter": mount.rstrip("\\/")[:2], "label": label or "USB drive",
                    "serial": serial or f"{mount}:{u.total}", "total": u.total, "free": u.free})
    return out


def describe(d: dict) -> str:
    return f"{d['letter']} {d['label']} ({fmt_size(d['total'])}, {fmt_size(d['free'])} free)"


def pick_drive(drives: list[dict], query: str = "") -> dict | None:
    q = (query or "").strip().rstrip(":\\/").lower()
    if not drives:
        return None
    if q:
        for d in drives:
            if q == d["letter"].rstrip(":").lower() or q in d["label"].lower():
                return d
        return None
    return drives[0]


def new_drives(seen: list, drives: list[dict]) -> list[dict]:
    return [d for d in drives if d["serial"] not in set(seen)]


def tree_size(path: Path, cap: int = 200_000) -> tuple[int, int]:
    """(bytes, files) under path, stopping after `cap` files."""
    total = files = 0
    if path.is_file():
        return path.stat().st_size, 1
    for root, _dirs, names in os.walk(path):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(root, n))
            except OSError:
                pass
            files += 1
            if files >= cap:
                return total, files
    return total, files


def top_listing(path: Path, limit: int = 40) -> list[tuple[str, bool, int]]:
    """[(name, is_dir, size)] folders first; folder size = sum of its tree."""
    rows = []
    for e in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        try:
            isdir = e.is_dir()
            rows.append((e.name, isdir, tree_size(e)[0] if isdir else e.stat().st_size))
        except OSError:
            continue
        if len(rows) >= limit:
            break
    return rows


def find_source(name: str) -> Path | None:
    """A full path, or a file/folder name found in Downloads, Desktop, Documents."""
    name = (name or "").strip().strip('"')
    if not name:
        return None
    p = Path(name).expanduser()
    if p.is_absolute() and p.exists():
        return p
    home = Path.home()
    for base in ("Downloads", "Desktop", "Documents"):
        c = home / base / name
        if c.exists():
            return c
    low = name.lower()
    for base in ("Downloads", "Desktop", "Documents"):
        try:
            for e in (home / base).iterdir():
                if e.name.lower() == low or (low in e.name.lower() and len(low) >= 3):
                    return e
        except OSError:
            pass
    return None


def unique_target(dest_dir: Path, name: str) -> Path:
    t = dest_dir / name
    i = 1
    while t.exists():
        stem, suf = (t.stem, t.suffix) if not (dest_dir / name).is_dir() else (name, "")
        t = dest_dir / f"{stem} ({i}){suf}"
        i += 1
    return t


def backup_dir(label: str, now: dt.datetime | None = None) -> Path:
    safe = "".join(c for c in label if c not in '<>:"/\\|?*').strip() or "USB"
    return Path.home() / "Documents" / "USB Backups" / f"{safe} {(now or dt.datetime.now()):%Y-%m-%d}"


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(text)
        except Exception:
            pass


def _finish(player, title: str, text: str) -> None:
    _log(player, text)
    try:
        from core import addons
        addons.notice(title, text, "info")
    except Exception:
        pass


def _copy_tree(src: Path, dst: Path) -> int:
    """Copy src (file or folder) to dst; returns files copied, skipping unreadable ones."""
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return 1
    n = 0
    for root, _dirs, names in os.walk(src):
        rel = Path(root).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in names:
            try:
                shutil.copy2(Path(root) / f, dst / rel / f)
                n += 1
            except OSError:
                pass
    return n


def _bg_copy(src: Path, dst: Path, title: str, player) -> None:
    try:
        n = _copy_tree(src, dst)
        _finish(player, title, f"Copied {n} file{'s' if n != 1 else ''} to {dst}.")
    except Exception as e:
        _finish(player, title, f"Copy to {dst} failed: {str(e)[:120]}")


def _drive_arg(parameters: dict) -> str:
    return str(parameters.get("drive") or "")


def _a_list(parameters, player):
    drives = list_drives()
    if not drives:
        return outcome.done("usb_list", drives="none", note="no USB drive is plugged in")
    return outcome.done("usb_list", count=len(drives), drives=outcome.untrusted(
        "drive labels", "; ".join(describe(d) for d in drives)))


def _need_drive(parameters):
    drives = list_drives()
    if not drives:
        return None, outcome.failed("usb", "no USB drive is plugged in")
    d = pick_drive(drives, _drive_arg(parameters))
    if d is None:
        return None, outcome.ask("usb", "Which drive? " + ", ".join(describe(x) for x in drives))
    return d, None


def _a_contents(parameters, player):
    d, err = _need_drive(parameters)
    if err:
        return err
    root = Path(d["mount"])
    sub = str(parameters.get("path") or "").strip().strip("\\/")
    target = root / sub if sub else root
    if not target.is_dir():
        return outcome.failed("usb_contents", f"no folder called {sub} on {d['letter']}")
    rows = top_listing(target)
    total, files = tree_size(target)
    text = "\n".join(f"{'[dir] ' if isdir else ''}{n}  {fmt_size(s)}" for n, isdir, s in rows) or "(empty)"
    if player:
        try:
            player.show_content(f"{d['label']} {sub}".strip(), text)
        except Exception:
            pass
    return outcome.done("usb_contents", drive=d["letter"], folder=sub or "top level", items=len(rows),
                        total=fmt_size(total), files=files, listing=outcome.untrusted("file names on the drive", text))


def _a_copy(parameters, player):
    d, err = _need_drive(parameters)
    if err:
        return err
    name = str(parameters.get("source") or "")
    if not name:
        return outcome.ask("usb_copy", "Which file or folder should I copy to the USB?")
    src = find_source(name)
    if src is None:
        return outcome.failed("usb_copy", f"couldn't find {name} in Downloads, Desktop or Documents")
    need = tree_size(src)[0]
    if need > d["free"]:
        return outcome.failed("usb_copy", f"not enough room: needs {fmt_size(need)}, {d['letter']} has {fmt_size(d['free'])} free")
    root = Path(d["mount"])
    dst = unique_target(root, src.name)
    threading.Thread(target=_bg_copy, args=(src, dst, "USB copy", player), daemon=True).start()
    return outcome.started("usb_copy", item=src.name, to=d["letter"], size=fmt_size(need),
                           note="a notice appears when it finishes")


def _a_backup(parameters, player):
    d, err = _need_drive(parameters)
    if err:
        return err
    return _start_backup(d, player)


def _start_backup(d: dict, player) -> str:
    src = Path(d["mount"])
    used = max(0, d["total"] - d["free"])
    dst = backup_dir(d["label"])
    base = dst.parent
    base.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(base).free
    if used > free:
        return outcome.failed("usb_backup", f"not enough room on this PC: the drive holds {fmt_size(used)}, "
                              f"{fmt_size(free)} free")
    dst = unique_target(base, dst.name)
    threading.Thread(target=_bg_copy, args=(src, dst, "USB backup", player), daemon=True).start()
    return outcome.started("usb_backup", drive=d["letter"], to=str(dst), size=fmt_size(used),
                           note="a notice appears when it finishes")


def _poll(stop: threading.Event, player) -> None:
    while not stop.wait(POLL_SECONDS):
        try:
            state = _load()
            fresh = new_drives(state.get("seen", []), list_drives())
            for d in fresh:
                state.setdefault("seen", []).append(d["serial"])
                _save(state)
                try:
                    from core import addons
                    label = outcome.untrusted("drive label", describe(d))
                    addons.notify("USB drive plugged in", describe(d),
                                  f"A new USB drive was just plugged in: {label}. Tell the user and offer to list "
                                  "what's on it or back it up.", kind="info")
                except Exception:
                    pass
        except Exception:
            pass


def _start_watch(player) -> None:
    with _lock:
        if _watch["stop"] is not None:
            return
        stop = threading.Event()
        _watch["stop"] = stop
    state = _load()
    seen = set(state.get("seen", []))
    try:
        seen.update(d["serial"] for d in list_drives())   # what's plugged in now isn't "new"
    except Exception:
        pass
    state["seen"] = sorted(seen)
    _save(state)
    threading.Thread(target=_poll, args=(stop, player), daemon=True).start()


def _a_watch_on(parameters, player):
    if not WINDOWS:
        return outcome.failed("usb_watch", "USB watching is built for Windows")
    st = _load()
    st["on"] = True
    _save(st)
    _start_watch(player)
    return outcome.done("usb_watch_on", polls_every=f"{POLL_SECONDS}s", note="I'll tell you when a new USB drive is plugged in")


def _a_watch_off(parameters, player):
    st = _load()
    st["on"] = False
    _save(st)
    with _lock:
        s, _watch["stop"] = _watch["stop"], None
    if s:
        s.set()
    return outcome.done("usb_watch_off")


def _a_status(parameters, player):
    return outcome.done("usb_status", watching=bool(_watch["stop"]), known_drives=len(_load().get("seen", [])),
                        plugged_in=len(list_drives()))


def _resume() -> None:
    try:
        if WINDOWS and _load().get("on"):
            _start_watch(None)
    except Exception:
        pass


PLUGIN = {
    "name": "usb_watch",
    "description": (
        "USB flash drives / removable drives: list what's plugged in (letter, label, size, free), show what's on one "
        "(top-level listing + total size, or one folder via path), copy a file or folder onto it (source = full path "
        "or a name in Downloads/Desktop/Documents; refused if it won't fit), back the whole drive up to "
        "Documents/USB Backups/<label> <date> (background, a notice when done), and watch on/off: tell the user when "
        "a new drive is plugged in and offer to list or back it up. Ejecting a drive is NOT here: use pc_care's "
        "'eject' action."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "contents", "copy", "backup", "watch_on", "watch_off", "status"]},
            "drive": {"type": "STRING", "description": "Drive letter or label, if more than one is plugged in"},
            "path": {"type": "STRING", "description": "contents: a folder on the drive"},
            "source": {"type": "STRING", "description": "copy: file/folder path or name"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "USB drives: list, browse, copy to, back up, notice on plug-in.",
}

_ACTIONS = {"list": _a_list, "contents": _a_contents, "copy": _a_copy, "backup": _a_backup,
            "watch_on": _a_watch_on, "watch_off": _a_watch_off, "status": _a_status}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "list")
    try:
        fn = _ACTIONS.get(action)
        if fn is None:
            return outcome.failed("usb_watch", f"unknown action {action}")
        return fn(parameters or {}, player)
    except Exception as e:
        return outcome.failed(f"usb_{action}", str(e)[:160])


_resume()
