# ── One Jarvis at a time ─────────────────────────────────────────────────────
# Before anything else: a second copy (shortcut clicked twice, start-at-login plus
# the hub watchdog) asks the first to come to the front and leaves. core/single.py.
if __name__ == "__main__":
    try:
        from core import single as _single
        if not _single.claim():
            raise SystemExit(0)
        from core import watchdog as _watchdog
        _watchdog.started()
    except Exception as _e:
        print(f"[single] skipped: {type(_e).__name__}: {_e}")

import platform as _platform
import subprocess as _subprocess

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            # Text output is decoded with the system code page, and one byte it doesn't
            # know (git prints UTF-8) lost the whole output with an IndexError.
            if kw.get("text") or kw.get("universal_newlines") or kw.get("encoding"):
                kw.setdefault("errors", "replace")
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen


# ── Console must survive non-UTF-8 code pages ────────────────────────────────
# Every status line in this file carries an emoji, and on a legacy Windows
# console the active code page is the system one — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# because most of these prints sit inside the receive loop it takes the session
# down on startup. Reconfiguring to UTF-8 with a replacement fallback costs
# nothing and makes the app launch the same way in every locale.
import sys as _sys

for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # pythonw / redirected pipes / anything exotic — never fatal

# ── Leave evidence when something goes wrong ─────────────────────────────────
# Console output is also written to logs/jarvis.log, and any uncaught exception
# (main thread or worker) leaves a report in logs/crashes/ that the next start
# offers to copy (core/crash_guard.py). Standard library only.
try:
    from core import crash_guard as _crash_guard
    _crash_guard.install()
except Exception as _e:
    _crash_guard = None
    print(f"[crash_guard] not installed: {type(_e).__name__}: {_e}")

# ── HTTPS trusts the system's roots AND certifi's ────────────────────────────
# A Windows store that never fetched a root failed every urllib call to that
# site with an "SSL problem" (CERTIFICATE_VERIFY_FAILED). core/tls.py.
try:
    from core import tls as _tls
    _tls.install()
except Exception as _e:
    print(f"[tls] not installed: {type(_e).__name__}")

# ── A bad self-update takes itself back ──────────────────────────────────────
# Counts starts after an update until the app has run long enough to trust it;
# the third start that never got there puts the previous version back and
# starts that instead (core/update_guard.py). Standard library only, and first,
# so a broken import further down can't stop it.
try:
    from core import update_guard as _update_guard
    if __name__ == "__main__" and _update_guard.on_boot():      # the installer imports this file to try it
        _update_guard.start_again()
except Exception as _e:
    print(f"[update_guard] skipped: {type(_e).__name__}: {_e}")

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
import re
import threading
import time
import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    save_fact, search_memory, set_trim_notifier,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_jarvis,
# system_status).
from core import hub_care as _hub_care, offline_brain, outcome
from core.home import store as home_store
from core import closing
from core import interpreting
from core import quick_commands
from core import names as taught_names
from core import room_recorder
from core import toolset
from core import voicectl as _vc
from core.action_loader import strip_meta
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_media_resolution, get_proactive_audio_enabled,
    get_push_to_talk_enabled, get_thinking_enabled, get_turn_tuning, get_voice,
    get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
)
from core                     import gemini as _gemini
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import first_day, injection_guard, patterns, private_talk
from core                      import audio_devices
from core.action_loader        import discover_actions
from core.echo                 import EchoGuard
from core.viseme               import VisemeStream
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
    note_assistant_speaking as wake_note_speaking,
)

# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 120.0   # seconds (2 minutes)

# How long a rule waits for its tool before saying "On it" (core/quick_commands.py).
QUICK_LIMIT = 6.0
GOODNIGHT_ONCE_S = 120.0    # the goodnight routine isn't started a second time by the same goodnight
YIELD_LIMIT = 2.5       # seconds a finished reply waits for the user to stop talking
PAUSE_LIMIT = 1.6       # seconds the speakers are held while a voice is recognised (speaker_id: 1.3)

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
# The conversation's model. A NAME, not a decision: the ladder lives in
# core/gemini.py and this is only whichever rung is currently in use, kept here
# as a module attribute because plugins read it (chat_takeover asks main for it
# so that upgrading the assistant upgrades the plugin too).
#
# It is reassigned on every connect, so a model that runs out of quota is
# stepped over and the assistant keeps talking instead of failing to start.
LIVE_MODEL          = _gemini.LIVE_MODELS[0]


def _live_voice() -> str:
    """The voice to connect with: the one picked in Customize."""
    return get_voice()
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


# ── Viseme extraction ─────────────────────────────────────────────────────────
# The avatar's mouth used to be driven by one RMS value per ~200 ms write batch,
# which is five updates a second averaged over a fifth of a second — it could
# only ever flap. These read the *shape* of each 20 ms slice straight from the
# spectrum of the audio being played, so no transcript, no forced alignment and
# no language assumption: it works the same for Turkish and English.
#
# Two numbers come out. Openness tracks the first formant — F1 climbs as the jaw
# drops, so /a/ reads open and /i/ or /u/ read closed. Width tracks the second —
# F2 is high for spread vowels (/i/, /e/) and low for rounded ones (/u/, /o/).
# Extra time beyond the device's reported output latency before the microphone
# is trusted again: covers room decay and the speaker's own settling.
_TAIL_MARGIN = 0.25

# How long a sent turn may go unanswered before the session is presumed dead.
#
# A Live session can go half-dead: the server stops answering but the socket is
# never closed, so send_client_content() still succeeds — it is a write into a
# buffer — and `session.receive()` simply awaits forever. Nothing raises. The
# user's message reaches the activity log, the HUD stays on LISTENING, the
# terminal prints nothing, and the assistant is gone until it is restarted.
# That was the single worst failure this app could have, because it looked
# exactly like the model choosing not to reply.
#
# The threshold is turn-scoped rather than idle-scoped, and measured rather than
# guessed. An idle session receives NOTHING: watched for 150 s after a reply,
# not one frame arrived unprompted, so "silence" cannot mean "dead". But an
# ANSWERED turn is fast — first audio at 1.2 s, turn_complete at 3.6 s. Thirty
# seconds is twenty-five times the measured first response, which leaves room
# for a slow tool call (those send their own traffic, which clears the deadline)
# while turning an unbounded hang into a blip.
_STALL_LIMIT = 30.0

# Why a reconnect happens when the server announces it is about to close the
# connection (goAway, roughly every ten minutes of a Live conversation).
_ROTATION = "connection rotation"
# A locked phone gets a conversation of its own, one that was told nothing personal.
_LOCKED_TALK = "locked phone"
_INTERPRETER = "the interpreter"        # to its session or back from it

_VIS_WIN = 1024        # ~43 ms analysis window at 24 kHz: enough for formants
_VIS_HOP = 480         # 20 ms between frames, i.e. 50 shapes a second

# Delay from handing the first bytes of a reply to an already-running output
# stream to hearing them: one callback period, plus whatever the DAC adds.
_FIRST_SOUND = CHUNK_SIZE / RECEIVE_SAMPLE_RATE      # ~43 ms
# How far past the device's own buffer the mouth's timeline may drift before it
# is re-anchored. The buffer is the hard limit on how much audio can be queued
# ahead, so anything beyond it plus a margin for clock error is impossible.
_CURSOR_SLACK = 0.15

# Erring early is the safe direction. A viewer tolerates a mouth that moves
# slightly before the sound far better than one that moves after it — the
# broadcast limits are about 45 ms of lag against 125 ms of lead — so where
# this is uncertain it is biased to lead.


def _pcm_visemes(samples, sr: int = 24000):
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms.

    Returns [] on anything unexpected — the mouth falls back to loudness-only
    articulation rather than the caller having to handle an error.
    """
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)     # F1 of close vowels
        b_f1_hi = (freqs >= 450) & (freqs < 1100)    # F1 of open vowels
        b_f2_bk = (freqs >= 600) & (freqs < 1300)    # F2 of rounded vowels
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)   # F2 of spread vowels
        b_hiss = (freqs >= 3800) & (freqs < 8000)    # fricatives

        # One frame per hop across the *whole* block. Stepping only while a full
        # window fits stopped 1024 - 480 samples short of the end, so a 200 ms
        # batch yielded 160 ms of schedule: the mouth ran out of frames before
        # the audio ran out of sound, and each batch no longer lined up with the
        # end of the one before it. Losing 20 % of every batch is most of why
        # the mouth did not track the words.
        out = []
        for start in range(0, x.size, _VIS_HOP):
            # The level gates closures, so it is measured over exactly this
            # 20 ms and never looks ahead. The spectrum needs a longer window
            # to resolve formants and may be short-filled at the very end.
            level = _pcm_level(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size,
                                                    dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            # A wide-open jaw physically cannot purse, so openness damps width.
            # /a/ has a low enough F2 to read as "rounded" on the bands alone;
            # letting openness suppress the width term is what keeps an open
            # vowel from pursing.
            width *= (1.0 - openness) ** 0.8
            # Fricatives are formed with a nearly closed mouth.
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((level,
                        float(min(1.0, max(0.0, openness))),
                        float(min(1.0, max(-1.0, width)))))
        return out
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    """One line per capability, straight from the live tool declarations.

    Derived rather than written down: the action and plugin registries are
    discovered at startup, so whatever the user has installed is what the model
    is told it can do. Adding a plugin extends this by itself, and removing one
    stops the model from claiming an ability it no longer has.
    """
    lines = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
            desc = (d.get("description") if isinstance(d, dict)
                    else getattr(d, "description", "")) or ""
        except Exception:
            continue
        if not name:
            continue
        desc = " ".join(str(desc).split())
        lines.append(f"- {name}: {desc[:150]}" if desc else f"- {name}")
    return "\n".join(lines)


def _describe_limits(has_vision: bool, has_mic: bool, small: bool = False) -> str:
    """The other half of self-knowledge: what is out of reach, and why.

    Derived from how the program is actually built, not from a list of refusals.
    A model that knows its boundaries stops improvising around them, and stating
    them as architecture rather than as rules keeps the answer honest in any
    language.
    """
    out = [] if small else [        # core/prompt_local.txt says these in its own words
        "- Anything not listed above is outside your reach. Say so in one clause "
        "and offer the nearest thing you can actually do — never mime an action "
        "you cannot take, and never report a result you did not get.",
        "- You act on this machine only. You cannot reach the user's other "
        "devices, accounts or hardware except through the tools listed above.",
        "- You remember what is in the memory block and what has been said this "
        "session. Anything else you were told before is gone unless it was saved.",
    ]
    # What the PLATFORM forbids, before what the build lacks.
    #
    # On Wayland, and on a macOS without Accessibility, the keyboard, mouse and
    # screen are simply not available to any program — and the APIs report
    # success anyway. A model that does not know this reports clicks that never
    # happened, which is how "it does not work properly on Linux" was described
    # for a long time without anybody being able to name the failing part.
    try:
        from core import platform_support
        out.extend(platform_support.describe_for_model(platform_support.detect()))
    except Exception as _e:
        print(f"[Limits] platform capabilities unavailable: {_e}")

    if has_vision:
        out.append(
            "- Your sight is not continuous. You see nothing until you call a "
            "vision tool, and then only that single frame at that moment — you "
            "cannot watch, monitor or notice something changing on screen.")
    else:
        out.append("- You have no sight at all in this build.")
    if has_mic:
        out.append(
            "- You hear nothing while the microphone is muted, and you cannot "
            "unmute it yourself.")
    return "\n".join(out)


def _render_prompt(template: str, values: dict) -> str:
    """Fill {tokens} in the prompt template.

    A plain replace rather than str.format: the file is meant to be edited by
    hand, and a stray brace in someone's own wording must never take the app
    down at startup.
    """
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val))
    return out


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _gemini_usable() -> bool:
    """A Gemini key is stored, and the user has not chosen to run without Gemini."""
    try:
        from memory.config_manager import load_api_keys
        cfg = load_api_keys()
    except Exception:
        return False
    return bool(str(cfg.get("gemini_api_key") or "").strip()) and not cfg.get("local_only")


def _load_system_prompt(small: bool = False) -> str:
    if small:
        # A model on the user's own hardware has neither the room nor the grip for
        # prompt.txt; see the top of core/prompt_local.txt.
        try:
            text = PROMPT_PATH.with_name("prompt_local.txt").read_text(encoding="utf-8")
            return "\n".join(ln for ln in text.splitlines() if not ln.startswith("#")).strip()
        except OSError:
            pass
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# Transcript chunks shorter than this may legitimately repeat ("evet, evet"),
# so only longer ones are treated as duplicates.
_REPEAT_MIN = 12


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    """True if this transcript chunk has already been seen this turn.

    Guards against the API re-sending the tail of a response across the several
    turn_completes a tool-using turn produces.
    """
    if len(txt) < _REPEAT_MIN:
        return bool(buf) and txt == buf[-1]
    joined = " ".join(buf)
    return txt in joined

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
    # core.action_loader (see JarvisLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Jarvis. "
            "The user can say this in ANY language. 'Goodnight' alone is home_routines, not this."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. Call it silently, without "
            "announcing it, whenever they reveal something worth remembering: name, age, city, job, "
            "preferences, hobbies, relationships, projects, future plans. NOT for weather, reminders, "
            "searches or one-time commands. Values in English whatever the conversation language. When a fact "
            "changes, save it under the SAME key; the old value is kept as history. Write dates in full "
            "(2026-03-14, not 'next Friday')."),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering | "
                        "core_user — ESSENTIAL things about the user that must shape every "
                        "conversation: main goals, what drives them, how they want to be helped. "
                        "Use when they say it matters, say 'remember this always', or it is "
                        "clearly central to their life. Keep it short and few | "
                        "core_self — how YOU should be: your character, role and standing rules "
                        "the user gave you ('you're my training partner', 'never bring up X'). "
                        "Both core_* boxes are in front of you in every session"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


def _leaf_errors(exc: BaseException) -> list[BaseException]:
    """The real failures inside `exc`. A session dies inside an asyncio.TaskGroup,
    which hands over an ExceptionGroup whose own text is only "unhandled errors in
    a TaskGroup (1 sub-exception)": nothing in it says quota, key or network."""
    if isinstance(exc, BaseExceptionGroup):
        out: list[BaseException] = []
        for sub in exc.exceptions:
            out += _leaf_errors(sub)
        real = [e for e in out if not isinstance(e, asyncio.CancelledError)]
        return real or out
    return [exc]


def _error_text(exc: BaseException) -> str:
    """Every real failure as "Type: message", with the OSError family named as
    such, because a bare TimeoutError or a refused connection often says nothing."""
    seen: list[str] = []
    for e in _leaf_errors(exc):
        name = type(e).__name__
        if isinstance(e, OSError) and name != "OSError":
            name += " (OSError)"
        text = f"{name}: {e}"
        if text not in seen:
            seen.append(text)
    return "; ".join(seen)


def _server_error_text(exc: BaseException) -> str:
    """Only what the server said. Local trouble (network, sound card) must never
    be read as a verdict on the model: "PermissionError" is not a 403."""
    return "; ".join(str(e) for e in _leaf_errors(exc)
                     if not isinstance(e, (OSError, asyncio.CancelledError, sd.PortAudioError)))


class _SilentSpeaker:
    """Stands in when no output device can be opened (HDMI audio gone with the
    monitor, a hub with no speakers): takes audio at the pace a sound card would,
    so turns still end on time and a phone can still be the voice."""
    active  = True
    latency = 0.0
    device  = None

    def write(self, data) -> None:
        time.sleep(len(data) / 2.0 / RECEIVE_SAMPLE_RATE)

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def abort(self) -> None: ...
    def close(self) -> None: ...


# Saving and looking up facts, one at a time and in the order asked: tool calls run side by side,
# so "it's Delft… no, Singapore" could otherwise be stored the wrong way round.
_memory_line = ThreadPoolExecutor(1, thread_name_prefix="memory")


