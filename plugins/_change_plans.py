"""
plugins/_change_plans.py — "I'm sick today", "push everything after 3 by an hour".

A helper, not a skill. calendar_control's `change` action uses it. Three separate parts:

    sort()    looks at the stretch of day that changes and decides for each event:
                  move    only yours: gets a new time
                  note    other people are in it: it stays, and they get asked in a draft
                  stay    a flight, an exam, the dentist, a class: only somebody else can move it
    card()    all of it on one card, before anything happens
    apply()   moves the events and reminders, writes the drafts. "undo" puts the moves back

RULES
    * Moving an event with guests would write to them, so that never happens here.
    * A note to other people is a draft in Gmail. It goes out only when the person presses SEND
      on it, and it doesn't say why (being ill is nobody's business unless they say so).
    * An event that changed while the card was up is left alone.
"""
from __future__ import annotations

import datetime as dt
import re

from plugins import _mail_actions as ma, calendar_control as cal

LOOK_DAYS = 7                 # how far ahead a cleared day's events may go
MAX_GUESTS = 10
# Things that happen when they happen, whoever put them in the calendar.
FIXED = re.compile(r"\b(flights?|fly|train to|bus to|ferry|exam|midterm|final|quiz|test|lecture|class|tutorial|seminar|lab|"
                   r"dentist|doctor|dr|clinic|hospital|physio|appointment|interview|concert|show|match|game|race|"
                   r"wedding|funeral|birthday|due|deadline)\b|\b[A-Z]{2,4}\d{4}[A-Z]{0,2}\b", re.I)


