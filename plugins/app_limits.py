"""
plugins/app_limits.py — self-set time limits for apps and sites on this PC.

    "Limit YouTube to 1 hour a day"               action=set app=youtube minutes=60
    "No games after midnight" / "games curfew"    action=curfew app=games start=00:00 end=06:00
    "Close Steam after 2 hours today"             action=once app=steam minutes=120 mode=close
    "How much time do I have left on Valorant?"   action=left app=valorant
    "Give me 10 more minutes"                     action=snooze minutes=10   (once a day per limit)
    "Remove the YouTube limit"                    action=remove app=youtube
    "List my limits"                              action=list

Usage comes from core/screen_time.py (today's seconds per label). A limit's app matches a label
case-insensitively; "games" is a group (Steam, Valorant, Minecraft ... and anything running from a
steamapps folder). A site (YouTube) is matched through the browser window titles screen_time already reads.

A background loop checks every 60 seconds and says so at 10 and 2 minutes left and at the limit (each
alert once per limit per day). In mode "warn" (default) that is all. In mode "close" the app's windows are
asked to close politely (WM_CLOSE) at the limit and again each minute while it stays over; the app may
ask to save first, and a site limit only closes browser windows whose title mentions the site.
Setting a limit needs no confirmation: it is the user's own rule. Limits live in CONFIG_DIR/app_limits.json.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading

from core import outcome

WINDOWS = sys.platform.startswith("win")
GAMES = ("steam", "epicgameslauncher", "valorant", "riotclientservices", "leagueclient", "minecraft",
         "robloxplayerbeta", "eldenring", "cs2", "dota2", "fortniteclient", "genshinimpact")
THRESHOLDS = (10, 2, 0)
_lock = threading.RLock()
_started = [False]


def _file():
    from memory.config_manager import CONFIG_DIR
    return CONFIG_DIR / "app_limits.json"


def load() -> list:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
    except Exception:
        return []


def save(limits: list) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(limits, indent=1), encoding="utf-8")
    os.replace(tmp, f)


# ----------------------------------------------------------------- pure logic
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower().removesuffix(".exe"))


def label_matches(target: str, label: str) -> bool:
    t, lab = _norm(target), _norm(label)
    if not t or not lab:
        return False
    if t in ("games", "game"):
        return any(lab == g or lab.startswith(g) for g in GAMES)
    return t == lab or (len(t) >= 3 and (t in lab or lab in t))


def used_seconds(target: str, totals: dict) -> float:
    return sum(float(v) for k, v in (totals or {}).items() if label_matches(target, k))


def parse_hm(text) -> dt.time | None:
    s = str(text or "").strip().lower().replace(".", "")
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p", "%H"):
        try:
            return dt.datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    return None


def in_curfew(now: dt.datetime, start: dt.time, end: dt.time) -> bool:
    t = now.time()
    return start <= t < end if start < end else (t >= start or t < end)


def curfew_minutes_to_start(now: dt.datetime, start: dt.time) -> float:
    s = now.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    if s <= now:
        s += dt.timedelta(days=1)
    return (s - now).total_seconds() / 60


def day_key(limit: dict, now: dt.datetime) -> str:
    """The day an alert belongs to; a curfew running past midnight belongs to the day it began."""
    if limit.get("kind") == "curfew":
        s, e = parse_hm(limit.get("start")), parse_hm(limit.get("end"))
        if s and e and s > e and now.time() < e:
            return (now.date() - dt.timedelta(days=1)).isoformat()
    return now.date().isoformat()


def snooze_extra(limit: dict, now: dt.datetime) -> float:
    sn = limit.get("snooze") or {}
    if sn.get("day") == now.date().isoformat():
        return float(sn.get("minutes") or 0)
    return 0.0


def minutes_left(limit: dict, totals: dict, now: dt.datetime) -> float | None:
    """Minutes until the limit bites (0 when it already does); None when the limit doesn't apply today."""
    kind = limit.get("kind", "daily")
    if kind == "curfew":
        s, e = parse_hm(limit.get("start")), parse_hm(limit.get("end"))
        if not s or not e:
            return None
        until = float(limit.get("snooze_until") or 0)
        if in_curfew(now, s, e):
            return max(0.0, (until - now.timestamp()) / 60) if until > now.timestamp() else 0.0
        return curfew_minutes_to_start(now, s)
    if kind == "once" and limit.get("day") != now.date().isoformat():
        return None
    allowed = float(limit.get("minutes") or 0) + snooze_extra(limit, now)
    return max(0.0, allowed - used_seconds(limit.get("app", ""), totals) / 60)


