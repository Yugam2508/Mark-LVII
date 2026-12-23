"""
core/check_yourself.py — "Jarvis, check yourself": everything this PC and the linked phone can try by
themselves, then one short question at a time for what only a person can tell.

    start(done)          tries everything on worker threads, then calls done(session)
    session.question()   what to ask now, or None when nothing is left
    session.answer(x)    "yes" / "no" / "skip"
    session.plain()      the list for the user, with the details and what to do
    session.report()     the list to paste to somebody else

The checks are the ones that already existed (core/doctor.py, core/voice_check.py, plugins/diagnostics.py,
plugins/self_check.py); this file runs them together, adds the phone's own list and keeps the answers.

TWO TEXTS FOR EVERY RESULT
    `detail` is for the user's own screen and may name a folder, a phone or an account. `share` goes in the
    report, and is only ever a sentence written in the code plus numbers. An error's own words never go
    there, because they can carry a key, an address or a name. safe() is the second lock: whatever looks like
    one of those, or equals a secret or a name this PC knows, is left out.

NOTHING HAPPENS WITHOUT A YES
    By itself this only reads, plays a short test sound and listens for a few seconds. The test note on the
    phone and the one AC command are asked about first, and the AC command only goes out after the user's
    own words, or a button they pressed, said yes (own_yes).
"""
from __future__ import annotations

import json
import platform
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional

WORKS, LOOK, BROKEN, SKIPPED = "works", "look", "broken", "skipped"
_HEADS = ((BROKEN, "Doesn't work"), (LOOK, "Needs a look"), (WORKS, "Works"), (SKIPPED, "Not tried"))
PC, PHONE = "PC", "Phone"
LIMIT_S = 30.0                 # one check may take this long
KEEP_S = 24 * 3600             # an unfinished check can be continued for a day


@dataclass
class Result:
    name: str
    status: str
    share: str = ""
    detail: str = ""           # for this screen only
    fix: str = ""
    where: str = PC


# ── what may leave this PC ────────────────────────────────────────────────────

_PERSONAL = re.compile(
    r"[\w.+-]+@[\w-]+\.\w+"                         # an email address
    r"|\w+://\S+|\bwww\.\S+"                        # a link
    r"|\b\d{1,3}(?:\.\d{1,3}){3}\b"                 # an IP address
    r"|(?:[0-9a-f]{0,4}:){3,}[0-9a-f]{0,4}"         # IPv6, a MAC address
    r"|[A-Za-z]:\\\S*|\\\\\S+|~?/(?:[\w.-]+/)+\S*"  # a path
    r"|\+?\d[\d ()-]{7,}\d"                         # a phone number
    r"|(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{16,}"    # a key or a token
    r"|\w{33,}", re.I)
_SECRET_NAME = re.compile(r"token|secret|pass|key|credential|cookie|client_id|topic|address|email|phone|name|city", re.I)


def _known_private() -> set[str]:
    """Secrets and names this PC knows, lower case: none of them belongs in a report."""
    out: set[str] = set()

    def walk(node, secret=False):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, secret or bool(_SECRET_NAME.search(str(k))))
        elif isinstance(node, list):
            for v in node:
                walk(v, secret)
        elif secret and isinstance(node, str) and len(node.strip()) >= 4:
            out.add(node.strip().lower())
    try:
        from memory.config_manager import load_api_keys
        walk(load_api_keys())
    except Exception:
        pass
    try:
        import getpass
        out |= {n.lower() for n in (platform.node(), getpass.getuser(), Path.home().name) if len(n) >= 3}
    except Exception:
        pass
    try:
        from core import manners
        out |= {w.lower() for w in str(manners.current_name() or "").split() if len(w) >= 3}
    except Exception:
        pass
    try:
        from core import addons
        phones = getattr(getattr(addons.assistant(), "_dashboard", None), "_phones", {})
        out |= {str(p.get("name")).lower() for p in phones.values() if len(str(p.get("name") or "")) >= 3}
    except Exception:
        pass
    # words this file itself uses are nobody's secret, even when a setting has the same value
    return out - {"jarvis", "phone", "windows", "linux", "gemini", "auto", "true", "false", "none", "root", "user"}


