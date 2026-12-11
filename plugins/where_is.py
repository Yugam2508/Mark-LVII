"""
plugins/where_is.py — remember where you put things.

    "I put my passport in the top desk drawer"     action=put thing=passport place="top desk drawer"
    "The spare keys are with Mum"                  action=put thing="spare keys" place="with Mum"
    "Where's my passport?"                         action=find thing=passport
    "What's in the top drawer?"                    action=find place="top drawer"
    "Show everything"                              action=list
    "Forget the passport"                          action=forget thing=passport

Each thing keeps its latest place and the two before it ("it was in the top
drawer; before that, the travel bag"), so if it isn't where you said, the
previous spot is the next place to look. Matching is forgiving: "my keys"
finds "spare keys" and "house keys" and asks which.

Kept in "JARVIS Life/Where Things Are.json" beside the life profile, so the
phone and both PCs answer the same.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store

FILE = "Where Things Are.json"
EMPTY = {"things": {}}
_STOP = {"my", "the", "a", "an", "our", "his", "her", "their", "some"}


def _key(text: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9']+", str(text or "").lower()) if w not in _STOP]
    return " ".join(words)


def _stem(w: str) -> str:
    return w[:-1] if w.endswith("s") and len(w) > 3 else w


def match(q: str, things: dict) -> list[str]:
    k = _key(q)
    if not k:
        return []
    if k in things:
        return [k]
    qs = {_stem(w) for w in k.split()}
    hits = [t for t in things if qs <= {_stem(w) for w in t.split()}]
    if hits:
        return hits
    hits = [t for t in things if qs & {_stem(w) for w in t.split()}]
    if hits:
        return hits
    return difflib.get_close_matches(k, list(things), n=3, cutoff=0.7)


def _ago(iso: str) -> str:
    d = (dt.date.today() - dt.date.fromisoformat(iso[:10])).days
    return "today" if d == 0 else "yesterday" if d == 1 else f"{d} days ago"


PLUGIN = {
    "name": "where_is",
    "description": (
        "Remembers where the user put things. Use when they say where they put, left or stored something ('I put "
        "my passport in the top drawer', 'spare keys are with Mum'), ask where something is, ask what's in a "
        "place, or want a thing forgotten. Actions: put (thing, place), find (thing, or place), list, forget."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "put | find | list | forget"},
            "thing": {"type": "STRING", "description": "The object, e.g. passport, spare keys"},
            "place": {"type": "STRING", "description": "put: where it is; find: a place to list the contents of"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "find").strip().lower()
    thing = str(p.get("thing") or "").strip()
    place = re.sub(r"\s+", " ", str(p.get("place") or "").strip())
    try:
        with store.lock():
            data = store.load(FILE, EMPTY)
            things = data["things"]

            if action == "put":
                k = _key(thing)
                if not k or not place:
                    return outcome.ask("remember place", "What did you put where?")
                t = things.setdefault(k, {"name": thing, "history": []})
                if t.get("place") and t["place"].lower() != place.lower():
                    t["history"] = ([{"place": t["place"], "at": t["at"]}] + t["history"])[:2]
                t.update(name=thing, place=place, at=dt.datetime.now().isoformat(timespec="minutes"))
                store.save(FILE, data)
                return outcome.done("remembered", thing=thing, place=place)

            if action == "find":
                if not thing and place:
                    pk = _key(place)
                    want = {_stem(w) for w in pk.split()}
                    inside = [t for t in things.values()
                              if want and want <= {_stem(w) for w in _key(t["place"]).split()}]
                    if not inside:
                        return outcome.done("searched", place=place, found=0)
                    return outcome.done("found", place=place, things=", ".join(t["name"] for t in inside))
                hits = match(thing, things)
                if not hits:
                    return outcome.done("searched", thing=thing, found=False,
                                        note="nothing saved for it; ask where it was last seen")
                if len(hits) > 1:
                    text = "; ".join(f"{things[h]['name']}: {things[h]['place']}" for h in hits[:5])
                    return outcome.done("found several", matches=text)
                t = things[hits[0]]
                before = "; ".join(f"{h['place']} ({_ago(h['at'])})" for h in t.get("history", []))
                return outcome.done("found", thing=t["name"], place=t["place"], saved=_ago(t["at"]),
                                    before=before or None)

            if action == "list":
                if not things:
                    return outcome.done("listed", count=0)
                text = "\n".join(f"{t['name']}: {t['place']} ({_ago(t['at'])})"
                                 for t in sorted(things.values(), key=lambda x: x["name"].lower()))
                store.show(player, "WHERE THINGS ARE", text)
                return outcome.done("listed", count=len(things), things=text)

            if action == "forget":
                hits = match(thing, things)
                if len(hits) != 1:
                    return outcome.ask("forget", "Which one: " + ", ".join(things[h]["name"] for h in hits) + "?") \
                        if hits else outcome.failed("forget", f"nothing saved for '{thing}'")
                name = things.pop(hits[0])["name"]
                store.save(FILE, data)
                return outcome.done("forgotten", thing=name)

        return outcome.failed(action, "unknown action", actions="put find list forget")
    except Exception as e:
        return outcome.failed(action or "where is", f"{type(e).__name__}: {e}")
