"""
core/attention.py — the one place that decides whether JARVIS speaks up, when, and where.

Every feature that brings something up on its own (core/addons.notify) ends here. The feature says
WHAT there is to tell; this file decides the rest, by one set of rules:

    said now      you are at the PC, nobody is talking, and it hasn't just said something else
    waits         you are talking or it spoke a moment ago: said at the next pause. Several things
                  waiting are said together, once, most important first
    card, later   quiet hours, a call, someone else in the room, a film, a game, or you're away: a
                  silent card. When that ends you get ONE summary of what is still true
    another PC    you're away from this PC but using the other one: it tells you there
    phone         you're away from all of them (in quiet hours only urgent things)
    not at all    you were already told, here or on another device, or you asked not to hear these

IMPORTANCE
    urgent    a call, time to leave, an event about to start. Skips the pacing, never the quiet
              hours, and never talks over you.
    normal    the default.
    low       nice to know. Said only at a good moment, otherwise forgotten.
    asked     (a flag) the result of something you asked for. No pacing; it is the answer you are
              waiting for. In quiet hours it is said only if you were just talking to JARVIS.

LEARNING
    "Stop telling me about X" mutes a topic, "just show me X" makes it cards only, and a topic you cut
    off three times out of four becomes cards only by itself for two weeks
    (plugins/proactive_alerts.py has the voice side, including "why did you tell me that?").

`decide()` is a pure function of an item and a Moment. Everything it needs from the outside comes
through `env`, so whole days run in core/_attention_tests.py without a clock or a PC.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, fields
from typing import Any, Callable, Optional

NAMESPACE = "proactive"                 # settings live with the other proactive ones

LOW, NORMAL, URGENT = 0, 1, 2
_LEVELS = {"low": LOW, "normal": NORMAL, "urgent": URGENT}

ASKED_KINDS = {"task", "success", "error"}               # these only ever report on a request
ALWAYS_TOLD = {"leave", "call"}                          # said even if the same event just came up
GENERIC_KINDS = {"", "info", "warning", "warn", "error", "success", "task"}
EXPIRES_MIN = {"event": 30, "leave": 30, "call": 1, "weather": 60, "limit": 30}
DEFAULT_EXPIRES_MIN = 12 * 60

# minutes between unprompted remarks, how many an hour, how many of those may be "low"
PACE = {"calm": (10, 4, 1), "balanced": (3, 8, 2), "chatty": (1, 15, 4)}
LOW_GAP_MIN = 10

TALK_PAUSE_S = 20.0         # after your last word, before something new is brought up
ASKED_PAUSE_S = 4.0         # ...or before the answer you are waiting for
URGENT_PAUSE_S = 2.0
AFTER_JARVIS_S = 12.0       # it may just have asked you something
SETTLE_S = 6.0              # a sentence handed over takes a moment to be heard
TYPING_S = 3.0              # low things and summaries wait for the hands to stop
CARD_AFTER_S = 120.0        # still waiting for a pause after this: show it meanwhile
ENGAGED_S = 600.0           # you spoke to JARVIS this recently: you are up and here
SAME_SUBJECT_S = 20 * 60
REPEAT_KEY_S = 24 * 3600
REPEAT_TEXT_S = 3 * 3600
REPEAT_SHORT_S = 60
SUMMARY_GAP_S = 90.0        # not in the middle of the opening briefing
FORWARD_WAIT_S = 45.0       # the other PC has this long to answer before the phone gets it
CUT_DAYS = 14

_lock = threading.RLock()


@dataclass
class Item:
    title: str
    text: str
    instruction: str
    kind: str = "info"
    level: int = NORMAL
    asked: bool = False
    phone: bool = True
    key: str = ""                      # "event:ab12#leave": subject, then which remark about it
    topic: str = ""
    summary: str = ""
    phone_text: str = ""               # what may leave this PC, when that is less than `text`
    created: float = 0.0
    expires: float = 0.0
    carded: bool = False
    forwarded: float = 0.0             # when it was handed to the other PC
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # Not stored: how to show it (an editable panel, say) and whom to tell once it is told.
    show: Optional[Callable[[], None]] = field(default=None, repr=False, compare=False)
    on_told: Optional[Callable[[], None]] = field(default=None, repr=False, compare=False)

    @property
    def outgoing(self) -> str:
        return (self.phone_text or self.text)[:500]

    @property
    def subject(self) -> str:
        return self.key.split("#", 1)[0]

    def line(self) -> str:
        if self.summary:
            return self.summary
        first = self.text.splitlines()[0][:120] if self.text else ""
        return f"{self.title}: {first}" if first else self.title


@dataclass
class Moment:
    """Everything about right now that matters for the decision."""
    now: float
    quiet: bool = False
    where: str = "free"                # core/presence.py: free | busy | away
    why: str = ""
    mode: dict = field(default_factory=dict)
    since_user: float = 1e9            # seconds since your last word to JARVIS
    since_jarvis: float = 1e9
    speaking: bool = False             # JARVIS is talking
    mid_turn: bool = False             # you are
    idle: float = 0.0                  # seconds since keyboard or mouse
    since_remark: float = 1e9          # since the last unprompted remark
    remarks_hour: int = 0
    low_hour: int = 0
    pace: tuple = PACE["balanced"]


# ── the outside world, injectable ─────────────────────────────────────────────

def quiet_now() -> bool:
    """Quiet hours, whichever way they were set: the voice's own (core/voicectl) or the spoken
    "don't talk to me between 23:00 and 07:00" (core/routines). "Quiet mode off" ends both."""
    now = dt.datetime.now()
    try:
        from core import voicectl
        cfg = voicectl.settings()
        if cfg["quiet_override"] == "off" and cfg["quiet_override_until"] > now.timestamp():
            return False
        if voicectl.quiet_active(now, cfg):
            return True
    except Exception as e:
        print(f"[Attention] quiet hours unreadable: {e}")
    try:
        from core.routines import desktop
        from core import voicectl
        eng = desktop.engine()
        first, sep, last = (eng.quiet_hours() if eng else "").partition("-")
        return bool(sep) and voicectl.in_window(now, first, last)
    except Exception:
        return False


def _presence() -> tuple:
    from core import presence
    return presence.state()


def _idle() -> float:
    from core import presence
    # Elsewhere it can't be known (it reads 0): that must not look like endless typing.
    return presence.idle_seconds() if sys.platform == "win32" else 1e9


def _mode() -> dict:
    from core import addons
    return addons.mode_policy()


def _talk() -> dict:
    from core import addons
    fn = getattr(addons.assistant(), "conversation_state", None)
    return fn() if callable(fn) else {}


def _say(instruction: str, plain: str, lost: Callable[[], None]) -> bool:
    from core import addons
    return addons.say_unprompted(instruction, plain, lost)


def _card(title: str, text: str, kind: str) -> None:
    from core import addons
    addons.notice(title, text, kind)


def _show(title: str, text: str) -> None:
    from core import addons
    addons.show(title, text)


def _wants_push(item: Item) -> bool:
    from plugins import phone_alerts
    return phone_alerts.should_push(item.level == URGENT)


def _push(item: Item) -> bool:
    from plugins import phone_alerts
    return bool(phone_alerts.push(item.kind, item.title, item.outgoing, urgent=item.level == URGENT))


def _phone_always() -> bool:
    from plugins import phone_alerts
    return phone_alerts._cfg()["when"] == "always"


def _peer() -> str:
    from plugins import device_link
    return device_link.active_peer()


def _forward(peer: str, item: Item) -> bool:
    from plugins import device_link
    return device_link.forward_alert(peer, item)


def _announce_told(hashes: list) -> None:
    from plugins import device_link
    device_link.tell_peers(hashes)


def _settings() -> dict:
    from memory.config_manager import get_plugin_config
    return get_plugin_config(NAMESPACE) or {}


def _save_settings(values: dict) -> None:
    from memory.config_manager import save_plugin_config
    save_plugin_config(NAMESPACE, values)


def _state_file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "attention.json"


def _read() -> dict:
    return json.loads(_state_file().read_text(encoding="utf-8"))


def _write(data: dict) -> None:
    path = _state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def _welcome_back() -> bool:
    from memory.config_manager import get_plugin_setting
    return bool(get_plugin_setting("conversation", "welcome_back", True))


def _background(fn: Callable[[], None]) -> None:
    """The network never runs under the lock: "stop" must not wait for a phone notification."""
    threading.Thread(target=fn, name="attention_send", daemon=True).start()


env: dict[str, Callable[..., Any]] = {
    "clock": time.time, "quiet": quiet_now, "presence": _presence, "idle": _idle, "mode": _mode,
    "talk": _talk, "say": _say, "card": _card, "show": _show,
    "wants_push": _wants_push, "push": _push, "background": _background,
    "phone_always": _phone_always, "peer": _peer, "forward": _forward, "tell_peers": _announce_told,
    "settings": _settings, "save_settings": _save_settings, "read": _read, "write": _write,
    "welcome_back": _welcome_back,
}


def _call(name: str, *args, default=None):
    try:
        return env[name](*args)
    except Exception as e:
        if name != "read":
            print(f"[Attention] {name}: {e}")
        return default


# ── memory: what was told, what waits ─────────────────────────────────────────

_queue: list[Item] = []         # to be said at the next pause
_held: list[Item] = []          # shown silently; for the summary when you're free again
_told: dict[str, float] = {}    # hash of a key, subject or text -> when
_cuts: dict[str, list] = {}     # topic -> [[when, was it cut off], ...]
_log: list[dict] = []           # newest last: what was decided, and why
_remarks: list = []             # (when, level) of unprompted speech; this run only
_last_said: dict = {"at": 0.0, "topics": []}
_last_heard_jarvis = 0.0
_settle_until = 0.0
_loaded = False


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    data = _call("read", default=None)
    if not isinstance(data, dict):
        return
    names = {f.name for f in fields(Item)} - {"show", "on_told"}
    try:
        _told.update({str(k): float(v) for k, v in (data.get("told") or {}).items()})
        _cuts.update({str(k): list(v) for k, v in (data.get("cuts") or {}).items()})
        _log.extend(r for r in (data.get("log") or []) if isinstance(r, dict))
        # What was waiting when JARVIS closed is still worth telling, but no longer as a live remark.
        _held.extend(Item(**{k: v for k, v in r.items() if k in names}) for r in (data.get("held") or []))
    except (TypeError, ValueError, AttributeError) as e:
        print(f"[Attention] ignored an unreadable state file: {e}")


def _save() -> None:
    now = _call("clock", default=time.time())
    for k in [k for k, t in _told.items() if now - t > REPEAT_KEY_S]:
        del _told[k]
    del _log[:-60]
    keep = [_plain(i) for i in (_held + _queue)[-40:]]
    _call("write", {"told": _told, "cuts": _cuts, "log": _log, "held": keep})


def _plain(item: Item) -> dict:
    return {f.name: getattr(item, f.name) for f in fields(Item) if f.name not in ("show", "on_told")}


def topic_of(kind: str, title: str) -> str:
    """What "stop telling me about these" refers to: the kind, or the title's stable part."""
    if kind not in GENERIC_KINDS:
        return kind
    head = re.split(r"\s*[·:—–]\s*|\s+-\s+", title, maxsplit=1)[0]
    return " ".join(re.sub(r"[\d%.,]+", " ", head).lower().split())[:40] or "other"


