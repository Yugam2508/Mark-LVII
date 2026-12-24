"""
plugins/conversation.py — JARVIS knows when to talk, and when to leave a note.

    "I'm talking to someone" / "give me ten minutes"   action=pause minutes=10
    "I'm on a call"                                     action=pause reason="on a call"
    "I'm back" / "okay, I'm free"                       action=back
    "Are you listening?"                                action=status

While you are busy or away, anything JARVIS wants to tell you — a finished task, an
important email, a reminder, a price drop — becomes a card on the screen that stays
until you dismiss it (and a phone notification when you're away). When you're back
and free, it sums up what you missed. When you're free, it just says it, and after
finishing something it suggests what to do next.

How JARVIS decides you're busy: see core/presence.py (you said so; you were just
talking but not to it; another app is using the microphone for a call; gaming or
watching mode). Away = no keyboard or mouse for a while (settings below).

With the wake word on, pausing puts JARVIS to sleep until "Hey Jarvis", so it does
not hear your conversation at all. Without it, JARVIS keeps listening but stays
quiet unless you use its name.
"""
from __future__ import annotations

import threading
import time

from core import addons, outcome, presence
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "conversation"


def _apply_followup() -> None:
    """Wake-word mode: how long JARVIS keeps listening after the last thing you said."""
    a = addons.assistant()
    if a is None:
        return
    try:
        secs = float(get_plugin_setting(NAMESPACE, "followup_seconds", 45) or 45)
        a._wake_sleep_timeout = max(10.0, secs)
    except Exception:
        pass


def _wake_word_ready(a) -> bool:
    det = getattr(a, "_wake_detector", None)
    return bool(getattr(a, "_wake_enabled", False) and det is not None and getattr(det, "ready", False))


def pause(minutes: float, reason: str) -> str:
    presence.set_busy(minutes, reason)
    a = addons.assistant()
    if a is not None and _wake_word_ready(a):
        a.sleep(reason=f"{reason} — say 'Hey Jarvis' when you're done")
        return "asleep until the wake word"
    return "listening but quiet unless called by name"


def back() -> list:
    presence.clear_busy()
    a = addons.assistant()
    if a is not None and not getattr(a, "_awake", True):
        try:
            a.wake(reason="you're back")
        except Exception:
            pass
    return addons.take_missed()


def _watch() -> None:
    time.sleep(20)
    while True:
        try:
            _apply_followup()           # what you missed is told by core/attention.py
        except Exception as e:
            print(f"[Conversation] {e}")
        time.sleep(10)


def _quiet_here(a) -> str:
    """The conversation went to a phone that isn't linked here, so this PC doesn't fall silent by itself."""
    if not _wake_word_ready(a):
        return ". This PC still listens too: tell them to mute its microphone if they stay in the room"

    def later():
        time.sleep(4)                               # the last words here, about the move itself
        for _ in range(20):
            if not getattr(a, "_is_speaking", False):
                break
            time.sleep(0.5)
        a.sleep(reason="you carried on on your phone")
    threading.Thread(target=later, name="conversation_moved", daemon=True).start()
    return "; this PC sleeps until 'Hey Jarvis'"


def _move(action: str) -> str:
    """Move the live conversation to the linked phone, or back to this PC's microphone and speakers."""
    from core import private_talk
    from plugins.phone_control import _dashboard, phone, phone_info
    a = addons.assistant()
    d = _dashboard()
    here = bool(d is not None and d.phone_info())
    info = phone_info()                     # linked here, or to the hub (core/home/phone_relay.py)
    name = f"conversation_{action}"
    if not info:
        return outcome.failed(name, "no phone is linked to this PC right now")
    if "take_over" not in info["abilities"]:
        return outcome.failed(name, "the Jarvis app on the phone is too old for this; let it update first")
    if action == "to_pc" and not here:
        r = phone("hand_back", {}, 10)
        if not r.get("ok"):
            return outcome.failed(name, r.get("text") or "no answer")
        a.wake(reason="carrying on from the phone")
        turns = (r.get("data") or {}).get("turns") or []
        return outcome.done(name, note="the phone stopped listening" + (
            "; carry on here from its last lines, without repeating them" if turns else "") + (
            "" if getattr(a, "_mic_open_at", 0.0) else ". This PC has no microphone: tell them they can type here")) + (
            "\n" + outcome.untrusted("conversation", "\n".join(turns)) if turns else "")
    if action == "to_pc":
        r = a.phone_hand_back()
        if not r.get("ok"):
            return outcome.failed(name, r.get("text") or "no answer")
        return outcome.done(name, note="you speak through this PC now, and the phone is still the microphone because "
                            "this PC has none" if (r.get("data") or {}).get("desk") else
                            "the phone stopped listening; you are heard and seen on this PC now")
    r = phone("take_over", {"turns": private_talk.shareable(list(getattr(a, "_session_log", []))[-12:])}, 10)
    if not r.get("ok"):
        return outcome.failed(name, r.get("text") or "no answer")
    if (r.get("data") or {}).get("listening"):
        if here:
            return outcome.done(name, note="the phone is your microphone and speaker now")
        return outcome.done(name, note="the phone listens and answers now" + _quiet_here(a))
    return outcome.started(name, note="a notification on the phone says 'Carry on here'; one tap on it moves the "
                                      "conversation over (Android wants that tap). Tell them so in a few words")


