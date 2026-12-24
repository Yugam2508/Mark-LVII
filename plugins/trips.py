"""
plugins/trips.py — trips you're planning: bookings, countdowns, packing lists, passport check.

    "Put my trip together from my emails"           action=bookings
    "Show me the plan for Tokyo"                    action=plan destination=Tokyo
    "When's my flight?" / "where am I staying?"     action=plan ask=flight | stay
    "My hotel is the Granbell, 3 to 10 March"       action=add_booking kind=stay booking=Granbell ...
    "Take the museum off the plan"                  action=drop_booking booking=museum
    "When do I leave for the airport?"              action=leave
    "Is my flight on time?" / "which gate?"         action=status (_trip_day.py, which also speaks up by itself on the day)
    "I'm going to Tokyo from 3 to 10 March"         action=add destination=Tokyo start=2027-03-03 end=2027-03-10
    "How long until Tokyo?" / "what trips are coming up?"   action=list
    "Make me a packing list for Tokyo"              action=pack destination=Tokyo
    "I've packed the charger and passport"          action=packed destination=Tokyo items="charger, passport"
    "Add sunscreen to the Tokyo list"               action=add_item destination=Tokyo items=sunscreen
    "What's left to pack?"                          action=left
    "My passport expires on 2028-05-01"             action=passport date=2028-05-01
    "Cancel the Tokyo trip"                         action=remove destination=Tokyo

Kept in "JARVIS Life/Trips.json" beside the life profile, so both PCs see it.
The morning briefing counts down the last two weeks, says what's left to pack,
and warns when the passport has less than six months left on a trip's return
date (many countries refuse entry then).

Flights, stays and tickets come from booking emails (_trip_mail.py) after one yes, and are kept with the trip as
the local times printed on them (_trip_plan.py). The plan needs no internet: it is read from the file here,
and the phone app keeps its own copy for when no PC is reachable (for_phone). travel_advisor asks this file
where you set out from, so "time to leave" starts at the hotel while you are away.
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from core import outcome
from plugins import _life_store as store, _trip_plan as tp

FILE = "Trips.json"
EMPTY = {"trips": [], "passport_expiry": ""}

_BASE = ["Passport", "Phone charger", "Power bank", "Travel adapter", "Wallet and cards", "Some local cash",
         "Toothbrush and toothpaste", "Deodorant", "Medicines", "Sunglasses", "Earphones",
         "Boarding pass / booking confirmations", "Travel insurance details"]
_PER_DAY = ["T-shirts", "Underwear", "Socks"]


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v or "")[:10])
    except ValueError:
        return None


def _find(data: dict, query: str) -> dict | None:
    trips = data["trips"]
    if not trips:
        return None
    q = (query or "").strip().lower()
    if not q:
        upcoming = [t for t in trips if (_date(t.get("end")) or dt.date.max) >= dt.date.today()]
        return min(upcoming or trips, key=lambda t: t.get("start") or "9999")
    for t in trips:
        if q in t["destination"].lower():
            return t
    names = [t["destination"].lower() for t in trips]
    close = difflib.get_close_matches(q, names, n=1, cutoff=0.6)
    return trips[names.index(close[0])] if close else None


def _nights(t: dict) -> int:
    s, e = _date(t.get("start")), _date(t.get("end"))
    return max(1, (e - s).days) if s and e else 4


def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _forecast(t: dict) -> str:
    """The weather there, once the forecast reaches the trip (four days); "" before that or when it can't be read."""
    s, e = _date(t.get("start")), _date(t.get("end"))
    today = dt.date.today()
    if not s or (s - today).days > 3 or (e or s) < today:
        return ""
    try:
        from core import weather
        return weather.report(t["destination"], "week")[1].replace("\n", "; ")
    except Exception as ex:
        print(f"[Trips] no forecast: {ex}")
        return ""


