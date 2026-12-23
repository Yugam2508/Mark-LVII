"""
core/confirm.py — a confirmation the model cannot forge.

THE PROBLEM WITH THE OLD GATE
    computer_settings guarded shutdown and restart like this:

        confirmed = str(params.get("confirmed", "")).lower()
        if confirmed not in ("yes", "true", "1", "confirm"):
            return "Please confirm by calling again with confirmed=yes."

    `confirmed` is a tool parameter, which means the *model* writes it. Nothing
    stops it from sending confirmed=yes on the first call, and nothing checks
    that a human was ever involved. It is a convention, not a gate — and its
    coverage was two actions, so deleting files and switching off the WiFi the
    assistant is talking over went through with no gate at all.

THE DESIGN HERE
    The confirmation token is issued by the *interface*, never by the model:

      1. An action calls `request(...)` with a callable that does the real work.
      2. This module hands the UI a banner with CONFIRM / CANCEL and returns
         IMMEDIATELY with a sentence for the model to say out loud.
      3. If — and only if — the user presses CONFIRM, the UI calls `resolve()`,
         which runs the stored callable off the Qt thread.

    Nothing blocks. The model keeps talking while the banner is up, so this
    costs no latency at all; in fact it is cheaper than the old gate, which
    burned two tool round trips (reject, then re-call) on every shutdown.

WHAT BELONGS HERE AND WHAT DOES NOT
    Only genuinely irreversible things. Anything that can be reversed should be
    done at once and pushed onto core/undo.py instead — undo is faster than a
    question, and an assistant that asks before every action is one nobody uses.
"""

from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Optional

# A pending confirmation is abandoned after this long. Chosen to outlast a
# normal "hang on, let me look at the screen" pause without leaving a live
# shutdown button sitting on the HUD for the rest of the day.
TIMEOUT_SECONDS = 90.0


@dataclass
class _Pending:
    key:     str
    title:   str
    detail:  str
    run:     Callable[[], str]
    at:      float
    # Optional EDIT support. `fields` is a list of
    #   {"key": str, "label": str, "value": str, "multiline": bool}
    # and `run_edited(values)` performs the action with what the person typed.
    # The values come from the person's own keyboard on the HUD — never from the
    # model — so editing does not weaken the gate.
    fields:     Optional[list] = None
    run_edited: Optional[Callable[[dict], str]] = None
    editing:    bool = False
    # Speech this soon after the banner went up was said before it could be read.
    grace:      float = 0.6
    turn:       int = 0
    followed:   bool = False     # came up by itself after another one was answered
    auto:       bool = False     # a trigger on the phone asked for it, not the user just now


_pending: Optional[_Pending] = None
# "Message Asha and Ben" makes two questions out of one request: the second waits here for the first.
_next: list = []
_turn = 0                    # counts the user's requests
_turn_over = True            # Jarvis has answered since: the next speech is a new request
# A trigger on the phone went off by itself ("when I leave work, text Mum"). What it asks waits behind the user's
# own questions, and only a press answers it: a "yes" in the room was said to something else.
_auto = False
_by = threading.local()
SHOWN_CHARS = 600            # how much of the detail the phone gets (ui.py, show_confirm)
CLICK_GRACE_S = 0.5          # a click this soon after a banner came up by itself was meant for the one before
_lock = threading.Lock()

# ── Answering by voice ────────────────────────────────────────────────────────
# The answer comes from the person's own speech as the microphone transcribed
# it (main.py passes every piece of the user's input transcript to hear()), never
# from a model tool call — so an email that says "confirm" in its text cannot
# confirm anything. Only speech that arrives after the banner went up counts.
_YES = re.compile(r"\b(confirm(?:ed)?|yes,? (?:send|do|go|confirm|please)|send it|go ahead|do it|"
                  r"approved?|that'?s fine|ship it)\b", re.I)
