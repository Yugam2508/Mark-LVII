"""
core/bigscreen.py — what the big screen (gui/bigscreen.py) shows, and when.

    Director    decides which panels are up: what is being talked about, the tool Jarvis just used, what the
                user asked for, and the few things worth a look by themselves (a task finishing, a new song,
                the next event getting close). Pure logic with the clock passed in.
    Feed        gathers the data for the five panels while the screen is open, from what the rest of Jarvis
                already knows: calendar, to-dos, deadlines, the home board, background tasks, the research
                brief, what is playing. It only reads. Nothing is marked as told, built or started.

Every source runs on its own short-lived thread, so one that hangs costs only its own lines, and it isn't
started again until it has come back. All on_data calls come from one thread, in order.
No Qt here. Panel data formats: see demo().
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import sys
import threading
import time
from collections import deque

from core.pc_media import Watcher

KINDS = ("today", "home", "tasks", "research", "music")
NAMESPACE = "big_screen"


# ── settings ─────────────────────────────────────────────────────────────────

def settings() -> dict:
    from memory.config_manager import get_plugin_config
    out = {"screen": "auto", "motion": "auto", "last": None, **get_plugin_config(NAMESPACE)}
    if out["motion"] not in ("auto", "full", "reduced"):
        out["motion"] = "auto"
    out["screen"] = str(out["screen"] or "auto")
    return out


def save_setting(key: str, value) -> None:
    from memory.config_manager import save_plugin_config
    save_plugin_config(NAMESPACE, {str(key): value})


def _windows_animations() -> bool:
    """Windows' "Animation effects" switch. True where there is no such switch."""
    if not sys.platform.startswith("win"):
        return True
    import ctypes
    on = ctypes.c_int(1)
    if not ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0):
        return True
    return bool(on.value)


def reduced_motion() -> bool:
    motion = settings()["motion"]
    if motion != "auto":
        return motion == "reduced"
    try:
        return not _windows_animations()
    except Exception:
        return False


# ── what words mean which panel ──────────────────────────────────────────────

class _Cue:
    """`words` is a regex over plain lower-case words. A strong cue (no group) is enough by itself; a weak one
    needs another weak one of the same panel from a different group. `after` / `before` are what turns it into
    something else: "paper towel", "keep track". `wait` is how many words it may take to tell (0: show at once,
    the other meaning is rare)."""

    def __init__(self, kind: str, words: str, after: str = "", before: str = "", group: str = "", wait: int = 1):
        self.kind, self.group, self.wait = kind, group, wait
        self.words = re.compile(rf"(?<!\S)(?:{words})(?!\S)")
        self.after = re.compile(rf" (?:{after})(?!\S)") if after else None
        self.before = re.compile(rf"(?<!\S)(?:{before}) $") if before else None


_GAMES = r"games?|chess|football|tennis|cards|cricket|golf|basketball|poker|badminton"
_NOT_PAPER = (r"towels?|cups?|bags?|clips?|jams?|planes?|trays?|trails?|rounds?|plates?|napkins?|straws?|cuts?|size|"
              r"money|scissors|tape|chase|trading|trades?|thin|weight|work|boy|shredder")

_CUES = (
    _Cue("today", r"calendars?", after=r"years?|months?", before=r"advent", wait=0),
    _Cue("today", r"meetings?", before=r"nice|great|lovely|pleasure|pleased|enjoyed|love",
         after=r"you|him|her|them|up|halfway|(?:the |your |our )?(?:demands?|expectations|needs|requirements|targets?|goals?|standards?)", wait=2),
    _Cue("today", r"appointments?|agenda|deadlines?|todos?|to dos|to do list|next event|upcoming events?|on today"),
    _Cue("today", r"schedule", before=r"on|ahead of|behind"),
    _Cue("today", r"(?:my|your) day", after=r"off|job",
         before=r"how (?:was|is)|how's|enjoy|enjoy the rest of|with the rest of|make|made|makes|saved|ruined|hope|start|brighten"),
    _Cue("today", r"weather", before=r"under the", after=r"the storm|this storm", wait=0),
    _Cue("today", r"forecast", before=r"sales|revenue|earnings"),
    _Cue("today", r"today|tonight|tomorrow|afternoon|evening|morning", before=r"good", group="when"),
    _Cue("today", r"busy|free|events?|plans|rain|raining|umbrella|exam|lecture|errands?|reminders?",
         before=r"feel|sugar|for|in the|in any", after=r"trial|of charge|to (?:ask|use|say)", group="what"),

    _Cue("home", r"air ?cons?|air conditioning|air conditioners?|thermostats?|home assistant|smart home"),
    _Cue("home", r"ac", after=r"power|adapt[eo]rs?|current|circuits?|motors?|dc|milan|voltage|mains|signals?|coupling|supply"),
    _Cue("home", r"heating", after=r"up|elements?", before=r"global"),
    _Cue("home", r"lights", before=r"traffic|northern|christmas|city|brake|street", after=r"out|camera"),
    _Cue("home", r"(?:living room|bedroom|kitchen|desk|hall|hallway|ceiling|bedside|office|smart) (?:light|lamp|plug|fan)"),
    _Cue("home", r"home|house|room|bedroom|kitchen", before=r"white|full|open|enough|no|more|some|chat",
         after=r"page|screen|button|work|run|town|address|row|key|directory|folder|made|office|alone|in on|for", group="place"),
    _Cue("home", r"temperature", before=r"cpu|gpu|core|body|processor|critical", group="thing"),
    _Cue("home", r"light|lamp|fan|plug|switch|heater|devices?",
         before=r"in|bring|brings|brought|sheds?|come to|came to",
         after=r"rain|snow|showers?|drizzle|breeze|winds?|reading|lunch|years?|speed|mode|theme|weight|of|blue|green|"
               r"fiction|base|mail|in|to|from|over|between", group="thing"),

    _Cue("tasks", r"tasks|coding agent|coding job|background jobs?", after=r"manager"),
    _Cue("tasks", r"(?:background|research|running|the|that|this|your|my|new|long) task", before=r"up to",
         after=r"manager|bar|force|at|of"),
    _Cue("tasks", r"missions?", before=r"space|mars|moon|lunar|rescue|combat|apollo|on a",
         after=r"impossible|statement|accomplished|critical|creep"),
    _Cue("tasks", r"background|task", after=r"noise|colou?r|image|check|manager|bar|force", group="where"),
    _Cue("tasks", r"running|working|progress|finished|started|report", before=r"up and|go|went|been",
         after=r"late|low|out|shoes|joke|of|away|for|into|errands|time", group="act"),

    _Cue("research", r"paper", after=_NOT_PAPER + r"|and (?:pens?|pencils?|scissors)",
         before=r"toilet|wrapping|wall|printer|tissue|kitchen|graph|on|out of|(?:sheets?|pieces?|bits?|scraps?|reams?) of|rock|sand|"
                r"baking|a4|pen and|exam"),
    _Cue("research", r"papers", before=r"exam|past|divorce|walking|legal", after=r"scissors"),
    _Cue("research", r"arxiv|preprints?|literature review|lit review|citations?"),
    _Cue("research", r"research", before=r"market", after=r"shows?|suggests?|says|has shown|tasks?"),
    _Cue("research", r"authors?|journals?|findings|studies|abstract", group="what"),
    _Cue("research", r"published|latest|cited|citing", group="act"),

    _Cue("music", r"playlists?|spotify|lyrics|now playing|play me|skip this (?:one|track)"),
    _Cue("music", r"music", before=r"face the|sheet", after=r"to (?:my|your) ears", wait=0),
    _Cue("music", r"songs?", before=r"swan|for a", after=r"and dance|birds?", wait=0),
    _Cue("music", r"albums?", before=r"photo|wedding"),
    _Cue("music", r"(?:this|that|next|previous|last|current|first|opening|favou?rite) track", after=r"records?|and field|day|down|of"),
    _Cue("music", r"play (?:some|my|the next|another)", after=rf"{_GAMES}|video games|role|part|trick"),
    _Cue("music", r"play|playing|paused?|resume|skip|listen|listening", group="verb", wait=3,
         after=rf"(?:a |an |the |its |their |your |no )?(?:\w+ )?(?:role|part|tricks?|fool|key|{_GAMES})|with|down|it (?:safe|cool|by)|"
               r"dead|nice|around|devil's"),
    _Cue("music", r"tracks?|artists?|band|tune|singer|volume", group="thing",
         before=r"on|keep|keeping|keeps|kept|lose|lost|losing|race|fast|rubber|elastic|sales|trading",
         after=r"records?|down|of|and field|aid|your|my"),
)

