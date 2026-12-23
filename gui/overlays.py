"""gui/overlays.py — Panels that open over the HUD: setup, customise, plugins, confirm, audio, memory, remote.

Split out of ui.py in Mark LVII; behaviour unchanged."""
from __future__ import annotations

import json
import math
import os
import platform
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from PyQt6.QtCore import (
    QEasingCurve, QLineF, QMimeData, QObject, QParallelAnimationGroup, QPointF,
    QPoint, QPropertyAnimation, QRect, QRectF, QSize, QSizeF, Qt, QTimer,
    QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QDesktopServices, QDragEnterEvent, QDropEvent, QFont,
    QFontDatabase, QKeySequence, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient, QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QGraphicsScene, QGraphicsView, QGraphicsPixmapItem,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QProgressBar, QSlider,
)

from gui.theme import (
    C,
    DEFAULT_UI_COLOR,
    _OS,
    qcol,
)

from gui.style import hud_font


def check_gemini_key(key: str) -> tuple[bool, str]:
    """(usable, what's wrong). Asks Google, so a mistyped key is caught here and not as a silent
    Jarvis later. No answer from Google (offline) counts as usable: it can't be judged now."""
    if len(key) < 30 or any(ch.isspace() for ch in key):
        return False, "That doesn't look like a whole Gemini key. Copy it again with the copy button."
    try:
        import requests
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1},
                         headers={"x-goog-api-key": key}, timeout=10)
    except Exception:
        return True, ""
    if r.status_code in (400, 401, 403):
        return False, ("Google refused that key. Copy it again, or make a new one: "
                       "GET A FREE KEY → Create API key.")
    return True, ""


