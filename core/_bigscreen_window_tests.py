"""The big screen's window (gui/bigscreen.py) and its voice commands:  python -m core._bigscreen_window_tests"""
from __future__ import annotations

import os
import sys
import time
from types import SimpleNamespace as NS
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QImage, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication

from core import bigscreen as data
from gui import bigscreen as bs

APP = QApplication.instance() or QApplication([])


def _screen(live=False, w=1920, h=1080, **src):
    source = {"state": "LISTENING", "muted": False, "level": 0.0, **src}
    b = bs.BigScreen(lambda: source, "J.A.R.V.I.S", live=live)
    b.source = source
    b.resize(w, h)
    return b


def _picture(b) -> QImage:
    img = QImage(b.width(), b.height(), QImage.Format.Format_RGB32)
    b.render(img, QPoint(0, 0))
    return img


def _count(b, seconds, start, fps=60):
    """Repaints of the core while `seconds` pass."""
    n, core = [0], b._core_box.toAlignedRect()

    def update(r=None):
        rect = r.boundingRect() if hasattr(r, "boundingRect") else r
        n[0] += rect is None or rect.contains(core)
    with mock.patch.object(b, "update", update):
        for i in range(int(seconds * fps)):
            b.advance(1 / fps, start + i / fps)
    return n[0]


def test_which_monitor():
    two = [{"name": "DELL U2723", "x": 0, "y": 0, "primary": True}, {"name": "LG TV", "x": 1920, "y": 0, "primary": False}]
    left = [{"name": "A", "x": 0, "y": 0, "primary": True}, {"name": "B", "x": -1920, "y": 0, "primary": False},
            {"name": "C", "x": 1920, "y": 0, "primary": False}]
    one = two[:1]
    for screens, want, saved, busy, right in (
            (two, "", "", 0, 1), (two, "", "", 1, 0),                      # the one you're not using
            (two, "", "LG TV", 1, 1), (two, "", "DELL U2723", 0, 0),       # the one you chose before
            (two, "", "Unplugged", 0, 1), (one, "", "LG TV", 0, 0),
            (two, "second", "", 1, 1), (two, "the other monitor", "", 1, 0), (two, "my main screen", "", 0, 0),
            (two, "this", "", 1, 1), (two, "right", "", 0, 1), (two, "left", "", 1, 0), (two, "tv", "", 0, 1),
            (two, "top", "", 0, None), (two, "third", "", 0, None), (two, "projector", "", 0, None),
            (one, "second", "", 0, None), (one, "other", "", 0, None), (one, "left", "", 0, None),
            (left, "left", "", 0, 1), (left, "second", "", 0, 1), (left, "3", "", 0, 2), ([], "", "", 0, None)):
        got = bs.pick_screen(screens, want, saved, busy)
        assert got == right, (want, saved, busy, got, right)


def test_states():
    for args, right in ((("LISTENING", False, False, False), "idle"), (("LISTENING", False, True, False), "listening"),
                        (("THINKING", False, True, True), "thinking"), (("SPEAKING", True, False, False), "speaking"),
                        (("LISTENING", True, True, False), "muted"), (("LISTENING", False, True, True), "offline"),
                        (("SLEEPING", False, False, False), "sleeping"), (("INITIALISING", False, False, False), "idle"),
                        ((None, False, False, False), "idle")):
        assert bs.core_state(*args) == right, (args, right)
        assert right in bs.STATE_WORD and right in bs.STATE_COL


def test_quiet_means_few_frames():
    b = _screen()
    t = time.monotonic() + 10
    b._opened_at = t - 10
    _count(b, 2, t)
    resting = _count(b, 2, t + 2)
    b._away = 300
    gone = _count(b, 5, t + 4)
    b._away = 3000
    night = _count(b, 5, t + 9)
    b.source.update(state="SPEAKING", level=0.6)
    speaking = _count(b, 2, t + 14)
    assert 20 <= resting <= 34 and 15 <= gone <= 27 and night <= 6 and 50 <= speaking <= 64, (resting, gone, night, speaking)
    assert b._away == 0.0                                       # talking to Jarvis is being here


