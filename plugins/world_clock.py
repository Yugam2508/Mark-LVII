"""
plugins/world_clock.py — the time anywhere, conversions between time zones, and home while you travel.

    "What time is it in Chennai?"                      action=time place=Chennai
    "What time is it at home?"                         action=time place=home
    "When it's 1am in Singapore, what time is it in Ahmedabad?"
                                                       action=convert time=01:00 from=Singapore to=Ahmedabad
    "How far ahead is Tokyo?"                          action=difference place=Tokyo
    "My home is Singapore"                             action=home place=Singapore
    "Where's home?"                                    action=home (no place)

Plain wordings are answered by the rules in core/quick_commands.py before any model; this tool is for
everything else (a date, two other places, a flight's landing time). Sentences and places come from
core/world_time.py, which the phone app mirrors, so both say the same thing.
"""
from __future__ import annotations

import datetime as dt
import re

from core import offline_brain as ob
from core import world_time as wt

PLUGIN = {
    "name": "world_clock",
    "description": (
        "The time in another city or country, the time difference, converting a time between two places "
        "(e.g. a flight's departure and landing times), and the user's home time zone, which is used while they "
        "travel ('what time is it at home?'). Use it instead of working out time zones yourself."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["time", "difference", "convert", "home"],
                       "description": "time: the time now in a place; difference: hours ahead or behind; "
                                      "convert: a clock time from one place to another; home: set (with place) or tell the home time zone"},
            "place": {"type": "STRING", "description": "City, country or zone, e.g. 'London', 'India', 'PST'; 'home' for the home time zone"},
            "time": {"type": "STRING", "description": "For convert: the clock time, e.g. '15:00' or '3pm'"},
            "date": {"type": "STRING", "description": "For convert: yyyy-mm-dd, if not the next time that clock time comes round"},
            "from": {"type": "STRING", "description": "For convert: where that time is; 'here' if not said"},
            "to": {"type": "STRING", "description": "For convert: where to convert it to; 'here' if not said"},
        },
        "required": ["action"],
    },
}


def _place(words: str, home):
    """(Place, None) for a place; (None, None) for here; (None, sentence) when it can't be found."""
    w = (words or "").strip()
    if not w or w.lower() in ("here", "local", "my time", "local time"):
        return None, None
    if w.lower() in ("home", "at home", "back home"):
        return (home, None) if home else (None, wt.NO_HOME)
    p = wt.find(w)
    return (p, None) if p else (None, f"I don't know the time zone of {w}. Try the nearest big city.")


def _convert(p: dict, home, here) -> str:
    src, err = _place(p.get("from", ""), home)
    if err:
        return err
    dst, err = _place(p.get("to", ""), home)
    if err:
        return err
    if src is None and dst is None:
        return "Tell me which place to convert the time to."
    src_tz = src.tz() if src else here
    now_there = dt.datetime.now(src_tz).replace(tzinfo=None)
    raw = str(p.get("time", "")).strip()
    exact = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", raw)        # "01:00" from the model is 24-hour
    when = now_there.replace(hour=int(exact[1]), minute=int(exact[2]), second=0, microsecond=0) if exact \
        else ob.clock(raw, now_there)
    if when is None:
        return f"I couldn't read the time \"{raw}\"."
    if p.get("date"):
        try:
            d = dt.date.fromisoformat(str(p["date"])[:10])
            when = when.replace(year=d.year, month=d.month, day=d.day)
        except ValueError:
            return f"I couldn't read the date \"{p['date']}\"."
    if dst is None:
        return wt.there_to_here(when, src, here)
    if src is None:
        return wt.here_to_there(when, dst, here)
    a = when.replace(tzinfo=src.tz())
    b = a.astimezone(dst.tz())
    nxt = {1: " the next day", -1: " the day before"}.get((b.date() - a.date()).days, "")
    return f"{wt.clock(a)} in {src.name} is {wt.clock(b)}{nxt} in {dst.name}."


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters or {}
        action = str(p.get("action", "time")).lower()
        home = wt.home()
        here = dt.datetime.now().astimezone().tzinfo
        now = dt.datetime.now()
        if action == "home":
            if not str(p.get("place", "")).strip():
                return f"Home is {home.name} ({home.zone})." if home else wt.NO_HOME
            place = wt.find(p["place"])
            if place is None:
                return f"I don't know the time zone of {p['place']}. Try the nearest big city."
            if not wt.set_home(place):
                return "I couldn't save your home time zone."
            return f"Home is {place.name} now ({place.zone})."
        if action == "convert":
            return _convert(p, home, here)
        words = str(p.get("place", "")).strip()
        if words.lower() in ("home", "at home", "back home"):
            return wt.at_home(now, here, home) if action == "time" else \
                (wt.diff_sentence(home, now, here) if home else wt.NO_HOME)
        place, err = _place(words, home)
        if err:
            return err
        if place is None:
            return wt.now_with_home(now, here, home)
        return wt.diff_sentence(place, now, here) if action == "difference" else wt.time_in(place, now, here)
    except Exception as e:
        return f"The world clock failed: {e}"
