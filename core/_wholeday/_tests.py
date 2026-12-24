"""
Whole days of Jarvis: the real app on simulated computers, with a scripted Gemini, a phone and a
clock that runs about 2000 times faster than yours.

    python -m core._wholeday._tests                 all days, three at a time
    python -m core._wholeday._tests outage          only the days whose name contains this
    JARVIS_KEEP_DAYS=1 python -m ...                keep a failed day's folder (each PC's output)
    JARVIS_ROUGH_SEED=3 JARVIS_ROUGH_ROUNDS=24 ...  another, longer run of the day of accidents

What is real and what isn't: pc.py. How to write a day: world.py. No network, key, sound or screen.
"""
from __future__ import annotations

import asyncio
import os
import random
import re
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from core._wholeday.world import Phone, World

MONDAY = datetime(2027, 1, 4, 6, 50)


def teach(w: World) -> None:
    """How this Gemini answers Yugam: the tool calls the real one makes for the same words."""
    g = w.gemini

    @g.on(r"remind me at (\d\d:\d\d) to (.+)")
    async def _(s, m):
        day = w.now() if m[1] > f"{w.now():%H:%M}" else w.now() + timedelta(days=1)
        return "Okay. " + await s.call("reminder", {"date": f"{day:%Y-%m-%d}", "time": m[1], "message": m[2]})

    @g.on(r"every weekday at (\d\d:\d\d) say (.+)")
    async def _(s, m):
        return "Okay. " + await s.call("routines", {"action": "add", "kind": "say", "text": m[2],
                                                    "time": m[1], "days": [1, 2, 3, 4, 5]})

    @g.on(r"every friday at (\d\d:\d\d) say (.+)")
    async def _(s, m):
        return "Okay. " + await s.call("routines", {"action": "add", "kind": "say", "text": m[2],
                                                    "time": m[1], "days": [5]})

    @g.on(r"remember that my (.+) is (.+)")
    async def _(s, m):
        return "Okay. " + await s.call("save_memory", {"category": "notes", "key": m[1].replace(" ", "_"),
                                                       "value": m[2]})

    @g.on(r"where were we")
    async def _(s, m):
        """The model knows what its instructions tell it."""
        _, mark, rest = s.known.rpartition("[CONVERSATION ON ANOTHER DEVICE]")
        return "We were here: " + " ".join(rest[:4000].split()) if mark else "Nowhere in particular."


def background(pc) -> Counter:
    """Its threads by name, without the worker pool, which grows to 32 and stays there."""
    names = pc.run("out = [t.name for t in threading.enumerate()]")
    return Counter(re.sub(r"[-_ ]?\d+", "", n) for n in names if not n.startswith("jarvis_"))


def no_pile_up(w: World, pc, before: Counter) -> None:
    """No more background threads than before, once those that are just finishing something have."""
    more = Counter()

    def few() -> bool:
        more.clear()
        more.update(background(pc) - before)
        return sum(more.values()) <= 3
    try:
        w.eventually(few, "threads to end", 30)
    except AssertionError:
        raise AssertionError(f"threads pile up: {more}") from None


def healthy(w: World) -> None:
    """True after any day, whatever happened in it."""
    for pc in w.pcs.values():
        # Out of quota, the stand-in model is out of reach too: nothing outside is, in here.
        crashes = [t for t in pc.tracebacks() if not (w.gemini.refused and (
            "exceeded your current quota" in t or "currently unavailable" in t or "All connection attempts failed" in t))]
        assert not crashes, f"{len(crashes)} tracebacks on {pc.name}, the first:\n{crashes[0]}"
    assert not w.gemini.errors, w.gemini.errors
    assert w.gemini.cut_off == 0, "a conversation was cut off instead of moved to a new connection in time"


def knows(w: World, pc, text: str) -> None:
    """Wait until its conversation has been told this."""
    w.live_until(lambda: (s := w.gemini.live(pc.name)) and text in s.known, f"{pc.name} to hear of {text}")


