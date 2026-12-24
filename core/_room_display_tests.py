"""The room display (core/room_display.py, gui/bigscreen_room.py) and the phone's remote for the big screen:
python -m core._room_display_tests"""
from __future__ import annotations

import datetime as dt
import io
import os
import sys
import time
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QKeyEvent, QMouseEvent

from core import _bigscreen_window_tests as big
from core import bigscreen as data
from core import bigscreen_remote as remote
from core import room_display as room
from gui.bigscreen_room import RoomView

KEY = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)


def _move(x, y):
    return QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y), QPointF(x, y), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier)


def _open(auto=True, w=1920, h=1080):
    b = big._screen(w=w, h=h)
    for k, d in data.demo().items():
        b.set_data(k, d)
    b.open_on(big.APP.primaryScreen(), auto=auto)
    return b


def _run(b, seconds, start=None):
    start = time.monotonic() if start is None else start
    for i in range(int(seconds * 30)):
        b.advance(1 / 30, start + i / 30)


def test_names_stay_off_the_wall():
    with mock.patch.object(room, "_names", ("anna", "mum")):
        for said, shown in (("Supervisor meeting", "Supervisor meeting"), ("Call with the lab", "Call with the lab"),
                            ("Dinner with Bob", "Dinner"), ("Dinner with anna and Bob", "Dinner"), ("Call Mum", "An appointment"),
                            ("Anna's birthday", "An appointment"), ("Coffee w/ Zoe", "Coffee"), ("1:1 bob@example.com", "An appointment"),
                            ("Doctor: blood test", "Private appointment"), ("", "Private appointment")):
            assert room.title(said) == shown, (said, room.title(said))
    with mock.patch.object(room, "_names", None):
        assert room.title("Call Mum") == "An appointment"               # it can't tell who is a person yet


def test_what_it_says():
    d = data.demo()
    with mock.patch.object(room, "_names", ()):
        n = room.lines(d["today"], d["home"])
        assert n == {"weather": "London: light rain, 7°C", "time": "14:00", "next": "Supervisor meeting", "in": "Leave at 13:35",
                     "home": ["AC on, 24°", "25.3° in the room", "2 devices on"]}, n
        d["today"]["next"]["note"] = "Room 4, 12 Example Street"
        assert room.lines(d["today"], None)["in"] == "in 42 min" and room.lines(d["today"], None, 600)["in"] == "in 32 min"
        assert room.lines(d["today"], None, 42 * 60)["in"] == "now" and not room.lines(d["today"], None, 50 * 60)["next"]
        d["today"]["next"].update(in_min=900, note="Tomorrow, Leave at 07:10 (bus)")
        assert room.lines(d["today"], None)["in"] == "Tomorrow"
        d["home"]["health"] = [{"name": "Hub", "level": "bad", "text": "off since Anna left"}]
        everything = str(room.lines(d["today"], d["home"]))
        assert "Hub needs a look" in everything and "Anna" not in everything and "presence" not in everything
    assert room.lines(None, None) == {"weather": "", "time": "", "next": "", "in": "", "home": []}


def test_night():
    at = lambda s: dt.datetime.combine(dt.date(2026, 1, 5), dt.time.fromisoformat(s))
    for clock, window, dim in (("23:00", room.DIM, True), ("03:00", room.DIM, True), ("07:00", room.DIM, False), ("12:00", room.DIM, False),
                               ("13:30", "13:00-14:00", True), ("14:00", "13:00-14:00", False), ("23:00", "nonsense", True)):
        assert room.dimmed(at(clock), window) == dim, (clock, window)


def test_settings():
    for stored, on, minutes in (({}, False, 5), ({"room": "yes"}, False, 5), ({"room": True, "room_minutes": "12"}, True, 12),
                                ({"room": True, "room_minutes": 0}, True, 5), ({"room": True, "room_minutes": 9999}, True, 240),
                                ({"room": True, "room_minutes": "x"}, True, 5)):
        with mock.patch("memory.config_manager.get_plugin_config", lambda ns, s=stored: s):
            got = room.settings()
        assert (got["on"], got["minutes"]) == (on, minutes), (stored, got)


