"""
core/home/service.py — home routines on this machine: runs them, and starts them on their triggers.

TRIGGERS
    voice      "Jarvis, goodnight" / "I'm home" (plugins/home_routines.py)
    time       "run goodnight at 23:30 on weeknights"
    presence   the phone joins or leaves home Wi-Fi (core/home/presence.py, reported by the Jarvis app)
    alexa      "Alexa, tell Jarvis goodnight" (core/home/alexa.py, dashboard /api/home/alexa)
    webhook    POST /api/home/run with the home key — Home Assistant, Tasker, IFTTT, a Stream Deck button

THE AC NEEDS THE PHONE IN THE ROOM
    The phone's IR blaster is the AC remote. When "leaving" runs because the phone LEFT home, the phone is
    in your pocket down the road, and "AC on" on arrival fires while you're still at the door. So on presence
    triggers the AC steps are skipped (and said so) unless "an IR blaster stays in the room" is ticked in
    the settings — for when a Wi-Fi IR blaster or the Raspberry Pi with an IR LED does it instead.

WHERE THIS RUNS
    Today: the PC in hub mode (docs/HUB.md). Later: the Raspberry Pi. Everything under core/home is standard
    library apart from this file's Host, which is the one piece the Pi swaps for a networked one.
"""
from __future__ import annotations

import hmac
import secrets
import threading
import time
from datetime import datetime

from core import hub_care
from core.home import alexa as A
from core.home import link
from core.home import phone_clock
from core.home import presence as P
from core.home import runner
from core.home import store

NAMESPACE = "home_routines"
LATE_LIMIT = 15 * 60          # a timed routine missed by more than this (PC asleep) is skipped, not run late
TICK = 20.0
PHONE_GRACE = 180             # just after a start, a timed routine waits this long for the phone to link

_lock = threading.RLock()
_running: dict[str, threading.Event] = {}      # routine -> cancel flag, while it runs
_next: dict[str, float] = {}                   # routine -> next timed run (epoch)
_presence = P.Presence()
_started = False
_looked = False               # has this process compared the timed routines with when it last looked?
_began = time.time()
_log_lines: list[str] = []


def setting(key: str, default=None):
    try:
        from memory.config_manager import get_plugin_setting
        v = get_plugin_setting(NAMESPACE, key, default)
        return default if v in (None, "") else v
    except Exception:
        return default


def _save_setting(values: dict) -> None:
    try:
        from memory.config_manager import save_plugin_config
        save_plugin_config(NAMESPACE, values)
    except Exception:
        pass


def _log(text: str) -> None:
    _log_lines.append(time.strftime("%H:%M ") + text)
    del _log_lines[:-50]
    try:
        from core import addons
        addons.log(text)
    except Exception:
        print(text)


# ── the host: how steps reach the tools on this machine ──────────────────────

class DesktopHost:
    def __init__(self, cancel: threading.Event):
        self.cancel = cancel

    def call_tool(self, name: str, args: dict) -> str:
        from core import addons
        p = addons.player()
        run_tool = getattr(p, "run_tool", None) if p is not None else None
        if callable(run_tool):
            return run_tool(name, args)
        # No HUD (tests, a headless hub): load the plugin straight from plugins/.
        import importlib
        try:
            mod = importlib.import_module(f"plugins.{name}")
        except ImportError:
            return A._failed(name, f"the {name} tool isn't installed on this computer")
        return mod.run(args, player=None, session_memory=None)

    def say(self, text: str) -> bool:
        from core import addons
        return addons.tell(text, f"[HOME ROUTINE] Say this to the user now, briefly, in their language: {text}")

    def ask(self, text: str) -> bool:
        from core import addons
        return addons.say("[HOME ROUTINE — set up by the user earlier] Do these now with your tools, in order, "
                          "without asking between them, then say in one sentence what was done:\n" + text)

    def echo(self, text: str) -> str:
        return A.announce(text, setting("vm_token", ""), setting("vm_device", ""))

    def alexa(self, routine: str) -> str:
        return A.trigger(routine, setting("vm_token", ""), A.parse_pairs(setting("vm_triggers", "")))

    def sleep(self, seconds: float) -> None:
        self.cancel.wait(seconds)

    def log(self, text: str) -> None:
        _log(text)


# ── running ──────────────────────────────────────────────────────────────────

def _steps_for(r: dict, source: str) -> tuple[list[dict], list[str]]:
    """The steps to run for this trigger, and the ones left out (with why)."""
    if source in ("arrive", "leave") and not setting("ir_in_room", False):
        keep, skipped = [], []
        for s in r.get("steps") or []:
            if s.get("type") == "tool" and s.get("tool") in ("aircon", "ac_comfort"):
                skipped.append(s.get("text", ""))
            else:
                keep.append(s)
        return keep, skipped
    return list(r.get("steps") or []), []


