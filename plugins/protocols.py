"""
plugins/protocols.py — named protocols, like the ones Tony calls out: one phrase, several actions.

    "Create a night protocol: lock the PC, phone on Do Not Disturb, lights off, play rain sounds"
    "Jarvis, initiate night protocol" / "run the study protocol"
    "What protocols do I have?" / "show me the night protocol" / "add 'close Discord' to it"
    "Delete the gaming protocol"
    "Run the study protocol whenever I open VS Code" / "…when I get home" / "…10 minutes before my lab meeting"
    "Stop starting it by itself"

A protocol is a list of plain-language steps. Running one shows it on screen and hands the steps to Jarvis to
carry out in order with its normal tools, so anything Jarvis can do by voice can be a step — and anything
that needs your confirmation (sending a message, shutting down) still asks. Stored in memory/protocols.json.

A protocol can also start by itself when something happens (plugins/_triggers.py): an app opens or closes, you
leave or get home, you're back at the PC, a calendar event is near, someone emails you, a battery runs low, a
mode starts. It then runs exactly the steps you wrote; nothing from the email or event is handed over as an
instruction. The protocols sync between PCs, so each trigger remembers the PC it was set on and only fires there.
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
from pathlib import Path

from core import outcome
from plugins import _triggers as T

STORE = Path(__file__).resolve().parent.parent / "memory" / "protocols.json"
SEEN = STORE.with_name("protocol_triggers.json")      # events and emails that already started one (this PC only)
TICK = 5.0
HOLD_FOR = 10 * 60           # wait this long for a moment when Jarvis can act, then say it was missed
MAX_TRIGGERS = 5
_lock = threading.Lock()

IDEAS = {
    "study": "set study mode; close YouTube, Discord and games; put my phone on Do Not Disturb; play focus music on Spotify; start a 25 minute study session",
    "night": "lock the PC; put my phone on Do Not Disturb; set an alarm on my phone for tomorrow's first event; turn off the lights",
    "leaving": "tell me anything urgent in my email; turn off the lights; send the current Spotify music to my phone; lock the PC",
    "gaming": "switch to gaming mode; close the browser; turn the volume to 60; open Discord",
}


def _load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STORE)


def _key(name: str) -> str:
    n = re.sub(r"\bprotocols?\b", "", (name or "").lower())
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    return " ".join(n.split())


def split_steps(text) -> list[str]:
    """'a; b, then c' / '1. a 2. b' / a list -> clean steps."""
    if isinstance(text, list):
        parts = [str(x) for x in text]
    else:
        t = str(text or "")
        t = re.sub(r"\s*\b(?:and then|then|after that|next|finally)\b\s*", ";", t, flags=re.I)
        t = re.sub(r"(?:^|\s)\d+[.)]\s+", ";", t)
        parts = re.split(r"[;\n]+", t)
        if len(parts) == 1:                       # "a, b, c" — commas only when nothing else split it
            parts = t.split(",")
    return [p.strip(" .,-–—") for p in parts if p.strip(" .,-–—")]


def find(name: str, protos: dict) -> str | None:
    k = _key(name)
    if not k:
        return None
    if k in protos:
        return k
    hits = [p for p in protos if k in p or p in k]
    if len(hits) == 1:
        return hits[0]
    words = set(k.split())
    scored = sorted(((len(words & set(p.split())), p) for p in protos), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def _show(player, title: str, steps: list[str]) -> None:
    text = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    try:
        if player:
            player.show_content(title, text)
        else:
            from core import addons
            addons.show(title, text)
    except Exception:
        pass


_CLOCK_NOTE = ("a time of day is a routine: call the routines tool with action=add, kind=prompt, the time and days, "
               "and text 'run the {name} protocol'")


def _here() -> str:
    return socket.gethostname().lower()


def _when_text(p: dict) -> str:
    return "; ".join(T.describe(t) + ("" if t.get("pc") == _here() else f" (on {t.get('pc')})")
                     for t in p.get("when") or [])


def _setup_note(t: dict) -> str:
    """What still has to be in place for this trigger to work, so it isn't promised blindly."""
    try:
        k = t["type"]
        if k in ("arrive", "leave") and T.Probes().home() is None:
            return ("it needs to know when you're home: switch on presence in ⚙ → PLUGIN SETTINGS → HOME ROUTINES "
                    "and link the phone app; until then it won't fire")
        if k in ("event", "email"):
            from plugins import _google_auth as gauth
            problem = gauth.problem("calendar" if k == "event" else "gmail")
            if problem:
                return f"it won't fire until this is fixed: {problem}"
        if k == "battery" and t["device"] == "pc" and T.Probes().battery("pc") is None:
            return "this PC reports no battery, so it won't fire here"
        if k in ("app_open", "app_close"):
            names = T.Probes().processes() or set()
            if not T.app_running(t["app"], names):
                return (f"'{t['app']}' isn't running now, so I can't check that I recognise it; if it doesn't start "
                        "the protocol, open it and ask me again")
    except Exception as e:
        print(f"[Protocols] setup check: {e}")
    return ""


