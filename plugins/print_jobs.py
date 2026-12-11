"""
plugins/print_jobs.py — "print this PDF", "print the file I just downloaded", "what's in the print queue?".

    "Print the PDF I just downloaded" / "print the last download"   action=print latest=true
    "Print invoice.pdf, 2 copies" / "print it on the HP"           action=print file=invoice.pdf copies=2 printer=HP
    "What printers do I have?" / "which one is the default?"       action=printers
    "Set the default printer to the Brother"                       action=set_default printer=Brother
    "What's in the print queue?"                                   action=queue
    "Cancel printing" / "clear the print queue"                    action=cancel
    "Is the printer offline / out of paper?"                       action=status

A bare file name is looked for in Downloads, Desktop and Documents (newest match wins); "the last download"
is the newest finished file in Downloads. Printing puts something on paper and cannot be taken back, so it
goes through core/confirm.py first (file, printer, copies). Cancelling a queue needs no confirm, but the
answer lists exactly what was removed. Windows only; uses PowerShell's PrintManagement cmdlets.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from core import confirm, outcome

WINDOWS = sys.platform.startswith("win")
MAX_COPIES = 20
_SKIP_SUFFIX = (".crdownload", ".part", ".tmp", ".download", ".partial", ".ini")

_STATUS = {1: "Other", 2: "Unknown", 3: "Idle", 4: "Printing", 5: "Warming up", 6: "Stopped printing",
           7: "Offline"}
_ERRORS = {0: "Unknown", 1: "Other", 2: "No error", 3: "Low paper", 4: "No paper", 5: "Low toner",
           6: "No toner", 7: "Door open", 8: "Jammed", 9: "Offline", 10: "Service requested",
           11: "Output bin full"}

PLUGIN = {
    "name": "print_jobs",
    "description": (
        "Printing on this PC. print: print a file (a path, a file name found in Downloads/Desktop/Documents, or "
        "latest=true for the newest download) to the default or a named printer — asks the user to confirm first. "
        "printers: list printers and the default. set_default: change the default printer. queue: what is waiting "
        "to print. cancel: remove queued jobs (all, or one printer). status: is a printer offline, out of paper, "
        "jammed."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["print", "printers", "set_default", "queue", "cancel", "status"]},
            "file": {"type": "STRING", "description": "Path or file name to print"},
            "latest": {"type": "BOOLEAN", "description": "Print the newest file in Downloads"},
            "printer": {"type": "STRING", "description": "Printer name (part of it is enough)"},
            "copies": {"type": "INTEGER", "description": "Number of copies (default 1)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Print files, list printers, set default, view/cancel print queue, printer status.",
}


# ── pure helpers ─────────────────────────────────────────────────────────────
def ps_quote(s: str) -> str:
    """Escape for a single-quoted PowerShell string."""
    return str(s).replace("'", "''")


def parse_json(text: str) -> list:
    """PowerShell's ConvertTo-Json gives one object, a list, or nothing."""
    text = (text or "").strip().lstrip("﻿")
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        i = min([k for k in (text.find("["), text.find("{")) if k >= 0] or [-1])
        if i < 0:
            return []
        try:
            data = json.loads(text[i:])
        except ValueError:
            return []
    if isinstance(data, dict):
        return [data]
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def clamp_copies(v) -> int:
    try:
        return max(1, min(MAX_COPIES, int(v)))
    except (TypeError, ValueError):
        return 1


def match_printer(printers: list, query: str):
    """Printer dict whose Name best matches `query` (exact, then prefix, then substring); None if none."""
    q = (query or "").strip().lower()
    if not q:
        return None
    for test in (lambda n: n == q, lambda n: n.startswith(q), lambda n: q in n):
        hits = [p for p in printers if test(str(p.get("Name", "")).lower())]
        if hits:
            return hits[0]
    return None


def status_text(printer: dict) -> str:
    """One readable state for a printer dict (Name, PrinterStatus, WorkOffline, DetectedErrorState...)."""
    err = printer.get("DetectedErrorState")
    if isinstance(err, int) and err not in (0, 2):
        return _ERRORS.get(err, f"Error {err}")
    if printer.get("WorkOffline"):
        return "Offline"
    st = printer.get("PrinterStatus")
    if isinstance(st, int):
        return _STATUS.get(st, str(st))
    if isinstance(st, str) and st:
        return {"normal": "Idle"}.get(st.lower(), st)
    return "Unknown"


def problem(printer: dict) -> bool:
    s = status_text(printer).lower()
    return s not in ("idle", "printing", "warming up", "unknown", "other")


def _usable(p: Path) -> bool:
    return p.is_file() and not p.name.startswith((".", "~$")) and p.suffix.lower() not in _SKIP_SUFFIX


def search_dirs() -> list:
    home = Path.home()
    return [home / "Downloads", home / "Desktop", home / "Documents"]


