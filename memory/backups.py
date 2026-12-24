"""
memory/backups.py — dated copies of what Jarvis knows, that are known to open again.

WHAT CAN GO WRONG, AND WHAT CATCHES IT
    a half-written memory file    the hourly copy beside it (memory/memory_manager.py)
    a dead or stolen PC           device sync has memory, settings and keys; these backups also have
                                  the conversation log and everything else in memory/
    a damaged shared copy         device sync mends it from the computers (plugins/device_sync.py)
    a wrong bulk change           device sync spreads it to every computer within a minute, so a
                                  backup is made BEFORE one is let in or saved (guard())
    a backup that won't open      every backup is read back from disk and opened when it is made,
                                  and all of them again once a month

WHAT A BACKUP IS
    One file per backup in OneDrive/JARVIS Backups (or ~/JARVIS Backups):

        jarvis-backup-2026-12-23-101500-123-laptop.enc

    a zip of memory/ and config/, encrypted with the sync passphrase (core/vault.py), keys included.
    Left out: this PC's Google sign-in, and what was read from email about bills and parcels.
    Without a passphrase it stays a readable .zip with keys blanked, as it always was. Readable ones
    from before are encrypted once a passphrase is set.

    Kept: everything from the last two weeks (up to eight a day), then one a week for two months,
    then one a month for half a year. Each computer thins out only its own.

GOING BACK
    plan() compares a backup with the memory of now and changes nothing; apply() does exactly what was
    shown, leaving alone any fact that changed in between. What the user asked to forget stays
    forgotten, whatever an old backup says. Restored facts count as changed now, so device sync
    carries them to the other computers instead of undoing the restore.

No Qt and no speech here: plugins/backup.py talks, jarvis_sync.py is the command line.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import os
import platform
import re
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from core import vault
from memory import config_manager, facts, memory_manager as mm

DAILY_DAYS, PER_DAY, WEEKLY_WEEKS, MONTHLY_MONTHS = 14, 8, 8, 6
CHECK_EVERY = 30 * 86400
BLANKED = "<removed from backup>"
MEMORY_ARC = "memory/long_term.json"
# "passphrase" and the phone's topics were missing here: a readable backup held the sync passphrase.
SECRET = re.compile(r"(token|secret|password|passwd|passphrase|api_?key|key$|_key|credential|refresh|cookie|session|"
                    r"client_id|private|auth|topic)", re.I)
# Bookkeeping of one moment. An old device_sync_base.json put back made sync undo the restore.
# And what stays on this PC: its Google sign-in (one click brings it back), and the prices and parcels
# read from email (reading them again does). phone_study.json can name the user's own files.
_NOT_KEPT = ("config/device_sync_base.json", "config/backup_state.json", "config/focus_session.json", "memory/file_index.db",
             "config/token_google.json", "config/token_google.new.json", "memory/bills.json", "memory/deliveries.json",
             "memory/noticed.json", "memory/trip_mail.json", "memory/trip_day.json", "memory/phone_study.json")
_NAME = re.compile(r"jarvis-backup-(\d{4}-\d\d-\d\d)-(\d{6})(?:-(\d{3}))?(?:~\d+)?(-before)?(?:-([a-z0-9_]+))?\.(zip|enc)$")
_lock = threading.RLock()


class CannotOpen(Exception):
    """A backup that is damaged, or encrypted with a passphrase this computer doesn't have."""


# ── where, and what this computer remembers about its backups ─────────────────
def _setting(key: str, default):
    try:
        return config_manager.get_plugin_setting("backup", key, default)
    except Exception:
        return default


def folder() -> Path:
    raw = str(_setting("folder", "") or "").strip()
    if raw:
        d = Path(os.path.expandvars(raw)).expanduser()
    else:
        od = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        d = Path(od) / "JARVIS Backups" if od else Path.home() / "JARVIS Backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def passphrase() -> str:
    return str(config_manager.get_plugin_setting("device_sync", "passphrase", "") or "")


def _state_file() -> Path:
    return config_manager.CONFIG_DIR / "backup_state.json"


