"""
core/voicectl.py — voice controls Yugam can use by speaking.

    "speak faster / slower / normal"   pace of the voice (both engines)
    "louder / quieter"                 output gain on the playback path
    "quiet mode on / off"              night mode: quieter, briefer, no non-urgent
                                       announcements until morning
    "repeat that" / "say that again"   replays the last answer's audio, no model
    (slow tool)                        one short "Still on it." line, pipeline only

WHY ONE MODULE
    Four small features share one settings namespace and the same two hooks in
    main.py's playback path (apply gain, remember the audio), so the decisions
    live here, pure and testable, and plugins/voice_control.py is the voice
    front. Nothing here imports Qt, audio devices or the network; reading the
    settings never raises (a damaged config means defaults, never silence).

PACE
    The pipeline's TTS providers each have their own knob (Kokoro/Piper
    `speed`, Edge `rate` in percent, Windows SAPI `rate` -10..10). apply_speed()
    maps one number onto whichever the active voice has, remembering the user's
    own configured value so "normal" goes back to it. Gemini Live has no
    speaking-rate field in its speech_config (voice and language only), so the
    pace is asked for in the system prompt (prompt_block) and in the tool result
    so it takes effect on the very next sentence. That is a request the model
    follows loosely, not a guarantee; the pipeline engine is exact.

QUIET HOURS
    23:00-07:00 by default, the user's local clock. A spoken "quiet mode on/off"
    overrides the clock until the window next ends, so "quiet mode off" at 1 a.m.
    does not flip back at 1:01 and "quiet mode on" at noon ends at 07:00, not
    never. While quiet: gain x quiet_gain, a brevity line in the prompt, and
    main.py holds non-urgent announcements until quiet ends.

THE MOMENT
    With "fit" on (the default) a whisper is answered at the quiet volume and a noisy
    place at a louder one (core/moment.py), and the model has a standing instruction to
    whisper back and to be short with somebody in a hurry. "Speak normally" switches all
    of that off, the softer voice at night included; announcements still wait for morning.

REPLAY
    The playback loop hands every batch of the voice to ReplyCache before gain
    is applied, so a replay is at the user's CURRENT volume. A replay re-enters
    the same playback queue, so it would be recorded as a new "last reply";
    expect_replay() tells the cache to skip exactly those bytes.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

NAMESPACE = "voicectl"

SPEEDS = {"slowest": 0.75, "slower": 0.88, "normal": 1.0, "faster": 1.15, "fastest": 1.3}
_SPEED_STEPS = [0.75, 0.88, 1.0, 1.15, 1.3]
_GAIN_STEPS = [0.35, 0.5, 0.7, 0.85, 1.0, 1.25, 1.5]

DEFAULTS: dict = {
    "speed": 1.0,
    "gain": 1.0,
    "quiet_hours": True,        # use the clock at all
    "quiet_start": "23:00",
    "quiet_end": "07:00",
    "quiet_gain": 0.5,          # extra multiplier while quiet
    "quiet_override": "",       # "on" | "off" | "" (follow the clock)
    "quiet_override_until": 0.0,
    "fit": True,                # whisper back, be short in a hurry, speak up in noise
    "repeat_cache_s": 60.0,
    "tool_filler": True,
    "tool_filler_after_s": 2.5,
}


# ── settings ─────────────────────────────────────────────────────────────────
def settings() -> dict:
    out = dict(DEFAULTS)
    try:
        from memory.config_manager import get_plugin_config
        stored = get_plugin_config(NAMESPACE)
    except Exception:
        return out
    if not isinstance(stored, dict):
        return out
    for key, default in DEFAULTS.items():
        if key not in stored:
            continue
        val = stored[key]
        try:
            if isinstance(default, bool):
                out[key] = val if isinstance(val, bool) else str(val).lower() in ("1", "true", "yes", "on")
            elif isinstance(default, float):
                out[key] = float(val)
            else:
                out[key] = str(val)
        except (TypeError, ValueError):
            pass
    out["speed"] = max(0.5, min(2.0, out["speed"]))
    out["gain"] = max(0.1, min(2.0, out["gain"]))
    out["quiet_gain"] = max(0.1, min(1.0, out["quiet_gain"]))
    return out


def save(values: dict) -> None:
    from memory.config_manager import save_plugin_config
    save_plugin_config(NAMESPACE, {**values, "fit_at": time.time()} if "fit" in values else values)
    invalidate()


def fit_changed_at() -> float:
    """When "fit" was last chosen by voice, on any PC."""
    try:
        from memory.config_manager import get_plugin_config
        return float(get_plugin_config(NAMESPACE).get("fit_at") or 0.0)
    except Exception:
        return 0.0


# ── pace and volume steps ────────────────────────────────────────────────────
def step(current: float, direction: int, steps=None) -> float:
    """The next stop above (+1) or below (-1) `current`, or `current` at the end."""
    steps = steps or _SPEED_STEPS
    if direction > 0:
        for s in steps:
            if s > current + 0.01:
                return s
        return steps[-1]
    for s in reversed(steps):
        if s < current - 0.01:
            return s
    return steps[0]


def step_gain(current: float, direction: int) -> float:
    return step(current, direction, _GAIN_STEPS)


def speed_words(speed: float) -> str:
    if speed >= 1.2:
        return "much faster than usual"
    if speed >= 1.08:
        return "a little faster than usual"
    if speed <= 0.8:
        return "much slower than usual"
    if speed <= 0.92:
        return "a little slower than usual"
    return "at a normal pace"


# ── quiet hours ──────────────────────────────────────────────────────────────
def _minutes(hhmm: str, default: int) -> int:
    m = re.match(r"^\s*(\d{1,2}):?(\d{2})?\s*$", str(hhmm or ""))
    if not m:
        return default
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    return h * 60 + mi if 0 <= h < 24 and 0 <= mi < 60 else default


def in_window(now: datetime, start: str, end: str) -> bool:
    """Is `now` inside start..end, where the window may cross midnight?
    Equal start and end means no window at all (not 24 hours)."""
    s, e = _minutes(start, 23 * 60), _minutes(end, 7 * 60)
    n = now.hour * 60 + now.minute
    if s == e:
        return False
    return s <= n < e if s < e else (n >= s or n < e)


def next_end(now: datetime, end: str) -> datetime:
    """The next time the clock reads `end`."""
    e = _minutes(end, 7 * 60)
    t = now.replace(hour=e // 60, minute=e % 60, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def quiet_active(now: Optional[datetime] = None, cfg: Optional[dict] = None) -> bool:
    cfg = cfg or settings()
    now = now or datetime.now()
    if cfg["quiet_override"] in ("on", "off") and cfg["quiet_override_until"] > now.timestamp():
        return cfg["quiet_override"] == "on"
    return bool(cfg["quiet_hours"]) and in_window(now, cfg["quiet_start"], cfg["quiet_end"])


def set_quiet(on: bool, now: Optional[datetime] = None, cfg: Optional[dict] = None) -> None:
    """Spoken override, lasting until the window next ends."""
    cfg = cfg or settings()
    now = now or datetime.now()
    save({"quiet_override": "on" if on else "off",
          "quiet_override_until": next_end(now, cfg["quiet_end"]).timestamp()})


def seconds_until_quiet_ends(now: Optional[datetime] = None, cfg: Optional[dict] = None) -> float:
    cfg = cfg or settings()
    now = now or datetime.now()
    if not quiet_active(now, cfg):
        return 0.0
    return max(0.0, (next_end(now, cfg["quiet_end"]) - now).total_seconds())


def soft_voice(now: Optional[datetime] = None, cfg: Optional[dict] = None) -> bool:
    """Speak softly and briefly because of the hour, or because quiet mode was asked for."""
    cfg = cfg or settings()
    now = now or datetime.now()
    if cfg["quiet_override"] == "on" and cfg["quiet_override_until"] > now.timestamp():
        return True
    return cfg["fit"] and quiet_active(now, cfg)


NOISE_GAIN = 1.5


def effective_gain(cfg: Optional[dict] = None, now: Optional[datetime] = None, cues=frozenset()) -> float:
    """`cues`: core/moment.py's, of how the user is speaking now."""
    cfg = cfg or settings()
    g = cfg["gain"]
    if soft_voice(now, cfg) or (cfg["fit"] and "whisper" in cues):
        g *= cfg["quiet_gain"]
    elif cfg["fit"] and "noisy" in cues:
        g *= NOISE_GAIN
    return g


