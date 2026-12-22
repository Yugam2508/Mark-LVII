"""
Self-test for core/attention.py: what is said, when, where, and only once.

    python -m core._attention_tests

A fake world stands in for the clock, the PC, the voice, the phone and the other computer, so days
pass in milliseconds. Not covered: real Windows presence, the real ntfy service, a live conversation.
"""
from __future__ import annotations

import datetime as dt
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import attention as A  # noqa: E402

_ok = _fail = 0
START = dt.datetime(2026, 12, 22, 10, 0)


def check(name, cond, detail=""):
    global _ok, _fail
    if cond:
        _ok += 1
    else:
        _fail += 1
        print(f"  FAIL {name} {detail}")


class World:
    def __init__(self, start=START):
        self.t = start.timestamp()
        self.where, self.why, self.mode = "free", "", {"mode": "normal", "popups": True}
        self.last_user, self.last_jarvis = self.t - 3600, self.t - 3600
        self.speaking = self.mid = False
        self.typing = False
        self.said, self.plain, self.cards, self.pushes, self.forwards, self.told = [], [], [], [], [], []
        self.connected, self.push_ok, self.when, self.peer = True, True, "away", ""
        self.settings, self.disk, self.lost = {}, None, None
        self.quiet_from, self.quiet_to = 23, 7
        A.env.update(
            clock=lambda: self.t, quiet=self.quiet, presence=lambda: (self.where, self.why),
            idle=lambda: 0.5 if self.typing else 60.0, mode=lambda: self.mode, say=self.say,
            talk=lambda: {"since_user": self.t - self.last_user, "speaking": self.speaking, "mid_turn": self.mid},
            card=lambda t, x, k: self.cards.append(t), show=lambda t, x: None,
            wants_push=lambda i: self.when == "always" or (self.when != "never" and self.where == "away"),
            push=self.push, phone_always=lambda: self.when == "always", peer=lambda: self.peer,
            forward=lambda p, i: self.forwards.append((p, i.id, i.title)) or True,
            tell_peers=self.told.extend, background=lambda fn: fn(), settings=lambda: self.settings,
            save_settings=self.settings.update, read=lambda: self.disk,
            write=lambda d: setattr(self, "disk", __import__("json").loads(__import__("json").dumps(d))),
            welcome_back=lambda: True)
        self.restart()

    def restart(self):
        for c in (A._queue, A._held, A._log, A._remarks, A._told, A._cuts):
            c.clear()
        A._last_said.update(at=0.0, topics=[])
        A._last_heard_jarvis = A._settle_until = 0.0
        A._loaded = False

    def quiet(self):
        h = dt.datetime.fromtimestamp(self.t).hour
        return h >= self.quiet_from or h < self.quiet_to

    def say(self, instruction, plain, lost):
        if not self.connected:
            return False
        # The rule that matters most, checked on every single remark of every test.
        check("never over the user", not self.mid and not self.speaking and self.t - self.last_user >= 2,
              instruction[:60])
        check("no voice while busy or away", self.where == "free" or self.mode["mode"] in ("gaming", "watching"),
              instruction[:60])
        self.said.append((self.t, instruction))
        self.plain.append(plain)
        self.lost = lost
        return True

    def push(self, item):
        self.pushes.append((item.title, item.outgoing))
        return self.push_ok

    def run(self, seconds, step=5):
        end = self.t + seconds
        while self.t < end:
            self.t += step
            A.tick()

    def notify(self, title="Thing", text="text", instruction=None, **kw):
        return A.submit(title, text, instruction or f"say {title}", **kw)


def test_free_and_talking():
    w = World()
    check("free: said at once", w.notify() == "said" and len(w.said) == 1)
    w = World()
    w.mid = True
    check("mid-sentence: waits", w.notify() == "waiting" and not w.said and not w.cards)
    w.run(10)
    w.mid, w.last_user = False, w.t
    w.run(10)
    check("still in the conversation: waits", not w.said)
    w.run(20)
    check("said at the pause, once", len(w.said) == 1)
    w.run(3600)
    check("never again", len(w.said) == 1)
    w = World()
    w.mid = True
    check("urgent waits too, but shows a card", w.notify(urgent=True) == "waiting" and w.cards == ["Thing"])
    w.mid, w.last_user = False, w.t
    w.run(5, step=1)
    check("urgent takes the first short pause", len(w.said) == 1)


