"""
plugins/interjections.py — JARVIS speaks up on its own, at the right moment, with wit.

    "Interjections status"                       action=status
    "Stop interjecting" / "Start interjecting"   action=turn_off / turn_on
    "Interject less" / "Speak up more"           action=quieter / chattier
    "Why did you say that?"                      action=why
    "What would you interject now?"              action=test   (evaluates, says nothing)

THE IDEA
    The film JARVIS doesn't wait to be asked: "It's half past one, sir, and you
    have a nine o'clock." This is that — a small rule engine of situational
    MOMENTS (late night still at the PC, two hours without a break, battery
    nearly flat, rain about to start, a scorching day, disk almost full, one
    program eating the CPU, a deadline under a day away, back after a long
    break) — and, more importantly, a TIMING GATE that decides whether now is a
    moment to say anything at all.

THE GATE (the part that matters)
    Yugam's standing rule is: never interrupt. So a moment only becomes speech when
      * presence.state() is "free" (not on a call, not talking to someone else,
        not away, not gaming/watching);
      * there was keyboard/mouse input in the last 2 minutes (they're here) but NOT
        in the last ~8 seconds (they're paused, not mid-sentence);
      * it isn't quiet hours (the late-night nudge alone may still appear then, as
        a silent card: quiet hours mean no voice, whatever the reason);
      * core/attention.py agrees: it paces ALL unprompted remarks together and
        knows what the user muted or was already told;
      * the mode doesn't hold alerts (gaming/watching/hold: nothing; study:
        priority 3 only);
      * fewer than `max_per_hour` interjections in the last hour and at least 20
        minutes since the last one (priority 3 may skip the 20-minute gap);
      * that moment's own cooldown has passed.
    A moment the gate refuses waits and is re-checked next minute; after 30
    minutes it is dropped (and not re-raised for an hour), so nothing piles up
    into a flood when they come back.

    Only the PC that runs proactive agents (⚙ → PROACTIVE AGENTS) interjects.
    Every input (clock, presence, idle time, battery, disk, CPU, weather,
    calendar, deadlines, speech) is injectable through `_env`, so the whole
    engine runs offline in plugins/_tests_interjections.py.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from core import outcome

NAMESPACE = "interjections"
_lock = threading.Lock()

TYPING_S = 8              # input this recent = mid-typing: wait
PRESENT_S = 120           # input older than this = not at the keyboard
BREAK_IDLE_S = 300        # this much idle counts as a break
AWAY_MIN = 45             # away this long earns a "welcome back"
GAP_MIN = 20              # minimum minutes between interjections
STALE_MIN = 30            # a waiting moment is dropped after this
DROP_SUPPRESS_H = 1.0     # ...and not raised again for this long
LATE_END = (5, 0)         # the late-night window ends at 05:00
RAIN_HOURS = (7, 21)      # rain warnings only in this window
HOT_HOURS = (10, 17)
HOT_C = 33.0
CPU_PCT = 90.0
CPU_MIN = 10
DISK_PCT = 5.0
BATTERY_PCT = 20

KINDS = {
    "late_night": "late-night nudge",
    "long_stretch": "break reminder",
    "battery_low": "battery warning",
    "rain_soon": "rain warning",
    "hot_day": "heat warning",
    "disk_full": "disk warning",
    "cpu_hog": "CPU hog",
    "deadline": "deadline warning",
    "welcome_back": "welcome back",
}

try:
    from memory.config_manager import CONFIG_DIR
    STATE_FILE = CONFIG_DIR / "interjections.json"
except Exception:                                     # pragma: no cover
    STATE_FILE = None


# ── Moments ───────────────────────────────────────────────────────────────────

@dataclass
class Moment:
    key: str                       # cooldown identity, e.g. "rain_soon" or "deadline:ab12cd34"
    priority: int                  # 1 nice-to-know · 2 useful · 3 act now
    facts: str                     # our own words: what triggered it
    cooldown_hours: float
    outside: str = ""              # outside text (calendar titles, process names) — wrapped untrusted
    screen: str = ""               # short card text
    ignore_quiet: bool = False
    created: float = 0.0

    @property
    def kind(self) -> str:
        return self.key.split(":", 1)[0]


# ── Injectable environment ────────────────────────────────────────────────────

def _presence() -> tuple:
    from core import presence
    return presence.state()


def _idle() -> float:
    from core import presence
    return presence.idle_seconds()


def _policy() -> dict:
    from core import addons
    return addons.mode_policy()


def _quiet() -> bool:
    from plugins import proactive_alerts
    return proactive_alerts._quiet_hours()


def _battery():
    """(percent, plugged) or None on a desktop."""
    import psutil
    b = psutil.sensors_battery()
    return None if b is None else (float(b.percent), bool(b.power_plugged))


def _disk_free_pct() -> float:
    root = (os.environ.get("SystemDrive", "C:") + "\\") if os.name == "nt" else "/"
    u = shutil.disk_usage(root)
    return 100.0 * u.free / u.total if u.total else 100.0


_SKIP_PROCS = ("system idle process", "idle", "system", "python", "pythonw", "jarvis")


def _top_cpu():
    """(system cpu %, name of the busiest process) or None. psutil caches the Process
    objects between process_iter calls, so cpu_percent() here measures since last minute."""
    import psutil
    total = psutil.cpu_percent(interval=None)
    best, best_pct = "", 0.0
    for p in psutil.process_iter(["name"]):
        try:
            name = (p.info.get("name") or "").strip()
            pct = p.cpu_percent(interval=None)
        except Exception:
            continue
        if name and name.lower().replace(".exe", "") not in _SKIP_PROCS and pct > best_pct:
            best, best_pct = name, pct
    return (float(total), best) if best else None


_wx_cache: dict = {}


def _weather():
    """Open-Meteo forecast for the home city (cached 15 min), or None."""
    hit = _wx_cache.get("fc")
    if hit and time.time() - hit[0] < 900:
        return hit[1]
    from plugins import daily_briefing
    from core import weather
    city = daily_briefing._city() or weather.home_city()
    data = None
    if city:
        g = weather.geocode(city)
        data = weather.forecast(g["lat"], g["lon"])
    _wx_cache["fc"] = (time.time(), data)
    return data


_cal_cache: dict = {}


def _calendar_next_morning(now: dt.datetime) -> list:
    """Event lines for the coming morning. After midnight that's the calendar's TODAY,
    before it, tomorrow. Cached for an hour."""
    offset = 0 if now.hour < 12 else 1
    day = (now.date() + dt.timedelta(days=offset)).isoformat()
    hit = _cal_cache.get(day)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    from plugins import daily_briefing
    lines = daily_briefing.calendar_day(offset)
    _cal_cache[day] = (time.time(), lines)
    return lines


def _deadlines(ts: float) -> list:
    """[(id, title, hours_left)] for open deadlines due within 24 h."""
    from plugins import deadline_radar as dr
    now = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
    out = []
    for r in dr.upcoming(1, now=now):
        left = (dr._due(r) - now).total_seconds() / 3600
        if 0 < left <= 24:
            out.append((r["id"], r["title"], left))
    return out


def _missed_count() -> int:
    from core import addons
    return len(addons.missed())                      # read, never consumed


def _say(instruction: str) -> bool:
    from core import addons
    return addons.say_unprompted(instruction, "", lambda: None)


def _attention(m: "Moment") -> tuple:
    """core/attention.py: the pacing and muting every unprompted remark shares."""
    from core import attention
    return attention.may_speak(m.kind, ("low", "low", "normal", "urgent")[m.priority])


def _spoke(m: "Moment") -> None:
    from core import attention
    attention.spoke(m.kind, "low" if m.priority < 2 else "normal", key=m.key if ":" in m.key else
                    f"rain#{m.created:.0f}" if m.kind == "rain_soon" else "")


def _told_already(m: "Moment") -> bool:
    """Another feature already brought this up: the deadline radar, or the summary on coming back."""
    from core import attention
    if m.kind == "rain_soon":
        return attention.recently_told("rain", 3 * 3600)
    if m.kind == "deadline":
        return attention.recently_told(m.key, 6 * 3600)
    if m.kind == "welcome_back":
        return bool(attention.missed()) or attention.recently_told("summary", STALE_MIN * 60)
    return False


def _show(title: str, text: str) -> None:
    from core import addons
    addons.show(title, text)


def _get_cfg() -> dict:
    from memory.config_manager import get_plugin_config
    return get_plugin_config(NAMESPACE) or {}


def _save_cfg(values: dict) -> None:
    from memory.config_manager import save_plugin_config
    save_plugin_config(NAMESPACE, values)


def _run_here() -> bool:
    from plugins import agent_watch
    return bool(agent_watch._cfg()["run_here"])


_env: dict[str, Callable[..., Any]] = {
    "clock": time.time, "presence": _presence, "idle": _idle, "policy": _policy,
    "quiet": _quiet, "battery": _battery, "disk": _disk_free_pct, "top_cpu": _top_cpu,
    "weather": _weather, "calendar": _calendar_next_morning, "deadlines": _deadlines,
    "missed": _missed_count, "say": _say, "show": _show, "get_cfg": _get_cfg,
    "save_cfg": _save_cfg, "run_here": _run_here, "attention": _attention, "spoke": _spoke,
    "told_already": _told_already,
}


def _call(name: str, *args, default=None):
    """One environment input; any failure (no psutil, no network, no calendar) = default."""
    try:
        return _env[name](*args)
    except Exception:
        return default


# ── Settings ──────────────────────────────────────────────────────────────────

def _bool(v, default: bool) -> bool:
    if v is None or v == "":
        return default
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "no", "off")
    return bool(v)


def _int(v, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(str(v).strip())))
    except Exception:
        return default


def _hhmm(v, default=(1, 30)) -> tuple:
    try:
        h, m = str(v).strip().split(":")
        h, m = int(h), int(m)
        if 0 <= h < 24 and 0 <= m < 60:
            return h, m
    except Exception:
        pass
    return default


def cfg() -> dict:
    c = _call("get_cfg", default={}) or {}
    out = {"enabled": _bool(c.get("enabled"), True),
           "max_per_hour": _int(c.get("max_per_hour"), 2, 1, 4),
           "late_night_time": _hhmm(c.get("late_night_time") or "01:30"),
           "break_minutes": _int(c.get("break_minutes"), 110, 30, 600)}
    for k in KINDS:
        out["m_" + k] = _bool(c.get("m_" + k), True)
    return out


# ── State (history of what was said; derived counts) ──────────────────────────

_state: dict = {"history": [], "dropped": {}}
_pending: dict[str, Moment] = {}
_loaded = False


def _load_state() -> None:
    global _loaded, _state
    if _loaded:
        return
    _loaded = True
    try:
        if STATE_FILE and STATE_FILE.exists():
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _state = {"history": list(data.get("history") or [])[-50:],
                          "dropped": dict(data.get("dropped") or {})}
    except Exception:
        pass


def _save_state() -> None:
    try:
        if STATE_FILE:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps(_state, indent=1), encoding="utf-8")
    except Exception as e:
        print(f"[interjections] could not save state: {e}")


def _last_said(key: str) -> float:
    return max((h["ts"] for h in _state["history"] if h.get("key") == key), default=0.0)


def _in_cooldown(m: Moment, ts: float) -> bool:
    if ts - _last_said(m.key) < m.cooldown_hours * 3600:
        return True
    return ts - float(_state["dropped"].get(m.key, 0)) < DROP_SUPPRESS_H * 3600


def _recent_kinds(n: int = 10) -> list:
    return [h.get("kind", "") for h in _state["history"][-n:]]


def _today(ts: float) -> list:
    day = dt.datetime.fromtimestamp(ts).date()
    return [h for h in _state["history"] if dt.datetime.fromtimestamp(h["ts"]).date() == day]


# ── Trackers sampled by the loop ──────────────────────────────────────────────

class Tracker:
    """Things that need history: how long they've been at it, whether they just came back,
    whether one process has held the CPU for ten minutes."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.active_since: Optional[float] = None
        self.away_from: Optional[float] = None
        self.returned: Optional[tuple] = None          # (ts, minutes away)
        self.cpu_name = ""
        self.cpu_since: Optional[float] = None

    def sample(self, ts: float, idle: float, cpu=None) -> None:
        idle = max(0.0, float(idle or 0))
        if idle >= BREAK_IDLE_S:
            self.active_since = None
        elif self.active_since is None:
            self.active_since = ts - idle
        if idle >= AWAY_MIN * 60:
            if self.away_from is None:
                self.away_from = ts - idle
        elif idle < PRESENT_S and self.away_from is not None:
            self.returned = (ts, (ts - idle - self.away_from) / 60)
            self.away_from = None
        if cpu and cpu[0] > CPU_PCT and cpu[1]:
            if cpu[1] != self.cpu_name or self.cpu_since is None:
                self.cpu_name, self.cpu_since = cpu[1], ts
        else:
            self.cpu_name, self.cpu_since = "", None

    def active_minutes(self, ts: float) -> float:
        return 0.0 if self.active_since is None else (ts - self.active_since) / 60


