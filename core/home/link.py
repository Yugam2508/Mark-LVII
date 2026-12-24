"""
core/home/link.py — one home, whichever computer you are at.

The phone (the AC remote) is linked to ONE computer: the hub. So on the laptop "AC off" used to fail, and a
schedule made there stayed there. With a hub set up (core/hub_role.py) the other computers now ask it:

    forward(tool, args, player)   run aircon / ac_comfort / ir_remote / home_routines on the hub.
                                  None = do it here (this is the hub, there is none, or it doesn't answer)
    phone(action, args)           use the phone that is linked to the hub, as if it were linked here
    routine(name) / ran(...)      the hub's copy of a routine, to run HERE ("lock the pc" means this PC),
                                  and how it went, so "what ran last?" has one answer
    ac_sent(command)              the AC got a code some other way; the hub keeps the record
    snapshot()                    what the hub page shows (core/home/board.py)

What this computer had saved for itself (AC schedules and plans, routines) moves to the hub the first time
the hub answers, so nothing runs twice.

HOW IT IS PROTECTED
    One POST to /api/home/link on the hub's phone page, sealed in both directions with a key only your own
    computers have. The hub makes it and device sync carries it, always encrypted ("private" in its name).
    Every message carries a time and a one-time number: a recorded one can't be sent again, and asking twice
    because the first answer got lost does the thing once. Only what is listed below can be asked for.
    That includes the phone's messages and calls (core/home/phone_relay.py): the PC you are at asks you first,
    just as it does with a phone of its own. "hand_home" gives the whole home to another of your
    computers that has become the hub (core/home/move.py).
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from collections import deque

from core import hub_role, outcome

TOOLS = ("aircon", "ac_comfort", "ir_remote", "home_routines")
PATH = "/api/home/link"
MAX_AGE = 300.0               # seconds a message stays good, which also covers two clocks that disagree a bit
MAX_BYTES = 1_600_000         # one piece of a file (phone_relay.PART), sealed
ANSWER_SECONDS = 25.0
NO_PHONE = "no phone is connected"

_here = threading.local()     # .serving: this thread is answering another computer, so never ask on
_lock = threading.RLock()
_done: dict[str, dict] = {}   # one-time number -> {"at", "event", "answer"}
_good: dict = {}              # {"machine", "url"}: the address that answered last


class Unavailable(Exception):
    """The hub did not take the request. Doing it here is safe."""


class Unsure(Exception):
    """The hub may have done it, but its answer never came."""


# ── the seal ─────────────────────────────────────────────────────────────────

def _box(direction: str):
    from cryptography.fernet import Fernet
    key = hub_role.link_key()
    if not key:
        raise Unavailable("this computer has no hub key yet; it arrives with the next device sync")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"{direction}:{key}".encode()).digest()))


def seal(direction: str, data: dict) -> bytes:
    """`raw` in it (bytes, a piece of a file) travels as it is, after the first line: JSON has no line breaks."""
    raw = data.get("raw")
    if isinstance(raw, bytes):
        head = json.dumps({k: v for k, v in data.items() if k != "raw"}, ensure_ascii=False).encode("utf-8")
        return _box(direction).encrypt(head + b"\n" + raw)
    return _box(direction).encrypt(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def unseal(direction: str, blob: bytes) -> dict:
    from cryptography.fernet import InvalidToken
    try:
        head, line, raw = _box(direction).decrypt(blob).partition(b"\n")
        d = json.loads(head)
    except (InvalidToken, ValueError, TypeError) as e:
        raise Unavailable("the hub key doesn't match") from e
    if not isinstance(d, dict):
        raise Unavailable("not a message")
    if line:
        d["raw"] = raw
    return d


# ── asking the hub ───────────────────────────────────────────────────────────

def client() -> bool:
    """Is another computer the hub, and does it answer? Never true while answering one."""
    if getattr(_here, "serving", False):
        return False
    try:
        return bool(hub_role.other() and hub_role.link_key() and hub_role.reachable())
    except Exception:
        return False


def _addresses(r: dict) -> list[str]:
    from urllib.parse import urlsplit
    urls = []
    if _good.get("machine") == r.get("machine"):
        urls.append(_good["url"])
    u = urlsplit(str(r.get("url") or ""))
    if u.scheme in ("http", "https") and u.netloc:
        urls.append(f"{u.scheme}://{u.netloc}")
    for ip in (r.get("ip"), r.get("lan")):
        if ip:
            urls += [f"http://{ip}:{hub_role.PORT}", f"https://{ip}:{hub_role.PORT + 1}"]
    return list(dict.fromkeys(urls))


def _post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    import requests
    # verify=False: the hub's own certificate is self-signed, and the seal, not TLS, is what proves who
    # answered. No redirects: port 8000 may only be the signpost to the HTTPS one, which is in the list too.
    def once():
        r = requests.post(url + PATH, data=body, timeout=(1.5, timeout), verify=False, allow_redirects=False,
                          headers={"Content-Type": "application/octet-stream"})
        return r.status_code, r.content
    try:
        return once()
    except requests.ConnectionError as e:
        # Windows now and then drops a working connection (error 10053). Asking again is safe: the hub
        # does a request with the same one-time number only once and gives the same answer.
        if not any(w in str(e) for w in ("Aborted", "Reset")):
            raise
        return once()


def ask(op: str, timeout: float = ANSWER_SECONDS, **data) -> dict:
    """One request to the hub. Raises Unavailable (nothing happened) or Unsure (it may have)."""
    r = hub_role.other()
    if not r:
        raise Unavailable("no other computer is the hub")
    nonce = secrets.token_hex(16)
    body = seal("ask", {**data, "op": op, "nonce": nonce, "at": time.time(), "from": hub_role.machine()})
    import warnings
    maybe, why = False, "the hub doesn't answer"
    for url in _addresses(r):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                code, answer = _post(url, body, timeout)
        except Exception as e:
            # A refused or timed-out CONNECTION never carried the request; anything later might have. The same
            # number goes to the next address, so the hub does it once whichever way it arrives.
            text = f"{type(e).__name__} {e}"
            if not ("ConnectTimeout" in text or "NewConnectionError" in text or "SSLError" in text):
                maybe = True
            continue
        if code != 200:
            why = {403: "the hub refused the key or the time (do the two clocks agree?)",
                   404: "the hub's Jarvis is older than this one",
                   405: "the hub's Jarvis is older than this one"}.get(code, f"the hub answered {code}")
            continue
        got = unseal("answer", answer)
        if got.get("nonce") != nonce:
            raise Unsure("the hub's answer was for something else")
        _good.update(machine=r.get("machine"), url=url)
        if got.get("refused"):
            raise Unavailable(str(got["refused"])[:200])
        return got
    if maybe:
        raise Unsure("the hub got the request but its answer never came")
    if why == "the hub doesn't answer":
        hub_role.mark_down()                   # don't make the next command wait for it as well
    raise Unavailable(why)


def _hub_name() -> str:
    return str(hub_role.other().get("name") or "the hub")


def forward(tool: str, args: dict, player=None) -> str | None:
    """The hub's answer to a home tool, or None when this computer should do it itself."""
    if tool not in TOOLS or not client():
        return None
    try:
        hand_over()
        got = ask("tool", tool=tool, args=args)
    except Unavailable as e:
        print(f"[Home] {tool} runs here: {e}")
        return None
    except Unsure as e:
        return outcome.failed(tool, f"{e}. It may have been done; check before trying again", hub=_hub_name())
    for title, text in got.get("shown") or []:            # what it put on screen belongs on this screen
        try:
            if player is not None:
                player.show_content(title, text)
            else:
                from core import addons
                addons.show(title, text)
        except Exception:
            pass
    return str(got.get("result") or "")