def near(times: list, hour: int, minute: int, slack: int = 15) -> bool:
    """Exactly one of them, and at that time of day (a jump in time is up to five minutes, and a busy machine may take three)."""
    if len(times) != 1:
        return False
    at = times[0].replace(hour=hour, minute=minute, second=0, microsecond=0)
    return timedelta(0) <= times[0] - at <= timedelta(minutes=slack)


# ── the days ─────────────────────────────────────────────────────────────────

def day_always_on(w: World) -> None:
    """The hub stays on from Monday morning to Tuesday, with Yugam there now and then."""
    hub = w.pc("aftershock", hub=True, sync=False)
    hub.start()
    w.minutes(3)
    w.live_until(lambda: hub.said("Greet the user") and hub.said("headlines"), "the opening briefing")
    assert len(hub.said("Greet the user")) == len(hub.said("headlines")) == 1, hub.spoken
    assert "remind you" in hub.ask("remind me at 18:00 to call Mum")
    hub.ask("every weekday at 08:30 say time for the stand-up")
    w.until(9)
    threads = background(hub)
    assert near(hub.reminded("time for the stand-up"), 8, 30), hub.spoken
    assert "I heard" in hub.ask("how is the weather over there", spoken=True)
    w.until(18, 10)
    w.live_until(lambda: hub.reminded("call Mum"), "the reminder of 18:00")
    assert near(hub.reminded("call Mum"), 18, 0), hub.spoken[-5:]
    checkins = hub.said("PROACTIVE_CHECK")
    assert 1 <= len(checkins) <= 8, (
        f"{len(checkins)} check-ins to an empty room: {checkins}",
        [x[:200] for x in hub.output.read_text("utf-8", "replace").splitlines() if re.search("checkin|Proactive|Routines", x)])

    hub.ask("good night")
    w.until(22, 58)
    evening = w.now()
    w.until(6, 58, each=300)
    assert not [t for t, _ in hub.spoken if t > evening + timedelta(minutes=2)], hub.spoken[-5:]
    morning = w.now()
    w.until(8, 45)
    burst = [s for t, s in hub.spoken if morning < t < morning + timedelta(minutes=20)]
    assert len(burst) <= 2, f"{len(burst)} things held back in the night come out at 07:00: {burst}"
    assert not [s for s in burst if "11:" in s and "PM" in s], burst
    assert near(hub.reminded("time for the stand-up", morning), 8, 30)
    no_pile_up(w, hub, threads)
    assert len(w.gemini.sessions) > 100, "a Live connection lasts ten minutes"


def day_two_pcs(w: World) -> None:
    """Desktop and laptop share one memory; the laptop goes to campus, the desktop loses power."""
    hub = w.pc("aftershock", hub=True)
    laptop = w.pc("g14", morning_brief_enabled=False)
    hub.start()
    w.minutes(3)
    hub.ask("remember that my locker code is 4821")
    w.sync()
    laptop.start()
    w.sync()
    assert laptop.memory().get("locker_code") == "4821", (laptop.memory(), hub.synced(), laptop.synced())

    # The conversation walks along, to a laptop that was off and back to a desktop that stayed on.
    laptop.quit()
    hub.ask("let us plan the trip to Kyoto")
    w.sync()
    laptop.start()
    w.sync(1)
    knows(w, laptop, "Kyoto")                  # it looks every few seconds, and waits for a quiet moment
    assert "Kyoto" in laptop.ask("where were we"), laptop.spoken[-3:]
    laptop.ask("make it Osaka instead")
    w.sync()
    knows(w, hub, "Osaka")
    assert "Osaka" in hub.ask("where were we"), "the desktop did not hear of what was said on the laptop"

    # Both learn something while the laptop has no internet, one of them about the same thing.
    laptop.internet(False)
    hub.ask("remember that my gym is Anytime")
    laptop.run("from memory import memory_manager as mm\n"
               "mm.update_memory({'notes': {'bike_lock': {'value': '77'}}})\nmm.forget('locker_code')")
    w.minutes(20)
    assert "gym" not in laptop.memory()
    laptop.internet(True)
    w.sync()
    for pc in (hub, laptop):
        m = pc.memory()
        assert m.get("gym") == "Anytime" and m.get("bike_lock") == "77" and "locker_code" not in m, (pc.name, m)

    # A power cut across the time of a reminder, which belongs to the desktop alone.
    soon = w.now() + timedelta(minutes=30)
    hub.ask(f"remind me at {soon:%H:%M} to take the pills")
    w.minutes(10)
    hub.crash()
    w.minutes(35)
    hub.start()
    w.sync()
    w.minutes(2)
    assert len(hub.reminded("take the pills")) == 1, hub.spoken
    assert not laptop.reminded("take the pills")
    assert hub.memory().get("bike_lock") == "77"
    assert laptop.run("from core import hub_role\nout = hub_role.other().get('machine')") == "aftershock"