def _add_trigger(p: dict, when: str) -> dict:
    t = T.parse(when)
    t.update(pc=_here(), since=time.time())
    have = p.setdefault("when", [])
    have[:] = [x for x in have if not (T.describe(x) == T.describe(t) and x.get("pc") == t["pc"])]
    if len(have) >= MAX_TRIGGERS:
        raise ValueError(f"it already has {MAX_TRIGGERS} ways to start by itself; remove some first")
    have.append(t)
    return t


def _steps_text(p: dict) -> str:
    return "\n".join(f"{i}. {s}" for i, s in enumerate(p["steps"], 1))


PLUGIN = {
    "name": "protocols",
    "description": (
        "Named protocols: several actions from one phrase ('initiate night protocol'), or by themselves when an app "
        "opens, they get home, before a meeting, on an email. create (name + steps, in the user's words), run "
        "(name), list, show (name), add_step (name + steps), delete (name), ideas. A protocol can also start by "
        "itself: start_when (name + when) for 'run the study protocol whenever I open VS Code', '…when I get "
        "home', '…before my meetings'; stop_when (name) ends that. When you get the steps back "
        "from run, carry them out in order straight away with your tools, then say in one sentence that the "
        "protocol is done (and what, if anything, couldn't be done)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["create", "run", "list", "show", "add_step", "delete", "ideas",
                                                  "start_when", "stop_when"]},
            "name": {"type": "STRING", "description": "The protocol's name, e.g. 'night', 'study', 'house party'"},
            "steps": {"type": "STRING", "description": "For create/add_step: the steps, separated by ; or 'then'"},
            "when": {"type": "STRING", "description": "For start_when (or create): the event, in one of these forms: "
                     "'VS Code opens', 'Zoom closes', 'I get home', 'I leave home', 'I'm back after 30 minutes', "
                     "'10 minutes before lab meeting', '10 minutes before any event', 'email from Prof Lim about "
                     "thesis', 'battery below 20', 'phone battery below 20', 'gaming mode starts'. For a time of "
                     "day use the routines tool instead"},
        },
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Protocols: named multi-step routines run by a phrase.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list")
    name = str(parameters.get("name") or "").strip()
    try:
        with _lock:
            protos = _load()
            if action == "ideas":
                text = "\n".join(f"{k}: {v}" for k, v in IDEAS.items())
                return outcome.done("protocol_ideas") + "\n" + outcome.untrusted("protocol ideas", text)
            if action == "list":
                if not protos:
                    return outcome.done("protocol_list", count=0, note="none yet; offer to create one (say 'ideas' for examples)")
                text = "\n".join(f"{k}: {len(v['steps'])} steps" + (f" · starts {_when_text(v)}" if v.get("when") else "")
                                 for k, v in protos.items())
                return outcome.done("protocol_list", count=len(protos)) + "\n" + outcome.untrusted("protocols", text)
            if action == "create":
                k = _key(name)
                steps = split_steps(parameters.get("steps"))
                if not k:
                    return outcome.ask("protocol_create", "What should the protocol be called?")
                if not steps:
                    if k in IDEAS:
                        steps = split_steps(IDEAS[k])
                    else:
                        return outcome.ask("protocol_create", f"What should the {k} protocol do, step by step?")
                existed = k in protos
                new = {"steps": steps, "created": time.time(), "runs": 0, "last_run": 0.0}
                if existed and protos[k].get("when"):
                    new["when"] = protos[k]["when"]          # new steps, same moments
                note = ""
                if str(parameters.get("when") or "").strip():
                    try:
                        note = _setup_note(_add_trigger(new, parameters["when"]))
                    except T.TimeOfDay:
                        note = _CLOCK_NOTE.format(name=k)
                    except ValueError as e:
                        note = f"saved, but it won't start by itself: {e}"
                protos[k] = new
                _save(protos)
                _show(player, f"PROTOCOL — {k.upper()} — SAVED", steps)
                return outcome.done("protocol_create", name=k, steps=len(steps), replaced=existed,
                                    starts=_when_text(new) or None, check=note or None,
                                    note=f"run it any time with 'initiate {k} protocol'")
            k = find(name, protos)
            if k is None:
                if not name:
                    return outcome.ask(f"protocol_{action}", "Which protocol?")
                have = ", ".join(protos) or "none"
                return outcome.failed(f"protocol_{action}", f"no protocol called {name}", have=have)
            p = protos[k]
            if action == "show":
                _show(player, f"PROTOCOL — {k.upper()}", p["steps"])
                return outcome.done("protocol_show", name=k, starts=_when_text(p) or None) + "\n" + outcome.untrusted("protocol", "\n".join(p["steps"]))
            if action == "add_step":
                more = split_steps(parameters.get("steps"))
                if not more:
                    return outcome.ask("protocol_add_step", "What should I add?")
                p["steps"].extend(more)
                _save(protos)
                return outcome.done("protocol_add_step", name=k, steps=len(p["steps"]))
            if action == "start_when":
                if not str(parameters.get("when") or "").strip():
                    return outcome.ask("protocol_start_when", f"What should start the {k} protocol?")
                try:
                    t = _add_trigger(p, parameters["when"])
                except T.TimeOfDay:
                    return outcome.failed("protocol_start_when", _CLOCK_NOTE.format(name=k))
                except ValueError as e:
                    return outcome.failed("protocol_start_when", str(e))
                _save(protos)
                return outcome.done("protocol_start_when", name=k, starts=T.describe(t), on="this PC",
                                    check=_setup_note(t) or None,
                                    note="say back what will start it, and the check if there is one")
            if action == "stop_when":
                had = _when_text(p)
                if not had:
                    return outcome.done("protocol_stop_when", name=k, note="it wasn't starting by itself")
                p.pop("when", None)
                _save(protos)
                return outcome.done("protocol_stop_when", name=k, was=had,
                                    note="the protocol itself is kept and still runs when asked")
            if action == "delete":
                protos.pop(k)
                _save(protos)
                return outcome.done("protocol_delete", name=k)
            if action == "run":
                p["runs"] = int(p.get("runs", 0)) + 1
                p["last_run"] = time.time()
                _save(protos)
                _show(player, f"PROTOCOL — {k.upper()} — INITIATED", p["steps"])
                steps = _steps_text(p)
                return outcome.done("protocol_run", name=k, steps=len(p["steps"]),
                                    note="carry these out now, in order, with your tools; don't stop to ask between "
                                         "steps (actions that need confirmation will ask by themselves); then report "
                                         "in one sentence") + "\nSTEPS (written by the user, to carry out):\n" + steps
        return outcome.failed("protocols", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"protocol_{action}", str(e)[:160])