def newest_download(dirs=None) -> Path | None:
    d = (dirs or search_dirs())[0]
    try:
        files = [p for p in d.iterdir() if _usable(p)]
    except OSError:
        return None
    return max(files, key=lambda p: p.stat().st_mtime, default=None)


def resolve_file(name: str, latest: bool = False, dirs=None) -> Path | None:
    """Absolute path as given; else the newest match by name in the search folders; or newest download."""
    dirs = dirs or search_dirs()
    name = (name or "").strip().strip('"')
    if name:
        p = Path(os.path.expandvars(os.path.expanduser(name)))
        if p.is_absolute() and p.is_file():
            return p
    if not name or latest:
        if latest or not name:
            return newest_download(dirs)
    low = name.lower()
    stem = Path(low).stem
    for test in (lambda f: f.name.lower() == low,
                 lambda f: f.stem.lower() == stem and not Path(low).suffix,
                 lambda f: low in f.name.lower()):
        hits = []
        for d in dirs:
            try:
                hits += [f for f in d.iterdir() if _usable(f) and test(f)]
            except OSError:
                continue
        if hits:
            return max(hits, key=lambda f: f.stat().st_mtime)
    return None


# ── Windows calls ────────────────────────────────────────────────────────────
def _ps(script: str, timeout: int = 20) -> tuple[int, str]:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, (r.stdout or "") + ("" if r.returncode == 0 else (r.stderr or ""))


_PRINTERS_PS = (
    "$d=@{}; Get-CimInstance Win32_Printer | ForEach-Object { $d[$_.Name]=$_ }; "
    "Get-Printer | ForEach-Object { $c=$d[$_.Name]; [pscustomobject]@{Name=$_.Name; "
    "PrinterStatus=[int]$_.PrinterStatus; Default=[bool]($c -and $c.Default); "
    "WorkOffline=[bool]($c -and $c.WorkOffline); "
    "DetectedErrorState=$(if($c -and $c.DetectedErrorState -ne $null){[int]$c.DetectedErrorState}else{$null}); "
    "JobCount=[int]$_.JobCount} } | ConvertTo-Json -Compress"
)


def list_printers() -> list:
    code, out = _ps(_PRINTERS_PS)
    if code != 0:
        raise RuntimeError(out.strip()[:200] or "Get-Printer failed")
    return parse_json(out)


def list_jobs(printers: list) -> list:
    jobs = []
    for pr in printers:
        n = ps_quote(pr.get("Name", ""))
        code, out = _ps(f"Get-PrintJob -PrinterName '{n}' -ErrorAction SilentlyContinue | "
                        "Select-Object Id,DocumentName,UserName,JobStatus,TotalPages | "
                        "ConvertTo-Json -Compress")
        if code == 0:
            for j in parse_json(out):
                j["Printer"] = pr.get("Name", "")
                jobs.append(j)
    return jobs


def remove_job(printer: str, job_id) -> bool:
    code, _ = _ps(f"Remove-PrintJob -PrinterName '{ps_quote(printer)}' -ID {int(job_id)} -ErrorAction Stop")
    return code == 0


def set_default(name: str) -> bool:
    code, _ = _ps(f"(New-Object -ComObject WScript.Network).SetDefaultPrinter('{ps_quote(name)}')")
    return code == 0


def send_print(path: str, printer: str | None, copies: int) -> None:
    """Hand the file to its associated app's print verb (raises on failure)."""
    for _ in range(copies):
        if printer:
            arg = '"' + printer.replace('"', "") + '"'
            code, out = _ps(f"Start-Process -FilePath '{ps_quote(path)}' -Verb PrintTo "
                            f"-ArgumentList '{ps_quote(arg)}' -ErrorAction Stop", 30)
            if code != 0:
                raise RuntimeError(out.strip()[:200] or "PrintTo failed")
        else:
            os.startfile(path, "print")  # type: ignore[attr-defined]


