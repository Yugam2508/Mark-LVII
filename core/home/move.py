"""
core/home/move.py — the home moves from one hub to another (the desktop to the Raspberry Pi, and back).

    take()         on the NEW hub: ask the present one for the home, then be the hub. (ok, what to tell the user)
    give(request)  on the present hub: stop, and hand everything over

One computer runs the home at a time. The old hub stops first: it writes the home into a parcel, clears its own
timers, plans and routines, names the new hub, and only then answers. An answer that gets lost costs nothing, the
same computer can ask again and gets the same parcel. The last look at the clock is in the parcel too, so whatever
falls due during the move is run by the new hub, once.

The parcel holds the routines, AC plans, AC timers, the AC's record, reminders and the phones that are linked, so
no phone has to be paired again: the old hub tells them the new address (`new_address`). Codes and settings are not
in it, device sync brings those. It travels sealed (core/home/link.py).

A hub that is off can't hand over. `take(anyway=True)` starts without it: once it is back it sees that another
computer was made the hub after it, stops, and sends what it still had (core/hub_role.py).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from core import hub_care, hub_role

PATH: Path | None = None                # tests point this at a temp file
PARCEL_DAYS = 30


def _path() -> Path:
    if PATH:
        return PATH
    from memory.memory_manager import get_base_dir
    return get_base_dir() / "config" / "moved_home.json"          # config/: it holds the phones' keys


def _parcel() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and time.time() - d.get("at", 0) < PARCEL_DAYS * 86400 else {}
    except (OSError, ValueError):
        return {}


def _dashboard():
    from core import addons
    return getattr(addons.assistant(), "_dashboard", None)


def _devices() -> dict:
    from dashboard.server import DashboardServer
    try:
        d = json.loads(DashboardServer._devices_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


# ── the present hub ──────────────────────────────────────────────────────────

def waits_for(machine: str) -> bool:
    """This computer gave its home to `machine`, which may ask for the parcel again."""
    return bool(machine) and _parcel().get("to") == machine and hub_role.other().get("machine") == machine


def _new_hub(d: dict) -> dict:
    r = d.get("record")
    r = {k: str(r.get(k) or "")[:200] for k in ("machine", "name", "ip", "lan", "url")} if isinstance(r, dict) else {}
    if not r.get("machine") or r["machine"] != d.get("from") or r["machine"] == hub_role.machine():
        return {}
    return {**r, "since": time.time(), "box": bool(d["record"].get("box"))}


def give(d: dict) -> dict:
    from core.home import ac_state, phone_clock, service, store
    from plugins import ac_comfort, aircon
    if waits_for(str(d.get("from") or "")):
        return {"home": _parcel()["home"], "since": hub_role.other().get("since")}
    new = _new_hub(d)
    if not new:
        return {"refused": "that isn't a computer the home can move to"}
    with service.tick_lock, aircon._lock, ac_comfort._lock, store._lock:         # nothing runs while it is packed
        home = {"routines": {k: r for k, r in store.load().items() if not (r.get("from_hub") or r.get("this_pc"))},
                "comfort": ac_comfort.load(), "timers": aircon._load(), "ac": ac_state.load(),
                "phone_ran": phone_clock._load(), "seen": hub_care.last_looks(), "devices": _devices(),
                "reminders": hub_role.reminders()}
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"to": new["machine"], "at": time.time(), "home": home}, f)
        tmp.replace(p)
        hub_role.step_down(new)
        aircon._save([])
        ac_comfort.save({**home["comfort"], "plans": [], "hold": None})
        routines = store.load()
        for r in routines.values():
            if not r.get("this_pc"):                   # about this computer's own apps and screen: it stays
                r["from_hub"] = True                   # still runs by name when the new hub is away
        store.save(routines)
    _tell_phones()
    return {"home": home, "since": new["since"]}


def new_address() -> dict | None:
    """For a phone that was linked here when the home moved: where it lives now."""
    p, hub = _parcel(), hub_role.other()
    if not p or hub.get("machine") != p.get("to") or not hub.get("url"):
        return None
    return {"url": hub["url"], "name": hub.get("name") or "the hub", "at": int(p["at"])}


def _tell_phones() -> None:
    d = _dashboard()
    where = new_address()
    if d is None or where is None or getattr(d, "_loop", None) is None:
        return
    import asyncio
    # A little later: the new hub first has to unpack, or it would turn the phone away.
    d._loop.call_soon_threadsafe(lambda: d._loop.call_later(
        8, lambda: asyncio.ensure_future(d.broadcast({"type": "hub_moved", **where}))))


# ── the new hub ──────────────────────────────────────────────────────────────

def _unpack(home: dict) -> None:
    from core.home import ac_state, phone_clock, service, store
    from plugins import ac_comfort, aircon
    with service.tick_lock, aircon._lock, ac_comfort._lock, store._lock:
        # What is here "from the hub" is only a copy. The hub's own list says which of those still exist.
        mine = {k: r for k, r in store.load().items() if not r.get("from_hub")}
        routines = {**mine, **(home.get("routines") or {})}
        store.save({k: {x: v for x, v in r.items() if x != "from_hub"} for k, r in routines.items()})
        old, new = ac_comfort.load(), home.get("comfort") or {}
        ids = {p.get("id") for p in new.get("plans") or []}
        ac_comfort.save({**old, **new, "plans": [p for p in old["plans"] if p.get("id") not in ids] + (new.get("plans") or [])})
        ids = {i.get("id") for i in home.get("timers") or []}
        aircon._save([i for i in aircon._load() if i.get("id") not in ids] + (home.get("timers") or []))
        if home.get("ac"):
            ac_state._save(home["ac"])
        for due, r in (home.get("phone_ran") or {}).items():
            phone_clock.mark(due, bool(r.get("finished")))
        hub_care.looked_until(home.get("seen") or {})
        service.start_again()                          # look back over the minutes of the move
    for pc, items in (home.get("reminders") or {}).items():
        hub_role.keep_reminders(pc, items)
    devices = home.get("devices") or {}
    if devices:
        from dashboard.server import DashboardServer
        d = _dashboard()
        if d is not None:
            d._device_sessions = {**devices, **d._device_sessions}
            d._save_devices()
        else:
            p = DashboardServer._devices_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({**devices, **_devices()}, f)


def _keep_copies() -> None:
    """No parcel: the copies here are all there is, so they become this computer's own."""
    from core.home import store
    with store._lock:
        store.save({k: {x: v for x, v in r.items() if x != "from_hub"} for k, r in store.load().items()})


