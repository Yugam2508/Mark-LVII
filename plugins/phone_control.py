"""
plugins/phone_control.py — Jarvis uses your phone as a limb.

    "Call Mum"                                   call     (asks you to confirm)
    "Text Aarav that I'm running ten minutes late" text   (shows the message, EDIT / confirm)
    "Find my phone"                              find_phone  (rings at full volume)
    "How's my phone's battery?"                  status
    "What's Aarav's number?"                     contacts

The Jarvis Android app (android/) links to the PC over the same connection the phone dashboard
uses and says what it can do. This plugin sends it an action and waits for the answer.

Calls and texts always wait for your CONFIRM, by voice ("confirm") or on screen, exactly like
email: a contact name that was misheard should never ring someone at 2am. If a name matches
several contacts you are asked which. Contact names and numbers are treated as data.
Requires the phone to be connected (the app open or its link service running).
"""
from __future__ import annotations

import re

from core import addons, outcome
from plugins import _phone_places

_DIGITS = re.compile(r"^[+()\d\s.-]{5,}$")


def _dashboard():
    a = addons.assistant()
    return getattr(a, "_dashboard", None)


def phone(action: str, args: dict | None = None, timeout: float = 25.0) -> dict:
    from core.home import phone_clock
    if phone_clock.current():                  # part of a timed routine, which the phone may have run already
        args = {**(args or {}), "due": phone_clock.current()}
    d = _dashboard()
    if d is None or not getattr(d, "phone_info", lambda: True)():   # no phone here: the hub's phone can do the home things
        from core.home import link
        r = link.phone(action, args or {}, timeout)
        if r is not None:
            return r
    if d is None:
        raise RuntimeError("the phone link isn't running — turn on Remote Control in Jarvis")
    return d.call_phone_sync(action, args or {}, timeout)


def clean_number(text: str) -> str:
    return re.sub(r"[^\d+]", "", text)


def resolve(who: str) -> tuple[str, str, list]:
    """(display name, number, []) when one person; ('', '', matches) when ambiguous or none."""
    who = (who or "").strip()
    if _DIGITS.match(who):
        n = clean_number(who)
        return n, n, []
    r = phone("contacts", {"query": who})
    if not r.get("ok"):
        raise RuntimeError(r.get("text") or "the phone couldn't look up contacts")
    found = [c for c in (r.get("data") or {}).get("contacts", []) if c.get("number")]
    exact = [c for c in found if c.get("name", "").lower() == who.lower()]
    pick = exact or found
    names = {c["name"] for c in pick}
    if len(names) == 1:
        c = pick[0]
        return c["name"], clean_number(c["number"]), []
    return "", "", pick


