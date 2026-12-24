"""
plugins/device_sync.py — one Jarvis for every computer it runs on.

THE PROBLEM
    Jarvis keeps what it knows about you in memory/long_term.json and its settings and keys
    in config/api_keys.json, inside the install folder. Run it on a desktop and a laptop and
    you get two assistants that each know half of you, and a second computer to set up by hand.

WHAT THIS DOES
    Every minute (and at start-up) it merges this computer with a shared copy, kept in one of:

      * git (recommended) — a clone of a PRIVATE GitHub repository of your own, for example
        Yugam2508/jarvis-data, or a `jarvis-data` branch of a private code repository.
        Set up with one command on each computer:

            python jarvis_sync.py connect https://github.com/<you>/jarvis-data.git
            python jarvis_sync.py connect https://github.com/<you>/Mark-LVII.git --branch jarvis-data

        The first computer pushes what it has; every other computer pulls it before Jarvis
        even starts, so a new PC opens already knowing you, with your keys in place.
        (core/gitsync.py does the git part.)

      * folder — a folder your cloud drive syncs, OneDrive by default:
        %OneDrive%\\JARVIS Sync. This is how it worked before git and still works.

WHAT IS SHARED
    * memory/long_term.json — merged entry by entry.
    * Settings from config/api_keys.json — names, voice, wake word, plugins on/off, plugin
      options, providers — merged setting by setting.
    * Keys, tokens and passwords — only when a sync passphrase is set, and then only
      encrypted (secrets.enc). The passphrase stays on each computer and never goes into
      the shared copy. No passphrase: keys stay on the computer they were typed on.
    * Small memory files: memory/places.json and memory/protocols.json.
    * With a passphrase, ALL of the above is written encrypted (long_term.enc, files/*.enc,
      handoff_*.json sealed, and every setting inside secrets.enc; core/vault.py), so a public
      data branch shows nothing personal. If it cannot be encrypted, nothing is written at all.
    * Without a passphrase, memory and settings travel in plain text, which is refused when
      GitHub says the repository is public.

WHAT IS NOT SHARED, ON PURPOSE
    * Microphone and speakers, voice sensitivity, window scale — they belong to the machine.
    * Being the hub, this computer's name, and what it lets remote commands do — per machine too.
    * Anything that names a folder, path or drive — another computer has other ones.
    * Routines — a briefing that lives on both machines would be said twice.
    * The word-for-word conversation log, screen time, task workspaces and caches.

HOW THE MERGE STAYS CORRECT
    A plain "newest wins" copy loses whatever the other computer learnt in the meantime, and a
    plain union brings back anything you told one of them to forget. So every entry (memory
    entry, setting, key, whole small file) is merged three ways, against a snapshot of what this
    computer last agreed with the shared copy:

        unchanged here, changed there     -> take theirs (including a deletion)
        changed here, unchanged there     -> keep ours   (including a deletion)
        changed on both                   -> keep ours; the other side picks it up next round

    A shared file that is damaged, or gone, is no deletion either: it is written again from what
    this computer knows, and a mark (repaired.json) has every other computer add what it knows too,
    instead of reading the gaps as deletions. When another computer drops or replaces a lot of facts
    at once, a backup is made here first (memory/backups.py), and a card says so.

    The snapshot remembers WHICH shared copy it was agreed with. Pointing a computer at a new
    one (moving from OneDrive to git, say) starts from no snapshot, so nothing is read as
    "deleted there" and nothing is lost: the first round is a union.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import platform
import threading
import time
from pathlib import Path

from core import outcome, vault
from memory import config_manager, facts, memory_manager, people
from memory.config_manager import BASE_DIR, CONFIG_DIR, get_plugin_setting

NAMESPACE = "device_sync"
SNAPSHOT_FILE = CONFIG_DIR / "device_sync_base.json"   # what we last agreed on
SHARED_NAME = "long_term.json"
SETTINGS_NAME = "settings.json"
SECRETS_NAME = "secrets.enc"
SEALED_NAME = "long_term.enc"          # long_term.json, encrypted, when a passphrase is set
MEMORY_STUB = '["Memory is encrypted in long_term.enc. Update Jarvis on this computer to sync."]\n'
# With a passphrase the settings travel inside secrets.enc, and settings.json is a stub like the
# one above, for the same reason: names, projects, city and folders are nobody else's business.
SETTINGS_STUB = '["Settings are encrypted in secrets.enc. Update Jarvis on this computer to sync."]\n'
FILES_DIR = "files"
REPAIRED_NAME = "repaired.json"        # see _mend()
INTERVAL_SECONDS = 60
MAX_ROUNDS = 3

# Small memory files shared whole (merged as one entry each).
SHARED_FILES = ("places.json", "protocols.json", "home_scenes.json")

# Settings that belong to the machine, not to you. Paths into api_keys.json; a prefix covers
# everything under it.
PER_MACHINE = (
    ("input_device",), ("output_device",), ("ui_scale",),
    ("start_sensitivity",), ("end_sensitivity",), ("turn_tuning",),
    ("plugin_config", NAMESPACE),                 # how THIS computer syncs, passphrase included
    ("camera_index",), ("os_system",),
    # PHONE & DEVICES (plugins/device_link.py saves under "phone_link"): the name and the
    # permissions are per PC. The topics, server and Tailscale choices are shared.
    ("plugin_config", "phone_link", "device_name"),
    ("plugin_config", "phone_link", "accept_remote"),
    ("plugin_config", "phone_link", "handle_untargeted"),
    ("plugin_config", "phone_link", "allow_apps"),
    ("plugin_config", "phone_link", "allow_spotify"),
    ("plugin_config", "phone_link", "allow_lock"),
    ("plugin_config", "phone_link", "allow_power"),
    ("plugin_config", "phone_link", "allow_freeform"),
    ("plugin_config", "conversation", "hub_mode"),    # one PC is the hub, not all of them
    ("plugin_config", "conversation", "hub_since"),
    ("plugin_config", "agent_watch", "run_here"),     # "only one PC should"
    ("plugin_config", "modes", "default_mode"),
    ("plugin_config", "voice_interrupt", "output_kind"),
    ("plugin_config", "big_screen"),              # which monitor, and motion on or off
    ("plugin_config", "edition", "last_seen"),        # each PC shows its own What's new
    ("plugin_config", "backup"),                  # backup folder and schedule are per machine
    ("plugin_config", "voicectl", "gain"),        # speakers differ per machine; pace and quiet hours follow you
)
# A setting whose name says it is a place on disk stays put.
_PATHISH = ("folder", "path", "dir", "drive", "exe", "install")
# Same rule as plugins/backup.py: a name that looks like a secret is treated as one.
import re as _re  # noqa: E402
_SECRET = _re.compile(r"(token|secret|password|passwd|api_?key|key$|_key|credential|refresh|cookie|"
                      r"session|client_id|private|auth|topic|_mac$|vip_senders|home_city|home_networks)", _re.I)
# ...and so is a value that is an address: an email, or a link to something of yours.
_PRIVATE_VALUE = _re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+|\w+://")
# The ntfy topics are passwords: whoever knows the command topic can send this PC commands. They
# used to travel in the readable settings.json; one that did is replaced (_replace_public_topics).
_TOPICS = {"alert_topic": "jarvis-alerts2-", "command_topic": "jarvis-cmd2-"}

_lock = threading.Lock()
_status = {"last_run": None, "last_result": "not run yet", "changes_in": 0, "changes_out": 0}


# ── where the shared copy lives ──────────────────────────────────────────────
def _default_folder(method: str | None = None) -> str:
    method = method or _method()
    if method == "git":
        return str(Path.home() / "JARVIS Data")
    root = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if root:
        return str(Path(root) / "JARVIS Sync")
    return str(Path.home() / "JARVIS Sync")


def _method() -> str:
    m = str(get_plugin_setting(NAMESPACE, "method", "") or "").strip().lower()
    if m in ("git", "folder"):
        return m
    # A remote address alone means git, so `connect` and a hand edit both just work.
    return "git" if str(get_plugin_setting(NAMESPACE, "remote", "") or "").strip() else "folder"


def _remote() -> str:
    return str(get_plugin_setting(NAMESPACE, "remote", "") or "").strip()


def _branch() -> str:
    return str(get_plugin_setting(NAMESPACE, "branch", "") or "").strip() or "main"


def _folder() -> Path | None:
    """The shared folder (a git clone in git mode), or None when sync is off."""
    if not get_plugin_setting(NAMESPACE, "enabled", False):
        return None
    raw = str(get_plugin_setting(NAMESPACE, "folder", "") or "").strip()
    return Path(os.path.expandvars(raw or _default_folder())).expanduser()


def _passphrase() -> str:
    return str(get_plugin_setting(NAMESPACE, "passphrase", "") or "")


def _where() -> str:
    """Names the shared copy, so a snapshot agreed with a different one is not reused."""
    if _method() == "git":
        where = "git:" + _remote().rstrip("/").removesuffix(".git").lower()
        return where if _branch() == "main" else f"{where}#{_branch()}"
    return "folder:" + str(_folder() or "").lower()


# ── small helpers ─────────────────────────────────────────────────────────────
def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None   # mid-download by the cloud client, or corrupt: skip this round


def _write_atomic(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{platform.node() or 'pc'}.tmp")
    text = data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False,
                                                          sort_keys=True)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _k(path: tuple) -> str:
    return json.dumps(list(path), ensure_ascii=False)


def _unk(key: str) -> tuple:
    return tuple(json.loads(key))


# ── the merge ─────────────────────────────────────────────────────────────────
_GONE = object()


def merge_flat(base: dict, ours: dict, theirs: dict) -> tuple[dict, int, int]:
    """Three-way merge of two flat {key: value} stores. Returns (merged, taken_in, sent_out)."""
    merged, taken_in, sent_out = {}, 0, 0
    for k in set(base) | set(ours) | set(theirs):
        bv, ov, tv = base.get(k, _GONE), ours.get(k, _GONE), theirs.get(k, _GONE)
        if ov == tv:
            result = ov
        elif ov == bv:          # only they changed it
            result, taken_in = tv, taken_in + 1
        elif tv == bv:          # only we changed it
            result, sent_out = ov, sent_out + 1
        else:                   # both changed it: ours, the other side follows
            result, sent_out = ov, sent_out + 1
        if result is not _GONE:
            merged[k] = result
    return merged, taken_in, sent_out


def _flatten(mem: dict) -> dict[tuple[str, str], object]:
    out = {}
    for cat, items in (mem or {}).items():
        if isinstance(items, dict):
            for key, entry in items.items():
                out[(cat, key)] = entry
        else:
            out[(cat, "")] = items   # a non-dict top-level value, kept whole
    return out


def _unflatten(flat: dict[tuple[str, str], object], categories: set[str]) -> dict:
    mem: dict = {c: {} for c in categories}
    for (cat, key), entry in flat.items():
        if key == "" and not isinstance(entry, dict):
            mem[cat] = entry
        else:
            mem.setdefault(cat, {})[key] = entry
    return mem


def merge(base: dict, ours: dict, theirs: dict) -> tuple[dict, int, int]:
    """Three-way merge of two memory stores. Returns (merged, taken_in, sent_out)."""
    b, o, t = _flatten(base), _flatten(ours), _flatten(theirs)
    flat, taken_in, sent_out = merge_flat(b, o, t)
    # A fact both computers touched since they last agreed. "Ours" would let a laptop that was
    # off all week put its old value back, so for facts the newer one counts, the other stays in
    # its history, and a fact deleted there isn't revived by having been said again here.
    for k in set(b) | (set(o) & set(t)):
        bv, ov, tv = b.get(k), o.get(k), t.get(k)
        if k[0] not in (*facts.CATEGORIES, people.CATEGORY) or ov == tv or ov == bv or tv == bv:
            continue
        if k[0] == people.CATEGORY:                # taken out on one side: gone, whatever the other did
            flat.pop(k, None)
            if ov is not None and tv is not None:
                flat[k] = people.merge_entries(bv, ov, tv)
            continue
        if ov is None or tv is None:
            if facts.value_of(ov or tv) == facts.value_of(bv):
                flat.pop(k, None)
            continue
        flat[k] = facts.merge_entries(bv, ov, tv)
        facts.drop_forgotten(flat[k], k[1], {h for c, h in flat if c == memory_manager.FORGOTTEN})
    cats = {c for (c, _) in flat} | set(ours) | set(theirs)
    return _unflatten(flat, cats), taken_in, sent_out


# ── settings: which parts of api_keys.json travel ────────────────────────────
def flatten_settings(data: dict, prefix: tuple = ()) -> dict[tuple, object]:
    """Every leaf of a nested settings dict, keyed by its path. An empty dict is a leaf."""
    out = {}
    for k, v in (data or {}).items():
        p = prefix + (str(k),)
        if isinstance(v, dict) and v:
            out.update(flatten_settings(v, p))
        else:
            out[p] = v
    return out


def unflatten_settings(flat: dict[tuple, object]) -> dict:
    root: dict = {}
    # Shorter paths first, so a deeper value wins over a stale leaf at its parent.
    for path, v in sorted(flat.items(), key=lambda kv: len(kv[0])):
        node = root
        for part in path[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = node[part] = {}
            node = nxt
        if isinstance(node.get(path[-1]), dict) and node[path[-1]] and not isinstance(v, dict):
            continue
        node[path[-1]] = v
    return root


def _is_per_machine(path: tuple) -> bool:
    if any(path[:len(pm)] == pm for pm in PER_MACHINE):
        return True
    last = path[-1].lower()
    return any(w in last for w in _PATHISH)


def _is_secret(path: tuple, value) -> bool:
    if isinstance(value, bool) or value in (None, "", [], {}):
        return False
    return ("creds" in path or any(_SECRET.search(p) for p in path)
            or (isinstance(value, str) and bool(_PRIVATE_VALUE.search(value))))


def _readable(flat: dict) -> dict:
    """What may stay in the readable settings.json. A shared copy written by an older Jarvis can
    hold per-machine settings and things that count as private now; they must not come back in."""
    return {k: v for k, v in flat.items()
            if not _is_per_machine(_unk(k)) and not _is_secret(_unk(k), v)}


def _replace_public_topics(shared: dict, base: dict, passphrase: str) -> bool:
    """Replace phone topics that were readable in a public shared copy.

    The new name is derived from the old one and the sync passphrase, so every computer arrives at
    the same new topic by itself. `shared` and `base` are settings as last read / last agreed."""
    if not passphrase:
        return False
    new = {}
    for name, prefix in _TOPICS.items():
        key = _k(("plugin_config", "phone_link", name))
        old = str(shared.get(key) or base.get(key) or "")
        if not old or old.startswith(prefix):      # already replaced once: an older Jarvis on
            continue                               # another PC put it back; don't chase it
        digest = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), old.encode("utf-8"), 200_000)
        new[name] = prefix + digest.hex()[:32]
    if not new:
        return False
    if _method() == "git":
        from core import gitsync
        if gitsync.is_public_github(_remote()) is False:
            return False                           # a private repository: nobody else read them
    cur = config_manager.get_plugin_config("phone_link")
    if all(cur.get(k) == v for k, v in new.items()):
        return False
    config_manager.save_plugin_config("phone_link", new)
    return True


def classify(data: dict) -> tuple[dict, dict]:
    """(shared settings, secrets) from a whole api_keys.json, both flat and string-keyed."""
    shared, secrets = {}, {}
    for path, v in flatten_settings(data).items():
        if _is_per_machine(path):
            continue
        (secrets if _is_secret(path, v) else shared)[_k(path)] = v
    return shared, secrets


def _classify_for(data: dict, seal: bool) -> tuple[dict, dict]:
    """classify(), or with a passphrase everything as one encrypted store."""
    shared, secrets = classify(data)
    return ({}, {**shared, **secrets}) if seal else (shared, secrets)


def _travels(flat: dict) -> dict:
    """Without what belongs to one machine, whatever an older Jarvis put in the shared copy."""
    return {k: v for k, v in flat.items() if not _is_per_machine(_unk(k))}


# ── secrets: encrypted with the passphrase ───────────────────────────────────
def _fernet(passphrase: str, salt: bytes):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=390_000)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8"))))


class WrongPassphrase(Exception):
    pass


def encrypt_secrets(secrets: dict, passphrase: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    token = _fernet(passphrase, salt).encrypt(json.dumps(secrets, sort_keys=True).encode("utf-8"))
    return json.dumps({"v": 1, "kdf": "pbkdf2-sha256-390000",
                       "salt": base64.b64encode(salt).decode(), "data": token.decode()}, indent=2)


def decrypt_secrets(text: str, passphrase: str) -> tuple[dict, bytes]:
    from cryptography.fernet import InvalidToken
    blob = json.loads(text)
    salt = base64.b64decode(blob["salt"])
    try:
        raw = _fernet(passphrase, salt).decrypt(blob["data"].encode())
    except InvalidToken:
        raise WrongPassphrase()
    return json.loads(raw.decode("utf-8")), salt


def _crypto_ok() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


# ── memory and files in the shared copy: plain, or sealed with the passphrase ──
def _seal_memory(passphrase: str) -> bool:
    """Everything is encrypted whenever a passphrase is set and the cryptography package is
    installed. With a passphrase and no package, nothing is written (_round refuses)."""
    return bool(passphrase) and vault.available()


def _read_shared_memory(folder: Path, passphrase: str) -> dict | None:
    """The shared memory, decrypted if it is sealed. None when the shared copy has none.
    Raises RuntimeError (and so skips this round, changing nothing) when it cannot be read."""
    sealed = folder / SEALED_NAME
    if sealed.exists():
        if not passphrase:
            raise RuntimeError("The shared memory is encrypted; set the same sync passphrase "
                               "as your other computer to read it. Nothing was changed.")
        if not vault.available():
            raise RuntimeError("The shared memory is encrypted; install the cryptography package "
                               "(pip install cryptography). Nothing was changed.")
        try:
            data = vault.open_text(sealed.read_text(encoding="utf-8"), passphrase)
        except vault.WrongPassphrase:
            raise RuntimeError("The shared memory is encrypted with a different passphrase than "
                               "this computer's. Nothing was changed.")
        except (OSError, ValueError, KeyError):
            raise RuntimeError("The shared memory file is being synced right now; trying again later.")
        if not isinstance(data, dict):
            raise RuntimeError("The shared memory file could not be read; trying again later.")
        return data
    plain = folder / SHARED_NAME
    data = _read_json(plain)
    if data is None and plain.exists():
        try:
            if isinstance(json.loads(plain.read_text(encoding="utf-8")), list):
                return None                   # the stub, with long_term.enc gone: no memory
        except (OSError, ValueError):
            pass
        raise RuntimeError("The shared memory file is being synced right now; trying again later.")
    return data


def _is_stub(path: Path) -> bool:
    """A file left as a JSON list on purpose: its contents are in the encrypted file beside it."""
    try:
        return isinstance(json.loads(path.read_text(encoding="utf-8")), list)
    except (OSError, ValueError):
        return False


def _read_shared_settings(folder: Path, passphrase: str) -> dict:
    """The readable settings.json: everything without a passphrase, nothing once sealed."""
    path = folder / SETTINGS_NAME
    data = _read_json(path)
    if data is not None or not path.exists():
        return data or {}
    if not _is_stub(path):
        raise RuntimeError("The shared settings are being synced right now; trying again later.")
    if not passphrase:
        raise RuntimeError("The shared settings are encrypted; set the same sync passphrase "
                           "as your other computer to read them. Nothing was changed.")
    return {}


def _read_secrets(folder: Path, passphrase: str) -> tuple[dict, bytes | None]:
    """What secrets.enc holds. Raises rather than guess: a round that went on without it would
    have to write what it could not encrypt, or read "can't open" as "deleted"."""
    path = folder / SECRETS_NAME
    if not path.exists():
        return {}, None
    try:
        return decrypt_secrets(path.read_text(encoding="utf-8"), passphrase)
    except WrongPassphrase:
        raise RuntimeError("The shared keys are encrypted with a different passphrase than "
                           "this computer's. Nothing was changed.")
    except (OSError, ValueError, KeyError):
        raise RuntimeError("secrets.enc could not be read right now; trying again later.")


def _seal_handoffs(folder: Path, passphrase: str) -> None:
    """Conversation turns an older Jarvis left in plain text: encrypt them where they are."""
    for p in folder.glob("handoff_*.json"):
        data = _read_json(p)
        if data and "turns" in data:
            data["sealed"] = vault.seal(data.pop("turns"), passphrase)
            _write_atomic(p, json.dumps(data))


def _read_shared_files(folder: Path, passphrase: str) -> dict:
    out = {}
    for name in SHARED_FILES:
        enc = folder / FILES_DIR / (name + ".enc")
        try:
            if enc.exists():
                if passphrase and vault.available():
                    out[name] = vault.open_text(enc.read_text(encoding="utf-8"), passphrase)
                else:
                    raise RuntimeError("Some shared files are encrypted; set the same sync "
                                       "passphrase as your other computer. Nothing was changed.")
            else:
                out[name] = (folder / FILES_DIR / name).read_text(encoding="utf-8")
        except vault.WrongPassphrase:
            raise RuntimeError("Shared files are encrypted with a different passphrase than this "
                               "computer's. Nothing was changed.")
        except FileNotFoundError:
            pass
        except (OSError, UnicodeDecodeError, ValueError, KeyError):
            raise RuntimeError("The shared files are being synced right now; trying again later.")
    return out


# ── this computer's side ──────────────────────────────────────────────────────
def _mem_dir() -> Path:
    return BASE_DIR / "memory"


def _local_files() -> dict:
    out = {}
    for name in SHARED_FILES:
        try:
            out[name] = (_mem_dir() / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            pass
        except (OSError, UnicodeDecodeError):    # locked is not deleted
            raise RuntimeError(f"{name} is in use right now; trying again in a minute.")
    return out


def _write_local_files(before: dict, merged: dict) -> None:
    for name in set(before) | set(merged):
        p = _mem_dir() / name
        if name in merged and before.get(name) != merged[name]:
            _write_atomic(p, merged[name])
        elif name not in merged and name in before:
            try:
                p.unlink()
            except OSError:
                pass


def _apply_settings(shared: dict, secrets: dict | None) -> None:
    """Write merged settings (and secrets, when they are synced) into api_keys.json,
    leaving everything that belongs to this machine as it is."""
    with config_manager._lock:
        data = config_manager._read_for_write()
        flat = flatten_settings(data)
        cur_shared, cur_secret = classify(data)
        for key in cur_shared:
            flat.pop(_unk(key), None)
        if secrets is not None:
            for key in cur_secret:
                flat.pop(_unk(key), None)
        for key, v in shared.items():
            flat[_unk(key)] = v
        for key, v in (secrets or {}).items():
            flat[_unk(key)] = v
        new = unflatten_settings(flat)
        if new != data:
            config_manager._write_config(new)


# ── one round ─────────────────────────────────────────────────────────────────
def _load_base() -> dict:
    snap = _read_json(SNAPSHOT_FILE) or {}
    if "v" not in snap:                        # the old snapshot: memory only, OneDrive folder
        snap = {"v": 2, "where": "folder:" + str(_folder() or "").lower() if snap else "",
                "memory": snap}
    if snap.get("where") != _where():
        return {}                              # agreed with another shared copy: start afresh
    return snap


class _Retry(Exception):
    pass


def _settings_were_lost() -> bool:
    """api_keys.json is gone, or was set aside as unreadable, since the last agreed round.
    What is missing from it now was not switched off by anybody."""
    if not config_manager.CONFIG_FILE.exists():
        return True
    try:
        agreed = SNAPSHOT_FILE.stat().st_mtime
    except OSError:
        return False
    for p in CONFIG_DIR.glob(config_manager.CONFIG_FILE.name + ".broken-*"):
        stamp = p.name.rsplit("-", 1)[-1]
        if stamp.isdigit() and int(stamp) >= int(agreed):
            return True
    return False


def _forget_losses(folder: Path, base: dict) -> dict:
    """`base` without every part that one side has LOST, as opposed to emptied.

    A three-way merge reads "was agreed, is not there now" as a deletion and repeats it on the
    other side. That is right for one forgotten fact and ruinous for a missing or damaged file:
    without its base, that part becomes a first meeting, and both sides keep everything."""
    base = dict(base)
    if memory_manager.recovered() or not memory_manager.MEMORY_PATH.exists():
        base.pop("memory", None)
    if _settings_were_lost():
        base.pop("settings", None)
        base.pop("secrets", None)
    if not (folder / SETTINGS_NAME).exists():
        base.pop("settings", None)
    if not (folder / SECRETS_NAME).exists():
        base.pop("secrets", None)
        if _is_stub(folder / SETTINGS_NAME):       # the settings were in it too
            base.pop("settings", None)
    if not (folder / FILES_DIR).exists():
        base.pop("files", None)
    return base


def _shared_state(path: Path, passphrase: str) -> str:
    """"ok", "wrong" (encrypted, and this passphrase doesn't fit), "broken" (not even an encrypted
    file any more), "busy" or "none"."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "none"
    except UnicodeDecodeError:
        return "broken"
    except OSError:
        return "busy"
    try:
        if path.suffix == ".json":
            json.loads(text)
        else:
            vault.open_text(text, passphrase)
        return "ok"
    except (WrongPassphrase, vault.WrongPassphrase):
        return "wrong"
    except (ValueError, KeyError, TypeError, AttributeError):
        return "broken"