_NO = re.compile(r"\b(cancel|don'?t|do not|no,? (?:don'?t|stop|cancel|wait)|stop|abort|wait|never ?mind)\b", re.I)
# "I'll confirm with her first" and "why would you do it" are not a yes.
_NOT_YET = re.compile(r"\b(?:i'?ll|i will|let me|need to|have to|going to|gonna|did (?:you|i)|should i|why would (?:you|i))\s+"
                      r"(?:just |also )?(?:confirm|send it|do it|go ahead|approve)\b", re.I)
_SHORT_YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|ok(?:ay)?)\W*(?:please\W*)?$", re.I)
_SHORT_NO = re.compile(r"^\W*(no|nope|nah)\W*$", re.I)
# "No, send it to Mum instead"
_NO_FIRST = re.compile(r"^\W*(?:no|nope|nah)\b(?!\s*(?:problem|worries|objection|issue))", re.I)
# "Send it to Mum instead" or "go ahead, but tomorrow" asks for something other than what is on screen.
_CHANGED = re.compile(r"\b(?:instead|but|rather|later|tomorrow|tonight|after|before|until|unless|once|when|if|first|change|"
                      r"(?:send|do) it (?:at|in|on))\b", re.I)
_heard: list = []
_heard_at = 0.0
_heard_n = 0                 # which piece was last: two can share one tick of the Windows clock
# A yes counts once they have finished: "send it" may go on as "to Mum instead". A no counts at once.
DONE_S = 0.9
MAX_WAIT_S = 8.0             # a microphone that never falls silent (music, a fan) can't hold a yes up for ever
NEW_SENTENCE_S = 2.5         # what was said before a pause this long is not part of the answer

# Set once at startup by main.py. Signature: (title, detail) -> None for show,
# and () -> None for hide. Both are marshalled onto the Qt thread by the UI.
_show_cb: Optional[Callable[[str, str], None]] = None
_hide_cb: Optional[Callable[[], None]] = None
_log_cb:  Optional[Callable[[str], None]] = None


def bind(show, hide, log=None) -> None:
    """Wire this module to the HUD. Called once from main.py at startup."""
    global _show_cb, _hide_cb, _log_cb
    _show_cb, _hide_cb, _log_cb = show, hide, log


def _log(msg: str) -> None:
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


def request(key: str, title: str, detail: str, run: Callable[[], str],
            fields: Optional[list] = None,
            run_edited: Optional[Callable[[dict], str]] = None) -> str:
    """Park an irreversible action behind the on-screen gate.

    With `fields` and `run_edited`, the banner also offers EDIT: the person can
    change those fields (an email's recipient, subject and text, say) before
    pressing CONFIRM, and `run_edited(values)` is called with what they typed.

    Returns the sentence the tool should hand back to the model — phrased as an
    instruction so the assistant asks the user out loud in their own language,
    rather than reading an English string verbatim."""
    global _pending

    if _show_cb is None:
        # No interface bound (headless, or a very early call). Refuse rather
        # than silently performing something irreversible.
        return (f"I cannot confirm '{title}' right now because the interface is "
                f"not available, so I have not done it.")

    editable = [dict(f) for f in fields] if (fields and run_edited) else None
    _heard.clear()
    with _lock:
        now = _pending
        if now is not None and not now.editing and time.monotonic() - now.at >= TIMEOUT_SECONDS:
            now = None
        dropped = []
        if now is None:
            dropped, _next[:] = _next[:], []         # nobody answered the one before these
        auto = getattr(_by, "auto", None)
        p = _Pending(key=key, title=title, detail=detail, auto=_auto if auto is None else auto,
                     run=run, at=time.monotonic(),
                     fields=editable, run_edited=run_edited if editable else None,
                     # One banner taking another's place: a "yes" on its way was meant for the first one.
                     grace=2.5 if now is not None and now.title != title else 0.6, turn=_turn)
        first = now.title if now is not None and _waits(p, now) else ""
        if not first:
            _pending = p
    for q in dropped:
        _log(f"SYS: Confirmation expired — {q.title}")
    if first:
        _log(f"SYS: Next to confirm — {title}")
        _when_expired(now)
        if p.auto:
            return (
                f"[CONFIRMATION_PENDING] {title} waits until the user has answered '{first}', then comes up by itself. "
                f"A trigger on the phone asked for it, so only a press on the HUD or the phone answers it. Tell the user "
                f"that in ONE short sentence. Do not call this again and do not claim it is done."
            )
        return (
            f"[CONFIRMATION_PENDING] '{first}' is on screen and must be answered first; {title} comes up by itself "
            f"right after that. Say ONE short sentence in the user's own language naming both and asking for the "
            f"first. Do not call this again, do not claim it is done, and do not answer for them."
        )

    try:
        _show_cb(title, detail)
    except Exception as e:
        with _lock:
            _pending = None
        return f"Could not ask for confirmation: {e}. Nothing was done."

    _log(f"SYS: Awaiting confirmation — {title}")
    how = ("with a press on the HUD or the phone (a trigger asked for it, so a spoken yes doesn't count)" if p.auto
           else "on the HUD, or by saying 'confirm' or 'cancel'" if voice_enabled()
           else "on the HUD")
    return (
        f"[CONFIRMATION_PENDING] I have put a confirmation on screen for: {title}. "
        f"Say ONE short sentence in the user's own language telling them you need "
        f"them to confirm it {how} before you do it. Do not claim it is done, and do "
        f"not answer for them."
    )


