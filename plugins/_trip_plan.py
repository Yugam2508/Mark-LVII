"""
plugins/_trip_plan.py — the bookings of a trip as one plan, each time in the time zone of its place.

A helper, not a skill: plugins/trips.py keeps the trips, plugins/_trip_mail.py finds the bookings. Nothing
here reads mail, asks a model or touches the network, so it works the same on a plane.

A booking ("leg") in a trip's "legs":

    {"id", "kind": flight|train|bus|ferry|stay|car|plan, "title", "from", "to": cities, "place": where to be,
     "start", "end": "2027-03-03T09:25" (or a bare date) AS THE PLACE'S OWN CLOCK SHOWS IT, "tz", "end_tz",
     "ref", "note", "at": when the email that said so was sent, "by": its sender's domain, "event": its calendar event,
     "live": what the airline said since, on the day (plugins/_trip_day.py)}

Tickets and hotels print local times, so those are what is kept; the time zone beside them gives the moment.
"""
from __future__ import annotations

import copy
import datetime as dt
import re
import uuid

from plugins import _mail_actions as ma

RIDES = ("flight", "train", "bus", "ferry")
KINDS = RIDES + ("stay", "car", "plan")
OPEN_DAYS = 45                      # a trip whose way back isn't known yet takes in bookings this long
FAR = dt.datetime(9000, 1, 1, tzinfo=dt.timezone.utc)


# ── times ─────────────────────────────────────────────────────────────────────

def zone(name: str):
    """The time zone, or this computer's own when it isn't known."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return None


def local(leg: dict, key: str) -> dt.datetime | None:
    """The clock at the place, at the leg's "start" or "end". A bare date gives midnight."""
    try:
        return dt.datetime.fromisoformat(leg.get(key) or "")
    except (TypeError, ValueError):
        return None


def timed(leg: dict, key: str) -> bool:
    return "T" in str(leg.get(key) or "")


def moment(leg: dict, key: str = "start") -> dt.datetime | None:
    """The same as an exact moment. A bare date means its start, and for the "end" its last minute."""
    t = local(leg, key)
    if t is None:
        return None
    if key == "end" and not timed(leg, key):
        t = t.replace(hour=23, minute=59)
    z = zone(leg.get("end_tz") or leg.get("tz") if key == "end" else leg.get("tz"))
    return t.replace(tzinfo=z) if z else t.astimezone()


def over(leg: dict) -> dt.datetime:
    """The moment a leg is behind you."""
    return moment(leg, "end") or (moment(leg) or FAR) + dt.timedelta(
        hours=0 if timed(leg, "start") else 23)


def live(leg: dict) -> dict:
    """The leg as it stands now: with the new times, gate or cancellation of the day. The booked one is left alone."""
    n = leg.get("live") or {}
    if not n or n.get("for") != leg.get("start"):       # nothing said, or about a booking that was changed since
        return leg
    out = {**leg, **{k: n[k] for k in ("gate", "terminal", "cancelled") if n.get(k)}}
    if n.get("start"):
        out["start"] = n["start"]
        if timed(leg, "end"):
            out["end"] = (local(leg, "end") + (local(out, "start") - local(leg, "start"))).strftime("%Y-%m-%dT%H:%M")
    if n.get("end"):
        out["end"] = n["end"]
    return out


def _order(leg: dict) -> dt.datetime:
    return moment(leg) or FAR


def _date(v) -> dt.date | None:
    return ma._date(v)


# ── what belongs together ─────────────────────────────────────────────────────

def _city(s) -> str:
    return ma._flat(s)


def _same_city(a, b) -> bool:
    a, b = _city(a), _city(b)
    return bool(a and b) and (a == b or a in b or b in a)


def flight_number(text: str) -> str:
    """'Flight SQ 638 to Tokyo' -> 'SQ638'."""
    m = re.search(r"\b([A-Z]{2}|[A-Z]\d|\d[A-Z]) ?0*(\d{1,4})\b", str(text or ""))
    return m.group(1) + m.group(2) if m else ""


def same(a: dict, b: dict) -> bool:
    """Is it one booking, told twice or changed since?"""
    if a["kind"] != b["kind"]:
        return False
    day = str(a["start"])[:10] == str(b["start"])[:10]
    ref = bool(a.get("ref")) and a.get("ref") == b.get("ref")
    if a["kind"] in RIDES:
        way = _same_city(a["from"], b["from"]) and _same_city(a["to"], b["to"])
        x, y = flight_number(a["title"]), flight_number(b["title"])
        return (bool(x) and x == y and (day or ref)) or (way and ref) or (way and day and not (x and y))
    alike = ma.similar(a["title"], b["title"]) >= 0.8
    return (ref and (alike or day)) or (alike and day)


