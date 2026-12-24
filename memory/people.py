"""
memory/people.py — the people in the user's life: one answer about each, kept private.

THE PROBLEM
    What Jarvis knew about Priya was in six places: a stored fact, the keep-in-touch list, her birthday, a
    promise, the notes of a meeting, a line of conversation. "Tell me about Priya before I see her" found one
    of them. And the lists lay in readable files in a cloud folder, where "forget everything about Priya"
    never looked.

WHAT THIS DOES
    card(name)      how you know them, what was last talked about, promises and loans both ways, dates, gift
                    ideas. Only what the user told Jarvis or asked it to keep; nothing is looked up.
    heard(lines)    "I called Aarav yesterday" counts as a catch-up with someone on the keep-in-touch list
    matching/erase  the part of "forget X" (memory/recall.py) that covers these lists

WHERE IT IS KEPT
    The lists (FILES) are records in the hidden memory category "people", one per person, date, promise, gift
    or loan, so the sync carries them encrypted and merges them one by one. plugins/_life_store.py sends their
    names here, so the plugins that own them still just load and save a list.

    The computers aren't updated all at once, and one that isn't knows only the files in "JARVIS Life". So the
    lists stay files until this computer syncs with a passphrase AND every computer seen in the last SEEN_DAYS has
    said that it can do this too (announced(), waiting_for()). Then the first load moves a file in, and the file goes
    once every record of it is in the encrypted shared copy. A file that an old computer writes after that is
    merged: only what is new in it, compared with the files before, counts. Without a passphrase the category never leaves
    this computer (plugins/device_sync.py).

THE PHONE
    for_phone() and from_phone() are its share of this (core/phone_brain.py). The app works out the same card by
    itself (PeopleBook.kt); both sides run core/people_cases.json, so change them together.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import time

from core.names import is_word
from memory import facts, memory_manager as mm

CATEGORY = "people"
MAX_NOTES = 30
# file: (kind, the list or dict in it that holds the records, the field that names the person)
FILES = {
    "Keep In Touch.json": ("touch", "people", "name"),
    "Important Dates.json": ("date", "dates", "person"),
    "Promises.json": ("promise", "items", "who"),
    "Gift Ideas.json": ("gift", "items", "person"),
    "Lent and Owed.json": ("lent", "items", "person"),
}
MEETINGS = "Meetings.json"
READY = "ready:"                  # "ready:<computer>": it keeps the lists in the memory too
SEEN_DAYS = 60


# ── the lists, as records in the memory ───────────────────────────────────────
class Loaded(dict):
    """A list as it was read. save() writes only what differs from `seen`, so a record that the sync
    brought in between is neither lost nor undone."""
    seen: dict[str, str] = {}


def _dump(rec) -> str:
    return json.dumps(rec, sort_keys=True, ensure_ascii=False)


def _records(name: str, data: dict) -> dict[str, dict]:
    kind, box, who = FILES[name]
    out = {}
    items = data.get(box)
    if isinstance(items, dict):
        out = {f"{kind}:{str(k).lower()}": {who: k, **v} for k, v in items.items() if isinstance(v, dict)}
    else:
        for r in items or []:
            if isinstance(r, dict):
                out[f"{kind}:{r.get('id') or hashlib.sha1(_dump(r).encode()).hexdigest()[:8]}"] = r
    rest = {k: v for k, v in data.items() if k != box}
    if any(rest.values()):
        out[f"{kind}:_"] = rest
    return out


def _of_kind(memory: dict, kind: str) -> dict[str, dict]:
    return {k: e for k, e in (memory.get(CATEGORY) or {}).items()
            if k.startswith(kind + ":") and isinstance(e, dict) and isinstance(e.get("data"), dict)}


def _entry(rec: dict, who: str, n: int) -> dict:
    """`n` keeps the order in which things were added on one day."""
    return {"n": n, "value": str(rec.get(who) or "-")[:80], "updated": dt.date.today().isoformat(), "at": int(time.time()),
            "data": json.loads(json.dumps(rec))}


def _sealed() -> bool:
    """Does this computer sync with everything encrypted?"""
    try:
        from core import vault
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("device_sync", "enabled", False)
                    and str(get_plugin_setting("device_sync", "passphrase", "") or "") and vault.available())
    except Exception:
        return False


def _me() -> str:
    from core import handoff
    return handoff._safe(handoff.device_name())


def announced(memory: dict) -> dict:
    """`memory` with word that this computer can keep the lists in it. The sync sends that along; once a round has
    gone through it is in the memory here as well, and by then the other computers are known too."""
    box = memory.get(CATEGORY) or {}
    if READY + _me() in box:
        return memory
    return {**memory, CATEGORY: {**box, READY + _me(): {**_entry({"v": 1}, "", 0), "value": "ready"}}}


def waiting_for(memory: dict | None = None) -> list[str]:
    """Computers in use that may still know only the files."""
    from core import handoff
    from memory import episodes
    since = time.time() - SEEN_DAYS * 86400
    day = dt.date.fromtimestamp(since).isoformat()
    seen = {handoff._safe(str(e["device"])) for e in episodes.all_episodes() if e.get("device") and e["day"] >= day}
    for p in (handoff._folder() or mm.BASE_DIR / "-").glob(f"{handoff._PREFIX}*.json"):
        try:
            at = float(json.loads(p.read_text(encoding="utf-8"))["at"])
        except (OSError, ValueError, KeyError, TypeError):
            at = time.time()                            # can't tell: wait
        if at >= since:
            seen.add(p.stem[len(handoff._PREFIX):])
    ready = {k[len(READY):] for k in (memory or mm.load_memory()).get(CATEGORY) or {} if k.startswith(READY)}
    return sorted(seen - ready - {_me(), "phone"})


def held_up() -> str:
    """One line for the sync status while the lists still have to stay files; "" otherwise."""
    from plugins import _life_store as store
    try:
        late = waiting_for() if any(not in_memory(n) and store.path(n).exists() for n in FILES) else []
    except OSError:
        return ""
    return (f" Your promises, birthdays, gift ideas and loans stay in the JARVIS Life folder until Jarvis is updated on "
            f"{' and '.join(late)} too; then they move into the encrypted memory.") if late else ""


def in_memory(name: str) -> bool:
    """Is this list kept in the memory rather than in a file?"""
    if name not in FILES:
        return False
    memory = mm.load_memory()
    box = memory.get(CATEGORY) or {}
    if any(not k.startswith(READY) for k in box):
        return True
    return _sealed() and READY + _me() in box and not waiting_for(memory)


def load(name: str, default: dict) -> dict:
    kind, box, who = FILES[name]
    entries = _of_kind(mm.load_memory(), kind)
    out = Loaded(json.loads(json.dumps(default)))
    rows = sorted((r for r in entries.items() if r[0] != f"{kind}:_"),
                  key=lambda r: (str(r[1]["data"].get("made") or r[1]["data"].get("added") or r[1]["data"].get("date") or ""),
                                 r[1].get("n") or 0, r[0]))
    rows = [json.loads(json.dumps(e["data"])) for _k, e in rows]
    if kind == "touch":
        out[box] = {r.pop(who): r for r in rows if r.get(who)}
    else:
        out[box] = rows
    out.update(json.loads(json.dumps((entries.get(f"{kind}:_") or {}).get("data") or {})))
    out.seen = {k: _dump(e["data"]) for k, e in entries.items()}
    return out


def save(name: str, data: dict) -> None:
    kind, _box, who = FILES[name]
    recs = _records(name, data)
    with mm._rmw_lock:
        memory = mm.load_memory()
        box = memory.setdefault(CATEGORY, {})
        have = {k: _dump(e["data"]) for k, e in _of_kind(memory, kind).items()}
        seen = data.seen if isinstance(data, Loaded) else have
        changed = False
        for n, (k, rec) in enumerate(recs.items()):
            if _dump(rec) not in (seen.get(k), have.get(k)):
                box[k], changed = _entry(rec, who, n), True
        for k in set(seen) - set(recs):
            changed = box.pop(k, None) is not None or changed
        if changed:
            mm.save_memory(memory)
    if isinstance(data, Loaded):
        data.seen = {k: _dump(r) for k, r in recs.items()}


def merge_entries(base, ours: dict, theirs: dict) -> dict:
    """Two computers changed one record: the newer counts, but catch-ups logged on both are all kept."""
    new, old = (ours, theirs) if facts.stamp(ours) >= facts.stamp(theirs) else (theirs, ours)
    a, b = new.get("data"), old.get("data")
    if not isinstance(a, dict) or not isinstance(b, dict):
        return new
    out = json.loads(json.dumps(new))
    if isinstance(a.get("notes"), list) and isinstance(b.get("notes"), list):
        was = [_dump(n) for n in ((base or {}).get("data") or {}).get("notes") or []]
        one, two = [_dump(n) for n in a["notes"]], [_dump(n) for n in b["notes"]]
        # taken out on one side: gone
        kept = [n for n in dict.fromkeys(one + two) if n not in was or (n in one and n in two)]
        out["data"]["notes"] = sorted(map(json.loads, kept), key=lambda n: str(n.get("date")))[-MAX_NOTES:]
    if a.get("last") or b.get("last"):
        out["data"]["last"] = max(str(a.get("last") or ""), str(b.get("last") or ""))
    return out


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _is_shared(keys, box: dict) -> bool:
    """Are these records in the encrypted copy that the computers share? Then losing this one loses nothing."""
    from plugins import device_sync
    there = (device_sync._load_base().get("memory") or {}).get(CATEGORY) or {}
    return _sealed() and all(k in there for k in keys if k in box)


def _mark(memory: dict, kind: str, text: str, recs: dict) -> None:
    before = ((memory[CATEGORY].get(f"moved:{kind}") or {}).get("data") or {}).get("recs") or {}
    memory[CATEGORY][f"moved:{kind}"] = {**_entry({"file": _hash(text), "recs": {**before, **{k: _hash(_dump(r)) for k, r in recs.items()}}}, "", 0),
                                         "value": "moved"}


def move_in(name: str, path) -> None:
    """Take the records of a readable file into the memory, then remove the file. Hold the store's lock."""
    if not path.exists():
        return
    from memory import recall
    try:
        text, written = path.read_text(encoding="utf-8"), path.stat().st_mtime
        data = json.loads(text)
    except (OSError, ValueError):
        return                                          # the cloud folder is busy with it: next time
    if not isinstance(data, dict):
        return
    kind, _box, who = FILES[name]
    recs = _records(name, data)
    with mm._rmw_lock:
        memory = mm.load_memory()
        box = memory.setdefault(CATEGORY, {})
        last = (box.get(f"moved:{kind}") or {}).get("data") or {}
        if last.get("file") != _hash(text):
            before = last.get("recs") or {}
            for n, (k, rec) in enumerate(recs.items()):
                if before.get(k) == _hash(_dump(rec)):  # as in an earlier file: what was done here since counts
                    continue
                if recall.is_forgotten(memory, "", " ".join(_texts(rec)), said_at=written):
                    continue
                new = {**_entry(rec, who, n), "at": int(written), "updated": dt.date.fromtimestamp(written).isoformat()}
                if isinstance(box.get(k), dict):
                    old = box[k].get("data") or {}
                    new = merge_entries(None, box[k], new)
                    # a computer that saw no file began a new one, without who they are
                    new["data"] = {**{f: old[f] for f in ("about", "added") if f in old}, **new["data"]}
                box[k] = new
            _mark(memory, kind, text, recs)
            wanted = dict(box)
            mm.save_memory(memory)
            if (mm.load_memory().get(CATEGORY) or {}) != wanted:
                raise OSError(f"{name} did not fit into the memory; the file stays")
        if not _is_shared(recs, box):
            return                                      # until the next sync the file is the second copy
    try:
        path.unlink()
    except OSError as e:
        print(f"[People] {name} is in the memory now, but the old file could not be removed yet: {e}")


