"""gui/palette.py — the command palette: every button, switch and thing Jarvis can
do, one keystroke away.

    Ctrl+K  (or "/" in an empty command box)   search everything
    F1                                         the same list, opened as
                                               "what can you do?" — shortcuts
                                               first, then things to say

Three kinds of entry, all searched together as you type:
    ACTION  a button somewhere in the window (open Memory, toggle the wake word,
            update Jarvis…) — Enter does it;
    SAY     a phrase from the list in core/abilities.py — Enter
            sends it to Jarvis as if typed. Phrases with a blank ("text Aarav…")
            go into the command box instead, so the blank can be filled in;
    ASK     whatever was typed, sent as a question, when nothing else fits.

The last few entries used come first next time (config/palette_recent.json).
The palette is presentation only: it is handed a list of entries by
gui/window.py and calls their `run` on the Qt thread.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from gui.style import hud_font, mono_font
from gui.theme import C

_RECENT = Path(__file__).resolve().parent.parent / "config" / "palette_recent.json"
_MAX_RECENT = 6
_MAX_SHOWN = 60


@dataclass
class Entry:
    title: str
    kind: str                        # "action" | "say" | "ask"
    run: Callable[[], None]
    hint: str = ""                   # shortcut or category, right-aligned
    keywords: str = ""
    group: str = ""
    key: str = field(default="")     # stable id for "recent"

    def __post_init__(self):
        if not self.key:
            self.key = f"{self.kind}:{self.title}"


# ── phrases ──────────────────────────────────────────────────────────────────

def needs_filling(phrase: str) -> bool:
    """A phrase with a blank in it: goes to the command box, not straight to Jarvis."""
    return "…" in phrase or "<" in phrase or phrase.rstrip().endswith((":", "..."))


# ── matching ─────────────────────────────────────────────────────────────────

def score(query: str, e: Entry) -> float:
    """0 = no match. Whole-word and prefix matches beat scattered letters."""
    q = query.lower().strip()
    if not q:
        return 1.0
    title = e.title.lower()
    hay = f"{title} {e.keywords.lower()} {e.group.lower()}"
    words = q.split()
    if all(w in hay for w in words):
        s = 50.0
        if title.startswith(q):
            s += 40
        elif q in title:
            s += 25
        s += sum(5 for w in words if re.search(r"\b" + re.escape(w), title))
        if e.kind == "action":
            s += 3
        return s - len(title) / 100
    # letters in order (e.g. "wkwd" → "wake word")
    i = 0
    for ch in title:
        if i < len(q) and ch == q[i]:
            i += 1
    if i == len(q) and len(q) >= 3:
        return 10.0 - len(title) / 100
    return 0.0


def _load_recent() -> list[str]:
    try:
        d = json.loads(_RECENT.read_text(encoding="utf-8"))
        return [str(x) for x in d][: _MAX_RECENT] if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save_recent(key: str) -> None:
    r = [key] + [k for k in _load_recent() if k != key]
    try:
        _RECENT.parent.mkdir(parents=True, exist_ok=True)
        _RECENT.write_text(json.dumps(r[:_MAX_RECENT]), encoding="utf-8")
    except OSError:
        pass


# ── the widget ───────────────────────────────────────────────────────────────

class _Row(QWidget):
    _BADGE = {"action": ("RUN", "PRI"), "say": ("SAY", "GREEN"), "ask": ("ASK", "ACC")}

    def __init__(self, e: Entry, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(10)
        text, colour = self._BADGE.get(e.kind, ("", "PRI"))
        col = getattr(C, colour, C.PRI)
        badge = QLabel(text)
        badge.setFixedWidth(34)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFont(mono_font(7, QFont.Weight.Bold))
        badge.setStyleSheet(f"color: {col}; border: 1px solid {col}; border-radius: 2px;"
                            "background: transparent; padding: 1px 0;")
        lay.addWidget(badge)
        title = QLabel(e.title)
        title.setFont(hud_font(10))
        title.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(title, 1)
        if e.hint:
            hint = QLabel(e.hint)
            hint.setFont(mono_font(8))
            hint.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(hint)


class CommandPalette(QWidget):
    """The Ctrl+K panel. Give it entries and an `ask(text)` for free text."""

    closed = pyqtSignal()
    _W = 620

    def __init__(self, entries: list[Entry], ask: Callable[[str], None],
                 help_mode: bool = False, shortcuts: list[tuple[str, str]] | None = None,
                 parent=None):
        super().__init__(parent)
        self._entries = entries
        self._ask = ask
        self._help = help_mode
        self._shown: list[Entry | None] = []
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("CommandPalette")
        self.setStyleSheet(f"""
            #CommandPalette {{
                background: rgba(0, 6, 10, 250);
                border: 1px solid {C.PRI};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel("✦  WHAT I CAN DO" if help_mode else "⌘  COMMAND")
        t.setFont(hud_font(11, QFont.Weight.Bold))
        t.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        head.addWidget(t)
        head.addStretch(1)
        k = QLabel("↑↓ choose · Enter run · Esc close")
        k.setFont(mono_font(8))
        k.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        head.addWidget(k)
        lay.addLayout(head)

        if help_mode and shortcuts:
            grid = QLabel("   ".join(f"<b style='color:{C.PRI}'>{k}</b> {v}" for k, v in shortcuts))
            grid.setWordWrap(True)
            grid.setTextFormat(Qt.TextFormat.RichText)
            grid.setFont(hud_font(8))
            grid.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            lay.addWidget(grid)

        self._edit = QLineEdit()
        self._edit.setPlaceholderText("Search commands, or type anything to ask Jarvis…"
                                      if not help_mode else
                                      "Search what Jarvis can do (e.g. phone, music, study)…")
        self._edit.setFont(hud_font(11))
        self._edit.setFixedHeight(34)
        self._edit.setStyleSheet(f"""
            QLineEdit {{ background: #000d12; color: {C.WHITE}; border: 1px solid {C.BORDER};
                         border-radius: 3px; padding: 4px 8px; }}
            QLineEdit:focus {{ border-color: {C.PRI}; }}
        """)
        self._edit.textChanged.connect(self._refresh)
        self._edit.returnPressed.connect(self._run_current)
        self._edit.installEventFilter(self)
        lay.addWidget(self._edit)

        self._list = QListWidget()
        self._list.setFixedHeight(380)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setStyleSheet(f"""
            QListWidget {{ background: transparent; border: none; outline: none; }}
            QListWidget::item {{ border-left: 2px solid transparent; }}
            QListWidget::item:selected {{ background: {C.PRI_GHO}; border-left: 2px solid {C.PRI}; }}
            QListWidget::item:hover {{ background: rgba(255,255,255,10); }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {C.PRI_DIM}; border-radius: 3px; min-height: 30px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
        """)
        self._list.itemClicked.connect(lambda _it: self._run_current())
        lay.addWidget(self._list)

        self._foot = QLabel("")
        self._foot.setFont(hud_font(8))
        self._foot.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(self._foot)
        self._refresh("")

    # ── list ──
    def _header(self, text: str) -> None:
        it = QListWidgetItem()
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        lbl = QLabel(text)
        lbl.setFont(hud_font(8, QFont.Weight.Bold))
        lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent; padding: 6px 10px 2px 10px;")
        it.setSizeHint(lbl.sizeHint())
        self._list.addItem(it)
        self._list.setItemWidget(it, lbl)
        self._shown.append(None)

    def _add(self, e: Entry) -> None:
        it = QListWidgetItem()
        row = _Row(e)
        it.setSizeHint(row.sizeHint())
        self._list.addItem(it)
        self._list.setItemWidget(it, row)
        self._shown.append(e)

    def _refresh(self, text: str) -> None:
        self._list.clear()
        self._shown = []
        q = text.strip()
        if not q:
            recent_keys = _load_recent()
            by_key = {e.key: e for e in self._entries}
            recent = [by_key[k] for k in recent_keys if k in by_key]
            if recent and not self._help:
                self._header("RECENT")
                for e in recent:
                    self._add(e)
            groups: dict[str, list[Entry]] = {}
            order = (("say",) if self._help else ("action", "say"))
            for kind in order:
                for e in self._entries:
                    if e.kind == kind:
                        groups.setdefault(e.group or kind.upper(), []).append(e)
            for g, es in groups.items():
                self._header(g)
                for e in es:
                    self._add(e)
            self._foot.setText(f"{sum(1 for e in self._entries if e.kind == 'action')} actions · "
                               f"{sum(1 for e in self._entries if e.kind == 'say')} things to say · "
                               "anything else you type is sent to Jarvis")
        else:
            ranked = sorted(((score(q, e), i, e) for i, e in enumerate(self._entries)),
                            key=lambda t: (-t[0], t[1]))
            hits = [e for s, _i, e in ranked if s > 0][:_MAX_SHOWN]
            for e in hits:
                self._add(e)
            self._add(Entry(f"Ask Jarvis: “{q}”", "ask", lambda q=q: self._ask(q), hint="Enter",
                            key="ask"))
            self._foot.setText(f"{len(hits)} match{'es' if len(hits) != 1 else ''}")
        self._select_step(0, start=-1)

    def _select_step(self, step: int, start: int | None = None) -> None:
        n = len(self._shown)
        if not n:
            return
        i = self._list.currentRow() if start is None else start
        direction = 1 if step >= 0 else -1
        i = i + (step if step else 1)
        for _ in range(n):
            if i < 0:
                i = n - 1
            if i >= n:
                i = 0
            if self._shown[i] is not None:
                self._list.setCurrentRow(i)
                self._list.scrollToItem(self._list.item(i))
                return
            i += direction

    def _run_current(self) -> None:
        i = self._list.currentRow()
        if not (0 <= i < len(self._shown)) or self._shown[i] is None:
            q = self._edit.text().strip()
            if q:
                self.close()
                self._ask(q)
            return
        e = self._shown[i]
        if e.kind != "ask":
            _save_recent(e.key)
        self.close()
        try:
            e.run()
        except Exception as ex:   # an entry must never take the window down
            print(f"[Palette] {e.title}: {ex!r}")

    # ── keys ──
    def eventFilter(self, obj, ev):
        if obj is self._edit and ev.type() == QEvent.Type.ShortcutOverride \
                and ev.key() == Qt.Key.Key_Escape:
            ev.accept()          # Esc closes the palette instead of interrupting Jarvis
            return True
        if obj is self._edit and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Down:
                self._select_step(1)
                return True
            if k == Qt.Key.Key_Up:
                self._select_step(-1)
                return True
            if k in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                self._select_step(8 if k == Qt.Key.Key_PageDown else -8)
                return True
            if k == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, ev)

    def focus(self, text: str = "") -> None:
        if text:
            self._edit.setText(text)
        self._edit.setFocus()

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        self.closed.emit()
        super().closeEvent(e)


