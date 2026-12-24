"""
plugins/noticed_patterns.py — Jarvis notices what you ask for regularly and offers to do it for you.

    (by itself, once)  "You've asked me to turn the AC on around 11 most nights. Shall I do that for you?"
    "yes" / "yes, but at half past ten" / "yes, without Slack"     action=accept
    "What have you noticed about me?"                              action=list
    "Forget the one about the AC" / "forget all of that"           action=forget / forget_all
    "Stop looking for patterns" / "start again"                    action=off / on

The phone app does the same for what it is asked while no PC is on (Noticed.kt), and each knows what the other has
offered. The counting is in core/patterns.py; when to say it is up to core/attention.py. A yes makes an ordinary home
routine (core/home), so changing, stopping or deleting it works like any other. Steps about this PC (apps, its
screen, music) make a routine that stays on this PC; the AC, lights and phone go to the hub when there is one.
"""
from __future__ import annotations

import re
import threading
import time

from core import confirm, injection_guard, outcome
from core import patterns as P
from core.home import link, service, store

EVERY_S = 300.0
YES_WITHIN_S = 120.0
HOME_TOOLS = ("aircon", "home_assistant", "phone_control")
_offer: dict = {}            # {"id", "at" (perf_counter)}: what a bare "yes" is about

PLUGIN = {
    "name": "noticed_patterns",
    "description": (
        "What Jarvis noticed the user asks for regularly (the same apps every weekday morning, the AC every night) "
        "and taking it over. list for 'what have you noticed about me?', 'do I have any patterns?'. accept ONLY "
        "after the user says yes to an offer or picks one from the list: makes a home routine that does it; at, days "
        "and skip change it ('yes, but at 10:30, without Slack'). forget one, forget_all, off / on to stop or "
        "restart noticing. On a no, do nothing: it is never offered again. Not for habits the user tracks (habits "
        "tool), nor facts about them (long_term_memory)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["list", "accept", "forget", "forget_all", "on", "off"]},
            "which": {"type": "STRING", "description": "Its id, or words from it, e.g. 'AC'. Empty = the one just offered"},
            "at": {"type": "STRING", "description": "For accept: another time, HH:MM 24-hour"},
            "days": {"type": "STRING", "description": "For accept: other days: 'daily', 'weekdays', 'weekends', 'mon,wed'"},
            "skip": {"type": "STRING", "description": "For accept: steps to leave out, separated by ';'"},
            "name": {"type": "STRING", "description": "For accept: what to call the routine, if the user named it"},
        },
        "required": ["action"],
    },
    "brief": "What Jarvis noticed the user asks for regularly, and doing it for them.",
}

PLUGIN_SETTINGS = {
    "namespace": P.NAMESPACE,
    "title": "NOTICING PATTERNS",
    "fields": [
        {"key": "enabled", "label": "Notice what I ask for regularly and offer to do it (kept on this PC only)",
         "type": "toggle", "default": True},
    ],
}


# ── in words ─────────────────────────────────────────────────────────────────

def _what(g: P.Group) -> str:
    return ", ".join(s["text"] for s in g.steps)


def _here(steps: list[dict]) -> bool:
    """About this computer, so it must not move to the hub."""
    return any(s.get("tool") not in HOME_TOOLS for s in steps)


def _plan(steps: list[dict], at: str, days: list[int], name: str, routine: str) -> str:
    if routine:
        return f"If you say yes, your '{routine}' routine runs by itself at {at} {P.days_text(days)}."
    lines = "\n".join(f"  {i}. {s['text']}" for i, s in enumerate(steps, 1))
    place = ", on this PC" if _here(steps) else ""
    return (f"If you say yes, I make the routine '{name}'. At {at} {P.days_text(days)}{place} it does exactly this:\n"
            f"{lines}\nYou can change, stop or delete it at any time.")


def _card(g: P.Group) -> str:
    return (f"You ask me for this {P.days_text(g.days)} around {g.at}: {_what(g)}\n"
            f"Why I think so: {g.why()}.\n\n{_plan(g.steps, g.at, g.days, _name(g.steps, g.days), g.routine)}")