def _rides(legs: list[dict]) -> list[dict]:
    return sorted((x for x in legs if x["kind"] in RIDES), key=_order)


def closed(legs: list[dict]) -> bool:
    """The way back is there: the last ride ends where the first began."""
    r = _rides(legs)
    return len(r) > 1 and _same_city(r[0]["from"], r[-1]["to"])


def span(legs: list[dict]) -> tuple[dt.date, dt.date] | None:
    days = [t.date() for x in legs for t in (local(x, "start"), local(x, "end")) if t]
    return (min(days), max(days)) if days else None


def joins(legs: list[dict], start: dt.date | None, end: dt.date | None, leg: dict) -> bool:
    """Does this booking belong to a trip with these bookings and dates?"""
    day = local(leg, "start").date()
    if start is None or day < start - dt.timedelta(days=1):
        return False
    end = end or start
    if closed(legs) or not _rides(legs):
        if closed(legs) and leg["kind"] in RIDES and day >= end and _same_city(leg["from"], _rides(legs)[0]["from"]):
            return False                                # home again, and off somewhere else
        return day <= end + dt.timedelta(days=0 if closed(legs) else 1)
    if day <= end + dt.timedelta(days=1):
        return True
    there = [x.get("to") for x in legs]
    return day <= start + dt.timedelta(days=OPEN_DAYS) and (
        any(_same_city(leg.get("from") or leg.get("to"), c) for c in there))


def destination(legs: list[dict]) -> str:
    """Where a trip goes: the city with the longest stay."""
    legs = sorted(legs, key=_order)
    best: dict[str, float] = {}
    rides = _rides(legs)
    back = rides[0]["from"] if rides else ""
    for x in legs:
        if x["kind"] == "stay" and x.get("to"):
            best[x["to"]] = best.get(x["to"], 0) + (over(x) - _order(x)).total_seconds()
    for a, b in zip(rides, rides[1:] + [None]):
        if a["to"] and not _same_city(a["to"], back) and not any(_same_city(a["to"], c) for c in best):
            best[a["to"]] = (_order(b) - over(a)).total_seconds() if b else 86400.0
    if best:
        return max(best, key=lambda c: best[c])
    return next((x.get("to") or x.get("place") or x["title"] for x in legs), "Trip")


def _trip_dates(t: dict) -> tuple[dt.date | None, dt.date | None]:
    return _date(t.get("start")), _date(t.get("end"))


def _fit_dates(t: dict) -> None:
    """A trip made from bookings has their dates; one the user typed only ever grows."""
    s = span(t.get("legs") or [])
    if not s:
        return
    a, b = _trip_dates(t)
    if t.get("from_mail") or a is None:
        t["start"], t["end"] = s[0].isoformat(), s[1].isoformat()
    else:
        t["start"], t["end"] = min(a, s[0]).isoformat(), max(b or a, s[1]).isoformat()


_KEPT = ("kind", "title", "from", "to", "place", "start", "end", "tz", "end_tz", "ref", "note", "at", "by")
_TOLD = ("title", "start", "end", "place", "tz", "end_tz")


def _differs(old: dict, new: dict) -> bool:
    return any(new.get(k) and new.get(k) != old.get(k) for k in _TOLD)