def test_pacing_and_batching():
    w = World()
    w.notify("One")
    check("second waits its turn", w.notify("Two") == "waiting" and w.notify("Three") == "waiting")
    w.run(170)
    check("not before the gap", len(w.said) == 1)
    w.run(30)
    check("both said as one remark", len(w.said) == 2 and "say Two" in w.said[1][1] and "say Three" in w.said[1][1])
    w = World()
    w.notify("One")
    w.run(15)
    check("asked for: no pacing", w.notify("Result", asked=True) == "said")
    w = World()
    for i in range(30):
        w.notify(f"N{chr(65 + i)}", "x")
        w.run(110)
    in_first_hour = [t for t, _ in w.said if t < START.timestamp() + 3600]
    check("at most 8 remarks in an hour", len(in_first_hour) <= 8, str(len(in_first_hour)))
    check("nothing was lost: said or shown", len(w.cards) + sum(1 for r in A._log if r["what"] == "said") >= 28)
    w = World()
    w.settings["how_often"] = "calm"
    for i in range(30):
        w.notify(f"N{chr(65 + i)}", "x")
        w.run(110)
    check("calm: at most 4", len([1 for t, _ in w.said if t < START.timestamp() + 3600]) <= 4)


def test_low():
    w = World()
    w.typing = True
    check("small things wait for the hands", w.notify(level="low", expires_min=5) == "waiting")
    w.run(400)
    check("and are forgotten, without a card", not w.said and not w.cards and not A._queue)
    w = World()
    w.where = "busy"
    check("nice to know doesn't pile up", w.notify(level="low") == "dropped" and not A.missed())


def test_quiet_hours():
    w = World(dt.datetime(2026, 12, 22, 23, 30))
    check("night: card only", w.notify("Night") == "card" and not w.said)
    check("urgent at the PC: a card, no voice", w.notify("Urgent", urgent=True) == "card" and not w.said)
    w.where = "away"
    check("asleep: normal things stay off the phone", w.notify("Second") == "card" and not w.pushes)
    check("asleep: urgent reaches the phone", w.notify("Fire", urgent=True) == "card+phone")
    w.run(7 * 3600, step=60)
    check("silent all night", not w.said)
    w.run(1800)
    check("still silent: not back yet", not w.said)
    w.where = "free"
    w.run(30)
    check("one morning summary", len(w.said) == 1 and "Night" in w.said[0][1] and "Second" in w.said[0][1])
    check("without what the phone already told", "Fire" not in w.said[0][1])
    w.run(3600)
    check("told once", len(w.said) == 1)
    w = World(dt.datetime(2026, 12, 22, 23, 30))
    w.last_user = w.t - 60
    check("an answer while talking to it at night is said", w.notify("Result", asked=True) == "said")
    w.last_user = w.t - 3600
    check("...but not long after", w.notify("Result 2", asked=True) == "card")


def test_busy_away_modes():
    w = World()
    w.where, w.why = "busy", "on a call (zoom)"
    check("call: card", w.notify("Mail", "from Sam") == "card" and w.cards == ["Mail"])
    check("urgent on a call: still a card", w.notify("Urgent", urgent=True, expires_min=2) == "card")
    w.run(300)
    w.where = "free"
    w.run(60)
    check("afterwards: only what is still true", len(w.said) == 1 and w.said[0][1] == "say Mail", str(w.said))
    w = World()
    w.where, w.why, w.mode = "busy", "gaming mode", {"mode": "gaming", "popups": False, "hold": True}
    check("game: nothing on screen", w.notify("Mail") == "card" and not w.cards)
    check("game: urgent is said", w.notify("Leave", urgent=True) == "said")
    w = World()
    w.mode = {"mode": "study", "hold": True, "popups": True}
    check("study: held", w.notify("Mail") == "card" and not w.said)
    check("study: what you asked for is said", w.notify("Done", kind="task") == "said")
    w.run(60)
    check("study: no summary yet", len(w.said) == 1)
    w.mode = {"mode": "normal", "popups": True}
    w.run(60)
    check("study over: summed up", len(w.said) == 2)
    w = World()
    w.where = "away"
    check("away: phone", w.notify("Mail", "whole mail body", phone_text="subject") == "card+phone")
    check("only the short text leaves the PC", w.pushes == [("Mail", "subject")])
    w.where = "free"
    w.run(600)
    check("not repeated at the desk", not w.said)
    w = World()
    w.where, w.push_ok = "away", False
    w.notify("Mail")
    w.where = "free"
    w.run(60)
    check("phone unreachable: told on return", len(w.said) == 1)