class _FormOverlay(QWidget):
    """Shared look of the two first-run cards."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("FormOverlay")
        self.setStyleSheet(f"#FormOverlay {{ background: rgba(0, 6, 10, 248);"
                           f" border: 1px solid {C.BORDER_B}; border-radius: 6px; }}")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(30, 22, 30, 22)
        self._lay.setSpacing(8)

    def _label(self, text, size=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignLeft):
        w = QLabel(text)
        w.setAlignment(align)
        w.setWordWrap(True)
        w.setFont(hud_font(size, QFont.Weight.Bold if bold else QFont.Weight.Normal))
        w.setStyleSheet(f"color: {color}; background: transparent;")
        self._lay.addWidget(w)
        return w

    def _secret(self, placeholder: str) -> QLineEdit:
        e = QLineEdit()
        e.setEchoMode(QLineEdit.EchoMode.Password)
        e.setPlaceholderText(placeholder)
        e.setFont(hud_font(10))
        e.setFixedHeight(32)
        e.setStyleSheet(f"""
            QLineEdit {{ background: #000d12; color: {C.TEXT}; border: 1px solid {C.BORDER};
                         border-radius: 3px; padding: 4px 8px; }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        self._lay.addWidget(e)
        return e

    def _button(self, text: str, fn, primary=False) -> QPushButton:
        b = QPushButton(text)
        b.setFont(hud_font(10 if primary else 9, QFont.Weight.Bold))
        b.setFixedHeight(36 if primary else 30)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        fg, edge = (C.PRI, C.PRI) if primary else (C.TEXT_MED, C.BORDER_B)
        b.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {fg}; border: 1px solid {edge}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.WHITE}; border: 1px solid {C.PRI}; }}
            QPushButton:disabled {{ color: {C.TEXT_DIM}; border: 1px solid {C.BORDER}; }}
        """)
        b.clicked.connect(lambda _=False: fn())
        self._lay.addWidget(b)
        return b

    def _tell(self, label: QLabel, text: str, bad: bool) -> None:
        label.setText(text)
        label.setStyleSheet(f"color: {'#ff6b6b' if bad else C.TEXT_MED}; background: transparent;")


class SetupOverlay(_FormOverlay):
    """The first screen: a Gemini key, or everything from the PC that already has Jarvis."""

    done = pyqtSignal(str, str)      # key ("" = no key), operating system
    join = pyqtSignal()              # "I already use Jarvis on another PC"
    _checked = pyqtSignal(bool, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._os = {"darwin": "mac", "windows": "windows"}.get(_OS.lower(), "linux")
        mid = Qt.AlignmentFlag.AlignCenter
        self._label("◈  LET'S SET UP JARVIS", 13, True, align=mid)
        self._lay.addSpacing(8)

        self._label("ALREADY USING JARVIS ON ANOTHER PC?", 9, True)
        self._label("Your memory, settings and keys come over. You only need your sync passphrase.",
                    8, color=C.TEXT_MED)
        self._button("⇄  BRING EVERYTHING OVER", self.join.emit)
        self._lay.addSpacing(10)

        self._label("NEW TO JARVIS?", 9, True)
        self._label("It thinks with Google Gemini. The key is free and takes a minute: sign in, press "
                    "Create API key, copy it, paste it here.", 8, color=C.TEXT_MED)
        self._button("↗  GET A FREE KEY", lambda: QDesktopServices.openUrl(
            QUrl("https://aistudio.google.com/app/apikey")))
        self._key_input = self._secret("Paste your Gemini key")
        self._key_input.returnPressed.connect(self._submit)
        self._status = self._label("", 8, color=C.TEXT_MED)
        self._go = self._button("▸  START JARVIS", self._submit, primary=True)
        self._button("NO KEY — USE A LOCAL MODEL", lambda: self.done.emit("", self._os))
        self._checked.connect(self._on_checked)

    def _submit(self):
        key = self._key_input.text().strip().strip("\"'")
        if not key:
            self._tell(self._status, "Paste the key first.", True)
            self._key_input.setFocus()
            return
        self._go.setEnabled(False)
        self._tell(self._status, "Checking the key with Google…", False)

        def work():
            ok, why = check_gemini_key(key)
            self._checked.emit(ok, why, key)
        threading.Thread(target=work, daemon=True, name="key-check").start()

    def _on_checked(self, ok: bool, why: str, key: str):
        self._go.setEnabled(True)
        if ok:
            self.done.emit(key, self._os)
        else:
            self._tell(self._status, why, True)


class JoinOverlay(_FormOverlay):
    """BRING JARVIS OVER — the sync passphrase, and nothing else to fill in (plugins/device_sync.py join())."""

    joined = pyqtSignal(str)
    _result = pyqtSignal(bool, str)

    def __init__(self, parent=None, join=None):
        super().__init__(parent)
        self._join = join
        self._label("⇄  BRING JARVIS OVER", 13, True, align=Qt.AlignmentFlag.AlignCenter)
        self._lay.addSpacing(4)
        self._label("Type the sync passphrase you chose on your other PC. Memory, settings and keys come from "
                    "its encrypted copy on GitHub, and both PCs stay in step from then on.", 9, color=C.TEXT_MED)
        self._pass = self._secret("Sync passphrase")
        self._pass.returnPressed.connect(self._submit)
        self._status = self._label("", 8, color=C.TEXT_MED)
        self._go = self._button("⇄  CONNECT", self._submit, primary=True)
        self._back = self._button("BACK", self.close)
        self._result.connect(self._on_result)

    def _submit(self):
        phrase = self._pass.text()
        if not phrase:
            self._tell(self._status, "Type the passphrase first.", True)
            return
        self._go.setEnabled(False)
        self._back.setEnabled(False)
        self._tell(self._status, "Connecting… A browser window may ask you to sign in to GitHub.", False)

        def work():
            try:
                join = self._join
                if join is None:
                    from plugins.device_sync import join
                ok, msg = join(phrase)
            except Exception as e:
                ok, msg = False, f"That didn't work: {e}"
            self._result.emit(ok, msg)
        threading.Thread(target=work, daemon=True, name="join").start()

    def _on_result(self, ok: bool, msg: str):
        self._go.setEnabled(True)
        self._back.setEnabled(True)
        self._tell(self._status, msg, not ok)
        if ok:
            self.joined.emit(msg)


class HueWheel(QWidget):
    """
    Circular colour picker. The user drags the handle (small white circle)
    around the wheel to choose from ALL hues. The filled circle in the centre
    is a live preview of the selected colour.
    """

    hue_picked    = pyqtSignal(str)   # while dragging (live)
    hue_committed = pyqtSignal(str)   # when the handle is released

    _RING = 16   # ring thickness (px)

    def __init__(self, initial_hex: str = DEFAULT_UI_COLOR, parent=None):
        super().__init__(parent)
        self.setFixedSize(148, 148)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hue  = 0.53
        self._drag = False
        self.set_color(initial_hex)

    # ── API ──────────────────────────────────────────────────────────────────
    def color(self) -> str:
        return QColor.fromHsvF(self._hue, 1.0, 1.0).name()

    def set_color(self, hex_str: str):
        c = QColor((hex_str or "").strip())
        if c.isValid() and c.hsvHueF() >= 0:
            self._hue = c.hsvHueF()
            self.update()

    # ── geometry helpers ─────────────────────────────────────────────────────
    def _ring_rect(self) -> QRectF:
        m = self._RING / 2 + 3
        return QRectF(self.rect()).adjusted(m, m, -m, -m)

    def _hue_from_pos(self, pos: QPointF) -> float:
        c  = QRectF(self.rect()).center()
        dx = pos.x() - c.x()
        dy = c.y() - pos.y()          # screen y goes down — flip to math axis
        ang = math.atan2(dy, dx)      # [-π, π], counter-clockwise
        return (ang / (2 * math.pi)) % 1.0

    # ── drawing ──────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect   = self._ring_rect()
        center = rect.center()

        grad = QConicalGradient(center, 0)
        for i in range(0, 361, 20):
            grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
        p.setPen(QPen(QBrush(grad), self._RING))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        # centre preview circle
        preview = QColor.fromHsvF(self._hue, 1.0, 1.0)
        inner   = rect.adjusted(30, 30, -30, -30)
        p.setPen(QPen(qcol(C.BORDER_B), 1))
        p.setBrush(QBrush(preview))
        p.drawEllipse(inner)

        # draggable handle
        r   = rect.width() / 2
        ang = self._hue * 2 * math.pi
        hx  = center.x() + r * math.cos(ang)
        hy  = center.y() - r * math.sin(ang)
        p.setPen(QPen(QColor("#00060a"), 2))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawEllipse(QPointF(hx, hy), 7.5, 7.5)
        p.end()

    # ── fare ─────────────────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        self._drag = True
        self._hue  = self._hue_from_pos(e.position())
        self.update()
        self.hue_picked.emit(self.color())

    def mouseMoveEvent(self, e):
        if self._drag:
            self._hue = self._hue_from_pos(e.position())
            self.update()
            self.hue_picked.emit(self.color())

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = False
            self.hue_committed.emit(self.color())


class CustomizeOverlay(QWidget):
    """Floating overlay — change assistant name, user name, UI colour and voice."""

    saved = pyqtSignal(str, str, str, str)   # assistant_name, user_name, ui_color, voice
    _OW, _OH = 400, 640

    def __init__(self, assistant_name="JARVIS", user_name="",
                 ui_color=DEFAULT_UI_COLOR, voice="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            CustomizeOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(8)

        def _lbl(txt, fs=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt); w.setAlignment(align)
            w.setFont(hud_font(fs,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        _fs = (f"QLineEdit {{ background: #000d12; color: {C.TEXT}; "
               f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
               f"QLineEdit:focus {{ border: 1px solid {C.PRI}; }}")

        lay.addWidget(_lbl("⚙  CUSTOMISE ASSISTANT", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        lay.addWidget(_lbl("ASSISTANT NAME", 8, color=C.TEXT_DIM,
                            align=Qt.AlignmentFlag.AlignLeft))
        self._name_input = QLineEdit(assistant_name)
        self._name_input.setFont(hud_font(10))
        self._name_input.setFixedHeight(32)
        self._name_input.setStyleSheet(_fs)
        lay.addWidget(self._name_input)

        lay.addSpacing(4)
        lay.addWidget(_lbl("YOUR NAME  (leave blank for default sir / efendim)", 8,
                            color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        self._user_input = QLineEdit(user_name)
        self._user_input.setPlaceholderText("e.g.  Tony   (leave blank for auto)")
        self._user_input.setFont(hud_font(10))
        self._user_input.setFixedHeight(32)
        self._user_input.setStyleSheet(_fs)
        lay.addWidget(self._user_input)

        # ── Assistant voice — Gemini prebuilt voices ─────────────────────────
        # Names are language-neutral proper nouns, so the row reads the same in
        # every locale. Selecting one and applying rebuilds the Live session.
        from memory.config_manager import AVAILABLE_VOICES, DEFAULT_VOICE
        lay.addSpacing(4)
        lay.addWidget(_lbl("ASSISTANT VOICE", 8, color=C.TEXT_DIM,
                            align=Qt.AlignmentFlag.AlignLeft))
        self._sel_voice   = (voice or DEFAULT_VOICE)
        if self._sel_voice not in AVAILABLE_VOICES:
            self._sel_voice = DEFAULT_VOICE
        self._voice_btns: dict[str, QPushButton] = {}
        voice_rows = [QHBoxLayout(), QHBoxLayout()]
        for _r in voice_rows:
            _r.setSpacing(4)
        for _i, _v in enumerate(AVAILABLE_VOICES):
            voice_row = voice_rows[0 if _i < (len(AVAILABLE_VOICES) + 1) // 2 else 1]
            b = QPushButton(_v)
            b.setCheckable(True)
            b.setFixedHeight(28)
            b.setFont(hud_font(8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, name=_v: self._on_voice_pick(name))
            self._voice_btns[_v] = b
            voice_row.addWidget(b)
        for _r in voice_rows:
            lay.addLayout(_r)
        _hint = _lbl("Manner, humour and accent are shaped by talking to it: say \"be more "
                     "sarcastic\" or \"talk with a slight British accent\"", 7, color=C.TEXT_DIM,
                     align=Qt.AlignmentFlag.AlignLeft)
        _hint.setWordWrap(True)
        lay.addWidget(_hint)
        self._refresh_voice_btns()

        # ── UI colour — colour wheel ─────────────────────────────────────────
        lay.addSpacing(4)
        clr_hdr = QHBoxLayout()
        clr_hdr.addWidget(_lbl("UI COLOUR  —  drag the handle", 8,
                               color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        clr_hdr.addStretch()
        df_btn = QPushButton("DEFAULT")
        df_btn.setFixedSize(64, 20)
        df_btn.setFont(hud_font(7, QFont.Weight.Bold))
        df_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        df_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        df_btn.clicked.connect(lambda: self._set_color(DEFAULT_UI_COLOR))
        clr_hdr.addWidget(df_btn)
        lay.addLayout(clr_hdr)

        self._initial_color = (ui_color or DEFAULT_UI_COLOR).strip().lower()
        self._sel_color     = self._initial_color
        self.on_preview     = None   # callable(hex) — live preview; MainWindow wires it

        self._wheel = HueWheel(self._sel_color)
        wheel_row = QHBoxLayout()
        wheel_row.addStretch(); wheel_row.addWidget(self._wheel); wheel_row.addStretch()
        lay.addLayout(wheel_row)
        self._wheel.hue_picked.connect(self._on_wheel_pick)
        self._wheel.hue_committed.connect(self._on_wheel_commit)

        self._hex_input = QLineEdit(self._sel_color)
        self._hex_input.setPlaceholderText("#00d4ff   (custom hex colour)")
        self._hex_input.setFont(hud_font(10))
        self._hex_input.setFixedHeight(28)
        self._hex_input.setStyleSheet(_fs)
        self._hex_input.textEdited.connect(self._on_hex_edited)
        lay.addWidget(self._hex_input)

        lay.addSpacing(6)
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)

        save_btn = QPushButton("▸  APPLY CHANGES")
        save_btn.setFixedHeight(34)
        save_btn.setFont(hud_font(9, QFont.Weight.Bold))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFixedHeight(34)
        cancel_btn.setFont(hud_font(9))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

    # ── voice selection ──────────────────────────────────────────────────────
    def _on_voice_pick(self, name: str):
        self._sel_voice = name
        self._refresh_voice_btns()

    def _refresh_voice_btns(self):
        """Highlight the selected voice pill; dim the rest."""
        for name, b in self._voice_btns.items():
            on = (name == self._sel_voice)
            b.setChecked(on)
            if on:
                b.setStyleSheet(f"""
                    QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI};
                        border: 1px solid {C.PRI}; border-radius: 3px; }}
                """)
            else:
                b.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_MED};
                        border: 1px solid {C.BORDER}; border-radius: 3px; }}
                    QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
                """)

    # ── colour flow ──────────────────────────────────────────────────────────
    def _set_color(self, hx: str, update_wheel: bool = True, preview: bool = True):
        """Updates the selected colour; hex box + wheel stay in sync, theme is live-previewed."""
        self._sel_color = hx.strip().lower()
        self._hex_input.blockSignals(True)
        self._hex_input.setText(self._sel_color)
        self._hex_input.blockSignals(False)
        if update_wheel:
            self._wheel.set_color(self._sel_color)
        if preview and self.on_preview:
            self.on_preview(self._sel_color)

    def _on_wheel_pick(self, hx: str):
        # While dragging: update the hex box, don't apply the theme yet
        self._sel_color = hx
        self._hex_input.blockSignals(True)
        self._hex_input.setText(hx)
        self._hex_input.blockSignals(False)

    def _on_wheel_commit(self, hx: str):
        # Handle released → live-preview the whole interface
        self._set_color(hx, update_wheel=False)

    def _on_hex_edited(self, text: str):
        t = text.strip().lower()
        if t.startswith("#") and len(t) == 7:
            try:
                int(t[1:], 16)
            except ValueError:
                return
            self._set_color(t, update_wheel=True, preview=True)

    def _cancel(self):
        # If a preview was applied, revert to the colour from launch
        if self.on_preview and self._sel_color != self._initial_color:
            self.on_preview(self._initial_color)
        self.hide()

    def _save(self):
        name = self._name_input.text().strip() or "JARVIS"
        user = self._user_input.text().strip()
        self.saved.emit(name, user, self._sel_color or DEFAULT_UI_COLOR, self._sel_voice)
        self.hide()


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 420

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            PluginManagerOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("🧩  PLUGIN MANAGER")
        hdr.setFont(hud_font(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        if not plugins:
            empty = QLabel("No plugins found in /plugins.")
            empty.setFont(hud_font(8))
            empty.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(empty)

        for p in plugins:
            lay.addLayout(self._build_row(p))

        lay.addSpacing(4)
        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(hud_font(9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self.hide)
        lay.addWidget(close_btn)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(6)

        label_text = p["name"] if p["valid"] else f"{p['name']}  (⚠ {p['file']})"
        lbl = QLabel(label_text)
        lbl.setFont(hud_font(8))
        lbl.setStyleSheet(f"color: {C.TEXT if p['valid'] else C.TEXT_DIM}; background: transparent;")
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        lbl.setWordWrap(False)
        row.addWidget(lbl, stretch=1)

        btn = QPushButton()
        btn.setFixedSize(72, 24)
        btn.setFont(hud_font(7, QFont.Weight.Bold))
        if not p["valid"]:
            btn.setText("BROKEN")
            btn.setEnabled(False)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
            """)
        else:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool):
        if enabled:
            btn.setText("ON")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            btn.setText("OFF")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
            """)

    def _toggle(self, name: str, btn: QPushButton):
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled
        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)


class _HudOverlay(QWidget):
    """Base for the floating panels placed by hand over the HUD.

    They are children of the central widget but sit in no layout, so Qt never
    invalidates the region they occupy when they hide or shrink: the HUD keeps
    painting around them and their last frame stays on screen as a ghost. Any
    overlay positioned with _centre_overlay needs this."""

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            # Repaint exactly what we were covering, before we stop covering it.
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().closeEvent(e)


class _FieldForm(QWidget):
    """Labelled text boxes for a list of editable fields:
    {"key", "label", "value", "multiline"}. Shared by the confirmation banner and
    the edit panel. Plain data in, plain data out — no plugin code runs here."""

    def __init__(self, fields: list, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        self._inputs: dict = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        box = (f"background: #000d12; color: {C.TEXT}; border: 1px solid {C.BORDER}; "
               f"border-radius: 3px; padding: 4px 6px;")
        for f in fields:
            lbl = QLabel(str(f.get("label") or f.get("key", "")).upper())
            lbl.setFont(hud_font(7))
            lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(lbl)
            value = str(f.get("value", ""))
            if f.get("multiline"):
                w = QTextEdit()
                w.setAcceptRichText(False)
                w.setPlainText(value)
                w.setFont(hud_font(9))
                w.setMinimumHeight(140)
                w.setStyleSheet(f"QTextEdit {{ {box} }} QTextEdit:focus {{ border-color: {C.PRI}; }}")
            else:
                w = QLineEdit(value)
                w.setFont(hud_font(9))
                w.setFixedHeight(28)
                w.setStyleSheet(f"QLineEdit {{ {box} }} QLineEdit:focus {{ border-color: {C.PRI}; }}")
            self._inputs[f["key"]] = w
            lay.addWidget(w)

    def values(self) -> dict:
        out = {}
        for key, w in self._inputs.items():
            out[key] = w.toPlainText() if isinstance(w, QTextEdit) else w.text()
        return out

    def focus_first(self) -> None:
        if self._inputs:
            w = list(self._inputs.values())[-1]   # the body, usually what needs fixing
            w.setFocus()


def _hud_button(text: str, primary: bool = False, colour: str | None = None) -> QPushButton:
    b = QPushButton(text)
    b.setFixedHeight(32)
    b.setFont(hud_font(9, QFont.Weight.Bold if primary else QFont.Weight.Normal))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    col = colour or (C.PRI if primary else C.TEXT_MED)
    border = col if primary else C.BORDER
    b.setStyleSheet(f"""
        QPushButton {{ background: transparent; color: {col};
            border: 1px solid {border}; border-radius: 3px; padding: 0 10px; }}
        QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}
    """)
    return b


def _recentre(w: QWidget) -> None:
    """Resize to fit and stay centred over the HUD after the content changed.

    The layout has to be activated first: a widget that was just added has no
    size hint yet, and adjustSize() alone keeps the old, smaller height."""
    lay = w.layout()
    if lay is not None:
        lay.activate()
    hint = w.sizeHint()
    w.resize(max(w.width(), hint.width()), hint.height())
    p = w.parentWidget()
    if p is not None:
        w.move(max(0, (p.width() - w.width()) // 2), max(0, (p.height() - w.height()) // 2))


class ConfirmBanner(_HudOverlay):
    """The gate in front of an action that cannot be taken back.

    The old confirmation was a tool parameter the model filled in itself, which
    means it confirmed its own shutdown requests. This is the interface asking,
    and the answer travels from a human finger to core/confirm.py without the
    model in the loop. Nothing blocks while it is up: the assistant keeps
    talking, so this costs no latency — unlike the old gate, which spent two
    tool round trips on every power command.

    EDIT (when the action offers editable fields, e.g. an email): the detail turns
    into text boxes; CONFIRM then carries what was typed. Those values come from
    the person's keyboard, so the model is still not in the loop."""

    answered = pyqtSignal(bool, object)    # accepted, edited values or None
    _OW = 430
    _OW_EDIT = 560

    def __init__(self, title: str, detail: str, parent=None, fields: list | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            ConfirmBanner {{
                background: rgba(14, 3, 0, 250);
                border: 1px solid {C.ACC};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)
        self._fields = fields or []
        self._form: _FieldForm | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)
        self._lay = lay

        hdr = QLabel("⚠  CONFIRM")
        hdr.setFont(hud_font(11, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.ACC}; background: transparent;")
        lay.addWidget(hdr)

        ttl = QLabel(title)
        ttl.setWordWrap(True)
        ttl.setFont(hud_font(10, QFont.Weight.Bold))
        ttl.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(ttl)

        self._detail = None
        if detail:
            dtl = QLabel(detail)
            dtl.setWordWrap(True)
            dtl.setFont(hud_font(8))
            dtl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            # Everything being agreed to must be readable: a label in a layout is cut to the
            # height Qt guesses for it, so it gets its real height, and scrolls past the window's.
            self._detail = self._scroll(dtl, dtl.heightForWidth(self._OW - 40 - 12))
            lay.addWidget(self._detail)

        row = QHBoxLayout(); row.setSpacing(8)

        yes = QPushButton("▸  CONFIRM")
        yes.setFixedHeight(32)
        yes.setFont(hud_font(9, QFont.Weight.Bold))
        yes.setCursor(Qt.CursorShape.PointingHandCursor)
        yes.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.ACC};
                border: 1px solid {C.ACC}; border-radius: 3px; }}
            QPushButton:hover {{ background: rgba(255,107,0,40); }}
        """)
        yes.clicked.connect(self._confirm)
        row.addWidget(yes)

        if self._fields:
            self._edit_btn = _hud_button("✎  EDIT")
            self._edit_btn.clicked.connect(self._start_edit)
            row.addWidget(self._edit_btn)

        no = QPushButton("CANCEL")
        no.setFixedHeight(32)
        no.setFont(hud_font(9))
        no.setCursor(Qt.CursorShape.PointingHandCursor)
        no.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        no.clicked.connect(lambda: self.answered.emit(False, None))
        row.addWidget(no)
        lay.addLayout(row)
        self._row = row

        # Default focus on CANCEL: if someone hits Enter without reading, the
        # safe answer wins.
        no.setDefault(True)
        no.setFocus()

    def _scroll(self, inner: QWidget, height: int) -> QScrollArea:
        """`inner` at its full height, or as much of it as the window has room for."""
        p = self.parentWidget()
        room = max(160, (p.height() if p is not None else 800) - 190)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        area.viewport().setStyleSheet("background: transparent;")
        area.setWidget(inner)
        area.setFixedHeight(min(height + 4, room))
        return area

    def _start_edit(self):
        if self._form is not None:
            return
        try:
            from core.confirm import begin_edit
            begin_edit()                    # no countdown while typing
        except Exception:
            pass
        if self._detail is not None:
            self._detail.hide()
        self._form = _FieldForm(self._fields, self)
        box = self._scroll(self._form, self._form.sizeHint().height())
        self._lay.insertWidget(self._lay.indexOf(self._detail) + 1 if self._detail else 2, box)
        box.show()                   # a child added after show() starts hidden
        self._edit_btn.setEnabled(False)
        self.setFixedWidth(self._OW_EDIT)
        _recentre(self)
        self._form.focus_first()

    def _confirm(self):
        self.answered.emit(True, self._form.values() if self._form is not None else None)


class EditPanel(_HudOverlay):
    """A draft you can change before anything happens to it.

    Plugins describe it as plain data (core/addons.edit): a title, editable
    fields and action buttons such as SAVE TO DRAFTS or SEND. A button's callback
    runs on a worker thread with the edited values — never on the Qt thread — and
    its one-line result comes back here through a signal. Anything irreversible
    (sending an email) still goes through core/confirm.py's banner, so this panel
    never sends on its own."""

    _done = pyqtSignal(str, bool, bool)    # message, ok, close afterwards
    _OW = 560

    def __init__(self, spec: dict, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            EditPanel {{
                background: rgba(0, 6, 10, 248);
                border: 1px solid {C.PRI};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)
        self._spec = spec
        self._buttons: list[QPushButton] = []
        self._done.connect(self._on_done)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        hdr = QLabel("✎  " + str(spec.get("title") or "EDIT").upper())
        hdr.setFont(hud_font(11, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)
        if spec.get("note"):
            note = QLabel(str(spec["note"]))
            note.setWordWrap(True)
            note.setFont(hud_font(8))
            note.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(note)

        self._form = _FieldForm(spec.get("fields") or [], self)
        lay.addWidget(self._form)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(hud_font(8))
        self._status.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(self._status)

        row = QHBoxLayout(); row.setSpacing(8)
        for i, action in enumerate(spec.get("actions") or []):
            b = _hud_button(str(action.get("label") or "OK"), primary=bool(action.get("primary")))
            b.clicked.connect(lambda _=False, a=action: self._run(a))
            row.addWidget(b)
            self._buttons.append(b)
        copy_key = spec.get("copy")
        if copy_key:
            c = _hud_button("COPY")
            c.clicked.connect(lambda _=False, k=copy_key: self._copy(k))
            row.addWidget(c)
        close = _hud_button("CLOSE")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)

    def _copy(self, key: str):
        text = self._form.values().get(key, "")
        QApplication.clipboard().setText(text)
        self._status.setText("Copied ✓")

    def _run(self, action: dict):
        fn = action.get("run")
        if not callable(fn):
            return
        values = self._form.values()
        for b in self._buttons:
            b.setEnabled(False)
        self._status.setText(str(action.get("busy") or "Working…"))
        self._status.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        close_after = bool(action.get("close", True))

        def worker():
            try:
                res = fn(values)
                ok, msg = (bool(res[0]), str(res[1])) if isinstance(res, tuple) else (True, str(res or "Done ✓"))
            except Exception as e:
                ok, msg = False, f"Failed: {e}"
            self._done.emit(msg, ok, close_after and ok)

        threading.Thread(target=worker, daemon=True, name="edit-panel").start()

    def _on_done(self, msg: str, ok: bool, close: bool):
        self._status.setText(msg)
        self._status.setStyleSheet(f"color: {C.PRI if ok else '#ff6b6b'}; background: transparent;")
        for b in self._buttons:
            b.setEnabled(True)
        if close:
            QTimer.singleShot(1500, self.close)


class WhatsNewOverlay(_HudOverlay):
    """WHAT'S NEW — the changelog from core/edition.py. Opens once by itself after
    each update, and whenever the version label in the header is clicked."""

    _OW = 560

    def __init__(self, parent=None, on_help=None):
        super().__init__(parent)
        from core import edition
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            WhatsNewOverlay {{
                background: rgba(0, 6, 10, 248);
                border: 1px solid {C.PRI};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 16, 22, 16)
        lay.setSpacing(8)

        hdr = QLabel(f"✦  WHAT'S NEW  ·  {edition.tag()}")
        hdr.setFont(hud_font(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)
        since = edition.marks_since_seen()
        sub = QLabel(f"{edition.edition_name()}  ·  updated {edition.DATE}"
                     + (f"  ·  {since} updates since you last looked" if since > 1 else ""))
        sub.setFont(hud_font(8))
        sub.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(sub)

        body = QWidget()
        body.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 4, 6, 4)
        bl.setSpacing(4)
        for i, entry in enumerate(edition.CHANGELOG):
            fresh = i < max(since, 1)
            head = QLabel(f"{edition.entry_tag(entry['version'])}  —  {entry['date']}" + ("   (this Mark)" if i == 0 else ""))
            head.setFont(hud_font(9, QFont.Weight.Bold))
            head.setStyleSheet(f"color: {C.PRI if fresh else C.TEXT_MED}; background: transparent;"
                               "margin-top: 6px;")
            bl.addWidget(head)
            for item in entry["items"]:
                row = QLabel("•  " + item)
                row.setWordWrap(True)
                row.setFont(hud_font(9 if i == 0 else 8))
                row.setStyleSheet(f"color: {C.TEXT if i == 0 else C.TEXT_DIM}; background: transparent;")
                bl.addWidget(row)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; }"
            f"QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}"
            f"QScrollBar::handle:vertical {{ background: {C.PRI_DIM}; border-radius: 3px; min-height: 30px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }")
        scroll.setWidget(body)
        scroll.setMinimumHeight(330)
        lay.addWidget(scroll, 1)

        tip = QLabel('Say "what\'s new?" any time, or click the version in the header.')
        tip.setFont(hud_font(8))
        tip.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(tip)
        row = QHBoxLayout()
        if on_help is not None:
            what = _hud_button("WHAT CAN I SAY?")
            what.clicked.connect(lambda _=False: (self.close(), on_help()))
            row.addWidget(what)
        row.addStretch(1)
        close = _hud_button("CLOSE", primary=True)
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)


class NoticeStack(QWidget):
    """Cards that stay until dismissed — how JARVIS tells you things while you are
    busy (talking to someone, on a call, gaming) or away. Anchored top-right, under
    the header; newest on top; at most four shown with a '+N more' line."""

    _W = 340
    _MAX_SHOWN = 4
    KIND_COLOUR = {"email": "ACC", "event": "GREEN", "todo": "PRI", "agent": "ACC2",
                   "task": "ACC2", "error": "MUTED_C", "info": "PRI"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("background: transparent;")
        self.setFixedWidth(self._W)
        self._items: list[dict] = []
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self.hide()

    def add(self, title: str, text: str, kind: str = "info", action=None) -> None:
        """action: optional (label, callback), a button on the card that fixes the problem."""
        # The same notice again replaces the old one (moved to the top), so a repeating failure is one card.
        self._items = [i for i in self._items if not (i["title"] == title and i["kind"] == kind)]
        self._items.insert(0, {"title": title, "text": text, "kind": kind,
                               "at": time.strftime("%H:%M"), "action": action})
        del self._items[30:]
        self._rebuild()

    def _dismiss(self, item: dict) -> None:
        if item in self._items:
            self._items.remove(item)
        self._rebuild()

    def clear(self) -> None:
        self._items.clear()
        self._rebuild()

    def count(self) -> int:
        return len(self._items)

    def _card(self, item: dict) -> QWidget:
        col = getattr(C, self.KIND_COLOUR.get(item["kind"], "PRI"), C.PRI)
        card = QFrame()
        card.setStyleSheet(f"QFrame {{ background: rgba(0, 8, 14, 238); border: 1px solid {C.BORDER_B};"
                           f" border-left: 3px solid {col}; border-radius: 4px; }}")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 7, 8, 8)
        lay.setSpacing(2)
        top = QHBoxLayout()
        t = QLabel(item["title"].upper()[:48])
        t.setFont(hud_font(8, QFont.Weight.Bold))
        t.setStyleSheet(f"color: {col}; background: transparent; border: none;")
        top.addWidget(t, 1)
        when = QLabel(item["at"])
        when.setFont(hud_font(7))
        when.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        top.addWidget(when)
        x = QPushButton("✕")
        x.setFixedSize(20, 20)
        x.setCursor(Qt.CursorShape.PointingHandCursor)
        x.setToolTip("Dismiss")
        x.setStyleSheet(f"QPushButton {{ color: {C.TEXT_MED}; background: transparent; border: none; }}"
                        f"QPushButton:hover {{ color: {C.TEXT}; }}")
        x.clicked.connect(lambda _=False, it=item: self._dismiss(it))
        top.addWidget(x)
        lay.addLayout(top)
        body_text = item["text"].strip()
        if body_text:
            lines = body_text.splitlines()
            short = "\n".join(lines[:4])[:280] + ("…" if len(lines) > 4 or len(body_text) > 280 else "")
            b = QLabel(short)
            b.setWordWrap(True)
            b.setFont(hud_font(8))
            b.setToolTip(body_text[:1500])
            b.setStyleSheet(f"color: {C.TEXT}; background: transparent; border: none;")
            lay.addWidget(b)
        act = item.get("action")
        if act:
            row = QHBoxLayout()
            row.addStretch(1)
            fix = _hud_button(str(act[0]), primary=True, colour=col)
            fix.setFixedHeight(24)
            fix.clicked.connect(lambda _=False, it=item, fn=act[1]: (fn(), self._dismiss(it)))
            row.addWidget(fix)
            lay.addLayout(row)
        return card

    def _rebuild(self) -> None:
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        if not self._items:
            self.hide()
            return
        for item in self._items[:self._MAX_SHOWN]:
            card = self._card(item)
            self._lay.addWidget(card)
            card.show()   # else the size hint below ignores it until the next event loop
        if len(self._items) > 1:
            row = QHBoxLayout()
            more = len(self._items) - self._MAX_SHOWN
            lbl = QLabel(f"+{more} more" if more > 0 else "")
            lbl.setFont(hud_font(7))
            lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            row.addWidget(lbl, 1)
            clr = _hud_button("CLEAR ALL")
            clr.setFixedHeight(24)
            clr.clicked.connect(self.clear)
            row.addWidget(clr)
            holder = QWidget()
            holder.setStyleSheet("background: transparent;")
            holder.setLayout(row)
            self._lay.addWidget(holder)
            holder.show()
        self.show()
        self.place()
        QTimer.singleShot(0, self.place)

    def place(self) -> None:
        p = self.parentWidget()
        if p is None:
            return
        self._lay.activate()
        self.resize(self._W, self.sizeHint().height())
        self.move(max(0, p.width() - self._W - 16), 64)   # below the header bar
        self.raise_()


class AudioDeviceOverlay(_HudOverlay):
    """Choose which microphone JARVIS listens to and which speakers it uses.

    Both audio streams used to open with no `device=` at all, so they always
    took the OS default — which on Windows moves by itself the moment a headset
    is plugged in. 'JARVIS can't hear me' is usually 'JARVIS is listening to the
    webcam'."""

    picked = pyqtSignal()      # emitted after Apply, when something changed

    # THESE EXIST BECAUSE QTimer.singleShot FROM A WORKER THREAD NEVER FIRES.
    #
    # The first version posted results back with `QTimer.singleShot(0, fn)` from
    # inside the audio thread. A QTimer belongs to the thread that creates it,
    # and that thread has no event loop — so the timer was created, never ran,
    # and the panel sat on "Speak now…" for ever while the recording finished
    # silently behind it. Reported as "I saw no sign of anything at all", which
    # is precisely what it looked like.
    #
    # A signal is the thread-safe way across: Qt queues it onto the receiving
    # object's thread, which for a widget is the GUI thread. Both carry only
    # plain values — never a widget — because the widgets belong to the GUI
    # thread and the worker must not touch them even to pass them along.
    _level_seen = pyqtSignal(int)          # 0-100, while recording
    _test_result = pyqtSignal(str, bool)   # sentence, was it good

    _OW = 460

    def __init__(self, parent=None):
        super().__init__(parent)
        from core.audio_devices import list_devices, DEFAULT_LABEL
        from memory.config_manager import get_input_device, get_output_device

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            AudioDeviceOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("🎧  AUDIO DEVICES")
        hdr.setFont(hud_font(12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        _combo_css = (
            f"QComboBox {{ background: #000d12; color: {C.TEXT}; "
            f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
            f"QComboBox:hover {{ border-color: {C.BORDER_B}; }}"
            f"QComboBox QAbstractItemView {{ background: #000d12; color: {C.TEXT}; "
            f"selection-background-color: {C.PRI_GHO}; border: 1px solid {C.BORDER}; }}"
        )

        _test_css = (
            f"QPushButton {{ background: transparent; color: {C.TEXT_DIM}; "
            f"border: 1px solid {C.BORDER}; border-radius: 3px; }}"
            f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI_DIM}; }}"
            f"QPushButton:disabled {{ color: {C.BORDER}; }}"
        )

        def _row(label: str, kind: str, current: str) -> QComboBox:
            cap = QLabel(label)
            cap.setFont(hud_font(8))
            cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(cap)

            box = QComboBox()
            box.setFont(hud_font(9))
            box.setFixedHeight(30)
            box.setStyleSheet(_combo_css)
            # The list is served from a cache warmed on a background thread at
            # startup, so opening this panel never blocks the Qt thread on the
            # host audio API.
            box.addItem(DEFAULT_LABEL, "")
            for name in list_devices(kind):
                box.addItem(name, name)
            idx = box.findData(current) if current else 0
            box.setCurrentIndex(idx if idx >= 0 else 0)
            if current and idx < 0:
                # Saved device is not plugged in right now. Show it rather than
                # silently resetting the user's choice to default.
                box.addItem(f"{current}  (not connected)", current)
                box.setCurrentIndex(box.count() - 1)

            # THE ONE CHECK THE STARTUP PROBE CANNOT MAKE.
            #
            # core/audio_devices decides at launch whether a device opens and
            # whether it moves audio, and it does that with silence. A muted
            # microphone, a level slider at zero and a privacy shutter all pass
            # every one of those tests and still deliver a flat line — the only
            # thing that separates them from a working microphone is a person
            # speaking into it.
            #
            # So the button is here, beside the dropdown, in the panel somebody
            # opens when JARVIS cannot hear them. It replaces a loose
            # `ses_testi.py` in the project root that nobody would ever find.
            btn_row = QHBoxLayout(); btn_row.setSpacing(6)
            btn_row.addWidget(box, 1)
            test = QPushButton("TEST")
            test.setFixedSize(64, 30)
            test.setFont(hud_font(8, QFont.Weight.Bold))
            test.setCursor(Qt.CursorShape.PointingHandCursor)
            test.setStyleSheet(_test_css)
            btn_row.addWidget(test)
            lay.addLayout(btn_row)

            # A meter, because a static label is indistinguishable from a hang.
            # Three seconds of "Speak now" with nothing moving was reported as
            # "I saw no sign of anything" — correctly, since nothing on screen
            # responded to the user's voice.
            meter = QProgressBar()
            meter.setRange(0, 100)
            meter.setValue(0)
            meter.setTextVisible(False)
            meter.setFixedHeight(6)
            meter.setStyleSheet(
                f"QProgressBar {{ background: #000d12; border: 1px solid {C.BORDER}; "
                f"border-radius: 3px; }}"
                f"QProgressBar::chunk {{ background: {C.PRI}; border-radius: 2px; }}")
            meter.hide()
            lay.addWidget(meter)

            result = QLabel("")
            result.setWordWrap(True)
            result.setFont(hud_font(7))
            result.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(result)

            test.clicked.connect(
                lambda _=False, k=kind, b=box, t=test, r=result, m=meter:
                    self._run_test(k, b, t, r, m))
            return box

        # Which row is being tested right now. One at a time — the button is
        # disabled for the duration — so a single slot is enough, and it keeps
        # widgets off the signal payload.
        self._active = None                # (button, label, meter)
        self._level_seen.connect(self._on_level)
        self._test_result.connect(self._on_result)

        self._in_box  = _row("MICROPHONE — what JARVIS hears you with",
                             "input", get_input_device())
        lay.addSpacing(4)
        self._out_box = _row("SPEAKERS — what JARVIS talks through",
                             "output", get_output_device())

        # ── Output volume, beside the output device ──────────────────────────
        #
        # Choosing "Realtek(R) Audio" here and finding it far too quiet used to
        # mean leaving this panel, opening the system sound settings, finding
        # the same endpoint again and moving a slider there. The volume belongs
        # next to the device it applies to.
        _vol_now = None
        try:
            from core.audio_devices import get_output_volume
            # The SELECTED output, not the system default. Somebody puts the
            # assistant on their speakers and keeps everything else in their
            # headphones; a slider labelled with one device that moves the
            # other is worse than no slider at all.
            _vol_now = get_output_volume(self._out_box.currentData() or "")
        except Exception:
            pass

        if _vol_now is not None:
            vcap = QLabel("OUTPUT VOLUME")
            vcap.setFont(hud_font(8))
            vcap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addSpacing(4)
            lay.addWidget(vcap)

            vrow = QHBoxLayout(); vrow.setSpacing(8)
            self._vol = QSlider(Qt.Orientation.Horizontal)
            self._vol.setRange(0, 100)
            self._vol.setValue(int(_vol_now))
            self._vol.setFixedHeight(22)
            self._vol.setStyleSheet(
                f"QSlider::groove:horizontal {{ background: #000d12; height: 4px; "
                f"border: 1px solid {C.BORDER}; border-radius: 2px; }}"
                f"QSlider::sub-page:horizontal {{ background: {C.PRI_DIM}; "
                f"border-radius: 2px; }}"
                f"QSlider::handle:horizontal {{ background: {C.PRI}; width: 10px; "
                f"margin: -5px 0; border-radius: 5px; }}")
            self._vol_lbl = QLabel(f"{int(_vol_now)}%")
            self._vol_lbl.setFont(hud_font(8))
            self._vol_lbl.setFixedWidth(40)
            self._vol_lbl.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
            vrow.addWidget(self._vol, 1)
            vrow.addWidget(self._vol_lbl)
            lay.addLayout(vrow)

            # valueChanged fires for every pixel of a drag, and each one is a
            # COM call into the audio endpoint. sliderReleased fires once, when
            # the user has decided — the label still follows the handle so the
            # number moves while they drag.
            self._vol.valueChanged.connect(
                lambda v: self._vol_lbl.setText(f"{v}%"))
            self._vol.sliderReleased.connect(self._apply_volume)
            self._out_box.currentIndexChanged.connect(
                lambda _i: self._volume_follows_device())

        note = QLabel("Applying reconnects the session. Your conversation is kept.")
        note.setWordWrap(True)
        note.setFont(hud_font(7))
        note.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addSpacing(6)
        lay.addWidget(note)

        row = QHBoxLayout(); row.setSpacing(8)
        ok = QPushButton("▸  APPLY")
        ok.setFixedHeight(32)
        ok.setFont(hud_font(9, QFont.Weight.Bold))
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """)
        ok.clicked.connect(self._apply)
        row.addWidget(ok)

        cancel = QPushButton("CLOSE")
        cancel.setFixedHeight(32)
        cancel.setFont(hud_font(9))
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel.clicked.connect(self.hide)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _apply_volume(self):
        """Set the system output volume from the slider, off the Qt thread.

        The Windows path goes through COM, which can block for tens of
        milliseconds; that is not long enough to see but is long enough to
        stutter a drag, and there is no reason to make the interface wait for
        it.
        """
        import threading
        value = self._vol.value()
        device = self._out_box.currentData() or ""

        def _work():
            from core import audio_devices
            if not audio_devices.set_output_volume(value, device):
                print(f"[Audio] the volume of '{device}' could not be set "
                      f"to {value}%")

        threading.Thread(target=_work, daemon=True, name="audio-volume").start()

    def _volume_follows_device(self):
        """Re-read the slider when the chosen output changes.

        Each device keeps its own level, so leaving the handle where it was
        would show the previous device's volume against the new device's name —
        and the next drag would then jump it there.
        """
        if not hasattr(self, "_vol"):
            return
        try:
            from core.audio_devices import get_output_volume
            now = get_output_volume(self._out_box.currentData() or "")
        except Exception:
            now = None
        if now is None:
            return
        self._vol.blockSignals(True)
        self._vol.setValue(int(now))
        self._vol.blockSignals(False)
        self._vol_lbl.setText(f"{int(now)}%")

    def _run_test(self, kind, box, button, label, meter=None):
        """Record or play for real, off the Qt thread.

        Both calls block for seconds — recording waits for the user to speak,
        the tone waits for itself — and doing that on the Qt thread freezes the
        HUD, which is the mistake Mark LV already paid for once with a 2.1
        second wake-word import in the settings drawer.

        Results come back by signal, not by timer. See the note on
        `_level_seen` above for why that distinction is the whole feature.
        """
        import threading

        name = box.currentData() or ""
        self._active = (button, label, meter)
        button.setEnabled(False)
        label.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        label.setText("Speak now…" if kind == "input" else "Playing a tone…")
        if meter is not None and kind == "input":
            meter.setValue(0)
            meter.show()

        def _work():
            from core import audio_devices
            try:
                if kind == "input":
                    res = audio_devices.measure_input(
                        name,
                        on_level=lambda f: self._level_seen.emit(int(f * 100)))
                    text = f"peak {res['peak']}  —  {res['verdict']}"
                else:
                    res = audio_devices.play_tone(name)
                    text = res["verdict"]
                good = bool(res.get("ok", False))
            except Exception as e:
                text, good = f"The test itself failed: {e}", False
            self._test_result.emit(text, good)

        threading.Thread(target=_work, daemon=True, name=f"audio-test-{kind}").start()

    def _on_level(self, value: int):
        """A live level, already on the GUI thread thanks to the signal."""
        if self._active and self._active[2] is not None:
            self._active[2].setValue(max(0, min(100, value)))

    def _on_result(self, text: str, good: bool):
        if not self._active:
            return
        button, label, meter = self._active
        self._active = None
        button.setEnabled(True)
        if meter is not None:
            meter.setValue(0)
            meter.hide()
        label.setStyleSheet(
            f"color: {C.PRI if good else C.TEXT_DIM}; background: transparent;")
        label.setText(text)

    def _apply(self):
        from memory.config_manager import (
            get_input_device, get_output_device,
            save_input_device, save_output_device,
        )
        new_in  = self._in_box.currentData()  or ""
        new_out = self._out_box.currentData() or ""
        changed = (new_in != get_input_device()) or (new_out != get_output_device())
        save_input_device(new_in)
        save_output_device(new_out)
        self.hide()
        # Only rebuild the session if something actually moved — a no-op Apply
        # should not cost a reconnect.
        if changed:
            self.picked.emit()


class MemoryOverlay(_HudOverlay):
    """What Jarvis remembers: search it, correct it, forget it.

    Each fact opens to show where it came from and what it was before. A memory you cannot inspect
    is a memory you cannot trust, so everything the assistant keeps about a person can be changed
    or removed here. The rules are in memory/browse.py; this class only draws them."""

    _OW, _LIST_H, _SHOWN = 640, 430, 60
    _origin_sig = pyqtSignal(str, str, object)      # category, key, {"said", "lines"}
    _todo_sig = pyqtSignal(object)                  # what deserves a look (memory/review.py)

    def __init__(self, parent=None, search: str = ""):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            MemoryOverlay {{
                background: rgba(0, 6, 10, 246);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)
        self._open: tuple[str, str] | None = None   # the fact that is unfolded
        self._mode = ""                             # "", "edit" or "forget" for that fact
        self._origin: dict | None = None
        self._origin_sig.connect(self._on_origin)
        self._todo: list[dict] = []
        self._todo_sig.connect(self._on_todo)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)
        lay.addWidget(self._label("🧠  WHAT JARVIS REMEMBERS", 12, C.PRI, bold=True))

        self._search = QLineEdit(search)
        self._search.setPlaceholderText("Search: a name, a place, a topic…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedHeight(30)
        self._search.setFont(hud_font(9))
        self._search.setStyleSheet(self._field_css())
        lay.addWidget(self._search)
        # A short wait, so a long list isn't redrawn for every letter.
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(150)
        self._typing.timeout.connect(self._searched)
        self._search.textChanged.connect(lambda _t: self._typing.start())

        self._count = self._label("", 7, C.TEXT_DIM)
        lay.addWidget(self._count)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFixedHeight(self._LIST_H)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(f"QScrollArea {{ border: 1px solid {C.BORDER}; border-radius: 3px; "
                                   f"background: transparent; }}")
        lay.addWidget(self._scroll)
        lay.addWidget(self._button("CLOSE", self.hide))
        self._fill()
        self._look_over()

    # ── small parts ──
    @staticmethod
    def _field_css() -> str:
        return (f"QLineEdit {{ background: {C.DARK}; color: {C.TEXT}; border: 1px solid {C.BORDER}; "
                f"border-radius: 3px; padding: 3px 8px; }} QLineEdit:focus {{ border-color: {C.PRI}; }}")

    @staticmethod
    def _label(text: str, size: int, color: str, bold: bool = False) -> QLabel:
        lb = QLabel(text)
        lb.setTextFormat(Qt.TextFormat.PlainText)   # a stored value is never markup
        lb.setWordWrap(True)
        lb.setFont(hud_font(size, QFont.Weight.Bold) if bold else hud_font(size))
        lb.setStyleSheet(f"color: {color}; background: transparent;")
        return lb

    @staticmethod
    def _button(text: str, slot, hover: str = "", tip: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setMinimumHeight(24)
        b.setFont(hud_font(8))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        b.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED}; padding: 2px 10px;
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {hover or C.TEXT}; border-color: {hover or C.BORDER_B}; }}
        """)
        b.clicked.connect(lambda _=False: slot())
        return b

    def _later(self, fn) -> None:
        """Redraw on the next turn of the event loop: a redraw destroys the button that was clicked."""
        QTimer.singleShot(0, fn)

    # ── the list ──
    def show_search(self, search: str) -> None:
        self._search.setText(search)
        self._typing.stop()
        self._searched()

    def _searched(self) -> None:
        self._open, self._mode = None, ""
        self._fill()
        self._scroll.verticalScrollBar().setValue(0)

    def _fill(self) -> None:
        from memory import browse
        at = self._scroll.verticalScrollBar().value()
        search = self._search.text().strip()
        try:
            rows = browse.rows(search)
            problem = ""
        except Exception as e:
            rows, problem = [], f"The memory can't be read right now ({type(e).__name__})."
        if problem:
            self._count.setText(problem)
        elif search:
            self._count.setText(f"{len(rows)} matching")
        else:
            self._count.setText(f"{len(rows)} facts, newest first. Click one to see where it came from, correct it or "
                                f"forget it. If sync is on, a change reaches your other devices by itself.")
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        col = QVBoxLayout(inner)
        col.setContentsMargins(8, 8, 8, 8)
        col.setSpacing(4)
        if self._todo and not search and not problem:
            col.addWidget(self._review_box())
        for r in rows[:self._SHOWN]:
            col.addWidget(self._row(r))
        if len(rows) > self._SHOWN:
            col.addWidget(self._label(f"{len(rows) - self._SHOWN} more: search to narrow it down.", 8, C.TEXT_DIM))
        if not rows and not problem:
            col.addWidget(self._label("Nothing about that." if search else "Nothing stored yet.", 9, C.TEXT_MED))
        col.addStretch()
        self._scroll.setWidget(inner)               # the old list is deleted by Qt
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(at))

    # ── what deserves a look ──
    def _look_over(self) -> None:
        """Every fact is compared with the others: beside the window, not in it."""
        def look():
            from memory import review
            try:
                todo = review.items()
            except Exception as e:
                print(f"[Memory] review: {e}")
                todo = []
            try:
                self._todo_sig.emit(todo)
            except RuntimeError:
                pass                                # the panel was closed meanwhile
        threading.Thread(target=look, name="memory-review", daemon=True).start()

    def _on_todo(self, todo: list) -> None:
        if todo != self._todo:
            self._todo = todo
            if self._mode != "edit":                # don't wipe what is being typed
                self._fill()

    def _review_box(self) -> QWidget:
        box = QFrame()
        box.setObjectName("review")
        box.setStyleSheet(f"QFrame#review {{ border: 1px solid {C.ACC2}; border-radius: 3px; }}")
        col = QVBoxLayout(box)
        col.setContentsMargins(8, 6, 8, 8)
        col.setSpacing(4)
        col.addWidget(self._label(f"WORTH A LOOK · {len(self._todo)}", 8, C.ACC2, bold=True))
        for item in self._todo:
            col.addWidget(self._label(item["question"], 8, C.TEXT_MED))
            for f in item["facts"]:
                col.addWidget(self._label(f"{f['title']}: {f['value']}  ({f['updated'] or 'no date'})", 9, C.TEXT))
            bar = QHBoxLayout()
            bar.setSpacing(6)
            for choice, label in item["choices"]:
                bar.addWidget(self._button(label, lambda i=item["id"], c=choice: self._settle(i, c),
                                           C.RED if choice == "gone" else C.PRI))
            bar.addStretch()
            col.addLayout(bar)
        return box

    def _settle(self, ident: str, choice: str) -> None:
        from memory import review
        try:
            review.settle(ident, choice)
        except LookupError:
            pass                                    # answered elsewhere, or the fact changed: look again
        except Exception as e:
            self._count.setText(f"That didn't work, nothing was changed: {str(e)[:120]}")
            return
        self._todo = [i for i in self._todo if i["id"] != ident]
        self._open, self._mode = None, ""
        self._later(self._fill)
        self._look_over()

    def _row(self, r: dict) -> QWidget:
        ref = (r["category"], r["key"])
        opened = ref == self._open
        box = QFrame()
        box.setObjectName("fact")
        box.setStyleSheet(f"QFrame#fact {{ border: 1px solid {C.PRI if opened else 'transparent'}; border-radius: 3px; }}")
        col = QVBoxLayout(box)
        col.setContentsMargins(6, 4, 6, 4)
        col.setSpacing(4)

        top = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(self._label(r["title"], 8, C.TEXT_MED))
        text.addWidget(self._label(r["value"], 9, C.TEXT))
        top.addLayout(text, 1)
        meta = self._label(f"{r['label']}\n{r['updated'] or 'no date'}", 7, C.TEXT_DIM)
        meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta.setFixedWidth(130)
        top.addWidget(meta)
        more = self._button("−" if opened else "+", lambda: self._toggle(ref), tip="Close" if opened else "Open")
        more.setAccessibleName(f"{'Close' if opened else 'Open'} {r['title']}")
        more.setFixedWidth(30)
        top.addWidget(more)
        col.addLayout(top)
        # The whole line opens it, not only the button.
        box.setCursor(Qt.CursorShape.PointingHandCursor)
        box.mouseReleaseEvent = lambda e: self._toggle(ref) if not (opened and self._mode) else None
        if opened:
            self._details(col, r)
        return box

    def _details(self, col, r: dict) -> None:
        cat, key = ref = (r["category"], r["key"])
        col.addWidget(self._label(f"Source: {r['source']}. Last confirmed {r['updated'] or 'at an unknown date'}.",
                                  8, C.TEXT_MED))
        if self._origin is None:
            col.addWidget(self._label("Looking for where it was said…", 8, C.TEXT_DIM))
        elif self._origin["said"]:
            col.addWidget(self._label("Probably from: " + self._origin["said"][:260], 8, C.TEXT_DIM))
        else:
            col.addWidget(self._label("No matching line in this computer's conversation log.", 8, C.TEXT_DIM))
        if r["replaced_by_newer"]:
            col.addWidget(self._label("There is a newer fact about the same thing, so Jarvis goes by that one.", 8, C.ACC2))
        for old in r["earlier"]:
            line = QHBoxLayout()
            until = f" (until {old['until']})" if old.get("until") else ""
            line.addWidget(self._label(f"Before: {old['value']}{until}", 8, C.TEXT_MED), 1)
            rm = self._button("✕", lambda v=old["value"]: self._do("forget_earlier", ref, v), C.RED, "Forget this older value")
            rm.setAccessibleName(f"Forget the older value {old['value']}")
            rm.setFixedWidth(30)
            line.addWidget(rm)
            col.addLayout(line)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        if self._mode == "edit":
            field = QLineEdit(r["value"])
            field.setMaxLength(380)
            field.setFont(hud_font(9))
            field.setStyleSheet(self._field_css())
            col.addWidget(field)
            QTimer.singleShot(0, field.setFocus)
            field.returnPressed.connect(lambda: self._do("correct", ref, field.text(), False))
            bar.addWidget(self._button("IT CHANGED", lambda: self._do("correct", ref, field.text(), False), C.PRI,
                                       "Save, and keep the old value as history"))
            bar.addWidget(self._button("IT WAS WRONG", lambda: self._do("correct", ref, field.text(), True), C.PRI,
                                       "Save, and forget the old value"))
            bar.addWidget(self._button("CANCEL", lambda: self._set_mode("")))
        elif self._mode == "forget":
            n = (self._origin or {}).get("lines", 0)
            col.addWidget(self._label("Forget this and its older values? Jarvis won't pick it up again by himself. This "
                                      "can't be undone.", 8, C.TEXT))
            bar.addWidget(self._button("FORGET IT", lambda: self._do("forget", ref, False), C.RED))
            if n:
                bar.addWidget(self._button(f"ALSO {n} CONVERSATION LINE{'S' if n != 1 else ''}",
                                           lambda: self._do("forget", ref, True), C.RED,
                                           "Also blank the lines, day summaries and session notes that repeat it"))
            bar.addWidget(self._button("CANCEL", lambda: self._set_mode("")))
        else:
            if r["editable"]:
                bar.addWidget(self._button("CORRECT", lambda: self._set_mode("edit"), C.PRI))
            bar.addWidget(self._button("FORGET", lambda: self._set_mode("forget"), C.RED))
        bar.addStretch()
        col.addLayout(bar)

    # ── what the buttons do ──
    def _toggle(self, ref: tuple[str, str]) -> None:
        self._open, self._mode, self._origin = (None if ref == self._open else ref), "", None
        if self._open:                              # the log can be long: read it beside the window
            def look():
                from memory import browse
                try:
                    found = browse.origin(*ref)
                except Exception as e:
                    print(f"[Memory] origin: {e}")
                    found = {"said": "", "lines": 0}
                try:
                    self._origin_sig.emit(*ref, found)
                except RuntimeError:
                    pass                            # the panel was closed meanwhile
            threading.Thread(target=look, name="memory-origin", daemon=True).start()
        self._later(self._fill)

    def _on_origin(self, cat: str, key: str, found: dict) -> None:
        if (cat, key) == self._open:
            self._origin = found
            if self._mode != "edit":                # don't wipe what is being typed
                self._fill()

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._later(self._fill)

    def _do(self, what: str, ref: tuple[str, str], *args) -> None:
        from memory import browse
        try:
            getattr(browse, what)(*ref, *args)
        except Exception as e:
            self._count.setText(f"That didn't work, nothing was changed: {str(e)[:120]}")
            return
        self._mode = ""
        if what != "forget_earlier":
            self._open = None
        self._later(self._fill)
        self._look_over()