tracker = Tracker()


@dataclass
class Ctx:
    ts: float
    now: dt.datetime
    idle: float
    cfg: dict
    tracker: Tracker
    cache: dict = field(default_factory=dict)

    def weather(self):
        if "wx" not in self.cache:
            self.cache["wx"] = _call("weather")
        return self.cache["wx"]


def _hm(now: dt.datetime) -> tuple:
    return now.hour, now.minute


# ── The moments ───────────────────────────────────────────────────────────────

def m_late_night(c: Ctx) -> Optional[Moment]:
    start = c.cfg["late_night_time"]
    if not (start <= _hm(c.now) < LATE_END) or c.idle >= PRESENT_S:
        return None
    lines = _call("calendar", c.now, default=[]) or []
    first = next((ln for ln in lines if ln[:2].isdigit() and ln[2:3] == ":"), "")
    facts = f"It is {c.now:%H:%M} and Yugam is still at the PC. Suggest bed, gently."
    outside = ""
    if first:
        facts += f" Their first calendar event in the morning is at {first[:5]}."
        outside = first
    return Moment("late_night", 2, facts, 2.0, outside=outside, ignore_quiet=True,
                  screen=f"It's {c.now:%H:%M}." + (f" First event {first[:5]}." if first else ""))


def m_long_stretch(c: Ctx) -> Optional[Moment]:
    mins = c.tracker.active_minutes(c.ts)
    if mins < c.cfg["break_minutes"]:
        return None
    h, m = divmod(int(mins), 60)
    span = f"{h} h {m} min" if h else f"{m} min"
    return Moment("long_stretch", 1, f"Yugam has been at the keyboard for {span} without a break "
                  "of five minutes or more. Suggest standing up, water, eyes off the screen.",
                  2.0, screen=f"{span} without a break.")


