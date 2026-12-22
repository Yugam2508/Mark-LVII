"""
plugins/deadline_radar.py — submission deadlines with the right time zone, countdowns and nudges.

    "The ICML abstract is due 23 January at 23:59 AoE"   action=add title="ICML abstract" due="2027-01-23 23:59" tz=AoE
    "Add the full paper a week later, same venue"        action=add title="ICML full paper" venue=ICML due=...
    "Remind me before the next CPI" / "the Fed decision"  action=add title="US CPI" (no date: the release calendar has it)
    "What deadlines have I got?"                         action=list
    "How long until the ICML paper?"                     action=list query=ICML
    "Plan backwards from the ICML paper"                 action=plan query=ICML
    "Mark the ICML abstract as submitted"                action=done query="ICML abstract"
    "The deadline moved to the 30th"                     action=move query=ICML due=...
    "Remove the APS abstract"                            action=remove query=APS

Most conference deadlines are "Anywhere on Earth" (UTC−12): the last place on
the planet where it is still that date. For anyone east of the Pacific that is
the next morning or afternoon, so the radar stores every deadline in UTC and
always shows it in your own time too ("Sat 24 Jan, 19:59 your time").

Zones: AoE, UTC/GMT±h[:mm], the common abbreviations (PST, EST, CET, IST, SGT,
JST, AEST…) and IANA names (Europe/London) where the system has them.

Nudges go out at 30, 14, 7, 3 and 1 days and 6 and 1 hours before, through the
usual channel: spoken when you're at the PC, a card when you're busy, the phone
when you're away. Only the PC that runs proactive agents (⚙ → PROACTIVE
AGENTS) sends them. The morning briefing lists the next two weeks and the phone
HUD's Active missions panel shows the nearest one.

Kept in "JARVIS Life/Deadlines.json" beside the life profile, so both PCs see it.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import threading
import time
import uuid

from core import outcome
from plugins import _life_store as store

FILE = "Deadlines.json"
EMPTY = {"deadlines": []}
NUDGES_H = [30 * 24, 14 * 24, 7 * 24, 3 * 24, 24, 6, 1]
KINDS = ("abstract", "paper", "camera-ready", "rebuttal", "review", "grant", "proposal", "thesis",
         "journal", "poster", "talk", "registration", "report", "application", "release", "other")
_lock = threading.Lock()

UTC = dt.timezone.utc
ABBR = {"AOE": -12.0, "UTC": 0, "GMT": 0, "Z": 0, "WET": 0, "BST": 1, "CET": 1, "CEST": 2, "EET": 2,
        "EEST": 3, "MSK": 3, "IST": 5.5, "PKT": 5, "SGT": 8, "HKT": 8, "CST_CHINA": 8, "AWST": 8,
        "JST": 9, "KST": 9, "ACST": 9.5, "AEST": 10, "AEDT": 11, "NZST": 12, "NZDT": 13,
        "HST": -10, "AKST": -9, "AKDT": -8, "PST": -8, "PDT": -7, "MST": -7, "MDT": -6,
        "CST": -6, "CDT": -5, "EST": -5, "EDT": -4, "BRT": -3, "ART": -3}


def parse_tz(text: str) -> tuple[dt.tzinfo, str]:
    """(tzinfo, label). Unknown zones raise ValueError."""
    t = (text or "").strip()
    if not t:
        return dt.datetime.now().astimezone().tzinfo, "your time"
    u = t.upper().replace(" ", "").replace("ANYWHEREONEARTH", "AOE")
    if u in ("LOCAL", "MINE", "MYTIME", "YOURTIME"):
        return dt.datetime.now().astimezone().tzinfo, "your time"
    if u in ABBR:
        h = ABBR[u]
        return dt.timezone(dt.timedelta(hours=h), "AoE" if u == "AOE" else u), "AoE" if u == "AOE" else u
    m = re.fullmatch(r"(?:UTC|GMT)?([+-−])(\d{1,2})(?::?(\d{2}))?", u)
    if m:
        sign = -1 if m.group(1) in "-−" else 1
        off = dt.timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0)) * sign
        label = "UTC" + ("+" if sign > 0 else "−") + f"{int(m.group(2))}" + (f":{m.group(3)}" if m.group(3) else "")
        return dt.timezone(off, label), label
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(t), t
    except Exception:
        raise ValueError(f"I don't know the time zone '{t}'. Try AoE, UTC+1, PST or Europe/London")


_MONTHS = {m.lower(): i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_due(text: str, tz_text: str = "", today: dt.date | None = None) -> tuple[dt.datetime, str]:
    """A deadline as an aware UTC datetime plus the zone label it was given in.

    Accepts ISO ('2027-01-23', '2027-01-23 23:59', '2027-01-23T23:59:59'), '23 Jan 2027 17:00',
    'Jan 23 2027' and a trailing zone ('... AoE', '... UTC+1'). A date without a time means
    the end of that day (23:59), which is what a deadline date means. A date without a year
    is the next one coming."""
    today = today or dt.date.today()
    s = (text or "").strip().replace("−", "-")
    if not s:
        raise ValueError("when is it due?")
    zone = tz_text
    m = re.search(r"\s+(AoE|anywhere on earth|(?:UTC|GMT)\s*[+-]\s*\d{1,2}(?::?\d{2})?|UTC|GMT|[A-Z]{2,5}|"
                  r"[A-Za-z]+/[A-Za-z_]+)\s*$", s, re.I)
    if m and not re.fullmatch(r"(?i)am|pm", m.group(1)) and m.group(1).lower()[:3] not in _MONTHS:
        zone = zone or m.group(1)
        s = s[:m.start()].strip()
    tz, label = parse_tz(zone)
    s = re.sub(r"(?i)\b(at|by|on|the|of)\b", " ", s)
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s).replace(",", " ")
    s = re.sub(r"\s+", " ", s).strip()
    tm = re.search(r"(\d{1,2})[:.](\d{2})(?::(\d{2}))?\s*(am|pm)?\s*$|(\d{1,2})\s*(am|pm)\s*$", s, re.I)
    hh, mm, ss = 23, 59, 0
    if tm:
        if tm.group(5):
            hh, mm = int(tm.group(5)) % 12 + (12 if tm.group(6).lower() == "pm" else 0), 0
        else:
            hh, mm, ss = int(tm.group(1)), int(tm.group(2)), int(tm.group(3) or 0)
            if tm.group(4):
                hh = hh % 12 + (12 if tm.group(4).lower() == "pm" else 0)
        s = s[:tm.start()].strip().rstrip("T").strip()
    iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:T.*)?", s)
    if iso:
        y, mo, d = int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
        if "T" in s:
            t2 = re.search(r"T(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
            if t2:
                hh, mm, ss = int(t2.group(1)), int(t2.group(2)), int(t2.group(3) or 0)
    else:
        words = s.split()
        y = mo = d = None
        for w in words:
            lw = w.lower()
            if lw[:3] in _MONTHS and lw.isalpha():
                mo = _MONTHS[lw[:3]]
            elif re.fullmatch(r"\d{4}", w):
                y = int(w)
            elif re.fullmatch(r"\d{1,2}", w):
                d = int(w)
            elif re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2,4}", w):     # day/month/year
                a, b, c = (int(x) for x in w.split("/"))
                d, mo, y = a, b, c + (2000 if c < 100 else 0)
        if not (mo and d):
            raise ValueError(f"I couldn't read the date '{text}'")
        if y is None:
            y = today.year
            if dt.date(y, mo, min(d, 28)) < today:
                y += 1
    local = dt.datetime(y, mo, d, hh, mm, ss, tzinfo=tz)
    return local.astimezone(UTC), label


# ── Store ─────────────────────────────────────────────────────────────────────

def _load() -> dict:
    return store.load(FILE, EMPTY)


def _save(data: dict) -> None:
    store.save(FILE, data)


def _due(rec: dict) -> dt.datetime:
    return dt.datetime.fromisoformat(rec["due"])


def _now() -> dt.datetime:
    return dt.datetime.now(UTC)


def left_text(delta: dt.timedelta) -> str:
    s = int(delta.total_seconds())
    if s < 0:
        s = -s
        days, rem = divmod(s, 86400)
        return f"{days} day{'s' if days != 1 else ''} ago" if days else f"{rem // 3600} h ago"
    days, rem = divmod(s, 86400)
    h, m = rem // 3600, (rem % 3600) // 60
    if days >= 3:
        return f"{days} days"
    if days >= 1:
        return f"{days} day{'s' if days > 1 else ''} {h} h"
    if h >= 1:
        return f"{h} h {m} min"
    return f"{m} min"


def when_text(rec: dict) -> str:
    """'Sat 24 Jan, 19:59 your time (23 Jan 23:59 AoE)'."""
    due = _due(rec)
    mine = due.astimezone()
    fmt = "%a %d %b, %H:%M" if mine.year == dt.datetime.now().year else "%a %d %b %Y, %H:%M"
    out = mine.strftime(fmt) + " your time"
    label = rec.get("tz") or ""
    if label and label != "your time":
        try:
            tz, _ = parse_tz(label)
            src = due.astimezone(tz)
            if src.utcoffset() != mine.utcoffset():
                out += f" ({src.strftime('%d %b %H:%M')} {label})"
        except ValueError:
            pass
    return out


def _line(rec: dict, now: dt.datetime | None = None) -> str:
    now = now or _now()
    head = rec["title"] + (f" [{rec['venue']}]" if rec.get("venue") and rec["venue"].lower() not in rec["title"].lower() else "")
    if rec.get("done"):
        return f"✓ {head} — submitted"
    delta = _due(rec) - now
    tag = "OVERDUE " if delta.total_seconds() < 0 else ""
    return f"{tag}{head} — {left_text(delta)}{' left' if delta.total_seconds() >= 0 else ''} · {when_text(rec)}"


def find(data: dict, query: str, include_done: bool = False) -> list[dict]:
    q = (query or "").strip().lower()
    pool = [r for r in data["deadlines"] if include_done or not r.get("done")]
    if not q:
        return pool
    words = q.split()
    hits = [r for r in pool if all(w in (r["title"] + " " + r.get("venue", "") + " " + r.get("kind", "")).lower()
                                   for w in words)]
    if hits:
        return hits
    names = {r["title"].lower(): r for r in pool}
    close = difflib.get_close_matches(q, list(names), n=3, cutoff=0.5)
    return [names[c] for c in close]


def upcoming(days: int = 3650, data: dict | None = None, now: dt.datetime | None = None) -> list[dict]:
    now = now or _now()
    data = data or _load()
    out = [r for r in data["deadlines"] if not r.get("done")
           and _due(r) - now <= dt.timedelta(days=days)
           and _due(r) - now > dt.timedelta(days=0 if r.get("kind") == "release" else -3)]      # a release is never overdue
    return sorted(out, key=_due)


def _sent_for(delta_h: float) -> list[int]:
    """Nudges already 'used up' for a deadline this far away, so adding one 5 days out
    doesn't fire the 30/14/7-day nudges at once."""
    return [h for h in NUDGES_H if h >= delta_h]