def safe(text: str, private: Optional[set[str]] = None) -> str:
    """`text` without anything that looks personal."""
    t = _PERSONAL.sub("(left out)", " ".join(str(text or "").split()))
    for p in sorted(_known_private() if private is None else private, key=len, reverse=True):
        t = re.sub(rf"(?<!\w){re.escape(p)}(?!\w)", "(left out)", t, flags=re.I)
    return t[:160]


# ── what this PC can try by itself ────────────────────────────────────────────
# Each returns (status, share, detail, fix); trailing parts may be missing. None = nothing to check here.

def _internet():
    from plugins import diagnostics
    level, text = diagnostics._internet()
    ms = re.search(r"\d+(?= ms)", text)
    return WORKS if level == diagnostics.OK else LOOK, f"{ms.group()} ms" if ms else "", text


def _gemini():
    from plugins import diagnostics
    level, text = diagnostics._gemini()
    if level == diagnostics.OK:
        return WORKS, "the key answers", text
    if "no Gemini key" in text:
        return BROKEN, "no key set", text, "Paste a key from aistudio.google.com/apikey in the settings"
    return (LOOK, "busy or out of reach right now", text) if level == diagnostics.WATCH else \
        (BROKEN, "Google refuses the key or its quota is used up", text)


_DOCTOR = {              # core/doctor.py's name → (name here, what to share when it isn't fine)
    "Packages": ("Program parts", "some parts are not installed"),
    "Updates": ("Up to date", "an update is waiting, or GitHub is out of reach"),
    "Web automation": ("Web automation", "its browser is not installed"),
    "Always-on hub": ("Always-on hub", "not ready to be left on, or not answering"),
    "Crashes": ("Running without a crash", "it crashed this week"),
}


def _doctor(key: str) -> Callable:
    def go():
        from core import doctor
        r = dict(doctor.CHECKS)[key](True)
        if r is None:
            return None
        status, detail, fix = r
        if status == doctor.OK:
            return WORKS, "", detail
        return BROKEN if status == doctor.PROBLEM else LOOK, _DOCTOR[key][1], detail, fix
    return go


_PROBE_SHARE = {"Screenshot": "it could not take one", "Notes folder": "it could not write there",
                "Dictation": "it could not write there"}


def _probe(name: str) -> Callable:
    def go():
        from plugins import self_check
        try:
            return WORKS, "", self_check.PROBES[name]()
        except Exception as e:
            return BROKEN, f"{_PROBE_SHARE[name]} ({type(e).__name__})", str(e)[:200]
    return go


def _notion():
    from plugins import notion, self_check
    if not notion._token():
        return SKIPPED, "not set up"
    text = self_check._notion()
    return (LOOK, "connected, but no home page is chosen", text) if "NO home page" in text else (WORKS, "", text)


_GOOGLE_SAYS = {         # plugins/_google_auth.py's Trouble.code → what to share
    "libraries": "its program parts are not installed", "expired": "the sign-in has run out", "client": "the client file is no longer valid",
    "permission": "not allowed in the sign-in", "api_off": "switched off in the Google Cloud project",
    "admin": "the organisation doesn't allow it", "busy": "asked too often right now", "offline": "Google is out of reach right now",
}