def test_one_processor_core():
    """numpy hands big matrix products to every core and its threads spin while they wait: once 3 cores for this."""
    b = _screen()
    img = QImage(1920, 1080, QImage.Format.Format_RGB32)
    p = bs.QPainter(img)
    cpu, wall = time.process_time(), time.perf_counter()
    for i in range(60):
        b.core.step(1 / 30, "speaking", 0.5)
        b.core.paint(p, 960, 500, 270)
    cpu, wall = time.process_time() - cpu, time.perf_counter() - wall
    p.end()
    assert cpu < wall * 1.5 + 0.1, (cpu, wall)


def test_reduced_motion_stands_still():
    b = _screen()
    b.set_reduced(True)
    t = time.monotonic() + 10
    b._opened_at = t - 10
    _count(b, 5, t)
    assert _count(b, 3, t + 5) == 0
    b.source["state"] = "THINKING"
    assert _count(b, 3, t + 8) > 0                              # a new state still shows
    assert _count(b, 3, t + 11) == 0


def test_talk_brings_a_panel():
    b = _screen()
    for k, d in data.demo().items():
        b.set_data(k, d)
    b.director.dismiss("")
    t = time.monotonic()
    b.advance(0.02, t)
    empty = _picture(b)
    b.heard("you", "what's on my")
    b.heard("you", "calendar?")
    b.heard("ai", "You have <b>one</b> meeting.")
    assert b.panels() == ["today"], b.panels()
    for i in range(60):
        b.advance(1 / 30, t + 1 + i / 30)
    shown = _picture(b)
    x, y = 1900 - 200, 500
    assert empty.pixel(x, y) != shown.pixel(x, y) or empty != shown
    spot = next(QPointF(px, py) for px in range(1300, 1900, 20) for py in range(120, 1000, 20)
                if b.deck.hit(QPointF(px, py)) == "today")
    b.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, spot, Qt.MouseButton.LeftButton,
                                  Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert b.panels() == []


def test_words():
    b = _screen()
    real, still = time.monotonic, time.monotonic()
    time.monotonic = lambda: still          # Windows' clock can stand still between two of these
    try:
        _say_words(b)
    finally:
        time.monotonic = real
    f = bs.px_font(29)
    lines = b._tail("one two three " * 40 + "x" * 900 + " end", f, 400, 2)
    assert len(lines) == 2 and lines[-1].endswith("end")
    assert all(bs.QFontMetricsF(f).horizontalAdvance(x) <= 400 for x in lines)


def _say_words(b):
    b.heard("you", "how hot")
    b.heard("you", "is it?")
    b.heard("ai", "It is 25")
    b.heard("ai", "degrees.")
    assert b._said == {"you": "how hot is it?", "ai": "It is 25 degrees."}, b._said
    b.heard("you", "thanks")
    assert b._said == {"you": "thanks", "ai": ""}, b._said      # a new question clears the last answer


def test_every_size_paints():
    for w, h in ((1920, 1080), (3840, 2160), (1280, 720), (1080, 1920), (3440, 1440), (400, 300)):
        b = _screen(w=w, h=h)
        b.set_alert("Delete 14 files <in> Downloads")
        b.heard("ai", "Good evening. " * 30)
        t = time.monotonic()
        for i in range(3):
            b.advance(0.03, t + i / 20)
        _picture(b)
        r = b._core_box
        assert r.left() >= 0 and r.right() <= w and r.top() >= 0 and r.bottom() <= h, (w, h, r)
        assert b._words_box.bottom() <= h and not b._words_box.intersects(r.adjusted(0, 0, 0, -1)), (w, h)


def test_it_leaves_with_its_monitor():
    b = _screen()
    gone = []
    b.closed.connect(lambda: gone.append(1))
    screen = APP.primaryScreen()
    b.open_on(screen)
    assert b.isVisible() and b._tmr.isActive()
    assert b.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)         # typing elsewhere goes on
    assert not b.windowFlags() & Qt.WindowType.WindowStaysOnTopHint == Qt.WindowType.WindowStaysOnTopHint
    APP.screenRemoved.emit(screen)
    assert not b.isVisible() and not b._tmr.isActive() and gone == [1]
    b.open_on(screen, active=True)
    b.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert not b.isVisible() and gone == [1, 1]