def test_a_touch_gives_the_pc_back():
    for touch in (lambda b: b.keyPressEvent(KEY), lambda b: (b.mouseMoveEvent(_move(5, 5)), b.mouseMoveEvent(_move(90, 5)))):
        b = _open()
        _run(b, 1)
        assert b.calm and b._mode == "room"
        b.mouseMoveEvent(_move(5, 5))                       # the window opened under a mouse that lies still
        b.mouseMoveEvent(_move(7, 5))
        assert b.isVisible() and b.calm
        touch(b)
        assert not b.isVisible() and not b.calm and not b.auto
    b = _open(auto=False)                                   # one the user had opened wakes instead
    b.settle()
    b.keyPressEvent(KEY)
    assert b.isVisible() and not b.calm and not b.resting()
    b.close()


def test_words_wake_it_and_it_settles_again():
    b = _open()
    _run(b, 1)
    b.source.update(level=0.8)                              # the television
    _run(b, 2)
    assert b.calm and b.state == "idle"
    b.source.update(level=0.0)
    b.heard("you", "what's next?")
    assert not b.calm and b._mode == "" and b.resting()
    b._live = True
    with mock.patch.object(room, "idle", lambda: 5000.0), mock.patch.object(room, "settings", lambda: {"on": True, "minutes": 5, "dim": room.DIM}):
        t = b._talk_at
        b._rested(t + room.AGAIN_S - 1)
        assert not b.calm
        b.state = "speaking"
        b._rested(t + room.AGAIN_S + 1)
        assert not b.calm
        b.state = "idle"
        b._rested(t + room.AGAIN_S + 1)
        assert b.calm and b.auto
        b.heard("you", "thanks")
    with mock.patch.object(room, "idle", lambda: 0.5):      # and a hand on another window ends it
        b._rested(time.monotonic())
    b._live = False
    assert not b.isVisible()


def test_asked_for_by_voice():
    b = _open(auto=False)
    b.settle(asked=True)
    b.used("holo_display")
    b.heard("ai", "There you go.")
    b.source["state"] = "SPEAKING"
    _run(b, 1)
    assert b.calm                                           # his own answer doesn't wake it
    b._deaf_until = 0
    _run(b, 0.1)
    assert not b.calm
    b.settle(asked=True)
    b.present([{"id": "a", "kind": "image", "title": "A", "image": b"", "cues": [], "say": "", "more": ""}])
    assert not b.calm and b._mode == "image"
    b.close()


def test_only_when_it_is_on():
    b = _open(auto=False)
    b._live, b._talk_at = True, 0.0
    now = 1000.0
    for on, idle, calm in ((False, 5000, False), (True, None, False), (True, 299, False), (True, 301, True)):
        with mock.patch.object(room, "idle", lambda i=idle: i), mock.patch.object(room, "settings", lambda o=on: {"on": o, "minutes": 5, "dim": room.DIM}):
            b._rested(now)
        assert b.calm == calm, (on, idle)
    b._live = False
    b.close()


def test_a_question_wakes_it():
    b = _open()
    b.set_alert("Delete 14 files")
    assert not b.calm
    b.close()


def test_few_frames():
    b = _open()
    _run(b, 1)
    t = time.monotonic() + 100
    b._slow_at = t + 999
    day = big._count(b, 5, t)
    b._dim = 0.6
    night = big._count(b, 5, t + 5)
    assert 18 <= day <= 27 and night == 0, (day, night)
    b.close()


def test_it_paints_and_moves():
    for w, h in ((1920, 1080), (3840, 2160), (1080, 1920), (800, 600), (3440, 1440), (400, 300)):
        b = _open(w=w, h=h)
        b.resize(w, h)
        big._picture(b)                                     # delivers the resize
        b._glide = 1.0
        for minute in range(0, 400, 7):                     # wherever it stands, all of it is on the screen
            b._minute = minute
            b._place()
            a, c = b.room.area, b._core_box
            assert a.left() >= 0 and a.right() <= w and a.top() >= 0 and a.bottom() <= h, (w, h, a)
            assert c.left() >= 0 and c.right() <= w and c.top() >= 0 and not c.intersects(a), (w, h, c, a)
        day = big._picture(b)
        b._dim = 0.62
        night = big._picture(b)
        light = [sum(img.pixelColor(x, y).lightness() for x in range(0, w, 7) for y in range(0, h, 7)) for img in (day, night)]
        assert light[0] > 500 and light[1] < light[0] * 0.6, (w, h, light)
        b.close()


