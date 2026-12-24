"""
gui/bigscreen_room.py — what the big screen shows while nobody uses the PC (core/room_display.py): the time, large and
thin, and under it the weather, what is next and the home. The small core beside it belongs to gui/bigscreen.py.

It is drawn once a minute at most and only copied in between. Each minute the whole picture stands a little elsewhere
(`drift`), so nothing burns into the panel of a screen that shows it all night.
"""
from __future__ import annotations

import datetime as dt
import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QFont, QFontMetricsF, QPainter, QPen, QPixmap

from gui.style import px_font, with_alpha
from gui.theme import C


def drift(minute: int, s: float) -> tuple[float, float]:
    """Where the picture stands this minute: a slow loop that takes hours to close."""
    return 26 * s * math.sin(minute * 0.61), 18 * s * math.sin(minute * 0.37 + 1.0)


class RoomView:
    def __init__(self):
        self.lines = {"weather": "", "time": "", "next": "", "in": "", "home": []}
        self.area = QRectF()
        self._s = 1.0
        self._upright = False
        self._pm: QPixmap | None = None
        self._key = None

    def set_area(self, area: QRectF, s: float, upright: bool) -> None:
        self.area, self._s, self._upright = QRectF(area), s, upright

    def key(self, now: dt.datetime) -> tuple:
        n = self.lines
        return (f"{now:%H:%M}", f"{now:%A} {now.day} {now:%B}", n["weather"], n["time"], n["next"], n["in"], tuple(n["home"]))

    def paint(self, p: QPainter, now: dt.datetime, dpr: float, opacity: float) -> None:
        a = self.area
        if opacity <= 0 or a.width() < 40:
            return
        key = (self.key(now), a.width(), a.height(), self._s, dpr, C.PRI)
        if key != self._key:
            self._key, self._pm = key, self._draw(key[0], a.width(), a.height(), dpr)
        p.save()
        p.setOpacity(p.opacity() * opacity)
        p.drawPixmap(QPointF(round(a.left()), round(a.top())), self._pm)
        p.restore()

    @staticmethod
    def _font(text: str, size: float, width: float, weight=QFont.Weight.Light) -> QFont:
        """As large as asked, or as fits."""
        f = px_font(size, weight)
        w = QFontMetricsF(f).horizontalAdvance(text)
        return f if w <= width else px_font(max(11.0, size * width / w * 0.99), weight)

    def _draw(self, key: tuple, W: float, H: float, dpr: float) -> QPixmap:
        clock, date, weather, time_, nxt, when, home = key
        s = self._s
        pm = QPixmap(max(1, round(W * dpr)), max(1, round(H * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        mid = self._upright
        flag = (Qt.AlignmentFlag.AlignHCenter if mid else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        big = self._font(clock, 250 * s, W, QFont.Weight.Thin)
        cap = QFontMetricsF(big).capHeight()
        rows = [(date, 34 * s, C.WHITE, 0.80, 58 * s)]
        if weather:
            rows.append((weather, 26 * s, C.TEXT_MED, 1.0, 46 * s))
        more = []
        if nxt:
            more.append((" · ".join(x for x in (time_, nxt) if x), 30 * s, C.WHITE, 0.85, 48 * s))
            if when:
                more.append((when, 24 * s, C.PRI, 0.9, 40 * s))
        if home:
            more.append((" · ".join(home), 24 * s, C.TEXT_MED, 1.0, 46 * s))
        tall = cap + 44 * s + sum(r[4] for r in rows) + (56 * s + sum(r[4] for r in more) if more else 0)
        y = max(0.0, (H - tall) / 2)
        p.setFont(big)
        p.setPen(with_alpha(C.WHITE, 0.92))
        fm = QFontMetricsF(big)
        x = (W - fm.horizontalAdvance(clock)) / 2 if mid else -fm.boundingRect(clock).left()
        p.drawText(QPointF(x, y + cap), clock)
        y += cap + 44 * s

        def put(rows, y):
            for text, size, col, a, step in rows:
                f = self._font(text, size, W, QFont.Weight.Normal) if len(text) < 60 else px_font(size)
                p.setFont(f)
                p.setPen(with_alpha(col, a))
                p.drawText(QRectF(0, y, W, step), flag, QFontMetricsF(f).elidedText(text, Qt.TextElideMode.ElideRight, W))
                y += step
            return y
        y = put(rows, y)
        if more:
            y += 27 * s
            L = min(W, 120 * s)
            x = (W - L) / 2 if mid else 0.0
            p.setPen(QPen(with_alpha(C.PRI, 0.6), max(1.0, 1.5 * s)))
            p.drawLine(QPointF(x, y), QPointF(x + L, y))
            put(more, y + 29 * s)
        p.end()
        return pm
