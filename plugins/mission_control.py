"""
plugins/mission_control.py — missions: a goal JARVIS breaks down, works on and sees through.

    "Jarvis, new mission: be ready for the Tokyo conference by the 20th"
    "Mission status" / "how's Operation Kestrel going?" / "what are my missions?"
    "Mark 'book flights' done" / "add 'renew passport' to the Tokyo mission"
    "Abort the Tokyo mission" / "debrief"

Protocols (plugins/protocols.py) are fixed steps run now. A mission is a goal with a
date: the model breaks it into 3-7 objectives and tags each as JARVIS's (research,
comparing options, drafting — work the background agents can do) or Yugam's (book,
buy, decide, go somewhere). JARVIS starts its own objectives as background agent
tasks (core/tasks, at most two at a time, research tools only), marks them done when
the report is in and says so, and nudges about Yugam's objectives that are due soon
or have stalled — once a day at most, through core.addons.notify, which keeps quiet
when the user is busy or away.

Stored in "JARVIS Life/Missions.json" so both PCs and the phone see it; the phone
HUD's "Active missions" panel shows one line per mission (mission_line()).
"""
from __future__ import annotations

import datetime as dt
import random
import re
import threading
import time
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Missions.json"
EMPTY = {"missions": []}
NAMESPACE = "mission_control"
MAX_AGENTS = 2
STALL_DAYS = 2
_lock = threading.RLock()

CODENAMES = ["Kestrel", "Halcyon", "Meridian", "Basalt", "Lodestar", "Cobalt", "Juniper", "Vantage",
             "Aurora", "Sentinel", "Tempest", "Quillon", "Solstice", "Harrier", "Obsidian", "Zephyr",
             "Ironclad", "Polaris", "Monsoon", "Cinder"]


# ── Injectable environment (tests replace these) ──────────────────────────────

def _now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def _model_plan(goal: str, deadline: str, today: dt.date) -> dict | None:
    try:
        from core import gemini
        prompt = (
            "You are JARVIS planning a personal mission for Yugam. Break the goal into 3 to 7 concrete "
            f"objectives in a sensible order. Today is {today:%A %Y-%m-%d}."
            + (f" The mission is due {deadline}." if deadline else "")
            + " For each objective say who does it: \"jarvis\" ONLY for work a research assistant with web "
            "search and page reading can finish alone (research, compare options, find prices, summarise "
            "rules, draft a checklist or a message for review); \"you\" for anything that needs Yugam "
            "(booking, paying, deciding, sending, going somewhere, signing). Give each a due date "
            "(YYYY-MM-DD) before the mission date when one is known, else \"\". Also give a two-word "
            "codename starting with \"Operation\". Reply with JSON only: "
            '{"codename": "Operation X", "objectives": [{"text": "...", "who": "jarvis|you", '
            '"due": "YYYY-MM-DD or empty", "brief": "for jarvis objectives: the full research task"}]}\n'
            + outcome.untrusted("mission goal", goal))
        return gemini.as_json(prompt, tier=gemini.SMART)
    except Exception as e:
        print(f"[mission_control] plan: {e}")
        return None


def _engine():
    from core.tasks import desktop
    return desktop.ensure(None)


def _start_agent(task: str, title: str) -> str:
    """Start a background research task; returns its id ('' when it could not start)."""
    try:
        t = _engine().start(task, agent="researcher", deliver="silent", origin="mission", title=title)
        return str(t.get("id") or "")
    except Exception as e:
        print(f"[mission_control] agent: {e}")
        return ""


def _task(tid: str) -> dict | None:
    try:
        return _engine().get(tid)
    except Exception:
        return None


def _notify(title: str, text: str, instruction: str) -> str:
    try:
        from core import addons
        return addons.notify(title, text, instruction, kind="mission")
    except Exception:
        return ""


def _run_here() -> bool:
    try:
        from plugins import agent_watch
        return bool(agent_watch._cfg()["run_here"])
    except Exception:
        return True


def _auto_start() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        v = get_plugin_setting(NAMESPACE, "auto_start", True)
        return str(v).lower() not in ("false", "0", "no", "off")
    except Exception:
        return True


# ── Store and parsing ─────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def _save(data: dict) -> None:
    store.save(FILE, data)


def _date(text: str, today: dt.date | None = None) -> dt.date | None:
    text = str(text or "").strip().lower()
    if not text:
        return None
    today = today or _now().date()
    try:
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        pass
    try:
        from plugins import errands
        return errands.parse_date(text, today)
    except Exception:
        return None