def _rewrite(name: str, path) -> None:
    """Something was forgotten while the old file is still there: bring the file in line."""
    if not (in_memory(name) and path.exists()):
        return
    kind, box, _who = FILES[name]
    data = load(name, {box: {} if kind == "touch" else []})
    text = json.dumps(data, indent=1, ensure_ascii=False)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    with mm._rmw_lock:
        memory = mm.load_memory()
        _mark(memory, kind, text, _records(name, data))
        mm.save_memory(memory)


# ── names ─────────────────────────────────────────────────────────────────────
_TITLES = {"prof", "professor", "dr", "doctor", "mr", "mrs", "ms", "miss", "sir", "madam", "uncle", "aunty", "auntie"}
_FILLER = {"my", "the", "our"}


def _name(text: str) -> tuple[str, ...]:
    words = tuple(w for w in facts.tokens(re.sub(r"['’]s\b", "", str(text or ""))) if w not in _FILLER)
    return tuple(w for w in words if w not in _TITLES) or words


def same(a: str, b: str) -> bool:
    """Can these two be the same person? "Priya" and "Priya Shah" can, "Priya Shah" and "Priya Nair" can't."""
    x, y = set(_name(a)), set(_name(b))
    return bool(x and y) and (x <= y or y <= x)


def _lists() -> dict[str, dict]:
    from plugins import _life_store as store
    return {name: store.load(name, {box: {} if kind == "touch" else []}) for name, (kind, box, _w) in FILES.items()}


