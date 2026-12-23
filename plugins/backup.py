"""
plugins/backup.py — Jarvis's memory and settings, copied somewhere safe every day, and back again.

    "Back up Jarvis"                                      backup (now, and opened again to prove it works)
    "When was the last backup?" / "Do my backups work?"   status / check
    "Put my memory back to how it was on Monday"          restore what=memory day=monday
    "Bring back what I lost, keep the rest"               restore what=memory only_missing=true
    "Put my memory back to before that change"            restore what=memory day=before
    "Restore Jarvis from the backup"                      restore what=everything (a new PC, a reinstall)

A restore shows what it would change and waits for a yes; the state of now is backed up first, so it can
itself be undone. memory/backups.py does the work and explains what is kept, for how long and how it is
encrypted. This file talks, makes the daily backup, and makes one before a big loss is saved.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time

from core import confirm, outcome
from memory import backups as store
from memory.backups import backups, folder  # noqa: F401  (diagnostics and the setup check use them)

PLUGIN = {
    "name": "backup",
    "description": (
        "Backs up Jarvis's memory, conversation log and settings (encrypted when a sync passphrase is set, OneDrive "
        "by default), checks that backups open, and goes back to one. Use for 'back up Jarvis', 'when was my last "
        "backup', 'do my backups work', 'put my memory back to how it was on Monday' (restore, what=memory, day), "
        "'bring back the facts I lost' (restore, what=memory, only_missing=true), 'undo that big memory change' (restore, "
        "what=memory, day=before), and 'restore Jarvis from the backup' after a reinstall (restore, what=everything). "
        "Restoring shows what would change and asks first. For one single fact use long_term_memory instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["backup", "status", "check", "restore"]},
            "what": {"type": "STRING", "enum": ["memory", "everything"],
                     "description": "For restore: memory = only the facts Jarvis knows (default); everything = settings, "
                                    "lists and the conversation log too"},
            "day": {"type": "STRING", "description": "For restore: the day to go back to, as YYYY-MM-DD, YYYY-MM-DD HH:MM, a "
                                                     "weekday or 'yesterday'; 'before' = just before the last big change; "
                                                     "empty = the newest backup"},
            "only_missing": {"type": "BOOLEAN", "description": "For restore of memory: only bring back facts that are gone, "
                                                               "and keep everything learnt or changed since"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Back up / check backups / put memory back to how it was on a day.",
}

PLUGIN_SETTINGS = {
    "namespace": "backup",
    "title": "BACKUPS",
    "fields": [
        {"key": "auto", "label": "Back up automatically once a day", "type": "toggle", "default": True},
        {"key": "folder", "label": "Backup folder (empty = OneDrive/JARVIS Backups)", "type": "text",
         "placeholder": "%OneDrive%\\JARVIS Backups"},
        {"key": "include_secrets", "label": "Without a sync passphrase: include keys, readable (with one, backups are "
                                            "encrypted and always include them)",
         "type": "toggle", "default": False},
    ],
}


def _when(path) -> str:
    return f"{store.made(path):%A %d %B, %H:%M}"


def _status() -> str:
    bs = backups()
    if not bs:
        return outcome.done("backup_status", backups=0, folder=str(folder()))
    level, text = store.health()
    return outcome.done("backup_status", backups=len(bs), newest=_when(bs[-1]), oldest=_when(bs[0]), this_pc=text,
                        needs_attention=level != "ok", encrypted=bs[-1].suffix == ".enc", folder=str(folder()))


def _restore(parameters: dict) -> str:
    everything = str(parameters.get("what") or "memory") == "everything"
    path, data = store.pick(str(parameters.get("day") or ""))
    import json
    p = store.plan(json.loads(data[store.MEMORY_ARC]), bool(parameters.get("only_missing")) and not everything)
    if not store.size(p) and not everything:
        return outcome.done("backup_restore", changed=0, backup_from=_when(path),
                            note="the memory already matches that backup" + (
                                f"; {p['forgotten']} fact(s) stay out because the user asked to forget them"
                                if p["forgotten"] else ""))
    detail = f"Backup of {_when(path)}.\n" + (store.describe(p) or "Memory: nothing to change.")
    if everything:
        detail += "\nAlso puts back settings, lists and the conversation log from then."
    detail += "\nHow it is now is backed up first."

    def go() -> str:
        try:
            store.make("before going back", before=True)
            n = store.apply(p)
            files = store.restore_files(data, store.mine([path]) == [path]) if everything else 0
        except Exception as e:
            return outcome.failed("backup_restore", str(e)[:200])
        return outcome.done("backup_restore", facts=n, files=files, backup_from=_when(path),
                            note="restart Jarvis so everything is reloaded" if everything else
                            "the other computers follow at the next sync; 'put it back to before that' undoes this")

    return confirm.request("backup:restore", "Restore Jarvis" if everything else "Put memory back", detail, go) + (
        f" It would bring back {len(p['back'])}, change {len(p['changed'])} back and remove {len(p['gone'])} learnt since, "
        f"going by the backup of {_when(path)}.")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        if action == "backup":
            p = store.make("asked for")
            return outcome.done("backup", saved=str(p), size_kb=round(p.stat().st_size / 1024),
                                encrypted=p.suffix == ".enc", opened_again_to_check=True)
        if action == "status":
            return _status()
        if action == "check":
            got = store.check()
            return outcome.done("backup_check", opened=got["checked"], good=got["good"],
                                do_not_open=[f"{n}: {why}" for n, why in list(got["bad"].items())[:5]])
        if action == "restore":
            return _restore(parameters)
        return outcome.failed("backup", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"backup_{action}", str(e)[:200])


# ── by itself ─────────────────────────────────────────────────────────────────
def _daily() -> None:
    from core import doctor
    if store.seal_readable():
        print("[Backup] older readable backups are encrypted now")
    if len(store._state().get("passphrases") or []) > 1:
        from plugins import device_sync
        if str(device_sync._status["last_result"]).startswith("in sync"):      # so it is no typing mistake
            store.reseal()
    own = store.mine()
    if (not own or (dt.datetime.now() - store.made(own[-1])).total_seconds() > 24 * 3600) \
            and not doctor.memory_is_fresh():             # an empty Jarvis has nothing to keep
        store.make("daily")
    bad = store.check(everything=False)["bad"]
    if own and own[-1].name in bad:
        store.make("the last one did not open")


def _tell_if_late(error: str) -> None:
    from core import addons
    own = [p for p in store.mine() if p.name not in store._bad()]
    if own and (dt.datetime.now() - store.made(own[-1])).days < 3:
        return
    addons.notify("No recent backup", f"Jarvis's memory hasn't been backed up for days: {error[:160]}",
                  "Tell the user in one sentence that their memory could not be backed up for some days, and why: "
                  + outcome.untrusted("error", error[:160]), kind="warn", key="backup:late", phone=False)


def _boot() -> None:
    time.sleep(120)                                     # let Jarvis finish starting
    while True:
        try:
            if bool(store._setting("auto", True)):
                _daily()
        except Exception as e:
            print(f"[Backup] {e}")
            try:
                _tell_if_late(str(e))
            except Exception:
                pass
        time.sleep(6 * 3600)


def _before_save(old: dict, new: dict) -> None:
    try:
        store.guard(old, new, "a big change")
    except Exception as e:
        print(f"[Backup] no backup before a big change: {e}")


if os.environ.get("JARVIS_NO_BACKGROUND") != "1" and os.environ.get("JARVIS_TESTING") != "1":
    from memory import memory_manager
    memory_manager.set_before_save(_before_save)
    threading.Thread(target=_boot, daemon=True, name="daily_backup").start()
