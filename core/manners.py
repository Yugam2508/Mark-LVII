"""
core/manners.py — how JARVIS behaves in a conversation, as settings.

WHY THIS FILE EXISTS
    The user asked for five things that are all "manners" and all live in
    different places: be addressed by name, don't ramble, keep one voice, never
    cut me off, and stop the moment I say stop. The code for each is small and
    each belongs next to what it changes (main.py's Live config, the pipeline
    engine, the system prompt). The SETTINGS and the pure decisions belong
    together, so that one plugin (plugins/manners.py) can change them by voice
    and one test file can check them without a microphone or a network.

    Everything here is pure: no Qt, no audio, no network. Reading the settings
    never raises — a damaged config means the defaults, never a dead assistant.

WHERE THE SETTINGS LIVE
    config/api_keys.json -> plugin_config -> "manners". That namespace is NOT in
    plugins/device_sync.py's PER_MACHINE list, so it follows you between
    devices with the rest of your settings: the name, how brief it is and how
    patient it is should be the same on every machine you use. (Which mic you
    own is per-machine; how you like to be talked to is not.)

WHEN GEMINI LIVE IS NOT THE ENGINE
    There is no automatic Gemini -> pipeline fallback in this app; the engine is
    what the user configured. Gemini's own model ladder (quota fallback) keeps
    the same voice because `speech_config` is rebuilt from `get_voice()` on
    every connect. If somebody does switch to the pipeline, the voice WILL be
    different (Gemini's prebuilt voices are not available locally): pick a
    Kokoro/Piper voice they like once and it stays. Nothing here pretends the
    two sound alike.
"""
from __future__ import annotations

import time
from typing import Optional

NAMESPACE = "manners"

VERBOSITIES = ("brief", "normal", "detailed")
PATIENCES = ("normal", "patient", "very_patient")

DEFAULTS: dict = {
    # Empty = use the name from Settings (assistant config `user_name`), then
    # the name in long-term memory. Set it by saying "call me Yugam".
    "address_as": "",
    "verbosity": "brief",
    # How long the user can pause mid-sentence before JARVIS decides they are
    # done. "patient" suits someone who thinks while talking.
    "patience": "patient",
    # Keep the chosen voice unless it truly cannot speak the language.
    "keep_one_voice": True,
    # Proactive things (alerts, reminders, briefings) wait for this much quiet.
    "announce_quiet_s": 2.0,
    # Local backup for acoustic barge-in: recognise "stop"/"wait" itself.
    # Does nothing without faster-whisper; shares its model with core/voice_rules.py.
    "stop_word_check": True,
    # Tell Gemini a finished sentence is finished, instead of waiting out the pause
    # (core/voice_rules.py; needs faster-whisper).
    "quick_reply": True,
    # Extra phrases that mean stop, on top of the built-in ones.
    "stop_words": [],
}


# ── reading ──────────────────────────────────────────────────────────────────
def settings() -> dict:
    """The user's manners over the defaults. Never raises."""
    out = dict(DEFAULTS)
    try:
        from memory.config_manager import get_plugin_config
        stored = get_plugin_config(NAMESPACE)
    except Exception:
        stored = {}
    if not isinstance(stored, dict):
        return out
    for key, default in DEFAULTS.items():
        if key not in stored:
            continue
        val = stored[key]
        if isinstance(default, bool):
            out[key] = val if isinstance(val, bool) else str(val).lower() in ("1", "true", "yes", "on")
        elif isinstance(default, float):
            try:
                out[key] = float(val)
            except (TypeError, ValueError):
                pass
        elif isinstance(default, list):
            if isinstance(val, list):
                out[key] = [str(v).strip() for v in val if str(v).strip()]
        else:
            out[key] = str(val).strip()
    if out["verbosity"] not in VERBOSITIES:
        out["verbosity"] = DEFAULTS["verbosity"]
    if out["patience"] not in PATIENCES:
        out["patience"] = DEFAULTS["patience"]
    out["announce_quiet_s"] = max(0.0, min(30.0, out["announce_quiet_s"]))
    return out