def _state() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: bytes) -> None:
    """In one step, and really on the disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _save_state(state: dict) -> None:
    _write(_state_file(), json.dumps(state, indent=1).encode("utf-8"))


def _passphrases() -> list[str]:
    """The one in use, then earlier ones: a backup from before it was changed must still open."""
    return list(dict.fromkeys(p for p in [passphrase(), *reversed(_state().get("passphrases") or [])] if p))


def _me() -> str:
    return re.sub(r"[^a-z0-9]+", "_", platform.node().lower()).strip("_")[:24] or "pc"


def _parts(path: Path):
    return _NAME.match(path.name)


def made(path: Path) -> dt.datetime:
    """When a backup was made, by its name: a cloud drive can change the file's own time."""
    m = _parts(path)
    return dt.datetime.strptime(m[1] + m[2] + (m[3] or "000"), "%Y-%m-%d%H%M%S%f")


def backups() -> list[Path]:
    """Oldest first."""
    try:
        return sorted((p for p in folder().glob("jarvis-backup-*") if _parts(p)), key=lambda p: (made(p), p.name))
    except OSError:
        return []


def mine(paths=None) -> list[Path]:
    return [p for p in (backups() if paths is None else paths) if (_parts(p)[5] or _me()) == _me()]


# ── making one ────────────────────────────────────────────────────────────────
def redact(obj, keep_secrets: bool = False):
    """A copy of a settings structure with secret-looking values blanked."""
    if keep_secrets:
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            # A secret-looking name blanks the whole value, lists and nested tokens included
            # (several OpenAI keys are stored as a list).
            if SECRET.search(str(k)) and not isinstance(v, bool) and v not in (None, "", [], {}):
                out[k] = BLANKED
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def _files() -> list[tuple[Path, str]]:
    """(path on disk, path in the backup) for everything but the memory file itself."""
    out = []
    mem = mm.MEMORY_PATH.parent
    for p in sorted(mem.glob("*.json")) + sorted(mem.glob("*.db")):
        if not p.name.startswith(mm.MEMORY_PATH.stem + "."):      # itself, and the copies beside it
            out.append((p, f"memory/{p.name}"))
    for sub in ("conversations", "tasks"):
        for p in sorted((mem / sub).rglob("*")):
            if p.is_file():
                out.append((p, f"memory/{p.relative_to(mem).as_posix()}"))
    for p in sorted(config_manager.CONFIG_DIR.glob("*.json")):
        out.append((p, f"config/{p.name}"))
    return [(p, arc) for p, arc in out if arc not in _NOT_KEPT and not p.name.endswith(".tmp")]


def _pack(reason: str, keep_secrets: bool) -> bytes:
    memory = mm.load_memory()                       # raises when it is held by another program
    buf, skipped = io.BytesIO(), []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MEMORY_ARC, json.dumps(memory, indent=2, ensure_ascii=False))
        for path, arc in _files():
            try:
                data = path.read_bytes()
                if arc.startswith("config/"):
                    data = json.dumps(redact(json.loads(data.decode("utf-8")), keep_secrets), indent=2,
                                      ensure_ascii=False).encode("utf-8")
            except (OSError, ValueError):
                skipped.append(arc)                 # in use or unreadable right now
                continue
            z.writestr(arc, data)
        z.writestr("BACKUP-INFO.txt", f"Jarvis backup, {dt.datetime.now():%Y-%m-%d %H:%M} ({reason}).\n"
                   f"Keys and passwords included: {'yes' if keep_secrets else 'no (blanked)'}.\n"
                   + (f"Could not be read: {', '.join(skipped)}\n" if skipped else ""))
    return buf.getvalue()


def _seal(data: bytes, phrase: str) -> bytes:
    return vault.seal_text({"b64": base64.b64encode(data).decode()}, phrase).encode("utf-8")


def _unseal(raw: bytes, phrases: list[str]) -> bytes:
    try:
        envelope = json.loads(raw.decode("utf-8"))
        for phrase in phrases:
            try:
                return base64.b64decode(vault.open_(envelope, phrase)["b64"])
            except vault.WrongPassphrase:
                continue
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise CannotOpen(f"it is damaged ({type(e).__name__})")
    raise CannotOpen("the passphrase doesn't fit, or it is damaged")