def test_long_words_fit():
    v = RoomView()
    v.lines = {"weather": "w" * 200, "time": "10:00", "next": "A very long title " * 12, "in": "in 5 min", "home": ["thing"] * 30}
    v.set_area(big.bs.QRectF(0, 0, 900, 700), 1.0, False)
    now = dt.datetime(2026, 9, 30, 20, 0)
    pm = v._draw(v.key(now), 900, 700, 1.0).toImage()
    assert all(pm.pixelColor(899, y).alpha() == 0 for y in range(700)), "cut off at the edge"


def test_the_feed_reads_little():
    asked = {"events": 0, "engine": 0}
    now = [1_790_000_000.0]                                 # Windows has no local time for 1970

    class Player:
        def __init__(self, send): pass
        def watch(self, who, on): pass
        def close(self): pass
    feed = data.Feed(lambda k, d: None, {"events": ("today", 60, 1800, lambda: asked.__setitem__("events", asked["events"] + 1) or []),
                                         "engine": ("tasks", 2, 60, lambda: asked.__setitem__("engine", asked["engine"] + 1) or [])},
                     player=Player, clock=lambda: now[0])
    feed.calm = True
    run = data._Run(feed)
    for _ in range(600):
        run.turn(now[0])
        for _ in range(100):                                # its reading threads
            if not feed._busy:
                break
            time.sleep(0.001)
        now[0] += 1
    assert asked["engine"] == 0 and 2 <= asked["events"] <= 4, asked


# ── the phone's remote ───────────────────────────────────────────────────────

def test_the_phone_hears_changes_only():
    got = []
    with mock.patch.object(remote, "_listeners", []), mock.patch.object(remote, "_state", dict(remote.CLOSED)):
        remote.listen(got.append)
        b = _open()
        b.changed.connect(remote.tell)
        _run(b, 1)
        assert [g["view"] for g in got] == ["room"] and got[0]["type"] == "big_state", got
        b.present([{"id": x, "kind": "image", "title": x, "image": b"", "cues": [], "say": "", "more": ""} for x in "ab"])
        _run(b, 0.2)
        b.turn_to(1)
        _run(b, 0.2)
        assert [(g["view"], g["index"], g["count"], g["title"]) for g in got[1:]] == [("show", 0, 2, "a"), ("show", 1, 2, "b")], got
        b.close()
        remote.tell(None)
        remote.tell(None)
        assert got[-1]["up"] is False and len(got) == 4


def test_a_picture_from_the_phone():
    from PIL import Image
    raw = io.BytesIO()
    Image.new("RGB", (900, 600), (200, 10, 10)).save(raw, "JPEG")
    sent = []

    class Sig:
        def emit(self, command, target, box):
            sent.append((command, box))
            box["msg"] = "it is on the big screen"
            box["done"].set()

    class Win:
        _display_sig = Sig()
        def _big_command(self): pass
    with mock.patch.object(remote, "_window", lambda: Win()):
        assert remote.picture(raw.getvalue()) == "" and sent[0][0] == "big_present"
        scene = sent[0][1]["scenes"][0]
        assert scene["kind"] == "image" and scene["title"] == "From your phone" and scene["image"][:2] == b"\xff\xd8"
        assert "picture" in remote.picture(b"%!PS nonsense") and "picture" in remote.picture(b"") and len(sent) == 1
        assert remote.press("next") and sent[1][0] == "big_remote" and remote.press("rm -rf") == "unknown key" and len(sent) == 2
    with mock.patch.object(remote, "_window", lambda: None):
        assert "no screen" in remote.picture(raw.getvalue()) and "no screen" in remote.press("open")


