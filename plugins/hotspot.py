"""
plugins/hotspot.py — the Windows Mobile Hotspot, by voice.

    "Turn on the hotspot" / "share my internet"          action=on
    "Turn the hotspot off"                               action=off  (other devices get disconnected)
    "Is the hotspot on?" / "how many devices are on it?" action=status
    "What's the hotspot name and password?"              action=info (password goes on the HUD, never spoken)
    "Change the hotspot password to hunter2hunter2"      action=set_password password=...  (asks first)

Uses the WinRT NetworkOperatorTetheringManager from Windows PowerShell 5.1 (nothing to install), on the
connection that currently has internet. After on/off the state is read again to check it. A new password
is passed to PowerShell through an environment variable, never pasted into the script text.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from core import confirm, outcome

WINDOWS = sys.platform.startswith("win")

_PS_HEAD = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $null = $task.Wait(30000); $task.Result }
function AwaitAction($op) { $task = $asTaskAction.Invoke($null, @($op)); $null = $task.Wait(30000) }
$profile = [Windows.Networking.Connectivity.NetworkInformation,Windows.Networking.Connectivity,ContentType=WindowsRuntime]::GetInternetConnectionProfile()
if (-not $profile) { ConvertTo-Json -Compress -InputObject ([ordered]@{ error = 'no_connection' }); exit 0 }
$tm = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]::CreateFromConnectionProfile($profile)
$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult,Windows.Networking.NetworkOperators,ContentType=WindowsRuntime]
$R = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]
function State($extra) {
  $cfg = $tm.GetCurrentAccessPointConfiguration()
  $o = [ordered]@{ state = [string]$tm.TetheringOperationalState; clients = [int]$tm.ClientCount;
    max = [int]$tm.MaxClientCount; ssid = [string]$cfg.Ssid; passphrase = [string]$cfg.Passphrase;
    status = ''; message = '' }
  if ($extra) { $o.status = [string]$extra.Status; $o.message = [string]$extra.AdditionalErrorMessage }
  $o
}
"""

_PS_STATUS = _PS_HEAD + r"""
ConvertTo-Json -Compress -InputObject (State $null)
"""

_PS_ON = _PS_HEAD + r"""
$res = $null
if ([string]$tm.TetheringOperationalState -ne 'On') { $res = Await ($tm.StartTetheringAsync()) $R }
ConvertTo-Json -Compress -InputObject (State $res)
"""

_PS_OFF = _PS_HEAD + r"""
$res = $null
if ([string]$tm.TetheringOperationalState -ne 'Off') { $res = Await ($tm.StopTetheringAsync()) $R }
ConvertTo-Json -Compress -InputObject (State $res)
"""

# The new password arrives in $env:JARVIS_HOTSPOT_PASS, so no user text is ever part of the script.
_PS_SETPASS = _PS_HEAD + r"""
$cfg = $tm.GetCurrentAccessPointConfiguration()
$cfg.Passphrase = $env:JARVIS_HOTSPOT_PASS
AwaitAction ($tm.ConfigureAccessPointAsync($cfg))
ConvertTo-Json -Compress -InputObject (State $null)
"""

_ERRORS = {
    "no_connection": "this PC has no internet connection to share",
}


def ps_quote(text: str) -> str:
    """A value as a single-quoted PowerShell string (single quotes doubled)."""
    return "'" + str(text).replace("'", "''") + "'"


def valid_password(pw: str) -> str | None:
    """None when fine, else the reason it is not."""
    if not isinstance(pw, str) or not pw:
        return "no password was given"
    if not 8 <= len(pw) <= 63:
        return "a hotspot password must be 8 to 63 characters"
    if any(ord(c) < 32 or ord(c) == 127 for c in pw):
        return "the password contains control characters"
    return None