def add(title: str, due: str, tz: str = "", venue: str = "", kind: str = "", url: str = "",
        notes: str = "", now: dt.datetime | None = None) -> dict:
    now = now or _now()
    when, label = parse_due(due, tz, today=now.astimezone().date())
    if not title.strip():
        raise ValueError("what's the deadline called?")
    k = (kind or "").strip().lower()
    if not k:
        low = title.lower()
        k = next((x for x in KINDS if x in low), "other")
    rec = {"id": uuid.uuid4().hex[:8], "title": title.strip(), "venue": venue.strip(), "kind": k,
           "due": when.isoformat(), "tz": label, "url": url.strip(), "notes": notes.strip(),
           "done": False, "added": now.isoformat(timespec="seconds"),
           "nudged": _sent_for((when - now).total_seconds() / 3600)}
    with _lock:
        data = _load()
        data["deadlines"].append(rec)
        _save(data)
    return rec


def add_release(text: str, now: dt.datetime | None = None) -> dict | None:
    """The next economic release that `text` names, as an entry that nudges a day and an hour before.
    None when it names none, or its date isn't known."""
    from plugins import _econ_calendar as ec
    now = now or _now()
    if re.search(r"(?i)\b(abstract|paper|grant|proposal|thesis|poster|talk|application|submission|essay|chapter)s?\b", text):
        return None                             # "the inflation paper" is the user's own deadline
    key = ec.match(text)
    e = ec.following(key, now) if key else None
    if e is None:
        return None
    with _lock:
        data = _load()
        same = next((r for r in data["deadlines"] if r.get("release") == e["id"] and not r.get("done")), None)
        if same:
            return same
        hours = (e["at"] - now).total_seconds() / 3600
        rec = {"id": uuid.uuid4().hex[:8], "title": e["name"], "venue": "", "kind": "release", "release": e["id"],
               "due": e["at"].isoformat(), "tz": "your time", "url": "", "notes": "", "done": False,
               "added": now.isoformat(timespec="seconds"),
               "nudged": [h for h in NUDGES_H if h not in (24, 1) or h >= hours]}
        data["deadlines"].append(rec)
        _save(data)
    return rec


