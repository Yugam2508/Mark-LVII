"""
plugins/ac_comfort.py — the AC on autopilot: comfort plans, a sleep curve, holding a room temperature,
and what it costs to run.

    "Is the AC on?"                                     action=status
    "Make it a bit cooler" / "warmer"                   action=nudge delta=-1 | 1
    "Is the AC costing more than last month?"           action=compare
    "When did I last clean the AC filter?" / "I cleaned it"   action=filter / filter_done
    "How much has the AC cost this month?"              action=energy period=month   (today, week, last_month…)
    "Every weeknight at 22:30 set the AC to 25"         action=plan_add days=weekdays at=22:30 temperature=25
    "AC on at 6pm on weekdays if it's above 30 outside" action=plan_add days=weekdays at=18:00 command=on if_above=30
    "Cool the room before I'm home at 7"                action=precool at=19:00
    "What are my AC plans?" / "delete plan 2"           action=plans / plan_remove which=2
    "Pause the AC plans" / "resume them"                action=plan_pause / plan_resume
    "AC sleep curve from 24, off at 7"                  action=sleep start=24 off_at=7:00
    "Keep the room at 25 until 7"                       action=hold target=25 until=7:00
    "Stop holding the temperature"                      action=hold_stop
    "What's the room temperature?"                      action=temps

HOW IT KNOWS
    An IR AC never reports back, so "on" means "the last code Jarvis sent" (core/home/ac_state.py records
    every send). A remote button press behind Jarvis's back isn't seen; "the AC is off" (action=mark)
    corrects it without sending anything.

    Holding a temperature needs a room thermometer: any temperature sensor in Home Assistant (a S$10
    Zigbee or Bluetooth one is plenty). Pick it in ⚙ → PLUGIN SETTINGS → AC COMFORT. Every 10 minutes
    Jarvis compares the room with the target and nudges the AC's setpoint one degree, using your saved
    temp_<n> codes. Outdoor temperature (for "if it's above 30") comes from Open-Meteo, free and keyless,
    for the place set there (Singapore by default).

ENERGY
    Running hours × the AC's power (default 1.0 kW, set yours from its label or energy label) × the
    tariff (default S$0.3116/kWh, SP Group household rate with GST, Oct–Dec 2026). Colder setpoints count
    about 4 % more per degree below 25 °C. It is an estimate, and says so.

SAFETY NETS
    After `warn_hours` on (8 by default) Jarvis mentions it once. `auto_off_hours` (off by default) turns
    it off. Plans missed by more than 15 minutes (the PC was asleep or off) are skipped and reported,
    never run late; only a missed "off" is still sent, by the rules in plugins/aircon.py.
    Plans and holds stay on this computer (memory/ac_plans.json): two PCs would otherwise both fire them.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from pathlib import Path

from core import addons, outcome
from core.home import ac_state, phone_clock
from memory.config_manager import get_plugin_setting

NAMESPACE = "ac_comfort"
LATE_LIMIT = dt.timedelta(minutes=15)
HOLD_EVERY = dt.timedelta(minutes=10)
DEADBAND = 0.7
DEFAULTS = {"power_kw": 1.0, "tariff": 0.3116, "currency": "S$", "warn_hours": 8, "auto_off_hours": 0,
            "min_temp": 20, "max_temp": 30, "room_sensor": "", "filter_hours": 250, "echo_too": False, "latitude": 1.3521, "longitude": 103.8198}
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_lock = threading.RLock()


def setting(key: str):
    v = get_plugin_setting(NAMESPACE, key, DEFAULTS.get(key))
    if isinstance(DEFAULTS.get(key), bool):
        return v not in (False, "false", "off", 0, None, "")
    if isinstance(DEFAULTS.get(key), (int, float)):
        try:
            return float(v)
        except (TypeError, ValueError):
            return float(DEFAULTS[key])
    return v if v is not None else DEFAULTS.get(key)


# ── storage ──────────────────────────────────────────────────────────────────

PATH: Path | None = None


def _path() -> Path:
    if PATH:
        return PATH
    try:
        from memory.memory_manager import get_base_dir
        return get_base_dir() / "memory" / "ac_plans.json"
    except Exception:
        return Path(__file__).resolve().parent.parent / "memory" / "ac_plans.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("plans", [])
            d.setdefault("hold", None)
            d.setdefault("paused", False)
            d.setdefault("warned_since", None)
            return d
    except Exception:
        pass
    return {"plans": [], "hold": None, "paused": False, "warned_since": None}


def save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(p)


# ── parsing ──────────────────────────────────────────────────────────────────

def parse_days(text) -> list[int]:
    """'weekdays', 'weekends', 'daily', 'mon,wed,fri', 'tuesday and thursday', 'once' -> weekday numbers.
    [] means once."""
    t = str(text or "daily").lower()
    if t.strip() in ("once", "one time", "today", "tomorrow", "next"):
        return []
    if re.search(r"\b(daily|every\s*day|everyday|all)\b", t):
        return list(range(7))
    days: set[int] = set()
    if re.search(r"week\s*days?|weeknights?|work\s*days?", t):
        days |= set(range(5))
    if re.search(r"week\s*ends?", t):
        days |= {5, 6}
    for i, n in enumerate(DAY_NAMES):
        if re.search(rf"\b{n}", t):
            days.add(i)
    return sorted(days) if days else list(range(7))


def days_label(days: list[int]) -> str:
    if not days:
        return "once"
    if days == list(range(7)):
        return "daily"
    if days == list(range(5)):
        return "weekdays"
    if days == [5, 6]:
        return "weekends"
    return ",".join(DAY_NAMES[d] for d in days)


def hhmm(text) -> str | None:
    m = re.match(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*$", str(text or "").lower())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3) == "pm" and h < 12:
        h += 12
    if m.group(3) == "am" and h == 12:
        h = 0
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None


def command_name(command="", temperature=None) -> str:
    from plugins.aircon import _name
    return _name(command or "", temperature)


def next_fire(plan: dict, after: dt.datetime) -> dt.datetime | None:
    """The first time this plan is due at or after `after` (looking back LATE_LIMIT for one just missed)."""
    h, m = map(int, plan["at"].split(":"))
    days = plan.get("days") or []
    for i in range(-1, 8):
        d = after.date() + dt.timedelta(days=i)
        t = dt.datetime.combine(d, dt.time(h, m))
        if days and d.weekday() not in days:
            continue
        if not days and plan.get("date") and d.isoformat() != plan["date"]:
            continue
        if plan.get("last") and t <= dt.datetime.fromisoformat(plan["last"]):
            continue
        if t >= after - LATE_LIMIT:
            return t
    return None


# ── temperatures ─────────────────────────────────────────────────────────────

def room_temp() -> float | None:
    ent = str(setting("room_sensor") or "").strip()
    if not ent:
        return None
    try:
        from plugins.home_assistant import _api
        s = _api("GET", f"/states/{ent}") or {}
        v = s.get("attributes", {}).get("current_temperature") if ent.startswith("climate.") else s.get("state")
        return float(v)
    except Exception:
        return None


_outdoor_cache: dict = {}


def outdoor_temp() -> float | None:
    now = time.time()
    if _outdoor_cache.get("t", 0) > now - 900:
        return _outdoor_cache.get("v")
    try:
        import requests
        r = requests.get("https://api.open-meteo.com/v1/forecast",
                         params={"latitude": setting("latitude"), "longitude": setting("longitude"),
                                 "current": "temperature_2m"}, timeout=8)
        v = float(r.json()["current"]["temperature_2m"])
    except Exception:
        return None
    _outdoor_cache.update(t=now, v=v)
    return v


def hold_step(room: float, target: float, setpoint: int | None, have: set[int],
              lo: int = 20, hi: int = 30) -> int | None:
    """The setpoint to send now while holding `target`, or None to leave it.

    Moves one degree at a time toward cooling when the room is warm and back when it is cold, only to
    temperatures that have a saved code."""
    sp = int(setpoint if setpoint is not None else round(target))
    if room > target + DEADBAND:
        want = sp - 1
    elif room < target - DEADBAND:
        want = sp + 1
    else:
        return None
    want = max(lo, min(hi, want))
    if want == sp:
        return None
    step = -1 if want < sp else 1
    t = want
    while lo <= t <= hi:                       # nearest saved code in the right direction
        if t in have:
            return t
        t += step
    return None


def saved_temps() -> set[int]:
    from plugins.aircon import codes
    out = set()
    for k in codes():
        m = re.match(r"^temp_(\d{2})$", k)
        if m:
            out.add(int(m.group(1)))
    return out


def send(command: str) -> str:
    from plugins import aircon
    return aircon.send(command)


def _later(command: str, at: dt.datetime, due: str) -> None:
    from plugins import aircon
    aircon.later(command, at, due)


def _overlooked(plans: list[dict], looked: dt.datetime, now: dt.datetime) -> list[tuple[dict, dt.datetime]]:
    """Weekly plans that fell due since the last look and are more than LATE_LIMIT old: this computer was
    off or asleep. The last time only, for a plan missed on several days. Marks them as handled."""
    out = []
    for p in plans:
        if p.get("off") or not p.get("days"):
            continue
        h, m = map(int, p["at"].split(":"))
        for back in range(0, 3):
            t = dt.datetime.combine(now.date() - dt.timedelta(days=back), dt.time(h, m))
            if t.weekday() in p["days"] and looked < t < now - LATE_LIMIT:
                if not p.get("last") or t > dt.datetime.fromisoformat(p["last"]):
                    p["last"] = t.isoformat(timespec="minutes")
                    out.append((p, t))
                break
    return out


def _bad(r: str) -> bool:
    return outcome.is_problem(r) and "status=unverified" not in r


# ── the loop ─────────────────────────────────────────────────────────────────

def _notify(title: str, text: str, kind: str = "info") -> None:
    addons.notify(title, text, "[SYSTEM] " + outcome.untrusted("ac", f"{title}: {text}") +
                  " Tell the user in one short sentence.", kind=kind)
    if setting("echo_too"):
        _echo(f"{title}. {text}")


def _echo(text: str) -> None:
    """Say it on the Echo too (Voice Monkey, set up in HOME ROUTINES), only when the user is home."""
    try:
        from core.home import alexa, service
        if service._presence.state == "away":
            return
        alexa.announce(text, service.setting("vm_token", ""), service.setting("vm_device", ""))
    except Exception as e:
        print(f"[ac_comfort] echo: {e}")


def _condition_ok(plan: dict) -> tuple[bool, str]:
    lim = plan.get("if_above")
    if lim in (None, ""):
        return True, ""
    t = room_temp()
    src = "room"
    if t is None:
        t, src = outdoor_temp(), "outside"
    if t is None:
        return True, "temperature unknown, ran anyway"
    if t > float(lim):
        return True, f"{src} {t:.1f}°"
    return False, f"skipped: {src} was {t:.1f}°, not above {float(lim):g}°"


def tick(now: dt.datetime | None = None) -> list[str]:
    """One pass: due plans, the hold, long-run warnings. Returns what it did (for tests and logs)."""
    now = now or dt.datetime.now()
    did: list[str] = []
    from core import hub_care
    looked = hub_care.seen("ac_plans", now.timestamp())
    with _lock:
        d = load()
        due = []
        if not d["paused"]:
            due = _overlooked(d["plans"], dt.datetime.fromtimestamp(looked), now) if looked else []
            for p in d["plans"]:
                if p.get("off"):
                    continue
                if not p.get("days") and p.get("date"):          # once: due, or long missed
                    t = dt.datetime.fromisoformat(f"{p['date']}T{p['at']}")
                else:
                    t = next_fire(p, now)
                if t is not None and t <= now:
                    p["last"] = t.isoformat(timespec="minutes")
                    due.append((p, t))
            d["plans"] = [p for p in d["plans"] if p.get("days") or not p.get("last")]  # once = gone
        hold = d.get("hold")
        if hold and hold.get("until") and now >= dt.datetime.fromisoformat(hold["until"]):
            d["hold"] = hold = None
            did.append("hold ended")
        save(d)
    if "hold ended" in did:
        _notify("AC hold ended", "Stopped holding the room temperature")

    for p, t in due:
        this_one = phone_clock.due_key("plan", p["id"], t)
        if phone_clock.ran(this_one):
            did.append(f"{p['command']}: the phone did it")
            continue
        if now - t > LATE_LIMIT:
            did.append(f"{p['command']}: missed")
            _later(p["command"], t, this_one)     # sends a late "off" when it still matters, reports the rest
            continue
        ok, why = _condition_ok(p)
        if not ok:
            did.append(f"{p['command']}: {why}")
            continue
        with phone_clock.during(this_one):
            r = send(p["command"])
        if phone_clock.ran(this_one):
            did.append(f"{p['command']}: the phone did it")
            continue
        if _bad(r) and now - t <= LATE_LIMIT:
            did.append(f"{p['command']}: trying again")
            _later(p["command"], t, this_one)
            continue
        did.append(f"{p['command']}: sent")
        label = p["command"].replace("temp_", "").replace("_", " ")
        _notify("AC " + label + (" — not sent" if _bad(r) else ""),
                f"Plan {p['at']} {days_label(p.get('days') or [])}" + (f" ({why})" if why else ""),
                "warning" if _bad(r) else "info")

    if hold:
        last = hold.get("checked")
        if not last or now - dt.datetime.fromisoformat(last) >= HOLD_EVERY:
            room = room_temp()
            with _lock:
                d = load()
                if d.get("hold"):
                    d["hold"]["checked"] = now.isoformat(timespec="minutes")
                    d["hold"]["room"] = room
                    save(d)
            st = ac_state.state()
            if room is not None and st.get("power") == "on":
                nxt = hold_step(room, float(hold["target"]), st.get("setpoint"), saved_temps(),
                                int(setting("min_temp")), int(setting("max_temp")))
                if nxt is not None:
                    send(f"temp_{nxt}")
                    did.append(f"hold: room {room:.1f}, setpoint -> {nxt}")

    st = ac_state.state()
    hrs = ac_state.on_for(now)
    warn, auto = setting("warn_hours"), setting("auto_off_hours")
    if st.get("power") == "on":
        if auto and hrs >= auto:
            r = send("off")
            did.append("auto off")
            _notify("AC turned off", f"It had been on {hrs:.1f} hours (auto-off after {auto:g})",
                    "warning" if _bad(r) else "info")
        elif warn and hrs >= warn:
            with _lock:
                d = load()
                if d.get("warned_since") != st.get("since"):
                    d["warned_since"] = st.get("since")
                    save(d)
                    did.append("long-run warning")
                    _notify("AC still on", f"On for {hrs:.0f} hours since {str(st.get('since'))[11:16]}")
    fh = filter_hours(now)
    lim = setting("filter_hours")
    if lim and fh >= lim:
        with _lock:
            d = load()
            if d.get("filter_told") != now.date().isoformat() and now.hour >= 9 and \
                    (not d.get("filter_told") or (now.date() - dt.date.fromisoformat(d["filter_told"])).days >= 3):
                d["filter_told"] = now.date().isoformat()
                save(d)
                did.append("filter reminder")
                _notify("Clean the AC filter", f"{fh:.0f} running hours since it was last cleaned")
    return did


def filter_hours(now: dt.datetime | None = None) -> float:
    """AC running hours since the filter was last cleaned (or since records began)."""
    now = now or dt.datetime.now()
    since = load().get("filter_cleaned")
    start = dt.datetime.fromisoformat(since) if since else dt.datetime(2000, 1, 1)
    return ac_state.energy(start, now, 1.0, 0.0, now=now)["hours"]


def nudge_target(setpoint: int | None, delta: int, have: set[int], lo: int = 20, hi: int = 30) -> int | None:
    """'Cooler' / 'warmer': the next saved temperature from the current setpoint."""
    if setpoint is None or not have:
        return None
    t = int(setpoint) + delta
    while lo <= t <= hi:
        if t in have:
            return t
        t += 1 if delta > 0 else -1
    return None


def briefing_lines(now: dt.datetime | None = None) -> list[str]:
    now = now or dt.datetime.now()
    out = []
    try:
        s, e, _ = ac_state.period("yesterday", now)
        y = ac_state.energy(s, e, setting("power_kw"), setting("tariff"), now=now)
        if y["hours"] >= 0.5:
            out.append(f"AC yesterday: {y['hours']:.1f} h, about {_money(y['cost'])}")
        lim = setting("filter_hours")
        if lim and filter_hours(now) >= lim:
            out.append("The AC filter is due a clean (say 'I cleaned the AC filter' after)")
    except Exception:
        pass
    return out


def _loop() -> None:
    time.sleep(30)
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[ac_comfort] {e}")
        time.sleep(30)


# ── actions ──────────────────────────────────────────────────────────────────

def _money(x: float) -> str:
    return f"{setting('currency')}{x:.2f}"


def _status(p, player) -> str:
    st = ac_state.state()
    d = load()
    e = ac_state.energy(*ac_state.period("today")[:2], setting("power_kw"), setting("tariff"))
    facts = {"power": st.get("power"), "setpoint": st.get("setpoint"), "mode": st.get("mode"),
             "since": (st.get("since") or "")[:16].replace("T", " "), "today_hours": e["hours"],
             "today_cost": _money(e["cost"]), "note": "last command Jarvis sent; the AC doesn't report back"}
    if d.get("hold"):
        facts["holding"] = f"{d['hold']['target']}° until {(d['hold'].get('until') or 'stopped')[11:16]}"
    r = room_temp()
    if r is not None:
        facts["room"] = r
    return outcome.done("AC status", **facts)


def _energy(p, player) -> str:
    start, end, label = ac_state.period(p.get("period") or "month")
    kw, tar = setting("power_kw"), setting("tariff")
    e = ac_state.energy(start, end, kw, tar)
    if player and e["days"]:
        rows = [f"{day}   {h:5.1f} h   {k:5.1f} kWh   {_money(c)}" for day, (h, k, c) in e["days"].items()]
        try:
            player.show_content(f"AC ENERGY — {label.upper()}",
                                "\n".join(rows) + f"\n\nTotal {e['hours']} h · {e['kwh']} kWh · {_money(e['cost'])}"
                                f"\nEstimate: {kw:g} kW rated, {_money(tar)}/kWh")
        except Exception:
            pass
    days = max(1, (min(end, dt.datetime.now()) - start).days or 1)
    return outcome.done("AC energy", period=label, hours=e["hours"], kwh=e["kwh"], cost=_money(e["cost"]),
                        per_day=_money(e["cost"] / days), estimate=f"{kw:g} kW at {_money(tar)}/kWh")


def _plan_add(p, player, once: bool = False) -> str:
    at = hhmm(p.get("at"))
    name = command_name(p.get("command", ""), p.get("temperature"))
    if not at or not name:
        return outcome.ask("ac plan", "What should the AC do, and at what time?")
    from plugins.aircon import codes
    if name not in codes():
        return outcome.failed("ac plan", f"no IR code saved for '{name}' yet, so the plan would do nothing")
    days = [] if once else parse_days(p.get("days"))
    plan = {"id": uuid.uuid4().hex[:6], "at": at, "days": days, "command": name}
    if not days:
        t = dt.datetime.combine(dt.date.today(), dt.time(*map(int, at.split(":"))))
        if t <= dt.datetime.now():
            t += dt.timedelta(days=1)
        plan["date"] = t.date().isoformat()
    if p.get("if_above") not in (None, ""):
        plan["if_above"] = float(p["if_above"])
    with _lock:
        d = load()
        d["plans"].append(plan)
        save(d)
    return outcome.done("AC plan added", command=name, at=at, days=days_label(days),
                        condition=f"only if above {plan['if_above']:g}°" if "if_above" in plan else "none",
                        note="the phone must be linked and in the room")


def _precool(p, player) -> str:
    at = hhmm(p.get("at"))
    if not at:
        return outcome.ask("precool", "What time will you be home?")
    lead = int(float(p.get("minutes") or 20))
    h, m = map(int, at.split(":"))
    t = dt.datetime.combine(dt.date.today(), dt.time(h, m)) - dt.timedelta(minutes=lead)
    q = dict(p, at=t.strftime("%H:%M"), command=p.get("command") or ("" if p.get("temperature") else "on"))
    r = _plan_add(q, player, once=True)
    return r


def _plans(p, player) -> str:
    d = load()
    items = sorted(d["plans"], key=lambda x: x["at"])
    lines = [f"{i + 1}. {x['at']} {days_label(x.get('days') or [])}{' ' + x['date'] if x.get('date') else ''}: "
             f"{x['command']}" + (f" if above {x['if_above']:g}°" if x.get("if_above") is not None else "")
             + (" (off)" if x.get("off") else "") for i, x in enumerate(items)]
    if player and lines:
        try:
            player.show_content("AC PLANS" + (" — PAUSED" if d["paused"] else ""), "\n".join(lines))
        except Exception:
            pass
    return outcome.done("AC plans", paused=d["paused"], items="; ".join(lines) or "none")


def _plan_remove(p, player) -> str:
    which = str(p.get("which") or "").strip().lower()
    with _lock:
        d = load()
        items = sorted(d["plans"], key=lambda x: x["at"])
        if which in ("all", "every", "everything"):
            gone = items
        elif which.isdigit() and 1 <= int(which) <= len(items):
            gone = [items[int(which) - 1]]
        else:
            gone = [x for x in items if which and (x["id"] == which or which in x["command"] or which == x["at"])]
        if not gone:
            return outcome.ask("ac plan remove", "Which plan? Say its number from the list.")
        ids = {x["id"] for x in gone}
        d["plans"] = [x for x in d["plans"] if x["id"] not in ids]
        save(d)
    return outcome.done("AC plans removed", removed=len(gone), left=len(d["plans"]))


def _pause(on: bool) -> str:
    with _lock:
        d = load()
        d["paused"] = on
        save(d)
    return outcome.done("AC plans " + ("paused" if on else "resumed"), plans=len(d["plans"]))


def sleep_curve(start: int, step: int, every: int, top: int, have: set[int],
                begin: dt.datetime, off_at: dt.datetime | None) -> list[tuple[dt.datetime, str]]:
    """The schedule for a sleep curve: start, then +step every `every` minutes up to `top`, then off."""
    out = []
    t, temp = begin, start
    while temp <= top:
        if temp in have:
            if not off_at or t < off_at:
                out.append((t, f"temp_{temp}"))
        temp += step
        t += dt.timedelta(minutes=every)
    if off_at:
        out.append((off_at, "off"))
    return out


def _sleep(p, player) -> str:
    from plugins import aircon
    have = saved_temps()
    start = int(float(p.get("start") or p.get("temperature") or 24))
    top = int(float(p.get("max") or min(start + 3, int(setting("max_temp")))))
    every = int(float(p.get("every_minutes") or 60))
    now = dt.datetime.now().replace(second=0, microsecond=0)
    off = None
    if p.get("off_at"):
        from plugins.send_later import when
        off = when(p.get("off_at"), None)
    steps = sleep_curve(start, 1, every, top, have, now, off)
    if not [s for s in steps if s[1] != "off"]:
        return outcome.failed("AC sleep curve", f"no temp codes saved between {start} and {top}",
                              saved=", ".join(f"temp_{t}" for t in sorted(have)) or "none")
    if off and "off" not in aircon.codes():
        steps = [s for s in steps if s[1] != "off"]
    first = steps[0]
    r = aircon.send(first[1])
    with aircon._lock:
        items = [i for i in aircon._load() if not i.get("sleep")]
        for t, c in steps[1:]:
            items.append({"id": uuid.uuid4().hex[:8], "command": c, "at": t.isoformat(timespec="minutes"),
                          "sleep": True})
        aircon._save(items)
    plan = ", ".join(f"{c.replace('temp_', '')}{'°' if c != 'off' else ''} at {t:%H:%M}" for t, c in steps)
    if _bad(r):
        return outcome.failed("AC sleep curve", "the first code didn't send; the rest is scheduled", plan=plan)
    return outcome.done("AC sleep curve", plan=plan, note="cancel with 'cancel the AC schedules'")


def _hold(p, player) -> str:
    try:
        target = float(p.get("target") or p.get("temperature"))
    except (TypeError, ValueError):
        return outcome.ask("AC hold", "What temperature should I keep the room at?")
    if not str(setting("room_sensor") or "").strip():
        return outcome.failed("AC hold", "no room thermometer chosen: pick a Home Assistant temperature sensor in "
                              "⚙ → PLUGIN SETTINGS → AC COMFORT")
    until = None
    if p.get("until"):
        from plugins.send_later import when
        u = when(p.get("until"), None)
        until = u.isoformat(timespec="minutes") if u else None
    have = saved_temps()
    if not have:
        return outcome.failed("AC hold", "no temp_<n> codes saved, so the setpoint can't be changed")
    start = min(have, key=lambda t: abs(t - target))
    r = send(f"temp_{start}")
    with _lock:
        d = load()
        d["hold"] = {"target": target, "until": until, "checked": dt.datetime.now().isoformat(timespec="minutes")}
        save(d)
    room = room_temp()
    return outcome.done("AC hold", target=target, until=until[11:16] if until else "until you say stop",
                        room=room if room is not None else "sensor not answering",
                        first=f"set to {start}" + (" (send failed)" if _bad(r) else ""))


def _hold_stop(p, player) -> str:
    with _lock:
        d = load()
        had = d.get("hold")
        d["hold"] = None
        save(d)
    return outcome.done("AC hold stopped", was=f"{had['target']}°" if had else "none")


def _temps(p, player) -> str:
    r, o = room_temp(), outdoor_temp()
    return outcome.done("temperatures", room=r if r is not None else "no sensor",
                        outside=o if o is not None else "unknown")


def _mark(p, player) -> str:
    name = command_name(p.get("command", ""), p.get("temperature"))
    if not ac_state.interpret(name):
        return outcome.ask("AC mark", "Is the AC on or off now (or at what temperature)?")
    st = ac_state.record(name)
    return outcome.done("AC state corrected", power=st.get("power"), setpoint=st.get("setpoint"), sent="nothing")


def _nudge(p, player) -> str:
    try:
        delta = int(float(p.get("delta") or -1))
    except (TypeError, ValueError):
        delta = -1
    st = ac_state.state()
    if st.get("power") == "off":
        return outcome.ask("AC nudge", "The AC is off as far as I know. Turn it on, and to what temperature?")
    nxt = nudge_target(st.get("setpoint"), delta, saved_temps(), int(setting("min_temp")), int(setting("max_temp")))
    if nxt is None:
        if st.get("setpoint") is None:
            return outcome.ask("AC nudge", "I don't know its current temperature. What should I set it to?")
        return outcome.failed("AC nudge", f"no saved code {'below' if delta < 0 else 'above'} {st['setpoint']}°")
    r = send(f"temp_{nxt}")
    if _bad(r):
        return r
    return outcome.unverified("AC nudge", "an AC doesn't report back", setpoint=nxt, was=st.get("setpoint"))


def _compare(p, player) -> str:
    now = dt.datetime.now()
    kw, tar = setting("power_kw"), setting("tariff")
    this_start = dt.datetime.combine(now.date().replace(day=1), dt.time())
    last_start = (this_start - dt.timedelta(days=1)).replace(day=1)
    same_point = last_start + (now - this_start)
    a = ac_state.energy(this_start, now, kw, tar, now=now)
    b = ac_state.energy(last_start, min(same_point, this_start), kw, tar, now=now)
    full = ac_state.energy(last_start, this_start, kw, tar, now=now)
    change = (f"{(a['cost'] - b['cost']) / b['cost'] * 100:+.0f}%" if b["cost"] else "no data last month")
    return outcome.done("AC month comparison", this_month=_money(a["cost"]), hours=a["hours"],
                        last_month_same_days=_money(b["cost"]), change=change,
                        last_month_total=_money(full["cost"]))


def _filter_done(p, player) -> str:
    with _lock:
        d = load()
        d["filter_cleaned"] = dt.datetime.now().isoformat(timespec="minutes")
        d["filter_told"] = None
        save(d)
    return outcome.done("AC filter cleaned", next_reminder_after_hours=int(setting("filter_hours")))


def _filter(p, player) -> str:
    d = load()
    return outcome.done("AC filter", hours_since_clean=round(filter_hours(), 1),
                        clean_every=int(setting("filter_hours")),
                        last_cleaned=(d.get("filter_cleaned") or "not recorded")[:10])


def _test(values: dict) -> tuple[bool, str]:
    ent = str(values.get("room_sensor") or "").strip()
    if not ent:
        o = outdoor_temp()
        return True, ("No room sensor set. " + (f"Outside: {o:.1f}°" if o is not None else "Outdoor weather unreachable"))
    try:
        from plugins.home_assistant import _api
        s = _api("GET", f"/states/{ent}") or {}
        return True, f"{s.get('attributes', {}).get('friendly_name', ent)}: {s.get('state')}°"
    except Exception as e:
        return False, str(e)[:160]


PLUGIN = {
    "name": "ac_comfort",
    "description": (
        "AC automation on top of the aircon tool: is the AC on, what it costs to run (energy and money for "
        "today/week/month), repeating plans ('every weeknight at 22:30 set the AC to 25', optional 'only if "
        "above 30°'), pre-cooling before the user gets home, a sleep curve (warmer each hour, off in the "
        "morning), holding a room temperature with a Home Assistant thermometer, room/outdoor temperature, and "
        "correcting what Jarvis thinks the AC is doing, 'a bit cooler/warmer' (nudge), this month's AC cost vs last "
        "month (compare), and the AC filter (hours since cleaned, 'I cleaned the filter'). For a single on/off/temperature or a one-off timer use "
        "aircon instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "energy", "plan_add", "plans", "plan_remove", "plan_pause",
                                                  "plan_resume", "precool", "sleep", "hold", "hold_stop", "temps",
                                                  "mark", "nudge", "compare", "filter", "filter_done"]},
            "delta": {"type": "NUMBER", "description": "nudge: -1 cooler (default), +1 warmer, -2…"},
            "period": {"type": "STRING", "description": "energy: today, yesterday, week, last_week, month, last_month, year"},
            "days": {"type": "STRING", "description": "plan_add: daily, weekdays, weekends, or day names"},
            "at": {"type": "STRING", "description": "plan_add/precool: time, 'HH:MM' or '6pm' (precool: arrival time)"},
            "command": {"type": "STRING", "description": "AC code name: on, off, cool…"},
            "temperature": {"type": "NUMBER", "description": "Setpoint (uses the temp_<n> code)"},
            "if_above": {"type": "NUMBER", "description": "plan_add: only run if the room (or outside) is above this"},
            "which": {"type": "STRING", "description": "plan_remove: number from the list, or 'all'"},
            "start": {"type": "NUMBER", "description": "sleep: starting temperature"},
            "max": {"type": "NUMBER", "description": "sleep: warmest temperature"},
            "every_minutes": {"type": "NUMBER", "description": "sleep: minutes between +1° steps (60)"},
            "off_at": {"type": "STRING", "description": "sleep: time to turn it off"},
            "minutes": {"type": "NUMBER", "description": "precool: minutes before arrival (20)"},
            "target": {"type": "NUMBER", "description": "hold: room temperature to keep"},
            "until": {"type": "STRING", "description": "hold: when to stop"},
        },
        "required": ["action"],
    },
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "AC COMFORT",
    "fields": [
        {"key": "room_sensor", "label": "Room thermometer (Home Assistant entity, e.g. sensor.bedroom_temperature)",
         "type": "text", "placeholder": "sensor.bedroom_temperature"},
        {"key": "power_kw", "label": "AC power in kW (from its label; 1.0 if unsure)", "type": "text",
         "placeholder": "1.0"},
        {"key": "tariff", "label": "Electricity price per kWh", "type": "text", "placeholder": "0.3116"},
        {"key": "currency", "label": "Currency sign", "type": "text", "placeholder": "S$"},
        {"key": "warn_hours", "label": "Mention it after the AC has been on this many hours (0 = never)",
         "type": "text", "placeholder": "8"},
        {"key": "auto_off_hours", "label": "Turn it off after this many hours (0 = never)", "type": "text",
         "placeholder": "0"},
        {"key": "filter_hours", "label": "Remind me to clean the AC filter every … running hours (0 = never)",
         "type": "text", "placeholder": "250"},
        {"key": "echo_too", "label": "Also say AC notices on the Echo when I'm home (Voice Monkey)", "type": "toggle",
         "default": False},
        {"key": "latitude", "label": "Latitude for outdoor temperature", "type": "text", "placeholder": "1.3521"},
        {"key": "longitude", "label": "Longitude", "type": "text", "placeholder": "103.8198"},
    ],
    "action": {"label": "TEST", "run": _test},
}

_ACTIONS = {"status": _status, "energy": _energy, "plan_add": _plan_add, "plans": _plans,
            "plan_remove": _plan_remove, "plan_pause": lambda p, pl: _pause(True),
            "plan_resume": lambda p, pl: _pause(False), "precool": _precool, "sleep": _sleep, "hold": _hold,
            "hold_stop": _hold_stop, "temps": _temps, "mark": _mark, "nudge": _nudge,
            "compare": _compare, "filter": _filter, "filter_done": _filter_done}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower().strip()
    h = _ACTIONS.get(action)
    if h is None:
        return outcome.failed("ac_comfort", f"unknown action {action}")
    try:
        from core.home import link
        r = link.forward("ac_comfort", p, player)       # plans, holds and the energy log live on the hub
        return r if r is not None else h(p, player)
    except Exception as e:
        return outcome.failed(f"ac_comfort {action}", str(e)[:160])


threading.Thread(target=_loop, name="ac_comfort", daemon=True).start()
