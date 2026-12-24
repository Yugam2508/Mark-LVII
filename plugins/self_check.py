"""
plugins/self_check.py — "Jarvis, check yourself": what works here and on the phone, and what doesn't.

    "Check yourself" / "run a self-check" / "is everything working?"    action=start
    "Yes" / "no" / "skip" to its questions                              action=answer  answer=…
    "Carry on with the check" / "what did the check find?"              action=status
    "Give me the report"                                                action=report
    "Stop the check"                                                    action=stop
    "Why can't you take a screenshot?"                                  action=quick

start tries everything that needs nobody (about half a minute, on a worker thread), then asks one short
question at a time for the rest. The list and a report without personal data stay on screen at the end. The work
is in core/check_yourself.py; the probes below try a screenshot, the notes folder and so on for real.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from core import addons, check_yourself as cy, outcome

PLUGIN = {
    "name": "self_check",
    "description": (
        "Checks Jarvis itself on this PC and the linked phone: microphone, speakers, Gemini key, sync, phone link, "
        "permissions, widgets, AC remote, accounts, notes, screenshots. start = 'check yourself', 'run a self-check', "
        "'is everything working': it tries everything, then asks short questions one at a time. answer = the user's "
        "answer to the question the check just asked (yes, no or skip, in `answer`); only what the user said, never "
        "your own guess. status = carry on, repeat the question, or say what was found. report = the text without "
        "personal data that the user can paste to somebody. stop = end the questions. quick = only the screenshot, notes, "
        "Notion, dictation, phone and key, when a tool just failed in a way you can't explain."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start (default) | answer | status | report | stop | quick"},
            "answer": {"type": "STRING", "description": "For answer: yes | no | skip"},
        },
        "required": [],
    },
    "tier": "core",
    "brief": "Check yourself: try everything on this PC and phone, then say what's broken.",
}


def _screenshot() -> str:
    from actions import screen_processor as sp
    png, _ = sp._capture_screen()
    if len(png) < 2000:
        raise RuntimeError("the capture came back empty (a locked screen, or another program blocking it)")
    return f"works ({len(png) // 1024} KB)"


def _notes() -> str:
    from plugins import notes
    path = notes._local_path()
    probe = path.parent / f".jarvis-selfcheck-{int(time.time())}.tmp"
    probe.write_text("ok", encoding="utf-8")
    ok = probe.read_text(encoding="utf-8") == "ok"
    probe.unlink(missing_ok=True)
    if not ok:
        raise RuntimeError("wrote a file but could not read it back")
    return f"folder writable: {path.parent}"


def _dictation() -> str:
    from core import dictation
    d = dictation.folder()
    probe = Path(d) / ".selfcheck"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink(missing_ok=True)
    return f"can write to {d}"


def _notion() -> str:
    from plugins import notion
    if not notion._token():
        raise RuntimeError("no Notion secret set (⚙ → PLUGIN SETTINGS → NOTION)")
    me = notion.api("GET", "/users/me")
    home = notion.home_page()
    if home is None:
        return f"connected as {me.get('name') or 'the integration'}, but NO home page is set, so notes can't go to Notion"
    notion.api("GET", f"/blocks/{home}/children?page_size=1")
    return f"connected as {me.get('name') or 'the integration'}; the home page is readable"


def _phone() -> str:
    from core import addons
    d = getattr(addons.assistant(), "_dashboard", None)
    if d is None:
        raise RuntimeError("the phone link isn't running")
    phones = [p.get("name", "phone") for p in getattr(d, "_phones", {}).values()]
    return ("phone linked: " + ", ".join(phones)) if phones else "link is up, but no phone is connected"


def _keys() -> str:
    from memory.config_manager import load_api_keys
    cfg = load_api_keys()
    return "Gemini key present" if cfg.get("gemini_api_key") else "NO Gemini key"


PROBES = {"Screenshot": _screenshot, "Notes folder": _notes, "Dictation": _dictation, "Notion": _notion,
          "Phone link": _phone, "API keys": _keys}


def _quick(player) -> str:
    lines, bad = [], 0
    for name, fn in PROBES.items():
        try:
            lines.append(f"OK    {name}: {fn()}")
        except Exception as e:
            bad += 1
            lines.append(f"FAIL  {name}: {str(e)[:200]}")
    text = "\n".join(lines)
    if player:
        try:
            player.show_content("SELF-CHECK", text)
        except Exception:
            pass
    return outcome.done("self_check", failures=bad) + "\n" + outcome.untrusted("self-check", text)


# ── the full check ────────────────────────────────────────────────────────────

_lock = threading.Lock()
_running = threading.Event()
_session: cy.Session | None = None
_ASK = ("Ask the user the question in one short sentence, then wait. Pass their answer on with action=answer. "
        "Words they say only as a test need no reply.")


def _current() -> cy.Session | None:
    global _session
    with _lock:
        if _session is None:
            _session = cy.load()
        return _session


def _then(player=None) -> list:
    """The way back, when this check is one step of the guided setup (plugins/first_day.py)."""
    from plugins import first_day
    if not first_day.waiting_for_check():
        return []
    return [{"label": "ON WITH THE SETUP", "primary": True, "run": lambda _v: first_day.go_on(player) or "Next", "close": False}]


def _panel(s: cy.Session, player=None) -> None:
    """The question with its buttons, or at the end the list and the report with COPY."""
    q = s.question()
    if q is None:
        addons.edit("Self-check", [{"key": "list", "label": "What I found", "value": s.plain(), "multiline": True},
                                   {"key": "report", "label": "Report to paste (no names, keys or addresses)",
                                    "value": s.report(), "multiline": True}],
                    _then(player), note="COPY copies the report.", copy="report", player=player)
        return

    def press(answer: str):
        def go(_values):
            _take(s, q.key, answer)
            threading.Timer(0.4, _next, (s,)).start()     # this panel closes first; the next one replaces it
            return "Noted"
        return go
    text = q.text.format(ac=str(s.ctx.get("ac") or "").replace("_", " "))
    left = len(s.todo) - 1
    addons.edit("Self-check question", [], [
        {"label": "YES", "primary": True, "run": press("yes"), "close": False, "busy": "One moment…"},
        {"label": "NO", "run": press("no"), "close": False}, {"label": "SKIP", "run": press("skip"), "close": False}],
        note=text + (f"\n\n{left} more after this." if left else "\n\nThis is the last one."), player=player)


def _take(s: cy.Session, key: str, answer: str) -> bool:
    """One answer to one question, however it came: a second one to the same question is dropped."""
    q = s.question()
    return q is not None and q.key == key and s.answer(answer)


def _next(s: cy.Session, player=None) -> str:
    """Ask what comes next, or show the result. Returns the question, '' at the end."""
    text = s.ask()
    _panel(s, player)
    return text


def _state(s: cy.Session, text: str) -> str:
    if text:
        return outcome.done("self_check", found=s.headline(), question=text, instruction=_ASK)
    worst = "; ".join(f"{r.where} {r.name}: {r.share or r.status}" for r in s.results if r.status == cy.BROKEN)[:600]
    from plugins import first_day
    then = " Then offer to go on with the guided setup: first_day action=status." if first_day.waiting_for_check() else ""
    return outcome.done("self_check", finished=True, found=s.headline(), instruction=(
        "Say the 'found' line and name at most three things that don't work. The full list is on screen, with a "
        "report that has no personal data and a COPY button." + then)) + \
        ("\n" + outcome.untrusted("self-check", worst) if worst else "")


def _work(player) -> None:
    global _session
    try:
        s = cy.run_all(lambda m: addons.log("SYS: Self-check. " + m))
        with _lock:
            _session = s
        text = s.ask()
        plain = f"{s.headline()} " + (text if text else "The list is on your screen.")
        addons.notify("SELF-CHECK", plain, "[SYSTEM] The self-check the user asked for is through its automatic part. "
                      + _state(s, text), asked=True, phone=False, key=f"self-check:{int(s.at)}",
                      show=lambda: _panel(s, player))
        _panel(s, player)
    except Exception as e:
        addons.notify("SELF-CHECK", f"The self-check stopped: {type(e).__name__}", "[SYSTEM] The self-check stopped with "
                      f"an error ({type(e).__name__}). Tell the user in one short sentence.", asked=True, phone=False)
        print(f"[self_check] {e!r}")
    finally:
        _running.clear()


def _answer(s: cy.Session, said: str) -> str:
    q = s.question()
    if q is None:
        return _state(s, "")
    said = cy.verdict(said)
    if not said:
        return outcome.done("self_check", note="that was not a clear yes, no or skip", question=q.text.format(
            ac=s.ctx.get("ac", "")), instruction=_ASK)
    if said == "yes" and q.acts and not cy.own_yes(s.asked_at):
        # The model says they said yes, and their own words don't show it: they confirm it themselves.
        from core import confirm

        def go() -> str:
            if not _take(s, q.key, "yes"):
                return outcome.done("self_check", note="already answered")
            return _state(s, _next(s))
        return confirm.request(f"self_check:{q.key}", "Self-check: go ahead?", f"This {q.acts}.", go)
    _take(s, q.key, said)
    return _state(s, _next(s))


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or ("answer" if p.get("answer") else "start")).strip().lower()
    try:
        if action == "quick":
            return _quick(player)
        if _running.is_set():
            return outcome.done("self_check", note="still trying things; the first question or the result comes by itself "
                                                   "in under a minute. Say nothing more about it.")
        if action == "start":
            _running.set()
            threading.Thread(target=_work, args=(player,), daemon=True, name="check-yourself").start()
            return outcome.started("self_check", takes="about half a minute", note=(
                "a short sound will play and I listen to the room for a few seconds. Say that in one sentence; the "
                "result or the first question comes by itself."))
        s = _current()
        if s is None:
            return outcome.failed("self_check", "there is no check from today; action=start runs one")
        if action == "answer":
            return _answer(s, str(p.get("answer") or ""))
        if action == "stop":
            s.stop()
        if action == "report":
            text = s.report()
            _panel_report(s, player)
            return outcome.done("self_check", report="on screen, with a COPY button", lines=text.count("\n") + 1)
        return _state(s, _next(s, player))
    except Exception as e:
        return outcome.failed("self_check", f"{type(e).__name__}: {str(e)[:160]}")


def _panel_report(s: cy.Session, player=None) -> None:
    addons.edit("Self-check report", [{"key": "report", "label": "No names, keys or addresses in it", "value": s.report(),
                                       "multiline": True}], [], copy="report", player=player)
