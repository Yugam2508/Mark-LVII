"""
core/offline_brain.py — the assistant's basics with no internet and no local model.

A command matcher shaped like a language model provider (`chat()` yielding text and
tool calls), so the pipeline engine can use it exactly where it would use Ollama.
"volume to 30", "open Spotify", "remind me in 20 minutes to check the oven", "what's
12% of 340" are turned into the same tool calls Gemini would make.

It guesses nothing. A sentence it does not recognise in full is answered honestly and
kept for when the internet is back (core/offline.remember_question); it is never
stretched into the nearest command. Text the app injects by itself (briefings, alerts
phrased as instructions to a model) is ignored: only words marked with `note_user()`
are the user's, and everything the app wants seen is on a card already.
"""
from __future__ import annotations

import datetime as dt
import itertools
import re
from typing import Any, Callable, Optional

_ids = itertools.count(1)
_user_said: list[str] = []


def note_user(text: str) -> None:
    """Typed, spoken or sent from the phone: these words really are the user's."""
    t = (text or "").strip()
    if t:
        _user_said.append(t)
        del _user_said[:-10]


# ── small parsers ─────────────────────────────────────────────────────────────

_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
          "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60,
          "ninety": 90, "half": 50, "max": 100, "maximum": 100, "full": 100, "hundred": 100, "a hundred": 100}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted((w.replace(" ", r"[\s-]") for w in _WORDS), key=len, reverse=True)) + ")"


def number(word: str) -> Optional[float]:
    w = re.sub(r"[\s-]+", " ", (word or "").strip().lower())
    if w in _WORDS:
        return float(_WORDS[w])
    try:
        return float(w)
    except ValueError:
        return None


def clean(text: str) -> str:
    """The request without the name, the politeness and the full stop."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"^\[GUEST\]\s*", "", t)
    lead = (r"^(?:(?:hey|ok|okay|hi|yo)[\s,]+)?(?:jarvis\b[\s,.!]*)?"
            r"(?:(?:please|can you|could you|would you|will you|i want you to|just)\s+)*")
    t = re.sub(lead, "", t, flags=re.I)
    t = re.sub(r"[\s,]*(?:\b(?:please|for me|thanks|thank you|jarvis)\b[\s,.!?]*)+$", "", t, flags=re.I) or t
    return t.strip(" .!?,")


def duration_minutes(amount: str, unit: str) -> Optional[float]:
    n = number(amount)
    if n is None:
        return None
    u = unit.lower()
    return n / 60 if u.startswith("s") else n * 60 if u.startswith("h") else n


def clock(text: str, now: dt.datetime, tomorrow: bool = False) -> Optional[dt.datetime]:
    """The next time the clock shows this: '5pm', '17:30', '7' (the coming 7 o'clock), '07:30' (in the
    morning). `tomorrow`: that time tomorrow, where 1 to 6 without am or pm is the afternoon."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?:\s*o'?clock)?", text.strip().lower())
    if not m:
        return None
    h, mi, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if mi > 59 or h > 23 or (half and not 1 <= h <= 12):
        return None
    if half:
        h = h % 12 + (12 if half == "pm" else 0)
    plain = not half and not m.group(1).startswith("0")
    t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if tomorrow:
        return t + dt.timedelta(days=1, hours=12 if plain and 1 <= h <= 6 else 0)
    if t <= now and plain and h < 12 and t + dt.timedelta(hours=12) > now:
        return t + dt.timedelta(hours=12)
    return t if t > now else t + dt.timedelta(days=1)


def _reminder(when: dt.datetime, message: str) -> tuple[str, dict]:
    return "reminder", {"date": when.strftime("%Y-%m-%d"), "time": when.strftime("%H:%M"), "message": message}


def _up_to_minute(t: dt.datetime) -> dt.datetime:
    """Reminders fire on whole minutes: round up, never early."""
    return t if t.second == t.microsecond == 0 else t.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)


