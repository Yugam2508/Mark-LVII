"""
core/world_time.py — the time somewhere else, and at home while you travel.

    "What time is it in London?"            -> "It's 6:30 AM in London, 8 hours behind."
    "What's the time at home?"              -> "It's 2:30 PM at home in Singapore, 2 and a half hours ahead."
    "What's 3pm here in New York?"          -> "3 PM here is 2 AM in New York."
    "What's 9am London time here?"          -> "9 AM in London is 5 PM here."
    "Time difference with Tokyo"            -> "Tokyo is 1 hour ahead."
    "My home is Singapore"                  -> saved; "what time is it?" then adds the time at home
                                               whenever this device's clock is on another time zone.

Places come from core/world_places.json (shared with the phone app, WorldTime.kt), then from the
IANA names ("Reykjavik" finds Atlantic/Reykjavik). Everything here is pure and works offline; the
sentences are the same on the PC and the phone, and core/quick_commands_cases.json holds the cases
both must pass. The home time zone is kept under the "world_clock" plugin settings.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

try:
    from zoneinfo import ZoneInfo, available_timezones
except ImportError:                                     # pragma: no cover - Python < 3.9
    ZoneInfo = None                                     # type: ignore
    available_timezones = lambda: set()                 # noqa: E731

PLACES_FILE = Path(__file__).with_name("world_places.json")
NAMESPACE = "world_clock"


@dataclass(frozen=True)
class Place:
    name: str           # how to say it: "London", "the UK"
    zone: str           # "Europe/London"

    def tz(self):
        return ZoneInfo(self.zone)


@lru_cache(maxsize=1)
def _table() -> tuple[dict, dict]:
    try:
        d = json.loads(PLACES_FILE.read_text(encoding="utf-8"))
        return d.get("places", {}), d.get("names", {})
    except (OSError, ValueError):
        return {}, {}


@lru_cache(maxsize=1)
def _iana() -> dict:
    """'reykjavik' -> 'Atlantic/Reykjavik', from the zone names this machine knows."""
    out = {}
    try:
        for z in sorted(available_timezones()):
            if "/" in z and not z.startswith(("Etc/", "SystemV/", "US/", "posix/", "right/")):
                out.setdefault(z.rsplit("/", 1)[1].replace("_", " ").lower(), z)
    except Exception:
        pass
    return out


def _key(words: str, suffix: bool = True) -> str:
    """'the UK time' -> 'uk'; with suffix=False the trailing 'time' stays ('pacific time')."""
    t = re.sub(r"[’']s\b", "", (words or "").strip().lower())
    t = re.sub(r"^(?:the|in|at)\s+", "", t)
    if suffix:
        t = re.sub(r"\s+(?:time|time zone|timezone|now|right now|currently)$", "", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t.replace("é", "e").replace("ã", "a"))
    return re.sub(r"\s+", " ", t).strip()


def _title(key: str) -> str:
    return " ".join(w if len(w) <= 3 and w.isupper() else w.capitalize() for w in key.split())


def find(words: str) -> Optional[Place]:
    """The place these words name, or None."""
    if ZoneInfo is None:
        return None
    places, names = _table()
    whole = _key(words, suffix=False)
    k = whole if whole in places else _key(words)
    if not k or len(k) > 40:
        return None
    zone = places.get(k) or _iana().get(k)
    if not zone:
        return None
    try:
        ZoneInfo(zone)
    except Exception:
        return None
    return Place(names.get(k) or _title(k), zone)


def name_for(zone: str) -> str:
    """A friendly name for a zone: the first place in the table that uses it, else its city part."""
    places, names = _table()
    for k, z in places.items():
        if z == zone and len(k) > 3:
            return names.get(k) or _title(k)
    return zone.rsplit("/", 1)[-1].replace("_", " ")


# ── sentences (WorldTime.kt says exactly the same) ────────────────────────────

def clock(t: dt.datetime) -> str:
    """6:30 AM, or 3 PM on the hour."""
    h = t.hour % 12 or 12
    return f"{h} {'AM' if t.hour < 12 else 'PM'}" if t.minute == 0 else f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _clock_exact(t: dt.datetime) -> str:
    """6:30 AM, 3:00 PM (the time right now always has minutes, like "It's 2:30 PM.")."""
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def gap(minutes: int) -> str:
    """'8 hours', '2 and a half hours', '5 hours 45 minutes', 'half an hour'."""
    h, m = divmod(abs(minutes), 60)
    if m == 0:
        return f"{h} hour{'s' if h != 1 else ''}"
    if m == 30:
        return "half an hour" if h == 0 else f"{h} and a half hours"
    if h == 0:
        return f"{m} minutes"
    return f"{h} hour{'s' if h != 1 else ''} {m} minutes"


def _offset_min(instant: dt.datetime, tz) -> int:
    return int(instant.astimezone(tz).utcoffset().total_seconds() // 60)


def difference(instant: dt.datetime, there, here) -> int:
    """Minutes `there` is ahead of `here` at this instant (negative: behind)."""
    return _offset_min(instant, there) - _offset_min(instant, here)


def _ahead(d: int) -> str:
    return "the same time as here" if d == 0 else f"{gap(d)} {'ahead' if d > 0 else 'behind'}"


def _day(t: dt.date, base: dt.date) -> str:
    return {1: " tomorrow", -1: " yesterday"}.get((t - base).days, "")


def _here(here) -> object:
    return here if here is not None else dt.datetime.now().astimezone().tzinfo


def _instant(now: dt.datetime, here) -> dt.datetime:
    """`now` is a wall-clock time on this device (naive) or an aware time."""
    return now if now.tzinfo else now.replace(tzinfo=here)


def time_in(place: Place, now: dt.datetime, here=None, at_home: bool = False) -> str:
    here = _here(here)
    inst = _instant(now, here)
    there = inst.astimezone(place.tz())
    where = f"at home in {place.name}" if at_home else f"in {place.name}"
    day = _day(there.date(), inst.astimezone(here).date())
    return f"It's {_clock_exact(there)}{day} {where}, {_ahead(difference(inst, place.tz(), here))}."


def diff_sentence(place: Place, now: dt.datetime, here=None) -> str:
    here = _here(here)
    d = difference(_instant(now, here), place.tz(), here)
    if d == 0:
        return f"{place.name} is on the same time as here."
    return f"{place.name[0].upper() + place.name[1:]} is {gap(d)} {'ahead' if d > 0 else 'behind'}."


def here_to_there(when: dt.datetime, place: Place, here=None) -> str:
    """`when` is a wall-clock time here (naive)."""
    here = _here(here)
    src = when.replace(tzinfo=here)
    dst = src.astimezone(place.tz())
    return f"{clock(src)} here is {clock(dst)}{_next(dst.date(), when.date())} in {place.name}."


def there_to_here(when: dt.datetime, place: Place, here=None) -> str:
    """`when` is a wall-clock time in the place (naive)."""
    here = _here(here)
    src = when.replace(tzinfo=place.tz())
    dst = src.astimezone(here)
    return f"{clock(src)} in {place.name} is {clock(dst)}{_next(dst.date(), when.date())} here."


def _next(t: dt.date, base: dt.date) -> str:
    return {1: " the next day", -1: " the day before"}.get((t - base).days, "")


def now_with_home(now: dt.datetime, here=None, home: Optional[Place] = None) -> str:
    """The answer to "what time is it?": with the time at home when this clock is on another zone."""
    here = _here(here)
    inst = _instant(now, here)
    local = inst.astimezone(here)
    if home is None or difference(inst, home.tz(), here) == 0:
        return f"It's {_clock_exact(local)}."
    h = inst.astimezone(home.tz())
    return f"It's {_clock_exact(local)} here and {_clock_exact(h)}{_day(h.date(), local.date())} at home in {home.name}."


NO_HOME = "I don't know where home is yet. Say \"my home is\" and the city."


def at_home(now: dt.datetime, here=None, home: Optional[Place] = None) -> str:
    if home is None:
        return NO_HOME
    here = _here(here)
    if difference(_instant(now, here), home.tz(), here) == 0:
        return f"It's {_clock_exact(_instant(now, here).astimezone(here))}, and you're on {home.name} time."
    return time_in(home, now, here, at_home=True)


# ── the home time zone ───────────────────────────────────────────────────────

def home() -> Optional[Place]:
    try:
        from memory.config_manager import get_plugin_config
        c = get_plugin_config(NAMESPACE) or {}
        zone, name = c.get("home_zone") or "", c.get("home_name") or ""
        if zone:
            ZoneInfo(zone)
            return Place(name or name_for(zone), zone)
    except Exception:
        pass
    return None


def set_home(place: Place) -> bool:
    try:
        from memory.config_manager import save_plugin_config
        save_plugin_config(NAMESPACE, {"home_zone": place.zone, "home_name": place.name})
        h = home()
        return h is not None and h.zone == place.zone
    except Exception:
        return False
