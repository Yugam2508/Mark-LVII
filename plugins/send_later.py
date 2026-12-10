"""
plugins/send_later.py — WhatsApp messages sent at a time you choose.

    "WhatsApp Mum at 6pm: on my way home"             who=Mum message=... at=18:00
    "Message Aarav in 2 hours saying happy birthday"  who=Aarav message=... in_minutes=120
    "Text Sam tomorrow at 9 from my phone: …"         at=2026-12-11T09:00 device=phone
    "What messages are scheduled?" / "cancel the one to Mum"   action=list | cancel

You confirm (or EDIT) the message on screen when you schedule it, the same card as
an ordinary WhatsApp message; at the time it goes through the normal WhatsApp route
(plugins/messaging.py) and Jarvis tells you whether it went. If this computer was
off or asleep when it was due and it's more than 30 minutes late, it is NOT sent:
Jarvis tells you instead, so "happy birthday" never arrives a day late.

The queue stays on this computer only (memory/scheduled_messages.json), so two PCs
never send the same message twice.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from pathlib import Path

from core import addons, confirm, outcome

LATE_LIMIT = dt.timedelta(minutes=30)
_lock = threading.Lock()


def _path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "scheduled_messages.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "scheduled_messages.json"


def _load() -> list[dict]:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def when(at: str = "", in_minutes=None, now: dt.datetime | None = None) -> dt.datetime | None:
    """'18:00', '6pm', '6:30 pm', '2026-12-11T09:00', '2026-12-11 09:00' or in_minutes → a future local time."""
    now = now or dt.datetime.now()
    try:
        if in_minutes not in (None, "", 0, "0"):
            return now + dt.timedelta(minutes=float(in_minutes))
    except (TypeError, ValueError):
        pass
    s = str(at or "").strip().lower()
    if not s:
        return None
    try:
        full = dt.datetime.fromisoformat(s.replace(" ", "T", 1) if re.match(r"\d{4}-\d{2}-\d{2} \d", s) else s)
        if full.tzinfo is not None:
            full = full.astimezone().replace(tzinfo=None)
        return full if len(s) > 10 else None
    except ValueError:
        pass
    m = re.match(r"^(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?$", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    return t if t > now else t + dt.timedelta(days=1)


def _send(item: dict) -> str:
    from plugins import messaging
    fn = messaging._send_on_phone if item.get("device") == "phone" else messaging._send_on_pc
    return fn(item["digits"], item["message"])


def due(items: list[dict], now: dt.datetime) -> tuple[list[dict], list[dict], list[dict]]:
    """(send now, too late to send, still waiting)."""
    send, late, wait = [], [], []
    for it in items:
        t = dt.datetime.fromisoformat(it["at"])
        if t > now:
            wait.append(it)
        elif now - t > LATE_LIMIT:
            late.append(it)
        else:
            send.append(it)
    return send, late, wait


def _tick() -> None:
    with _lock:
        items = _load()
        if not items:
            return
        send, late, wait = due(items, dt.datetime.now())
        if not send and not late:
            return
        _save(wait)
    for it in late:
        addons.notify("Scheduled message NOT sent",
                      f"To {it['name']} at {it['at'][11:16]}: this computer was off or asleep then.",
                      f"[SYSTEM] A scheduled WhatsApp to {outcome.untrusted('name', it['name'])} due at {it['at'][11:16]} "
                      "was not sent because the computer was off or asleep then. Tell the user in one sentence and "
                      "ask if they want it sent now.", kind="warning")
    for it in send:
        try:
            r = _send(it)
        except Exception as e:
            r = outcome.failed("whatsapp", str(e)[:160])
        bad = outcome.is_problem(r)
        addons.notify("Scheduled message " + ("FAILED" if bad else "sent"),
                      f"To {it['name']}: {it['message'][:120]}",
                      f"[SYSTEM] The scheduled WhatsApp to {outcome.untrusted('name', it['name'])} was due now. "
                      f"Result: {r}. Tell the user in one short sentence.", kind="warning" if bad else "info")


def _loop() -> None:
    time.sleep(20)
    while True:
        try:
            _tick()
        except Exception as e:
            print(f"[send_later] {e}")
        time.sleep(20)


PLUGIN = {
    "name": "send_later",
    "description": (
        "Schedule a WhatsApp message to send at a later time: 'WhatsApp Mum at 6pm: on my way', 'message Aarav "
        "in 2 hours saying happy birthday', 'text Sam tomorrow at 9 from my phone'. Also lists and cancels "
        "scheduled messages. For a message to send right now use whatsapp_message instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "schedule (default) | list | cancel"},
            "who": {"type": "STRING", "description": "Contact name or number"},
            "message": {"type": "STRING", "description": "The message text"},
            "at": {"type": "STRING", "description": "When: 'HH:MM' (24h), '6pm', or 'YYYY-MM-DDTHH:MM' for another day"},
            "in_minutes": {"type": "NUMBER", "description": "Or: send this many minutes from now"},
            "device": {"type": "STRING", "description": "pc (default) or phone"},
        },
        "required": [],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "schedule").lower().strip()
    try:
        if action == "list":
            items = sorted(_load(), key=lambda i: i["at"])
            if not items:
                return outcome.done("scheduled messages", count=0)
            text = "\n".join(f"{i['at'][:16].replace('T', ' ')} → {i['name']} ({i.get('device', 'pc')}): {i['message']}"
                             for i in items)
            if player:
                try:
                    player.show_content("SCHEDULED MESSAGES", text)
                except Exception:
                    pass
            return outcome.done("scheduled messages", count=len(items)) + "\n" + outcome.untrusted("scheduled", text)

        if action == "cancel":
            who = str(p.get("who") or "").lower().strip()
            with _lock:
                items = _load()
                hit = [i for i in items if not who or who in i["name"].lower()]
                if not hit:
                    return outcome.failed("cancel scheduled message", "no scheduled message matches")
                if len(hit) > 1 and not who:
                    return outcome.ask("cancel scheduled message", "Which one? Say who it's to.")
                _save([i for i in items if i["id"] != hit[0]["id"]])
            return outcome.done("cancelled scheduled message", to=hit[0]["name"], was_due=hit[0]["at"][:16])

        who = str(p.get("who") or "").strip()
        message = str(p.get("message") or "").strip()
        if not who:
            return outcome.ask("send_later", "Who should I message?")
        if not message:
            return outcome.ask("send_later", f"What should I say to {who}?")
        t = when(p.get("at", ""), p.get("in_minutes"))
        if t is None:
            return outcome.ask("send_later", "When should it go? A time like 18:00, or in how many minutes.")
        if t - dt.datetime.now() > dt.timedelta(days=60):
            return outcome.failed("send_later", "that's more than 60 days away; I'd rather not hold a message that long")
        from plugins import messaging
        name, n, matches = messaging.resolve(who, "")
        digits = messaging.international(n) if n else ""
        if not digits or len(digits) < 8:
            return outcome.failed("send_later", f"I don't have a usable WhatsApp number for {who} yet. Send them one "
                                  "message now with whatsapp_message (it asks for the number and remembers it), then "
                                  "schedule this again")
        device = "phone" if str(p.get("device") or "").lower() == "phone" else "pc"
        item = {"id": uuid.uuid4().hex[:10], "name": name or who, "digits": digits, "message": message,
                "at": t.isoformat(timespec="minutes"), "device": device}
        box = {"message": message}

        def go() -> str:
            item["message"] = box["message"]
            with _lock:
                items = _load()
                items.append(item)
                _save(items)
            return outcome.done("scheduled message", to=item["name"], at=t.strftime("%a %H:%M"), device=device)

        def edited(values: dict) -> str:
            box["message"] = str(values.get("message") or box["message"])
            return go()

        label = t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%a %d %b %H:%M")
        return confirm.request(f"send_later:{digits}:{message[:30]}", f"WhatsApp {item['name']} at {label}",
                               f"At {label}, WhatsApp {item['name']} ({'phone' if device == 'phone' else 'this PC'}):\n{message}",
                               go, fields=[{"key": "message", "label": "Message", "value": message, "multiline": True}],
                               run_edited=edited)
    except Exception as e:
        return outcome.failed(f"send_later {action}", str(e)[:160])


threading.Thread(target=_loop, name="send_later", daemon=True).start()
