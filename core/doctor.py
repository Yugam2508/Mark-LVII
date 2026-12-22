"""
core/doctor.py — the setup checklist: is this computer ready for Jarvis, and if
not, what exactly to do about it.

    python setup.py --check          (or: python -m core.doctor)
    Ctrl+K → "Setup checklist"       (the same list, in the window)

setup.py runs it by itself at the end, so a fresh install finishes with a list of
what's done and what's left instead of "Setup complete!" over a missing key.

Each check is quick, makes no changes and never needs the network except the
optional "updates" line. Each line is (status, name, detail, fix):
status is "ok", "todo" (works, but something worth doing) or "problem".
The plugins/self_check.py tool goes deeper (it really takes a screenshot, talks
to Notion, …); this one is about the install itself.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OK, TODO, PROBLEM = "ok", "todo", "problem"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

# import name -> what to tell the user it is for
_PACKAGES = {
    "PyQt6": "the window",
    "sounddevice": "the microphone and speakers",
    "numpy": "audio",
    "google.genai": "talking to Gemini",
    "psutil": "system gauges",
    "playwright": "browser automation",
}


def _config() -> dict:
    try:
        d = json.loads((REPO / "config" / "api_keys.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _python():
    v = sys.version_info[:2]
    if v < (3, 11):
        return PROBLEM, f"Python {v[0]}.{v[1]}", "Install Python 3.12 and run setup with it: py -3.12 setup.py"
    return OK, f"Python {v[0]}.{v[1]}", ""


def _packages():
    missing = []
    for mod, use in _PACKAGES.items():
        try:
            found = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(f"{mod} ({use})")
    if missing:
        return PROBLEM, "missing: " + ", ".join(missing), "Run: python setup.py"
    return OK, "all installed", ""


def _api_key():
    d = _config()
    prov = d.get("providers") if isinstance(d.get("providers"), dict) else {}
    if d.get("gemini_api_key"):
        k = str(d["gemini_api_key"])
        return OK, f"Gemini key saved (…{k[-4:]})", ""
    if d.get("local_only") or str(prov.get("mode") or "").lower() == "pipeline":
        return OK, "running without Gemini (local engine)", ""
    return PROBLEM, "no Gemini key yet", ("Start Jarvis (python main.py) and paste a free key "
                                          "from aistudio.google.com/apikey")


def _audio():
    try:
        import sounddevice as sd
        devs = sd.query_devices()
    except Exception as e:
        return TODO, f"couldn't list audio devices ({str(e)[:60]})", "Run: python setup.py"
    ins = [d for d in devs if d.get("max_input_channels", 0) > 0]
    outs = [d for d in devs if d.get("max_output_channels", 0) > 0]
    if not outs:
        return PROBLEM, "no speakers found", "Plug in speakers or headphones, then pick them in ⚙ → AUDIO DEVICES"
    if not ins:
        return TODO, f"{len(outs)} speaker(s), no microphone",  \
            ("Use a headset or webcam mic, or the phone as the mic: phone app → Protocols → "
             "'Desk mic · PC speakers'")
    return OK, f"{len(ins)} mic(s), {len(outs)} speaker(s)", ""


def _git():
    if shutil.which("git") is None:
        return PROBLEM, "git is not installed", "Install Git for Windows (git-scm.com), then reopen PowerShell"
    if not (REPO / ".git").exists():
        return TODO, "this folder was not cloned with git", \
            "Self-update needs a git clone: git clone https://github.com/Yugam2508/Mark-LVII jarvis"
    return OK, "git clone — self-update works", ""


def _updates(network: bool):
    if not network or shutil.which("git") is None or not (REPO / ".git").exists():
        return None
    try:
        f = subprocess.run(["git", "-C", str(REPO), "fetch", "--quiet", "origin", "main"],
                           capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW)
        if f.returncode != 0:
            return TODO, "couldn't reach GitHub", "Check the internet connection"
        n = subprocess.run(["git", "-C", str(REPO), "rev-list", "--count", "HEAD..origin/main"],
                           capture_output=True, text=True, timeout=15, creationflags=_NO_WINDOW)
        behind = int((n.stdout or "0").strip() or 0)
    except Exception as e:
        return TODO, f"couldn't check ({str(e)[:60]})", ""
    if behind:
        return TODO, f"{behind} update(s) waiting", 'Say "update yourself", or Ctrl+K → Update Jarvis now'
    return OK, "up to date", ""


def _sync():
    d = _config()
    plug = d.get("plugin_config") if isinstance(d.get("plugin_config"), dict) else {}
    cfg = plug.get("device_sync") if isinstance(plug.get("device_sync"), dict) else {}
    if cfg.get("enabled"):
        return OK, "memory & settings sync is on", ""
    return TODO, "this computer doesn't share memory with your other PC", \
        "python jarvis_sync.py connect https://github.com/Yugam2508/Mark-LVII.git --allow-public"


def _hub():
    """Only for a computer that is the always-on hub, or a client of one (core/hub_role.py)."""
    from core import hub_check, hub_role
    if hub_role.other():
        name = hub_role.other().get("name") or "another PC"
        if hub_role.reachable(refresh=True):
            return OK, f"{name} is the hub, and it answers", ""
        return TODO, f"{name} is the hub, but it doesn't answer", "Is it on, with Tailscale connected on both?"
    if not hub_role.is_hub():
        return None
    found = hub_check.problems()
    if not found:
        return OK, "ready to be left on", ""
    return TODO, "; ".join(w for w, _ in found), "; ".join(dict.fromkeys(f for _, f in found))


def _playwright():
    try:
        out = subprocess.run([sys.executable, "-m", "playwright", "install", "--dry-run", "chromium"],
                             capture_output=True, text=True, timeout=30, creationflags=_NO_WINDOW)
        text = out.stdout or ""
    except Exception:
        return None
    for line in text.splitlines():
        if "Install location:" in line:
            loc = Path(line.split("Install location:", 1)[1].strip())
            if loc.exists():
                return OK, "browser for web automation installed", ""
            return TODO, "browser for web automation not installed", \
                f"{Path(sys.executable).name} -m playwright install chromium"
    return None


def _shortcut():
    if sys.platform != "win32":
        return None
    import os
    home = Path(os.environ.get("USERPROFILE", ""))
    found = False
    for desk in (home / "Desktop", home / "OneDrive" / "Desktop"):
        try:
            names = [p.name.lower().replace(".", "") for p in desk.glob("*.lnk")]
        except OSError:
            names = []
        if any("jarvis" in n for n in names):
            found = True
    if found:
        return OK, "desktop shortcut exists", ""
    return TODO, "no desktop shortcut", "⚙ → CREATE DESKTOP SHORTCUT (or Ctrl+K → Desktop shortcut)"


def _crashes():
    """Crash reports from the last week (core/crash_guard.py)."""
    try:
        from core import crash_guard
        week = __import__("time").time() - 7 * 86400
        recent = [p for p in crash_guard.reports() if p.stat().st_mtime > week]
    except Exception:
        return None
    if not recent:
        return OK, "no crashes in the last week", ""
    return TODO, f"{len(recent)} crash(es) this week; newest: {crash_guard.summary(recent[-1])[:120]}", \
        "python -m core.crash_guard bundle  → paste the file into Claude Code"


CHECKS = [
    ("Python", lambda net: _python()),
    ("Packages", lambda net: _packages()),
    ("Gemini key", lambda net: _api_key()),
    ("Mic & speakers", lambda net: _audio()),
    ("Self-update", lambda net: _git()),
    ("Updates", _updates),
    ("Device sync", lambda net: _sync()),
    ("Always-on hub", lambda net: _hub()),
    ("Web automation", lambda net: _playwright()),
    ("Desktop shortcut", lambda net: _shortcut()),
    ("Crashes", lambda net: _crashes()),
]


def run_checks(network: bool = True) -> list[tuple[str, str, str, str]]:
    out = []
    for name, fn in CHECKS:
        try:
            r = fn(network)
        except Exception as e:
            r = (TODO, f"couldn't check ({str(e)[:60]})", "")
        if r is None:
            continue
        status, detail, fix = r
        out.append((status, name, detail, fix))
    return out


def summary(results) -> str:
    bad = sum(1 for r in results if r[0] == PROBLEM)
    todo = sum(1 for r in results if r[0] == TODO)
    if not bad and not todo:
        return "Everything is set up."
    parts = []
    if bad:
        parts.append(f"{bad} thing{'s' if bad != 1 else ''} to fix")
    if todo:
        parts.append(f"{todo} optional step{'s' if todo != 1 else ''}")
    return " and ".join(parts) + "."


def print_report(network: bool = True) -> int:
    marks = {OK: "✅", TODO: "➖", PROBLEM: "❌"}
    results = run_checks(network)
    print("\n── Jarvis setup checklist " + "─" * 30)
    for status, name, detail, fix in results:
        print(f" {marks[status]} {name:<17} {detail}")
        if fix and status != OK:
            print(f"      → {fix}")
    print(" " + summary(results))
    return 1 if any(r[0] == PROBLEM for r in results) else 0


if __name__ == "__main__":
    for _s in ("stdout", "stderr"):
        try:
            getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    sys.exit(print_report(network="--offline" not in sys.argv))
