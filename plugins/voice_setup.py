"""
plugins/voice_setup.py — "Jarvis, test my voice setup" and "Jarvis, set up my voice".

    action=check    run the checklist (devices, packages, room noise, echo test,
                    wake word, voiceprint, settings); spoken summary + panel
    action=wizard   guided setup, one step per turn: sub=start | go | skip |
                    status | answer (answer is for the interruption step)

The work lives in core/voice_check.py (pure analysis, injectable audio, tested
with fakes). This file only wires it to the tool interface and threads.

NON-BLOCKING (AGENTS.md)
    Checks and wizard steps record audio for seconds, so run() starts a worker
    thread and returns at once; the result goes to the panel through
    player.show_content, and the wizard keeps the finished message so the next
    turn ("what happened?" / "go") can pick it up. Nothing here touches Qt.

Delete this file and nothing else changes.
"""
from __future__ import annotations

import threading

from core import outcome, voice_check as vc

_lock = threading.Lock()
_busy = {"what": ""}              # what the worker is doing right now ("" = idle)
_wizard: vc.Wizard | None = None
_last = {"text": ""}              # newest finished message, returned by "status"


def _name() -> str:
    try:
        from core import manners
        return manners.current_name()
    except Exception:
        return ""


def _show(player, title: str, text: str) -> None:
    _last["text"] = text
    try:
        if player is not None:
            player.show_content(title, text)
    except Exception:
        pass


def _log(player, text: str) -> None:
    try:
        if player is not None:
            player.write_log(text)
    except Exception:
        pass


# ── the one-off checklist ────────────────────────────────────────────────────
def _do_check(player) -> None:
    try:
        checks = vc.run_all(on_progress=lambda m: _log(player, "Voice check: " + m))
        _show(player, "VOICE CHECK", vc.render(checks))
        _log(player, "Voice check: " + vc.summary(checks, _name()))
    except Exception as e:
        _log(player, f"Voice check failed: {e}")
    finally:
        _busy["what"] = ""


# ── wizard step runners (each blocking, run on the worker) ───────────────────
def _step_mic():
    c = vc.check_noise(seconds=4.0)          # a spoken sentence also shows as level; noise_floor flags a dead mic
    return c.status in (vc.OK, vc.SKIP), c.detail


def _step_echo():
    from core import audio_devices as ad
    try:
        from memory import config_manager as cm
        kind = ad.classify_output(cm.get_output_device())
    except Exception:
        kind = "speakers"
    floor = vc.check_noise(seconds=2.0)
    c = vc.check_echo(floor.data.get("rms") or 0.003, kind=kind)
    return c.status in (vc.OK, vc.SKIP), c.detail


def _step_wake():
    c = vc.check_wake()
    return c.status in (vc.OK, vc.SKIP), c.detail + (f" ({c.fix})" if c.fix else "")


def _step_voice():
    from core import speaker_id as sid
    if not sid.available():
        return False, "sherpa-onnx isn't installed (pip install sherpa-onnx)"
    return sid.enrol()


def _step_interrupt():
    # The listening is main.py's; we can only set the scene and ask afterwards.
    return True, "ready: I'll read something long, say 'stop' during it"


def _new_wizard() -> vc.Wizard:
    return vc.Wizard({"mic": _step_mic, "echo": _step_echo, "wake": _step_wake,
                      "voice": _step_voice, "interrupt": _step_interrupt})


def _do_step(player) -> None:
    w = _wizard
    try:
        step = w.step
        _log(player, f"Voice setup: running {step}…")
        ok, msg = w.go()
        _log(player, f"Voice setup, {step}: {msg}")
        if w.done:
            _show(player, "VOICE SETUP", w.summary())
    except Exception as e:
        _log(player, f"Voice setup failed: {e}")
    finally:
        _busy["what"] = ""


