"""
core/phone_events.py — things the phone tells the PC on its own.

    share        "Share → Jarvis" in any phone app: the text goes on the PC clipboard, a link opens in the
                 browser (switch off in CONVERSATION & PRESENCE), and a card shows what arrived.
    phone_event  battery_low: the phone is running out; Jarvis says so (or shows a card if you're busy).
                 network: the phone's Wi-Fi changed (wifi + ip) — home/away for home routines (core/home).
                 ac_sent: the phone sent the AC a code by itself (command, at = epoch seconds; it can arrive
                 later, when the link is back), so the AC's state and energy log stay right.
                 focus: focus time began or ended on the phone, or how it stands when the phone links
                 (plugins/focus_guard.py runs this PC's half).
                 ir_saved: an IR code was saved on the phone (device, button, code); it is kept here too.

The shared text is the user's own, but it is still treated as data: nothing in it is acted on except opening
a link the user shared on purpose.
"""
from __future__ import annotations

import re
import time

_last_battery_note = 0.0
URL = re.compile(r"https?://\S+")


def _setting(key: str, default):
    try:
        from memory.config_manager import get_plugin_setting
        return get_plugin_setting("conversation", key, default)
    except Exception:
        return default


def handle(data: dict) -> str:
    """Called by the dashboard for 'share' and 'phone_event' messages from a linked phone. Returns what it did."""
    kind = str(data.get("type") or "")
    if kind == "share":
        return _share(str(data.get("text") or "")[:20000])
    if kind == "phone_event" and str(data.get("event")) == "battery_low":
        return _battery_low(data.get("level"))
    if kind == "phone_event" and str(data.get("event")) == "charged":
        return _charged(data.get("level"))
    if kind == "phone_event" and str(data.get("event")) == "network":
        try:
            from core.home import service
            return service.on_network(bool(data.get("wifi")), str(data.get("ip") or "")[:64])
        except Exception as e:
            return f"home presence: {e}"
    if kind == "phone_event" and str(data.get("event")) == "ac_sent":
        return ac_sent(str(data.get("command") or "")[:40], data.get("at"))
    if kind == "phone_event" and str(data.get("event")) == "focus":
        from core import hub_role
        if hub_role.is_box():
            return ""                               # nobody sits at the hub
        from plugins import focus_guard
        return focus_guard.from_phone(data)
    if kind == "phone_event" and str(data.get("event")) == "ir_saved":
        return _ir_saved(data)
    return ""


def ac_sent(command: str, at) -> str:
    from datetime import datetime
    from core.home import ac_state, link
    now = datetime.now()
    try:
        when = min(now, datetime.fromtimestamp(float(at)))
    except (TypeError, ValueError, OverflowError, OSError):
        when = now
    known = ac_state.state().get("updated")
    if not ac_state.interpret(command) or (known and when < datetime.fromisoformat(known)):
        return ""                                   # not a code we know, or something newer is recorded already
    ac_state.record(command, when)
    link.ac_sent(command)
    return f"AC {command}"


def _ir_saved(data: dict) -> str:
    from core.home import ircodes
    device, button = ircodes.slug(data.get("device")), ircodes.slug(data.get("button"))
    try:
        code = ircodes.one(str(data.get("code") or "")[:20000])
    except ValueError:
        return ""
    if not device or not button:
        return ""
    # Through the tools, so the hub gets it as well when this isn't the hub.
    if device == "ac":
        from plugins import aircon
        aircon.run({"action": "set_code", "command": button, "code": code})
    else:
        from plugins import ir_remote
        ir_remote.run({"action": "save_code", "device": device, "button": button, "code": code})
    return f"saved {device} {button}"


def _share(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    from core.home import phone_relay
    if phone_relay.keep_text(text):
        return "kept for the PC in use"
    did = []
    try:
        import pyperclip
        pyperclip.copy(text)
        did.append("copied to the clipboard")
    except Exception:
        pass
    link = URL.search(text)
    if link and bool(_setting("open_shared_links", True)):
        try:
            import webbrowser
            webbrowser.open(link.group(0).rstrip(").,;'\""))
            did.append("opened the link")
        except Exception:
            pass
    try:
        from core import addons, transcript
        addons.notice("FROM YOUR PHONE", text[:1500] + ("\n\n(" + ", ".join(did) + ")" if did else ""), "info")
        transcript.append("You (shared from phone)", text[:2000])
    except Exception:
        pass
    return ", ".join(did) or "shown"


def _battery_low(level) -> str:
    global _last_battery_note
    now = time.time()
    if now - _last_battery_note < 30 * 60:              # once per half hour is plenty
        return ""
    _last_battery_note = now
    try:
        pct = int(level)
    except (TypeError, ValueError):
        pct = -1
    try:
        from core import addons
        where = f"{pct}%" if pct >= 0 else "low"
        addons.notify("PHONE BATTERY LOW", f"Your phone is at {where}.",
                      f"The user's phone battery is {where}. Mention it briefly (one short sentence), "
                      "suggesting they charge it.", kind="phone battery", expires_min=30)
    except Exception:
        pass
    return "told"


def _charged(level) -> str:
    """The phone reached the charge level asked for with phone_vitals charge_alert."""
    try:
        pct = int(level)
    except (TypeError, ValueError):
        pct = -1
    try:
        from core import addons
        where = f"{pct}%" if pct >= 0 else "the level you asked for"
        addons.notify("PHONE CHARGED", f"Your phone is at {where}.",
                      f"The user's phone has charged to {where}, as they asked to be told. Say so in one short "
                      "sentence, so they can unplug it.", asked=True, expires_min=60)
    except Exception:
        pass
    return "told"
