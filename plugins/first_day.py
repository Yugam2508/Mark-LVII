"""
plugins/first_day.py — "Walk me through the setup": every step on the real PC and phone, one at a time, and one
report of what failed.

    "Walk me through the setup" / "carry on with the setup"    action=start
    "It worked" / "no, it kept talking" / "skip"               action=answer  answer=…  note=…
    "What's the next step?"                                    action=status
    "Give me the setup report"                                 action=report
    "Try the failed ones again"                                action=retry
    "Let's try more" / "test the lecture notes with me"        action=more  topic=…
    "Start the setup over"                                     action=restart

The steps and what is kept are in core/first_day.py. Each one is a panel with buttons, and can be answered by voice.
What Jarvis can see for itself (a linked phone, a key) moves on without a press.
"""
from __future__ import annotations

import threading
import time

from core import addons, check_yourself as cy, first_day as fd, outcome

PLUGIN = {
    "name": "first_day",
    "description": (
        "Walks the user through setting Jarvis up and testing it on this PC and their phone, one step at a time, and "
        "collects what fails in one report. start = 'walk me through the setup', 'carry on with the setup' (it goes on "
        "where they stopped). answer = how the step that was just asked about went: yes, no or skip in `answer`, only as "
        "the user said it, and for a no what happened, in their words, in `note`. status = repeat the step. more = more "
        "things to try, with `topic` for one area ('test the lecture notes with me'). retry = the failed ones again. "
        "report = the text to paste to somebody. restart = from the beginning, only when asked for. For a quick automatic "
        "check without steps use self_check."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start (default) | answer | status | more | retry | report | restart"},
            "answer": {"type": "STRING", "description": "For answer: yes | no | skip"},
            "note": {"type": "STRING", "description": "For a no: what happened, in the user's own words"},
            "topic": {"type": "STRING", "description": "For more: one area, e.g. 'big screen'"},
        },
        "required": [],
    },
    "brief": "Setup and testing on the real PC and phone, step by step, with a report of what fails.",
}

_WAIT_S = 20 * 60                # how long a step is watched for ending by itself
_ASK = ("Tell the user the step in one or two short sentences, then wait while they do it. When they say how it went, pass "
        "it on with first_day action=answer. If they are only doing what the step says, answer that normally.")
_watching = ""
_unseen = ""                     # the step the user called done while Jarvis can't see it
_lock = threading.Lock()


# ── one step on screen ────────────────────────────────────────────────────────

def _panel(s: fd.Step, first: str = "", player=None) -> None:
    back = fd.reopened(s)
    first = " ".join(x for x in (first, fd.phone_away(s)) if x)
    text = "\n\n".join(x for x in (first, s.after if back else s.do, s.ask if back or not s.after else "") if x)
    title = f"Step {fd.place(s)} · {s.title}"

    def press(status: str):
        def go(values):
            return _settled(s, status, str(values.get("note") or ""))
        return go

    def opens(_values):
        p = player or addons.player()
        if hasattr(p, "open_setup"):
            p.open_setup(s.open[1])
        return "Opened. I go on by myself when it's done."
    skip = {"label": "SKIP", "run": press(fd.SKIPPED), "close": False}
    if s.part == fd.CHECK:
        addons.edit(title, [], [{"label": "START", "primary": True, "run": lambda _v: _check(player), "close": False}, skip],
                    note=text, player=player)
        return
    if s.after and not back:
        addons.edit(title, [], [skip], note=text, player=player)
        return
    buttons = [{"label": s.open[0], "primary": True, "run": opens, "close": False}] if s.open[0] else []
    if s.part == fd.SETUP:
        buttons += [{"label": "DONE", "primary": not buttons, "run": press(fd.WORKED), "close": False}]
    else:
        buttons += [{"label": "IT WORKED", "primary": True, "run": press(fd.WORKED), "close": False}]
    buttons += [{"label": "IT DIDN'T", "run": press(fd.FAILED), "close": False}, skip]
    addons.edit(title, [{"key": "note", "label": "If it didn't: what happened? (goes in the report)", "value": ""}],
                buttons, note=text, player=player)


def _end(player=None) -> None:
    def again(_values):
        fd.retry_failed()
        threading.Timer(0.4, _show, (), {"player": player}).start()
        return "Once more, then"

    def more(_values):
        fd.add_more()
        threading.Timer(0.4, _show, (), {"player": player}).start()
        return "Close it whenever you like, I remember where we were"
    failed = bool(fd._rows(fd.FAILED))
    buttons = ([{"label": "TRY FAILED ONES AGAIN", "run": again, "close": False}] if failed else []) + \
        [{"label": "TRY MORE", "run": more, "close": False}]
    addons.edit("Setup report", [{"key": "report", "label": "To paste to Claude (no names, keys or addresses; look it over)",
                                  "value": fd.report(), "multiline": True}], buttons,
                note=f"{fd.headline()} COPY takes the report.", copy="report", player=player)


def _show(first: str = "", player=None) -> fd.Step | None:
    """What comes now: the next step, or the report."""
    s = fd.current()
    if s is None:
        _end(player)
        return None
    _panel(s, first, player)
    if s.where == fd.PHONE and s.part != fd.SETUP:
        threading.Thread(target=_on_phone, args=(s,), daemon=True, name="first-day-phone").start()
    if s.have and s.part == fd.SETUP:
        _watch(s, player)
    return s


def _on_phone(s: fd.Step) -> None:
    """The step as a note on the phone too: this PC may be closed, or in another room."""
    try:
        from plugins.phone_control import phone, phone_info
        if not fd.reopened(s) and "pick_up" in ((phone_info() or {}).get("abilities") or ()):
            phone("pick_up", {"op": "say", "text": s.do[:300]}, 10)
    except Exception as e:
        print(f"[first day] no note on the phone: {type(e).__name__}")