def read(path: Path, phrases: list[str] | None = None) -> bytes:
    """The zip inside a backup, whatever it is wrapped in. Raises CannotOpen."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise CannotOpen(f"it can't be read ({e.strerror or e})")
    if Path(path).suffix != ".enc":
        return raw
    if not vault.available():
        raise CannotOpen("the cryptography package is missing (pip install cryptography)")
    return _unseal(raw, _passphrases() if phrases is None else phrases)


def contents(data: bytes) -> dict:
    """{path: bytes} of a backup's zip, every part checked, with a memory in it that parses."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            out = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}      # read() checks the CRC
        if not isinstance(json.loads(out[MEMORY_ARC].decode("utf-8")), dict):
            raise ValueError
    except (zipfile.BadZipFile, ValueError, KeyError, OSError, EOFError) as e:
        raise CannotOpen(f"it is damaged ({type(e).__name__})")
    return out


def memory_in(path: Path, phrases: list[str] | None = None) -> dict:
    return json.loads(contents(read(path, phrases))[MEMORY_ARC].decode("utf-8"))


def count(memory: dict) -> int:
    return sum(1 for c in facts.CATEGORIES for e in (memory.get(c) or {}).values() if facts.value_of(e))


def make(reason: str = "manual", before: bool = False) -> Path:
    """Write a backup, read it back from the disk and open it. Raises when any of that fails."""
    with _lock:
        phrase = passphrase()
        if phrase and not vault.available():
            raise RuntimeError("a sync passphrase is set but this computer can't encrypt "
                               "(pip install cryptography), so no backup was written")
        data = _pack(reason, bool(phrase) or bool(_setting("include_secrets", False)))
        stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S-%f")[:-3]
        tail, ext, n = ("-before" if before else "") + f"-{_me()}", "enc" if phrase else "zip", 1
        while (dest := folder() / f"jarvis-backup-{stamp}{f'~{n}' if n > 1 else ''}{tail}.{ext}").exists():
            n += 1                                  # two in the same instant: never overwrite one
        _write(dest, _seal(data, phrase) if phrase else data)
        try:
            back = read(dest, [phrase])
            if hashlib.sha256(back).digest() != hashlib.sha256(data).digest():
                raise CannotOpen("it reads back differently")
            contents(back)
        except CannotOpen as e:
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"the backup could not be opened again: {e}")
        state = _state()
        if phrase:
            state["passphrases"] = ([p for p in state.get("passphrases") or [] if p != phrase] + [phrase])[-5:]
        state.setdefault("checked", {})[dest.name] = {"ok": True, "at": int(time.time())}
        _save_state(state)
        _thin()
        return dest


# ── keeping some, checking all ────────────────────────────────────────────────
def to_drop(paths: list[Path], today: dt.date, bad=frozenset()) -> list[Path]:
    """Which of one computer's backups have had their time. `bad` are known not to open."""
    keep, days, weeks, months = set(), {}, {}, {}
    for p in paths:                                 # oldest first, so the newest of a week stays
        day = made(p).date()
        age = (today - day).days
        if age < DAILY_DAYS:
            days.setdefault(day, []).append(p)
        elif p.name in bad:
            continue
        elif age < DAILY_DAYS + 7 * WEEKLY_WEEKS:
            weeks[day.isocalendar()[:2]] = p
        elif age < 31 * (MONTHLY_MONTHS + 2):
            months[day.year, day.month] = p
    for some in days.values():
        # Not only the last ones: after a bad change, the good copy is the early one.
        keep.update([some[0], *[p for p in some if _parts(p)[4]][:3], *some[-(PER_DAY - 4):]])
    keep.update(weeks.values(), months.values())
    if good := [p for p in paths if p.name not in bad]:
        keep.add(good[-1])
    return [p for p in paths if p not in keep]


def _bad() -> set[str]:
    return {n for n, c in (_state().get("checked") or {}).items() if not c.get("ok")}