def test_no_repeats():
    w = World()
    start = dt.datetime.fromtimestamp(w.t + 1800)
    leave, soon = A.event_key("Dentist", start, "leave"), A.event_key(" dentist ", start, "soon")
    check("same event, same subject", leave.split("#")[0] == soon.split("#")[0])
    check("leave: said", w.notify("TIME TO LEAVE", kind="leave", urgent=True, key=leave) == "said")
    w.run(600)
    check("coming up right after: silent card", w.notify("In 15 min", kind="event", urgent=True, key=soon) == "card")
    check("same key: nothing", w.notify("TIME TO LEAVE", "other words", kind="leave", key=leave) == "dropped")
    check("told is known to others", A.recently_told(leave.split("#")[0], 3600))
    w = World()
    w.notify("In 15 min", kind="event", urgent=True, key=soon)
    w.run(60)
    check("time to leave is always said", w.notify("TIME TO LEAVE", kind="leave", urgent=True, key=leave) == "said")
    w = World()
    w.notify("PHONE BATTERY LOW", "15%")
    w.run(1800)
    check("same words again: no", w.notify("PHONE BATTERY LOW", "15%") == "dropped")
    check("new words: yes", w.notify("PHONE BATTERY LOW", "10%") == "said")
    w.run(300)
    check("two calls are two calls", w.notify("CALL - Mum", kind="call", urgent=True) == "said")
    w.run(120)
    check("the second one too", w.notify("CALL - Mum", kind="call", urgent=True) == "said")
    w = World()
    w.notify("K", key="k#1")
    disk = w.disk
    w.restart()
    w.disk = disk
    check("remembered over a restart", w.notify("K", key="k#1") == "dropped")
    w = World()
    w.where = "busy"
    w.notify("Waiting", "still true")
    disk = w.disk
    w.restart()
    w.disk = disk
    check("what waited survives a restart", A.missed() == ["Waiting: still true"])


def test_lost_and_offline():
    w = World()
    w.notify("Mail")
    w.lost()
    check("no pause came: back in the queue", len(A._queue) == 1)
    w.last_user = w.t
    w.run(300)
    check("said later", len(w.said) == 2 and not A._queue)
    w = World()
    w.notify("Reply", show=lambda: 1 / 0)
    w.run(600)
    check("a panel that can't open: still said once", len(w.said) == 1 and A.recent()[0]["what"] == "said")
    w = World()
    w.connected = False
    check("no connection: card", w.notify("Mail") == "card" and w.cards == ["Mail"])
    w.run(600)
    check("still not dropped", A.missed() == ["Mail: text"])
    w.connected = True
    w.run(30)
    check("told when it is back", len(w.said) == 1 and not A.missed())


def test_learning_and_wishes():
    w = World()
    for i in range(4):
        w.notify(f"Habit: {'abcd'[i]}")
        if i != 1:
            w.t += 3
            A.cut_off()
        w.run(1200)
    check("cut off three times of four: cards", w.notify("Habit: e") == "card" and len(w.said) == 4)
    check("others unaffected", w.notify("Mail") == "said")
    w.run(1200)
    A.set_preference("habit", "normal")
    check("tell me again: said", w.notify("Habit: f") == "said")
    A.cut_off()
    w.t += 60
    A.cut_off()
    check("a late stop is not about the remark", A._cuts["habit"][-1][1] == 1)
    A.set_preference("habit", "mute")
    check("muted", w.notify("Habit: g") == "dropped" and "asked not to" in A.recent(1)[0]["why"])
    check("the topic is stable", A.topic_of("info", "PHONE BATTERY LOW 15%") == "phone battery low"
          and A.topic_of("weather", "RAIN SOON") == "weather")
    w.run(1200)
    ok, _ = A.may_speak("checkin")
    A.spoke("checkin")
    check("check-in counts for the pacing", ok and not A.may_speak("checkin")[0] and w.notify("Mail 2") == "waiting")


