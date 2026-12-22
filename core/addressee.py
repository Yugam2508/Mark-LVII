"""
core/addressee.py — is this speech meant for JARVIS, or for someone else?

The microphone hears the whole room. A headset or phone mic hears Yugam talking
to a flatmate, on a Teams call, or muttering to himself just as clearly as he
talks to JARVIS, and a voice assistant that answers all of it is worse than one
that misses the odd request. This module turns several weak signals into one
decision, so the engines (providers/engine_pipeline.py, main.py) only have to ask
`decide(text)`.

SIGNALS, strongest first
    name        "Jarvis, ..." / "..., Jarvis" / "hey Jarvis"        -> addressed
    wake        the wake word fired, or push-to-talk is held        -> addressed
                for `wake_seconds`
    private     "I'm talking to someone" (plugins/conversation.py)  -> not addressed
                unless named
    speaker     core/speaker_id says the voice is not the owner     -> not addressed
                unless named (coded defensively: the module may be absent)
    window      JARVIS spoke / asked a question a moment ago        -> likely addressed
    call        another app has the mic or a call app is in front   -> likely not
    content     a cheap local read of the words themselves          -> +/-
                (commands and questions lean yes; "haha yeah", "mom,"
                or a sentence about Jarvis in the third person lean no)

MODES  (plugin_config "addressee", ⚙ → PLUGIN SETTINGS → WHO I'M TALKING TO)
    off     everything is for JARVIS (old behaviour)
    smart   the default. Combines the signals; only drops speech when the evidence
            against is clear. Ambiguous cases go to `ask_model` when the engine
            has a fast model to spare, and otherwise are ANSWERED.
    strict  only responds when named, woken, or inside the conversation window

BIAS: missing a real request costs one repeat; answering a private conversation
costs trust. But a *dropped* request is invisible, so smart mode errs towards
answering and `decide` always returns a reason string for the log.

Pure decision code: `decide(text, ctx)` takes an explicit `Context`, so every
signal can be tested with fakes (core/_addressee_tests.py). `gather()` builds the
real Context from the live app. Standard library only.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

NAMESPACE = "addressee"
MODES = ("off", "smart", "strict")

# Misrecognitions of "Jarvis" that speech-to-text really produces.
_NAME = r"(?:jarvis|jarvas|jarvus|jervis|jarvice|service\b(?=\s*,))"
_NAME_RE = re.compile(rf"\b{_NAME}", re.I)

# "Jarvis is so slow", "I told Jarvis", "Jarvis said ..." — a sentence ABOUT it.
_THIRD_PERSON = re.compile(
    rf"\b(?:{_NAME})\s+(?:is|was|isn't|wasn't|has|had|keeps|always|never|can't|cannot|"
    rf"doesn't|didn't|does|did|said|told|thinks|seems|sounds|gets|got|will|would|just)\b"
    rf"|\b(?:told|asked|ask|tell|using|use|with|about|and|that|this|like|than|"
    rf"is|was|called|named|name)\s+(?:{_NAME})\b(?!\s*[,?!])", re.I)

# Leading name or trailing name = a vocative, i.e. a real address.
_VOCATIVE = re.compile(
    rf"^\W*(?:hey|hi|hello|okay|ok|yo|so|and)?\W*{_NAME}\b\W*(?:{_NAME})?"
    rf"|\b{_NAME}\W*$", re.I)

_COMMAND = re.compile(
    r"^\W*(?:please\s+)?(?:open|close|start|stop|play|pause|resume|skip|set|turn|switch|"
    r"search|find|look|show|tell|give|send|text|email|call|remind|add|remove|delete|"
    r"create|make|write|read|check|what|what's|whats|when|where|who|why|how|which|"
    r"is|are|do|does|did|can|could|would|will|shall|should|any|take|save|note|remember|"
    r"forget|launch|run|schedule|cancel|mute|unmute|volume|lock|shut|restart|"
    r"translate|define|calculate|convert|summari[sz]e|explain|repeat|go|put|get|"
    r"wake|sleep|stay|be|keep|make)\b", re.I)

_FILLER = re.compile(
    r"^\W*(?:(?:ha(?:ha)*|hehe|lol|hmm+|mm+|um+|uh+|er+|yeah|yep|yes|yup|no|nope|nah|ok|okay|"
    r"right|sure|cool|nice|wow|oh|ah|huh|really|exactly|true|thanks|thank you|"
    r"alright|fine|good|great|same|totally|honestly|i know|got it)\W*)+$", re.I)

# Words that mean a person, spoken to a person.
_OTHER_VOCATIVE = re.compile(
    r"^\W*(?:hey|hi|hello|yo|oh|okay|ok)?\W*(?:mom|mum|dad|honey|babe|sweetie|bro|dude|mate|"
    r"guys|everyone|folks|sir|ma'am|miss|sis|grandma|grandpa|aunty|uncle)\b\W*(?:,|!|\?|$)"
    r"|\b(?:hey|hi|hello)\s+(?!jarvis|there\b)([a-z]+)\b\s*[,!?]", re.I)
_OTHER_NAMEISH = re.compile(r"^\W*([A-Z][a-z]{1,14}),\s")          # "Mike, can you ..."
_ROOM_TALK = re.compile(
    r"\b(?:you guys|you two|everybody|anyone want|who wants|what do you guys|"
    r"did you see|have you seen|remember when|i was telling|as i was saying|"
    r"are you coming|we should (?:go|get|grab)|let's (?:go|grab|get))\b", re.I)

# Foreground windows that mean "Yugam is in a call".
CALL_APPS = ("teams", "zoom", "discord", "meet.google", "google meet", "webex", "skype",
             "slack huddle", "facetime", "whatsapp call", "telegram call", "goto meeting")


@dataclass
class Context:
    """Everything `decide` looks at, gathered once per utterance."""
    mode: str = "smart"
    now: float = 0.0
    last_wake: float = -1e9          # wake word / push-to-talk
    last_named: float = -1e9         # a recent utterance that used the name
    last_jarvis_spoke: float = -1e9  # when JARVIS last finished talking
    jarvis_asked: bool = False       # ...and the last thing was a question
    speaker: str = "unknown"         # owner | other | unknown (core/speaker_id)
    private: bool = False            # "I'm talking to someone"
    in_call: bool = False            # another app has the mic / call app in front
    call_app: str = ""
    window_s: float = 20.0           # conversation window after JARVIS speaks
    question_window_s: float = 45.0  # ...longer after it asked something
    wake_s: float = 30.0             # how long a wake stays valid
    followup_s: float = 12.0         # a name said just now carries to the next turn


@dataclass
class Decision:
    addressed: bool
    score: float                     # 0..1, higher = more for JARVIS
    reason: str
    ambiguous: bool = False          # worth a model's second opinion
    named: bool = False
    parts: list = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.addressed


# ── text heuristics ──────────────────────────────────────────────────────────
def mentions_name(text: str) -> bool:
    return bool(_NAME_RE.search(text or ""))


def is_vocative(text: str) -> bool:
    """The name is used to call JARVIS, not to talk about it."""
    t = (text or "").strip()
    if not _NAME_RE.search(t):
        return False
    if re.search(rf"^\W*(?:hey|hi|hello|okay|ok|yo|so|and)?\W*{_NAME}\s+(?:is|was|isn't|wasn't|has|had|"
                 rf"keeps|always|never|can't|doesn't|didn't|does|did|said|thinks|seems|sounds)\b", t, re.I):
        return False            # "Jarvis is so slow": a sentence about it
    if _VOCATIVE.search(t):
        return True
    # "..., Jarvis, what's the time" — name set off by commas inside a sentence
    if re.search(rf"[,.]\s*{_NAME}\s*[,?!.]", t, re.I):
        return True
    return not _THIRD_PERSON.search(t)


def classify_text(text: str) -> tuple[float, str]:
    """Content-only lean, -1..+1 (positive = for JARVIS), with a short why."""
    t = (text or "").strip()
    if not t:
        return 0.0, "empty"
    words = len(t.split())
    if _OTHER_VOCATIVE.search(t) or _OTHER_NAMEISH.search(t):
        return -0.45, "addresses someone else by name"
    if _ROOM_TALK.search(t):
        return -0.35, "sounds like talking to people in the room"
    if _FILLER.match(t):
        return -0.3, "filler / reaction"
    lean, why = 0.0, ""
    if _COMMAND.match(t):
        lean, why = 0.3, "reads as a command or question"
        if t.rstrip().endswith("?") or words >= 3:
            lean += 0.05
    elif t.endswith("?") and words <= 12:
        lean, why = 0.1, "a short question"
    # first-person narrative with no ask in it: "I think we should move the sofa"
    if lean == 0 and re.match(r"^\W*(?:i|we|he|she|they|it|that|this|my|our)\b", t, re.I) \
            and words >= 4:
        lean, why = -0.15, "statement, not a request"
    if words >= 25 and lean <= 0.1:
        lean -= 0.1
        why = (why + "; " if why else "") + "long monologue"
    return lean, why or "neutral wording"


# ── the decision ─────────────────────────────────────────────────────────────
def decide(text: str, ctx: Context) -> Decision:
    """Combine every signal. Never raises."""
    if ctx.mode == "off":
        return Decision(True, 1.0, "ignore-others is off")
    t = text or ""
    named = mentions_name(t)
    direct = named and is_vocative(t)
    if direct:
        return Decision(True, 1.0, "named", named=True)
    since_wake = ctx.now - ctx.last_wake
    if since_wake <= ctx.wake_s:
        return Decision(True, 0.95, "wake word / push-to-talk just used")
    # A name said a moment ago keeps the next sentence addressed ("Jarvis, ... " then
    # a follow-up without repeating the name).
    if ctx.now - ctx.last_named <= ctx.followup_s:
        return Decision(True, 0.9, "named a moment ago")

    since_spoke = ctx.now - ctx.last_jarvis_spoke
    window = ctx.question_window_s if ctx.jarvis_asked else ctx.window_s
    in_window = 0 <= since_spoke <= window

    if ctx.private:
        if in_window and ctx.speaker != "other":
            pass        # it just asked him something: let the answer through
        else:
            return Decision(False, 0.05, "private mode: talking to someone")
    if ctx.speaker == "other":
        return Decision(False, 0.05, "a different voice (not the owner)")
    if ctx.mode == "strict":
        if in_window:
            return Decision(True, 0.7, "strict: inside conversation window")
        return Decision(False, 0.1, "strict: not named")

    # smart: accumulate evidence from a neutral-leaning start
    score = 0.55
    parts = []

    def add(delta: float, why: str) -> None:
        nonlocal score
        score += delta
        parts.append(f"{delta:+.2f} {why}")

    if named:
        add(-0.1, "name used about it, not to it")
    if in_window:
        add(0.35 if ctx.jarvis_asked else 0.25, "JARVIS just spoke")
    if ctx.speaker == "owner":
        add(0.1, "owner's voice")
    if ctx.in_call:
        add(-0.35, f"on a call ({ctx.call_app or 'mic in use'})")
    lean, why = classify_text(t)
    if lean:
        # a conversation window softens a content penalty: "yeah" answers its question
        if lean < 0 and in_window:
            lean /= 2
        add(lean, why)
    score = max(0.0, min(1.0, score))
    addressed = score >= 0.4
    ambiguous = 0.3 <= score <= 0.55
    reason = "; ".join(parts) or "no signal either way"
    return Decision(addressed, round(score, 2), reason, ambiguous=ambiguous,
                    named=False, parts=parts)


# ── live state, set from main.py and the engines ─────────────────────────────
_lock = threading.Lock()
_state = {"last_wake": -1e9, "last_named": -1e9, "spoke_end": -1e9, "asked": False,
          "speaking": False}
_provider_speaker: Optional[Callable[[], str]] = None


def _now() -> float:
    return time.monotonic()


def note_wake() -> None:
    """The wake word fired or push-to-talk was pressed: the next speech is for JARVIS."""
    with _lock:
        _state["last_wake"] = _now()


def note_named() -> None:
    with _lock:
        _state["last_named"] = _now()


def note_speaking(value: bool) -> None:
    """main.set_speaking hook: the conversation window starts when JARVIS stops."""
    with _lock:
        _state["speaking"] = bool(value)
        if not value:
            _state["spoke_end"] = _now()


def note_said(text: str) -> None:
    """What JARVIS just said; a question keeps the window open longer."""
    with _lock:
        _state["asked"] = (text or "").rstrip().endswith("?")


def set_speaker_provider(fn: Optional[Callable[[], str]]) -> None:
    """Tests, or an engine that knows better than core.speaker_id, plug in here."""
    global _provider_speaker
    _provider_speaker = fn


def _speaker() -> str:
    try:
        if _provider_speaker is not None:
            return str(_provider_speaker() or "unknown")
        from core import speaker_id            # absent or not enrolled -> "unknown"
        v = speaker_id.recent_label()          # "owner" | "other" | "unknown", fresh only
        return v if v in ("owner", "other", "unknown") else "unknown"
    except Exception:
        return "unknown"


def settings() -> dict:
    out = {"mode": "smart", "window_s": 20.0, "wake_s": 30.0, "ask_model": True,
           "gate_mic": "private", "calls": True}
    try:
        from memory.config_manager import get_plugin_config
        cfg = get_plugin_config(NAMESPACE)
        m = str(cfg.get("mode") or "smart").lower()
        out["mode"] = m if m in MODES else "smart"
        for k in ("window_s", "wake_s"):
            try:
                out[k] = float(cfg.get(k) or out[k])
            except (TypeError, ValueError):
                pass
        out["ask_model"] = bool(cfg.get("ask_model", True))
        g = str(cfg.get("gate_mic") or "private").lower()
        out["gate_mic"] = g if g in ("off", "private", "calls") else "private"
        out["calls"] = bool(cfg.get("calls", True))
    except Exception:
        pass
    return out


def _call_state(use_calls: bool) -> tuple[bool, str]:
    if not use_calls:
        return False, ""
    try:
        from core import presence
        app = presence.mic_in_use_by()
        if app:
            return True, app
    except Exception:
        pass
    try:
        from core import foreground
        title = (foreground.title() or "").lower()
        for a in CALL_APPS:
            if a in title:
                return True, a
    except Exception:
        pass
    return False, ""


def _user_private() -> bool:
    """The user paused JARVIS ("I'm talking to someone") via plugins/conversation."""
    try:
        from core import presence
        return time.time() < float(getattr(presence, "_busy_until", 0.0))
    except Exception:
        return False


def gather(cfg: Optional[dict] = None) -> Context:
    """The live Context. Cheap: one registry read at most, and only on Windows."""
    cfg = cfg or settings()
    in_call, app = _call_state(cfg["calls"])
    with _lock:
        s = dict(_state)
    return Context(
        mode=cfg["mode"], now=_now(), last_wake=s["last_wake"], last_named=s["last_named"],
        last_jarvis_spoke=(_now() if s["speaking"] else s["spoke_end"]),
        jarvis_asked=s["asked"], speaker=_speaker(), private=_user_private(),
        in_call=in_call, call_app=app, window_s=cfg["window_s"], wake_s=cfg["wake_s"])


def judge(text: str, speaker: Optional[str] = None) -> Decision:
    """`decide` on the live app, and remember a name so the next sentence carries.

    `speaker` overrides the live monitor's verdict when the caller judged the
    whole turn itself (the pipeline engine's `turn_speaker`), which is more
    reliable than the last rolling window."""
    try:
        ctx = gather()
        if speaker in ("owner", "other"):
            ctx.speaker = speaker
        d = decide(text, ctx)
        if d.named:
            note_named()
        return d
    except Exception as e:                      # never let the filter cost a request
        return Decision(True, 0.5, f"addressee error: {e}")


def firmly_not(text: str, speaker: Optional[str] = None) -> str:
    """Why this is clearly NOT for JARVIS, or "" when it is, or might be.

    For the live engine, where the model has already heard the words and the only
    thing left to decide is whether its answer may be spoken and its tools run. In
    smart mode only strong evidence counts: someone else's voice, "I'm talking to
    someone", or a call with nothing in the words that sounds like a request."""
    try:
        mode = settings()["mode"]
        d = judge(text, speaker)
        if d.addressed or (mode != "strict" and d.score > 0.2):
            return ""
        return d.reason or "not addressed"
    except Exception:
        return ""


# ── upstream gate for the live (Gemini) engine ───────────────────────────────
def should_gate_mic(cfg: Optional[dict] = None) -> tuple[bool, str]:
    """True when the mic should NOT be streamed to the model at all.

    Only on high-confidence signals, because a gated mic cannot hear its own name:
    main.py hands the frames to the local wake-word detector instead, and only
    does so when one is ready. 'private' (default) gates just your explicit "I'm
    talking to someone"; 'calls' also gates while another app has the mic.
    """
    cfg = cfg or settings()
    if cfg["mode"] == "off" or cfg["gate_mic"] == "off":
        return False, ""
    with _lock:
        recent_wake = _now() - _state["last_wake"] <= cfg["wake_s"]
        recent_name = _now() - _state["last_named"] <= 12.0
        in_window = _now() - _state["spoke_end"] <= (
            45.0 if _state["asked"] else cfg["window_s"]) or _state["speaking"]
    if recent_wake or recent_name or in_window:
        return False, ""
    if _user_private():
        return True, "private mode"
    if cfg["gate_mic"] == "calls":
        in_call, app = _call_state(cfg["calls"])
        if in_call:
            return True, f"on a call ({app})"
    return False, ""


# ── optional second opinion for ambiguous pipeline turns ─────────────────────
_PROMPT = (
    "A voice assistant named Jarvis hears everything its owner says, including "
    "talk with other people. Decide whether this utterance is addressed to the "
    "assistant (a request, question or reply to it) or to someone else / himself.\n"
    "{ctx}Utterance: \"{text}\"\nAnswer with exactly one word: YES or NO.")


def ask_model(text: str, d: Decision, ctx: Optional[Context] = None,
              timeout_ms: int = 1500) -> Optional[bool]:
    """One FAST-tier yes/no for an ambiguous turn. None when it could not answer in
    time — callers then keep the heuristic's verdict. Blocking: run in an executor."""
    try:
        from core import gemini
        c = ""
        if ctx is not None:
            if ctx.in_call:
                c += "The owner is currently on a call or video meeting.\n"
            if ctx.jarvis_asked and ctx.now - ctx.last_jarvis_spoke < 60:
                c += "The assistant just asked the owner a question.\n"
        raw = gemini.text(_PROMPT.format(ctx=c, text=text.replace('"', "'")[:300]),
                          tier=gemini.FAST, timeout_ms=timeout_ms)
        raw = (raw or "").strip().upper()
        if raw.startswith("YES"):
            return True
        if raw.startswith("NO"):
            return False
    except Exception:
        pass
    return None