_gain_memo: tuple = (0.0, 1.0, frozenset())


def current_gain() -> float:
    """effective_gain() for the playback loop, which asks every ~200 ms: the
    config file is re-read at most once a second so a spoken change lands on
    the next sentence without costing a disk read per batch."""
    global _gain_memo
    from core import moment
    now, cues = time.monotonic(), moment.ear.cues()
    if now - _gain_memo[0] > 1.0 or cues != _gain_memo[2]:
        try:
            _gain_memo = (now, effective_gain(cues=cues), cues)
        except Exception:
            _gain_memo = (now, 1.0, cues)
    return _gain_memo[1]


def invalidate() -> None:
    global _gain_memo
    _gain_memo = (0.0, 1.0, frozenset())


def moment_news() -> str:
    """What to tell the model after an answer, when how to speak has changed (core/moment.py)."""
    from core import moment
    cfg = settings()
    return moment.ear.news(soft_voice(cfg=cfg), cfg["fit"])


def moment_now() -> str:
    """The same for an engine that only reads what was said, beside those words. "" most of the time."""
    from core import moment
    return moment.say(moment.ear.cues()) if settings()["fit"] else ""


_KNEE = 23_000.0


def apply_gain(pcm: bytes, gain: float) -> bytes:
    """Scale 16-bit little-endian mono PCM. Made louder, the peaks are rounded off rather
    than cut, which would crackle; nothing ever wraps."""
    if not pcm or abs(gain - 1.0) < 0.01:
        return pcm
    try:
        import numpy as np
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) * gain
        if gain > 1.0:
            over = np.abs(a) > _KNEE
            a[over] = np.sign(a[over]) * (_KNEE + (32767 - _KNEE) * np.tanh((np.abs(a[over]) - _KNEE) / (32767 - _KNEE)))
        return np.clip(a, -32768, 32767).astype(np.int16).tobytes()
    except ImportError:
        import array
        a = array.array("h")
        a.frombytes(pcm[: len(pcm) // 2 * 2])
        for i, v in enumerate(a):
            a[i] = max(-32768, min(32767, int(v * gain)))
        return a.tobytes()


# ── what the model is told ───────────────────────────────────────────────────
def prompt_block(cfg: Optional[dict] = None, now: Optional[datetime] = None) -> str:
    cfg = cfg or settings()
    lines = ["[VOICE CONTROLS] The user can change your voice by speaking: faster/slower, "
             "louder/quieter, quiet mode, and 'repeat that'. Use the voice_control tool for these. "
             "For 'repeat that' / 'say that again' / 'what did you say' call voice_control "
             "action=repeat at once and say nothing yourself if it succeeds."]
    if abs(cfg["speed"] - 1.0) > 0.05:
        lines.append(f"Speak {speed_words(cfg['speed'])}: set by the user, keep it for the whole conversation.")
    if cfg["fit"]:
        lines.append("[THE MOMENT] Fit how you speak to how they speak. If they whisper, whisper back in one short "
                     "sentence. If they talk fast or say they are in a hurry, give only the answer. Never mention "
                     "it. 'Speak normally' = voice_control action=fit on=false.")
    if soft_voice(now, cfg):
        lines.append("[QUIET MODE] It is night or the user asked for quiet. Speak softly and in "
                     "one short sentence unless asked for more. Do not volunteer extra information.")
    return "\n".join(lines)


def apply_speed(tts, speed: Optional[float] = None) -> None:
    """Map one pace number onto whatever knob this TTS has. Never raises.

    The provider's own configured value is remembered on first touch
    (`_ctl_base`) so 1.0 means "as the user configured it", not "factory"."""
    try:
        sp = settings()["speed"] if speed is None else float(speed)
        if tts is None:
            return
        base = getattr(tts, "_ctl_base", None)
        if base is None:
            base = {}
            for attr in ("speed", "rate"):
                if hasattr(tts, attr):
                    base[attr] = getattr(tts, attr)
            tts._ctl_base = base
        if "speed" in base:                       # Kokoro, Piper: a multiplier
            tts.speed = max(0.5, min(2.0, float(base["speed"]) * sp))
        elif "rate" in base:
            r = base["rate"]
            if isinstance(r, str):                # Edge: "+10%"
                try:
                    cur = float(r.replace("%", ""))
                except ValueError:
                    cur = 0.0
                pct = int(round(max(-50.0, min(100.0, cur + (sp - 1.0) * 100.0))))
                tts.rate = f"{pct:+d}%"
            else:                                 # SAPI: -10..10
                tts.rate = int(max(-10, min(10, round(int(r) + (sp - 1.0) * 10))))
    except Exception:
        pass


# ── "repeat that" ────────────────────────────────────────────────────────────
_REPEAT = re.compile(
    r"^(?:(?:jarvis|hey|ok|okay|sorry|yugam|please|um|uh)\s+)*"
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:repeat (?:that|it|yourself|what you (?:just )?said)|"
    r"say (?:that|it) again|(?:what|huh|pardon|come again)(?: did you say)?|"
    r"what was that|(?:i )?(?:didn'?t|did not) (?:catch|hear) that|"
    r"one more time|again please|say again|can you repeat(?: that)?)"
    r"(?:\s+(?:please|jarvis|yugam))?$")


def is_repeat_phrase(text: str) -> bool:
    """Whole utterance is a request to repeat. 'what' alone counts: after an
    answer it nearly always means 'I did not hear'."""
    t = re.sub(r"[^a-z' ]+", " ", (text or "").lower().replace("’", "'"))
    t = re.sub(r"\s+", " ", t).strip()
    return bool(t) and len(t) < 60 and bool(_REPEAT.match(t))


class ReplyCache:
    """The last spoken reply's PCM (16-bit mono), bounded in length."""

    def __init__(self, rate: int = 24000):
        self.rate = rate
        self._lock = threading.Lock()
        self._cur = bytearray()
        self._last = b""
        self._open = False
        self._skip = 0
        self.max_bytes = int(60.0 * rate * 2)

    def add(self, pcm: bytes) -> None:
        with self._lock:
            if self._skip > 0:
                self._skip -= len(pcm)
                return
            self._skip = 0
            if not self._open:
                self._cur, self._open = bytearray(), True
            if len(self._cur) < self.max_bytes:
                self._cur.extend(pcm)

    def end(self) -> None:
        """The voice went quiet: what was collected is now 'the last reply'."""
        with self._lock:
            if self._open and self._cur:
                self._last = bytes(self._cur)
            self._cur, self._open, self._skip = bytearray(), False, 0

    def last(self) -> bytes:
        with self._lock:
            # Mid-reply "repeat that" means the previous finished reply.
            return self._last

    def expect_replay(self, nbytes: int) -> None:
        with self._lock:
            self._skip = nbytes

    def clear(self) -> None:
        with self._lock:
            self._cur, self._last, self._open, self._skip = bytearray(), b"", False, 0


cache = ReplyCache()
_player: Optional[Callable[[bytes], None]] = None


def set_player(fn: Optional[Callable[[bytes], None]]) -> None:
    """main.py registers how to queue PCM for playback (thread-safe)."""
    global _player
    _player = fn


def replay() -> bool:
    """Queue the last reply again. False when there is nothing (or nobody) to play."""
    pcm = cache.last()
    if not pcm or _player is None:
        return False
    cache.expect_replay(len(pcm))
    try:
        _player(pcm)
    except Exception:
        cache.expect_replay(0)
        return False
    return True


def try_repeat(text: str) -> bool:
    """Pipeline hook: True when `text` was a repeat request that has been played."""
    return is_repeat_phrase(text) and replay()


# ── slow-tool filler ─────────────────────────────────────────────────────────
TOOL_FILLERS = ["Still on it.", "Still working on it.", "Almost there.", "Bear with me."]


def tool_filler_delay(cfg: Optional[dict] = None) -> Optional[float]:
    cfg = cfg or settings()
    return float(cfg["tool_filler_after_s"]) if cfg["tool_filler"] else None