def test_two_computers():
    w = World()
    w.where, w.peer = "away", "laptop"
    check("at the laptop: sent there", w.notify("Mail", key="m1") == "forwarded" and not w.pushes)
    A.acknowledged(w.forwards[0][1])
    w.run(300)
    check("the laptop took it", not w.pushes and not A._held)
    w.notify("Mail 2")
    w.run(60)
    check("no answer: the phone after all", [p[0] for p in w.pushes] == ["Mail 2"])
    w = World()
    check("arrives: said here", A.from_peer({"title": "Mail", "text": "from Sam", "key": "m1", "expires_min": 30},
                                            "desktop") and len(w.said) == 1)
    check("wrapped as outside text", "from Sam" in w.said[0][1] and w.said[0][1].index("[SYSTEM]") == 0)
    check("the others hear about it", w.told == [A._hash("m1")])
    w.where = "away"
    check("nobody here: not taken", A.from_peer({"title": "x", "text": ""}, "desktop") is False)
    w = World()
    w.where = "busy"
    w.notify("Mail", key="m1")
    A.heard_elsewhere([A._hash("m1")])
    w.where = "free"
    w.run(60)
    check("told elsewhere: not here", not w.said and w.notify("Mail", key="m1") == "dropped")


def test_whole_day():
    """A Tuesday: overnight, a morning at the desk, a call, lunch away, an evening game, bed."""
    w = World(dt.datetime(2026, 12, 22, 2, 0))
    given = []

    def at(h, m=0):
        w.run(dt.datetime(2026, 12, 22, h, m).timestamp() - w.t, step=10)

    def tell(title, **kw):
        given.append(title)
        w.notify(title, "detail", f"<{title}>", **kw)

    w.where = "away"
    tell("Backup finished"), tell("Update ready", key="update:1")
    at(6), tell("Update ready", key="update:1")
    at(8, 1)
    w.where = "free"
    at(8, 10)
    check("morning: one summary", len(w.said) == 1)
    tell("Mail A"), tell("Mail B"), tell("Deadline", key="deadline:1#24h")
    at(9)
    w.where, w.why = "busy", "on a call (teams)"
    tell("Mail C"), tell("Price drop", expires_min=300)
    n = len(w.said)
    at(10)
    check("the call was left alone", len(w.said) == n)
    w.where = "free"
    at(12)
    w.where = "away"
    tell("Mail D")
    at(13)
    w.where = "free"
    at(19)
    w.where, w.why, w.mode = "busy", "gaming mode", {"mode": "gaming", "popups": False, "hold": True}
    tell("Mail E"), tell("Meeting", kind="event", urgent=True)
    at(21)
    w.where, w.why, w.mode = "free", "", {"mode": "normal", "popups": True}
    at(22, 59)
    n = len(w.said)
    w.run(3600, step=10)
    tell("Late mail")
    w.run(3600, step=10)
    check("quiet hours hold", len(w.said) == n)
    everything = "\n".join(i for _, i in w.said) + "\n".join(t for t, _ in w.pushes)
    for title in set(given) - {"Late mail"}:
        check(f"told exactly once: {title}", everything.count(title) == 1, str(everything.count(title)))
    check("not a chatterbox", len(w.said) <= 8, str(len(w.said)))


def test_stop_never_waits():
    """The lock must be free while something is on its way to the phone."""
    w = World()
    w.where = "away"
    started, release, done = threading.Event(), threading.Event(), threading.Event()
    A.env["background"] = lambda fn: threading.Thread(target=fn, daemon=True).start()
    A.env["push"] = lambda i: (started.set(), release.wait(5))[1]
    w.notify("Mail")
    started.wait(5)
    threading.Thread(target=lambda: (A.cut_off(), done.set()), daemon=True).start()
    check("cut_off returns during a slow push", done.wait(1))
    release.set()