# "Close the calendar" names a panel without wanting to see it.
_HIDING = re.compile(r"(?<!\S)(?:hide|hides|hiding|hid|hidden|close|closed|closing|dismiss|dismissed|dismissing)(?! to\b)"
                     r"(?: [^ .]+){0,2} $")
_CUT = re.compile(r"[.!?;:…\n]+")


def _words(text: str) -> list[str]:
    """Plain words, with "." where a sentence ends."""
    t = str(text or "").lower().replace("’", "'")
    t = re.sub(r"\ba(?:/|\.)c\b\.?", "ac", t)
    t = re.sub(r"(?<=\d)[.:](?=\d)", "", t)          # 14:30 and 23.5 don't end a sentence
    return re.findall(r"[\w'&]+|\.", _CUT.sub(" . ", t))


class _Ear:
    """The last few seconds of one speaker. mentions() gives each cue once, however the words were cut up."""
    WINDOW = 7.0
    HOLD = 0.7           # "paper" may be about to become "paper towel": wait for the next words, but not long

    def __init__(self):
        self.words: list[tuple[float, str, bool]] = []       # (when, word, starts a fragment)
        self.new = 0                                         # words from here on haven't been judged

    def hear(self, now: float, text: str) -> None:
        old = next((i for i, w in enumerate(self.words) if now - w[0] <= self.WINDOW), len(self.words))
        del self.words[:old]
        self.new = max(0, self.new - old)
        self.words += [(now, w, i == 0) for i, w in enumerate(_words(text))]

    def waiting(self) -> bool:
        return self.new < len(self.words)

    def mentions(self, now: float) -> list[tuple[str, str]]:
        """[(kind, "" or "group")] not reported before."""
        if not self.waiting():
            return []
        settled = now - self.words[-1][0] >= self.HOLD
        spans, text = [], ""
        for i, (_t, w, _s) in enumerate(self.words):
            spans.append((len(text), i))
            text += w + " "
        text = text[:-1]
        out, upto = [], len(self.words)
        for cue in _CUES:
            for m in cue.words.finditer(text):
                last = max(i for at, i in spans if at < m.end())
                if last < self.new or cue.before and cue.before.search(text[:m.start()]) or _HIDING.search(text[:m.start()]):
                    continue
                rest = text[m.end():]
                if cue.after and cue.after.match(rest):
                    continue
                if cue.after and not settled and "." not in rest and rest.count(" ") < cue.wait:
                    upto = min(upto, last)
                    continue
                out.append((cue.kind, cue.group))
        out += [(k, "") for k in self._split_words()]
        self.new = upto
        return out

    def _split_words(self) -> list[str]:
        """The live transcript sometimes cuts inside a word: "calen" + "dar"."""
        out = []
        for i in range(max(1, self.new), len(self.words)):
            if self.words[i][2]:
                whole = self.words[i - 1][1] + self.words[i][1]
                out += [k for k, w in _WHOLE.items() if whole in w and self.words[i][1] not in w]
        return out


_WHOLE = {"today": ("calendar", "meeting", "meetings", "appointment", "deadline", "deadlines"),
          "home": ("thermostat",), "music": ("playlist", "spotify"), "research": ("arxiv",)}


# ── tools and panel titles ───────────────────────────────────────────────────

TOOLS = {
    **dict.fromkeys(("calendar_control", "daily_briefing", "my_day", "sitrep", "todo_list", "deadline_radar", "errands",
                     "travel_advisor", "meeting_brief", "weather_report", "reminder"), "today"),
    **dict.fromkeys(("aircon", "ac_comfort", "ir_remote", "home_assistant", "home_energy", "home_health", "home_routines",
                     "home_scenes", "home_watch"), "home"),
    **dict.fromkeys(("background_tasks", "mission_control", "dev_agent"), "tasks"),
    **dict.fromkeys(("arxiv_watch", "paper_finder", "lit_review", "reference_check"), "research"),
    **dict.fromkeys(("spotify_control", "media_sessions"), "music"),
}
_TITLES = (
    ("today", r"calendar|your day|sitrep|weather|to do|deadline radar|errands|when to leave|travel time|free time|plans? changed"),
    ("home", r"home|ac (?:plans|energy)|scene|electricity"),
    ("tasks", r"missions?|debrief|background task"),
    ("research", r"research brief|arxiv|papers?|paper (?:summary|library)|lit (?:review|matrix)|field map|reference check"),
    ("music", r"spotify|now playing|recently played|playlist|your liked songs"),
)


