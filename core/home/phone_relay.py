"""
core/home/phone_relay.py — the phone is linked to the hub, and your other PCs use it from there.

The phone holds one link. When that is to the hub (the desktop, or a Raspberry Pi), a laptop asks the hub, over the
sealed link between your own computers (core/home/link.py):

    phone_info()            the hub's phone, as this PC last heard: {"name", "abilities"} or None
    send(path)              this PC -> hub -> the phone's Downloads
    keep(path, size, fid)   on the hub: a file came from the phone; is it for another PC? Then it waits there
    keep_text(text)         on a hub without a screen: text or a link shared from the phone, for the PC in use
    keep_lecture(body)      on a hub without a screen: a lecture recorded on the phone (plugins/lecture_notes.py)
    keep_talk(turns)        on the hub: "carry on at my PC", said to the phone, meant for another PC

Actions (messages, calls, contacts, photos...) go through link.phone(). Nothing about asking first changes: the question
"send this text to ...?" is asked by the tool, on the PC you are at, before the hub hears anything. The hub passes on
what the phone said it can do, except NOT_PASSED (it makes its own offer of a file).

A conversation moves with its last lines only: no sound passes through the hub. The phone, or the PC it moves to, does
its own listening from then on. Those lines are never written to the hub's disk.

Every PC looks at the hub every few seconds (`_look`): is a phone there, and is there a file for me? The hub never
connects to a PC. A file a PC asked for goes to that PC (the phone puts its name in the upload's id). One that was
shared from the phone goes to the PC in use when the hub has no desk of its own (core/box.py), and otherwise stays on
the hub, as before. Files wait for a week, in cache/phone_relay on the hub. What an action answers is only passed on:
nothing of it is logged or written down.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from core import hub_role

NOT_PASSED = frozenset({"receive_file"})
LOOK_SECONDS = 4.0
FRESH_SECONDS = 45.0                # how long "the hub has a phone" stays true without hearing it again
PART = 1024 * 1024                  # one message
KEEP_SECONDS = 7 * 86400
KEEP_LECTURE = 90 * 86400           # the phone forgets it once the hub has it
TALK_SECONDS = 60.0                 # after that, nobody expects the PC to speak up any more
OFFER_SECONDS = 6 * 3600
LEAVE_FREE = 1024 ** 3              # the hub may run on a small card
MAX_WAIT = 90.0                     # an action on the phone (comparing fares opens apps)

FOLDER: Path | None = None          # tests point this at a temp folder
_lock = threading.RLock()
_hub: dict = {"at": 0.0, "phone": None}
_pcs: dict[str, dict] = {}          # on the hub: machine -> {"at", "idle"}
_talk: dict = {}                    # on the hub: a conversation on its way to a PC {"id", "turns", "until", "to"}
_started = False
_have: dict[str, float] = {}        # files fetched from the hub, in case it offers one again
_later: dict[str, float] = {}       # id -> when to try again after a failure
_fetching = threading.Lock()
_retry_at = 0.0


def _folder() -> Path:
    from memory.memory_manager import get_base_dir
    d = FOLDER or get_base_dir() / "cache" / "phone_relay"
    d.mkdir(parents=True, exist_ok=True)
    return d


def tag(machine: str) -> str:
    """A computer's name as the phone can put it in an upload's id (FileNames.queued in FileDrop.kt)."""
    return re.sub(r"[^a-z0-9-]", "-", str(machine).lower())[:40]


def _for(fid: str) -> str:
    return str(fid or "").partition("@")[2]


# ── the files waiting on the hub ─────────────────────────────────────────────
# Each is two files: <id>.json {"name", "size", "to", "at", "way": "pc" | "phone"} and <id>.bin.

_ID = re.compile(r"[A-Za-z0-9_-]{20,64}")


def _patient(do):
    """Windows refuses to read a file that is being replaced, and to replace one that is being read: a moment later
    it works."""
    for left in range(10, -1, -1):
        try:
            return do()
        except PermissionError:
            if not left:
                raise
            time.sleep(0.05)


def _row(fid: str) -> dict | None:
    if not _ID.fullmatch(str(fid or "")):
        return None
    try:
        d = json.loads(_patient(lambda: (_folder() / f"{fid}.json").read_text(encoding="utf-8")))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _put(fid: str, row: dict) -> None:
    p = _folder() / f"{fid}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(row), encoding="utf-8")
    _patient(lambda: tmp.replace(p))


def _bin(fid: str) -> Path:
    return _folder() / f"{fid}.bin"


def _drop(fid: str) -> None:
    for end in ("json", "bin"):
        try:
            (_folder() / f"{fid}.{end}").unlink(missing_ok=True)
        except OSError as e:                    # Windows, while the phone still reads it: the next tidy-up
            print(f"[PhoneRelay] {e}")


def _rows() -> dict[str, dict]:
    """What waits here, without what is too old."""
    def age(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:                         # a PC took it this very moment
            return 0
    out, now = {}, time.time()
    for p in sorted(_folder().glob("*.json"), key=age):
        row = _row(p.stem)
        if row is None or now - float(row.get("at") or 0) > (OFFER_SECONDS if row.get("way") != "pc" else
                                                            KEEP_LECTURE if row.get("lecture") else KEEP_SECONDS):
            _drop(p.stem)
        else:
            out[p.stem] = row
    return out


def _safe(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name).replace("\\", "/").rsplit("/", 1)[-1]).strip(". ")
    return name[-120:] or "file"


def _room(size: int) -> None:
    if shutil.disk_usage(_folder()).free - size < LEAVE_FREE:
        raise ValueError("the hub doesn't have enough free space for it")


# ── on the hub ───────────────────────────────────────────────────────────────

def _dashboard():
    from core import addons
    return getattr(addons.assistant(), "_dashboard", None)


def allowed(action: str) -> bool:
    """May another PC ask the phone linked here for this? What a link of its own would allow, as the phone lists it."""
    d = _dashboard()
    info = d.phone_info() if d is not None and hasattr(d, "phone_info") else None
    return action not in NOT_PASSED and bool(info) and action in (info.get("abilities") or ())


def keep(path: Path, size: int, fid: str = "") -> str:
    """A file from the phone landed on the hub. '' = it belongs here; 'coming' or 'waiting' = it is for another PC."""
    if not hub_role.is_hub():
        return ""
    to = _for(fid)
    if to == tag(hub_role.machine()) or (not to and not hub_role.is_box()):
        return ""
    new = secrets.token_urlsafe(24)
    try:
        shutil.move(str(path), str(_bin(new)))
        _put(new, {"name": path.name, "size": size, "to": to, "at": time.time(), "way": "pc"})
    except OSError as e:
        print(f"[PhoneRelay] kept here: {e}")
        if not path.exists() and _bin(new).exists():
            shutil.move(str(_bin(new)), str(path))
        return ""
    now = time.time()
    with _lock:
        there = [m for m, p in _pcs.items() if now - p["at"] < FRESH_SECONDS]
    return "coming" if (to in map(tag, there) if to else there) else "waiting"


def keep_text(text: str) -> bool:
    if not (hub_role.is_hub() and hub_role.is_box()):
        return False
    _put(secrets.token_urlsafe(24), {"name": "", "size": 0, "to": "", "at": time.time(), "way": "pc", "text": text})
    return True


def keep_lecture(d: dict) -> bool:
    """The same data as lecture_notes.from_phone(). True once it is on disk here."""
    if not (hub_role.is_hub() and hub_role.is_box()):
        return False
    if not str(d["words"]).strip() or float(d["started"]) <= 0:
        raise ValueError("not a recording")
    body = json.dumps(d, sort_keys=True).encode("utf-8")
    fid = hashlib.sha256(body).hexdigest()              # the phone sends it again when only the answer got lost
    if _row(fid) is None:
        _bin(fid).write_bytes(body)
        _put(fid, {"name": "lecture", "size": len(body), "to": "", "at": time.time(), "way": "pc", "lecture": True})
    return True


def _lines(turns) -> list[str]:
    return [t[:500] for t in (turns if isinstance(turns, list) else []) if isinstance(t, str) and t.strip()][-12:]


def keep_talk(turns) -> bool:
    """The user told the phone to carry on at their PC. True when that is another one than this."""
    if not hub_role.is_hub():
        return False
    now, idle = time.time(), 1e9
    if not hub_role.is_box():
        from plugins import phone_alerts
        idle = phone_alerts.idle_seconds()
    with _lock:
        on = {m: p["idle"] for m, p in _pcs.items() if now - p["at"] < FRESH_SECONDS}
        to = min(on, key=on.get, default="")
        if not hub_role.is_box() and (idle < 120 or not to or on[to] > 60):
            return False                            # they are at this one, or nobody is at another
        _talk.clear()
        if to:
            _talk.update(id=secrets.token_urlsafe(24), turns=_lines(turns) or _own_lines(), to=tag(to), until=now + TALK_SECONDS)
    if not to:
        from core import addons
        addons.notice("NO PC IS ON", "Turn on a PC and say it again, or carry on here.", "warn")
    return True


def _own_lines() -> list[str]:
    """What was said to the hub's own Jarvis, which the phone was talking to."""
    from core import addons, private_talk
    return _lines(private_talk.shareable(list(getattr(addons.assistant(), "_session_log", None) or [])[-12:]))