def test_voice_tool():
    from plugins import proactive_alerts as P
    w = World()
    P.get_plugin_config = lambda ns: w.settings
    w.notify("PHONE BATTERY LOW", "Your phone is at 15%.")
    w.where, w.why = "busy", "on a call (zoom)"
    w.notify("RAIN SOON", "Rain likely", kind="weather")
    r = P.run({"action": "why"})
    check("why: the last thing said", r.startswith("status=done") and r.index("BATTERY") < r.index("RAIN"), r)
    r = P.run({"action": "why", "topic": "the rain"})
    check("why not: names the call", "on a call" in r and "BATTERY" not in r, r)
    r = P.run({"action": "mute", "topic": "phone battery thing"})
    check("mute by the user's words", "phone battery low" in r and w.settings["topics"] == {"phone battery low": "mute"}, r)
    check("unknown topic: asks", P.run({"action": "mute", "topic": "zebras"}).startswith("status=ask"))
    check("unmute", "topic" in P.run({"action": "unmute", "topic": "battery"}) and w.settings["topics"] == {})
    r = P.run({"action": "missed"})
    check("missed: told once", "RAIN SOON" in r and "count=0" in P.run({"action": "missed"}), r)


def test_real_features():
    """Two real features through the whole path: a calendar event, then the same event's leave-by."""
    from core import addons
    from plugins import proactive_alerts as P
    from plugins import travel_advisor as T
    w = World()
    now = dt.datetime.fromtimestamp(w.t).astimezone()
    start = now + dt.timedelta(minutes=15)
    ev = {"id": "e1", "summary": "Dentist", "location": "Main St", "start": {"dateTime": start.isoformat()}}

    class Service:
        def events(self): return self
        def list(self, **_k): return self
        def execute(self): return {"items": [ev]}

    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None): return cls.fromtimestamp(w.t, tz)
    keep, P.gauth.service, P.dt = (P.gauth.service, P.dt), lambda *_a: Service(), __import__("types").SimpleNamespace(
        datetime=Clock, timedelta=dt.timedelta, date=dt.date, time=dt.time)
    try:
        state = {}
        P.check_calendar(state, {"reminder_minutes": 15})
        check("calendar heads-up said", len(w.said) == 1 and "Dentist" in w.said[0][1], str(w.said))
        P.check_calendar(state, {"reminder_minutes": 15})
        w.run(30)
        T._alert({"event": {"title": "Dentist", "location": "Main St", "start": start}, "leave_at": now,
                  "travel": {"mode": "walk", "minutes": 10, "estimate": False}, "rain": ""}, now)
        check("then time to leave", len(w.said) == 2 and "leave" in w.said[1][1], str(w.said))
        w.where = "away"
        P._deliver("NEW EMAIL", "From: Sam\nSubject: Hi\n\nPRIVATE BODY", "say it", urgent=False, summary="Mail",
                   phone=("email", "Email from Sam", "Hi"))
        check("the phone gets the subject, not the body", w.pushes == [("Email from Sam", "Hi")], str(w.pushes))
        check("addons sees the same list", addons.missed() == A.missed())
    finally:
        P.gauth.service, P.dt = keep


def test_quiet_sources():
    from core import voicectl
    from core.routines import desktop
    keep, engine = voicectl.settings, desktop._engine

    class Eng:
        def quiet_hours(self):
            return "00:00-23:59"
    try:
        voicectl.settings = lambda: dict(voicectl.DEFAULTS, quiet_hours=False)
        desktop._engine = None
        check("neither set", A.quiet_now() is False)
        desktop._engine = Eng()
        check("the spoken window counts", A.quiet_now() is True)
        voicectl.settings = lambda: dict(voicectl.DEFAULTS, quiet_override="off", quiet_override_until=9e12)
        check("'quiet mode off' ends both", A.quiet_now() is False)
        desktop._engine = None
        voicectl.settings = lambda: dict(voicectl.DEFAULTS, quiet_override="on", quiet_override_until=9e12)
        check("'quiet mode on' at noon", A.quiet_now() is True)
    finally:
        voicectl.settings, desktop._engine = keep, engine


def main() -> int:
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"attention: {_ok} passed, {_fail} failed")
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
