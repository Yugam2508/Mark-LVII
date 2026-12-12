"""
core/home/steps.py — a routine step in plain words, turned into something that can run without a model.

    "AC on"                      tool  aircon          {"action": "send", "command": "on"}
    "AC to 24"                   tool  aircon          {"action": "send", "temperature": 24}
    "keep the room at 25"        tool  ac_comfort      {"action": "hold", "target": 25}
    "AC sleep curve from 24"     tool  ac_comfort      {"action": "sleep", "start": 24}
    "phone on do not disturb"    tool  phone_control   {"action": "dnd", "on": True}
    "phone silent"               tool  phone_control   {"action": "ringer", "mode": "silent"}
    "alarm 7:15"                 tool  phone_control   {"action": "alarm", "hour": 7, "minute": 15}
    "lock the pc"                tool  computer_settings {"action": "lock_screen"}
    "pc volume 30"               tool  computer_settings {"action": "volume_set", "value": "30"}
    "bedroom light off"          tool  home_assistant  {"action": "turn_off", "target": "bedroom light"}
    "scene movie"                tool  home_assistant  {"action": "scene", "target": "movie"}
    "tv volume up 3 times"       tool  ir_remote       {"action": "press", "device": "tv", "button": "volume up", "repeat": 3}
    "study mode"                 tool  modes           {"action": "set", "mode": "study"}
    "pause music"                tool  spotify_control {"action": "pause"}
    "play lofi on spotify"       tool  spotify_control {"action": "play", "query": "lofi"}
    "wait 5 minutes"             wait  300 seconds
    "say welcome home"           say   (Jarvis says it, phrased in the user's language)
    "echo say dinner is ready"   echo  (the Amazon Echo says it, through Voice Monkey)
    "alexa routine lights"       alexa (fires an Alexa routine, through Voice Monkey)
    anything else                ask   (handed to Jarvis to do with its normal tools)

Why not hand every step to the model, like protocols do? A routine runs when nobody is talking to Jarvis —
at 23:30, when the phone leaves home, when Alexa asks — and often on a machine where no voice session is
open (the hub). The steps people put in home routines are a small, fixed set, and doing those directly is
instant, works offline, and costs nothing. The model is still there for the rest ("ask" steps).

Standard library only: this module also runs on the Raspberry Pi hub.
"""
from __future__ import annotations

import re

AC = r"(?:the\s+)?(?:ac|a/c|a\.c\.|aircon|air\s*con(?:ditioner|ditioning)?)"
MODES = ("normal", "work", "study", "music", "watching", "gaming")
HA_WORDS = ("light", "lights", "lamp", "plug", "fan", "strip", "led", "bulb", "heater", "purifier",
            "humidifier", "tv", "switch", "socket", "kettle")


def _num(s) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def _tool(text: str, name: str, **args) -> dict:
    return {"text": text, "type": "tool", "tool": name, "args": args}