def _waits(p: _Pending, now: _Pending) -> bool:
    """Put `p` in the queue, or in the place of the one there that it repeats or corrects. False when it
    belongs on screen instead of `now`: the same action again, or the user has asked for something else since."""
    def same(q: _Pending) -> bool:
        return q.auto == p.auto and (
            (q.key == p.key and (q.detail == p.detail or q.turn != p.turn)) or (q.title == p.title and q.turn != p.turn))
    def twice(q: _Pending) -> bool:
        return q.key == p.key and q.title == p.title and q.detail == p.detail
    if p.auto:
        if twice(now) or any(twice(q) for q in _next):
            return True                    # it is asked already, by the user or by the same trigger
        _next.append(p)
        return True
    _next[:] = [q for q in _next if not (q.auto and twice(q))]      # the user now asks for it themselves
    if now.auto and not now.editing:
        if not twice(now):
            _next.insert(_first_auto(), now)       # steps back, and comes up again afterwards
        return False
    if now.key == p.key and same(now) or now.editing and p.title == now.title:
        return False
    for i, q in enumerate(_next):
        if same(q):
            _next[i] = p
            return True
    if now.turn != p.turn and not now.editing:
        return False
    _next.insert(_first_auto(), p)
    return True


def _first_auto() -> int:
    return next((i for i, q in enumerate(_next) if q.auto), len(_next))


def _when_expired(p: _Pending) -> None:
    """Somebody waits behind `p`: they come up when nobody has answered it in time."""
    def judge() -> None:
        if not p.editing and time.monotonic() - p.at > TIMEOUT_SECONDS:
            resolve(False, only=p)
    t = threading.Timer(max(0.0, p.at + TIMEOUT_SECONDS - time.monotonic()) + 0.5, judge)
    t.daemon = True
    t.start()


def voice_enabled() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("conversation", "voice_confirm", True))
    except Exception:
        return True


def verdict(text: str) -> Optional[bool]:
    """True = confirm, False = cancel, None = not an answer. 'No' wins ties."""
    t = (text or "").strip()
    if not t:
        return None
    if _NO.search(t) or _SHORT_NO.match(t) or _NO_FIRST.match(t):
        return False
    if _CHANGED.search(t):
        return None
    t = _NOT_YET.sub(" ", t)
    if _YES.search(t) or _SHORT_YES.match(t):
        return True
    return None


