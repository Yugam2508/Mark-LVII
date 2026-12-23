"""
core/hub_check.py — is this PC really ready to be left on as the hub?

    problems()      [(what is wrong, how to fix it), …]   empty = nothing to do
    python -m core.hub_check                              the same, printed

Used by "hub status", the setup checklist (core/doctor.py) and the start-up check. Read-only: it
looks at Windows' own settings and changes none of them; hub-setup.ps1 is what changes them.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

TASK_NAME = "JARVIS hub watchdog"
RUN_VALUE = "JARVIS_AI"                 # the same name AUTO-START in the window uses
SETUP = "powershell -ExecutionPolicy Bypass -File hub-setup.ps1"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(args: list[str]) -> str | None:
    """Output of a command, None when it failed."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=15, creationflags=_NO_WINDOW)
        return r.stdout if r.returncode == 0 else None
    except Exception:
        return None


def ac_timeout(powercfg_text: str | None) -> int | None:
    """Seconds from `powercfg /query … STANDBYIDLE` while plugged in (0 = never). The labels are
    translated on a non-English Windows, so this reads the last two hex values: AC, then battery."""
    values = re.findall(r":\s*0x([0-9a-fA-F]{8})\s*$", powercfg_text or "", re.M)
    return int(values[-2], 16) if len(values) >= 2 else None


def starts_at_login() -> bool | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return None


def watchdog_state(now: float | None = None) -> tuple[bool | None, str]:
    """(is it working, one sentence). None = can't tell on this system."""
    if sys.platform != "win32":
        return None, "only on Windows"
    if _run(["schtasks", "/Query", "/TN", TASK_NAME]) is None:
        return False, "nothing restarts Jarvis if it crashes"
    from core import watchdog
    checked = float(watchdog.last_check().get("checked") or 0)
    age = (time.time() if now is None else now) - checked
    if not checked:
        return False, "the restart task is there but has not run yet"
    if age > 15 * 60:
        return False, f"the restart task last ran {int(age / 60)} minutes ago; it should run every 5"
    return True, "restarts Jarvis if it stops"


def _box_problems() -> list[tuple[str, str]]:
    """What only a hub without a screen has (core/box.py)."""
    out = []
    unit = _run(["systemctl", "is-enabled", "jarvis-hub"])
    if unit is None or unit.strip() != "enabled":
        out.append(("Jarvis doesn't start by itself after a power cut", "run hub-setup.sh once more"))
    from plugins import device_sync
    if device_sync._folder() is not None and not (_run(["git", "config", "--global", "--get-regexp", r"^credential\."]) or ""):
        out.append(("it isn't signed in to GitHub, so what changes here doesn't reach your PCs",
                    "run: gh auth login, then: gh auth setup-git"))
    if (_run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]) or "yes").strip() == "no":
        out.append(("the clock isn't set from the internet yet, so routines may run at the wrong time",
                    "check the network cable"))
    throttled = _run(["vcgencmd", "get_throttled"])            # Raspberry Pi only
    bits = int(throttled.strip().rpartition("=")[2] or "0", 16) if throttled else 0
    if bits & 0x10001:
        out.append(("the Raspberry Pi doesn't get enough power", "use its official power supply"))
    return out


def problems() -> list[tuple[str, str]]:
    from core import hub_role, keepawake, tailnet
    out: list[tuple[str, str]] = _box_problems() if hub_role.is_box() else []
    if not keepawake.on_mains():
        out.append(("it is on battery, so it can still sleep", "plug it in"))
    if starts_at_login() is False:
        out.append(("Jarvis doesn't start when you sign in", "press AUTO-START in the controls, or run hub-setup.ps1"))
    working, why = watchdog_state()
    if working is False:
        out.append((why, "run hub-setup.ps1 (or wait 5 minutes if you just did)"))
    if sys.platform == "win32":
        for setting, name in (("STANDBYIDLE", "sleep"), ("HIBERNATEIDLE", "hibernate")):
            t = ac_timeout(_run(["powercfg", "/query", "SCHEME_CURRENT", "SUB_SLEEP", setting]))
            if t:
                out.append((f"Windows is set to {name} after {max(1, t // 60)} minutes when Jarvis isn't "
                            "running to stop it", "run hub-setup.ps1"))
    try:
        free = shutil.disk_usage(Path(__file__).resolve().parent).free / 1e9
        if free < 3:
            out.append((f"only {free:.1f} GB of disk space is left, and Jarvis can't save without it",
                        "empty the Recycle Bin or uninstall something" if sys.platform == "win32" else "free some space"))
    except OSError:
        pass
    s = tailnet.status(refresh=True)
    if not s.get("installed"):
        out.append(("Tailscale isn't installed, so nothing reaches it from outside your Wi-Fi",
                    "install it from tailscale.com/download and sign in"))
    elif not s.get("running"):
        out.append(("Tailscale isn't connected", "open Tailscale and sign in with the same account as the phone"))
    return out


if __name__ == "__main__":
    for _s in ("stdout", "stderr"):
        try:
            getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    found = problems()
    for what, fix in found:
        print(f"TODO  {what}\n      -> {fix}")
    print("This PC is ready to be the hub." if not found else f"{len(found)} thing(s) left.")
    sys.exit(1 if found else 0)
