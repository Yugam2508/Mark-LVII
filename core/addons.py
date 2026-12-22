"""
core/addons.py — what background add-ons need from the running app, in one place.

A plugin's run() receives `player` (the HUD) when it is called as a tool. A
plugin that works on its own — the proactive assistant checking mail, modes
noticing a game start — has no tool call to receive it from. main.py binds the
HUD here once at start-up and those plugins read it from here.

It is standard library only and imports nothing from the app, because
core/routines (which reads the current mode for quiet hours) also runs on the
headless cloud server, where there is no HUD and nothing is ever bound.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

_lock = threading.Lock()
_player: Any = None
_say: Optional[Callable[[str], None]] = None
_assistant: Any = None

# Set by plugins/modes.py; read by core/routines/engine.py and the proactive
# plugin. A function rather than a value so the routines engine never imports
# a plugin.
_mode_policy: Optional[Callable[[], dict]] = None


def bind(player: Any = None, say: Optional[Callable[[str], None]] = None,
         assistant: Any = None) -> None:
    """Called once by main.py when the HUD exists."""
    global _player, _say, _assistant
    with _lock:
        _player, _say = player, say
        if assistant is not None:
            _assistant = assistant


def assistant() -> Any:
    """The running JarvisLive (sleep/wake, mute). None in tests and on the server."""
    return _assistant


def player() -> Any:
    return _player


def say(instruction: str) -> bool:
    """Ask the assistant to say something now (phrased by the model, in the
    user's language). False when no session is connected, nothing is bound, or
    there is no internet and no local model to follow an instruction."""
    fn = _say
    if fn is None or not can_phrase():
        return False
    try:
        fn(instruction)
        return True
    except Exception:
        return False


def can_phrase() -> bool:
    """False while only the offline command matcher is there: it ignores instructions."""
    check = getattr(_assistant, "can_phrase", None)
    return bool(check()) if callable(check) else True


def tell(text: str, instruction: str) -> bool:
    """say(instruction), or `text` read out word for word when nothing can phrase it."""
    if can_phrase():
        return say(instruction)
    plain = getattr(_assistant, "say_plain", None)
    return bool(plain(text)) if callable(plain) else False


def show(title: str, text: str) -> None:
    p = _player
    if p is not None:
        try:
            p.show_content(title, text)
        except Exception:
            pass


def edit(title: str, fields: list, actions: list, note: str = "", copy: str = "",
         player: Any = None) -> bool:
    """Open an editable draft panel (see JarvisUI.show_editable). Falls back to
    the plain content panel on a HUD without it. False when there is no HUD.
    `player` is the one a tool call received, when there is one."""
    p = player or _player
    if p is None:
        return False
    try:
        if hasattr(p, "show_editable"):
            p.show_editable(title, fields, actions, note=note, copy=copy)
        else:
            p.show_content(title, "\n\n".join(str(f.get("value", "")) for f in fields))
        return True
    except Exception:
        return False


def log(text: str) -> None:
    p = _player
    if p is not None:
        try:
            p.write_log(text)
        except Exception:
            pass


def notice(title: str, text: str, kind: str = "info") -> bool:
    """A card on the HUD that stays until dismissed (falls back to the content panel)."""
    p = _player
    if p is None:
        return False
    try:
        if hasattr(p, "show_notice"):
            p.show_notice(title, text, kind)
        else:
            p.show_content(title, text)
        return True
    except Exception:
        return False


def say_unprompted(instruction: str, plain: str, lost: Callable[[], None]) -> bool:
    """For core/attention.py: say something nobody asked for, never over the user. `plain` is read out
    when no model can phrase it; `lost` is called when no pause came, so nothing vanishes."""
    fn = getattr(_assistant, "say_unprompted", None)
    if callable(fn):
        return bool(fn(instruction, plain, lost))
    return say(instruction)


def notify(title: str, text: str, instruction: str, *, urgent: bool = False,
           kind: str = "info", phone: bool = True, key: str = "", asked: Optional[bool] = None,
           level: str = "", expires_min: Optional[float] = None, summary: str = "",
           phone_text: str = "", show: Optional[Callable[[], None]] = None,
           on_told: Optional[Callable[[], None]] = None) -> str:
    """Tell the user something JARVIS decided to bring up on its own. core/attention.py decides
    whether it is said now, at the next pause, shown as a card, sent to another device, or dropped
    as a repeat. `instruction` should already wrap any outside text with core.outcome.untrusted().

        asked        True for the result of something the user requested
        key          a stable id, "deadline:ab12#24h": never told twice in a day; the part before
                     '#' is the subject, so two features don't both bring it up
        level        "low" for nice-to-know (dropped when there is no good moment)
        expires_min  after this many minutes it is no longer worth saying
        summary      one line for "while you were away" (default: title and first line)
        phone_text   what another device may show, when that is less than `text`
        show         how to show it, instead of the plain panel
        on_told      called once it was really said or sent
    Returns 'said', 'waiting', 'card', 'card+phone', 'forwarded' or 'dropped'."""
    from core import attention
    return attention.submit(title, text, instruction, urgent=urgent, kind=kind, phone=phone, key=key,
                            asked=asked, level=level, expires_min=expires_min, summary=summary,
                            phone_text=phone_text, show=show, on_told=on_told)


def missed() -> list:
    """What was carded while busy, away or in quiet hours, and is still true. Reads only."""
    from core import attention
    return attention.missed()


def take_missed() -> list:
    """The same, once, for whoever tells the user."""
    from core import attention
    return attention.take_missed()


def set_mode_policy(fn: Callable[[], dict]) -> None:
    global _mode_policy
    _mode_policy = fn


def mode_policy() -> dict:
    """The current mode's rules, or an empty dict when modes are not installed."""
    fn = _mode_policy
    if fn is None:
        return {}
    try:
        return fn() or {}
    except Exception:
        return {}