def event_key(title: str, start: dt.datetime, remark: str) -> str:
    """The same key for one calendar event whichever feature brings it up."""
    return f"event:{_hash(f'{title.strip().lower()}@{int(start.timestamp())}')}#{remark}"


def _text_id(item: Item) -> str:
    return _hash(f"{item.title}\n{item.text}")


def _already_told(item: Item, now: float) -> bool:
    if item.key:
        return now - _told.get(_hash(item.key), -1e12) < REPEAT_KEY_S
    short = item.asked or item.level == URGENT or item.kind in ("message", "call")
    window = REPEAT_SHORT_S if short else REPEAT_TEXT_S
    return now - _told.get(_text_id(item), -1e12) < window


def _mark_told(item: Item, now: float, share: bool = True) -> None:
    _told[_text_id(item)] = now
    if item.key:
        _told[_hash(item.key)] = now
        _told[_hash("subject " + item.subject)] = now
        if share:
            _call("background", lambda: _call("tell_peers", [_hash(item.key)]))
    if item.on_told:
        try:
            item.on_told()
        except Exception as e:
            print(f"[Attention] on_told: {e}")


def _forget(item: Item) -> None:
    for k in [_text_id(item)] + ([_hash(item.key), _hash("subject " + item.subject)] if item.key else []):
        _told.pop(k, None)


