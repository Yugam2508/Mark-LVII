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
import os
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


def _version():
    from core import edition
    return OK, f"Mark {edition.MARK} ({edition.MARK_NUMBER}), {edition.DATE}", ""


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


def _onedrive_roots() -> list[Path]:
    seen, out = set(), []
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        v = os.environ.get(var)
        if v and v not in seen:
            seen.add(v)
            out.append(Path(v))
    return out


def memory_is_fresh() -> bool:
    """True when Jarvis knows next to nothing yet: a new install, or one that lost its memory."""
    try:
        from memory import memory_manager
        mem = memory_manager.load_memory()
    except Exception:
        return False
    return sum(len(v) for v in mem.values() if isinstance(v, dict)) < 3


def data_sources() -> dict:
    """Copies of Jarvis's memory this PC can see: daily backups (plugins/backup.py) and the
    OneDrive sync folder (plugins/device_sync.py). Looks only; creates and changes nothing."""
    cfg = _config()
    plug = cfg.get("plugin_config") if isinstance(cfg.get("plugin_config"), dict) else {}
    own = plug.get("backup") if isinstance(plug.get("backup"), dict) else {}
    folders = []
    if str(own.get("folder") or "").strip():
        folders.append(Path(os.path.expandvars(str(own["folder"]).strip())).expanduser())
    folders += [r / "JARVIS Backups" for r in _onedrive_roots()]
    folders.append(Path.home() / "JARVIS Backups")
    zips = {}
    for f in folders:
        try:
            for z in [*f.glob("jarvis-backup-*.zip"), *f.glob("jarvis-backup-*.enc")]:
                zips[str(z)] = z.stat().st_mtime
        except OSError:
            continue
    newest_first = sorted(zips, key=zips.get, reverse=True)
    sync_folder = None
    for r in _onedrive_roots():
        try:
            d = r / "JARVIS Sync"
            if d.is_dir() and any(d.iterdir()):
                sync_folder = d
                break
        except OSError:
            continue
    return {"backups": [Path(p) for p in newest_first], "sync_folder": sync_folder}


def _sync():
    d = _config()
    plug = d.get("plugin_config") if isinstance(d.get("plugin_config"), dict) else {}
    cfg = plug.get("device_sync") if isinstance(plug.get("device_sync"), dict) else {}
    if cfg.get("enabled"):
        return OK, "memory & settings sync is on", ""
    if memory_is_fresh():                       # a new PC: say which copy of "you" it can already see
        src = data_sources()
        if src["sync_folder"]:
            return TODO, "Jarvis doesn't know you yet, but your other PC's sync folder is here", \
                "Ctrl+K → Plugin settings → Device sync: choose folder, switch on, TEST & SYNC NOW"
        if src["backups"]:
            newest = src["backups"][0]
            return TODO, f"Jarvis doesn't know you yet, but {len(src['backups'])} backup(s) are here " \
                         f"(newest {newest.name})", \
                'Say "restore Jarvis from the backup" (it asks first). An encrypted one needs your sync passphrase: ' \
                'python jarvis_sync.py restore --everything'
        return TODO, "Jarvis doesn't know you yet and no copy from another PC is visible here", \
            "Ctrl+K → Bring Jarvis over, with the sync passphrase from your other PC. Never synced that one? " \
            "Run there first: python jarvis_sync.py connect https://github.com/Yugam2508/Mark-LVII.git --allow-public"
    return TODO, "this computer doesn't share memory with your other PC", \
        "Ctrl+K → Bring Jarvis over, or: python jarvis_sync.py connect " \
        "https://github.com/Yugam2508/Mark-LVII.git --allow-public"


def _old_copies():
    """Readable memory left in the history of the data repository, from before it was encrypted."""
    cfg = _config().get("plugin_config")
    cfg = (cfg or {}).get("device_sync") if isinstance(cfg, dict) else None
    if not isinstance(cfg, dict) or not cfg.get("enabled") or not cfg.get("remote") or not cfg.get("passphrase"):
        return None
    from core import gitsync
    folder = Path(os.path.expandvars(str(cfg.get("folder") or Path.home() / "JARVIS Data"))).expanduser()
    if not (folder / ".git").exists():
        return None
    if not gitsync.DataRepo(folder, str(cfg["remote"]), str(cfg.get("branch") or "main")).readable_history():
        return OK, "nothing readable in the shared history", ""
    return TODO, "older versions of your memory are still readable in the data repository", \
        "Close Jarvis on every PC, then run: python jarvis_sync.py scrub-history (it keeps an encrypted copy here, asks first, and can't be undone)"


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
    ("Version", lambda net: _version()),
    ("Python", lambda net: _python()),
    ("Packages", lambda net: _packages()),
    ("Gemini key", lambda net: _api_key()),
    ("Mic & speakers", lambda net: _audio()),
    ("Self-update", lambda net: _git()),
    ("Updates", _updates),
    ("Device sync", lambda net: _sync()),
    ("Old sync copies", lambda net: _old_copies()),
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