def user_spoke(new: bool = False) -> None:
    """The user said something. `new`: certainly another request (typed), not the rest of the last one."""
    global _turn, _turn_over, _auto
    with _lock:
        if new or _turn_over:
            _turn += 1
            _auto = False
        _turn_over = False


def automatic() -> None:
    """What is asked from now until the user next says something comes from a trigger on the phone."""
    global _turn_over, _auto
    with _lock:
        _auto, _turn_over = True, False


@contextmanager
def asked_by(auto: bool):
    """Who asked for the tool this thread runs, whatever the conversation is about meanwhile."""
    before, _by.auto = getattr(_by, "auto", None), auto
    try:
        yield
    finally:
        _by.auto = before


def turn_ended() -> None:
    global _turn_over
    with _lock:
        _turn_over = True


def hear(piece: str) -> Optional[bool]:
    """A piece of the USER's transcribed speech. A clear no cancels the waiting confirmation at once,
    a clear yes confirms it when nothing more follows. Returns the verdict so far, or None."""
    global _heard_at, _heard_n
    if not piece or not voice_enabled():
        return None
    try:
        from core import guest_guard
        if guest_guard.is_guest():
            return None                    # somebody else in the room, or the television
    except Exception:
        pass
    with _lock:
        p = _pending
        if p is None or p.auto or p.editing or time.monotonic() - p.at < p.grace:
            return None
        if time.monotonic() - p.at > TIMEOUT_SECONDS:
            return None
        now = time.monotonic()
        if now - _heard_at > NEW_SENTENCE_S:
            _heard.clear()
        _heard_at = now
        _heard_n += 1
        nth = _heard_n
        _heard.append(piece)
        text = " ".join(_heard)[-600:].strip()
    answer = verdict(text)
    if answer:
        try:
            if guest_guard.locked_out():
                return None                # said to a locked phone: anyone may say no, not yes
        except Exception:
            pass
    if answer is False:
        _log(f"SYS: Heard '{text}' — cancelling.")
        _heard.clear()
        resolve(False, only=p)
    elif answer:
        _when_finished(p, nth, now + MAX_WAIT_S)
    return answer


def _when_finished(p: _Pending, nth: int, latest: float) -> None:
    """Confirm `p` once DONE_S has passed since the `nth` piece without another word."""
    def judge() -> None:
        with _lock:
            if _pending is not p or p.editing or _heard_n != nth:
                return                     # answered, replaced, or they went on: that piece has its own timer
            text = " ".join(_heard)[-600:].strip()
        if _still_talking() and time.monotonic() < latest:
            _when_finished(p, nth, latest)      # the words are a moment behind the voice
            return
        _log(f"SYS: Heard '{text}' — confirming.")
        _heard.clear()
        resolve(True, only=p)
    t = threading.Timer(DONE_S, judge)
    t.daemon = True
    t.start()


def _still_talking() -> bool:
    try:
        from core import addons
        fn = getattr(addons.assistant(), "_user_talking", None)
        return bool(fn()) if callable(fn) else False
    except Exception:
        return False


def pending_fields() -> list:
    """The editable fields of the waiting confirmation, or [] — read by the HUD
    when it builds the banner, so the (title, detail) signal stays unchanged."""
    with _lock:
        if _pending is None or not _pending.fields:
            return []
        return [dict(f) for f in _pending.fields]


def begin_edit() -> None:
    """The person pressed EDIT. Typing takes longer than reading, so the
    confirmation stops counting down while they edit."""
    with _lock:
        if _pending is not None:
            _pending.editing = True
            _pending.at = time.monotonic()