def day_outage(w: World) -> None:
    """The internet goes at lunch and comes back; reminders and questions fall into the gap."""
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    pc.ask("remind me at 13:30 to take the bread out")
    pc.ask("remind me at 12:00 to stretch")
    w.until(11, 59)
    w.minutes(55 / 60)
    pc.internet(False)                         # the reminder goes into a line that has just died
    w.minutes(5, each=5)                       # noticed within seconds, not at the next question
    assert pc.saw("No internet"), pc.shown[-5:]
    assert near(pc.reminded("stretch"), 12, 0), pc.shown[-8:]
    pc.type("explain black holes to me")
    w.until(13, 40)
    assert near(pc.reminded("take the bread out"), 13, 30), pc.shown[-8:]
    assert "13:4" in pc.ask("what time is it") or "1:4" in pc.shown[-1][2], pc.shown[-1]
    pc.internet(True)
    w.live_until(lambda: pc.said("black holes"), "the question to be brought up again")
    w.minutes(3)
    assert pc.saw("internet is back") and len(pc.said("black holes")) == 1, pc.shown[-8:]
    assert "I heard" in pc.ask("so, how are you")


def day_phone(w: World) -> None:
    """The phone stays linked through a day, a restart and an outage, and learns on its own."""
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    phone = Phone(pc)
    phone.pair()
    assert "I heard: are you there" in phone.ask("are you there")
    phone.does = lambda action, args: "ringing"
    out = pc.run("out = addons.assistant()._dashboard.call_phone_sync('find', {})")
    assert out["ok"] and out["text"] == "ringing", out
    w.until(20)
    assert phone.linked, "the link did not survive the day"
    pc.quit()
    pc.world.eventually(lambda: not phone.linked, "the phone to notice")
    # Without a PC it answers by itself (Solo.kt), and tells the PC when it is back.
    pc.start()
    phone.connect()
    got = phone.exchange(changes=[{"id": 1, "op": "set", "cat": "notes", "key": "parking", "value": "level 3"}],
                         turns=[{"who": "user", "text": "where did I park"}, {"who": "jarvis", "text": "Level 3."}])
    assert got["ack"] == 1 and got["memory"]["notes"]["parking"]["value"] == "level 3", got
    assert pc.memory()["parking"] == "level 3"
    assert "I heard: are you back" in (said := phone.ask("are you back")), said


def day_same_fact(w: World) -> None:
    """Both PCs change the same fact while the laptop is away: the later word wins on both."""
    hub, laptop = w.pc("aftershock", hub=True), w.pc("g14", morning_brief_enabled=False)
    hub.start()
    laptop.start()
    hub.ask("remember that my office is room 12")
    w.sync()
    assert laptop.memory().get("office") == "room 12", (laptop.memory(), hub.synced(), laptop.synced())
    for last, first, final in ((laptop, hub, "level 9"), (hub, laptop, "tower B")):
        laptop.internet(False)
        put = "from memory import memory_manager as mm\nmm.update_memory({'notes': {'office': {'value': %r}}})"
        first.run(put % "the older answer")
        w.minutes(5)
        last.run(put % final)
        w.minutes(5)
        laptop.internet(True)
        w.sync()
        got = [pc.memory().get("office") for pc in (hub, laptop)]
        assert got == [final, final], f"{last.name} said {final!r} last, but they have {got}"


