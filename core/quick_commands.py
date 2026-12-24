"""
core/quick_commands.py — clear, common commands run by rules, before any AI model.

"volume to 30", "AC off", "set a timer for ten minutes", "what time is it": a pattern
settles these in microseconds, where the model needs a second or two and part of the
day's quota. This is Tier 0 of Milena's design (Yugam2508/milena, voice/intents.py):
deterministic code first, the model for everything else.

THE ONE RULE: when in doubt, it is not ours. A pattern must match the WHOLE request, and
anything with a hint of more in it ("open Spotify and play jazz", "remind me every day")
returns None and goes to the model exactly as before. A rule whose tool then fails also
hands the request on, so a rule can only ever save time.

    match(text)        -> Quick(tool, args, say, voice) | None
    CASES_FILE         -> wordings and what each must give. The phone app keeps its own copy
                          of the rules (Kotlin) and must pass the same cases, so both agree.

Two ways in, both wired in main.py:
  * text (typed, or sent from the phone) and speech recognised on this PC: every rule.
  * speech going straight to Gemini Live: Gemini hears it too and will act on it a moment
    later, so only rules marked `voice` may run (doing them twice changes nothing), and
    Gemini's own call for the same thing is answered from the first one. See Ledger.

Small parsers (numbers, clock times, sums) are shared with core/offline_brain.py.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from core import offline_brain as ob

NAMESPACE = "quick_commands"
CASES_FILE = Path(__file__).with_name("quick_commands_cases.json")


@dataclass
class Quick:
    tool: str = ""                              # "" = nothing to run, `say` is the answer
    args: dict = field(default_factory=dict)
    say: str = ""                               # said when the tool reports success; "" = use its result
    voice: bool = False                         # safe when Gemini hears the same words


# ── what sends a request to the model instead ─────────────────────────────────

_REPEATS = re.compile(r"\b(?:every|each|daily|weekly|monthly|weekdays?|weekends?|whenever|when|if|unless|until|"
                      r"before|after|then)\b", re.I)
_OTHER_DAY = re.compile(r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|next|week|month|"
                        r"january|february|march|april|june|july|august|september|october|november|december|"
                        r"\d{1,2}(?:st|nd|rd|th))\b", re.I)
_NOT_AN_APP = re.compile(r"\b(?:and|then|to|from|in|on|with|for|of|that|this|it|my|your|a|an|new|last|latest|"
                         r"file|files|folder|document|pdf|tab|tabs|page|window|door|gate|blinds?|curtains?|garage|"
                         r"windows|everything|all|app|apps|screen|display|monitor|link|image|photo|picture|report|email|emails)\b", re.I)


def _reminder(rule: Callable) -> Callable:
    def go(m, now):
        msg = (m.groupdict().get("msg") or "").strip()
        if _REPEATS.search(msg) or _OTHER_DAY.search(msg):
            return None
        got = rule(m, now)
        if got is None:
            return None
        tool, args = got
        at = dt.datetime.strptime(f"{args['date']} {args['time']}", "%Y-%m-%d %H:%M")
        day = "" if at.date() == now.date() else " tomorrow" if at.date() == now.date() + dt.timedelta(days=1) \
            else f" on {at.day} {at:%B}"
        what = "I'll remind you" if msg else "Alarm set" if args["message"] == "Alarm" else "Timer set, ends"
        return Quick(tool, args, f"{what} at {at:%I:%M %p}{day}.".replace(" 0", " "))
    return go


def _app(m) -> Optional[str]:
    app = m["app"].strip()
    if len(app.split()) > 3 or _NOT_AN_APP.search(app) or ob._WEBSITES.search(app):
        return None
    return app


def _open(m, now):
    app = _app(m)
    return app and Quick("open_app", {"app_name": app}, f"Opening {app}.", True)


def _close(m, now):
    app = _app(m)
    return app and Quick("computer_control", {"action": "close_app", "app_name": app}, f"Closed {app}.")


def _setting(action: str, say: str, voice: bool = False, **extra) -> Callable:
    return lambda m, now: Quick("computer_settings", {"action": action, **extra}, say, voice)


def _level(m, now):
    got = ob._level(m, now)
    if got is None:
        return None
    kind = "Brightness" if got[1]["action"].startswith("bright") else "Volume"
    return Quick(*got, f"{kind} at {got[1]['value']}.", True)


def _step(m, now):
    got = ob._step(m, now)
    kind, way = got[1]["action"].split("_")
    return Quick(*got, f"{kind.capitalize()} {way}.")


def _ac(m, now):
    on = m["on"].lower() == "on"
    return Quick("aircon", {"action": "send", "command": "on" if on else "off"}, f"AC {'on' if on else 'off'}.", True)


def _ac_temp(m, now):
    t = ob.number(m["n"])
    if t is None or not 16 <= t <= 30 or t != int(t):
        return None
    return Quick("aircon", {"action": "send", "temperature": int(t)}, f"AC at {int(t)}.", True)


def _ac_later(m, now):
    cmd = m["on"].lower()
    if m.groupdict().get("unit"):
        mins = ob.duration_minutes(m["n"], m["unit"])
        if not mins or not 1 <= mins <= 24 * 60:
            return None
        n = int(mins) if mins == int(mins) else mins
        return Quick("aircon", {"action": "schedule", "command": cmd, "in_minutes": n},
                     f"AC {cmd} in {m['n']} {m['unit']}.")
    at = ob.clock(m["at"], now)
    if at is None:
        return None
    return Quick("aircon", {"action": "schedule", "command": cmd, "at": at.strftime("%Y-%m-%dT%H:%M")},
                 f"AC {cmd} at {at:%I:%M %p}.".replace(" 0", " "))


def _light(m, now):
    where = (m["where"] or "").strip()
    if re.search(r"\b(?:and|except|but|all|traffic|flash|head|torch)\b", where, re.I) or len(where.split()) > 3:
        return None
    target = f"{where} {m['thing']}".strip()
    on = m["on"].lower() == "on"
    return Quick("home_assistant", {"action": "turn_on" if on else "turn_off", "target": target},
                 f"{target.capitalize()} {'on' if on else 'off'}.", True)


def _shopping(m, now):
    items = m["i"].strip()
    return None if ob._WEBSITES.search(items) else \
        Quick("shopping_list", {"action": "add", "items": items}, f"Added {items}.")


_CLEAR_DAY = (r"(?:(?:i'?m|i am) (?:sick|ill|not feeling well|unwell)(?: today)?,? (?:so )?(?:please )?)?"
              r"clear (?:my|the) (?P<part>morning|afternoon|evening|day)(?: (?P<day>today|tomorrow))?")
_ON_A_CALL = (r"(?:i'?m|i am) (?P<why>on a call|on the phone|in a meeting)(?: now| right now)?"
              rf"(?:[,.]? (?:so )?(?:please )?give me (?:some|a few|{ob._N}) (?:minutes?|mins?))?")


def _clear_day(m, now):
    args = {"action": "change", "range": (m["day"] or "today").lower()}
    args.update({"morning": {"until_time": "12:00"}, "afternoon": {"from_time": "12:00"},
                 "evening": {"from_time": "18:00"}}.get(m["part"].lower(), {}))
    return Quick("calendar_control", args)


def _on_a_call(m, now):
    args = {"action": "pause", "reason": m["why"].lower()}
    if m["n"]:
        n = ob.number(m["n"])
        if not n or not 1 <= n <= 480:
            return None
        args["minutes"] = int(n)
    return Quick("conversation", args, "I'll be quiet.")


def _answer(fn: Callable) -> Callable:
    """A sentence, or a sum the calculator tool answers."""
    def go(m, now):
        got = fn(m, now)
        return None if got is None else Quick(say=got) if isinstance(got, str) else Quick(*got)
    return go


_TASK = r"[\w' -]{2,60}?"
_NOT_A_TASK = re.compile(r"\b(?:and|then|but|let|except|only|strict|strictly|with|without|no|if|this|that|it|me|you|"
                         r"what|today)\b", re.I)
_FOCUS = (rf"(?:(?:start|begin|help me) )?(?:to )?focus(?:ing)?(?: time| session| mode)?(?: on (?P<task>{_TASK}))? "
          rf"for {ob._N}[\s-]?{ob._UNIT}(?: on (?P<task2>{_TASK}))?"
          rf"|(?:(?:start|begin|do) )?(?:a |an )?(?P<n2>{ob._NUM[1:-1]})[\s-]?(?P<unit2>{ob._UNIT[8:-1]}) "
          rf"(?:of )?focus(?: time| session)?(?: on (?P<task3>{_TASK}))?"
          r"|(?:start|begin) (?:a |my )?focus(?:ing| time| session| mode)?|focus (?:time|mode)(?: on)?")
_FOCUS_OVER = (r"(?:stop|end|cancel|finish|quit) (?:the |my |this )?focus(?:ing)?(?: time| session| mode)?(?: now)?"
               r"|focus (?:time|mode) off|(?:i'?m|i am) done focus(?:ing|sing)")


def _focus(m, now):
    task = (m["task"] or "").strip()
    mins = 60 if not m["n"] else ob.duration_minutes(m["n"], m["unit"])
    if (not mins or not 5 <= mins <= 480 or mins != int(mins) or _NOT_A_TASK.search(task)
            or _REPEATS.search(task) or _OTHER_DAY.search(task)):
        return None
    return Quick("focus_guard", {"action": "start", "minutes": int(mins), **({"task": task} if task else {})})


from core.closing import GOODNIGHT  # noqa: E402

_AC = r"(?:the |my )?(?:ac|a\.c\.|a/c|air ?con|air ?conditioner|air ?conditioning)"
_ON = r"(?P<on>on|off)"
_PUT = r"(?:turn|switch|put)"
_LIGHT = r"(?:the |my )?(?P<where>(?:[\w']+ ){0,3}?)(?P<thing>lights?|lamps?)"
_MUSIC = r"(?:the |this |my )?(?:music|song|track|video|playback)"

_RULES: list[tuple[str, Callable]] = [
    (r"(?:what(?:'s| is) the time|what time is it|time)(?: now| right now)?", _answer(ob._time)),
    (r"(?:what(?:'s| is) (?:the|today's) date|what day is it)(?: today)?", _answer(ob._date)),
    # the AC: a remote code is one complete state, so sending it twice changes nothing
    (rf"{_PUT} {_ON} {_AC}|{_PUT} {_AC} (?P<on2>on|off)|{_AC} (?P<on3>on|off)", _ac),
    (rf"(?:(?:set|turn|put|change|make) )?{_AC} (?:to |at )?{ob._N}(?: ?°(?: ?c)?| degrees?(?: celsius)?)?", _ac_temp),
    (rf"{_PUT} {_ON} {_AC} (?:in {ob._N} {ob._UNIT}|at {ob._AT})"
     rf"|{_PUT} {_AC} (?P<on2>on|off) (?:in (?P<n2>{ob._NUM[1:-1]}) (?P<unit2>{ob._UNIT[8:-1]})"
     rf"|at (?P<at2>{ob._AT[6:-1]}))", _ac_later),
    # lights
    (rf"{_PUT} {_ON} {_LIGHT}", _light),
    (rf"{_PUT} (?:the |my )?(?P<where>(?:[\w']+ ){{0,3}}?)(?P<thing>lights?|lamps?) {_ON}", _light),
    # sound and screen
    (rf"(?:set |put |turn )?(?:the |my )?{ob._LVL}(?: up| down)? (?:to |at )?{ob._N}(?: ?%| percent)?", _level),
    (rf"(?P<dir>raise|increase|lower|reduce|decrease) (?:the )?{ob._LVL}(?: by {ob._N}(?: ?%| percent)?)?", _step),
    (rf"(?:turn )?(?:the )?{ob._LVL} (?P<dir>up|down)(?: by {ob._N}(?: ?%| percent)?)?", _step),
    (rf"turn (?P<dir>up|down) (?:the )?{ob._LVL}(?: by {ob._N}(?: ?%| percent)?)?", _step),
    (r"mute(?: the)?(?: sound| volume| pc| computer)?", _setting("mute", "Muted.", True)),
    (r"unmute(?: the)?(?: sound| volume| pc| computer)?", _setting("unmute", "Sound on.", True)),
    (rf"(?:play|pause|resume) {_MUSIC}", _setting("media_play_pause", "Done.")),
    (r"(?:play |go to )?(?:the )?next (?:song|track)|skip (?:the |this )?(?:song|track)",
     _setting("media_next", "Next track.")),
    (r"(?:play |go to )?(?:the )?(?:previous|last) (?:song|track)", _setting("media_previous", "Previous track.")),
    (r"(?:take a )?screenshot", _setting("screenshot", "")),
    (r"lock (?:the |my |this )?(?:pc|computer|screen|laptop)", _setting("lock_screen", "Locked.", True)),
    (r"turn (?:off (?:the |my )?(?:screen|display|monitor)|(?:the |my )?(?:screen|display|monitor) off)",
     _setting("sleep_display", "Screen off.")),
    # timers and reminders
    (rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |in )?{ob._N}[\s-]?{ob._UNIT}(?: (?:to|for) (?P<msg>.+))?",
     _reminder(ob._in_reminder)),
    (rf"(?:set |start )?(?:a |an )?{ob._N}[\s-]?{ob._UNIT} timer", _reminder(ob._in_reminder)),
    (rf"remind me in {ob._N} {ob._UNIT} (?:to|that|about) (?P<msg>.+)", _reminder(ob._in_reminder)),
    (rf"remind me (?:to|that|about) (?P<msg>.+) in {ob._N} {ob._UNIT}", _reminder(ob._in_reminder)),
    (rf"(?:wake me(?: up)?|(?:set )?(?:a |an )?alarm)(?: (?P<day>today|tomorrow))? (?:at|for) {ob._AT}",
     _reminder(ob._at_reminder)),
    (rf"remind me(?: (?P<day>today|tomorrow))? at {ob._AT} (?:to|that|about) (?P<msg>.+)", _reminder(ob._at_reminder)),
    (rf"remind me (?:to|that|about) (?P<msg>.+?)(?: (?P<day>today|tomorrow))? at {ob._AT}",
     _reminder(ob._at_reminder)),
    # lists
    (r"(?:add|put) (?P<i>.+?) (?:to|on) (?:the|my) (?:shopping|grocery|groceries)(?: list)?", _shopping),
    # trips: read from what is kept here, so they work on a plane too
    (r"(?:what|which) trips (?:are|do i have) (?:coming up|planned)|(?:show me |what are )?my trips",
     lambda m, now: Quick("trips", {"action": "list"})),
    (r"(?:when(?:'s| is)|what time is|what(?:'s| is)|show me) my (?:next )?(?:flight|train)(?: home)?",
     lambda m, now: Quick("trips", {"action": "plan", "ask": "flight"})),
    (r"where (?:am i|are we) (?:staying|sleeping)(?: tonight)?|(?:what(?:'s| is)|where(?:'s| is)|show me) (?:my|the) "
     r"hotel(?:'s)?(?: address)?",
     lambda m, now: Quick("trips", {"action": "plan", "ask": "stay"})),
    (r"(?:show me |what(?:'s| is) )?(?:my|the) (?:trip|travel) plan|(?:show me )?my (?:trip|itinerary)",
     lambda m, now: Quick("trips", {"action": "plan"})),
    # the whole request is goodnight: the user's own routine, whatever is in it (core/closing.py). Not by
    # the voice rule: it may lock or switch off the PC, and the room may hear "goodnight" meant for someone else.
    (GOODNIGHT, lambda m, now: Quick("home_routines", {"action": "run", "name": "goodnight"})),
    # Two that the small offline model gets wrong. The calendar shows what it would move and asks first.
    (_CLEAR_DAY, _clear_day),
    (_ON_A_CALL, _on_a_call),
    # Jarvis itself
    (r"(?:walk|guide|take) me through (?:the |your )?(?:set ?up|setting (?:you )?up|testing)(?: and testing)?"
     r"|(?:carry on|continue|go on) with (?:the |my )?(?:guided )?set ?up", lambda m, now: Quick("first_day", {"action": "start"})),
    (r"(?:check|test) yourself(?: out)?|(?:run|do|start) (?:a |the |your )?self[ -]?(?:check|test)",
     lambda m, now: Quick("self_check", {"action": "start"}, "Checking myself. You'll hear a short sound.")),
    # focus time, on this PC and the phone. Stopping twice changes nothing, so the voice rule may do it at once.
    (_FOCUS, _focus),
    (_FOCUS_OVER, lambda m, now: Quick("focus_guard", {"action": "stop"}, "Focus is over.", True)),
    # what is open or copied, on the other device (plugins/pick_up.py)
    (r"(?:open|send|put|show) (?:this|the) (?P<what>(?:web ?)?page|website|tab|article|document|doc) (?:to|on|onto) my phone",
     lambda m, now: Quick("pick_up", {"action": "to_phone", "what": "document" if m["what"].lower().startswith("doc") else "page"})),
    (r"(?:send|copy|put) (?:what i(?: just)? copied|my clipboard) (?:to|on|onto) my phone",
     lambda m, now: Quick("pick_up", {"action": "to_phone", "what": "copied"})),
    (r"(?:open|show me|bring up|pull up) what i (?:had|have|was) (?:open |reading |looking at )?on my phone",
     lambda m, now: Quick("pick_up", {"action": "from_phone", "what": "any"})),
    (r"(?:get|copy|paste) what i(?: just)? copied on my phone",
     lambda m, now: Quick("pick_up", {"action": "from_phone", "what": "copied"})),
    # sums, then apps last
    (r"convert (?P<a>.+?) (?:to|into|in) (?P<b>.+)", _answer(ob._convert)),
    (r"(?:what(?:'s| is)|calculate|how much is) (?P<e>.+)", _answer(ob._sum)),
    (r"(?:close|quit|exit) (?P<app>[\w .+&'-]{2,40})", _close),
    (r"(?:open|launch) (?:up )?(?:the )?(?P<app>[\w .+&'-]{2,40}?)(?: app)?", _open),
]
RULES = [(re.compile(p, re.I), fn) for p, fn in _RULES]


class _Groups:
    """A match whose alternatives (on, on2, on3) read as one group."""

    def __init__(self, m):
        self._d = {}
        for k, v in m.groupdict().items():
            base = k.rstrip("0123456789")
            if self._d.get(base) is None:
                self._d[base] = v

    def __getitem__(self, k):
        return self._d[k]

    def groupdict(self):
        return dict(self._d)


# ── the time somewhere else (core/world_time.py; WorldTime.kt on the phone) ───

_PLACE = r"(?P<place>[\w .'-]{2,40}?)"
_BARE = r"(?!(?:in|to|at|here|my) )"                    # "9am London time", not "9am in London time"
_WHEN = r"(?P<at>\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)|\d{1,2}:\d{2})"
_NOW = r"(?: now| right now)?"
_ASK_TIME = r"(?:what(?:'s| is) the time|what time is it|time)"
_WORLD: list[tuple[str, str]] = [
    ("home", rf"{_ASK_TIME}{_NOW} (?:at|back) home{_NOW}"),
    ("in", rf"{_ASK_TIME}{_NOW} in {_PLACE}{_NOW}"),
    ("diff", rf"(?:what(?:'s| is) )?(?:the )?time difference (?:with|to|from|between here and|between us and) {_PLACE}"),
    ("diff", rf"how (?:far|many hours) (?:ahead|behind) is {_PLACE}"),
    ("there", rf"(?:what(?:'s| is)|what time is|convert) {_WHEN} {_BARE}{_PLACE} time"
              r"(?: (?:here|in my time|for me|my time|to my time|to local time|local time|to here))?"),
    ("there", rf"convert {_WHEN}(?: in)? {_PLACE}(?: time)? to (?:my time|my local time|local time|local|here)"),
    ("here", rf"(?:what(?:'s| is)|what time is|convert) {_WHEN} (?:here |my time |in my time )?(?:in|to) {_PLACE}(?: time)?"),
    ("set", rf"(?:my )?home (?:is|is in|city is|time zone is|timezone is) {_PLACE}"),
    ("set", rf"set (?:my )?home(?: city| time zone| timezone)? (?:to|as) {_PLACE}"),
    ("now", rf"{_ASK_TIME}{_NOW}"),
]
WORLD = [(kind, re.compile(p, re.I)) for kind, p in _WORLD]
_UNSET = object()


def _world(t: str, now: dt.datetime, here, home) -> Optional[Quick]:
    from core import world_time as wt
    for kind, rx in WORLD:
        m = rx.fullmatch(t)
        if not m:
            continue
        if home is _UNSET:
            home = wt.home()
        if kind == "now":
            return Quick(say=wt.now_with_home(now, here, home)) if home is not None else None
        if kind == "home":
            return Quick(say=wt.at_home(now, here, home))
        place = wt.find(m["place"])
        if place is None:
            continue
        if kind == "set":
            return Quick("world_clock", {"action": "home", "place": m["place"].strip()}, f"Home is {place.name} now.")
        if kind == "in":
            return Quick(say=wt.time_in(place, now, here))
        if kind == "diff":
            return Quick(say=wt.diff_sentence(place, now, here))
        local = now.astimezone(here).replace(tzinfo=None) if now.tzinfo else now
        if kind == "here":
            when = ob.clock(m["at"], local)
            return Quick(say=wt.here_to_there(when, place, here)) if when else None
        there = (now if now.tzinfo else now.replace(tzinfo=here)).astimezone(place.tz()).replace(tzinfo=None)
        when = ob.clock(m["at"], there)
        return Quick(say=wt.there_to_here(when, place, here)) if when else None
    return None


def match(text: str, now: Optional[dt.datetime] = None, here=None, home=_UNSET) -> Optional[Quick]:
    """What to do for this request, or None: it is the model's.

    `here` is this device's time zone (default: the clock's own) and `home` a world_time.Place or None
    (default: the saved home); both only matter for questions about the time."""
    raw = (text or "").strip().replace("\u2019", "'")
    if not raw or len(raw) > 200 or raw.startswith("["):    # "[…]": a message from the app, or a guest
        return None
    t = ob.clean(raw)
    now = now or dt.datetime.now()
    if here is None:
        here = (now if now.tzinfo else now.astimezone()).tzinfo
    got = _world(t, now, here, home)
    if got:
        return got
    from core import interpreting
    pair = interpreting.asks(t)
    if pair:
        return Quick("interpreter", {"action": "start", "language_a": pair[0], "language_b": pair[1]},
                     f"Interpreting between {pair[0]} and {pair[1]}.", True)
    for rx, fn in RULES:
        m = rx.fullmatch(t)
        if m:
            got = fn(_Groups(m), now)
            if got:
                return got
    return None


# ── whether the rules may act at all right now ────────────────────────────────

def settings() -> dict:
    try:
        from memory.config_manager import get_plugin_config
        c = get_plugin_config(NAMESPACE) or {}
    except Exception:
        c = {}
    return {"enabled": c.get("enabled", True) is not False, "voice": c.get("voice", True) is not False}


def allowed() -> bool:
    """Off while every word is content (dictation, notes, interpreting) or needs a yes first."""
    if not settings()["enabled"]:
        return False
    try:
        from memory.config_manager import get_plugin_setting
        if get_plugin_setting("conversation", "careful_mode", False):
            return False
        from core import dictation
        if dictation.active():
            return False
    except Exception:
        return False
    from core import interpreting
    return not interpreting.active()


def answer(q: Quick, result: str) -> Optional[str]:
    """The sentence for the user, or None when the tool did not manage it (the model takes over)."""
    if not q.tool:
        return q.say
    r = str(result or "")
    from core import outcome
    if outcome.is_problem(r) or r.startswith(("Tool '", "Plugin '", "Action '", "The '", "Sir, the '")):
        return None
    if "[CONFIRMATION_PENDING]" in r or not q.say:
        return ob.spoken(r)
    return q.say


# ── not doing it twice ────────────────────────────────────────────────────────

class Ledger:
    """What a voice rule is doing or has just done, for the moment Gemini asks for the same."""

    KEEP_S = 12.0

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._last: Optional[tuple[float, str, dict, Future]] = None

    def begin(self, q: Quick) -> Future:
        """Before the tool starts. Finish with set_result(text), or None when it failed."""
        f: Future = Future()
        with self._lock:
            self._last = (self._clock(), q.tool, dict(q.args), f)
        return f

    def claim(self, tool: str, args: dict) -> Optional[Future]:
        """The rule's run if this call repeats it. Good for one call; a different value
        (Gemini heard 13, the rule heard 30) is not a repeat and runs."""
        with self._lock:
            if self._last is None:
                return None
            at, name, had, f = self._last
            if self._clock() - at > self.KEEP_S:
                self._last = None
                return None
            if tool != name or not _same(had, args or {}):
                return None
            self._last = None
            return f


def _same(a: dict, b: dict) -> bool:
    def norm(v):
        s = str(v).strip().lower().rstrip("%").strip()
        try:
            return str(float(s))
        except ValueError:
            return s
    return all(k in b and norm(b[k]) == norm(v) for k, v in a.items())