def _thin() -> None:
    for p in to_drop(mine(), dt.date.today(), _bad()):
        try:
            p.unlink()
        except OSError:
            pass


def check(everything: bool = True) -> dict:
    """Open the backups for real: all of them, or those not opened for a month.
    {"checked": n, "good": n, "bad": {name: why}}"""
    with _lock:
        state, now, bad, done = _state(), time.time(), {}, 0
        old, seen = state.get("checked") or {}, {}
        for p in backups():
            c = old.get(p.name)
            if not everything and c and now - c.get("at", 0) < CHECK_EVERY:
                seen[p.name] = c
                if not c.get("ok"):
                    bad[p.name] = c.get("why", "")
                continue
            done += 1
            try:
                contents(read(p))
                seen[p.name] = {"ok": True, "at": int(now)}
            except CannotOpen as e:
                seen[p.name] = {"ok": False, "at": int(now), "why": str(e)}
                bad[p.name] = str(e)
        state["checked"] = seen
        _save_state(state)
        return {"checked": done, "good": len(seen) - len(bad), "bad": bad}


def seal_readable() -> int:
    """Encrypt the readable backups of before there was a passphrase (or before backups used it). A
    readable one goes only after its encrypted copy was opened from the disk and is the same."""
    phrase, n = passphrase(), 0
    if not phrase or not vault.available():
        return 0
    with _lock:
        for p in mine():
            if p.suffix != ".zip":
                continue
            try:
                data = p.read_bytes()
                contents(data)
                dest = p.with_suffix(".enc")
                _write(dest, _seal(data, phrase))
                if read(dest, [phrase]) != data:
                    raise CannotOpen("it reads back differently")
                p.unlink()
                n += 1
            except (OSError, CannotOpen) as e:
                print(f"[Backup] {p.name} stays as it is: {e}")
    return n


def reseal() -> int:
    """Encrypt the backups (and kept histories) here again with the passphrase in use, so that one is all
    there is to remember. Returns how many still need another one; none of those is touched."""
    phrase, left = passphrase(), 0
    if not phrase or not vault.available():
        return 0
    seal_readable()
    with _lock:
        known = _passphrases()
        for p in [*backups(), *sorted(folder().glob("jarvis-history-*.enc"))]:
            if p.suffix != ".enc":
                continue
            try:
                vault.open_(json.loads(p.read_text(encoding="utf-8")), phrase)
                continue
            except (vault.WrongPassphrase, OSError, ValueError, KeyError, TypeError):
                pass
            new = p.with_name(p.name + ".new")
            try:
                data = read(p, known)
                _write(new, _seal(data, phrase))
                if _unseal(new.read_bytes(), [phrase]) != data:
                    raise CannotOpen("it reads back differently")
                os.replace(new, p)
            except (OSError, CannotOpen) as e:
                new.unlink(missing_ok=True)
                left += 1
                print(f"[Backup] {p.name} keeps its old passphrase: {e}")
        state = _state()
        state["passphrases"] = known[::-1] if left else [phrase]
        _save_state(state)
    return left


def health() -> tuple[str, str]:
    """("ok"|"warn"|"bad", one line) for the self-check and the home page."""
    own = mine()
    if not own:
        return "warn", 'none yet: say "back up Jarvis"'
    if own[-1].name in _bad():
        return "bad", 'the newest one does not open: say "back up Jarvis"'
    hours = (dt.datetime.now() - made(own[-1])).total_seconds() / 3600
    text = f"{hours:.0f} h ago" if hours < 48 else f"{hours / 24:.0f} days ago"
    if own[-1].suffix == ".zip":
        text += ", readable (no sync passphrase set)"
    return ("warn" if hours > 48 else "ok"), text


# ── before something big ──────────────────────────────────────────────────────
def big_loss(old: dict, new: dict) -> int:
    """How many facts `new` drops or replaces, if that is more than somebody tidying up. Else 0."""
    before = {(c, k): facts.value_of(e) for c in facts.CATEGORIES for k, e in (old.get(c) or {}).items()}
    n = sum(1 for (c, k), v in before.items() if v and facts.value_of((new.get(c) or {}).get(k)) != v)
    return n if n >= 30 or (n >= 6 and n >= 0.2 * len(before)) else 0