def _known(lists: dict) -> list[str]:
    """Every name in the lists, as it was written, the fullest first."""
    names = set(lists["Keep In Touch.json"]["people"])
    for f, (_kind, box, who) in FILES.items():
        if box != "people":
            names |= {str(r.get(who) or "") for r in lists[f][box]}
    return sorted((n for n in names if _name(n)), key=lambda n: (-len(_name(n)), n))


_WHO_KEY = {"relation", "relationship", "who", "is"}


def _relation_of(memory: dict) -> dict[str, str]:
    """{first name: "older sister"} from relationships/<name>_relation."""
    out = {}
    for key, e in (memory.get("relationships") or {}).items():
        toks = facts.tokens(key)
        if toks and (len(toks) == 1 or toks[-1] in _WHO_KEY) and mm._entry_value(e):
            out.setdefault(toks[0], mm._entry_value(e))
    return out


def _aliases(name: str, memory: dict) -> list[str]:
    """`name` and what else the same person is filed under: "my sister" is Ayse, and Ayse is "my sister"."""
    from memory.mentions import _KIN
    asked, out = _name(name), [name]
    for who, relation in _relation_of(memory).items():
        words = set(facts.tokens(relation))
        kin = _KIN & words
        if len(words) > 4 or len(kin) != 1:            # "has a sister in Delft" is about somebody else's
            continue
        if asked == (who,) or asked[:1] == (who,):
            out += kin
        elif len(asked) == 1 and set(asked) == kin:
            out.append(who)
    return out