def parse_state(out: str) -> dict | None:
    """The last JSON object in PowerShell's output, or None."""
    for line in reversed((out or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            return d if isinstance(d, dict) else None
    return None


def is_on(state: dict) -> bool:
    return str(state.get("state", "")).lower() == "on"


def _ps(script: str, timeout: int = 40, env_extra: dict | None = None) -> tuple[int, str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = {**os.environ, **(env_extra or {})}
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=flags, env=env)
    return r.returncode, (r.stdout or "").strip() or (r.stderr or "").strip()


def _query(script: str, env_extra: dict | None = None) -> tuple[dict | None, str]:
    """Run a script, return (state, problem). Exactly one of them is None."""
    code, out = _ps(script, env_extra=env_extra)
    st = parse_state(out)
    if st is None:
        return None, f"Windows gave no answer ({out[:140]})" if out else "Windows gave no answer"
    if st.get("error"):
        return None, _ERRORS.get(st["error"], str(st["error"]))
    return st, ""


def _client_text(st: dict) -> dict:
    return {"devices": int(st.get("clients") or 0), "max_devices": int(st.get("max") or 0)}


def _show(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(text)
        except Exception:
            pass


def _set_state(want_on: bool) -> str:
    name = "hotspot_on" if want_on else "hotspot_off"
    st, problem = _query(_PS_ON if want_on else _PS_OFF)
    if st is None:
        return outcome.failed(name, problem)
    status = str(st.get("status") or "")
    if status and status.lower() not in ("success", ""):
        why = str(st.get("message") or "") or status
        return outcome.failed(name, f"Windows refused ({status}: {why[:120]})")
    # Re-read, because "Success" only says the request was accepted.
    chk, _ = _query(_PS_STATUS)
    if chk is not None and is_on(chk) == want_on:
        if want_on:
            return outcome.done(name, ssid=chk.get("ssid") or "", **_client_text(chk))
        return outcome.done(name, note="devices that were connected have been disconnected")
    if chk is None:
        return outcome.unverified(name, "Windows accepted it but the state could not be re-read")
    return outcome.unverified(name, f"Windows accepted it but the hotspot still reads {chk.get('state')}")


def _change_password(pw: str) -> str:
    st, problem = _query(_PS_SETPASS, env_extra={"JARVIS_HOTSPOT_PASS": pw})
    if st is None:
        return outcome.failed("hotspot_set_password", problem)
    if st.get("passphrase") == pw:
        return outcome.done("hotspot_set_password", ssid=st.get("ssid") or "",
                            note="connected devices were disconnected and must rejoin with the new password")
    return outcome.unverified("hotspot_set_password", "the password was sent but reads back differently")


PLUGIN = {
    "name": "hotspot",
    "description": (
        "The Windows Mobile Hotspot: on ('turn on the hotspot', 'share my internet'), off ('turn the hotspot "
        "off' - disconnects other devices), status ('is the hotspot on?', 'how many devices are connected?'), "
        "info ('what's the hotspot name and password?' - the password is shown on screen, never read aloud) and "
        "set_password ('change the hotspot password to ...', 8-63 characters, asks to confirm first)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["on", "off", "status", "info", "set_password"]},
            "password": {"type": "STRING", "description": "New hotspot password (8-63 characters), for set_password"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Windows Mobile Hotspot: on / off / status / name+password / change password.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "status").lower()
    if not WINDOWS:
        return outcome.failed("hotspot", "the Mobile Hotspot is controlled through Windows")
    try:
        if action in ("on", "off"):
            res = _set_state(action == "on")
            _log(player, f"HOTSPOT {action.upper()}: {res.split(' ')[0]}")
            return res

        if action in ("status", "info"):
            st, problem = _query(_PS_STATUS)
            if st is None:
                return outcome.failed("hotspot_" + action, problem)
            state = "on" if is_on(st) else str(st.get("state") or "unknown").lower()
            if action == "status":
                return outcome.done("hotspot_status", state=state, **_client_text(st))
            ssid, pw = str(st.get("ssid") or ""), str(st.get("passphrase") or "")
            _show(player, "Hotspot", f"Name: {ssid}\nPassword: {pw}")
            return outcome.done("hotspot_info", ssid=ssid, state=state, password="shown on screen only",
                                note="Say the name if you like, but do NOT read the password aloud; it is on the HUD")

        if action == "set_password":
            pw = parameters.get("password")
            bad = valid_password(pw)
            if bad:
                return outcome.failed("hotspot_set_password", bad)
            return confirm.request(
                "hotspot_set_password", "Change the hotspot password",
                "Connected devices will be disconnected and must rejoin with the new password.",
                lambda: _change_password(pw))

        return outcome.failed("hotspot", f"unknown action {action}")
    except subprocess.TimeoutExpired:
        return outcome.failed("hotspot_" + action, "Windows took too long to answer")
    except Exception as e:
        return outcome.failed("hotspot_" + action, f"{type(e).__name__}: {str(e)[:120]}")