class _ScrollSafeCombo(QComboBox):
    """A dropdown that does not change when you scroll past it.

    Qt's default is that a combo box under the pointer swallows the wheel and
    steps its own value with it. Inside a scrolling panel that is not a
    convenience, it is a trap: scrolling down the list of settings silently
    changes whichever ones the pointer crossed on the way, and nothing on screen
    says so. It was reported as "selections move around when I scroll", and it
    is the same bug every Qt settings panel has until somebody fixes it.

    The wheel is only accepted when the box has been clicked into. Otherwise the
    event is passed up, which is what makes the panel scroll instead.
    """

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        # StrongFocus so it can still be tabbed to and used from the keyboard;
        # the wheel is gated on having focus, not on being focusable.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()




class ClipboardPanel(QWidget):
    """Floating panel shown when text is copied — offers quick Jarvis actions."""

    action_requested = pyqtSignal(str)
    _W, _H = 326, 112

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            ClipboardPanel {{
                background: rgba(0, 8, 14, 248);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)
        self._clip_text = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 7)
        lay.setSpacing(4)

        hdr = QHBoxLayout(); hdr.setSpacing(4)
        icon_lbl = QLabel("◈  CLIPBOARD DETECTED")
        icon_lbl.setFont(hud_font(7, QFont.Weight.Bold))
        icon_lbl.setStyleSheet(f"color: {C.ACC2}; background: transparent;")
        hdr.addWidget(icon_lbl); hdr.addStretch()
        x_btn = QPushButton("✕")
        x_btn.setFixedSize(16, 16)
        x_btn.setFont(hud_font(8))
        x_btn.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        x_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        x_btn.clicked.connect(self.hide)
        hdr.addWidget(x_btn)
        lay.addLayout(hdr)

        self._preview = QLabel()
        self._preview.setFont(hud_font(8))
        self._preview.setStyleSheet(f"""
            color: {C.TEXT}; background: {C.PANEL2};
            border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 6px;
        """)
        self._preview.setWordWrap(False)
        self._preview.setFixedHeight(28)
        lay.addWidget(self._preview)

        btn_row = QHBoxLayout(); btn_row.setSpacing(4)
        _bs = (f"QPushButton {{ background: {C.PANEL2}; color: {C.TEXT_MED}; "
               f"border: 1px solid {C.BORDER}; border-radius: 2px; }}"
               f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.BORDER_B}; }}")
        for label, cmd_fmt in [
            ("TRANSLATE", "Translate this text to English: {text}"),
            ("SUMMARISE", "Summarise this: {text}"),
            ("EXPLAIN",   "Explain this: {text}"),
            ("FIX",       "Fix grammar and spelling: {text}"),
        ]:
            b = QPushButton(label)
            b.setFixedHeight(22)
            b.setFont(hud_font(7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(_bs)
            b.clicked.connect(lambda _, c=cmd_fmt: self._trigger(c))
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def _trigger(self, cmd_fmt: str):
        if self._clip_text:
            self.action_requested.emit(cmd_fmt.format(text=self._clip_text[:800]))
        self.hide()

    def show_clipboard(self, text: str):
        self._clip_text = text
        preview = text[:58].replace('\n', ' ')
        if len(text) > 58:
            preview += "…"
        self._preview.setText(f'"{preview}"')
        self.show(); self.raise_()
        self._dismiss_timer.start(8000)


class PluginSettingsOverlay(QWidget):
    """Floating overlay — renders per-plugin settings forms.

    Fully generic: it iterates the settings schemas a plugin declared via its
    PLUGIN_SETTINGS constant (delivered by PluginRegistry.settings_schemas) and
    builds a form for each. It knows NOTHING about any specific plugin, so the
    core stays clean and plugins remain pure drop-in — install a plugin that
    declares fields (e.g. the 3D-printer suite) and its section appears here;
    install none and this panel simply says there's nothing to configure.
    """

    _test_done = pyqtSignal(str, bool, str)   # namespace, ok, message
    _OW = 460

    def __init__(self, sections: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            PluginSettingsOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self._sections = sections or []
        self._widgets: dict[tuple, object] = {}    # (namespace, key) -> input widget
        self._types:   dict[tuple, str]    = {}     # (namespace, key) -> field type
        self._status_labels: dict[str, QLabel] = {} # namespace -> status QLabel
        self._test_done.connect(self._on_test_done)

        self._fs = (f"QLineEdit {{ background: #000d12; color: {C.TEXT}; "
                    f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
                    f"QLineEdit:focus {{ border: 1px solid {C.PRI}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 16)
        root.setSpacing(8)

        root.addWidget(self._lbl("⚙  PLUGIN SETTINGS", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        root.addWidget(sep)

        if not self._sections:
            root.addWidget(self._lbl(
                "No configurable plugins are installed.\nDrop a plugin that needs "
                "settings (like the 3D-printer suite) into the plugins folder and "
                "it will show up here.", 9, color=C.TEXT_DIM))
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setStyleSheet("QScrollArea { background: transparent; }")
            inner = QWidget()
            inner.setStyleSheet("background: transparent;")
            form = QVBoxLayout(inner)
            form.setContentsMargins(0, 0, 6, 0)
            form.setSpacing(6)
            for sec in self._sections:
                self._build_section(form, sec)
            form.addStretch(1)
            scroll.setWidget(inner)
            root.addWidget(scroll, 1)

        # ── bottom buttons ───────────────────────────────────────────────────
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        if self._sections:
            save_btn = QPushButton("▸  SAVE")
            save_btn.setFixedHeight(34)
            save_btn.setFont(hud_font(9, QFont.Weight.Bold))
            save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            save_btn.setStyleSheet(f"""
                QPushButton {{ background: transparent; color: {C.PRI};
                    border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
                QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
            """)
            save_btn.clicked.connect(self._save_all)
            btn_row.addWidget(save_btn)

        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(34)
        close_btn.setFont(hud_font(9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self.hide)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    # ── helpers ───────────────────────────────────────────────────────────────
    def _lbl(self, txt, fs=9, bold=False, color=C.PRI,
             align=Qt.AlignmentFlag.AlignLeft):
        w = QLabel(txt); w.setAlignment(align); w.setWordWrap(True)
        w.setFont(hud_font(fs,
                        QFont.Weight.Bold if bold else QFont.Weight.Normal))
        w.setStyleSheet(f"color: {color}; background: transparent;")
        return w

    def _build_section(self, form: QVBoxLayout, sec: dict):
        ns     = sec.get("namespace") or sec.get("plugin") or "plugin"
        title  = sec.get("title") or ns
        fields = sec.get("fields") or []
        values = sec.get("values") or {}

        form.addSpacing(4)
        form.addWidget(self._lbl(title, 10, True, C.PRI))

        for field in fields:
            if not isinstance(field, dict) or not field.get("key"):
                continue
            key   = field["key"]
            ftype = (field.get("type") or "text").lower()
            label = field.get("label") or key
            default = field.get("default")
            stored  = values.get(key, default)

            form.addWidget(self._lbl(label.upper(), 8, color=C.TEXT_DIM))

            if ftype == "choice":
                w = QComboBox()
                w.addItems([str(o) for o in field.get("options", [])])
                w.setFont(hud_font(9))
                w.setFixedHeight(30)
                w.setStyleSheet(
                    f"QComboBox {{ background: #000d12; color: {C.TEXT}; "
                    f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 2px 8px; }}"
                    f"QComboBox QAbstractItemView {{ background: #000d12; color: {C.TEXT}; "
                    f"selection-background-color: {C.PRI_GHO}; }}")
                if stored is not None:
                    w.setCurrentText(str(stored))
            elif ftype == "toggle":
                w = QPushButton()
                w.setCheckable(True)
                w.setChecked(bool(stored))
                w.setFixedHeight(28)
                w.setFont(hud_font(8, QFont.Weight.Bold))
                w.setCursor(Qt.CursorShape.PointingHandCursor)
                self._style_toggle(w)
                w.toggled.connect(lambda _=False, b=w: self._style_toggle(b))
            else:  # text / password
                w = QLineEdit("" if stored is None else str(stored))
                w.setFont(hud_font(10))
                w.setFixedHeight(30)
                w.setStyleSheet(self._fs)
                if field.get("placeholder"):
                    w.setPlaceholderText(str(field["placeholder"]))
                if ftype == "password":
                    w.setEchoMode(QLineEdit.EchoMode.Password)

            self._widgets[(ns, key)] = w
            self._types[(ns, key)]   = ftype
            form.addWidget(w)

        # optional test/connect action button + status line
        action = sec.get("action")
        if isinstance(action, dict) and callable(action.get("run")):
            form.addSpacing(2)
            ab = QPushButton(str(action.get("label") or "TEST"))
            ab.setFixedHeight(30)
            ab.setFont(hud_font(8, QFont.Weight.Bold))
            ab.setCursor(Qt.CursorShape.PointingHandCursor)
            ab.setStyleSheet(f"""
                QPushButton {{ background: #00091a; color: {C.PRI};
                    border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
                QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
            """)
            ab.clicked.connect(lambda _=False, n=ns: self._run_action(n))
            form.addWidget(ab)

        status = self._lbl("", 8, color=C.TEXT_DIM)
        self._status_labels[ns] = status
        form.addWidget(status)

        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"color: {C.BORDER}; margin: 4px 0;")
        form.addWidget(line)

    def _style_toggle(self, btn: QPushButton):
        on = btn.isChecked()
        btn.setText("ON" if on else "OFF")
        if on:
            btn.setStyleSheet(f"QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI}; "
                              f"border: 1px solid {C.PRI}; border-radius: 3px; }}")
        else:
            btn.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_MED}; "
                              f"border: 1px solid {C.BORDER}; border-radius: 3px; }}")

    # ── data ──────────────────────────────────────────────────────────────────
    def _gather(self, ns: str) -> dict:
        out = {}
        for (n, key), w in self._widgets.items():
            if n != ns:
                continue
            t = self._types.get((n, key), "text")
            if t == "choice":
                out[key] = w.currentText()
            elif t == "toggle":
                out[key] = w.isChecked()
            else:
                out[key] = w.text().strip()
        return out

    def _save_ns(self, ns: str):
        from memory.config_manager import save_plugin_config
        save_plugin_config(ns, self._gather(ns))

    def _save_all(self):
        for sec in self._sections:
            ns = sec.get("namespace") or sec.get("plugin")
            if ns:
                self._save_ns(ns)
                lbl = self._status_labels.get(ns)
                if lbl:
                    lbl.setText("Saved ✓")
                    lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")

    def _run_action(self, ns: str):
        sec = next((s for s in self._sections
                    if (s.get("namespace") or s.get("plugin")) == ns), None)
        if not sec:
            return
        run_fn = (sec.get("action") or {}).get("run")
        if not callable(run_fn):
            return
        self._save_ns(ns)                 # persist what the user typed before testing
        values = self._gather(ns)
        lbl = self._status_labels.get(ns)
        if lbl:
            lbl.setText("Testing…")
            lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")

        def worker():
            try:
                res = run_fn(values)
                if isinstance(res, tuple) and len(res) == 2:
                    ok, msg = bool(res[0]), str(res[1])
                else:
                    ok, msg = bool(res), str(res)
            except Exception as e:
                ok, msg = False, str(e)
            self._test_done.emit(ns, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, ns: str, ok: bool, msg: str):
        lbl = self._status_labels.get(ns)
        if not lbl:
            return
        lbl.setText(msg)
        color = C.PRI if ok else "#ff6b6b"
        lbl.setStyleSheet(f"color: {color}; background: transparent;")


class RemoteKeyOverlay(QWidget):
    """Floating overlay — QR code for instant phone pairing + manual key fallback."""

    closed = pyqtSignal()

    _OW, _OH = 400, 485

    def __init__(self, url: str, key: str, auto_login_url: str = "",
                 manual_url: str = "", expiry_secs: int = 600, parent=None,
                 bind_error: str = ""):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            RemoteKeyOverlay {{
                background: rgba(0, 4, 12, 0.95);
                border: 1px solid {C.BORDER_B};
                border-radius: 14px;
            }}
        """)
        self._expiry          = time.time() + expiry_secs
        self._on_new_key      = None
        self._auto_login_url  = auto_login_url
        self._manual_url      = manual_url or url

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(5)

        def _lbl(txt, fs=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(hud_font(fs,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            w.setWordWrap(True)
            return w

        lay.addWidget(_lbl("◈  REMOTE ACCESS", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep)

        # ── QR code ───────────────────────────────────────────────────────────
        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(176, 176)
        self._qr_label.setStyleSheet(
            "background: white; border-radius: 10px; padding: 4px;"
        )
        qr_row = QHBoxLayout()
        qr_row.addStretch()
        qr_row.addWidget(self._qr_label)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._update_qr(auto_login_url)

        lay.addWidget(_lbl("Scan with phone camera to connect instantly", 8, color=C.TEXT_DIM))

        # THE ONE FAILURE THAT LOOKS LIKE THE SERVER BEING OFF.
        #
        # Windows writes a BLOCK rule for an executable when its "Allow access?"
        # prompt is dismissed, and a block overrides every allow rule there is —
        # including the port rule this app carefully creates. The phone then
        # reports "refused to connect" while the server is running perfectly.
        #
        # It is invisible from the HUD, which is where the person scanning the
        # QR code is looking, and it is per-EXECUTABLE: the shortcut runs
        # pythonw.exe while an editor runs python.exe, so it can block one launch
        # method and not the other on the same machine. That difference is
        # unguessable without being told, so it is said here.
        # Whatever is stopping this from working, say it HERE — beside the QR
        # code, where the person about to scan it is looking. A dashboard that
        # cannot be reached and does not explain why is the single most
        # frustrating failure this app has.
        if bind_error:
            lay.addWidget(_lbl("⚠  " + bind_error, 8, color="#f4b942"))

        try:
            from dashboard.server import blocking_firewall_rules
            _blocked = blocking_firewall_rules()
        except Exception:
            _blocked = []
        if _blocked:
            warn = _lbl(
                "⚠  Windows is blocking incoming connections to this copy of "
                "Python, so your phone cannot reach this page. Restart JARVIS "
                "and accept the Windows prompt, or remove the rules named "
                + ", ".join(sorted({n for n, _ in _blocked}))
                + " under Windows Defender Firewall → Inbound Rules.",
                8, color="#f4b942")
            lay.addWidget(warn)

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep2)

        lay.addWidget(_lbl("Or enter manually:", 7, color=C.TEXT_DIM,
                           align=Qt.AlignmentFlag.AlignLeft))

        self._url_lbl = QLabel(self._manual_url)
        self._url_lbl.setWordWrap(True)
        self._url_lbl.setFont(hud_font(8))
        self._url_lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent;")
        self._url_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._url_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._url_lbl)

        self._key_lbl = QLabel(key)
        self._key_lbl.setFont(hud_font(28, QFont.Weight.Bold))
        self._key_lbl.setStyleSheet(f"""
            color: {C.ACC};
            background: {C.PANEL2};
            border: 1px solid {C.BORDER_B};
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 10px;
        """)
        self._key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._key_lbl)

        self._timer_lbl = QLabel()
        self._timer_lbl.setFont(hud_font(8))
        self._timer_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._timer_lbl)

        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        new_btn = QPushButton("NEW KEY")
        new_btn.setFixedHeight(32)
        new_btn.setFont(hud_font(8, QFont.Weight.Bold))
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL}; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 5px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        new_btn.clicked.connect(self._refresh_key)
        btn_row.addWidget(new_btn)

        close_btn = QPushButton("DISMISS")
        close_btn.setFixedHeight(32)
        close_btn.setFont(hud_font(8, QFont.Weight.Bold))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self._do_close)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._ctimer = QTimer(self)
        self._ctimer.timeout.connect(self._tick)
        self._ctimer.start(1000)
        self._tick()

    def set_new_key_callback(self, fn) -> None:
        self._on_new_key = fn

    def _update_qr(self, url: str) -> None:
        if not url:
            self._qr_label.setText("—")
            return
        try:
            import qrcode as _qrmod
            from io import BytesIO
            qr = _qrmod.QRCode(
                box_size=5, border=2,
                error_correction=_qrmod.constants.ERROR_CORRECT_M,
            )
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._qr_label.setPixmap(
                px.scaled(170, 170,
                          Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
            )
        except ImportError:
            self._qr_label.setText("pip install\nqrcode[pil]")
            self._qr_label.setFont(hud_font(8))
            self._qr_label.setStyleSheet(
                "color: #888; background: white; border-radius: 10px; padding: 4px;"
            )
        except Exception:
            self._qr_label.setText(url[:28])
            self._qr_label.setFont(hud_font(7))
            self._qr_label.setStyleSheet(
                f"color: {C.PRI}; background: white; border-radius: 10px; padding: 4px;"
            )

    def _tick(self):
        remaining = max(0, int(self._expiry - time.time()))
        m, s = divmod(remaining, 60)
        self._timer_lbl.setText(f"Key expires in  {m:02d}:{s:02d}")
        if remaining == 0:
            self._do_close()

    def mark_connected(self) -> None:
        """Call from any thread when a phone successfully connects."""
        self._ctimer.stop()
        self._key_lbl.setText("CONNECTED")
        self._key_lbl.setStyleSheet(f"""
            color: {C.GREEN};
            background: rgba(34,197,94,0.08);
            border: 2px solid rgba(34,197,94,0.4);
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 4px;
        """)
        self._qr_label.setText("✓")
        self._qr_label.setFont(hud_font(54, QFont.Weight.Bold))
        self._qr_label.setStyleSheet(
            "color: #00ff88; background: #001a0d; border-radius: 10px;"
        )
        self._timer_lbl.setText("Phone connected — JARVIS ready")
        self._timer_lbl.setStyleSheet(f"color: {C.GREEN}; background: transparent;")

    def _refresh_key(self):
        if self._on_new_key:
            result = self._on_new_key()
            if result:
                url    = result[0]
                key    = result[1]
                auto   = result[2] if len(result) >= 3 else ""
                manual = result[3] if len(result) >= 4 else url
                self._manual_url     = manual or url
                self._url_lbl.setText(self._manual_url)
                self._key_lbl.setText(key)
                self._auto_login_url = auto
                self._update_qr(auto or url)
                self._expiry = time.time() + 600
                self._key_lbl.setStyleSheet(f"""
                    color: {C.ACC};
                    background: {C.PANEL2};
                    border: 1px solid {C.BORDER_B};
                    border-radius: 8px;
                    padding: 6px 4px;
                    letter-spacing: 10px;
                """)
                self._timer_lbl.setStyleSheet(
                    f"color: {C.TEXT_MED}; background: transparent;"
                )
                self._ctimer.start(1000)
                self._tick()

    def _do_close(self):
        self._ctimer.stop()
        self.hide()
        self.closed.emit()


