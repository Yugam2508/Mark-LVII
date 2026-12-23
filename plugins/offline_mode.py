"""
plugins/offline_mode.py — how ready is Jarvis for an internet outage?

    "What works if the internet goes down?" / "are you offline?"   action=status
    "Get ready to work offline" / "set up a local model"           action=prepare
    "Practise being offline" / "go offline"                        action=rehearse
    "Go back online" / "stop the offline test"                     action=resume

Jarvis switches by itself when the connection drops and comes back (core/offline.py,
main.py). This tool is for looking at that before it is needed: `prepare` downloads
the speech recognition model so talking keeps working, and a language model that suits
this PC (core/local_setup.py) so it is more than commands; `rehearse` runs the real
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
        "What Jarvis can still do without internet or when Gemini's quota is used up. status: is it offline now, "
        "and what would think, hear and speak in an outage, with what is missing and which local AI model suits "
        "this PC; prepare: get this PC ready, also for 'set up a local model': downloads speech recognition "
        "(about 500 MB) and, after the user confirms on screen, installs Ollama and the model that fits this PC "
        "(several GB, in the background); rehearse: practise an outage now, using only this computer; resume: "
        "end the rehearsal. The switch in a real outage is automatic. To diagnose the connection use net_watch."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {"action": {"type": "STRING", "enum": ["status", "prepare", "rehearse", "resume"]}},
        "required": ["action"],
    },
    "tier": "core",
    "brief": "Working offline: status, prepare (download speech and a local model), rehearse an outage, resume.",
}

PLUGIN_SETTINGS = {
    "namespace": "offline",
    "title": "OFFLINE",
    "fields": [
        {"key": "enabled", "label": "Keep working when the internet or the Gemini quota is gone",
         "type": "toggle", "default": True},
    ],
}


def _reader_missing() -> bool:
    """Scans and photos are read with nothing, or only with what Windows has."""
    from core import ocr
    return ocr.engine() != "rapidocr"


def _finder_missing() -> bool:
    """Ollama is running and has no model that searches files and memories by meaning, nor has Python."""
    from core import local_setup
    return (find_spec("fastembed") is None and local_setup.running()
            and not any("embed" in str(m.get("name")) for m in local_setup.installed_models()))


def missing(plan) -> list[str]:
    """What would make an outage less limiting, as things the user can do."""
    out = []
    if not plan.has_model:
        from core import local_setup
        best = local_setup.choose(local_setup.known_hardware())
        out.append(f"to hold a real conversation offline: say 'get ready to work offline' to install {best.model} "
                   f"({best.download_gb:g} GB; it {best.why})" if best else
                   "a real conversation offline needs more memory than this PC has, so basic commands only")
    if _finder_missing():
        out.append("to find things in your files by meaning, not only by word: say 'get ready to work offline'")
    if _reader_missing():
        out.append("to read scanned PDFs and photos of notes well: say 'get ready to work offline'")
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


def _get_whisper() -> tuple[bool, str]:
    try:
        from faster_whisper.utils import download_model
        download_model(WHISPER_MODEL)
        from core import offline
        if offline._whisper_cached(WHISPER_MODEL):
            return True, "speech recognition is downloaded, so voice works without internet"
        return False, "the speech recognition download finished but the model can't be found"
    except Exception as e:
        return False, f"the speech recognition download failed: {str(e)[:150]}"


def _work(player, whisper: bool, model: bool, finder: bool = False, reader: bool = False) -> None:
    """The downloads, one after the other, then one message about how it went."""
    from core import addons
    results = []
    try:
        if whisper:
            _show(player, "OFFLINE", "Downloading speech recognition, about 500 MB")
            results.append(_get_whisper())
        if reader:
            from core import ocr
            _show(player, "OFFLINE", f"Installing the reader for scans and photos, about {ocr.SIZE_MB} MB")
            problem = ocr.install()
            if not problem:
                from memory import documents
                documents.read_scans_again()
            results.append((not problem, f"the reader for scans did not install: {problem}" if problem else
                            "scanned PDFs and photos of notes can be read"))
        if model or finder:
            from core import local_setup
            last = [0.0, ""]

            def progress(text: str) -> None:
                step = text.partition(":")[0]
                if step != last[1] or time.monotonic() - last[0] > 5:      # a card, not a flicker
                    last[:] = [time.monotonic(), step]
                    _show(player, "LOCAL MODEL", text)
            if model:
                results.append(local_setup.set_up(progress))
            if local_setup.running():
                problem = local_setup.get_embedder(progress)
                results.append((not problem, f"the search model did not download: {problem}" if problem else
                                "your files and memories can be searched by meaning, also offline"))
    except Exception as e:
        results.append((False, f"getting ready stopped: {str(e)[:150]}"))
    finally:
        _busy.clear()
    text = " ".join(t[:1].upper() + t[1:].rstrip(".") + "." for _ok, t in results)
    _show(player, "OFFLINE", text)
    addons.notify("Offline", text, "Tell the user in one or two short sentences: " + text,
                  kind="info" if all(ok for ok, _t in results) else "warning", asked=True)


def _begin(player, whisper: bool, model: bool, finder: bool = False, reader: bool = False) -> None:
    _busy.set()
    threading.Thread(target=_work, args=(player, whisper, model, finder, reader), daemon=True,
                     name="offline-prepare").start()


def _prepare(player) -> str:
    from core import confirm, local_setup, offline
    if _busy.is_set():
        return outcome.started("offline_prepare", note="already downloading")
    plan = offline.make_plan()
    can_hear = find_spec("faster_whisper") is not None
    whisper = plan.stt is None and can_hear
    best = None if plan.has_model else local_setup.choose(local_setup.hardware())
    finder, reader = _finder_missing(), _reader_missing()
    if not whisper and best is None and not finder and not reader:
        return outcome.done("offline_prepare", thinking=plan.llm_label, hearing=plan.stt_label or "typing only",
                            note="nothing left to download", missing=" | ".join(missing(plan)) or "nothing")
    if offline.is_down():
        return outcome.failed("offline_prepare", "there is no internet to download it with")
    from core import ocr
    scans = [f"the reader for scans and photos, {ocr.SIZE_MB} MB"] if reader else []
    if best is None:
        _begin(player, whisper, False, finder, reader)
        return outcome.started("offline_prepare", downloading=" and ".join(
            ([f"Whisper {WHISPER_MODEL}, about 500 MB"] if whisper else [])
            + ([f"the model that searches files by meaning, {local_setup.EMBEDDER_GB:g} GB"] if finder else []) + scans))
    # Several GB and a new program: the person says yes on the screen, not the model.
    parts = ([] if local_setup.ollama_path() or local_setup.running() else ["the Ollama app (about 1 GB)"]) \
        + [f"{best.model}, {best.download_gb:g} GB", f"a small one to search files, {local_setup.EMBEDDER_GB:g} GB"] \
        + (["speech recognition, 0.5 GB"] if whisper else []) + scans

    def go() -> str:
        if _busy.is_set():
            return "Already downloading."
        _begin(player, whisper, True, reader=reader)
        return "Downloading in the background. I'll say when it's ready."
    return confirm.request("offline_prepare", "Set up a local AI model",
                           f"Downloads {', '.join(parts)}. {best.model} {best.why}. "
                           "It answers when the internet or the Gemini quota is gone.", go)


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