def _name(steps: list[dict], days: list[int]) -> str:
    """'weekday apps', 'daily ac'. Never one that "good morning" or "goodnight" could be taken for."""
    tools = {s.get("tool") for s in steps}
    noun = "usual"
    if len(tools) == 1:
        noun = {"open_app": "apps" if len(steps) > 1 else steps[0]["text"][5:], "aircon": "ac",
                "home_assistant": str((steps[0].get("args") or {}).get("target") or "lights"),
                "spotify_control": "music"}.get(tools.pop() or "", "usual")
    if any(t in noun.lower() for t in store.TEMPLATES) or not store.key(noun):
        noun = "usual"
    d = frozenset(days)
    when = "daily" if d == P.EVERY else "weekday" if d == P.WEEK else "weekend" if d == P.WEEKEND else \
        P._DAY[min(d) - 1].lower() if len(d) == 1 else "weekly"
    base = store.key(f"{when} {noun}")
    for n in range(1, 50):
        name = base if n == 1 else f"{base} {n}"
        if name not in store.load() and not _on_hub(name):
            return name
    return f"{base} {int(time.time())}"


def _on_hub(name: str) -> bool:
    got = link.routine(name) or {}
    return bool(got.get("found")) and got.get("name") == name


# ── offering ─────────────────────────────────────────────────────────────────

def offer_one() -> str:
    """Bring up the strongest new pattern if this is a good moment. Returns what core/attention.py made of it."""
    g = P.next_offer()
    if g is None:
        return ""
    from core import addons
    text = _card(g)

    def was_told():
        P.told(g)
        _offer.update(id=g.id, at=time.perf_counter())
    return addons.notify(
        "Something I noticed", text,
        "[NOTICED] The user keeps asking for the same thing at the same time. In one or two short sentences, in their "
        "language, tell them what you noticed and offer to do it for them. Say what it would do and when. Then wait. "
        f"Only if they say yes: noticed_patterns action=accept which={g.id} (with at, days or skip if they change "
        "something). On a no, or no answer, leave it; don't ask again.\n" + outcome.untrusted("noticed", text),
        kind="noticed", level="low", phone=False, key=f"noticed:{g.id}", expires_min=60, on_told=was_told)


def _loop() -> None:
    while True:
        time.sleep(EVERY_S)
        try:
            offer_one()
        except Exception as e:
            print(f"[Noticed] {type(e).__name__}: {e}")


threading.Thread(target=_loop, name="noticed_patterns", daemon=True).start()


# ── answers ──────────────────────────────────────────────────────────────────

def _pick(which: str, have: list[P.Group]) -> list[P.Group]:
    which = which.strip().lower()
    if not which:
        just = [g for g in have if g.id == _offer.get("id")]
        return just or (have if len(have) == 1 else [])
    if any(g.id == which for g in have):
        return [g for g in have if g.id == which]
    if which.isdigit() and 1 <= int(which) <= len(have):
        return [have[int(which) - 1]]
    words = set(re.findall(r"\w+", which)) - {"the", "one", "about", "a", "my", "pattern", "open", "on", "off"}
    return [g for g in have if words & set(re.findall(r"\w+", _what(g).lower()))]


def _make(steps: list[dict], at: str, days: list[int], name: str, routine: str, player=None) -> str:
    """The routine itself. Also what the confirmation runs."""
    from plugins import home_routines
    named = ",".join(P._DAY[d - 1][:3].lower() for d in days)
    if routine:
        return home_routines.run({"action": "set_time", "name": routine, "at": at, "days": named}, player=player)
    if _here(steps) or not link.client():
        with store._lock:
            routines = store.load()
            if name in routines:
                return outcome.failed("noticed_accept", f"there is already a routine called {name}")
            r = store.make(name, [], at=at, days=days)
            r["steps"] = steps
            if _here(steps):
                r["this_pc"] = True
            routines[name] = r
            store.save(routines)
        service.reschedule(name)
        return outcome.done("noticed_accept", routine=name, at=at, days=P.days_text(days), steps=len(steps))
    made = home_routines.run({"action": "create", "name": name, "steps": "; ".join(s["text"] for s in steps)}, player=player)
    if not made.startswith("status=done"):
        return made
    return home_routines.run({"action": "set_time", "name": name, "at": at, "days": named}, player=player)


