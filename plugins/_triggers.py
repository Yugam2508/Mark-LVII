"""
plugins/_triggers.py — the moments that can start a protocol by themselves.

    "Start the study protocol when I open VS Code"        app opens / closes
    "Run the leaving protocol when I leave home"          arrive / leave (phone presence)
    "Run it when I'm back after an hour away"             back at this PC
    "10 minutes before my lab meeting, run meeting prep"  before a calendar event
    "When Prof Lim emails me, run the reply protocol"     an email arrives
    "When the battery drops below 20%, run power saver"   this PC's or the phone's battery
    "Run the gaming protocol when gaming mode starts"     a mode starts

parse() turns the words into a small dict, describe() turns it back into words, and
Watcher compares the world with how it was a moment ago. A trigger fires on the CHANGE:
an app that was already open when Jarvis started doesn't count as opening. Times of day
are not here on purpose; the `routines` tool already does those.

plugins/protocols.py owns the store and starts the loop. Everything the watcher looks at
comes in through `Probes`, so the tests can hand it a pretend world.
"""
from __future__ import annotations

import datetime as dt
import re
import time

APP_COOLDOWN = 5 * 60        # an app that is restarted doesn't start its protocol twice
CALENDAR_EVERY = 5 * 60
MAIL_EVERY = 2 * 60
MAIL_MAX_AGE = 60 * 60       # mail that came while the PC was off for longer is old news
MIN_AWAY = 20 * 60           # a walk to the bins is not coming home
EVENT_DEFAULT = 10

_ALIASES = {"vs code": "code", "visual studio code": "code", "word": "winword", "powerpoint": "powerpnt",
            "edge": "msedge", "microsoft edge": "msedge", "google chrome": "chrome", "teams": "ms-teams",
            "file explorer": "explorer", "android studio": "studio64", "terminal": "windowsterminal",
            "after effects": "afterfx", "calculator": "calculatorapp"}
_NUM = {"a": 1, "an": 1, "half an": 0.5, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10,
        "fifteen": 15, "twenty": 20, "thirty": 30}


class TimeOfDay(ValueError):
    """The words describe a clock time, which belongs to the routines tool."""


# ── words → trigger ───────────────────────────────────────────────────────────

def _minutes(text: str) -> float | None:
    """'10 minutes' / 'an hour' / 'half an hour' -> minutes."""
    m = re.search(r"(\d+(?:\.\d+)?|half an|an|a|one|two|three|five|ten|fifteen|twenty|thirty)\s*"
                  r"(hours?|hrs?|h|minutes?|mins?|m)\b", text)
    if not m:
        return None
    n = _NUM.get(m.group(1))
    n = float(m.group(1)) if n is None else n
    return n * 60 if m.group(2).startswith("h") else n


def _strip(text: str) -> str:
    return re.sub(r"^(?:my|the|a|an|any|next)\s+", "", text.strip(" .,'\"")).strip()