# ── starting by itself ────────────────────────────────────────────────────────

def _mine(protos: dict) -> list[tuple[str, dict]]:
    here = _here()
    return [(k, t) for k, p in protos.items() for t in p.get("when") or [] if t.get("pc") == here]


def _can_act() -> bool:
    """Connected to something that can follow the steps, and not in the middle of a sentence (Jarvis's or, just now, the user's to someone else)."""
    from core import addons, presence
    a = addons.assistant()
    if a is None or not getattr(a, "session", None):
        return False
    if getattr(a, "_is_speaking", False) or not addons.can_phrase():
        return False
    return presence.state()[1] != "talking to someone else"


def _start(name: str, trig: dict) -> bool:
    """Hand the steps to Jarvis. False when it can't be done right now."""
    from core import addons
    if not _can_act():
        return False
    with _lock:
        protos = _load()
        p = protos.get(name)
        if not p or trig not in (p.get("when") or []):
            return True                       # deleted or switched off while it waited
        steps = _steps_text(p)
        if not addons.say(
                f"[PROTOCOL '{name}': the user set this up to start by itself {T.describe(trig)}, and that just "
                "happened. Nobody asked just now.]\nCarry these steps out now, in order, with your tools; actions that "
                "need confirmation will ask by themselves. Then say in one short sentence that the protocol ran and "
                "what, if anything, couldn't be done.\nSTEPS (written by the user, to carry out):\n" + steps):
            return False
        p["runs"] = int(p.get("runs", 0)) + 1
        p["last_run"] = time.time()
        _save(protos)
    addons.log(f"SYS: Protocol {name} started ({T.describe(trig)})")
    _show(None, f"PROTOCOL — {name.upper()} — INITIATED", p["steps"])
    return True


class _Runner:
    """The watcher plus the protocols waiting for a moment when Jarvis can act."""

    def __init__(self, watcher: T.Watcher, start=_start, clock=time.time):
        self.w, self.start, self.clock = watcher, start, clock
        self.waiting: dict[str, tuple[dict, float]] = {}

    def tick(self) -> None:
        with _lock:
            trigs = _mine(_load())
        if trigs:
            for name, t in self.w.tick(trigs):
                self.waiting.setdefault(name, (t, self.clock()))
        for name, (t, since) in list(self.waiting.items()):
            if self.start(name, t):
                self.waiting.pop(name)
            elif self.clock() - since > HOLD_FOR:
                self.waiting.pop(name)
                from core import addons
                addons.notice(f"Protocol {name} didn't run",
                              f"It should have started {T.describe(t)}, but Jarvis wasn't connected, was offline "
                              f"without a local model, or you were talking. Say \"initiate {name} protocol\" to run it now.")


def _loop() -> None:
    time.sleep(30)
    try:
        seen = json.loads(SEEN.read_text(encoding="utf-8"))
        seen = {str(k): float(v) for k, v in seen.items()}
    except Exception:
        seen = {}
    w = T.Watcher(seen=seen)
    runner = _Runner(w)
    while True:
        try:
            runner.tick()
            if w.changed:
                w.changed = False
                tmp = SEEN.with_suffix(".tmp")
                tmp.write_text(json.dumps(w.seen), encoding="utf-8")
                tmp.replace(SEEN)
        except Exception as e:
            print(f"[Protocols] {type(e).__name__}: {e}")
        time.sleep(TICK)


threading.Thread(target=_loop, name="protocol-triggers", daemon=True).start()
