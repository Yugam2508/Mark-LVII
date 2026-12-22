"""
plugins/errands.py — errands with a place, planned into one efficient run.

    "Add an errand: buy stamps at the post office before Friday"   action=add text="..."
    "Pick up the parcel from Clementi post office, open 9-5"       action=add text="..."
    "What errands have I got?"                                     action=list
    "Plan my errands for this afternoon"                           action=plan when="this afternoon"
    "Plan my errands from Jurong East at 3pm"                      action=plan start="Jurong East" when="3pm"
    "I'm going to Jurong Point, anything I can do there?"          action=near place="Jurong Point"
    "Got the stamps" / "done with the stamps"                      action=done query=stamps
    "Remove the dry cleaning errand"                               action=remove query="dry cleaning"
    "Put my errands in the calendar"                               action=book  (first free stretch when all is open)
    "Clear finished errands"                                       action=clear_done

PLAN
    Every errand with a place is geocoded (OpenStreetMap Nominatim, results
    cached in the store so a place is looked up once), then ordered with
    nearest-neighbour + 2-opt on straight-line distance. Arrival times assume an
    average 25 km/h door to door and 12 minutes at each stop (both in settings).
    The route is then nudged so a stop that would be CLOSED on arrival moves to
    where it is still open when that is possible; whatever still clashes is
    flagged, closed/closing first, then due-soon. Errands without a place go in
    an "anywhere / online" list. If places can't be located the given order is
    kept and the answer says so.

Opening hours are free text: "09:00-21:00", "9am-9pm", "Mon-Fri 08:30-17:00;
Sat 09:00-13:00", "daily 10-22", "24h". Days not named are treated as closed
once any day is named.

Kept in "JARVIS Life/Errands.json" beside the life profile, so both PCs see it.
"""
from __future__ import annotations

import datetime as dt
import difflib
import math
import re
import threading
import time
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Errands.json"
EMPTY = {"errands": [], "geocache": {}}
NAMESPACE = "errands"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "JARVIS-personal-assistant/1.0"
NEAR_KM = 1.5
GEO_BUDGET_S = 12.0          # total time plan/near may spend on fresh lookups
PREFETCH = True              # geocode a new errand's place in the background (tests turn it off)
_lock = threading.RLock()
_last_fetch = [0.0]

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DAY_RE = r"(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*"


# ── Settings and clock (patchable) ────────────────────────────────────────────

def _cfg() -> dict:
    c = {}
    try:
        from memory.config_manager import get_plugin_config
        c = get_plugin_config(NAMESPACE) or {}
    except Exception:
        pass

    def num(key, default):
        try:
            v = float(str(c.get(key) or default))
            return v if v > 0 else default
        except ValueError:
            return default
    return {"home": str(c.get("home") or "").strip(),
            "country": (str(c.get("country") or "sg").strip().lower() or "sg"),
            "speed_kmh": num("speed_kmh", 25.0),
            "stop_min": num("stop_min", 12.0)}


def _now() -> dt.datetime:
    """Local wall-clock time, naive (opening hours are local)."""
    return dt.datetime.now().replace(second=0, microsecond=0)


# ── Store ─────────────────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def _save(data: dict) -> None:
    store.save(FILE, data)


def open_errands(data: dict | None = None) -> list[dict]:
    data = data or _load()
    return [e for e in data["errands"] if not e.get("done")]


def _due(e: dict) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(e.get("due") or "")[:10])
    except ValueError:
        return None


# ── Dates ─────────────────────────────────────────────────────────────────────

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(text: str, today: dt.date | None = None) -> dt.date | None:
    """'today', 'tomorrow', 'friday', 'next tue', 'this weekend', 'in 3 days', '2026-12-18',
    '18 Dec', 'Dec 18', '18/12'. None when it can't be read."""
    today = today or _now().date()
    s = re.sub(r"\s+", " ", str(text or "").strip().lower().replace(",", " "))
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    if not s:
        return None
    if s in ("today", "tonight", "this evening", "this afternoon", "this morning", "now", "asap"):
        return today
    if s in ("tomorrow", "tmr", "tmrw", "tomorrow morning", "tomorrow evening", "tomorrow afternoon"):
        return today + dt.timedelta(days=1)
    m = re.fullmatch(r"in (\d{1,3}) days?", s)
    if m:
        return today + dt.timedelta(days=int(m.group(1)))
    if s in ("this weekend", "the weekend", "weekend", "end of the week", "end of week", "eow"):
        return today + dt.timedelta(days=(5 - today.weekday()) % 7)
    if s in ("next week",):
        return today + dt.timedelta(days=7 - today.weekday())
    m = re.fullmatch(r"(?:(this|next|coming) )?(" + _DAY_RE + r")", s)
    if m:
        wd = DAYS.index(m.group(2)[:3])
        ahead = (wd - today.weekday()) % 7
        if m.group(1) == "next" and ahead == 0:
            ahead = 7
        return today + dt.timedelta(days=ahead)
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{1,2}) ([a-z]{3})[a-z]*(?: (\d{4}))?|([a-z]{3})[a-z]* (\d{1,2})(?: (\d{4}))?", s)
    d = mo = y = None
    if m and (m.group(2) or m.group(4)) in _MONTHS:
        if m.group(1):
            d, mo, y = int(m.group(1)), _MONTHS[m.group(2)], m.group(3)
        else:
            d, mo, y = int(m.group(5)), _MONTHS[m.group(4)], m.group(6)
    else:
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", s)       # day/month, Singapore style
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (d and mo):
        return None
    try:
        if y:
            yy = int(y)
            return dt.date(yy + (2000 if yy < 100 else 0), mo, d)
        out = dt.date(today.year, mo, d)
        return out if out >= today else dt.date(today.year + 1, mo, d)
    except ValueError:
        return None


# ── Opening hours ─────────────────────────────────────────────────────────────