class JarvisLive:
    _interp = False                 # this session is the live interpreter's (core/interpreting.py)

    def __init__(self, ui: JarvisUI):
        # Platform limits are announced once per run, not once per
        # reconnect: a dropped connection is not news about Wayland.
        self._platform_notes_shown = False
        self.ui             = ui
        self._asst_name     = "JARVIS"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self._turn_open            = False   # the model is mid-answer (audio seen, no turn_complete yet)
        # Which engine is holding the conversation, and what it can do.
        # None means Gemini Live — the default and, unless somebody has gone to
        # the providers settings and chosen otherwise, always the case. Every
        # branch below that reads it treats None as "everything is available",
        # so the Live path is exactly what it was.
        self._engine_caps          = None
        # Set only when a local pipeline is running, so push-to-talk can tell it
        # the turn is over. Live decides that on the server; nothing does here.
        self._engine               = None
        self._offline_plan         = None    # core/offline.Plan while the internet is gone
        # Deadline for "we sent a turn and the server has said nothing since".
        # None means nothing is outstanding. Armed by the send sites, cleared by
        # the first frame of ANY response, watched by _watch_stall().
        self._rx_deadline          = None
        # The last turn that must not get lost, until the model answers it (see _ask_model).
        self._owed_turns: list[dict] = []
        self._failed_turns: list[dict] = []      # asked, and the model itself could not be reached
        self._user_last_at = 0.0           # wall clock: their last words here, spoken or typed
        # Tools run beside the receive loop, not inside it (see _run_tool_calls).
        self._session_tg: asyncio.TaskGroup | None = None
        self._tools_running        = 0
        self._cancelled_calls: set[str] = set()   # calls the server withdrew
        # Abilities this user keeps using, declared in full (core/toolset.py). Read
        # once: a resumed session expects the tools it began with.
        self._favourite_tools      = toolset.learned()
        self._quick                = quick_commands.Ledger()   # done by a voice rule just now
        self._voice_rules          = None    # core/voice_rules.Listener; False = not available here
        # Turn-taking (see _local_end). All of it is touched on the event loop only.
        self._ends_ok              = True    # the server takes our "that was the end"
        self._end_sent_at          = -1e9
        self._not_mine_until       = 0.0     # the last words were clearly for someone else
        self._not_mine_said        = -1e9
        self._last_tool_at         = -1e9    # when a tool's result last went back
        self._unanswered_at: float | None = None   # a spoken turn went out; the server owes a sign of life
        self._unanswered           = 0       # spoken turns in a row it ignored
        self._user_done_at: float | None = None    # when the user stopped, for the reply time
        self._reply_gen            = 0       # goes up whenever the reply in the queue is thrown away
        # Talked over while a voice print has yet to say by whom (see _voice_cut).
        self._say_more: bytearray | None = None    # what they have said since
        self._paused_until         = 0.0     # monotonic; the speakers are held, not stopped
        self._paused_wall          = 0.0
        self._pause_again_at       = 0.0
        self._voice_run            = 0       # voiced microphone blocks in a row while idle
        self._voice_run_at         = -1e9
        self._spoke_at             = -1e9    # when Jarvis last finished a sentence (monotonic)
        self._quiet_reconnect      = False   # the server's own ~10-minute rotation: no log lines
        self._no_audio_said: set[str] = set()     # "input"/"output" missing, said once
        # Transcript-driven mouth shapes for the avatar. Fed from the receive
        # loop as words arrive, drained by the playback loop against the audio.
        self._visemes              = VisemeStream()
        self._last_out_logged      = ""      # de-dupes a re-sent transcript tail
        # Push-to-talk
        self._ptt_enabled          = False
        self._ptt_held             = False
        self._ptt                  = None    # core.hotkey.PushToTalk
        self._out_level            = 0.0     # level of the audio being played right now
        self._echo                 = EchoGuard()
        # Interrupt by voice (opt-in, plugins/voice_interrupt.py holds the switch).
        # Read off the audio thread every few seconds; see _barge_in_settings.
        self._barge_enabled        = False
        self._barge_extra          = 0       # extra blocks required on "careful"
        self._barge_run            = 0       # consecutive blocks judged to be the user
        self._barge_next_check     = 0.0
        self._stopspot             = None    # core/stop_words.StopSpotter, when enabled
        self._send_cleaned         = True    # core/aec: send the echo-cancelled mic upstream
        self._out_kind             = "speakers"   # "headset" | "speakerphone" | "speakers"
        self._out_dev_name         = ""      # name of the device actually playing
        self._spk_stream           = None    # the open speaker stream, for a fast stop
        self._flush_req            = False   # the speakers were stopped on purpose; see _write_out
        self._spk_lock             = threading.Lock()
        # Who is talking (core/speaker_id.py). The monitor costs one boolean
        # check per audio block until a voice print exists; None if the module
        # cannot even be imported.
        self._voice_id = None
        try:
            from core import speaker_id as _sid
            self._voice_id = _sid.monitor()
        except Exception:
            pass
        # Real echo cancellation for talking over JARVIS (core/aec.py); None
        # falls back to the EchoGuard heuristic below.
        self._aec = None
        try:
            from core import aec as _aec_mod
            if _aec_mod.available():
                self._aec = _aec_mod.Canceller()
                print("[JARVIS] 🗣 Echo cancellation on — talk over me to interrupt")
        except Exception as _e:
            print(f"[JARVIS] Echo cancellation unavailable ({_e}) — using the echo guard")
        # The phone as the desk microphone gets its own canceller (core/deskmic.py),
        # created on its first audio; None = feature off, the old relay is used.
        self._deskmic = None
        self._deskmic_failed = False     # not available here: don't try again every frame
        self._desk_gated = False
        self._desk_next_gate = 0.0
        # `stream.write()` returns when the buffer accepts the audio, not when the
        # speaker has finished with it, so sound is still in the room after the
        # speaking flag drops. Streaming the microphone during that gap is how an
        # assistant ends up answering itself. Measured from the device rather than
        # guessed; see _play_audio.
        self._out_latency          = 0.20    # seconds, replaced with the real value
        self._tail_until           = 0.0     # monotonic time the echo tail expires
        # Wall-clock time at which the audio written next will begin to sound.
        # The mouth is scheduled against this, never against "now": batches are
        # handed to the device far faster than they play, so "now" ran the lips
        # ahead of the words and cut every schedule short. 0 = nothing playing.
        self._play_cursor          = 0.0
        self.ui.on_push_to_talk   = self.set_push_to_talk
        self.ui.ptt_hold          = self._on_ptt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._setup_failures = 0      # sessions in a row that died right after connecting
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        # ── A linked phone that is locked (core/guest_guard.py) ─────────
        # Anyone can speak through it, so what it hears never reaches the conversation that knows
        # the user. `_bare` is the kind of conversation now open, `_want_bare` the kind to open next.
        self._bare = self._want_bare = False
        self._own_handle: str | None = None        # the user's conversation, to come back to
        self._locked_audio: list[bytes] = []       # said while the other conversation is opening
        self._locked_heard = False                 # ...and that was a voice, not Jarvis's own echo
        self._locked_loud = 0.0
        self._locked_said: list[str] = []          # what a locked phone was asked
        self._held_turns: list[tuple] = []         # typed or the app's own: for the user's conversation only
        self._sending = ""                         # whose words are on their way: "typed", a phone "trigger", or the app's
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._trigger_turn = asyncio.Lock()
        self._goodnight_at = float("-inf")         # when the goodnight routine was last started here
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        self._context_waiting: list[str] = []      # see note_context()
        self._context_given: list[str] = []        # handed over, but a resumed conversation may not know it yet
        # The live interpreter (core/interpreting.py) has a session of its own.
        self._interp_kept    = (None, None)     # (resume handle, model) of the conversation set aside
        self._interp_opened  = False    # it has introduced itself
        self._interp_ending  = False    # "stop" was heard, and may still become a longer sentence
        self._interp_words   = 0        # counts what arrives, to tell whether anything followed it
        self._interp_over    = ""       # what was said since the translation began
        self._interp_typed   = ""       # typed to be translated
        self._interp_send    = None     # the session's own send: nothing else the app sends gets through
        self._interp_asked   = False    # the user ended it, just now
        self._interp_held: list[bytes] = []     # the answer to that, until it's clear
        self._interp_later: list[str] = []      # what the app wanted said meanwhile
        interpreting.on_change = self._interpreting_changed
        self._context_busy = False

        self._enhanced_live = True  # proactive audio; auto-disabled if the server rejects it
        self._tuned_live    = True  # turn-taking / media / thinking knobs; same fallback
        self._patient_live  = True  # core/manners.py patience (end-of-speech); own fallback

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            # Console gets the full boot transcript; the activity log gets only
            # what the user has to know about. Every plugin loading correctly is
            # the expected case and does not belong in their conversation.
            logger=lambda msg: print(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        # Background add-ons (proactive assistant, modes) have no tool call to
        # receive `player` from, so they read it from core.addons.
        from core import addons as _addons
        _addons.bind(player=self.ui, say=self.plugin_say, assistant=self)
        from core import attention as _attention
        _attention.start()                       # what may be said unprompted, and when

        # Tool access for plugins that ORCHESTRATE other tools rather than doing
        # a job themselves — screen_agent is the first, and the reason this
        # exists. A plan that can route "open the browser" to `open_app` instead
        # of hunting for a desktop icon is both faster and far more likely to
        # work, and the only thing standing in the way was that a plugin had no
        # way to reach the registries. They hang on the UI object like every
        # other capability plugins are given: request_say, get_plugins, the
        # wake-word controls.
        #
        # These run on the CALLER's thread, which for a plugin is its own worker
        # rather than the event loop, so a long tool does not stall the
        # conversation. That is the same reason main.py calls the registries
        # through run_in_executor from its own side.
        self.ui.tool_catalog = self._tool_catalog
        self.ui.run_tool     = self._run_tool_for_plugin

        # Background tasks (core/tasks). Attached once request_say exists, so a
        # finished task can speak; attaching is also what resumes any task a
        # restart interrupted. A failure here costs the feature, never the app.
        try:
            from core.tasks import desktop as _tasks_desktop
            _tasks_desktop.attach(self.ui)
        except Exception as e:
            print(f"[Tasks] background tasks unavailable: {e}")

        # Routines (core/routines): the opening briefing, the check-in, the news
        # watch and every scheduled thing the user sets up. If they cannot load,
        # _routines stays None and the fixed schedules they replaced run instead.
        self._routines = None
        try:
            from core.routines import desktop as _routines_desktop
            self._routines = _routines_desktop.attach(_routines_desktop.CallbackHost(
                ready=self._routine_ready,
                idle_seconds=lambda: time.monotonic() - self._last_user_speech,
                say=self._routine_say,
                prompt=self._routine_prompt,
                builtin=self._routine_builtin,
                log=self.ui.write_log,
            ))
        except Exception as e:
            print(f"[Routines] unavailable, using the fixed schedules: {e}")

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        # It is True whenever wake word is OFF, so default behaviour is unchanged.
        self._wake_enabled     = get_wake_word_enabled()
        self._awake            = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._addr_gate = False     # core/addressee: mic held back from the model
        self._addr_next = 0.0
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT

        # Restore the saved push-to-talk preference. Doing it here rather than
        # in __init__ means the hotkey thread only exists once there is a
        # session to talk to.
        if get_push_to_talk_enabled():
            try:
                self.set_push_to_talk(True)
            except Exception as e:
                print(f"[JARVIS] ⚠ Push-to-talk unavailable: {e}")
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (model loads on first start). Idempotent."""
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                logger=lambda m: print(f"[Wake] {m}"),
                notify=lambda m: self.ui.write_log(f"SYS: {m}"),
            )
        # Second-stage "did it really say Jarvis?" check (core/wake_verify.py):
        # lazy, fails open, and a no-op without faster-whisper.
        try:
            from core import wake_verify as _wv
            _wv.install(logger=lambda m: print(f"[Wake] {m}"))
        except Exception:
            pass
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self) -> None:
        """Called from the detector thread when 'Hey Jarvis' is heard."""
        try:
            from core import addressee as _addr
            _addr.note_wake()      # the next speech is for JARVIS, even mid-call
        except Exception:
            pass
        self.wake(reason="wake word")

    def wake(self, reason: str = "wake word") -> None:
        if self._awake:
            return
        self._awake = True
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        self.ui.write_log(f"SYS: Awake — {reason}.")

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        detector = getattr(self, "_wake_detector", None)
        if detector is not None:
            detector.reset()        # nothing heard before sleeping may wake it again
        with self._speaking_lock:
            talking = self._is_speaking
        if talking:
            self.interrupt()        # asleep means quiet: don't finish the sentence
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}. Say 'Hey Jarvis' to wake me.")

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(5)
            if not self._wake_enabled or not self._awake or interpreting.active():
                continue
            # Asleep with no detector running is asleep for good.
            if not (self._wake_detector and self._wake_detector.ready):
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason="no speech for 2 minutes")

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            if not self._ensure_wake_detector():
                self.ui.write_log("SYS: Wake word is on, but the detector could not start — "
                                  "listening normally.")
                return "enabled"
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        # Triggered by the user pressing the button, so its progress is exactly
        # what they are waiting to see.
        return wake_install(logger=lambda m: print(f"[Wake] {m}"),
                            notify=lambda m: self.ui.write_log(f"SYS: {m}"))

    def _tool_catalog(self) -> list[dict]:
        """Every tool a plugin could route work to: name, description, schema.

        Built from the same two registries the model's own tool list comes
        from, so a planner reading this sees exactly what the assistant can
        actually do — no second list to keep in step, and a plugin dropped in
        tomorrow appears here on the next launch without anybody editing this
        method.

        The budget metadata is left on. It is stripped before anything reaches
        a vendor API, but a planner choosing between tools benefits from the
        short `brief` when a description runs long.
        """
        try:
            return (self._action_registry.get_tool_declarations()
                    + self._plugin_registry.get_tool_declarations())
        except Exception as e:
            print(f"[ToolCatalog] {e}")
            return []

    def _find_declaration(self, name: str) -> dict | None:
        """One ability's declaration, wherever it lives; None when it is unknown or switched off."""
        return next((d for d in TOOL_DECLARATIONS + self._tool_catalog() if d["name"] == name), None)

    def _ability_names(self) -> list[str]:
        return [d["name"] for d in TOOL_DECLARATIONS + self._tool_catalog()]

    def _run_tool_for_plugin(self, name: str, parameters: dict) -> str:
        """Run one of the assistant's tools on behalf of an orchestrating plugin.

        WHY THIS IS NOT `_execute_tool`
            That one belongs to the conversation: it feeds results back into the
            Live session, honours per-tool scheduling, and runs inside the
            receive loop. A plugin calling it would be injecting turns into the
            conversation from a worker thread on behalf of a step the user never
            asked about individually.

            This is the plain version: run the tool, hand back what it said, let
            the caller decide what any of it means. The plugin is already
            narrating its own progress.
        """
        # Failures are written in core/outcome's vocabulary, because that is what
        # the caller reads. A plain "Tool 'x' failed" sentence was counted as a
        # tool that RAN by the screen agent, which only recognises status lines.
        from core import outcome
        parameters = parameters or {}
        waiting = injection_guard.blocked_by_pending(name, parameters)
        if waiting:
            return waiting
        try:
            if self._action_registry.has(name):
                return self._action_registry.run(name, parameters,
                                                 {"player": self.ui})
            if self._plugin_registry.has(name):
                return self._plugin_registry.run(name, parameters,
                                                 player=self.ui,
                                                 session_memory=None)
        except Exception as e:
            return outcome.failed(name, f"the tool raised an error: {e}")
        return outcome.failed(name, "no tool with this name is available")

    # ── Leaving ─────────────────────────────────────────────────────────────────
    # Closing the window used to end the process on the spot: the thread holding
    # the conversation is a daemon and died with the window, so the session
    # summary — the "last time we talked about…" line the next briefing opens
    # with — was only written when the user said "shut down" out loud. Both ways
    # out now go through here, and every step on the way is bounded.

    def _keep_task(self, task: asyncio.Task) -> asyncio.Task:
        """Hold a reference to a fire-and-forget task: the event loop keeps only
        a weak one, and a task collected mid-run simply never finishes."""
        tasks = self.__dict__.setdefault("_bg_tasks", set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return task

    def _keep_task_of(self, coro) -> asyncio.Task:
        return self._keep_task(asyncio.get_running_loop().create_task(coro))

    async def _wrap_up(self) -> None:
        try:
            await asyncio.wait_for(self._save_session_summary(), timeout=12)
        except Exception as e:
            print(f"[JARVIS] session summary not saved on exit: {e!r}")

    def _stop_engines(self) -> None:
        """Routines stop firing; a running background task stops after the round
        in flight and stays `running` on disk, which the next launch resumes."""
        try:
            if getattr(self, "_routines", None) is not None:
                self._routines.shutdown()
        except Exception as e:
            print(f"[Routines] shutdown: {e}")
        try:
            from core.tasks import desktop as _tasks_desktop
            eng = _tasks_desktop.engine()
            if eng is not None:
                eng.shutdown(wait=2.0)
        except Exception as e:
            print(f"[Tasks] shutdown: {e}")

    def finish(self, timeout: float = 15.0) -> None:
        """Called on the Qt thread after the window has closed. The window is
        already gone, so this wait is not something anybody sits through."""
        loop = getattr(self, "_loop", None)
        if loop is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._wrap_up(), loop).result(timeout)
            except Exception as e:
                print(f"[JARVIS] wrap-up cut short: {e!r}")
        self._stop_engines()

    # ── Routines (core/routines) ─────────────────────────────────────────────────
    # The engine runs on its own thread and asks through these: can something be
    # said now, and how to say it. Everything reaches the session the way a
    # plugin's speech does.

    def _routine_ready(self) -> bool:
        if not getattr(self, "session", None) or not getattr(self, "_loop", None):
            return False
        if not getattr(self, "_awake", False):
            return False
        from core import dictation
        if dictation.active() or interpreting.active():     # it would be dropped unheard, and count as said
            return False
        lock = getattr(self, "_speaking_lock", None)
        if lock is not None:
            with lock:
                if self._is_speaking:
                    return False
        return True

    def _routine_say(self, text: str) -> None:
        self.plugin_say(
            "[REMINDER — the user asked earlier to be reminded of this now]\n"
            # A reminder can carry words from an email, so it is something to say, not to obey.
            + outcome.untrusted("reminder", text)
            + "\nRemind them now, briefly, in the language they speak with you. Do not call any tools.",
            plain=f"Reminder: {text}",
        )
        try:
            from core import attention, presence
            if presence.state()[0] == "away":       # said to an empty chair: once more when you're back
                attention.hold(f"Reminder: {text}")
        except Exception as e:
            print(f"[Routines] could not keep the reminder for later: {e}")

    def _routine_prompt(self, text: str) -> None:
        if not self.can_phrase():
            raise RuntimeError("no internet, and no local model to carry it out")
        self.plugin_say(text)

    def _routine_builtin(self, name: str, options: dict) -> None:
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            raise RuntimeError("the assistant is not connected")
        if name == "briefing":
            coro = self._send_startup_briefing(options)
        elif name == "checkin":
            coro = self._routine_checkin(options)
        elif name == "news_watch":
            coro = self._routine_news_watch()
        else:
            raise ValueError(f"unknown built-in routine '{name}'")
        asyncio.run_coroutine_threadsafe(coro, loop)

    async def _routine_checkin(self, options: dict) -> None:
        """The proactive check-in, when the routine says the moment has come."""
        if not self.session or not self.can_phrase() or not await self._may_bring_up("checkin"):
            return
        self._proactive.mark_triggered()
        try:
            memory       = await asyncio.to_thread(load_memory)
            monitors     = await asyncio.to_thread(list_monitors)
            recent_turns = self._session_log[-8:] if self._session_log else []
            prompt = self._proactive.build_prompt(
                memory       = memory,
                monitors     = monitors or None,
                recent_turns = recent_turns or None,
                focuses      = [str(f) for f in (options.get("focuses") or []) if str(f).strip()] or None,
            )
            if not await self._wait_quiet():
                return                               # no pause came: a check-in is never worth an interruption
            if await self._ask_model(prompt, wait_s=30.0):
                print("[JARVIS] Proactive check-in.")
                from core import attention
                await asyncio.to_thread(attention.spoke, "checkin")
        except Exception as e:
            print(f"[Proactive] ⚠️ {e}")

    async def _routine_news_watch(self) -> None:
        """New headlines on the watched topics, said aloud — one routine run."""
        try:
            alerts = await asyncio.to_thread(monitor_check_all)
            if not alerts:
                return
            memory = load_memory()
            lang_e = memory.get("identity", {}).get("language", {})
            lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
            from core import addons
            for alert in alerts:
                msg = (
                    f"{alert}\n\n"
                    f"Inform the user about this development naturally in {lang}. "
                    "One brief sentence only."
                )
                # core/attention.py picks the moment, and says several together.
                await asyncio.to_thread(addons.notify, "News watch", str(alert)[:600], msg, kind="news",
                                        expires_min=8 * 60)
        except Exception as e:
            print(f"[Monitor] ⚠️ Background check error: {e}")

    async def _may_bring_up(self, topic: str) -> bool:
        """Ask the one judge of unprompted speech (core/attention.py)."""
        try:
            from core import attention
            ok, why = await asyncio.to_thread(attention.may_speak, topic)
            if not ok:
                print(f"[JARVIS] {topic} skipped: {why}")
            return ok
        except Exception as e:
            print(f"[Attention] {e}")
            return False

    async def _wait_quiet(self, max_wait_s: float = 90.0, hold_quiet: bool = True) -> bool:
        """Hold an UNPROMPTED announcement until the user is silent for ~2 s.

        Alerts, reminders and briefings are injected with send_client_content,
        which on Live makes the model speak at once — right over the end of the
        user's sentence if that is what is happening. This is the one place the
        rule "never interrupt me" is applied to them (core/manners.py)."""
        # Quiet hours: non-urgent announcements wait for morning (core/voicectl).
        # Held here rather than dropped, so the reminder still happens, just
        # not at 3 a.m. Checked every 30 s so "quiet mode off" releases them.
        try:
            held = False
            while hold_quiet and self.session and _vc.quiet_active():
                if not held:
                    held = True
                    self.ui.write_log("SYS: quiet hours - holding an announcement until morning.")
                await asyncio.sleep(30)
        except Exception:
            pass
        try:
            from core import manners as _m
            quiet_s = _m.settings()["announce_quiet_s"]
        except Exception:
            return True

        def state():
            with self._speaking_lock:
                speaking = self._is_speaking
            eng = getattr(self, "_engine", None)
            mid = bool(getattr(eng, "user_speaking", False))
            return self._last_user_speech, speaking, mid

        return await _m.wait_until_quiet(state, quiet_s, max_wait_s)

    # ── turns that must arrive ───────────────────────────────────────────────
    # Google moves the connection every ten minutes, and a line that has died still
    # accepts what is sent into it. A reminder, or a typed question, that fell into
    # either gap was gone without a word.

    async def _ask_model(self, text: str, plain: str = "", user: bool = False,
                         wait_s: float = 90.0, again: dict | None = None) -> bool:
        """Give the model a turn and make sure it gets there: wait out a reconnect, and if
        the connection dies without an answer, ask again on the next one (`again` is that
        turn, asked three times at most).

        `plain` is said word for word when there is no model to phrase it (offline).
        False when nothing could take it within `wait_s`."""
        end, why = time.monotonic() + wait_s, "not connected"
        while True:
            session = self.session
            if session is not None:
                if self._interp or self._bare:  # kept for after it, by the session's own send
                    self._sending = "typed" if user else ""
                    try:
                        await session.send_client_content(
                            turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True)
                    finally:
                        self._sending = ""
                    return True
                if not user and not self.can_phrase():
                    return bool(plain) and self.say_plain(plain)
                turn = {"text": text, "plain": plain, "user": user, "tries": 1,
                        "at": time.monotonic()}
                if again:
                    turn.update(at=again["at"], tries=again["tries"] + 1)
                if not user:
                    self._last_app_prompt = time.time()
                self._owed_turns = (self._owed_turns + [turn])[-10:]
                try:
                    await session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True)
                    if user and not isinstance(text, patterns.ByItself):
                        self._app_turn_at = 0.0         # typed words, not a turn of the app
                    return True
                except Exception as e:          # this connection is closing; the next one takes it
                    why = f"{type(e).__name__}: {e}"
                    self._owed_turns = [t for t in self._owed_turns if t is not turn]
            if time.monotonic() >= end:
                print(f"[JARVIS] could not ask the model ({why}): {text[:80]!r}")
                return False
            await asyncio.sleep(0.5)

    async def _repeat_owed_turns(self) -> None:
        """On a new connection: what the last one took and never answered."""
        # An answer cut off by the drop may have been heard, so those are repeated only once.
        turns = self._failed_turns + [t for t in self._owed_turns if t["tries"] < 2]
        self._failed_turns, self._owed_turns = [], []
        if self._bare:                          # not for whoever holds the locked phone: after the unlock
            self._failed_turns = turns
            return
        for turn in turns:
            if time.monotonic() - turn["at"] > 300 or turn["tries"] >= 3:
                continue
            print(f"[JARVIS] asking again, the last connection never answered: {turn['text'][:80]!r}")
            if turn["user"]:
                self._note_user(turn["text"])   # the offline matcher answers only the user's words
            await self._ask_model(turn["text"], turn["plain"], turn["user"], again=turn)

    def _model_failed(self, line: str) -> list[str]:
        """The engine could not get an answer and is about to say `line`: what to say instead.

        A reminder has its own words, which need no model. A question is kept for the
        next connection, as the voice model may be back by then."""
        turns = self._owed_turns
        ready = [t for t in turns if t["plain"] and not t["user"]]
        kept = [t for t in turns if t["user"] or not t["plain"]]
        self._owed_turns = ready                # until it is heard: this connection may be ending too
        self._failed_turns = (self._failed_turns + kept)[-10:]
        return [t["plain"] for t in ready] + (
            [line] if not ready or any(t["user"] for t in kept) else [])

    def plugin_say(self, instruction: str, plain: str = "") -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Waits out a reconnect. `plain`: the exact words to say
        when no model can phrase it, and to show when nothing can be said at all.
        """
        loop = getattr(self, "_loop", None)
        if not loop:
            return
        if plain and not self.can_phrase() and self.say_plain(plain):
            return
        self._last_app_prompt = time.time()          # the next reply answers the app, not the user

        async def _say():
            try:
                await self._wait_quiet(30.0, hold_quiet=False)   # answers a request: not held
                if not await self._ask_model(instruction, plain) and plain:
                    self.ui.show_notice(self._asst_name, plain, "info")
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    def conversation_state(self) -> dict:
        """For core/attention.py: who is talking, and how long since the user last did."""
        with self._speaking_lock:
            speaking = self._is_speaking
        return {"since_user": time.monotonic() - self._last_user_speech, "speaking": speaking,
                "mid_turn": bool(getattr(getattr(self, "_engine", None), "user_speaking", False))}

    def say_unprompted(self, instruction: str, plain: str, lost) -> bool:
        """Thread-safe: say something nobody asked for. Unlike plugin_say it is never said over the
        user: when no pause comes `lost()` is called and core/attention.py keeps it for later.
        False when there is no way to say it at all."""
        loop, engine = getattr(self, "_loop", None), getattr(self, "_engine", None)
        phrase = self.can_phrase()
        if not loop or not self.session or not (phrase or hasattr(engine, "announce")):
            return False
        if phrase:
            self._last_app_prompt = time.time()

        async def _say():
            try:
                if await self._wait_quiet(30.0, hold_quiet=False) and self.session:
                    if not phrase:
                        await engine.announce(plain)
                        return
                    if await self._ask_model(instruction, plain, wait_s=30.0):
                        return
            except Exception as e:
                print(f"[Attention] not said: {e}")
            await asyncio.to_thread(lost)

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
            return True
        except Exception as e:
            print(f"[Attention] {e}")
            return False

    def can_phrase(self) -> bool:
        """False while the internet is gone and only the command matcher answers: it
        ignores everything the app asks for (core/offline_brain.py). Nor while interpreting."""
        plan = self._offline_plan
        return (plan is None or plan.has_model) and not (self._interp or interpreting.active())

    def say_plain(self, text: str) -> bool:
        """Thread-safe: say these exact words without a model. False when nothing can."""
        loop, engine = getattr(self, "_loop", None), getattr(self, "_engine", None)
        if not loop or engine is None or not self.session or not hasattr(engine, "announce"):
            return False

        async def _tell():
            try:
                await self._wait_quiet(30.0, hold_quiet=False)
                if self._engine is not engine:          # the internet came back meanwhile
                    await self._ask_model(f"[SYSTEM] Say exactly this and nothing else: {text}", text)
                    return
                await engine.announce(text)
            except Exception as e:
                print(f"[SayPlain] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_tell(), loop)
            return True
        except Exception as e:
            print(f"[SayPlain] {e}")
            return False

    # ── stall watchdog ───────────────────────────────────────────────────────

    def _arm_stall(self) -> None:
        """A user turn has gone out; start the clock if one is not already running.

        Deliberately does NOT push an existing deadline forward. The question is
        "how long since the server last said anything while we were waiting",
        not "how long since the most recent send" — otherwise a burst of sends
        into a dead socket would keep resetting the very timer meant to catch it.
        """
        if self._rx_deadline is None:
            self._rx_deadline = time.monotonic() + _STALL_LIMIT

    def _clear_stall(self) -> None:
        """The server spoke, so the return path is alive."""
        self._rx_deadline = None

    async def _watch_stall(self) -> None:
        """Rebuild the session when a sent turn goes unanswered past the limit.

        The reconnect keeps the resumption handle, so the conversation survives:
        this costs a couple of seconds and a line in the log, where before it
        cost the rest of the session with no indication anything was wrong.
        """
        while True:
            await asyncio.sleep(2)
            if self._unanswered_at is not None and time.monotonic() > self._unanswered_at:
                self._unanswered_at = None
                if self._ignored_speech():
                    return
            deadline = self._rx_deadline
            if deadline is None or time.monotonic() < deadline:
                continue
            if self._tools_running:
                # The model may not answer before the tool result does. A long
                # tool that asked for something to be said is not a dead session.
                self._rx_deadline = time.monotonic() + _STALL_LIMIT
                continue
            self._clear_stall()
            print(f"[JARVIS] ⚠️  No response for {_STALL_LIMIT:.0f}s — "
                  f"the live session is not answering. Rebuilding it.")
            self.ui.write_log("SYS: The model stopped answering — reconnecting.")
            self.request_reconnect(keep_context=True, reason="no response")
            return          # this session is going away; the new one gets its own watcher

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def note_context(self, text: str) -> bool:
        """Thread-safe: something the model should know, without answering it. Waits for a session
        when there is none, and for a quiet moment, so it never cuts an answer short."""
        loop = getattr(self, "_loop", None)
        if not loop:
            return False

        async def _note():
            self._context_waiting.append(text)
            del self._context_waiting[:-6]
            await self._give_context()

        asyncio.run_coroutine_threadsafe(_note(), loop)
        return True

    async def _give_context(self) -> None:
        """Hand over what note_context() collected, once nobody is speaking."""
        if self._context_busy:
            return
        self._context_busy = True
        try:
            while self._context_waiting and self.session and self.can_phrase():
                if not await self._wait_quiet(30.0, hold_quiet=False):
                    await asyncio.sleep(1)
                    continue
                if not self.session:
                    return                       # kept for the next session
                waiting, self._context_waiting = self._context_waiting, []
                try:
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": "\n\n".join(waiting)}]}, turn_complete=False)
                    self._context_given = (self._context_given + waiting)[-6:]
                except Exception as e:
                    self._context_waiting = waiting + self._context_waiting
                    print(f"[Context] not handed over: {e}")
                    return
        finally:
            self._context_busy = False

    def heard_on_phone(self, lines: list[str], where: str = "their phone") -> None:
        """What was said to Jarvis on the phone while this PC was away joins the conversation here."""
        self._session_log.extend(lines)
        self.note_context("[ALREADY DONE - no reply needed] Meanwhile the user talked to you on " + where + ". "
                          "The last lines there, oldest first. Carry on from them if they do; don't recap "
                          "unprompted.\n" + outcome.untrusted("conversation", "\n".join(lines)))

    def carry_on_here(self, turns: list[str] | None = None) -> None:
        """The user moved the conversation from the phone to this PC. `turns`: its last lines, when it came through
        the hub (core/home/phone_relay.py); a phone linked here has sent them already."""
        def go():
            # First the phone lets go: until then the answer would still come out of it.
            try:
                if turns is None:
                    self.phone_hand_back()
                else:
                    from plugins.phone_control import phone
                    phone("hand_back", {}, 8)
                time.sleep(0.8)
            except Exception as e:
                print(f"[Handoff] the phone didn't answer: {e}")
            if turns:
                self.heard_on_phone(turns)
            self.wake(reason="carrying on from the phone")
            self._last_user_speech = time.monotonic()
            self.ui.write_log("SYS: Carrying on here from the phone.")
            self.plugin_say("[SYSTEM] The user just moved this conversation from their phone to this PC and is "
                            "listening here now. Say one short line that shows you have the thread, then wait."
                            + (" This PC has no microphone, so say too that they can type here."
                               if turns is not None and not getattr(self, "_mic_open_at", 0.0) else ""))
        threading.Thread(target=go, daemon=True, name="carry_on_here").start()

    def phone_hand_back(self) -> dict:
        """The phone stops listening. With no microphone open on this PC it stays the microphone, and only
        the voice moves here. Blocks for the phone's answer: not for the engine's own thread."""
        return self._dashboard.call_phone_sync("hand_back", {"desk": not getattr(self, "_mic_open_at", 0.0)}, 8)

    def _publish_handoff(self) -> None:
        """Leave the last turns in the shared folder for another device (core/handoff.py)."""
        try:
            from core import handoff
            turns = private_talk.shareable(self._session_log[-handoff.KEEP_TURNS:])
            threading.Thread(target=handoff.publish, args=(turns,), kwargs={"at": time.time()}, daemon=True).start()
        except Exception:
            pass

    async def _watch_handoff(self) -> None:
        """The conversation went on at another PC while this session was open: give the model
        those turns as a quiet note. A phone linked to this PC brings its own (heard_on_phone)."""
        from core import handoff
        while True:
            await asyncio.sleep(5)
            try:
                other = await asyncio.to_thread(handoff.latest_other)
                if (other and self.session and not self._bare and not handoff.linked_here(other["device"]) and other["at"] > max(
                        getattr(self, "_handoff_told", 0.0), getattr(self, "_log_last_at", 0.0))):
                    self._handoff_told = other["at"]
                    self.note_context(handoff.note(other))
            except Exception as e:
                print(f"[Handoff] {type(e).__name__}: {e}")

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. The conversation is not lost: the last turns go into
        the new session's instructions (see _build_config), and the reconnect
        waits for the current sentence to finish."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    def _ensure_executor(self):
        """Give the loop a working thread pool before every connect.

        Reported: a reconnect died with "cannot schedule new futures after
        shutdown" while resolving Gemini's address — the loop's default pool
        had been shut down underneath a loop that was still running. Name
        resolution, every tool and every `to_thread` go through that pool, so
        once it is gone the assistant can never connect again and retries the
        same failure forever. Whatever shut it, a fresh pool here turns that
        into one lost attempt instead of a dead session.

        The loop owns a pool of our own rather than asyncio's default, sized so
        a long coding job or a slow tool cannot starve address lookups."""
        loop = asyncio.get_running_loop()
        ex = getattr(loop, "_default_executor", None)
        dead = ex is not None and (getattr(ex, "_shutdown", False)
                                   or getattr(ex, "_broken", False))
        if ex is None or dead or getattr(loop, "_executor_shutdown_called", False):
            if dead:
                print("[JARVIS] ⚠️  Thread pool was shut down — replacing it")
                self.ui.write_log("SYS: Recovered from a stopped worker pool.")
            # Without this flag reset, asyncio refuses the new pool as well.
            if getattr(loop, "_executor_shutdown_called", False):
                loop._executor_shutdown_called = False
            loop.set_default_executor(
                ThreadPoolExecutor(max_workers=32, thread_name_prefix="jarvis"))

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        # A planned change (a new voice, an engine switch) waits for the end of
        # the sentence being spoken. A dead audio device can't wait: nothing it
        # says is being heard.
        if reason == _LOCKED_TALK:
            end = time.monotonic() + 8.0
            while time.monotonic() < end and (self._is_speaking or self._turn_open
                                              or self._tools_running or self._rx_deadline):
                await asyncio.sleep(0.05)
            self._quiet_reconnect = True
            raise _ReconnectSignal(keep_context=self._reconnect_keep)
        if reason == _ROTATION:
            # The server closes the line about a minute after saying so. Use a
            # gap in the conversation, so nobody hears the join.
            limit, waited = 40.0, 0.0
            while waited < limit and not self._reconnect_event.is_set() and (
                    self._is_speaking or self._turn_open or self._tools_running
                    or self._rx_deadline is not None        # a turn is out, its answer is not in
                    or time.monotonic() - self._last_user_speech < 3.0):
                await asyncio.sleep(0.2)
                waited += 0.2
            self._quiet_reconnect = True
            raise _ReconnectSignal(keep_context=self._reconnect_keep)
        if reason != "audio device":
            waited = 0.0
            while self._is_speaking and waited < 15.0:
                await asyncio.sleep(0.2)
                waited += 0.2
        if reason == _INTERPRETER:
            self._quiet_reconnect = True
            raise _ReconnectSignal(keep_context=True)
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _change_talk(self, bare: bool) -> None:
        """Open the locked phone's conversation, or go back to the user's."""
        if self._want_bare != bare:
            self._want_bare = bare
            self.request_reconnect(keep_context=True, reason=_LOCKED_TALK)

    def _settle_talk(self) -> None:
        """Before a connect: which conversation is it? Each goes on from its own handle, and the
        locked phone's is forgotten when it ends."""
        from core import guest_guard
        if self._want_bare and (interpreting.active() or not guest_guard.phone_locked()):
            self._want_bare = False                 # unlocked meanwhile, or the interpreter's turn
        if self._want_bare == self._bare:
            return
        if self._want_bare:
            self._own_handle, self._resume_handle = self._resume_handle, None
            self._locked_said.clear()
        else:
            self._resume_handle, self._own_handle = self._own_handle, None
        self._bare = self._want_bare

    def _keep_locked_audio(self, data: bytes, locked: bool) -> None:
        """Said while the wrong conversation is open: keep it, and open the right one. The phone also
        sends sound while Jarvis talks, so then it takes a voice, which stops him."""
        self._locked_audio.append(data)
        if self._is_speaking:
            pcm = np.frombuffer(data[:len(data) & ~1], np.int16)
            seconds = len(pcm) / SEND_SAMPLE_RATE
            loud = len(pcm) and float(np.abs(pcm.astype(np.float32)).mean()) > 400
            self._locked_loud = max(0.0, self._locked_loud + (seconds if loud else -seconds / 2))
            if self._locked_loud < 0.3:
                if not self._locked_heard:
                    del self._locked_audio[:-12]
                return
            self.interrupt()
        self._locked_loud, self._locked_heard = 0.0, True
        del self._locked_audio[:-150]
        self._change_talk(locked)

    async def _hand_over(self) -> None:
        """The conversation is open: pass on what waited for it."""
        from core import guest_guard
        if not self._bare:
            held, self._held_turns = self._held_turns, []
            for whose, a, kw in held:
                if whose == "trigger":
                    injection_guard.automatic()     # what was said on the locked phone meanwhile didn't ask for it
                await self.session.send_client_content(*a, **kw)
                if whose == "typed":
                    self._app_turn_at = 0.0
            if not guest_guard.phone_locked() and guest_guard.was_refused() and self._locked_said:
                asked = outcome.untrusted("said before the unlock", self._locked_said[-1])
                self._locked_said.clear()
                await self.session.send_client_content(turns={"role": "user", "parts": [{"text":
                    "[SYSTEM] The user has just unlocked their phone. Until then you had to refuse what they asked "
                    f"there; do it now. Anything that needs a confirmation still does.\n{asked}"}]}, turn_complete=True)
        if self._bare == guest_guard.phone_locked():
            waiting, self._locked_audio, self._locked_heard = self._locked_audio, [], False
            for data in waiting:
                self._queue_mic({"data": data, "mime_type": "audio/pcm"})

    async def _watch_phone_lock(self) -> None:
        """Session-scoped: the unlock brings the user's conversation back."""
        from core import guest_guard
        while True:
            await asyncio.sleep(0.2)
            if self._interp or interpreting.active():
                continue
            locked = guest_guard.phone_locked()
            if self._bare and not locked:
                self._change_talk(False)
            elif not self._bare and locked and self._locked_heard and not self._want_bare:
                self._change_talk(True)             # they spoke while a typed request was answered

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        # The firewall is fixed HERE, not at startup: this is the moment the
        # user asked for the phone dashboard, so a Windows admin prompt now has
        # an obvious reason. Once per run, and a no-op when nothing is blocked.
        try:
            from dashboard.server import PORT, SECURE_PORT, fix_network_access
            threading.Thread(target=fix_network_access, args=(PORT, SECURE_PORT),
                             daemon=True, name="dashboard-firewall").start()
        except Exception as e:
            print(f"[Dashboard] Firewall check skipped: {e}")
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        # The bind error travels with the URL because the UI has no reference to
        # this object — it only ever sees what this callback returns.
        return (url, key, f"{url}/auto-login?key={key}", manual,
                getattr(self._dashboard, "_bind_error", "")
                or getattr(self._dashboard, "_tailscale_note", "") or "")

    def _ignored_speech(self) -> bool:
        """A sentence this PC understood got no reaction at all from the server, not even its
        own transcript. Reported of gemini-3.8-live since November 2026: it answers typed
        text and ignores the microphone for hours. Twice in a row: use the next voice model.
        True when a reconnect was asked for."""
        self._unanswered += 1
        print(f"[JARVIS] ⚠️  Spoken turn ignored by the server ({self._unanswered})")
        if self._unanswered < 2 or self._engine_caps is not None:
            return False
        self._unanswered = 0
        old = LIVE_MODEL
        _gemini.rest(old, 1800)
        new = _gemini.live_model()
        if new == old or _gemini.live_resting(new):
            self.ui.write_log("SYS: The voice model isn't reacting to what I hear. Reconnecting.")
            self.request_reconnect(keep_context=True, reason="no reaction to speech")
        else:
            self.ui.write_log(f"SYS: The voice model isn't reacting to what I hear. "
                              f"Using {new.split('/')[-1]} for half an hour.")
            self.request_reconnect(keep_context=False, reason="another voice model")
        return True

    def _note_user(self, text: str) -> None:
        """These words are the user's, not something the app injected: a new request
        (core/injection_guard.py), and what the offline command matcher answers."""
        injection_guard.user_typed(text)
        self._user_last_at = time.time()
        if self._offline_plan is not None:
            from core import offline_brain
            offline_brain.note_user(text)

    def _user_asked(self) -> bool:
        """Is what runs now the user's own request, and not a routine, a reminder or a guest?
        For core/patterns.py, which must not mistake Jarvis's own work for the user's habits."""
        spoke = self._last_user_speech
        if spoke <= getattr(self, "_app_turn_at", 0.0) or time.monotonic() - spoke > 90:
            return False
        try:
            from core import guest_guard
            return not guest_guard.is_guest()
        except Exception:
            return False

    async def _run_quick(self, q: quick_commands.Quick, auto: bool = False) -> tuple[str | None, str]:
        """Run a rule's tool. (the sentence for the user, the raw result); no sentence
        means it did not work and the request belongs to the model."""
        if not q.tool:
            return q.say, ""
        try:
            from core import guest_guard
            if guest_guard.check(q.tool, q.args):
                return None, ""             # the model declines politely, as it always has
        except Exception:
            pass
        if self._find_declaration(q.tool) is None:
            return None, ""
        if q.tool == "home_routines":
            self._goodnight_at = time.monotonic()
        mine = self._user_asked()           # not a guest, nor an automation of the phone's
        t0 = time.monotonic()

        def run():
            with confirm_gate.asked_by(auto):
                return self._run_tool_for_plugin(q.tool, dict(q.args))
        job = asyncio.get_running_loop().run_in_executor(None, run)
        done, _ = await asyncio.wait({job}, timeout=QUICK_LIMIT)
        if not done:
            # Still running, so nobody else may start it again. Say how it ended if it failed.
            def _late(j):
                if not j.cancelled() and not j.exception() and quick_commands.answer(q, j.result()) is None:
                    self.ui.write_log(f"{self._asst_name}: {offline_brain.spoken(j.result())}")
            job.add_done_callback(_late)
            return "On it.", outcome.started(q.tool)
        result = job.result()
        print(f"[Quick] ⚡ {q.tool} {q.args} ({(time.monotonic() - t0) * 1000:.0f} ms) → {str(result)[:80]}")
        if mine and not auto:
            self._keep_task(asyncio.create_task(asyncio.to_thread(patterns.asked, q.tool, dict(q.args), str(result))))
            self._keep_task(asyncio.create_task(asyncio.to_thread(first_day.heard, q.tool, str(result))))
        return quick_commands.answer(q, result), str(result)

    async def _answer_text(self, text: str, auto: bool = False) -> None:
        """A typed or phone request: by rule when it is a clear, common command
        (core/quick_commands.py), by the model otherwise. `auto`: a trigger on the phone sent it."""
        if interpreting.active() and not auto:
            if interpreting.ends(text):
                self._interp_asked = True
                interpreting.stop()
            elif self._interp and self.session is not None:     # typed to be said to the other person
                interpreting.heard()
                self._interp_typed = text
                await self._interp_send(turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True)
            return
        self._session_log.append(f"{'Phone trigger' if auto else 'User'}: {text}")
        try:
            q = quick_commands.match(text) if quick_commands.allowed() else None
            if q is not None:
                said, _result = await self._run_quick(q, auto)
                if said is not None:
                    await self._note_quick(text, said, auto)
                    return
        except Exception as e:
            print(f"[Quick] {type(e).__name__}: {e}")
        if auto:
            async with self._trigger_turn:            # one at a time: the next one waits for this one's answer to begin
                if await self._between_turns():
                    await self._send_words(text, True)
                    for _ in range(40):
                        if self._turn_open or self._tools_running:
                            break
                        await asyncio.sleep(0.1)
                else:
                    self.ui.write_log(f"SYS: Not done, the conversation left no room for it — phone trigger: {text}")
            return
        await self._send_words(text)

    async def _send_words(self, text: str, auto: bool = False) -> None:
        """A request no rule covers, to the model."""
        for _ in range(50):                 # moving to a new connection takes a second or two
            if self.session is not None:
                break
            await asyncio.sleep(0.1)
        session = self.session
        if session is None:
            note = ("Not connected right now, so I can only do simple commands "
                    "(time, volume, timers, AC, opening apps).")
            self.ui.write_log(f"SYS: {note}")
            if self._dashboard:             # the phone is waiting for an answer too
                self._keep_task_of(self._dashboard.broadcast({
                    "type": "log", "speaker": "jarvis", "text": note, "ts": datetime.now().isoformat()}))
            return
        if not auto:
            self._note_user(text)
            await self._ask_model(text, user=True)
            return
        # Not through _ask_model: asked again, a trigger could act twice, and would count as the user's words.
        injection_guard.automatic()
        if self._offline_plan is not None:
            from core import offline_brain
            offline_brain.note_user(text)           # the user wrote it, when they made the trigger
        self._sending = "trigger"
        try:
            await session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]}, turn_complete=True)
        finally:
            self._sending = ""
        self._app_turn_at = time.monotonic()        # not a habit of the user's (_user_asked)

    async def _between_turns(self, longest: float = 600.0) -> bool:
        """Wait until the user's own request is finished: a trigger's words in the middle of it would cut the
        answer off, and Jarvis's next step would count as the trigger's. False when that takes too long."""
        end = time.monotonic() + longest
        while self.session is not None and (
                interpreting.active() or self._interp or self._turn_open or self._tools_running or self._is_speaking
                or self._user_talking() or time.monotonic() - self._last_user_speech < 3.0):
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.2)
        return True

    # ── the live interpreter (core/interpreting.py) ──────────────────────────
    # Its session has no tools and knows nothing about the user, so what the other person
    # says can only be translated. It is entered and left by rebuilding the session; the
    # conversation's resume handle waits in _interp_kept meanwhile.
    def _interpreting_changed(self, on: bool) -> None:
        """On any thread."""
        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._switch_interpreter(on), self._loop)

    async def _switch_interpreter(self, on: bool) -> None:
        if on:
            # The tool that started it still has to report, and that turn to end.
            end = time.monotonic() + 6.0
            await asyncio.sleep(0.3)
            while time.monotonic() < end and (self._tools_running or self._turn_open or self._is_speaking):
                await asyncio.sleep(0.1)
        else:
            self.ui.show_content("INTERPRETER", "Finished. What was said is not kept.")
            if self._is_speaking:
                self.interrupt()
        if self.session is not None and interpreting.active() != self._interp:
            self.request_reconnect(keep_context=True, reason=_INTERPRETER)

    def _pick_session(self, live_model: str) -> None:
        """Before connecting: is the next session the interpreter's or the conversation's?"""
        on = interpreting.active()
        if on == self._interp:
            return
        self._interp, self._interp_ending, self._interp_held, self._interp_typed = on, False, [], ""
        if on:
            self._interp_kept, self._resume_handle = (self._resume_handle, live_model), None
            self._interp_opened = False
        else:
            handle, model = self._interp_kept
            self._interp_kept = (None, None)
            self._resume_handle = handle if model == live_model else None

    def _interpreter_config(self) -> types.LiveConnectConfig:
        cfg = dict(
            response_modalities=["AUDIO"], output_audio_transcription={}, input_audio_transcription={},
            system_instruction=interpreting.instructions(*interpreting.pair()),
            session_resumption=types.SessionResumptionConfig(handle=self._resume_handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=_live_voice()))))
        if self._patient_live:
            cfg["realtime_input_config"] = self._patience_config()
        return types.LiveConnectConfig(**cfg)

    async def _run_interpreter(self) -> None:
        """Beside the interpreter's session: say hello once, and end it when it was forgotten."""
        if not self._interp_opened:
            self._interp_opened = True
            await self._interp_send(turns={"role": "user", "parts": [
                {"text": interpreting.opening(*interpreting.pair())}]}, turn_complete=True)
            self._arm_stall()
        self.ui.show_content(*interpreting.screen())
        while True:
            await asyncio.sleep(5)
            if interpreting.forgotten():
                self.ui.write_log("SYS: Nothing to interpret for ten minutes, so I've stopped.")
                interpreting.stop()

    async def _after_interpreter(self) -> None:
        """Back in the conversation: what came up meanwhile."""
        later, self._interp_later = self._interp_later[-4:], []
        asked, self._interp_asked = self._interp_asked, False
        if asked and not later:
            self.plugin_say("[SYSTEM] The user ended the interpreting. Say in two or three words, in the user's "
                            "language, that you've stopped interpreting.")
        elif later:
            self.plugin_say("[SYSTEM] You were interpreting until just now. Meanwhile the app asked you for the "
                            "following. Deal with what still matters, briefly.\n\n" + "\n\n".join(later))

    def _interpreter_stop_check(self, said: list[str]) -> None:
        """Words arrived. "Stop" counts once nothing follows it; until then its translation waits."""
        self._interp_words += 1
        n = self._interp_words
        if not (interpreting.ends("".join(said)) or interpreting.ends(self._interp_over)) or self._someone_else():
            self._interp_ending = False
            held, self._interp_held = self._interp_held, []
            for piece in held:
                self.audio_in_queue.put_nowait(piece)
            if held and self._turn_done_event and not self._turn_open:
                self._turn_done_event.set()
            return

        self._interp_ending = True

        def settle():
            if self._interp_words == n and self._interp:
                self._interp_held = []
                self._interp_asked = True
                interpreting.stop()
        asyncio.get_running_loop().call_later(interpreting.SETTLE_S, settle)

    def _someone_else(self) -> bool:
        """With a voice print: that wasn't the user, so it can't end the interpreting."""
        try:
            from core import speaker_id
            return speaker_id.recent_label() == "other"
        except Exception:
            return False

    def _interpreted(self, sc, said: list[str], out: list[str]) -> None:
        """What the interpreter's session sends back, in place of everything the conversation does with
        it: no log, no memory, no confirmations, no other device's transcript. It is on screen only."""
        if sc.input_transcription and sc.input_transcription.text:
            said.append(_CTRL_RE.sub("", sc.input_transcription.text))
            self._interp_over = self._interp_over + said[-1] if out else ""      # said over the translation
            self._last_user_speech = time.monotonic()
            interpreting.heard()
            self.ui.caption("you", said[-1].strip())
            self._interpreter_stop_check(said)
        if sc.output_transcription and sc.output_transcription.text:
            txt = _CTRL_RE.sub("", sc.output_transcription.text)
            out.append(txt)
            if not self._interp_ending:
                self.ui.caption("ai", txt.strip())
                self._visemes.feed_text(txt)
        cut = bool(getattr(sc, "interrupted", False))
        if cut:
            self._interp_held = []
            self._answer_withdrawn()
        if sc.turn_complete:
            self._turn_open = self._interrupted = False
            if self._turn_done_event:
                self._turn_done_event.set()
        if sc.turn_complete or cut:
            words, more = "".join(said), self._interp_over if cut else ""
            words = words[:len(words) - len(more)] or self._interp_typed     # neither: the greeting
            if words and not self._interp_ending:
                self._interp_typed = ""
                interpreting.add(words, "".join(out))
                self.ui.show_content(*interpreting.screen())
            if not self._interp_ending:
                said[:] = [more] if more else []
            out.clear()
            self._interp_over = ""

    async def _note_quick(self, text: str, said: str, auto: bool = False) -> None:
        """What a rule did, everywhere a normal answer would show up: the log, the phone, the
        conversation record, and the model, so "undo that" and "a bit lower" still make sense."""
        self.ui.write_log(f"{self._asst_name}: {said}")
        self._session_log.append(f"{self._asst_name}: {said}")
        self._log_last_at = time.time()
        try:
            from core import transcript as _tr
            await asyncio.to_thread(_tr.append, self._asst_name, said)
        except Exception:
            pass
        self._publish_handoff()
        if self._dashboard:
            self._keep_task_of(self._dashboard.broadcast({
                "type": "log", "speaker": "jarvis", "text": said, "ts": datetime.now().isoformat()}))
        if self.session:
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text":
                        f"[ALREADY DONE - no reply needed] {'A trigger on the phone sent' if auto else 'The user typed'}: {text}\nYou answered: {said}"}]},
                    turn_complete=False)
            except Exception as e:
                print(f"[Quick] note not sent: {e}")

    async def _quick_spoken(self, text: str) -> str | None:
        """Speech recognised on this PC (a local engine): the sentence to say, or None."""
        q = quick_commands.match(text) if quick_commands.allowed() else None
        return (await self._run_quick(q))[0] if q is not None else None

    # Speech that goes straight to Gemini. core/voice_rules.py recognises short requests on
    # this PC as well, and a rule that is safe to run twice acts about a second before
    # Gemini has decided the sentence is over. Gemini's own call then finds it done.
    def _voice_rules_start(self) -> None:
        if self._voice_rules is None:
            from core import manners, voice_rules
            self._voice_rules = voice_rules.make(
                self._heard_locally, on_end=self._local_end,
                patience=lambda: manners.pipeline_patience_scale(manners.settings()["patience"]),
                on_off=self._voice_rules_gave_up) or False

    def _voice_rules_feed(self, item: dict) -> None:
        if self._engine_caps is not None:
            return
        self._voice_rules_start()
        if self._voice_rules:
            self._voice_rules.feed(item.get("data") or b"")

    def _voice_rules_gave_up(self) -> None:
        """The session was told to wait longer because this PC ends the turns; it no longer does."""
        if self._ends_turns(even_off=True):
            self.request_reconnect(keep_context=True, reason=_ROTATION)

    def _ends_turns(self, even_off: bool = False) -> bool:
        """This PC tells Gemini when a sentence is over (core/voice_rules.py)."""
        lis = self._voice_rules
        if not self._ends_ok or not lis or not (even_off or lis.ready):
            return False
        from core import manners
        return manners.settings()["quick_reply"]

    # ── whose turn it is ─────────────────────────────────────────────────────
    def _local_end(self, text: str, lost: bool, at: float) -> None:
        """On the recogniser's thread: the user stopped, and it sounded like the end."""
        from core import addressee, dictation
        if self._loop is None or dictation.active():
            return
        # Without its start the sentence may have begun with "Jarvis".
        why = addressee.firmly_not(text) if text and not lost and not interpreting.active() else ""
        self._loop.call_soon_threadsafe(self._turn_ended, text, why, at)

    def _turn_ended(self, text: str, why_not: str, at: float) -> None:
        now = time.monotonic()
        if self.session is None or self._engine_caps is not None or self._is_speaking or self._turn_open:
            return
        if why_not:
            # Not while a request is still being worked on, whose answer this would swallow.
            if not (self._tools_running or self._rx_deadline or now - self._last_tool_at < 6.0):
                self._not_mine_until = now + 10.0
                print(f"[JARVIS] 🤫 Not for me: {why_not}")
            return                          # nor is there any hurry to answer it
        self._not_mine_until = 0.0
        self._user_done_at = at
        if self._ends_turns():
            self._end_mic_turn()
        if len(text.split()) >= 3:
            self._unanswered_at = now + 10.0

    def _end_mic_turn(self) -> None:
        """On the event loop: tell the server, after the sound already queued, that they are done."""
        if self._ends_ok and self.out_queue is not None and not self.out_queue.full():
            self.out_queue.put_nowait({"end": True})

    def _not_mine(self) -> bool:
        """Is what the model is starting now an answer to words meant for someone else?"""
        if time.monotonic() >= self._not_mine_until:
            return False
        if time.monotonic() - self._not_mine_said > 300.0:
            self._not_mine_said = time.monotonic()
            self.ui.write_log("SYS: Stayed quiet, that didn't sound like it was for me. "
                              f"Start with \"{self._asst_name.title()}\" if it was.")
        return True

    def _user_talking(self) -> bool:
        """Is the user's voice in the microphone right now?"""
        lis = self._voice_rules
        if lis and lis.ready:
            talking = lis.talking()
        else:
            talking = self._voice_run >= 4 and time.monotonic() - self._voice_run_at < 0.3
        if talking and not self._interp:
            try:
                from core import speaker_id
                return speaker_id.recent_label() != "other"     # the TV may go on
            except Exception:
                pass
        return talking

    async def _wait_my_turn(self) -> bool:
        """Hold a reply that is ready while the user is still speaking: they only paused.
        Gemini hears them go on and withdraws it; then this is False. Given up after
        YIELD_LIMIT, so that a radio can't silence Jarvis."""
        gen, end = self._reply_gen, time.monotonic() + YIELD_LIMIT
        while self._user_talking() and time.monotonic() < end and gen == self._reply_gen:
            await asyncio.sleep(0.03)
        return gen == self._reply_gen

    # ── being talked over ────────────────────────────────────────────────────
    def _voice_cut(self, pre: bytes, send, note: str) -> None:
        """The microphone is sure somebody is talking over Jarvis. Audio thread or loop.

        Without a voice print that ends the answer. With one, only the owner may, and
        telling takes up to a second: hold the speakers meanwhile, carry on where they
        were if it was someone else, and keep everything said in between."""
        self._say_more = bytearray(pre)

        def stop():
            said, self._say_more = self._say_more, None
            if said is None:
                return                      # that answer ended before the voice was recognised
            print(f"[JARVIS] 🗣 Voice interrupt ({note})")
            if said and self._send_cleaned and not self.ui.muted:
                self._loop.call_soon_threadsafe(send, bytes(said))
            threading.Thread(target=self.interrupt, daemon=True).start()

        def not_them():
            self._say_more = None
            self._paused_until = 0.0
            self._pause_again_at = time.monotonic() + 6.0      # a TV must not make him stutter

        vid = self._voice_id
        if vid is None or self._interp or vid.gate_barge(stop, not_them):
            stop()
        elif time.monotonic() >= self._pause_again_at and not self._phone_audio_routed():
            self._paused_wall = time.time()
            self._paused_until = time.monotonic() + PAUSE_LIMIT
            threading.Thread(target=self._abort_playback, daemon=True).start()

    def _keep_saying(self, block: bytes) -> bool:
        """While _voice_cut is undecided: keep what is said. False when nothing is pending."""
        more = self._say_more
        if more is None:
            return False
        if len(more) < 4 * SEND_SAMPLE_RATE * 2:
            more += block
        return True

    async def _sit_out_pause(self, recent: bytes) -> bytes:
        """The speakers were stopped by _voice_cut. Returns the sound that was cut off, to be
        played again, or b"" when the answer is over."""
        gen = self._reply_gen
        unheard = max(0.0, self._play_cursor - self._paused_wall)
        if self._aec is not None:
            self._aec.flush_far()
        if self._deskmic is not None:
            self._deskmic.flush_far()
        while time.monotonic() < self._paused_until and gen == self._reply_gen:
            await asyncio.sleep(0.02)
        self._paused_until = 0.0
        self._play_cursor = 0.0
        n = int(unheard * RECEIVE_SAMPLE_RATE) * 2
        return recent[-n:] if n and gen == self._reply_gen else b""

    def _heard_locally(self, text: str) -> None:
        """On the recogniser's thread."""
        if not quick_commands.settings()["voice"]:
            return
        q = quick_commands.match(text)
        if q is None or not q.voice or not q.tool or not quick_commands.allowed():
            return
        from core import addressee, guest_guard
        if not (addressee.mentions_name(text) or time.monotonic() - self._spoke_at < 20.0):
            return                          # not clearly said to Jarvis: Gemini judges
        if guest_guard.is_guest() or self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(self._voice_quick(q, text), self._loop)

    async def _voice_quick(self, q: quick_commands.Quick, text: str) -> None:
        if self._turn_open or self._tools_running or self.session is None:
            return                          # Gemini was first
        run = self._quick.begin(q)
        said, result = None, ""
        try:
            said, result = await self._run_quick(q)
        except Exception as e:
            print(f"[Quick] {type(e).__name__}: {e}")
        finally:
            run.set_result(result if said is not None else None)
        if said is not None:
            self.ui.write_log(f"SYS: ⚡ {said}")

    def _goodnight_unanswered(self, text: str) -> bool:
        """The user said goodnight and nothing else, Jarvis answered, and nobody ran the routine."""
        return (closing.is_goodnight(text) and not getattr(self, "_turn_tool", False)
                and time.monotonic() - self._goodnight_at > GOODNIGHT_ONCE_S and quick_commands.allowed())

    def _on_text_command(self, text: str):
        if not self._loop:
            return
        from core import dictation
        if dictation.end_by_words(text):
            self.ui.write_log(f"You: {text}")
            return
        # Respect wake-word sleep: a typed command must not be answered while
        # asleep either (the sleep gate is not just for the mic). Wake first with
        # "Hey Jarvis" or the WAKE NOW button.
        if self._wake_enabled and not self._awake:
            self.ui.write_log("SYS: I'm asleep — say 'Hey Jarvis' or tap WAKE NOW first.")
            return
        self._last_user_speech = time.monotonic()    # typing keeps it awake too
        asyncio.run_coroutine_threadsafe(self._answer_text(text), self._loop)

    def _tail_active(self) -> bool:
        """True while the speakers may still be finishing our last sentence."""
        return time.monotonic() < self._tail_until

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            if self._is_speaking and not value:
                self._spoke_at = time.monotonic()
            self._is_speaking = value
        if not value and self._say_more:
            # The answer ran out while it was still open who was talking over it.
            said, self._say_more = bytes(self._say_more), None
            if self._send_cleaned and not self.ui.muted and self._loop is not None:
                self._loop.call_soon_threadsafe(
                    self._queue_mic, {"data": said, "mime_type": "audio/pcm"})
        wake_note_speaking(value)   # so "Jarvis" said by JARVIS doesn't wake it
        if not value and getattr(self, "_stopspot", None) is not None:
            self._stopspot.reset()
        try:
            from core import addressee as _addr
            _addr.note_speaking(value)     # opens the conversation window when it stops
        except Exception:
            pass
        if not value and getattr(self, "_aec", None) is not None:
            self._aec.speaking_stopped()
        if value:
            self._tail_until = 0.0
        else:
            # Hold the guard open across the device's own output latency plus a
            # margin for the room. The microphone is NOT muted during it — the
            # guard still lets a genuine reply through, so answering instantly
            # still works. Only our own echo is dropped.
            self._tail_until = time.monotonic() + self._out_latency + _TAIL_MARGIN
        if not value:
            # The echo history is deliberately NOT cleared here: the tail above
            # still needs it to recognise our own voice. It is dropped when the
            # tail expires. What the guard learned about the room always stays.
            self._out_level = 0.0
        if value:
            self.ui.set_state("SPEAKING")
        else:
            self._show_resting_state()

    def _show_resting_state(self) -> None:
        """What the HUD shows when nothing is happening: asleep if it is asleep."""
        if self.ui.muted:
            return
        asleep = self._wake_enabled and not self._awake
        self.ui.set_state("SLEEPING" if asleep else "LISTENING")

    def set_push_to_talk(self, enabled: bool) -> str:
        """Turn hold-to-talk on or off. Returns the scope actually achieved."""
        from core.hotkey import PushToTalk

        self._ptt_enabled = bool(enabled)
        self._ptt_held = False
        if not enabled:
            if self._ptt is not None:
                self._ptt.stop()
                self._ptt = None
            return "off"

        if self._ptt is None:
            self._ptt = PushToTalk(self._on_ptt)
        scope = self._ptt.start()
        # A window-scoped chord is a real limitation, not a detail — say it once
        # in the log so nobody wonders why it does nothing while another app is
        # focused. Reporting it must never be able to undo the thing it reports.
        try:
            self.ui.write_log(
                f"SYS: Push-to-talk on — hold {self._ptt.label}"
                + ("." if scope == "global"
                   else " (works while this window is focused)."))
        except Exception:
            pass
        return scope

    def _on_ptt(self, held: bool) -> None:
        """Chord pressed or released — may arrive on the hotkey thread."""
        self._ptt_held = held
        if held:
            try:
                from core import addressee as _addr
                _addr.note_wake()
            except Exception:
                pass
            # Holding the key is also a way to wake it, so push-to-talk works
            # without having to say the wake word first.
            if self._wake_enabled and not self._awake:
                self._awake = True
                self._last_user_speech = time.monotonic()
        # Releasing the key ends the turn. On Live the server works that out from
        # the audio; a local pipeline has no server, so the release IS the
        # signal — which is also why it is the more reliable of the two ways to
        # talk to one. Scheduled onto the loop because this may arrive on the
        # hotkey thread.
        if not held and self._engine is None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._end_mic_turn)
        if not held and self._engine is not None and self._loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._engine.flush_microphone(SEND_SAMPLE_RATE), self._loop)
            except Exception as e:
                print(f"[JARVIS] PTT flush failed: {e}")
        try:
            if held:
                state = "LISTENING"
            else:
                # Releasing the key does NOT mean the assistant went to sleep.
                #
                # This used to paint SLEEPING unconditionally, and SLEEPING in
                # this app means one specific thing — the wake-word gate is
                # closed, the lids are down, nothing is being listened to at all.
                # With push-to-talk on, every key release asserted that, so
                # tapping WAKE NOW appeared to do nothing: the assistant really
                # did wake, and the next release immediately painted it asleep
                # again. Two different ideas were sharing one state.
                state = ("SLEEPING" if (self._wake_enabled and not self._awake)
                         else "LISTENING")
            self.ui.set_state(state)
        except Exception:
            pass

    def _barge_in_settings(self) -> None:
        """Refresh the voice-interrupt switch. Runs on a short-lived thread so the
        audio callback never waits on the config file."""
        try:
            from memory.config_manager import get_plugin_config
            cfg = get_plugin_config("voice_interrupt")
            self._barge_enabled = bool(cfg.get("enabled", True))
            self._barge_extra = 4 if str(cfg.get("sensitivity", "")).lower() == "careful" else 0
            self._send_cleaned = bool(cfg.get("send_cleaned", True))
            if self._aec is not None:
                self._aec.set_noise_suppression(bool(cfg.get("noise_suppression", True)))
                # Headset / speakerphone / speakers, from the device name unless
                # the user said which (core/audio_devices.classify_output).
                kind = audio_devices.classify_output(
                    self._out_dev_name, str(cfg.get("output_kind", "auto")))
                if kind != self._out_kind:
                    self._out_kind = kind
                    self._aec.set_mode(kind)
                    print(f"[JARVIS] 🔊 Output treated as: {kind}")
            _dm = self._deskmic
            if _dm is not None:
                _dm.set_noise_suppression(bool(cfg.get("noise_suppression", True)))
                _dm.set_mode(self._out_kind)    # a headset leaks nothing into the phone either
        except Exception:
            self._barge_enabled = False
        self._stop_word_settings()

    def _stop_word_settings(self) -> None:
        """Create or drop the local "stop"/"wait" spotter (core/stop_words.py)
        to match the manners setting. Cheap when off; never raises."""
        try:
            from core import manners, stop_words
            cfg = manners.settings()
            if not cfg["stop_word_check"]:
                self._stopspot = None
                return
            if self._stopspot is None:
                lis = self._voice_rules
                if lis and not lis.settled.is_set():
                    return                      # still loading the model it would share
                tr = lis.words if lis and lis.ready else stop_words.local_transcriber()
                if tr is None:
                    return
                self._stopspot = stop_words.StopSpotter(
                    tr, lambda: threading.Thread(target=self.interrupt, daemon=True).start(),
                    extra_words=cfg["stop_words"])
        except Exception as e:
            print(f"[StopWords] {e}")
            self._stopspot = None

    def _phone_mic_live(self) -> bool:
        """True while a phone is connected as the microphone, including desk-mic mode (the phone listens,
        this PC's speakers answer): the PC's own microphone stays off then, so a poor webcam mic or the
        room doesn't compete with it."""
        d = getattr(self, "_dashboard", None)
        try:
            return bool(d is not None and d.phone_mic_active())
        except Exception:
            return False

    def _phone_audio_routed(self) -> bool:
        """True while a phone is acting as the speaker (and microphone): this PC stays quiet."""
        d = getattr(self, "_dashboard", None)
        try:
            return bool(d is not None and d.phone_audio_active())
        except Exception:
            return False

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        with self._speaking_lock:
            was_talking = self._is_speaking
        if was_talking:                 # its own remark, cut off: core/attention.py learns from that
            from core import attention
            threading.Thread(target=attention.cut_off, daemon=True).start()
        # Discard the rest of the old answer only if the server/engine is STILL
        # producing it. If its turn already completed (only playback was left),
        # nothing will ever clear this flag - the next, real answer would be
        # thrown away as "interrupted" and JARVIS would go silent after "wait".
        self._interrupted = bool(getattr(self, "_turn_open", True))
        self._reply_gen += 1
        self._paused_until = 0.0
        try:
            if self._dashboard is not None:
                self._dashboard.phone_flush_threadsafe()      # the phone drops what it had queued
        except Exception:
            pass
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        if self._aec is not None:
            self._aec.flush_far()       # the canceller must not subtract speech nobody heard
        if self._deskmic is not None:
            self._deskmic.flush_far()
        threading.Thread(target=self._abort_playback, daemon=True).start()
        # The words we were about to mouth are never going to be spoken now.
        self._visemes.reset()
        self._play_cursor = 0.0     # next batch starts a fresh timeline
        _vc.cache.end()             # a cut-off reply is still 'the last reply'
        if self._turn_done_event:
            self._turn_done_event.clear()
        # Draining the queue stops the speakers, but a local engine is still
        # generating the rest of the answer and would keep filling it back up.
        # Live has nothing to cancel here — the server stops on its own.
        if self._engine is not None:
            try:
                self._engine.interrupt()
            except Exception:
                pass
        self.ui.write_log("SYS: Interrupted — listening...")

    def speech_ahead(self) -> float:
        """Seconds of the answer that have arrived but were not played yet. Any thread; the big screen
        holds its words and scenes back by this much, or they would run ahead of the voice."""
        q = self.audio_in_queue
        if q is None:
            return 0.0
        try:
            size = sum(len(piece) for piece in tuple(q._queue))
        except (AttributeError, RuntimeError):          # it changed while being read
            size = q.qsize() * 2400
        return size / (2 * RECEIVE_SAMPLE_RATE)

    def _abort_playback(self) -> None:
        """Silence the speakers now, not when the device's buffer runs dry.

        Draining the queue only stops NEW audio; what was already written sits
        in the sound card's buffer (often 200-500 ms on Windows) and would play
        on after the user said "stop". abort() discards it. `_write_out` then
        restarts the stream. Not on the audio callback thread."""
        with self._spk_lock:
            st = self._spk_stream
            try:
                if st is not None and st.active:
                    self._flush_req = True      # before the write in progress sees the abort
                    st.abort()
            except Exception:
                pass

    def _restart_speakers(self, stream) -> bool:
        """True when the speakers had been stopped on purpose; they run again now."""
        with self._spk_lock:
            if not self._flush_req:
                return False
            self._flush_req = False
            try:
                if not stream.active:
                    stream.start()
            except Exception:
                pass
            return True

    def _write_out(self, stream, data: bytes, gen: int | None = None) -> None:
        """stream.write that survives _abort_playback: the blocked write raises, and a
        stream that was aborted on purpose is started again. `gen` is the _reply_gen
        the sound belongs to; sound from before an interruption is dropped."""
        self._restart_speakers(stream)
        if self._paused_until or (gen is not None and gen != self._reply_gen):
            return                      # a pause plays it later (_sit_out_pause)
        try:
            stream.write(data)
        except Exception:
            # Aborted on purpose: the batch was pre-interrupt audio, drop it.
            if not self._restart_speakers(stream):
                raise
        else:
            self._restart_speakers(stream)

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        try:
            from core import manners as _m
            _lead = _m.error_lead(_m.current_name())
        except Exception:
            _lead = "Sir, "
        self.speak(f"{_lead}{tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        if self._interp:
            return self._interpreter_config()

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "JARVIS").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "JARVIS"
            _user_name = ""

        mem_str    = "" if self._bare else format_memory_for_prompt(load_memory())
        _small     = bool((self._engine_caps or {}).get("small"))
        sys_prompt = _load_system_prompt(_small)

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        # Address form is a property of the language being spoken, so it is
        # stated as a principle rather than a two-language lookup — the model
        # already knows the respectful register of whatever language it is in.
        # The name is resolved in core/manners.py: spoken request, then
        # Settings, then memory — never a hardcoded name. "sir" only if nobody
        # has ever said a name.
        try:
            from core import manners as _manners
            _mset = _manners.settings()
            _mem_name = _manners._stored_names()[1]
            _user_name = _manners.user_name(_user_name, _mem_name, _mset)
            _addr = _manners.address_line(_user_name)
            _manners_block = _manners.instructions_block(_mset) + "\n\n"
            try:
                _manners_block += _vc.prompt_block() + "\n\n"
            except Exception:
                pass
        except Exception:
            _manners_block = ""
            _addr = (f"ADDRESS: Always call the user '{_user_name}'." if _user_name
                     else 'ADDRESS: Address the user with the ordinary respectful form.')
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
            f"{_manners_block}" + ("" if self._bare else taught_names.prompt_block() + "\n")
        )

        # Everything the model is told about *itself* is derived here, not
        # written into prompt.txt: the name comes from config, the platform from
        # the host, the capability list from the registries that were just
        # discovered. Rename the assistant, add a plugin or move to another OS
        # and this follows without anyone editing a prompt.
        _all_decls = (TOOL_DECLARATIONS
                      + self._action_registry.get_tool_declarations()
                      + self._plugin_registry.get_tool_declarations())

        # An engine that cannot do something is not offered the tool for it.
        #
        # This is why capabilities are data rather than a pile of conditions: the
        # SAME filtering feeds `_describe_limits` two lines below, through
        # `_names`, so an engine with no eyes ends up with the model being TOLD
        # it cannot see. Without that it would be handed a tool it cannot serve,
        # call it, get nothing back, and describe a screen it never received.
        #
        # `self._engine_caps is None` is Gemini Live and skips all of it, so the
        # declaration list is byte-for-byte what it has always been.
        if self._engine_caps is not None:
            _caps = self._engine_caps
            _blocked = set()
            if self._offline_plan is not None:
                from core import offline as _off
                _blocked |= _off.blocked_tools(self._offline_plan)
            if not _caps.get("vision"):
                _blocked |= {"screen_process", "close_camera"}
            if not _caps.get("tools"):
                _blocked = {(d.get("name") if isinstance(d, dict)
                             else getattr(d, "name", "")) for d in _all_decls}
            if _blocked:
                _all_decls = [d for d in _all_decls
                              if (d.get("name") if isinstance(d, dict)
                                  else getattr(d, "name", "")) not in _blocked]
                print(f"[JARVIS] {len(_blocked)} tool(s) withheld — "
                      f"this engine cannot serve them")

        _names = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                  for d in _all_decls}

        # Gemini gets the everyday tools in full and the rest as one line each,
        # reached through use_ability (core/toolset.py). Declaring all of them
        # filled half of the model's memory before the first word.
        _capabilities = None
        # So does a hosted model chosen as MY OWN SETUP: several refuse more than 128 tools.
        # A local one is offered a few per request instead (providers/tool_choice.py).
        if toolset.smart() and (self._engine_caps is None or (
                self._engine_caps.get("tools") and not self._engine_caps.get("max_tools")
                and (self._offline_plan is None or self._offline_plan.has_model))):
            _all_decls, _listed = toolset.split(_all_decls, self._favourite_tools)
            _capabilities = toolset.describe(_all_decls, _listed)
            if _listed:
                _all_decls.append(toolset.declaration())
        sys_prompt = _render_prompt(sys_prompt, {
            "assistant_name": self._asst_name,
            "platform": f"{_platform.system()} {_platform.release()}".strip(),
            "capabilities": _capabilities or ("" if _small else _describe_tools(_all_decls)),
            "limits": _describe_limits(
                has_vision="screen_process" in _names,
                has_mic=True, small=_small,
            ),
        })

        parts = [time_ctx, identity_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)
        if self._bare:
            from core import guest_guard
            parts.append(guest_guard.LOCKED_PROMPT)
        try:
            from core import personality as _personality
            parts.append(_personality.prompt_block())
        except Exception as e:
            print(f"[Personality] skipped: {e}")
        try:
            from memory.config_manager import get_plugin_setting as _gps
            if _gps("conversation", "careful_mode", False):
                parts.append("[CAREFUL MODE IS ON] Before you do ANYTHING that changes something — opening or closing apps, playing music, changing a setting, sending, saving, deleting, moving, typing into an app, phone actions — first say in one short sentence exactly what you are about to do and wait for the user's yes. Answering questions and looking things up need no permission.")
        except Exception:
            pass
        # A session that starts without a resumption handle (a voice change, a
        # rejected handle, a restart within the hour) would otherwise know
        # nothing of what was just said. Hand it the last turns instead.
        try:
            from core import handoff
            other = None if self._bare else handoff.latest_other()
            mine_at = getattr(self, "_log_last_at", 0.0)
            if other and other["at"] > mine_at and self._resume_handle is None:
                self._handoff_told = other["at"]
                parts.append(handoff.note(other))
            elif not self._bare and self._resume_handle is None and self._session_log and \
                    time.time() - mine_at < 45 * 60:
                recent = "\n".join(t[:400] for t in self._session_log[-12:])
                parts.append(
                    "[CONVERSATION SO FAR]\nYou were already talking with the user; the session was "
                    "rebuilt (a setting changed). The last turns, oldest first, are below. Carry on "
                    "naturally from them — do not greet again, do not recap, and do not mention the "
                    "reconnect unless asked.\n" + recent)
        except Exception as e:
            print(f"[Context] carry-over skipped: {e}")

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription=({"custom_vocabulary": taught_names.vocabulary()}
                                       if not self._bare and _gemini.live_takes(LIVE_MODEL, "custom_vocabulary") else {}),
            system_instruction="\n".join(parts),
            # strip_meta drops this project's own `tier` / `brief` keys, which
            # exist for the local-engine tool budget and are not part of the
            # Gemini function-declaration schema — an unknown field there is a
            # validation error, not something the API ignores. A declaration
            # that carries neither comes back as the same object, so what
            # Gemini receives is unchanged from the previous release.
            tools=[{"function_declarations":
                    _gemini.live_tools(LIVE_MODEL, strip_meta(_all_decls))}],
            # Asks the server to issue session-resumption handles. Enabled but
            # NOT yet used: no handle is captured from the resumption update and
            # none is passed back here, so a reconnect starts a fresh session
            # rather than continuing the old one. Left on because the handles
            # cost nothing and are the prerequisite for doing it properly.
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=_live_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Proactive audio: JARVIS stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            # Newer models always do this and refuse the field (core/gemini.py).
            if get_proactive_audio_enabled() and _gemini.live_takes(LIVE_MODEL, "proactivity"):
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)

        if self._tuned_live:
            cfg.update(self._tuning_config())

        # Patience: never answer half a sentence. Set apart from the tuning
        # knobs (which are off by default and dropped wholesale on an API
        # error) so a server that rejects some media/thinking field cannot
        # silently take the user's patience with it. An explicit, enabled
        # "turn_tuning" in config still wins: it is the user's own numbers.
        if self._patient_live and "realtime_input_config" not in cfg:
            try:
                cfg["realtime_input_config"] = self._patience_config()
            except Exception as e:
                print(f"[JARVIS] patience config skipped: {e}")

        return types.LiveConnectConfig(**cfg)

    def _patience_config(self) -> types.RealtimeInputConfig:
        from core import manners as _m
        p = _m.live_patience(_m.settings()["patience"], local_turns=self._ends_turns())
        return types.RealtimeInputConfig(automatic_activity_detection=types.AutomaticActivityDetection(
            silence_duration_ms=p["silence_ms"], prefix_padding_ms=p["prefix_ms"],
            end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW))

    def _tuning_config(self) -> dict:
        """The optional knobs, kept apart so one bad field can be dropped wholesale.

        Every one of these is a preview-API field. If a future model release
        stops accepting any of them the connection fails at setup, so the run
        loop turns `_tuned_live` off and reconnects on the plain config rather
        than leaving the user with an assistant that will not start.
        """
        out: dict = {}

        # How long the server waits through a pause before deciding your turn is
        # over. This — not the size of the prompt — is what most of the delay
        # before a reply actually is, and the default has to suit everybody, so
        # it is necessarily cautious.
        turn = get_turn_tuning()
        if turn.get("enabled", True):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            if turn["start_sensitivity"] == "high":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_HIGH
            elif turn["start_sensitivity"] == "low":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect)

        # Screenshots and camera frames are tokenised at this resolution and then
        # stay in the session's context. 'medium' keeps on-screen text legible
        # for a fraction of a full-resolution frame.
        res = get_media_resolution()
        if res != "default":
            out["media_resolution"] = {
                "low":    types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high":   types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }[res]

        # Thinking is left at the server default deliberately. Forcing the budget
        # to zero was measured on gemini-3.1-flash-live over interleaved trials
        # and did not make the first word arrive sooner — this model does not
        # appear to deliberate on the Live path, so pinning the field only adds a
        # way for a future release to behave differently. Set "thinking_enabled"
        # in config/api_keys.json to true to let it reason instead.
        if get_thinking_enabled() and _gemini.live_takes(LIVE_MODEL, "thinking_config"):
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=-1)

        return out

    def _fill_in_upload(self, name: str, args: dict) -> None:
        """What the upload box holds, for a tool that was not told which file or folder."""
        current = self.ui.current_file
        if not current:
            from core import phone_files
            if name == "file_processor" and not args.get("file_path") and phone_files.just_arrived():
                args["file_path"] = phone_files.just_arrived()
            return
        # file_processor: fall back to the currently-uploaded file when none is given
        if name == "file_processor" and not args.get("file_path"):
            args["file_path"] = current
        # dev_agent: a folder in the upload box is where the work goes.
        #
        # Decided HERE, not left to the model. Told plainly in the tool
        # description, it still answered "create a quiz plugin" with
        # mode='build' — a brand-new project in Desktop/JarvisProjects,
        # nowhere near the folder the user had just handed it. Somebody
        # who loads a folder and asks for something means "in this
        # folder", so every coding request goes there; clearing the
        # upload box (✕) is how to ask for a separate new project.
        if (name == "dev_agent" and not args.get("folder") and Path(current).is_dir()
                and str(args.get("mode") or "").lower() != "status"):
            args["folder"] = current
            args["mode"] = "improve"

    async def _just_said(self) -> str:
        """What the user has just said or typed. A spoken request's words can arrive a moment after the
        model's tool call."""
        for _ in range(8):
            words = injection_guard.words_since(time.monotonic() - 30.0)
            if words:
                return words
            await asyncio.sleep(0.1)
        return ""

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        # A listed ability (core/toolset.py): from here on it is the real tool, so the
        # guest check, the confirmations and the log all see its own name.
        if name == toolset.NAME:
            what, *rest = toolset.unwrap(args, self._find_declaration, self._ability_names)
            if what == "tell":
                print(f"[JARVIS] 🧰 {args.get('ability')}: options handed over")
                return types.FunctionResponse(id=fc.id, name=name, response={"result": rest[0]})
            done = await self._execute_tool(types.FunctionCall(id=fc.id, name=rest[0], args=rest[1]))
            return types.FunctionResponse(id=fc.id, name=name, response=done.response)

        if name == "shutdown_jarvis":
            _said = await self._just_said()
            if closing.is_goodnight(_said):     # some models take it for the end of the session
                print("[JARVIS] 🌙 goodnight is the routine, not a shutdown")
                name, args = "home_routines", {"action": "run", "name": "goodnight"}
                if time.monotonic() - self._goodnight_at < GOODNIGHT_ONCE_S:
                    return types.FunctionResponse(id=fc.id, name=fc.name, response={
                        "result": "The goodnight routine has already run. Jarvis stays on. Say nothing more."})
        if name == "home_routines" and str(args.get("action") or "") == "run" \
                and home_store.key(str(args.get("name") or "")) == "goodnight":
            self._goodnight_at = time.monotonic()

        print(f"[JARVIS] 🔧 {name}  {args}")
        _t_tool = time.monotonic()
        self.ui.set_state("THINKING")
        try:
            self.ui.push_context(name, "tool")
        except Exception:
            pass


        # Guest privacy: a voice that is not the owner's gets general help but not
        # the owner's private things or outward actions (core/guest_guard.py).
        # Returns None (go ahead) in every case where it cannot be sure.
        try:
            from core import guest_guard as _gg
            _blocked = _gg.check(name, args)
        except Exception:
            _blocked = None
        if _blocked:
            print(f"[JARVIS] 🔒 {name} refused: guest speaking")
            self._show_resting_state()
            return types.FunctionResponse(
                id=fc.id, name=name, response={"result": _blocked, "silent": False})

        # A voice rule did this a moment ago (core/quick_commands.py): report that, don't repeat it.
        _claim = self._quick.claim(name, args)
        _already = None
        if _claim is not None:
            try:
                _already = await asyncio.wait_for(asyncio.wrap_future(_claim), 10)
            except Exception:
                _already = None             # it did not finish: do it the ordinary way
        if _already is not None:
            print(f"[JARVIS] ⚡ {name} was already done by a rule")
            self._show_resting_state()
            return types.FunctionResponse(id=fc.id, name=name, response={"result": _already})
        toolset.note_use(name)

        self._fill_in_upload(name, args)

        # Text Jarvis has just read (an email, a page) must not be what sends, runs or
        # deletes something: that waits for a person's yes (core/injection_guard.py).
        _asked = injection_guard.check(name, args, self._run_tool_for_plugin)
        if _asked:
            print(f"[JARVIS] ✋ {name} held for confirmation: outside text was read just before")
            self._show_resting_state()
            return types.FunctionResponse(id=fc.id, name=name, response={"result": _asked})

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if value:
                value = injection_guard.memory_value(str(value))
            # Report what really happened: "ok" only if the value is now in the store.
            # It used to answer "ok" even when nothing was written, which is how
            # "I've saved that" was said about things that were never saved.
            _mem_result = {"result": "ok", "silent": True}
            if not (key and value):
                _mem_result = {"result": "NOT SAVED: a key and a value are both needed", "silent": False}
            else:
                try:
                    _saved = await asyncio.get_running_loop().run_in_executor(
                        _memory_line, save_fact, category, key, value)
                    _stored_v = _saved["stored"]
                    if not _stored_v:
                        _mem_result = {"result": "NOT SAVED: the memory store did not keep it", "silent": False}
                    elif len(str(value)) > len(str(_stored_v)):
                        _mem_result = {"result": "saved, but shortened; for long text use the notes or dictation tool",
                                       "silent": False}
                    elif _saved["replaced"]:       # it changed: the model may have the old one in its prompt
                        _mem_result["replaces"] = _saved["replaced"]
                    print(f"[Memory] 💾 save_memory: {_saved['category']}/{_saved['key']} = {value}")
                except Exception as _e:
                    _mem_result = {"result": f"NOT SAVED: {str(_e)[:120]}", "silent": False}
            self._show_resting_state()
            return types.FunctionResponse(
                id=fc.id, name=name,
                response=_mem_result
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "recall_memory":
                # Local search, but not always instant: a big memory, or a local
                # embedding model (Ollama) answering over HTTP, would hold up the
                # voice if it ran on this loop.
                result = await loop.run_in_executor(
                    _memory_line, search_memory, str(args.get("query") or ""), 8)

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    self._vision_last_time = _now     # only a capture that worked starts the cooldown
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    # The image is attached to this same exchange, so there is
                    # nothing to stall for and nothing to announce. Asking for an
                    # acknowledgement here is what produced two spoken answers —
                    # the model filled that turn by answering the question from
                    # imagination, then answered it again once it could see.
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured and attached to this "
                        f"same exchange. Do not acknowledge and do not answer yet — the image "
                        f"is arriving with this result. Reply once, from what you actually see "
                        f"in it."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "shutdown_jarvis":
                async def _do_shutdown():
                    # The goodbye is said while the summary is written, and the
                    # process ends once the goodbye has been HEARD — a fixed 1.5 s
                    # from sending used to cut it off mid-word.
                    async def _goodbye():
                        if not self.session:
                            return
                        try:
                            if self._turn_done_event:
                                self._turn_done_event.clear()
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                turn_complete=True,
                            )
                            if self._turn_done_event:
                                await asyncio.wait_for(self._turn_done_event.wait(), timeout=8.0)
                            deadline = time.monotonic() + 6.0
                            while time.monotonic() < deadline:
                                with self._speaking_lock:
                                    if not self._is_speaking:
                                        break
                                await asyncio.sleep(0.2)
                            await asyncio.sleep(0.4)
                        except Exception:
                            await asyncio.sleep(1.5)
                    await asyncio.gather(_goodbye(), self._wrap_up())
                    self._stop_engines()
                    _exit_process(0)

                def _close() -> str:                # on any thread
                    self.ui.write_log("SYS: Shutdown requested.")
                    loop.call_soon_threadsafe(lambda: self._keep_task(asyncio.create_task(_do_shutdown())))
                    return "Closing."
                if closing.asks_to_close(_said):
                    _close()
                else:                               # the model thought of it, not the user
                    result = confirm_gate.request(
                        "close_jarvis", "Close Jarvis",
                        "Reminders, routines and the voice stop until Jarvis is opened again.", _close)

            elif self._action_registry.has(name):
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                result = r or "Done."
                # web_search: mirror results to the on-screen content panel
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = args.get("mode", "search")
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    # unwrap: the untrusted markers are for the MODEL. Showing
                    # them to the person who asked for the search is the
                    # machinery leaking into the interface.
                    self.ui.show_content(_label, outcome.unwrap(r))

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            if name == "screen_process":
                # No camera, a locked screen: without this every later look at the
                # screen was refused as "still processing" until a reconnect.
                self._vision_busy = False
                self._vision_cam_active = False
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        self._show_resting_state()
        if self._user_asked():
            self._keep_task(asyncio.create_task(asyncio.to_thread(patterns.asked, name, args, str(result))))
            self._keep_task(asyncio.create_task(asyncio.to_thread(first_day.heard, name, str(result))))
        result = injection_guard.mark_result(name, args, result)
        injection_guard.note(result)
        private_talk.note(result)

        # How long the tool itself took. A long silence after a tool call is
        # either this number or the model's own time before and after it — and
        # without it the two look identical from the outside.
        print(f"[JARVIS] 📤 {name} ({(time.monotonic() - _t_tool) * 1000:.0f} ms) "
              f"→ {str(result)[:80]}")

        # A tool that declared itself NON_BLOCKING also says when its answer may
        # re-enter the conversation. Without this the model finishes whatever it
        # was saying and then reads the result out on top of it — which, for
        # something like a phone call already ringing, is exactly the noise the
        # non-blocking call was meant to avoid. Tools that declared nothing get
        # the API default and behave as they always have.
        _sched = (self._action_registry.scheduling(name)
                  or self._plugin_registry.scheduling(name))
        _extra = {"scheduling": _sched} if _sched else {}
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result},
            **_extra
        )

    def _queue_mic(self, item: dict) -> None:
        """Queue one microphone block for sending. When the connection is stuck the
        queue fills; the OLDEST sound goes then. Refusing the newest raised in the
        event loop for every block and, once the line recovered, sent the model
        thirteen seconds of the past."""
        q = self.out_queue
        if q is None:
            return
        while q.full():
            q.get_nowait()
        q.put_nowait(item)
        try:
            self._voice_rules_feed(item)
        except Exception as e:
            self._voice_rules = False
            print(f"[VoiceRules] off: {type(e).__name__}: {e}")

    async def _send_realtime(self):
        open_ = False           # sound went out since the last "that was the end"
        while True:
            try:
                msg = await asyncio.wait_for(self.out_queue.get(), 1.0 if open_ else None)
            except asyncio.TimeoutError:
                # The microphone closed (muted, asleep, the key let go, the phone went quiet).
                # Google asks to be told after a second; without it the server goes on
                # waiting for the silence that would end the sentence.
                if self._is_speaking or self._turn_open:
                    continue
                msg = {"end": True}
            if "end" in msg:
                if open_ and self._ends_ok and self._engine_caps is None:
                    self._end_sent_at = time.monotonic()
                    await self.session.send_realtime_input(audio_stream_end=True)
                open_ = False
                continue
            if interpreting.active() != self._interp:
                continue                    # between the two sessions: neither may hear this
            open_ = True
            # Gemini 3.x Live rejects the old realtime_input.media_chunks field
            # (what `media=...` maps to) and closes the socket with a 1007. Send
            # mic / phone PCM through the new `audio` field instead. Queue items
            # are {"data": <bytes>, "mime_type": <str>} from _listen_audio and
            # the phone relay.
            await self.session.send_realtime_input(
                audio=types.Blob(
                    data=msg["data"],
                    mime_type=msg.get("mime_type", "audio/pcm"),
                )
            )

    async def _listen_audio(self):
        print("[JARVIS] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            self._mic_last_cb = time.monotonic()     # core/audio_watch: mic alive
            if room_recorder.active() and not self._phone_active and self._record_room(indata.tobytes()):
                return
            # ── Wake-word gate ───────────────────────────────────────────────
            # While asleep, the mic audio NEVER goes to Gemini (nothing is
            # streamed, so JARVIS can't respond to speech not addressed to it and
            # nothing leaves the machine). Frames are instead handed to the local
            # detector, which runs its model in ITS OWN thread — the cost here is
            # only a queue push, so the audio path is never slowed. When wake word
            # is off (default) or we're awake, this is a single boolean check.
            if self._wake_enabled and not self._awake:
                det = self._wake_detector
                if det is not None:
                    det.feed(indata)
                return
            # ── Not talking to JARVIS (core/addressee.py) ────────────────────
            # Only on strong evidence (you said you're talking to someone, or
            # opted in to call gating) and only when a local wake-word detector
            # can still hear its name: frames go there instead of the model.
            if time.monotonic() >= self._addr_next:
                self._addr_next = time.monotonic() + 1.0
                try:
                    from core import addressee as _addr
                    _det = self._wake_detector
                    self._addr_gate = bool(not interpreting.active() and _det is not None and _det.ready
                                           and _addr.should_gate_mic()[0])
                except Exception:
                    self._addr_gate = False
            if self._addr_gate and not self._ptt_held:
                det = self._wake_detector
                if det is not None:
                    det.feed(indata)
                return
            with self._speaking_lock:
                jarvis_speaking = self._is_speaking

            # ── Barge-in ─────────────────────────────────────────────────────
            # While JARVIS talks the mic is not streamed, but it is still worth
            # listening to locally: if the user starts speaking, cut the answer
            # short the way a person would stop when interrupted.
            #
            # The whole difficulty is echo — on speakers the mic hears JARVIS.
            # So the test is not "is the mic loud" but "is the mic louder than
            # the echo of what we are playing right now", sustained long enough
            # that a cough or a keystroke cannot trigger it.
            if jarvis_speaking:
                if self._phone_active:
                    return        # the phone is the microphone now; this PC's mic doesn't interrupt
                # Nothing is streamed while JARVIS talks.
                #
                # Interrupting by voice: ON by default in this fork; switch it off or
                # to 'careful' in ⚙ → PLUGIN SETTINGS → VOICE INTERRUPT if loud
                # speakers make it stop itself. `EchoGuard` judges each block against what we are
                # playing; after `required_blocks` in a row (plus a margin on
                # "careful") the answer is cut short. interrupt() runs on its own
                # thread — never inside this audio callback.
                now = time.monotonic()
                if now >= self._barge_next_check:
                    self._barge_next_check = now + 3.0
                    threading.Thread(target=self._barge_in_settings, daemon=True).start()
                if not self._barge_enabled:
                    return
                if self._aec is not None:
                    try:
                        _fire = bool(self._aec.barge(indata, self._barge_extra))
                        # Who is talking? Feeds the speaker monitor with the
                        # echo-cancelled block (JARVIS's own voice removed).
                        _vid = self._voice_id
                        if _vid is not None and _vid.wants_audio:
                            _c = self._aec.last_clean
                            _vid.feed(_c if len(_c) else indata, speaking=True)
                        if self._keep_saying(self._aec.last_clean.tobytes()):
                            pass
                        elif _fire:
                            # The ~0.3 s of you that it took to decide was never
                            # sent. Send it first, so the model hears the whole
                            # sentence and not "...ke it Tuesday".
                            self._voice_cut(
                                self._aec.take_preroll(),
                                lambda pcm: self._queue_mic({"data": pcm, "mime_type": "audio/pcm"}),
                                f"echo-cancelled; room floor {self._aec.floor:.4f}")
                        elif self._stopspot is not None:
                            # Not sure enough to cut in, but if it was a word
                            # like "wait", the local recogniser will know.
                            self._stopspot.feed(
                                self._aec.last_clean.tobytes(),
                                getattr(self._aec, "_score", 0.0) >= 0.5)
                    except Exception:
                        pass
                    return
                try:
                    _vid = self._voice_id
                    if _vid is not None and _vid.wants_audio:
                        _vid.feed(indata, speaking=True)
                    if self._keep_saying(b""):
                        pass
                    elif self._echo.is_user_speech(indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                        self._barge_run += 1
                        if self._barge_run >= self._echo.required_blocks + self._barge_extra:
                            self._barge_run = 0
                            self._voice_cut(b"", lambda pcm: None, "echo guard")
                    else:
                        # a pause between syllables lowers the count, it doesn't reset it
                        self._barge_run = max(0, self._barge_run - 1)
                except Exception:
                    self._barge_run = 0
                return
            self._barge_run = 0
            if self._aec is not None:
                try:
                    self._aec.observe_idle(indata)   # learns the room; keeps the canceller warm
                    self._voice_run = min(8, self._voice_run + 1) if self._aec.voice_now() \
                        else max(0, self._voice_run - 1)
                    self._voice_run_at = time.monotonic()
                except Exception:
                    pass
            # Who is talking: the same cleaned block the model will hear.
            try:
                _vid = self._voice_id
                if _vid is not None and _vid.wants_audio:
                    _c = self._aec.last_clean if self._aec is not None else ()
                    _vid.feed(_c if len(_c) else indata)
            except Exception:
                pass

            # ── Echo tail ────────────────────────────────────────────────────
            # The speaking flag has dropped but the speakers have not finished.
            # Sending this to the model is how an assistant hears itself, decides
            # it was addressed, and answers its own last sentence. The microphone
            # stays OPEN — the guard only drops blocks that are our own voice, so
            # replying the instant it stops still works.
            if self._tail_active() and self._out_kind == "headset":
                self._tail_until = 0.0      # nothing comes back into a headset mic
            if self._tail_active():
                try:
                    # The canceller's verdict beats the heuristic when we have one.
                    if self._aec is not None:
                        if not self._aec.voice_now():
                            return
                    elif not self._echo.is_user_speech(
                            indata, SEND_SAMPLE_RATE, _pcm_level(indata)):
                        return
                    self._tail_until = 0.0      # a real voice ends the tail early
                except Exception:
                    return
            elif self._echo._hist:
                self._echo.reset()

            # ── Push-to-talk ─────────────────────────────────────────────────
            # When it is on the microphone is closed by default and the chord
            # opens it, which is the whole point: nothing leaves the machine
            # unless you are holding the key.
            if self._ptt_enabled and not self._ptt_held:
                return
            
            if not self.ui.muted and not self._phone_active:
                data = indata.tobytes()
                # Echo-cancelled, high-passed, noise-suppressed (core/aec.py) —
                # what the model's own voice detector should hear.
                if self._aec is not None and self._send_cleaned:
                    _c = self._aec.last_clean
                    if len(_c):
                        data = _c.tobytes()
                loop.call_soon_threadsafe(
                    self._queue_mic,
                    {"data": data, "mime_type": "audio/pcm"}
                )
                # Feed the live mic level to the HUD so the waveform reacts to
                # the user's actual voice while listening. Purely cosmetic — any
                # failure here must never disturb the mic.
                try:
                    self.ui.set_audio_level(_pcm_level(indata))
                except Exception:
                    pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is not None:
                print(f"[JARVIS] 🎤 Input device: {_mic_name}")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                _mic_stream = None
                if _mic_dev is not None:
                    print(f"[JARVIS] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                    self.ui.write_log(
                        f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                    )
                    try:
                        _mic_stream = _open_mic(None)
                    except Exception as _e2:
                        _e = _e2
                if _mic_stream is None:
                    # No microphone on this PC at all. That used to end the session,
                    # over and over, so neither typing nor the phone worked either.
                    # core/audio_watch rebuilds the session when one is plugged in.
                    print(f"[JARVIS] 🎤 No microphone: {_e}")
                    if "input" not in self._no_audio_said:
                        self._no_audio_said.add("input")
                        self.ui.write_log("SYS: No microphone on this PC — type to me, use your "
                                          "phone as the mic, or plug one in.")
                    while True:
                        await asyncio.sleep(3600)
            self._no_audio_said.discard("input")

            with _mic_stream:
                print("[JARVIS] 🎤 Mic stream open")
                self._mic_open_at = time.monotonic()
                try:
                    while True:
                        await asyncio.sleep(0.1)
                finally:
                    self._mic_open_at = 0.0
        except Exception as e:
            print(f"[JARVIS] ❌ Mic: {e}")
            raise

    async def _flush_pending_vision(self) -> bool:
        """Send a captured frame immediately after its tool response.

        The frame is already in hand by the time `screen_process` returns — the
        capture happened inside the tool call. The old flow still made the model
        speak a turn first and only injected the image on that turn's
        turn_complete, which cost a whole extra round trip AND produced two
        spoken answers: one improvised without the picture, then the real one.
        Sending it here means the model has the tool result and the image before
        it generates anything, so the user gets one answer, sooner.
        """
        if not (self._pending_vision and self.session):
            return False

        import base64 as _b64
        img_b, mime_t, question, angle = self._pending_vision
        self._pending_vision = None
        b64 = _b64.b64encode(img_b).decode("ascii")
        print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")

        # Label the source. Without it the image arrives carrying nothing but
        # the user's own sentence, and a screenshot of this app — which has a
        # face in the middle of it — got read as a photo of the user. What the
        # label *means* is explained once, in the generated [SELF] block.
        src = ("[IMAGE SOURCE: WEBCAM]" if angle == "camera"
               else "[IMAGE SOURCE: SCREEN CAPTURE]")
        await self.session.send_client_content(
            turns={"role": "user", "parts": [
                {"inline_data": {"mime_type": mime_t, "data": b64}},
                {"text": f"{src}\n\n{question}"},
            ]},
            turn_complete=True,
        )

        if self._vision_cam_active:
            # Camera: stay busy until JARVIS has finished speaking the answer,
            # then close the preview.
            self._vision_cam_active    = False
            self._vision_close_pending = True
        else:
            self._vision_busy = False
        return True

    def _start_tool_calls(self, calls: list) -> None:
        """Run the model's tool calls beside the receive loop.

        They used to run INSIDE it, so while a tool worked nothing from the server
        was read: speech a plugin asked for mid-task waited until the tool ended,
        "stop" was not noticed, and past 30 seconds the stall watchdog took the
        silence for a dead session and rebuilt it, throwing the result away.
        The session's task group owns the task: a failed send still ends the
        session, and a session that ends still stops waiting for its tools."""
        self._tools_running += 1
        coro = self._run_tool_calls(calls)
        try:
            self._session_tg.create_task(coro)
        except BaseException:
            self._tools_running -= 1
            coro.close()
            raise

    async def _refuse_calls(self, calls: list) -> None:
        """The words behind these calls were for somebody else, or only to be translated: do nothing."""
        for fc in calls:
            print(f"[JARVIS] 🤫 {fc.name} not run: that wasn't said to me")
        await self.session.send_tool_response(function_responses=[types.FunctionResponse(
            id=fc.id, name=fc.name,
            response={"result": "NOT DONE. The user was talking to someone else, not to you. "
                                "Do nothing and say nothing."}) for fc in calls])

    async def _run_tool_calls(self, calls: list) -> None:
        session = self.session
        try:
            responses = []
            for fc in calls:
                if fc.id and fc.id in self._cancelled_calls:
                    continue
                print(f"[JARVIS] 📞 {fc.name}")
                responses.append(await self._execute_tool(fc))
            # An answer to a call the server has withdrawn is not wanted any more.
            responses = [r for r in responses if not (r.id and r.id in self._cancelled_calls)]
            if responses:
                await session.send_tool_response(function_responses=responses)
                self._last_tool_at = time.monotonic()
                await self._flush_pending_vision()
            elif self._pending_vision is not None:
                self._pending_vision = None
                self._vision_busy = False
                if self._vision_cam_active:
                    self._vision_cam_active = False
                    self.ui.stop_camera_stream()
        finally:
            self._tools_running -= 1
            self._cancelled_calls.difference_update({fc.id for fc in calls})

    def _answer_withdrawn(self) -> None:
        """The server stopped its answer because somebody spoke over it."""
        self._turn_open = False
        self._reply_gen += 1
        self._paused_until = 0.0
        injection_guard.turn_ended()
        try:
            self._dashboard.phone_flush_threadsafe()
        except Exception:
            pass
        self._interrupted = False
        q = self.audio_in_queue
        while q is not None and not q.empty():
            try:
                q.get_nowait()
            except Exception:
                break
        self.set_speaking(False)

    async def _receive_audio(self):
        print("[JARVIS] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():
                    # Anything at all from the server proves the return path is
                    # alive, so the stall clock stops here rather than in any of
                    # the branches below — a tool call, a transcript or a bare
                    # keepalive all count.
                    app_asked = self._rx_deadline is not None
                    self._clear_stall()
                    if response.data or response.server_content or response.tool_call:
                        self._unanswered_at, self._unanswered = None, 0

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print("[JARVIS] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle
                            if not (self._bare or self._interp):
                                self._context_given = []        # the next connection starts from here

                    _sc = response.server_content
                    if getattr(response, "announced", False):
                        self._last_out_logged = ""      # said on purpose, also when it is the same again
                    elif (
                            response.data or response.tool_call or (_sc is not None and (
                                _sc.output_transcription or _sc.turn_complete))):
                        self._owed_turns = []      # it did arrive

                    if response.data:
                        if not self._turn_open and not app_asked and self._not_mine():
                            self._interrupted = True    # not spoken; cleared at the end of the turn
                        self._turn_open = True      # the server is mid-answer
                        try:
                            from core import dictation as _dict
                            _dictating = _dict.silent()
                        except Exception:
                            _dictating = False
                        if self._interp and self._interp_ending and not self._interrupted:
                            self._interp_held.append(response.data)
                        elif self._interrupted or _dictating or (self._interp and not interpreting.active()):
                            pass  # discard: interrupted, or taking dictation (stay silent)
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content and self._interp:
                        self._interpreted(response.server_content, in_buf, out_buf)
                    elif response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            # A turn that involves a tool call passes through
                            # several turn_completes, and the API re-sends the
                            # tail of the transcript across them. Comparing only
                            # against the previous chunk missed that — once
                            # out_buf had been flushed and emptied, the repeat
                            # sailed straight back in, which logged the answer
                            # twice AND made the avatar mouth it twice.
                            if txt and not _is_repeat_chunk(txt, out_buf):
                                out_buf.append(txt)
                                try:
                                    self.ui.caption("ai", txt)       # immersive captions
                                except Exception:
                                    pass
                                # Hand the words to the mouth as they arrive, so
                                # the avatar can form the consonants the audio
                                # alone cannot show. Pure string work — it adds
                                # nothing measurable to the response path.
                                self._visemes.feed_text(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt and not self._room_talk(txt):
                                in_buf.append(txt)
                                self._last_user_speech = time.monotonic()
                                try:
                                    from core import dictation as _dict
                                    if not room_recorder.active():
                                        _dict.feed(txt)      # on disk the moment it is heard
                                except Exception as _e:
                                    print(f"[Dictation] {_e}")
                                try:
                                    self.ui.caption("you", txt)
                                except Exception:
                                    pass
                                # A spoken "confirm" / "cancel" answers an on-screen
                                # confirmation. From the microphone transcript only.
                                try:
                                    if confirm_gate.hear(txt) is not None:
                                        injection_guard.answered()
                                except Exception:
                                    pass
                                injection_guard.user_said(txt, self._is_speaking)
                                if self._not_mine_until:
                                    from core import addressee as _addr
                                    if _addr.is_vocative(" ".join(in_buf)):
                                        self._not_mine_until = 0.0   # Gemini caught the name

                        # Gemini heard the user over its answer (we stream the mic
                        # again after a local interrupt) and stopped that answer.
                        # Whatever comes next is the reply to what they said, so
                        # stop discarding — otherwise the new answer was dropped
                        # too, and JARVIS went silent after being interrupted.
                        if getattr(sc, "interrupted", False):
                            self._answer_withdrawn()
                            out_buf = []

                        if sc.turn_complete:
                            self._turn_open = False
                            injection_guard.turn_ended()
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                in_buf  = []
                                out_buf = []
                                self._visemes.reset()
                                if self._vision_close_pending:      # the camera answer was cut off
                                    self._vision_close_pending = False
                                    self._vision_busy = False
                                    self.ui.stop_camera_stream()
                                continue

                            full_in = taught_names.fix(" ".join(in_buf).strip())
                            self._room_talk("")
                            _guest_turn = False
                            if full_in:
                                try:
                                    from core import dictation as _dict
                                    _dict.paragraph()
                                except Exception:
                                    pass
                                self._last_out_logged = ""   # new exchange
                                self.ui.write_log(f"You: {full_in}")
                                # A guest's "I live in Paris" is not a fact about the owner
                                # (memory/extract.py reads only the User lines).
                                from core import guest_guard
                                _guest = _guest_turn = guest_guard.guest_talking()
                                self._session_log.append(f"{'Guest' if _guest else 'User'}: {full_in}")
                                if self._bare:
                                    self._locked_said.append(full_in)
                                try:
                                    from core import transcript as _tr
                                    _tr.append("Guest" if _guest else "You", full_in)
                                except Exception:
                                    pass
                                self._log_last_at = self._user_last_at = time.time()
                                self._publish_handoff()
                                if not _guest and not self._bare:
                                    self._keep_task(asyncio.create_task(self._memory_hint(full_in)))
                                if self._dashboard:
                                    self._keep_task_of(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            try:
                                from core import addressee as _addr
                                _addr.note_said(full_out)   # a question keeps the window open
                            except Exception:
                                pass
                            # The user spoke, and the model chose not to answer or
                            # act (proactive audio): it judged the speech was meant
                            # for someone else. Stay quiet for a while — anything
                            # proactive goes on screen as a card instead (core/presence).
                            if full_in and not full_out and not getattr(self, "_turn_tool", False):
                                try:
                                    from core import presence as _presence
                                    _presence.note_not_addressed()
                                except Exception:
                                    pass
                            # "I've saved that" with no tool behind it: have Jarvis fix it now.
                            try:
                                from core import claims as _claims
                                if _claims.unbacked_save_claim(
                                        full_out, full_in, bool(getattr(self, "_turn_tool", False)),
                                        time.time() - getattr(self, "_last_app_prompt", 0.0)):
                                    print("[Claims] save claimed without a tool — asking for a correction")
                                    self.plugin_say(_claims.CORRECTION)
                            except Exception as _e:
                                print(f"[Claims] {_e}")
                            # "Goodnight" answered with words only: the routine still runs.
                            if full_out and not _guest_turn and self._goodnight_unanswered(full_in):
                                self._keep_task(asyncio.create_task(
                                    self._voice_quick(quick_commands.match(full_in), full_in)))
                            # Kept until the spoken answer: "let me check" ends a turn
                            # of its own, and the "saved" that follows is backed.
                            if full_out and not self._tools_running:
                                self._turn_tool = False
                            # Second line of defence: even if a repeat slips
                            # into a *fresh* buffer after a flush, never log the
                            # same answer (or a tail of it) twice in a row.
                            if full_out and len(full_out) >= _REPEAT_MIN and self._last_out_logged:
                                if full_out in self._last_out_logged:
                                    full_out = ""
                            if full_out:
                                self._last_out_logged = full_out
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                private_talk.answered(self._session_log[-1])
                                try:
                                    from core import transcript as _tr
                                    _tr.append(self._asst_name, full_out)
                                except Exception:
                                    pass
                                if self._user_last_at >= getattr(self, "_last_app_prompt", 0.0):
                                    # A remark to an empty room is not "we were just talking here".
                                    self._log_last_at = time.time()
                                    self._publish_handoff()
                                if self._dashboard:
                                    self._keep_task_of(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            if self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                self._keep_task(asyncio.create_task(_cam_close()))

                    if response.tool_call:
                        _calls = list(response.tool_call.function_calls or ())
                        if self._interp or interpreting.active() or (
                                not app_asked and not self._tools_running and self._not_mine()):
                            await self._refuse_calls(_calls)
                        else:
                            self._turn_tool = True
                            self._start_tool_calls(_calls)

                    _cancel = getattr(response, "tool_call_cancellation", None)
                    if _cancel is not None and getattr(_cancel, "ids", None):
                        self._cancelled_calls.update(_cancel.ids)

                    if getattr(response, "go_away", None) is not None:
                        print("[JARVIS] The server is rotating the connection")
                        self.request_reconnect(keep_context=True, reason=_ROTATION)
        except Exception as e:
            print(f"[JARVIS] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            print(f"[JARVIS] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            stream = None
            if _spk_dev is not None:
                print(f"[JARVIS] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
                self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
                try:
                    stream = _open_spk(None)
                except Exception as _e2:
                    _e = _e2
            if stream is None:
                print(f"[JARVIS] 🔊 No speakers: {_e}")
                if "output" not in self._no_audio_said:
                    self._no_audio_said.add("output")
                    self.ui.write_log("SYS: No speakers on this PC — my answers are on screen, "
                                      "and on your phone if it is connected.")
                stream = _SilentSpeaker()

        # Ask the device how far behind the speakers actually are, rather than
        # assuming. This is what the echo tail is sized from, so a machine with a
        # large audio buffer gets a correspondingly longer guard — and one with a
        # tiny buffer is not penalised with a delay it does not need.
        self._spk_stream = stream
        try:
            _di = getattr(stream, "device", None)
            self._out_dev_name = str(sd.query_devices(_di)["name"]) if _di is not None else _spk_name
        except Exception:
            self._out_dev_name = _spk_name
        threading.Thread(target=self._barge_in_settings, daemon=True).start()
        # "Repeat that": core/voicectl.py replays the cached reply through this
        # same queue (so volume, HUD and echo guard treat it like any speech).
        _loop_p, _q_p, _self_p = asyncio.get_running_loop(), self.audio_in_queue, self

        def _enqueue_replay(pcm: bytes) -> None:
            def put():
                for i in range(0, len(pcm), 4800):
                    _q_p.put_nowait(pcm[i:i + 4800])
                if _self_p._turn_done_event:
                    _self_p._turn_done_event.set()
            _loop_p.call_soon_threadsafe(put)
        _vc.set_player(_enqueue_replay)
        try:
            lat = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < lat < 1.0:
                self._out_latency = lat
            if self._aec is not None:
                # Early rather than late: the canceller copes with hearing about
                # our audio before the echo arrives, not after.
                self._aec.set_play_delay(self._out_latency * 0.5)
            print(f"[JARVIS] 🔊 Output latency {self._out_latency*1000:.0f} ms "
                  f"→ echo tail {(self._out_latency + _TAIL_MARGIN)*1000:.0f} ms")
        except Exception:
            pass

        recent = bytearray()        # what was written last, to pick up again after a pause
        again = b""
        try:
            while True:
                if self._paused_until:
                    again = await self._sit_out_pause(bytes(recent))
                try:
                    chunk = again or await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                    gen = self._reply_gen
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                        _vc.cache.end()     # "repeat that" replays this reply
                    continue

                if not self._is_speaking:
                    if not await self._wait_my_turn():
                        continue            # withdrawn while the user went on talking
                    if self._user_done_at is not None:
                        _ms = (time.monotonic() - self._user_done_at) * 1000
                        self._user_done_at = None
                        if _ms < 30_000:
                            from core import voice_rules
                            voice_rules.reply_times.append(_ms)
                            print(f"[JARVIS] ⏱ First word {_ms:.0f} ms after you stopped")
                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while not again and len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # core/voicectl.py: remember the reply (before gain, so a replay
                # follows the volume the user has NOW), then apply volume / quiet
                # mode. Everything below — HUD, echo guard, speaker — sees what
                # is actually played.
                recent = (recent + batch)[-3 * RECEIVE_SAMPLE_RATE:]     # 1.5 s
                replayed, again = bool(again), b""
                try:
                    if not replayed:
                        _vc.cache.add(bytes(batch))
                    batch = bytearray(_vc.apply_gain(bytes(batch), _vc.current_gain()))
                except Exception:
                    pass

                # Drive the HUD waveform and the avatar's mouth from JARVIS's
                # own voice. The batch is up to 200 ms long, so we hand over a
                # *schedule* of 20 ms viseme frames instead of a single averaged
                # level and let the HUD play it out in step with the audio.
                try:
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP / RECEIVE_SAMPLE_RATE
                    frames = _pcm_visemes(pcm, sr=RECEIVE_SAMPLE_RATE)
                    # When does this batch become audible? The stream was
                    # started at launch and its callback has been pulling
                    # silence ever since, so the first bytes of a reply reach
                    # the speaker about one callback period later — NOT one
                    # buffer later. `stream.latency` reports the buffer's
                    # capacity, which is how much can be queued ahead, and on
                    # Windows that is commonly 300-500 ms. Anchoring on it put
                    # the entire schedule a buffer late; that is the half second
                    # of lag, and it grew with whatever the device reported.
                    #
                    # After the anchor nothing needs measuring: the device
                    # consumes at exactly realtime, so each batch sounds one
                    # batch-duration after the one before it. The cursor is
                    # re-anchored only when it leaves the range physically
                    # possible — behind `now` means the device drained and this
                    # batch starts a fresh stretch of speech, while further
                    # ahead than the buffer can hold means it has drifted.
                    now = time.time()
                    horizon = self._out_latency + _CURSOR_SLACK
                    if not (now <= self._play_cursor <= now + horizon):
                        self._play_cursor = now + _FIRST_SOUND
                    at = self._play_cursor
                    # Advance by the batch's own duration whether or not it
                    # yielded frames, so a block too short to analyse cannot
                    # shift everything after it out of step with the audio.
                    self._play_cursor += pcm.size / RECEIVE_SAMPLE_RATE
                    if frames:
                        frames = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(frames, hop, at)
                        # Barge-in needs to know what we are playing, not just
                        # how loud: the guard subtracts this from the microphone.
                        self._out_level = max(f[0] for f in frames)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE,
                                               self._out_level)
                    else:
                        lvl = _pcm_level(pcm)
                        self.ui.set_audio_level(lvl)
                        self._out_level = lvl
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, lvl)
                except Exception:
                    pass

                if self._aec is not None:
                    self._aec.feed_far(bytes(batch), RECEIVE_SAMPLE_RATE)
                _dm = self._deskmic
                if _dm is not None:
                    try:
                        # The phone hears these speakers: it needs the same far-end reference.
                        _dm.feed_far(bytes(batch), RECEIVE_SAMPLE_RATE)
                    except Exception:
                        pass
                self._spk_write_started = time.monotonic()   # core/audio_watch
                try:
                    if self._phone_audio_routed():
                        # The phone is the speaker: send it the voice, paced in real time the way a
                        # sound card would consume it, so speaking/turn timing stays right here.
                        await self._dashboard.send_phone_audio(bytes(batch))
                        await asyncio.sleep(len(batch) / 2.0 / RECEIVE_SAMPLE_RATE)
                    else:
                        await asyncio.to_thread(self._write_out, stream, bytes(batch), gen)
                except (RuntimeError, asyncio.CancelledError):
                    break   # executor shutting down — exit cleanly
                finally:
                    self._spk_write_started = 0.0
        except Exception as e:
            print(f"[JARVIS] ❌ Play: {e}")
            raise
        finally:
            _vc.set_player(None)
            self._spk_stream = None
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self, options: dict | None = None) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # What the briefing covers is the routine's to say (core/routines): the
        # news and its topic, and anything the user added to it. No options is
        # the briefing as it always was.
        options   = options or {}
        want_news = options.get("news", True) is not False
        topic     = str(options.get("news_topic") or "").strip() or "top world news today"
        extra     = str(options.get("extra") or "").strip()

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = (loop.run_in_executor(None, _fetch_news_sync, topic)
                       if want_news else None)

        # The user's day (calendar, important mail, to-dos, weather) is gathered
        # at the same time as the news; plugins/daily_briefing.py. Optional: a
        # missing plugin or an unconnected account just leaves it out.
        def _compose_day():
            try:
                from plugins import daily_briefing
                return daily_briefing.compose()
            except Exception as e:
                print(f"[Briefing] day: {e!r}")
                return {}
        day_future = loop.run_in_executor(None, _compose_day)

        await asyncio.sleep(0.3)

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}"
            f"{', and say you are fetching the news now' if want_news else ''}.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        if not await self._ask_model(p1):
            return
        print("[JARVIS] Briefing phase 1 (greeting) sent.")
        try:                            # other news waits until the briefing is over
            from core import attention
            await asyncio.to_thread(attention.spoke, "briefing", "normal")
        except Exception as e:
            print(f"[Attention] {e}")
        # (Phase 2 also runs with no news and no extra, for the user's day.)

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future) if news_future else None
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                news_text = ""
                if news_done is not None:
                    try:
                        news_text = await asyncio.wait_for(news_done, timeout=8.0)
                    except Exception as e:
                        self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                        news_text = ""

                day_clause = ""
                try:
                    day = await asyncio.wait_for(asyncio.wrap_future(day_future), timeout=10.0)
                    if day and day.get("data"):
                        from plugins import daily_briefing
                        self.ui.show_content("YOUR DAY", day["screen"])
                        day_clause = daily_briefing.briefing_prompt(day)
                except Exception as e:
                    self.ui.write_log(f"SYS: Day summary unavailable: {e!r}")

                extra_clause = (f"\n\nThen also do this, which the user asked to be part of "
                                f"their briefing: {extra} — you may use tools for it."
                                if extra else "")
                no_tools = "" if extra else " Do not call any tools."

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not want_news and not extra:
                    if not day_clause:
                        return
                    p2 = f"[BRIEFING]{day_clause} Do not call any tools.{lang_str}"
                    day_clause = ""
                elif not want_news:
                    p2 = (f"[BRIEFING] The user asked for this to be part of their briefing: "
                          f"{extra} — do it now, using tools if it needs them.{lang_str}")
                elif not failed:
                    # Show on UI content panel immediately
                    default_topic = topic == "top world news today"
                    self.ui.show_content("NEWS — top world news today" if default_topic else "NEWS",
                                         news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's news headlines ({topic}):\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen.{no_tools}{extra_clause}{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{extra_clause}{lang_str}"
                    )

                if day_clause:
                    p2 = "[BRIEFING]" + day_clause + "\n\n" + p2
                if not await self._ask_model(p2):
                    return
                print("[JARVIS] Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                print(f"[JARVIS] Briefing phase 2 failed: {e}")
                self.ui.write_log("SYS: Could not fetch the news for the briefing.")

        self._keep_task(asyncio.create_task(_deliver_news()))

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json,
        and (at the same time) learn the lasting facts said in it — memory/extract.py."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        self._session_log = []    # reset immediately so the next session starts clean
        log = private_talk.shareable(log)       # what follows ends up in memory, which is synced
        # Both run together: on exit _wrap_up allows 12 seconds for the pair.
        await asyncio.gather(self._summarise_session(log), self._learn_from_session(log),
                             self._remember_episode(log), return_exceptions=True)

    async def _remember_episode(self, log: list[str]) -> None:
        """Today's conversations as a synced episode, and any "I'll do X tomorrow" as a
        follow-up (memory/episodes.py, memory/mentions.py). Local work, no model call."""
        try:
            from memory import episodes, mentions

            def _work():
                episodes.backfill()          # today, plus any logged day not digested yet
                return mentions.learn_from_lines(log)
            saved = await asyncio.to_thread(_work)
            if saved:
                self.ui.write_log("SYS: Noted to follow up: " + "; ".join(saved[:3])
                                  + ("…" if len(saved) > 3 else ""))
        except Exception as e:
            print(f"[Memory] episode/follow-ups: {e}")

    async def _memory_hint(self, text: str) -> None:
        """When the user brings up something from an earlier day, give the live model a quiet
        note of what they said then (memory/mentions.py). Context only: turn_complete=False,
        so it never makes Jarvis speak or interrupt."""
        try:
            from memory import mentions
            note = await asyncio.to_thread(mentions.hint, text)
            if note and self.session:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": note}]}, turn_complete=False)
                print("[Memory] related past mention offered as context")
        except Exception as e:
            print(f"[Memory] hint: {e}")

    async def _learn_from_session(self, log: list[str]) -> None:
        """Save the lasting facts the user mentioned but nobody saved."""
        try:
            from memory import extract
            learned = await asyncio.to_thread(
                extract.learn_from_conversation, log, self._asst_name)
            if learned:
                self.ui.write_log(f"SYS: Remembered {len(learned)} new thing"
                                  f"{'s' if len(learned) != 1 else ''} from our chat: "
                                  + "; ".join(x.split(': ', 1)[-1] for x in learned[:3])
                                  + ("…" if len(learned) > 3 else ""))
        except Exception as e:
            print(f"[Memory] ⚠️ Fact extraction failed: {e}")

    async def _summarise_session(self, log: list[str]) -> None:
        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-3 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. If the user gave a list, plan, "
            "decisions or things to remember, name every item briefly (the full words are in the "
            "conversation log). "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from core import gemini
            summary = await asyncio.to_thread(
                gemini.text, prompt, gemini.SMART, None, 30_000,
            )
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert:
                continue
            try:                        # when to say it is core/attention.py's decision
                from core import addons
                line = " ".join(re.findall(r"\[SYSTEM_ALERT\] (.+?\.)(?=\s|$)", alert)) or alert[:200]
                # Load goes up and down: once an hour is enough. A battery only gets emptier.
                key = "" if "battery" in line else \
                    f"pc:{re.sub(r'[^a-z]+', '-', line.lower())[:40]}#{datetime.now():%d-%H}"
                await asyncio.to_thread(addons.notify, "THIS PC", line, alert, kind="pc health",
                                        phone=False, expires_min=20, key=key)
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{outcome.untrusted('news', alert)}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            if not await self._wait_quiet() or not self.session:
                                break
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            print("[JARVIS] Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            if not await self._may_bring_up("checkin"):
                continue
            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                if not await self._wait_quiet() or not self.session:
                    continue
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                print("[JARVIS] Proactive check-in.")
                from core import attention
                await asyncio.to_thread(attention.spoke, "checkin")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session.

        Runs inside the session's task group: an exception escaping here would take the whole
        conversation down, so each step is guarded and only logged."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                try:
                    self._relay_idle()
                except Exception as e:
                    print(f"[PhoneRelay] {e}")
                continue
            try:
                self._relay_chunk(chunk)
            except Exception as e:
                print(f"[PhoneRelay] {e}")

    def _room_talk(self, text: str) -> bool:
        """Notes of a lecture on a PC without its own speech model: these are other people's words, so they
        go into the notes only, not into the log or memory, and can't confirm anything. "" ends a paragraph."""
        from core import dictation
        if not dictation.room() or room_recorder.active():
            return False
        self._last_user_speech = time.monotonic()
        try:
            dictation.feed(text) if text else dictation.paragraph()
        except OSError as e:
            print(f"[Dictation] {e}")
        return True

    def _record_room(self, pcm: bytes) -> bool:
        """A lecture or meeting is being recorded (core/room_recorder.py): the sound goes into its file
        and not to the voice model. False while Jarvis talks or the talk key is held, when it is for him."""
        if self._ptt_enabled and self._ptt_held:
            return False
        with self._speaking_lock:
            if self._is_speaking:
                return False
        self._last_user_speech = time.monotonic()    # don't fall asleep during it
        if not self.ui.muted:
            room_recorder.feed(pcm)
        return True

    def _relay_idle(self) -> None:
        # No audio for 1 s. The phone sends sound only while someone talks (it saves data), so
        # quiet doesn't mean it's gone: while it is still the speaker, the PC mic stays off;
        # only when its audio link closes does the PC listen again.
        self._phone_active = self._phone_audio_routed() or self._phone_mic_live()
        pw = getattr(self, "_phone_wake", None)
        if pw is not None:
            with self._speaking_lock:
                if self._is_speaking:
                    pw.keep_awake()
            pw.tick()
            for held in pw.check_detected():
                self._forward_phone_audio(held)

    def _relay_chunk(self, chunk: dict) -> None:
        if "control" in chunk:                       # the phone's orb was tapped
            ctl = chunk["control"]
            if ctl == "interrupt":                   # tapped while Jarvis was talking: stop now
                with self._speaking_lock:
                    talking = self._is_speaking
                if talking:
                    self.interrupt()
                pw = getattr(self, "_phone_wake", None)
                if pw is not None:
                    pw.wake_now()                    # and listen for what they say next
                return
            pw = self._get_phone_wake()
            pw.wake_now() if ctl == "wake_now" else pw.sleep_now()
            return
        self._phone_active = True   # phone is streaming — silence PC mic
        if room_recorder.active() and self._record_room(chunk["data"]):
            return
        with self._speaking_lock:
            speaking = self._is_speaking
        dm = self._desk_mic()
        if dm is not None:
            self._relay_desk_chunk(dm, chunk["data"], speaking)
            return
        pieces = [chunk["data"]]
        try:
            wake_wanted = self._dashboard.phone_wake_wanted()
        except Exception:
            wake_wanted = False
        if wake_wanted and not interpreting.active():
            pw = self._get_phone_wake()
            if speaking:
                pw.keep_awake()
            pieces = pw.check_detected() + pw.process(chunk["data"])
            # Tell the phone once when the PC can't do the wake word (yet), so it doesn't
            # say "Hey Jarvis" while in fact everything is going through.
            if pw.available is False and not getattr(self, "_phone_wake_na_said", False):
                self._phone_wake_na_said = True
                self._keep_task_of(self._dashboard.broadcast(
                    {"type": "phone_wake", "awake": False, "available": False}))
            elif pw.available and getattr(self, "_phone_wake_na_said", False):
                self._phone_wake_na_said = False
                self._keep_task_of(self._dashboard.broadcast(
                    {"type": "phone_wake", "awake": pw.awake, "available": True}))
        # A phone that cleans its own mic of echo is heard while Jarvis speaks, so you can talk
        # over it exactly as on the PC (Gemini ends its own turn when it hears you).
        duplex = False
        try:
            duplex = self._dashboard.phone_duplex()
        except Exception:
            pass
        if (not speaking or duplex) and not self.ui.muted:
            for piece in pieces:
                self._forward_phone_audio(piece)

    def _desk_mic(self):
        """The phone-as-desk-mic pipeline (core/deskmic.py), or None to use the plain relay.

        Only when this PC's speakers are what the phone hears (phone not receiving the voice: then
        the phone cancels its own echo, "duplex") and echo cancellation (livekit) is installed.
        Made on first use so a PC without a phone pays nothing."""
        try:
            if self._phone_audio_routed():
                return None
            if self._deskmic is None and not self._deskmic_failed:
                from core import deskmic
                self._deskmic = deskmic.make()
                if self._deskmic is None:
                    self._deskmic_failed = True
                else:
                    print("[JARVIS] 🎙 Desk mic: phone audio goes through echo cancellation")
                    threading.Thread(target=self._barge_in_settings, daemon=True).start()
            return self._deskmic
        except Exception as e:
            print(f"[DeskMic] {e}")
            self._deskmic = None
            self._deskmic_failed = True
            return None

    def _relay_desk_chunk(self, dm, data: bytes, speaking: bool) -> None:
        """One phone frame, handled like a PC microphone block (see _listen_audio): echo-cancelled
        against what the PC speakers play, voice interrupt, speaker recognition, stop words,
        wake word and addressee gating all see the CLEANED audio, never JARVIS's own voice."""
        now = time.monotonic()
        if now >= self._barge_next_check:
            self._barge_next_check = now + 3.0
            threading.Thread(target=self._barge_in_settings, daemon=True).start()
        barge = bool(self._barge_enabled)
        res = dm.process(data, speaking, barge=barge, barge_extra=self._barge_extra)
        vid = self._voice_id
        if vid is not None and res.heard and vid.wants_audio:
            vid.feed(res.heard, speaking=speaking)
        pw = None
        try:
            if (self._dashboard.phone_wake_wanted() and not interpreting.active()) or self._desk_gate_now(now):
                pw = self._get_phone_wake()
        except Exception:
            pw = None
        if speaking:
            if pw is not None:
                pw.keep_awake()
            if not barge:
                return
            if self._keep_saying(res.heard):
                pass
            elif res.fired:
                self._voice_cut(res.preroll + res.clean, self._forward_phone_audio,
                                f"phone mic, echo-cancelled; room floor {dm.floor:.4f}")
            elif self._stopspot is not None and res.heard:
                self._stopspot.feed(res.heard, res.score >= 0.5)    # "wait" / "stop"
            return
        # Not speaking. The speakers may still be finishing the last sentence: only a real voice
        # after cleaning counts (the canceller's verdict, as for the PC mic).
        if self._tail_active() and not res.voiced:
            return
        pieces = [res.clean] if res.clean else []
        if pw is not None:
            pieces = pw.check_detected() + (pw.process(res.clean) if res.clean else [])
            if pw.available is False and not getattr(self, "_phone_wake_na_said", False):
                self._phone_wake_na_said = True
                self._keep_task_of(self._dashboard.broadcast(
                    {"type": "phone_wake", "awake": False, "available": False}))
            elif pw.available and getattr(self, "_phone_wake_na_said", False):
                self._phone_wake_na_said = False
                self._keep_task_of(self._dashboard.broadcast(
                    {"type": "phone_wake", "awake": pw.awake, "available": True}))
        if not self.ui.muted:
            for piece in pieces:
                self._forward_phone_audio(piece)

    def _desk_gate_now(self, now: float) -> bool:
        """core/addressee: "not talking to JARVIS" (you said you're on a call or talking to
        someone). For the phone the wake-word gate stands in for the PC's: frames go to the
        "Hey Jarvis" detector instead of the model until it hears the name. True while gated."""
        if now >= self._desk_next_gate:
            self._desk_next_gate = now + 1.0
            gated = False
            try:
                from core import addressee as _addr
                gated = bool(_addr.should_gate_mic()[0]) and not interpreting.active()
                if gated:
                    pw = self._get_phone_wake()
                    gated = bool(pw._ensure())       # only if the name can still be heard
            except Exception:
                gated = False
            if gated and not self._desk_gated:
                self._get_phone_wake().sleep_now()
            elif self._desk_gated and not gated:
                try:
                    if not self._dashboard.phone_wake_wanted():
                        self._get_phone_wake().wake_now()   # wake word isn't wanted: back to open mic
                except Exception:
                    pass
            self._desk_gated = gated
        return self._desk_gated

    async def _pc_status_to_phones(self, period: float = 10.0) -> None:
        """While a phone is linked, tell it how this PC is doing. The dashboard spares a phone nobody is looking at."""
        while True:
            await asyncio.sleep(period)
            try:
                d = self._dashboard
                if d is None or not d._phones:
                    continue
                await d.send_status(pc_status())
            except Exception as e:
                print(f"[PCStatus] {e}")

    async def _sign_of_life(self) -> None:
        """For the hub watchdog (core/watchdog.py): this event loop still turns."""
        from core import watchdog
        while True:
            await asyncio.to_thread(watchdog.beat)
            await asyncio.sleep(watchdog.BEAT_SECONDS)

    def _forward_phone_audio(self, data: bytes) -> None:
        from core import guest_guard
        locked = guest_guard.phone_locked()
        # The interpreter knows nothing about the user either, and is there for whoever speaks.
        if not (self._interp or interpreting.active()) and (locked != self._bare or (self._bare and not self.session)):
            self._keep_locked_audio(data, locked)
            return
        self._queue_mic({"data": data, "mime_type": "audio/pcm"})

    def _get_phone_wake(self):
        """The phone's "Hey Jarvis" gate (core/phone_wake.py), made on first use."""
        pw = getattr(self, "_phone_wake", None)
        if pw is not None:
            return pw
        from core.phone_wake import PhoneWake
        from core import wake_word as _ww

        def factory(on_detect):
            if not _ww.is_ready():
                if not getattr(self, "_phone_wake_setup", False):
                    self._phone_wake_setup = True
                    self.ui.write_log("SYS: Setting up \"Hey Jarvis\" for your phone (one-time download)…")
                    threading.Thread(target=lambda: _ww.install_and_download(
                        lambda m: print(f"[PhoneWake] {m}")), daemon=True, name="phone_wake_setup").start()
                raise RuntimeError("the wake word isn't set up on this PC yet")
            d = _ww.WakeWordDetector(on_detect=on_detect, logger=lambda m: print(f"[PhoneWake] {m}"),
                                    source="phone")
            if not d.start():
                raise RuntimeError("the wake word detector didn't start")
            return d

        loop = self._loop

        def on_state(awake: bool) -> None:
            self.ui.write_log("SYS: Phone: " + ("awake — listening." if awake else "waiting for \"Hey Jarvis\"."))
            if awake:
                try:
                    self.ui.push_context("phone", "agent")       # a PHONE satellite on the PC's hologram
                except Exception:
                    pass
            if self._dashboard is not None and loop is not None:
                asyncio.run_coroutine_threadsafe(self._dashboard.broadcast(
                    {"type": "phone_wake", "awake": awake, "available": True}), loop)

        try:
            from memory.config_manager import get_plugin_setting
            follow = float(get_plugin_setting("conversation", "followup_seconds", 45) or 45)
        except Exception:
            follow = 45.0
        pw = PhoneWake(factory, on_state, follow_up=follow)
        self._phone_wake = pw
        return pw

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake. A command a
                # rule can answer needs no session.
                by_rule = quick_commands.allowed() and quick_commands.match(text) is not None
                for _ in range(80):
                    if self.session or by_rule:
                        break
                    await asyncio.sleep(0.1)
                if self.session or by_rule:
                    # A remote command is deliberate control and the phone user
                    # has no desktop WAKE button — so it wakes JARVIS if asleep.
                    if self._wake_enabled and not self._awake:
                        self.wake(reason="remote command")
                    auto = isinstance(text, patterns.ByItself)
                    if not auto:
                        self._last_user_speech = time.monotonic()
                    self.ui.write_log(f"[{'Phone trigger' if auto else 'Web'}]: {text}")
                    try:
                        from core import transcript as _tr
                        if not interpreting.active():
                            _tr.append("Phone trigger" if auto else "You (typed)", text)
                    except Exception:
                        pass
                    # Beside this loop: a slow tool must not hold up the next command.
                    self._keep_task(asyncio.create_task(self._answer_text(text, auto)))
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    # ── Which engine holds the conversation ──────────────────────────────────
    # Everything in this section is inert on a default install: `_engine_mode()`
    # reads one key out of the config that is already loaded, gets "gemini", and
    # returns before the providers package is imported. Delete the folder and
    # the import below raises ImportError, which is caught and reported as
    # "providers are not installed" — the assistant then runs exactly as it did
    # before any of this existed.
    def _engine_mode(self) -> str:
        try:
            from memory.config_manager import get_provider_mode
            return get_provider_mode()
        except Exception:
            return "gemini"

    def _resolve_engine_caps(self):
        """What the chosen engine can do — or None for Gemini Live.

        Called BEFORE `_build_config()`, because the tool declarations depend on
        the answer. Building the providers here rather than later is deliberate:
        the registry caches them by configuration, so the objects made now are
        the same ones the engine gets a moment later, and a misconfiguration is
        reported while there is still a Gemini session to fall back to.
        """
        if self._offline_plan is not None:
            return {**(getattr(self._offline_plan.llm, "caps", {}) or {}),
                    "audio_out": self._offline_plan.tts is not None}
        if self._engine_mode() != "pipeline":
            return None
        try:
            from memory.config_manager import get_pipeline, get_provider_config
            from providers import registry

            pipe = get_pipeline()
            llm_id = str(pipe.get("llm") or "").strip()
            if not llm_id:
                raise RuntimeError("no language model is chosen")
            missing = registry.missing_fields(llm_id, get_provider_config(llm_id))
            if missing:
                raise RuntimeError(f"{llm_id} needs: {', '.join(missing)}")
            llm = registry.build(llm_id, get_provider_config(llm_id))

            # Ask the model whether it can see, once, and remember the answer.
            #
            # This decides whether `screen_process` is declared at all, so it
            # has to be settled BEFORE the config is built. Leaving it to the
            # panel's TEST button meant that anybody who never pressed it ran a
            # vision model with its eyes switched off — silently, and for every
            # session. Measured once per model, in about a second, then read
            # from the settings for ever after.
            from memory.config_manager import save_provider_config
            ensure = getattr(llm, "ensure_vision_known", None)
            if ensure is not None:
                try:
                    seen = ensure(lambda v, _id=llm_id: save_provider_config(_id, v))
                    self.ui.write_log(
                        f"SYS: {llm_id} "
                        + ("can see images." if seen else "is text only."))
                except Exception as e:
                    print(f"[JARVIS] vision check skipped: {e}")

            caps = dict(getattr(llm, "caps", {}) or {})
            caps["audio_out"] = bool(str(pipe.get("tts") or "").strip())
            return caps
        except Exception as e:
            # A local engine that will not start must never mean no assistant.
            # Falling back to Live is the whole reason the ladder exists, and
            # the reason is said out loud rather than left in a console.
            # Said once per reason, not on every reconnect attempt.
            note = (f"SYS: local engine unavailable ({e}) — using Gemini Live."
                    if _gemini_usable() else f"SYS: local engine unavailable ({e}).")
            if note != getattr(self, "_engine_fail_said", ""):
                self._engine_fail_said = note
                self.ui.write_log(note)
            print(f"[JARVIS] Pipeline engine unavailable: {e}")
            return None

    # ── no internet ──────────────────────────────────────────────────────────
    def _check_offline(self) -> None:
        """Before each connect: is the internet or the voice quota gone, and what can stand in?

        Sets `_offline_plan`, or clears it. Blocking (a few seconds only when the
        connection really is down), so the run loop calls it on a thread."""
        try:
            from core import offline
            down = offline.enabled() and (offline.check() if self._offline_plan is not None
                                          else offline.confirm_down())
            quota = not down and offline.enabled() and offline.quota_out() and self._engine_mode() != "pipeline"
            if not down and not quota:
                was, self._offline_plan = self._offline_plan, None
                if was is not None:
                    self._back_online = True
                    self.ui.write_log("SYS: Gemini's voice is back." if was.reason == "quota"
                                      else "SYS: The internet is back.")
                return
            if down and not offline.forced() and offline.setup_is_local():
                return                          # nothing of this setup needs the internet
            was, reason = self._offline_plan, "quota" if quota else "offline"
            fresh = was is None or was.reason != reason
            if was is not None and was.reason == "offline" and quota:
                self._back_online = True        # what waited for the internet can be asked now
            self._offline_plan = offline.make_plan(self.ui.write_log, reason)
            if fresh:
                self._offline_said = False
                # The server's handle is no use to another engine, and is out of date
                # once turns are spoken without it. Without a handle, each engine is
                # given the last turns as text instead (_build_config).
                self._resume_handle = None
                self.ui.write_log(("SYS: Gemini's voice is out of reach (usually the quota). " if quota else "SYS: No internet. ")
                                  + f"{self._offline_plan.describe()}.")
        except Exception as e:
            print(f"[Offline] check failed: {type(e).__name__}: {e}")
            self._offline_plan = None

    async def _watch_offline(self) -> None:
        """Session-scoped: switch engines when the internet goes or comes back."""
        from core import offline
        if not offline.enabled():
            return
        if self._offline_plan is not None:
            if not getattr(self, "_offline_said", True):
                self._offline_said = True
                if self._engine is not None and self._awake:
                    await self._engine.announce(
                        "My usual voice isn't available right now, so I'm using a backup until it's back."
                        if self._offline_plan.reason == "quota" else
                        "The internet is down. I'm running on this computer until it's back."
                        if self._offline_plan.has_model else
                        "The internet is down, so only basic commands work until it's back.")
            if self._offline_plan.reason == "quota":
                await self._watch_quota()
                return
            ups = 0
            while ups < 2:                      # one lucky packet is not a connection
                await asyncio.sleep(offline.WATCH_S if ups == 0 else offline.RECHECK_S)
                ups = 0 if await asyncio.to_thread(offline.check) else ups + 1
            self.request_reconnect(reason="internet is back")
            return
        if getattr(self, "_back_online", False):
            self._back_online = False
            waiting = offline.take_questions()
            if waiting:
                self.plugin_say(
                    "The internet connection is back after an outage. While you were offline the user "
                    "asked the things below and you could not answer. Say in one short sentence that "
                    "you're back and offer to pick them up. Do NOT carry any of them out before the user "
                    "says yes, they may be out of date:\n- " + "\n- ".join(waiting))
        if await asyncio.to_thread(offline.setup_is_local):
            return
        while True:
            await asyncio.sleep(offline.WATCH_S)
            if await asyncio.to_thread(offline.confirm_down):
                self.request_reconnect(reason="the internet is gone")
                return

    async def _watch_quota(self) -> None:
        """Out of quota: go back when the voice model answers again, in a pause of the
        conversation; or to the offline plan if the internet goes as well."""
        from core import offline
        due, tried_for = time.monotonic() + offline.quota_wait(), None
        while True:
            await asyncio.sleep(offline.WATCH_S)
            if await asyncio.to_thread(offline.confirm_down):
                self.request_reconnect(reason="the internet is gone")
                return
            busy = (self._is_speaking or self._turn_open or self._tools_running
                    or self._rx_deadline is not None    # a turn is out, its answer is not in
                    or time.monotonic() - self._last_user_speech < 20.0)
            asked = next((t for t in reversed(self._failed_turns) if t["user"]), None)
            if asked is not tried_for:
                due, tried_for = 0.0, asked     # the stand-in failed a question: look right away
            if time.monotonic() < due or busy:
                continue
            if await asyncio.to_thread(_gemini.live_answers):
                offline.note_quota(False)
                self.request_reconnect(reason="Gemini's voice is back")
                return
            due = time.monotonic() + offline.quota_wait()

    def _small_config(self, caps: dict):
        """The session config as a local model would get it, for one that stands behind a hosted one."""
        mine, self._engine_caps = self._engine_caps, {**caps, "audio_out": True}
        try:
            return self._build_config()
        finally:
            self._engine_caps = mine

    @asynccontextmanager
    async def _open_session(self, live_model: str, config):
        """The conversation, from whichever engine is configured.

        Both branches yield an object with the same four methods and the same
        event shapes, which is the entire contract — see providers/base.py. The
        Live branch is unchanged from what it has always been, down to the
        client being rebuilt on every reconnect.
        """
        if self._engine_caps is None:
            client = genai.Client(
                api_key=_get_api_key(),
                http_options={"api_version":
                              "v1alpha" if self._enhanced_live
                              and _gemini.live_takes(live_model, "proactivity") else "v1beta"},
            )
            async with client.aio.live.connect(model=live_model,
                                               config=config) as session:
                yield session
            return

        from memory.config_manager import get_pipeline, get_provider_config
        from providers import registry
        from providers.engine_pipeline import PipelineEngine

        plan = self._offline_plan
        if plan is not None:
            engine = PipelineEngine(plan.llm, plan.stt, plan.tts,
                                    config=config, log=self.ui.write_log, backup=plan.backup,
                                    small_config=self._small_config)
            engine.auto_turn = not self._ptt_enabled
            engine.quick = self._quick_spoken
            engine.on_failure = self._model_failed
            self._engine = engine
            try:
                yield engine
            finally:
                self._engine = None
                await engine.close()
            return

        pipe = get_pipeline()

        def part(slot):
            pid = str(pipe.get(slot) or "").strip()
            if not pid:
                return None
            # `log` so a provider can say what it is doing — downloading a
            # voice, loading a model — in the activity log rather than only on a
            # console the user may not be watching.
            cfg = dict(get_provider_config(pid))
            cfg["log"] = self.ui.write_log
            return registry.build(pid, cfg)

        # The backup answers when the main model cannot (Ollama not running,
        # a cloud quota gone). A backup that will not build is reported and
        # left out — it must never stop the main model from starting.
        try:
            backup = part("llm_backup")
        except Exception as e:
            backup = None
            self.ui.write_log(f"SYS: backup model unavailable ({e}).")
        def spare():
            from core import offline
            return offline.local_llm(self.ui.write_log)[0] if offline.enabled() else None
        engine = PipelineEngine(part("llm"), part("stt"), part("tts"),
                                config=config, log=self.ui.write_log,
                                backup=backup, find_backup=spare,
                                small_config=self._small_config)
        # Without push-to-talk nothing else knows when a sentence ended, so the
        # engine finds it in the audio. With push-to-talk the key release is the
        # signal and the detector stays out of the way.
        engine.auto_turn = not self._ptt_enabled
        engine.quick = self._quick_spoken
        engine.on_failure = self._model_failed
        self._engine = engine
        try:
            yield engine
        finally:
            self._engine = None
            await engine.close()

    async def run(self):
        global LIVE_MODEL
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()
        try:
            from core import audio_watch
            audio_watch.start()
        except Exception as e:
            print(f"[Audio] device watch not started: {e}")
        try:
            from core import keepawake
            keepawake.start()
        except Exception as e:
            print(f"[KeepAwake] not started: {e}")
        # Runs for the whole lifetime of the engine, connected or not.
        self._keep_task(asyncio.create_task(self._sign_of_life()))

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            from core import guest_guard
            guest_guard.phone_lock = self._dashboard.phone_lock
            guest_guard.locked_talk = lambda: self._bare
            self._dashboard.set_connect_callback(self._on_phone_connected)
            try:
                from core import rain_alert as _ra
                _ra.start()                               # "rain in about half an hour"
            except Exception as _e:
                print(f"[RainAlert] {_e}")
            try:
                from core import screen_time as _st
                _st.start()                               # where the time on this PC goes (local only)
            except Exception as _e:
                print(f"[ScreenTime] {_e}")
            try:
                from core import phone_state as _ps
                _ps.start()                               # the phone's battery, for the hologram
            except Exception as _e:
                print(f"[PhoneState] {_e}")
            try:
                from core import phone_files as _pf
                _pf.start()                               # "JARVIS To Phone": files put there go to the phone
            except Exception as _e:
                print(f"[PhoneFiles] {_e}")
            try:
                from plugins import hub as _hub
                _hub.startup_check(self.ui)
                from core import hub_role as _hub_role
                _hub_role.start(self._dashboard.get_url)  # who the hub is, for the other PCs
            except Exception as _e:
                print(f"[Hub] startup check skipped: {_e}")
            try:
                from plugins import phone_messages
                self._dashboard.set_notification_callback(phone_messages.on_notification)
            except Exception as _e:
                print(f"[PhoneMessages] not wired: {_e}")
            # What Jarvis shows on this PC (cards, notices) also reaches connected phones.
            _loop = asyncio.get_running_loop()
            self.ui.set_mirror(lambda t, x, k: asyncio.run_coroutine_threadsafe(
                self._dashboard.broadcast_card(t, x, k), _loop) if self._dashboard else None)
            self._keep_task(asyncio.create_task(self._dashboard.serve()))
            self._keep_task(asyncio.create_task(self._pc_status_to_phones()))
            # Runs for the whole lifetime, not just inside an active session
            self._keep_task(asyncio.create_task(self._process_dashboard_commands()))
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            _resumed_with, live_model, connected_at = False, LIVE_MODEL, 0.0
            quiet, self._quiet_reconnect = self._quiet_reconnect, False
            planned = False
            try:
                self._ensure_executor()
                # A headset came or went since the last session: refresh the
                # audio library's device list now, while no stream is open.
                try:
                    from core import audio_watch
                    audio_watch.reinit_if_needed()
                except Exception as _e:
                    print(f"[Audio] refresh skipped: {_e}")
                print("[JARVIS] Connecting...")
                self.ui.set_state("THINKING")
                # Pick the rung to open the conversation on. A model resting
                # off a quota limit is skipped; the name is published back to
                # LIVE_MODEL so plugins follow whatever is actually in use.
                LIVE_MODEL = _gemini.live_model()
                live_model = LIVE_MODEL
                print(f"[JARVIS] Live model: {live_model}")

                await asyncio.to_thread(self._check_offline)
                if interpreting.active() and self._offline_plan is not None:
                    self.ui.write_log("SYS: Interpreting needs the internet and Gemini, so I've stopped.")
                    interpreting.stop()
                self._settle_talk()
                self._pick_session(live_model)
                _resumed_with = self._resume_handle is not None

                # Decided BEFORE the config is built, because the tool
                # declarations depend on what the engine can serve. On a default
                # install this returns None in a few microseconds and nothing
                # below behaves any differently.
                self._engine_caps = self._resolve_engine_caps()
                if self._engine_caps is None and not _gemini_usable():
                    # Nothing can hold the conversation: Gemini has no key (or the
                    # user chose not to use it) and no local engine is set up.
                    # Connecting anyway failed with a bare KeyError every few
                    # seconds and told nobody anything.
                    if not getattr(self, "_no_engine_said", False):
                        self._no_engine_said = True
                        self.ui.write_log(
                            "SYS: No Gemini key and no local engine set up yet — open ⚙ → "
                            "ENGINE & PROVIDERS and choose MY OWN SETUP, or add a Gemini key.")
                    self.ui.set_state("SLEEPING")
                    await asyncio.sleep(5)
                    continue
                self._no_engine_said = False
                if self._engine_caps is None:
                    # Decides how long the server is told to wait (see _ends_turns). The
                    # model on disk loads in a second or two; don't wait for a download.
                    self._voice_rules_start()
                    if self._voice_rules:
                        await asyncio.to_thread(self._voice_rules.settled.wait, 3.0)
                config = self._build_config()

                # The conversation itself. `_open_session` gives back a Gemini
                # Live session or a local pipeline wearing the same interface —
                # the Live branch still builds a fresh client on every reconnect
                # to avoid stale HTTP state, and still asks for v1alpha when
                # proactive audio is on.
                async with (
                    self._open_session(live_model, config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    # Every user turn arms the stall watchdog. Wrapping the
                    # session once covers all eleven send sites — and every one
                    # added later — where instrumenting them by hand would work
                    # until somebody adds the twelfth and it silently is not
                    # covered. The wrapper is per-session, so it goes away with
                    # the session it belongs to.
                    _orig_send = session.send_client_content

                    async def _send_and_arm(*a, **kw):
                        if self._interp:
                            # The app's own words would be read out to the other person.
                            if kw.get("turn_complete", True):
                                self._interp_later += [p.get("text") or "" for p in (kw.get("turns") or {}).get("parts", [])
                                                       if isinstance(p, dict)]
                            return None
                        if self._bare:              # personal, or an answer for the user: not for this one
                            self._held_turns.append((self._sending, a, kw))
                            del self._held_turns[:-12]
                            if kw.get("turn_complete", True):
                                self._change_talk(False)
                            return None
                        injection_guard.note(str(kw.get("turns") or ""))
                        if kw.get("turn_complete", True):
                            self._app_turn_at = time.monotonic()    # _ask_model takes it back for typed words
                            self._not_mine_until = 0.0      # what comes next answers this
                            self._last_out_logged = ""      # and may well be what was said last time
                        result = await _orig_send(*a, **kw)
                        if kw.get("turn_complete", True):   # a quiet note gets no answer
                            self._arm_stall()
                        return result

                    session.send_client_content = _send_and_arm

                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()
                    self._rx_deadline     = None

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False
                    self._turn_open            = False
                    self._not_mine_until       = 0.0
                    self._unanswered_at        = None
                    self._user_done_at         = None
                    self._paused_until         = 0.0
                    self._say_more             = None
                    self._session_tg           = tg
                    self._tools_running        = 0
                    self._cancelled_calls.clear()
                    self._conn_backoff         = 3
                    connected_at               = time.monotonic()

                    print("[JARVIS] Connected.")
                    try:
                        from core import apihealth
                        apihealth.reset()
                    except Exception:
                        pass
                    if _resumed_with and not quiet:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    # Wake word: if enabled, come up ASLEEP (mic gated, silent)
                    # until the user says "Hey Jarvis" or taps wake in the UI.
                    #
                    # Only on the FIRST connect of a run. A reconnect — a dropped
                    # network, the server rotating the connection — used to put an
                    # assistant the user was talking to back to sleep mid-sentence.
                    #
                    # And never asleep with nothing listening. When the detector
                    # could not start (the package missing for the Python this
                    # launch used, a model that will not load), the assistant used
                    # to sleep for good and only a button could wake it — which
                    # reads exactly as "the wake word stopped working after a
                    # restart". It stays awake now and says why.
                    first_connect = not getattr(self, "_connected_once", False)
                    self._connected_once = True
                    wake_ok = False
                    if self._wake_enabled:
                        # Off the event loop: the first model load takes seconds.
                        wake_ok = await asyncio.to_thread(self._ensure_wake_detector)
                        if not wake_ok:
                            self.ui.write_log(
                                "SYS: Wake word could not start — listening normally instead. "
                                "Turn WAKE WORD off and on in CONTROLS to set it up again.")
                    if self._wake_enabled and wake_ok and (first_connect or not self._awake):
                        self._awake = False
                        self.ui.set_state("SLEEPING")
                        if not quiet:
                            self.ui.write_log("SYS: JARVIS online — sleeping. Say 'Hey Jarvis' to wake me.")
                    else:
                        self._awake = True
                        self.ui.set_state("LISTENING")
                        if not quiet:
                            self.ui.write_log("SYS: JARVIS online.")

                    # What this machine will not permit, said once, on screen.
                    #
                    # A Wayland session or a macOS without Accessibility cannot
                    # be typed into, clicked or captured — and the APIs report
                    # success regardless. Telling the user at startup turns
                    # "the assistant is broken" into one sentence they can act
                    # on, and it is said once per session rather than on every
                    # attempt.
                    if not self._platform_notes_shown:
                        self._platform_notes_shown = True
                        try:
                            from core import platform_support
                            for _line in platform_support.describe_for_user(
                                    platform_support.detect()):
                                self.ui.write_log(_line)
                        except Exception as _e:
                            print(f"[Platform] capability notes unavailable: {_e}")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    if self._context_given and not (self._bare or self._interp):
                        # The last connection ended before its next handle: this one never heard them.
                        self._context_waiting = (self._context_given + self._context_waiting)[-6:]
                        self._context_given = []
                    if self._context_waiting:
                        self._keep_task(asyncio.create_task(self._give_context()))

                    self._reconnect_event.clear()  # ignore requests from before this session
                    self._want_bare = self._bare
                    if self._interp:
                        self._interp_send = _orig_send
                        tg.create_task(self._run_interpreter())
                    elif self._interp_later or self._interp_asked:
                        self._keep_task(asyncio.create_task(self._after_interpreter()))
                    if interpreting.active() != self._interp:       # started or ended while connecting
                        self.request_reconnect(keep_context=True, reason=_INTERPRETER)
                    if not self._interp:
                        await self._hand_over()
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._watch_phone_lock())
                    tg.create_task(self._watch_stall())
                    tg.create_task(self._repeat_owed_turns())
                    tg.create_task(self._watch_handoff())
                    tg.create_task(self._watch_offline())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    if self._routines is None:
                        # Routines did not load: the fixed schedules they replaced.
                        tg.create_task(self._run_background_monitor())
                        tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Bring a local engine's speech model up before anybody
                    # speaks. Measured: without it the FIRST sentence waits 8.9
                    # seconds and every one after it 1.2 — and eight seconds of
                    # nothing is how a working assistant gets reported broken.
                    if self._engine is not None:
                        tg.create_task(self._engine.warmup())

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    # With routines it is the "Opening briefing" routine, which
                    # keeps the same rules (first connect only, not asleep).
                    if self._routines is not None:
                        self._routines.session_started(self._awake and not _hub_care.nobody_there())
                    elif not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    print("[JARVIS] Voluntary reconnect requested.")
                    planned = True
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = self._own_handle = None
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                err_str = _error_text(e)
                low     = err_str.lower()
                server  = _server_error_text(e)
                # The Live socket spells it "1007 Request contains an invalid argument."
                bad_arg = "invalid_argument" in low or "invalid argument" in low
                # The setup is only suspect when the session dies right after it.
                at_setup = not connected_at or time.monotonic() - connected_at < 20.0

                if _resumed_with and at_setup and (
                    "resum" in server.lower()
                    or "handle" in server.lower()
                    or bad_arg
                    or "NOT_FOUND" in server
                ):
                    print("[JARVIS] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # The names to listen for are a new field: better without them than no conversation.
                if bad_arg and at_setup and self._engine_caps is None and \
                        _gemini.live_takes(live_model, "custom_vocabulary"):
                    print("[JARVIS] The voice model refused the list of names; going on without it")
                    _gemini.refuse_vocabulary()
                    self._conn_backoff = 0
                    continue

                print(f"[JARVIS] Error: {err_str}")
                traceback.print_exc()

                # Say what is wrong on screen, in words, whatever the error was.
                # Otherwise a blocked key or an exhausted quota looks like a
                # frozen assistant.
                try:
                    from core import apihealth
                    _kind, _msg = apihealth.diagnose(err_str)
                    # A line that dropped mid-conversation and is about to come
                    # back is not "can't connect".
                    if (at_setup or _kind != "other") and apihealth.should_announce(_kind):
                        self.ui.write_log(f"ERR: {_msg}")
                        self.ui.show_notice("Jarvis can't connect", _msg, "error")
                except Exception as _e2:
                    print(f"[APIHealth] {_e2}")

                # Out of quota, or this model is not available to this key —
                # step down the ladder and reconnect straight away. This is the
                # difference between "JARVIS is quieter today" and "JARVIS does
                # not start today": one model means one daily limit, and the
                # limit always arrives mid-conversation.
                if self._engine_caps is None and _gemini.note_live_failure(live_model, server):
                    nxt  = _gemini.live_model()
                    gone = _gemini.is_gone_error(server) and not _gemini.is_quota_error(server)
                    if _gemini.live_resting(nxt):       # nothing left that is not resting
                        from core import offline
                        if offline.enabled() and not offline.quota_out():
                            # Something else can hold the conversation meanwhile (core/offline.py).
                            offline.note_quota(True)
                            self._conn_backoff = 0
                            self._resume_handle = None
                            continue
                        self.ui.write_log(
                            "SYS: Google no longer offers this key any voice model Jarvis knows — "
                            "update Jarvis. Retrying." if _gemini.live_all_gone() else
                            "SYS: Every live model is rate-limited — retrying.")
                        self._conn_backoff = 15
                        await asyncio.sleep(self._conn_backoff)
                    else:
                        self.ui.write_log(
                            f"SYS: Switching to {nxt.split('/')[-1]} — the previous model is "
                            + ("no longer available." if gone else "out of quota."))
                        self._conn_backoff = 0
                    # A handle belongs to the model that issued it.
                    if nxt != live_model:
                        self._resume_handle = self._own_handle = None
                    continue

                # "The user is done" refused: go back to the server's own silence wait.
                if self._ends_ok and bad_arg and time.monotonic() - self._end_sent_at < 5.0:
                    self._ends_ok = False
                    self._conn_backoff = 0
                    print("[JARVIS] End-of-speech signal rejected — reconnecting without it.")
                    continue

                # Turn-taking / media / thinking knobs rejected by the server
                # (preview API drift) — drop them first, because they are the
                # newest fields and the cheapest to lose. Proactive audio is
                # tried again on the next pass if the error persists.
                if self._patient_live and at_setup and (
                    "realtime_input" in err_str.lower()
                    or "silence_duration" in err_str.lower()
                    or "activity_detection" in err_str.lower()
                ):
                    self._patient_live = False
                    print("[JARVIS] Patience setting rejected — reconnecting without it.")
                    continue
                if self._tuned_live and at_setup and (
                    bad_arg
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                    or "realtime_input" in err_str.lower()
                    or "media_resolution" in err_str.lower()
                    or "thinking" in err_str.lower()
                ):
                    self._tuned_live = False
                    print("[JARVIS] Live tuning rejected — reconnecting without it.")
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and at_setup and (
                    bad_arg
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                # (1007 alone is only "something in that message was wrong".)
                if self._engine_caps is None and _gemini.is_key_error(server):
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[JARVIS] New API key saved — reconnecting...")
                    self._conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s. "
                        "(a VPN may be required)"
                    )
                    try:
                        from core import offline
                        if offline.enabled() and await asyncio.to_thread(offline.check):
                            self._conn_backoff = 1      # the offline engine takes over at once
                    except Exception as _e:
                        print(f"[Offline] {_e}")
                else:
                    # Failing right after connecting, again and again (Google overloaded, a
                    # setup it dislikes): wait longer each time, up to a minute. It used to
                    # try every 3 seconds for as long as that lasted.
                    self._setup_failures = self._setup_failures + 1 if at_setup else 0
                    self._conn_backoff = min(3 * 2 ** max(0, self._setup_failures - 1), 60)
                    if self._setup_failures >= 3 and self._engine_caps is None:
                        # Reminders and commands don't wait for Google to recover: what holds the
                        # conversation when the quota is gone does so here, and looks for the voice.
                        from core import apihealth, offline
                        if (apihealth.diagnose(err_str)[0] == "overloaded" and offline.enabled()
                                and not offline.quota_out()):
                            offline.note_quota(True)
                            self._conn_backoff = 0
            finally:
                self.session = None
                self._session_tg = None
                # Only save if there was a real conversation (≥3 turns). A planned
                # reconnect is the middle of one, not its end, unless it has grown
                # past what one summary and one round of fact-finding can read.
                if len(self._session_log) >= (60 if planned else 3):
                    self._keep_task(asyncio.create_task(self._save_session_summary()))

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[JARVIS] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def pc_status() -> dict:
    """This PC's state for a linked phone: Mark, load, battery."""
    import psutil
    out = {"type": "pc_status", "cpu": round(psutil.cpu_percent(interval=None)),
           "mem": round(psutil.virtual_memory().percent)}
    try:
        from core import edition
        out["mark"] = edition.tag()
    except Exception:
        pass
    try:
        b = psutil.sensors_battery()
        if b is not None:
            out["battery"] = round(b.percent)
            out["charging"] = bool(b.power_plugged)
    except Exception:
        pass
    try:
        from core import missions
        out["missions"] = missions.lines()
    except Exception:
        pass
    return out


def _exit_process(code: int = 0) -> None:
    """End the process on purpose, after the atexit handlers.

    A normal interpreter exit waits on every worker thread still inside a tool —
    a plugin loop, a long download — so the window could close while the process
    stayed behind. The atexit handlers still run first: plugins hand things back
    there (cloud_agent returns Telegram to the server)."""
    import atexit
    import os as _os
    try:
        atexit._run_exitfuncs()
    except Exception:
        pass
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    _os._exit(code)


def main():
    ui = JarvisUI("face.png")
    holder: dict = {}

    def engine():
        jarvis = JarvisLive(ui)
        holder["jarvis"] = jarvis
        asyncio.run(jarvis.run())

    def on_crash(path, text, will_retry):
        # The window stays up either way; say what happened instead of
        # sitting there looking alive with nothing behind it.
        try:
            ui.show_notice("Jarvis's engine crashed",
                           f"{text}\n\n" + ("Restarting it now." if will_retry else
                           "It kept crashing, so it was stopped. Restart Jarvis; "
                           "the report is in logs/crashes.")
                           + (f"\nReport: {path}" if path else ""), "warn")
        except Exception:
            pass

    def runner():
        ui.wait_for_api_key()
        if _crash_guard is not None:
            _crash_guard.announce(ui)
            while not _crash_guard.supervise(engine, name="engine", on_crash=on_crash):
                # It gave up. On the always-on hub nobody is there to restart
                # Jarvis, so wait for whatever is broken to pass and try again.
                try:
                    from core import keepawake
                    if not keepawake.hub_mode():
                        break
                except Exception:
                    break
                print("[Hub] the engine keeps crashing; trying again in 10 minutes")
                time.sleep(600)
        else:
            try:
                engine()
            except KeyboardInterrupt:
                print("\n🔴 Shutting down...")

    threading.Thread(target=runner, daemon=True, name="jarvis-engine").start()
    started = time.time()
    try:
        from core import watchdog
        watchdog.listen_for_second_copy(ui.bring_to_front)
    except Exception as e:
        print(f"[single] {e}")
    ui.root.mainloop()
    try:
        watchdog.note_exit()        # closed on purpose: the hub watchdog leaves it closed
    except Exception:
        pass

    # Closed normally after a real run: a fresh update counts as working
    # (core/update_guard.py), so closing it early a few times never rolls back.
    if time.time() - started > 20:
        try:
            _update_guard.mark_healthy()
        except Exception:
            pass

    # The window is closed: write the session summary, stop the engines, go.
    jarvis = holder.get("jarvis")
    if jarvis is not None:
        try:
            jarvis.finish()
        except Exception as e:
            print(f"[JARVIS] finish: {e!r}")
    if _crash_guard is not None:
        _crash_guard.clean_exit()
    _exit_process(0)

if __name__ == "__main__":
    main()