def run_routine(name: str, source: str = "voice", host_factory=None, wait: float = 0.0, due: float = 0) -> dict:
    """Start a routine in the background. Returns {ok, name, results?, error?}.

    With `wait`, waits that long for it to finish so a voice reply can say how it went.

    With another computer as the hub, its version of the routine runs, but here: "lock the pc" is about the
    PC you are at, while the AC, remotes and phone steps go through the hub by themselves (core/home/link.py).
    `due`: when a timed run should have started, so the phone can tell whether it has done it by itself already.
    """
    shared = link.routine(name) if source in ("voice", "manual") and not store.stays_here(name) else None
    if shared is not None and not shared.get("found"):
        return {"ok": False, "error": f"no home routine called '{name}'", "have": shared.get("have") or []}
    with _lock:
        routines = store.load()
        if shared is not None:
            k = str(shared["name"])
            routines[k] = {**shared["routine"], "from_hub": True}
            store.save(routines)                # so it still works here by name when the hub is away
        else:
            k = store.find(name, routines)
        if k is None:
            k2 = store.key(name)
            tpl = store.from_template(k2)
            if tpl is None:
                return {"ok": False, "error": f"no home routine called '{name}'",
                        "have": sorted(routines) or sorted(store.TEMPLATES)}
            routines[k2] = tpl          # first use of a starter routine saves it, so it can be edited
            store.save(routines)
            k = k2
        r = routines[k]
        if not r.get("enabled", True) and source not in ("voice", "manual"):
            return {"ok": False, "error": f"{k} is switched off"}
        if k in _running:
            return {"ok": False, "error": f"{k} is already running"}
        cancel = threading.Event()
        _running[k] = cancel
        steps, skipped = _steps_for(r, source)

    box: dict = {}
    make_host = host_factory or DesktopHost

    def go():
        try:
            _log(f"[Home] Routine '{k}' started ({source})")
            with phone_clock.during(phone_clock.due_key("routine", k, due) if due else ""):
                res = runner.run(steps, make_host(cancel), should_stop=cancel.is_set)
            res += [{"text": t, "ok": False, "note": "skipped: the phone (the AC remote) isn't in the room"}
                    for t in skipped]
            box["results"] = res
            record_run(k, source, res)
            if shared is not None:
                link.ran(k, source, res)
            text = runner.summary(k, res)
            _log("[Home] " + text)
            try:
                from core import addons
                addons.show(f"HOME — {k.upper()}", "\n".join(
                    f"{'✓' if x['ok'] else '✗'} {x['text']}" + (f"  ({x['note']})" if x['note'] else "") for x in res))
            except Exception:
                pass
        finally:
            with _lock:
                _running.pop(k, None)

    t = threading.Thread(target=go, name=f"home-{k}", daemon=True)
    t.start()
    if wait:
        t.join(wait)
    out = {"ok": True, "name": k, "steps": len(steps), "source": source}
    if "results" in box:
        out["results"] = box["results"]
    if skipped:
        out["skipped"] = skipped
    return out


def record_run(name: str, source: str, results: list) -> None:
    with _lock:
        d = store.load()
        if name not in d:
            tpl = store.from_template(name)
            if tpl is None:
                return
            d[name] = tpl
        d[name].update(runs=int(d[name].get("runs") or 0) + 1, last_run=time.time(),
                       last_source=source, last_results=results)
        store.save(d)


def running() -> list[str]:
    with _lock:
        return sorted(_running)


def next_run(name: str) -> float | None:
    """When the timed run of a routine is next due (epoch), or None."""
    return _next.get(name) or None


def cancel(name: str = "") -> list[str]:
    with _lock:
        names = [n for n in _running if not name or store.key(name) == n]
        for n in names:
            _running[n].set()
        return names


# ── presence ─────────────────────────────────────────────────────────────────

def home_prefixes() -> list[str]:
    raw = str(setting("home_networks", "") or "")
    got = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
    if got:
        return got
    try:
        from dashboard.server import _local_ip
        pre = P.prefix_of(_local_ip())
        return [pre] if pre else []
    except Exception:
        return []


def on_network(wifi: bool, ip: str) -> str:
    """The phone's network changed (or it just reconnected). Returns what happened, for the log."""
    if not setting("presence", False):
        return ""
    at_home = P.on_home_network(bool(wifi), str(ip or ""), home_prefixes())
    events = _presence.report(at_home)
    for ev in events:
        _fire_presence(ev)
    return f"phone {'home' if at_home else 'away'}" + (f", fired {events}" if events else "")


def _fire_presence(event: str) -> None:
    routines = store.load()
    for k in store.by_presence(event, routines):
        if routines[k].get("from_hub"):         # the hub's own copy is the one that starts by itself
            continue
        run_routine(k, source=event)


def note_said(name: str) -> None:
    """A routine said by voice also tells presence where the user is, so the phone's next report agrees."""
    k = store.key(name)
    if k in ("home", "morning"):
        _presence.set("home")
    elif k == "leaving":
        _presence.set("away")


