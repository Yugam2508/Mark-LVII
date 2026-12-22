"""
core/offline.py — what Jarvis does when the internet is gone.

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
    "arxiv_watch", "paper_finder", "lit_review", "reference_check", "cab_fares",
    "travel_advisor", "deep_think", "game_updater", "manage_monitor", "wallpaper_daily",
    "dev_agent",
})

_lock = threading.Lock()
_state = {"down": False, "at": 0.0, "since": 0.0, "forced": False}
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


def _pick_model(names: list[str]) -> str:
    """A chat model out of what Ollama has. Embedding models cannot hold a conversation."""
    chat = [n for n in names if not any(w in n.lower() for w in ("embed", "bge-", "minilm", "rerank"))]
    for want in ("qwen3", "granite4", "llama3", "mistral", "gemma"):
        hit = next((n for n in chat if n.lower().startswith(want)), "")
        if hit:
            return hit
    return chat[0] if chat else ""


def _find_llm(log: Callable[[str], None]) -> tuple[Any, str]:
    from providers import registry
    from memory.config_manager import get_provider_config
    for pid in _local_llm_ids():
        try:
            cfg = get_provider_config(pid)
            cfg["log"] = log
            llm = registry.build(pid, cfg)
            names = llm.models(timeout=2.5)
            if not names or any(n == llm.model or n.split(":")[0] == llm.model for n in names):
                return llm, f"{llm.model} on this network"
            log(f"SYS: offline: {pid} is running but does not have {llm.model}.")
        except Exception as e:
            print(f"[Offline] {pid} not usable: {type(e).__name__}: {str(e)[:100]}")
    try:                                # an Ollama that was installed but never chosen
        cfg = dict(registry.defaults("openai_compat@ollama"))
        cfg.update(registry.catalog_entry("openai_compat@ollama").get("values") or {})
        cfg["log"] = log
        found = _pick_model(registry.build("openai_compat@ollama", cfg).models(timeout=1.5))
        if found:
            cfg["model"] = found
            return registry.build("openai_compat@ollama", cfg), f"{found} (Ollama)"
    except Exception as e:
        print(f"[Offline] no Ollama: {type(e).__name__}")
    return None, ""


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


def _find_tts(log: Callable[[str], None]) -> tuple[Any, str]:
    from memory.config_manager import get_pipeline, get_provider_config
    from providers import registry
    chosen = str(get_pipeline().get("tts") or "")
    order = [chosen] if chosen and registry.catalog_entry(chosen).get("local") else []
    for pid in order + ["piper@piper", "kokoro@kokoro", "system_tts@system"]:
        base = registry.split_id(pid)[0]
        try:
            cfg = get_provider_config(pid)
            if base == "piper":
                from providers import tts_piper
                have = tts_piper.installed()
                if not have:
                    continue
                if cfg.get("voice") not in have:
                    cfg["voice"] = next((v for v in have if v.startswith("en")), have[0])
            elif base == "kokoro":
                from providers import tts_kokoro
                if not tts_kokoro.is_downloaded(str(cfg.get("model") or "int8")):
                    continue
            cfg["log"] = log
            return registry.build(pid, cfg), str(registry.catalog_entry(pid).get("label") or base)
        except Exception as e:
            print(f"[Offline] voice {pid} not usable: {type(e).__name__}: {str(e)[:100]}")
    return None, ""


def make_plan(log: Optional[Callable[[str], None]] = None) -> Plan:
    """The best conversation this PC can hold by itself. Never raises, always has a brain.

    Blocking for a few seconds at worst: call it off the event loop."""
    from core import offline_brain
    log = log or (lambda _m: None)
    plan = Plan()
    for slot, finder in (("llm", _find_llm), ("stt", _find_stt), ("tts", _find_tts)):
        try:
            part, label = finder(log)
        except Exception as e:
            print(f"[Offline] {slot}: {type(e).__name__}: {str(e)[:120]}")
            part, label = None, ""
        setattr(plan, slot, part)
        setattr(plan, slot + "_label", label)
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