def kind_of(name: str) -> str:
    """The panel a tool name or a content panel's title belongs to, or ""."""
    raw = str(name or "").strip()
    if raw.lower() in TOOLS:
        return TOOLS[raw.lower()]
    if raw[:1] == "♪":
        return "music"
    words = " ".join(_words(raw.replace("▶", " ")))
    return next((k for k, pat in _TITLES if re.match(rf"(?:{pat})(?!\S)", words)), "")


# ── which panels are up ──────────────────────────────────────────────────────

def _has(kind: str, d: dict | None) -> bool:
    keys = {"today": ("next", "items", "weather"), "home": ("ac", "devices", "presence", "health"), "tasks": ("running", "done"),
            "research": ("headline", "task", "papers", "sections"), "music": ("title", "artist")}[kind]
    return bool(d) and any(d.get(k) for k in keys)


class Director:
    TALK = 25.0
    TOOL = 25.0
    MIN_UP = 6.0
    SONG = 12.0
    TASK = 20.0
    AC = 15.0
    ALERT = 15.0
    ALERT_AGAIN = 900.0        # a CPU or a connection hovering around its limit is news once
    SOON = 15 * 60
    MOST = 4

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.RLock()
        self._ears = {"you": _Ear(), "ai": _Ear()}
        self._weak: dict[tuple[str, str], float] = {}
        self._talk: dict[str, float] = {}         # kind -> until; also tools
        self._event: dict[str, float] = {}
        self._asked: dict[str, float] = {}
        self._data: dict[str, dict | None] = {}
        self._up: dict[str, float] = {}
        self._order: list[str] = []
        self._next: tuple[str, float] | None = None     # (which event, when it starts)
        self._waved: str = ""                            # the upcoming event the user closed the panel on
        self._song = ""
        self._ac = None
        self._alerted: dict[str, float] = {}

    # ── what happened ────────────────────────────────────────────────────────

    def heard(self, who: str, text: str) -> None:
        with self._lock:
            now = self._clock()
            ear = self._ears["you" if who == "you" else "ai"]
            self._listen(now)
            ear.hear(now, text)
            self._listen(now)

    def _listen(self, now: float) -> None:
        for ear in self._ears.values():
            for kind, group in ear.mentions(now):
                if group:
                    self._weak[(kind, group)] = now
                    fresh = [g for (k, g), t in self._weak.items() if k == kind and now - t <= _Ear.WINDOW]
                    if len(fresh) < 2:
                        continue
                self._talk[kind] = max(self._talk.get(kind, 0), now + self.TALK)

    def tool(self, name: str) -> None:
        kind = kind_of(name)
        if kind:
            with self._lock:
                self._talk[kind] = max(self._talk.get(kind, 0), self._clock() + self.TOOL)

    def ask(self, kind: str) -> None:
        with self._lock:
            if not kind:
                for k in list(self._asked):
                    self._up[k] = 0.0             # said out loud: no minimum time
                self._asked.clear()
            elif kind in KINDS:
                self._asked[kind] = self._clock()

    def dismiss(self, kind: str) -> None:
        """`kind` "" closes all of them."""
        with self._lock:
            for ear in self._ears.values():
                ear.words, ear.new = [], 0
            for k in KINDS if not kind else (kind,):
                for reasons in (self._asked, self._talk, self._event, self._up):
                    reasons.pop(k, None)
                for key in [w for w in self._weak if w[0] == k]:
                    del self._weak[key]
                if k in self._order:
                    self._order.remove(k)
                if k == "today" and self._next and self._next[1] - self._clock() <= self.SOON:
                    self._waved = self._next[0]

    def _show(self, kind: str, seconds: float) -> None:
        self._event[kind] = max(self._event.get(kind, 0), self._clock() + seconds)

    def update(self, kind: str, data: dict | None) -> None:
        """New data. The first of each kind is how things already were, not news."""
        if kind not in KINDS:
            return
        with self._lock:
            first, old = kind not in self._data, self._data.get(kind) or {}
            self._data[kind] = data
            react = getattr(self, f"_on_{kind}", None)          # research has nothing worth showing by itself
            if react is not None:
                react(data or {}, old, first)

    def _on_tasks(self, d: dict, old: dict, first: bool) -> None:
        def ids(rows, skip=""):
            return {str(r.get("id") or r.get("title")) for r in rows or [] if not (skip and r.get("kind") == skip)}
        if not first and (ids(d.get("running"), "mission") - ids(old.get("running"), "mission")
                          or ids(d.get("done")) - ids(old.get("done"))):
            self._show("tasks", self.TASK)

    def _on_music(self, d: dict, _old: dict, _first: bool) -> None:
        song = f"{d.get('title')}\n{d.get('artist')}" if d.get("title") else ""
        if song and d.get("playing") and song != self._song:
            self._song = song
            self._show("music", self.SONG)

    def _on_home(self, d: dict, _old: dict, _first: bool) -> None:
        ac = d.get("ac")
        if not ac:                                  # the hub is away for a moment: that is no change
            return
        now = (ac.get("on"), ac.get("setpoint"), ac.get("mode"))
        if self._ac is not None and now != self._ac:
            self._show("home", self.AC)
        self._ac = now

    def _on_today(self, d: dict, old: dict, first: bool) -> None:
        now, coming = self._clock(), d.get("next")
        self._next = None
        if coming and isinstance(coming.get("in_min"), (int, float)):
            self._next = (f"{coming.get('time')} {coming.get('title')}", now + coming["in_min"] * 60)
        rank = {"AMBER": 1, "RED": 2}
        cond = d.get("condition")

        def acute(x):
            return {re.sub(r"\d+", "", str(i.get("text"))) for i in x.get("items") or [] if i.get("level") == 3}
        worse = rank.get(cond, 0) > rank.get(old.get("condition"), 0) and (not first or cond == "RED")
        if worse or (not first and cond == "RED" and acute(d) - acute(old)):
            fresh = [a for a in acute(d) or {cond} if now - self._alerted.get(a, -1e12) >= self.ALERT_AGAIN]
            if fresh:
                self._show("today", self.ALERT)
                self._alerted.update(dict.fromkeys(fresh, now))

    # ── the answer ───────────────────────────────────────────────────────────

    def _reason(self, kind: str, now: float) -> tuple[int, float]:
        """(how good a reason there is to show it, how recent). 0 = none."""
        if kind in self._asked:
            return 3, self._asked[kind]
        if self._talk.get(kind, 0) > now:
            return 2, self._talk[kind]
        if not _has(kind, self._data.get(kind)):
            return 0, 0.0
        if self._event.get(kind, 0) > now:
            return 1, self._event[kind]
        if kind == "today" and self._next and self._next[0] != self._waved and -120 < self._next[1] - now <= self.SOON:
            return 1, now
        return 0, 0.0

    def wanted(self) -> list[str]:
        with self._lock:
            now = self._clock()
            self._listen(now)
            why = {k: self._reason(k, now) for k in KINDS}
            for k in list(self._order):
                if not why[k][0] and now - self._up.get(k, 0) >= self.MIN_UP:
                    self._order.remove(k)
                    self._up.pop(k, None)
            front, back = [], []
            for k in sorted((k for k in KINDS if why[k][0] and k not in self._order), key=lambda k: why[k], reverse=True):
                if len(self._order) + len(front) + len(back) >= self.MOST:
                    gone = [o for o in self._order if why[o] < why[k] and now - self._up.get(o, 0) >= self.MIN_UP]
                    if not gone:
                        continue
                    worst = min(gone, key=lambda o: why[o])
                    self._order.remove(worst)
                    self._up.pop(worst, None)
                (front if why[k][0] > 1 else back).append(k)
                self._up[k] = now
            self._order = front + self._order + back      # the ones already up keep their order
            return list(self._order)