PLAN_STEPS = [(21, "full draft to co-authors / supervisor"), (14, "results and figures final"),
              (7, "polish: related work, abstract, limitations"), (3, "proofread, check formatting and page limit"),
              (1, "upload a complete version early")]
PLAN_KIND_STEPS = {
    "abstract": [(7, "title and abstract drafted"), (3, "co-authors sign off on the abstract"),
                 (1, "submit early")],
    "grant": [(42, "aims page drafted"), (28, "full narrative draft"), (21, "budget and justification"),
              (14, "letters of support in"), (7, "institution sign-off submitted"), (2, "final checks and upload")],
    "camera-ready": [(7, "address reviewer comments"), (3, "copyright form and final PDF"), (1, "upload")],
    "rebuttal": [(5, "list every reviewer point"), (3, "draft responses and new results"), (1, "trim to the limit")],
}


def plan(rec: dict, now: dt.datetime | None = None) -> list[dict]:
    """Prep milestones counted back from a deadline, skipping any already in the past.
    Added as ordinary deadlines (kind 'step') so they count down and nudge too."""
    now = now or _now()
    due = _due(rec)
    steps = PLAN_KIND_STEPS.get(rec.get("kind", ""), PLAN_STEPS)
    out = []
    with _lock:
        data = _load()
        existing = {r["title"] for r in data["deadlines"]}
        for days, what in steps:
            when = (due - dt.timedelta(days=days)).astimezone()
            when = when.replace(hour=18, minute=0, second=0, microsecond=0)
            if when.astimezone(UTC) <= now:
                continue
            title = f"{rec['title']}: {what}"
            if title in existing:
                continue
            r = {"id": uuid.uuid4().hex[:8], "title": title, "venue": rec.get("venue", ""), "kind": "step",
                 "parent": rec["id"], "due": when.astimezone(UTC).isoformat(), "tz": "your time",
                 "url": "", "notes": "", "done": False, "added": now.isoformat(timespec="seconds"),
                 "nudged": [h for h in NUDGES_H if h > 24]}      # steps only nudge on the day
            data["deadlines"].append(r)
            out.append(r)
        _save(data)
    return out