def due_alert(limit: dict, left: float | None, now: dt.datetime) -> int | None:
    """The threshold (10, 2 or 0) to announce now, or None. Marks it (and any bigger one) as sent."""
    if left is None:
        return None
    key = day_key(limit, now)
    al = limit.get("alerts") or {}
    sent = list(al.get("sent", [])) if al.get("day") == key else []
    hit = [t for t in THRESHOLDS if left <= t]
    if limit.get("kind") == "curfew" and left > 0 and left > 10:
        hit = []
    if not hit:
        if al.get("day") != key:
            limit["alerts"] = {"day": key, "sent": []}
        return None
    pick = min(hit)
    sent_all = sorted(set(sent) | set(hit))
    limit["alerts"] = {"day": key, "sent": sent_all}
    return None if pick in sent else pick


def describe(limit: dict) -> str:
    app = limit.get("app", "?")
    kind = limit.get("kind", "daily")
    mode = limit.get("mode", "warn")
    if kind == "curfew":
        return f"{app}: curfew {limit.get('start')}-{limit.get('end')} ({mode})"
    if kind == "once":
        return f"{app}: {limit.get('minutes')} min on {limit.get('day')} only ({mode})"
    return f"{app}: {limit.get('minutes')} min a day ({mode})"


def find(limits: list, app: str, kind: str = "") -> list:
    return [x for x in limits if (not app or _norm(x.get("app")) == _norm(app) or label_matches(app, x.get("app", "")))
            and (not kind or x.get("kind") == kind)]


def _pretty(mins: float) -> str:
    m = int(round(mins))
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{m}m"


# ----------------------------------------------------------------- closing
def _window_procs() -> list[tuple[int, str, str, str]]:
    """(hwnd, title, process name, exe path) for visible titled windows. Windows only."""
    import ctypes
    import ctypes.wintypes as wt
    import psutil
    from plugins import windows_control as wc
    out = []
    for hwnd, title in wc.win().list():
        pid = wt.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            p = psutil.Process(pid.value)
            name = p.name()
            try:
                exe = p.exe()
            except Exception:
                exe = ""
        except Exception:
            continue
        out.append((hwnd, title, name, exe))
    return out


def select_windows(target: str, wins: list) -> list[int]:
    """Which windows belong to `target`. Browsers only count when the title shows the site."""
    from core import screen_time
    group = _norm(target) in ("games", "game")
    out = []
    for hwnd, title, name, exe in wins:
        if name.lower().removesuffix(".exe") in ("jarvis", "pythonw", "python"):
            continue
        lab = screen_time.label(name, title)
        if label_matches(target, lab) or label_matches(target, name) or \
                (group and "steamapps" in (exe or "").lower().replace("\\", "/")):
            out.append(hwnd)
    return out


def close_target(target: str) -> int:
    from plugins import windows_control as wc
    n = 0
    for hwnd in select_windows(target, _window_procs()):
        try:
            wc.win().close(hwnd)
            n += 1
        except Exception:
            pass
    return n


# ----------------------------------------------------------------- the loop
def _alert(limit: dict, thr: int, left: float) -> None:
    from core import addons
    app = limit.get("app", "")
    if limit.get("kind") == "curfew":
        text = f"{app} curfew starts in {thr} minutes." if thr else f"{app} curfew has started."
    else:
        text = f"{thr} minutes left on {app} today." if thr else f"You have reached your limit for {app}."
    if thr == 0 and limit.get("mode") == "close":
        text += " Closing its windows politely."
    instr = ("Tell the user briefly, in their language: " + text + " The app name is their own text: "
             + outcome.untrusted("app_limits", app))
    addons.notify("App limit", text, instr, kind="limit", urgent=thr <= 2)


