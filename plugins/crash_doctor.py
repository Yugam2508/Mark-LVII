"""
plugins/crash_doctor.py — why did my PC restart or crash, and how long has it been on?

    "Why did my PC restart last night?"      action=explain  days=2
    "Has my PC crashed recently?"            action=recent   days=14
    "Why did Chrome crash?"                  action=app      app=chrome
    "How long has my PC been on?"            action=uptime
    "Did my PC blue screen this week?"       action=recent   days=7

Reads the Windows System and Application event logs and turns each entry into
plain English: Kernel-Power 41 / 6008 (unexpected power loss or hard reset),
1074 (a program or user restarted it, and which), 1001 (blue screen + stop
code), 6005/6006 (boot / clean shutdown), app crashes 1000 and hangs 1002 with
the faulting module (nvlddmkm.sys -> graphics driver, ...).

Read-only: nothing is changed. A short model-written likely cause is added when
a model answers; the deterministic summary is always there.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime

from core import outcome

WINDOWS = sys.platform.startswith("win")

MAX_DAYS = 90

STOP_CODES = {
    0x0A: "IRQL_NOT_LESS_OR_EQUAL", 0x1A: "MEMORY_MANAGEMENT", 0x1E: "KMODE_EXCEPTION_NOT_HANDLED",
    0x3B: "SYSTEM_SERVICE_EXCEPTION", 0x50: "PAGE_FAULT_IN_NONPAGED_AREA", 0x7E: "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED",
    0x9F: "DRIVER_POWER_STATE_FAILURE", 0xC2: "BAD_POOL_CALLER", 0xD1: "DRIVER_IRQL_NOT_LESS_OR_EQUAL",
    0xEF: "CRITICAL_PROCESS_DIED", 0xF4: "CRITICAL_OBJECT_TERMINATION", 0x116: "VIDEO_TDR_FAILURE",
    0x124: "WHEA_UNCORRECTABLE_ERROR", 0x133: "DPC_WATCHDOG_VIOLATION", 0x139: "KERNEL_SECURITY_CHECK_FAILURE",
    0x141: "VIDEO_ENGINE_TIMEOUT_DETECTED", 0x154: "UNEXPECTED_STORE_EXCEPTION", 0x1CA: "SYNTHETIC_WATCHDOG_TIMEOUT",
    0x101: "CLOCK_WATCHDOG_TIMEOUT", 0x109: "CRITICAL_STRUCTURE_CORRUPTION", 0x24: "NTFS_FILE_SYSTEM",
    0x7A: "KERNEL_DATA_INPAGE_ERROR", 0x77: "KERNEL_STACK_INPAGE_ERROR", 0xA: "IRQL_NOT_LESS_OR_EQUAL",
}
STOP_HINTS = {
    0x9F: "a driver or device did not wake/sleep properly (often power settings or a USB/graphics driver)",
    0x116: "the graphics driver stopped responding",
    0x141: "the graphics driver stopped responding",
    0x124: "a hardware error (CPU, memory or overheating)",
    0x133: "a driver took too long (often storage or a network driver)",
    0x1A: "a memory problem (faulty RAM or a driver)",
    0xC2: "a driver misused memory",
    0xD1: "a faulty driver",
    0x3B: "a faulty driver or system file",
    0x7A: "a disk or cable problem",
    0x154: "a disk problem",
}
MODULE_HINTS = (
    ("nvlddmkm", "the NVIDIA graphics driver"), ("nvwgf2um", "the NVIDIA graphics driver"),
    ("atikmdag", "the AMD graphics driver"), ("amdkmdag", "the AMD graphics driver"), ("igdkmd", "the Intel graphics driver"),
    ("dxgkrnl", "the Windows graphics kernel"), ("d3d", "DirectX / the graphics driver"),
    ("ntdll", "a Windows core library (often a symptom, not the cause)"),
    ("kernelbase", "a Windows core library (often a symptom, not the cause)"),
    ("ntfs", "the file system / disk"), ("storport", "the storage driver"), ("stornvme", "the NVMe drive driver"),
    ("wdf01000", "a device driver framework"), ("tcpip", "the network stack"), ("ndis", "a network driver"),
    ("vcruntime", "a missing or broken Visual C++ runtime"), ("msvcp", "a broken Visual C++ runtime"),
    ("clr", ".NET runtime"), ("unknown", "an unknown module"),
)

ERROR_IDS_SYSTEM = [41, 6008, 1074, 1076, 6005, 6006, 1001]
ERROR_IDS_APP = [1000, 1002]


# ---------------------------------------------------------------------------
# pure helpers
# ---------------------------------------------------------------------------

def parse_time(value) -> datetime | None:
    """TimeCreated as '/Date(ms)/', '\\/Date(ms+0200)\\/', ISO text, or epoch ms. Local naive time."""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, dict):                       # {"value": "/Date(..)/", "DisplayHint":..}
            return parse_time(value.get("value") or value.get("DateTime"))
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value) / 1000.0)
        s = str(value).strip()
        m = re.search(r"Date\((-?\d+)", s)
        if m:
            return datetime.fromtimestamp(int(m.group(1)) / 1000.0)
        s = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except Exception:
        return None


def load_events(raw: str) -> list[dict]:
    """ConvertTo-Json output: '' / a single object / a list -> list of dicts."""
    raw = (raw or "").strip().lstrip("﻿")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    return []


def _clean(text: str, limit: int = 300) -> str:
    t = re.sub(r"\s+", " ", (text or "").replace("‎", "").replace("‏", "")).strip()
    return t[:limit]


def stop_code(message: str) -> tuple[str, str]:
    """('0x0000009f' as '0x9f', name) from a 1001 BugCheck message; ('', '') if none."""
    m = re.search(r"bugcheck was:?\s*(0x[0-9a-fA-F]+)", message or "", re.I)
    if not m:
        m = re.search(r"\b(0x[0-9a-fA-F]{2,8})\b", message or "")
    if not m:
        return "", ""
    n = int(m.group(1), 16)
    return hex(n), STOP_CODES.get(n, "")


def stop_hint(code: str) -> str:
    try:
        return STOP_HINTS.get(int(code, 16), "")
    except Exception:
        return ""


def faulting_app(message: str) -> str:
    m = re.search(r"Faulting application name:\s*([^,\r\n]+)", message or "", re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"The program\s+(.+?)\s+version\s", message or "", re.I)
    if m:
        return m.group(1).strip().split("\\")[-1]
    m = re.search(r"The program\s+(\S+)", message or "", re.I)
    return m.group(1).strip().split("\\")[-1] if m else ""


def faulting_module(message: str) -> str:
    m = re.search(r"Faulting module name:\s*([^,\r\n]+)", message or "", re.I)
    return m.group(1).strip() if m else ""


def exception_code(message: str) -> str:
    m = re.search(r"Exception code:\s*(0x[0-9a-fA-F]+)", message or "", re.I)
    return m.group(1).lower() if m else ""


def module_hint(module: str) -> str:
    low = (module or "").lower()
    if not low or low in ("unknown", "null"):
        return ""
    for key, hint in MODULE_HINTS:
        if key in low:
            return hint
    return ""


def restart_initiator(message: str) -> dict:
    """Parse a 1074 message into {process, user, reason, kind, comment}."""
    msg = message or ""
    out = {"process": "", "user": "", "reason": "", "kind": "", "comment": ""}
    m = re.search(r"The process\s+(.+?)\s+\(", msg, re.I | re.S)
    if m:
        out["process"] = m.group(1).strip().replace("\\", "/").split("/")[-1]
    m = re.search(r"on behalf of user\s+(.+?)\s+for the following", msg, re.I | re.S)
    if m:
        out["user"] = m.group(1).strip()
    m = re.search(r"for the following reason:\s*(.+?)(?:\s*Reason Code:|\s*Shutdown Type:|$)", msg, re.I | re.S)
    if m:
        out["reason"] = _clean(m.group(1), 120)
    m = re.search(r"Shutdown Type:\s*(\w+)", msg, re.I)
    if m:
        out["kind"] = m.group(1).lower()
    m = re.search(r"Comment:\s*(.*)$", msg, re.I | re.S)
    if m:
        out["comment"] = _clean(m.group(1), 120)
    return out


def _who(proc: str, user: str) -> str:
    p = (proc or "").lower()
    if p in ("trustedinstaller.exe", "wuauclt.exe", "musnotification.exe", "musnotificationux.exe",
             "usoclient.exe", "tiworker.exe", "windowsupdate"):
        return "Windows Update"
    if p in ("winlogon.exe", "explorer.exe", "shutdown.exe") or not p:
        return "you (or a signed-in user)" if p != "shutdown.exe" else "a shutdown command"
    return proc


def classify(event: dict) -> dict:
    """event {TimeCreated, Id, ProviderName, Message} -> {time, id, kind, severity, text, app, module, code}."""
    try:
        eid = int(event.get("Id"))
    except Exception:
        eid = 0
    msg = str(event.get("Message") or "")
    when = parse_time(event.get("TimeCreated"))
    info = {"time": when, "id": eid, "kind": "other", "severity": "info", "text": "", "app": "", "module": "", "code": ""}
    if eid == 41:
        info.update(kind="power_loss", severity="bad",
                    text="Unexpected power loss or hard reset (power cut, PSU, overheating, or the PC froze and was forced off)")
    elif eid == 6008:
        info.update(kind="unexpected_shutdown", severity="bad", text="The previous shutdown was unexpected")
    elif eid == 1074:
        d = restart_initiator(msg)
        action = {"restart": "restarted", "reboot": "restarted", "power off": "shut down", "poweroff": "shut down",
                  "shutdown": "shut down"}.get(d["kind"], "restarted or shut down")
        why = d["reason"] or d["comment"]
        info.update(kind="planned_restart", severity="info",
                    text=f"{_who(d['process'], d['user'])} {action} the PC" + (f" ({why})" if why else ""),
                    app=d["process"])
    elif eid == 1076:
        m = re.search(r"reason supplied by user\s+(\S+).*?is:\s*(.+?)(?:\s*Reason Code:|\s*Bug ID|\s*Bugcheck|$)", msg, re.I | re.S)
        info.update(kind="shutdown_reason", severity="info",
                    text="Reason given for the last unexpected shutdown: " + (_clean(m.group(2), 120) if m else _clean(msg, 120)))
    elif eid == 1001:
        code, name = stop_code(msg)
        hint = stop_hint(code)
        info.update(kind="bluescreen", severity="bad", code=code,
                    text="Blue screen" + (f" {code}" if code else "") + (f" ({name})" if name else "")
                    + (f" - suggests {hint}" if hint else ""))
    elif eid == 6005:
        info.update(kind="boot", text="PC started (event log service started)")
    elif eid == 6006:
        info.update(kind="clean_shutdown", text="PC shut down cleanly")
    elif eid == 1000:
        app, mod = faulting_app(msg), faulting_module(msg)
        hint = module_hint(mod)
        info.update(kind="app_crash", severity="warn", app=app, module=mod,
                    text=f"{app or 'A program'} crashed" + (f" in {mod}" if mod else "") + (f" - {hint}" if hint else ""))
    elif eid == 1002:
        app = faulting_app(msg)
        info.update(kind="app_hang", severity="warn", app=app, text=f"{app or 'A program'} stopped responding and was closed")
    else:
        info["text"] = _clean(msg, 100)
    return info


def build_timeline(events: list[dict], limit: int = 40) -> list[dict]:
    """Classified events, newest first; undated ones go last; duplicates (same id+minute+text) merged."""
    rows, seen = [], set()
    for ev in events:
        c = classify(ev)
        key = (c["id"], c["time"].replace(second=0, microsecond=0) if c["time"] else None, c["text"])
        if key in seen:
            continue
        seen.add(key)
        rows.append(c)
    rows.sort(key=lambda r: r["time"] or datetime.min, reverse=True)
    return rows[:limit]


def fmt_when(dt: datetime | None, now: datetime | None = None) -> str:
    if dt is None:
        return "unknown time"
    now = now or datetime.now()
    days = (now.date() - dt.date()).days
    clock = dt.strftime("%H:%M")
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"yesterday {clock}"
    return dt.strftime("%a %d %b ") + clock


def fmt_uptime(seconds: float) -> str:
    s = max(0, int(seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    parts = []
    if d:
        parts.append(f"{d} day{'s' if d != 1 else ''}")
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m or not parts:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    return " ".join(parts)


def summarize(rows: list[dict]) -> str:
    """Deterministic plain-English summary of a timeline."""
    if not rows:
        return "No crashes, blue screens or unexpected restarts found in that period."
    bad = [r for r in rows if r["kind"] in ("power_loss", "unexpected_shutdown", "bluescreen")]
    crashes = [r for r in rows if r["kind"] in ("app_crash", "app_hang")]
    planned = [r for r in rows if r["kind"] == "planned_restart"]
    bsods = [r for r in rows if r["kind"] == "bluescreen"]
    parts = []
    if bsods:
        r = bsods[0]
        parts.append(f"{len(bsods)} blue screen{'s' if len(bsods) != 1 else ''}, latest {fmt_when(r['time'])}: {r['text']}")
    unexpected = [r for r in bad if r["kind"] != "bluescreen"]
    if unexpected:
        if bsods and len(unexpected) <= len(bsods):
            pass
        else:
            parts.append(f"{len(unexpected)} unexpected power loss/shutdown event"
                         f"{'s' if len(unexpected) != 1 else ''}, latest {fmt_when(unexpected[0]['time'])}")
    if crashes:
        counts: dict[str, int] = {}
        for r in crashes:
            counts[r["app"] or "unknown"] = counts.get(r["app"] or "unknown", 0) + 1
        top = ", ".join(f"{a} x{n}" for a, n in sorted(counts.items(), key=lambda kv: -kv[1])[:3])
        parts.append(f"program crashes/hangs: {top}")
    if planned:
        r = planned[0]
        parts.append(f"latest planned restart {fmt_when(r['time'])}: {r['text']}")
    if not parts:
        return "Nothing wrong: only normal starts and clean shutdowns in that period."
    return "; ".join(parts) + "."


def explain_last_restart(rows: list[dict], now: datetime | None = None) -> str:
    """Why did the PC last restart? Look at the most recent boot-related cause."""
    for r in rows:
        if r["kind"] in ("bluescreen", "power_loss", "unexpected_shutdown", "planned_restart"):
            # prefer a blue screen / planned reason sitting within 10 minutes of that event
            near = [x for x in rows if x is not r and x["time"] and r["time"]
                    and abs((x["time"] - r["time"]).total_seconds()) < 600
                    and x["kind"] in ("bluescreen", "planned_restart")]
            best = near[0] if r["kind"] in ("power_loss", "unexpected_shutdown") and near else r
            return f"{fmt_when(best['time'], now)}: {best['text']}."
    return ""


def filter_app(rows: list[dict], app: str) -> list[dict]:
    a = (app or "").lower().replace(".exe", "").replace(" ", "")
    if not a:
        return rows
    return [r for r in rows if r["kind"] in ("app_crash", "app_hang")
            and a in (r["app"] or "").lower().replace(".exe", "").replace(" ", "")]


def format_timeline(rows: list[dict], limit: int = 15, now: datetime | None = None) -> str:
    return "\n".join(f"{fmt_when(r['time'], now)}  [{r['id']}]  {r['text']}" for r in rows[:limit])


def ps_command(days: int) -> tuple[str, str]:
    """(system query, application query) PowerShell snippets for the last `days` days."""
    days = max(1, min(MAX_DAYS, int(days)))
    tail = "| Select-Object TimeCreated,Id,ProviderName,Message | ConvertTo-Json -Compress"
    sys_q = ("Get-WinEvent -FilterHashtable @{LogName='System'; Id=%s; StartTime=(Get-Date).AddDays(-%d)} "
             "-ErrorAction SilentlyContinue %s" % (",".join(map(str, ERROR_IDS_SYSTEM)), days, tail))
    app_q = ("Get-WinEvent -FilterHashtable @{LogName='Application'; Id=%s; StartTime=(Get-Date).AddDays(-%d)} "
             "-ErrorAction SilentlyContinue %s" % (",".join(map(str, ERROR_IDS_APP)), days, tail))
    return sys_q, app_q


# ---------------------------------------------------------------------------
# Windows side
# ---------------------------------------------------------------------------

def _powershell(cmd: str, timeout: float = 40.0) -> str:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.stdout or ""


def read_events(days: int) -> list[dict]:
    out: list[dict] = []
    for q in ps_command(days):
        try:
            out += load_events(_powershell(q))
        except Exception:
            pass
    return out


def boot_time() -> float | None:
    try:
        import psutil
        return float(psutil.boot_time())
    except Exception:
        return None


def _ai_cause(rows: list[dict]) -> str:
    if not rows:
        return ""
    try:
        from core import gemini
        lines = format_timeline([r for r in rows if r["kind"] != "boot"], 8)
        if not lines:
            return ""
        prompt = ("These are recent Windows crash/restart events (newest first). In at most two plain sentences, "
                  "say the most likely cause and one thing to try. Do not invent details.\n" + lines)
        got = gemini.text(prompt, tier=gemini.FAST, timeout_ms=8000)
        return _clean(got, 300) if got else ""
    except Exception:
        return ""


def _show(player, title: str, text: str) -> None:
    if player is None:
        return
    try:
        player.show_content(title, text)
    except Exception:
        pass


def _log(player, text: str) -> None:
    if player is None:
        return
    try:
        player.write_log(text)
    except Exception:
        pass


PLUGIN = {
    "name": "crash_doctor",
    "description": (
        "Explains why the PC restarted or crashed, from the Windows event logs, in plain English: explain (why did it "
        "last restart / restart last night), recent (timeline of crashes, blue screens, unexpected shutdowns), app "
        "(why did a program crash, app = its name), uptime (how long the PC has been on). days = how far back "
        "(default 7). Read-only."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["explain", "recent", "app", "uptime"]},
            "days": {"type": "INTEGER", "description": "How many days back to look (default 7, max 90)"},
            "app": {"type": "STRING", "description": "For action=app: the program, e.g. 'chrome'"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Why did my PC restart / crash? Uptime.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        action = str((parameters or {}).get("action") or "explain").lower()
        app = str((parameters or {}).get("app") or "").strip()
        try:
            days = int((parameters or {}).get("days") or (2 if action == "explain" else 7))
        except Exception:
            days = 7
        days = max(1, min(MAX_DAYS, days))

        if action == "uptime":
            bt = boot_time()
            if bt is None:
                return outcome.failed("uptime", "could not read the boot time")
            up = time.time() - bt
            since = datetime.fromtimestamp(bt)
            return outcome.done("uptime", up=fmt_uptime(up), since=since.strftime("%a %d %b %H:%M"),
                                days=round(up / 86400, 2))
        if action not in ("explain", "recent", "app"):
            return outcome.failed("crash_doctor", f"unknown action {action}")
        if action == "app" and not app:
            return outcome.ask("crash_doctor", "Which program crashed?")
        if not WINDOWS:
            return outcome.failed("crash_doctor", "reading the Windows event log only works on Windows")

        events = read_events(days)
        rows = build_timeline(events)
        if action == "app":
            rows = filter_app(rows, app)
            if not rows:
                return outcome.done("app_crashes", app=app, days=days, found=0,
                                    summary=f"No crashes or hangs of {app} in the last {days} days.")
        summary = summarize(rows)
        facts = {"days": days, "events": len(rows), "summary": summary}
        if action == "explain":
            facts["last_restart"] = explain_last_restart(rows) or "no unexpected or planned restart found"
        if rows:
            timeline = format_timeline(rows)
            facts["timeline"] = outcome.untrusted("event log", timeline)
            _show(player, "Crash doctor", f"{summary}\n\n{timeline}")
        _log(player, "crash_doctor: " + summary)
        if rows and action != "app" and any(r["severity"] == "bad" for r in rows):
            cause = _ai_cause(rows)
            if cause:
                facts["likely_cause"] = cause
        return outcome.done("crash_report" if action != "app" else "app_crashes", **facts)
    except Exception as e:
        return outcome.failed("crash_doctor", f"something went wrong: {e}")