def guard(old: dict, new: dict, reason: str) -> int:
    """A backup of the memory on disk before `new` replaces it, when that is a big loss. Returns the
    size of the loss, 0 when there is none. Raises when there is one and no backup could be made."""
    n = big_loss(old, new)
    if n:
        recent = [p for p in mine() if _parts(p)[4] and p.name not in _bad()]
        if not recent or (dt.datetime.now() - made(recent[-1])).total_seconds() > 120:
            make(f"before {reason}: {n} facts", before=True)
    return n


# ── which backup ──────────────────────────────────────────────────────────────
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def moment(text: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """The end of the day (or the exact time) that "Monday", "yesterday", "3 days ago", "2026-12-21"
    or "2026-12-21 09:00" means. None when it means nothing here."""
    now = now or dt.datetime.now()
    low = str(text or "").strip().lower()
    if m := re.search(r"(\d{4}-\d\d-\d\d)(?:[t ]+(\d\d?):(\d\d))?", low):
        try:
            day = dt.datetime.fromisoformat(m[1])
            return day.replace(hour=int(m[2]), minute=int(m[3]), second=59) if m[2] \
                else day.replace(hour=23, minute=59, second=59)
        except ValueError:
            return None
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    if "yesterday" in low:
        return end - dt.timedelta(days=2 if "before" in low else 1)
    if m := re.search(r"\b(\d+|a|an|one|two|three)\s+(day|week|month)s?\s+ago", low):
        n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}.get(m[1]) or int(m[1])
        return end - dt.timedelta(days=min(n, 3000) * {"day": 1, "week": 7, "month": 30}[m[2]])
    if "last week" in low:
        return end - dt.timedelta(days=7)
    for i, name in enumerate(_WEEKDAYS):
        if name in low:
            return end - dt.timedelta(days=(now.weekday() - i) % 7 or 7)
    return end if "today" in low else None


def pick(day: str = "", phrases: list[str] | None = None) -> tuple[Path, dict]:
    """The backup that shows how things were then, and what is in it. `day` empty: the newest that has
    a memory in it (a fresh install backs up its own emptiness); "before": from before the last big
    change. One that doesn't open is passed over for the one before it. Raises LookupError."""
    all_ = backups()
    if not all_:
        raise LookupError(f"there are no backups in {folder()}")
    some = all_
    if "before" in str(day).lower() and not moment(day):
        some = [p for p in all_ if _parts(p)[4]]
        if not some:
            raise LookupError("no backup was made before a big change; name a day instead")
    elif day:
        then = moment(day)
        if then is None:
            raise LookupError(f"I can't tell which day '{day}' is")
        some = [p for p in all_ if made(p) <= then]
        if not some:
            raise LookupError(f"the oldest backup is from {made(all_[0]):%A %d %B %Y}")
    why = ""
    for p in reversed(some):
        try:
            data = contents(read(p, phrases))
        except CannotOpen as e:
            why = why or f"{p.name}: {e}"
            continue
        if not day and count(json.loads(data[MEMORY_ARC])) < 3:
            continue
        return p, data
    raise LookupError(why or "the backups have no memory in them")


# ── going back ────────────────────────────────────────────────────────────────
def plan(old: dict, only_missing: bool = False) -> dict:
    """What going back to `old` would do. Changes nothing.
    {"back": [(cat, key, value)], "changed": [(cat, key, now, then)], "gone": [(cat, key, value)],
     "forgotten": how many stay out because the user asked to forget them}"""
    from memory import recall
    now = mm.load_memory()
    out = {"back": [], "changed": [], "gone": [], "forgotten": 0, "old": old}
    here = {(k, facts.value_of(e)) for c in facts.CATEGORIES for k, e in (now.get(c) or {}).items()}
    for cat in facts.CATEGORIES:
        was, is_ = old.get(cat) or {}, now.get(cat) or {}
        for key, entry in was.items():
            then, cur = facts.value_of(entry), facts.value_of(is_.get(key))
            if not then or then == cur or (only_missing and (cur or (key, then) in here)):
                continue
            if recall.is_forgotten(now, key, then, said_at=facts.stamp(entry)[1]):
                out["forgotten"] += 1
            elif cur:
                out["changed"].append((cat, key, cur, then))
            else:
                out["back"].append((cat, key, then))
        if not only_missing:
            out["gone"] += [(cat, k, facts.value_of(e)) for k, e in is_.items()
                            if facts.value_of(e) and not facts.value_of(was.get(k))]
    return out


