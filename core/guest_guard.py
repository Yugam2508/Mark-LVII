"""
core/guest_guard.py — when a guest is talking, keep the owner's private things private.

WHY
    A voice that is not Yugam's can still reach the microphone: a flatmate, a
    friend on the sofa, the TV. JARVIS may answer them ("what's the capital of
    France", "set a timer") but must not read out Yugam's messages, email,
    calendar, money, notes, memories or contacts, and must not do outward
    things in their name (send a message, place a call, buy something, unlock the
    door, delete files). core/speaker_id.py already says WHO is talking; this
    module turns that into a yes/no for each tool call.

WHERE IT RUNS
    One place: main.py `_execute_tool`, which both voice engines go through
    (the pipeline engine's tool calls arrive there too). `check(name, args)`
    returns None to go ahead, or the refusal text to hand back to the model as
    the tool's result, so the model apologises in its own words.

WHEN IT APPLIES
    Only when ALL of: the setting is on (default on), a voice print is enrolled
    (no print = we cannot tell anyone apart = behave exactly as before), and the
    speaker verdict is "other" (not "owner", and not "unknown": an unsure
    verdict never locks the owner out of their own assistant).

ON A LOCKED PHONE
    A linked phone says when it is locked (dashboard `phone_lock`), because anyone near it can say
    "Hey Jarvis". Then every tool but the harmless ones needs an unlock, or, if the owner chose "My voice" on the phone,
    a voice this PC is SURE is the owner's: here "unknown" is not enough. Timers, sound, lights, the AC
    and the torch stay open to anyone, the same line the phone draws (Locked.kt, LockRules).

WHAT IS BLOCKED
    Everything that is not listed in OPEN. It used to be the other way round, and dozens of
    tools written later (the journal, file finder, home watch, sleep log) were open to guests
    because nobody had added them here. PRIVATE and OUTWARD only choose the words of the refusal.

SETTINGS  plugin_config "guest_guard" (follows the owner between devices)
    enabled      true/false (default true)
    block        extra tool names to treat as private
    allow        tool names to let guests use even though the built-in lists block them
Standard library only; every failure path means "allow", never a dead tool.
"""
from __future__ import annotations

import array
import re
import threading
import time
from typing import Optional

NAMESPACE = "guest_guard"

# Things that READ the owner's life. A guest gets a polite no.
PRIVATE = frozenset({
    "gmail_control", "calendar_control", "phone_messages", "money_tracker",
    "notes", "long_term_memory", "recall_memory", "life_profile", "important_dates",
    "knowledge_base", "todo_list", "conversation_history", "google_drive", "notion",
    "my_day", "daily_briefing", "weekly_review", "night_review", "trips",
    "practice_log", "lecture_notes", "reading_list", "screen_time", "clipboard",
    "window_reader", "screen_process", "phone_alerts", "proactive_alerts",
    "home_routines", "device_sync", "backup", "send_later", "reminder",
    "personality", "study_timer", "study_coach", "problem_coach", "sitrep", "holo_display", "personal_knowledge", "meeting_brief",
    "errands", "promises", "lent_owed", "renewals", "deadline_radar", "grade_tracker", "goals",
    "habits", "sleep_log", "decision_journal", "lab_notebook", "comedy_notebook", "on_this_day",
    "keep_in_touch", "last_done", "where_is", "shopping_list", "meal_planner", "watchlist",
    "mission_control", "phone_files", "phone_vitals", "phone_on_the_move", "pc_notifications", "recent_files",
    "file_finder", "window_search", "window_snip", "screen_helper", "display_control",
    "usb_watch", "net_sentry", "privacy_check", "race_plan", "gear_wear", "writing_progress",
    "citations", "co_writer", "paper_finder", "read_paper", "routines", "noticed_patterns",
})