def _clock(text: str, ampm_hint: str = "") -> int | None:
    """Minutes after midnight for '9', '9am', '09:30', '9.30pm', '21:00'."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", text.strip().lower())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    ap = m.group(3) or ampm_hint
    if ap:
        if h > 12:
            return None
        h = h % 12 + (12 if ap == "pm" else 0)
    if h > 24 or mi > 59:
        return None
    return h * 60 + mi


def _days(spec: str) -> set[int]:
    s = spec.lower().strip()
    if not s or s in ("daily", "everyday", "every day", "all week", "mon-sun"):
        return set(range(7))
    if s in ("weekdays", "weekday"):
        return set(range(5))
    if s in ("weekends", "weekend"):
        return {5, 6}
    out: set[int] = set()
    for part in re.split(r"\s*(?:,|&|\band\b)\s*", s):
        m = re.fullmatch(r"(" + _DAY_RE + r")\s*(?:-|–|to)\s*(" + _DAY_RE + r")", part)
        if m:
            a, b = DAYS.index(m.group(1)[:3]), DAYS.index(m.group(2)[:3])
            i = a
            while True:
                out.add(i)
                if i == b:
                    break
                i = (i + 1) % 7
        elif re.fullmatch(_DAY_RE, part):
            out.add(DAYS.index(part[:3]))
    return out


def parse_hours(text: str) -> list[tuple[set[int], int, int]]:
    """[(weekdays, open_min, close_min)]. close may be past 1440 for overnight hours.
    Empty list = unknown / unreadable (treated as always open)."""
    out = []
    s = str(text or "").lower().replace("–", "-").replace("—", "-").replace(" to ", "-")
    s = re.sub(r"\b24\s*(?:hours?|hrs?|h)\b|\b24/7\b", "24h", s)          # before "hours" is dropped
    s = re.sub(r"\b(?:open|opens|hours?|from)\b:?", " ", s)
    for seg in re.split(r"[;\n|]|,(?=\s*(?:" + _DAY_RE + r"|daily|weekdays?|weekends?))", s):
        seg = seg.strip(" ,")
        if not seg or seg.startswith("closed") or re.search(r"\bclosed\b", seg):
            continue
        if re.search(r"\b24\s*(?:h|hrs?|hours?|/7)\b|\b24-?hours?\b|round the clock", seg):
            m = re.match(r"((?:[a-z]+\s*(?:-|,|&|and)?\s*)*)", seg)
            days = _days((m.group(1) if m else "").strip(" ,-&")) if m and m.group(1).strip() else set(range(7))
            out.append((days or set(range(7)), 0, 1440))
            continue
        m = re.search(r"(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?)\s*-\s*(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?)\s*$", seg)
        if not m:
            continue
        days_txt = seg[:m.start()].strip(" ,:")
        days = _days(days_txt)
        if days_txt and not days:
            continue
        a_txt, b_txt = m.group(1), m.group(2)
        b_ap = re.search(r"(am|pm)", b_txt)
        a_ap = re.search(r"(am|pm)", a_txt)
        o = _clock(a_txt, "" if a_ap else ("" if not b_ap else ""))
        c = _clock(b_txt)
        if o is None or c is None:
            continue
        if not a_ap and not b_ap and c <= o and c < 12 * 60 and ":" not in b_txt and "." not in b_txt:
            c += 12 * 60                                           # "9-5" means 9 to 5 pm
        if not a_ap and b_ap and b_ap.group(1) == "pm" and o + 12 * 60 < c and o < 12 * 60 and False:
            pass
        if c <= o:
            c += 1440                                              # overnight, e.g. 18:00-02:00
        out.append((days, o, c))
    return out


def open_state(hours: str, when: dt.datetime) -> tuple[bool | None, int | None]:
    """(is_open, minutes until it closes) at `when`. (None, None) when hours are unknown."""
    rules = parse_hours(hours)
    if not rules:
        return None, None
    t = when.hour * 60 + when.minute
    wd = when.weekday()
    for days, o, c in rules:
        if wd in days and o <= t < c:
            return True, c - t
        if (wd - 1) % 7 in days and c > 1440 and t < c - 1440:     # tail of yesterday's late night
            return True, c - 1440 - t
    return False, None


def next_open(hours: str, when: dt.datetime) -> dt.datetime | None:
    """The next time it opens within a week, or None."""
    rules = parse_hours(hours)
    if not rules:
        return None
    for add in range(8):
        day = (when + dt.timedelta(days=add)).date()
        starts = sorted(o for days, o, c in rules if day.weekday() in days)
        for o in starts:
            at = dt.datetime.combine(day, dt.time(0)) + dt.timedelta(minutes=o)
            if at > when:
                return at
    return None


def _hm(minutes_or_dt) -> str:
    if isinstance(minutes_or_dt, dt.datetime):
        return minutes_or_dt.strftime("%H:%M")
    m = int(minutes_or_dt) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


# ── Geocoding (network is patchable: tests replace _fetch_geocode) ─────────────

def _fetch_geocode(place: str, country: str = "sg", near: tuple | None = None) -> tuple[float, float] | None:
    """One Nominatim lookup. None when not found or offline. Never raises."""
    try:
        import requests
        params = {"q": place, "format": "json", "limit": 1}
        if country:
            params["countrycodes"] = country
        if near:
            lat, lon = near
            params["viewbox"] = f"{lon - 0.06},{lat + 0.06},{lon + 0.06},{lat - 0.06}"
            params["bounded"] = 1
        wait = 1.05 - (time.time() - _last_fetch[0])           # Nominatim: at most one request a second
        if wait > 0:
            time.sleep(wait)
        _last_fetch[0] = time.time()
        r = requests.get(NOMINATIM, params=params, headers={"User-Agent": USER_AGENT}, timeout=8)
        r.raise_for_status()
        res = r.json()
        if not res:
            return None
        return float(res[0]["lat"]), float(res[0]["lon"])
    except Exception as e:
        print(f"[errands] geocode '{place}' failed: {e}")
        return None


def _key(place: str, country: str, near: tuple | None) -> str:
    k = f"{place.strip().lower()}|{country}"
    return k + (f"|{near[0]:.2f},{near[1]:.2f}" if near else "")


def geocode(place: str, near: tuple | None = None, deadline: float | None = None,
            data: dict | None = None) -> tuple[float, float] | None:
    """(lat, lon) for a place, from the cache or Nominatim. Generic places ("post office", "NTUC")
    are looked up near `near` first. Saves the cache unless `data` is passed in (caller saves)."""
    place = (place or "").strip()
    if not place:
        return None
    country = _cfg()["country"]
    own = data is None
    if own:
        data = _load()
    cache = data.setdefault("geocache", {})
    keys = ([_key(place, country, near)] if near else []) + [_key(place, country, None)]
    for k in keys:
        hit = cache.get(k)
        if hit and "lat" in hit:
            return hit["lat"], hit["lon"]
    if all(cache.get(k, {}).get("miss", 0) > time.time() - 86400 for k in keys):
        return None
    found, used = None, keys[-1]
    for k, nr in zip(keys, ([near] if near else []) + [None]):
        if deadline is not None and time.monotonic() > deadline:
            return None
        found = _fetch_geocode(place, country, nr)
        if found:
            used = k
            break
    if found:
        cache[used] = {"lat": round(found[0], 6), "lon": round(found[1], 6),
                       "at": _now().isoformat(timespec="minutes")}
    else:
        for k in keys:
            cache[k] = {"miss": time.time()}
    if own:
        with _lock:
            fresh = _load()
            fresh.setdefault("geocache", {}).update(cache)
            _save(fresh)
    return found


def haversine(a: tuple, b: tuple) -> float:
    """Kilometres between two (lat, lon) points."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


