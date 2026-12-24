"""
plugins/focus_guard.py — focus sessions for any kind of work, and what pulled you away.

    "Focus for 90 minutes"                         action=start minutes=90
    "Focus on the physics problem set, strict"     action=start task=... strict=true
    "How's my focus going?" / "stop focusing"      action=status | stop
    "What distracted me this week?"                action=report days=7

The study timer already nudges during Pomodoro blocks; this is the same guard for
any length of work, with more teeth:

  * One focus time for the PC and the phone. The phone runs its own half (Focus.kt): only
    calls, alarms and the people who were named get through, it counts down, and it puts itself
    right at the end, even if this PC is off by then. Started or stopped on either, it starts
    or stops on both (`from_phone`). An older phone app gets Do Not Disturb on and off, as before.
  * Jarvis's own alerts here wait, as in study mode (plugins/modes.py), and are summed up after it.
    Windows lets no ordinary program switch its Do Not Disturb, so other programs' pop-ups still show.
  * The session is written to config/focus_session.json, so restarting Jarvis doesn't end it.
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
import re
import sys
import threading
import time
from pathlib import Path

from core import addons, outcome
from memory.config_manager import CONFIG_DIR

PERIOD = 10.0
GRACE = 45.0
COOLDOWN = 240.0
_session: dict = {}
_lock = threading.Lock()
STATE_FILE = CONFIG_DIR / "focus_session.json"
_KEPT = ("id", "started", "ends", "minutes", "task", "strict", "people", "phone")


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


# ── the phone's half ──────────────────────────────────────────────────────────

def phone_start(sid: str, seconds: float, minutes: int, task: str = "", people=(), quiet: bool = False) -> str:
    """Makes the phone quiet for `seconds`. 'focus', or 'dnd' with an app from before focus time,
    or '' when there is no phone or it couldn't be made quiet. `quiet`: it ends without a word there."""
    try:
        from plugins.phone_control import phone
        r = phone("focus", {"action": "start", "from": "pc", "id": sid, "seconds": int(seconds), "minutes": int(minutes),
                            "task": task, "people": list(people), "quiet": quiet}, 8)
        if r.get("ok"):
            return "focus" if (r.get("data") or {}).get("quiet", True) else ""
        if "doesn't know how" in str(r.get("text") or r.get("error") or ""):
            return "dnd" if phone("dnd", {"on": True}, 8).get("ok") else ""
    except Exception:
        pass
    return ""


def phone_stop(sid: str, how: str, done: bool = False) -> str:
    """Ends what `phone_start` began (its answer is `how`). Returns what came in on the phone meanwhile, if it says."""
    try:
        from plugins.phone_control import phone
        if how == "dnd":
            phone("dnd", {"on": False}, 8)
        elif how:
            r = phone("focus", {"action": "end" if done else "stop", "from": "pc", "id": sid}, 8)
            return str((r.get("data") or {}).get("missed") or "")[:1500]
    except Exception:
        pass
    return ""


def from_phone(d: dict) -> str:
    """Focus time began or ended on the phone, or the phone has just linked and says how it stands."""
    sid, on = str(d.get("id") or "")[:60], d.get("state") == "on"
    with _lock:
        sess = _session.get("sess")
    if on:
        if (sess and sess["id"] == sid) or d.get("by_pc"):
            return ""                                       # ours, or one a PC started and has ended since
        try:
            left = max(0, min(480 * 60, int(d.get("left") or 0)))
            minutes = max(1, min(480, int(d.get("minutes") or 60)))
        except (TypeError, ValueError):
            return ""
        began = time.time() - (minutes * 60 - left)
        if left < 30:
            return ""
        if sess and sess["started"] > began + 5:            # this PC's is the newer one: the phone takes that
            _join(sess)
            return "phone joined"
        if sess:
            _finish(sess, "replaced", tell_phone=False)
        people = d.get("people") if isinstance(d.get("people"), list) else []
        _begin(sid or f"phone-{began}", minutes, left, str(d.get("task") or "").strip()[:120],
               people=[str(p)[:40] for p in people[:20]], on_phone="focus", started=began)
        addons.log("SYS: FOCUS TIME, started on the phone")
        return "started"
    if sid.startswith("study-"):
        from plugins import study_timer
        if d.get("how") != "done" and study_timer.phone_id() == sid:
            study_timer.run({"action": "stop"})
            return "study stopped"
        return ""
    if sess and sid == sess["id"]:
        done = d.get("how") == "done"
        if _finish(sess, "done" if done else "stopped", tell_phone=False) and done:
            _say_over(sess, str(d.get("missed") or "")[:1500])
        return "ended"
    if sess and sess.get("wants_phone", True):              # the phone wasn't there when it began, or has restarted
        _join(sess)
        return "phone joined"
    return ""


