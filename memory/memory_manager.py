import json
import os
import time
from datetime import datetime
from threading import Lock, RLock
from pathlib import Path
import sys

from memory import facts


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR         = get_base_dir()
MEMORY_PATH      = BASE_DIR / "memory" / "long_term.json"
_lock            = Lock()
# Held across a whole load -> change -> save, so two writers on different threads (the session
# summary and the fact extractor finish at the same moment) cannot overwrite each other.
_rmw_lock        = RLock()
MAX_VALUE_LENGTH = 380

# ── Why there are two very different numbers here ────────────────────────────
#
# There used to be one: MEMORY_MAX_CHARS = 2200, applied to the whole store. It
# was a *storage* limit, and it existed only because the entire memory was
# pasted into the system prompt on every connect — so growing the memory grew
# every single request. When it filled, _trim_to_limit() deleted the oldest
# entries and printed one line to a console nobody reads. A memory described as
# "deeply remembers projects, preferences and personal context" was in practice
# two pages long, and quietly forgot your sister's name after a few weeks.
#
# Storage and prompt budget are now separate concerns:
#
#   MEMORY_MAX_CHARS  — a runaway guard, not a feature limit. Nothing normal
#                       reaches it; a bug writing in a loop does.
#   PROMPT_CORE_CHARS — what actually rides in the system prompt every session.
#                       Smaller than the old whole-memory dump, so sessions
#                       start *faster* than before, not slower.
#
# Everything above the core stays on disk and is fetched on demand by the
# recall_memory tool — see search_memory() and format_memory_for_prompt().
MEMORY_MAX_CHARS  = 200_000
PROMPT_CORE_CHARS = 900
PROMPT_INDEX_CHARS = 420
# Most entries any one category may contribute to the core block, so a person
# with forty stored preferences still gets their sister into the prompt.
PROMPT_MAX_PER_CATEGORY = 6
# A fact that names a day this close goes first, however long ago it was told.
SOON_DAYS = 14
# The two "core" boxes are not part of the shuffle above. They are shown in full,
# every session, each within its own budget, before anything else: what is
# essential about JARVIS and about the user must never lose a place to whatever
# was updated most recently.
CORE_BOX_CHARS = 1500
CORE_BOXES = (
    ("core_self", "WHO YOU ARE — your own character, role and standing rules. "
                  "Stay true to these in every reply"),
    ("core_user", "THE ESSENTIALS ABOUT THIS PERSON — always keep these in mind and steer "
                  "toward them: their goals, what matters to them, how they like to be helped"),
)

# "forgotten" holds no facts: only salted hashes of what the user asked Jarvis to forget, so
# automatic learning (memory/extract.py) never quietly learns it again. See forget_about().
FORGOTTEN = "forgotten"
# "episodes" (memory/episodes.py), "followups" (memory/mentions.py), "checkup" (memory/checkup.py) are bookkeeping, not facts:
# they sync like facts but stay out of fact search and the prompt.
HIDDEN_CATEGORIES = {FORGOTTEN, "episodes", "followups", "checkup"}


def _empty_memory() -> dict:
    return {
        "core_self":     {},     # always in the prompt: who JARVIS is, how it behaves
        "core_user":     {},     # always in the prompt: the essentials about the user
        "identity":      {},
        "preferences":   {},
        "projects":      {},
        "relationships": {},
        "wishes":        {},
        "notes":         {},
    }

# ── The file itself ──────────────────────────────────────────────────────────
# It used to be rewritten in place. A PC switched off (or Jarvis closed) in the
# middle of that left half a file, which was then read as "nothing remembered":
# the next save wrote that emptiness down, and device sync carried it to the
# other computers as if everything had been deleted. So: a write replaces the
# file in one step, an hourly copy is kept, and a file that cannot be read is set
# aside and restored, with a mark that tells device sync to ADD what the shared
# copy has instead of believing that anything was deleted here.
BACKUP_EVERY = 3600.0


