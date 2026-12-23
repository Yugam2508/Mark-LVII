"""
core/phone_files.py — files between this PC and the linked phone, both ways.

PC to phone:   send(path) puts the file on offer under a random id and tells the phone, which fetches it over
               the same signed-in link (GET /api/drop/<id>, dashboard/server.py) and saves it in its Downloads.
               With no phone linked it waits in memory/phone_outbox.json and goes when the phone is back.
               Files put in "Downloads/JARVIS To Phone" go by themselves (moved to "Sent" there).
               When the phone is linked to the hub instead, they go through it (core/home/phone_relay.py).
Phone to PC:   the phone uploads (POST /api/upload); received() is told, shows a card and lets the conversation
               know, so "open that" and "summarise what I just sent" work.

Nothing is opened or run because it arrived. core/path_guard.py decides what may leave, also for the folder,
and is asked again at the moment the phone fetches it. File names come from outside, so the model sees them as data.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

from core import path_guard

OUTBOX = Path(__file__).resolve().parent.parent / "memory" / "phone_outbox.json"
ABILITY = "receive_file"
OFFER_SECONDS = 6 * 3600
WAIT_SECONDS = 7 * 86400            # how long a file waits for the phone
MAX_MB = 2000
MAX_WAITING = 50
BIG = 8 * 1024 * 1024
RECENT_SECONDS = 15 * 60            # "that file" still means the one that just arrived
_WATCH_SECONDS = 4.0
_ZIP_PREFIX = "jarvis-to-phone-"

_lock = threading.RLock()
_offers: dict[str, dict] = {}       # id -> {"path", "until"}
_got: list[dict] = []               # what the phone sent, newest last: {"path", "name", "size", "at"}
_watching = False
_delivering = threading.Lock()


# ── what may go ──────────────────────────────────────────────────────────────

def why_not(path: Path) -> str:
    if not path.exists():
        return "it isn't there any more"
    bad = path_guard.why_not(path)
    if bad:
        return bad
    if path.is_file() and path.stat().st_size > MAX_MB * 1024 * 1024:
        return f"it is larger than {MAX_MB} MB"
    return ""


def _zip(folder: Path) -> Path:
    """A folder goes as one zip, without the files path_guard keeps here."""
    import zipfile
    files, total = [], 0
    for p in sorted(folder.rglob("*")):
        if p.is_symlink() or not p.is_file() or path_guard.why_not(p):
            continue
        total += p.stat().st_size
        if total > MAX_MB * 1024 * 1024 or len(files) >= 20000:
            raise ValueError(f"the folder is larger than {MAX_MB} MB")
        files.append(p)
    if not files:
        raise ValueError("there is nothing in that folder to send")
    out = Path(tempfile.mkdtemp(prefix=_ZIP_PREFIX)) / f"{folder.name or 'folder'}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
        for p in files:
            z.write(p, p.relative_to(folder.parent))
    return out


# ── on offer ─────────────────────────────────────────────────────────────────

def offer(path: Path, name: str = "") -> dict:
    """`name`: this is the hub passing on a file of another PC, which has checked that it may leave."""
    now = time.time()
    with _lock:
        for k in [k for k, v in _offers.items() if v["until"] < now]:
            del _offers[k]
        fid = secrets.token_urlsafe(24)
        _offers[fid] = {"path": str(path), "until": now + OFFER_SECONDS, "checked": bool(name)}
    return {"id": fid, "name": name or path.name, "size": path.stat().st_size}


def offered(fid: str) -> Path | None:
    """The file behind an id, if it is still on offer and still allowed to leave."""
    with _lock:
        o = _offers.get(str(fid or ""))
    if not o or o["until"] < time.time():
        return None
    p = Path(o["path"])
    return p if p.is_file() and (o["checked"] or not why_not(p)) else None


# ── PC to phone ──────────────────────────────────────────────────────────────

def _link():
    from core import addons
    return getattr(addons.assistant(), "_dashboard", None)


def linked() -> bool:
    return bool(_phone())


def _here() -> bool:
    d = _link()
    return bool(d is not None and d.phone_info())


def _phone() -> dict | None:
    """The phone linked here, or else the one linked to the hub."""
    if _here():
        return _link().phone_info()
    from core.home import phone_relay
    return phone_relay.phone_info()


def _can() -> bool:
    info = _phone()
    return bool(info and ABILITY in info["abilities"])


def _read_outbox() -> list[dict]:
    try:
        rows = json.loads(OUTBOX.read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict) and r.get("path")
                and time.time() - float(r.get("at", 0)) < WAIT_SECONDS]
    except (OSError, ValueError, TypeError):
        return []


def _write_outbox(rows: list[dict]) -> None:
    OUTBOX.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUTBOX.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows[-MAX_WAITING:]), encoding="utf-8")
    os.replace(tmp, OUTBOX)


def waiting() -> list[str]:
    with _lock:
        return [Path(r["path"]).name for r in _read_outbox()]


def _hand_over(path: Path) -> dict:
    """Tell the phone to fetch it. Returns the phone's answer; raises when the link failed."""
    if _here():
        r = _link().call_phone_sync(ABILITY, offer(path), 30.0)
    else:
        from core.home import phone_relay
        r = phone_relay.send(path)
    if not r.get("ok"):
        raise ValueError(r.get("text") or "the phone wouldn't take it")
    return r


