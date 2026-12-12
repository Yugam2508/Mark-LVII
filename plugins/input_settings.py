"""
plugins/input_settings.py — mouse and keyboard settings by voice.

    "Make the mouse faster" / "slower"            setting=mouse_speed   direction=up|down  (3 steps of 20)
    "Set mouse speed to 60 percent"               setting=mouse_speed   value=60
    "Turn off mouse acceleration"                 setting=mouse_acceleration  enabled=false
    "Swap my mouse buttons" / "left-handed mouse" setting=swap_buttons  (enabled=true|false, or omit to toggle)
    "Scroll three lines at a time"                setting=scroll_lines  value=3   (or direction=up|down)
    "Faster double-click" / "double-click 400 ms" setting=double_click  direction=down / value=400
    "Keyboard repeat faster"                      setting=key_repeat_rate  direction=up  (0 slow .. 31 fast)
    "Shorter key repeat delay"                    setting=key_repeat_delay value=0       (0 short .. 3 long)
    "Show my mouse and keyboard settings"         setting=show

Uses user32.SystemParametersInfoW with SPIF_UPDATEINIFILE|SPIF_SENDCHANGE, reads every value back and only then
says done. The previous value is pushed on the undo stack. Windows only.
"""
from __future__ import annotations

import sys

from core import outcome

WINDOWS = sys.platform.startswith("win")
SPIF = 0x01 | 0x02  # SPIF_UPDATEINIFILE | SPIF_SENDCHANGE

SPI_GETMOUSE, SPI_SETMOUSE = 0x03, 0x04
SPI_GETKEYBOARDSPEED, SPI_SETKEYBOARDSPEED = 0x0A, 0x0B
SPI_GETKEYBOARDDELAY, SPI_SETKEYBOARDDELAY = 0x16, 0x17
SPI_GETWHEELSCROLLLINES, SPI_SETWHEELSCROLLLINES = 0x68, 0x69
SPI_GETMOUSESPEED, SPI_SETMOUSESPEED = 0x70, 0x71
SM_SWAPBUTTON = 23

ACCEL_OFF = [0, 0, 0]
ACCEL_ON = [6, 10, 1]

# setting -> (label, lo, hi, step for "faster"/"more")
RANGES = {
    "mouse_speed": ("mouse speed", 1, 20, 3),
    "scroll_lines": ("scroll lines", 1, 100, 1),
    "double_click": ("double-click time ms", 200, 900, 100),
    "key_repeat_rate": ("keyboard repeat rate", 0, 31, 4),
    "key_repeat_delay": ("keyboard repeat delay", 0, 3, 1),
}
SETTINGS = list(RANGES) + ["mouse_acceleration", "swap_buttons", "show"]


# ── pure logic ───────────────────────────────────────────────────────────────
def clamp(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))


def percent_to_speed(pct: float) -> int:
    """0-100 % -> 1-20."""
    return clamp(round(float(pct) * 20 / 100), 1, 20)


def speed_to_percent(n: int) -> int:
    return clamp(int(n) * 5, 0, 100)


def relative(setting: str, current: int, direction: str | None = None, change: int | None = None) -> int:
    """New value after a relative change. direction up = faster/more (for double_click: faster = shorter time)."""
    _, lo, hi, step = RANGES[setting]
    if change is not None:
        delta = int(change)
    else:
        d = str(direction or "").lower()
        delta = step if d in ("up", "faster", "more", "increase") else -step if d in ("down", "slower", "less", "decrease") else 0
        if setting == "double_click":
            delta = -delta          # a faster double-click needs a shorter window
        if setting == "key_repeat_delay":
            delta = -delta          # "faster" repeat = shorter delay
    return clamp(current + delta, lo, hi)


def accel_enabled(vals) -> bool:
    return len(vals) >= 3 and int(vals[2]) != 0


def describe(snapshot: dict) -> str:
    return (f"mouse speed {speed_to_percent(snapshot['mouse_speed'])}% ({snapshot['mouse_speed']}/20), "
            f"acceleration {'on' if snapshot['mouse_acceleration'] else 'off'}, "
            f"buttons {'swapped (left-handed)' if snapshot['swap_buttons'] else 'normal'}, "
            f"scroll {snapshot['scroll_lines']} lines, double-click {snapshot['double_click']} ms, "
            f"key repeat rate {snapshot['key_repeat_rate']}/31, key repeat delay {snapshot['key_repeat_delay']}/3")


# ── Windows layer (monkeypatched in tests) ───────────────────────────────────
def _user32():
    import ctypes
    return ctypes, ctypes.windll.user32


def _spi_get(action: int) -> int:
    ctypes, u = _user32()
    v = ctypes.c_uint(0)
    if not u.SystemParametersInfoW(action, 0, ctypes.byref(v), 0):
        raise OSError(f"SystemParametersInfo get 0x{action:02x} failed")
    return int(v.value)


def _spi_set(action: int, value: int, *, in_pv: bool = False) -> None:
    ctypes, u = _user32()
    ok = (u.SystemParametersInfoW(action, 0, ctypes.c_void_p(int(value)), SPIF) if in_pv
          else u.SystemParametersInfoW(action, int(value), None, SPIF))
    if not ok:
        raise OSError(f"SystemParametersInfo set 0x{action:02x} failed")


def _get_accel() -> list:
    ctypes, u = _user32()
    arr = (ctypes.c_int * 3)()
    if not u.SystemParametersInfoW(SPI_GETMOUSE, 0, arr, 0):
        raise OSError("SPI_GETMOUSE failed")
    return list(arr)


def _set_accel(vals: list) -> None:
    ctypes, u = _user32()
    arr = (ctypes.c_int * 3)(*vals)
    if not u.SystemParametersInfoW(SPI_SETMOUSE, 0, arr, SPIF):
        raise OSError("SPI_SETMOUSE failed")