_unreadable_since: dict[str, float] = {}


def _mend(folder: Path, repo, passphrase: str, agreed: bool) -> list[str]:
    """Take damaged files out of the shared copy, so that this round writes them again. Returns their
    names; [] when nothing is certain, and then nothing is touched.

    Git hands over a file whole, so one that can't be parsed there IS damaged; a cloud folder gets an
    hour first, to finish its download. One that parses but doesn't open could simply mean a mistyped
    passphrase here: it only counts as damaged when this passphrase opens the others."""
    names = [SHARED_NAME, SETTINGS_NAME]
    if passphrase:
        names += [SEALED_NAME, SECRETS_NAME] + [f"{FILES_DIR}/{n}.enc" for n in SHARED_FILES]
    state = {n: _shared_state(folder / n, passphrase) for n in names}
    sealed = [v for n, v in state.items() if n.endswith(".enc")]
    if "busy" in state.values():
        return []
    fits = "ok" in sealed or ("wrong" not in sealed and agreed)
    bad = [n for n, v in state.items() if v == "broken" or (v == "wrong" and "ok" in sealed)]
    if not bad or (sealed and not fits):
        return []
    if repo is None:
        key = str(folder)
        if time.time() - _unreadable_since.setdefault(key, time.time()) < 3600:
            return []
        _unreadable_since.pop(key, None)
    for n in bad:                              # git's history keeps the damaged one; a folder doesn't
        p = folder / n
        if repo is None:
            os.replace(p, p.with_name(f"{p.name}.damaged-{int(time.time())}"))
        else:
            p.unlink()
    return bad


