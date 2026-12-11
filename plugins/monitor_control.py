"""
plugins/monitor_control.py — the desk monitor's own settings, by voice (DDC/CI), and how the screens are used.

    "Monitor brightness to 40" / "dim my monitors"    action=brightness level=40 (or change=-20)
    "Contrast up a bit on the second screen"          action=contrast   change=+10 monitor=2
    "Which monitors do I have?"                       action=list
    "Extend the screens" / "duplicate" / "PC screen only" / "second screen only"
                                                       action=project mode=extend|duplicate|internal|external
    "Switch the monitor to HDMI 2"                    action=input source=hdmi2  (asks first)

computer_settings' brightness only reaches a LAPTOP panel (Windows' WMI). A
desktop monitor keeps its brightness in the monitor itself, and Windows can
reach it over the cable with DDC/CI — the same thing the monitor's own buttons
change. That is what this does, through dxva2.dll, with no extra package.
Most monitors support it out of the box; a few need "DDC/CI" switched on in
their own menu, and the answer says so when one doesn't respond.

Brightness and contrast changes can be undone ("undo"). Switching the input
source makes that screen go to another device, so it asks first on the HUD.
"""
from __future__ import annotations

import subprocess
import sys

from core import outcome

WINDOWS = sys.platform.startswith("win")
VCP_BRIGHTNESS, VCP_CONTRAST, VCP_INPUT = 0x10, 0x12, 0x60
INPUTS = {"vga": 0x01, "vga1": 0x01, "dvi": 0x03, "dvi1": 0x03, "displayport": 0x0F, "dp": 0x0F, "dp1": 0x0F,
          "displayport1": 0x0F, "dp2": 0x10, "displayport2": 0x10, "hdmi": 0x11, "hdmi1": 0x11, "hdmi2": 0x12,
          "usbc": 0x1B, "typec": 0x1B}
PROJECT = {"extend": "/extend", "duplicate": "/clone", "clone": "/clone", "internal": "/internal",
           "pc": "/internal", "external": "/external", "second": "/external"}


def input_code(spoken: str) -> int | None:
    """'HDMI 2' -> 0x12, 'display port' -> 0x0F, 'USB-C' -> 0x1B."""
    key = "".join(ch for ch in (spoken or "").lower() if ch.isalnum())
    return INPUTS.get(key)


def target_level(cur: int, maximum: int, level, change) -> int:
    """An absolute level (0-100 %) or a change in % points, scaled to the monitor's own maximum."""
    maximum = maximum or 100
    pct_now = round(cur * 100 / maximum)
    if level not in (None, ""):
        pct = int(level)
    else:
        pct = pct_now + int(change or 0)
    pct = max(0, min(100, pct))
    return round(pct * maximum / 100)


def pick(monitors: list[dict], which: str) -> list[dict]:
    """'' / 'all' -> all; '1', '2', 'second' -> that one; words -> description match."""
    w = (which or "").strip().lower()
    if w in ("", "all", "both", "every", "monitors", "my monitors"):
        return monitors
    ordinals = {"first": 1, "main": 1, "primary": 1, "second": 2, "other": 2, "third": 3}
    n = ordinals.get(w) or (int(w) if w.isdigit() else None)
    if n:
        return monitors[n - 1:n]
    return [m for m in monitors if w in m["name"].lower()]


