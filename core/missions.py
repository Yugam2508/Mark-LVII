"""
core/missions.py — the short "active missions" lines the phone HUD shows (SYSTEMS screen).

Sent inside every pc_status message (main.py) so the phone stays current without asking:
a focus session running, the next trip, the best practice streak, messages waiting to send.
Cached for 30 seconds because some of it is read from files in the knowledge folder.
"""
from __future__ import annotations

import datetime as dt
import time

_cache: tuple[float, list[str]] = (0.0, [])


def _focus() -> list[str]:
    from plugins import focus_guard
    s = dict(focus_guard._session)
    if not s:
        return []
    left = max(0, int((s["ends"] - time.time()) / 60))
    return [f"Focus · {s.get('task') or 'session'} · {left} min left"]


def _trip() -> list[str]:
    from plugins import _life_store as store, trips
    data = store.load(trips.FILE, trips.EMPTY)
    today = dt.date.today()
    soon = []
    for t in data["trips"]:
        s = trips._date(t.get("start"))
        if s and 0 <= (s - today).days <= 30:
            soon.append((s, t))
    if not soon:
        return []
    return [trips._countdown(min(soon, key=lambda x: x[0])[1], today)]


def _deadline() -> list[str]:
    from plugins import deadline_radar
    return deadline_radar.mission_line()


def _streak() -> list[str]:
    from plugins import _life_store as store, practice_log as pl
    data = store.load(pl.FILE, pl.EMPTY)
    best = max(((pl.streak(pl._days(data, a)), a) for a in pl._known(data)), default=(0, ""))
    return [f"{best[1]} streak · {best[0]} days"] if best[0] >= 2 else []


def _queued() -> list[str]:
    from plugins import send_later
    n = len(send_later._load())
    return [f"{n} message{'s' if n != 1 else ''} scheduled"] if n else []


def _missions() -> list[str]:
    from plugins import mission_control
    return mission_control.mission_line()


def _errands() -> list[str]:
    from plugins import errands
    return errands.mission_line()


def _recording() -> list[str]:
    from core import room_recorder
    r = room_recorder.current()
    return [f"Recording notes · {int(r.seconds() // 60)} min"] if r is not None and r.open else []


def lines() -> list[str]:
    global _cache
    if time.time() - _cache[0] < 30:
        return list(_cache[1])
    out: list[str] = []
    for fn in (_recording, _focus, _deadline, _missions, _trip, _errands, _streak, _queued):
        try:
            out += fn()
        except Exception as e:
            print(f"[missions] {fn.__name__}: {e}")
    _cache = (time.time(), out[:4])
    return out[:4]