def _repair_mark(folder: Path) -> str:
    return str((_read_json(folder / REPAIRED_NAME) or {}).get("id") or "")


def _big_change(ours: dict, merged: dict) -> int:
    """Another computer dropped or replaced many facts: keep how it was here first. No backup, no round."""
    from memory import backups
    try:
        return backups.guard(ours, merged, "a big change from another device")
    except Exception as e:
        raise RuntimeError(f"Another device dropped or changed many facts, and no backup could be made here first "
                           f"({str(e)[:120]}). Nothing was changed.")


def _round(folder: Path, repo) -> tuple[int, int, str]:
    """Merge once. Raises _Retry when GitHub refused the push."""
    try:
        return _merge_round(folder, repo, [])
    except RuntimeError:
        mended = _mend(folder, repo, _passphrase(), bool(_load_base()))
        if not mended:
            raise
    print(f"[Sync] damaged in the shared copy, written again from here: {', '.join(mended)}")
    return _merge_round(folder, repo, mended)


def _merge_round(folder: Path, repo, mended: list[str]) -> tuple[int, int, str]:
    note = ""
    base = _load_base()
    mark = _repair_mark(folder)
    if base and mark != base.get("repaired", ""):
        base = {k: v for k, v in base.items() if k in ("v", "where")}     # as if meeting for the first time
    if mended:
        for part in ("memory", "settings", "secrets", "files"):
            base.pop(part, None)
        note = " A damaged file in the shared copy was mended from this computer."
    passphrase = _passphrase()
    seal = bool(passphrase)
    if seal and not (vault.available() and _crypto_ok()):
        # Going on would put memory and settings in the shared copy in plain text.
        raise RuntimeError("A sync passphrase is set, but this computer cannot encrypt: install the "
                           "cryptography package (pip install cryptography). Nothing was changed.")
    raw_set = _read_shared_settings(folder, passphrase)
    if seal and _replace_public_topics(raw_set, base.get("settings", {}), passphrase):
        _status["topics_replaced"] = True

    # ours
    try:
        ours_mem = memory_manager.load_memory()
    except OSError as e:
        raise RuntimeError(f"{e}; trying again in a minute.")
    if not seal:                                   # who is who in the user's life never leaves in readable form
        ours_mem.pop(people.CATEGORY, None)
        base = {**base, "memory": {k: v for k, v in base["memory"].items() if k != people.CATEGORY}} if base.get("memory") else base
    ours_cfg = config_manager.load_api_keys()
    if not ours_cfg and config_manager.CONFIG_FILE.exists():
        raise RuntimeError("This computer's settings can't be read right now; trying again in a minute.")
    ours_set, ours_sec = _classify_for(ours_cfg, seal)
    base = _forget_losses(folder, base)
    ours_files = _local_files()

    # theirs
    had_memory = bool(base.get("memory"))
    shared_mem = folder / SHARED_NAME
    sealed_mem = folder / SEALED_NAME
    theirs_mem = _read_shared_memory(folder, passphrase)
    if theirs_mem is None:
        # No memory in the shared copy at all. Reading that as "the other computer deleted
        # everything" would wipe this one; treat it as a first round (a union) instead.
        theirs_mem = {}
        base = dict(base)
        base.pop("memory", None)
        if had_memory:
            mended = mended or [SEALED_NAME]   # it had one and lost it: the others must add theirs too
    if mended:
        mark = os.urandom(8).hex()
    theirs_files = _read_shared_files(folder, passphrase)
    sec_path = folder / SECRETS_NAME
    base_set, base_sec = _readable(base.get("settings", {})), base.get("secrets", {})
    if seal:
        # Everything is one encrypted store. Settings an older Jarvis left readable are taken in.
        opened, salt = _read_secrets(folder, passphrase)
        theirs_set, theirs_sec = {}, _travels({**raw_set, **opened})
        base_set, base_sec = {}, _travels({**base.get("settings", {}), **base_sec})
    else:
        note += " Keys stay on each computer (no sync passphrase set)."
        theirs_set, theirs_sec, salt = _readable(raw_set), {}, None

    # merge
    # with word that this computer keeps the lists about people in the memory; it is here once the round is through
    mem, i1, o1 = merge(base.get("memory", {}), people.announced(ours_mem) if seal else ours_mem, theirs_mem)
    lost = _big_change(ours_mem, mem)
    if lost:
        note += f" {lost} facts were dropped or replaced by another device; a backup from just before is kept."
    st, i2, o2 = merge_flat(base_set, ours_set, theirs_set)
    fl, i3, o3 = merge_flat(base.get("files", {}), ours_files, theirs_files)
    sec, i4, o4 = merge_flat(base_sec, ours_sec, theirs_sec) if seal else ({}, 0, 0)

    # write the shared copy
    if seal:
        # Encrypted: long_term.enc replaces long_term.json in the shared copy (old commits keep
        # the plain one until the history is scrubbed: `python jarvis_sync.py scrub-history`).
        if mem != theirs_mem or not sealed_mem.exists():
            _write_atomic(sealed_mem, vault.seal_text(mem, passphrase))
        # long_term.json stays as a stub that is not a JSON object. A Jarvis from before
        # this change reads it, cannot parse it as memory, and skips its whole round
        # ("being synced right now") instead of reading a missing file as "everything was
        # deleted" and wiping itself. It holds nothing personal.
        if _read_json(shared_mem) is not None or not shared_mem.exists():
            _write_atomic(shared_mem, MEMORY_STUB)
    elif mem != theirs_mem:
        _write_atomic(shared_mem, mem)
    if seal:
        if not _is_stub(folder / SETTINGS_NAME):
            _write_atomic(folder / SETTINGS_NAME, SETTINGS_STUB)
        _seal_handoffs(folder, passphrase)
    elif st != raw_set:
        _write_atomic(folder / SETTINGS_NAME, st)
    for name in set(fl) | set(theirs_files):
        p = folder / FILES_DIR / name
        enc = p.with_name(name + ".enc")
        if name in fl:
            if seal:
                if fl[name] != theirs_files.get(name) or not enc.exists():
                    _write_atomic(enc, vault.seal_text(fl[name], passphrase))
                if p.exists():
                    p.unlink()
            elif fl[name] != theirs_files.get(name):
                _write_atomic(p, fl[name])
        else:
            for q in (p, enc):
                if q.exists():
                    q.unlink()
    if seal and (sec != opened or not sec_path.exists()):
        _write_atomic(sec_path, encrypt_secrets(sec, passphrase, salt))

    if mended:
        _write_atomic(folder / REPAIRED_NAME, {"id": mark})
    if repo is not None:
        repo.commit("sync")                    # the history is public: no computer names in it
        if repo.ahead() and not repo.push():
            raise _Retry()

    # only now, with the shared copy accepted, change this computer — merged three ways
    # against what we read, so anything said in the last few seconds is kept too
    # (each under its own lock: a fact saved between our read and our write must survive)
    with memory_manager._rmw_lock:
        now_mem = memory_manager.load_memory()
        stays = {} if seal else {k: now_mem.pop(k) for k in [people.CATEGORY] if k in now_mem}
        final_mem = mem if now_mem == ours_mem else merge(ours_mem, now_mem, mem)[0]
        if final_mem != now_mem:
            memory_manager.save_memory(copy.deepcopy({**final_mem, **stays}))
        memory_manager.recovery_done()
    with config_manager._lock:
        now_set, now_sec = _classify_for(config_manager._read_for_write(), seal)
        final_set = st if now_set == ours_set else merge_flat(ours_set, now_set, st)[0]
        final_sec = None
        if seal:
            final_sec = sec if now_sec == ours_sec else merge_flat(ours_sec, now_sec, sec)[0]
        if final_set != now_set or (final_sec is not None and final_sec != now_sec):
            _apply_settings(final_set, final_sec)
    now_files = _local_files()
    final_fl = fl if now_files == ours_files else merge_flat(ours_files, now_files, fl)[0]
    _write_local_files(now_files, final_fl)

    snap = {"v": 2, "where": _where(), "memory": mem, "settings": st, "files": fl, "repaired": mark}
    if seal:
        snap["secrets"] = sec
    elif base.get("secrets"):
        snap["secrets"] = base["secrets"]
    _write_atomic(SNAPSHOT_FILE, snap)
    if seal:
        note += people.held_up()
    _unreadable_since.pop(str(folder), None)
    if lost:
        _tell_big_change(lost)
    return i1 + i2 + i3 + i4, o1 + o2 + o3 + o4, note