# ── reading: one function per source, each on its own thread ─────────────────

def _sound(name: str) -> None:
    """Raise when a JARVIS Life file can't be read right now. _life_store.load() would set such a file aside as
    .bad, and somebody looking every minute must not do that because OneDrive was busy with it."""
    from plugins import _life_store
    path = _life_store.path(name)
    if path.exists() and not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
        raise ValueError(f"{name} can't be read right now")


def _google(api: str, version: str):
    from plugins import _google_auth as gauth
    return gauth.service(api, version) if gauth.libraries_installed() else None


def _events() -> list[dict]:
    """What is still to come or going on: the rest of today, and the small hours after it."""
    svc = _google("calendar", "v3")
    if svc is None:
        return []
    from plugins import calendar_control as cal
    now = dt.datetime.now().astimezone().replace(microsecond=0)
    until = max(cal._day_start(now.date() + dt.timedelta(days=1)) + dt.timedelta(hours=4), now + dt.timedelta(hours=6))
    return parse_events(cal._fetch(svc, timeMin=now.isoformat(), timeMax=until.isoformat()), now)


def parse_events(rows: list[dict], now: dt.datetime) -> list[dict]:
    out = []
    for ev in rows:
        if any(a.get("self") and a.get("responseStatus") == "declined" for a in ev.get("attendees") or []):
            continue
        s, e = ev.get("start") or {}, ev.get("end") or {}
        row = {"title": str(ev.get("summary") or "(no title)")[:200], "place": str(ev.get("location") or "")[:120], "start": None, "end": None}
        try:
            if s.get("dateTime"):
                row["start"], row["end"] = (dt.datetime.fromisoformat(x["dateTime"].replace("Z", "+00:00")).astimezone()
                                            for x in (s, e if e.get("dateTime") else s))
            elif not s["date"] <= now.date().isoformat() < (e.get("date") or "9999"):
                continue
        except (KeyError, ValueError):
            continue
        out.append(row)
    return out


def _todos() -> list[str]:
    from plugins import daily_briefing
    return daily_briefing.todos_due()


def _plan() -> list[dict]:
    from plugins import _day_plan
    _sound(_day_plan.FILE)
    return _day_plan.load(dt.date.today())[0]


def _deadlines() -> list[dict]:
    from plugins import deadline_radar as dr
    _sound(dr.FILE)
    return [{"title": r["title"], "due": dr._due(r).astimezone(), "kind": r.get("kind")} for r in dr.upcoming(3)]


def _errands() -> list[str]:
    from plugins import errands
    _sound(errands.FILE)
    return errands.briefing_lines()


def _missed() -> list:
    from plugins import sitrep
    return [(level, cat, text.partition(" — ")[0]) for level, cat, text in sitrep.src_missed()]


def _systems() -> list:
    from plugins import sitrep
    if not [i for i in sitrep.src_systems() if i[0] > 1]:
        return []
    time.sleep(3)                          # one busy moment of the processor is no alert
    return [i for i in sitrep.src_systems() if i[0] > 1]


def _weather() -> list:
    from plugins import sitrep
    return sitrep.src_weather()


def _inbox() -> list:
    from plugins import sitrep
    # How many, not who or what: this is a whole wall, and not only the user looks at it.
    return [(level, cat, text.partition(" — ")[0] if cat == "INBOX" else text) for level, cat, text in sitrep.src_inbox()]


def _leave() -> dict | None:
    from plugins import travel_advisor
    return travel_advisor.next_leave(hours=6)


class _Again:
    """A value worth reading again sooner than usual."""

    def __init__(self, value, seconds: float):
        self.value, self.seconds = value, seconds


def _home():
    from core.home import board
    b = board.board()
    # The board answers with the last reading and refreshes it behind our back: look again when that is in.
    age = (b.get("devices") or {}).get("age")
    old = (b.get("devices") or {}).get("state") == "reading" or (age is not None and age > 8)
    return _Again(b, 3.0) if old else b


_TASK_KEYS = ("id", "agent", "title", "origin", "status", "created", "started", "finished", "wrap_up")


def _engine() -> list[dict]:
    """The background tasks that matter here. desktop.engine() never creates one."""
    from core.tasks import desktop
    eng = desktop.engine()
    if eng is None:
        return []
    from core.tasks.engine import ACTIVE
    day_ago = time.time() - 86400
    out = []
    store = eng.store
    with store._lock:            # store.all() copies every result and event of a hundred tasks: too much every 2 s
        for t in store._tasks.values():
            active = t.get("status") in ACTIVE
            if not active and float(t.get("finished") or 0) < day_ago:
                continue
            row = {k: t.get(k) for k in _TASK_KEYS}
            if active:
                r = t.get("research") or {}
                row["phase"], row["cycle"] = r.get("phase"), r.get("cycle")
                row["subqs"] = [{"q": s.get("q"), "done": s.get("status") == "done", "gap": bool(s.get("gap"))}
                                for s in (r.get("plan") or {}).get("subqs") or []]
                row["said"] = next((e.get("text") for e in reversed(t.get("events") or []) if e.get("kind") == "progress"), "")
            out.append(row)
    for row in out:
        row["research"] = bool(row.get("phase")) or getattr(eng.agents().get(row["agent"]), "mode", "") == "research"
    return out