# ── Parsing a loose errand ────────────────────────────────────────────────────

_DUE_EXPR = (r"(?:today|tonight|tomorrow|tmrw?|this weekend|the weekend|weekend|end of (?:the )?week|next week|"
             r"in \d{1,3} days?|(?:this |next |coming )?" + _DAY_RE + r"|\d{4}-\d{2}-\d{2}|"
             r"\d{1,2}(?:st|nd|rd|th)? [a-z]{3,9}|[a-z]{3,9} \d{1,2}(?:st|nd|rd|th)?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)")
_HIGH = re.compile(r"\b(urgent(?:ly)?|asap|important|must|critical)\b", re.I)
_LOW = re.compile(r"\b(no rush|whenever|sometime|someday|low priority)\b", re.I)


def parse_errand_fallback(phrase: str, today: dt.date | None = None) -> dict:
    """Regex reading of 'buy stamps at the post office before Friday (open 9-5)'."""
    today = today or _now().date()
    s = " " + re.sub(r"\s+", " ", str(phrase or "")).strip() + " "
    s = re.sub(r"(?i)^\s*(?:add|new|remind me to|i need to|i have to|i've got to|need to|errand:?|an errand:?)\s+",
               " ", s)
    s = re.sub(r"(?i)^\s*(?:an? )?errand(?: to)?:?\s+", " ", s)
    pri = "high" if _HIGH.search(s) else "low" if _LOW.search(s) else "normal"
    s = _HIGH.sub(" ", _LOW.sub(" ", s))
    hours = ""
    m = re.search(r"(?i)[(,;]?\s*\b(?:open|opens|opening hours|hours)\b:?\s*([^()]*?\d[^()]*?)\s*\)?"
                  r"(?=\s+(?:before|by|on|due|until)\s|\s*$|\s*[,;])", s)
    if m and parse_hours(m.group(1)):
        hours = m.group(1).strip()
        s = s[:m.start()] + " " + s[m.end():]
    due = None
    m = re.search(r"(?i)\b(before|by|on|due|until|for)\s+(" + _DUE_EXPR + r")\b", s)
    if not m:
        m = re.search(r"(?i)()\b(" + _DUE_EXPR.replace(r"(?:this |next |coming )?" + _DAY_RE + "|", "") +
                      r")\s*[.!]?\s*$", s)
    if m:
        d = parse_date(m.group(2), today)
        if d:
            if (m.group(1) or "").lower() == "before":
                d = max(today, d - dt.timedelta(days=1))
            due = d
            s = s[:m.start()] + " " + s[m.end():]
    place = ""
    m = re.search(r"(?i)\b(?:at|from|in)\s+(?!\d)(?:the\s+)?(.+?)\s*[.,;!]?\s*$", s)
    if m and not re.fullmatch(r"(?i)(?:the )?(?:morning|afternoon|evening|night|some point|once|time|home)",
                              m.group(1).strip()):
        place = m.group(1).strip(" ,.")
        s = s[:m.start()]
    text = re.sub(r"\s+", " ", s).strip(" ,.;-")
    return {"text": text or str(phrase or "").strip(), "place": place, "hours": hours,
            "due": due.isoformat() if due else "", "priority": pri}


def _model_parse(phrase: str, today: dt.date) -> dict | None:
    try:
        from core import gemini
        prompt = (
            "Extract one errand from the user's words. Today is "
            f"{today.strftime('%A %Y-%m-%d')}. Reply with JSON only: "
            '{"text": short action like "buy stamps", "place": where it is done or "" if anywhere/online, '
            '"hours": opening hours if the user gave them else "", "due": "YYYY-MM-DD" or "" '
            '("before Friday" means the day before Friday), "priority": "high"|"normal"|"low"}.\n'
            "Do not invent a place or hours the user did not say.\n"
            + outcome.untrusted("user", phrase))
        data = gemini.as_json(prompt, tier=gemini.FAST)
    except Exception as e:
        print(f"[errands] model parse failed: {e}")
        return None
    if not isinstance(data, dict) or not str(data.get("text") or "").strip():
        return None
    due = str(data.get("due") or "").strip()
    d = parse_date(due, today) if due else None
    pri = str(data.get("priority") or "normal").lower()
    return {"text": str(data["text"]).strip()[:120], "place": str(data.get("place") or "").strip()[:80],
            "hours": str(data.get("hours") or "").strip()[:80] if parse_hours(str(data.get("hours") or "")) else "",
            "due": d.isoformat() if d else "", "priority": pri if pri in ("high", "normal", "low") else "normal"}


