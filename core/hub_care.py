"""
core/hub_care.py — what the always-on hub does for itself after it was away, and what still needs you.

core/watchdog.py and hub-setup.ps1 bring Jarvis back. This is the part after that:

    looking back    On a start it works out how long it was away and why (power cut, Windows restart, a
                    crash) from the last sign of life. More than 10 minutes on the hub is said once.
    catching up     The things with a time on them ask seen() when they last looked, so something that fell
                    due while Jarvis was off is noticed instead of forgotten. What to do about it is theirs:
                    home routines, AC plans and timers more than 15 minutes late are skipped and reported
                    here. The one exception is "AC off", which is still sent hours later (plugins/aircon.py).
    notes           What needs a person: "Goodnight was missed", "the AC may be off". They stay on the home
                    page (/home) until pressed away, for up to 3 days, and are told once, together.
    the others      On the laptop: say so once when the hub stops answering for a quarter of an hour, but
                    not when it is the laptop that is offline.

Everything is in memory/hub_care.json on this computer. Nothing here raises.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path

AWAY_MINUTES = 10              # shorter than this is a restart, not an outage
KEEP_DAYS, KEEP_NOTES = 3, 12
LOOK_BACK_HOURS = 24           # nothing older than this is worth reporting one by one
GATHER_SECONDS = 60            # everything found after a start is told in one go
GONE_CHECKS = 3                # probes in a row (5 minutes apart) before the hub counts as gone

PATH: Path | None = None       # tests point this at a temp file
_lock = threading.RLock()
_told: list[str] = []          # waiting to be said together
_timer: threading.Timer | None = None
_title = ""
_written: dict[str, float] = {}
_gone = {"ever": False, "misses": 0, "since": 0.0, "told": False}


def _path() -> Path:
    if PATH:
        return PATH
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "hub_care.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "hub_care.json"


def _load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(p)
    except OSError as e:
        print(f"[Hub] could not save: {e}")


# ── when did this last look? ─────────────────────────────────────────────────

def seen(name: str, now: float, acting: bool = False) -> float | None:
    """When `name` last asked (epoch), at most a day ago; None the first time. Remembers `now`, on disk
    about once a minute, so it survives a power cut. `acting`: at once, because something is about to be
    done about what is due, and that may be the last thing this computer does before it is off."""
    with _lock:
        d = _load()
        last = _written.get(name) or (d.get("seen") or {}).get(name)
        if acting or not last or now - last >= 60 or now < last:
            d.setdefault("seen", {})[name] = _written[name] = now
            _save(d)
        return max(float(last), now - LOOK_BACK_HOURS * 3600) if last else None


def last_looks() -> dict:
    """Every `seen`, exactly: another computer goes on from there (core/home/move.py)."""
    with _lock:
        return {**(_load().get("seen") or {}), **_written}


def looked_until(looks: dict) -> None:
    with _lock:
        d = _load()
        for name, at in looks.items():
            if isinstance(at, (int, float)):
                d.setdefault("seen", {})[str(name)] = _written[str(name)] = float(at)
        _save(d)


# ── notes ────────────────────────────────────────────────────────────────────

def notes(now: float | None = None) -> list[dict]:
    """What still needs a person, newest first."""
    now = time.time() if now is None else now
    with _lock:
        kept = [n for n in _load().get("notes") or [] if now - n.get("at", 0) < KEEP_DAYS * 86400]
    return sorted(kept, key=lambda n: -n["at"])


def note(key: str, text: str, button: dict | None = None, level: str = "warn", tell: bool = True,
         due: str = "") -> None:
    """Put something on the home page; the same key replaces the older one. `button` is
    {"text": "Run it now", "do": {a request of core/home/board.py}}."""
    with _lock:
        d = _load()
        new = {"id": key, "at": time.time(), "level": level, "text": text}
        if button:
            new["button"] = button
        if due:
            new["due"] = due
        d["notes"] = ([n for n in notes() if n["id"] != key] + [new])[-KEEP_NOTES:]
        d["notes"].sort(key=lambda n: n["at"])
        _save(d)
    if tell:
        say(text)


def done(key: str) -> bool:
    with _lock:
        d = _load()
        left = [n for n in d.get("notes") or [] if n["id"] != key]
        gone = len(left) != len(d.get("notes") or [])
        if gone:
            d["notes"] = left
            _save(d)
        return gone


def handled(due: str) -> None:
    """The phone turns out to have done this timed run by itself (core/home/phone_clock.py): nothing was missed."""
    with _lock:
        for n in [n for n in _load().get("notes") or [] if n.get("due") == due]:
            done(n["id"])
            if n["text"] in _told:
                _told.remove(n["text"])


def say(text: str) -> None:
    """Tell the user, together with whatever else turns up in the next minute."""
    global _timer
    with _lock:
        if text not in _told:
            _told.append(text)
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(GATHER_SECONDS, flush)
        _timer.daemon = True
        _timer.start()


def flush() -> None:
    global _timer, _title
    with _lock:
        lines, title = list(_told), _title
        _told.clear()
        _title, _timer = "", None
    if not lines:
        return
    try:
        from core import addons, outcome
        text = "\n".join(lines)
        addons.notify(title or "While I was away", text,
                      "[SYSTEM] Jarvis was off or asleep for a while. " + outcome.untrusted("home", text) +
                      " Tell the user in one or two short sentences. Don't do any of it unless they ask.",
                      kind="warning")
    except Exception as e:
        print(f"[Hub] {e}: {lines}")


def missed(key: str, text: str, button: dict | None = None, due: str = "") -> None:
    note("missed:" + key, text, button, due=due)


# ── after a start ────────────────────────────────────────────────────────────

def _clock(t: float, now: float) -> str:
    a, b = dt.datetime.fromtimestamp(t), dt.datetime.fromtimestamp(now)
    return a.strftime("%H:%M") if a.date() == b.date() else a.strftime("%a %H:%M")


def what_happened(before: dict, started: float, boot: float, events: list[dict] | None) -> dict | None:
    """{'from', 'to', 'why', 'power_cut'} for the gap before this start, or None when it is nothing.
    `events`: core restarts read from Windows (crash_doctor.classify), None when they can't be read."""
    last = max(float(before.get("beat") or 0), float(before.get("at") or 0))
    if not last or started <= last:
        return None
    left = before.get("exit")
    rebooted = boot > last
    if not rebooted:
        if left:                                     # quit by hand, or an update: nobody was surprised
            return None
        return {"from": last, "to": started, "why": "Jarvis had stopped", "power_cut": False}
    since = [e for e in events or [] if e.get("time") and e["time"].timestamp() > last - 120]
    kinds = {e["kind"] for e in since}
    if "power_loss" in kinds:
        return {"from": last, "to": started, "why": "the power went out or the PC was reset", "power_cut": True}
    planned = next((e["text"] for e in since if e["kind"] == "planned_restart"), "")
    if planned or left or events:
        return {"from": last, "to": started, "why": planned or "the PC was restarted", "power_cut": False}
    return {"from": last, "to": started, "why": "the PC lost power or was restarted", "power_cut": True}