# ── one person ────────────────────────────────────────────────────────────────
_ASKED = re.compile(r"^(?:hey |ok |okay )?(?:jarvis[, ]+)?(?:tell me|what|who|when|how|where|remind me|do you|forget|show)\b", re.I)


def _spoken() -> list[tuple[str, str, bool]]:
    """(day, words, said here) of the last year: this computer's log, and the highlights of the others."""
    from memory import episodes, recall
    here = episodes._device()
    rows = []
    for day, line in recall._log_lines(365, cap=20000):
        m = re.match(r"\d\d:\d\d\s+(?:You|User)\b[^:]*:\s*(.*)$", line)
        if m:
            rows.append((day, m.group(1), True))
    return rows + [(ep["day"], h, False) for ep in episodes.all_episodes() if ep.get("device") != here for h in ep.get("highlights", [])]


def _said(names: list[str], limit: int = 3, spoken: list | None = None) -> list[tuple[str, str]]:
    """(day, words) in which the user spoke about them, newest first; not the questions they asked."""
    pats = [re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, re.findall(r"[^\W_]+", n))) + r"(?![^\W_])", re.I)
            for n in names if re.search(r"[^\W_]", n)]

    def about(text: str) -> bool:
        return len(text) > 15 and not text.endswith("?") and not _ASKED.match(text) and any(p.search(text) for p in pats)
    rows, own = [], 0
    for day, words, here in _spoken() if spoken is None else spoken:
        if (own < limit or not here) and about(words):
            rows.append((day, words[:220]))
            own += here
    return sorted(dict.fromkeys(rows), key=lambda r: r[0], reverse=True)[:limit]


def _met(names: list[str], limit: int = 2) -> list[tuple[str, str]]:
    from plugins import _life_store as store
    out = []
    for r in store.load(MEETINGS, {"items": []})["items"]:
        if not isinstance(r, dict) or not r.get("date"):
            continue
        said = [s for s in _sentences(r.get("text")) + list(r.get("agreed") or []) if any(_in(n, s) for n in names)]
        mail = any(set(_name(n)) <= set(facts.tokens(p.split("@")[0])) for n in names for p in r.get("people") or [])
        if said or mail or any(_in(n, r.get("title")) for n in names):
            what = "; ".join(dict.fromkeys(said or (r.get("agreed") or [])[:2]))[:240]
            out.append((str(r["date"])[:10], f"{r.get('title') or 'meeting'}" + (f": {what}" if what else "")))
    return sorted(out, reverse=True)[:limit]


def _sentences(text) -> list[str]:
    ends = r"(?<=[.!?;])(?<!\bProf\.)(?<!\bDr\.)(?<!\bMr\.)(?<!\bMrs\.)(?<!\bMs\.)\s+|\n+"
    return [s.strip() for s in re.split(ends, str(text or "")) if s.strip()]


def _in(name: str, text) -> bool:
    have, want = facts.tokens(str(text or "")), _name(name)
    return bool(want) and any(have[i:i + len(want)] == want for i in range(len(have)))