# ── the commands ──────────────────────────────────────────────────────────────
# A rule is (pattern that must match the WHOLE request, handler). The handler returns
# a sentence to say, a (tool, args) call, or None for "not mine after all".

HELP = ("I'm offline, so only the basics work: open or close apps, volume, brightness, music keys, timers and "
        "reminders, notes, the shopping list, sums and unit conversions, find a file, lock the PC, "
        "the time and system status.")

_WEBSITES = re.compile(r"\b(?:youtube|gmail|google|netflix|reddit|twitter|instagram|facebook|website|web ?page)\b"
                       r"|\.(?:com|org|net|sg|io)\b", re.I)


def _setting(action: str, **extra) -> Callable:
    return lambda m, now: ("computer_settings", {"action": action, **extra})


def _level(m, now):
    n = number(m["n"])
    if n is None or not 0 <= n <= 100:
        return None
    kind = "brightness" if m["what"].lower().startswith("bright") else "volume"
    return "computer_settings", {"action": f"{kind}_set", "value": str(int(n))}


def _step(m, now):
    kind = "brightness" if m["what"].lower().startswith("bright") else "volume"
    up = m["dir"].lower() in ("up", "raise", "increase")
    n = number(m["n"]) if m["n"] else 10
    return "computer_settings", {"action": f"{kind}_{'up' if up else 'down'}", "value": str(int(n or 10))}


def _open(m, now):
    app = m["app"].strip()
    if _WEBSITES.search(app):
        return None
    return "open_app", {"app_name": app}


def _in_reminder(m, now):
    mins = duration_minutes(m["n"], m["unit"])
    if not mins or mins > 60 * 24 * 30:
        return None
    what = (m.groupdict().get("msg") or "").strip() or "Your timer is up"
    return _reminder(_up_to_minute(now + dt.timedelta(minutes=mins)), what)


def _at_reminder(m, now):
    when = clock(m["at"], now, tomorrow=(m.groupdict().get("day") or "").lower() == "tomorrow")
    if when is None:
        return None
    return _reminder(when, (m.groupdict().get("msg") or "").strip() or "Alarm")


def _in_files(m, now):
    where = (m["f"] or m["g"] or "").lower()
    named = "" if where in ("notes", "files", "documents", "papers") else where
    return "knowledge_base", {"action": "ask", "question": m["q"], **({"file": named} if named else {})}