def day_long_away(w: World) -> None:
    """The PC is off from Monday to Friday: what fell due is said once, not once for each day."""
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    pc.ask("remind me at 15:00 to post the parcel")
    pc.ask("every weekday at 08:30 say time for the stand-up")
    pc.crash()
    w.until(12, each=3600)
    for _ in range(4):
        w.until(11, 50, each=3600)
    assert w.now().weekday() == 4, w.now()
    pc.start()
    back = w.now()
    w.minutes(20)
    assert len(pc.reminded("post the parcel (this was due Monday", back)) == 1, pc.shown[-8:]
    assert len(pc.said("stand-up", back)) <= 1, pc.said("stand-up", back)
    assert "I heard" in pc.ask("I am back")
    again = w.now()
    w.until(18)
    assert not pc.reminded("post the parcel", again), "the same missed reminder came again"


def day_quota(w: World) -> None:
    """Gemini refuses for a while: first one model, then all of them, then it is well again."""
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    pc.ask("remind me at 09:30 to call the bank")
    first = w.gemini.live("aftershock").model
    full = (1011, "You exceeded your current quota, please check your plan and billing details")
    w.gemini.refuse = {first.split("/")[-1]: full}
    w.minutes(15)                               # the next connection finds the model used up
    assert "I heard" in pc.ask("still there"), pc.shown[-5:]
    assert w.gemini.live("aftershock").model != first
    w.until(9, 20)
    w.gemini.refuse = {"": full}
    w.until(9, 40)
    w.live_until(lambda: pc.reminded("call the bank"), "the reminder, with no model to phrase it")
    assert len(pc.reminded("call the bank")) == 1, pc.shown[-8:]
    assert pc.saw("usage limit") and not pc.saw("billing is the problem"), pc.shown[-8:]
    tries = len(w.gemini.refused)
    w.until(11)
    assert len(w.gemini.refused) - tries < 250, f"{len(w.gemini.refused) - tries} attempts in 80 minutes"
    w.gemini.refuse = {}
    w.minutes(15)
    pc.ask("and now")                           # the stand-in may fail this; the voice then answers it
    w.minutes(2)
    w.live_until(lambda: [s for _, s in pc.spoken if "I heard" in s and "and now" in s],
                 "the voice to answer what the stand-in could not")
    assert "I heard" in pc.ask("still there"), pc.shown[-5:]
    w.minutes(5)
    assert len(pc.reminded("call the bank")) == 1, "the reminder that fell due meanwhile"


def day_lid_closed(w: World) -> None:
    """The laptop sleeps from noon to morning, three times, with Jarvis running: each time it carries on by itself."""
    pc = w.pc("g14", sync=False, morning_brief_enabled=False)
    pc.start()
    pc.ask("every weekday at 08:30 say time for the stand-up")
    pc.ask("let us plan the trip to Kyoto")
    w.until(9)
    threads = background(pc)
    for _ in range(3):
        w.until(11)
        pc.ask("remind me tomorrow at 07:30 to water the plants")
        pc.internet(False)                     # the lid closes: everything stops at once ...
        w.minutes(20 * 60 + 50, each=86400)
        back = w.now()                         # ... and Wi-Fi is back a little after it opens
        w.minutes(0.5, each=5)
        pc.internet(True)
        w.minutes(6)
        assert "I heard" in pc.ask("good morning"), pc.shown[-5:]
        assert len(pc.reminded("water the plants", back)) == 1, [s for s in pc.shown if s[0] >= back]
        w.until(9)
        assert near(pc.reminded("time for the stand-up", back), 8, 30), pc.spoken[-6:]
        woke = [s for t, s in pc.spoken if back <= t < back + timedelta(minutes=10) and "I heard" not in s]
        assert len(woke) <= 3, f"{len(woke)} things at once after waking: {woke}"
    no_pile_up(w, pc, threads)


