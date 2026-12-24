"""
core/bigscreen_show.py — the presentations Jarvis talks through on the big screen, made from what he already knows.

    day()        the date, what is next, what is due, the weather, what waits, one thing to read
    research()   today's research brief, if there is one
    mission()    one mission and what comes next in it
    situation()  the next few hours, ranked
    demo()       invented scenes, one of every kind but a picture

Each returns a list of scenes: plain dicts that gui/bigscreen_stage.py draws. The make_* functions are pure (values in,
scenes out, the clock passed in); the public ones only gather for them. Reading is all that happens here: nothing is
marked as told, built or started, and a damaged file is left where it is.

What Jarvis says is written on the screen too, and a wall is read by whoever is in the room. So unless private=True, who
wrote, what they wrote, money and health stay out of every field, `say` and `more` included. Titles and places can be
somebody else's words: whoever hands `say` to the model marks it as data.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import threading
import time

from core import bigscreen as bs
from core import weather as wx

MAX_SCENES = 6
MAX_CUES = 10


# ── what a room may not read ─────────────────────────────────────────────────

# Small on purpose: only what is plainly about health or money. No "GP" (also a Gaussian process), no "Dr" (also half a department).
_PRIVATE = re.compile(
    r"\b(?:doctors?|clinics?|hospitals?|dentists?|dental|orthodontist|therap(?:y|ies|ists?)|physio\w*|psych(?:iatr|olog|other)\w*|"
    r"counsell?(?:ing|ors?)|surger(?:y|ies)|surgeon|medical|medications?|medicines?|prescriptions?|pharmacy|vaccin\w+|biopsy|mri|x-?ray|"
    r"ultrasound|pregnan\w+|prenatal|fertility|ivf|hiv|cancer|chemo\w*|diagnos[ie]s|dermatolog\w+|cardiolog\w+|oncolog\w+|gyn(?:a?e)colog\w+|"
    r"rehab|check-?up|(?:blood|health|sti|std|pregnancy) (?:tests?|checks?|screening)|mental health|gp (?:appointment|visit)|"
    r"bank(?!\s+holiday)s?|banking|loans?|mortgages?|debts?|overdraft|rent|bills|invoices?|salary|payslips?|payroll|payments?|tax(?:es)?|"
    r"insurance|pension|credit card|refunds?|iban|pay(?=\s)|(?-i:bill)|bill(?=\s+(?:due|payment)))\b"
    r"|[$€£¥₹]\s*\d|\b\d[\d.,]*\s*(?:[€£₹]|(?:usd|eur|gbp|sgd|dollars?|euros?|pounds?|bucks)\b)", re.I)


def sensitive(*texts) -> bool:
    return any(_PRIVATE.search(str(t or "")) for t in texts)


def _plain(text, most: int = 200) -> str:
    """One line, without links: a meeting link on a wall lets anybody in."""
    return bs._plain(re.sub(r"\b(?:https?://|www\.)\S+", "a link", str(text or "")), most)


def _short(text, most: int = 90) -> str:
    """For saying: cut between words."""
    t = _plain(text, 1000).strip(" .")
    return t if len(t) <= most else (t[:most].rsplit(" ", 1)[0] if " " in t[:most] else t[:most]) + "…"


# ── time in words ────────────────────────────────────────────────────────────
# As in bigscreen.make_today, every time comes in as an aware local one, so its own date and clock are the ones to show.

def _minutes(t: dt.datetime, now: dt.datetime) -> int:
    return math.ceil((t.timestamp() - now.timestamp()) / 60)          # timestamps: the clocks may change in between


def _when(t: dt.datetime, now: dt.datetime) -> str:
    days = (t.date() - now.date()).days
    if days == 1 and (t.hour, t.minute) == (0, 0):
        return "tonight at midnight"
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days) or (f"{t:%A}" if 1 < days < 7 else f"{t.day} {t:%B}")
    return f"{day} at {t:%H:%M}"


def _until(t: dt.datetime, now: dt.datetime) -> str:
    return f"{t:%H:%M}" if t.date() == now.date() else _when(t, now)


def _in(t: dt.datetime, now: dt.datetime) -> str:
    """'in 42 minutes', 'in about 5 hours', '' when it is a day or more away."""
    mins = _minutes(t, now)
    if mins <= 0:
        return "now"
    if mins < 100:
        return f"in {mins} minute{'s' * (mins != 1)}"
    return f"in about {round(mins / 60)} hours" if mins < 24 * 60 else ""


def _count(n: int, one: str, many: str = "") -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def _date(d) -> str:
    return f"{d:%A} {d.day} {d:%B}"


# ── cues ─────────────────────────────────────────────────────────────────────

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
         "nineteen").split()
_TENS = ("", "", "twenty", "thirty", "forty", "fifty")
_STOP = set("""about above after again ahead all also and any are around because been before being between both but can come comes coming
could couldn't does doing done down each else even every few find first for from get give going good had has have here high how in into is it its
just keep last later left less like likely long look looks low made main make many may mean means might more most much need needs new next not nothing
now off once one only other our out over own part place quite rather really right same second see shows since some something soon start still such take
than that the their them then there these they thing things think this those three through till time today together tomorrow tonight too two
under until upon use used uses very want was way week well were what when where which while who will with within without work worth would year yes
yesterday you your minute minutes hour hours day days degrees percent link jarvis sir name named called full call calls reached screen using
private appointment move moves usual times daily room read starts
start place opening finished another title""".split())


def _number(n: int) -> str:
    return _ONES[n] if n < 20 else _TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else "")


def spoken_times(clock: str) -> list[str]:
    """How "14:30" may be said or written down by speech recognition, the likeliest first."""
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", clock)
    if not m:
        return []
    h, mi = int(m[1]), int(m[2])
    h12, half = h % 12 or 12, "am" if h < 12 else "pm"
    hour, after = _number(h12), _number(h12 % 12 + 1)
    if mi == 0:
        out = [clock, f"{hour} o'clock", f"{h12} {half}", f"{h12} {half[0]}.m.", f"at {hour}", f"{h12}:00", f"{h12}{half}", f"{hour} {half}",
               f"{_number(h)} hundred", f"{h} hundred"]
        return (["midnight"] if h == 0 else ["noon"] if h == 12 else []) + out
    said = _number(mi) if mi > 9 else f"oh {_number(mi)}"
    out = [clock, f"{hour} {said}", f"{h12}:{mi:02d}"]
    out += {15: [f"quarter past {hour}"], 30: [f"half past {hour}"], 45: [f"quarter to {after}"]}.get(mi, [])
    out += [f"{_number(h)} {said}", f"{h12} {mi:02d}"]
    return out + ([f"to {'midnight' if h == 23 else after}"] if mi > 30 else [])


def _stem(word: str) -> str:
    """'deadlines' and 'deadline' must count as the same word, 'raining' and 'rain' too. Rough is fine: both sides go through it."""
    w = word.removesuffix("'s")
    for end in ("ing", "ies", "ed", "es", "s", "y", "e"):
        if w.endswith(end) and len(w) - len(end) >= 3:
            w = w[:-len(end)]
            break
    return w


def _heard(text: str) -> list[str]:
    """The words of a text, and those its times and small numbers turn into when they are spoken."""
    extra = [f for t in set(re.findall(r"\b\d{1,2}:\d{2}\b", text)) for f in spoken_times(t)]
    extra += [f"at {_number(int(n))}" for n in set(re.findall(r"(?<![\d:.])\d{1,2}(?![\d:]|\.\d)", text)) if 0 < int(n) < 13]
    return [_stem(w) for w in bs._words(" . ".join([text, *extra]))]


def _within(cue: list[str], words: list[str]) -> bool:
    n = len(cue)
    return any(words[i:i + n] == cue for i in range(len(words) - n + 1))


def _content(text: str) -> list[str]:
    """The words of a text that say what it is about."""
    out = []
    for w in bs._words(text):
        known = w.removesuffix("'s")
        if known not in _STOP and not any(c.isdigit() for c in w) and (len(known) >= 4 or (not known.isascii() and len(known) >= 2)):
            out.append(known)
    return list(dict.fromkeys(out))


def _pairs(text: str) -> list[str]:
    words = bs._words(text)
    return [f"{a} {b}" for a, b in zip(words, words[1:]) if "." not in (a, b) and (a not in _STOP or b not in _STOP)
            and not (a.isdigit() or b.isdigit())]


def with_cues(scenes: list[dict]) -> list[dict]:
    """Give every scene cues that belong to it alone. What a maker put in scene["cues"] goes first; a cue that can also be heard
    in another scene's part or title is dropped, since hearing it would then say nothing about which scene is up."""
    says = [f"{s['title']} . {s['say']}" for s in scenes]
    heard = [_heard(t) for t in says]
    given = [[[_stem(w) for w in bs._words(c)] for c in s["cues"]] for s in scenes]
    for i, s in enumerate(scenes):
        times = list(dict.fromkeys(re.findall(r"\b\d{1,2}:\d{2}\b", says[i])))
        spoken = [f for t in times[:1] for f in spoken_times(t)]
        first = _content(says[i])
        wanted = [*s["cues"][:4], *first[:4], *spoken[:5], *first[4:7], *times[1:3], *s["cues"][4:], *first[7:], *spoken[5:]]
        out, seen = [], []
        for more in (wanted, _pairs(says[i])):                      # pairs of words only when single ones didn't give enough
            for cue in more:
                cue = str(cue).lower().strip()
                words = [_stem(w) for w in bs._words(cue)]
                if not words or words in seen or len(cue) > 40 or len(out) >= MAX_CUES:
                    continue
                if any(_within(words, heard[j]) or any(_within(words, g) for g in given[j]) for j in range(len(scenes)) if j != i):
                    continue
                seen.append(words)
                out.append(cue)
            if len(out) >= 3:
                break
        s["cues"] = out
    return scenes


