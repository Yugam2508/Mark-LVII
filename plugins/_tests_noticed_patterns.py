"""Offline tests for noticing what the user asks for regularly (core/patterns.py, plugins/noticed_patterns.py):

    python -m plugins._tests_noticed_patterns
"""
import asyncio
import datetime as dt
import json
import pathlib
import random
import sys
import tempfile
import time
from types import SimpleNamespace as NS

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from core import addons, confirm, injection_guard as ig, patterns as P  # noqa: E402
from core.home import link, service, store  # noqa: E402
from memory import config_manager  # noqa: E402
from plugins import home_routines, noticed_patterns as N  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
P.PATH = TMP / "noticed.json"
store.PATH = TMP / "home_routines.json"
ON = [True]
P.enabled = lambda: ON[0]
P.switch, _switch = (lambda on: ON.__setitem__(0, on) or (on or P.forget_all())), P.switch
link.client = lambda: False
CONFIG = {}                                      # stands in for the settings file
config_manager.get_plugin_config = lambda ns: dict(CONFIG.get(ns, {}))
config_manager.save_plugin_config = lambda ns, values: CONFIG.setdefault(ns, {}).update(values)
MON = dt.date(2026, 11, 2)                       # a Monday
AC = ("aircon", {"action": "send", "command": "on"})


def app(name):
    return "open_app", {"app_name": name}


def fresh():
    for f in (P.PATH, store.PATH):
        f.unlink(missing_ok=True)
    ON[0] = True
    CONFIG.clear()
    N._offer.clear()
    ig.reset()


def at(day: int, clock: str) -> dt.datetime:
    h, m = map(int, clock.split(":"))
    return dt.datetime.combine(MON + dt.timedelta(days=day), dt.time(h, m))


def ask(what, day, clock, result="status=done action=x"):
    return P.asked(*what, result=result, now=at(day, clock))


def seen(now):
    return [([s["text"] for s in g.steps], g.at, P.days_text(g.days), g.status) for g in P.groups(now)]


def test_ac_every_night_across_midnight():
    fresh()
    for d, t in enumerate(["22:50", "23:10", "23:05", "00:05", "23:20", "22:55", "23:00", "23:15", "23:10"]):
        ask(AC, d + (t < "04"), t)
        got = seen(at(d + 1, "12:00"))
        assert bool(got) == (d >= 6), (d, got)           # not before a weekend has passed
    assert got == [(["AC on"], "23:10", "every day", "new")], got
    g = P.groups(at(9, "12:00"))[0]
    assert g.why() == "9 of the last 9 days, between 22:50 and 00:05", g.why()


def test_after_midnight_runs_on_the_next_calendar_day():
    fresh()
    for w in (0, 1):
        for d in range(5):
            ask(AC, w * 7 + d + 1, "00:20")
    g, = P.groups(at(12, "12:00"))
    assert g.at == "00:20" and g.days == [2, 3, 4, 5, 6], (g.at, g.days)


def test_apps_on_weekday_mornings_become_one():
    fresh()
    for d in range(12):
        if d % 7 < 5:
            ask(app("Google Chrome" if d % 2 else "Chrome"), d, "08:5%d" % (d % 5))
            ask(app("Slack"), d, "09:0%d" % (d % 5))
    got = seen(at(11, "20:00"))
    assert len(got) == 1 and len(got[0][0]) == 2 and got[0][2] == "on weekdays", got


def test_certain_weekdays():
    fresh()
    for w in range(4):
        for d in (1, 3):
            ask(app("MATLAB"), w * 7 + d, "14:00")
    assert seen(at(25, "20:00"))[0][1:3] == ("14:00", "on Tuesdays and Thursdays"), seen(at(25, "20:00"))


def test_what_is_not_a_pattern():
    fresh()
    rnd = random.Random(4)
    for d in range(21):
        for _ in range(9):                               # all day long
            ask(app("Chrome"), d, "%02d:%02d" % (rnd.randint(8, 22), rnd.randint(0, 59)))
        ask(app("Word"), d, "%02d:%02d" % (rnd.randint(8, 22), rnd.randint(0, 59)))      # daily, no set time
        if rnd.random() < 0.4:
            ask(app("Paint"), d, "10:00")                # now and then
    assert seen(at(20, "23:59")) == [], seen(at(20, "23:59"))
    fresh()
    for d in range(10):
        ask(AC, d, "23:00")
    assert seen(at(9, "23:30")) and not seen(at(17, "12:00")), "it stopped a week ago"