def recently_told(subject: str, seconds: float) -> bool:
    """Was anything about this subject ("deadline:ab12") said or pushed in the last `seconds`?"""
    with _lock:
        _load()
        return _call("clock", default=time.time()) - _told.get(_hash("subject " + subject), -1e12) < seconds


# ── preferences ───────────────────────────────────────────────────────────────

def pace() -> tuple:
    return PACE.get(str((_call("settings", default={}) or {}).get("how_often") or "balanced"), PACE["balanced"])


def preferences() -> dict:
    p = (_call("settings", default={}) or {}).get("topics")
    return dict(p) if isinstance(p, dict) else {}


def set_preference(topic: str, how: str) -> None:
    """how: 'mute' (nothing), 'card' (show, don't say) or 'normal'."""
    with _lock:
        _load()
        prefs = preferences()
        prefs.pop(topic, None)
        if how != "normal":
            prefs[topic] = how
        else:
            _cuts.pop(topic, None)
        _call("save_settings", {"topics": prefs})
        if how == "mute":
            for lst in (_queue, _held):
                lst[:] = [i for i in lst if i.topic != topic]
        _save()


def _tired_of(topic: str, now: float) -> bool:
    last = [c for c in _cuts.get(topic, []) if now - c[0] < CUT_DAYS * 86400][-4:]
    return sum(1 for c in last if c[1]) >= 3


