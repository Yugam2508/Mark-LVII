"""
plugins/_phone_places.py — places and reminders at a place, for phone_control.

    "Remind me to buy milk when I leave work"     set on the phone, once; it watches the place itself
    "This is home" / "remember where I parked"    the phone keeps the spot
    "Move my saved places to my phone"            places_to_phone, after a yes

Places belong to the phone (android/, Places.kt): this PC passes on names and never keeps a position. Older
versions did, in two synced spots: memory/places.json here, and facts such as "car was left at <map link>" in
the memory, written by the phone. places_to_phone hands those to the phone and, once the phone has said which
ones it holds, removes them here. That is offered once, the first time a place comes up.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from core import confirm, outcome
from memory import browse, facts, memory_manager as mm

PATH = Path(__file__).resolve().parent.parent / "memory" / "places.json"
_OLD = re.compile(r"(.{1,60}) was left at https://maps\.google\.com/\?q=(-?[\d.]+),(-?[\d.]+)\s*")
_UPDATE = "the Jarvis app on the phone needs its update for this (PROTOCOLS, System update)"


class _TooOld(Exception):
    pass


def _phone(action: str, args: dict | None = None) -> dict:
    from plugins import phone_control as pc
    d = pc._dashboard()
    info = d.phone_info() if d is not None and hasattr(d, "phone_info") else None
    if info is None:
        raise RuntimeError("no phone is linked to this PC. The Jarvis app does this by itself: say it to the phone")
    if action not in (info.get("abilities") or ()):
        raise _TooOld(_UPDATE)
    return pc.phone(action, args or {})


# ── places older versions kept in the sync ───────────────────────────────────
def _file() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _position(p) -> tuple[float, float] | None:
    try:
        return float(p["lat"]), float(p["lon"])
    except (KeyError, TypeError, ValueError):
        return None


def old_places() -> list[dict]:
    """[{"name", "lat", "lon", "at" (ms), "file": key} or {..., "fact": (category, key)}]"""
    out = [{"name": name, "lat": pos[0], "lon": pos[1], "at": int(float(p.get("at") or 0) * 1000), "file": name}
           for name, p in _file().items() if (pos := _position(p))]
    for cat, entries in mm.load_memory().items():
        for key, entry in (entries.items() if isinstance(entries, dict) else ()):
            if m := _OLD.fullmatch(facts.value_of(entry) or ""):
                pos = _position({"lat": m[2], "lon": m[3]})
                if pos:
                    day, at = facts.stamp(entry)
                    if not at and day:
                        at = dt.datetime.fromisoformat(day).timestamp()
                    out.append({"name": m[1], "lat": pos[0], "lon": pos[1], "at": int(at * 1000), "fact": (cat, key)})
    return out


def _names(places: list[dict]) -> str:
    return ", ".join(dict.fromkeys(p["name"] for p in places))


def move() -> str:
    places = old_places()
    r = _phone("place_import", {"places": [{k: p[k] for k in ("name", "lat", "lon", "at")} for p in places]})
    if not r.get("ok"):
        return outcome.failed("places_to_phone", r.get("text") or "no answer", note="nothing was removed here")
    held = set((r.get("data") or {}).get("saved") or [])
    gone = [p for p in places if p["name"] in held]             # only what the phone says it has
    files = {p["file"] for p in gone if "file" in p}
    if files:
        # Emptied, not deleted: the sync takes a missing file for a loss and would bring it back.
        left = {k: v for k, v in _file().items() if k not in files}
        tmp = PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(left, indent=1), encoding="utf-8")
        tmp.replace(PATH)
    for p in gone:
        if "fact" in p:
            browse.forget(*p["fact"], conversations=True)
    kept = [p for p in places if p["name"] not in held]
    return outcome.done("places_to_phone", moved=_names(gone) or "none", **({"still_here": _names(kept)} if kept else {}),
                        note="the PC and the sync no longer hold them; older copies stay in the sync's history until "
                             "it is cleaned with scrub-history")


def _offer() -> dict:
    """The offer to move them, as a note for the answer being given. Made once."""
    from memory.config_manager import get_plugin_setting, save_plugin_config
    try:
        places = old_places()
        if not places or get_plugin_setting("phone_places", "offered", False):
            return {}
        save_plugin_config("phone_places", {"offered": True})
        return {"offer": f"places saved earlier are in the synced memory ({_names(places)}). Offer in one sentence to move "
                         "them onto the phone only; if the user agrees, call places_to_phone"}
    except Exception as e:
        print(f"[Phone] moving older places not offered: {type(e).__name__}")
        return {}


# ── what the tool does ────────────────────────────────────────────────────────
def place(action: str, name: str) -> str:
    """'Remember where I parked' (the phone's spot now) and 'where did I park?'."""
    label = f"phone_{action}"
    try:
        if action == "remember_place":
            r = _phone("place_save", {"name": name})
        else:
            r = _phone("place_find", {"name": name})
            if not r.get("ok"):
                low = name.lower()
                old = next((p for p in old_places() if p["name"].lower() == low), None)
                if old:                                         # saved by an older version, and not moved yet
                    _phone("place_import", {"places": [{k: old[k] for k in ("name", "lat", "lon", "at")}]})
                    r = _phone("place_find", {"name": name})
    except _TooOld as e:
        return outcome.failed(label, str(e))
    return outcome.done(label, place=name, result=r.get("text", ""), **_offer()) if r.get("ok") else \
        outcome.failed(label, r.get("text") or "no answer")


def _remind(when: str, what: str, each: bool) -> str:
    if not what:
        return outcome.ask("remind_at_place", "What should the reminder say?")
    if not when:
        return outcome.ask("remind_at_place", "Arriving at or leaving which place?")
    try:
        r = _phone("place_remind", {"when": when, "what": what, "each": each})
    except RuntimeError as e:
        if "in time" not in str(e):
            raise
        return outcome.failed("remind_at_place", "the phone didn't answer in time, so it may or may not be set",
                              note="asking again is safe: the phone keeps one of each")
    if not r.get("ok"):
        return outcome.failed("remind_at_place", r.get("text") or "no answer")
    data = r.get("data") or {}
    if data.get("id") and not data.get("again"):
        from core.undo import push_undo

        def undo() -> str:
            gone = _phone("place_unremind", {"id": data["id"]})
            return "The reminder is off the phone again." if gone.get("ok") else "It was no longer on the phone."
        push_undo("the reminder on the phone", undo)
    return outcome.done("remind_at_place", on="the phone only", result=r.get("text", ""),
                        note="tell the user what, when and that the phone will remind them, with anything they still "
                             "have to do. Don't set another reminder for it", **_offer())


def run(action: str, parameters: dict) -> str:
    message = str(parameters.get("message") or "").strip()
    try:
        if action == "remind_at_place":
            return _remind(str(parameters.get("trigger_when") or "").strip(), message, bool(parameters.get("each_time")))
        if action == "places_to_phone":
            places = old_places()
            if not places:
                return outcome.done(action, note="no places are in the synced memory; the phone keeps its own")
            return confirm.request("places_to_phone", "Move saved places to your phone only",
                                   f"{_names(places)}\n\nThey go to the phone and are removed from Jarvis's memory "
                                   "and the sync on your PCs.", move)
        if action == "place_reminder_remove":
            if not message:
                return outcome.ask(action, "Which reminder?")
            r = _phone("place_unremind", {"what": message})
        else:
            r = _phone("place_reminders")
        return outcome.done(action, result=r.get("text", "")) if r.get("ok") else \
            outcome.failed(action, r.get("text") or "no answer")
    except _TooOld as e:
        return outcome.failed(action, str(e))