# ── one scene ────────────────────────────────────────────────────────────────

def _scene(kind: str, id: str, label: str, title: str, say: str, more: str = "", tone: str = "", note: str = "", cues=(), **own) -> dict:
    return {"id": id, "kind": kind, "label": label, "title": _plain(title, 120), "note": _plain(note), "tone": tone, "cues": list(cues),
            "say": bs._plain(say, 700), "more": bs._plain(more, 1500), **own}


def message(text: str, label: str = "") -> list[dict]:
    return with_cues([_scene("message", "message", label, "", text, text=_plain(text))])


def _tone(level: int) -> str:
    return "red" if level >= 3 else "amber" if level == 2 else ""


# ── the day: one maker for each scene (pure) ─────────────────────────────────
# Each returns None or (urgent, scene). Urgent ones move up, right behind the opening.

def _event(ev: dict, private: bool) -> tuple[str, str]:
    """(title, place) as they may be shown."""
    if not private and sensitive(ev.get("title"), ev.get("place")):
        return "Private appointment", ""
    place = str(ev.get("place") or "")
    return _plain(ev.get("title")) or "(no title)", "online" if re.match(r"\s*(?:https?://|www\.)", place) else _plain(place, 120)


def _agenda_rows(v: dict, now: dt.datetime, private: bool) -> list[dict]:
    """What isn't over yet, in order: {"title", "place", "start", "end", "on"}. All-day events have no start."""
    rows, events = [], v.get("events") or []
    for ev in events:
        title, place = _event(ev, private)
        start, end = ev.get("start"), ev.get("end") or ev.get("start")
        mins = _minutes(start, now) if start else 0
        if start and _minutes(end, now) <= 0 and mins <= -5:
            continue
        rows.append({"title": title, "place": place, "start": start, "end": end, "on": bool(start) and mins <= 0, "raw": ev.get("title"),
                     "event": True})
    for b in v.get("plan") or []:
        if b.get("event_id") and events:                             # booked ones are on the calendar already
            continue
        start, end = (t if t.tzinfo else t.replace(tzinfo=now.tzinfo) for t in (b["start"], b["end"]))
        if _minutes(end, now) > 0:
            title = "Private appointment" if not private and sensitive(b["title"]) else _plain(b["title"])
            rows.append({"title": title, "place": "", "start": start, "end": end, "on": _minutes(start, now) <= 0, "raw": None, "event": False})
    return sorted(rows, key=lambda r: (r["start"] is None, r["start"].timestamp() if r["start"] else 0))


def _leave_words(leave: dict, now: dt.datetime) -> tuple[int, str]:
    """(level, 'Leave at 13:35 (transit, about 20 minutes)')."""
    mins = _minutes(leave["leave_at"], now)
    how = f"({_plain(leave.get('mode'), 30) or 'travel'}, about {leave['minutes']} minutes)"
    level = 3 if mins <= 15 else 2 if mins <= 60 else 1
    return level, f"Leave now {how}" if mins <= 0 else f"Leave {_when(leave['leave_at'], now).removeprefix('today ')} {how}"