def parse(text: str) -> dict:
    """The trigger the words describe. Raises ValueError with a sentence to pass on."""
    t = " ".join(str(text or "").lower().replace("’", "'").split()).strip(" .")
    t = re.sub(r"^(?:when(?:ever)?|every time|each time|as soon as|once|if)\s+", "", t)
    if not t:
        raise ValueError("say when it should start")

    m = re.search(r"battery\b.*?(?:below|under|less than|at|to|hits|reaches)\s*(\d{1,3})", t)
    if m:
        level = int(m.group(1))
        if not 1 <= level <= 99:
            raise ValueError("the battery level must be between 1 and 99")
        return {"type": "battery", "below": level, "device": "phone" if "phone" in t else "pc"}

    m = re.search(r"(?:e-?mails? me|(?:an? )?(?:e-?mail|mail)s?(?: arrives?| comes?(?: in)?)? from|"
                  r"get (?:an? )?(?:e-?mail|mail) from)", t)
    if m:
        if "from" in m.group(0):
            who = re.sub(r"\s+(?:arrives?|comes? in|lands?)$", "", t[m.end():])
        else:
            who = t[:m.start()]
        about = ""
        a = re.search(r"\s+(?:about|with the subject|with subject|mentioning)\s+(.+)$", who) or \
            re.search(r"\s+(?:about|mentioning)\s+(.+)$", t[m.end():])
        if a:
            about = a.group(1)
            who = who.split(" about ")[0].split(" with ")[0].split(" mentioning ")[0]
        who = _strip(who)
        if who in ("", "someone", "anyone", "anybody", "somebody"):
            raise ValueError("whose email should start it?")
        return {"type": "email", "from": who, "about": _strip(about)}

    m = re.search(r"\bbefore\s+(.+)$", t)
    if m:
        what = _strip(m.group(1))
        if re.match(r"^\d{1,2}([:.]\d{2})?\s*(am|pm|o'clock)?$|^(noon|midnight|bed(time)?)$", what):
            raise TimeOfDay("a time of day")
        what = re.sub(r"^(?:calendar\s+)?(?:events?|meetings?|appointments?|anything|something)"
                      r"(?: (?:starts?|on my calendar))?$", "", what)
        what = re.sub(r"\s+starts?$", "", what)
        mins = _minutes(t[:m.start()])
        return {"type": "event", "minutes": int(max(1, min(720, mins or EVENT_DEFAULT))), "match": what}

    if re.search(r"\b(?:leave|leaving|left)\b.*\b(?:home|house|flat|apartment)\b|^i(?:'m)? (?:go|going|head|heading) out$", t):
        return {"type": "leave"}
    if re.search(r"\b(?:get|getting|come|coming|arrive|arriving|am|i'm|reach|got)\b.*\bhome\b", t):
        return {"type": "arrive"}

    if re.search(r"\b(?:back|return|sit down)\b", t):
        return {"type": "back", "minutes": int(max(2, min(1440, _minutes(t) or 30)))}

    m = re.search(r"\b(work|study|music|watching|gaming|normal) mode\b", t) or \
        re.search(r"^i (?:start|begin) (gaming)$", t)
    if m:
        return {"type": "mode", "mode": m.group(1)}

    if re.match(r"^(?:it'?s |it is |at )?\d{1,2}([:.]\d{2})?\s*(am|pm|o'clock)?\b|^(?:every|each) "
                r"(?:day|morning|evening|night|week|mon|tue|wed|thu|fri|sat|sun)", t):
        raise TimeOfDay("a time of day")

    m = re.search(r"^(?:i |we )?(open|start|launch|run|close|quit|exit|stop)s?\s+(?:up )?(.+)$", t)
    if m:
        verb, app = m.group(1), m.group(2)
    else:
        m = re.search(r"^(.+?)\s+(opens?|starts?|launches|is (?:open|running)|closes?|quits?|exits?|stops?|"
                      r"is closed)$", t)
        if m:
            verb, app = m.group(2), m.group(1)
    if m:
        app = _strip(app)
        if app:
            closing = bool(re.search(r"clos|quit|exit|stop", verb))
            return {"type": "app_close" if closing else "app_open", "app": app}
    raise ValueError("I can start it when an app opens or closes, you arrive or leave home, you're back at the PC, "
                     "before a calendar event, when someone emails you, on low battery, or when a mode starts")


def describe(t: dict) -> str:
    k = t.get("type")
    if k == "app_open":
        return f"when {t['app']} opens"
    if k == "app_close":
        return f"when {t['app']} closes"
    if k == "arrive":
        return "when you get home"
    if k == "leave":
        return "when you leave home"
    if k == "back":
        return f"when you're back at this PC after {t['minutes']}+ min away"
    if k == "event":
        return f"{t['minutes']} min before " + (f"'{t['match']}' on your calendar" if t.get("match")
                                                else "each calendar event")
    if k == "email":
        return f"when {t['from']} emails you" + (f" about {t['about']}" if t.get("about") else "")
    if k == "battery":
        return f"when the {'phone' if t.get('device') == 'phone' else 'PC'}'s battery drops below {t['below']}%"
    if k == "mode":
        return f"when {t['mode']} mode starts"
    return str(k)