def which(name: str, lists: dict | None = None) -> list[str]:
    """The different people `name` could be: more than one means ask."""
    full: list[str] = []
    for n in _known(lists or _lists()):
        if same(n, name) and not any(same(n, f) for f in full):
            full.append(n)
    return full


def card(name: str, today: dt.date | None = None) -> dict:
    """Everything kept about one person: {"name", "which": [...] when it could be several, "how", "know", "last",
    "yours", "theirs", "dates", "gifts"}, each a list of plain lines. All empty when nothing is known."""
    from memory import mentions
    from memory.mentions import _KIN
    from plugins import important_dates as idates, keep_in_touch as kit, lent_owed, promises
    today = today or dt.date.today()
    out: dict = {"name": name.strip(), "which": [], **{k: [] for k in ("how", "know", "last", "yours", "theirs", "dates", "gifts")}}
    if not _name(name):
        return out
    memory, lists = mm.load_memory(), _lists()
    names = _aliases(name, memory)
    found = which(name, lists)
    if len(found) > 1:
        out["which"] = found
        return out
    if found and len(_name(found[0])) >= len(_name(name)):
        out["name"] = found[0]
        names.append(found[0])
    names = list(dict.fromkeys(n for n in names if _name(n)))

    def theirs(label) -> bool:
        return any(same(label, n) for n in names)

    # how you know them, and what you told Jarvis about them
    firsts = {_name(n)[0] for n in names}
    for cat, key, val in mm._fact_rows(memory):
        toks = facts.tokens(key)
        if is_word(cat, key):                           # how the name is said, not something about them
            continue
        if cat == "relations":
            if any(_in(n, val) for n in names):
                out["how"].append(val.replace(" | ", " "))
        elif cat == "relationships" and toks and toks[0] in firsts:
            (out["how"] if len(toks) == 1 or toks[-1] in _WHO_KEY else out["know"]).append(val)
        elif cat == "relationships" and toks and toks[-1] in _WHO_KEY and not any(_in(n, val) for n in names if not set(_name(n)) <= _KIN):
            continue                                    # who somebody else is: "Tom has a sister" isn't about yours
        elif cat not in ("core_self", "core_user") and any(_in(n, f"{mm._pretty(key)} {val}") for n in names):
            out["know"].append(f"{mm._pretty(key)}: {val}")
    talked = []
    for who, p in lists["Keep In Touch.json"]["people"].items():
        if theirs(who):
            out["how"] += [p["about"]] if p.get("about") else []
            talked += [(n["date"], f"you caught up: {n['text']}") for n in p.get("notes", [])[-3:]]
            if p.get("last") and not any(d == p["last"] for d, _t in talked):
                talked.append((p["last"], "you caught up"))
            if kit.overdue_ratio(p, today) >= 1:
                out["last"].append(f"You wanted to keep in touch {kit._every_text(p.get('every', kit.DEFAULT_EVERY))}, and it's time")

    # what was last talked about
    talked += _met(names) + [(d, f"you said: {t}") for d, t in _said(names)]
    talked.sort(key=lambda r: r[0], reverse=True)
    out["last"] = [f"{d} ({mentions._ago(d, today)}): {t}" for d, t in talked[:5]] + out["last"]

    # promises and loans, both ways
    for i in promises._open(lists["Promises.json"]["items"]):
        if theirs(i["who"]):
            out["yours" if i["dir"] == "mine" else "theirs"].append(promises._fmt(i, today).split(": ", 1)[1])
    said_so = [f for f in mentions.open_followups() if any(_in(n, f"{f.get('value')} {f.get('line')}") for n in names)]
    out["yours"] += [f"{f['value']} (you said so {mentions._ago(f.get('said', ''), today)})" for f in said_so]
    loans = lists["Lent and Owed.json"]["items"]
    for who in dict.fromkeys(i["person"] for i in loans if theirs(i.get("person"))):
        for d, side in (("out", "theirs"), ("in", "yours")):
            out[side] += [ln for ln in lent_owed.summary(loans, who, d).splitlines() if ln not in out[side]]

    # dates and gifts
    recs = [r for r in lists["Important Dates.json"]["dates"] if theirs(r.get("person"))]
    for r in sorted(recs, key=lambda r: idates.next_date(r, today)):
        out["dates"].append(idates._describe(r, today))
        out["know"] += [r["notes"]] if r.get("notes") else []
    for g in lists["Gift Ideas.json"]["items"]:
        if theirs(g.get("person")):
            out["gifts"].append(f"already given: {g['idea']} ({g['given']})" if g.get("given") else g["idea"])
    for k in ("how", "know", "yours", "theirs"):
        out[k] = list(dict.fromkeys(out[k]))[:8]
    return out