def default_list(t: dict) -> list[str]:
    n = min(_nights(t), 10)
    items = list(_BASE) + [f"{x} ×{n + 1}" for x in _PER_DAY] + ["Trousers / shorts ×" + str(max(2, n // 2))]
    return items


def _model_list(t: dict, forecast: str = "") -> list[str] | None:
    try:
        from core import gemini
        prompt = (f"Packing list for a {_nights(t)}-night trip to {t['destination']} starting {t.get('start') or 'soon'}"
                  + (f" ({t['note']})" if t.get("note") else "") +
                  (f". The forecast: {forecast}" if forecast else ". Think about the weather there at that time of year") +
                  ". Think of anything specific to the place "
                  "(plug type, visa printouts, swimwear, warm layers). Reply as JSON: {\"items\": [short strings]}, "
                  "25 items at most, no categories.")
        data = gemini.as_json(prompt, tier=gemini.FAST)
        items = [str(i).strip()[:60] for i in (data or {}).get("items", []) if str(i).strip()]
        return items[:30] or None
    except Exception:
        return None


def _countdown(t: dict, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    s, e = _date(t.get("start")), _date(t.get("end"))
    if s is None:
        return f"{t['destination']} (no date yet)"
    days = (s - today).days
    if days > 1:
        when = f"in {days} days ({s.strftime('%a %d %b')})"
    elif days == 1:
        when = "tomorrow"
    elif days == 0:
        when = "today"
    elif e and today <= e:
        when = f"happening now, until {e.strftime('%a %d %b')}"
    else:
        when = "done"
    packing = t.get("packing") or []
    left = sum(1 for i in packing if not i.get("packed"))
    pack = f" · {left} of {len(packing)} to pack" if packing else ""
    return f"{t['destination']} {when}{pack}"


def passport_warning(data: dict, today: dt.date | None = None) -> str:
    exp = _date(data.get("passport_expiry"))
    if not exp:
        return ""
    today = today or dt.date.today()
    if exp < today:
        return "Your passport has expired"
    for t in data["trips"]:
        back = _date(t.get("end")) or _date(t.get("start"))
        if back and back >= today and (exp - back).days < 183:
            return f"Passport expires {exp.isoformat()}: less than 6 months after the {t['destination']} trip — check entry rules"
    if (exp - today).days < 270:
        return f"Passport expires {exp.isoformat()} — renewals take weeks"
    return ""


def briefing_lines(today: dt.date | None = None) -> list[str]:
    today = today or dt.date.today()
    data = store.load(FILE, EMPTY)
    out = _next_day(data["trips"])
    for t in sorted(data["trips"], key=lambda t: t.get("start") or "9999"):
        s = _date(t.get("start"))
        if s and 0 <= (s - today).days <= 14:
            out.append(_countdown(t, today))
    w = passport_warning(data, today)
    if w:
        out.append(w)
    return out[:4]


def _next_day(trips: list[dict]) -> list[str]:
    """What the plan holds in the next 24 hours, and a flight early enough to check in online."""
    now, out = _now(), []
    for t in trips:
        for e in tp.entries(t):
            left = e["at"] - now
            if dt.timedelta(0) <= left <= dt.timedelta(hours=24) and e["kind"] != "arrive":
                out.append(tp.say(e, now) + ("; online check-in is usually open by now" if e["kind"] == "flight" else ""))
    return out[:2]


def for_phone(now: dt.datetime | None = None) -> list[dict] | None:
    """The coming trips for the phone's own copy, or None when this PC has no trips file to speak for."""
    if not store.path(FILE).exists():
        return None
    now, out = now or _now(), []
    for t in sorted(store.load(FILE, EMPTY)["trips"], key=lambda t: t.get("start") or "9999"):
        end = _date(t.get("end")) or _date(t.get("start"))
        if end and end < now.date() - dt.timedelta(days=1):
            continue
        out.append({"name": t["destination"][:60], "start": t.get("start") or "", "end": t.get("end") or "",
                    "pack": [i["item"] for i in t.get("packing") or [] if not i.get("packed")][:40],
                    "plan": [{"day": e["day"].isoformat(), "time": e["time"], "kind": e["kind"], "text": e["text"][:300],
                              "at": int(e["at"].timestamp()), "until": int(e["until"].timestamp())} for e in tp.entries(t)[:60]]})
    return out[:6]


def _render(t: dict) -> str:
    lines = [_countdown(t)]
    if t.get("note"):
        lines.append(t["note"])
    if t.get("legs"):
        lines += ["", tp.text(t)]
    packing = t.get("packing") or []
    if packing:
        lines.append("")
        lines += [("☑ " if i.get("packed") else "☐ ") + i["item"] for i in packing]
    return "\n".join(lines)


def _split(items) -> list[str]:
    if isinstance(items, list):
        raw = items
    else:
        raw = re.split(r",|;|\band\b|\n", str(items or ""))
    return [r.strip(" .") for r in raw if r and r.strip(" .")]


def _match_item(packing: list[dict], name: str) -> dict | None:
    n = name.lower()
    for i in packing:
        if n in i["item"].lower() or i["item"].lower() in n:
            return i
    names = [i["item"].lower() for i in packing]
    close = difflib.get_close_matches(n, names, n=1, cutoff=0.6)
    return packing[names.index(close[0])] if close else None


def _told(status: str, t: dict | None, text: str) -> str:
    """A result with words from bookings in it: those were written by airlines and hotels."""
    return status + "\n" + outcome.untrusted("bookings" if t is None or t.get("legs") else "trips", text[:2500])


def _bookings(words: str, player) -> str:
    """Starts reading the booking emails; the card follows when that is done."""
    import threading
    from plugins import _google_auth as gauth, _trip_mail
    problem = gauth.problem("gmail")
    if problem:
        return outcome.failed("trip_bookings", problem)

    def work():
        from core import addons
        try:
            found, notes = _trip_mail.look(gauth.service("gmail", "v1"), words)
            say = _trip_mail.offer(found, notes, player)
        except Exception as e:
            say = ("Tell the user in one short sentence that looking for bookings in the email did not work, and why: "
                   + outcome.untrusted("email", str(gauth.explain(e, "gmail"))))
        addons.say("[SYSTEM] " + say)

    threading.Thread(target=work, daemon=True, name="trip_bookings").start()
    return outcome.started("trip_bookings", note="say in a few words that you're going through the booking emails and their tickets")


def _status() -> str:
    """"Is my flight on time?": the answer follows once the email has been looked at."""
    import threading
    from plugins import _trip_day

    def work():
        from core import addons
        try:
            say = _trip_day.status()
        except Exception as e:
            say = f"Tell the user in one short sentence that looking for news about the flight did not work ({type(e).__name__})."
        addons.say("[SYSTEM] " + say)

    threading.Thread(target=work, daemon=True, name="trip_status").start()
    return outcome.started("trip_status", note="say in a few words that you're checking for news from the airline")


def _plan(p: dict, player) -> str:
    data, now, ask = store.load(FILE, EMPTY), _now(), str(p.get("ask") or "").lower().strip()
    dest = str(p.get("destination") or "").strip()
    t = _find(data, dest)
    if t is None:
        return outcome.failed("trip plan", "no trip like that is saved" if data["trips"] else "no trip is saved yet")
    if ask in ("next", "flight", "stay"):
        hit = tp.find([t] if dest else data["trips"], ask, now)
        if hit is None:
            what = {"flight": "flight or train", "stay": "place to stay"}.get(ask, "booking")
            return outcome.failed("trip plan", f"no {what} that is still ahead is saved; 'put my trip together' reads the booking emails")
        t, e = hit
        store.show(player, f"TRIP · {t['destination'].upper()}", _render(t))
        if ask == "stay" and e["at"] <= now:
            text = f"Until {tp.local(e['leg'], 'end'):%A %H:%M}: " if tp.timed(e["leg"], "end") else "Now: "
            return _told(outcome.done("trip plan", times="local there"), t, text + e["text"].removeprefix("Check in: "))
        return _told(outcome.done("trip plan", times="local there"), t, tp.say(e, now))
    store.show(player, f"TRIP · {t['destination'].upper()}", _render(t))
    if not t.get("legs"):
        return outcome.done("trip plan", trip=_countdown(t), bookings="none saved", next_step="offer to read the booking emails (action=bookings)")
    return _told(outcome.done("trip plan", times="local there", shown_on_screen=True, next_step="say the main points, not every line"),
                 t, f"{_countdown(t)}\n{tp.text(t)}")


def _add_booking(data: dict, p: dict, player) -> str:
    """One the user tells. No card: they said it themselves."""
    from plugins import _trip_mail
    kind, title = str(p.get("kind") or "plan").lower(), str(p.get("booking") or "").strip()[:70]
    kind = kind if kind in tp.KINDS else "plan"
    if not title:
        return outcome.ask("add booking", "What is it: which flight, hotel or ticket?")
    number = tp.flight_number(title.upper())
    if kind == "flight" and number:
        title = f"Flight {number}"
    times = {}
    for k in ("start", "end"):
        m = re.fullmatch(r"(\d{4}-\d\d-\d\d)(?:[ T]+(\d{1,2}):(\d{2}))?", str(p.get(k) or "").strip())
        good = m and _date(m.group(1)) and (not m.group(2) or (int(m.group(2)) < 24 and int(m.group(3)) < 60))
        times[k] = "" if not good else m.group(1) + (f"T{int(m.group(2)):02d}:{m.group(3)}" if m.group(2) else "")
    if not times["start"]:
        return outcome.ask("add booking", "On which day, and at what time there?")
    ride, doubts = kind in tp.RIDES, []
    t = _find(data, p.get("destination", ""))
    to = str(p.get("to") or "").strip()[:30] or (t["destination"] if t else "")
    frm = str(p.get("from") or "").strip()[:30]
    b = {"kind": kind, "status": "booked", "title": title, "from": frm, "to": to, "place": str(p.get("place") or "").strip()[:110],
         "ref": str(p.get("ref") or "").strip()[:24], "note": str(p.get("note") or "").strip()[:80], **times,
         "tz": _trip_mail._zone_of(frm if ride else to, "", doubts), "at": _now().isoformat(timespec="minutes")}
    b["end_tz"] = _trip_mail._zone_of(to, "", doubts) if ride else b["tz"]
    if b["end"] and tp.moment(b, "end") <= tp.moment(b):
        return outcome.ask("add booking", "That ends before it begins. When does it end, in the time there?")
    done = tp.settle(data, [b])
    if not done:
        return outcome.done("booking already saved", booking=tp.way(b))
    c = done[0]
    if c["what"] == "alone":
        return outcome.ask("add booking", "That day is in none of the saved trips. Which trip is it for, and from when to when is that?")
    store.save(FILE, data)
    store.show(player, f"TRIP · {c['trip']['destination'].upper()}", _render(c["trip"]))
    return outcome.done(f"booking {c['what']}", booking=tp.way(c["leg"]), trip=_countdown(c["trip"]),
                        check="; ".join(dict.fromkeys(doubts)) or None, on_calendar=False)


def _leave(p: dict) -> str:
    """When to set out for the next flight or train."""
    from plugins import travel_advisor as ta
    now = _now()
    data = store.load(FILE, EMPTY)
    dest = str(p.get("destination") or "").strip()
    t = _find(data, dest) if dest else None
    rides = tp.departures([t] if t else data["trips"], now, now + dt.timedelta(days=400))
    if not rides:
        return outcome.failed("trip leave", "no flight or train that is still ahead is saved with its time and the place it leaves from")
    ev = min(rides, key=lambda e: e["start"])
    said = f"{ev['title']} leaves {ev['start']:%A %d %B at %H:%M} from {ev['location']}"
    pl = ta._event_plan(ev, ta.home())
    if pl is None:
        return _told(outcome.unverified("trip leave", "I couldn't work out the way there: a home address, the hotel's address or the map "
                                        "service is missing", be_there_minutes_before=ta._early(ev)), None, said)
    return _told(outcome.done("trip leave", leave_at=pl["leave_at"].strftime("%a %d %b %H:%M"), times="local there", travel_min=pl["minutes"],
                              mode=pl["mode"], spare_min=pl["buffer"], rain=pl["rain"] or None,
                              estimate="rough guess, no live traffic"), None, f"{said}; you set out from {pl['origin']}")


PLUGIN = {
    "name": "trips",
    "description": (
        "The user's trips. bookings: puts a trip together from booking emails and attached tickets (flights, trains, hotels, "
        "tickets) after a yes on one card; use it for 'put my trip together', 'find my flight in my email'. plan: the whole plan, or "
        "ask=flight ('when's my flight?'), stay ('where am I staying?', 'hotel address'), next. add_booking / drop_booking: one the "
        "user tells you. leave: when to set out for the next flight or train. status: 'is my flight on time?', 'which gate?', from the airline's emails "
        "and notifications, not live tracking. Also: add a trip with dates, list (countdowns, 'what trips "
        "are coming up?'), a packing list, ticking off packed items, what's left to pack, passport expiry date. Works offline except "
        "bookings and status. It books, changes and cancels nothing. For flight prices use flight_finder; for travel goals without dates life_profile."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "bookings | plan | add_booking | drop_booking | leave | status | add | list | pack | packed | unpack | "
                                      "add_item | left | passport | remove"},
            "destination": {"type": "STRING", "description": "Where the trip goes (also used to pick a trip, or to search the emails)"},
            "ask": {"type": "STRING", "description": "For plan: flight, stay or next; empty = everything"},
            "start": {"type": "STRING", "description": "First day, YYYY-MM-DD; for add_booking 'YYYY-MM-DD HH:MM' in the time there"},
            "end": {"type": "STRING", "description": "Last day, or for add_booking the arrival or check-out, in the time there"},
            "note": {"type": "STRING", "description": "Purpose or details: 'hiking', 'cousin's wedding', 'seat 42K'"},
            "items": {"type": "STRING", "description": "Comma-separated items for packed / unpack / add_item"},
            "date": {"type": "STRING", "description": "For passport: expiry date YYYY-MM-DD"},
            "booking": {"type": "STRING", "description": "For add_booking / drop_booking: 'Flight SQ638', the hotel, the museum"},
            "kind": {"type": "STRING", "description": "For add_booking: flight, train, bus, ferry, stay, car or plan"},
            "from": {"type": "STRING", "description": "For add_booking: city it leaves from"},
            "to": {"type": "STRING", "description": "For add_booking: city it goes to, or the hotel's city"},
            "place": {"type": "STRING", "description": "For add_booking: airport and terminal, or the address"},
            "ref": {"type": "STRING", "description": "For add_booking: booking reference"},
        },
        "required": ["action"],
    },
    "brief": "Trips: bookings from email, the plan with local times, packing, when to leave.",
}


def run(parameters: dict, player=None, session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "list").lower().strip()
    try:
        if action == "bookings":
            return _bookings(str(p.get("destination") or "").strip(), player)
        if action == "plan":
            return _plan(p, player)
        if action == "leave":
            return _leave(p)
        if action == "status":
            return _status()
        # Asked for outside the lock: a slow answer must not hold up everything else kept beside the trips.
        forecast = items = None
        if action == "pack":
            t = _find(store.load(FILE, EMPTY), p.get("destination", ""))
            if t is not None:
                forecast = _forecast(t)
                items = None if t.get("packing") else _model_list(t, forecast)

        with store.lock():
            data = store.load(FILE, EMPTY)

            if action == "add_booking":
                return _add_booking(data, p, player)

            if action == "drop_booking":
                words = tp._city(p.get("booking"))
                hits = [(t, x) for t in data["trips"] for x in t.get("legs") or []
                        if words and tp.over(x) >= _now() and words in tp._city(f"{tp.way(x)} {x.get('place')} {x['kind']}")]
                if len(hits) != 1:
                    return outcome.ask("drop booking", "Which booking?" if hits or not words else "I have no booking like that. Which one?")
                t, x = hits[0]
                t["legs"].remove(x)
                store.save(FILE, data)
                store.show(player, f"TRIP · {t['destination'].upper()}", _render(t))
                return _told(outcome.done("dropped booking", from_trip=t["destination"], note="only from the plan: the booking itself is not "
                             "cancelled" + (", and its calendar event stays" if x.get("event") else "")), t, tp.way(x))

            if action == "add":
                dest = str(p.get("destination") or "").strip()
                if not dest:
                    return outcome.ask("add a trip", "Where to?")
                s, e = _date(p.get("start")), _date(p.get("end"))
                if s and e and e < s:
                    s, e = e, s
                t = _find(data, dest) if dest else None
                if t is None or t["destination"].lower() != dest.lower():
                    t = {"destination": dest, "packing": []}
                    data["trips"].append(t)
                t.update({k: v for k, v in (("start", s.isoformat() if s else t.get("start", "")),
                                            ("end", e.isoformat() if e else t.get("end", "")),
                                            ("note", p.get("note") or t.get("note", "")))})
                store.save(FILE, data)
                store.show(player, "TRIPS", _render(t))
                warn = passport_warning(data)
                return outcome.done("saved trip", trip=_countdown(t), **({"passport": warn} if warn else {}))

            if action == "passport":
                d = _date(p.get("date"))
                if not d:
                    return outcome.ask("save passport expiry", "What's the expiry date on the passport?")
                data["passport_expiry"] = d.isoformat()
                store.save(FILE, data)
                return outcome.done("saved passport expiry", expires=d.isoformat(),
                                    warning=passport_warning(data) or "none")

            if action == "list":
                today = dt.date.today()
                trips = sorted([t for t in data["trips"] if (_date(t.get("end")) or _date(t.get("start")) or dt.date.max) >= today],
                               key=lambda t: t.get("start") or "9999")
                if not trips:
                    return outcome.done("listed trips", trips="none planned")
                text = "\n".join(_countdown(t) for t in trips)
                w = passport_warning(data)
                store.show(player, "TRIPS", text + (f"\n\n⚠ {w}" if w else ""))
                return outcome.done("listed trips", **({"passport": w} if w else {})) + "\n" + outcome.untrusted("trips", text)

            t = _find(data, p.get("destination", ""))
            if t is None:
                return outcome.failed(f"trip {action}", "no trip like that is saved — add it with its dates first")

            if action == "remove":
                data["trips"].remove(t)
                store.save(FILE, data)
                return outcome.done("removed trip", destination=t["destination"])

            if action == "pack":
                if not t.get("packing"):
                    items = items or default_list(t)
                    t["packing"] = [{"item": i, "packed": False} for i in items]
                    store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("packing list ready", destination=t["destination"], items=len(t["packing"]),
                                    shown_on_screen=True, forecast=forecast or None)

            if action == "add_item":
                added = []
                for name in _split(p.get("items")):
                    if not _match_item(t.setdefault("packing", []), name):
                        t["packing"].append({"item": name[:60], "packed": False})
                        added.append(name)
                store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("added to packing list", added=", ".join(added) or "already there")

            if action in ("packed", "unpack"):
                done, missing = [], []
                for name in _split(p.get("items")):
                    i = _match_item(t.get("packing") or [], name)
                    if i:
                        i["packed"] = action == "packed"
                        done.append(i["item"])
                    else:
                        missing.append(name)
                store.save(FILE, data)
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                left = [i["item"] for i in t.get("packing") or [] if not i.get("packed")]
                return outcome.done("updated packing list", ticked=", ".join(done) or "nothing",
                                    not_on_list=", ".join(missing) or "none", left=len(left))

            if action == "left":
                left = [i["item"] for i in t.get("packing") or [] if not i.get("packed")]
                store.show(player, f"PACKING · {t['destination'].upper()}", _render(t))
                return outcome.done("what's left to pack", destination=t["destination"],
                                    left=", ".join(left) if left else "everything is packed")

        return outcome.failed("trips", f"unknown action {action}")
    except Exception as e:
        return outcome.failed(f"trips {action}", str(e))