def _fallback_plan(goal: str) -> dict:
    """No model: split 'X, Y and Z' into objectives, else one objective."""
    parts = [p.strip(" .") for p in re.split(r",|;|\band then\b|\bthen\b|\band\b", goal) if len(p.strip(" .")) > 3]
    if len(parts) < 2:
        parts = [goal.strip(" .")]
    objs = []
    for p in parts[:7]:
        research = bool(re.match(r"(?i)(research|find out|look up|compare|find|check|read up|summari[sz]e)\b", p))
        objs.append({"text": p[:1].upper() + p[1:], "who": "jarvis" if research else "you", "due": "",
                     "brief": p if research else ""})
    return {"codename": "", "objectives": objs}


def _codename(data: dict) -> str:
    used = {m.get("codename", "") for m in data["missions"]}
    free = [f"Operation {c}" for c in CODENAMES if f"Operation {c}" not in used]
    return random.choice(free) if free else f"Operation {len(used) + 1}"


def _new_obj(text: str, who: str = "you", due: str = "", brief: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:6], "text": text.strip()[:160], "who": "jarvis" if who == "jarvis" else "you",
            "due": due, "brief": brief.strip()[:1500], "status": "pending", "task_id": "", "report": "",
            "touched": _now().isoformat(timespec="minutes")}


def launch(goal: str, deadline: str = "") -> dict:
    goal = str(goal or "").strip()
    if not goal:
        raise ValueError("what's the mission?")
    today = _now().date()
    due = _date(deadline, today) if deadline else None
    if deadline and not due:
        raise ValueError(f"I couldn't read the date '{deadline}'")
    plan = _model_plan(goal, due.isoformat() if due else "", today)
    if not isinstance(plan, dict) or not isinstance(plan.get("objectives"), list) or not plan["objectives"]:
        plan = _fallback_plan(goal)
    objs = []
    for o in plan["objectives"][:7]:
        if not isinstance(o, dict) or not str(o.get("text") or "").strip():
            continue
        d = _date(str(o.get("due") or ""), today)
        if d and due and d > due:
            d = due
        objs.append(_new_obj(str(o["text"]), str(o.get("who") or "you").lower(),
                             d.isoformat() if d else "", str(o.get("brief") or o["text"])))
    if not objs:
        objs = [_new_obj(goal)]
    with _lock:
        data = _load()
        name = str(plan.get("codename") or "").strip()
        if not name.lower().startswith("operation") or any(m.get("codename") == name for m in data["missions"]):
            name = _codename(data)
        m = {"id": uuid.uuid4().hex[:8], "codename": name[:40], "goal": goal[:300],
             "deadline": due.isoformat() if due else "", "status": "active",
             "created": _now().isoformat(timespec="minutes"), "finished": "", "objectives": objs,
             "log": [f"{_now():%Y-%m-%d %H:%M} launched"], "nudged": ""}
        data["missions"].append(m)
        _save(data)
    started = advance() if _auto_start() else 0
    m = find(m["id"]) or m
    m["_started"] = started
    return m


def find(query: str, data: dict | None = None, active_only: bool = False) -> dict | None:
    data = data or _load()
    q = str(query or "").strip().lower().replace("operation ", "")
    ms = [m for m in data["missions"] if not active_only or m["status"] == "active"]
    if not q:
        act = [m for m in ms if m["status"] == "active"]
        return act[-1] if len(act) == 1 else (act[-1] if act else None)
    for m in ms:
        if m["id"] == q or m["codename"].lower().replace("operation ", "") == q:
            return m
    words = set(re.findall(r"[a-z0-9]{3,}", q))
    best, score = None, 0
    for m in ms:
        hay = (m["codename"] + " " + m["goal"]).lower()
        s = sum(1 for w in words if w in hay) + (1 if m["status"] == "active" else 0)
        if s > score:
            best, score = m, s
    return best if score >= 2 or (best and len(words) == 1 and score >= 1) else None


def _progress(m: dict) -> tuple[int, int]:
    objs = m["objectives"]
    return sum(1 for o in objs if o["status"] == "done"), len(objs)


def _next_obj(m: dict) -> dict | None:
    return next((o for o in m["objectives"] if o["status"] != "done"), None)


def _match_obj(m: dict, query: str) -> dict | None:
    q = str(query or "").lower().strip()
    if not q:
        return None
    for o in m["objectives"]:
        if o["id"] == q or o["text"].lower() == q:
            return o
    words = set(re.findall(r"[a-z0-9]{3,}", q))
    scored = sorted(((sum(1 for w in words if w in o["text"].lower()), o) for o in m["objectives"]),
                    key=lambda x: -x[0])
    return scored[0][1] if scored and scored[0][0] else None