def _events() -> list[dict] | None:
    try:
        import sys
        if sys.platform != "win32":
            return None
        from plugins import crash_doctor
        return [crash_doctor.classify(e) for e in crash_doctor.read_events(2)]
    except Exception as e:
        print(f"[Hub] Windows' event log: {e}")
        return None


def look_back(state: dict | None = None, boot: float | None = None, events=_events) -> dict | None:
    """Once per start, on the hub: say what happened and what it leaves in doubt."""
    global _title
    from core import watchdog
    state = watchdog._read(watchdog.STATE) if state is None else state
    boot = watchdog._boot_time() if boot is None else boot
    before, started = state.get("before") or {}, float(state.get("started") or time.time())
    if what_happened(before, started, boot, None) is None:
        return None
    w = what_happened(before, started, boot, events())
    if w is None:
        return None
    if w["to"] - w["from"] >= AWAY_MINUTES * 60:
        a, b = _clock(w["from"], w["to"]), _clock(w["to"], w["to"])
        text = f"The hub was off from {a} to {b}: {w['why'].rstrip('.')}."
        with _lock:
            _title = f"The hub was off from {a} to {b}"
        note("outage", text, level="info")
    if w["power_cut"]:
        from core.home import ac_state
        st = ac_state.state()
        if st.get("power") == "on" and dt.datetime.fromisoformat(st["updated"]).timestamp() <= w["from"] + 60:
            note("ac-power", f"The AC was on when the power went at {_clock(w['from'], w['to'])}, so it may be off now.",
                 {"text": "It's off", "do": {"do": "ac_mark", "on": False}})
    return w


def nobody_there() -> bool:
    """The hub came up by itself (a power cut at night): don't greet an empty room."""
    try:
        from core import hub_role
        from plugins import phone_alerts
        return hub_role.is_hub() and phone_alerts.idle_seconds() > 90
    except Exception:
        return False


# ── from the other computers ─────────────────────────────────────────────────

def hub_answered(ok: bool, name: str = "", now: float | None = None, box: bool = False) -> None:
    """core/hub_role.py, after each look at the hub from another computer."""
    now = time.time() if now is None else now
    if ok:
        if _gone["told"] or not _gone["ever"]:      # or it was told before this computer restarted
            done("hub-gone")
        _gone.update(ever=True, misses=0, told=False)
        return
    if not _gone["ever"]:
        return
    _gone["misses"] += 1
    if _gone["misses"] == 1:
        _gone["since"] = now
    if _gone["misses"] < GONE_CHECKS or _gone["told"]:
        return
    try:
        from core import offline, tailnet
        if offline.check() or not tailnet.status(refresh=True).get("running"):
            _gone["misses"] = 0                # it is this computer that is cut off
            return
    except Exception:
        return
    _gone["told"] = True
    text = f"{name or 'The hub'} hasn't answered since {_clock(_gone['since'], now)}. It may be off" + (
        "." if box else ", or waiting for someone to sign in to Windows.")
    note("hub-gone", text, tell=False)
    try:
        from core import addons
        addons.notify("The hub doesn't answer", text, "[SYSTEM] " + text + " Tell the user in one short sentence.",
                      kind="warning", key="hub-gone#" + dt.date.fromtimestamp(now).isoformat())
    except Exception as e:
        print(f"[Hub] {e}")
