"""
core/offline.py — what Jarvis does when the internet, or Gemini's voice quota, is gone.

Before this, a dropped connection meant a dead assistant: the connect loop waited
up to a minute between tries, and anything typed in the meantime was thrown away.
Now:

  * `check()` finds out within about two seconds whether the internet is really gone.
  * `make_plan()` puts a conversation together from what is already on this PC:
        thinking   a local model that answers right now (the ones set up in the
                   providers panel first, then an Ollama nobody configured), else
                   core/offline_brain.py, a small command matcher that needs nothing
        hearing    Whisper, if it is installed and its model is downloaded
        speaking   the local voice already chosen, Piper or Kokoro if a voice is
                   downloaded, else Windows' own voice
    main.py runs that plan through the ordinary pipeline engine, so tools, the
    HUD and interrupting all work as usual.
  * When the internet returns for two checks in a row, main.py goes back to the
    normal engine, and the questions that had to wait are brought up.

OUT OF QUOTA (Dec 2026)
    When every Gemini voice model was out of quota, Jarvis retried every 15 seconds and was
    silent until the quota came back. The same switch covers it now, with the internet still
    there: Google's text models think (their quota is a separate one) with a local model
    behind them, any voice may speak, and no tool is held back. `quota_wait()` spaces out
    the tries at the real thing, so a daily limit does not interrupt every few minutes.

Nothing here downloads anything, and nothing runs while the internet is up except
one small TCP connect every 15 seconds. `plugins/offline_mode.py` is the voice
side: status, get ready, and a rehearsal without pulling the cable.
"""
from __future__ import annotations

import socket
import threading
import time
from dataclasses import dataclass, field
from importlib.util import find_spec
from typing import Any, Callable, Optional

# Google first, because it is what the conversation needs. The bare addresses
# separate "no internet" from "Google's name did not resolve just now".
TARGETS = (("generativelanguage.googleapis.com", 443), ("1.1.1.1", 443), ("8.8.8.8", 53))
TIMEOUT_S = 2.0
STALE_S = 20.0              # a "down" verdict older than this is checked again
WATCH_S = 15.0              # between checks while a session is open
RECHECK_S = 3.0             # before a first failure is believed

# Tools that can do nothing without the internet. They are withheld offline, so a
# local model says "I can't, I'm offline" instead of calling them and waiting.
# (weather_report is not here: it answers from the last forecast it saw.)
NETWORK_TOOLS = frozenset({
    "web_search", "flight_finder", "youtube_video", "send_message", "gmail_control",
    "google_drive", "notion", "calendar_control", "whatsapp_message", "markets", "spotify_control", "claude_web", "claude_code",
    "deliveries", "arxiv_watch", "paper_finder", "lit_review", "reference_check", "cab_fares",
    "travel_advisor", "deep_think", "game_updater", "manage_monitor", "wallpaper_daily",
    "dev_agent",
})


def blocked_tools(plan) -> frozenset:
    """What to withhold while `plan` holds the conversation. Out of quota, the internet still works."""
    return frozenset() if plan is not None and plan.reason == "quota" else NETWORK_TOOLS

_lock = threading.Lock()
_state = {"down": False, "at": 0.0, "since": 0.0, "forced": False, "quota": False, "quota_tries": 0}
_pending: list[tuple[float, str]] = []
MAX_PENDING = 5
PENDING_MAX_AGE_S = 12 * 3600


# ── is the internet there? ────────────────────────────────────────────────────