def _sum(m, now):
    e = m["e"].strip()
    if not re.search(r"\d", e):
        return None
    e = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent) of\s+", r"\1/100 * ", e, flags=re.I)
    for a, b in ((r"\btimes\b|\bmultiplied by\b|×|(?<=\d)\s*x\s*(?=\d)", "*"), (r"\bdivided by\b|\bover\b|÷", "/"),
                 (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bsquared\b", "^2"), (r"\bcubed\b", "^3"),
                 (r"\bto the power of\b", "^"), (r"\bsquare root of\s+(\S+)", r"sqrt(\1)")):
        e = re.sub(a, b, e, flags=re.I)
    if not re.search(r"[-+*/^(]", e):
        return None
    try:
        from plugins import _units
        _units.evaluate(e)
    except Exception:
        return None                     # words, not a sum
    return "physics_calc", {"expression": e}


def _convert(m, now):
    a, b = m["a"].strip(), m["b"].strip()
    try:
        from plugins import _units
        _units.evaluate(a, b)
    except Exception:
        return None
    return "physics_calc", {"expression": a, "unit": b}


def _time(m, now):
    return f"It's {now.strftime('%I:%M %p').lstrip('0')}."


def _date(m, now):
    return f"It's {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."


_LVL = r"(?P<what>volume|sound|brightness|screen brightness)"
_UNIT = r"(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_N = "(?P<n>" + _NUM[1:]
_AT = r"(?P<at>\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?(?:\s*o'?clock)?)"

_RULES: list[tuple[str, Callable]] = [
    (r"(?:what(?:'s| is) the time|what time is it|time)(?: now)?", _time),
    (r"(?:what(?:'s| is) (?:the|today's) date|what day is it|what(?:'s| is) today)(?: today)?", _date),
    (r"(?:what can you do|help|what works)(?: offline| now)?", lambda m, now: HELP),
    (r"(?:hello|hi|hey|are you there|good (?:morning|afternoon|evening))", lambda m, now: "I'm here, offline for now."),
    (r"(?:stop|wait|never ?mind|cancel|quiet|shut up|that's all|thanks|thank you"
     r"|yes|yeah|yep|no|nope|confirm(?: it)?|go ahead|do it)", lambda m, now: ""),
    (r"(?:are (?:you|we) (?:online|offline)|is the (?:internet|wi-?fi) (?:down|back|working|up)(?: yet)?"
     r"|(?:how is|check) the (?:internet|connection))", lambda m, now: ("net_watch", {"action": "check"})),
    (r"(?:go |come )?back online|go online|(?:stop|end)(?: the)? (?:offline (?:test|mode|rehearsal)|rehearsal)",
     lambda m, now: ("offline_mode", {"action": "resume"})),
    (r"(?:what works|what can you do) without (?:the )?internet",
     lambda m, now: ("offline_mode", {"action": "status"})),
    # level
    (rf"(?:set |put |turn )?(?:the |my )?{_LVL}(?: up| down)? (?:to |at )?{_N}(?: ?%| percent)?", _level),
    (rf"(?P<dir>raise|increase|lower|reduce|decrease) (?:the )?{_LVL}(?: by {_N}(?: ?%| percent)?)?", _step),
    (rf"(?:turn )?(?:the )?{_LVL} (?P<dir>up|down)(?: by {_N}(?: ?%| percent)?)?", _step),
    (rf"turn (?P<dir>up|down) (?:the )?{_LVL}(?: by {_N}(?: ?%| percent)?)?", _step),
    (r"louder", _setting("volume_up", value="10")),
    (r"quieter|softer", _setting("volume_down", value="10")),
    (r"mute(?: the)?(?: sound| volume| pc| computer)?", _setting("mute")),
    (r"unmute(?: the)?(?: sound| volume| pc| computer)?", _setting("unmute")),
    # media
    (r"(?:play|pause|resume)(?: the)?(?: music| song| video| it| that)?", _setting("media_play_pause")),
    (r"(?:next|skip)(?: the| this)?(?: song| track| one)?", _setting("media_next")),
    (r"(?:previous|last|go back a)(?: song| track)", _setting("media_previous")),
    # the PC
    (r"(?:take a )?screenshot", _setting("screenshot")),
    (r"lock(?: the| my)?(?: pc| computer| screen| laptop)?", _setting("lock_screen")),
    (r"(?:show (?:me )?(?:the |my )?desktop|minimi[sz]e everything)", _setting("show_desktop")),
    (r"turn (?:off (?:the )?(?:screen|display)|(?:the )?(?:screen|display) off)", _setting("sleep_display")),
    (r"(?:shut ?down|turn off)(?: the| my| this)? (?:pc|computer|laptop)|shut ?down", _setting("shutdown")),
    (r"(?:restart|reboot)(?: the| my| this)?(?: pc| computer| laptop)?", _setting("restart")),
    (r"(?:system|computer|pc) status|how(?:'s| is) (?:my|the) (?:pc|computer|laptop)(?: doing)?",
     lambda m, now: ("system_status", {})),
    # timers and reminders
    (rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |in )?{_N}[\s-]?{_UNIT}(?: (?:to|for) (?P<msg>.+))?",
     _in_reminder),
    (rf"(?:set |start )?(?:a |an )?{_N}[\s-]?{_UNIT} timer", _in_reminder),
    (rf"remind me in {_N} {_UNIT}(?: (?:to|that|about) (?P<msg>.+))?", _in_reminder),
    (rf"remind me (?:to|that|about) (?P<msg>.+) in {_N} {_UNIT}", _in_reminder),
    (rf"(?:remind me|wake me(?: up)?|(?:set )?(?:a |an )?(?:alarm|reminder))(?: (?P<day>today|tomorrow))?"
     rf" (?:at|for) {_AT}(?: (?:to|that|about|for) (?P<msg>.+))?", _at_reminder),
    (rf"remind me (?:to|that|about) (?P<msg>.+?)(?: (?P<day>today|tomorrow))? at {_AT}", _at_reminder),
    # writing things down
    (r"(?:take a note|make a note|note|note down|write down|remember)(?: that|:)? (?P<t>.{3,})",
     lambda m, now: ("notes", {"action": "add", "text": m["t"].strip(), "where": "knowledge"})),
    (r"(?:read|show)(?: me)? my notes", lambda m, now: ("notes", {"action": "read", "where": "knowledge"})),
    (r"(?:add|put) (?P<i>.+?) (?:to|on) (?:the|my) (?:shopping|grocery|groceries)(?: list)?",
     lambda m, now: ("shopping_list", {"action": "add", "items": m["i"]})),
    (r"(?:what(?:'s| is) on|show(?: me)?|read) (?:the|my) (?:shopping|grocery) list",
     lambda m, now: ("shopping_list", {"action": "show"})),
    # looking things up on this PC
    (r"(?:what (?:do|does|did) (?:my|the) (?P<f>.{2,60}?) say (?:about|on)|(?:search|look in|check) my "
     r"(?P<g>notes|files|documents|papers) for) (?P<q>.{2,})", _in_files),
    (r"(?:find|where(?:'s| is)) (?:my |the |a )?(?P<q>.+?) (?:file|folder|document|pdf)",
     lambda m, now: ("file_finder", {"action": "find", "query": m["q"]})),
    (r"(?:what(?:'s| is) the )?weather(?: like)?(?: (?P<w>today|tomorrow|now|this week))?|will it rain(?: today)?",
     lambda m, now: ("weather_report", {"time": {"this week": "week"}.get(
         (m["w"] or "today").lower(), (m["w"] or "today").lower())})),
    # sums, then apps last: "open" takes any name
    (r"convert (?P<a>.+?) (?:to|into|in) (?P<b>.+)", _convert),
    (r"(?:what(?:'s| is)|calculate|how much is) (?P<e>.+)", _sum),
    (r"(?:close|quit|exit) (?P<app>(?!it$|that$|this$).{2,40})",
     lambda m, now: ("computer_control", {"action": "close_app", "app_name": m["app"].strip()})),
    (r"(?:open|launch|start|run) (?:up )?(?:the )?(?P<app>[\w .+&'-]{2,40}?)(?: app)?", _open),
]
RULES = [(re.compile(p, re.I), fn) for p, fn in _RULES]


def match(text: str, now: Optional[dt.datetime] = None):
    """A sentence, a (tool, args) pair, or None when nothing fits the whole request."""
    t = clean(text)
    now = now or dt.datetime.now()
    for rx, fn in RULES:
        m = rx.fullmatch(t)
        if m:
            out = fn(m, now)
            if out is not None:
                return out
    return None


# ── saying what a tool answered ───────────────────────────────────────────────

_FACT = re.compile(r'(\w+)=("([^"]*)"|\S+)')
_QUIET_FACTS = {"status", "action", "note", "reason", "question", "pid", "path", "verified"}
MAX_SPOKEN = 400


def spoken(result: str) -> str:
    """A tool result written for a model, as a sentence for a person."""
    try:
        from core import outcome
        raw = str(outcome.unwrap(result) or "")
    except Exception:
        raw = str(result or "")
    raw = raw.strip()
    if "action=knowledge_ask " in str(result) and raw.startswith("[1] "):   # the best passage and where it stands
        source, _, text = raw.split("\n\n[2] ")[0][4:].partition("\n")
        said = f"{source} says: {' '.join(text.split())}"
        return said if len(said) <= MAX_SPOKEN else said[:MAX_SPOKEN].rsplit(" ", 1)[0] + " …"
    if " action=pick_up " in str(result) and "status=failed" not in str(result):     # where it is now, or the tap it waits for
        told = {m[1]: m[3] for m in _FACT.finditer(str(result).partition("\n")[0]) if m[3]}
        if told.get("note"):
            return ". ".join(told[k][:1].upper() + told[k][1:] for k in ("note", "warning") if told.get(k)) + "."
    if "[CONFIRMATION_PENDING]" in raw:
        return "Please confirm it on the screen."
    if not raw.startswith("status="):
        return raw if len(raw) <= MAX_SPOKEN else raw[:MAX_SPOKEN].rsplit(" ", 1)[0] + " …"
    head, _, body = raw.partition("\n")
    head = head.split(" -- ")[0]
    facts = {m[1]: (m[3] if m[3] is not None else m[2]) for m in _FACT.finditer(head)}
    status = facts.get("status")
    if status == "failed":
        return f"That didn't work: {facts.get('reason', 'no reason given')}."
    if status == "ask":
        return facts.get("question", "Which one do you mean?")
    if status == "started":
        return "On it."
    if status == "unverified":
        return f"I asked for it, but couldn't confirm it worked: {facts.get('reason', '')}.".replace(": .", ".")
    if body.strip():
        return body.strip()[:MAX_SPOKEN]
    if facts.get("action") == "calendar_change" and facts.get("moved") == "0" and not body.strip():
        return "There's nothing there to move."
    if facts.get("action") == "home_run" and facts.get("name"):
        bad = facts.get("did_not_work")
        return f"The {facts['name']} routine is done" + (f", except {bad}." if bad else ".")
    rest = [f"{k.replace('_', ' ')} {v}" for k, v in facts.items() if k not in _QUIET_FACTS]
    return "Done. " + ", ".join(rest[:6]) + "." if rest else "Done."


# ── the provider ──────────────────────────────────────────────────────────────

class OfflineBrain:
    """`chat()` like every LLM provider; see providers/base.py for the contract."""

    model = "offline commands"
    base = ""

    def __init__(self):
        self.caps = {"tools": True, "tool_format": "openai", "vision": False,
                     "max_tools": None, "max_tool_chars": None}

    async def chat(self, messages: list[dict], tools: list[dict] | None = None, **_kw: Any):
        from providers.base import FunctionCall
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            # Every result since the call, in case one turn made several.
            for m in reversed(messages):
                if m.get("role") != "tool":
                    break
                last = m
            yield {"text": spoken(last.get("content") or "")}
            return
        text = last.get("content")
        if not isinstance(text, str):
            return
        text = text.strip()
        plain = re.sub(r"^\[GUEST\]\s*", "", text)
        if plain not in _user_said:
            return                      # an instruction from the app, meant for a model
        _user_said.remove(plain)
        got = match(plain)
        if isinstance(got, str):
            if got:
                yield {"text": got}
            return
        if got is None:
            from core import offline
            offline.remember_question(plain)
            yield {"text": "I'm offline and can't answer that yet. I'll bring it up when the internet is back."}
            return
        name, args = got
        known = {(t.get("function") or {}).get("name") for t in tools or []}
        if name not in known:
            yield {"text": f"That needs the {name.replace('_', ' ')} tool, which is switched off."}
            return
        yield {"tool_calls": [FunctionCall(id=f"off_{next(_ids)}", name=name, args=args)]}

    def probe(self) -> tuple[bool, str]:
        return True, "Basic commands, always available."
