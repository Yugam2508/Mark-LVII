"""
plugins/_winps.py — PowerShell for plugins: run a script, read its JSON, or run it elevated.

Values that come from a request are never pasted into a script as they are: `quote()`
makes them a PowerShell literal. An elevated script goes through Windows' own permission
prompt (UAC); whether it worked is for the caller to check afterwards.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys

WINDOWS = sys.platform.startswith("win")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_UTF8 = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "


class PSError(RuntimeError):
    @property
    def denied(self) -> bool:
        low = str(self).lower()
        return any(k in low for k in ("access is denied", "access denied", "permissiondenied", "0x80070005",
                                      "administrator", "elevat", "cannot open"))


def quote(text) -> str:
    """A single-quoted PowerShell string. PowerShell also ends one at a curly quote."""
    t = str(text)
    if any(ord(c) < 32 for c in t):
        raise ValueError("that name has characters that can't be used")
    for q in "'\u2018\u2019\u201a\u201b":
        t = t.replace(q, q * 2)
    return f"'{t}'"


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def run(script: str, timeout: float = 25) -> str:
    """stdout, or PSError with the reason in words."""
    if not WINDOWS:
        raise PSError("this works on Windows only")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            _UTF8 + "$ErrorActionPreference='Stop'; " + script],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise PSError("Windows took too long to answer")
    except OSError as e:
        raise PSError(f"PowerShell did not start: {e}")
    if r.returncode != 0:
        raise PSError(" ".join((r.stderr or "the command failed").split())[:300])
    return r.stdout or ""


def rows(text: str) -> list[dict]:
    """ConvertTo-Json prints nothing, one object, or a list."""
    text = (text or "").strip().lstrip("\ufeff")
    if not text:
        return []
    data = json.loads(text)
    data = data if isinstance(data, list) else [data]
    return [d for d in data if isinstance(d, dict)]


def query(script: str, timeout: float = 25) -> list[dict]:
    try:
        return rows(run(f"@({script}) | ConvertTo-Json -Compress -Depth 3", timeout))
    except ValueError:
        raise PSError("Windows gave an answer I couldn't read")


def elevated(script: str, timeout: float = 90) -> None:
    """Run through the UAC prompt and wait. PSError when it was refused or failed."""
    inner = _encoded("$ErrorActionPreference='Stop'; try { " + script + "; exit 0 } catch { exit 1 }")
    out = run("$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
              f"-ArgumentList '-NoProfile','-NonInteractive','-EncodedCommand','{inner}'; $p.ExitCode", timeout)
    if out.strip() != "0":
        raise PSError("Windows ran it with administrator rights, but it failed")