def settle(data: dict, bookings: list[dict]) -> list[dict]:
    """Puts bookings into the trips of `data`, and says what that did, one entry for each:
    {"what": added|changed|cancelled, "trip", "leg", "was", "new_trip"}. Bookings that belong to no trip
    are {"what": "alone"}. The newest email about a booking wins."""
    out, fresh = [], []
    for b in sorted(bookings, key=lambda b: str(b.get("at") or "")):
        leg = {k: b.get(k) or "" for k in _KEPT}
        gone = b.get("status") == "cancelled"
        hit = next(((t, x) for t in data["trips"] for x in t.get("legs") or [] if same(x, leg)), None)
        early = next((x for x in fresh if same(x, leg)), None)
        if early is not None:
            if gone:
                fresh.remove(early)
            else:
                early.update({k: v for k, v in leg.items() if v})
        elif hit:
            t, x = hit
            if str(leg["at"]) < str(x.get("at") or ""):
                continue
            was = copy.deepcopy(x)
            if gone:
                t["legs"].remove(x)
                _fit_dates(t)
                out.append({"what": "cancelled", "trip": t, "leg": x, "was": was, "new_trip": False})
            elif _differs(x, leg):
                x.update({k: v for k, v in leg.items() if v})
                _fit_dates(t)
                out = [o for o in out if o["leg"] is not x] + [{"what": "changed", "trip": t, "leg": x, "was": was, "new_trip": False}]
        elif not gone:
            fresh.append(leg)

    groups: list[list[dict]] = []
    for leg in sorted(fresh, key=_order):
        leg["id"] = uuid.uuid4().hex[:8]
        t = next((t for t in sorted(data["trips"], key=lambda t: t.get("start") or "9999")
                  if joins(t.get("legs") or [], *_trip_dates(t), leg)
                  or (not t.get("start") and _same_city(t["destination"], leg.get("to")))), None)
        if t is not None:
            t.setdefault("legs", []).append(leg)
            _fit_dates(t)
            out.append({"what": "added", "trip": t, "leg": leg, "was": None, "new_trip": False})
            continue
        g = next((g for g in groups if joins(g, *(span(g) or (None, None)), leg)), None)
        if g is None:
            groups.append([leg])
        else:
            g.append(leg)
    for g in groups:
        if all(x["kind"] in ("plan", "car") for x in g):          # a dinner in town is not a trip
            out += [{"what": "alone", "trip": None, "leg": x, "was": None, "new_trip": False} for x in g]
            continue
        t = {"destination": destination(g), "packing": [], "note": "", "legs": g, "from_mail": True}
        _fit_dates(t)
        data["trips"].append(t)
        out += [{"what": "added", "trip": t, "leg": x, "was": None, "new_trip": True} for x in g]
    return out


# ── saying it ─────────────────────────────────────────────────────────────────

def _home_zone():
    from core import world_time as wt
    h = wt.home()
    return h.tz() if h else dt.datetime.now().astimezone().tzinfo


def _at_home(when: dt.datetime | None) -> str:
    """' (07:25 at home)', when the clock there shows something else."""
    if when is None:
        return ""
    h = when.astimezone(_home_zone())
    if h.replace(tzinfo=None) == when.replace(tzinfo=None):
        return ""
    day = (h.date() - when.date()).days
    return f" ({h:%H:%M}{' the day before' if day < 0 else ' the next day' if day > 0 else ''} at home)"


def _clock(leg: dict, key: str) -> str:
    return local(leg, key).strftime("%H:%M") if timed(leg, key) else ""


def way(leg: dict) -> str:
    """'Flight SQ638, Singapore to Tokyo'."""
    title = leg["title"]
    ends = [c for c in (leg.get("from"), leg.get("to")) if c]
    if leg["kind"] in RIDES and len(ends) == 2 and not all(_city(c) in _city(title) for c in ends):
        title += f", {ends[0]} to {ends[1]}"
    return title


def _more(leg: dict) -> str:
    return "".join(f" · {x}" for x in (f"now terminal {leg['terminal']}" if leg.get("terminal") else "", f"gate {leg['gate']}" if leg.get("gate") else "",
                                       f"ref {leg['ref']}" if leg.get("ref") else "", leg.get("note")) if x)


def entries(t: dict) -> list[dict]:
    """The trip hour by hour: {"day", "time", "text", "kind", "at", "until", "place", "arrive"}, in order.
    `at` and `until` are exact moments; day and time are what the clock there shows."""
    out = []

    def add(leg, key, text, kind, until=None):
        when = moment(leg, key)
        if when is None:
            return
        out.append({"day": local(leg, key).date(), "time": _clock(leg, key), "text": text, "kind": kind, "at": when,
                    "until": until or when, "place": leg.get("place") or "", "leg": leg})

    for booked in t.get("legs") or []:
        x = live(booked)
        ride, stay = x["kind"] in RIDES, x["kind"] == "stay"
        there = f", {x['place']}" if x.get("place") else ""
        start_home = _at_home(moment(x)) if timed(x, "start") else ""
        end_home = _at_home(moment(x, "end")) if timed(x, "end") else ""
        if ride:
            moved = f" (was {_clock(booked, 'start')})" if x["start"] != booked["start"] else ""
            add(x, "start", ("CANCELLED: " if x.get("cancelled") else "") + way(x) + moved + (f", from {x['place']}" if x.get("place") else "")
                + start_home + _more(x), x["kind"], over(x))
            if timed(x, "end") and not x.get("cancelled"):
                add(x, "end", f"Arrive{' in ' + x['to'] if x.get('to') else ''}{end_home}", "arrive")
        elif stay:
            add(x, "start", f"Check in: {x['title']}{there}" + _more(x), "stay", over(x))
            if x.get("end"):
                add(x, "end", f"Check out: {x['title']}", "out")
        else:
            add(x, "start", x["title"] + there + start_home + _more(x), x["kind"], over(x))
            if x["kind"] == "car" and x.get("end"):
                add(x, "end", f"Return the car: {x['title']}", "out")
    return sorted(out, key=lambda e: (e["at"], e["kind"] != "arrive"))