def test_put_my_last_photo_up():
    import tempfile
    from pathlib import Path

    from PIL import Image

    from core import bigscreen_pictures as bp
    from core import phone_files
    from plugins import phone_control
    with tempfile.TemporaryDirectory() as td, mock.patch.object(phone_files, "_got", []):
        new = Path(td) / "IMG_1.jpg"

        def phone(action, args, timeout):
            assert action == "photo_files" and args == {"count": 1}
            Image.new("RGB", (900, 600), (10, 200, 10)).save(new)
            phone_files._got.append({"path": str(new), "name": new.name, "size": 1, "at": time.time()})
            return {"ok": True, "text": "1 photo is on its way"}
        with mock.patch.object(phone_control, "phone_info", lambda: None):
            assert "isn't linked" in bp.find("phone", "")["error"]
        with mock.patch.object(phone_control, "phone_info", lambda: {"name": "p", "abilities": ["photo_files"]}):
            with mock.patch.object(phone_control, "phone", lambda *a: {"ok": False, "text": "Allow Photos first"}):
                assert bp.find("phone", "")["error"] == "Allow Photos first"
            with mock.patch.object(phone_control, "phone", phone):
                assert bp.find("phone", "")["scene"]["title"] == "From your phone"
        with mock.patch.object(phone_control, "phone_info", side_effect=AssertionError):
            assert "scene" in bp.find("phone", "")          # the one that just arrived; the phone isn't asked


def test_over_the_link():
    """The real server, and a stand-in for the phone app."""
    import asyncio
    import json

    from plugins._tests_phone_files import Phone, _with_server
    pressed, pictures = [], []

    async def body(d, port, _root, _a):
        import requests

        def post(raw, token="me"):
            r = requests.post(f"http://127.0.0.1:{port}/api/big-screen", data=raw, headers={"Authorization": f"Bearer {token}"}, timeout=10)
            return r.status_code, r.json().get("error", "")
        assert (await asyncio.to_thread(post, b"abc", "nobody"))[0] == 401 and not pictures
        assert await asyncio.to_thread(post, b"abc") == (200, "") and pictures == [b"abc"]
        assert await asyncio.to_thread(post, b"no") == (409, "not a picture")
        assert (await asyncio.to_thread(post, b"x" * 2000))[0] == 413 and len(pictures) == 2
        async with Phone(port) as p:
            states = lambda: [m for m in p.got if m["type"] == "big_state"]
            await asyncio.to_thread(remote.tell, {"up": True, "view": "core"})
            await p.ws.send(json.dumps({"type": "big_watch", "on": True}))
            await p.until(lambda: len(states()) == 1)
            assert states()[0]["view"] == "core"
            await asyncio.to_thread(remote.tell, {"up": True, "view": "room"})
            await p.until(lambda: len(states()) == 2)
            await p.ws.send(json.dumps({"type": "big_key", "key": "next"}))
            await p.until(lambda: pressed == ["next"])
            await p.ws.send(json.dumps({"type": "big_watch", "on": False}))
            await p.until(lambda: not d._big_watchers)
            await asyncio.to_thread(remote.tell, None)
            await asyncio.sleep(0.2)
            assert len(states()) == 2
            await p.ws.send(json.dumps({"type": "big_watch", "on": True}))
            await p.until(lambda: d._big_watchers)
        end = time.monotonic() + 5
        while d._big_watchers and time.monotonic() < end:
            await asyncio.sleep(0.02)
        assert not d._big_watchers
    with mock.patch.object(remote, "_listeners", []), mock.patch.object(remote, "_state", dict(remote.CLOSED)), \
            mock.patch.object(remote, "MAX_BYTES", 1000), mock.patch.object(remote, "press", lambda k: pressed.append(k) or "done"), \
            mock.patch.object(remote, "picture", lambda raw: pictures.append(raw) or ("not a picture" if raw == b"no" else "")):
        _with_server(body)