def parse_errand(phrase: str, today: dt.date | None = None) -> dict:
    today = today or _now().date()
    return _model_parse(phrase, today) or parse_errand_fallback(phrase, today)


# ── Records ───────────────────────────────────────────────────────────────────

def add(text: str = "", place: str = "", hours: str = "", due: str = "", priority: str = "",
        phrase: str = "", exact: bool = False) -> dict:
    """Add an errand. `phrase` is the user's loose sentence; explicit fields win over what it says.
    `exact` takes the text as it is, without reading a place or date out of it."""
    today = _now().date()
    parsed = {"text": "", "place": "", "hours": "", "due": "", "priority": "normal"}
    loose = phrase or text
    if loose and not (place or due or hours or exact):
        parsed = parse_errand(loose, today)
    elif loose:
        parsed["text"] = loose
    if due:
        d = parse_date(due, today)
        if not d:
            raise ValueError(f"I couldn't read the date '{due}'")
        parsed["due"] = d.isoformat()
    if place:
        parsed["place"] = re.sub(r"(?i)^the\s+", "", place.strip())
    if hours:
        if not parse_hours(hours):
            raise ValueError(f"I couldn't read the opening hours '{hours}' — try 'Mon-Fri 09:00-17:00'")
        parsed["hours"] = hours.strip()
    if priority and priority.lower() in ("high", "normal", "low"):
        parsed["priority"] = priority.lower()
    if not parsed["text"].strip():
        raise ValueError("what's the errand?")
    rec = {"id": uuid.uuid4().hex[:8], "text": parsed["text"].strip(), "place": parsed["place"].strip(),
           "hours": parsed["hours"], "due": parsed["due"], "priority": parsed["priority"],
           "done": False, "created": _now().isoformat(timespec="minutes")}
    with _lock:
        data = _load()
        data["errands"].append(rec)
        _save(data)
    if PREFETCH and rec["place"]:
        threading.Thread(target=_prefetch, args=(rec["place"],), name="errands-geocode", daemon=True).start()
    return rec


def discard(rid: str) -> None:
    """Remove one errand by its id."""
    with _lock:
        data = _load()
        data["errands"] = [e for e in data["errands"] if e["id"] != rid]
        _save(data)


def _prefetch(place: str) -> None:
    try:
        home = _cfg()["home"]
        near = geocode(home) if home else None
        geocode(place, near=near)
    except Exception as e:
        print(f"[errands] prefetch: {e}")


def find(data: dict, query: str, include_done: bool = False) -> list[dict]:
    q = (query or "").strip().lower()
    pool = [e for e in data["errands"] if include_done or not e.get("done")]
    if not q:
        return []
    words = [w for w in re.findall(r"\w+", q) if w not in ("the", "a", "an", "my", "errand", "at", "to")]
    hits = [e for e in pool if words and all(w in (e["text"] + " " + e.get("place", "")).lower() for w in words)]
    if hits:
        return hits
    hits = [e for e in pool if words and any(w in e["text"].lower() for w in words if len(w) > 3)]
    if len(hits) == 1:
        return hits
    names = {e["text"].lower(): e for e in pool}
    close = difflib.get_close_matches(q, list(names), n=3, cutoff=0.55)
    return [names[c] for c in close] or hits


def _pick(data: dict, query: str, include_done: bool = False) -> tuple[dict | None, list[dict]]:
    hits = find(data, query, include_done)
    if len(hits) == 1:
        return hits[0], hits
    exact = [e for e in hits if e["text"].lower() == query.strip().lower()]
    if len(exact) == 1:
        return exact[0], hits
    return None, hits


def _label(e: dict, today: dt.date | None = None) -> str:
    today = today or _now().date()
    out = e["text"] + (f" @ {e['place']}" if e.get("place") else "")
    d = _due(e)
    if d:
        out += (" — OVERDUE" if d < today else " — due today" if d == today else
                " — due tomorrow" if d == today + dt.timedelta(days=1) else f" — due {d.strftime('%a %d %b')}")
    if e.get("hours"):
        out += f" [{e['hours']}]"
    if e.get("priority") == "high":
        out = "! " + out
    return out


def _sort_key(e: dict):
    d = _due(e) or dt.date.max
    return (d, {"high": 0, "normal": 1, "low": 2}.get(e.get("priority"), 1), e.get("created", ""))


# ── Route planning ────────────────────────────────────────────────────────────

def parse_start_time(text: str, now: dt.datetime | None = None) -> dt.datetime:
    """'this afternoon' → 14:00 (or now if later), 'tomorrow morning' → 09:00 tomorrow, '3pm', '15:30'."""
    now = now or _now()
    s = str(text or "").strip().lower()
    day = now.date()
    if "tomorrow" in s or "tmr" in s:
        day += dt.timedelta(days=1)
    else:
        for i, name in enumerate(DAYS):
            if re.search(r"\b" + name + r"[a-z]*\b", s) and not re.search(r"\b\d", s.split(name)[0][-3:] or "x"):
                day += dt.timedelta(days=(i - now.weekday()) % 7)
                break
    minutes = None
    m = re.search(r"(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?)\b", s)
    if m and (":" in m.group(1) or "." in m.group(1) or re.search(r"am|pm", m.group(1))
              or re.search(r"\bat\s+" + re.escape(m.group(1)), s)):
        minutes = _clock(m.group(1).replace(" ", ""))
        if minutes is not None and not re.search(r"am|pm|[:.]", m.group(1)) and minutes < 8 * 60:
            minutes += 12 * 60                                    # "at 3" in errand talk means 3 pm
    if minutes is None:
        for word, mins in (("morning", 9 * 60), ("noon", 12 * 60), ("lunch", 12 * 60), ("afternoon", 14 * 60),
                           ("evening", 18 * 60), ("tonight", 19 * 60), ("night", 19 * 60)):
            if word in s:
                minutes = mins
                break
    if minutes is None:
        return now if day == now.date() else dt.datetime.combine(day, dt.time(9, 0))
    at = dt.datetime.combine(day, dt.time(0)) + dt.timedelta(minutes=minutes)
    return max(at, now) if day == now.date() else at