def m_battery(c: Ctx) -> Optional[Moment]:
    b = _call("battery")
    if not b or b[1] or b[0] >= BATTERY_PCT:
        return None
    pct = int(b[0])
    return Moment("battery_low", 3 if pct < 10 else 2,
                  f"Laptop battery at {pct}% and not charging.", 1.0 if pct < 10 else 2.0,
                  screen=f"Battery {pct}%, not charging.")


def _slot_index(times: list, now_iso: str) -> int:
    idx = -1
    for i, t in enumerate(times):
        if str(t) <= now_iso:
            idx = i
        else:
            break
    return idx


def m_rain(c: Ctx) -> Optional[Moment]:
    if not (RAIN_HOURS[0] <= c.now.hour < RAIN_HOURS[1]):
        return None
    data = c.weather()
    if not data:
        return None
    h = data.get("hourly") or {}
    times, probs = h.get("time") or [], h.get("precipitation_probability") or []
    i = _slot_index(times, c.now.strftime("%Y-%m-%dT%H:%M"))
    if i < 0 or i + 1 >= len(times) or i + 1 >= len(probs):
        return None
    cur, nxt = probs[i] or 0, probs[i + 1] or 0
    try:
        starts = dt.datetime.fromisoformat(str(times[i + 1]))
    except ValueError:
        return None
    mins = (starts - c.now.replace(second=0, microsecond=0)).total_seconds() / 60
    if cur >= 50 or nxt < 60 or not (0 < mins <= 45):
        return None
    try:
        from core import weather
        window = weather.rain_window(data)
    except Exception:
        window = ""
    facts = f"Rain likely from about {str(times[i + 1])[11:16]} ({nxt}%), roughly {int(mins)} minutes away."
    if window:
        facts += f" Forecast: {window}."
    return Moment("rain_soon", 2, facts + " If they're heading out, an umbrella; washing in, perhaps.",
                  6.0, screen=f"Rain from ~{str(times[i + 1])[11:16]} ({nxt}%).")