def _agenda(v: dict, now: dt.datetime, private: bool):
    rows = _agenda_rows(v, now, private)
    if not rows:
        return None
    on = [r for r in rows if r["on"]]
    ahead = [r for r in rows if r["start"] and not r["on"]]
    allday = [r for r in rows if not r["start"]]
    nxt = ahead[0] if ahead else None
    mins = _minutes(nxt["start"], now) if nxt else 10 ** 6
    level, note, say = 3 if mins <= 15 else 2 if mins <= 60 else 1, "", []
    for r in on[:2]:
        say.append(f"{_short(r['title'])} is on now, until {_until(r['end'], now)}." if _minutes(r["end"], now) > 0
                   else f"{_short(r['title'])} starts now.")
    if nxt:
        say.append(f"Next is {_short(nxt['title'])} {_when(nxt['start'], now).removeprefix('today ')}"
                   + (f", {_in(nxt['start'], now)}" if _in(nxt["start"], now) else "")
                   + (f", place: {_short(nxt['place'].split(',')[0], 50)}" if nxt["place"] else "") + ".")
    leave = v.get("leave")
    if leave and _minutes(leave["start"], now) > 0:
        away, words = _leave_words(leave, now)
        target = next((r for r in ahead if r["raw"] == leave["title"] and r["start"].timestamp() == leave["start"].timestamp()), None)
        if target is None or target is not nxt:
            title = target["title"] if target else _event({"title": leave["title"], "place": leave.get("location")}, private)[0]
            words = f"{words} for {_short(title)}"
        level, note = max(level, away), words
        say.append(f"{words}.")
    if len(ahead) > 1:
        r = ahead[1]
        say.append(f"Then {_short(r['title'])} {_when(r['start'], now).removeprefix('today ')}.")
    if allday:
        say.append("All day: " + ", ".join(_short(r["title"]) for r in allday[:2]) + ".")
    rest = len(ahead[2:]) + len(on[2:]) + len(allday[2:])
    if rest:
        say.append(f"{rest} more after that." if not allday[2:] and not on[2:] else f"{rest} more are listed.")
    items, more = [], []
    for r in rows[:12]:
        s, e = r["start"], r["end"]
        item = {"time": "", "end": "", "text": r["title"], "place": r["place"], "now": r["on"], "level": 1}
        if s:
            item["level"] = 3 if 0 < _minutes(s, now) <= 15 else 2 if 0 < _minutes(s, now) <= 60 else 1
            # The timeline is today's. What starts on another day goes into the list under it, with the day in words.
            if s.date() == now.date():
                item["time"] = f"{s:%H:%M}"
                if e.date() == s.date() and e > s:
                    item["end"] = f"{e:%H:%M}"
                elif e > s:
                    item["text"] = _plain(f"{r['title']} (until {_until(e, now)})")
            elif r["on"]:
                item["text"] = _plain(f"Until {_until(e, now)}: {r['title']}")
            else:
                item["text"] = _plain(f"{_when(s, now).capitalize()}: {r['title']}")
            more.append(f"{r['title']}: {_when(s, now)}" + (f" until {_until(e, now)}" if e > s else "") + (f", {r['place']}" if r["place"] else ""))
        else:
            more.append(f"{r['title']}: all day" + (f", {r['place']}" if r["place"] else ""))
        items.append(item)
    head = f"Next: {_short(nxt['title'], 70)}, {_until(nxt['start'], now)}" if nxt else f"On now: {_short(on[0]['title'], 80)}" if on \
        else f"All day: {_short(allday[0]['title'], 80)}"
    return level >= 3, _scene("agenda", "agenda", "YOUR DAY", head, " ".join(say), ". ".join(more), _tone(level), note,
                              cues=["calendar", "meeting", "schedule"], items=items, now=f"{now:%H:%M}")


def _due_rows(v: dict, now: dt.datetime, private: bool) -> list[dict]:
    """{"text", "note", "time", "level", "say", "today"}, the most pressing first."""
    rows = []
    for d in v.get("deadlines") or []:
        due, mins, release = d["due"], _minutes(d["due"], now), d.get("kind") == "release"
        if release and mins <= 0:
            continue
        name = "A private deadline" if not private and sensitive(d["title"]) else _plain(d["title"])
        level = 1 if release else 2 if mins <= 0 else 3 if mins <= 360 else 2
        when = _when(due, now)
        if release:
            say = f"{_short(name)} comes out {when}"
        elif mins <= 0:
            say = f"The deadline for {_short(name)} has passed: it was {when}" if name != "A private deadline" else f"A private deadline passed {when}"
        else:
            say = (f"The deadline for {_short(name)} is {when}" if name != "A private deadline" else f"A private deadline is {when}") \
                + (f", {_in(due, now)}" if _in(due, now) else "")
        today = not release and (mins <= 0 or due.date() == now.date() or when == "tonight at midnight")
        rows.append({"text": name, "note": ("was due " if mins <= 0 else "comes out " if release else "due ") + when, "level": level, "say": say,
                     "time": f"{due:%H:%M}" if mins > 0 and due.date() == now.date() else "", "today": today, "at": due.timestamp()})
    for t in v.get("todos") or []:
        late = t.endswith(" (overdue)")
        name = "A private to-do" if not private and sensitive(t) else _plain(t.removesuffix(" (overdue)"))
        rows.append({"text": name, "note": "overdue" if late else "due today", "level": 2 if late else 1, "time": "", "today": True, "at": math.inf,
                     "say": f"{_short(name)} is {'overdue' if late else 'due today'}"})
    for line in v.get("errands") or []:
        kind, _, what = line.partition(": ")
        late = kind.startswith("Overdue")
        name = "A private errand" if not private and sensitive(line) else _plain(what or line)
        rows.append({"text": name, "note": "errand, overdue" if late else "errand, due today", "level": 2 if late else 1, "time": "", "today": True,
                     "at": math.inf, "say": f"{_short(name)} is an errand {'that is overdue' if late else 'due today'}"})
    rows.sort(key=lambda r: (-r["level"], r["at"]))
    out, seen = [], set()
    for r in rows:                                                   # the same thing may be a to-do and an errand
        key = r["text"].casefold()
        if key not in seen or key.startswith("a private "):
            seen.add(key)
            out.append(r)
    return out


def _due(v: dict, now: dt.datetime, private: bool):
    rows = _due_rows(v, now, private)
    if not rows:
        return None
    say = [r["say"] for r in rows[:3]] + ([f"{len(rows) - 3} more on the list"] if len(rows) > 3 else [])
    return rows[0]["level"] >= 3, _scene(
        "list", "due", "DUE", "What is due" if len(rows) > 1 else rows[0]["text"], ". ".join(say) + ".",
        ". ".join(f"{r['text']}: {r['note']}" for r in rows[:20]), _tone(rows[0]["level"]), cues=["deadline", "overdue", "to-do", "errand"],
        items=[{"text": r["text"], "note": r["note"], "level": r["level"], "done": False, "time": r["time"]} for r in rows[:8]])


_WET = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
_SNOW = {71, 73, 75, 77, 85, 86}


def _degrees(t) -> str:
    n = round(t)
    return f"minus {-n}" if n < 0 else str(n)