def text(t: dict) -> str:
    """The whole plan, day by day."""
    lines, day = [], None
    for e in entries(t):
        if e["day"] != day:
            day = e["day"]
            lines.append(day.strftime("%a %d %b"))
        lines.append(f"  {e['time'] or '     '}  {e['text']}")
    return "\n".join(lines + ["", "Times are what the clock there shows."]) if lines else ""


def find(trips: list[dict], ask: str, now: dt.datetime) -> tuple[dict, dict] | None:
    """(trip, entry) for "next", "flight" (any ride) or "stay" (where you are now, else the next one)."""
    rows = [(t, e) for t in trips for e in entries(t) if e["until"] >= now]
    if ask == "stay":
        rows = [r for r in rows if r[1]["kind"] == "stay"]
    elif ask == "flight":
        rows = [r for r in rows if r[1]["kind"] in RIDES and r[1]["at"] >= now]
        rows = [r for r in rows if r[1]["kind"] == "flight"] or rows
    else:
        rows = [r for r in rows if r[1]["at"] >= now]
    # A night that is over tomorrow and one that starts today: where you sleep tonight counts.
    return (max if ask == "stay" and any(r[1]["at"] <= now for r in rows) else min)(
        [r for r in rows if ask != "stay" or r[1]["at"] <= now] or rows, key=lambda r: r[1]["at"]) if rows else None


def say(e: dict, now: dt.datetime) -> str:
    """'Tomorrow at 09:25: Flight SQ638, ...'; the day as the place counts it."""
    there = now.astimezone(e["at"].tzinfo).date()
    n = (e["day"] - there).days
    day = {0: "Today", 1: "Tomorrow"}.get(n) or e["day"].strftime("%A %d %B" if n > 6 else "%A").replace(" 0", " ")
    return f"{day}{' at ' + e['time'] if e['time'] else ''}: {e['text']}"


# ── where you are, for "when should I leave" ──────────────────────────────────

def departures(trips: list[dict], start: dt.datetime, end: dt.datetime) -> list[dict]:
    """The rides that leave in [start, end) and say from where, shaped like calendar events. As they stand now."""
    return [{"id": f"trip-{x['id']}", "title": way(x), "start": moment(x), "location": x["place"], "flight": x["kind"] == "flight"}
            for t in trips for x in map(live, _rides(t.get("legs") or []))
            if timed(x, "start") and x.get("place") and not x.get("cancelled") and start <= moment(x) < end]


def outdated(trips: list[dict], ev: dict) -> bool:
    """Is this calendar event a flight or train that has been moved or cancelled since?"""
    for x in (x for t in trips for x in _rides(t.get("legs") or [])):
        now = live(x)
        if now.get("cancelled") or now["start"] != x["start"]:
            number = flight_number(x["title"])
            if (ev.get("id") and ev["id"] == x.get("event")) or (abs(ev["start"] - moment(x)) <= dt.timedelta(minutes=15) and (
                    _city(way(x)) == _city(ev["title"]) or (number and number == flight_number(ev["title"])))):
                return True
    return False


def staying(trips: list[dict], when: dt.datetime) -> tuple[str, object] | None:
    """Where you set out from at that moment: (address, time zone) while a trip has you elsewhere, with an
    empty address when no booking says where you sleep. None when you are at home."""
    for t in trips:
        legs = [x for x in map(live, t.get("legs") or []) if not x.get("cancelled")]
        rides = [x for x in _rides(legs) if over(x) <= when]
        last = rides[-1] if rides else None
        if last is None and _rides(legs):
            continue                                    # not left yet
        if last is not None and _same_city(last["to"], _rides(legs)[0]["from"]):
            continue                                    # back already
        landed = over(last) if last else None
        nights = [x for x in legs if x["kind"] == "stay" and moment(x) and moment(x).date() <= when.astimezone(moment(x).tzinfo).date()
                  and over(x) >= when - dt.timedelta(hours=18) and (landed is None or over(x) > landed)]
        if nights:
            x = max(nights, key=_order)
            return x.get("place") or ", ".join(p for p in (x["title"], x.get("to")) if p), moment(x).tzinfo
        s = span(legs)
        if last is not None and (not closed(legs) and when.date() <= s[1] + dt.timedelta(days=OPEN_DAYS) or when.date() <= s[1]):
            return "", moment(last, "end").tzinfo if last.get("end") else moment(last).tzinfo
    return None