def _finish_if_done(m: dict) -> bool:
    d, n = _progress(m)
    if n and d == n and m["status"] == "active":
        m["status"] = "complete"
        m["finished"] = _now().isoformat(timespec="minutes")
        m["log"].append(f"{_now():%Y-%m-%d %H:%M} complete")
        return True
    return False


# ── The autonomous part ───────────────────────────────────────────────────────

def advance() -> int:
    """Sync JARVIS's running objectives with the task engine, then start pending ones
    (at most MAX_AGENTS running). Announces finished work. Returns how many started."""
    started = 0
    news: list[tuple[str, str, str]] = []
    with _lock:
        data = _load()
        running = 0
        for m in data["missions"]:
            if m["status"] != "active":
                continue
            for o in m["objectives"]:
                if o["who"] != "jarvis" or o["status"] != "active" or not o["task_id"]:
                    continue
                t = _task(o["task_id"])
                st = (t or {}).get("status", "missing")
                if st == "done":
                    o["status"], o["report"] = "done", str((t or {}).get("report") or "")
                    o["touched"] = _now().isoformat(timespec="minutes")
                    m["log"].append(f"{_now():%Y-%m-%d %H:%M} done: {o['text']}")
                    news.append((m["codename"], o["text"], str((t or {}).get("result") or "")[:600]))
                    _finish_if_done(m)
                elif st in ("queued", "scheduled", "running", "waiting_quota"):
                    running += 1
                else:                                  # failed / cancelled / vanished: hand it back
                    o["status"], o["task_id"] = "pending", ""
                    o["who"] = "you"
                    m["log"].append(f"{_now():%Y-%m-%d %H:%M} agent could not finish: {o['text']}")
        for m in data["missions"]:
            if m["status"] != "active":
                continue
            for o in m["objectives"]:
                if running >= MAX_AGENTS:
                    break
                if o["who"] == "jarvis" and o["status"] == "pending":
                    task = (f"Mission '{m['codename']}': {m['goal']}\nYour objective: {o['text']}\n"
                            f"{o.get('brief') or ''}\nFinish with a short, practical report Yugam can act on.")
                    tid = _start_agent(task, f"{m['codename']}: {o['text']}"[:80])
                    if tid:
                        o["status"], o["task_id"] = "active", tid
                        o["touched"] = _now().isoformat(timespec="minutes")
                        running += 1
                        started += 1
        _save(data)
    for code, text, result in news:
        _notify("MISSION UPDATE", f"{code}: {text} — done",
                "[SYSTEM] A background objective of one of Yugam's missions just finished. In one short "
                "sentence, dry JARVIS tone, tell Yugam which objective is done and offer the findings:\n"
                + outcome.untrusted("mission objective", f"{code}: {text}\nResult: {result}"))
    return started


def nudges(now: dt.datetime | None = None) -> list[tuple[dict, dict, str]]:
    """Yugam's objectives worth a word: due within a day, overdue, or untouched for STALL_DAYS.
    One per mission per day; marks the mission as nudged."""
    now = now or _now()
    out = []
    with _lock:
        data = _load()
        for m in data["missions"]:
            if m["status"] != "active" or m.get("nudged") == now.date().isoformat():
                continue
            for o in m["objectives"]:
                if o["who"] != "you" or o["status"] == "done":
                    continue
                due = _date(o.get("due", ""), now.date())
                why = ""
                if due and due < now.date():
                    why = f"overdue since {due:%d %b}"
                elif due and due <= now.date() + dt.timedelta(days=1):
                    why = "due " + ("today" if due == now.date() else "tomorrow")
                else:
                    try:
                        touched = dt.datetime.fromisoformat(o.get("touched") or m["created"])
                    except ValueError:
                        touched = now
                    if (now - touched).days >= STALL_DAYS:
                        why = f"no progress for {(now - touched).days} days"
                if why:
                    out.append((m, o, why))
                    m["nudged"] = now.date().isoformat()
                    break
        if out:
            _save(data)
    return out


def check_once() -> None:
    if not _run_here():
        return
    advance()
    h = _now().hour
    if not 9 <= h < 21:
        return
    for m, o, why in nudges():
        _notify("MISSION", f"{m['codename']}: {o['text']} ({why})",
                "[SYSTEM] One of Yugam's mission objectives needs them. In one short sentence, dry JARVIS "
                "tone, name the mission and the objective and why it needs attention now:\n"
                + outcome.untrusted("mission objective", f"{m['codename']} — {o['text']} — {why}"))