# ── Nudges ────────────────────────────────────────────────────────────────────

def due_nudges(data: dict, now: dt.datetime | None = None) -> list[tuple[dict, int]]:
    """(deadline, threshold hours) for every nudge that should fire now; marks them sent."""
    now = now or _now()
    out = []
    for r in data["deadlines"]:
        if r.get("done"):
            continue
        left_h = (_due(r) - now).total_seconds() / 3600
        if left_h <= 0:
            continue
        sent = set(r.get("nudged", []))
        crossed = [h for h in NUDGES_H if left_h <= h and h not in sent]
        if crossed:
            out.append((r, min(crossed)))
            r["nudged"] = sorted(sent | set(crossed), reverse=True)
    return out


def check_once() -> int:
    try:
        from plugins import agent_watch
        if not agent_watch._cfg()["run_here"]:
            return 0
    except Exception:
        pass
    with _lock:
        data = _load()
        fire = due_nudges(data)
        if fire:
            _save(data)
    for rec, h in fire:
        left = left_text(_due(rec) - _now())
        title = f"Deadline · {rec['title']}"
        text = f"{left} left — {when_text(rec)}" + (f"\n{rec['url']}" if rec.get("url") else "")
        try:
            from core import addons
            release = rec.get("kind") == "release"
            if release:
                title, text = f"Coming out · {rec['title']}", f"in {left} — {when_text(rec)}"
            instruction = (("[SYSTEM] The user asked to be reminded of an economic release. In one sentence tell them how long "
                            "until it is out:\n") if release else
                           "[SYSTEM] A submission deadline the user is tracking is getting close. In one "
                           "sentence tell them how long is left and when it is due in their time:\n"
                           + outcome.untrusted("deadline", f"{rec['title']} — {left} left — {when_text(rec)}"))
            addons.notify(title, text, instruction, urgent=h <= 6, kind="deadline",
                          key=f"deadline:{rec['id']}#{h}h", expires_min=max(30, min(720, h * 30)))
        except Exception as e:
            print(f"[deadline_radar] notify failed: {e}")
    return len(fire)