_HEADS = (("how", "How you know them"), ("last", "Last talked about"), ("yours", "You promised or owe"),
          ("theirs", "They promised or owe you"), ("dates", "Dates"), ("gifts", "Gift ideas"), ("know", "Also known"))


def empty(c: dict) -> bool:
    return not any(c[k] for k, _h in _HEADS)


def text(c: dict) -> str:
    return "\n".join(f"{h}:\n" + "\n".join(f"  {x}" for x in c[k]) for k, h in _HEADS if c[k])


def in_brief(name: str, today: dt.date | None = None) -> list[str]:
    """The few lines worth knowing right before a meeting: what is open between you, and the last catch-up."""
    c = card(name, today)
    if c["which"]:
        return []
    return ([f"You promised {c['name']}: {x}" for x in c["yours"][:2]] + [f"{c['name']} promised or owes you: {x}" for x in c["theirs"][:2]]
            + [f"{c['name']}, {x}" for x in c["last"][:1] if "you caught up" in x])


# ── what the user mentions in passing ─────────────────────────────────────────
_SPOKE = (r"\bi(?:['’]ve| have)?(?: just| finally| also)* (?:called|phoned|rang|met(?: up)?(?: with)?|visited|"
          r"talked (?:to|with)|spoke (?:to|with)|caught up with|had (?:a |an )?(?:\w+ ){1,2}with) (?:my (?:\w+ )?)?")
_NOT_SO = re.compile(r"\b(?:if|wish|should|would|dream\w*|nearly|almost|ago|last (?:week|month|year|time)|before|used to|"
                     r"first|when i was|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b|\?\s*$", re.I)


def heard(lines: list[str], said: dt.date | None = None) -> list[str]:
    """"I called Aarav yesterday" is a catch-up with Aarav, if they are on the keep-in-touch list. Lines are
    "User: ..."; returns the names. A date it can't tell for sure counts as nothing."""
    from memory.mentions import _LINE
    from plugins import _life_store as store
    said, out = said or dt.date.today(), []
    spoken = [m.group(1) for m in (_LINE.match(l.strip()) for l in lines) if m and re.search(_SPOKE, m.group(1), re.I)]
    if not spoken:
        return out
    with store.lock():
        data = store.load("Keep In Touch.json", {"people": {}})
        for line in (s for l in spoken for s in _sentences(l) if not _NOT_SO.search(s)):
            for name, p in data["people"].items():
                first = _name(name)[:1]
                short = [name.split()[-1 if name.split()[0].lower().strip(".") in _TITLES else 0]]
                if sum(_name(n)[:1] == first for n in data["people"]) > 1:
                    short = []                          # two of them: only the full name will do
                if not any(re.search(_SPOKE + re.escape(n) + r"(?![^\W_])(?!['’]s)", line, re.I) for n in [name, *short]):
                    continue
                day = (said - dt.timedelta(days=bool(re.search(r"\b(?:yesterday|last night)\b", line, re.I)))).isoformat()
                if day > str(p.get("last") or ""):
                    p["last"] = day
                    p.pop("snooze_until", None)
                    out.append(name)
        if out:
            store.save("Keep In Touch.json", data)
    return out


# ── forgetting ────────────────────────────────────────────────────────────────
def _texts(rec: dict) -> list[str]:
    return [str(v) for k, v in rec.items() if isinstance(v, str) and k not in ("id", "dir")] + [
        str(n.get("text")) for n in (rec["notes"] if isinstance(rec.get("notes"), list) else []) if isinstance(n, dict)]


def _without(rec: dict, who: str, words: list[str]) -> dict | None:
    """The record with every part about `words` taken out; None when that is all of it."""
    from memory.recall import _mentions
    name = str(rec.get(who) or "")
    if _mentions(name, words):
        return None

    def hit(text) -> bool:
        return _mentions(f"{name} {text}", words)
    out = dict(rec)
    if isinstance(rec.get("notes"), list):
        out["notes"] = [n for n in rec["notes"] if not hit(n.get("text"))]
    elif rec.get("notes"):
        out["notes"] = "; ".join(s for s in re.split(r"\s*;\s*", rec["notes"]) if not hit(s))
    if rec.get("about") and hit(rec["about"]):
        out.pop("about")
    if any(hit(rec.get(k)) for k in ("what", "idea", "thing", "occasion") if rec.get(k)):
        return None
    return out