def _google():
    from plugins import _google_auth as g
    if not g.TOKEN_FILE.is_file():
        return SKIPPED, "not connected", "", "Plugin settings, GOOGLE, CONNECT"

    def says(t) -> str:
        return _GOOGLE_SAYS.get(t.code, "it reports an error")

    whole = g.check()
    if whole:
        return LOOK if whole.code in ("offline", "busy") else BROKEN, says(whole), str(whole)
    good, bad = [], []
    for name, api, version, ask in (
            ("email", "gmail", "v1", lambda s: s.users().getProfile(userId="me")),
            ("calendar", "calendar", "v3", lambda s: s.events().list(calendarId="primary", maxResults=1))):
        t = g.check(api)
        if t and t.code == "permission" and api not in g._wanted(None):
            continue                                 # the user left this one out
        try:
            if t is None:
                ask(g.service(api, version)).execute()
        except Exception as e:
            t = g.explain(e, api)
        if t is None:
            good.append(name)
        else:
            bad.append((name, t))
    if not bad:
        return WORKS, " and ".join(good) + (" answers" if len(good) == 1 else " answer") if good else "signed in"
    return LOOK if all(t.code in ("offline", "busy") for _, t in bad) else BROKEN, \
        "; ".join(f"{n}: {says(t)}" for n, t in bad), " ".join(dict.fromkeys(str(t) for _, t in bad))


def _sync():
    from plugins import device_sync as ds
    if ds._folder() is None:
        return LOOK, "switched off on this PC", "", "Plugin settings, DEVICE SYNC"
    last = str(ds._status.get("last_result") or "")
    if last.startswith("in sync"):
        return WORKS, "", f"{last} Last at {ds._status.get('last_run')}."
    if last == "not run yet":
        return LOOK, "it has not run yet", "It starts with Jarvis's window and runs every minute."
    if "Could not reach" in last or "trying again" in last:
        return LOOK, "it can't reach the shared copy right now", last
    return BROKEN, "no passphrase set for a public copy" if "passphrase is set" in last else "it reports an error", last


def _backup():
    from plugins import diagnostics
    level, text = diagnostics._backup()
    return (WORKS, "", text) if level == diagnostics.OK else (LOOK, "none in the last two days", text,
                                                             "Say 'back up Jarvis'")


def _tailscale():
    from plugins import diagnostics
    level, text = diagnostics._tailscale()
    if level == diagnostics.OK:
        return WORKS, "", text
    return LOOK, "not installed" if "not installed" in text else "not running", text, \
        "Needed only to reach this PC from outside your home"


def _home_assistant():
    from plugins import home_assistant as ha
    url, token = ha._cfg()
    if not url or not token:
        return SKIPPED, "not set up"
    ok, text = ha._test({})
    return (WORKS, "", text) if ok else (BROKEN, "it doesn't answer", text)


def _voiceprint():
    from core import voice_check as vc
    c = vc.check_voiceprint()
    if c.status == vc.OK:
        return WORKS, "", c.detail
    return LOOK, "not installed" if "not installed" in c.detail else "not learnt yet", c.detail, c.fix


def _reply_speed():
    from core import voice_check as vc
    c = vc.check_speed()
    if c.status == vc.SKIP:
        return SKIPPED, "no spoken answer to measure yet", c.detail, c.fix
    return WORKS if c.status == vc.OK else LOOK, f"first word after {c.data['median_ms'] / 1000:.1f} s", c.detail, c.fix


def _voice_parts():
    from core import voice_check as vc
    missing = [c for c in vc.check_packages() if c.status != vc.OK]
    if not missing:
        return WORKS, ""
    return LOOK, "missing: " + ", ".join(c.name for c in missing), "", \
        "pip install " + " ".join(c.fix.removeprefix("pip install ") for c in missing)


def _open_now():
    """Only that it can look: what is open stays out of the list and the report."""
    import sys
    if not sys.platform.startswith("win"):
        return SKIPPED, "only on a Windows PC"
    from core import open_now
    try:
        open_now.look()
    except open_now.NotOpen:
        pass
    return WORKS, "for \"send this page to my phone\""


QUIET = [("Internet", _internet), ("Gemini key", _gemini)] + \
        [(v[0], _doctor(k)) for k, v in _DOCTOR.items()] + \
        [("Screenshot", _probe("Screenshot")), ("Notes folder", _probe("Notes folder")),
         ("Dictation folder", _probe("Dictation")), ("Notion", _notion), ("Google", _google), ("Device sync", _sync),
         ("Backups", _backup), ("Tailscale", _tailscale), ("Home Assistant", _home_assistant),
         ("Knows your voice", _voiceprint), ("Seeing what is open", _open_now), ("Speed of spoken answers", _reply_speed), ("Voice parts", _voice_parts)]


