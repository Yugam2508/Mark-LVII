"""
core/phone_brain.py — what this PC and a phone that can answer by itself tell each other.

The phone app talks to Gemini on its own while no PC is reachable (android/, Solo.kt). Each time its link
comes up, and whenever it learns something while linked, it sends:

    {"type": "phone_memory", "changes": [{"id", "op": "set"|"del"|"del_was", "cat", "key", "value", "updated", "at", "old", "lines"}], "last": id,
     "turns": [{"who": "user"|"jarvis", "text", "ago": seconds since it was said, optional}]}

and exchange() answers with this PC's memory now ("memory"), how far it has heard the phone ("ack", "turns"),
the voice in use, and the IR remote codes, so the phone knows the same things and can run the same remotes.
A change carries the time it was made, so one from days ago doesn't undo what this PC heard since (memory/facts.py).
"old" is a value the user threw out on the phone's memory page: with "set" the one that was wrong, with "del" the
one that was there, with "del_was" one from the history. "lines" also takes the conversation lines about it.
API keys are never part of the answer. A change may arrive twice (the answer was lost); applying it again
changes nothing.

The shopping lists travel the same way ("list_changes", "list_last" there, "lists", "list_ack" back;
plugins/shopping_list.py keeps them), and "city" tells the phone where the weather is for.

"timed" is the timetable of the home routines, and "ran" what the phone ran by itself while no computer was on
(core/home/phone_clock.py).

Notes said on the phone come as "notes" ([{"id", "at": ms, "text"}]) and are saved word for word in the background,
because Notion or Google Docs can take a while. "notes_saved" names the ones that are written down ("id-at"), in this
answer or in the next news(); the phone keeps sending a note until it is named.

The people in the user's life go like the lists: "people_changes" and "people_last" there, "people" and "people_ack" back
(memory/people.py). The phone keeps its changes until a computer that knows about this has them.

"noticed" goes both ways: which regular requests were already offered or turned down as a routine, as hashes
(core/patterns.py). What was asked and when stays on the device where it was asked.

"reminders" are the coming one-off reminders of this PC ("pc"): the phone shows them too, in case you are out or the PC is off.
"trips" are the coming trips with their bookings, so the plan can be read on the phone without internet (Trips.kt).
While a phone is linked, dashboard/server.py asks news() every minute and passes on what has changed, so the phone
is up to date when this PC is switched off.

"study" carries the marks of quizzes the phone held ({"from", "marks", "last"} there, the study coach's topics and
coming revision sessions back, with "study_ack"; plugins/_study_phone.py) and of practice papers sat there ("papers",
answered with "paper_ack").

The turns go into the conversation log, are left as a hand-off (core/handoff.py), and recent ones go into the
conversation that is running here, so it simply carries on.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

from memory import browse, memory_manager as mm

SHARED = ("core_self", "core_user", "identity", "preferences", "projects", "relationships", "wishes", "notes")
MAX_CHANGES = 500
_last_lines: list = []
NOTES_FILE, NOTES_KEPT = "phone_notes.json", 1000      # which notes from phones are saved already
_notes_lock, _saving = threading.Lock(), set()


def _at(change: dict) -> float:
    """When the phone made a change (epoch seconds); 0 from an app that doesn't tell."""
    at = change.get("at")
    return float(at) if isinstance(at, (int, float)) else 0.0


def _apply(changes) -> int:
    done = 0
    for c in (changes if isinstance(changes, list) else [])[:MAX_CHANGES]:
        if not isinstance(c, dict):
            continue
        cat, key = str(c.get("cat") or ""), str(c.get("key") or "")[:80].strip()
        if cat not in SHARED or not key:
            continue
        done += browse.from_phone({**c, "cat": cat, "key": key}, _at(c))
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


def _people(data: dict) -> dict:
    """As _lists(). A hub that only looks after the home knows nobody, so it says nothing about people."""
    try:
        from core import hub_role
        from memory import people
        if hub_role.is_box():
            return {}
        people.from_phone(data.get("people_changes"))
        out = {"people": people.for_phone()}
        if isinstance(data.get("people_last"), int):
            out["people_ack"] = data["people_last"]
        return out
    except Exception as e:
        print(f"[Phone] people not shared: {type(e).__name__}: {e}")
        return {}


def _study(data: dict) -> dict:
    try:
        from core import hub_role
        if hub_role.is_box():                          # it has no study coach, so marks must wait for a PC that has
            return {}
        from plugins import _study_phone
        return _study_phone.exchange(data.get("study"))
    except Exception as e:
        print(f"[Phone] study topics not shared: {type(e).__name__}: {e}")
        return {}


def _saved_notes() -> list:
    from plugins import _life_store as store
    return store.load(NOTES_FILE, {"saved": []})["saved"]


def _save_notes(batch: list) -> None:
    """Write notes where plugins/notes.py keeps them. They are the user's words, only ever stored. A note that can't
    be saved isn't marked, so the phone sends it again."""
    with _notes_lock:                      # one at a time, in the order they were said
        for key, at, text in batch:
            try:
                from plugins import _life_store as store, notes
                if key not in _saved_notes():
                    said = time.strftime("%a %d %b %Y, %H:%M", time.localtime(at / 1000))
                    notes._ADD[notes._backend()](f"## {said} — on the phone\n{text}")
                    with store.lock():
                        store.save(NOTES_FILE, {"saved": (_saved_notes() + [key])[-NOTES_KEPT:]})
            except Exception as e:
                print(f"[Phone] note not saved: {type(e).__name__}: {e}")
            finally:
                _saving.discard(key)


