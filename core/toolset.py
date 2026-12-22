"""
core/toolset.py — which abilities are declared to Gemini in full, and how it reaches the rest.

THE PROBLEM, MEASURED (Dec 2026)
    188 tools were declared in full for every session: 218,000 characters of schema plus a
    52,000 character prompt, roughly 65,000 tokens. The Live model holds 131,000, so half
    of its memory was gone before the first word, it was read again for every answer, and
    each request was a choice between 188 long descriptions.

WHAT HAPPENS NOW
    The tools used every day are declared as before. Every other one is a line in the
    prompt (its name and what it is for) and is run through ONE declared tool, `use_ability`:
    called with a name alone it hands back that ability's options, called with arguments it
    runs it. Nothing is removed; a rare ability costs one extra step the first time.

    What this user actually uses moves up by itself: every run is counted
    (memory/tool_usage.json, this PC only), and the most used extras are declared in full
    from the next start. Within one run the set never changes, because a resumed session
    expects the tools it began with.

    Turning it off: config "tool_loading": "all" declares everything, as before.

Gemini Live only. Local engines have their own budget (providers/schema.py).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

NAME = "use_ability"
USAGE_FILE = Path(__file__).resolve().parent.parent / "memory" / "tool_usage.json"
LEARNED_MAX = 14            # extras declared because this user uses them
LEARNED_CHARS = 18_000
_HALF_LIFE_S = 30 * 86400   # a month without use halves a tool's score
_LINE = 150                 # characters of description per undeclared ability

# Declared for everybody: everyday requests, and every tool core/prompt.txt sends the model to
# by name. Tools that keep talking while they work (NON_BLOCKING) are added by split(): only
# a declaration of their own can say that.
ALWAYS = frozenset("""
    system_status screen_process close_camera shutdown_jarvis save_memory recall_memory undo
    background_tasks browser_control computer_control computer_settings desktop_control file_controller
    file_processor open_app reminder routines send_message video_player weather_report web_search youtube_video
    aircon calendar_control clipboard conversation conversation_history daily_briefing dictation file_finder
    gmail_control home_assistant home_routines interpreter manners media_sessions my_day notes personality
    phone_control phone_messages shopping_list spotify_control stay_silent system_insight todo_list
    voice_control whatsapp_message
