"""
plugins/my_day.py — "Show me my day": everything about today on one panel, like the suit's overview.

Gathers in parallel (a few seconds at most, whatever answers in time): today's calendar, the to-do list,
the weather and when rain comes, study time so far, what Jarvis is working on, and the phone's battery.
Shows it as a TODAY panel and hands Jarvis the summary to say in two or three sentences.

It also plans the day (plugins/_day_plan.py), fitting work into the free time on your calendar:

    "Plan my day: thesis 2 hours, gym, call Mum"   action=plan tasks=…
    "Put that on my calendar"                       action=book
    "I'm behind, replan" / "I didn't do the thesis" action=replan not_done=…
    "Clear my plan"                                 action=clear
"""
from __future__ import annotations

import datetime as dt
import threading

from core import outcome


def _calendar() -> str:
    from plugins import calendar_control
    return outcome.unwrap(calendar_control.run({"action": "list", "range": "today"}))


def _todos() -> str:
    from plugins import todo_list
    return outcome.unwrap(todo_list.run({"action": "list"}))


def _weather() -> str:
    from core import weather
    place, text = weather.report("", "today")
    return f"{place}\n{text}"


def _study() -> str:
    from plugins import study_timer
    stats = study_timer._stats(1)
    total = sum(stats.values())
    return (", ".join(f"{s} {m:.0f} min" for s, m in stats.items()) + f" (total {total / 60:.1f} h)") if stats else "none yet today"


def _jobs() -> str:
    from plugins import operations
    rows = operations.listing()
    return "\n".join(rows) if rows else "nothing running"


def _phone() -> str:
    from plugins import phone_control
    r = phone_control.phone("status", {}, 6)
    return r.get("text") or "no answer"


def _plan() -> str:
    from plugins import _day_plan as dp
    now = _now()
    blocks, left = dp.load(now.date())
    return dp.render(blocks, left, now) if blocks else "not planned; say \"plan my day\""


PARTS = [("CALENDAR", _calendar), ("PLAN", _plan), ("TO-DO", _todos), ("WEATHER", _weather), ("STUDY", _study),
         ("JARVIS IS WORKING ON", _jobs), ("PHONE", _phone)]


def gather(timeout: float = 9.0) -> list[tuple[str, str]]:
    got: dict[str, str] = {}

    def one(name, fn):
        try:
            text = (fn() or "").strip()
            got[name] = "\n".join(l for l in text.splitlines() if not l.startswith("status="))[:900]
        except Exception as e:
            got[name] = f"(not available: {str(e)[:60]})"
    threads = [threading.Thread(target=one, args=p, daemon=True) for p in PARTS]
    for t in threads:
        t.start()
    import time as _t
    deadline = _t.time() + timeout                 # one shared deadline, not one per part
    for t in threads:
        t.join(max(0.0, deadline - _t.time()))
    return [(name, got.get(name, "(didn't answer in time)")) for name, _ in PARTS]


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _show(player, title: str, text: str) -> None:
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass


def _which_day(text, now: dt.datetime) -> dt.date:
    t = str(text or "").strip().lower()
    if t in ("", "today"):
        return now.date()
    if t == "tomorrow":
        return now.date() + dt.timedelta(days=1)
    return dt.date.fromisoformat(t[:10])