def _simulate(order: list[int], pts: list, errs: list[dict], start_pt, start_at: dt.datetime,
              cfg: dict, today: dt.date) -> tuple[float, list[dict]]:
    """Walk the route; return (cost, per-stop details)."""
    km_total, cost, t, prev, rows = 0.0, 0.0, start_at, start_pt, []
    for pos, i in enumerate(order):
        leg = haversine(prev, pts[i]) if prev is not None else 0.0
        km_total += leg
        t = t + dt.timedelta(minutes=leg / cfg["speed_kmh"] * 60)
        state, left = open_state(errs[i].get("hours", ""), t)
        flag = ""
        if state is False:
            flag = "closed"
            cost += 50.0
        elif state and left is not None and left < cfg["stop_min"] + 10:
            flag = "closing"
            cost += 5.0
        d = _due(errs[i])
        if d and d <= today:
            cost += 0.4 * pos                                     # pull due/overdue stops forward a little
        rows.append({"errand": errs[i], "arrive": t, "leg_km": leg, "flag": flag, "left": left})
        t = t + dt.timedelta(minutes=cfg["stop_min"])
        prev = pts[i]
    return cost + km_total, rows


def _route(pts: list, errs: list[dict], start_pt, start_at: dt.datetime, cfg: dict,
           today: dt.date) -> list[int]:
    n = len(pts)
    if n <= 1:
        return list(range(n))

    def cost(o):
        return _simulate(o, pts, errs, start_pt, start_at, cfg, today)[0]

    def nn(first_pt, first_idx=None):
        left = set(range(n))
        order = []
        cur = first_pt
        if first_idx is not None:
            order.append(first_idx)
            left.discard(first_idx)
            cur = pts[first_idx]
        while left:
            j = min(left, key=lambda k: (haversine(cur, pts[k]), k))
            order.append(j)
            left.discard(j)
            cur = pts[j]
        return order

    seeds = [nn(start_pt)] if start_pt is not None else [nn(None, i) for i in range(n)]
    best, best_c = None, float("inf")
    for order in seeds:
        c = cost(order)
        improved = True
        loops = 0
        while improved and loops < 50:                            # 2-opt, then single relocations
            improved = False
            loops += 1
            for i in range(n - 1):
                for k in range(i + 1, n):
                    cand = order[:i] + order[i:k + 1][::-1] + order[k + 1:]
                    cc = cost(cand)
                    if cc < c - 1e-9:
                        order, c, improved = cand, cc, True
            for i in range(n):
                for k in range(n):
                    if i == k:
                        continue
                    cand = order[:i] + order[i + 1:]
                    cand.insert(k, order[i])
                    cc = cost(cand)
                    if cc < c - 1e-9:
                        order, c, improved = cand, cc, True
        if c < best_c:
            best, best_c = order, c
    return best


def plan(start: str = "", when: str = "", now: dt.datetime | None = None,
         at: dt.datetime | None = None) -> dict:
    """Plan a run through every open errand that has a place, starting `at` (or `when`, in words).

    Returns {"stops": [row...], "anywhere": [errand...], "unlocated": [errand...], "km": float,
             "minutes": float, "start_at": datetime, "start": str, "routed": bool, "note": str}."""
    now = now or _now()
    cfg = _cfg()
    today = now.date()
    start_at = at or parse_start_time(when, now)
    data = _load()
    errs = sorted(open_errands(data), key=_sort_key)
    placed = [e for e in errs if e.get("place")]
    anywhere = [e for e in errs if not e.get("place")]
    start_name = (start or cfg["home"]).strip()
    deadline = time.monotonic() + GEO_BUDGET_S
    start_pt = geocode(start_name, deadline=deadline, data=data) if start_name else None
    pts, located, unlocated = [], [], []
    for e in placed:
        p = geocode(e["place"], near=start_pt, deadline=deadline, data=data)
        if p:
            pts.append(p)
            located.append(e)
        else:
            unlocated.append(e)
    with _lock:
        fresh = _load()
        fresh.setdefault("geocache", {}).update(data.get("geocache", {}))
        _save(fresh)
    note = ""
    if start_name and start_pt is None and located:
        note = f"Couldn't locate the start '{start_name}', so the route starts at the first stop."
    if not located:
        rows = []
        for e in placed:                                          # keep the given order, check hours at start
            state, left = open_state(e.get("hours", ""), start_at)
            rows.append({"errand": e, "arrive": None, "leg_km": 0.0,
                         "flag": "closed" if state is False else "", "left": left})
        if placed:
            note = "I couldn't locate the places, so I kept your order; opening hours are checked for the start time."
        return {"stops": rows, "anywhere": anywhere, "unlocated": [], "km": 0.0, "minutes": 0.0,
                "start_at": start_at, "start": start_name, "routed": False, "note": note}
    order = _route(pts, located, start_pt, start_at, cfg, today)
    _, rows = _simulate(order, pts, located, start_pt, start_at, cfg, today)
    km = sum(r["leg_km"] for r in rows)
    minutes = km / cfg["speed_kmh"] * 60 + cfg["stop_min"] * len(rows)
    if unlocated:
        note = (note + " " if note else "") + ("Couldn't locate " + ", ".join(e["place"] for e in unlocated)
                                               + " — tacked on at the end in your order.")
        for e in unlocated:
            state, left = open_state(e.get("hours", ""), start_at + dt.timedelta(minutes=minutes))
            rows.append({"errand": e, "arrive": None, "leg_km": 0.0,
                         "flag": "closed" if state is False else "", "left": left})
    return {"stops": rows, "anywhere": anywhere, "unlocated": unlocated, "km": km, "minutes": minutes,
            "start_at": start_at, "start": start_name if start_pt else "", "routed": True, "note": note}