def process_stem(name: str) -> str:
    """'VALORANT-Win64-Shipping.exe' -> 'valorant', 'obs64.exe' -> 'obs'."""
    s = (name or "").lower().strip()
    s = re.sub(r"\.exe$", "", s)
    s = re.sub(r"-win(?:64|32|gdk)-shipping$", "", s)
    return re.sub(r"(?<=[a-z])[-_]?(?:x64|x86|64|32)$", "", s)


def app_running(app: str, names: set[str]) -> bool:
    """Whether the app the user named is among these process names. Whole names only:
    'steam' must not be satisfied by SteamService, which always runs."""
    want = " ".join(app.lower().split())
    want = {re.sub(r"[^a-z0-9]", "", process_stem(w)) for w in (want, _ALIASES.get(want, want))}
    return any(re.sub(r"[^a-z0-9]", "", process_stem(n)) in want for n in names)


# ── the world ─────────────────────────────────────────────────────────────────

class Probes:
    """What the watcher looks at. Each returns None when it can't tell."""

    def processes(self) -> set[str] | None:
        try:
            import psutil
            return {p.info["name"] for p in psutil.process_iter(["name"]) if p.info.get("name")} or None
        except Exception:
            return None

    def home(self) -> str | None:
        try:
            from core.home import service
            if not service.setting("presence", False):
                return None
            s = service._presence.state
            return s if s in ("home", "away") else None
        except Exception:
            return None

    def idle(self) -> float | None:
        import sys
        if sys.platform != "win32":
            return None
        from core import presence
        return presence.idle_seconds()

    def mode(self) -> str | None:
        try:
            from plugins import modes
            return modes.current()
        except Exception:
            return None

    def battery(self, device: str) -> tuple[float, bool] | None:
        """(percent, charging)"""
        try:
            if device == "phone":
                from core import phone_state
                return (phone_state.battery, bool(phone_state.charging)) if phone_state.battery >= 0 else None
            import psutil
            b = psutil.sensors_battery()
            return (float(b.percent), bool(b.power_plugged)) if b else None
        except Exception:
            return None

    def events(self, now: float) -> list[dict] | None:
        """[{id, title, start}] timed events starting in the next 13 hours."""
        from plugins import _google_auth as gauth, calendar_control as cal
        svc = gauth.service("calendar", "v3") if gauth.libraries_installed() else None
        if svc is None:
            return None
        t0 = dt.datetime.fromtimestamp(now).astimezone()
        out = []
        for e in cal._fetch(svc, timeMin=t0.isoformat(), timeMax=(t0 + dt.timedelta(hours=13)).isoformat()):
            start = e.get("start", {}).get("dateTime")
            if start:
                out.append({"id": e["id"], "title": e.get("summary") or "",
                            "start": dt.datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp()})
        return out

    def mail(self, trig: dict) -> list[dict] | None:
        """[{id, at}] recent inbox mail that matches an email trigger."""
        from plugins import _google_auth as gauth
        svc = gauth.service("gmail", "v1") if gauth.libraries_installed() else None
        if svc is None:
            return None
        q = f"in:inbox newer_than:1d from:({_gmail_words(trig['from'])})"
        if trig.get("about"):
            q += f" ({_gmail_words(trig['about'])})"
        refs = svc.users().messages().list(userId="me", q=q, maxResults=5).execute().get("messages", [])
        out = []
        for r in refs:
            m = svc.users().messages().get(userId="me", id=r["id"], format="minimal").execute()
            out.append({"id": r["id"], "at": int(m.get("internalDate") or 0) / 1000})
        return out


def _gmail_words(text: str) -> str:
    """Plain words only, so a name can't add search operators of its own."""
    return " ".join(re.findall(r"[^\s(){}\[\]\":|<>]+", text)).lstrip("-")


# ── the watcher ───────────────────────────────────────────────────────────────