def size(p: dict) -> int:
    return len(p["back"]) + len(p["changed"]) + len(p["gone"])


def describe(p: dict, most: int = 6) -> str:
    """The plan in plain words, for the confirmation."""
    def some(rows, show):
        return "; ".join(show(r)[:90] for r in rows[:most]) + (f"; and {len(rows) - most} more" if len(rows) > most else "")
    lines = []
    if p["back"]:
        lines.append(f"Brings back {len(p['back'])}: " + some(p["back"], lambda r: f"{mm._pretty(r[1])}: {r[2]}"))
    if p["changed"]:
        lines.append(f"Changes {len(p['changed'])} back: "
                     + some(p["changed"], lambda r: f"{mm._pretty(r[1])}: {r[2][:35]} → {r[3][:35]}"))
    if p["gone"]:
        lines.append(f"Removes {len(p['gone'])} learnt since: " + some(p["gone"], lambda r: f"{mm._pretty(r[1])}: {r[2]}"))
    if p["forgotten"]:
        lines.append(f"{p['forgotten']} you asked me to forget stay forgotten.")
    return "\n".join(lines)


def apply(p: dict) -> int:
    """Do what plan() showed. A fact that has changed since then is left as it is now."""
    from memory import recall
    done = 0
    with mm._rmw_lock:
        memory, at = mm.load_memory(), int(time.time())
        stones = memory.setdefault(mm.FORGOTTEN, {})
        for cat, key, seen, then in [(c, k, "", v) for c, k, v in p["back"]] + p["changed"]:
            box = memory.setdefault(cat, {})
            if facts.value_of(box.get(key)) != seen:
                continue
            entry = p["old"][cat][key]
            entry = {**entry, "at": at} if isinstance(entry, dict) else {"value": then, "at": at}
            facts.drop_forgotten(entry, key, stones)
            box[key] = entry
            done += 1
        for cat, key, seen in p["gone"]:
            if facts.value_of((memory.get(cat) or {}).get(key)) == seen:
                del memory[cat][key]
                done += 1
        # Summaries and day digests are only ever added: they are history, not a state.
        def allowed(text) -> bool:
            return not recall.is_forgotten(memory, "", str(text))
        for key, entry in (p["old"].get("episodes") or {}).items():
            box = memory.setdefault("episodes", {})
            if key not in box and allowed(facts.value_of(entry)):
                box[key] = entry
        for key, entry in (p["old"].get("people") or {}).items():      # promises, birthdays, catch-ups
            box = memory.setdefault("people", {})
            if key not in box and not key.startswith(("ready:", "moved:")) and isinstance(entry, dict) and allowed(json.dumps(entry.get("data"), ensure_ascii=False)):
                box[key] = entry
        have = [s for s in memory.get("sessions") or [] if isinstance(s, dict)]
        lost = [s for s in p["old"].get("sessions") or [] if isinstance(s, dict) and s not in have
                and allowed(s.get("summary", ""))]
        if lost and len(have) < len(p["old"]["sessions"]):
            memory["sessions"] = lost + have
        for stone, entry in (p["old"].get(mm.FORGOTTEN) or {}).items():
            stones.setdefault(stone, entry)
        mm.save_memory(memory)
    return done