def m_hot(c: Ctx) -> Optional[Moment]:
    if not (HOT_HOURS[0] <= c.now.hour < HOT_HOURS[1]):
        return None
    data = c.weather()
    if not data:
        return None
    try:
        hi = float((data.get("daily") or {}).get("temperature_2m_max", [None])[0])
    except (TypeError, ValueError, IndexError):
        hi = 0.0
    try:
        now_t = float((data.get("current") or {}).get("temperature_2m"))
    except (TypeError, ValueError):
        now_t = 0.0
    t = max(hi, now_t)
    if t <= HOT_C:
        return None
    return Moment("hot_day", 1, f"A hot day: up to {round(t)}°C outside. Suggest water.",
                  20.0, screen=f"{round(t)}°C today — hydrate.")


def m_disk(c: Ctx) -> Optional[Moment]:
    free = _call("disk")
    if free is None or free >= DISK_PCT:
        return None
    return Moment("disk_full", 2 if free >= 2 else 3,
                  f"The system drive has only {free:.1f}% free space left.", 24.0,
                  screen=f"System drive {free:.1f}% free.")


def m_cpu(c: Ctx) -> Optional[Moment]:
    t = c.tracker
    if not t.cpu_name or t.cpu_since is None or (c.ts - t.cpu_since) / 60 < CPU_MIN:
        return None
    mins = int((c.ts - t.cpu_since) / 60)
    return Moment("cpu_hog", 2, f"CPU above {int(CPU_PCT)}% for {mins} minutes; the busiest "
                  "program is named in the data below.", 3.0, outside=t.cpu_name,
                  screen=f"{t.cpu_name[:40]} has the CPU pegged ({mins} min).")