def send(path: Path | str) -> tuple[str, str]:
    """('sent' | 'coming' | 'waiting', detail). Raises ValueError with the reason when it can't go."""
    p = Path(path).expanduser()
    bad = why_not(p)
    if bad:
        raise ValueError(bad)
    if p.is_dir():
        p = _zip(p)
    if linked() and not _can():
        raise ValueError("the Jarvis app on the phone is too old for files; let it update first")
    if linked() and not _here() and p.stat().st_size > BIG:
        threading.Thread(target=_in_background, args=(p,), daemon=True, name="phone_files_big").start()
        return "coming", ""
    if linked():
        try:
            r = _hand_over(p)
            return ("sent" if (r.get("data") or {}).get("saved") else "coming"), str(r.get("text") or "")
        except (RuntimeError, TimeoutError, OSError):
            pass                                    # the link dropped just now: it waits like the others
    _wait(p)
    return "waiting", ""


def _wait(p: Path) -> None:
    with _lock:
        rows = [r for r in _read_outbox() if r["path"] != str(p)]
        _write_outbox(rows + [{"path": str(p), "at": time.time()}])


def _in_background(p: Path) -> None:
    """A large file first travels to the hub, which takes longer than anyone waits for an answer."""
    try:
        _hand_over(p)
    except (RuntimeError, TimeoutError, OSError):
        _wait(p)
    except ValueError as e:
        from core import addons
        addons.notice("NOT SENT TO YOUR PHONE", f"{p.name}: {e}", "warn")


def deliver() -> int:
    """The phone just linked: hand over what was waiting. Returns how many went."""
    if not _delivering.acquire(blocking=False):
        return 0
    went = 0
    try:
        with _lock:
            rows = _read_outbox()
        if not rows or not _can():
            return 0
        for r in rows:
            p = Path(r["path"])
            if why_not(p):
                _drop(r)
                continue
            try:
                _hand_over(p)
                went += 1
            except ValueError as e:
                print(f"[PhoneFiles] {p.name}: {e}")
            except Exception:
                break                               # gone again: the rest keeps waiting
            _drop(r)
    finally:
        _delivering.release()
    return went


def _drop(row: dict) -> None:
    with _lock:
        _write_outbox([r for r in _read_outbox() if r != row])


def on_phone_linked() -> None:
    def later():
        time.sleep(2)
        try:
            deliver()
        except Exception as e:
            print(f"[PhoneFiles] {type(e).__name__}: {e}")
    threading.Thread(target=later, daemon=True, name="phone_files").start()


def _clean_zips() -> None:
    for old in Path(tempfile.gettempdir()).glob(f"{_ZIP_PREFIX}*"):
        try:
            if time.time() - old.stat().st_mtime > WAIT_SECONDS + 86400:
                shutil.rmtree(old)
        except OSError:
            pass


# ── the folder that sends by itself ──────────────────────────────────────────

def folder() -> Path:
    return Path.home() / "Downloads" / "JARVIS To Phone"


def _sizes(d: Path) -> dict[Path, tuple]:
    out = {}
    for p in d.iterdir():
        if p.is_file() and not p.is_symlink() and not p.name.startswith((".", "~$")) and p.name.lower() != "desktop.ini" \
                and p.suffix.lower() not in (".tmp", ".part", ".crdownload"):
            s = p.stat()
            out[p] = (s.st_size, s.st_mtime)
    return out


def sweep(d: Path, before: dict) -> dict:
    """One look at the folder: a file that hasn't changed since the last look goes. Returns this look."""
    now = _sizes(d)
    if linked() and not _can():
        return now                                  # an app too old for files: leave them where they are
    for p, s in list(now.items()):
        if before.get(p) != s:
            continue                                # new, or still being written
        try:
            done = d / "Sent"
            done.mkdir(exist_ok=True)
            to, n = done / p.name, 2
            while to.exists():
                to, n = done / f"{p.stem} ({n}){p.suffix}", n + 1
            if why_not(p):
                continue
            shutil.move(str(p), str(to))
            send(to)
            now.pop(p, None)
        except (OSError, ValueError) as e:
            print(f"[PhoneFiles] {p.name}: {e}")
    return now


def start() -> None:
    global _watching
    if _watching:
        return
    _watching = True

    def loop():
        seen: dict = {}
        _clean_zips()
        while True:
            time.sleep(_WATCH_SECONDS)
            try:
                d = folder()
                seen = sweep(d, seen) if d.is_dir() else {}
            except Exception as e:
                print(f"[PhoneFiles] {type(e).__name__}: {e}")
    threading.Thread(target=loop, daemon=True, name="phone_files_folder").start()


# ── phone to PC ──────────────────────────────────────────────────────────────

def size_text(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} KB"


def received(path: Path, size: int, fid: str = "") -> str:
    """A file from the phone is on disk. On the hub it may be for another PC: then 'coming' or 'waiting', else ''."""
    from core.home import phone_relay
    passed = phone_relay.keep(path, size, fid)
    if passed:
        return passed
    with _lock:
        _got.append({"path": str(path), "name": path.name, "size": size, "at": time.time()})
        del _got[:-30]
    try:
        from core import addons, outcome
        addons.notice("FROM YOUR PHONE", f"{path.name}  ({size_text(size)})\n{path.parent}", "info")
        a = addons.assistant()
        if a is not None and hasattr(a, "note_context"):
            a.note_context("[ALREADY DONE - no reply needed] The user sent this PC a file from their phone. It is "
                           "saved, not opened. phone_files can open it; file_processor can read it.\n"
                           + outcome.untrusted("filename", str(path)))
    except Exception as e:
        print(f"[PhoneFiles] not announced: {e}")
    return ""


def arrived(limit: int = 10) -> list[dict]:
    """What the phone sent since Jarvis started, newest first, as long as it is still there."""
    with _lock:
        rows = list(reversed(_got))
    return [r for r in rows if os.path.isfile(r["path"])][:limit]


def just_arrived() -> str:
    """The path of a file that came in the last few minutes, or ''."""
    rows = arrived(1)
    return rows[0]["path"] if rows and time.time() - rows[0]["at"] < RECENT_SECONDS else ""
