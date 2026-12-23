"""gui/recording.py — the red bar that says the room is being recorded.

It stays on top of every window, also when Jarvis itself is minimised, for as long as the microphone is
being recorded (plugins/lecture_notes.py). It shows the time, stops the recording, and says what happens to
the sound. Drag it out of the way; it can't be closed without stopping.
"""
from __future__ import annotations

import threading
from typing import Callable

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QFont, QPainter, QPen, QColor
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from gui.style import hud_font, mono_font

RED, DIM = "#ff3b3b", "#8a8f98"


class RecordingBar(QWidget):
    """info: title, seconds() -> float, stop(), keep() -> bool or None, set_keep(bool)"""

    def __init__(self, info: dict, muted: Callable[[], bool] = lambda: False):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("Recording")
        self._info, self._muted, self._lit = info, muted, True
        self._drag: QPoint | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 10, 8)
        lay.setSpacing(10)
        self._dot = QLabel("●")
        self._dot.setFont(hud_font(13, QFont.Weight.Bold))
        self._text = QLabel()
        self._text.setFont(hud_font(10, QFont.Weight.Bold))
        self._text.setStyleSheet("color: white; background: transparent;")
        lay.addWidget(self._dot)
        lay.addWidget(self._text)
        self._keep = None
        if info.get("keep"):
            self._keep = self._button("", "Keep the sound after the notes are made, or delete it then. It stays on this PC either way.")
            self._keep.clicked.connect(self._toggle_keep)
            lay.addWidget(self._keep)
        self._stop = self._button("STOP", "Stop recording and make the notes", RED)
        self._stop.clicked.connect(self._stop_now)
        lay.addWidget(self._stop)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._refresh)
        self._tick.start(500)
        self._refresh()

    @staticmethod
    def _button(text: str, tip: str, colour: str = DIM) -> QPushButton:
        b = QPushButton(text)
        b.setFont(mono_font(8, QFont.Weight.Bold))
        b.setToolTip(tip)
        b.setAccessibleName(text or tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setMinimumHeight(26)
        b.setStyleSheet(f"QPushButton {{ color: white; background: transparent; border: 1px solid {colour}; border-radius: 3px;"
                        f" padding: 0 9px; }} QPushButton:hover {{ background: {colour}; }}")
        return b

    def _refresh(self) -> None:
        s = int(self._info["seconds"]())
        clock = f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
        off = bool(self._muted())
        self._lit = not self._lit
        self._dot.setStyleSheet(f"color: {DIM if off else RED if self._lit else '#7a1c1c'}; background: transparent;")
        title = self.fontMetrics().elidedText(str(self._info.get("title") or ""), Qt.TextElideMode.ElideRight, 260)
        self._text.setText(f"{'PAUSED, MIC IS OFF' if off else 'RECORDING'}  {clock}  {title}")
        if self._keep is not None:
            self._keep.setText("SOUND: KEPT" if self._info["keep"]() else "SOUND: DELETED AFTER")
        self.adjustSize()

    def _toggle_keep(self) -> None:
        self._info["set_keep"](not self._info["keep"]())
        self._refresh()

    def _stop_now(self) -> None:
        self._stop.setEnabled(False)
        self._stop.setText("STOPPING")
        threading.Thread(target=self._info["stop"], daemon=True).start()

    def show_on_top(self) -> None:
        area = QApplication.primaryScreen().availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + 12)
        self.show()
        self.raise_()

    def mousePressEvent(self, e):
        self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        self._drag = None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(20, 8, 10, 240))
        p.setPen(QPen(QColor(RED), 2))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        p.end()