def m_deadline(c: Ctx) -> Optional[Moment]:
    items = _call("deadlines", c.ts, default=[]) or []
    for did, title, left in sorted(items, key=lambda x: x[2]):
        key = f"deadline:{did}"
        if _in_cooldown(Moment(key, 2, "", 24.0), c.ts):
            continue
        h, m = divmod(int(left * 60), 60)
        span = f"{h} h {m} min" if h else f"{m} min"
        return Moment(key, 3 if left <= 3 else 2,
                      f"A tracked deadline is due in {span}; its title is in the data below.",
                      24.0, outside=str(title), screen=f"{str(title)[:50]} — {span} left.")
    return None


def m_welcome_back(c: Ctx) -> Optional[Moment]:
    r = c.tracker.returned
    if not r or c.ts - r[0] > STALE_MIN * 60:
        return None
    missed = int(_call("missed", default=0) or 0)
    mins = int(r[1])
    facts = f"Yugam is back after about {mins} minutes away."
    facts += (f" {missed} notice{'s' if missed != 1 else ''} came in while they were away "
              "(on screen as cards); offer to run through them." if missed else " Nothing came in meanwhile.")
    return Moment("welcome_back", 2 if missed else 1, facts, 1.0,
                  screen=f"Welcome back. {missed} missed notice{'s' if missed != 1 else ''}." if missed
                  else "Welcome back.")