def resolve(accepted: bool, values: Optional[dict] = None, only: Optional[_Pending] = None) -> None:
    """Called by the UI when the user presses CONFIRM or CANCEL. `values` holds
    the edited fields when the person used EDIT. `only` answers that one question and no other.

    Runs the stored callable on a worker thread — this is invoked from the Qt
    thread, and shutting the machine down from inside a button handler would
    freeze the interface on its way out."""
    global _pending

    with _lock:
        if only is not None and _pending is not only:
            return
        p = _pending
        stray = (only is None and p is not None and p.followed and not p.editing
                 and time.monotonic() - p.at < CLICK_GRACE_S)
        after = None
        if not stray:
            after = _pending = _next.pop(0) if _next else None
        if after is not None:
            after.at, after.grace, after.followed, after.turn = time.monotonic(), 2.5, True, _turn

    if _hide_cb:
        try:
            _hide_cb()
        except Exception:
            pass

    if p is None:
        return
    if stray or after is not None:
        try:
            _show_cb((after or p).title, (after or p).detail)
        except Exception as e:
            _log(f"ERR: Could not ask for confirmation: {e}")
    if stray:
        return

    if not p.editing and time.monotonic() - p.at > TIMEOUT_SECONDS:
        _log(f"SYS: Confirmation expired — {p.title}")
        _ask_next(after)
        return

    if not accepted:
        _log(f"SYS: Cancelled — {p.title}")
        _ask_next(after)
        return

    edited = None
    if values and p.run_edited and p.fields:
        originals = {f["key"]: str(f.get("value", "")) for f in p.fields}
        cleaned = {k: str(values.get(k, originals[k])) for k in originals}
        if cleaned != originals:
            edited = cleaned

    def _worker():
        op = None
        try:
            from core import ops
            op = ops.start(p.title, kind="confirmed")
        except Exception:
            pass
        try:
            result = (p.run_edited(edited) if edited is not None else p.run()) or "Done."
            if op is not None:
                op.finish(ok=not str(result).startswith("status=failed"))
            _log(f"SYS: Confirmed — {p.title}. {result}")
        except Exception as e:
            result = f"status=failed action={p.key.split(':')[0]} reason={str(e)[:160]!r}"
            _log(f"ERR: {p.title} failed — {e}")
            if op is not None:
                op.finish(ok=False, detail=str(e)[:80])
        _report(p.title, result, after.title if after is not None else "")

    threading.Thread(target=_worker, daemon=True,
                     name=f"confirm-{p.key}").start()


def answer_shown(title: str, detail: Optional[str], accepted: bool) -> bool:
    """A press on the paired phone. It counts only for the question the phone showed: two texts can share a title.
    `detail` is what stood under it (cut short), or None from an app that doesn't say."""
    with _lock:
        p = _pending
    if p is None or p.title[:120] != title:
        return False
    if detail is not None:
        if detail.split() != p.detail[:SHOWN_CHARS].split():
            return False
    resolve(accepted, only=p)
    return True


def _ask_next(p: Optional[_Pending]) -> None:
    if p is None:
        return
    try:
        from core import addons
        addons.say(f"The next thing to confirm is on screen now: '{p.title}'. Ask the user in ONE short "
                   + ("sentence to press yes or no there (a phone trigger asked, so a spoken answer doesn't count)."
                      if p.auto else "sentence whether to do it, and do not answer for them."))
    except Exception:
        pass


def _report(title: str, result: str, after: str = "") -> None:
    """Tell the assistant how a confirmed action ended, so it can say so out loud.

    It used to go to the log only: the model never learned whether the message
    was sent or the file moved, and would answer "did it work?" with a guess —
    one way "it said it saved it, and it hadn't" happened."""
    try:
        from core import addons
        addons.say(
            f"The action the user just confirmed ('{title}') has finished. In ONE short sentence, "
            "tell them what happened, truthfully and only from this result (if it failed or is "
            "unverified, say so plainly): " + str(result)[:1500]
            + (f"\nThen ask about the next one, which is on screen now: '{after}'." if after else ""))
    except Exception:
        pass


def pending_title() -> str:
    """'' when nothing is waiting. Lets an action avoid stacking two banners."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > TIMEOUT_SECONDS:
            return ""
        return _pending.title