def test_what_is_noted():
    fresh()
    assert not ask(AC, 0, "23:00", "status=failed action=aircon reason=x")
    assert not ask(AC, 0, "23:00", "[CONFIRMATION_PENDING] ask them")
    assert ask(AC, 0, "23:00", "status=unverified action=aircon")            # an AC never answers
    for tool, args in (("send_message", {"receiver": "Mum", "message_text": "hi"}), ("web_search", {"query": "x"}),
                       ("open_app", {"app_name": "C:\\x.exe"}), ("computer_settings", {"action": "shutdown"}),
                       ("phone_control", {"action": "call", "name": "Mum"}), ("home_routines", {"action": "delete", "name": "x"})):
        assert P.step_for(tool, args) is None, tool
    assert P.step_for("open_app", {"app_name": "Slack", "note": "private"})["args"] == {"app_name": "Slack"}
    ON[0] = False
    assert not ask(AC, 1, "23:00")
    # What goes to the hub in words means the same there.
    from core.home import steps as S
    for tool, args in (AC, ("aircon", {"temperature": 24}), ("aircon", {"command": "turn off"}), ("aircon", {"command": "sleep"}),
                       ("home_assistant", {"action": "turn_off", "target": "Bedroom light"}),
                       ("home_assistant", {"action": "scene", "target": "movie"}),
                       ("phone_control", {"action": "dnd", "on": True}), ("phone_control", {"action": "dnd", "on": False}),
                       ("phone_control", {"action": "ringer", "mode": "silent"})):
        s = P.step_for(tool, args)
        assert S.parse(s["text"]) == s, (s, S.parse(s["text"]))


def weeks(now=None):
    """Two weeks up to yesterday: apps each weekday morning, AC each night. The clock is the real one."""
    today = dt.datetime.now().replace(hour=12, minute=0)
    for back in range(14, 0, -1):
        d = today - dt.timedelta(days=back)
        if d.isoweekday() < 6:
            for a, m in (("Chrome", 50), ("Slack", 52)):
                P.asked(*app(a), now=d.replace(hour=8, minute=m))
        P.asked(*AC, now=d.replace(hour=23, minute=0))


def test_offered_once_and_only_when_told():
    fresh()
    weeks()
    sent, real = [], addons.notify
    addons.notify = lambda title, text, instruction, **kw: sent.append((text, instruction, kw)) or "dropped"
    try:
        N.offer_one()
        N.offer_one()                                    # not told: it may try again
        assert len(sent) == 2
        text, instruction, kw = sent[-1]
        assert "1. open Chrome" in text and "2. open Slack" in text and "08:50" in text and "on weekdays" in text, text
        assert kw["level"] == "low" and not kw["phone"] and "action=accept" in instruction
        kw["on_told"]()
        N.offer_one()
        assert len(sent) == 2, "one a day"
        assert P.next_offer(dt.datetime.now() + dt.timedelta(days=1)).steps[0]["text"] == "AC on"
        P.told(P.next_offer(dt.datetime.now() + dt.timedelta(days=1)))
        assert P.next_offer(dt.datetime.now() + dt.timedelta(days=2)) is None
        assert [g.status for g in P.groups()] == ["offered", "offered"]
    finally:
        addons.notify = real


def test_yes_makes_an_ordinary_routine():
    fresh()
    weeks()
    g = next(g for g in P.groups() if len(g.steps) == 2)
    N._offer.update(id=g.id, at=time.perf_counter())
    # Without a word from the user it only asks, on the banner.
    shown, real = [], confirm.request
    confirm.request = lambda key, title, detail, run, **k: shown.append((detail, run)) or "[CONFIRMATION_PENDING]"
    try:
        assert "PENDING" in N.run({"action": "accept"}) and not store.load()
        assert "1. open Chrome" in shown[0][0]
    finally:
        confirm.request = real
    ig.user_typed("yes, but at half past nine, without slack")
    out = N.run({"action": "accept", "at": "9:30", "skip": "slack"})
    assert out.startswith("status=done"), out
    (name, r), = store.load().items()
    assert name == "weekday chrome" and r["at"] == "09:30" and r["days"] == [1, 2, 3, 4, 5] and r["this_pc"], r
    assert [(s["tool"], s["args"]) for s in r["steps"]] == [("open_app", {"app_name": "Chrome"})]
    out = N.run({"action": "accept", "which": "AC"})
    assert out.startswith("status=done") and "this_pc" not in store.load()["daily ac"], out
    assert not [g for g in P.groups() if g.steps[0]["text"] == "AC on"], "a routine does it now"
    # It runs like any other, and "good morning" is still the starter one.
    from core.home import runner
    hosts = []

    def host(cancel):
        hosts.append(runner.FakeHost())
        return hosts[-1]
    assert service.run_routine("weekday chrome", source="time", host_factory=host, wait=5)["results"][0]["ok"]
    assert hosts[0].calls == [("tool", "open_app", {"app_name": "Chrome"})]
    assert store.find("good morning", store.load()) is None and store.find("goodnight", store.load()) is None
    assert home_routines.run({"action": "delete", "name": "weekday chrome"}).startswith("status=done")