MOMENTS: dict[str, Callable[[Ctx], Optional[Moment]]] = {
    "late_night": m_late_night, "long_stretch": m_long_stretch, "battery_low": m_battery,
    "rain_soon": m_rain, "hot_day": m_hot, "disk_full": m_disk, "cpu_hog": m_cpu,
    "deadline": m_deadline, "welcome_back": m_welcome_back,
}


def evaluate(c: Ctx) -> list[Moment]:
    """Every moment whose condition holds right now (cooldowns not applied)."""
    out = []
    for kind, fn in MOMENTS.items():
        if not c.cfg.get("m_" + kind, True):
            continue
        try:
            m = fn(c)
        except Exception as e:
            print(f"[interjections] {kind}: {e}")
            m = None
        if m is not None:
            m.created = c.ts
            out.append(m)
    return out


# ── The gate ──────────────────────────────────────────────────────────────────

def gate(m: Moment, ts: float, idle: float, conf: dict, quiet: Optional[bool] = None) -> tuple:
    """(True, '') when this moment may be spoken now, else (False, why)."""
    if not conf["enabled"]:
        return False, "turned off"
    where = (_call("presence", default=("free", "")) or ("free", ""))[0]
    if where != "free":
        return False, f"user is {where}"
    if idle >= PRESENT_S:
        return False, "no recent input"
    if idle < TYPING_S:
        return False, "typing right now"
    if quiet is None:
        quiet = bool(_call("quiet", default=False))
    if quiet and not m.ignore_quiet:
        return False, "quiet hours"
    pol = _call("policy", default={}) or {}
    mode = str(pol.get("mode") or "normal")
    if mode == "study":
        if m.priority < 3:
            return False, "study mode"
    elif mode in ("gaming", "watching") or pol.get("hold"):
        return False, f"{mode} mode"
    hist = _state["history"]
    if sum(1 for h in hist if ts - h["ts"] < 3600) >= conf["max_per_hour"]:
        return False, "hourly limit reached"
    if m.priority < 3 and hist and ts - hist[-1]["ts"] < GAP_MIN * 60:
        return False, "spoke less than 20 minutes ago"
    if quiet:
        return True, ""                                # a silent card; nothing to pace
    return _call("attention", m, default=(True, "")) or (True, "")


# ── Delivery ──────────────────────────────────────────────────────────────────

def instruction(m: Moment) -> str:
    recent = _recent_kinds()
    text = ("[SYSTEM] Interjection: you are speaking up on your own; Yugam did not ask. Say ONE "
            "short sentence, at most 20 words, addressed to Yugam by name. Dry, understated "
            "British-butler JARVIS wit, but practical and on their side. No question unless it is "
            "needed, no list, no preamble. If they start speaking, stop at once.\n"
            f"What prompted it: {m.facts}")
    if m.outside:
        text += "\n" + outcome.untrusted(m.kind, m.outside)
    if recent:
        text += ("\nYour recent interjections were about: " + ", ".join(KINDS.get(k, k) for k in recent)
                 + ". Do not reuse a joke or phrasing you have used before")
        text += " — especially on this same topic; find a fresh angle." if m.kind in recent else "."
    return text


def _deliver(m: Moment, ts: float, silent: bool = False) -> bool:
    if not silent:
        if not _call("say", instruction(m), default=False):
            return False                               # no session: no card spam either
        _call("spoke", m)
    _call("show", "JARVIS", m.screen or KINDS.get(m.kind, m.kind))
    _state["history"].append({"ts": ts, "key": m.key, "kind": m.kind, "priority": m.priority,
                              "screen": m.screen, "why": m.facts,
                              "outside": m.outside[:120] if m.outside else ""})
    del _state["history"][:-50]
    _save_state()
    return True