def _plan_day(p: dict, action: str, player) -> str:
    from plugins import _day_plan as dp
    now = _now()
    try:
        day = _which_day(p.get("day"), now)
    except ValueError:
        return outcome.ask(f"day_{action}", "Which day: today, tomorrow or a date?")
    if day < now.date():
        return outcome.failed(f"day_{action}", "that day is over")
    label = "TODAY" if day == now.date() else day.strftime("%a %d %b").upper()
    blocks, left = dp.load(day)

    if action == "book":
        if not blocks:
            return outcome.failed("day_book", "there is no plan for that day yet; plan it first")
        svc = dp._svc()
        if svc is None:
            return outcome.failed("day_book", "Google Calendar isn't connected")
        todo = [b for b in blocks if b["end"] > now and not b.get("event_id")]
        n = 0
        try:
            n = dp.book(todo, svc)
        finally:                          # keep the ids of those that did go in, even if a later one failed
            dp.save(day, blocks, left)
        if n < len(todo):
            return outcome.unverified("day_book", "Google didn't confirm every block", booked=n, planned=len(todo))
        return outcome.done("day_book", booked=n, already_there=sum(1 for b in blocks if b.get("event_id")) - n,
                            undo="say 'clear my plan'")

    if action == "clear":
        removed = 0
        if any(b.get("event_id") for b in blocks):
            svc = dp._svc()
            if svc is None:
                return outcome.failed("day_clear", "the plan is on your calendar and Google isn't connected right now")
            removed = dp.unbook(day, svc, after=now)
        dp.save(day, [], [])
        return outcome.done("day_clear", removed_from_calendar=removed,
                            note="blocks that already started, or that the user moved by hand, were left on the calendar")

    tasks_text = str(p.get("tasks") or "")
    keep: list[dict] = []
    was_booked = any(b.get("event_id") for b in blocks)
    svc = dp._svc() if was_booked else None
    if was_booked and svc is None:         # the calendar shows the old plan and couldn't be kept true
        return outcome.failed(f"day_{action}", "the old plan is on your calendar and Google isn't connected right "
                                               "now, so I left the plan as it was")
    theirs = dp.taken_over(blocks, day, svc) if was_booked else []
    blocks = [b for b in blocks if b not in theirs]
    if action == "replan":
        if not blocks and not left and not theirs:
            return outcome.failed("day_replan", "there is no plan for that day yet; plan it first")
        keep, tasks = dp.carry_over(blocks, left, now, str(p.get("not_done") or ""))
        tasks = dp.parse_tasks(tasks_text) + tasks
    else:
        keep = [b for b in blocks if b["end"] <= now]
        tasks = dp.collect(day, tasks_text)
    mine = {b["title"] for b in theirs}
    tasks = [t for t in tasks if t["title"] not in mine or t in dp.parse_tasks(tasks_text)]
    from plugins import _google_auth as gauth
    if not tasks:
        stuck = " ".join(gauth.trouble("tasks"))
        if stuck:
            return outcome.ask(f"day_{action}", f"I couldn't read your to-do list: {stuck} Or tell me what you want to get done.")
        return outcome.ask(f"day_{action}", "There's nothing due. What do you want to get done, and roughly how long "
                                            "for each?")
    slots, read = dp.free_time(day, now)
    why = "" if read else " ".join(gauth.trouble("calendar"))
    if not slots:
        return outcome.failed(f"day_{action}", "there is no free time left that day", offer="plan tomorrow instead")
    new, left = dp.build(tasks, slots)
    moved = ""
    if was_booked:
        dp.unbook(day, svc, after=now)
        try:
            dp.book(new, svc)
            moved = "calendar updated to match"
        finally:
            dp.save(day, keep + new, left)
    dp.save(day, keep + new, left)
    text = dp.render(keep + new, left, now)
    _show(player, f"PLAN — {label}", text + ("" if read else f"\n\n(Calendar not read: this ignores your events. {why})"))
    guessed = [t["title"] for t in tasks if t.get("guessed")]
    return outcome.done(
        f"day_{action}", blocks=len(new), left_out=len(left), calendar_read=read, calendar=moved or None,
        lengths_guessed=len(guessed) or None,
        note=("say the shape of the day in two or three short sentences, not every block; mention what didn't fit"
              + (" and that lengths you weren't told are guesses" if guessed else "")
              + ("" if read else "; say plainly that the calendar couldn't be read, so events may clash")
              + ("" if moved else "; then offer to put it on the calendar (action=book) and wait for a yes"))) \
        + "\n" + outcome.untrusted("plan", text)


PLUGIN = {
    "name": "my_day",
    "description": (
        "Shows the user's whole day on one panel — calendar, to-dos, weather and rain, study time so far, "
        "what Jarvis is working on, the phone's battery — and gives a short summary to say. Use for 'show me my "
        "day', 'what's my day looking like', 'today's overview'. Also PLANS the day: action=plan fits to-dos, "
        "deadlines, training and whatever they name into their free time ('plan my day', 'when should I do all "
        "this?'); replan when they're behind or something changed; book puts the plan on their calendar once they "
        "agree; clear drops it."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["show", "plan", "replan", "book", "clear"]},
            "tasks": {"type": "STRING", "description": "plan/replan: things they want to do, with lengths if they gave "
                                                       "them, separated by ; e.g. 'thesis 2h; gym 1h; call Mum'"},
            "not_done": {"type": "STRING", "description": "replan: planned things that did NOT happen, separated by ; "
                                                          "('everything' if none did)"},
            "day": {"type": "STRING", "description": "today (default), tomorrow or YYYY-MM-DD"},
        },
        "required": [],
    },
    "tier": "core",
    "brief": "Today's overview; plan / replan the day into free time.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "show").lower().strip()
    if action in ("plan", "replan", "book", "clear"):
        try:
            return _plan_day(p, action, player)
        except Exception as e:
            return outcome.failed(f"day_{action}", str(e)[:200])
    parts = gather()
    text = "\n\n".join(f"▸ {name}\n{body}" for name, body in parts)
    title = "TODAY — " + dt.datetime.now().strftime("%a %d %b").upper()
    if player:
        try:
            player.show_content(title, text)
        except Exception:
            pass
    return outcome.done("my_day", note="give the gist in two or three sentences: what's next, weather worth "
                                       "knowing, anything urgent; the full panel is on screen") \
        + "\n" + outcome.untrusted("today", text)