def save(values: dict) -> None:
    """Store some settings (merged). Unknown keys are ignored."""
    from memory.config_manager import save_plugin_config
    clean = {k: v for k, v in (values or {}).items() if k in DEFAULTS}
    if "verbosity" in clean:
        clean["verbosity_at"] = time.time()
    if clean:
        save_plugin_config(NAMESPACE, clean)


def changed_at() -> float:
    """When the answer length was last chosen by voice, on any PC."""
    try:
        from memory.config_manager import get_plugin_config
        return float(get_plugin_config(NAMESPACE).get("verbosity_at") or 0.0)
    except Exception:
        return 0.0


# ── how to address the user ──────────────────────────────────────────────────
_HONORIFICS = {"sir", "madam", "boss", "mr", "mrs", "ms", "miss", "maam", "ma'am",
               "master", "chief", "dear", "friend"}


def user_name(config_name: str = "", memory_name: str = "", cfg: Optional[dict] = None) -> str:
    """The name to call the user, or "" when nobody has said.

    Order: what they asked for by voice ("call me Yugam"), the name from
    Settings, the name in long-term memory. Never a hardcoded name: this repo is
    public and anyone can install it.
    """
    cfg = cfg if cfg is not None else settings()
    for cand in (cfg.get("address_as"), config_name, memory_name):
        cand = str(cand or "").strip()
        # The setup box often holds "sir"; that is a title, not a name.
        if cand and cand.split()[0].strip(".,").lower() not in _HONORIFICS:
            return cand
    return ""


def _stored_names() -> tuple[str, str]:
    """(Settings name, memory name), each "" when unavailable."""
    cfg_name = mem_name = ""
    try:
        from memory.config_manager import get_user_name
        cfg_name = get_user_name() or ""
    except Exception:
        pass
    try:
        from memory.memory_manager import load_memory
        ident = (load_memory() or {}).get("identity", {}).get("name", "")
        mem_name = ident.get("value", "") if isinstance(ident, dict) else str(ident or "")
    except Exception:
        pass
    return cfg_name, mem_name


def current_name() -> str:
    """Convenience for callers that only want the answer."""
    c, m = _stored_names()
    return user_name(c, m)


def address_line(name: str) -> str:
    """The ADDRESS instruction for the system prompt, with the "sir" fallback
    only when no name is known anywhere."""
    if name:
        return (f"ADDRESS: The user is {name}. Call them {name}, never \"sir\" unless they ask "
                f"for it. Use the name the way a colleague does: in greetings, to get their "
                f"attention, or when it softens something. Not in every reply.")
    return ('ADDRESS: Address the user with the ordinary respectful form for a superior in '
            'the language you are currently speaking — "sir" in English, its everyday '
            'equivalent in any other language. Never an archaic or aristocratic form, and '
            'never the form from a different language than the one you are speaking in '
            'this sentence.')


def error_lead(name: str) -> str:
    """How a spoken error opens: "Yugam, ..." rather than a hardcoded "Sir, ..."."""
    return f"{name}, " if name else "Sir, "


# ── brevity ──────────────────────────────────────────────────────────────────
_VERBOSITY_TEXT = {
    "brief": (
        "[BREVITY] You are spoken aloud, so every extra sentence costs the user time. Default "
        "to ONE sentence, two at most. Give the answer or the result first and stop. Do not "
        "restate their question, narrate what you are about to do, list options unprompted, "
        "or end by offering help. If there is more worth saying, say \"want the detail?\" "
        "and wait. Longer only when they ask for detail, a list, a summary, or an explanation, "
        "and then keep it as short as that allows. Keep the dry wit; it costs three words, not a paragraph."),
    "normal": (
        "[BREVITY] You are spoken aloud. Keep replies short: two or three sentences for "
        "most things, a little more when the question needs it. Answer first, reason after, "
        "and never pad or restate their question."),
    "detailed": (
        "[BREVITY] The user prefers fuller answers. Explain your reasoning and give context "
        "when it helps, but still lead with the answer, stay conversational, and never pad."),
}


def verbosity_block(level: str) -> str:
    return _VERBOSITY_TEXT.get(level, _VERBOSITY_TEXT["brief"])


