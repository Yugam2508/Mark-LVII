"""
plugins/_followups.py — emails you sent that nobody has answered.

A helper, not a skill. gmail_control and proactive_alerts use it:

    "Who hasn't answered me?"                          unanswered()
    "Tell me if Sarah hasn't replied by Friday"        watch(), then due() in the background

A conversation is waiting when the last message in it is yours. An automatic "I'm away" is not
an answer. unanswered() uses no model: it leaves out mail to no-reply addresses and to yourself,
and puts the ones that ask something first. Nothing here writes to anybody.

What is being watched is kept in "JARVIS Life/Waiting Mail.json", so either PC can notice.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid
from email.utils import getaddresses

from plugins import _life_store as store

FILE = "Waiting Mail.json"
EMPTY = {"items": []}
MIN_DAYS, MAX_DAYS, LOOK_AT = 3, 21, 25
BY_TIME = dt.time(17, 0)                   # "by Friday" is over at five
_ASKS = re.compile(r"\?|\b(?:please|could you|can you|let me know|would you|when (?:can|will|are))\b", re.I)
_NOBODY = re.compile(r"(no-?reply|do-?not-?reply|mailer-daemon|unsubscribe)", re.I)


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _headers(m: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}


def mine(m: dict) -> bool:
    return "SENT" in (m.get("labelIds") or [])


def _automatic(m: dict) -> bool:
    h = _headers(m)
    return h.get("auto-submitted", "no").strip().lower() != "no" or "x-autoreply" in h


def _thread(svc, thread_id: str) -> list[dict]:
    """The conversation's messages, oldest first, without drafts."""
    t = svc.users().threads().get(userId="me", id=thread_id, format="metadata", metadataHeaders=[
        "From", "To", "Subject", "Auto-Submitted", "X-Autoreply"]).execute()
    return [m for m in t.get("messages", []) if "DRAFT" not in (m.get("labelIds") or [])]


def _sent_at(m: dict) -> dt.datetime:
    return dt.datetime.fromtimestamp(int(m.get("internalDate") or 0) / 1000).astimezone()


def waiting(messages: list[dict]) -> dict | None:
    """Your last message, when nobody has answered it. None when someone has."""
    real = [m for m in messages if mine(m) or not _automatic(m)]
    return real[-1] if real and mine(real[-1]) else None


def entry(m: dict) -> dict:
    """One of your sent messages, in the shape of gmail_control's last list."""
    h = _headers(m)
    people = [(n or a, a) for n, a in getaddresses([h.get("to", "")]) if a]
    return {"id": m["id"], "thread_id": m.get("threadId"), "from": h.get("from", ""), "to": h.get("to", ""),
            "who": ", ".join(n for n, _ in people[:3]) or "someone", "addresses": [a for _, a in people],
            "subject": h.get("subject", "(no subject)"), "snippet": m.get("snippet", ""), "sent": _sent_at(m)}


def unanswered(svc, days: int = MIN_DAYS, now: dt.datetime | None = None) -> list[dict]:
    """Conversations waiting on somebody else for at least `days`: those that ask first, then oldest first."""
    now = now or _now()
    days = max(1, min(MAX_DAYS - 1, days))
    refs = svc.users().messages().list(userId="me", maxResults=LOOK_AT * 2,
                                       q=f"in:sent older_than:{days}d newer_than:{MAX_DAYS}d").execute()
    threads = list(dict.fromkeys(r.get("threadId") or r["id"] for r in refs.get("messages", [])))[:LOOK_AT]
    out = []
    for t in threads:
        m = waiting(_thread(svc, t))
        if m is None or "INBOX" in (m.get("labelIds") or []):      # sent to yourself
            continue
        it = entry(m)
        if (now - it["sent"]).days < days or not it["addresses"] or all(_NOBODY.search(a) for a in it["addresses"]):
            continue
        it["asks"] = bool(_ASKS.search(f"{it['subject']} {it['snippet']}"))
        out.append(it)
    return sorted(out, key=lambda i: (not i["asks"], i["sent"]))


def watch(it: dict, by: dt.date) -> dict:
    """Remember to check this sent message on `by`. A second watch on a conversation replaces the first."""
    rec = {"id": uuid.uuid4().hex[:8], "thread": it["thread_id"], "who": it["who"][:80], "subject": it["subject"][:120],
           "by": dt.datetime.combine(by, BY_TIME).astimezone().isoformat()}
    with store.lock():
        data = store.load(FILE, EMPTY)
        data["items"] = [i for i in data["items"] if i.get("thread") != rec["thread"]] + [rec]
        store.save(FILE, data)
    return rec


def watched() -> list[dict]:
    return store.load(FILE, EMPTY)["items"]


def forget(rid: str) -> None:
    with store.lock():
        data = store.load(FILE, EMPTY)
        data["items"] = [i for i in data["items"] if i.get("id") != rid]
        store.save(FILE, data)


def due(svc, now: dt.datetime | None = None) -> list[dict]:
    """The watched emails whose day has come with no answer. Everything whose day has come stops
    being watched; answered ones do so silently, because the answer was announced as new mail."""
    now = now or _now()
    out = []
    for rec in watched():
        try:
            if dt.datetime.fromisoformat(rec["by"]) > now:
                continue
        except (KeyError, ValueError):
            forget(rec.get("id"))
            continue
        try:
            m = waiting(_thread(svc, rec["thread"]))
        except Exception as e:
            if getattr(getattr(e, "resp", None), "status", None) in (404, "404"):
                forget(rec["id"])                                  # the conversation was deleted
                continue
            print(f"[Follow-ups] not checked, trying again later: {e}")
            continue
        forget(rec["id"])
        if m is not None:
            out.append(entry(m))
    return out