def phone(action: str, args: dict, timeout: float) -> dict | None:
    """The phone linked to the hub does it. None = not possible that way."""
    from core.home import phone_relay
    if action in phone_relay.NOT_PASSED or not client():
        return None
    try:
        return dict(ask("phone", timeout=timeout + 5, action=action, args=args, wait=timeout).get("answer") or {})
    except Unavailable:
        return None
    except Unsure as e:
        raise RuntimeError(str(e)) from e


def routine(name: str) -> dict | None:
    """The hub's version of a routine (a starter one counts), or None to use this computer's."""
    if not client():
        return None
    try:
        hand_over()
        return ask("routine", timeout=8, name=name)
    except (Unavailable, Unsure):
        return None


def tell(op: str, **data) -> None:
    """Something the hub should know, sent in the background. Nothing depends on it arriving.
    One at a time, in the order it happened: "off" and then "24" must not arrive the other way round."""
    if not client():
        return
    global _teller
    with _tell_lock:
        _to_tell.append((op, data))
        if _teller is None:
            _teller = threading.Thread(target=_tell_all, name="home-link", daemon=True)
            _teller.start()


def _tell_all() -> None:
    global _teller
    while True:
        with _tell_lock:
            if not _to_tell:
                _teller = None
                return
            op, data = _to_tell.popleft()
        try:
            ask(op, timeout=8, **data)
        except Exception as e:
            print(f"[Home] the hub didn't hear about it: {e}")


_to_tell: deque = deque(maxlen=50)
_teller: threading.Thread | None = None
_tell_lock = threading.Lock()