""".split())


def smart() -> bool:
    try:
        from memory.config_manager import load_api_keys
        return str(load_api_keys().get("tool_loading") or "smart").lower() != "all"
    except Exception:
        return True


# ── what this user uses ───────────────────────────────────────────────────────

_lock = threading.Lock()


def _usage() -> dict:
    try:
        d = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
        return {str(k): [float(v[0]), float(v[1])] for k, v in d.items()}
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
        return {}


def _score(entry: list, now: float) -> float:
    return entry[0] * 0.5 ** (max(0.0, now - entry[1]) / _HALF_LIFE_S)


def note_use(name: str, now: Optional[float] = None) -> None:
    """Count one run. A failure to write is never worth a word: it only affects ranking."""
    if name in ALWAYS or name == NAME:
        return
    now = now or time.time()
    with _lock:
        d = _usage()
        d[name] = [round(_score(d.get(name, [0.0, now]), now) + 1.0, 3), now]
        try:
            tmp = USAGE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            tmp.replace(USAGE_FILE)
        except OSError as e:
            print(f"[Tools] usage not saved: {e}")


def learned(now: Optional[float] = None) -> list[str]:
    """Extras worth declaring, most used first. Once is an accident; twice is a habit."""
    now = now or time.time()
    s = {k: _score(v, now) for k, v in _usage().items()}
    return [k for k in sorted(s, key=lambda k: (-s[k], k)) if s[k] >= 1.5]


# ── declared or listed ────────────────────────────────────────────────────────

def _name(d) -> str:
    return (d.get("name") if isinstance(d, dict) else getattr(d, "name", "")) or ""


def _size(d) -> int:
    return len(json.dumps(d, default=str)) if isinstance(d, dict) else 0


def split(decls: Iterable, favourites: Iterable[str] = ()) -> tuple[list, list]:
    """(declared in full, listed only), each in the original order."""
    decls = list(decls)
    by_name = {_name(d): d for d in decls}
    keep = {n for n, d in by_name.items() if n in ALWAYS or not isinstance(d, dict)
            or d.get("behavior") == "NON_BLOCKING"}
    room, slots = LEARNED_CHARS, LEARNED_MAX
    for n in favourites:
        if n in keep or n not in by_name or slots <= 0:
            continue
        cost = _size(by_name[n])
        if cost <= room:
            keep.add(n)
            room, slots = room - cost, slots - 1
    return [d for d in decls if _name(d) in keep], [d for d in decls if _name(d) not in keep]


def _short(text: str, limit: int = _LINE) -> str:
    t = " ".join(str(text or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    stop = max(cut.rfind(". "), cut.rfind("; "))
    return cut[:stop + 1] if stop > limit * 0.5 else cut.rsplit(" ", 1)[0] + "…"


def listing(decls: Iterable) -> str:
    return "\n".join(f"- {_name(d)}: {_short(d.get('description'))}" for d in decls)


def describe(declared: Iterable, listed: list) -> str:
    """The [WHAT YOU CAN DO] block: declared tools speak for themselves, the rest get a line."""
    own = ", ".join(_name(d) for d in declared if _name(d) != NAME)
    if not listed:
        return own
    return (f"Tools you call directly: {own}.\n\n"
            f"You can ALSO do everything below, just as really, through {NAME}. When one of these fits the "
            f"request better than a direct tool, use it: call {NAME} with its name to get its options, then "
            f"again with the arguments. Never tell the user you lack an ability that is on this list.\n"
            + listing(listed))


def declaration() -> dict:
    return {
        "name": NAME,
        "description": (
            "Runs any ability listed under [WHAT YOU CAN DO] that is not a tool of its own. First call it "
            "with only `ability`: it returns that ability's options (or simply runs it when there are none). "
            "Then call it again with `arguments`. Once you have seen an ability's options in this "
            "conversation, call it with its arguments straight away. Do not speak between the two calls."),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "ability": {"type": "STRING", "description": "Exact name from the list, e.g. 'habits'"},
                "arguments": {"type": "STRING", "description":
                              "The ability's options as a JSON object, e.g. {\"action\": \"list\"}"},
            },
            "required": ["ability"],
        },
    }


# ── use_ability, taken apart ──────────────────────────────────────────────────

def options(decl: dict) -> str:
    """An ability's own instructions and options, as the text the model gets back."""
    p = decl.get("parameters") or {}
    return (f"{decl.get('name')} has NOT run yet. {' '.join(str(decl.get('description') or '').split())}\n"
            f"Options (JSON schema): {json.dumps(p.get('properties') or {}, ensure_ascii=False)}\n"
            f"Required: {', '.join(p.get('required') or []) or 'none'}\n"
            f"Now call {NAME} again with ability='{decl.get('name')}' and arguments as a JSON object. "
            f"Say nothing until it has run.")


def _closest(name: str, names: Iterable[str]) -> list[str]:
    import difflib
    names = list(names)
    words = set(name.split("_"))
    near = difflib.get_close_matches(name, names, 3, 0.6)
    return near + [n for n in names if n not in near and words & set(n.split("_"))][:4]


def unwrap(args: dict, find: Callable[[str], Optional[dict]], names: Callable[[], Iterable[str]]):
    """What a use_ability call means: ("run", name, args) or ("tell", text for the model)."""
    name = str((args or {}).get("ability") or "").strip().lower().replace(" ", "_").replace("-", "_")
    decl = find(name) if name and name != NAME else None
    if decl is None:
        near = _closest(name, names()) if name else []
        return "tell", (f"There is no ability called '{name}'." + (f" Did you mean: {', '.join(near)}?" if near else "")
                        + " Use an exact name from the list in [WHAT YOU CAN DO].")
    schema = decl.get("parameters") or {}
    props, required = schema.get("properties") or {}, schema.get("required") or []
    raw = args.get("arguments")
    given = None
    if isinstance(raw, dict):
        given = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            given = json.loads(raw)
        except ValueError:
            return "tell", f"arguments was not valid JSON. {options(decl)}"
    # Arguments put beside `ability` instead of inside `arguments`.
    beside = {k: v for k, v in (args or {}).items() if k in props and k not in ("ability", "arguments")}
    if given is None and beside:
        given = beside
    if given is None:
        return ("run", name, {}) if not props else ("tell", options(decl))
    if not isinstance(given, dict):
        return "tell", f"arguments must be a JSON object. {options(decl)}"
    missing = [r for r in required if given.get(r) in (None, "")]
    unknown = [k for k in given if k not in props]
    if missing or unknown:
        why = " and ".join(([f"{', '.join(missing)} is missing"] if missing else [])
                           + ([f"there is no option {', '.join(unknown)}"] if unknown else []))
        return "tell", f"{why}. {options(decl)}"
    return "run", name, given