def test_esc_stops_him_first():
    b, stopped = _screen(state="SPEAKING"), []
    b.stop_talking.connect(lambda: stopped.append(1))
    b.open_on(APP.primaryScreen())
    b.advance(0.02, time.monotonic())
    b.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    assert stopped == [1] and b.isVisible()
    b.close()


def test_data_only_while_open():
    calls = []

    class Feed:
        def __init__(self, on_data):
            self.on_data = on_data

        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")
    with mock.patch.object(data, "Feed", Feed), mock.patch.object(data, "reduced_motion", lambda: False):
        b = _screen(live=True)
        assert calls == []
        b.open_on(APP.primaryScreen())
        b.feed.on_data("music", data.demo()["music"])
        assert b.panels() == ["music"], b.panels()              # a new song
        b.close()
        b.feed.on_data("music", {**data.demo()["music"], "title": "Another"})
        assert b.panels() == [] and calls == ["start", "stop"], (b.panels(), calls)


def test_detail_follows_the_pc():
    b = _screen()
    b._frame_ms = 25.0
    b._look_around(time.monotonic() + 10)
    assert b.core.quality == 1
    b._frame_ms = 3.0
    b._look_around(time.monotonic() + 30)
    assert b.core.quality == 1                                  # not straight back up
    b._look_around(time.monotonic() + 300)
    assert b.core.quality == 2


def test_the_main_window():
    """The real window, driven as the voice tool drives it."""
    from core import presence
    from gui.window import MainWindow
    from plugins import holo_display
    saved = {}
    with mock.patch.object(data, "Feed", lambda on: NS(start=lambda: None, stop=lambda: None, refresh=lambda k: None)), \
            mock.patch.object(data, "reduced_motion", lambda: False), \
            mock.patch.object(data, "settings", lambda: {"screen": "auto", "motion": "auto", "last": None}), \
            mock.patch.object(data, "save_setting", saved.__setitem__):
        win = MainWindow("")
        ui = NS(_win=win)

        def say(**p):
            return str(holo_display.run(p, ui))
        assert "no big screen is open" in say(action="close")
        assert "up" in say() and win._big_up() and presence.big_screen_up and win.hud.big_screen
        assert "no monitor called second" in say(monitor="second") and not saved
        say(panel="tasks")
        assert win._big.panels() == ["tasks"]
        win._caption_sig.emit("ai", "Your first meeting is at nine")
        assert "today" in win._big.panels()
        win._context_sig.emit("aircon", "tool")
        assert "home" in win._big.panels()
        say(action="hide_panel", panel="tasks")
        assert "tasks" not in win._big.panels()
        win._show_confirm_banner("Delete 3 files", "")
        assert win._big._alert == "Delete 3 files"
        win._hide_confirm_banner()
        assert win._big._alert == ""
        win._apply_state("SPEAKING")
        win._big.advance(0.02, time.monotonic())
        assert win._big.state == "speaking"
        assert "closed" in say(action="close") and not win._big_up()
        assert not presence.big_screen_up and win.hud.big_screen == ""
        assert "no panel called" in say(panel="weather")
        win._toggle_big_screen()
        assert win._big_up()
        win._toggle_big_screen()
        assert not win._big_up()
        assert "no window" in str(holo_display.run({}, NS()))


def test_settings_stay_on_this_pc():
    from plugins import device_sync
    assert device_sync._is_per_machine(("plugin_config", "big_screen", "screen"))


def _main() -> int:
    failed = 0
    found = [(n, f) for n, f in globals().items() if n.startswith("test_")]
    for name, fn in found:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception as e:
            failed += 1
            import traceback
            traceback.print_exc()
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
    print(f"{len(found) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    code = _main()
    sys.stdout.flush()
    os._exit(code)              # the main window's helper threads don't end by themselves