def _watch(s: fd.Step, player=None) -> None:
    """Go on by itself once the step is done."""
    global _watching
    with _lock:
        if _watching == s.key:
            return
        _watching = s.key

    def work():
        global _watching
        until = time.monotonic() + _WAIT_S
        try:
            while time.monotonic() < until and _watching == s.key and fd._load().get("shown") == s.key:
                if fd._true(s.have):
                    with _lock:
                        _watching = ""
                    if fd.settle(s.key, fd.WORKED):
                        n = _show(f"{s.title}: done.", player)
                        addons.notify("SETUP", f"{s.title} is done.", "[SYSTEM] The setup step the user was doing is done: "
                                      f"{s.title}. " + _state(n), asked=True, phone=False, key=f"first-day:{s.key}",
                                      show=lambda: None)
                    return
                time.sleep(2)
        finally:
            with _lock:
                if _watching == s.key:
                    _watching = ""
    threading.Thread(target=work, daemon=True, name="first-day-watch").start()


# ── answers ───────────────────────────────────────────────────────────────────

def _settled(s: fd.Step, status: str, note: str = "") -> str:
    """A pressed button. The next panel replaces this one."""
    first = _take(s, status, note)
    if first is None:
        return "That one is answered already"
    threading.Timer(0.4, _show, (first,)).start()
    return "Noted"


def _take(s: fd.Step, status: str, note: str = "") -> str | None:
    """Note one answer. Returns what to say before the next step, None when this step was over already."""
    global _unseen
    if status == fd.WORKED and s.part == fd.SETUP and s.have and not fd._true(s.have):
        if _unseen != s.key:
            _unseen = s.key
            return "I can't see that yet. " + (s.tip or "Give it a moment.") + " If you're sure, press DONE once more."
        status, note = fd.FAILED, note or "called done, but Jarvis can't see it"
    if not fd.settle(s.key, status, note):
        return None
    tip = fd.tip_for_last() if status == fd.FAILED else ""
    return "Noted for the report." + (f" Worth trying: {tip}" if tip else "") if status == fd.FAILED else ""


def _check(player=None) -> str:
    from plugins import self_check
    return "You'll hear a short sound…" if not outcome.is_problem(self_check.run({"action": "start"}, player)) else "That didn't start"


def go_on(player=None) -> None:
    """CONTINUE on the self-check's list (plugins/self_check.py)."""
    _show(player=player)


def waiting_for_check() -> bool:
    d = fd._load()
    return d.get("shown") == "check" and "check" not in d.get("done", {})


def _state(s: fd.Step | None, first: str = "") -> str:
    if s is None:
        return outcome.done("first_day", finished=True, result=fd.headline(), instruction=(
            "Say the result in one sentence. The report is on screen with a COPY button, to paste to Claude."))
    back = fd.reopened(s)
    facts = {"step": fd.place(s), "title": s.title, "todo": s.after if back else s.do}
    first = " ".join(x for x in (first, fd.phone_away(s)) if x)
    if first:
        facts["first_say"] = first
    if s.after and not back:
        return outcome.done("first_day", **facts, instruction="Tell the user the step in one or two short sentences. The "
                            "question comes once Jarvis is open again.")
    return outcome.done("first_day", **facts, question=s.ask, instruction=_ASK)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or ("answer" if p.get("answer") else "start")).strip().lower()
    first = ""
    try:
        if action in ("start", "restart"):
            fd.start(over=action == "restart")
        elif not fd.started() and action != "more":
            return outcome.failed("first_day", "nothing was started yet; action=start begins")
        if action == "more":
            topic = str(p.get("topic") or "")
            if not fd.add_more(topic):
                return outcome.failed("first_day", "nothing left to try about that", topic=topic)
        elif action == "retry":
            if not fd.retry_failed():
                return outcome.done("first_day", note="nothing failed, so there is nothing to try again")
        elif action == "report":
            _end(player)
            return outcome.done("first_day", report="on screen, with a COPY button", result=fd.headline())
        elif action == "answer":
            s = fd.current()
            if s is None:
                return _state(_show(player=player))
            said = cy.verdict(str(p.get("answer") or ""))
            if not said:
                return outcome.done("first_day", note="that was not a clear yes, no or skip", question=s.ask, instruction=_ASK)
            if s.part == fd.CHECK and said == "yes" and not fd._true(s.have):
                return _start_check(player)
            if s.after and said != "skip" and not fd.reopened(s):
                return _state(s, "Jarvis has to be closed and opened again first")
            first = _take(s, {"yes": fd.WORKED, "no": fd.SKIPPED if s.part == fd.CHECK else fd.FAILED, "skip": fd.SKIPPED}[said],
                          str(p.get("note") or "")) or ""
        return _state(_show(first, player), first)
    except Exception as e:
        return outcome.failed("first_day", f"{type(e).__name__}: {str(e)[:160]}")


def _start_check(player=None) -> str:
    from plugins import self_check
    return self_check.run({"action": "start"}, player)


def at_start() -> None:
    """Shortly after Jarvis opens: go on with a step that needed the restart, or one card about it."""
    try:
        d = fd._load()
        s = fd._step(d["shown"]) if d.get("shown") else None
        if s and fd.active() and fd.reopened(s):
            _show(player=None)
            return
        from core import doctor
        line = fd.reminder() if fd.started() else "" if doctor.memory_is_fresh() else fd.offer()   # a new PC has GET STARTED
        if line:
            addons.notice("Setup, step by step", line)
    except Exception as e:
        print(f"[first day] {e!r}")
