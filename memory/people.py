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
    names here, so the plugins that own them still just load and save a list. That holds once this computer
    syncs with a passphrase; before that they stay files in "JARVIS Life", because the other computers would
    lose sight of them. The first load after that moves a file in: it goes only when every record is in the
    memory. Without a passphrase the category never leaves this computer (plugins/device_sync.py).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import time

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


def in_memory(name: str) -> bool:
    """Is this list kept in the memory rather than in a file?"""
    return name in FILES and (_sealed() or bool(mm.load_memory().get(CATEGORY)))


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
    mark, stamp = f"moved:{kind}", hashlib.sha256(text.encode()).hexdigest()[:16]
    with mm._rmw_lock:
        memory = mm.load_memory()
        box = memory.setdefault(CATEGORY, {})
        if ((box.get(mark) or {}).get("data") or {}).get("file") != stamp:        # else only the removal failed before
            for n, (k, rec) in enumerate(_records(name, data).items()):
                if recall.is_forgotten(memory, "", " ".join(_texts(rec)), said_at=written):
                    continue
                new = {**_entry(rec, who, n), "at": int(written), "updated": dt.date.fromtimestamp(written).isoformat()}
                box[k] = merge_entries(None, box[k], new) if isinstance(box.get(k), dict) else new
            box[mark] = {**_entry({"file": stamp}, "", 0), "value": "moved"}
            wanted = dict(box)
            mm.save_memory(memory)
            if (mm.load_memory().get(CATEGORY) or {}) != wanted:
                raise OSError(f"{name} did not fit into the memory; the file stays")
    try:
        path.unlink()
    except OSError as e:
        print(f"[People] {name} is in the memory now, but the old file could not be removed yet: {e}")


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


def _said(names: list[str], limit: int = 3) -> list[tuple[str, str]]:
    """(day, words) in which the user spoke about them, newest first; not the questions they asked."""
    from memory import episodes, recall
    pats = [re.compile(r"(?<![^\W_])" + r"\s+".join(map(re.escape, re.findall(r"[^\W_]+", n))) + r"(?![^\W_])", re.I)
            for n in names if re.search(r"[^\W_]", n)]

    def about(text: str) -> bool:
        return len(text) > 15 and not text.endswith("?") and not _ASKED.match(text) and any(p.search(text) for p in pats)
    rows = []
    for day, line in recall._log_lines(365, cap=20000):
        m = re.match(r"\d\d:\d\d\s+(?:You|User)\b[^:]*:\s*(.*)$", line)
        if m and about(m.group(1)):
            rows.append((day, m.group(1)[:220]))
            if len(rows) >= limit:
                break
    here = episodes._device()
    for ep in episodes.all_episodes():
        if ep.get("device") != here:
            rows += [(ep["day"], h) for h in ep.get("highlights", []) if about(h)]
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
        if cat == "relations":
            if any(_in(n, val) for n in names):
                out["how"].append(val.replace(" | ", " "))
        elif cat == "relationships" and toks and toks[0] in firsts:
            (out["how"] if len(toks) == 1 or toks[-1] in _WHO_KEY else out["know"]).append(val)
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


def _cut(words: list[str], do: bool) -> list[str]:
    from memory.recall import _mentions
    from plugins import _life_store as store
    gone: list[str] = []
    if not words:
        return gone
    with store.lock():
        for name, (kind, box, who) in FILES.items():
            data = store.load(name, {box: {} if kind == "touch" else []})
            rows = [({who: k, **v}, k) for k, v in data[box].items()] if isinstance(data[box], dict) else [(r, None) for r in data[box]]
            left, n = [], len(gone)
            for rec, key in rows:
                kept = _without(rec, who, words)
                if kept != rec:
                    gone.append(f"{kind}: " + " · ".join(_texts(rec))[:160])
                if kept is not None:
                    left.append((kept, key))
            if do and len(gone) > n:
                data[box] = {k: {f: v for f, v in r.items() if f != who} for r, k in left} if isinstance(data[box], dict) \
                    else [r for r, _k in left]
                store.save(name, data)
        data = store.load(MEETINGS, {"items": []})
        left, n = [], len(gone)
        for r in data["items"]:
            if not isinstance(r, dict):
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
    return gone


def matching(words: list[str]) -> list[str]:
    """What erase() would take out, one line each. Changes nothing."""
    return _cut(words, False)


def erase(words: list[str]) -> int:
    return len(_cut(words, True))
