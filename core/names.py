"""
core/names.py: names and words the user taught Jarvis, once, for every device.

"It's pronounced shiv-awn" and "no, I said Siobhan" are kept in memory (memory/long_term.json, under notes, as
"word_siobhan"), because that is what already reaches the other PCs (encrypted) and the phone, both ways. A name of
somebody must not go into the settings, which the other PCs read from a public place. An entry reads

    Siobhan: say "shiv-awn"; heard as "Chevonne", "shove on"

so it makes sense on the memory page too, where it can be corrected or forgotten like any fact. The phone reads and
writes the same line (android/, Names.kt); core/names_cases.json is checked by both sides.

Who uses it: the live voice through prompt_block() and vocabulary(); the backup voices through lexicon(); what was
heard, by any recogniser, through fix().
"""
from __future__ import annotations

import re
import unicodedata
import zlib

PREFIX = "word_"
MAX_HEARD = 5
# Taking one of these for a name would change what an ordinary sentence means.
NEVER = frozenset("""a an and i me my you your he him his she her they them we us our it its the this that yes yeah yep no nope ok
okay stop wait cancel confirm sure please everyone everybody someone jarvis back home hey""".split())
# What a name stands right behind, when a recogniser wrote it like any other word.
_LEAD = r"call|ring|phone|text|message|tell|ask|email|mail|whatsapp|invite|meet|visit|with|from|(?:directions|navigate|reply|message|write) to"

_QUOTED = re.compile(r'"([^"]*)"')
_cache: tuple = (None, [])


def _clean(text, limit: int = 40) -> str:
    return " ".join(re.sub(r'[":;\[\]{}<>\n\r]', " ", str(text or "")).split()).strip(" .,!?")[:limit].strip()


def key_of(word: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", word.lower()) if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:50]
    return PREFIX + (slug or f"{zlib.crc32(unicodedata.normalize('NFC', word.lower()).encode('utf-8')):08x}")


def is_word(category: str, key: str) -> bool:
    return category == "notes" and str(key).startswith(PREFIX)


def write(entry: dict) -> str:
    parts = ([f'say "{entry["say"]}"'] if entry.get("say") else []) + \
            (["heard as " + ", ".join(f'"{h}"' for h in entry["heard"])] if entry.get("heard") else [])
    return f'{entry["word"]}: {"; ".join(parts) or "spelled like this"}'


def read(value: str) -> dict | None:
    word, sep, rest = str(value or "").partition(": ")
    if not sep or not _clean(word):
        return None
    say, _, heard = rest.partition("heard as ")
    said = _QUOTED.search(say)
    return {"word": _clean(word), "say": _clean(said.group(1), 60) if said else "",
            "heard": [h for h in (_clean(x) for x in _QUOTED.findall(heard)) if h][:MAX_HEARD]}


def words() -> list[dict]:
    """[{"word", "say", "heard"}], the newest first. Never raises."""
    global _cache
    try:
        from memory import facts, memory_manager as mm
        stat = mm.MEMORY_PATH.stat()
        mark = (str(mm.MEMORY_PATH), stat.st_mtime_ns, stat.st_size)
        if _cache[0] != mark:
            rows = [(facts.stamp(e), read(facts.value_of(e))) for k, e in (mm.load_memory().get("notes") or {}).items()
                    if is_word("notes", k)]
            _cache = (mark, [r for _s, r in sorted(rows, key=lambda t: t[0], reverse=True) if r])
        return _cache[1]
    except FileNotFoundError:
        return []
    except Exception as e:
        print(f"[Names] not read: {type(e).__name__}: {e}")
        return []


def learn(word: str, say: str = "", heard=()) -> dict | None:
    """Keep how a word is said and what it was taken for, on top of what is known about it. None when there is no word."""
    word = _clean(word)
    if not word or word.lower() in NEVER:
        return None
    known = next((w for w in words() if w["word"].lower() == word.lower()), None) or {"word": word, "say": "", "heard": []}
    if word.islower():                                    # said again without its capital
        word = known["word"]
    heard = [heard] if isinstance(heard, str) else list(heard or ())
    new = [h for h in (_clean(x) for x in heard) if len(h) > 1 and h.lower() not in NEVER and h.lower() != word.lower()]
    entry = {"word": word, "say": _clean(say, 60) or known["say"],
             "heard": list({h.lower(): h for h in reversed([*new, *known["heard"]])}.values())[::-1][:MAX_HEARD]}
    from memory import memory_manager as mm
    mm.update_memory({"notes": {key_of(word): {"value": write(entry), "source": "user"}}})
    return entry


# ── using it ──────────────────────────────────────────────────────────────────
def lexicon() -> dict:
    """{word: how to write it for a voice that reads English}, for the backup voices."""
    return {w["word"]: w["say"] for w in words() if w["say"]}


def vocabulary(limit: int = 100) -> list[str]:
    """The names a recogniser should know, the assistant's and the user's first."""
    try:
        from core import manners
        from memory.config_manager import get_assistant_name
        first = [get_assistant_name() or "Jarvis", manners.current_name()]
    except Exception:
        first = ["Jarvis"]
    return list(dict.fromkeys(w for w in [*first, *(w["word"] for w in words())] if w))[:limit]


def _forms(taught: list[dict]) -> dict:
    out = {}
    for w in reversed(taught):                            # the newest wins
        for f in [*w["heard"], w["word"]]:
            if f.lower() not in NEVER:
                out[f.lower()] = w["word"]
    return out


def fix(text: str, taught: list[dict] | None = None) -> str:
    """What was heard with the taught names in it. "Shovel" becomes Siobhan only where a name stands: written with a
    capital inside a sentence, or right after "call", "tell", "with" and the like. "Buy a shovel" stays."""
    forms = _forms(words() if taught is None else taught)
    if not text or not forms:
        return text
    alt = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))

    def swap(m: re.Match) -> str:
        before = text[:m.start()]
        named = m.group()[0].isupper() and bool(re.search(r"[^\s.!?…][\s\"'(]*$", before))
        led = re.search(rf"(?:^|\W)(?:{_LEAD})\s+$", before, re.I)
        return forms[m.group().lower()] if named or led else m.group()
    return re.sub(rf"(?<![\w'-])(?:{alt})(?![\w-])", swap, text, flags=re.I)


HOW = ('When the user says how a name or word is pronounced, or corrects one you said or heard wrongly ("it\'s pronounced...", '
       '"no, I said..."), save it at once with {tool}, then say the name once, correctly. If you can\'t tell the spelling, ask them to spell it.')


def prompt_block(tool: str = "manners (action learn_word)") -> str:
    lines = []
    for w in words()[:60]:
        lines.append(f"- {w['word']}" + (f': say "{w["say"]}"' if w["say"] else "") +
                     (f" (may reach you as {', '.join(w['heard'])})" if w["heard"] else ""))
    return "[NAMES AND WORDS]\n" + HOW.format(tool=tool) + "\n" + (
        "The user taught you these. Say them this way, write them as spelled here, and never read the respelling out:\n"
        + "\n".join(lines) + "\n" if lines else "")
