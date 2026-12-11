"""
plugins/habits.py — daily habits: done / not done, or a count with a daily target.

    "Track meditation every day, remind me at 21:00"   action=add habit=meditation remind=21:00
    "I want to drink 8 glasses of water a day"         action=add habit=water target=8 unit=glasses
    "Reading on Mon Wed Fri"                           action=add habit=reading schedule="Mon Wed Fri"
    "I meditated"                                      action=check habit=meditation
    "Drank 3 glasses of water"                         action=check habit=water amount=3
    "Mark reading done for yesterday"                  action=check habit=reading date=yesterday
    "Undo that"                                        action=undo
    "How are my habits?"                               action=status
    "Stop tracking water"                              action=remove habit=water

Different from plugins/practice_log.py, which logs timed SESSIONS (minutes,
distance) with weekly targets. A habit is a daily yes/no — or a daily count —
on the days it is scheduled, and its streak counts only those days: a Mon/Wed/
Fri habit done on all three is a 3-day streak, and the empty Tuesday between
does not break it.

Kept in "JARVIS Life/Habits.json" beside the life profile (synced). Which
reminders already went off today is kept on this computer only
(memory/habit_reminders.json), so two PCs each remind at most once — and the
reminder never fires once the habit is done, wherever it was ticked off.
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import re
import threading
import time
from pathlib import Path

from core import addons, outcome
from plugins import _life_store as store

FILE = "Habits.json"
EMPTY = {"habits": {}, "log": {}, "undo": []}
REMIND_WINDOW = dt.timedelta(hours=2)   # a reminder missed by more than this (PC asleep) is skipped
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_ALL = list(range(7))
_fired_lock = threading.Lock()


def _today() -> dt.date:
    return dt.date.today()


# ─────────────────────────────────────────────────────────────────────────────
#  Parsing
# ─────────────────────────────────────────────────────────────────────────────
def parse_schedule(text) -> list[int] | None:
    """'every day' / 'daily' / '' → all days; 'weekdays'; 'weekends'; 'Mon Wed Fri' → [0, 2, 4].
    None when nothing in it is recognisable."""
    s = str(text or "").strip().lower()
    if not s or re.search(r"\b(every ?day|daily|each day|all days|7 days)\b", s):
        return list(_ALL)
    days: set[int] = set()
    if re.search(r"\bweekdays?\b|\bwork ?days?\b|mon(day)?\s*(-|to|through)\s*fri(day)?", s):
        days |= {0, 1, 2, 3, 4}
    if re.search(r"\bweekends?\b", s):
        days |= {5, 6}
    for word in re.findall(r"[a-z]+", s):
        if word in ("weekday", "weekdays", "weekend", "weekends"):
            continue
        for i, d in enumerate(_DAYS):
            if word.startswith(d) or (d == "tue" and word.startswith("tu")) or (d == "thu" and word == "thur"):
                days.add(i)
    return sorted(days) or None


def schedule_text(days: list[int]) -> str:
    ds = sorted(set(days or _ALL))
    if ds == _ALL:
        return "every day"
    if ds == [0, 1, 2, 3, 4]:
        return "weekdays"
    if ds == [5, 6]:
        return "weekends"
    return " ".join(_DAYS[d].capitalize() for d in ds)


def parse_time(text) -> str | None:
    """'21:00', '9pm', '7:30 am' → 'HH:MM'; None when not a time."""
    s = str(text or "").strip().lower()
    m = re.match(r"^(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?$", s)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def parse_date(text, today: dt.date | None = None) -> dt.date | None:
    """'' / 'today' → today; 'yesterday'; 'YYYY-MM-DD'; a weekday name → the most recent one (not today).
    None when unrecognised."""
    today = today or _today()
    s = str(text or "").strip().lower()
    if s in ("", "today", "now", "tonight", "this morning"):
        return today
    if s in ("yesterday", "last night"):
        return today - dt.timedelta(days=1)
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        try:
            return dt.date.fromisoformat(s[:10])
        except ValueError:
            return None
    m = re.match(r"^(\d+) days? ago$", s)
    if m:
        return today - dt.timedelta(days=int(m.group(1)))
    s = re.sub(r"^(last|on)\s+", "", s)
    for i, d in enumerate(_DAYS):
        if s.startswith(d):
            back = (today.weekday() - i) % 7 or 7
            return today - dt.timedelta(days=back)
    return None


def _clean(name) -> str:
    n = re.sub(r"\s+", " ", str(name or "").strip().lower())
    n = re.sub(r"^(my|the|some|a|an|to)\s+", "", n)
    return n.strip(" .!?")[:40]


def split_count(text) -> tuple[str, int, str]:
    """'8 glasses of water' → ('water', 8, 'glasses'); 'meditation' → ('meditation', 0, '')."""
    s = _clean(text)
    m = re.match(r"^(\d+)\s+([a-z]+)\s+of\s+(.+)$", s)
    if m:
        return _clean(m.group(3)), int(m.group(1)), m.group(2)
    return s, 0, ""


def match(name, habits: dict) -> tuple[str | None, list[str]]:
    """The habit the user means: exact, same stem ('meditated' → 'meditation'), contained, or close.
    Returns (name, []) or (None, candidates) — candidates empty when nothing is close."""
    n = _clean(name)
    n = split_count(n)[0] if re.match(r"^\d+\s", n) else n
    if not n:
        return None, []
    known = list(habits)
    if n in habits:
        return n, []
    stem = n[:5]
    hits = [k for k in known if len(stem) >= 4 and k.startswith(stem)] if len(n) >= 5 else []
    if not hits:
        hits = [k for k in known if (len(n) >= 3 and n in k) or (len(k) >= 3 and k in n)]
    if not hits:
        hits = difflib.get_close_matches(n, known, n=3, cutoff=0.75)
    hits = list(dict.fromkeys(hits))
    if len(hits) == 1:
        return hits[0], []
    return None, hits


# ─────────────────────────────────────────────────────────────────────────────
#  Pure maths on a habit and its log
# ─────────────────────────────────────────────────────────────────────────────
def target(h: dict) -> int:
    return max(1, int(h.get("target") or 1)) if h.get("kind") == "count" else 1


def is_scheduled(h: dict, day: dt.date) -> bool:
    return day.weekday() in (h.get("days") or _ALL)


def is_done(h: dict, entries: dict, day: dt.date) -> bool:
    return float(entries.get(day.isoformat(), 0) or 0) >= target(h)


def _start(h: dict, entries: dict, today: dt.date) -> dt.date:
    """First day the habit counts from: its creation, or an earlier backdated check-in."""
    days = [h.get("created", today.isoformat())] + list(entries)
    try:
        return min(dt.date.fromisoformat(d[:10]) for d in days)
    except ValueError:
        return today


def streaks(h: dict, entries: dict, today: dt.date | None = None) -> tuple[int, int]:
    """(current, best) runs of done SCHEDULED days. Unscheduled days are skipped, never break
    a run. Today not done yet doesn't break the current streak — the day isn't over."""
    today = today or _today()
    start = _start(h, entries, today)
    best = run = 0
    d = start
    while d <= today:
        if is_scheduled(h, d):
            if is_done(h, entries, d):
                run += 1
                best = max(best, run)
            elif d != today:
                run = 0
        d += dt.timedelta(days=1)
    return run, best


def completion(h: dict, entries: dict, days: int, today: dt.date | None = None) -> float | None:
    """Share of scheduled days done in the last `days` days (today counted only once done).
    None when no scheduled day fell in the window."""
    today = today or _today()
    start = max(today - dt.timedelta(days=days - 1), _start(h, entries, today))
    due = done = 0
    d = start
    while d <= today:
        if is_scheduled(h, d):
            ok = is_done(h, entries, d)
            if d != today or ok:
                due += 1
                done += ok
        d += dt.timedelta(days=1)
    return done / due if due else None


def due_reminders(habits: dict, log: dict, fired: dict, now: dt.datetime) -> list[str]:
    """Habits to remind about right now: scheduled today, reminder time reached within the last
    REMIND_WINDOW, not done yet, and not already reminded today."""
    today = now.date()
    out = []
    for name, h in habits.items():
        t = parse_time(h.get("remind"))
        if not t or not is_scheduled(h, today) or fired.get(name) == today.isoformat():
            continue
        at = dt.datetime.combine(today, dt.time(int(t[:2]), int(t[3:])))
        if not (at <= now < at + REMIND_WINDOW):
            continue
        if is_done(h, log.get(name, {}), today):
            continue
        out.append(name)
    return out


def _fmt_count(v: float) -> str:
    return f"{v:g}"


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{round(x * 100)}%"


def status_text(data: dict, today: dt.date | None = None) -> str:
    today = today or _today()
    habits, log = data["habits"], data["log"]
    if not habits:
        return "No habits yet."
    on, off = [], []
    for name in sorted(habits):
        h, e = habits[name], log.get(name, {})
        cur, best = streaks(h, e, today)
        stats = (f"streak {cur} (best {best}) · 7 days {_pct(completion(h, e, 7, today))}"
                 f" · 30 days {_pct(completion(h, e, 30, today))}")
        if is_scheduled(h, today):
            mark = "✓" if is_done(h, e, today) else "○"
            label = name
            if h.get("kind") == "count":
                got = float(e.get(today.isoformat(), 0) or 0)
                label += f" {_fmt_count(got)}/{target(h)}" + (f" {h['unit']}" if h.get("unit") else "")
            on.append(f"{mark} {label}\n    {stats}")
        else:
            off.append(f"· {name} ({schedule_text(h.get('days'))})\n    {stats}")
    done_n = sum(1 for n in habits if is_scheduled(habits[n], today) and is_done(habits[n], log.get(n, {}), today))
    lines = [f"TODAY — {today.strftime('%a %d %b')} · {done_n}/{len(on)} done", *on]
    if off:
        lines += ["", "Not scheduled today", *off]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
#  Changes
# ─────────────────────────────────────────────────────────────────────────────
def check_in(name: str, amount=None, date: str = "", done=None, today: dt.date | None = None) -> dict:
    """Record a check-in. For a count habit `amount` is ADDED; `done` (or no amount) fills it up
    to the target. Raises ValueError with a sentence the user can act on."""
    today = today or _today()
    day = parse_date(date, today)
    if day is None:
        raise ValueError(f"I didn't understand the day '{date}'")
    if day > today:
        raise ValueError("that day hasn't happened yet")
    with store.lock():
        data = store.load(FILE, EMPTY)
        hit, cands = match(name, data["habits"])
        if not hit:
            raise LookupError(", ".join(cands))
        h = data["habits"][hit]
        entries = data["log"].setdefault(hit, {})
        key = day.isoformat()
        prev = entries.get(key)
        cur = float(prev or 0)
        try:
            amt = float(str(amount).replace(",", ".")) if amount not in (None, "") else None
        except ValueError:
            raise ValueError(f"'{amount}' isn't a number I can add") from None
        if h.get("kind") == "count" and amt is not None and done is not True:
            new = max(0.0, cur + amt)
        else:  # "done": a yes/no habit is ticked; a count habit is filled up to its target
            new = max(cur, float(target(h)))
        if new <= 0:
            entries.pop(key, None)
        else:
            entries[key] = int(new) if new == int(new) else round(new, 2)
        data["undo"].append({"habit": hit, "date": key, "prev": prev})
        data["undo"] = data["undo"][-200:]
        store.save(FILE, data)
    return {"habit": hit, "date": key, "value": entries.get(key, 0), "data": data}


def undo() -> dict | None:
    with store.lock():
        data = store.load(FILE, EMPTY)
        while data["undo"]:
            u = data["undo"].pop()
            if u.get("habit") not in data["habits"]:
                continue  # habit was removed since
            entries = data["log"].setdefault(u["habit"], {})
            if u.get("prev") in (None, 0):
                entries.pop(u["date"], None)
            else:
                entries[u["date"]] = u["prev"]
            store.save(FILE, data)
            return u
        store.save(FILE, data)
    return None


def briefing_lines(today: dt.date | None = None) -> list[str]:
    """At most one line: how many habits are due today, and the longest live streak (3+)."""
    today = today or _today()
    try:
        data = store.load(FILE, EMPTY)
    except Exception:
        return []
    habits, log = data["habits"], data["log"]
    if not habits:
        return []
    due = [n for n, h in habits.items() if is_scheduled(h, today) and not is_done(h, log.get(n, {}), today)]
    best_name, best = "", 0
    for n, h in habits.items():
        cur = streaks(h, log.get(n, {}), today)[0]
        if cur > best:
            best_name, best = n, cur
    bits = [f"{len(due)} today"] if due else []
    if best >= 3:
        bits.append(f"{best_name} streak {best} days")
    return [f"Habits: {' · '.join(bits)}"] if bits else []


# ─────────────────────────────────────────────────────────────────────────────
#  Reminders (this computer only)
# ─────────────────────────────────────────────────────────────────────────────
def _fired_path() -> Path:
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "habit_reminders.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "habit_reminders.json"


def _load_fired() -> dict:
    try:
        d = json.loads(_fired_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_fired(fired: dict) -> None:
    p = _fired_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(fired, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _tick(now: dt.datetime | None = None) -> list[str]:
    now = now or dt.datetime.now()
    data = store.load(FILE, EMPTY)
    if not any(h.get("remind") for h in data["habits"].values()):
        return []
    with _fired_lock:
        fired = _load_fired()
        names = due_reminders(data["habits"], data["log"], fired, now)
        if not names:
            return []
        today = now.date().isoformat()
        fired = {k: v for k, v in fired.items() if v == today and k in data["habits"]}
        fired.update({n: today for n in names})
        _save_fired(fired)
    for n in names:
        h = data["habits"][n]
        left = ""
        if h.get("kind") == "count":
            got = float(data["log"].get(n, {}).get(now.date().isoformat(), 0) or 0)
            left = f" ({_fmt_count(got)}/{target(h)}{' ' + h['unit'] if h.get('unit') else ''} so far)"
        cur = streaks(h, data["log"].get(n, {}), now.date())[0]
        streak_bit = f" Current streak: {cur} days." if cur >= 2 else ""
        addons.notify(f"Habit: {n}", f"Not done yet today{left}.{streak_bit}",
                      f"[SYSTEM] Habit reminder. The user's habit {outcome.untrusted('habit', n)} is not done yet "
                      f"today{left}.{streak_bit} Remind them in one short, friendly sentence.")
    return names


def _loop() -> None:
    time.sleep(30)
    while True:
        try:
            _tick()
        except Exception as e:
            print(f"[habits] {e}")
        time.sleep(60)


PLUGIN = {
    "name": "habits",
    "description": (
        "Daily habits tracker: yes/no habits (meditate, read, floss) or a daily count with a target "
        "('8 glasses of water'), each on a schedule (every day, weekdays, or days like 'Mon Wed Fri') with an "
        "optional reminder time. Use when the user adds a habit ('track meditation every day, remind me at 9pm'), "
        "says they did one ('I meditated', 'drank 3 glasses of water', 'mark reading done for yesterday'), wants "
        "to undo that, or asks about their habits, checklist or habit streaks. For timed practice or training "
        "SESSIONS with minutes or distance ('30 minutes of guitar', 'swam 2 km') use practice_log instead; for "
        "one-off tasks use the to-do list."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "check (default: did a habit) | add | remove | undo | status"},
            "habit": {"type": "STRING", "description": "Habit name, e.g. meditation, water, reading"},
            "amount": {"type": "NUMBER", "description": "For check on a count habit: how many to add (3 glasses)"},
            "date": {"type": "STRING", "description": "For check: 'yesterday', a weekday or YYYY-MM-DD when not today"},
            "target": {"type": "INTEGER", "description": "For add: daily target for a count habit (8 glasses); omit for yes/no"},
            "unit": {"type": "STRING", "description": "For add: unit of the count (glasses, pages, pushups)"},
            "schedule": {"type": "STRING", "description": "For add: 'every day' (default), 'weekdays', or days like 'Mon Wed Fri'"},
            "remind": {"type": "STRING", "description": "For add: reminder time 'HH:MM' (24h) or '9pm'; 'none' removes it"},
        },
        "required": [],
    },
}


def _ask_which(action: str, habit: str, cands: list[str], data: dict) -> str:
    if cands:
        return outcome.ask(action, f"Which habit did you mean: {', '.join(cands)}?")
    names = ", ".join(sorted(data["habits"])) or "none yet"
    return outcome.failed(action, f"no habit called '{_clean(habit)}'", habits=names)


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "check").lower().strip()
    action = {"done": "check", "log": "check", "checkin": "check", "check_in": "check", "list": "status",
              "show": "status", "create": "add", "new": "add", "delete": "remove", "stop": "remove"}.get(action, action)
    habit = str(p.get("habit") or "").strip()
    try:
        if action == "add":
            name, n, unit = split_count(habit)
            if not name:
                return outcome.ask("add habit", "What habit should I track?")
            tgt = int(float(p.get("target") or n or 0))
            unit = str(p.get("unit") or unit or "").strip().lower()[:16]
            days = parse_schedule(p.get("schedule"))
            if days is None:
                return outcome.ask("add habit", "Which days? Every day, weekdays, or days like Mon Wed Fri.")
            rem_raw = str(p.get("remind") or "").strip().lower()
            remind = None
            if rem_raw and rem_raw not in ("none", "no", "off"):
                remind = parse_time(rem_raw)
                if remind is None:
                    return outcome.ask("add habit", "What time should I remind you? Like 21:00 or 9pm.")
            with store.lock():
                data = store.load(FILE, EMPTY)
                old = data["habits"].get(name, {})
                h = {"kind": "count" if tgt > 1 else "check", "target": tgt if tgt > 1 else 1, "unit": unit,
                     "days": days if p.get("schedule") or not old else old.get("days", _ALL),
                     "remind": remind if p.get("remind") is not None or not old else old.get("remind"),
                     "created": old.get("created", _today().isoformat())}
                data["habits"][name] = h
                data["log"].setdefault(name, {})
                store.save(FILE, data)
            store.show(player, "HABITS", status_text(data))
            return outcome.done("updated habit" if old else "added habit", habit=name,
                               goal=f"{h['target']} {unit}".strip() if h["kind"] == "count" else "done/not done",
                               schedule=schedule_text(h["days"]), reminder=h["remind"] or "none")

        if action == "remove":
            with store.lock():
                data = store.load(FILE, EMPTY)
                hit, cands = match(habit, data["habits"])
                if not hit:
                    return _ask_which("remove habit", habit, cands, data)
                data["habits"].pop(hit, None)
                data["log"].pop(hit, None)
                store.save(FILE, data)
            return outcome.done("removed habit", habit=hit)

        if action == "undo":
            u = undo()
            if not u:
                return outcome.failed("undo habit check-in", "there is no check-in to undo")
            data = store.load(FILE, EMPTY)
            store.show(player, "HABITS", status_text(data))
            return outcome.done("undid habit check-in", habit=u["habit"], date=u["date"],
                                now=data["log"].get(u["habit"], {}).get(u["date"], 0))

        if action == "check":
            if not habit:
                return outcome.ask("habit check-in", "Which habit did you do?")
            try:
                r = check_in(habit, p.get("amount"), str(p.get("date") or ""),
                             done=True if p.get("amount") in (None, "") else None)
            except LookupError as e:
                return _ask_which("habit check-in", habit, [c for c in str(e).split(", ") if c],
                                  store.load(FILE, EMPTY))
            data, name = r["data"], r["habit"]
            h, e = data["habits"][name], data["log"].get(name, {})
            day = dt.date.fromisoformat(r["date"])
            cur, best = streaks(h, e, _today())
            prog = (f"{_fmt_count(float(r['value']))}/{target(h)}" + (f" {h['unit']}" if h.get("unit") else "")
                    if h.get("kind") == "count" else ("done" if r["value"] else "not done"))
            store.show(player, "HABITS", status_text(data))
            return outcome.done("habit check-in", habit=name, day=r["date"], progress=prog,
                                complete=is_done(h, e, day), streak_days=cur, best_streak=best,
                                scheduled_that_day=is_scheduled(h, day))

        if action != "status":
            return outcome.failed("habits", f"unknown action '{action}'",
                                  valid="check, add, remove, undo, status")
        data = store.load(FILE, EMPTY)
        if habit:
            hit, cands = match(habit, data["habits"])
            if not hit:
                return _ask_which("habit status", habit, cands, data)
            h, e = data["habits"][hit], data["log"].get(hit, {})
            cur, best = streaks(h, e)
            return outcome.done("habit status", habit=hit, done_today=is_done(h, e, _today()),
                                scheduled_today=is_scheduled(h, _today()), streak_days=cur, best_streak=best,
                                last_7_days=_pct(completion(h, e, 7)), last_30_days=_pct(completion(h, e, 30)),
                                schedule=schedule_text(h.get("days")))
        text = status_text(data)
        store.show(player, "HABITS", text)
        return outcome.done("habit status", report=text)
    except ValueError as e:
        return outcome.failed(f"habits {action}", str(e))
    except Exception as e:
        return outcome.failed(f"habits {action}", str(e)[:160])


threading.Thread(target=_loop, name="habits", daemon=True).start()