def _cut(words: list[str], do: bool, before: float = 0) -> list[str]:
    """`before` (epoch seconds): only what was there then, for a request that arrives late."""
    from memory.recall import _mentions
    from plugins import _life_store as store
    gone: list[str] = []
    if not words:
        return gone
    memory = mm.load_memory() if before else {}
    day = dt.date.fromtimestamp(before).isoformat() if before else "9999"
    with store.lock():
        for name, (kind, box, who) in FILES.items():
            later = {_dump(e["data"]) for e in _of_kind(memory, kind).values() if facts.stamp(e)[1] > before}
            data = store.load(name, {box: {} if kind == "touch" else []})
            rows = [({who: k, **v}, k) for k, v in data[box].items()] if isinstance(data[box], dict) else [(r, None) for r in data[box]]
            left, n = [], len(gone)
            for rec, key in rows:
                kept = rec if _dump(rec) in later else _without(rec, who, words)
                if kept != rec:
                    gone.append(f"{kind}: " + " · ".join(_texts(rec))[:160])
                if kept is not None:
                    left.append((kept, key))
            if do and len(gone) > n:
                data[box] = {k: {f: v for f, v in r.items() if f != who} for r, k in left} if isinstance(data[box], dict) \
                    else [r for r, _k in left]
                store.save(name, data)
                _rewrite(name, store.path(name))
        data = store.load(MEETINGS, {"items": []})
        left, n = [], len(gone)
        for r in data["items"]:
            if not isinstance(r, dict):
                continue
            if str(r.get("date") or "")[:10] > day:
                left.append(r)
                continue
            new = {**r, "text": " ".join(s for s in _sentences(r.get("text")) if not _mentions(s, words))}
            for k in ("agreed", "made", "people"):
                new[k] = [x for x in r.get(k) or [] if not _mentions(str(x), words)]
            whole = _mentions(str(r.get("title") or ""), words)
            same_ = not whole and new["text"] == " ".join(_sentences(r.get("text"))) and all(new[k] == (r.get(k) or []) for k in ("agreed", "made", "people"))
            if not same_:
                gone.append(f"meeting: {r.get('title')} {r.get('date')}")
            if not whole:
                left.append(r if same_ else new)
        if do and len(gone) > n:
            data["items"] = left
            store.save(MEETINGS, data)
    if do:
        _lines_now.clear()
    return gone


def matching(words: list[str]) -> list[str]:
    """What erase() would take out, one line each. Changes nothing."""
    return _cut(words, False)


def erase(words: list[str], before: float = 0) -> int:
    return len(_cut(words, True, before))


# ── the phone ─────────────────────────────────────────────────────────────────
_lines_now: dict = {}             # {(names, hour): lines}: reading a year of talk every minute would be a waste


def _lines(lists: dict, memory: dict) -> list[dict]:
    """What was last said about everyone the lists or the stored facts name, and what meetings noted about them."""
    names = [*_known(lists), *_relation_of(memory)]
    mark = (tuple(names), time.strftime("%Y%m%d%H"))
    if mark not in _lines_now:
        spoken, rows = _spoken(), {}
        for n in names:
            also = _aliases(n, memory)
            rows.update(dict.fromkeys(_met(also) + [(d, f"you said: {t}") for d, t in _said(also, spoken=spoken)]))
        _lines_now.clear()
        _lines_now[mark] = [{"date": d, "text": t} for d, t in sorted(rows, reverse=True)[:200]]
    return _lines_now[mark]


def for_phone() -> dict:
    """What the phone needs to answer about people by itself."""
    from memory import mentions
    from plugins import _life_store as store
    with store.lock():
        lists = _lists()
    return {"records": {k: r for name in FILES for k, r in _records(name, lists[name]).items() if not k.endswith(":_")},
            "lines": _lines(lists, mm.load_memory()),
            "open": [{"value": str(f.get("value") or ""), "line": str(f.get("line") or ""), "said": str(f.get("said") or "")}
                     for f in mentions.open_followups()][:50]}