def day_week(w: World) -> None:
    """A working week: the PC is on for two hours each morning, and off in between."""
    pc = w.pc("g14", sync=False)
    pc.start()
    w.minutes(3)
    pc.ask("every weekday at 08:30 say time for the stand-up")
    pc.ask("every friday at 08:45 say send the weekly report")
    pc.ask("remember that my sister is Priya")
    for day in range(7):
        w.until(9)
        today = w.now().replace(hour=6)
        weekday = w.now().weekday()
        assert len(pc.reminded("time for the stand-up", today)) == (weekday < 5), (weekday, pc.spoken[-6:])
        assert len(pc.reminded("send the weekly report", today)) == (weekday == 4), (weekday, pc.spoken[-6:])
        greeted = [t for t, text in pc.spoken if t >= today and text.startswith("I heard: Greet the user")]
        assert len(greeted) == 1, f"greeted at {greeted}"
        assert "I heard" in pc.ask(f"talking about topic {day}")
        assert pc.memory().get("sister") == "Priya"
        pc.quit()
        w.until(7, 50, each=86400)
        pc.start()
        w.minutes(3)
    assert "topic 6" in w.gemini.live("g14").instructions or any(
        "topic 6" in p for _, _, p in w.gemini.asked), "yesterday's conversation left no trace"



def day_both_on(w: World) -> None:
    """Desktop and laptop both stay on through a day: nothing is said twice, and what is set on one is known."""
    hub = w.pc("aftershock", hub=True)
    laptop = w.pc("g14")
    hub.start()
    laptop.start()
    w.sync()
    w.minutes(5)
    hub.ask("remember that my sister is Priya")
    hub.ask("remind me at 10:00 to call the dentist")
    laptop.ask("remind me at 11:00 to print the ticket")
    laptop.ask("remember that my flight is SQ321")
    hub.sit_down()
    w.until(13)
    laptop.sit_down()
    w.until(18)
    w.sync()
    w.minutes(2)
    for pc in (hub, laptop):
        m = pc.memory()
        assert m.get("sister") == "Priya" and m.get("flight") == "SQ321", (pc.name, m)
    moved = w.now().replace(hour=13, minute=0)
    for pc, there in ((hub, lambda t: t < moved), (laptop, lambda t: t >= moved)):
        alone = [(t, s) for t, s in pc.spoken if t.hour >= 8 and not there(t) and "REMINDER" not in s]
        assert not alone, f"{pc.name} talked to an empty chair: {alone}"
        assert [t for t in pc.said("PROACTIVE_CHECK") if there(t)], f"{pc.name} never looked in on Yugam"
    assert near(hub.reminded("call the dentist"), 10, 0) and near(laptop.reminded("print the ticket"), 11, 0)
    back = [s for t, s in laptop.spoken if moved <= t < moved + timedelta(minutes=30) and "print the ticket" in s]
    assert len(back) == 1, f"nobody was there at 11:00, so again on return: {laptop.spoken[-4:]}"
    assert not hub.reminded("print the ticket") and not laptop.reminded("call the dentist")


def day_overloaded(w: World) -> None:
    """Gemini is overloaded on and off, as on a busy evening: it fills no log, loses nothing, and recovers."""
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    pc.ask("remind me at 08:00 to call the bank")
    pc.ask("remind me at 12:00 to stretch")
    busy = (1011, "The service is currently unavailable.")
    for hour in (7, 9, 11):
        w.until(hour, 50)
        w.gemini.refuse = {"": busy}
        w.minutes(20)
        w.gemini.refuse = {}
        w.minutes(6)
        pc.ask(f"hello again at {hour}")        # the stand-in may fail this; the voice then answers it
        w.live_until(lambda: [s for _, s in pc.spoken if "I heard" in s and f"hello again at {hour}" in s],
                     "the voice to answer")
    assert near(pc.reminded("call the bank"), 8, 0, 5), pc.shown
    assert near(pc.reminded("stretch"), 12, 0, 5), pc.shown
    warned = [t for t, k, _ in pc.shown if k == "notice" and "can't connect" in _]
    assert len(warned) <= 6, f"warned {len(warned)} times about three bad spells"