def _notes(data: dict, wait: float = 0.5) -> dict:
    """Start saving the notes that are new, and name those that are saved. A quick save is in this answer already."""
    try:
        sent = data.get("notes")
        batch = [(f"{n['id']}-{n['at']}", n["at"], n["text"]) for n in (sent if isinstance(sent, list) else [])[:MAX_CHANGES]
                 if isinstance(n, dict) and type(n.get("id")) is int and type(n.get("at")) is int
                 and isinstance(n.get("text"), str) and n["text"].strip()]
        saved = _saved_notes()
        fresh = [n for n in batch if n[0] not in saved and n[0] not in _saving]
        if fresh:
            _saving.update(n[0] for n in fresh)
            t = threading.Thread(target=_save_notes, args=(fresh,), name="phone-notes", daemon=True)
            t.start()
            t.join(wait)
            saved = _saved_notes()
        mine = {n[0] for n in batch}
        return {"notes_saved": [k for k in saved if k in mine] if mine else saved[-300:]}
    except Exception as e:
        print(f"[Phone] notes not taken in: {type(e).__name__}: {e}")
        return {}


def _reminders(now: float | None = None) -> list[dict]:
    """This computer's, and on the hub also the ones set on your other computers."""
    now = time.time() if now is None else now
    out = own_reminders(now)
    try:
        from core import hub_role
        if hub_role.is_hub():
            for items in hub_role.reminders().values():
                out += [r for r in items if now < r["at"] < now + 60 * 86400 and r not in out]
    except Exception as e:
        print(f"[Phone] the other PCs' reminders: {type(e).__name__}: {e}")
    return sorted(out, key=lambda r: (r["at"], r["what"]))[:50]


def own_reminders(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    try:
        from core.routines import desktop
        eng = desktop.engine()
        out = [{"what": r["text"][:300], "at": int(r["next_ts"])} for r in (eng.list() if eng else [])
               if r.get("source") == "reminder" and r.get("enabled") and now < r.get("next_ts", 0) < now + 60 * 86400]
        return sorted(out, key=lambda r: (r["at"], r["what"]))[:50]
    except Exception as e:
        print(f"[Phone] reminders not shared: {type(e).__name__}: {e}")
        return []


def _timed() -> dict:
    """{"timed": …}, or nothing when another computer runs the routines."""
    try:
        from core.home import phone_clock
        t = phone_clock.timetable()
        return {} if t is None else {"timed": t}
    except Exception as e:
        print(f"[Phone] routines not shared: {type(e).__name__}: {e}")
        return {}


def _trips() -> dict:
    """{"trips": …}, or nothing when this PC has no trips file: the phone then keeps the copy it has."""
    try:
        from plugins import trips
        t = trips.for_phone()
        return {} if t is None else {"trips": t}
    except Exception as e:
        print(f"[Phone] trips not shared: {type(e).__name__}: {e}")
        return {}


def _hub() -> dict:
    """{"talks": False} from a hub that only looks after the home: the phone then answers by itself.
    {"hub_moved": …} once the home has moved to another computer (core/home/move.py)."""
    try:
        from core import hub_role
        from core.home import move
        where = move.new_address()
        return {**({"talks": False, "files": True} if hub_role.is_box() else {}), **({"hub_moved": where} if where else {})}
    except Exception as e:
        print(f"[Phone] hub: {type(e).__name__}: {e}")
        return {}


def _ran(runs) -> None:
    try:
        from core.home import phone_clock
        phone_clock.heard(runs)
    except Exception as e:
        print(f"[Phone] what the phone ran is not recorded: {type(e).__name__}: {e}")


def _noticed() -> dict:
    try:
        from core import patterns
        return patterns.shared()
    except Exception as e:
        print(f"[Phone] what was offered is not shared: {type(e).__name__}: {e}")
        return {}


def _pc() -> str:
    from core import handoff
    return handoff.device_name()


def _city() -> str:
    try:
        from core import weather
        return weather.home_city()
    except Exception:
        return ""


def exchange(data: dict) -> dict:
    """Take in what the phone learned and answer with what this PC knows."""
    _apply(data.get("changes"))
    people = _people(data)                 # before the memory is read: a "forget" changes that too
    _ran(data.get("ran"))
    try:
        from core import patterns
        patterns.share(data.get("noticed"))
    except Exception as e:
        print(f"[Phone] what the phone offered is not kept: {type(e).__name__}: {e}")
    turns = _turns(data.get("turns"))
    try:
        ack = int(data.get("last") or 0)
    except (TypeError, ValueError):
        ack = 0
    return {**_known(), "ack": ack, "turns": turns, **people, **_lists(data), **_notes(data), **_study(data)}


def _known() -> dict:
    try:
        from memory.config_manager import get_voice
        voice = get_voice()
    except Exception:
        voice = ""
    memory = mm.load_memory()
    return {"type": "phone_memory", "voice": voice, "ir": _ir(), "city": _city(), "reminders": _reminders(), "pc": _pc(), "noticed": _noticed(), **_timed(), **_trips(), **_hub(),
            "memory": {c: memory.get(c) or {} for c in SHARED}}


def news(seen: str = "") -> tuple[str, dict | None]:
    """(mark, message): the message for a linked phone when anything differs from what `seen` stood for, else None."""
    now = {**_known(), "ack": 0, "turns": 0, **_people({}), **_lists({}), **_notes({}), **_study({})}
    mark = hashlib.sha256(json.dumps(now, sort_keys=True, default=str).encode()).hexdigest()
    return mark, (now if mark != seen else None)