def _connects(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except ConnectionRefusedError:
        return True                     # something out there answered
    except OSError:
        return False


def _behind_proxy() -> bool:
    """With a proxy, direct connects fail on a connection that works."""
    try:
        from urllib.request import getproxies
        p = getproxies()
        return bool(p.get("https") or p.get("all"))
    except Exception:
        return False


def reachable(timeout: float = TIMEOUT_S) -> bool:
    """True as soon as any target answers; False only when none did in `timeout`."""
    if _behind_proxy():
        return True                     # cannot tell, so never declare an outage
    done = threading.Event()
    left = [len(TARGETS)]
    ok = [False]
    guard = threading.Lock()

    def work(host, port):
        good = _connects(host, port, timeout)
        with guard:
            left[0] -= 1
            if good:
                ok[0] = True
            if good or left[0] == 0:
                done.set()

    for host, port in TARGETS:
        threading.Thread(target=work, args=(host, port), daemon=True, name="net-probe").start()
    done.wait(timeout + 0.5)            # a name lookup can outlive its socket timeout
    return ok[0]


def _record(down: bool) -> None:
    with _lock:
        now = time.monotonic()
        if down and not _state["down"]:
            _state["since"] = time.time()
        _state["down"], _state["at"] = down, now


def check() -> bool:
    """Probe now. True = offline. Blocking (up to ~2.5 s): call it off the event loop."""
    if _state["forced"]:
        return True
    down = not reachable()
    _record(down)
    return down


def is_down() -> bool:
    """The last verdict, refreshed when it is an old "down". Free while online."""
    if _state["forced"]:
        return True
    if not _state["down"]:
        return False
    if time.monotonic() - _state["at"] > STALE_S:
        return check()
    return True


def confirm_down() -> bool:
    """Two failures `RECHECK_S` apart, so one lost packet is not an outage."""
    if not check():
        return False
    if _state["forced"]:
        return True
    time.sleep(RECHECK_S)
    return check()


def forced() -> bool:
    return bool(_state["forced"])


def force(on: bool) -> None:
    """Rehearse an outage without touching the network."""
    with _lock:
        _state["forced"] = bool(on)
        if on:
            _state["since"] = time.time()
        else:
            _state["down"] = False


def since() -> float:
    return float(_state["since"] or 0.0)


def enabled() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return bool(get_plugin_setting("offline", "enabled", True))
    except Exception:
        return True


# ── out of quota ──────────────────────────────────────────────────────────────

QUOTA_WAITS_S = (300, 600, 1200, 1800)      # between tries at the voice models; the last repeats


def quota_out() -> bool:
    """Every Gemini voice model refused this key a moment ago, and none has answered since."""
    return bool(_state["quota"])


def note_quota(out: bool) -> None:
    with _lock:
        _state["quota"], _state["quota_tries"] = bool(out), 0


def quota_wait() -> float:
    """Seconds until the voice models are worth another try, longer each time it is asked."""
    with _lock:
        n = _state["quota_tries"]
        _state["quota_tries"] = n + 1
    return float(QUOTA_WAITS_S[min(n, len(QUOTA_WAITS_S) - 1)])


# ── questions that have to wait ───────────────────────────────────────────────

def remember_question(text: str) -> None:
    text = " ".join((text or "").split())[:300]
    if not text:
        return
    with _lock:
        if any(q == text for _, q in _pending):
            return
        _pending.append((time.time(), text))
        del _pending[:-MAX_PENDING]


def take_questions() -> list[str]:
    with _lock:
        now = time.time()
        out = [q for at, q in _pending if now - at < PENDING_MAX_AGE_S]
        _pending.clear()
        return out


# ── what can stand in ─────────────────────────────────────────────────────────

@dataclass
class Plan:
    llm: Any = None
    stt: Any = None
    tts: Any = None
    llm_label: str = ""
    stt_label: str = ""
    tts_label: str = ""
    has_model: bool = False             # a real language model, not the command matcher
    backup: Any = None                  # a second model, for when `llm` cannot answer
    reason: str = "offline"             # or "quota": the internet is there
    notes: list[str] = field(default_factory=list)

    def describe(self) -> str:
        think = self.llm_label if self.has_model else "basic commands only (no local model running)"
        return (f"thinking: {think}; hearing: {self.stt_label or 'typing only'}; "
                f"speaking: {self.tts_label or 'text only'}")


def _local_llm_ids() -> list[str]:
    """Model services from the settings that run on the user's own hardware, best first."""
    from memory.config_manager import (get_pipeline, get_provider_config, get_providers,
                                       get_sidecar_provider)
    from providers.llm_openai import _is_own_hardware
    pipe = get_pipeline()
    order = [pipe.get("llm"), pipe.get("llm_backup"), get_sidecar_provider()]
    creds = get_providers().get("creds")
    order += list(creds) if isinstance(creds, dict) else []
    out: list[str] = []
    for pid in order:
        pid = str(pid or "").strip()
        if not pid or pid in out:
            continue
        cfg = get_provider_config(pid)
        if str(cfg.get("model") or "").strip() and _is_own_hardware(str(cfg.get("base_url") or "")):
            out.append(pid)
    return out


def _find_llm(log: Callable[[str], None], start: bool = True) -> tuple[Any, str]:
    """A local model that answers now. `start`: an installed Ollama may be started for it."""
    from core import local_setup
    from memory.config_manager import get_provider_config
    from providers import registry
    from providers.llm_openai import _is_loopback
    mine = _local_llm_ids()
    if start and (not mine or any(p.endswith("@ollama") and _is_loopback(
            str(get_provider_config(p).get("base_url") or "")) for p in mine)):
        local_setup.start_ollama()
    for pid in mine:
        try:
            cfg = get_provider_config(pid)
            cfg["log"] = log
            llm = registry.build(pid, cfg)
            names = llm.models(timeout=2.5)
            if not names or any(n == llm.model or n.split(":")[0] == llm.model for n in names):
                return _knows_itself(llm), f"{llm.model} on this network"
            log(f"SYS: offline: {pid} is running but does not have {llm.model}.")
        except Exception as e:
            print(f"[Offline] {pid} not usable: {type(e).__name__}: {str(e)[:100]}")
    try:                                # an Ollama that was installed but never chosen
        hw = local_setup.known_hardware()
        found = local_setup.pick_installed(local_setup.installed_models(), hw)
        if found:
            cfg = dict(registry.defaults("openai_compat@ollama"))
            cfg.update(registry.catalog_entry("openai_compat@ollama").get("values") or {})
            best = local_setup.choose(hw)
            cfg.update(model=found, context=best.context if best else 8192, log=log)
            return _knows_itself(registry.build("openai_compat@ollama", cfg)), f"{found} (Ollama)"
    except Exception as e:
        print(f"[Offline] no Ollama: {type(e).__name__}")
    return None, ""


def _knows_itself(llm):
    """Ollama says what a model can do, so a stand-in keeps its eyes without the usual test picture."""
    llm.get_ready()
    if "vision" in llm.features:
        llm.caps["vision"] = True
    try:
        from core import local_setup
        from providers.llm_openai import _is_loopback
        if _is_loopback(llm.base) and local_setup.known_hardware().vram_gb < 3.8:
            # Without a graphics card reading is the slow part (about 160 tokens a second on
            # four cores), and new tools mean reading them and all that follows. A third less
            # to read costs almost nothing in finding the right tool.
            llm.caps["max_tool_chars"] = min(llm.caps.get("max_tool_chars") or SLOW_TOOL_CHARS, SLOW_TOOL_CHARS)
    except Exception as e:
        print(f"[Offline] hardware unknown: {type(e).__name__}")
    return llm


_local_lock = threading.Lock()
_local: dict = {"at": -1e9, "found": (None, ""), "started": False}
LOCAL_FRESH_S = 120.0
SLOW_TOOL_CHARS = 8000


def local_llm(log: Optional[Callable[[str], None]] = None, start: bool = True) -> tuple[Any, str]:
    """(a local model, its label) or (None, ""). The answer is kept for two minutes:
    a background request must not look for Ollama every time Google says no."""
    with _local_lock:
        if time.monotonic() - _local["at"] > LOCAL_FRESH_S or (
                start and not _local["started"] and _local["found"][0] is None):
            _local["found"] = _find_llm(log or (lambda _m: None), start)
            _local["started"] = start
            _local["at"] = time.monotonic()
        return _local["found"]


def forget_local() -> None:
    _local["at"] = -1e9


def _find_text_llm(log: Callable[[str], None]) -> tuple[Any, str]:
    """Google's text models on the Gemini key: same key, a separate quota."""
    from memory.config_manager import get_gemini_key, get_provider_config, load_api_keys
    from providers import registry
    if not str(get_gemini_key() or "").strip() or load_api_keys().get("local_only"):
        return None, ""
    pid = "openai_compat@gemini"
    cfg = dict(registry.defaults(pid))
    cfg.update(registry.catalog_entry(pid).get("values") or {})
    cfg.update({k: v for k, v in get_provider_config(pid).items() if v not in ("", None)})
    cfg.update(vision=True, log=log)        # every Gemini text model reads pictures
    return registry.build(pid, cfg), "Google's text model"


def _whisper_cached(name: str) -> bool:
    from pathlib import Path
    if not name:
        return False
    if Path(name).is_dir():
        return True
    try:
        from faster_whisper.utils import download_model
        download_model(name, local_files_only=True)
        return True
    except Exception:
        return False


def _find_stt(log: Callable[[str], None]) -> tuple[Any, str]:
    if find_spec("faster_whisper") is None:
        return None, ""
    from memory.config_manager import get_pipeline, get_provider_config
    from providers import registry
    pid = str(get_pipeline().get("stt") or "")
    cfg = get_provider_config(pid) if pid.startswith("whisper") else {}
    chosen = ""
    if str(cfg.get("backend") or "local") == "local":
        chosen = str(cfg.get("model") or "").strip()
    else:
        cfg = {}
    if chosen == "auto":
        try:
            from providers import stt_quality
            chosen = stt_quality.recommend_model()[0]
        except Exception:
            chosen = ""
    for name in dict.fromkeys([chosen, "small", "base", "distil-large-v3", "large-v3-turbo", "medium", "tiny"]):
        if name and _whisper_cached(name):
            use = {**cfg, "backend": "local", "model": name, "log": log}
            return registry.build("whisper@local", use), f"Whisper {name}"
    return None, ""


def _find_tts(log: Callable[[str], None], online: bool = False) -> tuple[Any, str]:
    from memory.config_manager import get_pipeline, get_provider_config
    from providers import registry, voice_match
    chosen = str(get_pipeline().get("tts") or "")
    order = [chosen] if chosen and (online or registry.catalog_entry(chosen).get("local")) else []
    for pid in order + ["piper@piper", "kokoro@kokoro", "system_tts@system"]:
        base = registry.split_id(pid)[0]
        try:
            cfg = get_provider_config(pid)
            if not cfg.get("voice"):
                cfg["voice"] = voice_match.pick(base)
            if base == "piper":
                from providers import tts_piper
                have = tts_piper.installed()
                if not have:
                    continue
                if cfg.get("voice") not in have:
                    cfg["voice"] = voice_match.pick("piper", have)
            elif base == "kokoro":
                from providers import tts_kokoro
                if not tts_kokoro.is_downloaded(str(cfg.get("model") or "int8")):
                    continue
            cfg["log"] = log
            return registry.build(pid, cfg), str(registry.catalog_entry(pid).get("label") or base)
        except Exception as e:
            print(f"[Offline] voice {pid} not usable: {type(e).__name__}: {str(e)[:100]}")
    return None, ""


def make_plan(log: Optional[Callable[[str], None]] = None, reason: str = "offline") -> Plan:
    """The best conversation this PC can hold without Gemini's voice. Never raises, always
    has a brain. `reason` "quota": the internet is still there to use.

    Blocking for a few seconds at worst: call it off the event loop."""
    from core import offline_brain
    log = log or (lambda _m: None)
    plan = Plan(reason=reason)
    online = reason == "quota"

    def look(finder, *a) -> tuple[Any, str]:
        try:
            return finder(log, *a)
        except Exception as e:
            print(f"[Offline] {finder}: {type(e).__name__}: {str(e)[:120]}")
            return None, ""
    forget_local()                      # what answered two minutes ago may not now
    plan.llm, plan.llm_label = look(local_llm)
    if online:
        text, label = look(_find_text_llm)
        if text is not None:
            plan.backup, local = plan.llm, plan.llm_label
            plan.llm, plan.llm_label = text, label + (f", then {local}" if local else "")
    plan.stt, plan.stt_label = look(_find_stt)
    plan.tts, plan.tts_label = look(_find_tts, True) if online else look(_find_tts)
    plan.has_model = plan.llm is not None
    if plan.llm is None:
        plan.llm, plan.llm_label = offline_brain.OfflineBrain(), "basic commands"
    return plan


def setup_is_local() -> bool:
    """MY OWN SETUP with every part on the user's own hardware: an outage changes nothing."""
    try:
        from memory.config_manager import get_pipeline, get_provider_config, get_provider_mode
        from providers import registry
        from providers.llm_openai import _is_own_hardware
        if get_provider_mode() != "pipeline":
            return False
        pipe = get_pipeline()
        if not _is_own_hardware(str(get_provider_config(pipe.get("llm") or "").get("base_url") or "")):
            return False
        return all(registry.catalog_entry(pipe[s]).get("local") for s in ("stt", "tts") if pipe.get(s))
    except Exception:
        return False