def _beside(tag: str) -> Path:
    return MEMORY_PATH.with_name(f"{MEMORY_PATH.stem}.{tag}.json")


def _parse(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("not a memory file")
    return data


def _write_file(memory: dict) -> None:
    """Replace the memory file in one step. Hold _lock."""
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    bak = _beside("bak")
    try:
        if not bak.exists() or time.time() - bak.stat().st_mtime > BACKUP_EVERY:
            bak_text = json.dumps(_parse(MEMORY_PATH), ensure_ascii=False)
            bak.write_text(bak_text, encoding="utf-8")
    except (OSError, ValueError):
        pass                                  # first save, or nothing worth copying
    tmp = _beside("tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(memory, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(20):
        try:
            os.replace(tmp, MEMORY_PATH)
            return
        except PermissionError:               # Windows: a virus scan holds it for a moment
            if attempt == 19:
                raise
            time.sleep(0.05)


def _read_file() -> dict | None:
    """The memory file, or None when there is none. Hold _lock."""
    error: Exception | None = None
    for _ in range(20):
        try:
            return _parse(MEMORY_PATH)
        except FileNotFoundError:
            return None
        except ValueError as e:
            error = e
            break
        except OSError as e:                  # held by another program for a moment
            error = e
            time.sleep(0.05)
    if not isinstance(error, ValueError):
        raise OSError(f"memory file is in use: {error}")
    print(f"[Memory] ⚠️ long_term.json is damaged ({error}); restoring the last copy")
    os.replace(MEMORY_PATH, _beside(f"broken-{int(time.time())}"))
    try:
        data = _parse(_beside("bak"))
    except (OSError, ValueError):
        data = {}
    _beside("recovered").write_text("{}", encoding="utf-8")
    _write_file(data)
    return data


def refresh_backup() -> None:
    """Make the copy beside the file match it now: something was forgotten on request."""
    with _lock:
        bak = _beside("bak")
        try:
            if bak.exists():
                text = json.dumps(_parse(MEMORY_PATH), ensure_ascii=False)
                tmp = _beside("bak-tmp")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, bak)
        except (OSError, ValueError) as e:
            print(f"[Memory] could not refresh the backup copy: {e}")


def recovered() -> bool:
    """The memory here was restored after damage and may lack recent things."""
    return _beside("recovered").exists()


def recovery_done() -> None:
    _beside("recovered").unlink(missing_ok=True)


def load_memory() -> dict:
    with _lock:
        data = _read_file()
    return {**_empty_memory(), **(data or {})}

def _all_entries(memory: dict) -> list[tuple]:
    entries = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    return entries


# Set by main.py so a trim can reach the activity log. Deleting something a
# person told you and mentioning it only on stdout is how a memory loses trust.
_trim_notifier = None


def set_trim_notifier(fn) -> None:
    """Register a callable(str) that surfaces trims to the user."""
    global _trim_notifier
    _trim_notifier = fn


def _drop_order(row: tuple) -> tuple:
    """What goes first when the store is full: bookkeeping (old daily digests first), then what
    Jarvis picked up by himself, then what the user told him, and who they are last of all."""
    cat, _key, entry = row
    if cat in HIDDEN_CATEGORIES:
        rank = 0
    elif cat in ("identity", "core_self", "core_user"):
        rank = 3
    else:
        rank = 1 if entry.get("source") == "auto" else 2
    return rank, str(entry.get("updated") or "0000-00-00")


def _trim_to_limit(memory: dict) -> dict:
    size = len(json.dumps(memory, ensure_ascii=False))
    if size <= MEMORY_MAX_CHARS:
        return memory
    # What they asked to be forgotten is not up for dropping at all.
    entries = sorted((e for e in _all_entries(memory) if e[0] != FORGOTTEN), key=_drop_order)
    dropped = []
    for cat, key, entry in entries:
        if size <= MEMORY_MAX_CHARS:
            break
        del memory[cat][key]
        size -= len(json.dumps({key: entry}, ensure_ascii=False))
        dropped.append(f"{cat}/{key}")
        print(f"[Memory] 🗑️  Trimmed {cat}/{key}")
    if dropped and _trim_notifier:
        try:
            _trim_notifier(
                f"SYS: Memory full — forgot {len(dropped)} oldest entries "
                f"({', '.join(dropped[:3])}{'…' if len(dropped) > 3 else ''})"
            )
        except Exception:
            pass
    return memory

def save_memory(memory: dict) -> None:
    if not isinstance(memory, dict):
        return
    memory = _trim_to_limit(memory)
    with _lock:
        _write_file(memory)


def _truncate_value(val: str) -> str:
    if isinstance(val, str) and len(val) > MAX_VALUE_LENGTH:
        return val[:MAX_VALUE_LENGTH].rstrip() + "…"
    return val


def _recursive_update(target: dict, updates: dict) -> bool:
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(target.get(key), list):          # 'sessions' is a list, not a box of facts
            continue
        if isinstance(value, dict) and "value" not in value:
            if key not in target or not isinstance(target[key], dict):
                target[key] = {}
                changed = True
            if _recursive_update(target[key], value):
                changed = True
        else:
            new_val  = _truncate_value(str(value["value"] if isinstance(value, dict) else value))
            entry    = {"value": new_val, "updated": datetime.now().strftime("%Y-%m-%d")}
            # "source": "auto" marks a fact Jarvis picked up by itself from a conversation
            # (memory/extract.py) rather than one it was told to save. Kept so the user can
            # ask "what have you learned about me lately?" and correct it.
            if isinstance(value, dict) and value.get("source"):
                entry["source"] = str(value["source"])
            existing = target.get(key, {})
            if not isinstance(existing, dict) or existing.get("value") != new_val:
                target[key] = entry
                changed = True
    return changed


def _put(memory: dict, cat: str, key: str, value) -> dict:
    """One fact into `memory` (memory/facts.py): under the key it already has, keeping what it replaces."""
    info = value if isinstance(value, dict) else {"value": value}
    text = _truncate_value(str(info.get("value") if info.get("value") is not None else "").strip())
    if not text:
        return {"category": cat, "key": key, "changed": False, "replaced": ""}
    source = str(info.get("source") or "")
    at = info.get("at") if isinstance(info.get("at"), (int, float)) else 0
    if at and memory.get(FORGOTTEN):
        from memory import recall
        if recall.is_forgotten(memory, key, text, said_at=at):    # said before they asked to forget it
            return {"category": cat, "key": key, "changed": False, "replaced": ""}
    got = facts.put(memory, cat, key, text, source, str(info.get("updated") or ""),
                    at)
    if source != "auto" and facts.unblock(memory.get(FORGOTTEN), got["key"]):
        got["changed"] = True
    return got


def update_memory(memory_update: dict) -> dict:
    """Save facts: {category: {key: value or {"value", "source"?, "updated"?}}}."""
    if not isinstance(memory_update, dict) or not memory_update:
        return load_memory()
    with _rmw_lock:
        memory, changed = load_memory(), False
        for cat, items in memory_update.items():
            if cat in facts.CATEGORIES and isinstance(items, dict) and "value" not in items:
                for key, value in items.items():
                    changed = _put(memory, cat, key, value)["changed"] or changed
            else:
                changed = _recursive_update(memory, {cat: items}) or changed
        if changed:
            save_memory(memory)
            print(f"[Memory] 💾 Saved: {list(memory_update.keys())}")
    return memory


def save_fact(category: str, key: str, value: str, source: str = "") -> dict:
    """Save one fact and say where it went: {"category", "key", "stored", "replaced"}.

    For callers that take the category from a model: one that doesn't exist becomes the nearest
    that does, so a fact can't land where no prompt shows it, nor in the bookkeeping."""
    cat = facts.category_for(category)
    with _rmw_lock:
        memory = load_memory()
        got = _put(memory, cat, key, {"value": value, "source": source})
        if got["changed"]:
            save_memory(memory)
        stored = _entry_value((load_memory().get(got["category"]) or {}).get(got["key"]))
    return {"category": got["category"], "key": got["key"], "stored": stored, "replaced": got["replaced"]}


# Accepts both the {'value': ..., 'updated': ...} shape and a bare string, because early
# versions of the store wrote plain strings.
_entry_value = facts.value_of


def _pretty(key: str) -> str:
    return key.replace("_", " ").strip()


# Identity is always in the prompt; these categories compete for the remaining
# budget by recency.
_CATEGORY_LABELS = {
    "preferences":   "Preferences",
    "projects":      "Active projects / goals",
    "relationships": "People in their life",
    "wishes":        "Wishes / plans",
    "notes":         "Notes",
}

_IDENTITY_FIELDS = ["name", "age", "birthday", "city", "job",
                    "language", "school", "nationality"]


def _since(field: str, entry) -> str:
    """A few words that stop an identity fact from being read wrongly: an age ages, and somebody
    who has just moved is still settling in."""
    day, _at = facts.stamp(entry)
    if not day:
        return ""
    days = (datetime.now().date() - datetime.fromisoformat(day).date()).days
    if field == "age" and days > 180:
        return f" (as of {day[:7]})"
    past = facts.was(entry)
    if past and past[0].get("until") and days <= 60 and field not in ("name", "language"):
        return f" (until {past[0]['until']}: {past[0]['value'][:60]})"
    return ""


def format_memory_for_prompt(memory: dict | None) -> str:
    """Build the memory block that goes into the system prompt.

    This used to dump everything. It now sends three things:

      1. IDENTITY  - always, in full. It is small, and it is wrong for the
         assistant to have to look up your name.
      2. RECENT    - what is about to happen, then the most recently updated
         entries from every other category, up to PROMPT_CORE_CHARS. Recency is the cheapest useful
         relevance signal available without embeddings.
      3. AN INDEX  - the *keys* of everything else, values omitted.

    Point 3 is what makes recall work at all. A model cannot decide to look
    something up if it does not know the thing exists: with only points 1 and 2,
    "who is Ayse?" would get "I don't know" while ayse_sister sat on disk
    unread. The index costs a few hundred characters and turns recall from a
    gamble into a lookup.

    Net effect on latency: this block is SMALLER than the old full dump, so
    every session connects with fewer tokens. Occasionally the model spends one
    extra round trip on recall_memory - covered by the acknowledgment it
    already speaks before any slow step."""
    if not memory:
        return ""

    core_lines: list[str] = []
    boxes: list[str] = []
    for cat, heading in CORE_BOXES:
        items = [(e.get("updated", "") if isinstance(e, dict) else "", k, _entry_value(e))
                 for k, e in (memory.get(cat, {}) or {}).items()]
        items = [i for i in items if i[2]]
        items.sort(key=lambda t: t[0])                # oldest first: the foundations lead
        lines, used_box = [], 0
        for _u, k, v in items:
            line = f"- {_pretty(k).title()}: {v}"
            if used_box + len(line) + 1 > CORE_BOX_CHARS:
                break
            lines.append(line)
            used_box += len(line) + 1
        if lines:
            boxes.append(f"[{heading}]\n" + "\n".join(lines))

    # 1. Identity - always, in full
    identity = memory.get("identity", {}) or {}
    for field in _IDENTITY_FIELDS:
        val = _entry_value(identity.get(field))
        if not val or not facts.current(memory, "identity", field):
            continue
        if field == "language":
            # Labelled as an observation, not a setting. A bare "Language:
            # English" line written months ago reads like a standing order and
            # was one of the reasons a Turkish question came back in English.
            core_lines.append(
                f"Has spoken to you in: {val} (an observation about the past — "
                f"always answer in the language of their CURRENT message)")
        else:
            core_lines.append(f"{field.title()}: {val}{_since(field, identity[field])}")
    for key, entry in identity.items():
        if key in _IDENTITY_FIELDS:
            continue
        val = _entry_value(entry)
        if val and facts.current(memory, "identity", key):
            core_lines.append(f"{_pretty(key).title()}: {val}")

    # 2. Everything else: what is about to happen, then the most recently updated. A wish
    #    whose date has passed is only listed, or it would be told as a plan. A category that isn't
    #    one of ours (an earlier version took any name the model gave) is shown with the notes
    #    instead of nowhere.
    today = datetime.now().date()
    rest: list[tuple[tuple, str, str, str]] = []   # (order, cat, key, value)
    past: list[tuple[tuple, str, str]] = []
    known = {*facts.CATEGORIES, *HIDDEN_CATEGORIES, "relations", "monitors"}
    for src in [*_CATEGORY_LABELS, *(c for c in memory if c not in known)]:
        items = memory.get(src)
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            val = _entry_value(entry)
            if not val or (src not in _CATEGORY_LABELS and not isinstance(entry, dict)):
                continue
            day = facts.last_date(val)
            days = (day - today).days if day else None
            soon = days is not None and 0 <= days <= SOON_DAYS
            over = src == "wishes" and days is not None and days < 0
            order = (1 if soon else 0, -days if soon else 0, *facts.stamp(entry))
            if over:                                 # named in the index only
                past.append((order, src if src in _CATEGORY_LABELS else "notes", key))
                continue
            rest.append((order, src if src in _CATEGORY_LABELS else "notes", key, val))
    rest.sort(key=lambda t: t[0], reverse=True)

    used    = sum(len(l) + 1 for l in core_lines)
    shown: dict[str, list[str]] = {}
    overflow: dict[str, list[str]] = {}

    # Recency decides order, but no single category may take the whole budget.
    # Without the cap, someone with forty stored preferences gets a prompt that
    # is forty preferences and not one person's name — the categories that
    # matter most in conversation are also the ones that change least often, so
    # pure recency systematically buries them.
    per_cat_used: dict[str, int] = {}
    for _updated, cat, key, val in rest:
        line = f"  - {_pretty(key).title()}: {val}"
        if (per_cat_used.get(cat, 0) < PROMPT_MAX_PER_CATEGORY
                and used + len(line) + 1 <= PROMPT_CORE_CHARS):
            shown.setdefault(cat, []).append(line)
            per_cat_used[cat] = per_cat_used.get(cat, 0) + 1
            used += len(line) + 1
        else:
            overflow.setdefault(cat, []).append(_pretty(key))

    for _order, cat, key in sorted(past, reverse=True):
        overflow.setdefault(cat, []).append(_pretty(key))

    # The index is a table of contents, so it is interleaved across categories
    # rather than continuing in recency order. Sorted by recency it would list
    # twenty-four preferences before the first relationship, and the one entry
    # the index exists for — the old fact the model has no other way to know
    # about — would fall off the end.
    indexed: list[str] = []
    if overflow:
        cats  = [c for c in _CATEGORY_LABELS if overflow.get(c)]
        cursor = {c: 0 for c in cats}
        while cats:
            for cat in list(cats):
                i = cursor[cat]
                if i >= len(overflow[cat]):
                    cats.remove(cat)
                    continue
                indexed.append(overflow[cat][i])
                cursor[cat] = i + 1

    for cat, label in _CATEGORY_LABELS.items():
        if shown.get(cat):
            core_lines.append("")
            core_lines.append(f"{label}:")
            core_lines.extend(shown[cat])

    if not core_lines and not indexed and not boxes:
        return ""

    out = ([b + "\n" for b in boxes] if boxes else []) + [
        "[WHAT YOU KNOW ABOUT THIS PERSON — use naturally, never recite like a list]",
        *core_lines,
    ]

    # 3. The index of what is on disk but not in this prompt
    if indexed:
        budget, names = PROMPT_INDEX_CHARS, []
        for n in indexed:
            if budget - len(n) - 2 < 0:
                break
            names.append(n)
            budget -= len(n) + 2
        if names:
            out.append("")
            out.append(
                "[ALSO REMEMBERED — values not shown here. Call recall_memory "
                "with a keyword to read any of these before saying you do not know]"
            )
            out.append(", ".join(names)
                       + (f" (+{len(indexed) - len(names)} more)"
                          if len(indexed) > len(names) else ""))

    return "\n".join(out) + "\n"


# ── Recall ────────────────────────────────────────────────────────────────────

def _fact_rows(memory: dict) -> list[tuple[str, str, str]]:
    """(category, key, value) for every stored fact, skipping lists ('sessions') and the
    forget list."""
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict) or cat in HIDDEN_CATEGORIES:
            continue
        for key, entry in items.items():
            val = _entry_value(entry)
            if val:
                rows.append((cat, key, val))
    return rows