def _fits(kind: str, who: str, rec) -> bool:
    """Is this a record as the plugins write them? One they can't read would break the whole list."""
    if not isinstance(rec, dict) or not str(rec.get(who) or "").strip() or len(_dump(rec)) > 20000:
        return False
    try:
        for f in ("by", "made", "closed", "last", "added", "snooze_until", "given"):
            if rec.get(f):
                dt.date.fromisoformat(rec[f])
        if kind == "touch":
            ok = isinstance(rec.get("every", 30), int) and all(isinstance(n["text"], str) and dt.date.fromisoformat(n["date"]) for n in rec.get("notes") or [])
        elif kind == "date":
            m, d = str(rec["date"]).split("-")
            ok = bool(dt.date(2000, int(m), int(d))) and isinstance(rec.get("year"), (int, type(None)))
        elif kind == "promise":
            ok = rec["dir"] in ("mine", "theirs") and isinstance(rec["what"], str)
        else:
            ok = kind == "gift" and isinstance(rec["idea"], str)
        return ok and (kind == "touch" or bool(re.fullmatch(r"[\w-]{1,40}", str(rec["id"]))))
    except (KeyError, TypeError, ValueError):
        return False


def _patched(now: dict, was: dict, new: dict, newer_here: bool) -> dict:
    """What the phone changed in a record (`was` to `new`), done to the record as it is here now."""
    out = json.loads(json.dumps(now))
    for f in {*was, *new}:
        if was.get(f) == new.get(f):
            continue
        if f == "notes" and isinstance(new.get(f) or [], list):
            old, mine = [_dump(n) for n in was.get(f) or []], [_dump(n) for n in new.get(f) or []]
            kept = [n for n in map(_dump, now.get(f) or []) if n not in old or n in mine]
            out[f] = sorted(map(json.loads, dict.fromkeys(kept + [n for n in mine if n not in old])), key=lambda n: str(n.get("date")))[-MAX_NOTES:]
        elif f == "last":
            out[f] = max(str(now.get(f) or ""), str(new.get(f) or ""))
        elif newer_here and now.get(f) != was.get(f):
            continue
        elif new.get(f) is None:
            out.pop(f, None)
        else:
            out[f] = new[f]
    return out


def from_phone(changes) -> int:
    """Apply what the phone changed: [{"op": "set"|"del"|"forget", "key", "was", "data", "name", "at"}]. A change may come
    twice, or days late."""
    from memory import recall
    from plugins import _life_store as store
    kinds, done = {kind: name for name, (kind, _b, _w) in FILES.items()}, 0
    for c in (changes if isinstance(changes, list) else [])[:500]:
        if not isinstance(c, dict):
            continue
        at = float(c["at"]) if isinstance(c.get("at"), (int, float)) else time.time()
        if c.get("op") == "forget":
            done += _forget_from_phone(str(c.get("name") or "")[:80], at)
            continue
        key = str(c.get("key") or "")[:120]
        name = kinds.get(key.partition(":")[0])
        if not name or key.endswith(":_") or c.get("op") not in ("set", "del"):
            continue
        kind, box, who = FILES[name]
        was, new = c.get("was"), c.get("data")
        with store.lock():
            data = store.load(name, {box: {} if kind == "touch" else []})
            recs = _records(name, data)
            now = recs.get(key)
            stamp = facts.stamp((mm.load_memory().get(CATEGORY) or {}).get(key))[1] if in_memory(name) else 0
            if c["op"] == "del":
                if now is None or (stamp > at and now != was):
                    continue
                recs.pop(key)
            else:
                if not _fits(kind, who, new) or (now is None and isinstance(was, dict)):        # taken out here meanwhile
                    continue
                if recall.is_forgotten(mm.load_memory(), "", " ".join(_texts(new)), said_at=at):
                    continue
                new = new if now is None else _patched(now, was if isinstance(was, dict) else {}, new, stamp > at)
                if new == now:
                    continue
                recs[key] = new
            rows = [r for k, r in recs.items() if not k.endswith(":_")]
            data[box] = {r[who]: {f: v for f, v in r.items() if f != who} for r in rows} if kind == "touch" else rows
            store.save(name, data)
            done += 1
    return done


def _forget_from_phone(name: str, at: float) -> int:
    """"Forget everything about Priya", said and confirmed on the phone."""
    from memory import recall
    found = recall.find_to_forget(name)
    if not found["words"]:
        return 0
    memory = mm.load_memory()
    found["facts"] = [f for f in found["facts"] if facts.stamp((memory.get(f[0]) or {}).get(f[1]))[1] <= at]
    found.pop("people")
    terms = recall.tombstone_terms(name, [(k, v) for _c, k, v in found["facts"] + found["earlier"]])
    n = erase(found["words"], before=at)
    got = recall._erase(found, terms, at=at)
    mm.refresh_backup()
    return n + got["facts"] + got["lines"]