def _join(sess: dict) -> None:
    """In the background: the phone's answer comes in on the same line as the message this is called from."""
    def go():
        sess["phone"] = _hand_over(sess)
        if _session.get("id") == sess["id"]:
            _keep(sess)
        else:                                               # it ended while the phone was being told
            phone_stop(sess["id"], sess["phone"])
    threading.Thread(target=go, name="focus_phone", daemon=True).start()


def _hand_over(sess: dict) -> str:
    return phone_start(sess["id"], sess["ends"] - time.time(), sess["minutes"], sess["task"], sess["people"])


def _guard(sess: dict) -> None:
    from core import foreground
    stop: threading.Event = sess["stop"]
    held: dict[str, float] = {}
    last_nudge = 0.0
    while not stop.wait(PERIOD):
        if time.time() >= sess["ends"]:
            if _finish(sess, "done", tell_phone=False):
                _say_over(sess, phone_stop(sess["id"], sess["phone"], done=True))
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


def _say_over(sess: dict, missed: str) -> None:
    rest = 10 if sess["minutes"] >= 40 else 5
    addons.say(f"[SYSTEM] The user's {sess['minutes']}-minute focus session"
               + (f" on {outcome.untrusted('task', sess['task'])}" if sess.get("task") else "")
               + f" just ended. Distracted {len(sess['hits'])} time(s). Tell them in one short sentence"
               + (" and what they missed on the phone in one more" if missed else "")
               + f", and offer a {rest}-minute break."
               + (f"\n{outcome.untrusted('missed on the phone', missed)}" if missed else ""))


def _keep(sess: dict | None) -> None:
    """On disk while it runs, so that a restart of Jarvis can go on with it."""
    try:
        if sess is None:
            STATE_FILE.unlink(missing_ok=True)
            return
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: sess.get(k) for k in _KEPT}), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except OSError as e:
        print(f"[focus_guard] {type(e).__name__}")


def _hold(sess: dict) -> None:
    """Jarvis's own alerts wait for the end, as in study mode. A mode the user chose that holds them already stays."""
    try:
        from plugins import modes
        if modes.current() == "study" or not modes.policy().get("hold"):
            modes.study_on(f"focus {sess['id']}")
    except Exception as e:
        print(f"[focus_guard] mode: {type(e).__name__}")


def _release(sess: dict) -> None:
    """The mode from before comes back, unless a study block or practice paper still needs this one."""
    try:
        from plugins import modes
        modes.study_off(f"focus {sess['id']}")                   # core/attention.py sums up what waited
    except Exception as e:
        print(f"[focus_guard] mode: {type(e).__name__}")


def _begin(sid: str, minutes: int, seconds: float, task: str = "", strict: bool = False, people=(),
           on_phone: str = "", started: float | None = None, wants_phone: bool = True) -> dict:
    now = time.time()
    sess = {"id": sid, "started": started or now, "ends": now + seconds, "minutes": minutes, "task": task,
            "strict": strict, "people": list(people), "hits": [], "stop": threading.Event(), "phone": on_phone,
            "wants_phone": wants_phone}
    _hold(sess)
    with _lock:
        _session.clear()
        _session.update(sess, sess=sess)
    _keep(sess)
    threading.Thread(target=_guard, args=(sess,), name="focus_guard", daemon=True).start()
    return sess


def _resume() -> None:
    """Jarvis was restarted in the middle of a session. The phone goes on by itself."""
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        left = float(d["ends"]) - time.time()
        if 30 < left <= 480 * 60:
            _begin(str(d["id"]), int(d["minutes"]), left, str(d.get("task") or ""), bool(d.get("strict")),
                   [str(p) for p in d.get("people") or []], str(d.get("phone") or ""), float(d["started"]))
            return
        d["hits"], d["stop"] = [], threading.Event()
        _log_session(d, "done")
        _keep(None)
        if d.get("phone") == "dnd":                              # only an older app needs telling
            threading.Timer(60, phone_stop, args=(d["id"], "dnd")).start()
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[focus_guard] resume: {type(e).__name__}")
        _keep(None)


def _log_session(sess: dict, how: str) -> None:
    used = max(0, int((min(time.time(), sess["ends"]) - sess["started"]) / 60))
    with _lock:
        d = _load_log()
        d["sessions"].append({"start": dt.datetime.fromtimestamp(sess["started"]).isoformat(timespec="seconds"),
                              "minutes": used, "task": sess.get("task", ""), "ended": how,
                              "distractions": len(sess["hits"])})
        _save_log(d)


def _finish(sess: dict, how: str, tell_phone: bool = True) -> bool:
    """Ends it once: False when somebody else (the phone, the clock) already did."""
    with _lock:
        if _session.get("id") != sess["id"]:
            return False
        _session.clear()
    sess["stop"].set()
    _keep(None)
    _release(sess)
    _log_session(sess, how)
    if tell_phone:
        sess["missed"] = phone_stop(sess["id"], sess["phone"])
    return True


