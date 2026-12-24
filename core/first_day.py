"""
core/first_day.py — "walk me through it": setting Jarvis up and trying it on the real PC and phone, one step at a
time, with one report at the end.

    start()              a new walk, or the one that was left
    current()            the step to show now, or None at the end
    settle(key, ...)     what came of it
    report()             the text to paste to somebody else

THREE PARTS
    setup   what Jarvis can see for itself (a key, a linked phone). What is there already is never asked about, and
            a step that is waited for ends by itself (`have`).
    check   "check yourself" (core/check_yourself.py), which tries everything that needs no step by step.
    try     the few things only a person can judge, the most important first.
    more    afterwards, when asked: the lines of MORE_TO_TRY.md, read from the file, so there is one list to keep.

WHERE IT STAYS
    memory/first_day.json on this PC, not synced: each PC has its own walk. It has no end date. Some steps need
    Jarvis closed and opened again; BOOT tells whether that happened.

THE REPORT
    Holds this file's own sentences, the names of the tools that failed during a step, and what the user typed about
    it, which goes through check_yourself.safe() like everything else.
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core import check_yourself as cy

WORKED, FAILED, SKIPPED, MISSING = "worked", "failed", "skipped", "missing"      # missing = something it needs isn't there
SETUP, CHECK, TRY, MORE = "setup", "check", "try", "more"
PC, PHONE = "PC", "Phone"
BOOT = f"{time.time():.3f}"
ROOT = Path(__file__).resolve().parent.parent
PATH: Optional[Path] = None              # tests point this at a temp file
MORE_FILES = (ROOT / "docs" / "MORE_TO_TRY.md", ROOT / "MORE_TO_TRY.md")
_NOTE = 400                              # characters of the user's own words kept per step


@dataclass
class Step:
    key: str
    title: str
    do: str                                       # what to do, in words that can be read out
    ask: str = "Did that work?"
    part: str = TRY
    where: str = PC
    have: Optional[Callable[[], bool]] = None     # Jarvis can see for itself that it is done
    open: tuple[str, str] = ("", "")              # (button, what the window opens: gui/window.py open_setup)
    needs: tuple[str, ...] = ()                   # "phone", "mic"
    tip: str = ""                                 # worth trying when it failed
    after: str = ""                               # it needs Jarvis closed; what to do once it is open again


# ── what Jarvis can see for itself ────────────────────────────────────────────

def _doctor_ok(name: str) -> Callable[[], bool]:
    def go() -> bool:
        from core import doctor
        r = dict(doctor.CHECKS)[name](False)
        return bool(r) and r[0] == doctor.OK
    return go


def _phone() -> Optional[dict]:
    from plugins.phone_control import phone_info
    return phone_info()


def _wake() -> bool:
    from core import wake_word
    return wake_word.is_ready()


def _google() -> bool:
    from plugins import _google_auth
    return _google_auth.TOKEN_FILE.exists()


def _ac() -> bool:
    from core.home import link
    from plugins import aircon
    return bool(link.client() or aircon.codes())


def _checked() -> bool:
    s = cy.load()
    return s is not None and not s.todo and s.at >= float(_load().get("at") or 0)


NEEDS: dict[str, tuple[Callable[[], bool], str]] = {
    "phone": (lambda: bool(_phone()), "no phone was linked"),
    "mic": (_doctor_ok("Mic & speakers"), "this PC has no microphone"),
}

STEPS = [
    Step("key", "Gemini key", "Get a free key at aistudio.google.com/apikey and paste it into Jarvis.", "Is it in?", SETUP,
         have=_doctor_ok("Gemini key"), open=("ENTER KEY", "key")),
    Step("sync", "The same memory as your other PC",
         "Bring Jarvis over from your other PC with the sync passphrase. Memory, settings and keys come along. "
         "Skip this if this is your only PC.", "Is it done?", SETUP,
         have=_doctor_ok("Device sync"), open=("BRING IT OVER", "join"),
         tip="The other PC has to have synced first: say \"sync now\" there."),
    Step("audio", "Microphone and speakers",
         "Plug in a headset or a microphone, then pick it. Without one, the phone can listen for this PC: phone app, "
         "PROTOCOLS, Desk mic.", "Is it picked?", SETUP, have=_doctor_ok("Mic & speakers"), open=("PICK THEM", "audio")),
    Step("wake", "Hey Jarvis", "Switch the wake word on, so you can start talking without a click. The first time, it "
         "downloads a small file.", "Is it on?", SETUP, have=_wake, open=("SWITCH ON", "wake"), needs=("mic",)),
    Step("phone", "Link your phone", "Open the Jarvis app on the phone and link it to this PC. The button here shows the "
         "code to scan.", "Is it linked?", SETUP, PHONE, have=lambda: bool(_phone()), open=("SHOW THE CODE", "phone"),
         tip="Both need the same Wi-Fi, or Tailscale switched on on both."),
    Step("phone_app", "The newest phone app", "On the phone: PROTOCOLS, System update.", "Is it updated?", SETUP, PHONE,
         have=lambda: "self_check" in ((_phone() or {}).get("abilities") or ()), needs=("phone",)),
    Step("google", "Email and calendar", "Say or type \"sign in to Google again\" and follow the page that opens.",
         "Are you signed in?", SETUP, have=_google),
    Step("ac", "Your AC", "Say or type \"open the home dashboard\", press Add AC codes there, and try a few in the room.",
         "Does the AC react?", SETUP, have=_ac, needs=("phone",),
         tip="Tell Claude the AC's make and model, and the codes can be looked up."),
    Step("check", "Check yourself", "Now I try my own parts, on this PC and the linked phone. A short sound plays, then I "
         "ask a few short questions.", "Shall I start?", CHECK, have=_checked),
    Step("turns", "Talking", "Ask \"what's the time?\": the answer should come quickly. Then say \"open Spotify and\", wait "
         "two seconds, and say \"play some jazz\".", "Was I quick, and did I wait for the end of your sentence?",
         needs=("mic",), tip="Say \"test my voice setup\" for the step by step version."),
    Step("over", "Talking over me", "Ask for something long, and start talking in the middle of the answer.",
         "Did I stop at once and answer what you said?", needs=("mic",), tip="Say \"set up my voice\" and do the echo step."),
    Step("yes", "A yes is a yes", "Say \"text\", a friend's name, and \"I'm testing\". When I ask, say \"no, send it to Mum "
         "instead\". Then say \"cancel\".", "Was nothing sent?", where=PHONE, needs=("phone",)),
    Step("remember", "Remembering", "Say \"remember that my locker code is 1234\". Then quit Jarvis and open it again. I "
         "carry on from here.", "Did I know it?",
         after="Ask \"what's my locker code?\". Afterwards, say \"forget my locker code\"."),
    Step("phone_talk", "Talking to the phone", "On the phone's loudspeaker: ask what the time is, then talk over a long "
         "answer.", "Did it stop and answer you, without interrupting itself?", where=PHONE, needs=("phone",),
         tip="If it interrupts itself, switch Talk over Jarvis off in PROTOCOLS."),
    Step("phone_alone", "The phone without this PC", "Quit Jarvis here. On the phone, ask \"will it rain tomorrow?\", \"remind "
         "me in five minutes to stretch\" and \"what did I miss?\". Then open Jarvis here again.",
         "Did the phone do all three, and did the reminder come?", where=PHONE, needs=("phone",),
         after="You tried the phone while Jarvis was closed here."),
    Step("locked", "A locked phone", "Lock the phone. The torch and AC buttons should work at once. Then send a text from "
         "the Ask box.", "Did the buttons work, and did the text ask you to unlock?", where=PHONE, needs=("phone",)),
    Step("move", "Moving a talk", "Talk with me about something here, say \"carry on on my phone\", and go on there. Then say "
         "\"carry on on my PC\".", "Did I know both times what you were talking about?", where=PHONE, needs=("phone",)),
]
_BY_KEY = {s.key: s for s in STEPS}


# ── MORE_TO_TRY.md ────────────────────────────────────────────────────────────

def more(topic: str = "") -> list[Step]:
    """Its lines as steps, in the file's order; with a topic only the ones whose heading or words fit."""
    text = ""
    for f in MORE_FILES:
        try:
            text = f.read_text(encoding="utf-8")
            break
        except OSError:
            continue
    out, head, item = [], "", []

    def close() -> None:
        if item:
            words = re.sub(r"\*\*|`|(?<!\w)\*|\*(?!\w)", "", " ".join(item)).strip()
            title = re.split(r"(?<=[^.])[.:](?:\s|$)", words)[0]
            title = title if len(title) <= 60 else title[:57].rsplit(" ", 1)[0] + "…"
            out.append(Step("more:" + hashlib.sha256(words.encode()).hexdigest()[:10], f"{head}: {title}" if head else title,
                            words, "Did all of that work?", MORE))
            item.clear()
    for line in text.splitlines():
        if line.startswith("## "):
            close()
            head = re.split(r"[,(]", line[3:])[0].strip()
        elif line.startswith("- "):
            close()
            if line.startswith("- [ ] "):
                item.append(line[6:].strip())
        elif item and line.startswith("  ") and line.strip():
            item.append(line.strip())
        else:
            close()
    close()
    want = [w for w in re.findall(r"\w{3,}", topic.lower()) if w not in ("the", "and", "more", "things", "part")]
    return [s for s in out if all(w in f"{s.title} {s.do}".lower() for w in want)]