def test_a_routine_said_every_night_gets_its_time():
    fresh()
    for back in range(14, 0, -1):
        P.asked("home_routines", {"action": "run", "name": "good night"},
                now=(dt.datetime.now() - dt.timedelta(days=back)).replace(hour=23, minute=30))
    g, = P.groups()
    assert g.routine == "goodnight" and "your 'goodnight' routine runs by itself at 23:30" in N._card(g)
    ig.user_typed("yes")
    assert N.run({"action": "accept"}).startswith("status=done")
    assert store.load()["goodnight"]["at"] == "23:30" and len(store.load()["goodnight"]["steps"]) == 5
    assert not P.groups()


def test_forget_and_switch_off():
    fresh()
    weeks()
    out = N.run({"action": "list"})
    assert "patterns=2" in out and "of the last" in out, out
    assert N.run({"action": "forget"}).startswith("status=ask")
    assert N.run({"action": "forget", "which": "the one about the AC"}).startswith("status=done")
    assert "AC on" not in N.run({"action": "list"}) and '"AC on"' not in P.PATH.read_text()
    weeks()
    assert "AC on" not in N.run({"action": "list"}), "never learnt again"
    N.run({"action": "off"})
    assert '"asks": []' in P.PATH.read_text() and "off" in N.run({"action": "list"})
    N.run({"action": "on"})
    assert "patterns=0" in N.run({"action": "list"})


def test_this_pc_routines_stay_with_a_hub():
    fresh()
    weeks()
    ig.user_typed("yes")
    asked, handed = [], []
    real = link.client, link.forward, link.routine, link.ask
    link.client = lambda: True
    link.forward = lambda tool, args, player=None: asked.append(args) or "status=done action=hub"
    link.routine = lambda name: {"found": False}
    link.ask = lambda op, **kw: handed.append(kw.get("routines")) or {}
    try:
        N.run({"action": "accept", "which": "chrome"})
        assert not asked and store.load()["weekday apps"]["this_pc"]
        N.run({"action": "accept", "which": "AC"})
        assert [a["action"] for a in asked] == ["create", "set_time"] and asked[0]["steps"] == "AC on", asked
        assert asked[1]["days"] == "mon,tue,wed,thu,fri,sat,sun" and asked[1]["at"] == "23:00"
        assert "weekday apps" in home_routines.run({"action": "list"})
        store.save({**store.load(), "movie": store.make("movie", ["AC on"])})
        link.hand_over()
        assert list(handed[0]) == ["movie"] and not store.load()["weekday apps"].get("from_hub")
        n = len(asked)
        assert home_routines.run({"action": "delete", "name": "weekday apps"}).startswith("status=done") and len(asked) == n
    finally:
        link.client, link.forward, link.routine, link.ask = real


def test_only_the_users_own_requests_count():
    from unittest import mock
    try:
        import sounddevice  # noqa: F401
    except Exception:                                    # no sound server (a CI runner)
        sys.modules["sounddevice"] = mock.MagicMock(PortAudioError=type("PortAudioError", (Exception,), {}))
    import main
    from core import guest_guard
    j = main.JarvisLive.__new__(main.JarvisLive)
    now = time.monotonic()
    j._last_user_speech, j._app_turn_at = now - 5, now - 60
    assert j._user_asked()
    j._app_turn_at = now - 2                             # a routine spoke since
    assert not j._user_asked()
    j._app_turn_at, j._last_user_speech = 0.0, now - 300
    assert not j._user_asked()
    j._last_user_speech = now
    real = guest_guard.is_guest
    guest_guard.is_guest = lambda *a: True
    try:
        assert not j._user_asked()
    finally:
        guest_guard.is_guest = real

    # Through the real tool path: once per request, and not for Jarvis's own.
    got = []
    j.ui, j._quick, j._keep_task = mock.MagicMock(), main.quick_commands.Ledger(), lambda t: t
    j._show_resting_state = lambda: None
    j._action_registry = mock.MagicMock()
    j._action_registry.has = lambda n: True
    j._action_registry.run = lambda *a, **k: "status=started action=open_app"
    j._action_registry.scheduling = j._plugin_registry = None
    j._action_registry.scheduling = lambda n: ""
    j._plugin_registry = mock.MagicMock()
    j._plugin_registry.scheduling = lambda n: ""

    async def go():
        fc = NS(id="1", name="open_app", args={"app_name": "Slack"})
        await j._execute_tool(fc)
        j._app_turn_at = time.monotonic() + 1
        await j._execute_tool(fc)
        await asyncio.sleep(0.2)
    with mock.patch.object(main.patterns, "asked", lambda *a: got.append(a)):
        asyncio.run(go())
    assert got == [("open_app", {"app_name": "Slack"}, "status=started action=open_app")], got