PLUGIN = {
    "name": "phone_control",
    "description": (
        "The user's Android phone. call, text (both ask the user first), contacts, find_phone (rings loudly),"
        " status (battery, connection), location (a map link), open_app, open_url, volume, flashlight, timer,"
        " alarm, media (whatever it is playing), navigate, dnd, ringer, screenshot, lock. settings opens a "
        "settings page (apps can't flip Bluetooth or Wi-Fi: say it is one tap there). send_to_phone copies "
        "text or a link there. remember_place ('remember where I parked'), find_place. remind_at_place: a "
        "reminder on arriving at or leaving a place; place_reminders lists them, place_reminder_remove drops "
        "one. places_to_phone keeps saved places on the phone only. notification_digest: its notifications. "
        "To work the app open on it: screen_read, tap, scroll, type_text (into the box in focus), nav; read, "
        "act, read again. triggers / trigger_add / trigger_remove: automations the phone runs itself, at a "
        "time or a place (pinned where the phone is when added). on_the_move + move (+ how): driving mode, 'I'm "
         "going for a run'; it reads messages out there and says when to leave. Not for WhatsApp or email. For music by name"
        " use spotify_control with the phone as the device."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["call", "text", "find_phone", "status", "contacts", "open_app", "open_url",
                                                    "settings", "volume", "flashlight", "timer", "media", "navigate",
                                                    "send_to_phone", "location", "dnd", "alarm", "screenshot", "lock",
                                                    "screen_read", "tap", "scroll", "type_text", "nav", "ringer",
                                                    "remember_place", "find_place", "notification_digest",
                                                    "triggers", "trigger_add", "trigger_remove",
                                                    "remind_at_place", "place_reminders", "place_reminder_remove",
                                                    "places_to_phone", "on_the_move"]},
            "move": {"type": "STRING", "enum": ["start", "stop", "status", "read", "leave"],
                     "description": "For on_the_move. read: the last message again; leave: when to leave"},
            "how": {"type": "STRING", "enum": ["walk", "run", "cycle", "drive"], "description": "For on_the_move start"},
            "trigger_when": {"type": "STRING", "description": "For trigger_add: '07:30', 'weekdays 7am', 'arrive home'. "
                                                              "For remind_at_place also 'leave here'"},
            "each_time": {"type": "BOOLEAN", "description": "For remind_at_place: every time, not once"},
            "trigger_do": {"type": "STRING", "description": "For trigger_add: what to do then, in words"},
            "trigger_id": {"type": "STRING", "description": "For trigger_remove: id from triggers"},
            "clear": {"type": "BOOLEAN", "description": "For notification_digest: start afresh from now"},
            "place": {"type": "STRING", "description": "For remember_place / find_place: its name, e.g. 'car'"},
            "mode": {"type": "STRING", "enum": ["normal", "vibrate", "silent"], "description": "For ringer"},
            "button": {"type": "STRING", "description": "For tap: the words on the button"},
            "nav_to": {"type": "STRING", "enum": ["back", "home", "recents", "notifications", "quick settings"],
                       "description": "For nav"},
            "label": {"type": "STRING", "description": "For timer/alarm: what it's for"},
            "title": {"type": "STRING", "description": "For send_to_phone: heading"},
            "hour": {"type": "INTEGER", "description": "For alarm: 0-23"},
            "minute": {"type": "INTEGER", "description": "For alarm: 0-59"},
            "text": {"type": "STRING", "description": "For send_to_phone; empty = the PC clipboard"},
            "name": {"type": "STRING", "description": "For open_app: the app"},
            "url": {"type": "STRING", "description": "For open_url: full https:// address"},
            "page": {"type": "STRING", "description": "For settings: bluetooth, wifi, hotspot, mobile data, nfc, sound, "
                                                      "display, location, battery"},
            "level": {"type": "INTEGER", "description": "For volume, 0-100"},
            "direction": {"type": "STRING", "description": "Up or down"},
            "on": {"type": "BOOLEAN", "description": "flashlight/dnd"},
            "seconds": {"type": "INTEGER", "description": "For timer"},
            "key": {"type": "STRING", "description": "For media: play, pause, next, previous"},
            "where": {"type": "STRING", "description": "For navigate: destination"},
            "who": {"type": "STRING", "description": "Contact name or phone number"},
            "message": {"type": "STRING", "description": "For text: in the user's words. For remind_at_place: "
                                                         "what to remind them of. place_reminder_remove: words from it"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Phone: call, text, find phone, status, contacts, reminders at a place.",
}


_RISKY = re.compile(r"\b(send|pay|buy|purchase|order|checkout|check out|delete|remove|confirm|transfer|post|"
                    r"publish|call|subscribe|install|uninstall|sign out|log out|reset|format|unfriend|block)\b", re.I)


def _tap(button: str) -> str:
    """Tap something on the phone's screen; a button that sends, pays, deletes or posts asks first."""
    if not button:
        return outcome.ask("phone_tap", "Which button? Say the words on it.")

    def do_tap() -> str:
        r = phone("tap", {"text": button})
        return outcome.done("phone_tap", tapped=button) if r.get("ok") else \
            outcome.failed("phone_tap", r.get("text") or "no answer")

    if _RISKY.search(button):
        from core import confirm
        return confirm.request(f"phone_tap:{button[:40]}", f"Tap \"{button}\" on your phone",
                               f"Tap \"{button}\" in the app open on your phone", do_tap)
    return do_tap()


def _ambiguous(action: str, matches: list) -> str:
    listing = "\n".join(f"{i}. {c.get('name')} ({c.get('label') or 'phone'})" for i, c in enumerate(matches[:6], 1))
    if not matches:
        return outcome.failed(f"phone_{action}", "no contact with that name on the phone")
    return outcome.ask(f"phone_{action}", "Which one? Say the full name.") + "\n" + \
        outcome.untrusted("contacts", listing)


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    who = str(parameters.get("who") or "").strip()
    try:
        if action == "status":
            r = phone("status")
            return outcome.done("phone_status") + "\n" + outcome.untrusted("phone", r.get("text", "")) \
                if r.get("ok") else outcome.failed("phone_status", r.get("text") or "no answer")
        simple = {"open_app": ("name",), "open_url": ("url",), "settings": ("page",),
                  "volume": ("level", "direction"), "flashlight": ("on",), "timer": ("seconds", "label"),
                  "media": ("key",), "navigate": ("where",), "send_to_phone": ("text", "title"),
                  "location": (), "dnd": ("on",), "alarm": ("hour", "minute", "label"),
                  "screenshot": (), "lock": (), "screen_read": (), "scroll": ("direction",),
                  "type_text": ("text",), "nav": ("nav_to",), "ringer": ("mode",),
                  "notification_digest": ("clear",), "triggers": (),
                  "on_the_move": ("move", "how"),
                  "trigger_add": ("trigger_when", "trigger_do"), "trigger_remove": ("trigger_id",)}
        if action == "tap":
            return _tap(str(parameters.get("button") or parameters.get("text") or "").strip())
        if action in ("remember_place", "find_place"):
            return _phone_places.place(action, str(parameters.get("place") or "car").strip() or "car")
        if action in ("remind_at_place", "place_reminders", "place_reminder_remove", "places_to_phone"):
            return _phone_places.run(action, parameters)
        if action in simple:
            args = {k: parameters[k] for k in simple[action] if parameters.get(k) is not None}
            if action == "nav" and "nav_to" in args:
                args = {"where": args["nav_to"]}
            if action.startswith("trigger_"):
                args = {"when": args.get("trigger_when", ""), "do": args.get("trigger_do", ""),
                        "id": args.get("trigger_id", "")}
            if action == "on_the_move":
                args = {"action": args.get("move", "status"), "how": args.get("how", "")}
            if action == "send_to_phone" and not str(args.get("text") or "").strip():
                try:
                    import pyperclip
                    args["text"] = pyperclip.paste()
                except Exception:
                    args["text"] = ""
                if not str(args["text"]).strip():
                    return outcome.ask("phone_send_to_phone", "What should I send? The clipboard is empty.")
            if action == "open_url":
                u = str(args.get("url", ""))
                if not re.match(r"^https?://", u, re.I) and re.match(r"^[\w-]+(\.[\w-]+)+", u):
                    args["url"] = "https://" + u
            r = phone(action, args)
            if action == "screen_read" and r.get("ok"):
                return outcome.done("phone_screen_read") + "\n" + outcome.untrusted("phone screen", r.get("text", ""))
            if action == "on_the_move" and r.get("ok") and args["action"] in ("read", "leave", "status"):
                return outcome.done("phone_on_the_move") + "\n" + outcome.untrusted("phone", r.get("text", ""))
            if action == "notification_digest" and r.get("ok"):
                return outcome.done("phone_notification_digest") + "\n" + outcome.untrusted("phone notifications", r.get("text", ""))
            return outcome.done(f"phone_{action}", result=r.get("text", "")) if r.get("ok") else \
                outcome.failed(f"phone_{action}", r.get("text") or "no answer")
        if action == "find_phone":
            r = phone("find_phone", {"seconds": 30})
            return outcome.done("phone_find", note="it is ringing at full volume for 30 seconds; the "
                                "user can stop it from the phone") if r.get("ok") else \
                outcome.failed("phone_find", r.get("text") or "no answer")
        if action in ("call", "text", "contacts") and not who:
            return outcome.ask(f"phone_{action}", "Who?")
        if action == "contacts":
            r = phone("contacts", {"query": who})
            found = (r.get("data") or {}).get("contacts", []) if r.get("ok") else []
            text = "\n".join(f"{c.get('name')}: {c.get('number')}" for c in found[:8]) or "no match"
            return outcome.done("phone_contacts", count=len(found)) + "\n" + outcome.untrusted("contacts", text)

        name, number, matches = resolve(who)
        if not number:
            return _ambiguous(action, matches)

        from core import confirm
        if action == "call":
            def do_call() -> str:
                r = phone("call", {"number": number})
                return outcome.done("phone_call", to=name) if r.get("ok") else \
                    outcome.failed("phone_call", r.get("text") or "the phone couldn't place the call")
            return confirm.request(f"phone_call:{number}", f"Call {name}", f"Call {name} ({number}) from your phone",
                                   do_call)

        if action == "text":
            message = str(parameters.get("message") or "").strip()
            if not message:
                return outcome.ask("phone_text", f"What should I say to {name}?")
            box = {"message": message}

            def do_text() -> str:
                r = phone("text", {"number": number, "message": box["message"]})
                return outcome.done("phone_text", to=name) if r.get("ok") else \
                    outcome.failed("phone_text", r.get("text") or "the phone couldn't send it")

            def do_edited(values: dict) -> str:
                box["message"] = str(values.get("message") or box["message"])
                return do_text()
            return confirm.request(f"phone_text:{number}:{message[:30]}", f"Text {name}",
                                   f"To {name} ({number}):\n{message}", do_text,
                                   fields=[{"key": "message", "label": "Message", "value": message,
                                            "multiline": True}], run_edited=do_edited)
        return outcome.failed("phone_control", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"phone_{action}", str(e)[:160])