def _step(key: str) -> Optional[Step]:
    if key in _BY_KEY:
        return _BY_KEY[key]
    return next((s for s in more() if s.key == key), None)        # None: the line was changed or taken out


# ── the walk ──────────────────────────────────────────────────────────────────
# {"at", "plan": [keys], "done": {key: {status, note, at, mark, title, do, tools}}, "shown", "boot", "tools",
#  "check": report, "told": key}

_lock = threading.RLock()


def _path() -> Path:
    return PATH or ROOT / "memory" / "first_day.json"


def _load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("plan"), list) and isinstance(d.get("done"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {}


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _true(fn: Optional[Callable[[], bool]]) -> bool:
    try:
        return bool(fn and fn())
    except Exception:
        return False


def started() -> bool:
    return bool(_load())


def active() -> bool:
    d = _load()
    return any(k not in d["done"] for k in d["plan"]) if d else False


def start(over: bool = False) -> None:
    """Begin, or go on where it was left. What was only missing something is tried again."""
    with _lock:
        d = _load()
        if d and not over:
            d["done"] = {k: r for k, r in d["done"].items() if r["status"] != MISSING}
        else:
            d = {"at": time.time(), "plan": [s.key for s in STEPS if s.part != SETUP or not _true(s.have)], "done": {}}
        _save(d)


def add_more(topic: str = "") -> int:
    """Put lines of MORE_TO_TRY.md at the end. How many."""
    with _lock:
        d = _load() or {"at": time.time(), "plan": [], "done": {}}
        new = [s.key for s in more(topic) if s.key not in d["done"]]
        # those asked for now come first; what was still open of the long list goes
        d["plan"] = [k for k in d["plan"] if k in d["done"] or not k.startswith("more:")] + new
        _save(d)
        return len(new)


def retry_failed() -> int:
    """The ones that failed, once more: after an update, say."""
    with _lock:
        d = _load()
        again = [k for k in d.get("plan", []) if d["done"].get(k, {}).get("status") == FAILED]
        for k in again:
            d["done"].pop(k)
        if again:
            d["plan"] = [k for k in d["plan"] if k in d["done"]] + again + \
                        [k for k in d["plan"] if k not in d["done"] and k not in again]
            _save(d)
        return len(again)


def _mark() -> str:
    from core import edition
    return edition.MARK


def _record(d: dict, s: Step, status: str, note: str = "") -> None:
    d["done"][s.key] = {"status": status, "note": " ".join(note.split())[:_NOTE], "at": time.time(), "mark": _mark(),
                        "title": s.title, "do": s.do, "tools": d.get("tools") or []}
    d["tools"], d["shown"] = [], ""


def current() -> Optional[Step]:
    """The next step. Passes by what is done already, and what needs something this PC hasn't got."""
    with _lock:
        d = _load()
        if not d:
            return None
        changed, found = False, None
        for key in d["plan"]:
            if key in d["done"]:
                continue
            s = _step(key)
            lacks = next((NEEDS[n][1] for n in s.needs if not _true(NEEDS[n][0]) and not (n == "phone" and _had_phone(d))), "") if s else ""
            if s is None:
                d["done"][key] = {"status": SKIPPED, "note": "", "at": time.time(), "mark": _mark(), "title": "", "do": "", "tools": []}
            elif lacks:
                _record(d, s, MISSING, lacks)
            elif _true(s.have):
                if s.part == CHECK:
                    d["check"] = cy.load().report()
                _record(d, s, WORKED)
            else:
                found = s
                break
            changed = True
        if found and d.get("shown") != found.key:
            d["shown"], d["boot"], d["tools"], changed = found.key, BOOT, [], True
        if changed:
            _save(d)
        return found


def _had_phone(d: dict) -> bool:
    """A phone was linked during this walk, so one that is away now is only asleep or out of reach."""
    return "phone" not in d["plan"] or d["done"].get("phone", {}).get("status") == WORKED


def phone_away(s: Step) -> str:
    return "I can't reach your phone right now, so open the Jarvis app there first." \
        if "phone" in s.needs and not _true(NEEDS["phone"][0]) and not reopened(s) else ""


def reopened(s: Step) -> bool:
    """Was Jarvis closed and opened since this step was first shown?"""
    d = _load()
    return bool(s.after) and d.get("shown") == s.key and d.get("boot") != BOOT


def settle(key: str, status: str, note: str = "") -> bool:
    """What came of the step that is shown. False when it is no longer that one (a button pressed twice)."""
    with _lock:
        d, s = _load(), _step(key)
        if s is None or d.get("shown") != key or key in d["done"]:
            return False
        _record(d, s, status, note)
        _save(d)
        return True


def heard(tool: str, result: str) -> None:
    """main.py, after every tool: one that failed while a step was being tried belongs in the report. Never raises."""
    try:
        if tool in ("first_day", "self_check") or not _path().exists():
            return
        from core import outcome
        if not outcome.is_problem(result) and not str(result).startswith("Tool '"):      # main.py's words for an exception
            return
        with _lock:
            d = _load()
            if d.get("shown") and _step(d["shown"]).part != SETUP and tool not in (d.get("tools") or []):
                d["tools"] = ((d.get("tools") or []) + [tool])[-6:]
                _save(d)
    except Exception as e:
        print(f"[first day] {e!r}")


def place(s: Step) -> str:
    """"4 of 14"."""
    d = _load()
    return f"{d['plan'].index(s.key) + 1} of {len(d['plan'])}"


def tip_for_last() -> str:
    """What to try about the step that failed just now."""
    d = _load()
    last = max(d.get("done", {}).items(), key=lambda kv: kv[1]["at"], default=None)
    s = _BY_KEY.get(last[0]) if last and last[1]["status"] == FAILED else None
    return s.tip if s else ""


def offer() -> str:
    """One line for a Jarvis that was never walked through, once."""
    with _lock:
        if _path().exists():
            return ""
        _save({"offered": True})
        return "I can walk you through setting up and trying me on this PC and your phone, one step at a time. " \
               "Say \"walk me through the setup\", or find it under Ctrl+K."


def reminder() -> str:
    """For the start of Jarvis: one line about a walk that was left, once for each place it was left at."""
    with _lock:
        d = _load()
        s = current() if d else None
        if s is None or d.get("told") == s.key:
            return ""
        d = _load()
        d["told"] = s.key
        _save(d)
        return f"We stopped at step {place(s)}: {s.title}. Say \"carry on with the setup\" when you have a minute."


# ── what came out ─────────────────────────────────────────────────────────────

def _rows(status: str) -> list[dict]:
    d = _load()
    return [d["done"][k] for k in d.get("plan", []) if k in d["done"] and d["done"][k]["status"] == status and d["done"][k]["title"]]


def headline() -> str:
    good, bad = len(_rows(WORKED)), len(_rows(FAILED))
    left = len(_rows(SKIPPED)) + len(_rows(MISSING))
    return ", ".join([f"{good} worked"] + ([f"{bad} didn't"] if bad else []) + ([f"{left} not tried"] if left else [])) + "."


def report() -> str:
    from core import edition
    private = cy._known_private()

    def clean(text: str) -> str:
        return cy.safe(text, private, _NOTE)
    out = ["JARVIS, SET UP AND TRIED STEP BY STEP", f"PC: {edition.tag()}, {platform.system()} {platform.release()}",
           time.strftime("%d %b %Y, %H:%M"), headline()]
    if _rows(FAILED):
        out += ["", "Didn't work:"]
        for r in _rows(FAILED):
            out.append(f"- {r['title']} ({time.strftime('%d %b %H:%M', time.localtime(r['at']))}, Mark {r['mark']})")
            out.append(f"  Asked to do: {r['do']}")
            if r["note"]:
                out.append(f"  What happened: {clean(r['note'])}")
            if r["tools"]:
                out.append(f"  Tools that failed meanwhile: {', '.join(r['tools'])}")
    if _rows(SKIPPED) or _rows(MISSING):
        out += ["", "Not tried: " + "; ".join([r["title"] for r in _rows(SKIPPED)] +
                                               [f"{r['title']} ({r['note']})" for r in _rows(MISSING)])]
    if _rows(WORKED):
        out += ["", "Worked: " + "; ".join(r["title"] for r in _rows(WORKED))]
    if _load().get("check"):
        out += ["", _load()["check"]]
    return "\n".join(out)