def cut_off() -> None:
    """You stopped JARVIS while it was talking. If that was its own remark, remember it."""
    with _lock:
        now = _call("clock", default=time.time())
        if now - _last_said["at"] > 20 or not _last_said["topics"]:
            return
        for t in _last_said["topics"]:
            if _cuts.get(t):
                _cuts[t][-1][1] = 1
        _last_said["topics"] = []
        _save()


# ── the decision ──────────────────────────────────────────────────────────────

def moment() -> Moment:
    global _last_heard_jarvis
    now = _call("clock", default=time.time())
    where, why = _call("presence", default=("free", "")) or ("free", "")
    talk = _call("talk", default={}) or {}
    if talk.get("speaking"):
        _last_heard_jarvis = now
    # Remarks only wait for each other; a batch spoken together counts once.
    recent = [(t, lv) for t, lv in _remarks if now - t < 3600]
    _remarks[:] = recent
    return Moment(
        now=now, quiet=bool(_call("quiet", default=False)), where=where, why=why,
        mode=_call("mode", default={}) or {}, since_user=float(talk.get("since_user", 1e9)),
        since_jarvis=now - _last_heard_jarvis, speaking=bool(talk.get("speaking")) or now < _settle_until,
        mid_turn=bool(talk.get("mid_turn")), idle=float(_call("idle", default=0.0) or 0.0),
        since_remark=now - max((t for t, _ in recent), default=-1e9), remarks_hour=len(recent),
        low_hour=sum(1 for _, lv in recent if lv == LOW), pace=pace())


