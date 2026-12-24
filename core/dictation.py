"""
core/dictation.py — take down what the user says, word for word, without the model in the way.

Why this exists: asking a live voice model to "remember" a long monologue means trusting it to copy
all of it into one tool call, and it summarises, shortens, or just says "got it, saved" and does not.
Here the speech recognition the app already runs is written to a file the moment it arrives (flushed
to disk on every chunk), so nothing said while dictation is on can be lost, whatever the model does.
While it is on, Jarvis stays silent. Saying "end dictation" (caught here, not left to the model)
stops it; the plugin then offers the text to the user's notes and reads back how much was kept.

plugins/lecture_notes.py uses the same file writing for what other people say (room=True). Then the words
come from the PC's own speech model (core/room_recorder.py) and are never taken for the user's.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_state: dict = {"on": False, "path": None, "title": "", "words": 0, "started": None, "last": None,
                "room": False, "whole": False, "ends": None, "on_text": None, "talk_until": 0.0, "typed": False}
_tail = ""                      # the end of the previous chunk: "end" + "dictation" can arrive apart
SILENCE_LIMIT = 240.0           # seconds of nothing heard before it ends by itself
_STOP = re.compile(r"\b(end|stop|finish|finished|close)\s+(the\s+)?dictation\b|\bthat'?s\s+(all|everything|it)\s+for\s+(the\s+)?dictation\b|\bdictation\s+(over|done|complete)\b"
                   r"|\bstop\s+taking\s+notes\b|\b(end|finish)\s+(the\s+)?(lecture|meeting)\s+notes\b", re.I)
# A lecturer says "you can stop taking notes now" too: in a room it needs the name, or to be all that is said.
_ROOM_END = (r"(?:stop\s+(?:taking\s+notes|(?:the\s+)?recording|(?:the\s+)?note[- ]?taking)"
             r"|(?:end|finish)\s+(?:the\s+)?(?:lecture|meeting|class|call)?\s*notes)\b")
_NAME = r"(?:jarvis|jarvas|jarvus|jervis|jarvice|travis)"
_ROOM_STOP = re.compile(rf"\b{_NAME}\W+(?:\w+\W+){{0,3}}?{_ROOM_END}|(?:^|[.!?]\s+)(?:(?:ok|okay|alright|please|now)\W+)*"
                        rf"{_ROOM_END}(?:\W+(?:please|now|thanks|thank you|{_NAME}))*\W*$", re.I)
_stop_cb = None


def active() -> bool:
    return bool(_state["on"])


def silent() -> bool:
    """Should Jarvis say nothing? Not before a sentence about the recording has been said."""
    return active() and time.monotonic() >= _state["talk_until"]


def room() -> bool:
    """Is it other people who are being written down, not the user speaking to Jarvis?"""
    return active() and bool(_state["room"])


def _ending() -> re.Pattern:
    return _state["ends"] or (_ROOM_STOP if _state["whole"] else _STOP)


def _stops(text: str) -> bool:
    return bool(_ending().search(text.strip()))


def end_by_words(text: str) -> bool:
    """A typed "stop taking notes" ends it at once, whatever the model is doing."""
    if not (active() and len(text.split()) <= 6 and _stops(text)):
        return False
    _state["typed"] = True          # so what was said before it may still have to be written down
    return feed(text)


def folder(name: str = "Dictations") -> Path:
    try:
        from plugins import knowledge_base
        base = Path(knowledge_base._folder())
    except Exception:
        base = Path(__file__).resolve().parent.parent / "memory"
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def start(title: str = "", on_stop=None, *, where: str = "Dictations", head: str = "", room: bool = False,
          whole: bool = False, talk_s: float = 0.0, limit: float = SILENCE_LIMIT, quiet_for=None, card: str = "",
          ends: re.Pattern | None = None, notice: str = "", on_text=None) -> Path:
    """Begin a new file. `head` replaces its first lines; `talk_s` is how long Jarvis may still speak;
    `whole` means feed() gets finished sentences rather than fragments;
    `quiet_for` says how many seconds nobody has spoken, when the text comes later than the speech;
    `ends` is what must be said to end it, in place of "stop taking notes" and the like;
    `on_text` is given every piece as it is written down."""
    global _stop_cb
    with _lock:
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H-%M")
        slug = re.sub(r"[^\w\- ]+", "", title).strip()[:40]
        path = folder(where) / (f"{stamp}{' ' + slug if slug else ''}.md")
        n = 1
        while path.exists():
            n += 1
            path = path.with_name(f"{path.stem.split(' (')[0]} ({n}).md")
        head = head or f"# Dictation {stamp}" + (f" — {title}" if title else "") + "\n\n"
        _write(path, head, "w")
        _state.update(on=True, path=path, title=title, words=0, started=dt.datetime.now(), last=dt.datetime.now(),
                      room=room, whole=whole, ends=ends, on_text=on_text, talk_until=time.monotonic() + talk_s, typed=False)
        _stop_cb = on_stop
        global _tail
        _tail = ""
    threading.Thread(target=_watch, args=(path, limit, quiet_for), daemon=True, name="dictation-watch").start()
    try:
        from core import addons
        addons.notice(notice or ("TAKING NOTES" if room else "DICTATING"), card or
                      "Everything you say is being written down word for word. "
                      "Say \"end dictation\" when you're done.", "info")
    except Exception:
        pass
    return path


def _watch(path: Path, limit: float, quiet_for) -> None:
    """End a dictation nobody ended: after `limit` seconds with nothing heard, save it as if told to."""
    while True:
        time.sleep(5)
        with _lock:
            if not _state["on"] or _state["path"] != path:
                return
            idle = quiet_for() if quiet_for else (dt.datetime.now() - _state["last"]).total_seconds()
        if idle >= limit:
            cb = _stop_cb
            stop_now()
            if cb:
                try:
                    cb()
                except Exception:
                    pass
            return


def _write(path: Path, text: str, mode: str = "a") -> None:
    with open(path, mode, encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())                    # on disk now, not in a buffer


def feed(text: str) -> bool:
    """Called with each chunk of recognised speech. True if it ended the dictation."""
    global _tail
    if not _state["on"] or not text.strip():
        return False
    here = _stops(text)
    # Fragments can split the phrase; between whole sentences it is not one.
    stop = here or (not _state["whole"] and _stops((_tail + " " + text).strip()))
    _tail = text[-40:]
    body = text.strip()
    if here:
        body = _ending().sub("", body).strip(" ,")
    elif stop:
        body = re.sub(r"\s*\b(dictation|for( the)? dictation|rehearsal)\b\W*$", "", body, flags=re.I).strip(" ,.")
    with _lock:
        if body:
            _write(_state["path"], body + " ")
            _state["words"] += len(body.split())
            _state["last"] = dt.datetime.now()
    if body and _state["on_text"]:
        _state["on_text"](body)
    if stop:
        cb = _stop_cb
        stop_now()
        if cb:
            try:
                threading.Thread(target=cb, daemon=True).start()
            except Exception:
                pass
    return stop


def paragraph() -> None:
    """The speaker paused / a turn ended: start a new line so the file reads naturally."""
    if _state["on"]:
        with _lock:
            _write(_state["path"], "\n\n")


def stop_now() -> dict:
    with _lock:
        info = dict(_state)
        _state.update(on=False)
    return info


def read(path: Path | None = None) -> str:
    p = path or _state["path"]
    return Path(p).read_text(encoding="utf-8") if p and Path(p).exists() else ""


def status() -> dict:
    return dict(_state)