def day_rough(w: World, seed: int = 0) -> None:
    """Everything that can go wrong, in an order drawn by lot (the same one each time): what it was told
    is kept, and each reminder is said once, at its time or when Jarvis is back."""
    lot = random.Random(seed or int(os.environ.get("JARVIS_ROUGH_SEED") or 7))
    pc = w.pc("aftershock", hub=True, sync=False, morning_brief_enabled=False)
    pc.start()
    told, due, did = {}, {}, []
    for n in range(int(os.environ.get("JARVIS_ROUGH_ROUNDS") or 9)):
        what = lot.choice(("talk", "talk", "power", "quit", "internet", "overloaded", "sleep"))
        did.append(f"{w.now():%H:%M} {what}")
        soon = w.now() + timedelta(minutes=lot.randint(3, 25))
        pc.ask(f"remind me at {soon:%H:%M} to do task {n} now")
        due[f"do task {n} now"] = soon.replace(second=0, microsecond=0)
        pc.ask(f"remember that my code{n} is {n * 111}")
        told[f"code{n}"] = str(n * 111)
        if what in ("power", "quit"):
            pc.crash() if what == "power" else pc.quit()
            w.minutes(lot.randint(1, 40))
            pc.start()
        elif what in ("internet", "overloaded"):
            if what == "internet":
                pc.internet(False)
            else:
                w.gemini.refuse = {"": (1011, "The service is currently unavailable.")}
                if s := w.gemini.live(pc.name):
                    asyncio.run_coroutine_threadsafe(s.ws.close(1011, "The service is currently unavailable."), w.loop)
            w.minutes(lot.randint(1, 40))
            pc.internet(True)
            w.gemini.refuse = {}
            w.live_until(lambda: w.gemini.live(pc.name) and pc.ready(), "the conversation to be back", 40)
        elif what == "sleep":
            w.minutes(lot.randint(20, 90), each=86400)
        w.minutes(lot.randint(4, 30))
        w.live_until(lambda: w.gemini.live(pc.name) and pc.ready(), "the conversation to be back", 40)
    w.minutes(30)
    kept = pc.memory()
    assert not {k: v for k, v in told.items() if kept.get(k) != v}, (did, kept)
    wrong = {task: (f"{at:%H:%M}", [f"{t:%H:%M}" for t in pc.reminded(task)])
             for task, at in due.items() if len(pc.reminded(task)) != 1}
    assert not wrong, f"{wrong}\n{did}"


# ── running them ─────────────────────────────────────────────────────────────

def play(name: str, day) -> str:
    """'' when the day went well, else what went wrong."""
    t0 = time.monotonic()
    try:
        with World(MONDAY) as w:
            teach(w)
            try:
                day(w)
                healthy(w)
            except Exception:
                for pc in w.pcs.values():
                    print(f"--- the last lines of {pc.name} in {name}\n{pc.tail(30)}\n"
                          + "\n".join(f"{t:%a %H:%M:%S} {k}: {s[:200]}" for t, k, s in pc.shown[-15:]), flush=True)
                raise
        print(f"PASS  {name}  ({time.monotonic() - t0:.0f}s)", flush=True)
        return ""
    except Exception as e:
        where = "".join(traceback.format_tb(e.__traceback__)[-2:])
        print(f"FAIL  {name}  ({time.monotonic() - t0:.0f}s): {type(e).__name__}: {e}\n{where}", flush=True)
        return name


def _main(filters: list[str]) -> int:
    days = {n: f for n, f in globals().items() if n.startswith("day_")
            and (not filters or any(x in n for x in filters))}
    part, _, parts = os.environ.get("JARVIS_DAYS", "1/1").partition("/")     # "2/3": the second of three shares
    days = dict(list(days.items())[int(part) - 1::int(parts)])
    with ThreadPoolExecutor(3) as pool:
        failed = [r for r in pool.map(lambda kv: play(*kv), days.items()) if r]
    print(f"{len(days) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    code = _main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)