def fact_text(cat: str, key: str, val: str) -> str:
    """What gets embedded for a fact: its key reads as words, so 'sister_name' helps too."""
    return f"{_pretty(key)}: {val} ({cat})"


def rank_facts(query: str, memory: dict | None = None) -> list[tuple[float, str, str, str]]:
    """Every fact scored against `query`, best first: (score, category, key, value).

    Hybrid: word match (exact names and keys win, "live" also finds "city", earlier values count
    a little) plus the semantic score from memory/semantic.py, which finds 'what is my sister
    into' -> ayse: 'loves pottery'. The semantic half is local and cached; if it fails for any
    reason the word match still runs. Equal scores: the newer fact first."""
    memory = load_memory() if memory is None else memory
    rows = _fact_rows(memory)
    words = facts.query_words(query)
    sims = None
    if words and rows:
        try:
            from memory import semantic
            sims = semantic.similarities(query, [fact_text(*r) for r in rows], max_new=200)
        except Exception as e:
            print(f"[Memory] semantic recall unavailable: {e}")
    out = []
    for i, (cat, key, val) in enumerate(rows):
        entry = memory[cat][key]
        earlier = " ".join(r["value"] for r in facts.was(entry))
        lex = facts.match(words, cat, key, val, earlier) if words else 1
        sem = float(sims[i]) if sims is not None else 0.0
        # Lexical points are 1..~20 (a key hit is 6); semantic relevance is 0..1.
        if lex > 0 or sem >= 0.25:
            out.append((facts.stamp(entry), (lex + sem * 12, cat, key, val)))
    out.sort(key=lambda r: r[1][2])
    out.sort(key=lambda r: r[0], reverse=True)
    out.sort(key=lambda r: -r[1][0])
    return [r for _t, r in out]