def move_talk(action: str, args: dict, answer: dict) -> dict:
    """The phone did take_over or hand_back for another PC: this hub's own Jarvis keeps up."""
    if not answer.get("ok"):
        return answer
    if action == "take_over":
        from core import addons
        a, turns = addons.assistant(), _lines(args.get("turns"))
        if turns and hasattr(a, "heard_on_phone"):          # the phone talks to this Jarvis from now on
            a.heard_on_phone(turns, where="another of their computers")
        return answer
    data = dict(answer.get("data") or {})
    return {**answer, "data": {**data, "turns": _lines(data.get("turns")) or _own_lines()}}


def _in_use(machine: str) -> bool:
    """Is this the PC the user is at? The one least idle among those that are on."""
    now = time.time()
    with _lock:
        on = {m: p["idle"] for m, p in _pcs.items() if now - p["at"] < FRESH_SECONDS}
    return on.get(machine, 1e9) <= min(on.values(), default=0.0)


def op_look(d: dict) -> dict:
    me = str(d.get("from") or "")[:60]
    with _lock:
        _pcs[me] = {"at": time.time(), "idle": float(d.get("idle") or 0)}
    dash = _dashboard()
    files = [{"id": i, "name": r["name"], "size": r["size"], **{k: r[k] for k in ("text", "lecture") if k in r}} for i, r in _rows().items()
             if r["way"] == "pc" and (r["to"] == tag(me) or (not r["to"] and _in_use(me)))]
    with _lock:
        if _talk and _talk["until"] > time.time() and _talk["to"] == tag(me):
            files.insert(0, {"id": _talk["id"], "talk": _talk["turns"]})
    return {"phone": dash.phone_info() if dash is not None and hasattr(dash, "phone_info") else None, "files": files[:20]}