# Short form for small local models: they follow a one-line rule better than a
# paragraph, and the full block still sits in the system prompt for the rest.
_REMINDER = {
    "brief": "Reply in one or two short sentences.",
    "normal": "Reply in two or three short sentences.",
    "detailed": "",
}


def reminder(level: str) -> str:
    return _REMINDER.get(level, "")


def stop_listen_block() -> str:
    """Tells the MODEL what to do when it is cut off. The playback side is
    handled in code; this keeps the words consistent with it."""
    return ("[BEING INTERRUPTED] If the user cuts in (\"wait\", \"stop\", \"hold on\", or any "
            "speech while you talk) your earlier answer is cancelled and unheard. Do not resume "
            "it, apologise for it or summarise it. Respond only to what they say next. If they "
            "only said stop or wait, reply with a word or stay quiet and let them go on.")


def instructions_block(cfg: Optional[dict] = None) -> str:
    """Everything the model is told about manners, for the system prompt."""
    cfg = cfg if cfg is not None else settings()
    return "\n\n".join([verbosity_block(cfg["verbosity"]), stop_listen_block()])


# ── patience (never cut the user off) ────────────────────────────────────────
# Gemini Live's server decides when you have finished. `silence_ms` is how long
# a pause it sits through; LOW end-of-speech sensitivity makes it slower to
# call a breath the end of a sentence. Together these are the difference
# between "waits while I think" and "answers the half of my sentence".
_PATIENCE_LIVE = {
    "normal":       {"silence_ms": 900,  "prefix_ms": 200},
    "patient":      {"silence_ms": 1400, "prefix_ms": 250},
    "very_patient": {"silence_ms": 2200, "prefix_ms": 300},
}


def live_patience(level: str, local_turns: bool = False) -> dict:
    """Gemini Live automatic-activity-detection values for a patience level.

    `local_turns`: this PC decides when a sentence is over (core/voice_rules.py) and
    tells the server. The server's own wait is then only the backup, so it is made
    longer than the longest local one: otherwise it would still answer "open Spotify
    and..." after 1.4 s."""
    vals = dict(_PATIENCE_LIVE.get(level, _PATIENCE_LIVE["patient"]))
    if local_turns:
        from providers.stt_turn import HOLD_MS
        vals["silence_ms"] = min(3000, int(HOLD_MS * pipeline_patience_scale(level)) + 400)
    vals["end_sensitivity"] = "low"
    return vals


# The pipeline's own end-of-turn waits (providers/stt_turn.py) are multiplied by
# this; the fixed-silence fallback gets the same factor.
_PATIENCE_SCALE = {"normal": 1.0, "patient": 1.5, "very_patient": 2.2}


def pipeline_patience_scale(level: str) -> float:
    return _PATIENCE_SCALE.get(level, 1.5)


# ── proactive things wait their turn ─────────────────────────────────────────
def quiet_for(now: float, last_user_speech: float, speaking: bool,
              user_mid_turn: bool, quiet_s: float) -> bool:
    """May JARVIS start an unprompted announcement right now?

    Only when it is not talking, the user is not in the middle of a turn, and
    the user has been silent for `quiet_s`. All times are time.monotonic()."""
    if speaking or user_mid_turn:
        return False
    return (now - last_user_speech) >= quiet_s


async def wait_until_quiet(get_state, quiet_s: float, max_wait_s: float = 90.0,
                           poll_s: float = 0.25, sleep=None, clock=time.monotonic) -> bool:
    """Wait until `quiet_for` holds, polling `get_state() -> (last_user_speech,
    speaking, user_mid_turn)`. Returns False if `max_wait_s` ran out (the
    caller then says it anyway only if it is urgent; routine ones can drop it).
    """
    import asyncio
    sleep = sleep or asyncio.sleep
    t0 = clock()
    while True:
        try:
            last, speaking, mid = get_state()
        except Exception:
            return True          # never let a state-read bug swallow an alert
        if quiet_for(clock(), last, speaking, mid, quiet_s):
            return True
        if clock() - t0 >= max_wait_s:
            return False
        await sleep(poll_s)
