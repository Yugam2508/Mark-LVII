"""
plugins/pick_up.py — carry on on one device with what is open or copied on the other.

    "Send this page to my phone"              to_phone, page         the address in the browser
    "Open what I had on my PC" (on the phone) to_phone, any          the page or document nearest the front
    "Send this document to my phone"          to_phone, document
    "Send what I copied to my phone"          to_phone, copied
    "Open what I have on my phone"            from_phone, any/page   the page in the phone's browser
    "Get what I copied on my phone"           from_phone, copied
    "Open the photo I just took"              from_phone, photo

Only when asked, and once: nothing is watched or kept in step. What was copied can be a password, so it is not shown,
logged, kept or given to the model; only its length is. Both clipboards are asked to keep it out of their history.
Files go through core/phone_files.py and its rules about what may leave. The phone's half is PickUp.kt.
"""
from __future__ import annotations

import threading
import time
import webbrowser
from urllib.parse import urlsplit

from core import open_now, outcome, phone_files, private_clip

ABILITY = "pick_up"
MAX_TEXT = 200_000
TAP_SECONDS = 180.0         # how long a tap on the phone may send what is copied there
QUICK_SECONDS = 4.0
PHOTO_SECONDS = 60.0

PLUGIN = {
    "name": "pick_up",
    "description": (
        "Carry on on one device with what the user has open or copied on the other, only when they ask. to_phone = from "
        "this PC to the phone: 'send this page to my phone', 'open what I had on my PC' said on the phone. from_phone = "
        "from the phone to this PC: 'open what I had on my phone', 'open the photo I just took'. what: page (the "
        "browser's page), document (the open file), copied (clipboard; its text is never shown to you), photo (the newest "
        "one, from_phone only), or any. To send text from this conversation use phone_control send_to_phone, for other "
        "files phone_files."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["to_phone", "from_phone"]},
            "what": {"type": "STRING", "enum": ["any", "page", "document", "copied", "photo"]},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Open on the phone what is open or copied here, or the other way round.",
}


_waits_until = 0.0          # this PC asked for the phone's copied text, and it takes a tap there


class _No(Exception):
    """It can't be done; the message is for the user."""


def _phone(op: str, timeout: float = 25.0, **args) -> dict:
    from plugins.phone_control import phone
    r = phone(ABILITY, {"op": op, **args}, timeout)
    if r.get("ok"):
        return r
    text = str(r.get("text") or "no answer")
    raise _No("the Jarvis app on the phone is too old for this; let it update first" if "doesn't know how to" in text else text)


def _site(url: str) -> str:
    return outcome.untrusted("page", (urlsplit(url).hostname or "")[:100])


# ── PC to phone ──────────────────────────────────────────────────────────────

def to_phone(what: str) -> str:
    if what == "photo":
        raise _No("photos go from the phone to the PC; for a file from this PC say its name")
    if what == "copied":
        text = private_clip.read()
        if not text.strip():
            raise _No("no text is copied on this PC")
        if len(text) > MAX_TEXT:
            raise _No("what is copied is too long; save it as a file and send that")
        _phone("text", text=text)
        return outcome.done("pick_up", sent="the copied text", characters=len(text), note="it is on the phone's clipboard, ready to paste")
    try:
        found = open_now.look(what)
    except open_now.NotOpen as e:
        raise _No(str(e)) from None
    if found.kind == "page":
        r = _phone("link", url=found.url)
        opened = bool((r.get("data") or {}).get("opened"))
        return outcome.done("pick_up", sent="the page", note="it is open on the phone" if opened else
                            "a note on the phone opens it with one tap") + "\n" + _site(found.url)
    try:
        how, _ = phone_files.send(found.path)
    except ValueError as e:
        raise _No(str(e)) from None
    saved = "that is the last saved version; there are changes since" if found.unsaved else None
    named = "\n" + outcome.untrusted("filename", open_now.Path(found.path).name)
    if how == "sent":
        return outcome.done("pick_up", sent="the document", note="it is in the phone's Downloads, with a note that opens it", warning=saved) + named
    return outcome.started("pick_up", note="the phone is downloading it" if how == "coming" else
                           "NOT sent yet: the phone isn't linked. It goes by itself when the phone is back", warning=saved) + named


# ── phone to PC ──────────────────────────────────────────────────────────────

def _take_text(text: str) -> int:
    if not text:
        raise _No("nothing is copied on the phone")
    private_clip.write(text[:MAX_TEXT])
    return len(text)


def _open_page(url: str) -> None:
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise _No("the phone's browser doesn't show a web page")
    webbrowser.open(url)