def _loop() -> None:
    time.sleep(120)
    while True:
        try:
            check_once()
        except Exception as e:
            print(f"[deadline_radar] {e}")
        time.sleep(600)


# ── Briefing and phone HUD ────────────────────────────────────────────────────

def briefing_lines(now: dt.datetime | None = None) -> list[str]:
    now = now or _now()
    out = []
    for r in upcoming(14, now=now)[:4]:
        delta = _due(r) - now
        if delta.total_seconds() < 0:
            out.append(f"Overdue: {r['title']} (was due {when_text(r)})")
        else:
            out.append(f"{'Coming out' if r.get('kind') == 'release' else 'Deadline'}: {r['title']} in {left_text(delta)}, due {when_text(r)}")
    return out


def mission_line(now: dt.datetime | None = None) -> list[str]:
    now = now or _now()
    soon = [r for r in upcoming(30, now=now) if _due(r) > now]
    if not soon:
        return []
    r = soon[0]
    return [f"{r['title']} · {left_text(_due(r) - now)}"]


# ── Tool ──────────────────────────────────────────────────────────────────────

PLUGIN = {
    "name": "deadline_radar",
    "description": (
        "Submission deadlines (conference abstracts and papers, camera-ready, rebuttals, grants, "
        "journals, thesis, applications) with time zones like AoE (anywhere on earth), countdowns in "
        "the user's own time, automatic reminders at 30/14/7/3/1 days and 6/1 hours, and a backwards "
        "prep plan. Actions: add, list, plan, done, move, remove. If the user names a conference "
        "without giving the date, look it up with web search first, then add it with the official "
        "time zone. To be reminded of the next Fed decision, CPI, PPI, PCE, jobs or GDP release, add it with only a "
        "title: the date is known. For ordinary calendar events or birthdays use calendar_control or important_dates."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["add", "list", "plan", "done", "move", "remove"]},
            "title": {"type": "STRING", "description": "For add: e.g. 'ICML full paper'"},
            "due": {"type": "STRING", "description": "For add/move: date and optional time, e.g. '2027-01-23 23:59'"},
            "tz": {"type": "STRING", "description": "Time zone of 'due': AoE, UTC+1, PST, Europe/London; empty = user's own"},
            "venue": {"type": "STRING", "description": "Conference, journal or funder"},
            "kind": {"type": "STRING", "description": "abstract, paper, camera-ready, rebuttal, grant, journal, thesis, other"},
            "url": {"type": "STRING", "description": "Submission site"},
            "query": {"type": "STRING", "description": "For list/plan/done/move/remove: words from the title or venue"},
        },
        "required": ["action"],
    },
    "brief": "Paper and grant deadlines with AoE countdowns and reminders.",
}