_public: dict[str, bool] = {}


def _is_public(remote: str) -> bool:
    """True only when GitHub says anyone can read this repository. Asked once per run."""
    if remote not in _public:
        from core import gitsync
        answer = gitsync.is_public_github(remote)
        if answer is None:
            return False
        _public[remote] = answer
    return _public[remote]


def _own_device_files(folder: Path) -> dict[str, str]:
    """This computer's handoff file, written between rounds; kept across the reset."""
    out = {}
    try:
        from core import handoff
        name = f"handoff_{handoff._safe(handoff.device_name())}.json"
        p = folder / name
        if p.exists():
            out[name] = p.read_text(encoding="utf-8")
    except Exception:
        pass
    return out


TOPICS_NOTE = ("Your phone-notification topics were readable in the public data repository, so they "
               "were replaced. If you use the ntfy app, subscribe to the two new ones shown in "
               "PLUGIN SETTINGS > PHONE & DEVICES. The Jarvis phone app is not affected.")


def _tell_topics_replaced() -> None:
    try:
        from core import addons
        addons.notice("Phone topics replaced", TOPICS_NOTE, "warn")
    except Exception:
        pass


def _tell_big_change(n: int) -> None:
    try:
        from core import addons
        addons.notice("Many facts changed", f"Another device dropped or replaced {n} facts in Jarvis's memory. If that "
                      "wasn't meant, say \"put my memory back to before that change\".", "warn")
    except Exception:
        pass