def ran(name: str, source: str, results: list) -> None:
    tell("ran", name=name, source=source, results=results)


def ac_sent(command: str) -> None:
    tell("ac_sent", command=command)


def snapshot() -> dict | None:
    if not client():
        return None
    try:
        return ask("snapshot", timeout=12).get("board")
    except (Unavailable, Unsure):
        return None


def hand_over() -> None:
    """Move what this computer saved for itself to the hub. Cheap when there is nothing."""
    from core.home import store
    from plugins import ac_comfort, aircon
    with _lock:
        schedules, plans = aircon._load(), ac_comfort.load()["plans"]
        mine = {k: r for k, r in store.load().items() if not (r.get("from_hub") or r.get("this_pc"))}
        if not (schedules or plans or mine):
            return
        try:
            ask("adopt", timeout=8, schedules=schedules, plans=plans, routines=mine)
        except Unsure as e:                    # keep them; the hub skips what it already has next time
            raise Unavailable(str(e)) from e
        ids = {i.get("id") for i in schedules}
        with aircon._lock:
            aircon._save([i for i in aircon._load() if i.get("id") not in ids])
        ids = {p.get("id") for p in plans}
        with ac_comfort._lock:
            d = ac_comfort.load()
            d["plans"] = [p for p in d["plans"] if p.get("id") not in ids]
            ac_comfort.save(d)
        with store._lock:
            d = store.load()
            for k in mine:
                if k in d:
                    d[k]["from_hub"] = True           # still runs here by name when the hub is away
            store.save(d)


# ── answering, on the hub ────────────────────────────────────────────────────

class _Screen:
    """Stands in for the window: remembers what a tool wanted to show."""

    def __init__(self):
        self.shown: list = []

    def show_content(self, title, text, *a, **k):
        self.shown.append([str(title)[:200], str(text)[:8000]])

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: None


def _op_tool(d: dict) -> dict:
    tool = str(d.get("tool") or "")
    if tool not in TOOLS:
        return {"refused": "that isn't a home tool"}
    import importlib
    screen = _Screen()
    result = importlib.import_module(f"plugins.{tool}").run(dict(d.get("args") or {}), player=screen)
    return {"result": result, "shown": screen.shown[:3]}


def _phone_here() -> bool:
    from core import addons
    d = getattr(addons.assistant(), "_dashboard", None)
    return d is not None and bool(d.phone_info())


def _relay(name: str):
    def op(d: dict) -> dict:
        from core.home import phone_relay
        return getattr(phone_relay, name)(d)
    return op


def _op_phone(d: dict) -> dict:
    action = str(d.get("action") or "")
    from core.home import phone_relay
    from plugins.phone_control import phone as ask_phone
    args = dict(d.get("args") or {})
    if action in phone_relay.NOT_PASSED:
        return {"refused": "that phone action isn't available from another computer"}
    if action == "hand_back":
        args["desk"] = False                    # the phone can't be the microphone of a PC it isn't linked to
    if action == "photo_files":
        args["for"] = phone_relay.tag(d.get("from") or "")       # they come back to the PC that asked
    try:
        if not phone_relay.allowed(action):
            raise RuntimeError("no phone is connected to the hub" if not _phone_here() else
                               "the Jarvis app on the phone doesn't know that; let it update first")
        a = ask_phone(action, args, min(phone_relay.MAX_WAIT, float(d.get("wait") or 10)))
        if action in ("take_over", "hand_back"):
            a = phone_relay.move_talk(action, args, a)
    except Exception as e:
        a = {"ok": False, "text": str(e)[:200]}
    return {"answer": a}


def _op_routine(d: dict) -> dict:
    from core.home import store
    name = str(d.get("name") or "")
    routines = store.load()
    k = store.find(name, routines)
    r = routines[k] if k else store.from_template(name)
    if r is None:
        return {"found": False, "have": sorted(set(routines) | set(store.TEMPLATES))}
    return {"found": True, "name": k or store.key(name), "routine": r}


def _op_ran(d: dict) -> dict:
    from core.home import service
    results = [{"text": str(x.get("text") or "")[:200], "ok": bool(x.get("ok")), "note": str(x.get("note") or "")[:200]}
               for x in (d.get("results") or [])[:60] if isinstance(x, dict)]
    service.record_run(str(d.get("name") or ""), f"{d.get('source') or 'voice'} on {d.get('from')}"[:60], results)
    service.note_said(str(d.get("name") or ""))
    return {}


def _op_ac_sent(d: dict) -> dict:
    from core.home import ac_state
    ac_state.record(str(d.get("command") or ""))
    return {}


def _op_snapshot(_d: dict) -> dict:
    from core.home import board
    return {"board": board.local()}