def _weather(w: dict | None, now: dt.datetime):
    """`w` is {"name": city, "data": weather.forecast()}. Its times are the city's own, so the clock is moved there first."""
    if not w:
        return None
    d = w["data"]
    here = now.astimezone(dt.timezone(dt.timedelta(seconds=int(d.get("utc_offset_seconds") or 0))))
    cur, day, h = d.get("current") or {}, d.get("daily") or {}, d.get("hourly") or {}
    temp, code = cur.get("temperature_2m"), cur.get("weather_code")
    if temp is None:
        return None
    words, times = wx.words(code), h.get("time") or []
    at = next((i for i, t in enumerate(times) if t[:13] == f"{here:%Y-%m-%dT%H}"), None)
    hours, wet_codes = [], set()
    if at is not None:
        for i in range(at, min(at + 13, len(times))):
            rain = (h.get("precipitation_probability") or [])[i:i + 1]
            t = (h.get("temperature_2m") or [])[i:i + 1]
            if t and t[0] is not None:
                hours.append({"t": times[i][11:16], "temp": round(float(t[0]), 1), "rain": int((rain or [0])[0] or 0)})
                if hours[-1]["rain"] >= 50:
                    wet_codes.update((h.get("weather_code") or [])[i:i + 1])

    dates = day.get("time") or []

    def of_day(offset: int, key: str):
        date = f"{here.date() + dt.timedelta(days=offset)}"
        values = day.get(key) or []
        i = dates.index(date) if date in dates else -1
        return values[i] if 0 <= i < len(values) else None

    text, soon = "", False
    m = re.match(r"rain likely from (\d\d):(\d\d) until about (\d\d:\d\d) \(up to (\d+)%\)", wx.rain_window(d))
    if m:
        what = "Snow" if wet_codes and wet_codes <= _SNOW else "Rain"
        away = (int(m[1]) * 60 + int(m[2]) - here.hour * 60 - here.minute) % 1440
        begun = away > 1380 or away == 0                              # that hour is already running
        falling = code in (_SNOW if what == "Snow" else _WET)
        soon = begun or away <= 180
        if begun or (falling and away <= 60):
            text = f"{what} likely until about {m[3]}"
        else:
            tomorrow = f"{int(m[1]):02d}:{m[2]}" < f"{here:%H:%M}"
            text = f"{what} likely from {m[1]}:{m[2]}{' tomorrow' if tomorrow else ''} until about {m[3]}"
        chance = f"{m[4]}%"
    low, high = of_day(0, "temperature_2m_min"), of_day(0, "temperature_2m_max")
    name = _plain(w.get("name"), 60)
    say = f"{_degrees(temp)} degrees and {words}{f' in {name}' if name else ''} now"
    if low is not None and high is not None:
        say += f", from {_degrees(low)} to {_degrees(high)} today"
    say += f". {text}." if text else ". No rain expected in the next 12 hours." if hours and code not in _WET | _SNOW else "."
    more = [f"The chance is up to {chance}"] if text else []
    if cur.get("apparent_temperature") is not None and not d.get("saved_at"):
        more.append(f"It feels like {_degrees(cur['apparent_temperature'])} degrees, wind {round(cur.get('wind_speed_10m') or 0)} km/h")
    if of_day(0, "sunset") and str(of_day(0, "sunset"))[11:16] > f"{here:%H:%M}":
        more.append(f"Sunset at {str(of_day(0, 'sunset'))[11:16]}")
    if None not in (of_day(1, "temperature_2m_min"), of_day(1, "temperature_2m_max")):
        more.append(f"Tomorrow: {wx.words(of_day(1, 'weather_code'))}, {_degrees(of_day(1, 'temperature_2m_min'))} to "
                    f"{_degrees(of_day(1, 'temperature_2m_max'))} degrees, chance of rain {of_day(1, 'precipitation_probability_max') or 0}%")
    note = ""
    if d.get("saved_at"):
        saved = dt.datetime.fromtimestamp(d["saved_at"], now.tzinfo)
        note = f"The weather service can't be reached. Forecast from {_when(saved, now)}"
        more.append(note)
    title = f"{round(temp)}°, {words}"
    return False, _scene("weather", "weather", f"WEATHER{' · ' + name.upper() if name else ''}", title, say, ". ".join(more),
                         "amber" if soon or code in (95, 96, 99) else "", note, cues=["rain", "weather", "forecast", "umbrella"],
                         now={"temp": float(temp), "words": words}, low=low, high=high, hours=hours, text=text)


def _split_note(level: int, cat: str, text: str, private: bool) -> tuple[str, str]:
    """(line, detail) for a sitrep item from the inbox, the missed notices or Google. Their text is other people's: without `private`
    only the number survives, and it is read out of the line instead of cutting the rest away."""
    head, _, tail = str(text).partition(" — ")
    n = re.match(r"\s*(\d+)\b", head)
    if cat == "GOOGLE":
        return (_plain(text), "") if private else ("Google needs a look: mail or calendar may be missing", "")
    if cat == "INBOX":
        line = _count(int(n[1]), "important unread email") if n else "Important unread email"
    else:
        line = f"{_count(int(n[1]), 'notice')} from while you were away" if n else "Notices from while you were away"
    return line, _plain(tail) if private else ""


def _waiting(v: dict, private: bool):
    rows = []
    for name in ("systems", "inbox", "missed"):
        for level, cat, text in v.get(name) or []:
            line, detail = (_plain(text), "this computer") if cat == "SYSTEMS" else _split_note(level, cat, text, private)
            rows.append({"text": line, "note": detail, "level": level, "done": False, "time": ""})
    if not rows:
        return None
    rows.sort(key=lambda r: -r["level"])
    say = ". ".join(_speakable(r["text"]) + (f", {_short(r['note'], 120)}" if private and r["note"] and r["note"] != "this computer" else "")
                    for r in rows[:3])
    return rows[0]["level"] >= 3, _scene("list", "waiting", "WAITING FOR YOU", "What is waiting" if len(rows) > 1 else rows[0]["text"], f"{say}.",
                                         tone=_tone(rows[0]["level"]), cues=["email", "unread", "inbox", "notices"], items=rows[:8])


def _authors(a) -> str:
    names = [_plain(x, 60) for x in a] if isinstance(a, (list, tuple)) else [_plain(a, 120)] if a else []
    return ", ".join(names[:2]) + (" et al." if len(names) > 2 else "")


def _papers(brief: dict) -> list[dict]:
    return [{"title": _plain(p.get("title")), "authors": _authors(p.get("authors")), "why": _plain(p.get("why"), 300)}
            for p in brief.get("papers") or [] if p.get("title")][:4]


def _paper_say(p: dict) -> str:
    return f"{_short(p['title'], 140)}" + (f", by {p['authors'].removesuffix('.')}" if p["authors"] else "") + "." + (f" {_short(p['why'], 260)}." if p["why"] else "")


def _lines(brief: dict, *titles: str) -> list[str]:
    return [str(x) for s in brief.get("sections") or [] if s.get("title") in titles for x in s.get("lines") or []]


def _reading(brief: dict | None):
    """The brief's one line for the day: the first paper, or else what moved."""
    if not brief:
        return None
    papers = _papers(brief)
    if papers:
        rest = [f"{p['title']} ({p['authors']})" if p["authors"] else p["title"] for p in papers[1:]]
        return False, _scene("papers", "reading", "WORTH READING", papers[0]["title"] if len(papers) == 1 else f"{len(papers)} papers to open", "A paper to read: " + _paper_say(papers[0]),
                             "Also in today's research brief: " + "; ".join(rest) if rest else "", cues=["paper", "research"], items=papers[:3], first=0)
    loud = [x.removeprefix("Unusual: ") for x in _lines(brief, "Markets") if x.startswith("Unusual: ")]
    if not loud:
        return None
    return False, _scene("list", "reading", "MARKETS", "An unusual move" if len(loud) == 1 else "Unusual moves",
                         ". ".join(_speakable(x) for x in loud[:2]) + ".", cues=["markets", "unusual"],
                         items=[{"text": _plain(x), "note": "", "level": 1, "done": False, "time": ""} for x in loud[:8]])


# What it costs to be without a source, for the ones worth a word.
_MISSED = {"events": "the calendar", "todos": "the to-do list", "deadlines": "the deadlines", "errands": "the errands", "weather": "the forecast"}