def sync_once(interactive: bool = False) -> str:
    folder = _folder()
    if folder is None:
        return "Device sync is switched off."
    with _lock:
        repo = None
        if _method() == "git":
            from core import gitsync
            repo = gitsync.DataRepo(folder, _remote(), _branch())
            if not _passphrase() and _is_public(_remote()):
                _status.update(last_run=time.strftime("%H:%M:%S"), last_result=(
                    "error: the data repository is public and no sync passphrase is set, so your "
                    "memory would be readable by anyone. Set a passphrase to sync."))
                return _status["last_result"]
            try:
                repo.ensure(interactive=interactive)
            except gitsync.GitError as e:
                _status.update(last_run=time.strftime("%H:%M:%S"), last_result=f"error: {e}")
                return _status["last_result"]
        else:
            folder.mkdir(parents=True, exist_ok=True)

        result = None
        for _ in range(MAX_ROUNDS):
            if repo is not None:
                keep = _own_device_files(folder)
                if not repo.fetch(interactive=interactive):
                    result = ("Could not reach the data repository (offline, or git is not "
                              "signed in to GitHub); trying again in a minute.")
                    if interactive:
                        try:
                            repo.check(interactive=True)
                        except gitsync.GitError as e:
                            result = f"error: {e}"
                    break
                repo.reset_to_remote()
                for name, text in keep.items():
                    _write_atomic(folder / name, text)
            try:
                taken_in, sent_out, note = _round(folder, repo)
            except _Retry:
                continue
            except RuntimeError as e:
                result = str(e)
                break
            _status.update(changes_in=taken_in, changes_out=sent_out)
            result = (f"in sync ({taken_in} from other devices, {sent_out} sent)." + note).strip()
            if _status.pop("topics_replaced", False):
                result += " " + TOPICS_NOTE
                _tell_topics_replaced()
            break
        else:
            result = "The other computer kept pushing at the same moment; trying again in a minute."
    _status.update(last_run=time.strftime("%H:%M:%S"), last_result=result)
    if wrong_passphrase(result):
        _tell_wrong_passphrase()
    return result