class ChecklistOverlay(QWidget):
    """SETUP CHECKLIST — core/doctor.py's results, with the fix under each line."""

    _W = 600
    _MARK = {"ok": ("✓", "GREEN"), "todo": ("–", "ACC"), "problem": ("✕", "MUTED_C")}

    def __init__(self, results, summary: str, parent=None, actions=None):
        """actions: {check name: (button label, function)} for the ones the window can fix itself;
        a third item keeps the written advice beside the button."""
        super().__init__(parent)
        actions = actions or {}
        from PyQt6.QtWidgets import QPushButton
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("ChecklistOverlay")
        self.setStyleSheet(f"#ChecklistOverlay {{ background: rgba(0, 6, 10, 250);"
                           f" border: 1px solid {C.PRI}; border-radius: 6px; }}")
        self.setFixedWidth(self._W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(6)
        t = QLabel("✦  SETUP CHECKLIST")
        t.setFont(hud_font(12, QFont.Weight.Bold))
        t.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(t)
        s = QLabel(summary)
        s.setFont(hud_font(9))
        s.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        lay.addWidget(s)
        for status, name, detail, fix in results:
            mark, colour = self._MARK.get(status, ("?", "TEXT_DIM"))
            col = getattr(C, colour, C.PRI)
            row = QLabel(f"<span style='color:{col}'><b>{mark}</b></span>&nbsp;&nbsp;"
                         f"<b style='color:{C.TEXT}'>{name}</b>"
                         f"&nbsp;&nbsp;<span style='color:{C.TEXT_MED}'>{_esc(detail)}</span>")
            row.setTextFormat(Qt.TextFormat.RichText)
            row.setWordWrap(True)
            row.setFont(hud_font(9))
            row.setStyleSheet("background: transparent; margin-top: 4px;")
            line = QHBoxLayout()
            line.addWidget(row, 1)
            if status != "ok" and name in actions:
                label, fn, *keep = actions[name]
                b = QPushButton(label)
                b.setFixedHeight(24)
                b.setFont(hud_font(8, QFont.Weight.Bold))
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.PRI}; padding: 0 10px;"
                                f" border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}"
                                f"QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; }}")
                b.clicked.connect(lambda _=False, f=fn: (self.close(), f()))
                line.addWidget(b)
                if not keep:
                    fix = ""                    # the button is the whole fix
            lay.addLayout(line)
            if fix and status != "ok":
                f = QLabel("→ " + fix)
                f.setWordWrap(True)
                f.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                f.setFont(mono_font(8))
                f.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; margin-left: 18px;")
                lay.addWidget(f)
        b = QPushButton("CLOSE")
        b.setFixedHeight(30)
        b.setFont(hud_font(9, QFont.Weight.Bold))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.PRI}; border: 1px solid {C.PRI};"
                        f" border-radius: 3px; padding: 0 14px; }} QPushButton:hover {{ color: {C.TEXT}; }}")
        b.clicked.connect(self.close)
        r = QHBoxLayout()
        r.addStretch(1)
        r.addWidget(b)
        lay.addLayout(r)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().hideEvent(e)


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ── GET STARTED: the first-run tour ──────────────────────────────────────────