def _guard(name: str, fn: Callable, limit: float = LIMIT_S) -> Optional[Result]:
    """Run one check, however badly it goes. An error gives its type to the report and its words to the screen."""
    box: list = []

    def work():
        try:
            box.append(fn())
        except Exception as e:
            box.append((BROKEN, f"the check failed ({type(e).__name__})", str(e)[:200]))
    t = threading.Thread(target=work, daemon=True, name=f"check-{name}")
    t.start()
    t.join(limit)
    if not box:
        return Result(name, LOOK, "no answer in time")
    if box[0] is None:
        return None
    return Result(name, *box[0])


def _sound(ctx: dict) -> list[Result]:
    """Microphone, speakers and wake word. One after another: they share the devices."""
    from core import voice_check as vc
    try:
        import sounddevice as sd
        devs = list(sd.query_devices())
    except Exception as e:
        return [Result("Microphone and speakers", BROKEN, f"the sound devices can't be read ({type(e).__name__})",
                       str(e)[:200], "python setup.py")]
    ctx["mic"] = any(d.get("max_input_channels", 0) > 0 for d in devs)
    ctx["speakers"] = any(d.get("max_output_channels", 0) > 0 for d in devs)
    out = []
    kind, names = "speakers", {}
    try:
        found = vc.check_devices()
        kind, names = found[-1].data.get("kind", "speakers"), {c.name: c.detail for c in found}
    except Exception:
        pass
    if not ctx["speakers"]:
        out.append(Result("Speakers", BROKEN, "none found", "", "Plug some in, then pick them in the settings"))
    floor = None
    if not ctx["mic"]:
        out.append(Result("Microphone", SKIPPED, "this PC has none", "",
                          "The phone can be the microphone: PROTOCOLS, Desk mic"))
    else:
        c = vc.check_noise(seconds=2.0)
        level = f"{c.data['db']:.0f} dB in a quiet moment" if c.data else "it could not record"
        out.append(Result("Microphone", {vc.OK: WORKS, vc.WARN: LOOK, vc.SKIP: SKIPPED}.get(c.status, BROKEN), level,
                          f"{names.get('Microphone', '')}: {c.detail}", c.fix))
        floor = c.data.get("rms") if c.status in (vc.OK, vc.WARN) else None
        ctx["mic"], ctx["floor"] = floor is not None, floor
    if ctx["speakers"] and floor is not None and kind != "headset":
        c = vc.check_echo(max(1e-5, floor), kind=kind)
        above = c.data.get("above_floor_db") or 0
        ctx["heard_itself"] = above >= 12 and c.data.get("delay_s") is not None
        if ctx["heard_itself"]:                      # nobody has to be asked whether the speakers make a sound
            out.append(Result("Sound from the speakers", WORKS, "the microphone heard them", c.detail))
        if c.status in (vc.OK, vc.WARN):
            removed = c.data.get("aec_db")
            out.append(Result("Hearing you over its own voice", WORKS if c.status == vc.OK else LOOK,
                              "the echo canceller isn't running" if removed is None and above >= 6 else
                              f"{removed:.0f} dB of its own voice removed" if removed is not None and above >= 6 else
                              "", c.detail, c.fix))
    if ctx["mic"]:
        from core import wake_word
        ctx["wake"] = wake_word.is_ready()
        out.append(Result("Wake word", WORKS if ctx["wake"] else LOOK, "" if ctx["wake"] else "not set up", "",
                          "" if ctx["wake"] else "CONTROLS, WAKE WORD"))
    return out


_ROW_STATUS = {WORKS, LOOK, BROKEN, SKIPPED}