# ── a new passphrase, on every device ─────────────────────────────────────────
def _rekeyed(folder: Path, old: str, new: str) -> dict[Path, str]:
    """Every encrypted file of the shared copy, opened with `old`, as it reads with `new`. Raises
    rather than leave one out. Writes nothing."""
    salt, out = os.urandom(16), {}
    for p in [*sorted(folder.glob("*.enc")), *sorted((folder / FILES_DIR).glob("*.enc"))]:
        out[p] = vault.seal_text(vault.open_text(p.read_text(encoding="utf-8"), old), new, salt)
        if vault.open_text(out[p], new) != vault.open_text(p.read_text(encoding="utf-8"), old):
            raise ValueError(p.name)
    for p in folder.glob("handoff_*.json"):
        data = _read_json(p) or {}
        if "sealed" in data:
            try:
                out[p] = json.dumps({**data, "sealed": vault.seal(vault.open_(data["sealed"], old), new, salt)})
            except vault.WrongPassphrase:
                continue                       # a few old turns nobody can read any more
    return out


def _new_topics() -> dict:
    """The phone topics work like passwords and were readable wherever the old passphrase was."""
    cur = config_manager.get_plugin_config("phone_link") or {}
    return {k: prefix + os.urandom(16).hex() for k, prefix in _TOPICS.items() if cur.get(k)}