def take(anyway: bool = False, tries: int = 3, pause: float = 2.0) -> tuple[bool, str]:
    from core.home import link
    old = hub_role.other()
    if not old:
        hub_role.set_hub(True)
        return True, "This is the hub now. There was no other one to take the home over from."
    name = old.get("name") or "the old hub"
    got, why, unsure = None, "", False
    for n in range(tries):
        try:
            got = link.ask("hand_home", timeout=20, record=hub_role.describe())
            break
        except link.Unsure as e:                       # it may have handed over: asking again gives the same parcel
            why, unsure = str(e), True
            time.sleep(pause)
        except link.Unavailable as e:
            why = str(e)
            break
    if got is None and not anyway:
        if "doesn't know that request" in why:
            why = f"Jarvis on it is older than here. Update {name} first"
        if unsure:
            return False, (f"{why}. {name} may have stopped running the home already, with everything packed for this "
                           "computer. Nothing is lost: do this again when it answers.")
        return False, f"{name} didn't hand the home over: {why}. Nothing was changed. Is it on, with Jarvis running?"
    if got is not None:
        _unpack(got.get("home") or {})
    else:
        _keep_copies()
    hub_role.set_hub(True)
    if got is None:
        return True, (f"This is the hub now. {name} didn't answer, so its routines come over when it is next on; "
                      "it then stops running them itself.")
    home = got.get("home") or {}
    n, t = len(home.get("routines") or {}), len(home.get("timers") or []) + len((home.get("comfort") or {}).get("plans") or [])
    return True, (f"This is the hub now. {name} handed over {n} routine{'s' * (n != 1)}, {t} AC timer{'s' * (t != 1)} and "
                  f"plans, and {len(home.get('devices') or {})} linked phone{'s' * (len(home.get('devices') or {}) != 1)}.")
