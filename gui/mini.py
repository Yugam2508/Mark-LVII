"""gui/mini.py — mini mode: Jarvis as a small floating bar, always on top.

    Ctrl+Shift+M, Ctrl+K → "Mini mode", or the tray menu

The big window gets out of the way, and a 360×100 bar stays on top of whatever
you are doing: the state (listening, thinking, speaking) as a coloured core, the
last thing said, and MIC / STOP / OPEN. When something needs your OK it turns
amber and says so; click it to open the full window. Drag it anywhere; it comes
back to the same place next time (config/window.json). Double-click or OPEN
brings the full window back.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui.style import blend, chamfer, hud_font, mono_font, with_alpha
from gui.theme import C, qcol

STATE_FILE = Path(__file__).resolve().parent.parent / "config" / "window.json"


def load_state() -> dict:
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(**fields) -> None:
    d = load_state()
    d.update(fields)
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass


def on_some_screen(x: int, y: int, w: int = 80, h: int = 40) -> bool:
    """True when a decent part of that rectangle is on a connected screen
    (a monitor that was unplugged must not swallow the window)."""
    from PyQt6.QtCore import QRect
    r = QRect(int(x), int(y), int(w), int(h))
    for s in QApplication.screens():
        inter = s.availableGeometry().intersected(r)
        if inter.width() >= min(80, w) and inter.height() >= min(40, h):
            return True
    return False


_STATE_COLOUR = {"LISTENING": "PRI", "SPEAKING": "GREEN", "THINKING": "ACC2", "PROCESSING": "ACC2",
                 "MUTED": "MUTED_C", "INITIALISING": "TEXT_DIM"}


class _Core(QWidget):
    """A small glowing core that breathes in the state's colour."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(46, 46)
        self.colour = C.PRI
        self.fast = False
        self._t0 = time.monotonic()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = time.monotonic() - self._t0
        pulse = 0.5 + 0.5 * math.sin(t * (6.0 if self.fast else 2.2))
        c = QPointF(23, 23)
        g = QRadialGradient(c, 22)
        g.setColorAt(0.0, with_alpha(self.colour, 0.95))
        g.setColorAt(0.35, with_alpha(self.colour, 0.35 + 0.25 * pulse))
        g.setColorAt(1.0, with_alpha(self.colour, 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, 22, 22)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(with_alpha(self.colour, 0.9), 1.4))
        p.drawEllipse(c, 9 + 2 * pulse, 9 + 2 * pulse)
        p.setPen(QPen(with_alpha(self.colour, 0.45), 1))
        a = int((t * 90) % 360) * 16
        p.drawArc(QRectF(3, 3, 40, 40), a, 100 * 16)
        p.drawArc(QRectF(3, 3, 40, 40), a + 180 * 16, 100 * 16)
        p.end()


def _btn(text: str, tip: str) -> QPushButton:
    b = QPushButton(text)
    b.setFixedHeight(22)
    b.setFont(mono_font(7, QFont.Weight.Bold))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setToolTip(tip)
    b.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_MED}; border: 1px solid {C.BORDER_B};"
                    f" border-radius: 2px; padding: 0 7px; }}"
                    f"QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; }}")
    return b


