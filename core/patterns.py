"""
core/patterns.py — what you ask Jarvis for at the same time again and again.

    asked(tool, args, result)   main.py reports each thing the USER asked for and that worked
    groups()                    the patterns in it: "AC on, around 23:05, every day, 12 of the last 14"
    offer(...)                  brings a new one up, once, when core/attention.py finds a good moment

WHAT IT LEARNS FROM
    Only requests made to Jarvis, by voice, typing or phone, and only the kinds listed in `step_for`: opening an
    app, the AC, lights, scenes, modes, music, locking the PC, volume, brightness, the phone's do-not-disturb and
    ringer, a home routine, the weather, a briefing. It never looks at what happens on the PC. What Jarvis does by
    itself (a routine, a reminder) is not a request, and a guest's request is not yours.

WHERE IT STAYS
    memory/noticed.json on this PC: when, and which step. Not synced, not in the backups, gone after KEEP_DAYS,
    and gone at once when you say "forget that" or switch this off.
    One thing is shared with your other devices: that something was offered or turned down, so that none of them
    offers it again (`shared`). It is a setting that counts as private, so the sync carries it encrypted or not at
    all, and it holds a hash and a time of day, not the request.

ON THE PHONE
    The phone app does the same for what you ask it while no PC is on, with its own notes (android/, Noticed.kt and
    NoticedBook.kt). Both must give the answers in core/patterns_cases.json: change them together.

HOW IT DECIDES (counting, no model)
    The day runs from 4 in the morning, so ten past midnight belongs to the evening before. For each step: the
    WIDTH minutes of the day that cover the most days. It is a pattern when those days fill at least USUAL of a
    fair set of days (every day, weekdays, weekends, or certain weekdays), it still happens, and the same thing
    isn't asked for all day long anyway. Steps with the same days and nearly the same time become one routine.

plugins/noticed_patterns.py has the voice side and makes the routine after a yes. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

NAMESPACE = "noticed"
SHARED = "noticed_private"      # "private" makes plugins/device_sync.py treat it as a secret
MAX_SHARED = 300
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "memory" / "noticed.json"
PATH = DEFAULT_PATH

KEEP_DAYS = 35
KEEP_LINES = 4000
SAME_ASK_MIN = 20            # the same thing again this soon is one request, repeated
DAY_STARTS = 4 * 60
WIDTH = 90
USUAL = 0.7
SHARE = 0.3                  # of all times it's asked for on those days, this much falls in the window
TOGETHER_MIN = 20
SETTLED_MIN = 120            # "that one" also means a bit earlier or later
OFFER_GAP_S = 20 * 3600      # at most one offer a day

EVERY, WEEK, WEEKEND = frozenset(range(1, 8)), frozenset(range(1, 6)), frozenset({6, 7})
_DAY = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_lock = threading.RLock()


# ── one request, as a step ────────────────────────────────────────────────────

def step_for(tool: str, args: dict) -> Optional[dict]:
    """The request as a home routine step ({"text", "type", "tool", "args"}), or None when it isn't a kind
    worth repeating by itself. Only the arguments named here are kept."""
    a = {k: v for k, v in (args or {}).items() if v not in (None, "")}
    act = str(a.get("action") or "").strip().lower()

    def tool_step(text: str, **kept) -> dict:
        return {"text": text, "type": "tool", "tool": tool, "args": kept}

    if tool == "open_app":
        app = " ".join(str(a.get("app_name") or "").split())
        if app and len(app) <= 40 and not re.search(r"[:/\\;]", app):
            return tool_step(f"open {app}", app_name=app)
    elif tool == "aircon" and act in ("", "send"):
        from plugins.aircon import _name
        name = _name(str(a.get("command") or ""), a.get("temperature"))
        if name.startswith("temp_"):
            return tool_step(f"AC to {name[5:]}", action="send", temperature=int(name[5:]))
        if name in ("on", "off", "cool", "dry", "fan", "auto", "eco", "sleep", "turbo", "quiet"):
            return tool_step(f"AC {name}", action="send", command=name)
    elif tool == "home_assistant" and act in ("turn_on", "turn_off", "scene"):
        what = " ".join(str(a.get("target") or "").lower().split())
        if what and len(what) <= 40 and not (a.get("brightness") or a.get("color")):
            text = f"scene {what}" if act == "scene" else f"{what} {act[5:]}"
            return tool_step(text, action=act, target=what)
    elif tool == "modes" and act == "set" and a.get("mode"):
        mode = str(a["mode"]).strip().lower()
        return tool_step(f"{mode} mode", action="set", mode=mode)
    elif tool == "spotify_control":
        if act == "play" and a.get("query") and len(str(a["query"])) <= 60:
            return tool_step(f"play {a['query']} on Spotify", action="play", query=str(a["query"]))
        if act == "pause":
            return tool_step("pause music", action="pause")
    elif tool == "computer_settings":
        if act == "lock_screen":
            return tool_step("lock the PC", action=act)
        if act == "sleep_display":
            return tool_step("screen off", action=act)
        level = re.fullmatch(r"\s*(\d{1,3})\s*%?\s*", str(a.get("value") or ""))
        if act in ("volume_set", "brightness_set") and level:
            return tool_step(f"{act[:-4]} {int(level[1])}", action=act, value=level[1])
    elif tool == "phone_control":
        if act == "dnd" and isinstance(a.get("on"), bool):
            return tool_step(f"phone do not disturb {'on' if a['on'] else 'off'}", action="dnd", on=a["on"])
        if act == "ringer" and a.get("mode") in ("silent", "vibrate", "normal"):
            return tool_step(f"phone {a['mode']}", action="ringer", mode=a["mode"])
    elif tool == "home_routines" and act == "run" and a.get("name"):
        from core.home import store
        k = store.find(str(a["name"]), store.load()) or store.key(str(a["name"]))
        return tool_step(f"run {k}", action="run", name=k) if k else None
    elif tool == "weather_report" and str(a.get("time") or "today") in ("now", "today"):
        where = " ".join(str(a.get("city") or "").split())[:40]
        return {"text": "tell me today's weather" + (f" in {where}" if where else ""), "type": "ask"}
    elif tool == "daily_briefing":
        return {"text": "give me my briefing", "type": "ask"}
    elif tool == "sitrep":
        return {"text": "give me a sitrep", "type": "ask"}
    return None


class ByItself(str):
    """A command that an automation on the phone sent: not a request of the user's."""