def make_day(v: dict, now: dt.datetime, private: bool = False, missing=()) -> list[dict]:
    """`v` is {source: value} from _day_sources(), `now` an aware local time, `missing` the sources that failed or were late.
    events is None when no calendar is connected: that isn't the same as an empty one."""
    missing, made = set(missing), []
    for source, fn in (("events", lambda: _agenda(v, now, private)), ("deadlines", lambda: _due(v, now, private)),
                       ("weather", lambda: _weather(v.get("weather"), now)), ("inbox", lambda: _waiting(v, private)),
                       ("brief", lambda: _reading(v.get("brief")))):
        try:
            made.append(fn())
        except Exception as e:                                       # one odd value costs its own scene
            print(f"[bigscreen_show] {source}: {type(e).__name__}: {e}")
            missing.add(source)
            made.append(None)
    agenda, due, weather, waiting, reading = made
    scenes = [s for _u, _i, s in sorted((not m[0], i, m[1]) for i, m in enumerate(made) if m)]

    stats, say = [], [f"It is {_date(now)}."]
    if agenda:
        n = sum(1 for r in _agenda_rows(v, now, private) if r["event"])
        if n:
            stats.append({"value": str(n), "label": "event ahead" if n == 1 else "events ahead"})
            say.append(f"{_count(n, 'event')} {'is' if n == 1 else 'are'} ahead.")
    if due:
        rows = _due_rows(v, now, private)
        n, soon = sum(1 for r in rows if r["today"]), sum(1 for r in rows if not r["today"] and r["note"].startswith("due "))
        if n:
            stats.append({"value": str(n), "label": "due"})
            say.append(f"{_count(n, 'thing')} {'needs' if n == 1 else 'need'} doing today.")
        elif soon:
            stats.append({"value": str(soon), "label": "due soon"})
    if weather:
        stats.append({"value": f"{round(weather[1]['now']['temp'])}°", "label": "outside"})
    if len(stats) < 4:
        mail = next((re.match(r"\d+", t) for _l, cat, t in v.get("inbox") or [] if cat == "INBOX"), None)
        if waiting and mail:
            stats.append({"value": mail[0], "label": "unread"})
        elif reading and reading[1]["kind"] == "papers":
            stats.append({"value": str(len(_papers(v["brief"]))), "label": "to read"})
    if not agenda and not due:
        clear = []
        if v.get("events") is not None and "events" not in missing:
            clear.append("on the calendar")
        if not missing & {"todos", "deadlines", "errands"}:
            clear.append("due")
        if clear:
            say.append(f"Nothing {' and nothing '.join(clear)}.")
        if v.get("events") is None and "events" not in missing:
            say.append("No calendar is connected.")
    lost = [name for key, name in _MISSED.items() if key in missing]
    note = ""
    if lost:
        names = " and ".join([", ".join(lost[:-1]), lost[-1]] if len(lost) > 1 else lost)
        note = f"{names[:1].upper()}{names[1:]} couldn't be reached"
        say.append(f"{note}.")
    elif not scenes:
        note = " ".join(say[1:])
    opening = _scene("opening", "opening", "YOUR BRIEFING", _date(now), " ".join(say), tone="amber" if lost else "", note=note,
                     cues=[f"{now:%A}", f"{now.day} {now:%B}", f"{now:%B} {now.day}"], stats=stats)
    return with_cues([opening, *scenes][:MAX_SCENES])


# ── the research brief (pure) ────────────────────────────────────────────────

_MOVE = re.compile(r"(?P<name>.+?): (?P<price>\S.*?)  (?P<move>[+-]\d[\d,]*\.?\d*)(?P<pct>%?)(?P<rest>.*)$")


def parse_moves(lines: list[str]) -> tuple[list[dict], list[str]]:
    """The brief's market lines as (rows, plain lines). "S&P 500: 5,000.10  -2.40%, 2.5× its usual daily move"."""
    rows, texts = [], []
    for line in lines:
        odd = line.startswith("Unusual: ")
        parts = [line.removeprefix("Unusual: ")] if odd else line.split("; ")
        if not odd and not all(re.match(r".+?: \S", p) for p in parts):
            texts.append(_plain(line))
            continue
        for p in parts:
            m = _MOVE.match(p)
            if m:
                rest = m["rest"].strip(" ,")
                move = "" if m["pct"] else f"{m['move']}, "                 # yields move in points, not percent
                rows.append({"name": _plain(m["name"], 60), "change": float(m["move"].replace(",", "")) if m["pct"] else None,
                             "text": _plain(f"{m['price']}{', ' if move or rest else ''}{move}{rest}".strip(" ,")), "unusual": odd})
            else:
                texts.append(_plain(p))
    return rows, texts


def _move_say(r: dict) -> str:
    if r["change"] is None:
        return f"{r['name']} at {_speakable(r['text'])}"
    way = "unchanged" if not r["change"] else f"{'up' if r['change'] > 0 else 'down'} {abs(r['change']):.1f} percent"
    times = re.search(r"([\d.]+)× its usual", r["text"])
    return f"{r['name']} is {way}" + (f", {times[1]} times its usual daily move" if times else "")


def _still_true(line: str) -> str:
    """The brief was written this morning: "3 days 4 h left" has run on since, the date next to it hasn't."""
    line = re.sub(r" — [^—·]+? (?:left|ago) · ", " · ", line)
    return _plain(re.sub(r" \([^()]*[\\/][^()]*\)", "", line).replace(" your time", ""))