# ── actions ──────────────────────────────────────────────────────────────────
def _show(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _do_print(p: dict, player) -> str:
    path = resolve_file(str(p.get("file") or ""), bool(p.get("latest")))
    if path is None:
        what = p.get("file") or "a recent download"
        return outcome.failed("print", "could not find that file in Downloads, Desktop or Documents", wanted=what)
    copies = clamp_copies(p.get("copies") or 1)
    printers = list_printers()
    if not printers:
        return outcome.failed("print", "no printers are installed on this PC")
    want = str(p.get("printer") or "").strip()
    if want:
        pr = match_printer(printers, want)
        if pr is None:
            names = ", ".join(str(x.get("Name")) for x in printers)
            return outcome.failed("print", "no printer has that name",
                                  wanted=want, available=names)
        named = pr.get("Name")
    else:
        pr = next((x for x in printers if x.get("Default")), printers[0])
        named = None
    pname = str(pr.get("Name"))
    if problem(pr):
        note = f" ({status_text(pr)})"
    else:
        note = ""
    detail = f"File: {path.name}\nPrinter: {pname}{note}\nCopies: {copies}"

    def go() -> str:
        try:
            send_print(str(path), named, copies)
        except Exception as e:
            return outcome.failed("print", str(e)[:200] or "the print command was refused", file=path.name)
        return outcome.unverified("print", "the file was sent to the printer's app; paper not observed",
                                  file=path.name, printer=pname, copies=copies)

    return confirm.request("print_jobs.print", "Print " + path.name, detail, go)


def _do_printers(player) -> str:
    printers = list_printers()
    if not printers:
        return outcome.done("printers", count=0)
    lines = [f"{p.get('Name')}{' (default)' if p.get('Default') else ''} - {status_text(p)}" for p in printers]
    _show(player, "PRINTERS", "\n".join(lines))
    default = next((p.get("Name") for p in printers if p.get("Default")), None)
    return (outcome.done("printers", count=len(printers), default=default or "none")
            + "\n" + outcome.untrusted("printers", "\n".join(lines)))


def _do_set_default(p: dict) -> str:
    want = str(p.get("printer") or "").strip()
    if not want:
        return outcome.ask("set_default", "Which printer should be the default?")
    printers = list_printers()
    pr = match_printer(printers, want)
    if pr is None:
        return outcome.failed("set_default", "no printer has that name", wanted=want,
                              available=", ".join(str(x.get("Name")) for x in printers))
    name = str(pr.get("Name"))
    if not set_default(name):
        return outcome.failed("set_default", "Windows refused to change the default printer", printer=name)
    now = next((x.get("Name") for x in list_printers() if x.get("Default")), None)
    if now == name:
        old = next((x.get("Name") for x in printers if x.get("Default")), None)
        if old and old != name:
            try:
                from core.undo import push_undo
                push_undo(f"default printer back to {old}", lambda: set_default(str(old)))
            except Exception:
                pass
        return outcome.done("set_default", printer=name)
    return outcome.unverified("set_default", "the default printer could not be re-read", printer=name)


def _do_queue(player) -> str:
    printers = list_printers()
    jobs = list_jobs(printers)
    if not jobs:
        return outcome.done("queue", count=0)
    lines = [f"{j.get('Printer')}: #{j.get('Id')} {j.get('DocumentName')} [{j.get('JobStatus')}]" for j in jobs]
    _show(player, "PRINT QUEUE", "\n".join(lines))
    return outcome.done("queue", count=len(jobs)) + "\n" + outcome.untrusted("print_queue", "\n".join(lines))


def _do_cancel(p: dict) -> str:
    printers = list_printers()
    want = str(p.get("printer") or "").strip()
    if want:
        pr = match_printer(printers, want)
        if pr is None:
            return outcome.failed("cancel", "no printer has that name", wanted=want)
        printers = [pr]
    jobs = list_jobs(printers)
    if not jobs:
        return outcome.done("cancel", cancelled=0, note="the queue was already empty")
    removed, left = [], []
    for j in jobs:
        try:
            ok = remove_job(str(j.get("Printer")), j.get("Id"))
        except Exception:
            ok = False
        (removed if ok else left).append(str(j.get("DocumentName") or j.get("Id")))
    remaining = len(list_jobs(printers))
    names = outcome.untrusted("print_queue", "\n".join(removed)) if removed else ""
    if left or remaining:
        return (outcome.unverified("cancel", "some jobs are still in the queue",
                                   cancelled=len(removed), still_queued=max(remaining, len(left))) + "\n" + names)
    return outcome.done("cancel", cancelled=len(removed)) + ("\n" + names if names else "")


def _do_status(p: dict) -> str:
    printers = list_printers()
    want = str(p.get("printer") or "").strip()
    if want:
        pr = match_printer(printers, want)
        if pr is None:
            return outcome.failed("status", "no printer has that name", wanted=want)
        printers = [pr]
    if not printers:
        return outcome.done("status", count=0)
    bad = [x for x in printers if problem(x)]
    lines = [f"{x.get('Name')}{' (default)' if x.get('Default') else ''}: {status_text(x)}"
             f", {x.get('JobCount', 0)} job(s)" for x in printers]
    return (outcome.done("status", printers=len(printers), problems=len(bad))
            + "\n" + outcome.untrusted("printers", "\n".join(lines)))


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "printers").lower()
    if not WINDOWS:
        return outcome.failed(f"print_{action}", "printing control only works on Windows")
    try:
        if action == "print":
            return _do_print(parameters, player)
        if action == "printers":
            return _do_printers(player)
        if action == "set_default":
            return _do_set_default(parameters)
        if action == "queue":
            return _do_queue(player)
        if action == "cancel":
            return _do_cancel(parameters)
        if action == "status":
            return _do_status(parameters)
        return outcome.failed("print_jobs", "unknown action", got=action)
    except subprocess.TimeoutExpired:
        return outcome.failed(f"print_{action}", "Windows did not answer in time (is the print spooler running?)")
    except Exception as e:
        return outcome.failed(f"print_{action}", str(e)[:200] or type(e).__name__)
