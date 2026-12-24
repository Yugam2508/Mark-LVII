"""gui/bigscreen.py — the big screen: Jarvis across a whole monitor.

    "Show me the big screen", Ctrl+Shift+B, Ctrl+K → "Big screen", or the tray menu

A living core (gui/bigscreen_core.py) in the middle reacts to listening, thinking and speaking. Panels for
today, home, tasks, research and music (gui/bigscreen_panels.py) slide in beside it when they are useful or
talked about, and leave again. core/bigscreen.py decides which, and gathers what they show.

It opens only when asked, on the monitor you are not using when there is one, and it is an ordinary window:
anything you click comes in front of it. If its monitor is unplugged it closes instead of landing on your work.
Esc stops Jarvis talking, or closes the screen when he is quiet. Click a panel to send it away.

"Brief me on the big screen" and "show me ..." put full-size scenes up (gui/bigscreen_stage.py); the core moves aside for
them, and core/bigscreen_present.py keeps them in step with his voice. Left and Right go through them by hand.

When nobody has been there for a while it can settle into a calm room display (core/room_display.py, gui/bigscreen_room.py).
Words wake it; a touch wakes it too, or closes it when it had opened by itself.

Drawing is software QPainter. Only what changed is repainted, the frame rate follows what is happening, the
detail follows how fast this PC draws, and nothing at all is drawn while other windows cover it.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import sys
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen, QPixmap, QRadialGradient, QRegion
from PyQt6.QtWidgets import QApplication, QWidget

from core import bigscreen as data
from core import room_display
from core.bigscreen_present import PRIVATE_TOOLS, Lag, Presenter
from gui.bigscreen_core import LivingCore
from gui.bigscreen_panels import Deck
from gui.bigscreen_room import RoomView, drift
from gui.bigscreen_stage import Stage
from gui.style import blend, px_font, with_alpha
from gui.theme import C

KINDS = data.KINDS
STATE_WORD = {"idle": "STANDING BY", "listening": "LISTENING", "thinking": "THINKING", "speaking": "SPEAKING",
              "muted": "MICROPHONE OFF", "sleeping": "ASLEEP", "offline": "NO CONNECTION"}
STATE_COL = {"idle": "TEXT_MED", "listening": "GREEN", "thinking": "ACC2", "speaking": "PRI", "muted": "MUTED_C",
             "sleeping": "TEXT_DIM", "offline": "TEXT_DIM"}
GLIDE_S = 0.7                     # the core moving aside for a scene, and back
ROOM_GAP = 0.2                    # seconds between frames of the small core in the room display
SLOW_MS, FAST_MS = 13.0, 5.0      # a frame slower than this loses detail, one faster may get it back


# ── which monitor ────────────────────────────────────────────────────────────

def pick_screen(screens: list[dict], want: str = "", saved: str = "", busy: int = 0) -> int | None:
    """Index of the monitor to use, or None when the one asked for doesn't exist.

    screens: [{"name", "x", "y", "primary"}]; want: what the user said ("second", "left", "main", "2", a name);
    saved: the name of the monitor chosen last time; busy: the one the user is working on."""
    if not screens:
        return None
    want = want.strip().lower()
    for noise in ("the ", "my ", " monitor", " screen", " display"):
        want = want.replace(noise, "") if noise[0] == " " else want.removeprefix(noise)
    order = sorted(range(len(screens)), key=lambda i: (not screens[i].get("primary"), screens[i]["x"], screens[i]["y"]))
    main = order[0]
    others = [i for i in order if i != busy]
    if want in ("this", "this one", "here", "current"):
        return busy
    if want in ("main", "primary", "first", "1", "one"):
        return main
    if want in ("other", "another"):
        return others[0] if others else None
    number = {"second": 1, "2": 1, "two": 1, "secondary": 1, "third": 2, "3": 2, "three": 2}.get(want)
    if number is not None:
        return order[number] if number < len(order) else None
    if want in ("left", "right", "top", "upper", "bottom", "lower"):
        if len(screens) < 2:
            return None
        axis = "x" if want in ("left", "right") else "y"
        far = (min if want in ("left", "top", "upper") else max)(range(len(screens)), key=lambda i: screens[i][axis])
        return far if len({s[axis] for s in screens}) > 1 else None
    if want and want != "auto":
        return next((i for i in order if want in screens[i]["name"].lower()), None)
    if saved and saved != "auto":
        for i in order:
            if screens[i]["name"] == saved:
                return i
    return others[0] if others else main


def core_state(state: str, muted: bool, sound: bool, down: bool) -> str:
    """The app's state as the core shows it. "LISTENING" is also how it waits all day, so without sound it rests."""
    s = (state or "").upper()
    if s == "SPEAKING":
        return "speaking"
    if s in ("THINKING", "PROCESSING"):
        return "thinking"
    if muted or s == "MUTED":
        return "muted"
    if down:
        return "offline"
    if s in ("SLEEPING", "STANDBY"):
        return "sleeping"
    return "listening" if sound else "idle"


def frame_gap(state: str, moving: bool, away: float) -> float:
    """Seconds between frames of the core. `away`: how long nobody has used this PC or talked to Jarvis."""
    if state in ("speaking", "thinking", "listening"):
        return 1 / 30
    if away > 600:
        return 1.0
    if away > 120:
        return 0.2
    return 1 / 30 if moving else 1 / 15