def _key(text: str) -> str:
    """"Open Google Chrome" and "open chrome" are the same request."""
    t = " ".join(str(text).lower().split())
    return re.sub(r"^open (?:google |microsoft |the )?(.+?)(?: app| browser)?$", r"open \1", t)


# ── the file ──────────────────────────────────────────────────────────────────

def _load() -> dict:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {"asks": list(d.get("asks") or []), "settled": list(d.get("settled") or []),
                    "last_offer": float(d.get("last_offer") or 0)}
    except (OSError, ValueError, TypeError):
        pass
    return {"asks": [], "settled": [], "last_offer": 0.0}


def _save(d: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PATH)


def enabled() -> bool:
    try:
        from memory.config_manager import get_plugin_setting
        return get_plugin_setting(NAMESPACE, "enabled", True) not in (False, "false", 0)
    except Exception:
        return False


def switch(on: bool) -> None:
    """Off also drops what was noted; what you asked to forget stays forgotten."""
    from memory.config_manager import save_plugin_config
    save_plugin_config(NAMESPACE, {"enabled": bool(on)})
    if not on:
        with _lock:
            _save({**_load(), "asks": []})


# ── with the other devices ────────────────────────────────────────────────────

def _mark(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def shared() -> dict:
    """{"<hash of the step>@<minute>": "offered" or "forgotten"}: all that other devices get to know."""
    try:
        from memory.config_manager import get_plugin_config
        return _valid(get_plugin_config(SHARED))
    except Exception:
        return {}


def _valid(data) -> dict:
    return {k: v for k, v in (data.items() if isinstance(data, dict) else ())
            if isinstance(k, str) and re.fullmatch(r"[0-9a-f]{12}@\d{1,4}", k) and v in ("offered", "forgotten")}


def share(data) -> bool:
    """Take in what another device settled, or what was settled here. True when something was new."""
    have = shared()
    new = {k: v for k, v in _valid(data).items() if have.get(k) not in (v, "forgotten")}
    new = dict(list(new.items())[:max(0, MAX_SHARED - len(have))])
    if new:
        from memory.config_manager import save_plugin_config
        save_plugin_config(SHARED, new)
    return bool(new)


def _known(d: dict) -> list:
    """Everything settled, here and elsewhere: (hash, minute, how)."""
    return ([(_mark(str(s.get("key"))), int(s.get("minute") or 0), s.get("how")) for s in d["settled"]]
            + [(k.split("@")[0], int(k.split("@")[1]), how) for k, how in shared().items()])


def asked(tool: str, args: dict, result: str = "status=done", now: Optional[dt.datetime] = None) -> bool:
    """The user asked for this and it was done. True when it was noted. Never raises."""
    try:
        if os.environ.get("JARVIS_TESTING") and PATH == DEFAULT_PATH:
            return False                          # the self-tests are not this user's habits
        step = step_for(tool, args)
        if step is None or not enabled():
            return False
        from core.home.runner import STATUS_OK, _status
        if _status(result) not in STATUS_OK or "[CONFIRMATION_PENDING]" in str(result):
            return False
        now = now or dt.datetime.now()
        shifted = now - dt.timedelta(minutes=DAY_STARTS)
        if _settled(_key(step["text"]), shifted.hour * 60 + shifted.minute, _known(_load())) == "forgotten":
            return False
        oldest = (now - dt.timedelta(days=KEEP_DAYS)).isoformat(timespec="minutes")
        with _lock:
            d = _load()
            d["asks"] = [x for x in d["asks"] if x.get("at", "") >= oldest][-KEEP_LINES + 1:]
            d["asks"].append({"at": now.isoformat(timespec="minutes"), "step": step})
            _save(d)
        return True
    except Exception as e:
        print(f"[Noticed] not noted: {type(e).__name__}: {e}")
        return False


# ── the patterns ──────────────────────────────────────────────────────────────

@dataclass
class Pattern:
    """One step at one time of day. Minutes count from the start of the day at 4:00."""
    step: dict
    days: frozenset              # weekdays (1 = Monday) the day began on
    minute: int                  # the middle one
    first: int
    last: int
    hits: set                    # the dates it happened on
    of: int                      # how many such days there were

    @property
    def text(self) -> str:
        return self.step["text"]


@dataclass
class Group:
    """What would become one routine."""
    parts: list[Pattern]
    status: str = "new"          # new, offered
    id: str = field(default="")

    def __post_init__(self):
        self.id = hashlib.sha1("|".join(sorted(_key(p.text) for p in self.parts) + [str(self.at)]).encode()).hexdigest()[:6]

    @property
    def steps(self) -> list[dict]:
        return [dict(p.step) for p in self.parts]

    @property
    def _minute(self) -> int:
        return (round(self.parts[0].minute / 5) * 5 + DAY_STARTS) % 1440

    @property
    def at(self) -> str:
        return f"{self._minute // 60:02d}:{self._minute % 60:02d}"

    @property
    def days(self) -> list[int]:
        """The weekdays by the calendar: Friday's ten past midnight is on Saturday."""
        late = self._minute < DAY_STARTS
        return sorted(d % 7 + 1 if late else d for d in self.parts[0].days)

    @property
    def routine(self) -> str:
        """The home routine this is about, when it is "run goodnight" every night."""
        s = self.parts[0].step
        return str(s["args"]["name"]) if s.get("tool") == "home_routines" else ""

    def why(self) -> str:
        p = self.parts[0]
        return (f"{len(p.hits)} of the last {p.of} {_days_noun(p.days)}, between {_clock(p.first)} and {_clock(p.last)}")


def _clock(minute: int) -> str:
    m = (minute + DAY_STARTS) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def _days_noun(days) -> str:
    days = frozenset(days)
    return ("days" if days == EVERY else "weekdays" if days == WEEK else "weekend days" if days == WEEKEND
            else " and ".join(_DAY[d - 1] + "s" for d in sorted(days)))


def days_text(days) -> str:
    days = frozenset(days)
    return ("every day" if days == EVERY else "on weekdays" if days == WEEK else "at weekends" if days == WEEKEND
            else "on " + " and ".join(_DAY[d - 1] + "s" for d in sorted(days)))


def _points(asks: list, now: dt.datetime) -> tuple[dict, dict]:
    """{step: [(date, minute)]} by the day that starts at 4:00, and the newest wording of each step."""
    points, steps, last = defaultdict(list), {}, {}
    for x in sorted(asks, key=lambda x: str(x.get("at"))):
        try:
            at, step = dt.datetime.fromisoformat(x["at"]), x["step"]
            k = _key(step["text"])
        except (KeyError, TypeError, ValueError):
            continue
        if at > now:
            continue
        steps[k] = step
        if k in last and at - last[k] < dt.timedelta(minutes=SAME_ASK_MIN):
            continue
        last[k] = at
        shifted = at - dt.timedelta(minutes=DAY_STARTS)
        points[k].append((shifted.date(), shifted.hour * 60 + shifted.minute))
    return points, steps


def _window(points: list) -> list:
    """The points inside the WIDTH minutes that cover the most days; the tightest of those."""
    best, score = [], (0, 0)
    ordered = sorted(points, key=lambda p: p[1])
    for i, (_d, start) in enumerate(ordered):
        inside = [p for p in ordered[i:] if p[1] <= start + WIDTH]
        s = (len({d for d, _m in inside}), start - inside[-1][1])
        if s > score or not best:
            best, score = inside, s
    return best


def _which_days(hits: set, today: dt.date) -> Optional[tuple[frozenset, set, int]]:
    """(weekdays, the dates that count, how many such days there were) or None."""
    for span in (14, 28):
        since = today - dt.timedelta(days=span - 1)
        got = {d for d in hits if d >= since}
        if not got:
            continue
        first = min(got)
        fair = [first + dt.timedelta(days=i) for i in range((today - first).days + 1)]
        if today not in got:
            fair = fair[:-1]                         # today isn't over

        def count(days) -> tuple[int, int]:
            return sum(1 for d in got if d.isoweekday() in days), sum(1 for d in fair if d.isoweekday() in days)

        def usual(days, least: int) -> bool:
            n, of = count(days)
            lately = [d for d in fair if d.isoweekday() in days][-3:]
            return n >= least and n >= USUAL * of and any(d in got for d in lately)

        def result(days):
            n, of = count(days)
            return frozenset(days), {d for d in got if d.isoweekday() in days}, of

        end, ends = count(WEEKEND)
        if ends >= 2:                                # before a weekend has passed, weekdays and every day look alike
            if usual(EVERY, 6) and end >= ends / 2:
                return result(EVERY)
            if usual(WEEK, 5) and end < ends / 2:
                return result(WEEK)
        if span == 28:
            if usual(WEEKEND, 4):
                return result(WEEKEND)
            some = {d for d in range(1, 8) if usual({d}, 3)}
            if some:
                return result(some)
    return None


def find(now: Optional[dt.datetime] = None) -> list[Pattern]:
    now = now or dt.datetime.now()
    today = (now - dt.timedelta(minutes=DAY_STARTS)).date()
    with _lock:
        points, steps = _points(_load()["asks"], now)
    out = []
    for k, left in points.items():
        total = left
        for _ in range(3):                           # "AC on" in the morning and at night are two patterns
            inside = _window(left)
            if not inside:
                break
            left = [p for p in left if p not in inside]
            got = _which_days({d for d, _m in inside}, today)
            if got is None:
                continue
            days, hits, of = got
            mine = sorted(m for d, m in inside if d in hits)
            asked_for = [p for p in total if p[0].isoweekday() in days and p[0] >= min(hits)]
            if len(mine) < SHARE * len(asked_for):
                continue
            out.append(Pattern(steps[k], days, mine[len(mine) // 2], mine[0], mine[-1], hits, of))
    return sorted(out, key=lambda p: (p.minute, p.text))


def _against(a: dict, b: dict) -> bool:
    """One undoes the other: "AC on" and "AC off" are never one routine."""
    x, y = a.get("args") or {}, b.get("args") or {}
    tool = a.get("tool")
    if not tool or tool != b.get("tool"):
        return False
    if tool == "aircon":
        return "off" in (x.get("command"), y.get("command"))
    if tool == "home_assistant":
        return x.get("target") == y.get("target")
    if tool in ("computer_settings", "phone_control"):
        return x.get("action") == y.get("action")
    return tool in ("modes", "spotify_control")


def _joins(group: list[Pattern], p: Pattern) -> bool:
    a = group[0]
    both = len(a.hits & p.hits)
    return (p.days == a.days and p.minute - a.minute <= TOGETHER_MIN and both >= USUAL * max(len(a.hits), len(p.hits))
            and "home_routines" not in (a.step.get("tool"), p.step.get("tool"))
            and not any(_against(q.step, p.step) for q in group))


def _near(a: int, b: int, within: int) -> bool:
    return min((a - b) % 1440, (b - a) % 1440) <= within


def _settled(key: str, minute: int, known: list) -> str:
    mark = _mark(key)
    hows = [how for m, at, how in known if m == mark and _near(at, minute, SETTLED_MIN)]
    return "forgotten" if "forgotten" in hows else "offered" if hows else "new"


def _already_runs(p: Pattern, routines: dict) -> bool:
    """A timed home routine does this by itself around then."""
    at = (p.minute + DAY_STARTS) % 1440
    for k, r in routines.items():
        try:
            h, m = str(r.get("at") or "").split(":")
            if not r.get("enabled", True) or not _near(int(h) * 60 + int(m), at, WIDTH):
                continue
        except ValueError:
            continue
        if p.step.get("tool") == "home_routines":
            if p.step["args"].get("name") == k:
                return True
        elif any(_key(s.get("text", "")) == _key(p.text) or
                 (s.get("tool") and (s.get("tool"), s.get("args")) == (p.step.get("tool"), p.step.get("args")))
                 for s in r.get("steps") or []):
            return True
    return False


def groups(now: Optional[dt.datetime] = None) -> list[Group]:
    """Everything noticed that isn't forgotten or already done by a routine, by time of day."""
    from core.home import store
    routines = store.load()
    with _lock:
        known = _known(_load())
    by: dict[str, list[list[Pattern]]] = {"new": [], "offered": []}
    for p in find(now):
        how = _settled(_key(p.text), p.minute, known)
        if how == "forgotten" or _already_runs(p, routines):
            continue
        home = next((g for g in by[how] if _joins(g, p)), None)
        if home is None:
            by[how].append([p])
        else:
            home.append(p)
    return sorted((Group(g, how) for how, gs in by.items() for g in gs), key=lambda g: g.parts[0].minute)


# ── answers ───────────────────────────────────────────────────────────────────

def settle(g: Group, how: str = "offered") -> None:
    """Not brought up again. "forgotten" also drops the requests it was seen in, and never learns it again."""
    keys = {_key(p.text): p.minute for p in g.parts}
    with _lock:
        d = _load()
        d["settled"] = [s for s in d["settled"] if not (s.get("key") in keys and s.get("how") == how
                                                        and _near(int(s.get("minute") or 0), keys[s["key"]], 5))]
        d["settled"] += [{"key": k, "minute": m, "how": how} for k, m in keys.items()]
        if how == "forgotten":
            def of_it(x) -> bool:
                try:
                    at = dt.datetime.fromisoformat(x["at"]) - dt.timedelta(minutes=DAY_STARTS)
                    m = keys.get(_key(x["step"]["text"]))
                    return m is not None and _near(at.hour * 60 + at.minute, m, SETTLED_MIN)
                except (KeyError, TypeError, ValueError):
                    return True
            d["asks"] = [x for x in d["asks"] if not of_it(x)]
        _save(d)
    try:
        share({f"{_mark(k)}@{m}": how for k, m in keys.items()})
    except Exception as e:                       # settled here all the same
        print(f"[Noticed] not shared: {type(e).__name__}: {e}")


def forget_all() -> int:
    """Every noted request. What was offered or forgotten before stays settled."""
    with _lock:
        d = _load()
        n = len(d["asks"])
        _save({**d, "asks": []})
    return n


def next_offer(now: Optional[dt.datetime] = None) -> Optional[Group]:
    """The strongest new pattern, unless one was offered in the last day."""
    now = now or dt.datetime.now()
    if not enabled() or now.timestamp() - _load()["last_offer"] < OFFER_GAP_S:
        return None
    new = [g for g in groups(now) if g.status == "new"]
    return max(new, key=lambda g: (len(g.parts), len(g.parts[0].hits)), default=None)


def told(g: Group, now: Optional[float] = None) -> None:
    settle(g, "offered")
    with _lock:
        _save({**_load(), "last_offer": now or time.time()})