def describe(memory: dict, cat: str, key: str) -> str:
    """A fact as one line, with its date and what it was before, so an old one isn't told as news
    and "where did I live before?" has an answer."""
    entry = (memory.get(cat) or {}).get(key)
    day = facts.stamp(entry)[0]
    line = f"{cat}/{_pretty(key)}: {_entry_value(entry)}" + (f" [{day}]" if day else "")
    if not facts.current(memory, cat, key):
        line += " (an older entry; a newer one exists)"
    past = [f"{r['value']}" + (f" (until {r['until']})" if r.get("until") else "") for r in facts.was(entry)]
    return line + (f"; earlier: {'; '.join(past)}" if past else "")


# What "tell me everything you know about me" may return: enough to answer it.
EVERYTHING_CHARS = 4000


def search_memory(query: str, limit: int = 8) -> str:
    """Find stored facts matching `query`. Backs the recall_memory tool.

    With nothing to look for ("", "what do you remember about me?") it answers with who the user
    is first, then the newest facts, up to EVERYTHING_CHARS."""
    memory = load_memory()
    rows = rank_facts(query, memory)
    if not rows:
        return (f"Nothing stored about '{query}'. If they said it in conversation, long_term_memory "
                f"(action about) searches the log." if query
                else "I have not stored anything about this person yet.")
    everything = not facts.query_words(query)
    if everything:
        first = ("core_user", "identity", "relationships")
        rows.sort(key=lambda r: first.index(r[1]) if r[1] in first else len(first))
    lines, used = [], 0
    for _s, cat, key, _val in rows:
        line = describe(memory, cat, key)
        if (used + len(line) > EVERYTHING_CHARS) if everything else (len(lines) >= max(1, limit)):
            break
        lines.append(line)
        used += len(line) + 1
    head  = ("Everything currently stored:" if everything
             else f"Stored facts matching '{query}' [date last confirmed]:")
    more  = (f"\n(+{len(rows) - len(lines)} more — search with a narrower keyword)"
             if len(rows) > len(lines) else "")
    return head + "\n" + "\n".join(lines) + more


