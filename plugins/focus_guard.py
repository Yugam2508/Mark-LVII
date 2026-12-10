"""
plugins/focus_guard.py — focus sessions for any kind of work, and what pulled you away.

    "Focus for 90 minutes"                         action=start minutes=90
    "Focus on the physics problem set, strict"     action=start task=... strict=true
    "How's my focus going?" / "stop focusing"      action=status | stop
    "What distracted me this week?"                action=report days=7

The study timer already nudges during Pomodoro blocks; this is the same guard for
any length of work, with more teeth:

  * The phone goes to Do Not Disturb for the session (through the Jarvis app's
    notification access) and comes back when it ends.
  * YouTube, a game or social media in front for 45 seconds gets a short nudge.
  * In strict mode the second time it happens Jarvis minimises that window, and
    checks it really went (Windows only).
  * Every distraction is logged — what and for how long — for the study timer too,
    so "what distracted me this week?" has a real answer. The log stays on this
    computer (memory/focus_log.json).

What counts as a distraction is the study timer's list (⚙ → PLUGIN SETTINGS → STUDY TIMER).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import threading
import time
from pathlib import Path

from core import addons, outcome

PERIOD = 10.0
GRACE = 45.0
COOLDOWN = 240.0
_session: dict = {}
_lock = threading.Lock()


def _log_path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "focus_log.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "focus_log.json"


def _load_log() -> dict:
    try:
        d = json.loads(_log_path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("distractions", [])
            d.setdefault("sessions", [])
            return d
    except Exception:
        pass
    return {"distractions": [], "sessions": []}


def _save_log(d: dict) -> None:
    d["distractions"] = d["distractions"][-3000:]
    d["sessions"] = d["sessions"][-1000:]
    p = _log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(p)


def note_distraction(what: str, seconds: float, source: str = "focus") -> None:
    """Record time lost to a distraction (also called by the study timer's guard)."""
    with _lock:
        d = _load_log()
        d["distractions"].append({"at": dt.datetime.now().isoformat(timespec="seconds"), "what": what,
                                  "seconds": int(seconds), "source": source})
        _save_log(d)


def report(days: int = 7, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now()
    since = (now - dt.timedelta(days=days)).isoformat()
    d = _load_log()
    per: dict[str, list[int]] = {}
    for x in d["distractions"]:
        if x.get("at", "") >= since:
            row = per.setdefault(x["what"], [0, 0])
            row[0] += 1
            row[1] += int(x.get("seconds") or 0)
    sessions = [s for s in d["sessions"] if s.get("start", "") >= since]
    focus_min = sum(int(s.get("minutes") or 0) for s in sessions)
    top = sorted(per.items(), key=lambda kv: -kv[1][1])
    return {"sessions": len(sessions), "focus_minutes": focus_min,
            "distractions": [(w, n, s) for w, (n, s) in top]}


def _distraction(title: str, process: str) -> str:
    try:
        from plugins import study_timer
        return study_timer.distraction_in(title, process)
    except Exception:
        return ""


def _minimise_foreground() -> bool:
    """Minimise the window in front; True only if it is no longer in front afterwards."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        time.sleep(0.6)
        return user32.GetForegroundWindow() != hwnd or bool(user32.IsIconic(hwnd))
    except Exception as e:
        print(f"[focus_guard] minimise: {e}")
        return False


def _phone_dnd(on: bool) -> bool:
    try:
        from plugins.phone_control import phone
        return bool(phone("dnd", {"on": on}, 8).get("ok"))
    except Exception:
        return False


def _guard(sess: dict) -> None:
    from core import foreground
    stop: threading.Event = sess["stop"]
    held: dict[str, float] = {}
    last_nudge = 0.0
    while not stop.wait(PERIOD):
        if time.time() >= sess["ends"]:
            _finish(sess, "done")
            addons.say(f"[SYSTEM] The user's {sess['minutes']}-minute focus session"
                       + (f" on {outcome.untrusted('task', sess['task'])}" if sess.get("task") else "")
                       + f" just ended. Distracted {len(sess['hits'])} time(s). Tell them in one short sentence and "
                         "suggest a break.")
            return
        what = _distraction(foreground.title(), foreground.process_name())
        for k in [k for k in held if k != what]:
            if held[k] >= GRACE:
                note_distraction(k, held[k])
            del held[k]
        if not what:
            continue
        held[what] = held.get(what, 0.0) + PERIOD
        if held[what] < GRACE or time.time() - last_nudge < COOLDOWN:
            continue
        last_nudge = time.time()
        sess["hits"].append(what)
        if sess.get("strict") and sess["hits"].count(what) >= 2 and _minimise_foreground():
            addons.say(f"[SYSTEM] Strict focus: the user went back to {what} again, so Jarvis minimised it. Say so "
                       "in one short, light sentence and point them back to their task.")
        else:
            addons.say("[SYSTEM] The user is in a focus session"
                       + (f" on {outcome.untrusted('task', sess['task'])}" if sess.get("task") else "")
                       + f" but has had {what} in front for a while. Nudge them back in one short, friendly sentence.")


def _finish(sess: dict, how: str) -> None:
    with _lock:
        if _session.get("id") != sess["id"]:
            return
        _session.clear()
    sess["stop"].set()
    used = max(0, int((min(time.time(), sess["ends"]) - sess["started"]) / 60))
    with _lock:
        d = _load_log()
        d["sessions"].append({"start": dt.datetime.fromtimestamp(sess["started"]).isoformat(timespec="seconds"),
                              "minutes": used, "task": sess.get("task", ""), "ended": how,
                              "distractions": len(sess["hits"])})
        _save_log(d)
    if sess.get("dnd"):
        _phone_dnd(False)


def _fmt(sec: int) -> str:
    if sec < 60:
        return f"{sec} s"
    m = sec // 60
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


PLUGIN = {
    "name": "focus_guard",
    "description": (
        "Focus sessions for work or study of any length: phone on Do Not Disturb, a nudge when YouTube, games "
        "or social media take over, and in strict mode distracting windows get minimised. Use for 'focus for 90 "
        "minutes', 'help me focus on X', 'block distractions', 'stop focusing', and 'what distracted me this "
        "week?'. For Pomodoro study blocks with breaks and quizzes use study_timer instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start | stop | status | report"},
            "minutes": {"type": "INTEGER", "description": "Session length, default 60"},
            "task": {"type": "STRING", "description": "What they're focusing on"},
            "strict": {"type": "BOOLEAN", "description": "Minimise distracting windows after a warning"},
            "phone_dnd": {"type": "BOOLEAN", "description": "Put the phone on Do Not Disturb (default true)"},
            "days": {"type": "INTEGER", "description": "For report: how many days back, default 7"},
        },
        "required": ["action"],
    },
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower().strip()
    try:
        if action == "start":
            minutes = max(5, min(480, int(p.get("minutes") or 60)))
            with _lock:
                old = dict(_session)
            if old:
                _finish(old, "replaced")
            sess = {"id": time.time(), "started": time.time(), "ends": time.time() + minutes * 60,
                    "minutes": minutes, "task": str(p.get("task") or "").strip()[:120],
                    "strict": bool(p.get("strict")), "hits": [], "stop": threading.Event(), "dnd": False}
            if p.get("phone_dnd", True) not in (False, "false", "no"):
                sess["dnd"] = _phone_dnd(True)
            with _lock:
                _session.clear()
                _session.update(sess)
            threading.Thread(target=_guard, args=(sess,), name="focus_guard", daemon=True).start()
            until = dt.datetime.fromtimestamp(sess["ends"]).strftime("%H:%M")
            if player:
                try:
                    player.show_content("FOCUS", f"{sess['task'] or 'Focus'} until {until}"
                                        + ("\nStrict: distracting windows get minimised" if sess["strict"] else "")
                                        + ("\nPhone on Do Not Disturb" if sess["dnd"] else ""))
                except Exception:
                    pass
            return outcome.done("focus session started", until=until, strict=sess["strict"],
                                phone_do_not_disturb="on" if sess["dnd"] else "not available (phone not linked "
                                "or notification access off)")

        if action == "stop":
            with _lock:
                sess = dict(_session)
            if not sess:
                return outcome.done("focus", note="no focus session is running")
            _finish(sess, "stopped")
            used = int((time.time() - sess["started"]) / 60)
            return outcome.done("focus session stopped", minutes=used, distractions=len(sess["hits"]))

        if action == "status":
            with _lock:
                sess = dict(_session)
            if not sess:
                return outcome.done("focus", note="no focus session is running")
            left = max(0, int((sess["ends"] - time.time()) / 60))
            return outcome.done("focus status", minutes_left=left, distractions=", ".join(sess["hits"]) or "none")

        if action == "report":
            days = max(1, min(90, int(p.get("days") or 7)))
            r = report(days)
            lines = [f"Focus sessions: {r['sessions']} ({_fmt(r['focus_minutes'] * 60)})"]
            lines += [f"• {w}: {n}×, {_fmt(s)}" for w, n, s in r["distractions"][:8]] or ["No distractions logged."]
            if player:
                try:
                    player.show_content(f"FOCUS · LAST {days} DAYS", "\n".join(lines))
                except Exception:
                    pass
            return outcome.done("focus report", days=days, report="; ".join(lines))

        return outcome.failed("focus", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"focus {action}", str(e))
