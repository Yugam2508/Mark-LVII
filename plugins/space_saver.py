"""
plugins/space_saver.py — "my disk is full, free up some space" / "what's taking up space?".

    "What's taking up space?" / "my disk is full"    action=scan   (background, ~60 s, then a report on screen)
    "Show the last disk report"                      action=report
    "Delete the old installers"                      action=clean what=old_installers
    "Clear the temp files"                           action=clean what=temp
    "Clear the pip / npm caches"                     action=clean what=caches
    "Delete big file number 2"                       action=clean what=file number=2
    "How much space is left on each drive?"          action=drives

A scan lists (read-only): the biggest folders one level under Downloads, Documents, Videos, Desktop, Pictures
and AppData\\Local; files over 500 MB in the profile; installers in Downloads older than 30 days
(.exe .msi .zip .iso .dmg); temp files older than 7 days (%TEMP% and Windows\\Temp); pip / npm caches.
The result is saved in CONFIG_DIR/space_saver.json so "delete file 2" can refer to it.

Deleting ALWAYS puts a CONFIRM on the HUD with the count and total size (core/confirm.py). Installers and big
files go to the Recycle Bin (so the space is only freed when it is emptied); temp files and the regenerable
pip / npm caches are deleted directly, skipping anything locked. Nothing under Documents, Desktop, Pictures or
Videos is ever deleted, nothing outside the profile except Windows\\Temp, and symlinks / junctions are never
followed. Freed space is measured with shutil.disk_usage before and after.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import stat
import sys
import threading
import time
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")

BIG_FILE_BYTES = 500 * 1024 * 1024
INSTALLER_AGE_DAYS = 30
TEMP_AGE_DAYS = 7
INSTALLER_EXT = (".exe", ".msi", ".zip", ".iso", ".dmg")
SCAN_BUDGET_S = 60.0
CLEAN_LIST_BUDGET_S = 6.0
PROTECTED = ("documents", "desktop", "pictures", "videos")     # list only, never delete
SCAN_FOLDERS = ("Downloads", "Documents", "Videos", "Desktop", "Pictures", "AppData\\Local")
_REPARSE = 0x400

_scan_lock = threading.Lock()
_scanning = [False]


# ─────────────────────────────────────────────────────────────────────────────
#  Small pure helpers
# ─────────────────────────────────────────────────────────────────────────────
def _file() -> Path:
    from memory.config_manager import CONFIG_DIR
    return Path(CONFIG_DIR) / "space_saver.json"


def human(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def profile_dir() -> Path:
    p = os.environ.get("USERPROFILE")
    return Path(p) if p else Path.home()


def local_appdata(profile: Path) -> Path:
    p = os.environ.get("LOCALAPPDATA")
    return Path(p) if p else profile / "AppData" / "Local"


def temp_dirs() -> list[Path]:
    out = []
    t = os.environ.get("TEMP") or os.environ.get("TMP")
    if t:
        out.append(Path(t))
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or "C:\\Windows"
    out.append(Path(root) / "Temp")
    seen, res = set(), []
    for d in out:
        k = os.path.normcase(str(d))
        if k not in seen:
            seen.add(k)
            res.append(d)
    return res


def cache_dirs(profile: Path) -> list[Path]:
    la = local_appdata(profile)
    ra = os.environ.get("APPDATA")
    roaming = Path(ra) if ra else profile / "AppData" / "Roaming"
    return [la / "pip" / "Cache", la / "npm-cache", roaming / "npm-cache"]


def is_link(entry_path: str, st=None) -> bool:
    """Symlink or Windows junction / other reparse point: never followed."""
    try:
        st = st or os.lstat(entry_path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def inside(path: Path | str, root: Path | str) -> bool:
    a = os.path.normcase(os.path.abspath(str(path)))
    b = os.path.normcase(os.path.abspath(str(root)))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def is_protected(path: Path | str, profile: Path) -> bool:
    for name in PROTECTED:
        if inside(path, profile / name.capitalize()):
            return True
    # case-insensitive fallback for odd-cased folders
    try:
        rel = os.path.relpath(os.path.abspath(str(path)), os.path.abspath(str(profile)))
        first = rel.replace("\\", "/").split("/")[0].lower()
        return first in PROTECTED
    except ValueError:
        return False


def shfile_path_list(paths) -> str:
    """The pFrom string for SHFileOperationW: each path NUL-terminated, plus one final NUL."""
    return "".join(str(p) + "\0" for p in paths) + "\0"


def walk_files(root: Path, deadline: float):
    """Yield (path, size, mtime) for every file under root, never entering links.
    Stops quietly at the deadline; sets .truncated on the generator's owner via the 'truncated' sentinel."""
    stack = [str(root)]
    while stack:
        if time.monotonic() > deadline:
            yield None
            return
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if is_link(e.path, st):
                            continue
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(e.path)
                        elif stat.S_ISREG(st.st_mode):
                            yield (e.path, st.st_size, st.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue


def tree_size(root: Path, deadline: float, big: list | None = None, min_big: int | None = None):
    """(total bytes, truncated). Records files >= min_big into `big` as (path, size)."""
    total = 0
    min_big = BIG_FILE_BYTES if min_big is None else min_big
    for item in walk_files(root, deadline):
        if item is None:
            return total, True
        path, size, _ = item
        total += size
        if big is not None and size >= min_big:
            big.append((path, size))
    return total, False


def old_installers(profile: Path, now: float, deadline: float):
    """Installer-type files directly in Downloads older than 30 days: [(path, size)]."""
    out = []
    d = profile / "Downloads"
    age = INSTALLER_AGE_DAYS * 86400
    try:
        with os.scandir(d) as it:
            for e in it:
                if time.monotonic() > deadline:
                    break
                try:
                    if not e.name.lower().endswith(INSTALLER_EXT):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if is_link(e.path, st) or not stat.S_ISREG(st.st_mode):
                        continue
                    if now - st.st_mtime >= age:
                        out.append((e.path, st.st_size))
                except OSError:
                    continue
    except OSError:
        pass
    return out


def old_temp(dirs, now: float, deadline: float):
    """Temp files older than 7 days: [(path, size)]."""
    out = []
    age = TEMP_AGE_DAYS * 86400
    for d in dirs:
        for item in walk_files(Path(d), deadline):
            if item is None:
                return out
            path, size, mtime = item
            if now - mtime >= age:
                out.append((path, size))
    return out


def cache_files(dirs, deadline: float):
    """Every file in the known safe caches that exist: [(path, size)]."""
    out = []
    for d in dirs:
        if not Path(d).is_dir() or is_link(str(d)):
            continue
        for item in walk_files(Path(d), deadline):
            if item is None:
                return out
            out.append((item[0], item[1]))
    return out


def total(items) -> int:
    return sum(s for _, s in items)


def format_report(data: dict) -> str:
    lines = []
    fl = data.get("free")
    if fl:
        lines.append(f"Free on system drive: {human(fl[0])} of {human(fl[1])}")
    lines.append("")
    lines.append("Biggest folders:")
    for f in data.get("folders", [])[:12]:
        lines.append(f"  {human(f['bytes']):>9}  {f['path']}")
    if not data.get("folders"):
        lines.append("  (none found)")
    lines.append("")
    lines.append(f"Files over {BIG_FILE_BYTES // (1024 * 1024)} MB:")
    for i, f in enumerate(data.get("big_files", []), 1):
        lines.append(f"  {i}. {human(f['bytes']):>9}  {f['path']}")
    if not data.get("big_files"):
        lines.append("  (none)")
    lines.append("")
    for key, label in (("installers", f"Old installers in Downloads (>{INSTALLER_AGE_DAYS} days)"),
                       ("temp", f"Temp files older than {TEMP_AGE_DAYS} days"),
                       ("caches", "Known caches (pip, npm)")):
        c = data.get(key) or {"count": 0, "bytes": 0}
        lines.append(f"{label}: {c['count']} files, {human(c['bytes'])}")
    if data.get("truncated"):
        lines.append("")
        lines.append("(The time budget ran out, so some sizes are lower bounds.)")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
#  Scan
# ─────────────────────────────────────────────────────────────────────────────
def build_scan(profile: Path, now: float, budget: float = SCAN_BUDGET_S, temp=None, caches=None) -> dict:
    start = time.monotonic()
    deadline = start + budget
    truncated = False
    big: list = []
    folders = []
    walked: set = set()
    for rel in SCAN_FOLDERS:
        base = profile.joinpath(*rel.split("\\"))
        try:
            kids = [e.path for e in os.scandir(base) if not is_link(e.path)]
        except OSError:
            continue
        for kid in kids:
            if time.monotonic() > deadline:
                truncated = True
                break
            kp = Path(kid)
            if kp.is_dir():
                size, cut = tree_size(kp, deadline, big)
                truncated |= cut
            else:
                try:
                    size = os.lstat(kid).st_size
                except OSError:
                    continue
                if size >= BIG_FILE_BYTES:
                    big.append((kid, size))
            walked.add(os.path.normcase(kid))
            folders.append({"path": kid, "bytes": size})
    # installers / temp / caches before the open-ended big-file walk
    inst = old_installers(profile, now, deadline)
    tmp = old_temp(temp if temp is not None else temp_dirs(), now, deadline)
    cch = cache_files(caches if caches is not None else cache_dirs(profile), deadline)
    # the rest of the profile, for big files only
    try:
        for e in os.scandir(profile):
            if time.monotonic() > deadline:
                truncated = True
                break
            if is_link(e.path):
                continue
            name = e.name.lower()
            if e.is_dir(follow_symlinks=False):
                if name in ("downloads", "documents", "videos", "desktop", "pictures"):
                    continue            # already walked one level down
                if name == "appdata":
                    for sub in os.scandir(e.path):
                        if sub.name.lower() == "local" or is_link(sub.path):
                            continue
                        _, cut = tree_size(Path(sub.path), deadline, big)
                        truncated |= cut
                    continue
                _, cut = tree_size(Path(e.path), deadline, big)
                truncated |= cut
            elif e.is_file(follow_symlinks=False):
                st = e.stat(follow_symlinks=False)
                if st.st_size >= BIG_FILE_BYTES:
                    big.append((e.path, st.st_size))
    except OSError:
        pass
    if time.monotonic() > deadline:
        truncated = True
    seen, big_u = set(), []
    for p, s in sorted(big, key=lambda x: -x[1]):
        if p not in seen:
            seen.add(p)
            big_u.append({"path": p, "bytes": s})
    folders.sort(key=lambda f: -f["bytes"])
    try:
        du = shutil.disk_usage(str(profile))
        free = [du.free, du.total]
    except OSError:
        free = None
    return {
        "at": now, "free": free, "folders": folders[:15], "big_files": big_u[:15],
        "installers": {"count": len(inst), "bytes": total(inst)},
        "temp": {"count": len(tmp), "bytes": total(tmp)},
        "caches": {"count": len(cch), "bytes": total(cch)},
        "truncated": truncated,
    }


def load_last() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_last(data: dict) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def _show(player, title: str, text: str) -> None:
    try:
        if player is not None:
            player.show_content(title, text)
    except Exception:
        pass


def _scan_job(player) -> None:
    try:
        data = build_scan(profile_dir(), time.time())
        try:
            save_last(data)
        except Exception:
            pass
        report = format_report(data)
        _show(player, "Disk space report", report)
        try:
            from core import addons
            c = data
            summary = (f"{human(c['installers']['bytes'] + c['temp']['bytes'] + c['caches']['bytes'])} "
                       f"can be cleared safely; {len(c['big_files'])} big files found.")
            addons.notify(
                "Disk space report ready", summary,
                "Tell the user the disk space scan finished: " + summary +
                " The details are on screen; offer to clear old installers, temp files or caches.",
                kind="info")
        except Exception:
            pass
    except Exception as e:
        try:
            from core import addons
            addons.notice("Disk space scan failed", str(e)[:200], "warning")
        except Exception:
            pass
    finally:
        with _scan_lock:
            _scanning[0] = False


# ─────────────────────────────────────────────────────────────────────────────
#  Deleting
# ─────────────────────────────────────────────────────────────────────────────
def recycle(paths) -> bool:
    """Move paths to the Recycle Bin via SHFileOperationW. True when the API reports success."""
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 0
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    # A real buffer, not a str: assigning a str to an LPCWSTR field may stop at the first NUL,
    # and pFrom is a NUL-separated list that must end in two NULs.
    from_buf = ctypes.create_unicode_buffer(shfile_path_list(paths))
    op.pFrom = ctypes.cast(from_buf, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


def _delete_direct(paths):
    n = 0
    for p in paths:
        try:
            if is_link(p):
                continue
            os.remove(p)
            n += 1
        except OSError:
            continue          # locked or gone
    return n


def _delete_recycle(paths):
    n = 0
    for i in range(0, len(paths), 50):
        batch = [p for p in paths[i:i + 50] if os.path.isfile(p) and not is_link(p)]
        if not batch:
            continue
        try:
            recycle(batch)
        except Exception:
            pass
        n += sum(1 for p in batch if not os.path.exists(p))
    return n


def _freed_report(action: str, path_count: int, deleted: int, before: int, after: int, how: str):
    freed = max(0, after - before)
    facts = dict(files_requested=path_count, files_removed=deleted, freed=human(freed), method=how)
    if deleted == 0:
        return outcome.failed(action, "nothing could be deleted (files locked or already gone)", **facts)
    if how == "recycle_bin":
        facts["note"] = "in the Recycle Bin; space is freed when it is emptied"
    if deleted < path_count:
        facts["skipped"] = path_count - deleted
    return outcome.done(action, **facts)


def _disk_free(profile: Path) -> int:
    try:
        return shutil.disk_usage(str(profile)).free
    except OSError:
        return 0


def _gate(action: str, title: str, items, how: str, profile: Path) -> str:
    from core import confirm
    items = [(p, s) for p, s in items]
    if not items:
        return outcome.done(action, count=0, note="nothing to clean")
    paths = [p for p, _ in items]
    names = ", ".join(os.path.basename(p) for p in paths[:4])
    where = "to the Recycle Bin" if how == "recycle_bin" else "permanently"
    detail = f"{len(paths)} file(s), {human(total(items))}, deleted {where}. e.g. {names}"

    def go() -> str:
        before = _disk_free(profile)
        n = _delete_recycle(paths) if how == "recycle_bin" else _delete_direct(paths)
        return _freed_report(action, len(paths), n, before, _disk_free(profile), how)

    return confirm.request(f"space_saver_{action}", title, detail, go)


def clean(parameters: dict, profile: Path, now: float) -> str:
    what = str(parameters.get("what") or "").lower().replace(" ", "_")
    deadline = time.monotonic() + CLEAN_LIST_BUDGET_S
    if what in ("old_installers", "installers"):
        items = old_installers(profile, now, deadline)
        items = [(p, s) for p, s in items if not is_protected(p, profile)]
        return _gate("clean_installers", "Delete old installers", items, "recycle_bin", profile)
    if what in ("temp", "temp_files"):
        return _gate("clean_temp", "Delete old temp files", old_temp(temp_dirs(), now, deadline), "direct", profile)
    if what in ("caches", "cache"):
        return _gate("clean_caches", "Clear pip / npm caches", cache_files(cache_dirs(profile), deadline),
                     "direct", profile)
    if what == "file":
        try:
            n = int(parameters.get("number"))
        except (TypeError, ValueError):
            return outcome.ask("clean_file", "Which file number from the big-files list?")
        big = load_last().get("big_files", [])
        if not (1 <= n <= len(big)):
            return outcome.failed("clean_file", "no such number in the last scan; run a scan first", number=n)
        path = big[n - 1]["path"]
        if not inside(path, profile) or is_protected(path, profile):
            return outcome.failed("clean_file", "that file is in Documents, Desktop, Pictures, Videos or outside "
                                  "the user profile, so it is only listed, never deleted by this tool")
        try:
            st = os.lstat(path)
        except OSError:
            return outcome.failed("clean_file", "that file no longer exists")
        if is_link(path, st) or not stat.S_ISREG(st.st_mode):
            return outcome.failed("clean_file", "that is a link, not a regular file")
        return _gate("clean_file", "Delete a big file", [(path, st.st_size)], "recycle_bin", profile)
    return outcome.ask("clean", "What should I clean: old installers, temp files, caches, or a big file number?")


# ─────────────────────────────────────────────────────────────────────────────
#  Drives
# ─────────────────────────────────────────────────────────────────────────────
def drives_report() -> str:
    import psutil
    lines = []
    for part in psutil.disk_partitions(all=False):
        try:
            du = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue            # empty card reader, etc.
        lines.append(f"{part.mountpoint}: {human(du.free)} free of {human(du.total)} ({100 - du.percent:.0f}% free)")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "space_saver",
    "description": (
        "Free up disk space on this PC. scan = find what takes space (biggest folders, files over 500 MB, old "
        "installers in Downloads, old temp files, pip/npm caches) in the background and show a report. clean = "
        "delete old_installers, temp, caches, or a big file by its number from the last scan (always asks the "
        "user to confirm first; never deletes in Documents/Desktop/Pictures/Videos). drives = free space per "
        "drive. report = show the last scan again."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["scan", "report", "clean", "drives"]},
            "what": {"type": "STRING", "enum": ["old_installers", "temp", "caches", "file"],
                     "description": "For clean"},
            "number": {"type": "INTEGER", "description": "For clean what=file: its number in the big-files list"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Disk space: scan for what is big/old, clean installers/temp/caches (confirmed), per-drive free space.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "scan").lower()
    try:
        if action == "drives":
            text = drives_report()
            if not text:
                return outcome.failed("drives", "no drives could be read")
            _show(player, "Drives", text)
            return outcome.done("drives", report=text.replace("\n", "; "))
        if not WINDOWS:
            return outcome.failed(action, "space_saver only works on Windows")
        if action == "report":
            data = load_last()
            if not data:
                return outcome.failed("report", "no scan has been done yet; run a scan first")
            text = format_report(data)
            _show(player, "Disk space report", text)
            return outcome.done("report", summary=outcome.untrusted("files", text))
        if action == "clean":
            return clean(parameters, profile_dir(), time.time())
        if action == "scan":
            with _scan_lock:
                if _scanning[0]:
                    return outcome.started("scan", note="already running")
                _scanning[0] = True
            threading.Thread(target=_scan_job, args=(player,), daemon=True, name="space-scan").start()
            return outcome.started("scan", budget_seconds=int(SCAN_BUDGET_S))
        return outcome.failed(action, "unknown action")
    except Exception as e:
        return outcome.failed(action, f"{type(e).__name__}: {e}")
