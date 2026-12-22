"""
core/phone_brain.py — what this PC and a phone that can answer by itself tell each other.

The phone app talks to Gemini on its own while no PC is reachable (android/, Solo.kt). Each time its link
comes up, and whenever it learns something while linked, it sends:

    {"type": "phone_memory", "changes": [{"id", "op": "set"|"del", "cat", "key", "value", "updated", "at"}], "last": id,
     "turns": [{"who": "user"|"jarvis", "text", "ago": seconds since it was said, optional}]}

and exchange() answers with this PC's memory now ("memory"), how far it has heard the phone ("ack", "turns"),
the voice in use, and the IR remote codes, so the phone knows the same things and can run the same remotes.
A change carries the time it was made, so one from days ago doesn't undo what this PC heard since (memory/facts.py).
API keys are never part of the answer. A change may arrive twice (the answer was lost); applying it again
changes nothing.

The shopping lists travel the same way ("list_changes", "list_last" there, "lists", "list_ack" back;
plugins/shopping_list.py keeps them), and "city" tells the phone where the weather is for.

The turns go into the conversation log, are left as a hand-off (core/handoff.py), and recent ones go into the
conversation that is running here, so it simply carries on.
"""
from __future__ import annotations

import time

from memory import memory_manager as mm

SHARED = ("core_self", "core_user", "identity", "preferences", "projects", "relationships", "wishes", "notes")
MAX_CHANGES = 500
_last_lines: list = []


def _apply(changes) -> int:
    done = 0
    for c in (changes if isinstance(changes, list) else [])[:MAX_CHANGES]:
        if not isinstance(c, dict):
            continue
        cat, key = str(c.get("cat") or ""), str(c.get("key") or "")[:80].strip()
        if cat not in SHARED or not key:
            continue
        if c.get("op") == "del":
            mm.forget(key, cat)
            done += 1
        elif str(c.get("value") or "").strip():
            mm.update_memory({cat: {key: {"value": str(c["value"]), "source": "phone",
                                          "updated": c.get("updated"), "at": c.get("at")}}})
            done += 1
    return done


def _turns(turns) -> int:
    kept = [(("user" if t.get("who") == "user" else "jarvis"), " ".join(str(t.get("text") or "")[:500].split()))
            for t in (turns if isinstance(turns, list) else [])[:40] if isinstance(t, dict)]
    lines = [(w, t) for w, t in kept if t]
    global _last_lines
    again, _last_lines = lines == _last_lines, lines or _last_lines
    if lines and not again:                # the same batch twice: only our answer got lost
        try:
            from core import handoff, transcript
            for who, text in lines:
                transcript.append("You (on the phone)" if who == "user" else "Jarvis (on the phone)", text)
            said = [f"{'User' if w == 'user' else 'Jarvis'}: {t}" for w, t in lines]
            ago = _ago(turns)
            handoff.publish(said, name="phone", at=time.time() - ago)
            if ago < handoff.FRESH_SECONDS:
                from core import addons
                a = addons.assistant()
                if a is not None and hasattr(a, "heard_on_phone"):
                    a.heard_on_phone(said)
        except Exception as e:
            print(f"[Phone] conversation from the phone not logged: {e}")
    return len(turns) if isinstance(turns, list) else 0


def _ago(turns: list) -> float:
    """Seconds since the newest line was said; an app that doesn't tell counts as just now."""
    try:
        return max(0.0, float(turns[-1].get("ago") or 0))
    except (TypeError, ValueError, AttributeError, IndexError):
        return 0.0


def _ir() -> dict:
    out = {}
    try:
        from memory.config_manager import get_plugin_setting
        ac = get_plugin_setting("aircon", "codes", {}) or {}
        if isinstance(ac, dict) and ac:
            out["ac"] = {str(k): str(v) for k, v in ac.items()}
        for dev, buttons in (get_plugin_setting("ir_remote", "devices", {}) or {}).items():
            if isinstance(buttons, dict):
                out[str(dev)] = {str(k): str(v) for k, v in buttons.items()}
    except Exception as e:
        print(f"[Phone] IR codes not shared: {e}")
    return out


def _lists(data: dict) -> dict:
    """Take in the shopping changes and answer with what is still to buy. Nothing at all when the lists can't be
    read or saved: the phone then keeps its changes for the next time."""
    try:
        from plugins import shopping_list
        shopping_list.from_phone(data.get("list_changes"))
        out = {"lists": shopping_list.still_to_buy()}
        if isinstance(data.get("list_last"), int):
            out["list_ack"] = data["list_last"]
        return out
    except Exception as e:
        print(f"[Phone] shopping lists not shared: {type(e).__name__}: {e}")
        return {}


def _city() -> str:
    try:
        from core import weather
        return weather.home_city()
    except Exception:
        return ""


def exchange(data: dict) -> dict:
    """Take in what the phone learned and answer with what this PC knows."""
    _apply(data.get("changes"))
    turns = _turns(data.get("turns"))
    memory = mm.load_memory()
    try:
        ack = int(data.get("last") or 0)
    except (TypeError, ValueError):
        ack = 0
    try:
        from memory.config_manager import get_voice
        voice = get_voice()
    except Exception:
        voice = ""
    return {"type": "phone_memory", "ack": ack, "turns": turns, "voice": voice, "ir": _ir(),
            "memory": {c: memory.get(c) or {} for c in SHARED}, "city": _city(), **_lists(data)}