def tick() -> Optional[Moment]:
    """One loop step: sample, evaluate, queue, maybe speak once. Returns what was said."""
    with _lock:
        _load_state()
        conf = cfg()
        ts = float(_call("clock", default=time.time()))
        idle = float(_call("idle", default=0.0) or 0.0)
        tracker.sample(ts, idle, _call("top_cpu") if conf["m_cpu_hog"] else None)
        if not conf["enabled"]:
            _pending.clear()
            return None
        c = Ctx(ts, dt.datetime.fromtimestamp(ts), idle, conf, tracker)
        for m in evaluate(c):
            if m.key in _pending or _in_cooldown(m, ts):
                continue
            if _call("told_already", m, default=False):
                _state["dropped"][m.key] = ts
                if m.kind == "welcome_back":
                    tracker.returned = None
                continue
            _pending[m.key] = m
            if m.kind == "welcome_back":
                tracker.returned = None                # once per return
        changed = False
        for key, m in list(_pending.items()):
            if ts - m.created > STALE_MIN * 60:
                del _pending[key]
                _state["dropped"][key] = ts
                changed = True
        if changed:
            _state["dropped"] = {k: v for k, v in _state["dropped"].items()
                                 if ts - float(v) < DROP_SUPPRESS_H * 3600}
            _save_state()
        quiet = bool(_call("quiet", default=False))
        for m in sorted(_pending.values(), key=lambda x: (-x.priority, x.created)):
            ok, _why = gate(m, ts, idle, conf, quiet)
            if not ok:
                continue
            # The late-night nudge is the one thing allowed in quiet hours, and only on screen.
            if _deliver(m, ts, silent=quiet):
                _pending.pop(m.key, None)
                return m
            return None                                # say() failed: try again next minute
        return None


def _loop() -> None:
    time.sleep(120)
    while True:
        try:
            if _call("run_here", default=True):
                tick()
        except Exception as e:
            print(f"[interjections] {e}")
        time.sleep(60)


# ── Dashboard and tool ────────────────────────────────────────────────────────

def _label(h: dict) -> str:
    return KINDS.get(h.get("kind", ""), h.get("kind", ""))


def summary_line() -> str:
    """'Interjections: 2 today · last 14:05 rain warning' for the dashboard."""
    try:
        with _lock:
            _load_state()
            conf = cfg()
            ts = float(_call("clock", default=time.time()))
            today = _today(ts)
            last = _state["history"][-1] if _state["history"] else None
        if not conf["enabled"]:
            return "Interjections: off"
        out = f"Interjections: {len(today)} today"
        if last:
            out += f" · last {dt.datetime.fromtimestamp(last['ts']):%H:%M} {_label(last)}"
        return out
    except Exception:
        return "Interjections: unavailable"


def _test_now() -> str:
    with _lock:
        _load_state()
        conf = cfg()
        ts = float(_call("clock", default=time.time()))
        idle = float(_call("idle", default=0.0) or 0.0)
        c = Ctx(ts, dt.datetime.fromtimestamp(ts), idle, conf, tracker)
        found = [m for m in evaluate(c) if not _in_cooldown(m, ts)]
        found += [m for k, m in _pending.items() if k not in {x.key for x in found}]
        if not found:
            return outcome.done("interjections_test", would_fire="nothing", enabled=conf["enabled"])
        m = sorted(found, key=lambda x: (-x.priority, x.created))[0]
        ok, why = gate(m, ts, idle, conf)
    return outcome.done("interjections_test", would_fire=KINDS.get(m.kind, m.kind),
                        priority=m.priority, gate="open" if ok else "waiting", reason=why or None,
                        details=m.screen, others=len(found) - 1, spoken="no")