def _mine(d: dict, way: str) -> tuple[str, dict]:
    fid, me = str(d.get("id") or ""), tag(d.get("from") or "")
    row = _row(fid)
    if row is None or row["way"] != way or row["to"] not in ("", me):
        raise ValueError("there is no such file")
    return fid, row


def op_get(d: dict) -> dict:
    fid, row = _mine(d, "pc")
    if not row["to"]:                               # one PC has started on it, so no other one does
        _put(fid, {**row, "to": tag(d.get("from") or "")})
    with open(_bin(fid), "rb") as f:
        f.seek(max(0, int(d.get("pos") or 0)))
        return {"raw": f.read(PART)}


def op_got(d: dict) -> dict:
    with _lock:
        if _talk and _talk["id"] == d.get("id"):
            _talk.clear()
            return {}
    try:
        _drop(_mine(d, "pc")[0])
    except ValueError:
        pass                                        # said twice
    return {}


def op_put(d: dict) -> dict:
    """A PC wants to send the phone a file: a place for it."""
    from core import phone_files
    size = int(d.get("size") or 0)
    if not 0 <= size <= phone_files.MAX_MB * 1024 * 1024:
        return {"no": f"it is larger than {phone_files.MAX_MB} MB"}
    try:
        _room(size)
    except ValueError as e:
        return {"no": str(e)}
    _rows()                                         # tidy up first
    fid = secrets.token_urlsafe(24)
    _bin(fid).touch()
    _put(fid, {"name": _safe(d.get("name")), "size": size, "to": tag(d.get("from") or ""), "at": time.time(), "way": "phone"})
    return {"id": fid}