def all_entries_for_ui() -> list[dict]:
    """Flat list for the memory panel: what JARVIS knows, and when it learned it.
    Sorted newest first so the panel opens on what changed most recently."""
    memory = load_memory()
    rows = []
    for cat, items in memory.items():
        if not isinstance(items, dict) or cat in HIDDEN_CATEGORIES:
            continue
        for key, entry in items.items():
            val = _entry_value(entry)
            if not val:
                continue
            rows.append({
                "category": cat,
                "key":      key,
                "value":    val,
                "updated":  (entry.get("updated", "") if isinstance(entry, dict) else ""),
            })
    rows.sort(key=lambda r: (r["updated"] or "0000-00-00"), reverse=True)
    return rows

def remember(key: str, value: str, category: str = "notes") -> str:
    got = save_fact(category, key, value)
    return f"Remembered: {got['category']}/{got['key']} = {got['stored']}"


def forget(key: str, category: str = "notes", at: float = 0) -> str:
    """`at` (epoch seconds) is when the user asked, if that was a while ago on a device out of reach:
    what they said after that stays."""
    with _rmw_lock:
        memory = load_memory()
        cat    = memory.get(category, {})
        if key not in cat and category in facts.CATEGORIES:   # filed under the name it already had
            category, key = facts.resolve(memory, category, key)
            cat = memory.get(category, {})
        if key in cat:
            if at and facts.stamp(cat[key]) > (datetime.fromtimestamp(at).strftime("%Y-%m-%d"), float(at)):
                return f"Kept: {category}/{key} (changed since)"
            del cat[key]
            memory[category] = cat
            save_memory(memory)
            return f"Forgotten: {category}/{key}"
    return f"Not found: {category}/{key}"