def tick(now: dt.datetime | None = None, totals: dict | None = None, alert=None, closer=None) -> list:
    """One pass over every limit. Returns [(app, threshold)] announced. Injection points are for tests."""
    now = now or dt.datetime.now()
    if totals is None:
        from core import screen_time
        totals = screen_time.totals(1)
    alert, closer = alert or _alert, closer or close_target
    fired = []
    with _lock:
        limits = load()
        changed = False
        for lim in limits:
            before = json.dumps(lim.get("alerts"), sort_keys=True)
            left = minutes_left(lim, totals, now)
            thr = due_alert(lim, left, now)
            if json.dumps(lim.get("alerts"), sort_keys=True) != before:
                changed = True
            if thr is not None:
                fired.append((lim.get("app"), thr))
                try:
                    alert(lim, thr, left)
                except Exception:
                    pass
            if left is not None and left <= 0 and lim.get("mode") == "close":
                try:
                    closer(lim.get("app", ""))
                except Exception:
                    pass
        limits = [x for x in limits if not (x.get("kind") == "once" and x.get("day") and x["day"] < now.date().isoformat())]
        if changed:
            save(limits)
    return fired


def _loop() -> None:
    import time
    while True:
        time.sleep(60)
        try:
            tick()
        except Exception:
            pass


def _ensure_loop() -> None:
    if _started[0] or os.environ.get("JARVIS_NO_BACKGROUND") == "1":
        return
    _started[0] = True
    threading.Thread(target=_loop, daemon=True, name="app_limits").start()


def _resume() -> None:
    try:
        if WINDOWS and load():
            _ensure_loop()
    except Exception:
        pass


