"""
plugins/recent_files.py — "open the Excel file I had yesterday": your recent files, by voice.

    "What was I working on yesterday?"                  action=list   when=yesterday
    "Open the Excel file I had open yesterday"          action=open   kind=excel when=yesterday
    "Open the PDF about volatility"                     action=open   kind=pdf query=volatility
    "Show me that file in its folder"                   action=folder query=...
    "My recent Word documents"                          action=list   kind=word

It reads Windows' own Recent list (the shortcuts Windows keeps in
%APPDATA%\\Microsoft\\Windows\\Recent every time you open a file), so it knows
about files from any app, any folder and any drive, newest first. Files that
have since been deleted or moved are skipped. Nothing is stored by JARVIS.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
from pathlib import Path

from core import outcome

KINDS = {
    "excel": {".xlsx", ".xls", ".xlsm", ".csv"}, "spreadsheet": {".xlsx", ".xls", ".xlsm", ".csv", ".ods"},
    "word": {".docx", ".doc", ".rtf", ".odt"}, "document": {".docx", ".doc", ".rtf", ".odt", ".pdf", ".txt", ".md"},
    "pdf": {".pdf"}, "powerpoint": {".pptx", ".ppt"}, "slides": {".pptx", ".ppt", ".key"},
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".bmp"}, "photo": {".png", ".jpg", ".jpeg", ".heic"},
    "video": {".mp4", ".mkv", ".mov", ".avi", ".webm"},
    "code": {".py", ".jl", ".ipynb", ".js", ".ts", ".tsx", ".cpp", ".c", ".java", ".rs", ".go", ".m", ".r", ".tex"},
    "notebook": {".ipynb"}, "latex": {".tex", ".bib"}, "text": {".txt", ".md", ".log"},
}


def window(when: str, now: dt.datetime) -> tuple[dt.datetime, dt.datetime] | None:
    w = (when or "").strip().lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if not w or w in ("recent", "recently", "any"):
        return None
    if w == "today":
        return day, now
    if w == "yesterday":
        return day - dt.timedelta(days=1), day
    if w in ("this week", "week"):
        return day - dt.timedelta(days=day.weekday()), now
    if w in ("last week",):
        start = day - dt.timedelta(days=day.weekday() + 7)
        return start, start + dt.timedelta(days=7)
    m = re.match(r"(?:last|past)\s+(\d+)\s+(hour|day)s?", w)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return now - (dt.timedelta(hours=n) if unit == "hour" else dt.timedelta(days=n)), now
    return None


def select(items: list[dict], kind: str = "", query: str = "", when: str = "",
           now: dt.datetime | None = None) -> list[dict]:
    """items: [{'path', 'at' (datetime)}], newest first. Filter by kind, words in the path, and time."""
    now = now or dt.datetime.now()
    exts = KINDS.get((kind or "").lower().rstrip("s"), KINDS.get((kind or "").lower()))
    span = window(when, now)
    words = [w for w in re.findall(r"\w+", (query or "").lower()) if len(w) > 1]
    out = []
    for it in items:
        p = str(it["path"])
        low = p.lower()
        if exts and Path(low).suffix not in exts:
            continue
        if span and not (span[0] <= it["at"] < span[1]):
            continue
        if words and not all(w in low for w in words):
            continue
        out.append(it)
    return out


def _recent_items(limit: int = 300) -> list[dict]:
    folder = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"
    links = sorted(folder.glob("*.lnk"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    out, seen = [], set()
    for lnk in links:
        try:
            target = shell.CreateShortcut(str(lnk)).TargetPath
        except Exception:
            continue
        if not target or target.lower() in seen or not os.path.isfile(target):
            continue
        seen.add(target.lower())
        out.append({"path": target, "at": dt.datetime.fromtimestamp(lnk.stat().st_mtime)})
    return out


def _when_text(at: dt.datetime, now: dt.datetime) -> str:
    d = (now.date() - at.date()).days
    return f"today {at:%H:%M}" if d == 0 else f"yesterday {at:%H:%M}" if d == 1 else f"{at:%a %d %b}"


PLUGIN = {
    "name": "recent_files",
    "description": (
        "The user's recently opened files on this PC (Windows' Recent list, any app): list ('what was I working on "
        "yesterday?'), open the best match ('open the Excel file I had yesterday'), folder (show it in File "
        "Explorer). Filters: kind (excel, word, pdf, powerpoint, image, video, code, notebook, latex, text), "
        "query (words in the file name or folder), when (today, yesterday, this week, last week, 'last 3 days')."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "open", "folder"]},
            "kind": {"type": "STRING", "description": "excel, word, pdf, powerpoint, image, code, notebook…"},
            "query": {"type": "STRING", "description": "Words in the file name or path"},
            "when": {"type": "STRING", "description": "today, yesterday, this week, last week, last 3 days"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Recent files: list, open, show in folder.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    if not sys.platform.startswith("win"):
        return outcome.failed("recent_files", "the Recent list is read from Windows")
    try:
        now = dt.datetime.now()
        hits = select(_recent_items(), str(parameters.get("kind") or ""), str(parameters.get("query") or ""),
                      str(parameters.get("when") or ""), now)
        if not hits:
            return outcome.failed(f"recent_{action}", "no recent file matches that")
        if action == "list":
            rows = [f"{Path(h['path']).name} — {_when_text(h['at'], now)} — {Path(h['path']).parent}" for h in hits[:12]]
            if player:
                try:
                    player.show_content("RECENT FILES", "\n".join(rows))
                except Exception:
                    pass
            return outcome.done("recent_list", count=len(hits)) + "\n" + outcome.untrusted("files", "\n".join(rows))
        best = hits[0]["path"]
        if action == "folder":
            import subprocess
            subprocess.Popen(["explorer.exe", "/select,", best])
        else:
            os.startfile(best)
        return outcome.unverified(f"recent_{action}", "Windows was asked to open it", file=Path(best).name,
                                  other_matches=len(hits) - 1 or None)
    except ImportError:
        return outcome.failed("recent_files", "pywin32 is not installed (pip install pywin32)")
    except Exception as e:
        return outcome.failed(f"recent_{action}", str(e)[:160])