def make_research(brief: dict | None, now: dt.datetime, private: bool = False) -> list[dict]:
    if not brief:
        return message("Today's research brief isn't ready yet.", "RESEARCH")
    try:
        as_of = f"as of {dt.datetime.fromisoformat(brief['built']):%H:%M}"
    except (KeyError, TypeError, ValueError):
        as_of = ""
    papers, scenes = _papers(brief), []
    for i, p in enumerate(papers[:3]):
        full = (brief.get("papers") or [])[i:i + 1]
        scenes.append(_scene("papers", f"paper{i + 1}", "PAPERS", p["title"], ("A paper worth opening: " if i == 0 else "Then: ") + _paper_say(p),
                             str((full[0] or {}).get("summary") or "") if full else "", cues=[f"{('first', 'second', 'third')[i]} paper"], items=papers, first=i))
    rows, texts = parse_moves(_lines(brief, "Markets"))
    if rows or texts:
        loud = [r for r in rows if r["unusual"]]
        quiet = "Nothing moved more than usual"
        largest = max((r for r in rows if r["change"]), key=lambda r: abs(r["change"]), default=None)
        say = [_move_say(r) for r in loud[:2]] or [x for x in [quiet if quiet in texts else "", _move_say(largest) if largest else ""] if x] or texts[:1]
        rows.sort(key=lambda r: not r["unusual"])
        others = [t for t in texts if t != quiet]
        scenes.append(_scene("moves", "markets", "MARKETS", _count(len(loud), "unusual move") if loud else "A quiet market" if quiet in texts else "Markets",
                             ". ".join(_speakable(s) for s in say) + ".", ". ".join([_move_say(r) for r in rows[:8]] + others), _tone(2 if loud else 1), as_of,
                             cues=["markets", "stocks", "volatility"], items=[{k: r[k] for k in ("name", "change", "text")} for r in rows[:8]],
                             lines=(others or texts)[:4]))
    rest = [("economy", _plain(x)) for x in _lines(brief, "Economy")]
    own = [("deadline", x) for x in _lines(brief, "Deadlines and writing")] + [("your work", x) for x in _lines(brief, "Your data")]
    rest = [(k, _still_true(x)) for k, x in own if private or not sensitive(x)] + rest
    if rest:
        scenes.append(_scene("list", "also", "ALSO TODAY", "Deadlines and data" if any(k != "economy" for k, _x in rest) else "The economy",
                             ". ".join(_short(x, 140) for _k, x in rest[:3]) + ".", ". ".join(x for _k, x in rest[3:15]), note=as_of,
                             cues=["economy", "deadline"], items=[{"text": x, "note": k, "level": 1, "done": False, "time": ""} for k, x in rest[:8]]))
    lost = [_plain(x, 60) for x in brief.get("missing") or []]
    if not scenes:
        return message("Nothing new in today's research brief." + (f" Couldn't be reached: {', '.join(lost)}." if lost else ""), "RESEARCH")
    if len(scenes) > 1:
        n, loud = len(papers), sum(r["unusual"] for r in rows)
        stats = [{"value": str(c), "label": label} for c, label in ((n, "to read"), (loud, "unusual" if loud == 1 else "unusual moves"), (len(rest), "more")) if c]
        say = f"Here is the research brief for {_date(now)}." + (f" Couldn't be reached: {', '.join(lost)}." if lost else "")
        scenes.insert(0, _scene("opening", "opening", "RESEARCH BRIEF", _date(now), say, note=f"Couldn't be reached: {', '.join(lost)}" if lost else as_of,
                                cues=["brief", "research brief"], stats=stats))
    return with_cues(scenes[:MAX_SCENES])


# ── a mission (pure) ─────────────────────────────────────────────────────────

def _days(text: str) -> str:
    return re.sub(r"\b(\d+) d\b", lambda m: _count(int(m[1]), "day"), text)


