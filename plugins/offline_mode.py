"""
plugins/offline_mode.py — how ready is Jarvis for an internet outage?

    "What works if the internet goes down?" / "are you offline?"   action=status
    "Get ready to work offline"                                    action=prepare
    "Practise being offline" / "go offline"                        action=rehearse
    "Go back online" / "stop the offline test"                     action=resume

Jarvis switches by itself when the connection drops and comes back (core/offline.py,
main.py). This tool is for looking at that before it is needed: `prepare` downloads
the speech recognition model so talking keeps working, and `rehearse` runs the real
offline engine while the internet is still there.
"""
from __future__ import annotations

import threading
import time
from importlib.util import find_spec

from core import outcome

WHISPER_MODEL = "small"
_busy = threading.Event()

PLUGIN = {
    "name": "offline_mode",
    "description": (
        "What Jarvis can still do without internet. status: is it offline now, and what would think, hear and "
        "speak in an outage, with what is missing; prepare: download the speech recognition model so voice works "
        "offline (background, about 500 MB); rehearse: practise an outage now, using only this computer; resume: "
        "end the rehearsal. The switch in a real outage is automatic. To diagnose the connection use net_watch."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"action": {"type": "STRING", "enum": ["status", "prepare", "rehearse", "resume"]}},
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Offline readiness: status, prepare, rehearse an outage, resume.",
}

PLUGIN_SETTINGS = {
    "namespace": "offline",
    "title": "OFFLINE",
    "fields": [
        {"key": "enabled", "label": "Keep working on this computer when the internet is down",
         "type": "toggle", "default": True},
    ],
}


def missing(plan) -> list[str]:
    """What would make an outage less limiting, as things the user can do."""
    out = []
    if not plan.has_model:
        out.append("to hold a real conversation offline: install Ollama and pull a model (LOCAL_MODELS.md)")
    if plan.stt is None:
        out.append("to be heard offline: "
                   + ("say 'get ready to work offline' to download speech recognition"
                      if find_spec("faster_whisper") else "run 'pip install faster-whisper', then prepare"))
    if plan.tts is None:
        out.append("to speak offline: no voice was found on this computer")
    return out


def _show(player, title: str, text: str) -> None:
    if player is not None:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _reconnect(reason: str) -> bool:
    from core import addons
    jarvis = addons.assistant()
    if jarvis is None:
        return False
    jarvis.request_reconnect(reason=reason)
    return True


def _status(player) -> str:
    from core import offline
    down = offline.check()
    plan = offline.make_plan()
    todo = missing(plan)
    text = [f"Internet: {'rehearsing an outage' if offline.forced() else 'down' if down else 'up'}",
            f"Automatic switch: {'on' if offline.enabled() else 'off (settings, OFFLINE)'}", "",
            "In an outage", *("  " + p for p in plan.describe().split("; "))]
    if todo:
        text += ["", "Still missing", *("  " + t for t in todo)]
    _show(player, "OFFLINE", "\n".join(text))
    return outcome.done("offline_status", offline_now=down, rehearsing=offline.forced(),
                        switch_enabled=offline.enabled(), thinking=plan.llm_label,
                        hearing=plan.stt_label or "typing only", speaking=plan.tts_label or "text only",
                        missing=" | ".join(todo) or "nothing")


def _download(player) -> None:
    from core import addons
    try:
        from faster_whisper.utils import download_model
        t0 = time.time()
        download_model(WHISPER_MODEL)
        from core import offline
        ok = offline._whisper_cached(WHISPER_MODEL)
        text = (f"Speech recognition is downloaded ({time.time() - t0:.0f} s). Voice now works without internet."
                if ok else "The download finished but the model can't be found. Try again.")
        addons.notify("Offline", text, "Tell the user in one short sentence: " + text,
                      kind="info" if ok else "warning", asked=True)
    except Exception as e:
        text = f"The speech recognition download failed: {str(e)[:150]}"
        addons.notify("Offline", text, "Tell the user in one short sentence: " + text, kind="warning",
                      asked=True)
    finally:
        _busy.clear()


def _prepare(player) -> str:
    from core import offline
    if find_spec("faster_whisper") is None:
        return outcome.failed("offline_prepare", "the faster-whisper package is not installed; "
                              "run 'pip install faster-whisper' in the Jarvis folder and restart Jarvis")
    plan = offline.make_plan()
    if plan.stt is not None:
        return outcome.done("offline_prepare", hearing=plan.stt_label, note="already downloaded",
                            missing=" | ".join(missing(plan)) or "nothing")
    if offline.is_down():
        return outcome.failed("offline_prepare", "there is no internet to download it with")
    if _busy.is_set():
        return outcome.started("offline_prepare", note="already downloading")
    _busy.set()
    threading.Thread(target=_download, args=(player,), daemon=True, name="offline-prepare").start()
    return outcome.started("offline_prepare", downloading=f"Whisper {WHISPER_MODEL}, about 500 MB")


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "status").strip().lower()
    try:
        from core import offline
        if action == "status":
            return _status(player)
        if action == "prepare":
            return _prepare(player)
        if action == "rehearse":
            if not offline.enabled():
                return outcome.failed("offline_rehearse", "the offline switch is off in settings, OFFLINE")
            if offline.forced():
                return outcome.done("offline_rehearse", note="already rehearsing")
            offline.force(True)
            if not _reconnect("offline rehearsal"):
                offline.force(False)
                return outcome.failed("offline_rehearse", "the assistant is not running")
            return outcome.started("offline_rehearse",
                                   note="switching to this computer only; the user can say or type "
                                        "'go back online' to end it")
        if action == "resume":
            if not offline.forced():
                return outcome.done("offline_resume", note="there was no rehearsal running")
            offline.force(False)
            _reconnect("offline rehearsal over")
            return outcome.started("offline_resume", note="reconnecting")
        return outcome.failed("offline_mode", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"offline_{action}", str(e)[:160])