def _coder() -> dict:
    """The coding agent's job, if that tool is loaded."""
    mod = sys.modules.get("actions.dev_agent")
    return mod._job_snapshot() if mod else {}


def _missions() -> list[dict]:
    from plugins import mission_control as mc
    _sound(mc.FILE)
    today, out = dt.date.today(), []
    for m in mc._load()["missions"]:
        if m["status"] == "active":
            done, total = mc._progress(m)
            nxt = mc._next_obj(m)
            out.append({"id": m["id"], "title": m["codename"], "done": done, "total": total, "left": mc._days_left(m, today),
                        "next": nxt["text"] if nxt else ""})
    return out[-3:]


def _brief() -> dict | None:
    from plugins import _research_brief as rb
    _sound(rb.FILE)
    return rb.get()


def _spotify() -> dict | None:
    from memory.config_manager import CONFIG_DIR
    if not (CONFIG_DIR / "token_spotify.json").is_file():
        return None
    from plugins import spotify_control as sp
    d = sp._api("GET", "/me/player/currently-playing") or {}
    item = d.get("item")
    if not item:
        return None
    return {"title": str(item.get("name") or ""), "artist": ", ".join(a.get("name", "") for a in item.get("artists") or []),
            "app": "Spotify", "playing": bool(d.get("is_playing")), "position": int((d.get("progress_ms") or 0) / 1000),
            "length": int((item.get("duration_ms") or 0) / 1000), "at": time.time()}


def _task_pace(run) -> float:
    return 2.0 if any(t["status"] != "scheduled" for t in _active(run.value("engine"))) or _coding(run.value("coder")) else 10.0


# name -> (panel, seconds between readings, how long the last good one stays when reading fails, function)
SOURCES = {
    "events": ("today", 60, 1800, _events), "todos": ("today", 60, 1800, _todos), "plan": ("today", 60, 1800, _plan),
    "deadlines": ("today", 60, 1800, _deadlines), "errands": ("today", 60, 1800, _errands), "missed": ("today", 60, 300, _missed),
    "systems": ("today", 60, 300, _systems), "weather": ("today", 300, 3600, _weather), "leave": ("today", 300, 900, _leave),
    "inbox": ("today", 300, 1800, _inbox),
    "home": ("home", 20, 120, _home),
    "engine": ("tasks", _task_pace, 60, _engine), "coder": ("tasks", _task_pace, 60, _coder), "missions": ("tasks", 60, 1800, _missions),
    "brief": ("research", 60, 3600, _brief),
    "spotify": ("music", 30, 90, _spotify),
}


# ── putting a panel together (pure) ──────────────────────────────────────────

def _plain(text, most: int = 200) -> str:
    return " ".join(str(text or "").split())[:most]


def make_today(v: dict, now: dt.datetime) -> dict:
    """`v` is {source: value}, `now` an aware local time. What is over is left out."""
    timed: list[tuple] = []            # (when, item)
    loose: list[dict] = []
    levels = [0]

    def day(t: dt.datetime) -> str:
        return "" if t.date() == now.date() else " (tomorrow)" if (t.date() - now.date()).days == 1 else f" ({t:%A})"

    coming = None
    events = v.get("events") or []
    for ev in sorted((e for e in events if e["start"]), key=lambda e: e["start"]):
        start, end = ev["start"], ev["end"]
        mins = math.ceil((start - now).total_seconds() / 60)
        if mins <= -5 and end <= now:
            continue
        if mins > -5 and coming is None:
            coming = {"time": f"{start:%H:%M}", "title": ev["title"], "in_min": max(0, mins), "note": ev["place"], "_start": start}
            levels.append(2 if mins <= 60 else 1)
        elif mins > -5:
            timed.append((start, {"time": f"{start:%H:%M}", "text": ev["title"] + day(start), "kind": "event",
                                  "level": 2 if mins <= 60 else 1}))
        else:
            timed.append((start, {"time": f"{start:%H:%M}", "text": f"Now, until {end:%H:%M}: {ev['title']}", "kind": "event", "level": 1}))

    leave = v.get("leave")
    if leave and leave["start"] > now:
        mins = (leave["leave_at"] - now).total_seconds() / 60
        levels.append(3 if mins <= 15 else 2 if mins <= 60 else 1)
        text = f"Leave at {leave['leave_at']:%H:%M} ({leave['mode']}, about {leave['minutes']} min)"
        if coming and coming["_start"] == leave["start"] and coming["title"] == leave["title"]:
            coming["note"] = text
        else:
            timed.append((leave["leave_at"], {"time": f"{leave['leave_at']:%H:%M}", "text": f"Leave for {leave['title']}",
                                              "kind": "alert", "level": levels[-1]}))

    for d in v.get("deadlines") or []:
        left = (d["due"] - now).total_seconds() / 3600
        if left <= 0:
            continue
        level = 1 if d.get("kind") == "release" else 3 if left <= 24 else 2
        levels.append(level)
        today = d["due"].date() == now.date()
        timed.append((d["due"], {"time": f"{d['due']:%H:%M}" if today else "", "kind": "deadline", "level": level,
                                 "text": d["title"] + ("" if today else f" ({d['due']:%A %H:%M})")}))

    for b in v.get("plan") or []:
        start, end = (t if t.tzinfo else t.astimezone() for t in (b["start"], b["end"]))
        if end > now and not (b.get("event_id") and events):          # booked ones are on the calendar already
            timed.append((start, {"time": f"{start:%H:%M}", "text": b["title"], "kind": "todo", "level": 1}))

    loose += [{"time": "", "text": e["title"], "kind": "event", "level": 1} for e in events if not e["start"]]
    loose += [{"time": "", "text": t, "kind": "todo", "level": 2 if t.endswith("(overdue)") else 1} for t in v.get("todos") or []]
    for line in v.get("errands") or []:
        level = 2 if line.startswith("Overdue") else 1
        levels.append(level)
        loose.append({"time": "", "text": line, "kind": "todo", "level": level})

    weather = ""
    for name in ("weather", "inbox", "missed", "systems"):
        for level, cat, text in v.get(name) or []:
            levels.append(level)
            if cat == "WEATHER" and level == 1:
                weather = weather or text
            else:
                loose.append({"time": "", "text": text, "kind": "alert", "level": level})

    rows = [i for _t, i in sorted(timed, key=lambda x: x[0])]
    loose.sort(key=lambda i: (-i["level"], i["kind"] != "alert"))
    items = [i for i in rows + loose if i["level"] == 3] + [i for i in rows if i["level"] < 3] + [i for i in loose if i["level"] < 3]
    if coming:
        away = day(coming.pop("_start")).strip(" ()")
        coming["note"] = _plain(", ".join(x for x in (away.capitalize(), coming["note"]) if x))
        coming["title"] = _plain(coming["title"])
    top = max(levels)
    return {"day": f"{now:%A} {now.day} {now:%B}", "weather": _plain(weather), "condition": "RED" if top >= 3 else "AMBER" if top == 2 else "GREEN",
            "next": coming, "items": [{**i, "text": _plain(i["text"])} for i in items[:14]]}


