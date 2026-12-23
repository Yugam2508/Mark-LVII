"""
core/local_setup.py — a local model that suits this PC, set up without a terminal.

Before this, running a model at home meant: install Ollama, know which of a few hundred
models fits the graphics card, type its name into PowerShell. Now "get ready to work
offline" (plugins/offline_mode.py) does it:

    hardware()   graphics memory, RAM, free disk
    choose()     the model that fits them, with its download size
    set_up()     install Ollama (winget), start it, download the model with progress,
                 then make it call a tool once: a model that cannot is reported as such

Nothing here runs on its own except `start_ollama()`, which starts an Ollama that is
already installed when Jarvis needs it (core/offline.py). The model is not written into the
settings: those follow the user to other PCs, and another PC has another graphics card.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

ROOT_URL = "http://127.0.0.1:11434"
WINDOWS = sys.platform.startswith("win")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class Hardware:
    vram_gb: float = 0.0        # the largest graphics card's own memory
    gpu: str = ""
    ram_gb: float = 0.0
    free_gb: float = 0.0        # on the disk the models go to


@dataclass(frozen=True)
class Choice:
    model: str
    download_gb: float
    context: int                # tokens it is asked to read at once
    why: str


# Best first: (graphics memory it needs, model, download in GB, context).
# Sizes from the Ollama library, December 2026. One family on purpose: qwen3.5 takes
# tools and pictures at every size, and its memory for a long prompt is small (about
# 0.5 GB for 16k tokens). What it needs is the download plus that plus about 1 GB.
_ON_GPU = (
    (22.0, "qwen3.5:27b", 17.0, 16384),
    (9.5, "qwen3.5:9b", 6.6, 16384),
    (5.5, "qwen3.5:4b", 3.4, 16384),
    (3.8, "qwen3.5:2b", 2.7, 8192),
)
# Without a graphics card the time goes into reading the prompt: qwen3.5:2b read about 160
# tokens a second on four cores, some 15 seconds for a command that needs another tool.
# The 4b would take twice that, whatever the RAM, for few more commands right.
_ON_CPU = (
    (7.5, "qwen3.5:2b", 2.7, 8192),
)
EMBEDDER_GB = 0.34       # memory/semantic.OLLAMA_MODEL


# ── what this PC has ──────────────────────────────────────────────────────────

def _nvidia() -> tuple[float, str]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return 0.0, ""
    try:
        r = subprocess.run([exe, "--query-gpu=memory.total,name", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return 0.0, ""
    return _parse_smi(r.stdout)


def _parse_smi(text: str) -> tuple[float, str]:
    best = (0.0, "")
    for line in (text or "").splitlines():
        mb, _, name = line.partition(",")
        try:
            best = max(best, (round(float(mb) / 1024, 1), name.strip()))
        except ValueError:
            continue
    return best


def _windows_gpu() -> tuple[float, str]:
    """AMD and Intel cards: Windows keeps the memory size with the driver. (The usual WMI
    field is 32 bits wide and says 4 GB for everything larger.)"""
    if not WINDOWS:
        return 0.0, ""
    import winreg
    best = (0.0, "")
    root = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for i in range(8):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{root}\{i:04d}") as k:
                size = winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0]
                name = str(winreg.QueryValueEx(k, "DriverDesc")[0])
            best = max(best, (round(int(size) / 2 ** 30, 1), name))
        except (OSError, TypeError, ValueError):
            continue
    return best


def models_folder() -> Path:
    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def hardware() -> Hardware:
    ram = free = 0.0
    try:
        import psutil
        ram = round(psutil.virtual_memory().total / 2 ** 30, 1)
    except Exception:
        pass
    folder = models_folder()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = round(shutil.disk_usage(folder).free / 2 ** 30, 1)
    except OSError:
        pass
    vram, gpu = _nvidia()
    if not vram:
        vram, gpu = _windows_gpu()
    if not vram and sys.platform == "darwin" and os.uname().machine == "arm64":
        vram, gpu = round(ram * 0.65, 1), "Apple graphics"      # shared with the system
    return Hardware(vram, gpu, ram, free)


_hw: Optional[Hardware] = None


def known_hardware() -> Hardware:
    """`hardware()`, measured once per run. Free disk space may be out of date."""
    global _hw
    if _hw is None:
        _hw = hardware()
    return _hw


# ── what suits it ─────────────────────────────────────────────────────────────

def choose(hw: Hardware) -> Optional[Choice]:
    """The best model this PC can run at talking speed, or None when nothing sensible fits."""
    for need, model, size, ctx in _ON_GPU:
        if hw.vram_gb >= need:
            return Choice(model, size, ctx, f"fits the {hw.gpu or 'graphics card'} ({hw.vram_gb:g} GB)")
    for need, model, size, ctx in _ON_CPU:
        if hw.ram_gb >= need:
            return Choice(model, size, ctx, f"runs on the processor ({hw.ram_gb:g} GB of memory), slower to answer")
    return None


def fits(size_gb: float, hw: Hardware) -> bool:
    """Whether an installed model of this size runs well here, not just at all."""
    if hw.vram_gb >= 3.8:
        return size_gb + 1.2 <= hw.vram_gb
    return size_gb <= max(2.8, hw.ram_gb * 0.23)


_FAMILIES = ("qwen3.5", "qwen3", "granite4", "gemma4", "ministral-3", "mistral", "llama3", "gemma", "phi4")


def pick_installed(models: list[dict], hw: Hardware) -> str:
    """The best chat model out of what Ollama already has: one that fits, then the family,
    then the larger. `models` are rows of /api/tags. '' when none can hold a conversation."""
    rows = []
    for m in models:
        name = str(m.get("name") or m.get("model") or "")
        low = name.lower()
        if not name or low.startswith("jarvis-") or m.get("remote_host") or "cloud" in low.partition(":")[2] \
                or any(w in low for w in ("embed", "bge-", "minilm", "rerank", "ocr", "guard")):
            continue
        try:
            size = float(m.get("size") or 0) / 1e9
        except (TypeError, ValueError):
            size = 0.0
        rank = next((i for i, f in enumerate(_FAMILIES) if low.split("/")[-1].startswith(f)), len(_FAMILIES))
        ok = fits(size, hw)
        # What does not fit is last, and there the smallest is the least bad.
        rows.append((not ok, rank if ok else 0, -size if ok else size, name))
    return min(rows)[3] if rows else ""


# ── Ollama itself ─────────────────────────────────────────────────────────────

def _client(timeout: float):
    import httpx
    return httpx.Client(timeout=timeout, trust_env=False)      # a system-wide proxy cannot reach this PC


def running() -> bool:
    try:
        with _client(1.5) as c:
            return c.get(f"{ROOT_URL}/api/version").status_code == 200
    except Exception:
        return False


def installed_models() -> list[dict]:
    with _client(4.0) as c:
        r = c.get(f"{ROOT_URL}/api/tags")
        r.raise_for_status()
        return list(r.json().get("models") or [])


def ollama_path() -> str:
    found = shutil.which("ollama")
    if found:
        return found
    if WINDOWS:                         # just installed: PATH is only read when a program starts
        exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        if exe.is_file():
            return str(exe)
    elif sys.platform == "darwin" and Path("/Applications/Ollama.app").exists():
        return "/Applications/Ollama.app/Contents/Resources/ollama"
    return ""


_start_lock = threading.Lock()


def start_ollama(wait: float = 15.0) -> bool:
    """Start an installed Ollama that is not running. True when it answers."""
    with _start_lock:
        if running():
            return True
        exe = ollama_path()
        if not exe:
            return False
        kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if WINDOWS:
            kw["creationflags"] = _NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kw["start_new_session"] = True      # it outlives Jarvis, like the tray app does
        try:
            subprocess.Popen([exe, "serve"], **kw)
        except OSError as e:
            print(f"[LocalModel] Ollama did not start: {e}")
            return False
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if running():
                print("[LocalModel] started Ollama")
                return True
            time.sleep(0.4)
        print(f"[LocalModel] Ollama was started but did not answer within {wait:g} s")
        return False


def install_ollama() -> str:
    """'' when it is installed, else what went wrong. Windows only; no administrator needed."""
    if ollama_path():
        return ""
    if not WINDOWS:
        return "install Ollama from ollama.com/download first"
    if not shutil.which("winget"):
        return "winget is missing on this PC, so install Ollama from ollama.com/download"
    try:
        r = subprocess.run(["winget", "install", "--id", "Ollama.Ollama", "-e", "--silent",
                            "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=1800, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "the Ollama installer took longer than 30 minutes"
    except OSError as e:
        return f"winget did not start: {e}"
    if ollama_path():
        return ""
    lines = [ln.strip() for ln in (r.stdout or r.stderr or "").splitlines() if len(ln.strip()) > 3]
    return f"the Ollama installer failed: {lines[-1][:160] if lines else f'code {r.returncode}'}"


def pull(model: str, progress: Callable[[int], None] = lambda _p: None) -> str:
    """Download a model. '' when done, else the reason. A download that was cut off is
    carried on where it stopped, so a dropped connection is tried again a few times."""
    problem = ""
    for attempt in range(4):
        if attempt:
            time.sleep(5 * attempt)
        try:
            with _client(120.0) as c, c.stream("POST", f"{ROOT_URL}/api/pull", json={"model": model}) as r:
                if r.status_code >= 400:
                    r.read()
                    return f"Ollama refused {model}: {r.text[:160]}"
                sizes: dict[str, tuple[int, int]] = {}
                shown = -1
                for line in r.iter_lines():
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if row.get("error"):
                        problem = str(row["error"])[:200]
                        break
                    if row.get("status") == "success":
                        return ""
                    if row.get("total"):
                        sizes[str(row.get("digest"))] = (int(row.get("completed") or 0), int(row["total"]))
                        total = sum(t for _, t in sizes.values())
                        now = int(100 * sum(d for d, _ in sizes.values()) / total)
                        if now > shown:
                            shown = now
                            progress(now)
                else:
                    problem = "the download stopped early"
        except Exception as e:
            problem = f"{type(e).__name__}: {str(e)[:160]}"
        if "file does not exist" in problem or "requires a newer version" in problem:
            break
    return problem


# ── does it work? ─────────────────────────────────────────────────────────────

_TRIAL_TOOLS = [
    {"name": "open_app", "description": "Opens an application on this computer.", "parameters": {
        "type": "OBJECT", "properties": {"app_name": {"type": "STRING"}}, "required": ["app_name"]}},
    {"name": "set_volume", "description": "Sets the sound volume.", "parameters": {
        "type": "OBJECT", "properties": {"percent": {"type": "INTEGER"}}, "required": ["percent"]}},
]


def try_out(llm) -> tuple[bool, float]:
    """(does it call a tool properly, seconds that took). Raises when it cannot answer at all."""
    from providers import schema
    from providers.tool_choice import repair
    ask = [{"role": "system", "content": "You control this computer with your tools."}]
    llm.complete(ask + [{"role": "user", "content": "hi"}], timeout=300.0)      # loads it; not counted
    t0 = time.monotonic()
    _text, calls = llm.complete(ask + [{"role": "user", "content": "Set the volume to 30 percent."}],
                                schema.to_openai(_TRIAL_TOOLS), timeout=180.0)
    took = time.monotonic() - t0
    if not calls:
        return False, took
    name, args, problem = repair(calls[0].name, calls[0].args, {d["name"]: d for d in _TRIAL_TOOLS})
    return (name == "set_volume" and args.get("percent") == 30 and not problem), took


def get_embedder(progress: Callable[[str], None] = lambda _t: None) -> str:
    """The small model that finds files and memories by meaning (memory/semantic.py). '' when it is there."""
    from memory import semantic
    if any("embeddinggemma" in str(m.get("name")) for m in installed_models()):
        return ""
    progress(f"Downloading the search model, {EMBEDDER_GB:g} GB")
    problem = pull(semantic.OLLAMA_MODEL, lambda p: progress(f"Downloading the search model, {EMBEDDER_GB:g} GB: {p}%"))
    if not problem:
        semantic.retry()
    return problem


def set_up(progress: Callable[[str], None] = lambda _t: None) -> tuple[bool, str]:
    """Everything, start to finish: (worked, one sentence for the user). Takes minutes;
    run it on a thread. Safe to run again: what is there already is kept."""
    hw = hardware()
    best = choose(hw)
    if best is None:
        return False, (f"this PC has {hw.ram_gb:g} GB of memory and no suitable graphics card, too little for a "
                       "local model, so only basic commands work offline")
    if not ollama_path() and not running():
        progress("Installing Ollama")
        problem = install_ollama()
        if problem:
            return False, problem
    if not start_ollama(30.0):
        return False, "Ollama is installed but does not start; open it from the Start menu and ask again"
    have = installed_models()
    model = pick_installed(have, hw)
    size = next((float(m.get("size") or 0) / 1e9 for m in have if m.get("name") == model), 0.0)
    if not model or not fits(size, hw):
        if hw.free_gb and hw.free_gb < best.download_gb + 3:
            return False, (f"{best.model} needs {best.download_gb:g} GB and the disk has {hw.free_gb:g} GB free; "
                           "make some room and ask again")
        progress(f"Downloading {best.model}, {best.download_gb:g} GB")
        problem = pull(best.model, lambda p: progress(f"Downloading {best.model}, {best.download_gb:g} GB: {p}%"))
        if problem:
            return False, f"the download of {best.model} failed: {problem}. Ask again to carry on where it stopped"
        model = best.model
    progress(f"Trying {model}")
    from core import offline
    offline.forget_local()
    llm, _label = offline.local_llm()
    if llm is None:
        return False, f"{model} is downloaded but did not answer"
    try:
        works, took = try_out(llm)
    except Exception as e:
        return False, f"{model} is downloaded but failed its first question: {str(e)[:140]}"
    if not works:
        return True, f"{llm.model} answers, but got a simple command wrong, so expect mistakes offline"
    slow = f" It is slow on this PC, about {took:.0f} seconds for a command." if took > 8 else ""
    return True, f"{llm.model} is ready and takes over when the internet or the Gemini quota runs out.{slow}"