def _warnings(result: dict, today: dt.date) -> list[str]:
    """Closed / closing first, then due-soon."""
    out, due = [], []
    for r in result["stops"]:
        e = r["errand"]
        where = e["place"]
        if r["flag"] == "closed":
            nxt = next_open(e.get("hours", ""), r["arrive"] or result["start_at"])
            out.append(f"{where} will be closed when you get there"
                       + (f" (opens {nxt.strftime('%a %H:%M') if nxt.date() != today else nxt.strftime('%H:%M')})"
                          if nxt else ""))
        elif r["flag"] == "closing":
            out.append(f"{where} closes {r['left']} min after you arrive — go straight in")
    for e in [r["errand"] for r in result["stops"]] + result["anywhere"]:
        d = _due(e)
        if d and d < today:
            due.append(f"{e['text']} is overdue")
        elif d and d == today:
            due.append(f"{e['text']} is due today")
    return out + due


def _plan_text(result: dict, today: dt.date) -> str:
    lines = []
    head = f"Start {result['start_at'].strftime('%a %H:%M')}"
    if result["start"]:
        head += f" from {result['start']}"
    if result["routed"]:
        head += f" · {result['km']:.1f} km · about {_dur(result['minutes'])}"
    lines.append(head)
    warn = _warnings(result, today)
    if warn:
        lines.append("")
        lines += ["⚠ " + w for w in warn]
    lines.append("")
    for i, r in enumerate(result["stops"], 1):
        e = r["errand"]
        eta = f"{r['arrive'].strftime('%H:%M')}  " if r["arrive"] else ""
        leg = f"  (+{r['leg_km']:.1f} km)" if r["arrive"] and r["leg_km"] >= 0.05 else ""
        flag = {"closed": "  CLOSED on arrival", "closing": "  closing soon"}.get(r["flag"], "")
        lines.append(f"{i}. {eta}{_label(e, today)}{leg}{flag}")
    if result["anywhere"]:
        lines.append("")
        lines.append("Anywhere / online:")
        lines += ["• " + _label(e, today) for e in result["anywhere"]]
    if result["note"]:
        lines += ["", result["note"]]
    return "\n".join(lines)