def _t(ev: dict, key: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(ev[key]["dateTime"].replace("Z", "+00:00")).astimezone()
    except (KeyError, ValueError, TypeError):
        return None


def _events(svc, start: dt.datetime, end: dt.datetime) -> list[dict]:
    resp = svc.events().list(calendarId="primary", singleEvents=True, orderBy="startTime", maxResults=250,
                             timeMin=start.isoformat(), timeMax=end.isoformat()).execute()
    return [e for e in resp.get("items", []) if e.get("status") != "cancelled"]


def _others(ev: dict) -> list[dict]:
    return [a for a in ev.get("attendees") or [] if not a.get("self") and not a.get("resource")]


def _write_to(ev: dict) -> list[dict]:
    """Who to ask about an event with other people: its organiser, or the guests when that's you."""
    org = ev.get("organizer") or {}
    if org.get("email") and not org.get("self"):
        return [{"name": org.get("displayName") or "", "email": org["email"]}]
    return [{"name": a.get("displayName") or "", "email": a["email"]} for a in _others(ev) if a.get("email")]


def _why_fixed(ev: dict) -> str:
    if ev.get("eventType", "default") != "default":
        return "it was made by Google or another app"
    if (ev.get("organizer") or {}).get("email") and not ev["organizer"].get("self"):
        return "somebody else set it"
    if FIXED.search(str(ev.get("summary") or "")):
        return "it looks like its time is fixed (press EDIT to move it anyway)"
    return ""


def sort(events: list[dict], busy_after: list[dict], start: dt.datetime, end: dt.datetime, minutes: int = 0,
         to_day: dt.date | None = None, now: dt.datetime | None = None) -> list[dict]:
    """One row per timed event that begins in [start, end). `busy_after` are the events of the days ahead,
    for finding a free stretch when a day is cleared (no `minutes` and no `to_day`). No network."""
    now = now or cal._local_now()
    rows, taken = [], []
    for ev in events:
        a, b = _t(ev, "start"), _t(ev, "end")
        if a is None or b is None or not start <= a < end or a <= now:
            continue                                    # all day, already begun, or outside the stretch
        if any(g.get("self") and g.get("responseStatus") == "declined" for g in ev.get("attendees") or []):
            continue
        row = {"id": ev["id"], "title": ma.clean(ev.get("summary")) or "(no title)", "start": a, "end": b, "new": None,
               "kind": "move", "why": "", "to": [], "warn": []}
        if minutes:
            row["new"] = a + dt.timedelta(minutes=minutes)
        elif to_day:
            row["new"] = dt.datetime.combine(to_day, a.time()).astimezone()
        people = _others(ev)
        if people:
            row.update(kind="note", to=_write_to(ev))
            if ev.get("guestsCanSeeOtherGuests") is False and len(row["to"]) > 1:
                row.update(kind="stay", why="its guests can't see each other, so write to them yourself")
            elif not row["to"] or len(row["to"]) > MAX_GUESTS:
                row.update(kind="stay", why="too many people to write to" if row["to"] else "I have no address for the others")
        else:
            row["why"] = _why_fixed(ev)
            if not row["why"] and not row["new"] and ev.get("recurringEventId"):
                row["why"] = "it repeats, so there is a next one"
            if row["why"]:
                row["kind"] = "stay"
        rows.append(row)
    moving = {r["id"] for r in rows if r["kind"] == "move"}
    still = [(r, _t(r, "start"), _t(r, "end")) for r in [*events, *busy_after]
             if r["id"] not in moving and r.get("transparency") != "transparent" and _t(r, "start") and _t(r, "end")]
    lo, hi = cal._hours()
    for r in rows:
        if r["kind"] != "move":
            continue
        length = r["end"] - r["start"]
        if r["new"] is None:
            r["new"] = _gap([(x, y) for _, x, y in still] + taken, r["start"], length, end)
            if r["new"] is None:
                r.update(kind="stay", why=f"no free time for it in the next {LOOK_DAYS} days")
                continue
            taken.append((r["new"], r["new"] + length))
        a, b = r["new"], r["new"] + length
        r["warn"] = [f"overlaps {x.strftime('%H:%M')} {ma.clean(e.get('summary') or '(no title)', 50)}"
                     for e, x, y in still if x < b and y > a][:2]
        if b.date() != a.date() or b.time() > hi or a.time() < lo:
            r["warn"].append(f"that is outside your day ({lo.strftime('%H:%M')}–{hi.strftime('%H:%M')})")
        if a <= now:
            r.update(kind="stay", why="its new time would already be past", new=None, warn=[])
    return rows


def _gap(busy: list[tuple[dt.datetime, dt.datetime]], was: dt.datetime, length: dt.timedelta,
         after: dt.datetime) -> dt.datetime | None:
    """The free start nearest to the same time of day, on the first day after `after` that has one."""
    lo, hi = cal._hours()
    first = (after - dt.timedelta(seconds=1)).date() + dt.timedelta(days=1)
    for n in range(LOOK_DAYS):
        day = first + dt.timedelta(days=n)
        want = dt.datetime.combine(day, was.time()).astimezone()
        best = None
        for a, b in cal.free_slots(busy, dt.datetime.combine(day, lo).astimezone(), dt.datetime.combine(day, hi).astimezone(),
                                   int(length.total_seconds() // 60)):
            t = min(max(want, a), b - length)
            if best is None or abs(t - want) < abs(best - want):
                best = t
        if best is not None:
            return best
    return None


# ── reminders ─────────────────────────────────────────────────────────────────

def reminders(start: dt.datetime, end: dt.datetime, minutes: int, to_day: dt.date | None) -> list[dict]:
    """One-off reminders in the stretch that is moved, with their new times."""
    from actions import reminder
    out = []
    for r in reminder.coming(start, end):
        at = r["at"]
        new = at + dt.timedelta(minutes=minutes) if minutes else dt.datetime.combine(to_day, at.time()).astimezone()
        if new > cal._local_now():
            out.append({**r, "new": new})
    return out


# ── the card ──────────────────────────────────────────────────────────────────

def _day_time(new: dt.datetime, old: dt.datetime) -> str:
    return new.strftime("%H:%M" if new.date() == old.date() else "%a %d %b %H:%M")


def _name(p: dict) -> str:
    return ma.clean(p["name"] or p["email"].split("@")[0], 40)


def card(rows: list[dict], alarms: list[dict]) -> str:
    out = []
    moves, notes, stays = ([r for r in rows if r["kind"] == k] for k in ("move", "note", "stay"))
    if moves:
        out.append("MOVES")
        for r in moves:
            out.append(f"• {r['title']}: {r['start'].strftime('%a %H:%M')} to {_day_time(r['new'], r['start'])}")
            out += [f"   ⚠ {w}" for w in r["warn"]]
    if alarms:
        out += ["", "REMINDERS THAT MOVE"] + [
            f"• {ma.clean(a['text'], 70)}: {a['at'].strftime('%a %H:%M')} to {_day_time(a['new'], a['at'])}" for a in alarms]
    if notes:
        out += ["", "OTHER PEOPLE ARE IN THESE, SO THEY STAY. I'LL DRAFT A NOTE, NOT SEND IT"]
        for r in notes:
            out.append(f"• {r['title']}, {r['start'].strftime('%a %H:%M')}: ask {', '.join(_name(p) for p in r['to'])} "
                       + (f"about {_day_time(r['new'], r['start'])}" if r["new"] else "for another time"))
    if stays:
        out += ["", "STAYS"] + [f"• {r['title']}, {r['start'].strftime('%a %H:%M')}: {r['why']}" for r in stays]
    return "\n".join(out).strip()


def fields(rows: list[dict]) -> list[dict]:
    """New times as text boxes. Cleared = that one stays; a time typed at one that stays moves it."""
    out = []
    for i, r in enumerate(rows, 1):
        if r["kind"] == "note":
            out.append({"key": f"{i}", "label": f"{r['title']}: draft a note? (clear it for no note)", "value": "yes"})
        else:
            out.append({"key": f"{i}", "label": f"{r['title']}, was {r['start'].strftime('%a %H:%M')}: new time (YYYY-MM-DD HH:MM; "
                                                "empty = stays)",
                        "value": r["new"].strftime("%Y-%m-%d %H:%M") if r["kind"] == "move" else ""})
    return out


def edited(rows: list[dict], values: dict) -> tuple[list[dict], list[str]]:
    out, bad = [], []
    for i, (r, f) in enumerate(zip(rows, fields(rows)), 1):
        said = str(values.get(str(i), f["value"])).strip()
        if r["kind"] == "note":
            out.append(r if said and said.lower() not in ("no", "n") else {**r, "kind": "stay"})
        elif said == f["value"]:
            out.append(r)
        elif not said:
            out.append({**r, "kind": "stay", "new": None})
        else:
            got = cal._parse_start(said)
            if got is None or got[1]:
                bad.append(f"{r['title']}: I couldn't read the time '{said[:30]}'")
            else:
                out.append({**r, "kind": "move", "new": got[0]})
    return out, bad


# ── doing it ──────────────────────────────────────────────────────────────────

def _move(svc, r: dict) -> None:
    ev = svc.events().get(calendarId="primary", eventId=r["id"]).execute()
    if _t(ev, "start") != r["start"] or ev.get("status") == "cancelled":
        raise RuntimeError("it changed in the meantime, so I left it")
    if _others(ev):
        raise RuntimeError("somebody was invited in the meantime, so I left it")
    length = r["end"] - r["start"]
    new = svc.events().patch(calendarId="primary", eventId=r["id"], body={
        "start": {"dateTime": r["new"].isoformat()}, "end": {"dateTime": (r["new"] + length).isoformat()}}).execute()
    if _t(new, "start") != r["new"]:
        raise RuntimeError("Google did not confirm the new time")


def _back(svc, r: dict) -> None:
    ev = svc.events().get(calendarId="primary", eventId=r["id"]).execute()
    if _t(ev, "start") != r["new"]:
        raise RuntimeError("moved again since")
    svc.events().patch(calendarId="primary", eventId=r["id"], body={
        "start": {"dateTime": r["start"].isoformat()}, "end": {"dateTime": r["end"].isoformat()}}).execute()


def note(r: dict, me: str) -> dict:
    """The words of one note. Plain, short, and without the reason."""
    first = [_name(p).split()[0] for p in r["to"] if _name(p)]
    hello = f"Hi {first[0]}" if len(first) == 1 else "Hi all"
    when = f"{r['start'].strftime('%A')} {r['start'].day} {r['start'].strftime('%B at %H:%M')}"
    if r["new"]:
        ask = "Could we move it to " + (r["new"].strftime("%H:%M") if r["new"].date() == r["start"].date() else
                                        f"{r['new'].strftime('%A')} {r['new'].day} {r['new'].strftime('%B at %H:%M')}") + " instead?"
    else:
        ask = "Could we find another time?"
    sign = f"\n\n{me}" if me and me != "the user" else ""
    return {"to": ", ".join(p["email"] for p in r["to"]), "subject": f"{r['title']}, {when}",
            "body": f"{hello},\n\nSorry, I can't make {r['title']} on {when}. {ask}{sign}"}


def draft_notes(rows: list[dict], player=None) -> tuple[int, list[str]]:
    """Saves the notes as Gmail drafts and opens them on one panel. (how many, what went wrong)."""
    from core import addons
    from plugins import _writing, gmail_control as gm
    made, bad = [], []
    for r in rows:
        n = note(r, _writing._user_name())
        try:
            ok, msg, draft = gm.save_draft(n["to"], n["subject"], n["body"])
        except Exception as e:
            ok, msg, draft = False, str(e)[:100], None
        if ok:
            made.append({**n, "id": draft})
        else:
            bad.append(f"Note about {r['title']}: {msg}")
    if not made:
        return 0, bad
    boxes = []
    for i, n in enumerate(made, 1):
        boxes += [{"key": f"{i}_to", "label": f"{i}. To", "value": n["to"]},
                  {"key": f"{i}_subject", "label": f"{i}. Subject", "value": n["subject"]},
                  {"key": f"{i}_body", "label": f"{i}. Message (clear it to leave this one in Drafts)", "value": n["body"],
                   "multiline": True}]
    sent: set[int] = set()

    def send(v: dict):
        # Only the person's press gets here, and what goes out is what is in the boxes.
        wrong = []
        for i, n in enumerate(made, 1):
            body = str(v.get(f"{i}_body", n["body"])).strip()
            if i in sent or not body:
                continue
            to, subject = str(v.get(f"{i}_to", n["to"])), str(v.get(f"{i}_subject", n["subject"]))
            try:
                if "@" not in to:
                    raise RuntimeError("that is not an email address")
                ok, msg, draft = gm.save_draft(to, subject, body, draft_id=n["id"])
                res = gm.send_draft(draft or n["id"]) if ok else msg
                if not ok or not res.startswith("status=done"):
                    raise RuntimeError(res.split(" -- ")[0])
                sent.add(i)
            except Exception as e:
                wrong.append(f"{i}: {str(e)[:80]}")
        if wrong:
            return False, "Not sent: " + "; ".join(wrong)
        return True, f"Sent {len(sent)} ✓" if sent else "Nothing to send"

    addons.edit("NOTES TO OTHER PEOPLE — NOT SENT", boxes,
                [{"label": "SEND" if len(made) == 1 else f"SEND ALL {len(made)}", "run": send, "primary": True, "busy": "Sending…"}],
                note="Saved in Gmail Drafts. They don't say why. Edit them, then press SEND, or leave them there.",
                player=player)
    return len(made), bad


def apply(svc, rows: list[dict], alarms: list[dict], player=None) -> tuple[list[str], list[str], int]:
    """(what was done, what wasn't, how many drafts)."""
    ok, bad, back, drafts = [], [], [], 0
    for r in rows:
        if r["kind"] != "move":
            continue
        try:
            _move(svc, r)
            back.append(lambda r=r: _back(svc, r))
            ok.append(f"{r['title']}: now {r['new'].strftime('%a %d %b %H:%M')}")
        except Exception as e:
            bad.append(f"{r['title']}: {str(e)[:120]}")
    if alarms:
        from actions import reminder
        for a in alarms:
            try:
                back.append(reminder.move(a, a["new"]))
                ok.append(f"Reminder {ma.clean(a['text'], 60)}: now {a['new'].strftime('%a %d %b %H:%M')}")
            except Exception as e:
                bad.append(f"Reminder {ma.clean(a['text'], 60)}: {str(e)[:120]}")
    if back:
        def undo() -> str:
            left = 0
            for fn in reversed(back):
                try:
                    fn()
                except Exception as e:
                    left += 1
                    print(f"[Change plans] undo: {e}")
            return (f"{left} of {len(back)} could not be put back." if left else "") + \
                (" The drafts are still in Gmail Drafts." if drafts else "")
        from core.undo import push_undo
        push_undo(f"moving {len(back)} thing{'s' if len(back) != 1 else ''}", undo)
    drafts, wrong = draft_notes([r for r in rows if r["kind"] == "note"], player)
    return ok, bad + wrong, drafts