def restore_files(data: dict, same_pc: bool) -> int:
    """Everything in a backup except the memory itself: lists, places, the conversation log, settings."""
    from core import transcript
    from memory import recall
    n, mem, cfg = 0, mm.MEMORY_PATH.parent, config_manager.CONFIG_DIR
    memory = mm.load_memory()
    for name, raw in data.items():
        parts = name.split("/")
        if name in _NOT_KEPT or name == MEMORY_ARC or ".." in parts or "\\" in name or ":" in name or len(parts) < 2:
            continue
        if parts[0] == "memory":
            target = mem.joinpath(*parts[1:])
            if name.startswith(f"memory/{mm.MEMORY_PATH.stem}."):
                continue
            if parts[1] == "conversations":
                if target.exists():                 # today's log here is longer than the backup's
                    continue
                if memory.get(mm.FORGOTTEN):
                    raw = "\n".join(line if not recall.is_forgotten(memory, "", line)
                                    else f"{line[:5]}  {recall.FORGET_TAG}"
                                    for line in raw.decode("utf-8", "replace").splitlines()).encode("utf-8") + b"\n"
            with transcript._lock:
                _write(target, raw)
        elif name == "config/api_keys.json":
            _restore_settings(json.loads(raw.decode("utf-8")), same_pc)
        elif parts[0] == "config" and len(parts) == 2:
            target = cfg / parts[1]
            try:
                now = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
                raw = json.dumps(merge_settings(json.loads(raw.decode("utf-8")), now), indent=2, ensure_ascii=False).encode("utf-8")
            except (OSError, ValueError):
                continue
            _write(target, raw)
        else:
            continue
        n += 1
    return n


def merge_settings(incoming, current):
    """Restored settings; a blanked secret never overwrites the real one on this PC."""
    if isinstance(incoming, dict):
        cur = current if isinstance(current, dict) else {}
        out = dict(cur)
        for k, v in incoming.items():
            if v != BLANKED:
                out[k] = merge_settings(v, cur.get(k))
        return out
    return incoming


def _restore_settings(old: dict, same_pc: bool) -> None:
    """Settings as they were. Keys only where this PC has none (an old one may have been replaced for
    a reason); another PC's microphone, folders and the like not at all."""
    from plugins import device_sync as ds
    with config_manager._lock:
        now = config_manager._read_for_write()
        flat = ds.flatten_settings(now)
        syncing = bool(flat.get(("plugin_config", ds.NAMESPACE, "passphrase")))
        for path, v in ds.flatten_settings(old).items():
            if v == BLANKED or (path[:2] == ("plugin_config", ds.NAMESPACE) and (syncing or not same_pc)):
                continue
            if ds._is_per_machine(path) and not same_pc:
                continue
            if flat.get(path) not in (None, "", [], {}) and (
                    SECRET.search(path[-1]) or "creds" in path) and not isinstance(v, bool):
                continue
            flat[path] = v
        config_manager._write_config(ds.unflatten_settings(flat))


# ── before the history of the data repository is thrown away ─────────────────
def keep_history(repo) -> tuple[Path, int]:
    """Encrypt the whole history of the data branch into one file here, and prove it can be opened:
    it is read back, decrypted, and unpacked into a repository with the same commits. Never thinned
    out. Returns (file, commits); raises when anything is not as it should be."""
    phrase = passphrase()
    if not phrase or not vault.available():
        raise RuntimeError("no sync passphrase, or no cryptography package")
    data, tip, commits = repo.bundle()
    dest = folder() / f"jarvis-history-{dt.datetime.now():%Y-%m-%d-%H%M%S}-{_me()}.enc"
    _write(dest, _seal(data, phrase))
    try:
        with tempfile.TemporaryDirectory() as d:
            got = repo.unbundle(read(dest, [phrase]), Path(d) / "check")
        if got != (tip, commits):
            raise CannotOpen("it reads back differently")
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return dest, commits


def unpack(path: Path, target: Path, phrases: list[str] | None = None) -> int:
    """Open a backup into readable files in a new folder."""
    if target.exists() and any(target.iterdir()):
        raise RuntimeError(f"{target} is not empty")
    raw = read(path, phrases)
    if Path(path).name.startswith("jarvis-history-"):
        from core import gitsync
        return gitsync.DataRepo.unbundle(raw, target)[1]
    data = contents(raw)
    for name, body in data.items():
        if ".." not in name.split("/") and ":" not in name and "\\" not in name and not name.startswith("/"):
            _write(target / name, body)
    return len(data)