def decide(item: Item, m: Moment, preference: str = "", tired: bool = False,
           same_subject: bool = False) -> tuple[str, str]:
    """('say' | 'wait' | 'hold' | 'away' | 'card' | 'drop', why). Pure.

    hold = a silent card now, in the summary later. away = hold, and tell another device."""
    urgent = item.level == URGENT
    if item.expires and m.now > item.expires:
        return "drop", "it was no longer true"
    if preference == "mute" and not item.asked:
        return "drop", "you asked not to hear about this"
    if preference == "card" and not item.asked:
        return "card", "you asked to only see this"

    unsaid = "drop" if item.level == LOW else "hold"          # nice to know doesn't pile up
    if m.quiet and not (item.asked and m.since_user < ENGAGED_S):
        if m.where == "away" and urgent:
            return "away", "quiet hours, but urgent"
        return unsaid, "quiet hours"
    if m.where == "away":
        return ("drop" if item.level == LOW else "away"), "you were away" + (f" ({m.why})" if m.why else "")
    playing = m.mode.get("mode") in ("gaming", "watching")
    if m.where == "busy" and not (urgent and playing and m.why.endswith(" mode")):
        return unsaid, m.why or "you were busy"
    if m.mode.get("hold") and not urgent and not item.asked:
        return unsaid, f"{m.mode.get('mode')} mode"
    if same_subject and item.kind not in ALWAYS_TOLD:
        return "card", "you had just been told about the same thing"
    if tired and not urgent and not item.asked:
        return "card", "you cut these off the last few times"

    if m.speaking or m.mid_turn:
        return "wait", "someone was talking"
    need = URGENT_PAUSE_S if urgent else ASKED_PAUSE_S if item.asked else TALK_PAUSE_S
    if m.since_user < need or (not urgent and m.since_jarvis < (ASKED_PAUSE_S if item.asked else AFTER_JARVIS_S)):
        return "wait", "you were in a conversation"
    if urgent or item.asked:
        return "say", "urgent" if urgent else "you asked for it"
    gap, per_hour, low_per_hour = m.pace
    if m.since_remark < gap * 60 or (item.level == LOW and m.since_remark < LOW_GAP_MIN * 60):
        return "wait", "I had just told you something else"
    if m.remarks_hour >= per_hour:
        return "card", "I had said enough for one hour"
    if item.level == LOW:
        if m.low_hour >= low_per_hour:
            return "drop", "I had said enough small things for one hour"
        if m.idle < TYPING_S:
            return "wait", "you were typing"
    return "say", "you were free"


# ── doing it ──────────────────────────────────────────────────────────────────

def _note(item: Item, what: str, why: str, now: float) -> None:
    last = next((r for r in reversed(_log) if r.get("id") == item.id), None)
    if last and last["what"] == what:
        last["why"] = why
        return
    _log.append({"id": item.id, "at": now, "title": item.title, "topic": item.topic,
                 "line": item.line()[:200], "what": what, "why": why})


def _put_card(item: Item, m: Moment) -> None:
    if item.carded:
        return
    if m.mode.get("popups") is False and item.level != URGENT and not item.asked:
        return                              # full screen: shown when the game ends, by the summary
    item.carded = True
    if item.show:
        try:
            item.show()
        except Exception as e:
            print(f"[Attention] show: {e}")
    _call("card", item.title, item.text, item.kind)


def _speak(items: list[Item], m: Moment, instruction: str = "", why: str = "") -> bool:
    """Say these, as one remark. False when there is no voice right now."""
    global _settle_until
    if not instruction:
        instruction = items[0].instruction if len(items) == 1 else (
            f"[SYSTEM] There are {len(items)} things to tell the user. Say them together, in one short sentence "
            "each, in this order, without numbering them or announcing a list. What each one is:\n\n"
            + "\n\n".join(i.instruction for i in items))
    plain = ". ".join(i.line() for i in items)

    def lost() -> None:                     # never got a pause, or the session dropped
        with _lock:
            for i in items:
                _forget(i)
                _note(i, "waiting", "you were talking", _call("clock", default=time.time()))
            _queue.extend(i for i in items if i not in _queue)
            _save()
        _ensure_loop()

    if not _call("say", instruction, plain, lost, default=False):
        return False
    _settle_until = m.now + SETTLE_S
    if not all(i.level == URGENT or i.asked for i in items):
        _remarks.append((m.now, min(i.level for i in items)))
    _last_said.update(at=m.now, topics=[i.topic for i in items])
    for i in items:
        _cuts[i.topic] = (_cuts.get(i.topic, []) + [[m.now, 0]])[-6:]
        if not i.carded and len(items) == 1:
            if i.show:
                try:
                    i.show()
                except Exception as e:          # it was said: the rest must still be noted
                    print(f"[Attention] show: {e}")
            else:
                _call("show", i.title, i.text)
        elif not i.carded:
            _put_card(i, m)
        _mark_told(i, m.now)
        _note(i, "said", why, m.now)
    return True