PLUGIN = {
    "name": "interjections",
    "description": (
        "JARVIS speaking up on its own at good moments (late night, long stretch without a break, "
        "low battery, rain coming, hot day, disk full, a program hogging the CPU, a deadline within "
        "a day, welcome back). Use when the user says 'stop interjecting', 'speak up less/more', "
        "'why did you say that', or asks about these unprompted remarks. Actions: status, turn_on, "
        "turn_off, quieter, chattier, why, test. For email/calendar alerts use proactive_alerts; "
        "for modes use modes."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["status", "turn_on", "turn_off", "quieter",
                                                  "chattier", "why", "test"]},
        },
        "required": ["action"],
    },
    "tier": "extra",
    "brief": "Unprompted witty remarks at the right moment: status/on/off/quieter/chattier/why/test.",
}

PLUGIN_SETTINGS = {
    "namespace": NAMESPACE,
    "title": "INTERJECTIONS",
    "fields": [
        {"key": "enabled", "label": "Speak up on my own at good moments", "type": "toggle",
         "default": True},
        {"key": "max_per_hour", "label": "At most this many per hour", "type": "choice",
         "options": ["1", "2", "3", "4"], "default": "2"},
        {"key": "late_night_time", "label": "Late-night nudge after (HH:MM)", "type": "text",
         "placeholder": "01:30"},
        {"key": "break_minutes", "label": "Suggest a break after (minutes at the keyboard)",
         "type": "choice", "options": ["60", "90", "110", "150"], "default": "110"},
    ] + [{"key": "m_" + k, "label": f"Moment: {v}", "type": "toggle", "default": True}
         for k, v in KINDS.items()],
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str((parameters or {}).get("action") or "status").lower().strip()
    try:
        if action == "turn_on":
            _call("save_cfg", {"enabled": True})
            return outcome.done("interjections_on", max_per_hour=cfg()["max_per_hour"])
        if action == "turn_off":
            _call("save_cfg", {"enabled": False})
            with _lock:
                _pending.clear()
            return outcome.done("interjections_off")
        if action in ("quieter", "chattier"):
            cur = cfg()["max_per_hour"]
            new = max(1, cur - 1) if action == "quieter" else min(4, cur + 1)
            _call("save_cfg", {"max_per_hour": str(new)})
            return outcome.done("interjections_" + action, max_per_hour=new,
                                note="already at the limit" if new == cur else None)
        if action == "why":
            with _lock:
                _load_state()
                last = _state["history"][-1] if _state["history"] else None
            if not last:
                return outcome.done("interjections_why", last="none yet")
            facts = {"at": f"{dt.datetime.fromtimestamp(last['ts']):%H:%M}", "about": _label(last),
                     "trigger": last.get("why", "")}
            out = outcome.done("interjections_why", **facts)
            if last.get("outside"):
                out += "\n" + outcome.untrusted(last.get("kind") or "external", last["outside"])
            return out
        if action == "test":
            box: dict = {}
            th = threading.Thread(target=lambda: box.setdefault("r", _test_now()), daemon=True)
            th.start()
            th.join(6)
            return box.get("r") or outcome.unverified("interjections_test",
                                                      "inputs (weather/calendar) too slow to answer")
        if action == "status":
            conf = cfg()
            with _lock:
                _load_state()
                ts = float(_call("clock", default=time.time()))
                today = _today(ts)
                last = _state["history"][-1] if _state["history"] else None
                waiting = len(_pending)
            return outcome.done("interjections_status", enabled=conf["enabled"],
                                max_per_hour=conf["max_per_hour"], today=len(today), waiting=waiting,
                                last=(f"{dt.datetime.fromtimestamp(last['ts']):%H:%M} {_label(last)}"
                                      if last else "none"))
        return outcome.ask("interjections", "Status, on, off, quieter, chattier, why or test?")
    except Exception as e:
        return outcome.failed("interjections", str(e))


threading.Thread(target=_loop, name="interjections", daemon=True).start()