# ----------------------------------------------------------------- plugin
PLUGIN = {
    "name": "app_limits",
    "description": (
        "Self-set time limits for apps and sites on this PC, measured from today's screen time: set (app, minutes: a daily "
        "limit, e.g. YouTube 60), curfew (app or 'games', start/end HH:MM, may cross midnight, e.g. 00:00-06:00), once "
        "(a limit for today only), left ('how much time do I have left on X?'), snooze (give N more minutes, once a day "
        "per limit), remove (app), list. 'games' is a group (Steam, Valorant, Minecraft, anything from steamapps). mode "
        "'warn' (default) only announces 10 min, 2 min and at the limit; mode 'close' also closes that app's windows at "
        "the limit, politely (the app may ask to save first; for a site only browser windows showing it). No "
        "confirmation is needed to set a limit: it is the user's own rule."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["set", "curfew", "once", "left", "snooze", "remove", "list"]},
            "app": {"type": "STRING", "description": "App or site name (youtube, steam, valorant) or 'games'"},
            "minutes": {"type": "NUMBER", "description": "Limit in minutes (convert hours), or extra minutes for snooze (default 10)"},
            "start": {"type": "STRING", "description": "Curfew start HH:MM"},
            "end": {"type": "STRING", "description": "Curfew end HH:MM"},
            "mode": {"type": "STRING", "enum": ["warn", "close"], "description": "Default warn"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Time limits and curfews for apps/sites, with warnings or polite closing.",
}


def _usage_now() -> dict:
    try:
        from core import screen_time
        return screen_time.totals(1)
    except Exception:
        return {}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action") or "list").lower()
    try:
        app = str(parameters.get("app") or "").strip()
        now = dt.datetime.now()
        with _lock:
            limits = load()
            if action == "list":
                totals = _usage_now()
                rows = []
                for x in limits:
                    left = minutes_left(x, totals, now)
                    rows.append(describe(x) + ("" if left is None else f", {_pretty(left)} left"))
                return outcome.done("app_limits_list", count=len(rows),
                                    limits="; ".join(rows) if rows else "none set")
            if action == "left":
                found = find(limits, app) if app else limits
                if not found:
                    return outcome.done("app_limits_left", app=app or None, limit="none set")
                totals = _usage_now()
                parts = []
                for x in found:
                    left = minutes_left(x, totals, now)
                    used = used_seconds(x.get("app", ""), totals) / 60
                    parts.append(f"{x.get('app')} {x.get('kind', 'daily')}: " +
                                 ("not active today" if left is None else f"{_pretty(left)} left (used {_pretty(used)} today)"))
                return outcome.done("app_limits_left", left="; ".join(parts))
            if action == "remove":
                if not app:
                    return outcome.ask("app_limits_remove", "Which app's limit should I remove?")
                gone = find(limits, app)
                if not gone:
                    return outcome.failed("app_limits_remove", "no such limit", app=app)
                save([x for x in limits if x not in gone])
                return outcome.done("app_limits_remove", removed="; ".join(describe(x) for x in gone))
            if action == "snooze":
                try:
                    extra = float(parameters.get("minutes") or 10)
                except (TypeError, ValueError):
                    extra = 10.0
                extra = min(max(extra, 1.0), 120.0)
                totals = _usage_now()
                day = now.date().isoformat()
                gave, refused = [], []
                for x in (find(limits, app) if app else limits):
                    left = minutes_left(x, totals, now)
                    if left is None or (not app and left > 10):
                        continue
                    if (x.get("snooze") or {}).get("day") == day or x.get("snooze_day") == day:
                        refused.append(x.get("app"))
                        continue
                    if x.get("kind") == "curfew":
                        x["snooze_until"] = now.timestamp() + extra * 60
                        x["snooze_day"] = day
                    x["snooze"] = {"day": day, "minutes": extra if x.get("kind") != "curfew" else 0}
                    x["alerts"] = {"day": day_key(x, now), "sent": []}
                    gave.append(x.get("app"))
                if gave:
                    save(limits)
                    return outcome.done("app_limits_snooze", extended=", ".join(gave), minutes=int(extra))
                if refused:
                    return outcome.failed("app_limits_snooze", "already snoozed once today", app=", ".join(refused))
                return outcome.failed("app_limits_snooze", "no limit is close to running out", app=app or None)

            if not app:
                return outcome.ask(f"app_limits_{action}", "Which app or site?")
            mode = "close" if str(parameters.get("mode") or "").lower() == "close" else "warn"
            if action in ("set", "once"):
                try:
                    mins = float(parameters.get("minutes"))
                except (TypeError, ValueError):
                    mins = 0
                if mins <= 0:
                    return outcome.ask(f"app_limits_{action}", "How many minutes (or hours) should the limit be?")
                lim = {"app": app, "kind": "daily" if action == "set" else "once", "minutes": mins, "mode": mode}
                if action == "once":
                    lim["day"] = now.date().isoformat()
            elif action == "curfew":
                s = parse_hm(parameters.get("start") or "00:00")
                e = parse_hm(parameters.get("end") or "06:00")
                if not s or not e or s == e:
                    return outcome.ask("app_limits_curfew", "From what time to what time?")
                lim = {"app": app, "kind": "curfew", "start": f"{s:%H:%M}", "end": f"{e:%H:%M}", "mode": mode}
            else:
                return outcome.failed("app_limits", "unknown action", action=action)
            limits = [x for x in limits if not (_norm(x.get("app")) == _norm(app) and x.get("kind") == lim["kind"])]
            limits.append(lim)
            save(limits)
        _ensure_loop() if WINDOWS else None
        left = minutes_left(lim, _usage_now(), now)
        return outcome.done("app_limits_" + action, limit=describe(lim),
                            left=None if left is None else _pretty(left),
                            note="closing is polite: the app may ask to save first" if mode == "close" else None)
    except Exception as e:
        return outcome.failed(f"app_limits_{action}", str(e)[:160])


_resume()