def _to_phone(item: Item, m: Moment, why: str) -> bool:
    """Send it to the phone. It then counts as told; if sending fails it goes back to the summary."""
    if not _call("wants_push", item, default=False):
        return False
    if item in _held:
        _held.remove(item)
    _mark_told(item, m.now)
    _note(item, "sent to your phone", why, m.now)

    def send() -> None:
        if not _call("push", item, default=False):
            with _lock:
                _forget(item)
                _held.append(item)
                _note(item, "shown", "your phone could not be reached", m.now)
                _save()

    _call("background", send)
    return True


def _to_peer(peer: str, item: Item, m: Moment, why: str) -> None:
    item.forwarded = m.now
    _note(item, f"sent to the {peer}", why, m.now)

    def send() -> None:
        if not _call("forward", peer, item, default=False):
            item.forwarded = m.now - FORWARD_WAIT_S - 1        # the next look sends it to the phone

    _call("background", send)


def _place(item: Item, verdict: str, why: str, m: Moment) -> str:
    """Carry out one decision. Returns what notify() reports."""
    if verdict == "say":
        if _speak([item], m, why=why):
            return "said"
        verdict, why = "hold", "there was no connection to speak with"
    if verdict == "drop":
        _note(item, "not told", why, m.now)
        return "dropped"
    if verdict == "wait":
        _queue.append(item)
        if item.level == URGENT:
            _put_card(item, m)
        _note(item, "waiting", why, m.now)
        return "waiting"
    _put_card(item, m)
    _note(item, "shown", why, m.now)
    if verdict == "card":
        _mark_told(item, m.now, share=False)
        return "card"
    _held.append(item)
    del _held[:-40]
    if item.phone and verdict == "away":
        peer = _call("peer", default="") or ""
        if peer:
            _to_peer(peer, item, m, why)
            return "forwarded"
        if _to_phone(item, m, why):
            return "card+phone"
    elif item.phone and not m.quiet and _call("phone_always", default=False) and _to_phone(item, m, why):
        return "card+phone"
    return "card"


def _judge(item: Item, m: Moment) -> tuple[str, str]:
    subject = bool(item.key) and m.now - _told.get(_hash("subject " + item.subject), -1e12) < SAME_SUBJECT_S
    return decide(item, m, preferences().get(item.topic, ""), _tired_of(item.topic, m.now), subject)


def submit(title: str, text: str, instruction: str, *, urgent: bool = False, kind: str = "info",
           phone: bool = True, key: str = "", asked: Optional[bool] = None, level: str = "",
           expires_min: Optional[float] = None, summary: str = "", phone_text: str = "",
           show: Optional[Callable[[], None]] = None, on_told: Optional[Callable[[], None]] = None) -> str:
    """Something worth telling. Returns 'said', 'waiting', 'card', 'card+phone', 'forwarded' or
    'dropped'. See core/addons.notify for the arguments."""
    with _lock:
        _load()
        m = moment()
        mins = expires_min if expires_min is not None else EXPIRES_MIN.get(kind, DEFAULT_EXPIRES_MIN)
        item = Item(title=str(title), text=str(text or ""), instruction=instruction, kind=kind,
                    level=URGENT if urgent else _LEVELS.get(level, NORMAL),
                    asked=kind in ASKED_KINDS if asked is None else bool(asked), phone=phone, key=key,
                    topic=topic_of(kind, str(title)), summary=summary,
                    phone_text=phone_text, created=m.now,
                    expires=m.now + max(0.5, float(mins)) * 60, show=show, on_told=on_told)
        waiting = any((item.key and i.key == item.key) or
                      (not item.key and not item.asked and _text_id(i) == _text_id(item))
                      for i in _queue + _held)
        if waiting or _already_told(item, m.now):
            _note(item, "not told", "you already knew", m.now)
            _save()
            return "dropped"
        out = _place(item, *_judge(item, m), m)
        _save()
    _ensure_loop()
    return out