def phone_rows(reply: dict) -> list[Result]:
    """The phone's own list (SelfCheck.kt), taken in without trusting it."""
    rows = []
    data = reply.get("data") if isinstance(reply.get("data"), dict) else {}
    for r in (data.get("rows") if isinstance(data.get("rows"), list) else [])[:60]:
        if not isinstance(r, dict) or r.get("status") not in _ROW_STATUS or not str(r.get("name") or "").strip():
            continue
        rows.append(Result(str(r["name"])[:40], r["status"], str(r.get("share") or "")[:120],
                           str(r.get("detail") or "")[:200], str(r.get("fix") or "")[:200], PHONE))
    return rows


def _phone(ctx: dict) -> list[Result]:
    from core import addons
    from plugins.phone_control import phone
    d = getattr(addons.assistant(), "_dashboard", None)
    if d is None:
        return [Result("Phone link", LOOK, "switched off on this PC", "", "Turn on Remote Control in Jarvis")]
    info = d.phone_info() if hasattr(d, "phone_info") else None
    if not info:
        return [Result("Phone link", LOOK, "no phone is connected right now", "", "Open the Jarvis app on the phone")]
    t = time.perf_counter()
    try:
        status = phone("status", {}, 12)
    except Exception as e:
        return [Result("Phone link", BROKEN, "the phone is linked but doesn't answer", str(e)[:200])]
    ms = (time.perf_counter() - t) * 1000
    ctx["phone"] = True
    out = [Result("Phone link", WORKS if status.get("ok") else LOOK, f"answers in {ms:.0f} ms", str(info.get("name") or ""))]
    if "self_check" not in (info.get("abilities") or []):
        out.append(Result("Phone app", LOOK, "too old to check itself", "", "Update it: PROTOCOLS, System update"))
        return out
    try:
        reply = phone("self_check", {}, 40)
    except Exception as e:
        return out + [Result("Phone app", BROKEN, f"its own check gave no answer ({type(e).__name__})", str(e)[:200])]
    rows = phone_rows(reply)
    if not rows:
        return out + [Result("Phone app", BROKEN, "its own check gave no list", str(reply.get("text") or "")[:200])]
    ctx["phone_note"] = True
    ctx["phone_version"] = str((reply.get("data") or {}).get("version") or "")[:60]
    return out + rows


def _ac(ctx: dict) -> list[Result]:
    from plugins import aircon
    try:
        from core.home import link
        if link.client():
            return [Result("AC remote", SKIPPED, "the hub does this, so check it there")]
    except Exception:
        pass
    have = aircon.codes()
    if not have:
        return [Result("AC remote", SKIPPED, "no codes saved yet", "", "Tell Jarvis the AC's make and model")]
    if not ctx.get("phone"):
        return [Result("AC remote", LOOK, f"{len(have)} codes saved, but no phone to send them")]
    from plugins.phone_control import phone
    try:
        r = phone("ir_info", {}, 10)
    except Exception as e:
        return [Result("AC remote", BROKEN, "the phone doesn't answer", str(e)[:200])]
    if not r.get("ok"):
        return [Result("AC remote", BROKEN, "this phone has no infrared sender", str(r.get("text") or "")[:120])]
    ctx["ac"] = ac_test_command(have)
    return [Result("AC remote", WORKS, f"{len(have)} codes saved and the phone can send them")]


def ac_test_command(have: dict) -> str:
    """What to try: 'off' if there is one, because an AC that is off already then only beeps."""
    from plugins.aircon import resolve
    return "off" if resolve("off", have)[0] else next(iter(sorted(have)), "")


# ── the questions ─────────────────────────────────────────────────────────────

@dataclass
class Question:
    key: str
    name: str                                        # the line in the list
    text: str
    needed: Callable[[dict], bool] = lambda ctx: True
    before: Optional[Callable[["Session"], None]] = None      # runs just before it is asked
    yes: Optional[Callable[["Session"], Optional[Result]]] = None     # None = its answer is a plain "works"
    no: tuple[str, str] = ("it did not work", "")     # (share, fix)
    where: str = PC
    acts: str = ""                                   # what a yes does outside this PC, when it does