def _photo() -> str:
    """Asks for the newest photo and opens it when it is here."""
    from plugins.phone_control import phone
    from plugins.phone_files import RUNS, _open
    before = {r["path"] for r in phone_files.arrived(30)}
    r = phone("photo_files", {"kind": "camera", "count": 1})
    if not r.get("ok"):
        raise _No(r.get("text") or "no answer")
    end = time.monotonic() + PHOTO_SECONDS
    while time.monotonic() < end:
        new = [r for r in phone_files.arrived(30) if r["path"] not in before]
        if new:
            if open_now.Path(new[0]["path"]).suffix.lower() in RUNS:
                raise _No("what came isn't a photo")
            return _open(new[0]["path"])
        time.sleep(0.3)
    raise _No("the photo is taking long. It won't open by itself any more, but 'open what I just sent' does once it is here")


def _linked_here() -> bool:
    from plugins.phone_control import _dashboard
    d = _dashboard()
    return bool(d is not None and d.phone_info())


def from_phone(what: str) -> str:
    global _waits_until
    if what == "document":
        raise _No("Android doesn't let Jarvis see which file is open. On the phone: Share, then Jarvis")
    if what == "photo":
        return _photo()
    if what == "copied":
        data = _phone("read").get("data") or {}
        if data.get("waiting"):         # Android wants a tap first; then it comes by itself (sent_by_phone)
            if not _linked_here():      # it would end up at the hub the phone is linked to
                raise _No("the phone only shows Jarvis what is copied while the app is open there. Open it and ask again")
            _waits_until = time.monotonic() + TAP_SECONDS
            return outcome.started("pick_up", note="the phone shows a note; one tap on it sends the copied text to this PC's clipboard")
        return outcome.done("pick_up", got="the copied text", characters=_take_text(str(data.get("text") or "")),
                            note="it is on this PC's clipboard, ready to paste")
    url = str((_phone("page").get("data") or {}).get("url") or "")
    _open_page(url)
    return outcome.unverified("pick_up", "the browser on this PC was asked to open the page") + "\n" + _site(url)


# ── asked on the phone (dashboard/server.py) ─────────────────────────────────

def asked_by_phone(way: str, what: str) -> None:
    """Asked on the phone. What comes shows by itself; a refusal goes back as a note."""
    what = what if what in PLUGIN["parameters"]["properties"]["what"]["enum"] else "any"
    try:
        (from_phone if way == "to_pc" else to_phone)(what)
    except _No as e:
        _tell(str(e))
    except Exception as e:
        print(f"[PickUp] {type(e).__name__}")
        _tell("something went wrong on the PC")


def _tell(why: str) -> None:
    try:
        _phone("say", text=why[:1].upper() + why[1:])
    except Exception:
        pass


def sent_by_phone(text: str) -> None:
    """What was copied on the phone, after the tap this PC asked for. Nothing else gets onto the clipboard this way."""
    global _waits_until
    from core import addons
    if time.monotonic() > _waits_until:
        return _tell("that took too long, so nothing was copied. Ask again")
    _waits_until = 0.0
    try:
        n = _take_text(text)
    except Exception as e:
        print(f"[PickUp] {type(e).__name__}")
        return _tell("the PC's clipboard couldn't be used")
    addons.notice("FROM YOUR PHONE", f"What you copied is on the clipboard here ({n} characters).", "info")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action, what = str(parameters.get("action") or "to_phone"), str(parameters.get("what") or "any")

    def go() -> str:
        try:
            return to_phone(what) if action == "to_phone" else from_phone(what)
        except _No as e:
            return outcome.failed("pick_up", str(e))
        except Exception as e:                  # its text could hold what was copied
            return outcome.failed("pick_up", str(e)[:160] if isinstance(e, RuntimeError) else type(e).__name__)

    if action != "from_phone" or what != "photo":
        return go()
    # An upload can take a while. The conversation goes on meanwhile.
    box: dict = {}
    lock = threading.Lock()

    def later() -> None:
        said = go()
        with lock:
            box["said"] = said
            if not box.get("left"):
                return
        from core import addons
        ok = not said.startswith("status=failed")
        addons.notify("FROM YOUR PHONE", f"The photo from your phone {'is here' if ok else 'did not come'}.",
                      f"The user asked for this a moment ago; this is how it ended. Say it in one short sentence.\n{said}",
                      asked=True, phone=False, expires_min=5)

    t = threading.Thread(target=later, daemon=True, name="pick_up")
    t.start()
    t.join(QUICK_SECONDS)
    with lock:
        if "said" in box:
            return box["said"]
        box["left"] = True
    return outcome.started("pick_up", note="the photo is on its way and opens when it is here")
