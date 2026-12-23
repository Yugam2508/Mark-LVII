"""
Self-test for the hub looking after itself (core/hub_care.py and what uses it):

    python -m core._hub_care_tests

Power cuts, restarts, a phone that links late, missed routines and AC timers. Fakes and temp files only.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
import threading
from pathlib import Path

from core import addons, hub_care as H, watchdog
from core.home import ac_state, board, link, service, store

_tmp = Path(tempfile.mkdtemp())
H.PATH, ac_state.PATH, store.PATH = _tmp / "care.json", _tmp / "ac.json", _tmp / "routines.json"
H.GATHER_SECONDS = 3600                          # flushed by hand

from plugins import ac_comfort as C, aircon as A  # noqa: E402

C.PATH = _tmp / "plans.json"
A._path = lambda: _tmp / "timers.json"
A.codes = lambda: dict(CODES)
link.client = lambda: False
CODES = {"on": "a", "off": "b", "temp_24": "c", "temp_26": "d"}
SENT: list = []
TOLD: list = []
PHONE = [True]
FAILS: list = []
addons.notify = lambda title, text, *a, **k: TOLD.append((title, text))
service._log = lambda t: None


def phone(code, command=""):
    if not PHONE[0]:
        raise RuntimeError(link.NO_PHONE)
    SENT.append(command)
    return {"ok": True}


A.send_raw = phone


def check(name, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {str(detail)[:400]}" if not cond else ""))
    if not cond:
        FAILS.append(name)


def fresh(phone_linked=True):
    for p in _tmp.glob("*.json"):
        p.unlink()
    H._written.clear()
    H._told.clear()
    SENT.clear()
    TOLD.clear()
    PHONE[0] = phone_linked


NOW = dt.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
ago = lambda **k: NOW - dt.timedelta(**k)          # noqa: E731


def timer(command, at, **k):
    A._save(A._load() + [{"id": command + str(at), "command": command, "at": at.isoformat(timespec="minutes"), **k}])


def test_what_happened():
    print("what happened")
    t = NOW.timestamp()
    w = lambda before, boot, ev=None: H.what_happened(before, t, boot, ev)       # noqa: E731
    ev = lambda kind, at, text="": {"time": at, "kind": kind, "text": text}      # noqa: E731
    beat = t - 6 * 3600
    check("first start ever", w({}, t - 100) is None)
    check("quit by hand", w({"exit": "quit", "at": beat}, beat - 9999) is None)
    check("an update", w({"exit": "restart", "at": t - 30}, beat) is None)
    check("a crash", w({"beat": beat}, beat - 9999)["why"] == "Jarvis had stopped")
    cut = w({"beat": beat}, t - 60, [ev("power_loss", ago(minutes=1))])
    check("a power cut, from Windows' log", cut["power_cut"] and cut["from"] == beat, cut)
    upd = w({"beat": beat}, t - 60, [ev("planned_restart", ago(hours=6), "Windows Update restarted the PC")])
    check("Windows Update", upd["why"].startswith("Windows Update") and not upd["power_cut"], upd)
    old = w({"beat": beat}, t - 60, [ev("power_loss", ago(hours=30))])
    check("last week's power cut isn't this one", not old["power_cut"], old)
    check("no log, no goodbye: could be a cut", w({"beat": beat}, t - 60)["power_cut"])
    check("no log, but it said goodbye", not w({"exit": "quit", "at": beat}, t - 60)["power_cut"])


def test_look_back():
    print("after a start")
    fresh()
    t = NOW.timestamp()
    ac_state.record("temp_24", ago(hours=8))
    state = {"started": t, "before": {"beat": t - 6 * 3600}}
    H.look_back(state, t - 60, lambda: None)
    ids = {n["id"] for n in H.notes(t)}
    check("the outage and the AC are on the page", ids == {"outage", "ac-power"}, ids)
    H.flush()
    check("told once, together", len(TOLD) == 1 and "06:00" in TOLD[0][0] and "may be off" in TOLD[0][1], TOLD)
    H.flush()
    check("and not again", len(TOLD) == 1)
    n = next(n for n in H.notes(t) if n["id"] == "ac-power")
    check("its button works", board.do(n["button"]["do"])["ok"] and ac_state.state()["power"] == "off")
    check("dismissed", board.do({"do": "note_done", "id": "ac-power"})["ok"] and len(H.notes(t)) == 1)
    check("gone after three days", H.notes(t + 4 * 86400 + 86400) == [])
    fresh()
    H.look_back({"started": t, "before": {"beat": t - 120}}, 1.0, lambda: None)
    check("a quick restart is no news", H.notes(t) == [] and not H._told)


def test_late_ac():
    print("AC timers that were missed")
    fresh()
    ac_state.record("temp_24", ago(hours=9))
    timer("off", ago(hours=6))
    A._tick(NOW)
    check("a late off is still sent", SENT == ["off"] and A._load() == [], SENT)
    H.flush()
    check("and said", "turned off now" in TOLD[0][1] and "06:00" in TOLD[0][1], TOLD)
    fresh()
    ac_state.record("off", ago(hours=9))
    timer("on", ago(hours=6))
    timer("temp_24", ago(minutes=40))
    A._tick(NOW)
    check("on is never sent late", SENT == [], SENT)
    check("it is offered instead", [n["button"]["do"] for n in H.notes()] == [{"do": "ac", "command": "temp_24"}], H.notes())
    fresh()
    ac_state.record("temp_24", ago(hours=9))
    timer("off", ago(hours=6))
    timer("on", ago(hours=2))
    A._tick(NOW)
    check("off doesn't undo a later on", SENT == [], SENT)
    fresh()
    ac_state.record("temp_24", ago(hours=2))
    timer("off", ago(hours=6))
    A._tick(NOW)
    check("nor one switched on since by hand", SENT == [] and H.notes() == [], SENT)
    fresh()
    ac_state.record("off", ago(hours=9))
    timer("off", ago(hours=6))
    A._tick(NOW)
    check("nor does it send off to an AC that is off", SENT == [] and H.notes() == [])
    fresh()
    ac_state.record("temp_24", ago(hours=20))
    timer("off", ago(hours=13))
    A._tick(NOW)
    check("after 12 hours it only says so", SENT == [] and len(H.notes()) == 1)
    fresh()
    ac_state.record("temp_24", ago(hours=9))
    timer("off", ago(hours=6))
    CODES.pop("off")
    CODES["power"] = "p"
    A._tick(NOW)
    check("a single power button is never pressed late", SENT == [] and len(H.notes()) == 1, SENT)
    CODES.pop("power")
    CODES["off"] = "b"


def test_phone_links_late():
    print("the phone links a few minutes after the start")
    fresh(phone_linked=False)
    ac_state.record("temp_24", ago(hours=9))
    timer("off", ago(minutes=1))
    for m in range(4):
        A._tick(NOW + dt.timedelta(minutes=m))
    check("it is kept, and mentioned once", len(A._load()) == 1 and len(TOLD) == 1 and "not sent" in TOLD[0][0], TOLD)
    A._tick(NOW + dt.timedelta(minutes=3, seconds=20))
    check("tried once a minute", A._load()[0]["tries"] == 4, A._load())
    PHONE[0] = True
    A._tick(NOW + dt.timedelta(minutes=5))
    check("then it goes out", SENT == ["off"] and A._load() == [], SENT)
    fresh(phone_linked=False)
    timer("on", ago(minutes=1))
    for m in range(20):
        A._tick(NOW + dt.timedelta(minutes=m))
    PHONE[0] = True
    A._tick(NOW + dt.timedelta(minutes=30))
    check("on is given up after 15 minutes", SENT == [] and A._load() == [] and "phone" in H.notes()[0]["text"], H.notes())
    fresh(phone_linked=False)
    timer("temp_30", ago(minutes=1))
    A._tick(NOW)
    check("a code that doesn't exist isn't retried", A._load() == [] and len(TOLD) == 1)


def test_plans():
    print("AC plans")
    day = NOW.weekday()
    plan = lambda i, at, cmd: {"id": i, "at": at, "days": [day], "command": cmd}      # noqa: E731

    def run(*plans, off_since):
        fresh()
        ac_state.record("temp_24", ago(hours=20))
        C.save({"plans": list(plans), "hold": None, "paused": False, "warned_since": ac_state.state()["since"]})
        H.seen("ac_plans", off_since.timestamp())
        H._written.clear()                       # a new process
        C.tick(NOW)
        A._tick(NOW)
        A._tick(NOW + dt.timedelta(minutes=2))
        C.tick(NOW + dt.timedelta(minutes=2))
        A._tick(NOW + dt.timedelta(minutes=4))
    run(plan("a", "07:00", "off"), off_since=ago(hours=8))
    check("a missed off plan is sent once", SENT == ["off"], SENT)
    run(plan("a", "07:00", "off"), plan("b", "10:00", "temp_24"), off_since=ago(hours=8))
    check("a missed cooling plan is not", SENT == [] and "10:00" in H.notes()[0]["text"], (SENT, H.notes()))
    run(plan("a", "07:00", "off"), off_since=ago(hours=1))
    check("one from before the outage is left alone", SENT == [] and H.notes() == [], SENT)
    run(plan("a", "11:55", "temp_26"), off_since=ago(hours=1))
    check("a few minutes late still runs", SENT == ["temp_26"], SENT)


def test_routines():
    print("timed routines")
    ran = []
    real, service.run_routine = service.run_routine, lambda k, source="", **_: ran.append(k)

    def start(at, last_seen):
        fresh()
        ran.clear()
        store.save({"movie": {**store.make("movie", "AC to 24; say hi"), "at": at}})
        service._next.clear()
        if last_seen:
            H.seen("home_routines", last_seen.timestamp())
        H._written.clear()
        service._looked = False
        service.tick(NOW.timestamp())
        service.tick(NOW.timestamp() + 20)
    start("11:58", ago(minutes=5))
    check("due while restarting: it runs, once", ran == ["movie"], ran)
    start("09:00", ago(hours=5))
    n = H.notes()
    check("due hours ago: skipped, with a button", ran == [] and n and n[0]["button"]["do"] == {"do": "routine", "name": "movie"}, (ran, n))
    start("11:58", ago(days=2))
    check("off for two days: today's still runs", ran == ["movie"], ran)
    start("11:58", None)
    check("nothing on the first start ever", ran == [] and H.notes() == [], ran)
    start("06:00", ago(hours=1))
    check("before the outage: nothing", ran == [] and H.notes() == [])

    # The routine's last step may be switching this computer off, seconds after it was due.
    fresh()
    ran.clear()
    store.save({"movie": {**store.make("movie", "AC to 24; say hi"), "at": "12:00"}})
    service._next.clear()
    at = NOW.replace(hour=11, minute=59, second=50).timestamp()
    service.tick(at)
    service.tick(at + 20)
    check("it runs on time", ran == ["movie"], ran)
    for later in (60, 9 * 3600):
        H._written.clear()
        service._next.clear()
        service._looked = False
        service.tick(at + 20 + later)
        check("and after a restart it is neither run again nor called missed", ran == ["movie"] and H.notes() == [], (ran, H.notes()))

    class D:
        _phones: dict = {}

    class J:
        _dashboard = D()
    real_a, addons.assistant = addons.assistant, lambda: J()
    service._began = NOW.timestamp() - 10
    start("11:58", ago(minutes=5))
    check("it waits for the phone to link", ran == [], ran)
    D._phones = {1: {}}
    service.tick(NOW.timestamp() + 40)
    check("then runs", ran == ["movie"], ran)
    addons.assistant, service.run_routine = real_a, real


def test_watchdog():
    print("before anyone signs in")
    boot = 5000.0
    n = lambda state, watch, **k: watchdog.needs_sign_in(state, watch, **{"hub": True, "alive": False, "boot": boot, **k})  # noqa: E731
    check("nobody has signed in", n({"started": 100}, {"checked": 4000}))
    check("someone has", not n({"started": 100}, {"checked": 5100}) and not n({"started": 5050}, {"checked": 4000}))
    check("not the hub, or Jarvis is running", not n({}, {}, hub=False) and not n({}, {}, alive=True))
    watchdog.STATE, watchdog.WATCH, watchdog.LOG = _tmp / "r.json", _tmp / "w.json", _tmp / "w.log"
    from core import single
    single.LOCK_FILE = _tmp / "lock"
    watchdog._hub_mode, watchdog._boot_time = lambda: True, lambda: boot
    pushed, slept = [], []

    def push(title, text):
        pushed.append(title)
        return len(pushed) > 2                   # the internet is back on the third try
    check("the phone hears of it when the internet is back",
          watchdog.waiting(push, slept.append) and len(pushed) == 3 and slept == [600, 120, 120], (pushed, slept))
    import time
    now = time.time()
    watchdog._write(watchdog.WATCH, {"starts": [now - 60 * i for i in range(1, 7)]})
    pushed.clear()
    for _ in range(3):
        watchdog.check(launch=lambda: None, push=lambda *a: pushed.append(a) or True)
    check("a crash loop is reported once", len(pushed) == 1 and "keeps stopping" in pushed[0][1], pushed)
    watchdog._write(watchdog.STATE, {"pid": 1, "started": 1, "beat": 77})
    watchdog.started()
    watchdog.started()                           # died before its first sign of life, started again
    check("the last sign of life survives a restart", watchdog._read(watchdog.STATE)["before"] == {"beat": 77})


def test_hub_gone():
    print("from the laptop")
    from core import offline, tailnet
    fresh()
    down, tail = [False], [True]
    offline.check, tailnet.status = lambda: down[0], lambda refresh=False: {"running": tail[0]}

    def misses(n):
        for _ in range(n):
            H.hub_answered(False, "desktop")
    misses(5)
    check("a hub it never reached is no news", TOLD == [])
    H.hub_answered(True)
    misses(2)
    check("a short gap isn't either", TOLD == [])
    misses(4)
    check("a quarter of an hour is said once", len(TOLD) == 1 and "desktop hasn't answered" in TOLD[0][1]
          and [n["id"] for n in H.notes()] == ["hub-gone"], TOLD)
    H.hub_answered(True)
    check("the note goes when it is back", H.notes() == [])
    misses(6)
    H._gone.update(ever=False, misses=0, since=0.0, told=False)       # this computer restarts
    H.hub_answered(True)
    check("also when this computer restarted in between", H.notes() == [], H.notes())
    TOLD.clear()
    down[0] = True
    misses(6)
    check("not when the laptop is offline", TOLD == [])


if __name__ == "__main__":
    for f in (test_what_happened, test_look_back, test_late_ac, test_phone_links_late, test_plans, test_routines,
              test_watchdog, test_hub_gone):
        f()
    for t in threading.enumerate():
        if isinstance(t, threading.Timer):
            t.cancel()
    print(f"\n{'all passed' if not FAILS else str(len(FAILS)) + ' failed'}")
    sys.exit(1 if FAILS else 0)
