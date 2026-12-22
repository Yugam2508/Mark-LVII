"""
plugins/defender.py — Microsoft Defender by voice, through PowerShell.

    "Is my antivirus on?" / "am I protected?"     action=status
    "Run a quick scan"                            action=scan  scan_type=quick
    "Run a full scan"                             action=scan  scan_type=full
    "Scan my Downloads folder"                    action=scan  folder=downloads (or a path)
    "Any threats found?"                          action=threats
    "Update the virus definitions"                action=update
    "Remove / allow that threat"                  action=threats_ui  (opens Windows Security; not done here)

Scans and definition updates run on a background thread; when a scan ends, any threat that was not there
before is announced through addons.notify. This plugin never turns protection off, never removes a threat
and never adds an exclusion: removing or allowing is the user's call, in Windows Security.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from core import outcome

WINDOWS = sys.platform.startswith("win")
STALE_DAYS = 3
SEVERITY = {1: "low", 2: "moderate", 3: "high", 4: "severe", 5: "severe"}
_busy = {"scan": False, "update": False}
_lock = threading.Lock()

_STATUS_PS = ("Get-MpComputerStatus | Select-Object AMServiceEnabled, AntivirusEnabled, RealTimeProtectionEnabled, "
              "AMRunningMode, AntivirusSignatureLastUpdated, AntivirusSignatureAge, QuickScanEndTime, "
              "FullScanEndTime, QuickScanAge | ConvertTo-Json -Compress")
_THREATS_PS = ("$d = @(Get-MpThreatDetection | Select-Object ThreatID, Resources, InitialDetectionTime, "
               "ActionSuccess); $t = @(Get-MpThreat | Select-Object ThreatID, ThreatName, SeverityID, "
               "IsActive); [pscustomobject]@{Detections=$d; Threats=$t} | ConvertTo-Json -Depth 4 -Compress")


# ── pure logic ──────────────────────────────────────────────────────────────
def ps_quote(text: str) -> str:
    """Escape for a single-quoted PowerShell string."""
    return "'" + str(text).replace("'", "''") + "'"


def parse_json(text: str):
    """PowerShell's ConvertTo-Json gives an object for one item and a list for several; always a list here."""
    text = (text or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except Exception:
        return []
    if data is None:
        return []
    return data if isinstance(data, list) else [data]


def parse_ps_date(value):
    """'/Date(1700000000000)/' (old PowerShell), an ISO string, or None -> aware UTC datetime or None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000.0, timezone.utc)
    m = re.search(r"/Date\((-?\d+)([+-]\d{4})?\)/", str(value))
    if m:
        return datetime.fromtimestamp(int(m.group(1)) / 1000.0, timezone.utc)
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _ago(d, now=None) -> str:
    if d is None:
        return "never"
    secs = ((now or datetime.now(timezone.utc)) - d).total_seconds()
    if secs < 3600:
        return f"{max(0, int(secs // 60))} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    return f"{int(secs // 86400)} days ago"


def summarize_status(raw: dict, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    mode = str(raw.get("AMRunningMode") or "")
    passive = "passive" in mode.lower() or "ebn" in mode.lower()
    sig = parse_ps_date(raw.get("AntivirusSignatureLastUpdated"))
    age = raw.get("AntivirusSignatureAge")
    try:
        age = int(age)
    except (TypeError, ValueError):
        age = (now - sig).days if sig else None
    quick, full = parse_ps_date(raw.get("QuickScanEndTime")), parse_ps_date(raw.get("FullScanEndTime"))
    return {
        "antivirus": bool(raw.get("AntivirusEnabled")),
        "service": bool(raw.get("AMServiceEnabled")),
        "realtime": bool(raw.get("RealTimeProtectionEnabled")),
        "mode": mode or "unknown",
        "passive": passive,
        "definitions_days": age,
        "definitions_stale": age is not None and age > STALE_DAYS,
        "definitions_updated": _ago(sig, now) if sig else "unknown",
        "last_quick_scan": _ago(quick, now),
        "last_full_scan": _ago(full, now),
    }


def status_facts(s: dict) -> dict:
    if s["passive"]:
        protection = "another antivirus is in charge (Defender is in passive mode)"
    elif s["antivirus"] and s["realtime"]:
        protection = "on"
    elif s["antivirus"]:
        protection = "antivirus on but real-time protection is off"
    else:
        protection = "antivirus is off"
    facts = {"protection": protection, "mode": s["mode"], "real_time": s["realtime"],
             "definitions_updated": s["definitions_updated"], "last_quick_scan": s["last_quick_scan"],
             "last_full_scan": s["last_full_scan"]}
    if s["definitions_days"] is not None:
        facts["definitions_age_days"] = s["definitions_days"]
    if s["definitions_stale"]:
        facts["warning"] = f"virus definitions are older than {STALE_DAYS} days, offer to update them"
    return facts


def summarize_threats(payload) -> list[dict]:
    """The Get-MpThreatDetection + Get-MpThreat payload -> a list of threats, newest first."""
    rows = parse_json(payload) if isinstance(payload, str) else payload
    data = rows[0] if isinstance(rows, list) and rows else (rows or {})
    if not isinstance(data, dict):
        return []
    names = {}
    for t in (data.get("Threats") if isinstance(data.get("Threats"), list) else
              [data["Threats"]] if data.get("Threats") else []):
        names[t.get("ThreatID")] = t
    dets = data.get("Detections")
    dets = dets if isinstance(dets, list) else [dets] if dets else []
    out = []
    for d in dets:
        t = names.get(d.get("ThreatID"), {})
        res = d.get("Resources") or []
        res = res if isinstance(res, list) else [res]
        sev = t.get("SeverityID")
        out.append({
            "id": d.get("ThreatID"),
            "name": t.get("ThreatName") or f"threat {d.get('ThreatID')}",
            "resources": [re.sub(r"^[a-z]+:_?", "", str(r)) for r in res][:3],
            "when": parse_ps_date(d.get("InitialDetectionTime")),
            "handled": bool(d.get("ActionSuccess")),
            "severity": SEVERITY.get(sev, "unknown") if isinstance(sev, int) else "unknown",
        })
    out.sort(key=lambda x: x["when"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return out


def threat_ids(items: list[dict]) -> set:
    return {(i["id"], i["when"]) for i in items}


def threat_text(items: list[dict], limit: int = 5) -> str:
    return "; ".join(f"{i['name']} ({i['severity']}, {'handled' if i['handled'] else 'NOT handled'}) in "
                     f"{', '.join(i['resources']) or 'unknown place'}" for i in items[:limit])


def scan_command(scan_type: str, path: str | None = None) -> str:
    if path:
        return f"Start-MpScan -ScanType CustomScan -ScanPath {ps_quote(path)}"
    return f"Start-MpScan -ScanType {'FullScan' if scan_type == 'full' else 'QuickScan'}"


def resolve_folder(folder: str):
    """known name (downloads/desktop/documents) or an existing path -> (path or None)."""
    f = str(folder or "").strip().strip('"')
    key = f.lower().replace("my ", "").replace(" folder", "").strip()
    if key in ("downloads", "desktop", "documents"):
        p = Path.home() / key.capitalize()
        return str(p) if p.exists() else None
    try:
        p = Path(os.path.expandvars(os.path.expanduser(f)))
        return str(p) if f and p.exists() else None
    except Exception:
        return None


# ── Windows side ────────────────────────────────────────────────────────────
def _ps(command: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-Command", command], capture_output=True, text=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _get_status() -> dict:
    r = _ps(_STATUS_PS)
    rows = parse_json(r.stdout)
    if not rows:
        raise RuntimeError((r.stderr or "no answer from Defender").strip()[:160])
    return summarize_status(rows[0])


def _get_threats() -> list[dict]:
    r = _ps(_THREATS_PS)
    if r.returncode != 0 and not r.stdout.strip():
        raise RuntimeError((r.stderr or "no answer from Defender").strip()[:160])
    return summarize_threats(r.stdout)


def _log(player, text: str) -> None:
    try:
        if player is not None:
            player.write_log(text)
    except Exception:
        pass


def _announce(title: str, text: str, instruction: str, urgent: bool = False) -> None:
    try:
        from core import addons
        addons.notify(title, text, instruction, kind="security", urgent=urgent, asked=True)
    except Exception:
        pass


def _scan_worker(command: str, label: str, player) -> None:
    try:
        try:
            before = threat_ids(_get_threats())
        except Exception:
            before = set()
        r = _ps(command, timeout=4 * 3600)
        if r.returncode != 0:
            _announce("Defender scan failed", f"The {label} did not finish.",
                      f"The Defender {label} failed: {outcome.untrusted('defender', (r.stderr or '')[:200])}. "
                      "Tell the user briefly.")
            return
        try:
            new = [t for t in _get_threats() if (t["id"], t["when"]) not in before]
        except Exception:
            new = []
        if new:
            txt = threat_text(new)
            _announce("Defender found threats", txt,
                      f"The Defender {label} finished and found new threats. Tell the user and say removal is "
                      f"done in Windows Security: {outcome.untrusted('defender', txt)}", urgent=True)
        else:
            _announce("Defender scan finished", f"The {label} found no new threats.",
                      f"The Defender {label} finished with no new threats. Say so in one short sentence.")
        _log(player, f"Defender {label} finished")
    except Exception as e:
        _log(player, f"Defender scan error: {e}")
    finally:
        with _lock:
            _busy["scan"] = False


def _update_worker(player) -> None:
    try:
        r = _ps("Update-MpSignature", timeout=600)
        if r.returncode == 0:
            _announce("Defender updated", "Virus definitions are up to date.",
                      "Virus definitions were updated. Say so in one short sentence.")
        else:
            _announce("Defender update failed", "Could not update the virus definitions.",
                      f"Updating Defender definitions failed: {outcome.untrusted('defender', (r.stderr or '')[:200])}")
    except Exception as e:
        _log(player, f"Defender update error: {e}")
    finally:
        with _lock:
            _busy["update"] = False


def _spawn(fn, *args) -> None:
    threading.Thread(target=fn, args=args, daemon=True, name="defender").start()


def _open_threat_ui() -> bool:
    try:
        os.startfile("windowsdefender://threat")  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


PLUGIN = {
    "name": "defender",
    "description": (
        "Microsoft Defender antivirus on this PC. status = is the antivirus and real-time protection on, how "
        "fresh the virus definitions are, last scans; scan = start a quick scan, a full scan, or a scan of a "
        "folder (downloads/desktop/documents or a path) in the background, the user is told when it ends; "
        "threats = what Defender found; update = download new virus definitions; threats_ui = open Windows "
        "Security to remove or allow a threat. This tool NEVER turns protection off, never removes or allows a "
        "threat and never adds exclusions: refuse those and point the user to Windows Security. If the mode is "
        "passive, another antivirus is in charge; say that instead of saying protection is off."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "scan", "threats", "update", "threats_ui"]},
            "scan_type": {"type": "STRING", "enum": ["quick", "full"], "description": "For scan; default quick"},
            "folder": {"type": "STRING", "description": "For scan: downloads, desktop, documents or a path"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Defender: protection status, quick/full/folder scan, threats, update definitions.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status").lower()
    try:
        if not WINDOWS:
            return outcome.failed("defender", "Microsoft Defender is only available on Windows")
        if action == "threats_ui":
            if _open_threat_ui():
                return outcome.done("defender_threats_ui", note="Windows Security is open; remove or allow threats there")
            return outcome.failed("defender_threats_ui", "could not open Windows Security")
        if action == "status":
            s = _get_status()
            return outcome.done("defender_status", **status_facts(s))
        if action == "threats":
            items = _get_threats()
            if not items:
                return outcome.done("defender_threats", count=0, summary="no threats found")
            return outcome.done("defender_threats", count=len(items),
                                note="removing or allowing is done in Windows Security (action threats_ui)",
                                details=outcome.untrusted("defender", threat_text(items)))
        if action == "update":
            with _lock:
                if _busy["update"]:
                    return outcome.started("defender_update", note="already updating")
                _busy["update"] = True
            _spawn(_update_worker, player)
            return outcome.started("defender_update")
        if action == "scan":
            scan_type = "full" if str(parameters.get("scan_type") or "").lower() == "full" else "quick"
            path = None
            if parameters.get("folder"):
                path = resolve_folder(parameters["folder"])
                if not path:
                    return outcome.failed("defender_scan", "that folder does not exist",
                                          folder=str(parameters["folder"])[:80])
            try:
                if _get_status()["passive"]:
                    return outcome.failed("defender_scan", "Defender is in passive mode, another antivirus is "
                                          "in charge here; scan with that one")
            except Exception:
                pass
            label = f"scan of {Path(path).name or path}" if path else f"{scan_type} scan"
            with _lock:
                if _busy["scan"]:
                    return outcome.failed("defender_scan", "a scan is already running")
                _busy["scan"] = True
            _spawn(_scan_worker, scan_command(scan_type, path), label, player)
            return outcome.started("defender_scan", kind=label)
        return outcome.failed("defender", f"unknown action {action}")
    except subprocess.TimeoutExpired:
        return outcome.failed("defender", "Defender did not answer in time")
    except Exception as e:
        return outcome.failed("defender", str(e)[:160])