def _fmt(sec: int) -> str:
    if sec < 60:
        return f"{sec} s"
    m = sec // 60
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


def _names(v) -> list[str]:
    parts = v if isinstance(v, list) else re.split(r"\s*[,;&]\s*|\s+and\s+", str(v or ""))
    return list(dict.fromkeys(str(x).strip()[:40] for x in parts if str(x).strip()))[:20]


PLUGIN = {
    "name": "focus_guard",
    "description": (
        "Focus time for work or study of any length, on this PC and the phone together: the phone only lets calls, "
        "alarms and the people they name through, your own alerts wait, a nudge when YouTube, games "
        "or social media take over, and in strict mode distracting windows get minimised. Use for 'focus for 90 "
        "minutes', 'help me focus on X', 'block distractions', 'how long left', 'let Sarah through', 'stop focusing', "
        "and 'what distracted me this week?'. For Pomodoro study blocks with breaks and quizzes use study_timer instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "start | stop | status | allow (let people through) | report"},
            "minutes": {"type": "INTEGER", "description": "Session length, default 60"},
            "task": {"type": "STRING", "description": "What they're focusing on"},
            "strict": {"type": "BOOLEAN", "description": "Minimise distracting windows after a warning"},
            "phone_dnd": {"type": "BOOLEAN", "description": "Make the phone quiet too (default true)"},
            "people": {"type": "STRING", "description": "Who may get through on the phone, names separated by commas"},
            "always": {"type": "BOOLEAN", "description": "For allow: for every focus time from now on"},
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
                old = _session.get("sess")
            if old:
                _finish(old, "replaced", tell_phone=False)
            wants = p.get("phone_dnd", True) not in (False, "false", "no")
            sess = _begin(f"pc-{time.time()}", minutes, minutes * 60, str(p.get("task") or "").strip()[:120],
                          bool(p.get("strict")), _names(p.get("people")), wants_phone=wants)
            if wants:
                sess["phone"] = _hand_over(sess)
                _keep(sess)
            elif old and old["phone"]:
                phone_stop(old["id"], old["phone"])
            until = dt.datetime.fromtimestamp(sess["ends"]).strftime("%H:%M")
            if player:
                try:
                    player.show_content("FOCUS", f"{sess['task'] or 'Focus'} until {until}"
                                        + ("\nStrict: distracting windows get minimised" if sess["strict"] else "")
                                        + ("\nThe phone is quiet too" if sess["phone"] else ""))
                except Exception:
                    pass
            said = (f"Focus until {until}. " + ("The phone is quiet too." if sess["phone"] else "" if not wants
                    else "The phone isn't quiet: it's not linked, or Jarvis has no notification access there.")).strip()
            return outcome.done("focus session started", until=until, strict=sess["strict"],
                                phone="quiet; calls, alarms and the people they named still come through"
                                if sess["phone"] == "focus" else "on Do Not Disturb" if sess["phone"] else
                                "left alone" if not wants else "NOT quiet (not linked, or the Jarvis app there "
                                "has no notification access)") + "\n" + said

        if action == "stop":
            with _lock:
                sess = _session.get("sess")
            if not sess:                                    # it may still run on the phone
                try:
                    from plugins.phone_control import phone
                    if (phone("focus", {"action": "stop"}, 8).get("data") or {}).get("ended"):
                        return outcome.done("focus session stopped", note="it was running on the phone")
                except Exception:
                    pass
                return outcome.done("focus", note="no focus session is running")
            if not _finish(sess, "stopped"):
                return outcome.done("focus", note="it has just ended")
            used = int((time.time() - sess["started"]) / 60)
            r = outcome.done("focus session stopped", minutes=used, distractions=len(sess["hits"]))
            from core import guest_guard
            if not sess.get("missed") or guest_guard.locked_talk():     # whoever holds a locked phone isn't told
                return r
            return r + f"\n{outcome.untrusted('missed on the phone', sess['missed'])}"

        if action == "status":
            with _lock:
                sess = _session.get("sess")
            if not sess:
                return outcome.done("focus", note="no focus session is running")
            left = max(0, int((sess["ends"] - time.time() + 59) / 60))
            return outcome.done("focus status", minutes_left=left, distractions=", ".join(sess["hits"]) or "none")

        if action == "allow":
            names = _names(p.get("people"))
            if not names:
                return outcome.ask("focus_allow", "Who should get through?")
            from plugins.phone_control import phone
            r = phone("focus", {"action": "allow", "people": names, "always": bool(p.get("always"))}, 8)
            if not r.get("ok"):
                return outcome.failed("focus allow", str(r.get("text") or r.get("error") or "the phone didn't answer"))
            with _lock:
                sess = _session.get("sess")
            if sess:
                sess["people"] = list(dict.fromkeys(sess["people"] + names))
                _keep(sess)
            return outcome.done("focus allow", note=str(r.get("text") or ""))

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


_resume()