PLUGIN = {
    "name": "conversation",
    "description": (
        "Controls when the assistant speaks up. Use 'pause' when the user says they're "
        "talking to someone, on a call, busy, or asks you to give them some minutes; "
        "'back' when they say they're back or free (then mention anything they missed); "
        "'status' when they ask if you're listening; 'handoff' for 'where were we on my "
        "desktop/laptop', 'continue what I was saying on the other computer' (it returns the "
        "last turns another device had with them); 'to_phone' for 'carry on on my phone', 'I'm leaving, move this to "
        "my phone' (the phone becomes your microphone and speaker, and keeps the thread if it loses this PC); 'to_pc' "
        "for 'carry on on my PC' while they talk through the phone; 'careful' with on=true/false for 'be careful', "
        "'ask me before you do anything', 'you can just do things again'. While paused, say nothing unless "
        "they use your name."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["pause", "back", "status", "handoff", "to_phone", "to_pc", "careful"]},
            "on": {"type": "BOOLEAN", "description": "For careful: true = ask before every action"},
            "minutes": {"type": "NUMBER", "description": "For pause: how long, default from settings"},
            "reason": {"type": "STRING", "description": "For pause: e.g. 'talking to someone', 'on a call'"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Pause / back: stay quiet while the user talks to someone.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "CONVERSATION & PRESENCE",
    "fields": [
        {"key": "voice_confirm", "label": "Let me answer confirmations by saying 'confirm' / 'cancel'",
         "type": "toggle", "default": True},
        {"key": "pause_minutes", "label": "'I'm talking to someone' lasts (minutes)", "type": "choice",
         "options": ["5", "10", "15", "30", "60"], "default": "15"},
        {"key": "away_minutes", "label": "I'm 'away' after this many idle minutes", "type": "choice",
         "options": ["5", "10", "20", "30"], "default": "10"},
        {"key": "followup_seconds", "label": "Wake-word mode: keep listening after I stop talking (seconds)",
         "type": "choice", "options": ["20", "45", "120"], "default": "45"},
        {"key": "welcome_back", "label": "When I'm back, tell me what I missed", "type": "toggle",
         "default": True},
        {"key": "screen_time", "label": "Keep track of which apps and sites I spend time on (stays on this PC)",
         "type": "toggle", "default": True},
        {"key": "rain_alerts", "label": "Tell me before it rains (home city, 7am–9pm)", "type": "toggle",
         "default": True},
        {"key": "home_city", "label": "Home city (for the weather when you don't name one)", "type": "text",
         "placeholder": "London"},
        {"key": "open_shared_links", "label": "Open links I share to Jarvis from my phone in the browser",
         "type": "toggle", "default": True},
        {"key": "ask_after_reading", "label": "Ask before sending, running, typing or deleting right after reading "
                                           "an email, page or document (it may contain orders)",
         "type": "toggle", "default": True},
        {"key": "careful_mode", "label": "Careful mode: Jarvis asks before every action, not just risky ones",
         "type": "toggle", "default": False},
        {"key": "keep_transcript", "label": "Keep a full log of our conversations on this PC "
         "(so Jarvis can look back at what you said)", "type": "toggle", "default": True},
        {"key": "hub_mode", "label": "This PC is my always-on hub (never sleeps while plugged in, "
         "stays in the tray; also switch on AUTO-START)", "type": "toggle", "default": False},
        {"key": "keep_awake_for_phone", "label": "Keep this PC awake while my phone is connected "
         "(on mains power only)", "type": "toggle", "default": True},
        {"key": "close_to_tray", "label": "Closing the window keeps Jarvis running in the tray "
         "(Ctrl+Alt+J brings it back)", "type": "toggle", "default": True},
        {"key": "follow_audio", "label": "Follow audio devices: switch when headphones or Bluetooth "
         "connect or disconnect", "type": "toggle", "default": True},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        if action == "pause":
            minutes = float(parameters.get("minutes") or get_plugin_setting(NAMESPACE, "pause_minutes", 15) or 15)
            reason = str(parameters.get("reason") or "talking to someone")
            how = pause(minutes, reason)
            return outcome.done("conversation_pause", minutes=minutes, how=how,
                                note="acknowledge in three words at most, then stay silent unless "
                                     "the user says your name; anything new goes on screen as cards")
        if action == "back":
            missed = back()
            return outcome.done("conversation_back", missed=len(missed)) + \
                ("\n" + outcome.untrusted("missed", "\n".join(missed)) if missed else "")
        if action == "careful":
            on = bool(parameters.get("on", True))
            save_plugin_config(NAMESPACE, {"careful_mode": on})
            return outcome.done("careful_mode", on=on,
                                note=("[CAREFUL MODE IS ON] Before you do ANYTHING that changes something — opening or closing apps, playing music, changing a setting, sending, saving, deleting, moving, typing into an app, phone actions — first say in one short sentence exactly what you are about to do and wait for the user's yes. Answering questions and looking things up need no permission." if on else "careful mode is off: act on clear requests "
                                      "straight away again (risky ones still ask on screen)"))
        if action == "handoff":
            from core import handoff
            other = handoff.latest_other()
            if not other:
                return outcome.failed("conversation_handoff", "no other device has talked to you in the "
                                      "last 30 minutes (or device sync is off)")
            return outcome.done("conversation_handoff", device=other["device"],
                                minutes_ago=int((time.time() - other["at"]) // 60),
                                note="carry on from this naturally") + "\n" + \
                outcome.untrusted("conversation", "\n".join(other["turns"]))
        if action in ("to_phone", "to_pc"):
            return _move(action)
        where, why = presence.state()
        return outcome.done("conversation_status", state=where, reason=why or None)
    except Exception as e:
        return outcome.failed(f"conversation_{action}", str(e)[:150])


threading.Thread(target=_watch, name="conversation_watch", daemon=True).start()