class MiniHud(QWidget):
    expand = pyqtSignal()
    mute = pyqtSignal()
    stop = pyqtSignal()

    W, H = 430, 100

    def __init__(self, name: str = "JARVIS"):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.W, self.H)
        self.setWindowTitle(f"{name} — mini")
        self._name = name.upper()
        self._state = "LISTENING"
        self._alert = ""
        self._drag: QPoint | None = None
        self._moved = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(10)
        self._core = _Core()
        lay.addWidget(self._core, 0, Qt.AlignmentFlag.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        self._title = QLabel()
        self._title.setFont(hud_font(8, QFont.Weight.Bold))
        top.addWidget(self._title, 1)
        self._mic = _btn("MIC", "Mute or unmute the microphone  [F4]")
        self._mic.clicked.connect(self.mute.emit)
        top.addWidget(self._mic)
        stop = _btn("STOP", "Stop talking  [Esc]")
        stop.clicked.connect(self.stop.emit)
        top.addWidget(stop)
        opn = _btn("OPEN", "Back to the full window  [double-click]")
        opn.clicked.connect(self.expand.emit)
        top.addWidget(opn)
        col.addLayout(top)
        self._line = QLabel("")
        self._line.setWordWrap(True)
        self._line.setFont(hud_font(9))
        self._line.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        self._line.setFixedHeight(40)
        self._line.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self._line)
        lay.addLayout(col, 1)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._core.update)
        self._refresh()
        self.set_muted(False)

    # ── state from the main window ──
    def set_state(self, state: str) -> None:
        self._state = str(state or "").upper()
        self._refresh()

    def set_muted(self, muted: bool) -> None:
        col = C.MUTED_C if muted else C.GREEN
        self._mic.setText("MIC OFF" if muted else "MIC ON")
        self._mic.setStyleSheet(f"QPushButton {{ background: transparent; color: {col}; border: 1px solid {col};"
                                f" border-radius: 2px; padding: 0 7px; }}"
                                f"QPushButton:hover {{ color: {C.WHITE}; }}")

    def caption(self, who: str, text: str) -> None:
        text = " ".join(str(text or "").split())
        if not text:
            return
        label = "YOU" if str(who).lower().startswith("you") else self._name
        fm = self._line.fontMetrics()
        shown = fm.elidedText(f"{label}: {text}", Qt.TextElideMode.ElideLeft, int(self._line.width() * 2 - 20))
        self._line.setText(shown)

    def set_alert(self, text: str) -> None:
        """Something needs the user's OK: turn amber until it's cleared ('' clears)."""
        self._alert = str(text or "")
        self._refresh()
        if self._alert:
            self._line.setText(f"Needs your OK: {self._alert}. Say \"confirm\" or \"cancel\", or click to open.")

    def _refresh(self) -> None:
        colour = C.ACC if self._alert else getattr(C, _STATE_COLOUR.get(self._state, "PRI"), C.PRI)
        self._core.colour = colour
        self._core.fast = self._state in ("THINKING", "PROCESSING", "SPEAKING") or bool(self._alert)
        label = "NEEDS YOUR OK" if self._alert else (self._state or "READY")
        self._title.setText(label)
        self._title.setStyleSheet(f"color: {colour}; background: transparent; letter-spacing: 1px;")
        self.update()

    # ── window behaviour ──
    def show_at_saved_place(self) -> None:
        pos = load_state().get("mini_pos")
        if isinstance(pos, list) and len(pos) == 2 and on_some_screen(pos[0], pos[1], self.W, self.H):
            self.move(int(pos[0]), int(pos[1]))
        else:
            s = QApplication.primaryScreen().availableGeometry()
            self.move(s.right() - self.W - 24, s.bottom() - self.H - 24)
        self.show()
        self.raise_()
        self._tick.start(40)

    def hideEvent(self, e):
        self._tick.stop()
        super().hideEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved = False

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._moved = True

    def mouseReleaseEvent(self, e):
        if self._drag is not None and self._moved:
            save_state(mini_pos=[self.x(), self.y()])
        elif self._alert:
            self.expand.emit()
        self._drag = None

    def mouseDoubleClickEvent(self, _e):
        self.expand.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tone = C.ACC if self._alert else C.PRI
        r = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        p.setBrush(QBrush(with_alpha(C.BG, 0.94)))
        p.setPen(QPen(blend(tone, 0.55), 1))
        p.drawPolygon(chamfer(r, 12))
        p.setPen(QPen(blend(tone, 0.95), 2))
        p.drawLine(QPointF(self.W - 70, 1.2), QPointF(self.W - 24, 1.2))
        p.drawLine(QPointF(1, 12.5), QPointF(12.5, 1))
        p.drawLine(QPointF(self.W - 1, self.H - 12.5), QPointF(self.W - 12.5, self.H - 1))
        p.end()