def change_passphrase(new: str, interactive: bool = True) -> tuple[bool, str]:
    """On the first device: encrypt the shared copy again with `new`. On the others, where the shared
    copy no longer opens with the passphrase they have: take `new` over if it is the right one.

    The shared copy changes in one push, and this computer's passphrase only after GitHub took it, so
    whenever this stops, running it again finishes it."""
    old = _passphrase()
    if _folder() is None or not old:
        return False, "Sync with a passphrase isn't set up on this computer."
    if len(new) < 12:
        return False, "Use at least 12 characters; a few random words work well."
    if not (vault.available() and _crypto_ok()):
        return False, "This computer can't encrypt: pip install cryptography. Nothing was changed."
    result = sync_once(interactive=interactive)
    if wrong_passphrase(result):
        ok, result = turn_on({"passphrase": new}, interactive=interactive)
        if not ok:
            return False, ("Neither the passphrase this computer has nor that one opens the shared copy. Nothing was changed."
                           if wrong_passphrase(result) else result)
        from memory import backups
        backups.reseal()
        return True, "This computer uses the new passphrase now. " + result
    if not result.startswith("in sync"):
        return False, result
    if new == old:
        return False, "That is the passphrase already in use."
    from memory import backups
    try:
        backups.make("before changing the passphrase", before=True)
    except Exception as e:
        return False, f"No backup could be made first ({str(e)[:120]}). Nothing was changed."
    folder = _folder()
    with _lock:
        repo = None
        if _method() == "git":
            from core import gitsync
            repo = gitsync.DataRepo(folder, _remote(), _branch())
            if not repo.fetch(interactive=interactive):
                return False, "GitHub can't be reached. Nothing was changed."
            repo.reset_to_remote()
        try:
            fresh = _rekeyed(folder, old, new)
        except (vault.WrongPassphrase, OSError, ValueError, KeyError) as e:
            return False, f"The shared copy could not be read whole ({type(e).__name__}); try again. Nothing was changed."
        before = {p: p.read_text(encoding="utf-8") for p in fresh}
        try:
            for p, text in fresh.items():
                _write_atomic(p, text)
            if repo is not None:
                repo.commit("sync")
                if not repo.push(interactive=interactive):
                    raise RuntimeError("another computer was syncing at the same moment; try again")
        except Exception as e:
            if repo is not None:
                repo.reset_to_remote()
            else:
                for p, text in before.items():
                    _write_atomic(p, text)
            return False, f"Not changed: {str(e)[:200]}"
        config_manager.save_plugin_config(NAMESPACE, {"passphrase": new})
        topics = _new_topics()
        if topics:
            config_manager.save_plugin_config("phone_link", topics)
            link = folder / "link.json"        # folder mode shares them there (plugins/_ntfy.py)
            if repo is None and link.exists():
                _write_atomic(link, {**(_read_json(link) or {}), **topics})
    result = sync_once(interactive=interactive)
    left = backups.reseal()
    note = f" {left} older backup(s) still need the old passphrase." if left else ""
    if topics:
        note += (" The phone-notification topics are new too: if you use the ntfy app, subscribe to the two in "
                 "PLUGIN SETTINGS > PHONE & DEVICES.")
    return True, ("The shared copy and the backups use the new passphrase now. " + result + note)