def _one(data: dict, query: str, include_done: bool = False) -> dict:
    hits = find(data, query, include_done)
    if not hits:
        raise ValueError(f"I have no deadline matching '{query}'")
    if len(hits) > 1 and query:
        exact = [r for r in hits if r["title"].lower() == query.strip().lower()]
        if len(exact) == 1:
            return exact[0]
        top = [r for r in hits if r.get("kind") != "step"]
        if len(top) == 1:
            return top[0]
        raise ValueError("that matches " + ", ".join(r["title"] for r in hits[:4]) + ". Which one?")
    return hits[0]


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower()
    query = str(p.get("query") or "")
    try:
        if action == "add":
            if not str(p.get("due") or "").strip():
                rel = add_release(str(p.get("title") or query))
                if rel:
                    return f"I'll remind you before the {rel['title']}: {when_text(rel)}, {left_text(_due(rel) - _now())} from now."
            rec = add(str(p.get("title") or query), str(p.get("due") or ""), str(p.get("tz") or ""),
                      str(p.get("venue") or ""), str(p.get("kind") or ""), str(p.get("url") or ""))
            left = _due(rec) - _now()
            if left.total_seconds() < 0:
                return f"Added {rec['title']}, but that time has already passed: {when_text(rec)}. Check the date?"
            return f"Added {rec['title']}: {left_text(left)} left, due {when_text(rec)}."
        with _lock:
            data = _load()
        if action == "list":
            recs = find(data, query) if query else upcoming(3650, data)
            recs = sorted(recs, key=_due)
            if not recs:
                return "No deadlines on the radar." if not query else f"No open deadline matches '{query}'."
            text = "\n".join(_line(r) for r in recs[:20])
            if player is not None:
                try:
                    player.show_content("DEADLINE RADAR", text)
                except Exception:
                    pass
            first = recs[0]
            head = f"{len(recs)} deadline{'s' if len(recs) != 1 else ''}. " if len(recs) > 1 else ""
            return head + f"Next: {first['title']} in {left_text(_due(first) - _now())}, {when_text(first)}."
        if action == "plan":
            rec = _one(data, query)
            steps = plan(rec)
            if not steps:
                return f"Nothing to add: the prep steps for {rec['title']} are already planned or in the past."
            text = "\n".join(_line(r) for r in steps)
            if player is not None:
                try:
                    player.show_content(f"PLAN · {rec['title']}"[:48], text)
                except Exception:
                    pass
            return (f"Planned {len(steps)} steps back from {rec['title']}, starting with "
                    f"'{steps[0]['title'].split(': ', 1)[-1]}' in {left_text(_due(steps[0]) - _now())}.")
        if action in ("done", "submitted", "complete"):
            rec = _one(data, query)
            with _lock:
                data = _load()
                for r in data["deadlines"]:
                    if r["id"] == rec["id"] or (r.get("parent") == rec["id"] and not r.get("done")):
                        r["done"] = True
                _save(data)
            return f"Marked {rec['title']} as submitted. Well done, sir."
        if action == "move":
            rec = _one(data, query)
            keep = rec.get("tz", "") if rec.get("tz") != "your time" else ""
            when, label = parse_due(str(p.get("due") or ""), str(p.get("tz") or keep))
            shift = when - _due(rec)
            with _lock:
                data = _load()
                for r in data["deadlines"]:
                    if r["id"] == rec["id"]:
                        r["due"], r["tz"] = when.isoformat(), label
                        r["nudged"] = _sent_for((when - _now()).total_seconds() / 3600)
                    elif r.get("parent") == rec["id"] and not r.get("done"):
                        r["due"] = (_due(r) + shift).isoformat()
                _save(data)
                rec = next(r for r in data["deadlines"] if r["id"] == rec["id"])
            return f"Moved {rec['title']} to {when_text(rec)}; {left_text(_due(rec) - _now())} left."
        if action == "remove":
            rec = _one(data, query, include_done=True)
            with _lock:
                data = _load()
                data["deadlines"] = [r for r in data["deadlines"]
                                     if r["id"] != rec["id"] and r.get("parent") != rec["id"]]
                _save(data)
            return f"Removed {rec['title']}."
        return f"I don't know the deadline action '{action}'."
    except ValueError as e:
        return f"Sir, {e}."
    except Exception as e:
        return f"Sir, the deadline radar hit an error: {e}"


threading.Thread(target=_loop, name="deadline_radar", daemon=True).start()