# Things that DO something in the owner's name or change the owner's setup.
OUTWARD = frozenset({
    "send_message", "whatsapp_message", "phone_control", "computer_control",
    "file_controller", "file_processor", "system_tools", "pc_care", "interpreter",
    "dev_agent", "claude_code", "claude_web", "browser_control", "cab_fares",
    "home_assistant", "aircon", "shutdown_jarvis", "save_memory", "undo",
    "voice_profile", "manners", "wake_word_settings", "device_link", "hub",
    "updater", "selection_edit", "dictation", "writer", "computer_settings",
    "windows_control", "desktop_control", "code_helper", "game_updater",
    "operations", "protocols", "modes", "stay_silent", "voice_setup",
    "pc_admin", "dev_tools", "home_watch", "background_tasks",
})

# What anybody in the room may use: general knowledge, sums, music and the picture on screen.
# Nothing that shows the owner's things, spends money, or stays changed afterwards.
OPEN = frozenset({
    "about_jarvis", "web_search", "weather_report", "sky_tonight", "flight_finder",
    "chem_calc", "circuit_calc", "physics_calc", "materials", "stats_planner", "quick_sim",
    "music_quiz", "spotify_control", "youtube_video", "video_player", "media_sessions",
    "app_audio", "monitor_control", "voice_control", "conversation", "close_camera",
    "system_status", "net_watch", "open_app",
})

# A turn-level verdict from the pipeline engine, which judges whole turns and so
# is more accurate than the live rolling window.
_turn_lock = threading.Lock()
_turn: tuple = ("unknown", 0.0)
_TURN_TTL_S = 90.0     # a tool call follows its turn within this long, however slow the model
_LIVE_TTL_S = 20.0     # same, for the Gemini Live path (rolling verdict)


def phone_lock() -> str:
    """"unlock", "voice" or "". Replaced by main.py with the dashboard's."""
    return ""


# Anything not named here waits for the unlock, new tools included.
_OPEN_LOCKED = frozenset({"aircon", "reminder", "web_search", "weather_report", "physics_calc", "chem_calc",
                          "circuit_calc", "sky_tonight", "stay_silent"})
_HARMLESS_SETTINGS = re.compile(r"(?:volume|brightness|media)_.+|mute|unmute")
_LIGHT = re.compile(r"\b(?:lights?|lamps?)$", re.I)
_HARMLESS_PHONE = frozenset({"flashlight", "timer", "alarm", "media", "volume", "ringer", "dnd", "status",
                             "answer_call", "decline_call", "now_playing", "lock"})


def harmless_locked(name: str, args: Optional[dict]) -> bool:
    a = args or {}
    action = str(a.get("action") or "").strip().lower()
    if name in _OPEN_LOCKED:
        return True
    if name == "world_clock":
        return action != "home"          # that one changes a setting
    if name == "computer_settings":
        return bool(_HARMLESS_SETTINGS.fullmatch(action))
    if name == "home_assistant":
        return bool(_LIGHT.search(str(a.get("target") or "")))
    if name == "phone_control":
        return action in _HARMLESS_PHONE
    return False


# perf_counter, because monotonic stands still for 16 ms at a time on Windows and the order counts.
_typed_at = _spoken_at = _app_at = -1e9
_voiced_s = 0.0        # sound from the phone since the last request that wasn't spoken
_SPOKEN_S = 30.0       # a note the app adds to a spoken request doesn't make it the app's
_VOICED_S = 0.3        # this much sound may be a request, before any words have come back
_VOICED_LEVEL = 400    # 16-bit samples; a quiet room stays under it


def note_input(kind: str) -> None:
    """Where the latest request came from: "spoken", "typed", or "app" (a reminder, a briefing, a
    routine). Only what was said to the phone is held back by its lock."""
    global _typed_at, _spoken_at, _app_at, _voiced_s
    now = time.perf_counter()
    if kind == "spoken":
        _spoken_at = now
        return
    _voiced_s = 0.0
    if kind == "typed":
        _typed_at = now
    else:
        _app_at = now


def note_phone_sound(pcm: bytes) -> None:
    """16 kHz sound from the phone. A tool call can come before the words, so sound counts too."""
    global _voiced_s
    if max(_typed_at, _app_at) < _spoken_at:
        return
    a = array.array("h", pcm[:len(pcm) & ~1])
    if a and sum(abs(x) for x in a[::8]) / len(a[::8]) > _VOICED_LEVEL:
        _voiced_s += len(a) / 16000
        if _voiced_s >= _VOICED_S:
            note_input("spoken")