def _play_sound(s: "Session") -> None:
    from core import voice_check as vc
    import sounddevice as sd
    sd.play(vc.chirp(1.0), samplerate=vc.SR, device=vc._device_or_none("out"))
    sd.wait()


def _hear_speech(s: "Session") -> Result:
    from core import voice_check as vc
    level = vc.rms(vc.record(5.0, vc._device_or_none("in")))
    above = vc.db(level) - vc.db(s.ctx.get("floor") or 1e-5)
    if above >= 12:
        return Result("Hearing you speak", WORKS, f"{above:.0f} dB above the room")
    return Result("Hearing you speak", LOOK if above >= 6 else BROKEN, f"only {max(0, above):.0f} dB above the room", "",
                  "Move closer, raise the microphone's level in Windows, or pick another one in the settings")


def _send_note(s: "Session") -> Optional[Result]:
    from plugins.phone_control import phone
    r = phone("self_check", {"note": True}, 15)
    if r.get("ok"):
        s.insert("phone_note_seen")
        return None
    return Result("Notes on the phone", BROKEN, "the phone could not show one", str(r.get("text") or "")[:200],
                  "On the phone: PROTOCOLS, Notifications", PHONE)


def _send_ac(s: "Session") -> Optional[Result]:
    from core import outcome
    from plugins import aircon
    r = aircon.send(s.ctx["ac"])
    if outcome.is_problem(r) and "status=unverified" not in r:
        return Result("AC by infrared", BROKEN, "the command could not be sent", r[:200])
    s.insert("ac_seen")
    return None


QUESTIONS = [
    Question("speakers", "Sound from the speakers", "Did you just hear a short rising sound from this PC?",
             lambda c: bool(c.get("speakers")) and not c.get("heard_itself"), before=_play_sound,
             no=("nothing was heard", "Pick the right speakers in the settings and check the volume")),
    Question("speech", "Hearing you speak",
             "Say yes, and then keep talking about anything for five seconds, so I can measure your voice. Ready?",
             lambda c: bool(c.get("mic")), yes=_hear_speech, no=("not tried", "")),
    Question("stop", "Stopping when you say stop",
             "Ask me to count to fifty, and say stop while I'm counting. Did I go quiet at once?",
             lambda c: bool(c.get("mic") or c.get("phone")),
             no=("it kept talking", "Say 'test my voice setup' for the step by step version")),
    Question("wake", "Waking up on Hey Jarvis",
             "Say Hey Jarvis from where you usually sit, while I'm asleep. Did I wake up?",
             lambda c: bool(c.get("wake")), no=("it did not wake up", "Raise the sensitivity in CONTROLS, WAKE WORD")),
    Question("phone_note", "Notes on the phone", "May I put one test note on your phone?",
             lambda c: bool(c.get("phone_note")), yes=_send_note, no=("not tried", ""), where=PHONE,
             acts="puts one test note on the phone"),
    Question("ac", "AC by infrared", "Point the phone at the AC. May I send it one command, \"{ac}\"?",
             lambda c: bool(c.get("ac")), yes=_send_ac, no=("not tried", ""), where=PHONE,
             acts="sends the AC one command"),
]
FOLLOW_UPS = {
    "phone_note_seen": Question("phone_note_seen", "Notes on the phone", "Did the test note show up on your phone?",
                                no=("sent, but it did not show up", "On the phone: PROTOCOLS, Notifications"), where=PHONE),
    "ac_seen": Question("ac_seen", "AC by infrared", "I've sent it. Did the AC beep or react?",
                        no=("sent, but the AC did not react", "The codes may be for another model, or the phone was too far"),
                        where=PHONE),
}
_BY_KEY = {q.key: q for q in QUESTIONS} | FOLLOW_UPS
_PERMISSION = {q.key for q in QUESTIONS if q.yes}      # a no there means "don't", not "it failed"