class BigScreen(QWidget):
    """`source()` returns {"state", "muted", "level", "ahead"}; ahead is how many seconds of speech are queued. `live=False` leaves the data to the caller (tests, pictures)."""

    closed = pyqtSignal()
    stop_talking = pyqtSignal()
    toggle_mute = pyqtSignal()
    open_window = pyqtSignal()
    scene_picked = pyqtSignal()        # by hand: he should talk about the one that is up now
    changed = pyqtSignal(object)       # what is up now, for the phone (core/bigscreen_remote.py)
    _data_sig = pyqtSignal(str, object)

    def __init__(self, source, name: str = "JARVIS", live: bool = True):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(f"{name} — big screen")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)    # Jarvis can quit while this is up
        self.setMouseTracking(True)
        self._source = source
        self._name = (name or "JARVIS").replace(".", "").upper()[:16]
        self._live = live
        self.reduced = data.reduced_motion() if live else False
        self.core = LivingCore(self.reduced)
        self.deck = Deck(self.reduced)
        self.deck.arrived = self._arrived
        self.director = data.Director()
        self.show_ = Presenter()
        self.stage = Stage(self.reduced)
        self._lag = Lag()
        self._shown = 0                            # which version of the show is on the stage
        self._mode = ""                            # "", "scene", "image": where the core and the words are
        self._places: dict[str, tuple] = {}
        self._glide = 1.0
        self._glide_from = (0.0, 0.0, 1.0)
        self._hush = 0                             # 1: he is about to read private messages out, 2: he is; no words on the wall
        self._run = 0                              # which opening this is
        self.room = RoomView()
        self.calm = False                          # the room display is up
        self.auto = False                          # it opened by itself, so a touch closes it
        self._rest = False                         # it goes back to the room display soon after a talk
        self._talk_at = time.monotonic()           # words, or a hand on this window; mere sound doesn't count
        self._calm_at = self._today_at = -1e9
        self._dim = 0.0
        self._minute = 0
        self._hand = None                          # where the mouse was when it settled
        self._told = None
        self.feed = None
        self._data_sig.connect(self._on_data)

        self.state = "idle"
        self._alert = ""
        self._said = {"you": "", "ai": ""}
        self._said_at = {"you": -1e9, "ai": -1e9}
        self._spoke = ""                 # who spoke last; Windows' clock is too coarse to tell by the times
        self._sound_at = -1e9
        self._active_at = self._opened_at = self._last = self._core_at = time.monotonic()
        self._wanted_at = self._slow_at = -1e9
        self._down = self._covered = False
        self._away = 0.0
        self._frame_ms = 0.0
        self._quality_at = 0.0
        self._quality_floor_until = 0.0
        self._mouse_at = time.monotonic()
        self._back: QPixmap | None = None
        self._back_key = None
        self._texts: dict[str, tuple] = {}
        self._home_screen = None
        self._tmr = QTimer(self)
        self._tmr.setTimerType(Qt.TimerType.PreciseTimer)
        self._tmr.timeout.connect(self._tick)
        self._measure()

    # ── opening and closing ──────────────────────────────────────────────────

    def open_on(self, screen, active: bool = False, auto: bool = False) -> None:
        """Fill `screen`. `active` takes the keyboard too; otherwise whatever the user is typing in keeps it.
        `auto`: nobody asked, the PC is idle; it starts as the room display."""
        if auto and not self.isVisible():
            self.auto = True
            self.settle()
        elif not auto:
            self._mine()
        self._home_screen = screen
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not active)
        if self.isVisible():
            self.showNormal()
        self.setGeometry(screen.geometry())
        self.winId()
        if self.windowHandle() is not None:
            self.windowHandle().setScreen(screen)
        self.showFullScreen()
        self.raise_()
        self._to_front()
        if active:
            self.activateWindow()

    def _to_front(self) -> None:
        """Windows puts a window opened from the background behind the one in use. Above all for a moment, then an ordinary one again."""
        if sys.platform != "win32" or QApplication.platformName() != "windows":
            return
        try:
            import ctypes
            from ctypes import wintypes
            put = ctypes.windll.user32.SetWindowPos
            put.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
            for where in (-1, -2):                               # HWND_TOPMOST, HWND_NOTOPMOST; not moved, sized or activated
                put(int(self.winId()), where, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception as e:
            print(f"[BigScreen] to the front: {type(e).__name__}: {e}")

    def showEvent(self, e):
        super().showEvent(e)
        now = time.monotonic()
        if e.spontaneous() or self._tmr.isActive():
            return
        self._opened_at = self._last = self._core_at = self._mouse_at = self._active_at = self._talk_at = now
        app = QApplication.instance()
        app.screenRemoved.connect(self._screen_gone)
        self._run += 1
        if self._live:
            if self.feed is None:
                self.feed = data.Feed(self._send_data)
            self.feed.calm = self.calm
            self.feed.start()
        self._tmr.start(33)

    def hideEvent(self, e):
        super().hideEvent(e)
        if e.spontaneous() or not self._tmr.isActive():
            return
        self._tmr.stop()
        self._run += 1
        if self.feed is not None:
            self.feed.stop()
        try:
            QApplication.instance().screenRemoved.disconnect(self._screen_gone)
        except (TypeError, RuntimeError):
            pass
        self.unsetCursor()
        self.director.dismiss("")
        self.deck.set_wanted([])
        self.calm = self.auto = self._rest = False
        self.end_show()
        self._mode, self._glide = "", 1.0
        self._lag.clear()
        self._measure()
        self.closed.emit()

    def _screen_gone(self, screen) -> None:
        if screen is self._home_screen:
            self.close()

    # ── the room display ─────────────────────────────────────────────────────

    def _mine(self) -> None:
        """The user is here and wants the full screen: it is no longer the one that came by itself."""
        self.auto = self._rest = False
        self.wake()

    def settle(self, asked: bool = False) -> None:
        """`asked`: he is about to say that he did, which must not wake it again."""
        self._rest = True
        self._deaf_until = time.monotonic() + (10.0 if asked else 0.0)
        if self.calm:
            return
        self.calm, self._calm_at, self._hand = True, time.monotonic(), None
        self._minute = 0
        self.end_show()
        self._set_mode("room")
        self._room_step(self._calm_at)
        if self.feed is not None:
            self.feed.calm = True

    def wake(self, sure: bool = True) -> None:
        """Back to the full screen. It settles again when the talk is over, unless somebody touched it."""
        if self.calm and not sure and time.monotonic() < self._deaf_until:
            return
        self._talk_at = time.monotonic()
        if not self.calm:
            return
        self.calm = False
        if self.feed is not None:
            self.feed.calm = False
            self.feed.refresh()
        if self._mode == "room":
            self._set_mode("")

    def resting(self) -> bool:
        """The room display is up and can be seen, or will be again in a minute."""
        return (self.calm or self._rest) and not self._covered

    def touched(self) -> None:
        """A hand on the keyboard, the mouse or this window while the room display is (or was just) up."""
        if self.auto and not self.show_.active:
            self.close()
        else:
            self._mine()

    def _rested(self, now: float) -> None:
        """Once a second: go in or out."""
        if not self._live:
            return
        idle = room_display.idle()
        if self.auto and idle is not None and idle < 2:
            self.touched()
        elif not self.calm and not self.show_.active and not self._alert and self.state not in ("speaking", "thinking"):
            quiet = now - self._talk_at
            if self._rest:
                if quiet > room_display.AGAIN_S:
                    self.settle()
            elif quiet > 60 and idle is not None and idle > 60:
                cfg = room_display.settings()
                if cfg["on"] and min(idle, quiet) >= cfg["minutes"] * 60:
                    self.settle()

    def _room_step(self, now: float) -> None:
        """What the room display says, and how bright."""
        if not (self.calm or self._rest):
            if self._dim:
                self._dim = 0.0
                self.update()
            return
        clock = dt.datetime.now()
        night = room_display.dimmed(clock, room_display.settings()["dim"]) if self._live else self._night
        dim = (0.62 if self.calm else 0.3) if night and (self.calm or self._rest) else 0.0
        self.room.lines = room_display.lines(self._today, self._home, now - self._today_at)
        key, minute = (self.room.key(clock), dim), int(clock.timestamp() // 60)
        if key != self._room_key or minute != self._minute:
            self._room_key, self._dim, self._minute = key, dim, minute
            if self._mode == "room" and self._glide >= 1.0:
                self._place()
            self.update()

    _deaf_until = -1e9
    _night = False                                       # for tests and pictures
    _room_key = None
    _today = _home = None

    # ── what Jarvis tells it (GUI thread) ────────────────────────────────────

    def heard(self, who: str, text: str) -> None:
        """His words come seconds ahead of his voice; they wait here until he says them."""
        text = " ".join(str(text).split())
        if not text:
            return
        self.wake(sure=False)
        if who == "you":
            self._hush = self._hush % 2                           # until the next question
            self.show_.heard_user(time.monotonic())
            self._say("you", text)
        else:
            for t in self._lag.add(text, float((self._source() or {}).get("ahead") or 0.0)):
                self._say("ai", t)

    def _say(self, who: str, text: str) -> None:
        now = time.monotonic()
        if who == "ai":
            self.show_.heard(text)
            if self._hush:
                self._hush = 2
                text = "Private, not shown here"
                self._said["ai"] = ""
        if who == "you" and self._spoke == "ai":
            self._said["ai"], self._said["you"] = "", ""       # a new question clears the last answer
        fresh = now - self._said_at[who] < 3.0
        self._spoke = who
        self._said[who] = ((self._said[who] + " " + text) if fresh and self._said[who] else text)[-400:]
        self._said_at[who] = now
        if who == "you":
            self._sound_at = now
        if not self.show_.active:                                # or every part told would leave its panel behind
            self.director.heard(who, text)
        self._wanted_at = -1e9

    def used(self, name: str) -> None:
        """Jarvis is using this tool, or put up a panel with this title."""
        self.wake(sure=False)
        if name in PRIVATE_TOOLS:
            self._hush = 1
        self.director.tool(name)
        self._wanted_at = -1e9
        kind = data.kind_of(name)
        if kind and self.show_.over:                             # on to something else
            self.end_show()
        if kind and self.feed is not None:
            feed, run = self.feed, self._run
            for ms in (1500, 6000):                              # it has only started; read once it has had an effect
                QTimer.singleShot(ms, lambda: feed.refresh(kind) if run == self._run else None)

    def ask(self, kind: str) -> None:
        self.wake()
        self.director.ask(kind)
        self._wanted_at = -1e9

    def dismiss(self, kind: str) -> None:
        self.director.dismiss(kind)
        self._wanted_at = -1e9

    # ── scenes ───────────────────────────────────────────────────────────────

    def present(self, scenes: list[dict], name: str = "") -> None:
        self.wake()
        self.show_.start(scenes, time.monotonic(), name)
        self._lag.clear()
        self._put_up()

    def picture(self, path: str, title: str) -> None:
        """A tool made a chart or a picture while this is open."""
        if not self.show_.active or self.show_.over:
            self.present([{"id": path, "kind": "image", "title": title, "image": path, "cues": [], "say": title, "more": ""}], "picture")

    def end_show(self) -> None:
        self.show_.end()
        self._put_up()

    def turn_to(self, n: int) -> bool:
        """The next scene (1), the one before (-1)."""
        moved = self.show_.step_by(n, time.monotonic())
        self._lag.clear()
        self._put_up()
        return moved

    def show_command(self, what: str) -> dict:
        """next, back, more, go_on, stop_showing, from his tool. What is up afterwards: {"scenes", "index", "moved"}."""
        now, moved = time.monotonic(), True
        if what in ("next", "back"):
            moved = self.turn_to(1 if what == "next" else -1)
        elif what == "more":
            self.show_.stay(now)
        elif what == "go_on":
            self.show_.again(now)
        got = {"scenes": list(self.show_.scenes), "index": self.show_.index, "moved": moved}
        if what == "stop_showing":
            self.end_show()
        self._put_up()
        return got

    def _by_hand(self, n: int) -> None:
        if self.turn_to(n):
            self.scene_picked.emit()

    def _set_mode(self, mode: str) -> None:
        if mode != self._mode:
            if self._glide > 0:                              # two changes at once are one move
                self._was = self._mode
            self._glide_from, self._glide = (self._cx, self._cy, self._r), 1.0 if self.reduced else 0.0
            self._mode = mode
            self._place()
            self._wanted_at = -1e9
            self.update()

    _was = ""

    def _put_up(self) -> None:
        if self._shown == self.show_.version:
            return
        self._shown = self.show_.version
        sc = self.show_.scene()
        self._said["ai"] = re.split(r"(?<=[.!?]) ", self._said["ai"])[-1]         # the last part's words leave with it
        self._set_mode(("room" if self.calm else "") if sc is None
                       else "image" if sc.get("kind") == "image" or self.width() < self.height() else "scene")
        self.stage.set_scene(sc, self.show_.index, len(self.show_.scenes), self.show_.forward)
        self._wanted_at = -1e9
        self.update()

    def set_alert(self, text: str) -> None:
        """Something waits for the user's OK; the buttons are in the main window, which this may be covering."""
        self._alert = " ".join(str(text or "").split())
        if self._alert:
            self.wake()

    def set_data(self, kind: str, d: dict | None) -> None:
        self.deck.set_data(kind, d)
        self.director.update(kind, d)
        self._wanted_at = -1e9
        if kind == "today":
            self._today, self._today_at = d, time.monotonic()
        elif kind == "home":
            self._home = d

    def _send_data(self, kind: str, d) -> None:
        """On the feed's thread."""
        if kind == "today":
            room_display.load_names()
        self._data_sig.emit(kind, d)

    def _on_data(self, kind: str, d) -> None:
        if self.isVisible():
            self.set_data(kind, d)

    def _arrived(self, _kind: str, centre: QPointF) -> None:
        self.core.pulse(math.atan2(centre.y() - self._cy, centre.x() - self._cx))

    def panels(self) -> list[str]:
        return self.director.wanted()

    # ── layout ───────────────────────────────────────────────────────────────

    def _measure(self) -> None:
        W, H = max(320, self.width()), max(320, self.height())
        self._scale = s = max(0.5, min(W, H) / 1080)
        self._m = m = 32 * s
        reach = LivingCore.EXTENT
        top, words = 60 * s, 150 * s
        if W >= H:
            self._r = min((H - top - words) / (2 * reach), W * 0.40 / (2 * reach) if W < H * 1.5 else 1e9)
            self._cx, self._cy = W / 2, top + self._r * reach
        else:                                                    # upright: the panels go below
            self._r = min(W * 0.80, H * 0.42) / (2 * reach)
            self._cx, self._cy = W / 2, 120 * s + self._r * reach
        e = self._r * reach + 2
        box = QRectF(self._cx - e, self._cy - e, 2 * e, 2 * e)
        half = min(W / 2 - m, max(e, 300 * s))
        below = QRectF(self._cx - half, box.bottom() + 4 * s, 2 * half, words - 14 * s)
        keep = box.united(below)                                 # panels stay clear of the core and the words
        self._places = {"": (self._cx, self._cy, self._r, below, QRectF())}
        # Beside a scene the core is a column on the left; for a picture it is a spark in the corner, next to the words.
        foot, head = H - words, 104 * s
        col = W * 0.24
        self._places["scene"] = (m + col / 2, (head + foot) / 2, min(col, foot - head) / (2 * reach),
                                 QRectF(m, foot + 8 * s, W - 2 * m, words - 14 * s),
                                 QRectF(m + col + 40 * s, head, W - 2 * m - col - 40 * s, foot - head))
        spark = min(words + 6 * s, W * 0.2)
        self._places["image"] = (m + spark / 2, H - m / 2 - spark / 2, spark / (2 * reach),
                                 QRectF(m + spark + 8 * s, foot + 8 * s, W - 2 * (m + spark + 8 * s), words - 14 * s),
                                 QRectF(m, head, W - 2 * m, H - m / 2 - spark - 6 * s - head))
        if W >= H:
            wide = W * 0.27                                      # the core on the left, the time and the lines beside it
            self._places["room"] = (W * 0.25, H * 0.5, wide / (2 * reach), QRectF(), QRectF(W * 0.45, H * 0.12, W * 0.48, H * 0.76))
        else:
            wide = min(W * 0.5, H * 0.28)
            self._places["room"] = (W / 2, H * 0.27, wide / (2 * reach), QRectF(), QRectF(W * 0.08, H * 0.42, W * 0.84, H * 0.45))
        self._glide = 1.0
        self.deck.set_area(QRectF(m, 104 * s, W - 2 * m, H - 104 * s - m), keep, s)
        self._clock_box = QRectF(m, 24 * s, min(420 * s, W * 0.45), 72 * s)
        self._state_box = QRectF(W - m - min(420 * s, W * 0.45), 24 * s, min(420 * s, W * 0.45), 72 * s)
        a = min(W - 2 * m, 900 * s)
        self._alert_box = QRectF((W - a) / 2, 18 * s, a, 54 * s)
        self._texts.clear()
        self._back = None
        self._place()

    def _place(self) -> None:
        """Put the core where this mode wants it, or on its way there."""
        cx, cy, r, words, area = self._places[self._mode]
        if self._mode == "room":
            dx, dy = drift(self._minute, self._scale)
            cx, cy = cx + dx, cy + dy
            self.room.set_area(area.translated(dx, dy), self._scale, self.width() < self.height())
        t = self._glide * self._glide * (3 - 2 * self._glide)
        self._cx, self._cy, self._r = (a + (b - a) * t for a, b in zip(self._glide_from, (cx, cy, r)))
        e = self._r * LivingCore.EXTENT + 2
        self._core_box = QRectF(self._cx - e, self._cy - e, 2 * e, 2 * e)
        self._words_box = words
        self._texts.pop("words", None)
        if area.isValid() and self._mode != "room":
            self.stage.set_area(area, self._scale)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._measure()
        self._words(time.monotonic())
        self.update()

    # ── time ─────────────────────────────────────────────────────────────────

    def _tick(self) -> None:
        now = time.monotonic()
        dt, self._last = now - self._last, now
        if now - self._slow_at >= 1.0:
            self._slow_at = now
            self._look_around(now)
        if self._covered:
            self._pace(0.5)
            return
        self.advance(dt, now)

    def advance(self, dt: float, now: float) -> None:
        """One step of everything, marking what must be repainted."""
        src = self._source() or {}
        level = float(src.get("level") or 0.0)
        muted = bool(src.get("muted"))
        app_state = str(src.get("state") or "")
        if level > 0.05 and not muted:
            self._sound_at = now
        self.state = core_state(app_state, muted, now - self._sound_at < 1.2, self._down)
        busy = self.state in ("speaking", "thinking", "listening")
        if busy:
            self._active_at, self._away = now, 0.0
        if self.state in ("speaking", "thinking"):
            self.wake(sure=False)
        if self.calm:                                             # a sound in the room is no reason to move
            busy = False
            if self.state == "listening":
                self.state = "idle"

        speaking = self.state == "speaking"
        for text in self._lag.step(dt, speaking, float(src.get("ahead") or 0.0)):
            self._say("ai", text)
        self.show_.step(now, speaking)
        self._put_up()
        if now - self._wanted_at >= 0.25:
            self._wanted_at = now
            self.deck.set_wanted([] if self.show_.active or self.calm else self.director.wanted())
        moving = self.deck.step(dt)
        moving = self.stage.step(dt) or moving
        region = self.deck.dirty().united(self.stage.dirty())
        if self._glide < 1.0:
            self._glide = min(1.0, self._glide + min(dt, 0.1) / GLIDE_S)
            self._place()
            moving = True
            region = QRegion(self.rect())
        if not region.isEmpty():
            self.update(region)

        entering = now - self._opened_at < 1.2 and not self.reduced
        gap = 1 / 30 if entering else frame_gap(self.state, moving, self._away)
        still = self.calm and self._glide >= 1.0
        if still:
            gap = 1.0 if self._dim else ROOM_GAP
        since = now - self._core_at
        if since >= gap - 0.004:
            self._core_at = now
            if still and self._dim:                               # at night it stands
                pass
            elif self.core.step(min(since, 0.25), self.state, level if busy else 0.0) or entering:
                self.update(self._core_box.toAlignedRect())
            self._words(now)
        music = self.deck.playing()
        self._report()
        wait = min(gap, (1 / 30 if self._glide < 1.0 else 1 / 60) if moving else 1.0, 0.125 if music else 1.0, 0.25)
        self._pace(wait)

    def _report(self) -> None:
        sc = self.show_.scene()
        now = {"up": True, "view": "show" if sc else "room" if self.calm else "core", "index": self.show_.index,
               "count": len(self.show_.scenes), "title": str(sc.get("title") or "")[:120] if sc else "", "speaking": self.state == "speaking"}
        if now != self._told:
            self._told = now
            self.changed.emit(now)

    def _pace(self, seconds: float) -> None:
        ms = max(12, int(seconds * 1000))
        if self._tmr.interval() != ms:
            self._tmr.setInterval(ms)

    def _look_around(self, now: float) -> None:
        """Once a second: is anyone here, can this be seen, does the PC keep up?"""
        self._covered = not self.isVisible() or self.isMinimized() or self._behind_others()
        if self._live:
            try:
                from core import offline, presence
                self._down = offline.is_down()
                self._away = min(presence.idle_seconds(), now - self._active_at)
            except Exception:
                self._away = 0.0
            reduced = data.reduced_motion()
            if reduced != self.reduced:
                self.set_reduced(reduced)
        up = self.isVisible()
        self._rested(now)
        if up and not self.isVisible():                           # a hand elsewhere closed it
            return
        self._room_step(now)
        if (self.calm or now - self._mouse_at > 3.0) and self.cursor().shape() != Qt.CursorShape.BlankCursor and self.underMouse():
            self.setCursor(Qt.CursorShape.BlankCursor)
        # Detail follows the real cost of a frame. After losing some, wait before trying more again.
        q = self.core.quality
        if self._frame_ms and not self.calm and now - self._quality_at > 4:
            if self._frame_ms > SLOW_MS and q > 0:
                self.core.quality, self._quality_at, self._frame_ms = q - 1, now, 0.0
                self._quality_floor_until = now + 120
            elif self._frame_ms < FAST_MS and q < 2 and now > self._quality_floor_until:
                self.core.quality, self._quality_at, self._frame_ms = q + 1, now, 0.0

    def set_reduced(self, on: bool) -> None:
        self.reduced = self.core.reduced = self.deck.reduced = self.stage.reduced = bool(on)

    def _behind_others(self) -> bool:
        """Windows doesn't say when a window is fully covered, so ask what is on top at five places."""
        if sys.platform != "win32" or QApplication.platformName() != "windows":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
            u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            me, r = int(self.winId()), wintypes.RECT()
            if not u.GetWindowRect(me, ctypes.byref(r)):
                return False
            w, h = r.right - r.left, r.bottom - r.top
            for fx, fy in ((0.5, 0.45), (0.12, 0.2), (0.88, 0.2), (0.12, 0.85), (0.88, 0.85)):
                top = u.WindowFromPoint(wintypes.POINT(int(r.left + w * fx), int(r.top + h * fy)))
                if top and int(u.GetAncestor(top, 2) or 0) == me:      # GA_ROOT
                    return False
            return True
        except Exception:
            return False

    # ── words ────────────────────────────────────────────────────────────────

    def _words(self, now: float) -> None:
        """Repaint a line of text only when it reads differently."""
        t = time.localtime()
        fade = {k: 1.0 if now - at < 6 else max(0.0, 1 - (now - at - 6) / (1e-6 if self.reduced else 2.0))
                for k, at in self._said_at.items()}
        if self.state == "speaking":
            fade["ai"] = 1.0 if self._said["ai"] else 0.0
            fade["you"] = fade["you"] if now - self._said_at["you"] < 6 else 0.0
        new = {
            "clock": (time.strftime("%H:%M", t), f"{t.tm_mday} {time.strftime('%A %B', t)}", C.WHITE),
            "state": (self.state, self._name, C.PRI),
            "words": (self._said["you"], round(fade["you"], 1), self._said["ai"], round(fade["ai"], 1), C.WHITE),
            "alert": (self._alert, C.ACC2),
        }
        boxes = {"clock": self._clock_box, "state": self._state_box, "words": self._words_box, "alert": self._alert_box}
        for k, v in new.items():
            if self.calm and self._glide >= 1.0:
                break
            if self._texts.get(k) != v:
                self._texts[k] = v
                self.update(boxes[k].toAlignedRect().adjusted(-2, -2, 2, 2))

    @staticmethod
    def _tail(text: str, font: QFont, width: float, most: int) -> list[str]:
        """The last `most` lines of `text`: live words are read at their end."""
        fm, lines, line = QFontMetricsF(font), [], ""
        for w in text.split():
            while fm.horizontalAdvance(w) > width and len(w) > 1:
                w = w[:-1]
            joined = f"{line} {w}" if line else w
            if fm.horizontalAdvance(joined) <= width:
                line = joined
            else:
                lines.append(line)
                line = w
        lines.append(line)
        return lines[-most:]

    # ── painting ─────────────────────────────────────────────────────────────

    def _background(self) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, C.PRI, C.BG)
        if self._back is not None and self._back_key == key:
            return self._back
        cx, cy, r = self._places[""][:3]
        W, H, s, m = self.width(), self.height(), self._scale, self._m
        pm = QPixmap(max(1, round(W * dpr)), max(1, round(H * dpr)))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = QRadialGradient(cx, cy, max(W, H) * 0.62)
        g.setColorAt(0.0, blend(C.PRI, 0.075))
        g.setColorAt(0.5, blend(C.PRI, 0.03))
        g.setColorAt(1.0, blend(C.PRI, 0.0))
        p.fillRect(QRectF(0, 0, W, H), g)
        # a faint field of crosses, so the dark has depth
        p.setPen(QPen(with_alpha(C.PRI, 0.10), 1))
        step = 90 * s
        for i in range(1, int(W / step) + 1):
            for j in range(1, int(H / step) + 1):
                x, y = round(i * step) + 0.5, round(j * step) + 0.5
                p.drawLine(QPointF(x - 2, y), QPointF(x + 2, y))
                p.drawLine(QPointF(x, y - 2), QPointF(x, y + 2))
        # corners and the rulers between them
        k, L = m * 0.42, 34 * s
        p.setPen(QPen(with_alpha(C.PRI, 0.55), max(1.0, 1.4 * s)))
        for x, y, dx, dy in ((k, k, 1, 1), (W - k, k, -1, 1), (k, H - k, 1, -1), (W - k, H - k, -1, -1)):
            p.drawLine(QPointF(x, y), QPointF(x + dx * L, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy * L))
        p.setPen(QPen(with_alpha(C.PRI, 0.22), 1))
        y, n = H * 0.2, 0
        while y < H * 0.8:
            d = (9 if n % 5 == 0 else 4) * s
            p.drawLine(QPointF(k, y), QPointF(k + d, y))
            p.drawLine(QPointF(W - k, y), QPointF(W - k - d, y))
            y, n = y + 14 * s, n + 1
        p.end()
        self._back, self._back_key = pm, key
        return pm

    def paintEvent(self, e):
        p = QPainter(self)
        if not p.isActive():
            return
        region: QRegion = e.region()
        s = self._scale
        t = self._glide * self._glide * (3 - 2 * self._glide)
        room = t if self._mode == "room" else 1 - t if self._was == "room" else 0.0
        if room > 0:
            p.fillRect(self.rect(), QColor("#010306"))
            p.setOpacity(1 - 0.85 * room)
        p.drawPixmap(0, 0, self._background())            # Qt clips it to what is being repainted
        p.setOpacity(1.0)
        if region.intersects(self._core_box.toAlignedRect()):
            t0 = time.perf_counter()
            enter = 1.0 if self.reduced else min(1.0, (time.monotonic() - self._opened_at) / 0.9)
            ease = 1 - (1 - enter) ** 3
            p.save()
            p.setOpacity(ease)
            self.core.paint(p, self._cx, self._cy, self._r * (0.55 + 0.45 * ease))
            p.restore()
            if enter >= 1.0:
                ms = (time.perf_counter() - t0) * 1000
                self._frame_ms = ms if not self._frame_ms else self._frame_ms * 0.92 + ms * 0.08
        if self._mode == "" and self._glide >= 1.0:                # light pooling under the core
            x, w = self._cx, self._r * 1.5
            lg = QLinearGradient(x - w, 0, x + w, 0)
            for at, a in ((0.0, 0.0), (0.5, 0.45), (1.0, 0.0)):
                lg.setColorAt(at, with_alpha(C.PRI, a))
            p.fillRect(QRectF(x - w, self._core_box.bottom(), 2 * w, max(1.0, s)), lg)
        self.deck.paint(p, QRectF(region.boundingRect()))
        self.stage.paint(p, QRectF(region.boundingRect()))
        if room > 0:
            self.room.paint(p, dt.datetime.now(), self.devicePixelRatioF(), max(0.0, 2 * room - 1))
        for name, box in (("clock", self._clock_box), ("state", self._state_box), ("words", self._words_box),
                          ("alert", self._alert_box)):
            if room < 0.5 and name in self._texts and region.intersects(box.toAlignedRect()):
                p.save()
                p.setOpacity(1 - 2 * room)
                getattr(self, f"_paint_{name}")(p, box, self._texts[name])
                p.restore()
        if self._dim:
            p.fillRect(self.rect(), QColor(0, 0, 0, round(255 * self._dim * (room if self.calm else 1.0))))
        p.end()

    def _paint_clock(self, p, b: QRectF, v) -> None:
        s = self._scale
        p.setPen(with_alpha(C.WHITE, 0.95))
        f = px_font(46 * s, QFont.Weight.Light)
        p.setFont(f)
        p.drawText(b, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, v[0])
        x = b.left() + QFontMetricsF(f).horizontalAdvance(v[0]) + 16 * s
        day, weekday, month = v[1].split(" ", 2)
        p.setFont(px_font(14 * s, QFont.Weight.DemiBold, spacing=2.4 * s))
        p.setPen(with_alpha(C.TEXT_MED, 1.0))
        w = b.right() - x
        p.drawText(QRectF(x, b.top() + 10 * s, w, 20 * s), Qt.AlignmentFlag.AlignVCenter, weekday.upper())
        p.setPen(with_alpha(C.TEXT_DIM, 1.0))
        p.drawText(QRectF(x, b.top() + 32 * s, w, 20 * s), Qt.AlignmentFlag.AlignVCenter, f"{day} {month.upper()}")

    def _paint_state(self, p, b: QRectF, v) -> None:
        s, right = self._scale, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        p.setFont(px_font(20 * s, QFont.Weight.Light, spacing=7 * s))
        p.setPen(with_alpha(C.WHITE, 0.95))
        p.drawText(QRectF(b.left(), b.top() + 4 * s, b.width() + 7 * s, 28 * s), right, v[1])
        col = getattr(C, STATE_COL[v[0]])
        f = px_font(14 * s, QFont.Weight.DemiBold, spacing=2.4 * s)
        p.setFont(f)
        p.setPen(with_alpha(col, 1.0))
        p.drawText(QRectF(b.left(), b.top() + 34 * s, b.width() + 2.4 * s, 20 * s), right, STATE_WORD[v[0]])
        w = QFontMetricsF(f).horizontalAdvance(STATE_WORD[v[0]])
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(with_alpha(col, 1.0))
        p.drawEllipse(QPointF(b.right() - w - 12 * s, b.top() + 44 * s), 3.5 * s, 3.5 * s)

    def _paint_words(self, p, b: QRectF, v) -> None:
        you, fy, ai, fa, _ = v
        s, mid = self._scale, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        if you and fy > 0:
            f = px_font(19 * s)
            p.setFont(f)
            p.setPen(with_alpha(C.GREEN, 0.85 * fy))
            p.drawText(QRectF(b.left(), b.top(), b.width(), 28 * s), mid, self._tail(you, f, b.width(), 1)[0])
        if ai and fa > 0:
            f = px_font(29 * s, QFont.Weight.Light)
            p.setFont(f)
            p.setPen(with_alpha(C.WHITE, 0.96 * fa))
            for i, line in enumerate(self._tail(ai, f, b.width(), 2)):
                p.drawText(QRectF(b.left(), b.top() + (34 + i * 40) * s, b.width(), 40 * s), mid, line)

    def _paint_alert(self, p, b: QRectF, v) -> None:
        if not v[0]:
            return
        s = self._scale
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(with_alpha(C.ACC2, 0.9), max(1.0, 1.5 * s)))
        p.setBrush(blend(C.ACC2, 0.14))
        p.drawRect(b.adjusted(1, 1, -1, -1))
        f = px_font(18 * s, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(with_alpha(C.ACC2, 1.0))
        text = QFontMetricsF(f).elidedText(f"Needs your OK: {v[0]}", Qt.TextElideMode.ElideRight, b.width() - 250 * s)
        p.drawText(b.adjusted(18 * s, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        p.setFont(px_font(14 * s))
        p.drawText(b.adjusted(0, 0, -18 * s, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   "Click here to answer")

    # ── hands ────────────────────────────────────────────────────────────────

    def keyPressEvent(self, e):
        if self.calm:                                       # any key; what it means elsewhere is not meant now
            self.touched()
            return
        self._talk_at = time.monotonic()
        if e.key() == Qt.Key.Key_Escape:
            if self.state == "speaking":
                self.stop_talking.emit()
            elif self.show_.active:
                self.end_show()
            else:
                self.close()
        elif self.show_.active and e.key() in (Qt.Key.Key_Right, Qt.Key.Key_PageDown, Qt.Key.Key_Space):
            self._by_hand(1)
        elif self.show_.active and e.key() in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self._by_hand(-1)
        elif e.key() == Qt.Key.Key_F4 and not e.modifiers():
            self.toggle_mute.emit()
        elif e.key() == Qt.Key.Key_B and e.modifiers() == (Qt.KeyboardModifier.ControlModifier
                                                           | Qt.KeyboardModifier.ShiftModifier):
            self.close()
        else:
            super().keyPressEvent(e)

    def mouseMoveEvent(self, e):
        if self.calm:                                       # Qt also reports a "move" when a window opens under a still mouse
            here = e.globalPosition()
            self._hand = self._hand or here
            if (here - self._hand).manhattanLength() > 12:
                self.touched()
            return
        self._mouse_at = self._talk_at = time.monotonic()
        if self.stage.hover(e.position()):
            self.update(self.stage.dirty())
        on = self.stage.hit(e.position())
        over = on not in ("", "stage") or self.deck.hit(e.position()) or (self._alert and self._alert_box.contains(e.position()))
        self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, e):
        if self.calm:
            self.touched()
            return
        if self._alert and self._alert_box.contains(e.position()):
            self.open_window.emit()
            return
        on = self.stage.hit(e.position())
        if on == "close":
            self.end_show()
        elif on in ("prev", "next"):
            self._by_hand(1 if on == "next" else -1)
        kind = "" if on else self.deck.hit(e.position())
        if kind:
            self.dismiss(kind)

    def mouseDoubleClickEvent(self, e):
        if not self.deck.hit(e.position()) and not self.stage.hit(e.position()):
            self.close()