def parse(text: str) -> dict:
    """One step in the user's words -> a step dict. Never raises; unknown steps become 'ask'."""
    raw = " ".join(str(text or "").split()).strip(" .;,")
    t = raw.lower()
    t = re.sub(r"^(?:please\s+|and\s+|then\s+)+", "", t)
    t = re.sub(r"^turn\s+(on|off)\s+(?:the\s+)?(.+)$", r"\2 \1", t)       # "turn off the AC" -> "ac off"
    t = re.sub(r"^switch\s+(on|off)\s+(?:the\s+)?(.+)$", r"\2 \1", t)
    t = re.sub(r"^(?:turn|switch|set|put)\s+", "", t)
    t = re.sub(r"\bmy\s+", "", t)

    if not t:
        return {"text": raw, "type": "ask"}

    # ── waiting ──
    m = re.match(r"^(?:wait|pause|delay)(?:\s+for)?\s+(\d+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)$", t)
    if m:
        n = int(m.group(1))
        secs = n if m.group(2).startswith("s") else n * 60
        return {"text": raw, "type": "wait", "seconds": max(1, min(secs, 3 * 3600))}

    # ── speech ──
    m = re.match(r"^(?:echo|alexa)\s+(?:say|says|announce)s?:?\s+(.+)$", t)
    if m:
        return {"text": raw, "type": "echo", "speech": raw[len(raw) - len(m.group(1)):]}
    m = re.match(r"^(?:run\s+)?(?:the\s+)?alexa\s+routine:?\s+(.+)$", t)
    if m:
        return {"text": raw, "type": "alexa", "routine": m.group(1).strip()}
    m = re.match(r"^(?:say|announce):?\s+(.+)$", t)
    if m:
        return {"text": raw, "type": "say", "speech": raw[len(raw) - len(m.group(1)):]}

    # ── the AC (plugins/aircon.py, the phone's IR blaster) ──
    m = re.match(rf"^{AC}\s+(on|off)$", t)
    if m:
        return _tool(raw, "aircon", action="send", command=m.group(1))
    m = re.match(rf"^{AC}(?:\s+on)?\s+(?:to|at)\s+(\d{{2}})(?:\s*(?:°c?|degrees?|c))?$", t) \
        or re.match(rf"^{AC}\s+(\d{{2}})(?:\s*(?:°c?|degrees?|c))?$", t)
    if m:
        return _tool(raw, "aircon", action="send", temperature=int(m.group(1)))
    m = re.match(rf"^(?:keep|hold)\s+(?:the\s+)?(?:room|bedroom|it)\s+(?:at\s+)?(\d{{2}})(?:\s*(?:°c?|degrees?|c))?$", t) \
        or re.match(rf"^{AC}\s+(?:hold|keep)\s+(?:at\s+)?(\d{{2}})(?:\s*(?:°c?|degrees?|c))?$", t)
    if m:
        return _tool(raw, "ac_comfort", action="hold", target=int(m.group(1)))
    m = re.match(rf"^(?:make\s+)?(?:the\s+)?(?:ac|aircon|it|room)?\s*(?:a\s+(?:bit|little|degree)\s+)?(cooler|colder|warmer)$", t) \
        or re.match(rf"^{AC}\s+(?:a\s+(?:bit|little)\s+)?(cooler|colder|warmer)$", t)
    if m:
        return _tool(raw, "ac_comfort", action="nudge", delta=1 if m.group(1) == "warmer" else -1)
    m = re.match(rf"^{AC}\s+sleep\s+curve(?:\s+(?:from\s+)?(\d{{2}}))?$", t)
    if m:
        return _tool(raw, "ac_comfort", action="sleep", **({"start": int(m.group(1))} if m.group(1) else {}))
    m = re.match(rf"^{AC}\s+(?:to\s+|on\s+)?(cool|dry|fan|auto|heat|eco|sleep|turbo|quiet)(?:\s+mode)?$", t)
    if m:
        return _tool(raw, "aircon", action="send", command=m.group(1))

    # ── the phone ──
    if re.match(r"^(?:the\s+)?phone\s+(?:on\s+)?(?:dnd|do\s+not\s+disturb)(?:\s+on)?$", t) \
            or t in ("dnd on", "do not disturb on", "do not disturb"):
        return _tool(raw, "phone_control", action="dnd", on=True)
    if re.match(r"^(?:the\s+)?phone\s+(?:dnd|do\s+not\s+disturb)\s+off$", t) \
            or t in ("dnd off", "do not disturb off") or re.match(r"^(?:the\s+)?phone\s+off\s+(?:dnd|do not disturb)$", t):
        return _tool(raw, "phone_control", action="dnd", on=False)
    m = re.match(r"^(?:the\s+)?phone\s+(?:to\s+|on\s+)?(silent|vibrate|normal|ring|loud)$", t)
    if m:
        mode = {"ring": "normal", "loud": "normal"}.get(m.group(1), m.group(1))
        return _tool(raw, "phone_control", action="ringer", mode=mode)
    m = re.match(r"^(?:an?\s+)?(?:phone\s+)?alarm\s+(?:for\s+|at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?$", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and h < 12:
            h += 12
        if m.group(3) == "am" and h == 12:
            h = 0
        if h < 24 and mi < 60:
            return _tool(raw, "phone_control", action="alarm", hour=h, minute=mi, label="Jarvis")
    m = re.match(r"^(?:the\s+)?phone\s+volume\s+(?:to\s+)?(\d{1,3})%?$", t)
    if m:
        return _tool(raw, "phone_control", action="volume", level=min(100, int(m.group(1))))
    if re.match(r"^lock\s+(?:the\s+)?phone$", t):
        return _tool(raw, "phone_control", action="lock")

    # ── the PC ──
    if re.match(r"^lock\s+(?:the\s+|this\s+)?(?:pc|computer|laptop|screen)$", t) or t in ("pc lock", "lock"):
        return _tool(raw, "computer_settings", action="lock_screen")
    m = re.match(r"^(?:the\s+)?(?:pc\s+|computer\s+)?volume\s+(?:to\s+)?(\d{1,3})%?$", t)
    if m:
        return _tool(raw, "computer_settings", action="volume_set", value=str(min(100, int(m.group(1)))))
    if t in ("mute", "mute the pc", "pc mute", "mute pc"):
        return _tool(raw, "computer_settings", action="mute")
    if t in ("unmute", "unmute the pc", "pc unmute", "unmute pc"):
        return _tool(raw, "computer_settings", action="unmute")
    if re.match(r"^(?:screen|display|monitor)s?\s+off$", t) or t == "sleep the display":
        return _tool(raw, "computer_settings", action="sleep_display")
    m = re.match(r"^(?:the\s+)?(?:pc\s+|screen\s+)?brightness\s+(?:to\s+)?(\d{1,3})%?$", t)
    if m:
        return _tool(raw, "computer_settings", action="brightness_set", value=str(min(100, int(m.group(1)))))

    # ── modes and music ──
    m = re.match(r"^(?:jarvis\s+)?(?:to\s+)?(\w+)\s+mode(?:\s+on)?$", t)
    if m and m.group(1) in MODES:
        return _tool(raw, "modes", action="set", mode=m.group(1))
    if re.match(r"^(?:pause|stop)\s+(?:the\s+)?(?:music|spotify)$", t) or t in ("music off", "spotify off"):
        return _tool(raw, "spotify_control", action="pause")
    if re.match(r"^(?:resume|continue)\s+(?:the\s+)?(?:music|spotify)$", t) or t in ("music on", "spotify on"):
        return _tool(raw, "spotify_control", action="resume")
    m = re.match(r"^play\s+(.+?)\s+on\s+spotify$", t) or re.match(r"^play\s+(?:music:?\s+)?(.+)$", t)
    if m and m.group(1) not in ("music",):
        q = raw[-len(m.group(1)) - (len(" on spotify") if t.endswith(" on spotify") else 0):]
        q = re.sub(r"\s+on\s+spotify$", "", q, flags=re.I)
        return _tool(raw, "spotify_control", action="play", query=q)

    # ── IR remotes other than the AC (plugins/ir_remote.py): "tv volume up", "fan speed up 3 times" ──
    m = re.match(r"^(?:press\s+)?(?:the\s+)?(tv|television|fan|speaker|soundbar|projector|strip|led strip)\s+"
                 r"(?!on$|off$)([a-z0-9 _+]+?)(?:\s+(\d{1,2})\s+times?)?$", t)
    if m:
        args = {"action": "press", "device": m.group(1).replace("television", "tv"), "button": m.group(2).strip()}
        if m.group(3):
            args["repeat"] = int(m.group(3))
        return _tool(raw, "ir_remote", **args)

    # ── lights, plugs and scenes (plugins/home_assistant.py) ──
    m = re.match(r"^(?:activate\s+|run\s+)?(?:the\s+)?scene:?\s+(.+)$", t) or re.match(r"^(?:activate\s+)?(.+?)\s+scene$", t)
    if m:
        return _tool(raw, "home_assistant", action="scene", target=m.group(1).strip())
    m = re.match(r"^(?:the\s+)?(.+?)\s+(on|off)$", t)
    if m and any(w in m.group(1).split() for w in HA_WORDS):
        target = m.group(1).strip()
        return _tool(raw, "home_assistant", action="turn_" + m.group(2), target=target)

    return {"text": raw, "type": "ask"}


def split(text) -> list[str]:
    """'a; b, then c' / a list -> clean step texts (same rules as plugins/protocols.py)."""
    if isinstance(text, list):
        parts = [str(x) for x in text]
    else:
        s = str(text or "")
        s = re.sub(r"\s*\b(?:and then|then|after that|next|finally)\b\s*", ";", s, flags=re.I)
        s = re.sub(r"(?:^|\s)\d+[.)]\s+", ";", s)
        parts = re.split(r"[;\n]+", s)
        if len(parts) == 1:
            parts = s.split(",")
    return [p.strip(" .,-–—") for p in parts if p.strip(" .,-–—")]


def describe(step: dict) -> str:
    """How a parsed step reads back, so the user can see what Jarvis understood."""
    kind = step.get("type")
    if kind == "tool":
        args = ", ".join(f"{k}={v}" for k, v in (step.get("args") or {}).items())
        return f"{step['text']}  →  {step['tool']}({args})"
    if kind == "wait":
        s = int(step.get("seconds") or 0)
        return f"{step['text']}  →  wait {s // 60} min" if s >= 60 else f"{step['text']}  →  wait {s} s"
    if kind == "say":
        return f"{step['text']}  →  Jarvis says it"
    if kind == "echo":
        return f"{step['text']}  →  the Echo says it"
    if kind == "alexa":
        return f"{step['text']}  →  Alexa routine '{step.get('routine')}'"
    return f"{step['text']}  →  Jarvis works it out"