def _ac_next(coming: list, now: dt.datetime) -> str:
    for c in coming or []:
        try:
            at = dt.datetime.fromisoformat(c["at"])
        except (KeyError, TypeError, ValueError):
            continue
        at = at.replace(tzinfo=None)
        if at <= now.replace(tzinfo=None):
            continue
        what = str(c.get("command") or "")
        what = f"{what[5:]}°" if what.startswith("temp_") else what.replace("_", " ").capitalize()
        days = (at.date() - now.date()).days
        return f"{what} at {at:%H:%M}" if days == 0 else f"{what} tomorrow {at:%H:%M}" if days == 1 else f"{what} {at:%a %H:%M}"
    return ""


def make_home(v: dict, now: dt.datetime) -> dict | None:
    b = v.get("home")
    if not b:
        return None
    ac, a = None, b.get("ac")
    # The hub looks after the AC. While it is away this computer's own record is an old one.
    if a and b.get("via") != "alone" and (a.get("codes") or a.get("power") in ("on", "off")):
        room = a.get("room")
        ac = {"on": {"on": True, "off": False}.get(a.get("power")), "setpoint": a.get("setpoint"),
              "room": round(float(room), 1) if isinstance(room, (int, float)) and math.isfinite(room) else None,
              "mode": str(a.get("mode") or ""), "next": _ac_next(a.get("next"), now)}
    devices = [{"name": _plain(d.get("name"), 60), "on": d.get("state") == "on", "level": d.get("level")}
               for d in (b.get("devices") or {}).get("items") or [] if d.get("kind") != "scene" and d.get("state") in ("on", "off")]
    presence = re.sub(r" for \d+ min\b| \(.*\)", "", str(b.get("presence") or "")).strip()      # the minutes tick by themselves
    health = [{"name": _plain(c.get("name"), 40), "level": c.get("level"), "text": _plain(c.get("text"))}
              for c in ((b.get("here") or b.get("health") or {}).get("checks") or [])]
    health += [{"name": _plain(p.get("what"), 40), "level": p.get("level"), "text": _plain(p.get("text"))}
               for p in (b.get("problems") or {}).get("items") or [] if p.get("level") in ("bad", "warn")]
    health.sort(key=lambda h: {"bad": 0, "warn": 1}.get(h["level"], 2))
    return {"ac": ac, "devices": sorted(devices, key=lambda d: not d["on"]), "presence": "" if presence.startswith("not known") else presence,
            "health": health}


def _active(tasks: list | None) -> list[dict]:
    return [t for t in tasks or [] if t["status"] not in ("done", "failed", "cancelled")]


def _coding(job: dict | None) -> bool:
    return bool(job) and job.get("finished") is None


def _research_state(t: dict) -> tuple[float | None, str]:
    """(how far, what it is on). Questions the review added come on top instead of making the bar jump back."""
    phase, qs = t.get("phase"), t.get("subqs") or []
    if phase in ("write", "done"):
        return 0.92, "Writing the report"
    if not qs:
        return None, "Planning the research"
    main, extra = [q for q in qs if not q["gap"]], [q for q in qs if q["gap"]]
    now_on = next((q["q"] for q in qs if not q["done"]), "")
    if extra:
        part = 0.8 + 0.1 * sum(q["done"] for q in extra) / len(extra)
    else:
        part = 0.8 * sum(q["done"] for q in main) / len(main)
    return round(part, 2), _plain(now_on) if now_on and phase == "investigate" else "Checking for gaps"


_STATUS = {"queued": "Waiting to start", "running": "Running", "waiting_quota": "Waiting for a model"}