def make_mission(m: dict | None, today: dt.date, others=(), private: bool = False) -> list[dict]:
    """`m` is one of mission_control's, `others` the active ones besides it."""
    from plugins import mission_control as mc
    if not m:
        return message("There is no mission by that name." if others else "There are no missions running.", "MISSION")

    def said(text, hidden: str) -> str:
        return hidden if not private and sensitive(text) else _plain(text, 300)

    def due(o: dict) -> tuple[str, int]:
        try:
            day = dt.date.fromisoformat(str(o.get("due") or "")[:10])
        except ValueError:
            return "", 10 ** 6
        n = (day - today).days
        return {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or (f"{day:%A}" if 1 < n < 7 else f"{day.day} {day:%B}"), n

    done, total = mc._progress(m)
    active = m.get("status") == "active"
    left = _days(mc._days_left(m, today)) if active else {"complete": "complete"}.get(m.get("status"), _plain(m.get("status"), 30))
    goal, name = said(m.get("goal"), "A private goal"), said(m.get("codename"), "Private mission")
    rows = [{"text": said(o["text"], "A private step"), "who": "jarvis" if o.get("who") == "jarvis" else "you",
             "status": o.get("status") if o.get("status") in ("done", "active") else "pending", "due": due(o)[0], "_n": due(o)[1]} for o in m["objectives"]]
    todo = [r for r in rows if r["status"] != "done"]
    shown = [r for r in rows if r["status"] != "done"][:8]
    extra = max(0, 8 - len(shown))                                   # when there are too many, the oldest finished ones go
    finished = [r for r in rows if r["status"] == "done"][-extra:] if extra else []
    shown = [r for r in rows if any(r is x for x in shown + finished)]
    late = bool(todo) and active and ("overdue" in left or any(r["_n"] < 0 for r in todo))
    first = mc._next_obj(m) if active else None
    say = f"{name}: {_short(goal, 120)}. {done} of {total} steps are done" + (f", {left}" if left else "") + "."
    nxt = next((r for o, r in zip(m["objectives"], rows) if o is first), None)

    def step(r: dict) -> str:
        when = f" ({'was due' if r['_n'] < 0 else 'due'} {r['due']})" if r["due"] else ""
        return f"{_short(r['text'])}{when}"

    mine = [r for r in todo if r["who"] == "you"]
    his = [r for r in todo if r["who"] == "jarvis"]
    split = active and len(todo) > 1
    if nxt and not split:
        say += f" {'What remains for me' if nxt['who'] == 'jarvis' else 'What remains for you'}: {step(nxt)}."
    clean = [{k: v for k, v in r.items() if k != "_n"} for r in shown]
    scenes = [_scene("mission", "mission", name.upper(), goal, say, "Done: " + "; ".join(r["text"] for r in rows if r["status"] == "done") if done else "",
                     "red" if late else "", cues=[name, "mission", "steps"], goal=goal, done=done, total=total, left=left, items=clean)]
    if split:
        todo_say = ([f"For you: {'; '.join(step(r) for r in mine[:2])}"] if mine else []) + ([f"For me: {'; '.join(step(r) for r in his[:2])}"] if his else [])
        order = sorted(todo, key=lambda r: (r["_n"], r["who"] != "you"))
        scenes.append(_scene("list", "next", "COMES NEXT", "Next steps", ". ".join(todo_say) + ".", "; ".join(step(r) for r in todo), _tone(3 if late else 1),
                             items=[{"text": r["text"], "note": "Jarvis" if r["who"] == "jarvis" else "you", "time": r["due"], "done": False,
                                     "level": 3 if r["_n"] < 0 else 2 if r["_n"] <= 1 else 1} for r in order[:8]]))
    if others and active:
        lines = []
        for o in list(others)[-8:]:
            d, n = mc._progress(o)
            until = _days(mc._days_left(o, today))
            lines.append((said(o.get("codename"), "Private mission"), f"{d} of {n} done" + (f", {until}" if until else "")))
        scenes.append(_scene("list", "others", "ALSO RUNNING", _count(len(lines), "other mission"), ". ".join(f"{a}: {b}" for a, b in lines[:3]) + ".",
                             items=[{"text": a, "note": b, "level": 2 if "overdue" in b else 1, "done": False, "time": ""} for a, b in lines]))
    return with_cues(scenes)


# ── the situation (pure) ─────────────────────────────────────────────────────

def _speakable(text: str) -> str:
    t = _days(_short(text, 160)).replace(" · ", ", ").replace(" — ", ", ").replace("°C", " degrees").replace("% ", " percent ")
    t = re.sub(r"%(?=\W|$)", " percent", t)
    return re.sub(r"\b(\d+) h\b", lambda m: _count(int(m[1]), "hour"), re.sub(r"\b(\d+) min\b", lambda m: _count(int(m[1]), "minute"), t))


def _public(level: int, cat: str, text: str, private: bool) -> tuple[str, str]:
    """(line, detail) of a sitrep item as it may be shown."""
    if cat in ("INBOX", "MISSED", "GOOGLE"):
        return _split_note(level, cat, text, private)
    if private or cat in ("WEATHER", "SYSTEMS") or not (sensitive(text) or cat == "TRAVEL PRIVATE"):
        return _plain(text), ""
    if cat == "CALENDAR":
        m = re.match(r"((?:Now|Next): )?(all day|\d\d:\d\d(?: tomorrow)?)?", text)
        return f"{m[1] or ''}{m[2] or ''} Private appointment".strip(), ""
    if cat.startswith("TRAVEL"):
        return f"{text.split(' for ')[0] if not sensitive(text.split(' for ')[0]) else 'Leave'} for a private appointment", ""
    if cat == "DEADLINE":
        tail = text.rpartition(" — ")[2] if " — " in text else ""
        return "A private deadline" + (f", {tail}" if re.fullmatch(r"(?:was due )?[\w ]+", tail) and not sensitive(tail) else ""), ""
    if cat == "ERRAND":
        return ("A private errand is overdue" if text.startswith("Overdue") else "A private errand is due today"), ""
    if cat == "MISSION":
        head = re.split(r" · (?:next|JARVIS): ", text)[0]
        return (head if not sensitive(head) else "A private mission"), ""
    return "Something private", ""


def make_situation(items: list, now: dt.datetime, private: bool = False, missing=()) -> list[dict]:
    """`items` as from sitrep.gather(): (level, category, text), most urgent first."""
    from plugins import sitrep
    hidden = set()
    if not private:                      # an event hidden for its place must not be named by the line about leaving for it
        for _l, cat, text in items:
            if cat == "CALENDAR" and sensitive(text):
                hidden.add(re.sub(r"^(?:(?:Now|Next): )?(?:all day|\d\d:\d\d(?: tomorrow)?)\s*", "", text).split(" @ ")[0].strip())
    rows = []
    for level, cat, text in items:
        line, detail = _public(level, cat, text, private)
        if cat.startswith("TRAVEL") and any(h and h in text for h in hidden):
            line = f"{text.split(' for ')[0]} for a private appointment"
        rows.append({"text": line, "note": detail or cat.split()[0].lower(), "level": level, "done": False, "time": "", "_say": _speakable(line) + (f", {_short(detail, 120)}" if detail else "")})
    lost = [name for key, name in {"calendar": "the calendar", **{k: n for k, n in _MISSED.items() if k != "events"}}.items() if key in missing]
    lost_text = f"Couldn't be reached: {', '.join(lost)}." if lost else ""
    if not rows:
        return message(f"All quiet: nothing needs you in the next few hours. {lost_text}" if not lost else f"Nothing to report from what answered. {lost_text}", "SITUATION")
    colour = sitrep.condition(items)

    def scene(id: str, label: str, title: str, part: list, tone: str, cues: list) -> dict:
        say = ". ".join(r["_say"] for r in part[:3]) + "." + (f" {len(part) - 3} more on the list." if len(part) > 3 else "")
        more = ". ".join(r["_say"] for r in part[3:15])
        return _scene("list", id, label, title, say, more, tone, cues=cues, items=[{k: v for k, v in r.items() if k != "_say"} for r in part[:8]])

    top, rest = [r for r in rows if r["level"] >= 2], [r for r in rows if r["level"] < 2]
    if not top:
        scenes = [scene("situation", f"SITUATION · {now:%H:%M}", "All green", rest, "", ["green", "situation"])]
        scenes[0]["say"] = "Nothing is pressing. " + scenes[0]["say"]
    else:
        scenes = [scene("situation", f"SITUATION · {now:%H:%M}", f"Condition {colour.lower()}", top, "red" if colour == "RED" else "amber", ["condition", "situation"])]
        if rest:
            scenes.append(scene("rest", "FOR INFORMATION", "Everything else", rest, "", ["everything else", "otherwise"]))
    if lost_text:
        scenes[0]["note"] = lost_text
        scenes[0]["say"] += f" {lost_text}"
    return with_cues(scenes)


# ── gathering ────────────────────────────────────────────────────────────────

def _now() -> dt.datetime:
    return dt.datetime.now().astimezone().replace(microsecond=0)


def _gather(sources: dict, timeout: float) -> tuple[dict, set[str]]:
    """({source: value}, the ones that failed or were late). All at once, one deadline for the lot."""
    got: dict = {}

    def one(name, fn):
        try:
            got[name] = fn()
        except Exception as e:
            print(f"[bigscreen_show] {name}: {type(e).__name__}: {e}")

    threads = [threading.Thread(target=one, args=x, daemon=True, name=f"show-{x[0]}") for x in sources.items()]
    for t in threads:
        t.start()
    end = time.monotonic() + max(0.0, float(timeout))
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    values = {n: got[n] for n in sources if n in got}                # a late one may still write into `got`
    return values, set(sources) - set(values)


def _events() -> list[dict] | None:
    """None: no calendar connected. A sign-in that broke raises, so that nobody is told their day is empty."""
    from plugins import _google_auth as gauth
    rows = bs._events()
    if not rows:
        said = gauth.trouble("calendar")
        if said:
            raise RuntimeError(said[0])
        if not gauth.libraries_installed() or gauth.check("calendar"):
            return None
    return rows


def _todos() -> list[str]:
    from plugins import _google_auth as gauth
    rows = bs._todos()
    said = [] if rows else gauth.trouble("tasks")
    if said:
        raise RuntimeError(said[0])
    return rows


def _forecast() -> dict | None:
    city = wx.home_city()
    if not city:
        return None
    g = wx.geocode(city)
    return {"name": g["name"], "data": wx.forecast(g["lat"], g["lon"])}


def _leave() -> dict | None:
    from plugins import travel_advisor
    bs._sound(travel_advisor.CACHE_FILE)
    p = bs._leave()
    return {**p, "leave_at": p["leave_at"].astimezone(), "start": p["start"].astimezone()} if p else None


def _day_sources() -> dict:
    return {"events": _events, "plan": bs._plan, "leave": _leave, "todos": _todos, "deadlines": bs._deadlines, "errands": bs._errands,
            "weather": _forecast, "inbox": bs._inbox, "missed": bs._missed, "systems": bs._systems, "brief": bs._brief}


def _situation_sources() -> dict:
    """sitrep's own, but a damaged file is never loaded (loading sets it aside), and the calendar and the way there are read here:
    sitrep has no place in its line about leaving, by which a private appointment is known, and takes the calendar's clock for this one's."""
    from plugins import deadline_radar, errands, mission_control, sitrep
    files = {"deadlines": deadline_radar.FILE, "missions": mission_control.FILE, "errands": errands.FILE}

    def sound(name, fn):
        def read():
            bs._sound(files[name])
            return fn()
        return read
    return {n: sound(n, f) if n in files else f for n, f in sitrep.SOURCES.items()} | {"leave": _leave_item, "calendar": _event_item}


def _leave_item() -> list:
    p = _leave()
    if not p:
        return []
    level, words = _leave_words(p, _now())
    hidden = sensitive(p["title"], p.get("location"))
    return [(level, "TRAVEL" if not hidden else "TRAVEL PRIVATE", f"{words} for {_plain(p['title'])}")]


def _event_item(now: dt.datetime | None = None) -> list:
    now = now or _now()
    r = next((r for r in _agenda_rows({"events": _events()}, now, True) if r["start"] and _minutes(r["start"], now) > -5), None)
    if not r:
        return []
    mins = _minutes(r["start"], now)
    day = " tomorrow" if r["start"].date() != now.date() else ""
    return [(2 if mins <= 60 else 1, "CALENDAR", f"{'Now' if mins <= 0 else 'Next'}: {r['start']:%H:%M}{day} {r['title']}"
             + (f" @ {r['place']}" if r["place"] else ""))]


# ── the shows ────────────────────────────────────────────────────────────────

def _safe(what: str, label: str, fn) -> list[dict]:
    try:
        return fn()
    except Exception as e:
        print(f"[bigscreen_show] {what}: {type(e).__name__}: {e}")
        return message(f"I couldn't put the {what} together just now.", label)


def day(private: bool = False, timeout: float = 6.0) -> list[dict]:
    def make():
        v, missing = _gather(_day_sources(), timeout)
        return make_day(v, _now(), private, missing)
    return _safe("briefing", "YOUR BRIEFING", make)


def research(private: bool = False) -> list[dict]:
    return _safe("research brief", "RESEARCH", lambda: make_research(bs._brief(), _now(), private))


def mission(name: str = "", private: bool = False) -> list[dict]:
    """One mission; without a name the newest active one, and a word on the others."""
    def make():
        from plugins import mission_control as mc
        bs._sound(mc.FILE)
        data = mc._load()
        m = mc.find(name, data)
        others = [x for x in data["missions"] if x.get("status") == "active" and x is not m]
        return make_mission(m, _now().date(), others if not str(name or "").strip() or not m else (), private)
    return _safe("mission", "MISSION", make)


def situation(private: bool = False, timeout: float = 6.0) -> list[dict]:
    def make():
        from plugins import sitrep
        answered = set()

        def noted(n, fn):
            def read():
                out = list(fn() or [])
                answered.add(n)
                return out
            return read
        sources = {n: noted(n, f) for n, f in _situation_sources().items()}
        items = sitrep.gather(timeout, sources)
        return make_situation(items, _now(), private, set(sources) - set(answered))
    return _safe("situation report", "SITUATION", make)


# ── invented data ────────────────────────────────────────────────────────────

def demo() -> list[dict]:
    """One scene of every kind but a picture: tests, screenshots, trying it out. Nobody's real day."""
    papers = [{"title": "A sample paper on rough volatility", "authors": "A. Example, B. Sample et al.",
               "why": "It calibrates in seconds, which is the step your own code is slowest at."},
              {"title": "Another invented title about option pricing", "authors": "C. Placeholder", "why": "It uses the same data set."}]
    temps = [7.2, 7.4, 7.1, 6.8, 6.5, 6.1, 5.8, 5.5, 5.2, 5.0, 4.8, 4.6]
    rain = [10, 30, 70, 80, 75, 40, 20, 10, 5, 5, 0, 0]
    return with_cues([
        _scene("opening", "opening", "YOUR BRIEFING", "Wednesday 23 December", "It is Wednesday 23 December. 4 events are ahead. 2 things need doing today.",
               cues=["wednesday", "december"], stats=[{"value": "4", "label": "events ahead"}, {"value": "2", "label": "due"}, {"value": "7°", "label": "outside"}]),
        _scene("agenda", "agenda", "YOUR DAY", "Next: Supervisor meeting, 14:00",
               "Next is Supervisor meeting at 14:00, in 42 minutes, place: Room 5. Leave at 13:35 (transit, about 20 minutes). Then Call with the lab at 16:30.",
               "Dinner at the harbour is at 19:00.", "amber", "Leave at 13:35 (transit, about 20 minutes)", ["calendar", "supervisor"], now="13:18",
               items=[{"time": "13:00", "end": "13:30", "text": "Reading group", "place": "online", "level": 1, "now": True},
                      {"time": "14:00", "end": "15:00", "text": "Supervisor meeting", "place": "Room 5", "level": 2, "now": False},
                      {"time": "16:30", "end": "17:15", "text": "Call with the lab", "place": "", "level": 1, "now": False},
                      {"time": "19:00", "end": "21:00", "text": "Dinner at the harbour", "place": "Pier 3", "level": 1, "now": False}]),
        _scene("list", "due", "DUE", "What is due", "The deadline for Conference abstract is today at 23:59, in about 11 hours. Return the library books is overdue.",
               "Order printer ink: due today.", "amber", cues=["deadline", "overdue"],
               items=[{"text": "Conference abstract", "note": "due today at 23:59", "level": 2, "done": False, "time": "23:59"},
                      {"text": "Return the library books", "note": "overdue", "level": 2, "done": False, "time": ""},
                      {"text": "Order printer ink", "note": "due today", "level": 1, "done": False, "time": ""}]),
        _scene("weather", "weather", "WEATHER · LONDON", "7°, light rain", "7 degrees and light rain in London now, from 4 to 8 today. Rain likely from 15:00 until about 18:00.",
               "The chance is up to 80%. Tomorrow: overcast, 3 to 6 degrees.", "amber", cues=["rain", "weather", "umbrella"], now={"temp": 7.0, "words": "light rain"},
               low=4.1, high=8.0, hours=[{"t": f"{13 + i:02d}:00" if i < 11 else "00:00", "temp": t, "rain": r} for i, (t, r) in enumerate(zip(temps, rain))],
               text="Rain likely from 15:00 until about 18:00"),
        _scene("mission", "mission", "OPERATION KESTREL", "Submit the workshop paper", "Operation Kestrel: Submit the workshop paper. 2 of 5 steps are done, 9 days left.",
               cues=["operation kestrel", "mission"], goal="Submit the workshop paper", done=2, total=5, left="9 days left",
               items=[{"text": "Choose the venue", "who": "you", "status": "done", "due": ""},
                      {"text": "Collect related work", "who": "jarvis", "status": "done", "due": ""},
                      {"text": "Run the last experiment", "who": "you", "status": "active", "due": "Friday"},
                      {"text": "Check the references", "who": "jarvis", "status": "pending", "due": "29 December"},
                      {"text": "Send it in", "who": "you", "status": "pending", "due": "1 January"}]),
        _scene("papers", "reading", "WORTH READING", papers[0]["title"] if len(papers) == 1 else f"{len(papers)} papers to open", "A paper to read: " + _paper_say(papers[0]), papers[1]["title"], cues=["rough", "calibrates"],
               items=papers, first=0),
        _scene("moves", "markets", "MARKETS", "1 unusual move", "Index A is down 2.4 percent, 2.5 times its usual daily move.", "Index B is up 0.6 percent.", "amber", "as of 08:10",
               ["markets", "index"], items=[{"name": "Index A", "change": -2.4, "text": "4,812.00, 2.5× its usual daily move"}, {"name": "Index B", "change": 0.6, "text": "1,204.50"},
                                            {"name": "10-year yield", "change": None, "text": "4.12%, +0.03"}], lines=["Volatility is calm"]),
        _scene("message", "message", "", "", "That is everything for now.", cues=["everything for now"], text="That is everything for now."),
    ])
