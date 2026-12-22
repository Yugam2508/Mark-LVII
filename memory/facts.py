"""
memory/facts.py — what makes two stored facts "the same thing", and which one is true now.

THE PROBLEM
    A fact was filed under whatever key the model thought of that day. "city: Delft" stayed when
    "lives_in: Singapore" arrived; "favourite_color" and "favorite_colour" lived side by side;
    and when a key WAS reused, the old value was gone for good, so "where did I live before?"
    had no answer and a wrong overwrite could not be seen, let alone undone.

WHAT THIS DOES
    resolve()   which stored key a new fact belongs to: the same key in another spelling, a
                strict synonym (lives_in -> city), or the same statement filed under another name
    put()       writes it there. The value it replaces moves into the entry's "was" list
    merge_entries()   two computers changed the same fact: the newer one counts, the other is kept
                in "was" (plugins/device_sync.py)

THE ENTRY   {"value": str, "updated": "YYYY-MM-DD", "source"?: "auto" | "phone" | "user",
             "at"?: epoch seconds of the change, "was"?: [{"value": str, "until": "YYYY-MM-DD"}]}
    "at" and "was" are additions. The phone app and older versions of Jarvis read value, updated
    and source, and carry on without the other two.

Plain functions on dicts: no files, no other Jarvis module, so the cloud server can use it too.
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import re
import time
from functools import lru_cache

CATEGORIES = ("core_self", "core_user", "identity", "preferences", "projects", "relationships",
              "wishes", "notes")
MAX_WAS = 4

# Strict synonyms only: words that can never mean two different things about one person.
# (home_city may be where you grew up, role and preferred_name have their own meaning: left alone.)
ALIASES = {
    "city": ("lives_in", "current_city", "city_of_residence", "living_in", "residence_city"),
    "birthday": ("dob", "date_of_birth", "birth_date", "birthdate"),
    "job": ("occupation", "profession", "current_job", "job_title"),
}
_CANON = {a: k for k, group in ALIASES.items() for a in (*group, k)}

_CATEGORY_WORDS = {
    "identity": ("personal", "personal_info", "profile", "about", "user"),
    "preferences": ("preference", "hobbies", "hobby", "likes", "interests", "food", "habits"),
    "projects": ("project", "goals", "goal", "work"),
    "relationships": ("relationship", "family", "friends", "people", "contacts", "pets"),
    "wishes": ("wish", "plans", "travel", "future"),
}

_SPELLING = {"favourite": "favorite", "colour": "color", "programme": "program", "organisation": "organization",
             "centre": "center", "grey": "gray", "theatre": "theater", "mum": "mother", "mom": "mother",
             "dad": "father", "uni": "university", "bday": "birthday"}
_KEY_FILLER = {"the", "my", "user", "users", "is", "a", "an", "of", "s"}
_TOKEN = re.compile(r"[^\W_]+")


# ── words ─────────────────────────────────────────────────────────────────────
def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _word(w: str) -> str:
    w = _singular(_SPELLING.get(w, w))
    return _SPELLING.get(w, w)


@lru_cache(maxsize=20000)
def tokens(text: str) -> tuple[str, ...]:
    """The words of a text in one spelling and in the singular, numbers included."""
    return tuple(_word(w) for w in _TOKEN.findall((text or "").lower()))


def clean_key(key: str) -> str:
    return "_".join(_TOKEN.findall(str(key or "").lower()))[:60].strip("_")


def _signature(key: str) -> tuple[str, ...]:
    words = tokens(key)
    return tuple(sorted(w for w in words if w not in _KEY_FILLER)) or words


def category_for(name: str) -> str:
    """A fact category for whatever the model called it; 'notes' when it fits none."""
    c = clean_key(name)
    if c in CATEGORIES:
        return c
    return next((cat for cat, words in _CATEGORY_WORDS.items() if c in words), "notes")


# ── is it the same fact? ──────────────────────────────────────────────────────
_SMALL = {"a", "an", "the", "is", "are", "and", "to", "of", "in", "on", "at", "for", "with", "very", "really"}


def value_of(entry) -> str:
    if isinstance(entry, dict):
        return str(entry.get("value", "") or "").strip()
    return str(entry or "").strip()


def _content(text: str) -> set[str]:
    return {w for w in tokens(text) if w not in _SMALL}


def same_statement(cat: str, key_a: str, val_a: str, key_b: str, val_b: str) -> bool:
    """Do two entries of one category say the same thing about the same subject?

    Strict on purpose, because the answer removes one of them. Ayse and Wei both living in Delft
    are two facts, and so are tea in the morning and tea in the evening."""
    a, b = _content(val_a), _content(val_b)
    if not a or not b:
        return False
    ka, kb = tokens(key_a), tokens(key_b)
    if not ka or not kb or (cat == "relationships" and ka[0] != kb[0]):
        return False
    sa, sb = set(_signature(key_a)), set(_signature(key_b))
    if not (sa <= sb or sb <= sa):
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < 3:
        return False
    odd = a ^ b                 # a different number, name or "not" makes it a different statement
    if any(w.isdigit() or w in {"not", "no", "never", "longer", "hate", "dislike", "stopped", "quit"} for w in odd):
        return False
    return (a <= b or b <= a) and len(a & b) / len(a | b) >= 0.75


def resolve(memory: dict, cat: str, key: str, value: str = "") -> tuple[str, str]:
    """Where a fact belongs: (category, key) of the entry it is about, or a clean new key."""
    k = clean_key(key)
    if not k:
        return cat, str(key)
    if k in _CANON and cat in ("identity", "notes"):
        return "identity", _CANON[k]
    box = memory.get(cat) or {}
    if key in box:
        return cat, key
    if k in box:
        return cat, k
    sig = _signature(k)
    same = [o for o in box if _signature(o) == sig]
    if same:
        return cat, max(same, key=lambda o: stamp(box[o]))
    if value and not cat.startswith("core_"):
        for o, e in box.items():
            if same_statement(cat, k, value, o, value_of(e)):
                return cat, o
    return cat, k


# ── writing it ────────────────────────────────────────────────────────────────
def _day(text) -> str:
    """The YYYY-MM-DD at the start of a date, or '' when there is none."""
    try:
        return dt.date.fromisoformat(str(text or "")[:10]).isoformat()
    except ValueError:
        return ""


def stamp(entry) -> tuple[str, float]:
    """When an entry last changed, for ordering. 'at' only splits changes of one day."""
    if not isinstance(entry, dict):
        return "", 0.0
    try:
        at = float(entry.get("at") or 0)
    except (TypeError, ValueError):
        at = 0.0
    return _day(entry.get("updated")), at


def was(entry) -> list[dict]:
    """Earlier values, newest first."""
    rows = entry.get("was") if isinstance(entry, dict) else None
    return [r for r in rows if isinstance(r, dict) and value_of(r)] if isinstance(rows, list) else []


def _with_was(entry: dict, rows: list[dict]) -> None:
    """Set entry['was'] from rows: no repeats, nothing the present value already says."""
    now, seen, kept = set(tokens(value_of(entry))), set(), []
    for r in sorted(rows, key=lambda r: str(r.get("until", "")), reverse=True):
        t = tokens(value_of(r))
        if t in seen or set(t) <= now:
            continue
        seen.add(t)
        kept.append({"value": value_of(r), "until": _day(r.get("until"))})
    if kept:
        entry["was"] = kept[:MAX_WAS]
    else:
        entry.pop("was", None)


def put(memory: dict, cat: str, key: str, value: str, source: str = "", when: str = "",
        at: float = 0) -> dict:
    """Store one fact. Returns {"category", "key", "changed", "replaced"}.

    `when` is the day it was said (and `at` the second), when that was not now: a phone that was
    out of reach. A fact
    older than the stored one goes into its history instead of on top of it. A fact Jarvis worked
    out by himself never replaces one the user stated the same day."""
    cat, key = resolve(memory, cat, key, value)
    out = {"category": cat, "key": key, "changed": False, "replaced": ""}
    box = memory.get(cat)
    if not isinstance(box, dict):
        box = memory[cat] = {}
    today = dt.date.today().isoformat()
    day = min(_day(when) or today, today)
    old = box.get(key)
    old_value, (old_day, old_at) = value_of(old), stamp(old)
    now = time.time()
    at = min(float(at), now) if at else now if day == today else 0.0

    if old_value and old_value == value:
        if not isinstance(old, dict):
            old = box[key] = {"value": old_value, "updated": ""}
        if day > old_day:                              # said again: it is still true
            old["updated"], out["changed"] = day, True
        if source != "auto" and old.get("source") == "auto":
            old.pop("source")                          # learnt first, now stated
            out["changed"] = True
        return out

    if old_value and source == "auto" and old_day == today and \
            not (isinstance(old, dict) and old.get("source") == "auto"):
        return out
    if old_value and (day < old_day or (day == old_day and at and old_at and int(at) < int(old_at))):
        entry = old if isinstance(old, dict) else {"value": old_value}
        before = was(entry)
        _with_was(entry, before + [{"value": value, "until": old_day}])
        box[key], out["changed"] = entry, was(entry) != before
        return out

    entry = {"value": value, "updated": day}
    if at:
        entry["at"] = int(at)
    if source:
        entry["source"] = source
    past = was(old)
    if old_value:
        past.append({"value": old_value, "until": day})
        out["replaced"] = old_value
    if cat == "identity":                              # the same thing under its other names
        for other in ALIASES.get(key, ()):
            if other in box:
                gone = box.pop(other)
                past += was(gone) + [{"value": value_of(gone), "until": day}]
                out["replaced"] = out["replaced"] or value_of(gone)
    else:                                              # two devices each spelled the key their own way
        sig = _signature(key)
        for other in [o for o in box if o != key and _signature(o) == sig]:
            gone = box.pop(other)
            past += was(gone) + [{"value": value_of(gone), "until": day}]
            out["replaced"] = out["replaced"] or value_of(gone)
    _with_was(entry, past)
    box[key], out["changed"] = entry, True
    return out


def merge_entries(base, ours, theirs):
    """One fact, changed on two computers since they last agreed. `base` may be None."""
    if not (isinstance(ours, dict) and isinstance(theirs, dict)):
        return ours
    vb, vo, vt = value_of(base), value_of(ours), value_of(theirs)
    if vo == vt:
        win, lose = (theirs, ours) if stamp(theirs) > stamp(ours) else (ours, theirs)
    elif vb and vo == vb:                              # we only said it again; they changed it
        win, lose = theirs, ours
    elif vb and vt == vb:
        win, lose = ours, theirs
    else:
        win, lose = (theirs, ours) if stamp(theirs) > stamp(ours) else (ours, theirs)
    out = dict(win)
    past = was(win) + was(lose)
    if vo != vt:
        past.append({"value": value_of(lose), "until": stamp(win)[0]})
    _with_was(out, past)
    return out


def current(memory: dict, cat: str, key: str) -> bool:
    """False when another entry for the same thing (city / lives_in) is newer than this one."""
    canon = _CANON.get(key) if cat == "identity" else None
    if not canon:
        return True
    box = memory.get("identity") or {}
    mine = (*stamp(box.get(key)), key == canon)
    return not any(o != key and value_of(box.get(o)) and (*stamp(box[o]), o == canon) > mine
                   for o in (canon, *ALIASES[canon]))


# ── dates inside a fact ───────────────────────────────────────────────────────
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MON = r"(" + "|".join(_MONTHS) + r")[a-z]*\.?"
_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?\s+" + _MON + r",?\s+(20\d\d)\b", re.I)
_MDY = re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b", re.I)
_MY = re.compile(r"\b" + _MON + r",?\s+(20\d\d)\b", re.I)
_Y = re.compile(r"\b(?:in|by|before)\s+(20\d\d)\b", re.I)


def last_date(text: str) -> dt.date | None:
    """The latest day a text names, counting a bare month or year as its last day."""
    found = []

    def add(y, m, d):
        try:
            found.append(dt.date(int(y), int(m), int(d)))
        except ValueError:
            pass
    for y, m, d in _ISO.findall(text):
        add(y, m, d)
    for d, m, y in _DMY.findall(text):
        add(y, _MONTHS[m.lower()], d)
    for m, d, y in _MDY.findall(text):
        add(y, _MONTHS[m.lower()], d)
    if not found:
        for m, y in _MY.findall(text):
            mo = _MONTHS[m.lower()]
            add(y, mo, calendar.monthrange(int(y), mo)[1])
    if not found:
        for y in _Y.findall(text):
            add(y, 12, 31)
    return max(found, default=None)


# ── the forget list ───────────────────────────────────────────────────────────
_SALT = "jarvis-forget-v1:"


def tombstone(term: str) -> str:
    return hashlib.sha256((_SALT + term.strip().lower()).encode("utf-8")).hexdigest()[:16]


def drop_forgotten(entry, key: str, stones) -> None:
    """Take earlier values out of an entry that the user asked to forget (on another computer)."""
    left = [r for r in was(entry) if tombstone(f"fact:{key}={value_of(r)}") not in stones]
    if isinstance(entry, dict) and "was" in entry:
        entry["was"] = left
        if not left:
            entry.pop("was")


def all_of(words) -> str:
    """The forget-list term for words that are only blocked when all of them appear."""
    return "all:" + " ".join(sorted(words))


def unblock(stones, key: str) -> bool:
    """The user filled this key again themselves, so it may be learnt about again. A single
    blocked word (a name) stays blocked."""
    if not isinstance(stones, dict):
        return False
    words = _TOKEN.findall(key.lower())
    terms = [f"key:{key.lower()}"] + ([" ".join(words), all_of(words)] if len(words) > 1 else [])
    return any([stones.pop(tombstone(t), None) is not None for t in terms])


# ── finding ───────────────────────────────────────────────────────────────────
_ASKING = {"the", "a", "an", "is", "are", "was", "were", "am", "be", "been", "do", "does", "did", "have", "has",
           "had", "i", "me", "my", "mine", "you", "your", "we", "our", "he", "she", "they", "it", "his", "her",
           "their", "him", "them", "what", "whats", "who", "whos", "where", "when", "which", "why", "how", "that",
           "this", "these", "those", "of", "to", "in", "on", "at", "for", "with", "from", "by", "and", "or", "not",
           "about", "tell", "told", "said", "say", "remember", "know", "remind", "can", "could", "will", "would",
           "should", "please", "again", "before", "now", "any", "some", "s", "t", "re", "ve", "ll", "m", "d", "so",
           "there", "if", "as", "just", "also", "thing", "anything", "everything", "something", "user", "used"}
_ASKING |= {_singular(w) for w in _ASKING}

# Words that ask for the same thing. A match through one counts half.
_CONCEPTS = [
    ("live", "living", "home", "stay", "move", "moved", "city", "address"),
    ("work", "working", "job", "company", "employer", "career", "colleague"),
    ("study", "studying", "school", "university", "college", "degree", "course"),
    ("born", "birthday", "age", "old"),
    ("eat", "food", "meal", "dinner", "lunch", "restaurant", "diet", "cuisine", "allergy", "allergic", "vegetarian"),
    ("drink", "coffee", "tea"),
    ("mother", "mama", "parent"), ("father", "papa", "parent"), ("sister", "sibling"), ("brother", "sibling"),
    ("wife", "husband", "spouse", "partner", "girlfriend", "boyfriend"),
    ("hobby", "into", "enjoy", "like", "love", "interest", "favorite", "fan"),
    ("gift", "present", "like", "love", "birthday"),
    ("called", "name", "named"), ("trip", "travel", "visit", "holiday", "vacation", "flight"),
    ("song", "music", "band", "artist"), ("movie", "film", "show"),
    ("exercise", "gym", "workout", "run", "running", "sport"), ("buy", "purchase", "want"),
]
_NEAR: dict[str, set[str]] = {}
for _group in _CONCEPTS:
    for _w in _group:
        _NEAR.setdefault(_w, set()).update(set(_group) - {_w})


def query_words(query: str) -> list[str]:
    """The words of a question that say what it is about."""
    return [w for w in dict.fromkeys(tokens(query)) if w not in _ASKING and (len(w) > 1 or not w.isascii())]


def _hit(w: str, words) -> float:
    if w in words:
        return 1.0
    if not w.isascii():                                # no spaces between words in many scripts
        return 0.8 if any(w in o or (len(o) > 1 and o in w) for o in words) else 0.0
    if len(w) >= 4 and any(len(o) >= 4 and (o.startswith(w) or w.startswith(o)) for o in words):
        return 0.7
    return 0.0


def match(words: list[str], cat: str, key: str, value: str, history: str = "") -> float:
    """How well a fact answers a question by its words. A key word counts double a value word."""
    k, v, h, total = tokens(key), tokens(value), tokens(history), 0.0
    for w in words:
        got = 6 * _hit(w, k) + 3 * _hit(w, v) + (1.5 * _hit(w, h) if h else 0) + (1 if _hit(w, (cat, _singular(cat))) else 0)
        if not got:
            near = _NEAR.get(w, ())
            got = 3.0 if any(n in k for n in near) else 1.5 if any(n in v for n in near) else 0
        total += got
    if words and set(words) == set(k):
        total += 4
    return total