_YES = re.compile(r"^\W*(?:y|yes|yeah|yep|yup|sure|ok|okay|ready|go|go ahead|it did|i did|works|worked|true|1)\b", re.I)
_NO = re.compile(r"^\W*(?:n|no|nope|nah|nothing|false|0)\b|\b(?:not|never|didn'?t|doesn'?t|don'?t|won'?t|can'?t)\b", re.I)


def verdict(text: str) -> str:
    """'yes', 'no', 'skip', or '' when it isn't an answer."""
    t = str(text or "").strip()
    if re.search(r"\b(?:skip|next|later|don'?t know|not sure|can'?t tell)\b", t, re.I):
        return "skip"
    yes, no = _YES.match(t), _NO.search(t)
    if yes and no and not re.match(r"\W*(?:it|i) did", t, re.I):
        return ""                                    # "yes, but it didn't beep": ask again
    return "no" if no else "yes" if yes else ""


def own_yes(asked_at: float) -> bool:
    """Did the USER say yes since the question, in words the app itself heard or read? The model can't fake it."""
    from core import confirm, injection_guard
    return confirm.verdict(injection_guard.words_since(asked_at)) is True


class Session:
    """One check: what was found, what is still to ask. Kept on disk so it can be finished later."""

    def __init__(self, results: list[Result], ctx: dict, todo: Optional[list[str]] = None, at: float = 0.0):
        self.results, self.ctx, self.at = results, ctx, at or time.time()
        self.todo = [q.key for q in QUESTIONS if q.needed(ctx)] if todo is None else todo
        self.asked_at = 0.0
        self._prepared = ""
        self._lock = threading.RLock()

    # what to ask
    def question(self) -> Optional[Question]:
        return _BY_KEY[self.todo[0]] if self.todo else None

    def ask(self) -> str:
        """The question in words, after doing what it is about (the test sound). '' when nothing is left."""
        q = self.question()
        if q is None:
            return ""
        if q.before and self._prepared != q.key:
            try:
                q.before(self)
            except Exception as e:
                self._settle(Result(q.name, BROKEN, f"the test sound failed ({type(e).__name__})", str(e)[:200]))
                return self.ask()
        self._prepared = q.key
        self.asked_at = time.monotonic()
        return q.text.format(ac=str(self.ctx.get("ac") or "").replace("_", " "))

    def insert(self, key: str) -> None:
        self.todo.insert(1, key)

    def _settle(self, r: Optional[Result]) -> None:
        with self._lock:
            if r is not None:
                self.results = [x for x in self.results if (x.name, x.where) != (r.name, r.where)] + [r]
            if self.todo:
                self.todo.pop(0)
            self._prepared = ""
        self.save()

    def answer(self, said: str) -> bool:
        """Take the answer to the current question. False when it isn't one."""
        with self._lock:
            q, a = self.question(), verdict(said)
            if q is None or not a:
                return False
            if a == "skip" or (a == "no" and q.key in _PERMISSION):
                self._settle(Result(q.name, SKIPPED, "not tried" if q.key in _PERMISSION else "no answer", where=q.where))
            elif a == "no":
                self._settle(Result(q.name, BROKEN, q.no[0], "", q.no[1], q.where))
            elif q.yes is None:
                self._settle(Result(q.name, WORKS, "", where=q.where))
            else:
                try:
                    r = q.yes(self)
                except Exception as e:
                    r = Result(q.name, BROKEN, f"the test failed ({type(e).__name__})", str(e)[:200], "", q.where)
                self._settle(r)
            return True

    def stop(self) -> None:
        """Everything still to ask becomes 'not tried'."""
        while self.todo:
            q = self.question()
            self._settle(Result(q.name, SKIPPED, "not tried", where=q.where))

    # what came out
    def count(self, status: str) -> int:
        return sum(r.status == status for r in self.results)

    def headline(self) -> str:
        bad, look, good = self.count(BROKEN), self.count(LOOK), self.count(WORKS)
        if not bad and not look:
            return f"All {good} things I could try work."
        parts = [f"{good} work"] + ([f"{look} need{'s' if look == 1 else ''} a look"] if look else []) + \
                ([f"{bad} do{'es' if bad == 1 else ''}n't work"] if bad else [])
        return ", ".join(parts) + "."

    def _groups(self):
        for status, head in _HEADS:
            rows = [r for r in self.results if r.status == status]
            if rows:
                yield status, head, rows

    def plain(self) -> str:
        out = [self.headline()]
        for status, head, rows in self._groups():
            out += ["", head.upper()]
            for r in rows:
                out.append(f"  {'Phone, ' if r.where == PHONE else ''}{r.name}" + (f": {r.detail or r.share}" if r.detail or r.share else ""))
                if r.fix and status in (BROKEN, LOOK):
                    out.append(f"      What to do: {r.fix}")
        return "\n".join(out)

    def report(self) -> str:
        """No names, keys, addresses or error texts: only this file's own sentences and numbers."""
        from core import edition
        private = _known_private()
        phone = safe(self.ctx.get("phone_version") or "", private)
        out = ["JARVIS SELF-CHECK", f"PC: {edition.tag()}, {platform.system()} {platform.release()}, "
               f"Python {platform.python_version()}"] + ([f"Phone: {phone}"] if phone else []) + \
              [time.strftime("%d %b %Y, %H:%M", time.localtime(self.at)), self.headline()]
        for status, head, rows in self._groups():
            if status == WORKS:
                out += ["", head + ": " + "; ".join(self._line(r, private) for r in rows)]
            else:
                out += ["", head + ":"] + ["- " + self._line(r, private) for r in rows]
        if self.todo:
            out += ["", f"Still to ask: {len(self.todo)}"]
        return "\n".join(out)

    @staticmethod
    def _line(r: Result, private: set[str]) -> str:
        share = safe(r.share, private)
        name = safe(r.name, private if r.where == PHONE else set())
        return ("phone " if r.where == PHONE else "") + name + (f" ({share})" if share else "")

    # between restarts
    def save(self) -> None:
        try:
            p = _path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"at": self.at, "results": [asdict(r) for r in self.results], "ctx": self.ctx,
                                       "todo": self.todo}, indent=1), encoding="utf-8")
            tmp.replace(p)
        except Exception as e:
            print(f"[check yourself] couldn't save: {e}")