def op_part(d: dict) -> dict:
    """The next piece. One that came twice (the answer got lost) is not added again."""
    fid, row = _mine(d, "phone")
    raw, at = d.get("raw") or b"", int(d.get("pos") or 0)
    with _lock:
        have = _bin(fid).stat().st_size
        if at == have and have + len(raw) <= row["size"]:
            with open(_bin(fid), "ab") as f:
                f.write(raw)
            have += len(raw)
    return {"have": have}


def op_go(d: dict) -> dict:
    """All of it is here: the phone may fetch it."""
    from core import phone_files
    fid, row = _mine(d, "phone")
    if _bin(fid).stat().st_size != row["size"]:
        return {"no": "the hub has only a part of it"}
    dash = _dashboard()
    if dash is None:
        raise RuntimeError("the hub's phone link isn't running")
    try:
        r = dash.call_phone_sync(phone_files.ABILITY, phone_files.offer(_bin(fid), row["name"]), 20.0)
    except Exception as e:
        _drop(fid)
        return {"gone": str(e)[:200]}
    if not r.get("ok") or (r.get("data") or {}).get("saved"):
        _drop(fid)                                  # otherwise the phone is still fetching it
    return {"answer": {"ok": bool(r.get("ok")), "text": str(r.get("text") or "")[:300], "data": r.get("data")}}


# ── on the other PCs ─────────────────────────────────────────────────────────

def phone_info() -> dict | None:
    with _lock:
        fresh = time.monotonic() - _hub["at"] < FRESH_SECONDS and bool(_hub["at"])
        return dict(_hub["phone"]) if fresh and _hub["phone"] else None


def send(path: Path) -> dict:
    """The phone's answer. ValueError: it can't go. RuntimeError: not now."""
    from core.home import link
    size, at, lost = path.stat().st_size, 0, 0
    try:
        r = link.ask("phone_put", timeout=15, name=path.name, size=size)
        if r.get("no"):
            raise ValueError(r["no"])
        fid = r["id"]
        with open(path, "rb") as f:
            while at < size:
                f.seek(at)
                raw = f.read(PART)
                if not raw:
                    raise ValueError("the file changed while it was being sent")
                try:
                    now = int(link.ask("phone_part", timeout=30, raw=raw, id=fid, pos=at)["have"])
                except link.Unsure:
                    now = at                        # ask again; the hub knows how far it got
                lost = 0 if now > at else lost + 1
                if lost > 3:
                    raise RuntimeError("the hub stopped answering")
                at = now
        r = link.ask("phone_go", timeout=30, id=fid)
    except link.Unavailable as e:
        raise RuntimeError(str(e)) from e
    except link.Unsure:
        if at < size:
            raise RuntimeError("the hub stopped answering") from None
        return {"ok": True, "text": "", "data": {"saved": False}}      # it may be there: never a second copy
    if r.get("no"):
        raise ValueError(r["no"])
    if r.get("gone"):
        raise RuntimeError(r["gone"])
    return dict(r.get("answer") or {})


