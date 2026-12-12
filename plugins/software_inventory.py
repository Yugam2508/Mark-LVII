"""
plugins/software_inventory.py — what is installed on this PC, which version, how big, and since when.

    "What did I install this week?"                  action=recent   days=7
    "Is Python installed? Which version?"            action=find     name=python
    "What version of Chrome do I have?"              action=find     name=chrome
    "How big is Steam?"                              action=find     name=steam
    "List my biggest programs"                       action=biggest
    "What's installed from Microsoft?"               action=by_publisher  publisher=microsoft
    "How many programs do I have?"                   action=count

Reads the Windows "Uninstall" registry keys (machine, 32-bit-on-64-bit and current user) with winreg. Install
date comes from InstallDate, or the key's last-write time when the program did not record one. System components
and update sub-entries are skipped. Developer tools that do not register themselves (python, node, git, java,
julia, code) are also asked directly with `<tool> --version` when looked up by name.

This plugin only LOOKS. Installing or uninstalling is plugins/system_tools.py (winget).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import shutil
import subprocess
import sys

from core import outcome

WINDOWS = sys.platform.startswith("win")

UNINSTALL_KEYS = [
    ("HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("HKCU", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
]
DEV_TOOLS = {
    "python": ["python", "py"], "node": ["node"], "nodejs": ["node"], "git": ["git"], "java": ["java"],
    "julia": ["julia"], "code": ["code"], "vscode": ["code"],
}
_FILETIME_EPOCH = dt.datetime(1601, 1, 1)


# ---------- pure logic ----------

def parse_install_date(value) -> dt.date | None:
    """'20240315' -> date. Anything else (empty, 0, garbage, impossible date) -> None."""
    try:
        s = str(value).strip()
        if not re.fullmatch(r"\d{8}", s):
            return None
        d = dt.datetime.strptime(s, "%Y%m%d").date()
        return d if d.year >= 1990 else None
    except Exception:
        return None


def filetime_to_date(ticks) -> dt.date | None:
    """Windows FILETIME (100-ns ticks since 1601) -> date."""
    try:
        t = int(ticks)
        if t <= 0:
            return None
        return (_FILETIME_EPOCH + dt.timedelta(microseconds=t // 10)).date()
    except Exception:
        return None


def clean_entry(raw: dict) -> dict | None:
    """One raw registry dict -> entry, or None when it should not be listed."""
    name = str(raw.get("DisplayName") or "").strip()
    if not name:
        return None
    if raw.get("SystemComponent") in (1, "1"):
        return None
    if str(raw.get("ParentKeyName") or "").strip():
        return None
    date = parse_install_date(raw.get("InstallDate")) or filetime_to_date(raw.get("_last_write"))
    try:
        size = int(raw.get("EstimatedSize") or 0)
    except Exception:
        size = 0
    return {
        "name": name,
        "version": str(raw.get("DisplayVersion") or "").strip(),
        "publisher": str(raw.get("Publisher") or "").strip(),
        "date": date,
        "size_kb": max(size, 0),
    }


def dedupe(entries: list[dict]) -> list[dict]:
    """Same name+version (case-insensitive) listed in several hives: keep the first, fill gaps from the rest."""
    seen: dict[tuple, dict] = {}
    for e in entries:
        key = (e["name"].lower(), e["version"].lower())
        if key not in seen:
            seen[key] = dict(e)
            continue
        keep = seen[key]
        for f in ("publisher", "date"):
            if not keep.get(f) and e.get(f):
                keep[f] = e[f]
        keep["size_kb"] = max(keep["size_kb"], e["size_kb"])
    return list(seen.values())


def build_inventory(raws: list[dict]) -> list[dict]:
    return dedupe([e for e in (clean_entry(r) for r in raws) if e])


def name_score(query: str, name: str) -> float:
    """0..1 — how well `query` names `name`. Substring and word-prefix beat fuzzy."""
    q, n = query.lower().strip(), name.lower()
    if not q:
        return 0.0
    if q == n:
        return 1.0
    words = re.findall(r"[a-z0-9]+", n)
    if q in n:
        return 0.9 if any(w.startswith(q) for w in words) else 0.8
    best = max([difflib.SequenceMatcher(None, q, w).ratio() for w in words] or [0.0])
    return best * 0.75 if best >= 0.75 else 0.0


def find_matches(entries: list[dict], query: str, limit: int = 5) -> list[dict]:
    scored = [(name_score(query, e["name"]), e) for e in entries]
    scored = [(s, e) for s, e in scored if s >= 0.5]
    scored.sort(key=lambda x: (-x[0], x[1]["name"].lower()))
    return [e for _, e in scored[:limit]]


def recent_entries(entries: list[dict], days: int, today: dt.date | None = None) -> list[dict]:
    today = today or dt.date.today()
    cutoff = today - dt.timedelta(days=max(days, 0))
    out = [e for e in entries if e["date"] and e["date"] >= cutoff]
    return sorted(out, key=lambda e: e["date"], reverse=True)


def biggest_entries(entries: list[dict], n: int = 10) -> list[dict]:
    return sorted([e for e in entries if e["size_kb"] > 0], key=lambda e: -e["size_kb"])[:n]


def by_publisher(entries: list[dict], publisher: str) -> list[dict]:
    p = publisher.lower().strip()
    if not p:
        return []
    return sorted([e for e in entries if p in e["publisher"].lower()], key=lambda e: e["name"].lower())


def fmt_size(kb: int) -> str:
    if kb <= 0:
        return "size unknown"
    if kb >= 1024 * 1024:
        return f"{kb / 1024 / 1024:.1f} GB"
    if kb >= 1024:
        return f"{kb / 1024:.0f} MB"
    return f"{kb} KB"


def fmt_entry(e: dict) -> str:
    parts = [e["name"]]
    if e["version"]:
        parts.append(f"v{e['version']}")
    if e["publisher"]:
        parts.append(f"by {e['publisher']}")
    parts.append(f"installed {e['date'].isoformat() if e['date'] else 'date unknown'}")
    parts.append(fmt_size(e["size_kb"]))
    return " | ".join(parts)


def parse_tool_version(text: str) -> str:
    """'Python 3.12.4' / 'git version 2.45.1.windows.1' / 'v20.11.0' -> the version number."""
    m = re.search(r"\d+(?:\.\d+)+", text or "")
    return m.group(0) if m else ""


def tool_candidates(name: str) -> list[str]:
    n = name.lower().strip()
    for key, cmds in DEV_TOOLS.items():
        if key == n or key in n.split():
            return cmds
    return []


# ---------- Windows ----------

def read_registry() -> list[dict]:
    import winreg
    raws: list[dict] = []
    hives = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}
    for hive, path in UNINSTALL_KEYS:
        try:
            root = winreg.OpenKey(hives[hive], path)
        except OSError:
            continue
        with root:
            count = winreg.QueryInfoKey(root)[0]
            for i in range(count):
                try:
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub) as k:
                        raw = {"_last_write": winreg.QueryInfoKey(k)[2]}
                        for field in ("DisplayName", "DisplayVersion", "Publisher", "InstallDate",
                                      "EstimatedSize", "SystemComponent", "ParentKeyName"):
                            try:
                                raw[field] = winreg.QueryValueEx(k, field)[0]
                            except OSError:
                                pass
                        raws.append(raw)
                except OSError:
                    continue
    return raws


def tool_version(name: str) -> tuple[str, str] | None:
    """(command, version) for a developer tool found on PATH, else None."""
    for cmd in tool_candidates(name):
        exe = shutil.which(cmd)
        if not exe:
            continue
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=3,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            v = parse_tool_version((r.stdout or "") + " " + (r.stderr or ""))
            if v:
                return cmd, v
        except Exception:
            continue
    return None


# ---------- plugin ----------

PLUGIN = {
    "name": "software_inventory",
    "description": (
        "What software is installed on this PC (read from the Windows registry): what was installed recently "
        "('what did I install this week?'), whether a program is installed and its version/publisher/install "
        "date/size ('is Python installed?', 'what version of Chrome?', 'how big is Steam?'), the biggest "
        "programs, everything from one publisher, or a count. Developer tools (python, node, git, java, julia, "
        "code) are also checked directly by version. Only looks things up: installing or uninstalling programs "
        "is the system_tools plugin (winget), not this one."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["recent", "find", "biggest", "by_publisher", "count"]},
            "name": {"type": "STRING", "description": "Program name for find ('chrome', 'python')"},
            "publisher": {"type": "STRING", "description": "Publisher for by_publisher ('microsoft')"},
            "days": {"type": "INTEGER", "description": "recent: how many days back (default 7)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Installed programs: recent / find version / biggest / by publisher / count (lookup only).",
}


def _show(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _list_result(player, title: str, action: str, items: list[dict]) -> str:
    text = "\n".join(f"{i}. {fmt_entry(e)}" for i, e in enumerate(items, 1))
    _show(player, title, text)
    return outcome.done(action, count=len(items)) + "\n" + outcome.untrusted("installed software", text)


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "count")
    try:
        if not WINDOWS:
            return outcome.failed(f"software_{action}", "only works on Windows")
        entries = build_inventory(read_registry())
        if action == "count":
            return outcome.done("software_count", count=len(entries))
        if action == "recent":
            try:
                days = int(parameters.get("days") or 7)
            except Exception:
                days = 7
            items = recent_entries(entries, days)
            if not items:
                return outcome.done("software_recent", count=0, days=days)
            return _list_result(player, "RECENTLY INSTALLED", "software_recent", items[:20])
        if action == "biggest":
            items = biggest_entries(entries, 10)
            if not items:
                return outcome.failed("software_biggest", "no sizes recorded")
            return _list_result(player, "BIGGEST PROGRAMS", "software_biggest", items)
        if action == "by_publisher":
            pub = str(parameters.get("publisher") or "").strip()
            if not pub:
                return outcome.ask("software_by_publisher", "which publisher?")
            items = by_publisher(entries, pub)
            if not items:
                return outcome.done("software_by_publisher", count=0, publisher=pub)
            return _list_result(player, f"FROM {pub.upper()}", "software_by_publisher", items[:25])
        if action == "find":
            name = str(parameters.get("name") or "").strip()
            if not name:
                return outcome.ask("software_find", "which program?")
            items = find_matches(entries, name)
            tool = tool_version(name)
            extra = f"\ncommand line: {tool[0]} --version -> {tool[1]}" if tool else ""
            if not items and not tool:
                return outcome.done("software_find", found=False, name=name)
            if not items:
                return outcome.done("software_find", found=True, name=name, source="command line",
                                    version=tool[1])
            text = "\n".join(fmt_entry(e) for e in items) + extra
            _show(player, f"INSTALLED: {name.upper()}", text)
            return outcome.done("software_find", found=True, count=len(items)) + "\n" + \
                outcome.untrusted("installed software", text)
        return outcome.failed("software_inventory", f"unknown action {action}")
    except Exception as exc:
        return outcome.failed(f"software_{action}", f"could not read the installed programs ({exc})")