def _loop() -> None:
    time.sleep(150)
    while True:
        try:
            check_once()
        except Exception as e:
            print(f"[mission_control] {e}")
        time.sleep(600)


# ── Text for briefings, HUD and screen ────────────────────────────────────────

def _days_left(m: dict, today: dt.date) -> str:
    d = _date(m.get("deadline", ""), today)
    if not d:
        return ""
    n = (d - today).days
    return "due today" if n == 0 else f"{n} d left" if n > 0 else f"{-n} d overdue"


def mission_line(today: dt.date | None = None) -> list[str]:
    """One line per active mission for the phone HUD, at most two."""
    try:
        today = today or _now().date()
        out = []
        for m in [m for m in _load()["missions"] if m["status"] == "active"][-2:]:
            d, n = _progress(m)
            nxt = _next_obj(m)
            bits = [m["codename"].replace("Operation ", "Op "), f"{d}/{n}"]
            left = _days_left(m, today)
            if left:
                bits.append(left)
            if nxt:
                bits.append(("JARVIS: " if nxt["who"] == "jarvis" else "next: ") + nxt["text"][:40])
            out.append(" · ".join(bits))
        return out
    except Exception as e:
        print(f"[mission_control] mission_line: {e}")
        return []


def briefing_lines(today: dt.date | None = None) -> list[str]:
    try:
        today = today or _now().date()
        out = []
        for m in _load()["missions"]:
            if m["status"] != "active":
                continue
            d, n = _progress(m)
            nxt = next((o for o in m["objectives"] if o["who"] == "you" and o["status"] != "done"), None)
            out.append(f"{m['codename']} {d}/{n}" + (f", {_days_left(m, today)}" if m.get("deadline") else "")
                       + (f" — your next step: {nxt['text']}" if nxt else " — JARVIS is on the rest"))
        return out[:3]
    except Exception:
        return []


def board(m: dict, today: dt.date | None = None) -> str:
    today = today or _now().date()
    d, n = _progress(m)
    head = [f"{m['codename'].upper()} — {m['goal']}",
            f"{m['status'].upper()} · {d}/{n} objectives" + (f" · {_days_left(m, today)}" if m.get("deadline") else ""),
            ""]
    mark = {"done": "✓", "active": "✱", "pending": "○"}
    rows = []
    for o in m["objectives"]:
        who = "JARVIS" if o["who"] == "jarvis" else "YOU"
        rows.append(f"{mark.get(o['status'], '○')} [{who}] {o['text']}" + (f"  (due {o['due']})" if o.get("due") else "")
                    + (f"\n     report: {o['report']}" if o.get("report") else ""))
    return "\n".join(head + rows)


def _show(player, title: str, text: str) -> None:
    if player is None:
        return
    try:
        player.show_content(title, text)
    except Exception:
        pass


