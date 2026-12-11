"""
plugins/windows_update.py — Windows Update by voice (Windows itself, not app updates: pc_care.py does winget).

    "Are there Windows updates?"               action=check      (search runs in the background, 30-120 s)
    "When did Windows last update?"            action=history
    "Does my PC need a restart for updates?"   action=restart_needed
    "Pause updates for a week"                 action=pause days=7
    "Resume updates"                           action=resume
    "Open Windows Update"                      action=open

JARVIS never INSTALLS Windows updates: they can restart the PC and lose open work. "Install the updates" just
opens the Windows Update page and says so. Pausing writes HKLM, which needs administrator rights; without them
the page opens instead and the user is told it was not paused.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import threading

from core import outcome

WINDOWS = sys.platform.startswith("win")
SETTINGS_URI = "ms-settings:windowsupdate"
UX_KEY = r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings"
REBOOT_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
)
PAUSE_VALUES = ("PauseUpdatesExpiryTime", "PauseFeatureUpdatesStartTime", "PauseFeatureUpdatesEndTime",
                "PauseQualityUpdatesStartTime", "PauseQualityUpdatesEndTime")
MAX_PAUSE_DAYS = 35
SEARCH_TIMEOUT = 300
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_SEARCH_PS = (
    '$s=New-Object -ComObject Microsoft.Update.Session; '
    '$r=$s.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0"); '
    '$r.Updates | % { [pscustomobject]@{Title=$_.Title; KB=($_.KBArticleIDs -join \',\'); '
    'Size=$_.MaxDownloadSize; Severity=$_.MsrcSeverity; Reboot=$_.RebootRequired} } | ConvertTo-Json -Compress'
)
_HISTORY_PS = (
    '$s=New-Object -ComObject Microsoft.Update.Session; '
    '$s.CreateUpdateSearcher().QueryHistory(0,20) | % { [pscustomobject]@{Title=$_.Title; '
    'Date=$_.Date.ToUniversalTime().ToString(\'yyyy-MM-ddTHH:mm:ssZ\'); ResultCode=[int]$_.ResultCode} } '
    '| ConvertTo-Json -Compress'
)

_RESULT = {1: "in progress", 2: "succeeded", 3: "succeeded with errors", 4: "failed", 5: "aborted"}
_state = {"searching": False, "last": None}      # last = (time, [updates])
_lock = threading.Lock()


# ── pure logic ──────────────────────────────────────────────────────────────────────────────────
def _as_list(text: str) -> list[dict]:
    """PowerShell ConvertTo-Json gives nothing, one object, or a list."""
    text = (text or "").strip().lstrip("﻿")
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        return [data]
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def parse_updates(text: str) -> list[dict]:
    out = []
    for d in _as_list(text):
        try:
            size = int(d.get("Size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append({
            "title": str(d.get("Title") or "").strip(),
            "kb": str(d.get("KB") or "").strip(),
            "size": size,
            "severity": str(d.get("Severity") or "").strip(),
            "reboot": bool(d.get("Reboot")),
        })
    return [u for u in out if u["title"]]


def result_label(code) -> str:
    try:
        return _RESULT.get(int(code), "unknown")
    except (TypeError, ValueError):
        return "unknown"


def _parse_date(s) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def parse_history(text: str) -> list[dict]:
    out = []
    for d in _as_list(text):
        when = _parse_date(d.get("Date"))
        title = str(d.get("Title") or "").strip()
        if when and title:
            out.append({"title": title, "date": when, "code": d.get("ResultCode"),
                        "result": result_label(d.get("ResultCode"))})
    out.sort(key=lambda e: e["date"], reverse=True)
    return out


def summarize_history(entries: list[dict], now: dt.datetime | None = None) -> dict:
    """Last successful install, last failure, and how many of the recent entries failed."""
    now = now or dt.datetime.utcnow()
    ok = next((e for e in entries if e["code"] in (2, 3)), None)
    bad = next((e for e in entries if e["code"] in (4, 5)), None)
    return {
        "last_title": ok["title"] if ok else None,
        "last_when": ok["date"].strftime("%Y-%m-%d") if ok else None,
        "days_ago": max(0, (now - ok["date"]).days) if ok else None,
        "last_failed_title": bad["title"] if bad else None,
        "last_failed_when": bad["date"].strftime("%Y-%m-%d") if bad else None,
        "failed_recent": sum(1 for e in entries if e["code"] in (4, 5)),
    }


def pause_times(now: dt.datetime, days: int) -> dict:
    """Registry values for pausing `days` days from `now` (UTC), clamped to 1..35."""
    days = max(1, min(MAX_PAUSE_DAYS, int(days)))
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    start = now.replace(microsecond=0).strftime(fmt)
    end = (now.replace(microsecond=0) + dt.timedelta(days=days)).strftime(fmt)
    return {"PauseUpdatesExpiryTime": end,
            "PauseFeatureUpdatesStartTime": start, "PauseFeatureUpdatesEndTime": end,
            "PauseQualityUpdatesStartTime": start, "PauseQualityUpdatesEndTime": end}


def _size_mb(n: int) -> str:
    return f"{n / 1_048_576:.0f} MB" if n else "unknown size"


def summarize_updates(updates: list[dict]) -> str:
    if not updates:
        return "No pending Windows updates."
    lines = [f"{len(updates)} Windows update(s) waiting:"]
    for u in updates[:10]:
        extra = ", ".join(x for x in (f"KB{u['kb']}" if u["kb"] else "", u["severity"], _size_mb(u["size"]),
                                      "needs restart" if u["reboot"] else "") if x)
        lines.append(f"- {u['title']} ({extra})")
    return "\n".join(lines)


# ── Windows side ────────────────────────────────────────────────────────────────────────────────
def _ps(script: str, timeout: float) -> tuple[int, str, str]:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
    return r.returncode, r.stdout or "", r.stderr or ""


def _open_settings() -> bool:
    try:
        os.startfile(SETTINGS_URI)  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


def _reboot_pending() -> list[str]:
    import winreg
    found = []
    for path in REBOOT_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path):
                found.append(path.rsplit("\\", 1)[-1])
        except OSError:
            continue
    return found


def _read_pause() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UX_KEY) as k:
            return str(winreg.QueryValueEx(k, "PauseUpdatesExpiryTime")[0])
    except OSError:
        return None


def _write_pause(values: dict) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, UX_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for name, val in values.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)


def _clear_pause() -> None:
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UX_KEY, 0, winreg.KEY_SET_VALUE)
    except FileNotFoundError:
        return
    with k:
        for name in PAUSE_VALUES:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


def _log(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _search_worker(player) -> None:
    try:
        rc, out, err = _ps(_SEARCH_PS, SEARCH_TIMEOUT)
        if rc != 0 and not out.strip():
            raise RuntimeError((err or "search failed").strip()[:200])
        updates = parse_updates(out)
        with _lock:
            _state["last"] = (dt.datetime.now(), updates)
        text = summarize_updates(updates)
        _log(player, "Windows updates", text)
        try:
            from core import addons
            if updates:
                names = "; ".join(u["title"] for u in updates[:5])
                addons.notify("Windows updates", f"{len(updates)} waiting. Open Windows Update to install.",
                              "The Windows Update search finished: " + str(len(updates)) + " update(s) waiting. "
                              "Tell the user briefly; JARVIS never installs them, they can open Windows Update. "
                              + outcome.untrusted("windows_update", names), kind="info")
            else:
                addons.notify("Windows updates", "Windows is up to date.",
                              "The Windows Update search finished: nothing is waiting. Tell the user briefly.",
                              kind="info")
        except Exception:
            pass
    except subprocess.TimeoutExpired:
        _log(player, "Windows updates", "The Windows Update search took too long and was stopped.")
    except Exception as e:
        _log(player, "Windows updates", f"The Windows Update search failed: {str(e)[:150]}")
    finally:
        with _lock:
            _state["searching"] = False


def _check(player) -> str:
    with _lock:
        if _state["searching"]:
            return outcome.started("windows_update_check", note="a search is already running")
        _state["searching"] = True
    threading.Thread(target=_search_worker, args=(player,), daemon=True, name="winupdate-search").start()
    return outcome.started("windows_update_check", eta_seconds="30-120",
                           note="Windows itself, not app updates. Results appear on screen when done")


def _history() -> str:
    try:
        rc, out, err = _ps(_HISTORY_PS, 25)
    except subprocess.TimeoutExpired:
        return outcome.failed("windows_update_history", "Windows Update did not answer in time")
    entries = parse_history(out)
    if not entries:
        if rc != 0:
            return outcome.failed("windows_update_history", (err or "could not read the update history").strip()[:150])
        return outcome.done("windows_update_history", entries=0, note="no update history recorded")
    s = summarize_history(entries, dt.datetime.utcnow())
    return outcome.done("windows_update_history", **{k: v for k, v in s.items() if v not in (None, 0)},
                        entries=len(entries))


def _restart_needed() -> str:
    found = _reboot_pending()
    return outcome.done("windows_update_restart_needed", restart_needed=bool(found), reason=",".join(found) or None)


def _pause(days) -> str:
    try:
        n = int(days or 7)
    except (TypeError, ValueError):
        n = 7
    n = max(1, min(MAX_PAUSE_DAYS, n))
    values = pause_times(dt.datetime.utcnow(), n)
    try:
        _write_pause(values)
    except PermissionError:
        opened = _open_settings()
        return outcome.failed("windows_update_pause", "pausing needs administrator rights; not paused",
                              settings_opened=opened, note="the user can pause it on the Windows Update page")
    except OSError as e:
        return outcome.failed("windows_update_pause", f"could not write the pause setting: {str(e)[:100]}")
    if _read_pause() == values["PauseUpdatesExpiryTime"]:
        return outcome.done("windows_update_pause", days=n, until=values["PauseUpdatesExpiryTime"][:10])
    return outcome.unverified("windows_update_pause", "written but could not read it back",
                              days=n, until=values["PauseUpdatesExpiryTime"][:10])


def _resume() -> str:
    try:
        _clear_pause()
    except PermissionError:
        opened = _open_settings()
        return outcome.failed("windows_update_resume", "resuming needs administrator rights; still paused",
                              settings_opened=opened)
    except OSError as e:
        return outcome.failed("windows_update_resume", f"could not change the setting: {str(e)[:100]}")
    if _read_pause() is None:
        return outcome.done("windows_update_resume", paused=False)
    return outcome.unverified("windows_update_resume", "the pause setting is still present")


PLUGIN = {
    "name": "windows_update",
    "description": (
        "Windows Update (Windows itself, not app updates; apps are handled by pc_care/winget). "
        "check = search for pending Windows updates in the background (takes 30-120 s, result shows on screen); "
        "history = when Windows last updated and any failures; restart_needed = does the PC need a restart "
        "to finish updates; pause = pause updates for `days` (default 7, max 35; needs admin); resume = "
        "lift the pause; open = open the Windows Update page. Installing is never done from here "
        "(it can restart the PC): install requests just open the page."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["check", "history", "restart_needed", "pause", "resume",
                                                  "open", "install"]},
            "days": {"type": "INTEGER", "description": "For pause: how many days (7 = a week)"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Windows Update: check for updates, last update, restart needed, pause/resume, open the page.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "check").lower()
    try:
        if not WINDOWS:
            return outcome.failed("windows_update", "Windows Update is only available on Windows")
        if action == "check":
            return _check(player)
        if action == "history":
            return _history()
        if action == "restart_needed":
            return _restart_needed()
        if action == "pause":
            return _pause(parameters.get("days"))
        if action == "resume":
            return _resume()
        if action in ("open", "install"):
            if not _open_settings():
                return outcome.failed("windows_update_open", "could not open the Windows Update page")
            if action == "install":
                return outcome.done("windows_update_open", installed=False,
                                    note="JARVIS does not install Windows updates because they can restart the PC; "
                                         "the user can press Install on the page")
            return outcome.unverified("windows_update_open", "asked Windows to open the page")
        return outcome.failed("windows_update", f"unknown action {action}")
    except Exception as e:
        return outcome.failed("windows_update", f"{type(e).__name__}: {str(e)[:150]}")