def _said_to_phone() -> bool:
    if _typed_at > _spoken_at:
        return False
    return not (_app_at > _spoken_at and time.perf_counter() - _spoken_at > _SPOKEN_S)


def locked_out(label: Optional[str] = None) -> bool:
    """Whoever speaks does so through a locked phone, and hasn't shown to be the owner."""
    try:
        mode = phone_lock()
    except Exception:
        return False
    if not mode or not _said_to_phone():
        return False
    return mode != "voice" or (label if label is not None else current_label()) != "owner"


LOCKED_TEXT = ("BLOCKED: the phone they are speaking through is locked, and this is personal. NOT done. "
               "Do not read out or describe anything personal from memory either. "
               "Say only \"Unlock your phone first.\"")


def note_turn(label: Optional[str]) -> None:
    """The pipeline engine reports the verdict for the turn it is answering."""
    global _turn
    with _turn_lock:
        _turn = (str(label or "unknown"), time.time())


def _cfg() -> dict:
    try:
        from memory.config_manager import get_plugin_config
        c = get_plugin_config(NAMESPACE)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def _names(v) -> set:
    if isinstance(v, str):
        v = v.replace(";", ",").split(",")
    return {str(x).strip() for x in (v or []) if str(x).strip()}


def enabled(cfg: Optional[dict] = None) -> bool:
    v = (cfg if cfg is not None else _cfg()).get("enabled", True)
    return v not in (False, "false", "False", "0", 0, "off", "no")


def current_label() -> str:
    """'owner' | 'other' | 'unknown' for whoever is talking right now."""
    try:
        from core import speaker_id as sid
        if not (sid.is_enrolled() and sid.settings().get("enabled", True)):
            return "unknown"
        with _turn_lock:
            lab, ts = _turn
        if lab != "unknown" and time.time() - ts <= _TURN_TTL_S:
            # The turn verdict is only trusted while the live one doesn't flatly
            # disagree about a newer utterance.
            live, lts, _ = sid.last_speaker()
            if not (live != "unknown" and lts > ts):
                return lab
        return sid.recent_label(within=_LIVE_TTL_S)
    except Exception:
        return "unknown"


def is_guest(label: Optional[str] = None) -> bool:
    return (label if label is not None else current_label()) == "other"


def guest_talking() -> bool:
    """The last words were a guest's: not to be learnt as the owner's, nor answered with a note
    from the owner's memory."""
    try:
        return enabled() and is_guest()
    except Exception:
        return False


def category(name: str, cfg: Optional[dict] = None) -> Optional[str]:
    """'private', 'outward' or None (fine for anyone) for a tool name. Not listed: 'outward'."""
    cfg = cfg if cfg is not None else _cfg()
    name = str(name or "")
    if name in _names(cfg.get("allow")):
        return None
    if name in PRIVATE or name in _names(cfg.get("block")):
        return "private"
    return None if name in OPEN else "outward"


def owner_name() -> str:
    try:
        from core import manners
        return manners.current_name() or "Yugam"
    except Exception:
        return "Yugam"


def refusal(name: str, cat: str) -> str:
    who = owner_name()
    if cat == "outward":
        return (f"BLOCKED: a guest is speaking, not {who}. That needs {who} in person. "
                f"Tell them politely that it needs {who}, in one short sentence, and offer to help "
                f"with something general instead.")
    return (f"BLOCKED: that's private to {who} and a guest is speaking. Do not read out or "
            f"describe any of it. Say \"That's private to {who}\" in one short sentence and "
            f"offer general help instead.")


def check(name: str, args: Optional[dict] = None, label: Optional[str] = None) -> Optional[str]:
    """None = go ahead. Otherwise the text to return to the model as the result."""
    try:
        cfg = _cfg()
        cat = category(name, cfg)
        if not harmless_locked(name, args) and locked_out(label):
            return LOCKED_TEXT
        if not enabled(cfg):
            return None
        if cat is None or not is_guest(label):
            return None
        return refusal(name, cat)
    except Exception:
        return None