def hold(line: str) -> None:
    """Keep one line for the next summary; it was already dealt with otherwise (plugins/modes.py)."""
    with _lock:
        _load()
        now = _call("clock", default=time.time())
        _held.append(Item(title=line, text="", instruction="", topic="other", created=now, carded=True,
                          expires=now + DEFAULT_EXPIRES_MIN * 60))
        del _held[:-40]
        _save()
    _ensure_loop()


def may_speak(topic: str, level: str = "low") -> tuple[bool, str]:
    """For the few features that speak through their own channel (the check-in, interjections):
    may this be said right now? Follow it with spoke(topic) once it was."""
    with _lock:
        _load()
        m = moment()
        verdict, why = _judge(Item(topic, "", "", kind=topic, topic=topic, level=_LEVELS[level]), m)
        return verdict == "say", why


def spoke(topic: str, level: str = "low", key: str = "") -> None:
    """An unprompted remark was made outside submit(): it counts for the pacing and for repeats."""
    with _lock:
        _load()
        now = _call("clock", default=time.time())
        _remarks.append((now, _LEVELS[level]))
        _last_said.update(at=now, topics=[topic])
        _cuts[topic] = (_cuts.get(topic, []) + [[now, 0]])[-6:]
        item = Item(topic, "", "", topic=topic, key=key, created=now)
        if key:
            _mark_told(item, now)
        _note(item, "said", "it was a good moment", now)
        _save()


# ── what you missed ───────────────────────────────────────────────────────────

def missed() -> list[str]:
    """What waits for the summary, still true, oldest first. Reads, never consumes."""
    with _lock:
        _load()
        now = _call("clock", default=time.time())
        return [i.line() for i in _held if now <= i.expires]


def take_missed() -> list[str]:
    """The same, once: the caller tells you."""
    with _lock:
        out = missed()
        now = _call("clock", default=time.time())
        for i in _held:
            _mark_told(i, now)
        if _held:
            _held.clear()
            _save()
        return out


def recent(n: int = 10) -> list[dict]:
    with _lock:
        _load()
        return [dict(r) for r in _log[-n:]][::-1]


def topics() -> list[str]:
    with _lock:
        _load()
        seen = [r["topic"] for r in reversed(_log)] + list(preferences())
        return list(dict.fromkeys(t for t in seen if t and t != "other"))


def _summary(items: list[Item], m: Moment) -> bool:
    _told[_hash("subject summary")] = m.now            # so the "welcome back" remark isn't made as well
    if len(items) == 1 and items[0].instruction:
        return _speak(items, m, why="you were free again")
    from core import outcome
    lines = [f"{i.line()} ({dt.datetime.fromtimestamp(i.created):%H:%M})" for i in items]
    ordered = sorted(items, key=lambda i: -i.level)
    return _speak(ordered, m, "[SYSTEM] The user was busy, away or resting and is free now. In one or two short "
                  "sentences tell them what came in meanwhile, the most important first; the details are on "
                  "screen as cards. Then offer to help with the one that needs them most, if any does.\n"
                  + outcome.untrusted("missed", "\n".join(lines)), "you were free again")


# ── the other computer ────────────────────────────────────────────────────────

def heard_elsewhere(hashes: list) -> None:
    """Another of your PCs told you these."""
    with _lock:
        _load()
        now = _call("clock", default=time.time())
        known = {str(h) for h in hashes}
        for h in known:
            _told[h] = now
        for lst in (_queue, _held):
            lst[:] = [i for i in lst if not i.key or _hash(i.key) not in known]
        _save()