def test_the_main_window():
    from types import SimpleNamespace as NS

    from core import presence
    from gui.window import MainWindow
    from plugins import holo_display
    cfg = {"on": False, "minutes": 5, "dim": room.DIM}
    idle, busy, held = [None], [""], []
    with mock.patch.object(data, "Feed", lambda on: NS(start=lambda: None, stop=lambda: None, refresh=lambda k="": None, calm=False)), \
            mock.patch.object(data, "settings", lambda: {"screen": "auto", "motion": "auto", "last": None}), \
            mock.patch.object(room, "settings", lambda: dict(cfg)), mock.patch.object(room, "idle", lambda: idle[0]), \
            mock.patch.object(room, "busy", lambda: busy[0]), mock.patch.object(room, "hold", held.append), \
            mock.patch.object(room, "save", lambda on, m=None: cfg.update(on=on, minutes=m or cfg["minutes"]) or dict(cfg)), \
            mock.patch.object(presence, "_speech_idle", lambda: 1e9), mock.patch.object(remote, "_state", dict(remote.CLOSED)):
        win = MainWindow("")
        ui = NS(_win=win)
        say = lambda **p: str(holo_display.run(p, ui))
        win._room_tmr.stop()

        def tick(seconds, why=""):
            idle[0], busy[0] = seconds, why
            win._room_tick()
            return win._big_up()
        assert not tick(9999)                                       # off until asked for
        assert "Windows only" in say(action="room_auto", on=True) or "minutes=5" in say(action="room_auto", on=True)
        assert cfg["on"] and "minutes" in say(action="room_auto")
        assert not tick(None) and not tick(200) and held[-1] is True and not tick(9999, "on a call") and held[-1] is False
        win._apply_state("SPEAKING")
        assert not tick(9999)
        win._apply_state("LISTENING")
        looks = iter(["", "a video is playing"])
        with mock.patch.object(room, "busy", lambda: next(looks)):
            idle[0] = 301
            win._room_tick()
            assert not win._big_up() and held[-1] is False          # it began after the monitor was held on
        assert tick(301) and win._big.calm and win._big.auto and held[-1] is True
        win._big.keyPressEvent(KEY)
        assert not win._big_up() and not tick(9999)                 # closed: not again until somebody was here
        assert not tick(1) and tick(301)
        win._big.close()
        # the voice and the phone
        assert "room display is up" in say(action="room") and win._big.calm and not win._big.auto
        win._big.close()
        press = lambda key: win._big_command("big_remote", key)
        press("room")
        assert win._big.calm
        press("open")
        assert win._big_up() and not win._big.calm and press("next") == "nothing is being shown" and press("stop") == "nothing to stop"
        win._big.present([{"id": x, "kind": "image", "title": x, "image": b"", "cues": [], "say": "", "more": ""} for x in "ab"])
        with mock.patch("core.addons.say"):
            press("next")
        assert win._big.show_.index == 1
        with mock.patch.object(win, "_do_interrupt") as hush:
            win._apply_state("SPEAKING")
            press("stop")
            assert hush.called and win._big.show_.active            # him first, the picture stays
            win._apply_state("LISTENING")
            press("stop")
        assert not win._big.show_.active
        press("close")
        assert not win._big_up() and remote.state()["up"] is False
        win._toggle_room_display()
        assert not cfg["on"]

def test_windows_answers():
    """The real questions to Windows: they run on GitHub's Windows machine and must at least answer."""
    if sys.platform != "win32":
        return
    import ctypes

    from core import keepawake, presence
    assert room.idle() >= 0 and isinstance(room._locked(), bool)
    power = ctypes.windll.kernel32.SetThreadExecutionState
    power.restype = ctypes.c_uint
    before = room._video()
    with mock.patch.object(keepawake, "on_mains", lambda: True), mock.patch.object(presence, "full_screen", lambda: False), \
            mock.patch.object(presence, "mic_in_use_by", lambda: ""), mock.patch.object(room, "_locked", lambda: False), \
            mock.patch.object(room, "_held", False):
        assert room.busy() == ("a video is playing" if before else "")
        room.hold(True)
        assert room._video() and room.busy() == ""              # ours, not a video
        room.hold(False)
        assert room._video() == before
        assert power(0x80000002) and room.busy() == "a video is playing"
        power(0x80000000)


def main() -> int:
    passed = failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                passed += 1
            except Exception as e:
                failed += 1
                print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
