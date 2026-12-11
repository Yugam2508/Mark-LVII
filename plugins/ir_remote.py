"""
plugins/ir_remote.py — any infrared remote (TV, fan, speaker, projector, LED strip) through the phone's IR blaster.

    "Save this as the TV power button: 0000 006D …"     action=save_code device=tv button=power code=…
    "TV power" / "turn the TV off"                      action=press device=tv button=power | off
    "Fan speed up three times"                          action=press device=fan button=speed_up repeat=3
    "What remotes do you have?" / "TV buttons"          action=list / buttons device=tv
    "Forget the projector"                              action=delete device=projector

The AC has its own tool (aircon) because an AC remote sends its whole state; these remotes send buttons.
Codes are Pronto hex ("0000 …") or raw "38000,9000,4500,…", the same as aircon; find them for your model in
an IR code database. Saved in plugin settings, so they follow you to your other PCs.

ON AND OFF
    Many TVs and fans only have a POWER toggle. "TV off" uses an "off" code when one is saved, and otherwise
    presses power and says it is a toggle (it can't know whether the TV was on).

Lights/plugs from Home Assistant win: home_assistant falls back to this tool only for a name it can't find
there, so "bedroom fan on" in a home routine works with either.
"""
from __future__ import annotations

import re

from core import outcome
from memory.config_manager import get_plugin_setting, save_plugin_config

NAMESPACE = "ir_remote"
ALIASES = {"turn_on": "on", "power_on": "on", "turn_off": "off", "power_off": "off", "vol_up": "volume_up",
           "volume_+": "volume_up", "louder": "volume_up", "vol_down": "volume_down", "quieter": "volume_down",
           "softer": "volume_down", "faster": "speed_up", "slower": "speed_down", "toggle": "power",
           "oscillate": "swing", "rotate": "swing"}


def _key(s: str) -> str:
    s = re.sub(r"\b(the|my|button)\b", " ", str(s or "").lower())
    s = re.sub(r"[^a-z0-9+]+", "_", s).strip("_")
    return ALIASES.get(s, s)


def devices() -> dict:
    d = get_plugin_setting(NAMESPACE, "devices", {}) or {}
    return {k: dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def find_device(name: str, devs: dict | None = None) -> str | None:
    devs = devices() if devs is None else devs
    k = _key(name)
    if not k:
        return None
    if k in devs:
        return k
    hits = [d for d in devs if k in d or d in k]
    return hits[0] if len(hits) == 1 else None


def resolve(button: str, buttons: dict) -> tuple[str | None, bool]:
    """(code name to send, is_toggle) for a spoken button."""
    b = _key(button) or "power"
    if b in buttons:
        return b, b == "power"
    if b in ("on", "off") and "power" in buttons:
        return "power", True
    hits = [x for x in buttons if b in x]
    return (hits[0], False) if len(hits) == 1 else (None, False)


def press(device: str, button: str, repeat: int = 1) -> str:
    dev = find_device(device)
    if not dev:
        have = ", ".join(sorted(devices())) or "none yet"
        return outcome.failed("ir remote", f"no remote saved for '{device}' (saved: {have})")
    buttons = devices()[dev]
    name, toggle = resolve(button, buttons)
    if not name:
        return outcome.ask("ir remote", f"Which button on the {dev}? Saved: {', '.join(sorted(buttons))}")
    repeat = max(1, min(int(repeat or 1), 20))
    try:
        from plugins.phone_control import phone
        r = phone("ir_send", {"code": buttons[name], "repeat": 1}, 10)
        for _ in range(repeat - 1):
            if not r.get("ok"):
                break
            r = phone("ir_send", {"code": buttons[name], "repeat": 1}, 10)
    except Exception as e:
        return outcome.failed("ir remote", str(e)[:160])
    if not r.get("ok"):
        return outcome.failed("ir remote", r.get("text") or "the phone didn't answer")
    facts = {"device": dev, "button": name, "times": repeat}
    if toggle and _key(button) in ("on", "off"):
        facts["note"] = "power is a toggle on this remote, so it may have done the opposite"
    return outcome.unverified("ir remote", "the phone sent the IR code; the device doesn't report back", **facts)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "press").lower()
    try:
        if action == "press":
            return press(p.get("device", ""), p.get("button", ""), int(float(p.get("repeat") or 1)))
        if action == "save_code":
            from plugins.aircon import valid_code
            dev, btn = _key(p.get("device", "")), _key(p.get("button", ""))
            code = re.sub(r"\s+", " ", str(p.get("code") or "").strip())
            if not dev or not btn:
                return outcome.ask("ir remote", "Which device and which button is this code for?")
            if not valid_code(code):
                return outcome.failed("ir remote", "that isn't Pronto hex (starting 0000) or a raw 'frequency,on,off,…' list")
            devs = devices()
            devs.setdefault(find_device(dev, devs) or dev, {})[btn] = code
            save_plugin_config(NAMESPACE, {"devices": devs})
            return outcome.done("saved IR button", device=dev, button=btn)
        if action == "list":
            devs = devices()
            return outcome.done("IR remotes", items="; ".join(f"{d} ({len(b)} buttons)" for d, b in sorted(devs.items()))
                                or "none yet")
        if action == "buttons":
            dev = find_device(p.get("device", ""))
            if not dev:
                return outcome.ask("ir remote", "Which remote?")
            return outcome.done("IR buttons", device=dev, buttons=", ".join(sorted(devices()[dev])))
        if action == "delete":
            devs = devices()
            dev = find_device(p.get("device", ""), devs)
            if not dev:
                return outcome.ask("ir remote", "Which remote should I forget?")
            if p.get("button"):
                devs[dev].pop(_key(p["button"]), None)
            else:
                devs.pop(dev)
            save_plugin_config(NAMESPACE, {"devices": devs})
            return outcome.done("IR remote updated", device=dev, removed=p.get("button") or "whole remote")
        return outcome.failed("ir_remote", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"ir_remote {action}", str(e)[:160])


PLUGIN = {
    "name": "ir_remote",
    "description": (
        "Infrared remotes other than the AC (TV, fan, speaker, projector, LED strip) through the phone's IR "
        "blaster: press a button ('TV power', 'fan speed up twice', 'TV volume down 5 times'), save a pasted "
        "IR code for a device's button, list remotes or buttons, forget one. Use aircon for the air conditioner."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["press", "save_code", "list", "buttons", "delete"]},
            "device": {"type": "STRING", "description": "tv, fan, speaker, projector…"},
            "button": {"type": "STRING", "description": "power, on, off, volume_up, mute, input, speed_up…"},
            "repeat": {"type": "NUMBER", "description": "press: how many times (1-20)"},
            "code": {"type": "STRING", "description": "save_code: Pronto hex or raw 'freq,on,off,…'"},
        },
        "required": ["action"],
    },
}