def _ago(seconds: float) -> str:
    m = int(max(0, seconds) // 60)
    if m < 2:
        return "just now"
    if m < 60:
        return f"{m if m < 5 else m // 5 * 5} min ago"
    return f"{m // 60} h ago"


def _row(t: dict, now: float) -> dict:
    progress, note = _research_state(t) if t.get("research") else (None, _plain(t.get("said")))
    return {"id": t["id"], "title": _plain(t["title"]), "status": "Writing it up" if t.get("wrap_up") else _STATUS.get(t["status"], t["status"]),
            "progress": progress, "note": note, "minutes": int(max(0, now - t["started"]) // 60) if t.get("started") else 0,
            "kind": "research" if t.get("research") else "mission" if t.get("origin") == "mission" else "task"}


def make_tasks(v: dict, now: float) -> dict | None:
    tasks, job = v.get("engine") or [], v.get("coder") or {}
    running = [_row(t, now) for t in sorted(_active(tasks), key=lambda t: (t["status"] != "running", t["created"] or 0))
               if t["status"] != "scheduled"]
    done = [(float(t["finished"] or 0), t["id"], t["title"], t["status"] == "failed") for t in tasks if t["status"] in ("done", "failed")]
    if job:
        steps, phases, status = job.get("steps") or [], job.get("phases") or [], str(job.get("status") or "")
        ident, title = f"code-{job.get('started')}", f"Code: {job.get('folder')}"
        if _coding(job):
            running.append({"id": ident, "title": _plain(title), "status": status.capitalize(), "note": _plain(steps[-1][1]) if steps else "",
                            "progress": round(phases.index(status) / len(phases), 2) if status in phases else None,
                            "minutes": int(max(0, now - job["started"]) // 60), "kind": "task"})
        elif now - job["finished"] < 86400:
            done.append((job["finished"], ident, title, status == "failed"))
    for m in v.get("missions") or []:
        running.append({"id": m["id"], "title": _plain(m["title"]), "status": f"{m['done']} of {m['total']} done" + (f", {m['left']}" if m["left"] else ""),
                        "progress": round(m["done"] / m["total"], 2) if m["total"] else None, "note": _plain(m["next"]), "minutes": 0,
                        "kind": "mission"})
    if not running and not done:
        return None
    done.sort(reverse=True)
    return {"running": running, "done": [{"id": i, "title": _plain(t), "ago": ("failed " if bad else "") + _ago(now - at)}
                                         for at, i, t, bad in done[:5]]}


def make_research(v: dict, now: float) -> dict | None:
    t = next((t for t in sorted(_active(v.get("engine")), key=lambda t: t["status"] != "running")
              if t.get("research") and t["status"] != "scheduled"), None)
    b = v.get("brief") or {}
    if not t and not b:
        return None
    task = {k: x for k, x in _row(t, now).items() if k in ("title", "progress", "note")} if t else None
    papers = []
    for p in b.get("papers") or []:
        who = [str(a) for a in p.get("authors") or []]
        papers.append({"title": _plain(p.get("title"), 300), "authors": ", ".join(who[:2]) + (" et al." if len(who) > 2 else ""),
                       "why": _plain(p.get("why"), 400)})
    # The papers have their own list; their section repeats them.
    return {"headline": _plain(b.get("headline"), 300), "task": task, "papers": papers,
            "sections": [{"title": _plain(s.get("title"), 80), "lines": [_plain(x, 300) for x in s.get("lines") or []]}
                         for s in b.get("sections") or [] if s.get("title") not in ("Papers", "Citing papers you saved")]}


def make_music(v: dict, _now=None) -> dict | None:
    local, web = v.get("player") or [], v.get("spotify")
    row = next((r for r in local if r["playing"]), None) or web or next(iter(local), None)
    if not row:
        return None
    return {k: row.get(k) for k in ("title", "artist", "app", "playing", "position", "length", "at")}


def same(kind: str, old: dict | None, new: dict | None) -> bool:
    """Whether there is nothing new to draw."""
    if old == new:
        return True
    if not old or not new:
        return False
    if kind == "music":
        if any(old.get(k) != new.get(k) for k in ("title", "artist", "app", "playing", "length")):
            return False
        gone = new["at"] - old["at"] if old["playing"] else 0
        return abs(old["position"] + gone - new["position"]) <= 3
    if kind == "home":                                    # "last at 14:32" on a check that is fine
        def quiet(d):
            return {**d, "health": [{**h, "text": ""} if h["level"] == "ok" else h for h in d["health"]]}
        return quiet(old) == quiet(new)
    return False


# ── the feed ─────────────────────────────────────────────────────────────────

class _Player(Watcher):
    """The phone's watcher (core/pc_media.py), our own copy. A PC where it can't work isn't asked for ever."""
    TRIES = 3

    def __init__(self, send):
        self._tries, self._raw = 0, send

        def got(rows):
            self._tries = 0
            send(rows)
        super().__init__(got)

    def _again(self) -> None:
        self._tries += 1
        if self._tries < self.TRIES:
            super()._again()
        elif self._who:
            self._raw([])                    # better nothing than a song that stopped long ago

    def close(self) -> None:
        proc = self._proc
        self.watch("big screen", False)
        if proc is not None:
            try:
                proc.wait(0.5)
            except Exception:
                pass


class _Run:
    """One opening of the screen."""
    GRACE = 6.0            # a panel waits this long for its slow sources before it shows what it has

    def __init__(self, feed: "Feed"):
        self.feed = feed
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.inbox: deque = deque()
        self.began = feed._clock()
        self.minute = 0
        self.state = {n: {"due": 0.0, "value": None, "good": 0.0, "fails": 0, "error": "", "answered": False} for n in feed._sources}
        self.state["player"] = {"value": None, "answered": True}
        self.sent: set[str] = set()

    def value(self, name: str):
        return (self.state.get(name) or {}).get("value")

    def _every(self, name: str) -> float:
        every = self.feed._sources[name][1]
        return every(self) if callable(every) else every

    def launch(self, now: float) -> None:
        for name, (_kind, _every, _keep, fn) in self.feed._sources.items():
            s = self.state[name]
            if self.feed.calm and _kind not in ("today", "home"):
                continue
            if now < s["due"] + (min(240, 3 * self._every(name)) if self.feed.calm and s["good"] else 0):
                continue
            if not self.feed._claim(name):           # still hanging from the last time the screen was open
                s["due"] = now + 1
                continue
            if name == "spotify" and any(r["playing"] for r in self.value("player") or []):
                self.feed._release(name)
                s.update(due=now + self._every(name), value=None, answered=True)
                continue
            s["due"] = math.inf                      # until it has answered
            threading.Thread(target=self._read, args=(name, fn), daemon=True, name=f"bigscreen-{name}").start()

    def _read(self, name: str, fn) -> None:
        value = error = None
        try:
            value = fn()
        except Exception as e:
            error = f"{type(e).__name__}: {e}"[:200]
        self.feed._release(name)
        self.post(name, value, error)

    def post(self, name: str, value, error=None) -> None:
        self.inbox.append((name, value, error))
        self.wake.set()

    def drain(self, now: float) -> bool:
        any_new = False
        while self.inbox:
            name, value, error = self.inbox.popleft()
            any_new = True
            s = self.state[name]
            if name == "player":
                s["value"] = [{**r, "at": now} for r in value or []]
                continue
            s["answered"] = True
            if error is None:
                again = self._every(name)
                if isinstance(value, _Again):
                    value, again = value.value, value.seconds
                s.update(value=value, good=now, fails=0, error="")
                if callable(self.feed._sources[name][1]):
                    again = self._every(name)                # what was just read decides
                s["due"] = now + again
            else:
                s["fails"] += 1
                every = self._every(name)
                s["due"] = now + min(max(every, 300), every * 2 ** min(s["fails"] - 1, 6))
                if error != s["error"]:                      # said once, not every minute
                    print(f"[BigScreen] {name}: {error}")
                    s["error"] = error
                if now - s["good"] > self.feed._sources[name][2]:
                    s["value"] = None
            if s.pop("refresh", False):
                s["due"] = now
        return any_new

    def compose(self, now: float) -> None:
        v = {n: s["value"] for n, s in self.state.items()}
        local = dt.datetime.fromtimestamp(now).astimezone()
        makers = {"today": (make_today, local), "home": (make_home, local), "tasks": (make_tasks, now), "research": (make_research, now),
                  "music": (make_music, now)}
        for kind, (make, at) in makers.items():
            mine = [self.state[n]["answered"] for n, s in self.feed._sources.items() if s[0] == kind]
            if not any(mine) or not all(mine) and now - self.began < self.GRACE:
                if not (kind == "music" and v["player"]):
                    continue
            try:
                data = make(v, at)
            except Exception as e:
                self.feed._once(f"{kind}: {type(e).__name__}: {e}")
                continue
            if kind in self.sent and same(kind, self.feed.latest.get(kind), data):
                continue
            if self.stop.is_set():
                return
            self.sent.add(kind)
            self.feed.latest[kind] = data
            try:
                self.feed._on_data(kind, data)
            except Exception as e:
                self.feed._once(f"showing {kind}: {type(e).__name__}: {e}")

    def turn(self, now: float) -> None:
        self.launch(now)
        new = self.drain(now)
        if new or int(now // 60) != self.minute or now - self.began < self.GRACE + 2:
            self.minute = int(now // 60)
            self.compose(now)

    def _safe_turn(self) -> None:
        try:
            self.turn(self.feed._clock())
        except Exception as e:
            self.feed._once(f"{type(e).__name__}: {e}")

    def loop(self) -> None:
        player = None
        self._safe_turn()
        watching = False
        try:
            player = self.feed._player(lambda rows: self.post("player", rows))
        except Exception as e:
            print(f"[BigScreen] what is playing: {type(e).__name__}: {e}")
        try:
            while not self.stop.is_set():
                if player is not None and watching == self.feed.calm:
                    watching = not watching
                    try:
                        player.watch("big screen", watching)
                    except Exception as e:
                        print(f"[BigScreen] what is playing: {type(e).__name__}: {e}")
                        player = None
                self.wake.wait(1.0 if self.feed.calm else
                               max(0.05, min([1.0] + [s["due"] - self.feed._clock() for s in self.state.values() if "due" in s])))
                self.wake.clear()
                if not self.stop.is_set():
                    self._safe_turn()
        finally:
            if player is not None:
                player.close()


class Feed:
    def __init__(self, on_data, sources: dict | None = None, player=_Player, clock=time.time):
        """on_data(kind, dict or None), first with how things are, then only when that changes."""
        self._on_data = on_data
        self._sources = SOURCES if sources is None else sources
        self._player = player
        self._clock = clock
        self._lock = threading.Lock()
        self._busy: set[str] = set()       # outlives a stop(): a source still hanging then isn't started twice
        self._said: set[str] = set()
        self._run: _Run | None = None
        self._thread: threading.Thread | None = None
        self.latest: dict = {}
        self.calm = False                  # only today and home are looked at, and seldom (core/room_display.py)

    def _once(self, text: str) -> None:
        if text not in self._said:
            self._said.add(text)
            print(f"[BigScreen] {text}")

    def _claim(self, name: str) -> bool:
        with self._lock:
            if name in self._busy:
                return False
            self._busy.add(name)
            return True

    def _release(self, name: str) -> None:
        with self._lock:
            self._busy.discard(name)

    def start(self) -> None:
        with self._lock:
            if self._run is not None:
                return
            self.latest = {}
            self._run = _Run(self)
            self._thread = threading.Thread(target=self._run.loop, daemon=True, name="bigscreen-feed")
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            run, thread = self._run, self._thread
            self._run = self._thread = None
        if run is None:
            return
        run.stop.set()
        run.wake.set()
        if thread is not threading.current_thread():
            thread.join(0.9)

    def refresh(self, kind: str = "") -> None:
        """Read again now, for one panel or all of them. Call it after a tool changed something."""
        run = self._run
        if run is None:
            return
        board = sys.modules.get("core.home.board")
        if kind in ("", "home") and board is not None:
            board.forget("devices")
        for name, s in self._sources.items():
            if not kind or s[0] == kind:
                if run.state[name]["due"] == math.inf:        # being read, maybe from before the change
                    run.state[name]["refresh"] = True
                else:
                    run.state[name]["due"] = 0.0
        run.wake.set()


# ── invented data ────────────────────────────────────────────────────────────

def demo() -> dict[str, dict]:
    """Sample data for every panel: pictures and tests. Nobody's real day."""
    return {
        "today": {"day": "Wednesday 23 December", "weather": "London: light rain, 7°C", "condition": "AMBER",
                  "next": {"time": "14:00", "title": "Supervisor meeting", "in_min": 42, "note": "Leave at 13:35 (transit, about 20 min)"},
                  "items": [{"time": "16:30", "text": "Call with the lab", "kind": "event", "level": 1},
                            {"time": "23:59", "text": "Conference abstract", "kind": "deadline", "level": 2},
                            {"time": "00:30", "text": "Night train (tomorrow)", "kind": "event", "level": 1},
                            {"time": "", "text": "Rain likely from 15:00 until about 18:00 (up to 80%)", "kind": "alert", "level": 2},
                            {"time": "", "text": "Return the library books (overdue)", "kind": "todo", "level": 2},
                            {"time": "", "text": "Order printer ink", "kind": "todo", "level": 1}]},
        "home": {"ac": {"on": True, "setpoint": 24, "room": 25.3, "mode": "cool", "next": "Off at 23:00"},
                 "devices": [{"name": "Desk lamp", "on": True, "level": 60}, {"name": "Living room light", "on": True, "level": None},
                             {"name": "Fan", "on": False, "level": None}],
                 "presence": "home",
                 "health": [{"name": "Backup", "level": "warn", "text": "the last one is 9 days old"},
                            {"name": "Voice", "level": "ok", "text": "connected"}, {"name": "Phone", "level": "ok", "text": "linked: Phone"}]},
        "tasks": {"running": [{"id": "t1", "title": "Compare rough volatility calibration methods", "status": "Running", "progress": 0.4,
                               "note": "How do the methods differ in speed?", "minutes": 6, "kind": "research"},
                              {"id": "m1", "title": "Operation Kestrel", "status": "2 of 5 done, 9 d left", "progress": 0.4,
                               "note": "Book the hotel", "minutes": 0, "kind": "mission"}],
                  "done": [{"id": "t0", "title": "Find a quiet mechanical keyboard", "ago": "20 min ago"}]},
        "research": {"headline": "deadline: Conference abstract; paper to read: A sample paper on rough volatility",
                     "task": {"title": "Compare rough volatility calibration methods", "progress": 0.4, "note": "How do the methods differ in speed?"},
                     "papers": [{"title": "A sample paper on rough volatility", "authors": "A. Example, B. Sample et al.",
                                 "why": "It calibrates in seconds, which is the step your own code is slowest at."},
                                {"title": "Another invented title about option pricing", "authors": "C. Placeholder", "why": "It uses the same data set."}],
                     "sections": [{"title": "Deadlines and writing", "lines": ["Conference abstract, tonight 23:59"]},
                                  {"title": "Markets", "lines": ["Nothing moved more than usual"]}]},
        "music": {"title": "Example Song", "artist": "The Placeholders", "app": "Spotify", "playing": True, "position": 73, "length": 214,
                  "at": time.time()},
    }