def test_the_cases_shared_with_the_phone():
    data = json.loads((pathlib.Path(P.__file__).parent / "patterns_cases.json").read_text(encoding="utf-8"))
    assert len(data["cases"]) > 20
    for c in data["cases"]:
        fresh()
        P._save({"asks": [{"at": a, "step": {"text": t, "tool": "x", "args": {}}} for a, t in c["asks"]], "settled": [], "last_offer": 0})
        P.share(c["settled"])
        got = [{"what": [s["text"] for s in g.steps], "at": g.at, "days": g.days, "why": g.why(), "offered": g.status == "offered"}
               for g in P.groups(dt.datetime.fromisoformat(c["now"]))]
        assert got == c["groups"], (c["name"], got)
    assert all(P._mark(P._key(t)) == m for t, m in data["marks"].items())


def test_only_what_was_settled_is_shared():
    fresh()
    for d in range(9):
        ask(AC, d, "23:00")
    P.told(P.groups(at(9, "12:00"))[0])
    assert list(P.shared().values()) == ["offered"]
    assert "ac on" not in json.dumps(CONFIG).lower()
    first = P.shared()
    # The other PC has noticed the same and only gets that.
    fresh()
    for d in range(9):
        ask(AC, d, "23:10")
    assert P.next_offer(at(9, "12:00")) is not None
    assert P.share(first) and not P.share(first)
    assert P.next_offer(at(9, "12:00")) is None and seen(at(9, "12:00"))[0][3] == "offered"
    # A no from elsewhere hides it and stops the noting; a later "offered" doesn't undo it.
    key = next(iter(first))
    P.share({key: "forgotten"}), P.share({key: "offered"})
    assert P.shared() == {key: "forgotten"} and not seen(at(9, "12:00")) and not ask(AC, 9, "23:00") and ask(AC, 10, "07:00")
    assert not P.share({"AC on": "offered", "0123456789ab@7": 3}) and not P.share("x") and not P.share(None)


def test_an_automation_of_the_phone_is_not_a_habit():
    from unittest import mock
    sys.modules.setdefault("sounddevice", mock.MagicMock())
    import main
    j = main.JarvisLive.__new__(main.JarvisLive)
    j._last_user_speech = j._app_turn_at = 0.0
    j._dashboard, j.ui, j.session = NS(_command_queue=asyncio.Queue()), mock.MagicMock(), mock.AsyncMock()
    j._wake_enabled, j._awake, j._session_log, j._tasks = False, True, [], set()
    j._note_user = lambda t: None
    j._keep_task = j._tasks.add
    j._trigger_turn, j._turn_open, j._offline_plan = asyncio.Lock(), True, None
    j._between_turns = mock.AsyncMock(return_value=True)      # the user's turn is over (core/_phone_trigger_tests.py)
    mine = []

    async def go():
        loop = asyncio.create_task(j._process_dashboard_commands())
        for t in ("what is a photon", P.ByItself("what is a photon"), "what is a photon"):
            await j._dashboard._command_queue.put(t)
            await asyncio.sleep(0.05)
            mine.append(j._user_asked())
        loop.cancel()
    with mock.patch("core.transcript.append", lambda *a: None):
        asyncio.run(go())
    assert mine == [True, False, True], mine

    # The same for a command that needs no model (core/quick_commands.py).
    noted = []
    j._run_tool_for_plugin = lambda name, args: "status=done"
    j._find_declaration = lambda name: {"name": name}
    q = main.quick_commands.match("open chrome")
    assert q

    async def quick():
        for app_turn in (0.0, time.monotonic()):
            j._last_user_speech, j._app_turn_at = time.monotonic(), app_turn and time.monotonic() + 1
            await j._run_quick(q)
            await asyncio.sleep(0.1)
    with mock.patch.object(P, "asked", lambda *a, **k: noted.append(a[0])):
        asyncio.run(quick())
    assert noted == ["open_app"], noted


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok  ", name)
    print("all passed")