def _get_swap() -> bool:
    _, u = _user32()
    return bool(u.GetSystemMetrics(SM_SWAPBUTTON))


def _set_swap(on: bool) -> None:
    _, u = _user32()
    u.SwapMouseButton(1 if on else 0)


def _get_dct() -> int:
    _, u = _user32()
    return int(u.GetDoubleClickTime())


def _set_dct(ms: int) -> None:
    _, u = _user32()
    if not u.SetDoubleClickTime(int(ms)):
        raise OSError("SetDoubleClickTime failed")


_GETTERS = {
    "mouse_speed": lambda: _spi_get(SPI_GETMOUSESPEED),
    "scroll_lines": lambda: _spi_get(SPI_GETWHEELSCROLLLINES),
    "double_click": lambda: _get_dct(),
    "key_repeat_rate": lambda: _spi_get(SPI_GETKEYBOARDSPEED),
    "key_repeat_delay": lambda: _spi_get(SPI_GETKEYBOARDDELAY),
    "mouse_acceleration": lambda: accel_enabled(_get_accel()),
    "swap_buttons": lambda: _get_swap(),
}


def _get(setting: str):
    return _GETTERS[setting]()


def _set(setting: str, value) -> None:
    if setting == "mouse_speed":
        _spi_set(SPI_SETMOUSESPEED, value, in_pv=True)
    elif setting == "scroll_lines":
        _spi_set(SPI_SETWHEELSCROLLLINES, value)
    elif setting == "double_click":
        _set_dct(value)
    elif setting == "key_repeat_rate":
        _spi_set(SPI_SETKEYBOARDSPEED, value)
    elif setting == "key_repeat_delay":
        _spi_set(SPI_SETKEYBOARDDELAY, value)
    elif setting == "mouse_acceleration":
        _set_accel(list(ACCEL_ON if value else ACCEL_OFF))
    elif setting == "swap_buttons":
        _set_swap(bool(value))


# ── tool ─────────────────────────────────────────────────────────────────────
PLUGIN = {
    "name": "input_settings",
    "description": (
        "Mouse and keyboard settings of this PC: mouse speed, mouse acceleration (enhance pointer precision), swap "
        "mouse buttons (left-handed), scroll wheel lines, double-click speed, keyboard repeat rate and repeat delay; "
        "setting=show reads them all. Give value (absolute: mouse_speed in percent 0-100, scroll_lines, double_click "
        "in ms 200-900, key_repeat_rate 0-31, key_repeat_delay 0-3) or direction up/down (faster/slower, more/less) "
        "or change (relative number in the setting's own unit). Booleans use enabled. Undoable."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "setting": {"type": "STRING", "enum": SETTINGS},
            "value": {"type": "INTEGER", "description": "Absolute level"},
            "direction": {"type": "STRING", "enum": ["up", "down"], "description": "faster/more = up, slower/less = down"},
            "change": {"type": "INTEGER", "description": "Relative change in the setting's own unit (mouse_speed: 1-20 steps)"},
            "enabled": {"type": "BOOLEAN", "description": "For mouse_acceleration / swap_buttons; omit swap to toggle"},
        },
        "required": ["setting"],
    },
    "tier": "extra",
    "brief": "Mouse/keyboard settings: speed, acceleration, swap buttons, scroll, double-click, key repeat.",
}


def _snapshot() -> dict:
    return {k: _get(k) for k in _GETTERS}


def _undo(label: str, fn) -> None:
    try:
        from core.undo import push_undo
        push_undo(label, fn)
    except Exception:
        pass


def _target(setting: str, p: dict, current):
    """The new value for the request, or None when nothing was specified."""
    if setting in ("mouse_acceleration", "swap_buttons"):
        if p.get("enabled") is not None:
            return bool(p["enabled"])
        if setting == "swap_buttons" and p.get("value") is None:
            return not current
        return None if p.get("value") is None else bool(p["value"])
    if p.get("value") is not None:
        v = p["value"]
        if setting == "mouse_speed":
            return percent_to_speed(v)
        _, lo, hi, _s = RANGES[setting]
        return clamp(v, lo, hi)
    if p.get("direction") or p.get("change") is not None:
        return relative(setting, int(current), p.get("direction"), p.get("change"))
    return None


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    setting = str(p.get("setting") or "show").lower().strip()
    try:
        if not WINDOWS:
            return outcome.failed("input_settings", "mouse and keyboard settings are only available on Windows")
        if setting == "show":
            text = describe(_snapshot())
            try:
                if player:
                    player.show_content("Mouse and keyboard", text)
            except Exception:
                pass
            return outcome.done("input_settings_show", summary=text)
        if setting not in _GETTERS:
            return outcome.failed("input_settings", "unknown setting", setting=setting)
        current = _get(setting)
        new = _target(setting, p, current)
        if new is None:
            return outcome.ask("input_settings", "What level should it be, or faster/slower?", setting=setting)
        if new == current:
            return outcome.done("input_settings", setting=setting, value=new, unchanged=True)
        _set(setting, new)
        back = _get(setting)
        if back != new:
            return outcome.unverified("input_settings", "Windows did not report the new value back",
                                      setting=setting, wanted=new, now=back)
        _undo(f"{setting} -> {new}", lambda s=setting, old=current: (_set(s, old), f"{s} restored")[1])
        shown = f"{speed_to_percent(back)}%" if setting == "mouse_speed" else back
        return outcome.done("input_settings", setting=setting, value=shown, previous=current, verified=True)
    except Exception as e:
        return outcome.failed("input_settings", f"{type(e).__name__}: {e}", setting=setting)