PATH: Optional[Path] = None          # tests point this at a temp file


def _path() -> Path:
    return PATH or Path(__file__).resolve().parent.parent / "memory" / "check_yourself.json"


def load() -> Optional[Session]:
    """The last check, if it is less than a day old."""
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        if time.time() - float(d["at"]) > KEEP_S:
            return None
        return Session([Result(**r) for r in d["results"]], dict(d["ctx"]), [k for k in d["todo"] if k in _BY_KEY],
                       float(d["at"]))
    except Exception:
        return None


# ── running it ────────────────────────────────────────────────────────────────

def run_all(progress: Callable[[str], None] = lambda m: None) -> Session:
    """Everything that needs nobody. Takes about half a minute; call it from a worker thread."""
    ctx: dict = {}
    progress("Trying my own parts, the internet and your accounts")
    with ThreadPoolExecutor(6, thread_name_prefix="check") as pool:
        quiet = [pool.submit(_guard, name, fn) for name, fn in QUIET]

        def several(name: str, fn: Callable, limit: float) -> list[Result]:
            box: list = []

            def work():
                box.append(fn(ctx))
                return WORKS, ""
            r = _guard(name, work, limit)
            return box[0] if box else [r] if r else []
        phone = pool.submit(lambda: several("Phone link", _phone, 70) + several("AC remote", _ac, 20))
        progress("Listening to the room and playing a short sound")
        sound = several("Microphone and speakers", _sound, 45)
        progress("Asking the phone")
        results = sound + [r for r in (f.result() for f in quiet) if r is not None] + phone.result()
    s = Session(results, ctx)
    s.save()
    return s