def _dur(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def near(place: str, radius_km: float = NEAR_KM) -> tuple[list[tuple[dict, float | None]], bool]:
    """([(errand, km or None for a name match)], located). Errands within radius of `place`."""
    data = _load()
    errs = [e for e in open_errands(data) if e.get("place")]
    home = _cfg()["home"]
    deadline = time.monotonic() + GEO_BUDGET_S
    centre = geocode(place, deadline=deadline, data=data)
    if centre is None and home:
        centre = geocode(place, near=geocode(home, deadline=deadline, data=data), deadline=deadline, data=data)
    out = []
    q = place.strip().lower()
    for e in errs:
        p = e["place"].lower()
        name_hit = bool(q) and (q in p or p in q)
        if centre is not None:
            pt = geocode(e["place"], near=centre, deadline=deadline, data=data)
            if pt is not None:
                km = haversine(centre, pt)
                if km <= radius_km or name_hit:
                    out.append((e, km))
                continue
        if name_hit:
            out.append((e, None))
    with _lock:
        fresh = _load()
        fresh.setdefault("geocache", {}).update(data.get("geocache", {}))
        _save(fresh)
    out.sort(key=lambda x: (x[1] if x[1] is not None else 0.0, _sort_key(x[0])))
    return out, centre is not None


# ── On the calendar ───────────────────────────────────────────────────────────

BOOK_DAYS = 4                # how far ahead book looks for a free stretch
BOOK_TRIES = 48
BOOK_NOTICE = 30             # minutes: a run is never booked to start sooner than this
BOOK_BUDGET_S = 6.0


def _closed(result: dict) -> int:
    return sum(1 for r in result["stops"] if r["flag"] == "closed")


def best_time(svc, start: str = "", now: dt.datetime | None = None) -> dict | None:
    """The plan for the first free stretch on the calendar that fits the whole run with every
    stop open, or the one with the fewest closed. None when no stretch is long enough."""
    from plugins import calendar_control as cal
    now = now or _now()
    first = plan(start, now=now)
    need = max(15, math.ceil(first["minutes"] or _cfg()["stop_min"] * max(1, len(first["stops"]))))
    days = cal.free_by_day(svc, now.date(), now.date() + dt.timedelta(days=BOOK_DAYS - 1), need, per_day=12)
    best, tries, stop = None, 0, time.monotonic() + BOOK_BUDGET_S
    for _, slots in days:
        for a, b in slots:
            at = max(a.replace(tzinfo=None), now + dt.timedelta(minutes=BOOK_NOTICE))
            last = b.replace(tzinfo=None)
            while tries < BOOK_TRIES and time.monotonic() < stop:
                tries += 1
                res = plan(start, now=now, at=at)
                length = dt.timedelta(minutes=res["minutes"] or need)
                if at + length <= last and (best is None or _closed(res) < _closed(best)):
                    best = res
                    if not _closed(res):
                        return best
                at += dt.timedelta(hours=1)
                if at + dt.timedelta(minutes=need) > last:
                    break
    return best


def _drop_booking(svc, now: dt.datetime) -> bool:
    """Take our last errand run off the calendar, unless it has begun or was moved by hand."""
    old = _load().get("booked") or {}
    if not old.get("id") or old.get("start", "") <= now.astimezone().isoformat():
        return False
    try:
        ev = svc.events().get(calendarId="primary", eventId=old["id"]).execute()
        same = dt.datetime.fromisoformat(str((ev.get("start") or {}).get("dateTime")).replace("Z", "+00:00")) \
            == dt.datetime.fromisoformat(old["start"])
        if ev.get("status") == "cancelled" or not same:
            return False
        svc.events().delete(calendarId="primary", eventId=old["id"]).execute()
        return True
    except Exception as e:                                        # already gone
        print(f"[errands] old booking: {e}")
        return False


def _book(p: dict, player) -> str:
    from plugins import _google_auth as gauth, calendar_control as cal
    svc = gauth.service("calendar", "v3") if gauth.libraries_installed() else None
    if svc is None:
        return outcome.failed("errands book", gauth.SETUP_STEPS)
    now = _now()
    start, when = str(p.get("start") or ""), str(p.get("when") or "").strip()
    if not any(e.get("place") for e in open_errands()):
        return outcome.failed("errands book", "none of the open errands has a place to go to")
    replaced = _drop_booking(svc, now)                            # first, or it blocks its own time
    res = plan(start, when, now) if when else best_time(svc, start, now)
    if res is None:
        with _lock:
            data = _load()
            if replaced:
                data["booked"] = {}
                _save(data)
        return outcome.failed("errands book", f"no free stretch long enough in the next {BOOK_DAYS} days",
                              old_booking="removed" if replaced else None)
    stops = res["stops"]
    minutes = math.ceil(res["minutes"] or _cfg()["stop_min"] * len(stops))
    begin = res["start_at"].astimezone()
    n = len(stops)
    text = _plan_text(res, now.date())
    clashes = cal._clashes(svc, begin, begin + dt.timedelta(minutes=minutes)) if when else []
    try:
        ev = cal.insert_event(svc, f"Errand run ({n} stop{'s' if n != 1 else ''})", begin, False, minutes,
                              description=text + "\n\nPlanned by Jarvis", reminder=15)
    except Exception as e:
        return outcome.failed("errands book", f"Google Calendar error: {str(e)[:120]}",
                              old_booking="already removed" if replaced else None)
    if not ev.get("id"):
        return outcome.unverified("errands book", "Google did not return the new event")
    with _lock:
        data = _load()
        data["booked"] = {"id": ev["id"], "start": begin.isoformat()}
        _save(data)
    cal._remember([ev])
    from core.undo import push_undo
    push_undo("the errand run on the calendar",
              lambda: svc.events().delete(calendarId="primary", eventId=ev["id"]).execute() and "")
    _show(player, "ERRAND RUN — ON THE CALENDAR", text)
    warn = _warnings(res, now.date())
    out = outcome.done("errands book", when=cal._event_when(ev), minutes=minutes, stops=n,
                       order=" > ".join(r["errand"]["place"] for r in stops), warnings="; ".join(warn[:3]) or None,
                       replaced="the earlier errand run" if replaced else None, clashes=len(clashes) or None,
                       reminder="15 min before", note=res["note"] or None, undo="say 'undo'")
    return cal._with_clashes(out, clashes)


# ── Briefing and phone HUD ────────────────────────────────────────────────────

def briefing_lines(today: dt.date | None = None) -> list[str]:
    """Overdue and due-today errands, most urgent first, at most 3 lines."""
    try:
        today = today or _now().date()
        out = []
        for e in sorted(open_errands(), key=_sort_key):
            d = _due(e)
            if not d or d > today:
                continue
            where = f" ({e['place']})" if e.get("place") else ""
            out.append(("Overdue errand: " if d < today else "Errand due today: ") + e["text"] + where)
            if len(out) == 3:
                break
        return out
    except Exception as e:
        print(f"[errands] briefing: {e}")
        return []


def mission_line(today: dt.date | None = None) -> list[str]:
    """['Errands · 4 open · 1 due today'], or [] when there are none."""
    try:
        today = today or _now().date()
        errs = open_errands()
        if not errs:
            return []
        parts = [f"Errands · {len(errs)} open"]
        over = sum(1 for e in errs if _due(e) and _due(e) < today)
        tod = sum(1 for e in errs if _due(e) == today)
        if over:
            parts.append(f"{over} overdue")
        if tod:
            parts.append(f"{tod} due today")
        return [" · ".join(parts)]
    except Exception as e:
        print(f"[errands] mission: {e}")
        return []


# ── Tool ──────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "errands",
    "description": (
        "Errands the user has to run in person at a place (post office, NTUC, bank, pharmacy, "
        "dry cleaner, pick up a parcel), with optional opening hours and due date, and planning them "
        "into one efficient route. Actions: add (pass the user's sentence as text, e.g. 'buy stamps at "
        "the post office before Friday'), list, done, remove, plan ('plan my errands for this "
        "afternoon' — orders stops by distance and checks each will be open on arrival), book (puts the run on the "
        "calendar, in the first free stretch when everything is open unless a time is given), near "
        "('I'm going to Jurong Point, anything I can do there?'), clear_done. Not for shopping prices "
        "or deals (use the price tools), and not for general to-dos with no place unless the user "
        "calls it an errand."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "enum": ["add", "list", "done", "remove", "plan", "book", "near", "clear_done"]},
            "text": {"type": "STRING", "description": "For add: the errand in the user's words, place and date included"},
            "place": {"type": "STRING", "description": "For add: where (optional). For near: where the user is going"},
            "hours": {"type": "STRING", "description": "For add: opening hours if given, e.g. 'Mon-Fri 08:30-17:00'"},
            "due": {"type": "STRING", "description": "For add: due date if given, e.g. 'Friday', '2026-12-18'"},
            "priority": {"type": "STRING", "enum": ["high", "normal", "low"]},
            "query": {"type": "STRING", "description": "For done/remove: words from the errand"},
            "start": {"type": "STRING", "description": "For plan/book: start place; empty = home from settings"},
            "when": {"type": "STRING", "description": "For plan/book: start time, e.g. 'this afternoon', '3pm', 'tomorrow morning'"},
        },
        "required": ["action"],
    },
    "brief": "Errands with places and opening hours, planned into one efficient route.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "ERRANDS",
    "fields": [
        {"key": "home", "label": "Start errand runs from (address or area)", "type": "text",
         "placeholder": "Clementi MRT"},
        {"key": "country", "label": "Look places up in country (2-letter code)", "type": "text",
         "placeholder": "sg", "default": "sg"},
        {"key": "speed_kmh", "label": "Average travel speed, km/h", "type": "text", "placeholder": "25",
         "default": "25"},
        {"key": "stop_min", "label": "Minutes spent at each stop", "type": "text", "placeholder": "12",
         "default": "12"},
    ],
}


