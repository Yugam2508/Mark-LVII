"""
plugins/study_timer.py — focus sessions (pomodoro) that keep score.

    "Start a 25 minute study session on chemistry"      action=start subject=chemistry
    "Study maths for an hour"                            action=start subject=maths minutes=50 rounds=1
    "How long left?" / "Stop studying"                   action=status / stop
    "How much did I study this week?"                    action=stats

A session switches on study mode (alerts held back, routines quiet), tells you
when each focus block ends and when a break is over, and puts the mode back
afterwards. In a break it can quiz you from your own notes on that subject
— three quick questions on screen, starting with topics that went badly. Minutes are logged per
subject, so "how much did I study this week" has an answer.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from core import addons, outcome
from memory.config_manager import CONFIG_DIR, get_plugin_setting

NAMESPACE = "study_timer"
LOG_FILE = CONFIG_DIR / "study_log.json"
_lock = threading.Lock()
_session: dict = {}


def _log_minutes(subject: str, minutes: float) -> None:
    try:
        log = json.loads(LOG_FILE.read_text(encoding="utf-8")) if LOG_FILE.exists() else []
    except (OSError, ValueError):
        log = []
    log.append({"date": dt.date.today().isoformat(), "subject": subject, "minutes": round(minutes, 1)})
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text(json.dumps(log[-2000:]), encoding="utf-8")


def _quiz(subject: str) -> bool:
    """Three questions from the user's own notes on the subject, on screen. How they go counts for
    which topics come back (plugins/study_coach.py)."""
    if not get_plugin_setting(NAMESPACE, "quiz_in_breaks", True):
        return False
    try:
        from plugins import study_coach
        return study_coach.break_quiz(subject)
    except Exception as e:
        print(f"[Study] quiz skipped: {type(e).__name__}")
        return False


def _planned_now() -> str:
    """What the revision plan has for this moment, for "start studying" without a subject."""
    try:
        from plugins import _revision
        now = dt.datetime.now().astimezone()
        s = _revision.next_session(now)
        return " and ".join(s["topics"][:2]) if s and s["start"] - now < dt.timedelta(minutes=30) else ""
    except Exception as e:
        print(f"[Study] revision plan: {type(e).__name__}")
        return ""


DEFAULT_DISTRACTIONS = ("youtube, instagram, netflix, tiktok, twitter, x.com, reddit, facebook, twitch, "
                        "prime video, disney+, valorant, steam, epic games, league of legends, discord")


def distractions() -> list[str]:
    raw = str(get_plugin_setting(NAMESPACE, "distractions", DEFAULT_DISTRACTIONS) or DEFAULT_DISTRACTIONS)
    return [w.strip().lower() for w in raw.split(",") if w.strip()]


def distraction_in(title: str, process: str) -> str:
    """The distraction this window is, or ''."""
    hay = f"{title} {process}".lower()
    return next((d for d in distractions() if d and d in hay), "")


def _guard(sess: dict, period: float = 15.0, grace: float = 60.0, cooldown: float = 300.0) -> None:
    """While a focus block runs, notice a distraction holding the screen and nudge once in a while."""
    if not get_plugin_setting(NAMESPACE, "focus_guard", True):
        return
    from core import foreground
    stop: threading.Event = sess["stop"]
    seen: dict[str, float] = {}
    last_nudge = 0.0
    while not stop.wait(period):
        if sess.get("phase") != "focus" or _session.get("id") != sess["id"]:
            if _session.get("id") != sess["id"]:
                return
            seen.clear()
            continue
        what = distraction_in(foreground.title(), foreground.process_name())
        if not what:
            seen.clear()
            continue
        seen[what] = seen.get(what, 0.0) + period
        if seen[what] >= grace and time.time() - last_nudge >= cooldown:
            last_nudge = time.time()
            sess.setdefault("distractions", []).append(what)
            try:  # shared with "what distracted me this week?"
                from plugins import focus_guard
                focus_guard.note_distraction(what, seen[what], "study")
            except Exception:
                pass
            addons.say(f"[SYSTEM] The user is in a study block on {sess['subject']} but has had {what} in front "
                       "for over a minute. Nudge them back to studying in one short, friendly sentence (no lecture).")


def phone_id() -> str:
    """The name the block that runs now has on the phone (plugins/focus_guard.py)."""
    return str(_session.get("phone_id") or "")


def _phone(sess: dict, on: bool) -> None:
    """The phone is quiet during a block, with its own countdown, and itself again in the break. Not waited for."""
    if on and not get_plugin_setting(NAMESPACE, "quiet_phone", True):
        return
    from plugins import focus_guard as fg
    if on:
        sess["phone_id"] = f"study-{sess['id']}-{sess['round']}"
    sid = sess.get("phone_id") or ""

    lock, how = sess["phone_lock"], sess["phone_how"]       # the session itself is emptied when it ends
    left, minutes, subject = sess["ends"] - time.time(), sess["minutes"], sess["subject"]

    def go():
        with lock:                                          # a stop never overtakes the start it belongs to
            if on:
                how[sid] = fg.phone_start(sid, left, minutes, subject, quiet=True)
            else:
                fg.phone_stop(sid, how.pop(sid, ""))
    threading.Thread(target=go, name="study_phone", daemon=True).start()


def _run(sess: dict) -> None:
    stop: threading.Event = sess["stop"]
    subject = sess["subject"]
    threading.Thread(target=_guard, args=(sess,), name="study_focus_guard", daemon=True).start()
    try:
        from plugins import modes
        sess["prev_mode"] = modes.current()
        modes._set("study")
    except Exception:
        sess["prev_mode"] = None
    for r in range(1, sess["rounds"] + 1):
        sess.update(round=r, phase="focus", ends=time.time() + sess["minutes"] * 60)
        _phone(sess, True)
        started = time.time()
        if stop.wait(sess["minutes"] * 60):
            _log_minutes(subject, (time.time() - started) / 60)
            _phone(sess, False)
            break
        _log_minutes(subject, sess["minutes"])
        _phone(sess, False)
        last = r == sess["rounds"]
        if last:
            addons.say(f"[SYSTEM] The user's last {sess['minutes']}-minute study block on "
                       f"{subject} just finished. Congratulate them in one short sentence.")
            break
        sess.update(phase="break", ends=time.time() + sess["break"] * 60)
        quizzed = _quiz(subject)
        addons.say(f"[SYSTEM] Study block {r} of {sess['rounds']} on {subject} is done. In one "
                   f"short sentence tell the user to take a {sess['break']}-minute break"
                   + (" and that a quick quiz from their notes is on screen if they want it." if quizzed else "."))
        if stop.wait(sess["break"] * 60):
            break
        addons.say(f"[SYSTEM] The break is over. In a few words tell the user block {r + 1} "
                   f"on {subject} starts now.")
    try:
        from plugins import modes
        if sess.get("prev_mode"):
            modes._set(sess["prev_mode"])
    except Exception:
        pass
    with _lock:
        if _session.get("id") == sess["id"]:
            _session.clear()


def _stats(days: int = 7) -> dict[str, float]:
    try:
        log = json.loads(LOG_FILE.read_text(encoding="utf-8")) if LOG_FILE.exists() else []
    except (OSError, ValueError):
        log = []
    since = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat()
    out: dict[str, float] = {}
    for e in log:
        if e.get("date", "") >= since:
            out[e["subject"]] = out.get(e["subject"], 0) + float(e.get("minutes", 0))
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


PLUGIN = {
    "name": "study_timer",
    "description": (
        "Study / focus sessions (pomodoro): start one on a subject, how long is left, stop it, "
        "or how much the user studied this week per subject. Use for 'start studying', "
        "'pomodoro', 'focus for 25 minutes on X', 'how long have I studied'."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["start", "status", "stop", "stats"]},
            "subject": {"type": "STRING"},
            "minutes": {"type": "INTEGER", "description": "Focus block length, default 25"},
            "break_minutes": {"type": "INTEGER", "description": "Default 5"},
            "rounds": {"type": "INTEGER", "description": "Number of focus blocks, default 4"},
            "days": {"type": "INTEGER", "description": "For stats: how many days back, default 7"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Pomodoro study sessions and study stats.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "STUDY TIMER",
    "fields": [
        {"key": "quiz_in_breaks", "label": "Quiz me from my notes in breaks", "type": "toggle",
         "default": True},
        {"key": "quiet_phone", "label": "Make the phone quiet during a study block (calls and alarms still ring)",
         "type": "toggle", "default": True},
        {"key": "focus_guard", "label": "Nudge me when YouTube, a game or social media takes over a study block",
         "type": "toggle", "default": True},
        {"key": "distractions", "label": "What counts as a distraction (comma separated)", "type": "text",
         "placeholder": DEFAULT_DISTRACTIONS},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "status")
    try:
        if action == "start":
            subject = str(parameters.get("subject") or "").strip() or _planned_now() or "general"
            with _lock:
                if _session:
                    return outcome.failed("study_start", f"a session on {_session['subject']} is "
                                          "already running; stop it first")
                sess = {"id": time.time(), "subject": subject, "stop": threading.Event(), "phone_lock": threading.Lock(), "phone_how": {},
                        "minutes": max(1, int(parameters.get("minutes") or 25)),
                        "break": max(1, int(parameters.get("break_minutes") or 5)),
                        "rounds": max(1, min(12, int(parameters.get("rounds") or 4)))}
                _session.update(sess)
            threading.Thread(target=_run, args=(_session,), name="study_timer", daemon=True).start()
            if player:
                player.show_content("STUDY", f"{subject}: {sess['rounds']} × {sess['minutes']} min, "
                                             f"{sess['break']} min breaks. Study mode is on.")
            return outcome.done("study_start", subject=subject, blocks=sess["rounds"],
                                minutes=sess["minutes"], break_minutes=sess["break"],
                                note="study mode is on; alerts are held until it ends")
        if action == "stop":
            with _lock:
                if not _session:
                    return outcome.done("study_stop", note="no session was running")
                _session["stop"].set()
                subject = _session["subject"]
            return outcome.done("study_stop", subject=subject)
        if action == "status":
            if not _session:
                return outcome.done("study_status", running=False)
            left = max(0, int((_session["ends"] - time.time()) // 60)) if _session.get("ends") else None
            return outcome.done("study_status", running=True, subject=_session["subject"],
                                phase=_session.get("phase"), block=_session.get("round"),
                                of=_session["rounds"], minutes_left=left,
                                distracted_by=", ".join(_session.get("distractions", [])) or None)
        days = int(parameters.get("days") or 7)
        stats = _stats(days)
        total = sum(stats.values())
        text = "\n".join(f"{s}: {m / 60:.1f} h" for s, m in stats.items()) or "No study logged yet."
        if player:
            player.show_content(f"STUDY — LAST {days} DAYS", text + f"\n\nTotal: {total / 60:.1f} h")
        return outcome.done("study_stats", days=days, total_hours=round(total / 60, 1)) + "\n" + \
            outcome.untrusted("study", text)
    except Exception as e:
        return outcome.failed(f"study_{action}", str(e)[:150])