def _op_adopt(d: dict) -> dict:
    from core.home import store
    from plugins import ac_comfort, aircon

    def new(items, have):
        ids = {i.get("id") for i in have}
        return [i for i in items or [] if isinstance(i, dict) and i.get("id") and i["id"] not in ids
                and i.get("command") and i.get("at")]
    with aircon._lock:
        have = aircon._load()
        add = new(d.get("schedules"), have)
        if add:
            aircon._save(have + add)
    with ac_comfort._lock:
        c = ac_comfort.load()
        add = new(d.get("plans"), c["plans"])
        if add:
            c["plans"] += add
            ac_comfort.save(c)
    with store._lock:
        routines = store.load()
        for k, r in (d.get("routines") or {}).items():
            if isinstance(r, dict) and isinstance(r.get("steps"), list) and k not in routines:
                routines[str(k)[:60]] = {x: v for x, v in r.items() if x != "from_hub"}
        store.save(routines)
    return {}


def _op_reminders(d: dict) -> dict:
    hub_role.keep_reminders(str(d.get("from") or "")[:60], d.get("items"))
    return {}


def _op_hand_home(d: dict) -> dict:
    from core.home import move
    return move.give(d)


def _op_note_done(d: dict) -> dict:
    from core import hub_care
    hub_care.done(str(d.get("id") or ""))
    return {}


_OPS = {"tool": _op_tool, "phone": _op_phone, "routine": _op_routine, "ran": _op_ran, "ac_sent": _op_ac_sent,
        "snapshot": _op_snapshot, "adopt": _op_adopt, "note_done": _op_note_done,
        "reminders": _op_reminders, "hand_home": _op_hand_home, "phone_look": _relay("op_look"),
        "phone_get": _relay("op_get"), "phone_got": _relay("op_got"), "phone_put": _relay("op_put"),
        "phone_part": _relay("op_part"), "phone_go": _relay("op_go")}
# Doing these twice changes nothing, so their answers (a megabyte each) aren't kept for a second question.
_AGAIN = frozenset({"phone_look", "phone_get", "phone_got", "phone_part"})
_NOT_KEPT = frozenset({"pick_up"})     # reads what was copied on the phone, maybe a password: not kept in memory either


def serve(body: bytes) -> tuple[int, bytes]:
    """(HTTP status, sealed answer) for one request to /api/home/link. Runs on a worker thread."""
    if not hub_role.link_key():
        return 404, b""
    if len(body) > MAX_BYTES:
        return 413, b""
    try:
        d = unseal("ask", body)
        nonce, at = str(d["nonce"]), float(d["at"])
    except (Unavailable, KeyError, TypeError, ValueError):
        return 403, b""
    now = time.time()
    if abs(now - at) > MAX_AGE or len(nonce) != 32:
        return 403, b""
    if not hub_role.is_hub():
        from core.home import move
        if d.get("op") != "hand_home" or not move.waits_for(str(d.get("from") or "")):
            return 404, b""
    with _lock:                                        # what the phone said is private: no longer than a repeat needs it
        for e in _done.values():
            if e.get("phone") and now - e["at"] > 180:
                e["answer"] = None
    if d.get("op") in _AGAIN or (d.get("op") == "phone" and d.get("action") in _NOT_KEPT):
        return 200, seal("answer", {**_answer(d), "nonce": nonce})
    with _lock:
        for n in [n for n, e in _done.items() if now - e["at"] > 2 * MAX_AGE + 60]:
            del _done[n]
        entry = _done.get(nonce)
        first = entry is None
        if first:
            entry = _done[nonce] = {"at": now, "phone": d.get("op") == "phone", "event": threading.Event(), "answer": None}
    if not first:                                      # the same request by another route: same answer
        entry["event"].wait(max(ANSWER_SECONDS, float(d.get("wait") or 0)))
        return (200, seal("answer", entry["answer"])) if entry["answer"] else (503, b"")
    entry["answer"] = {**_answer(d), "nonce": nonce}
    entry["event"].set()
    return 200, seal("answer", entry["answer"])


def _answer(d: dict) -> dict:
    _here.serving = True
    try:
        op = _OPS.get(str(d.get("op")))
        return op(d) if op else {"refused": "the hub's Jarvis doesn't know that request"}
    except Exception as e:
        print(f"[Home] {d.get('op')} for {d.get('from')}: {type(e).__name__}: {e}")
        return ({"result": outcome.failed(str(d.get("tool")), f"on the hub: {e}"[:200])} if d.get("op") == "tool"
                  else {"refused": f"it went wrong on the hub: {type(e).__name__}"})
    finally:
        _here.serving = False