_told_wrong = False


def _tell_wrong_passphrase() -> None:
    """This computer used to sync and no longer can: probably the passphrase was changed elsewhere."""
    global _told_wrong
    if _told_wrong or not _load_base():
        return
    _told_wrong = True
    try:
        from core import addons
        addons.notice("New sync passphrase needed", "The shared copy no longer opens with the passphrase on this computer. "
                      "If you changed it on another one: Ctrl+K, Bring Jarvis over, and type the new one here too.", "warn")
    except Exception:
        pass


JOIN_BRANCH = "jarvis-data"


def turn_on(values: dict, interactive: bool = True) -> tuple[bool, str]:
    """Save sync settings and sync once. When that fails they are put back as they were: a wrong
    passphrase used to stay saved, and the next try then said "already connected"."""
    before = dict(config_manager.get_plugin_config(NAMESPACE) or {})
    config_manager.save_plugin_config(NAMESPACE, {**values, "enabled": True})
    try:
        result = sync_once(interactive=interactive)
    except Exception as e:
        result = f"error: {e}"
    if result.startswith("in sync"):
        return True, result
    config_manager.save_plugin_config(NAMESPACE, {**{k: "" for k in values}, "enabled": False, **before})
    return False, result


def wrong_passphrase(result: str) -> bool:
    return "different passphrase" in result


def code_repo_url() -> str:
    """Where this copy of Jarvis was downloaded from; the data branch lives in the same place."""
    import subprocess
    try:
        return subprocess.run(["git", "-C", str(config_manager.CONFIG_DIR.parent), "remote", "get-url", "origin"],
                              capture_output=True, text=True, timeout=15,
                              creationflags=0x08000000 if os.name == "nt" else 0).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def join(passphrase: str, remote: str = "") -> tuple[bool, str]:
    """First run on a new PC: bring memory, settings and keys over from the other one."""
    from core import gitsync
    remote = (remote or code_repo_url()).strip()
    if not gitsync.available():
        return False, "git is not installed. Run install-windows.ps1 once more; it installs it."
    if not remote:
        return False, "This copy of Jarvis wasn't downloaded with git, so it doesn't know where to look."
    if not passphrase:
        return False, "Type the sync passphrase you chose on your other PC."
    try:
        heads = gitsync._run(["ls-remote", "--heads", remote, JOIN_BRANCH], None, check=True, want_output=True)
    except gitsync.GitError:
        return False, "Couldn't reach GitHub. Check the internet connection and try again."
    if not (heads.stdout or "").strip():
        return False, ("Your other PC hasn't saved anything yet. On it, run: "
                       f"python jarvis_sync.py connect {remote} --allow-public")
    ok, result = turn_on({"method": "git", "remote": remote, "branch": JOIN_BRANCH,
                          "folder": _default_folder("git"), "passphrase": passphrase})
    if not ok and wrong_passphrase(result):
        return False, "That isn't the passphrase your other PC uses. Nothing was changed; try again."
    return ok, result


def _loop() -> None:
    time.sleep(5)  # let the app finish starting
    while True:
        try:
            if _folder() is not None:
                sync_once()
        except Exception as e:  # never take the app down over a sync
            _status["last_result"] = f"error: {e}"
        time.sleep(INTERVAL_SECONDS)


_thread: threading.Thread | None = None


def _start() -> None:
    global _thread
    if os.environ.get("JARVIS_SYNC_NO_THREAD"):
        return                                 # jarvis_sync.py and tests drive it themselves
    if _thread is None:
        _thread = threading.Thread(target=_loop, name="device_sync", daemon=True)
        _thread.start()


def _test(values: dict) -> tuple[bool, str]:
    """The TEST & SYNC NOW button."""
    method = str(values.get("method") or "").lower() or ("git" if values.get("remote") else "folder")
    folder = Path(os.path.expandvars(str(values.get("folder") or "").strip()
                                     or _default_folder(method))).expanduser()
    if method == "git":
        from core import gitsync
        if not gitsync.available():
            return False, "git is not installed. Get it from https://git-scm.com/download/win"
        if not str(values.get("remote") or "").strip():
            return False, "Put the address of your private data repository in the box first."
    else:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".jarvis_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as e:
            return False, f"Cannot write to {folder}: {e}"
    if not values.get("enabled"):
        return True, "Looks fine. Switch ON and save to start syncing."
    return True, sync_once()


PLUGIN = {
    "name": "device_sync",
    "description": (
        "Reports or runs the sync of memory, settings and keys between the user's computers. "
        "Use when they ask whether their computers are in sync, or to sync now."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "sync_now"]},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Memory and settings sync between computers: status / sync_now.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "DEVICE SYNC (ONE JARVIS ON EVERY COMPUTER)",
    "fields": [
        {"key": "enabled", "label": "Sync with my other computers", "type": "toggle",
         "default": False},
        {"key": "method", "label": "Through", "type": "choice", "options": ["git", "folder"],
         "default": "folder"},
        {"key": "remote", "label": "Private data repository (git), e.g. "
                                   "https://github.com/you/jarvis-data.git", "type": "text"},
        {"key": "branch", "label": "Branch for the data (git), e.g. jarvis-data; blank = main",
         "type": "text"},
        {"key": "folder", "label": "Local folder (a cloud-drive folder, or where the git copy lives)",
         "type": "text", "placeholder": _default_folder("folder")},
        {"key": "passphrase", "label": "Sync passphrase (same on every computer; encrypts everything "
                                       "shared; blank keeps keys on each computer)",
         "type": "password"},
    ],
    "action": {"label": "TEST & SYNC NOW", "run": _test},
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").lower()
    try:
        if _folder() is None:
            return outcome.failed("device_sync", "sync is switched off; turn it on in "
                                  "plugin settings on each computer")
        result = sync_once() if action == "sync_now" else _status["last_result"]
        return outcome.done(f"device_sync_{action}", result=result, through=_method(),
                            last_run=_status["last_run"], folder=str(_folder()))
    except Exception as e:
        return outcome.failed(f"device_sync_{action}", f"sync error: {e}")


_start()