def _wizard_run(p: dict, player) -> str:
    global _wizard
    sub = str(p.get("sub") or "start").lower()
    if sub == "start" or _wizard is None:
        _wizard = _new_wizard()
        return outcome.done("voice_setup", step=_wizard.step,
                            say=_wizard.prompt(),
                            instruction="Say the 'say' text in one or two short sentences, then wait for the user. "
                                        "Never interrupt them.")
    w = _wizard
    if _busy["what"]:
        return outcome.done("voice_setup", note="still working on the last step; wait quietly, "
                                                "the result will be logged on screen")
    if sub == "status":
        return outcome.done("voice_setup", step=w.step, last=_last["text"] or "nothing yet",
                            say=w.prompt())
    if sub == "skip":
        return outcome.done("voice_setup", step=w.skip(), say=w.prompt() if not w.done else
                            "That's everything. Say 'show results'.")
    if sub == "answer":
        # The interruption step: the user reports whether "stop" worked.
        worked = bool(p.get("worked"))
        if w.step == "interrupt":
            w.results["interrupt"] = (worked, "stopped when told" if worked else
                                      "did NOT stop — see docs/VOICE.md 'Jarvis interrupts me / doesn't stop'")
            w.i += 1
        _show(player, "VOICE SETUP", w.summary())
        return outcome.done("voice_setup", summary=w.summary(),
                            note="Tell the user the result in two sentences and that details are on screen"
                                 + ("" if worked else "; suggest setting VOICE INTERRUPT sensitivity to careful"))
    if sub == "go":
        if w.done:
            _show(player, "VOICE SETUP", w.summary())
            return outcome.done("voice_setup", note="setup finished; summary is on screen")
        if w.step == "interrupt":
            w.i_pending = True
            return outcome.done("voice_setup", step="interrupt",
                                instruction="Now speak one long sentence of at least 30 words about anything. "
                                            "If the user says stop or wait, stop at once and listen. "
                                            "Afterwards ask: did I stop when you said stop? then call this "
                                            "tool with sub=answer and worked=true or false.")
        _busy["what"] = w.step
        threading.Thread(target=_do_step, args=(player,), daemon=True).start()
        return outcome.started("voice_setup", step=w.step,
                               instruction="Say 'Okay, listening' in two words and then stay silent until "
                                           "the result is logged; then give the result in one sentence and "
                                           "offer the next step.")
    return outcome.ask("voice_setup", "Go, skip or status?")


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters or {}
        action = str(p.get("action") or "check").lower()
        if action == "wizard":
            return _wizard_run(p, player)
        with _lock:
            if _busy["what"]:
                return outcome.done("voice_setup", note=f"already busy with {_busy['what']}")
            _busy["what"] = "check"
        threading.Thread(target=_do_check, args=(player,), daemon=True).start()
        return outcome.started("voice_setup",
                               instruction="Say 'Checking your setup, stay quiet for about fifteen seconds' "
                                           "and then say nothing. The summary appears on screen and in the log.")
    except Exception as e:
        _busy["what"] = ""
        return outcome.failed("voice_setup", f"something went wrong: {e}")


PLUGIN = {
    "name": "voice_setup",
    "description": (
        "Tests and sets up the user's voice hardware and voice features. action=check for "
        "'test my voice setup', 'run a voice check', 'why can't you hear me'. action=wizard for "
        "'set up my voice': sub=start, then sub=go to run the current step or sub=skip, sub=status "
        "for the latest result, and sub=answer with worked=true/false after the interruption step."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["check", "wizard"]},
            "sub": {"type": "STRING", "enum": ["start", "go", "skip", "status", "answer"]},
            "worked": {"type": "BOOLEAN", "description": "interruption step: did JARVIS stop when told"},
        },
    },
    "tier": "extra",
    "brief": "Voice self-test and guided setup.",
}


def _button(values=None):
    """⚙ button: run the checklist and return the summary (worker thread)."""
    checks = vc.run_all()
    return all(c.status != vc.FAIL for c in checks), vc.summary(checks, _name())


PLUGIN_SETTINGS = {
    "namespace": "voice_setup",
    "title": "VOICE SETUP",
    "fields": [],
    "action": {"label": "TEST MY VOICE SETUP (stay quiet ~15 s)", "run": _button},
}