class _DDC:
    """The handful of dxva2 calls. Every handle is released by close()."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt
        self.c, self.wt = ctypes, wt
        self.dx = ctypes.windll.dxva2

        class PHYS(ctypes.Structure):
            _fields_ = [("handle", wt.HANDLE), ("desc", wt.WCHAR * 128)]
        self.PHYS = PHYS
        # Handles are pointer-sized: without argtypes ctypes would pass them as 32-bit ints.
        dx = self.dx
        dx.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, ctypes.POINTER(wt.DWORD)]
        dx.GetPhysicalMonitorsFromHMONITOR.argtypes = [wt.HMONITOR, wt.DWORD, ctypes.POINTER(PHYS)]
        dx.GetVCPFeatureAndVCPFeatureReply.argtypes = [wt.HANDLE, ctypes.c_ubyte, ctypes.c_void_p,
                                                       ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
        dx.SetVCPFeature.argtypes = [wt.HANDLE, ctypes.c_ubyte, wt.DWORD]
        dx.DestroyPhysicalMonitors.argtypes = [wt.DWORD, ctypes.POINTER(PHYS)]
        self.groups: list = []
        self.monitors: list[dict] = []

        hmons = []
        proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

        def each(h, _dc, _r, _):
            hmons.append(h)
            return True
        ctypes.windll.user32.EnumDisplayMonitors(0, 0, proto(each), 0)
        for hm in hmons:
            n = wt.DWORD(0)
            if not self.dx.GetNumberOfPhysicalMonitorsFromHMONITOR(hm, ctypes.byref(n)) or not n.value:
                continue
            arr = (PHYS * n.value)()
            if not self.dx.GetPhysicalMonitorsFromHMONITOR(hm, n.value, arr):
                continue
            self.groups.append((n.value, arr))
            for p in arr:
                self.monitors.append({"handle": p.handle, "name": p.desc or "Monitor",
                                      "index": len(self.monitors) + 1})

    def get(self, m: dict, code: int) -> tuple[int, int] | None:
        cur, mx = self.wt.DWORD(0), self.wt.DWORD(0)
        ok = self.dx.GetVCPFeatureAndVCPFeatureReply(m["handle"], code, None, self.c.byref(cur), self.c.byref(mx))
        return (int(cur.value), int(mx.value)) if ok else None

    def set(self, m: dict, code: int, value: int) -> bool:
        return bool(self.dx.SetVCPFeature(m["handle"], code, int(value)))

    def close(self) -> None:
        for n, arr in self.groups:
            try:
                self.dx.DestroyPhysicalMonitors(n, arr)
            except Exception:
                pass


def _adjust(code: int, label: str, p: dict) -> str:
    ddc = _DDC()
    try:
        chosen = pick(ddc.monitors, str(p.get("monitor") or ""))
        if not chosen:
            return outcome.failed(f"monitor_{label}", "no monitor matches that" if ddc.monitors else
                                  "Windows found no external monitor that answers DDC/CI (a laptop panel uses "
                                  "computer_settings brightness instead)")
        done, silent, before = [], [], []
        for m in chosen:
            got = ddc.get(m, code)
            if got is None:
                silent.append(m["name"])
                continue
            cur, mx = got
            new = target_level(cur, mx, p.get("level"), p.get("change"))
            if ddc.set(m, code, new):
                before.append((m["index"], cur))
                after = ddc.get(m, code)
                done.append(f"{m['name']} {round((after or (new, mx))[0] * 100 / (mx or 100))}%")
            else:
                silent.append(m["name"])
    finally:
        ddc.close()
    if before:
        def restore() -> str:
            d = _DDC()
            try:
                for idx, val in before:
                    for m in d.monitors:
                        if m["index"] == idx:
                            d.set(m, code, val)
            finally:
                d.close()
            return f"monitor {label} put back"
        try:
            from core import undo
            undo.push_undo(f"monitor {label}", restore)
        except Exception:
            pass
    if not done:
        return outcome.failed(f"monitor_{label}", "the monitor didn't answer; turn on DDC/CI in its own menu",
                              monitors=", ".join(silent))
    return outcome.done(f"monitor_{label}", set=", ".join(done),
                        not_answering=", ".join(silent) or None)


def _switch_input(p: dict) -> str:
    code = input_code(str(p.get("source") or ""))
    if code is None:
        return outcome.ask("monitor_input", "Which input: HDMI 1, HDMI 2, DisplayPort 1, DisplayPort 2 or USB-C?")
    ddc = _DDC()
    try:
        chosen = pick(ddc.monitors, str(p.get("monitor") or "1"))[:1]
        names = [m["name"] for m in chosen]
    finally:
        ddc.close()
    if not chosen:
        return outcome.failed("monitor_input", "no monitor matches that")
    index = chosen[0]["index"]

    def go() -> str:
        d = _DDC()
        try:
            for m in d.monitors:
                if m["index"] == index:
                    return "Switched." if d.set(m, VCP_INPUT, code) else "The monitor refused the switch."
            return "That monitor is gone."
        finally:
            d.close()
    from core import confirm
    return confirm.request("monitor_input", f"Switch {names[0]} to {p.get('source')}",
                           "This screen will show the other device; switch back with the monitor's own buttons.", go)


PLUGIN = {
    "name": "monitor_control",
    "description": (
        "External monitors' own settings over the cable (DDC/CI) and how the screens are used: brightness / "
        "contrast (level = 0-100, or change = +/- points; monitor = 'all', '1', '2', 'second' or words of its "
        "name); list the monitors; project (mode = extend | duplicate | internal (PC screen only) | external "
        "(second screen only)); input (switch a monitor to source = 'HDMI 2' etc., asks first). For a laptop's "
        "own panel use computer_settings brightness."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["brightness", "contrast", "list", "project", "input"]},
            "level": {"type": "INTEGER", "description": "Absolute 0-100"},
            "change": {"type": "INTEGER", "description": "Relative, e.g. -20 or 10"},
            "monitor": {"type": "STRING", "description": "'all' (default), '1', '2', 'second', or name words"},
            "mode": {"type": "STRING", "enum": ["extend", "duplicate", "internal", "external"]},
            "source": {"type": "STRING", "description": "For input: HDMI 1, HDMI 2, DisplayPort, USB-C…"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Desk monitor brightness/contrast, extend/duplicate screens.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    if not WINDOWS:
        return outcome.failed("monitor_control", "monitor control is built for Windows")
    try:
        if action == "project":
            mode = str(parameters.get("mode") or "extend").lower()
            flag = PROJECT.get(mode)
            if not flag:
                return outcome.ask("monitor_project", "Extend, duplicate, PC screen only, or second screen only?")
            r = subprocess.run(["DisplaySwitch.exe", flag], capture_output=True, timeout=10)
            if r.returncode != 0:
                return outcome.failed("monitor_project", f"Windows refused ({r.returncode})")
            return outcome.unverified("monitor_project", "Windows takes a few seconds to rearrange the screens",
                                      mode=mode)
        if action == "list":
            ddc = _DDC()
            try:
                rows = []
                for m in ddc.monitors:
                    b = ddc.get(m, VCP_BRIGHTNESS)
                    rows.append(f"{m['index']}: {m['name']}" + (f" (brightness {round(b[0] * 100 / (b[1] or 100))}%)"
                                                                if b else " (no DDC/CI)"))
            finally:
                ddc.close()
            return outcome.done("monitor_list", monitors="; ".join(rows) or "none found")
        if action == "brightness":
            return _adjust(VCP_BRIGHTNESS, "brightness", parameters)
        if action == "contrast":
            return _adjust(VCP_CONTRAST, "contrast", parameters)
        if action == "input":
            return _switch_input(parameters)
        return outcome.failed("monitor_control", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"monitor_{action}", str(e)[:160])