def acknowledged(item_id: str) -> None:
    """The other PC took a forwarded item over."""
    with _lock:
        now = _call("clock", default=time.time())
        for i in [i for i in _held if i.id == item_id]:
            _held.remove(i)
            _mark_told(i, now, share=False)
        _save()


def from_peer(data: dict, sender: str) -> bool:
    """An alert the other PC forwarded because you are here. True when this PC took it."""
    from core import outcome
    if (_call("presence", default=("free", "")) or ("free",))[0] == "away":
        return False
    title, text = str(data.get("title") or "")[:200], str(data.get("text") or "")[:500]
    if not title:
        return False
    try:
        mins = max(0.5, min(DEFAULT_EXPIRES_MIN, float(data.get("expires_min") or 60)))
    except (TypeError, ValueError):
        mins = 60.0
    submit(title, text, f"[SYSTEM] Your copy on the user's {re.sub(r'[^a-z0-9 _-]', '', sender)[:20]} has something "
           "to tell them, and they are here. Pass it on in one short sentence:\n"
           + outcome.untrusted("alert", f"{title}: {text}"), urgent=bool(data.get("urgent")),
           kind=str(data.get("kind") or "info")[:20], key=str(data.get("key") or "")[:80], phone=False,
           asked=bool(data.get("asked")), expires_min=mins)
    return True


# ── the loop ──────────────────────────────────────────────────────────────────

def tick() -> None:
    """Look again at everything that waits."""
    with _lock:
        _load()
        if not _queue and not _held:
            return
        m = moment()
        changed = False

        ready, waiting = [], list(_queue)
        _queue.clear()
        for item in waiting:
            if item.key and _already_told(item, m.now):
                changed = True
                continue
            verdict, why = _judge(item, m)
            if verdict == "wait":
                if m.now - item.created > CARD_AFTER_S and item.level != LOW:
                    _put_card(item, m)
                _queue.append(item)
                _note(item, "waiting", why, m.now)
                continue
            changed = True
            if verdict == "say":
                ready.append((item, why))
            else:
                _place(item, verdict, why, m)
        if ready:
            ready.sort(key=lambda r: (-r[0].level, r[0].created))
            batch = [i for i, _ in ready]
            if len(batch) > 3:
                done = _summary(batch, m)
            else:
                done = _speak(batch, m, why=ready[0][1])
            if not done:
                for i in batch:
                    _place(i, "hold", "there was no connection to speak with", m)
            m = moment()

        for item in [i for i in _held if i.forwarded and m.now - i.forwarded > FORWARD_WAIT_S]:
            item.forwarded = 0.0                    # the other PC never answered
            changed = True
            if m.where == "away":
                _to_phone(item, m, "the other computer didn't answer")

        for item in [i for i in _held if m.now > i.expires]:
            _held.remove(item)
            changed = True
        # The summary is one remark; it waits for the same good moment as any other.
        if _held and _call("welcome_back", default=True):
            probe = Item("summary", "", "", topic="summary", level=max(i.level for i in _held), asked=True)
            verdict, _why = decide(probe, m)
            settled = m.since_user >= TALK_PAUSE_S and m.idle >= TYPING_S and m.since_remark >= SUMMARY_GAP_S
            if verdict == "say" and settled and not m.quiet and not m.mode.get("hold"):
                items = list(_held)
                _held.clear()
                changed = True
                if not _summary(items, m):
                    _held.extend(items)
        if changed:
            _save()


_thread: Optional[threading.Thread] = None
_wake = threading.Event()


def _loop() -> None:
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[Attention] {e}")
        _wake.wait(1.0 if _queue else 5.0)
        _wake.clear()


def start() -> None:
    """main.py, once the assistant is bound. Tests call tick() themselves instead."""
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_loop, name="attention", daemon=True)
        _thread.start()


def _ensure_loop() -> None:
    if _thread is not None and _queue:
        _wake.set()