def _show(player, title: str, text: str) -> None:
    store.show(player, title, text)


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        action = str(p.get("action") or "list").strip().lower()
        query = str(p.get("query") or "").strip()
        today = _now().date()
        if action == "add":
            text = str(p.get("text") or query or "").strip()
            if not text:
                return outcome.ask("add errand", "What's the errand, and where?")
            rec = add(text=text, place=str(p.get("place") or ""), hours=str(p.get("hours") or ""),
                      due=str(p.get("due") or ""), priority=str(p.get("priority") or ""))
            return outcome.done("added errand", errand=rec["text"], place=rec["place"] or "anywhere",
                                due=rec["due"] or None, hours=rec["hours"] or None,
                                open=len(open_errands()))
        if action == "list":
            errs = sorted(open_errands(), key=_sort_key)
            if not errs:
                return outcome.done("listed errands", errands="none open")
            placed = [e for e in errs if e.get("place")]
            text = "\n".join(_label(e, today) for e in placed)
            rest = [e for e in errs if not e.get("place")]
            if rest:
                text += ("\n\n" if placed else "") + "Anywhere / online:\n" + "\n".join("• " + _label(e, today) for e in rest)
            _show(player, "ERRANDS", text)
            due = sum(1 for e in errs if _due(e) and _due(e) <= today)
            return outcome.done("listed errands", count=len(errs), due_today_or_overdue=due,
                                errands="; ".join(_label(e, today) for e in errs[:6]))
        if action in ("done", "remove"):
            if not query:
                return outcome.ask(f"errand {action}", "Which errand?")
            with _lock:
                data = _load()
                rec, hits = _pick(data, query, include_done=(action == "remove"))
                if rec is None:
                    if not hits:
                        return outcome.failed(f"errand {action}", f"no open errand matches '{query}'")
                    return outcome.ask(f"errand {action}", "Which one: " + "; ".join(e["text"] for e in hits[:4]) + "?")
                if action == "done":
                    for e in data["errands"]:
                        if e["id"] == rec["id"]:
                            e["done"] = True
                            e["done_at"] = _now().isoformat(timespec="minutes")
                else:
                    data["errands"] = [e for e in data["errands"] if e["id"] != rec["id"]]
                _save(data)
            return outcome.done("errand ticked off" if action == "done" else "removed errand",
                                errand=rec["text"], still_open=len(open_errands()))
        if action == "clear_done":
            with _lock:
                data = _load()
                n = sum(1 for e in data["errands"] if e.get("done"))
                data["errands"] = [e for e in data["errands"] if not e.get("done")]
                _save(data)
            return outcome.done("cleared finished errands", removed=n)
        if action == "plan":
            if not open_errands():
                return outcome.done("planned errands", errands="none open")
            res = plan(str(p.get("start") or ""), str(p.get("when") or p.get("text") or ""))
            text = _plan_text(res, today)
            _show(player, "ERRAND RUN", text)
            stops = res["stops"]
            warn = _warnings(res, today)
            if not stops:
                return outcome.done("planned errands", stops=0, anywhere="; ".join(e["text"] for e in res["anywhere"]),
                                    note="none of the errands has a place, so there is no route")
            first = stops[0]["errand"]
            summary = (f"{len(stops)} stop{'s' if len(stops) != 1 else ''}"
                       + (f", about {res['km']:.1f} km and {_dur(res['minutes'])}" if res["routed"] else "")
                       + f", starting {res['start_at'].strftime('%H:%M')} with {first['text']} at {first['place']}")
            return outcome.done("planned errands", summary=summary,
                                order=" > ".join(r["errand"]["place"] for r in stops),
                                warnings="; ".join(warn[:3]) or None,
                                anywhere=len(res["anywhere"]) or None,
                                note=res["note"] or None, shown_on_screen=player is not None)
        if action == "book":
            return _book(p, player)
        if action == "near":
            place = str(p.get("place") or query or p.get("text") or "").strip()
            if not place:
                return outcome.ask("errands near", "Where are you going?")
            hits, located = near(place)
            if not hits:
                return outcome.done("errands near", place=place, errands="none within 1.5 km",
                                    note=None if located else "couldn't locate that place; matched names only")
            lines = [_label(e, today) + (f"  ({km:.1f} km)" if km is not None else "") for e, km in hits]
            _show(player, f"ERRANDS NEAR {place.upper()}"[:48], "\n".join(lines))
            return outcome.done("errands near", place=place, count=len(hits),
                                errands="; ".join(e["text"] + (f" at {e['place']}") for e, _ in hits[:5]),
                                note=None if located else "couldn't locate that place; matched names only")
        return outcome.failed("errands", f"unknown action {action}")
    except ValueError as e:
        return outcome.failed("errands", str(e))
    except Exception as e:
        print(f"[errands] {type(e).__name__}: {e}")
        return outcome.failed("errands", f"internal error: {e}")