class Watcher:
    """tick() -> [(protocol, trigger)] that should start now.

    `seen` is the part worth keeping over a restart (which events and emails already
    started something); everything else is how the world looked last time."""

    def __init__(self, probes=None, clock=time.time, seen: dict | None = None):
        self.p, self.clock = probes or Probes(), clock
        self.seen: dict[str, float] = dict(seen or {})
        self.changed = False
        self._was: dict[str, object] = {}
        self._fired: dict[str, float] = {}
        self._home_since: tuple[str, float] | None = None
        self._events: tuple[float, list] = (0.0, [])
        self._mail_at: dict[str, float] = {}

    def _edge(self, key: str, value) -> bool:
        """True when `value` just became true. The first look only takes note."""
        before = self._was.get(key)
        self._was[key] = bool(value)
        return before is False and bool(value)

    def _once(self, key: str, now: float) -> bool:
        if key in self.seen:
            return False
        self.seen[key] = now
        self.seen = {k: v for k, v in self.seen.items() if now - v < 3 * 86400}
        self.changed = True
        return True

    def tick(self, triggers: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
        now = self.clock()
        kinds = {t.get("type") for _n, t in triggers}
        names = self.p.processes() if kinds & {"app_open", "app_close"} else None
        out = []
        moved = self._home_moved(now) if kinds & {"arrive", "leave"} else ""
        idle = self.p.idle() if "back" in kinds else None
        idle_before, self._was["idle"] = self._was.get("idle"), idle
        mode = self.p.mode() if "mode" in kinds else None
        for name, t in triggers:
            try:
                if self._check(name, t, now, names, moved, idle, idle_before, mode):
                    out.append((name, t))
            except Exception as e:      # Google down, say: this trigger waits, the others go on
                print(f"[Protocols] trigger '{name}' ({t.get('type')}): {type(e).__name__}: {e}")
        return out

    def _home_moved(self, now: float) -> str:
        state = self.p.home()
        if state is None:
            return ""
        if self._home_since is None:
            self._home_since = (state, now)
            return ""
        before, since = self._home_since
        if state == before:
            return ""
        self._home_since = (state, now)
        if state == "away":
            return "leave"
        return "arrive" if now - since >= MIN_AWAY else ""

    def _check(self, name, t, now, names, moved, idle, idle_before, mode) -> bool:
        k = t.get("type")
        key = f"{name}|{describe(t)}"
        if k in ("app_open", "app_close"):
            if names is None:
                return False
            running = app_running(t["app"], names)
            if not self._edge(key, running if k == "app_open" else not running):
                return False
            if now - self._fired.get(key, -1e9) < APP_COOLDOWN:
                return False
            self._fired[key] = now
            return True
        if k in ("arrive", "leave"):
            return moved == k
        if k == "back":
            return idle is not None and idle_before is not None \
                and idle_before >= t["minutes"] * 60 and idle < idle_before
        if k == "mode":
            return mode is not None and self._edge(key, mode == t["mode"])
        if k == "battery":
            got = self.p.battery(t.get("device") or "pc")
            if got is None:
                return False
            level, charging = got
            if not charging and t["below"] <= level < t["below"] + 5 and self._was.get(key):
                return False                  # hovering around the limit: wait until it is clearly above
            return self._edge(key, level < t["below"] and not charging)
        if k == "event":
            at, events = self._events
            if now - at >= CALENDAR_EVERY:
                self._events = (now, events)            # even a failed look waits its turn
                events = self.p.events(now) or []
                self._events = (now, events)
            words = (t.get("match") or "").lower().split()
            hit = False
            for e in events:
                if not all(w in e["title"].lower() for w in words):
                    continue
                if 0 <= e["start"] - now <= t["minutes"] * 60 and \
                        self._once(f"event|{key}|{e['id']}|{int(e['start'])}", now):
                    hit = True
            return hit
        if k == "email":
            if now - self._mail_at.get(key, -1e9) < MAIL_EVERY:
                return False
            self._mail_at[key] = now
            hit = False
            for m in self.p.mail(t) or []:
                fresh = m["at"] >= float(t.get("since") or 0) and now - m["at"] <= MAIL_MAX_AGE
                if fresh and self._once(f"mail|{key}|{m['id']}", now):
                    hit = True
            return hit
        return False