def presence_state() -> str:
    return _presence.describe()


# ── time ─────────────────────────────────────────────────────────────────────

def _rule(r: dict) -> dict | None:
    if not r.get("at"):
        return None
    return {"type": "weekly", "time": r["at"], "days": r.get("days") or [1, 2, 3, 4, 5, 6, 7]}


def next_time(r: dict, after: datetime) -> float | None:
    from core.routines import rules as R
    rule = _rule(r)
    if rule is None:
        return None
    nxt = R.next_fire(rule, after)
    return nxt.timestamp() if nxt else None


def _last_due(r: dict, after: float, now: float) -> float | None:
    """The latest time in (after, now] this routine was due, or None."""
    found, t = None, next_time(r, datetime.fromtimestamp(after).astimezone())
    while t and t <= now:
        found, t = t, next_time(r, datetime.fromtimestamp(t + 1).astimezone())
    return found


def _waits_for_phone(r: dict) -> bool:
    """Has steps for the phone, and no phone is linked yet."""
    from core import addons
    d = getattr(addons.assistant(), "_dashboard", None)
    return d is not None and not getattr(d, "_phones", None) and any(
        s.get("tool") in ("aircon", "ac_comfort", "ir_remote", "phone_control") for s in r.get("steps") or [])


tick_lock = threading.RLock()           # held while the home moves to another computer (core/home/move.py)


def start_again() -> None:
    """The routines were just replaced: work out what is due from the last look, as after a start."""
    global _looked
    _next.clear()
    _looked = False


def tick(now: float | None = None) -> None:
    with tick_lock:
        _tick(now)


def _tick(now: float | None = None) -> None:
    now = time.time() if now is None else now
    for ev in _presence.tick():
        _fire_presence(ev)
    global _looked
    routines = store.load()
    dt = datetime.fromtimestamp(now).astimezone()
    looked = hub_care.seen("home_routines", now)
    if not _looked:                              # Jarvis was off: what fell due since then?
        _looked = True
        for k, r in routines.items() if looked else ():
            if r.get("enabled", True) and r.get("at") and not r.get("from_hub"):
                _next[k] = _last_due(r, looked, now) or next_time(r, dt) or 0
    for k, r in routines.items():
        if not r.get("enabled", True) or not r.get("at") or r.get("from_hub"):
            _next.pop(k, None)
            continue
        due = _next.get(k)
        if due is None:
            _next[k] = next_time(r, dt) or 0
            continue
        if not due or now < due:
            continue
        if now - due > LATE_LIMIT:
            due = _last_due(r, due - 1, now) or due          # off for two days: is today's still on time?
        this_one = phone_clock.due_key("routine", k, due)
        if now - due > LATE_LIMIT and phone_clock.ran(this_one):
            _log(f"[Home] '{k}' was run by the phone")
        elif now - due > LATE_LIMIT:
            _log(f"[Home] '{k}' skipped: missed by {int((now - due) // 60)} min (this computer was off or asleep)")
            hub_care.missed(k, f"The {k} routine at {r['at']} was skipped: Jarvis was off or asleep.",
                            {"text": "Run it now", "do": {"do": "routine", "name": k}}, due=this_one)
        elif now - _began < PHONE_GRACE and _waits_for_phone(r):
            continue
        else:
            hub_care.seen("home_routines", now, acting=True)     # "goodnight" may switch this computer off
            run_routine(k, source="time", due=due)
        _next[k] = next_time(r, dt) or 0


def reschedule(name: str) -> None:
    _next.pop(store.key(name), None)


def _loop() -> None:
    while True:
        try:
            tick()
        except Exception as e:
            print(f"[Home] tick: {e}")
        time.sleep(TICK)


def start() -> None:
    """Start the trigger loop once per process (the plugin calls this when it loads)."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="home-routines", daemon=True).start()


# ── webhook and Alexa (called by dashboard/server.py) ────────────────────────

def webhook_key(create: bool = False) -> str:
    k = str(setting("webhook_key", "") or "")
    if not k and create:
        k = secrets.token_urlsafe(24)
        _save_setting({"webhook_key": k})
    return k


def webhook(key: str, routine: str) -> tuple[int, dict]:
    want = webhook_key()
    if not want or not hmac.compare_digest(str(key or ""), want):
        return 401, {"error": "wrong or missing home key"}
    if not str(routine or "").strip():
        return 400, {"error": "say which routine"}
    r = run_routine(routine, source="webhook")
    return (200 if r.get("ok") else 404), r


def alexa_request(body: bytes, headers: dict) -> tuple[int, dict, dict | None]:
    code, resp, action = A.handle_skill(body, headers, str(setting("alexa_skill_id", "") or ""))
    if action and action.get("routine"):
        r = run_routine(action["routine"], source="alexa")
        if not r.get("ok"):
            resp = A._speech(f"Jarvis says: {r.get('error', 'that did not work')}.")
        action = None
    return code, resp, action