forget_memory = forget


# ── Session memory ─────────────────────────────────────────────────────────────

_SESSION_MAX = 3   # safety cap — in practice 0-1 entries after pop


def save_session_summary(summary: str, language: str = "") -> None:
    """Append a 1-2 sentence session summary to long_term.json['sessions']."""
    summary = (summary or "").strip()
    if not summary:
        return
    with _rmw_lock:
        memory   = load_memory()
        sessions = memory.get("sessions", [])
        if not isinstance(sessions, list):
            sessions = []
        entry: dict = {
            "date":    datetime.now().strftime("%Y-%m-%d"),
            "summary": summary[:700],
        }
        if language:
            entry["language"] = language
        sessions.append(entry)
        memory["sessions"] = sessions[-_SESSION_MAX:]
        with _lock:
            _write_file(memory)
    print(f"[Memory] 📝 Session saved ({entry['date']}): {summary[:60]}…")


def pop_last_session() -> dict | None:
    """
    Return AND remove the most recent session entry.
    Calling this consumes the entry so it is never repeated in future briefings.
    """
    with _rmw_lock, _lock:
        try:
            memory   = _read_file() or {}
            sessions = memory.get("sessions", [])
            if not isinstance(sessions, list) or not sessions:
                return None
            entry = sessions.pop()          # remove the last entry
            memory["sessions"] = sessions
            _write_file(memory)
            return entry
        except Exception as e:
            print(f"[Memory] ⚠️ pop_last_session error: {e}")
            return None