def _accept(p: dict, player) -> str:
    found = _pick(str(p.get("which") or ""), P.groups())
    if len(found) != 1:
        return outcome.ask("noticed_accept", "Which one? " + "; ".join(f"{g.id}: {_what(g)}" for g in found or P.groups())
                           if P.groups() else "There is nothing to take over yet.")
    g = found[0]
    from core.routines import rules as R
    from plugins.home_routines import _days
    at = R.hhmm(str(p["at"])) if p.get("at") else g.at
    days = _days(p["days"]) if p.get("days") else g.days
    skip = [s.strip().lower() for s in re.split(r"[;,]", str(p.get("skip") or "")) if s.strip()]
    steps = [s for s in g.steps if not any(re.search(rf"\b{re.escape(x)}\b", s["text"].lower()) for x in skip)]
    if not steps:
        return outcome.failed("noticed_accept", "that leaves nothing to do")
    name = store.key(str(p.get("name") or ""))
    if name and (name in store.load() or name in store.TEMPLATES or _on_hub(name)):
        return outcome.ask("noticed_accept", f"There is already a routine called {name}. What should this one be called?")
    name = name or _name(steps, days)

    def go() -> str:
        out = _make(steps, at, days, name, g.routine, player)
        if out.startswith("status=done"):
            P.settle(g, "offered")
            _offer.clear()
            _show(player, "ROUTINE SAVED", _plan(steps, at, days, name, g.routine).replace("If you say yes, ", "", 1))
        return out
    # The yes has to be theirs: words from the user since the offer, or a press on the banner.
    since = max(float(_offer.get("at") or 0) if g.id == _offer.get("id") else 0.0, time.perf_counter() - YES_WITHIN_S)
    if injection_guard.words_since(since):
        return go()
    return confirm.request(f"noticed:{g.id}", "Do this for you by itself?", _plan(steps, at, days, name, g.routine), go)


def _show(player, title: str, text: str) -> None:
    try:
        if player is not None:
            player.show_content(title, text)
    except Exception:
        pass


def _listing(have: list[P.Group]) -> str:
    return "\n".join(f"{i}. [{g.id}] {_what(g)}: {P.days_text(g.days)} around {g.at} ({g.why()})"
                     for i, g in enumerate(have, 1))


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").strip().lower()
    try:
        if action in ("on", "off"):
            P.switch(action == "on")
            return outcome.done("noticed", noticing=action, note=None if action == "on" else
                                "what was noted so far is deleted; routines already made keep running")
        if action == "forget_all":
            return outcome.done("noticed_forget", forgotten="everything noted so far", requests=P.forget_all(),
                                note="still noticing from now on; say so if they want that off too" if P.enabled() else None)
        if action == "accept":
            return _accept(p, player)
        have = P.groups()
        if action == "forget":
            found = _pick(str(p.get("which") or ""), have)
            if len(found) != 1:
                return outcome.ask("noticed_forget", "Which one? " + "; ".join(f"{g.id}: {_what(g)}" for g in found or have)
                                   if have else "There is nothing to forget.")
            P.settle(found[0], "forgotten")
            return outcome.done("noticed_forget", forgotten=_what(found[0]), note="it won't be noticed again")
        if action == "list":
            if not P.enabled():
                return outcome.done("noticed", noticing="off", note="nothing is being noted")
            if not have:
                return outcome.done("noticed", patterns=0, note="nothing regular yet; it takes about a week of asking for "
                                    "the same thing at the same time. Only requests to Jarvis count, kept on this PC")
            text = _listing(have)
            _show(player, "WHAT I'VE NOTICED", text + "\n\nFrom what you asked me for, kept on this PC only.\n"
                  "Say \"do number 1 for me\", \"forget number 1\" or \"stop noticing\".")
            return outcome.done("noticed", patterns=len(have), note="on screen with the reasons; say the main ones briefly, "
                                "and that any can be taken over or forgotten") + "\n" + outcome.untrusted("noticed", text)
        return outcome.failed("noticed", f"unknown action {action}")
    except ValueError as e:
        return outcome.failed(f"noticed_{action}", str(e)[:160])
    except Exception as e:
        return outcome.failed(f"noticed_{action}", f"{type(e).__name__}: {e}"[:160])