def _fetch(row: dict) -> None:
    """One file from the hub to this PC's folder for files from the phone. What came before a break isn't fetched twice."""
    from core.home import link
    from dashboard.server import UPLOADS_DIR
    name, size = _safe(row["name"]), int(row["size"])
    if not _ID.fullmatch(str(row["id"])):
        return
    part = UPLOADS_DIR / f".{row['id']}.part"
    if shutil.disk_usage(UPLOADS_DIR).free < size + 200 * 1024 * 1024:
        raise RuntimeError("there isn't enough free space on this PC")
    with open(part, "ab") as f:
        at = f.tell()
        while at < size:
            raw = link.ask("phone_get", timeout=30, id=row["id"], pos=at).get("raw") or b""
            if not raw or at + len(raw) > size:
                raise RuntimeError("it came incomplete")
            f.write(raw)
            at += len(raw)
    if row.get("lecture"):
        from plugins import lecture_notes
        lecture_notes.from_phone(json.loads(part.read_bytes()))
        _have[row["id"]] = time.time()
        part.unlink(missing_ok=True)
        return
    from core import phone_files
    to, n = UPLOADS_DIR / name, 1
    while to.exists():
        to, n = UPLOADS_DIR / f"{Path(name).stem}_{n}{Path(name).suffix}", n + 1
    part.rename(to)
    _have[row["id"]] = time.time()                  # if the hub doesn't hear the thank-you, it offers it again
    phone_files.received(to, size)


def _take(rows: list) -> None:
    """What the hub has for this PC. On a thread of its own, so a large file doesn't hold up the looking."""
    from core import phone_events
    from core.home import link
    try:
        for row in rows:
            fid = str(row.get("id") or "")
            if time.monotonic() < _later.get(fid, 0):
                continue
            try:
                if fid not in _have:
                    if "text" in row:
                        _have[fid] = time.time()
                        phone_events.handle({"type": "share", "text": row["text"]})
                    else:
                        _fetch(row)
                link.ask("phone_got", timeout=8, id=fid)
            except Exception as e:
                _later[fid] = time.monotonic() + 60
                print(f"[PhoneRelay] a file from the phone waits on the hub: {type(e).__name__}: {str(e)[:120]}")
    finally:
        _fetching.release()


def look() -> None:
    global _retry_at
    from core import phone_files
    from core.home import link
    if not link.client():
        return
    from plugins import phone_alerts
    r = link.ask("phone_look", timeout=8, idle=phone_alerts.idle_seconds())
    phone = r.get("phone") if isinstance(r.get("phone"), dict) else None
    was = phone_info()
    with _lock:
        _hub.update(at=time.monotonic(), phone=phone)
    if phone and (not was or time.monotonic() > _retry_at) and phone_files.waiting():
        _retry_at = time.monotonic() + 60
        phone_files.on_phone_linked()               # files that waited for it, or for the hub
    rows = [x for x in r.get("files") or [] if isinstance(x, dict)]
    for row in [x for x in rows if "talk" in x]:        # at once, also while a large file is on its way
        rows.remove(row)
        if row["id"] not in _have:
            _have[row["id"]] = time.time()
            from core import addons
            addons.assistant().carry_on_here(_lines(row["talk"]))
        link.ask("phone_got", timeout=8, id=row["id"])
    if rows and _fetching.acquire(blocking=False):
        threading.Thread(target=_take, args=(rows,), name="phone-relay-files", daemon=True).start()


def _loop() -> None:
    from core.home import link
    while True:
        try:
            look()
        except (link.Unavailable, link.Unsure):
            pass                                    # an older hub, or it is off: tried again
        except Exception as e:
            print(f"[PhoneRelay] {type(e).__name__}: {e}")
        time.sleep(LOOK_SECONDS)


def start() -> None:
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="phone-relay", daemon=True).start()