# ── Tool ──────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "mission_control",
    "description": (
        "Missions: a goal with a date that JARVIS breaks into objectives, works on in the background "
        "(research objectives run as background agents) and follows up until done. Use for 'new mission: "
        "...', 'mission status', 'how's Operation X going', 'mark <objective> done', 'add <objective> to "
        "the mission', 'abort the mission', 'debrief', 'what missions do I have'. NOT for a fixed list of "
        "actions to run right now (that is protocols), a single reminder or to-do, or one research "
        "question (start a background task for that)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["launch", "status", "list", "complete_objective",
                                                   "add_objective", "abort", "debrief"]},
            "goal": {"type": "STRING", "description": "launch: the mission goal in the user's words"},
            "deadline": {"type": "STRING", "description": "launch: when it must be done (date or phrase)"},
            "mission": {"type": "STRING", "description": "which mission (codename or words from its goal)"},
            "objective": {"type": "STRING", "description": "objective text for complete/add"},
            "who": {"type": "STRING", "enum": ["you", "jarvis"], "description": "add_objective: who does it"},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Missions: launch goal→objectives, background agents, status/complete/add/abort/debrief.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "MISSIONS",
    "fields": [
        {"key": "auto_start", "label": "Start research objectives in the background on my own",
         "type": "toggle", "default": True},
    ],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        p = parameters if isinstance(parameters, dict) else {}
        action = str(p.get("action") or "status").strip().lower()
        today = _now().date()
        if action == "launch":
            goal = str(p.get("goal") or p.get("objective") or "").strip()
            if not goal:
                return outcome.ask("mission_launch", "What's the mission, and by when?")
            m = launch(goal, str(p.get("deadline") or ""))
            _show(player, m["codename"].upper(), board(m, today))
            mine = [o["text"] for o in m["objectives"] if o["who"] == "you"]
            return outcome.done("mission_launch", codename=m["codename"], objectives=len(m["objectives"]),
                                jarvis_started=m.get("_started", 0),
                                yours="; ".join(mine[:3]) or None, deadline=m["deadline"] or None,
                                shown_on_screen=player is not None)
        data = _load()
        if action == "list":
            act = [m for m in data["missions"] if m["status"] == "active"]
            if not act:
                return outcome.done("mission_list", missions="none active",
                                    completed=sum(1 for m in data["missions"] if m["status"] == "complete"))
            _show(player, "MISSIONS", "\n\n".join(board(m, today) for m in act))
            return outcome.done("mission_list", active="; ".join(
                f"{m['codename']} {_progress(m)[0]}/{_progress(m)[1]}" for m in act))
        m = find(str(p.get("mission") or ""), data, active_only=action not in ("debrief", "status"))
        if m is None:
            return outcome.failed(f"mission_{action}", "no matching mission" if p.get("mission")
                                  else "no active mission — say 'new mission' and the goal")
        if action == "status":
            advance()
            m = find(m["id"]) or m
            _show(player, m["codename"].upper(), board(m, today))
            d, n = _progress(m)
            nxt = _next_obj(m)
            running = [o["text"] for o in m["objectives"] if o["status"] == "active"]
            return outcome.done("mission_status", codename=m["codename"], status=m["status"], progress=f"{d}/{n}",
                                time=_days_left(m, today) or None, jarvis_working_on="; ".join(running) or None,
                                next=(nxt["text"] + (" (yours)" if nxt["who"] == "you" else " (JARVIS)")) if nxt else None)
        if action in ("complete_objective", "add_objective", "abort"):
            with _lock:
                data = _load()
                m = next(x for x in data["missions"] if x["id"] == m["id"])
                if action == "abort":
                    m["status"], m["finished"] = "aborted", _now().isoformat(timespec="minutes")
                    for o in m["objectives"]:
                        if o["status"] == "active" and o["task_id"]:
                            try:
                                _engine().cancel(o["task_id"])
                            except Exception:
                                pass
                    _save(data)
                    return outcome.done("mission_abort", codename=m["codename"])
                text = str(p.get("objective") or "").strip()
                if not text:
                    return outcome.ask(f"mission_{action}", "Which objective?")
                if action == "add_objective":
                    o = _new_obj(text, str(p.get("who") or "you").lower(), brief=text)
                    m["objectives"].append(o)
                    _save(data)
                    started = advance() if o["who"] == "jarvis" and _auto_start() else 0
                    return outcome.done("mission_add_objective", codename=m["codename"], objective=o["text"],
                                        who=o["who"], started=bool(started) or None)
                o = _match_obj(m, text)
                if o is None:
                    return outcome.failed("mission_complete_objective", f"no objective matches '{text}'",
                                          objectives="; ".join(x["text"] for x in m["objectives"]))
                o["status"], o["touched"] = "done", _now().isoformat(timespec="minutes")
                m["log"].append(f"{_now():%Y-%m-%d %H:%M} done: {o['text']}")
                complete = _finish_if_done(m)
                _save(data)
                d, n = _progress(m)
                nxt = _next_obj(m)
                return outcome.done("mission_complete_objective", objective=o["text"], progress=f"{d}/{n}",
                                    mission_complete=complete or None, next=nxt["text"] if nxt else None)
        if action == "debrief":
            d, n = _progress(m)
            reports = [f"{o['text']}: {o['report']}" for o in m["objectives"] if o.get("report")]
            open_ = [o["text"] for o in m["objectives"] if o["status"] != "done"]
            _show(player, f"DEBRIEF · {m['codename'].upper()}", board(m, today) + "\n\nLog:\n" + "\n".join(m["log"][-12:]))
            return outcome.done("mission_debrief", codename=m["codename"], status=m["status"], progress=f"{d}/{n}",
                                started=m["created"], finished=m["finished"] or None,
                                reports="; ".join(reports[:4]) or None, still_open="; ".join(open_[:4]) or None)
        return outcome.failed("mission", f"unknown action {action}")
    except ValueError as e:
        return outcome.ask("mission", str(e))
    except Exception as e:
        print(f"[mission_control] {type(e).__name__}: {e}")
        return outcome.failed("mission", f"internal error: {e}")


threading.Thread(target=_loop, name="mission_control", daemon=True).start()