_ONBOARD = Path(__file__).resolve().parent.parent / "config" / "onboarding.json"


def onboarding_state() -> dict:
    try:
        d = json.loads(_ONBOARD.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_onboarding(d: dict) -> None:
    try:
        _ONBOARD.parent.mkdir(parents=True, exist_ok=True)
        _ONBOARD.write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass


class WelcomeOverlay(QWidget):
    """GET STARTED — a short list of the things worth doing first, each with the
    button that does it. Ticks stay ticked (config/onboarding.json); the card
    stops opening by itself once everything is ticked or it is hidden.
    Ctrl+K → "Get started" brings it back."""

    _W = 560
    closed = pyqtSignal()

    def __init__(self, steps: list[tuple[str, str, str, Callable[[], None]]], parent=None):
        """steps: (key, title, detail, do)."""
        super().__init__(parent)
        from PyQt6.QtWidgets import QPushButton
        self._steps = steps
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("WelcomeOverlay")
        self.setStyleSheet(f"#WelcomeOverlay {{ background: rgba(0, 6, 10, 250);"
                           f" border: 1px solid {C.PRI}; border-radius: 6px; }}")
        self.setFixedWidth(self._W)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(6)
        t = QLabel("✦  GET STARTED")
        t.setFont(hud_font(12, QFont.Weight.Bold))
        t.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(t)
        done = set(onboarding_state().get("done") or [])
        self._sub = QLabel()
        self._sub.setFont(hud_font(9))
        self._sub.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        lay.addWidget(self._sub)
        self._marks: dict[str, QLabel] = {}
        for key, title, detail, do in steps:
            row = QHBoxLayout()
            row.setSpacing(10)
            mark = QLabel("✓" if key in done else "○")
            mark.setFixedWidth(16)
            mark.setFont(hud_font(11, QFont.Weight.Bold))
            mark.setStyleSheet(f"color: {C.GREEN if key in done else C.TEXT_DIM}; background: transparent;")
            self._marks[key] = mark
            row.addWidget(mark)
            col = QVBoxLayout()
            col.setSpacing(0)
            a = QLabel(title)
            a.setFont(hud_font(10, QFont.Weight.Bold))
            a.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
            col.addWidget(a)
            b = QLabel(detail)
            b.setWordWrap(True)
            b.setFont(hud_font(8))
            b.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            col.addWidget(b)
            row.addLayout(col, 1)
            btn = QPushButton("DO IT")
            btn.setFixedSize(74, 26)
            btn.setFont(hud_font(8, QFont.Weight.Bold))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.PRI}; border: 1px solid {C.PRI_DIM};"
                              f" border-radius: 3px; }} QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI}; }}")
            btn.clicked.connect(lambda _=False, k=key, fn=do: self._do(k, fn))
            row.addWidget(btn)
            lay.addLayout(row)
        foot = QHBoxLayout()
        hide = QPushButton("DON'T SHOW AGAIN")
        later = QPushButton("LATER")
        for b in (hide, later):
            b.setFixedHeight(28)
            b.setFont(hud_font(8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        hide.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_DIM}; border: none; }}"
                           f"QPushButton:hover {{ color: {C.TEXT}; }}")
        later.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.PRI}; border: 1px solid {C.PRI};"
                            f" border-radius: 3px; padding: 0 14px; }} QPushButton:hover {{ color: {C.WHITE}; }}")
        hide.clicked.connect(self._hide_for_good)
        later.clicked.connect(self.close)
        foot.addWidget(hide)
        foot.addStretch(1)
        foot.addWidget(later)
        lay.addLayout(foot)
        self._refresh_sub()

    def _refresh_sub(self) -> None:
        done = set(onboarding_state().get("done") or [])
        n = sum(1 for k, *_ in self._steps if k in done)
        self._sub.setText(f"{n} of {len(self._steps)} done. Each takes a few seconds; "
                          "Ctrl+K → Get started brings this back.")

    def _do(self, key: str, fn) -> None:
        d = onboarding_state()
        done = list(dict.fromkeys((d.get("done") or []) + [key]))
        d["done"] = done
        _save_onboarding(d)
        m = self._marks.get(key)
        if m is not None:
            m.setText("✓")
            m.setStyleSheet(f"color: {C.GREEN}; background: transparent;")
        self._refresh_sub()
        self.hide()            # out of the way of the panel the step opens
        try:
            fn()
        except Exception as e:
            print(f"[GetStarted] {key}: {e!r}")

    def _hide_for_good(self) -> None:
        d = onboarding_state()
        d["hidden"] = True
        _save_onboarding(d)
        self.close()

    def should_auto_open(self) -> bool:
        d = onboarding_state()
        done = set(d.get("done") or [])
        return not d.get("hidden") and not all(k in done for k, *_ in self._steps)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        self.closed.emit()
        super().closeEvent(e)
