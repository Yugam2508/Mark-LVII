"""
plugins/_life_store.py — small JSON files kept beside the life profile.

The practice log, trips and night reviews live in your knowledge folder under
"JARVIS Life/" (OneDrive by default), the same place as the life profile, so
both PCs and the OneDrive app on the phone see the same data and you can open
the files yourself. Writes go to a temporary file first and are then swapped
in, so a crash or a OneDrive sync mid-write never leaves half a file.

What is about other people (promises, birthdays, who to keep in touch with, gifts,
loans) isn't a file any more once the sync is encrypted and every PC is up to date:
memory/people.py keeps it in Jarvis's memory. load() and save() work the same for those names.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from memory import people

_lock = threading.RLock()


def folder() -> Path:
    try:
        from plugins import life_profile
        return life_profile.folder()
    except Exception:
        from memory.memory_manager import get_base_dir
        f = get_base_dir() / "memory" / "life"
        f.mkdir(parents=True, exist_ok=True)
        return f


def path(name: str) -> Path:
    return folder() / name


def load(name: str, default: dict) -> dict:
    """The file's content, or a fresh copy of `default` when it is missing or unreadable."""
    with _lock:
        p = path(name)
        if people.in_memory(name):
            people.move_in(name, p)
            return people.load(name, default)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in default.items():
                    data.setdefault(k, json.loads(json.dumps(v)))
                return data
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[life_store] {name} unreadable ({e}); starting fresh, old file kept as .bad")
            try:
                p.replace(p.with_suffix(p.suffix + ".bad"))
            except Exception:
                pass
        return json.loads(json.dumps(default))


def save(name: str, data: dict) -> None:
    with _lock:
        p = path(name)
        if people.in_memory(name):
            people.move_in(name, p)
            people.save(name, data)
            return
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


def lock() -> threading.RLock:
    return _lock


def show(player, title: str, text: str) -> None:
    if player is None:
        return
    try:
        player.show_content(title, text)
    except Exception:
        pass
