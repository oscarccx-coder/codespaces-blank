"""Optional, movable private desktop widgets; never create another chat session."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import Qt, QPoint, QTimer, QDateTime, Signal
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QPlainTextEdit, QSizePolicy

DEFAULTS = {"chat": (False, .96, .05), "clock": (False, .96, .95)}


class WidgetPreferences:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.values = dict(DEFAULTS)
        if self.path:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                for key, default in DEFAULTS.items():
                    value = raw.get(key, default)
                    if (isinstance(value, (list, tuple)) and len(value) == 3
                            and type(value[0]) is bool
                            and all(type(n) in (int, float) and 0 <= n <= 1 for n in value[1:])):
                        self.values[key] = tuple(value)
            except (OSError, ValueError, TypeError, AttributeError):
                pass

    def replace(self, key, value):
        updated = dict(self.values, **{key: value})
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                        prefix=".widgets-", delete=False) as handle:
                    temp = Path(handle.name)
                    json.dump(updated, handle, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, self.path)
            finally:
                if temp is not None and temp.exists():
                    temp.unlink()
        self.values = updated


class WidgetHandle(QLabel):
    moved = Signal(QPoint)
    released = Signal()

    def __init__(self, name):
        super().__init__(name)
        self.setObjectName("desktopWidgetHandle")
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Drag to move this widget · Ctrl+arrow keys to move when focused")
        self.setFocusPolicy(Qt.StrongFocus)
        self._last = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._last = event.globalPosition().toPoint()
            self.parentWidget().raise_()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._last is not None and event.buttons() & Qt.LeftButton:
            pos = event.globalPosition().toPoint()
            self.moved.emit(pos - self._last)
            self._last = pos
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._last is not None:
            self._last = None
            self.released.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: QPoint(-16, 0), Qt.Key_Right: QPoint(16, 0),
                 Qt.Key_Up: QPoint(0, -16), Qt.Key_Down: QPoint(0, 16)}
        if event.modifiers() & Qt.ControlModifier and event.key() in steps:
            self.moved.emit(steps[event.key()])
            self.released.emit()
            return
        super().keyPressEvent(event)


class DesktopWidget(QFrame):
    close_requested = Signal()
    position_changed = Signal()

    def __init__(self, title, parent, preferred_size):
        super().__init__(parent)
        self.setObjectName("desktopWidget")
        self.preferred_size = preferred_size
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(10, 8, 10, 10)
        self.layout_box.setSpacing(6)
        titlebar = QHBoxLayout()
        self.handle = WidgetHandle(title)
        titlebar.addWidget(self.handle, 1)
        close = QPushButton("×")
        close.setObjectName("desktopWidgetClose")
        close.setFixedSize(28, 28)
        close.setAccessibleName("Hide " + title + " widget")
        close.clicked.connect(self.close_requested.emit)
        titlebar.addWidget(close)
        self.layout_box.addLayout(titlebar)
        self.handle.moved.connect(self._move_by)
        self.handle.released.connect(self.position_changed.emit)

    def bounds(self):
        return max(0, self.parentWidget().width()-self.width()), max(0, self.parentWidget().height()-self.height())

    def place(self, x, y):
        parent = self.parentWidget()
        self.resize(min(self.preferred_size[0], parent.width()), min(self.preferred_size[1], parent.height()))
        dx, dy = self.bounds()
        self.move(round(x*dx), round(y*dy))
        self.raise_()

    def normalized_position(self):
        dx, dy = self.bounds()
        return self.x()/dx if dx else 0., self.y()/dy if dy else 0.

    def _move_by(self, delta):
        dx, dy = self.bounds()
        pos = self.pos()+delta
        self.move(max(0, min(dx, pos.x())), max(0, min(dy, pos.y())))


class ClockWidget(DesktopWidget):
    def __init__(self, parent):
        super().__init__("Clock", parent, (236, 132))
        self.clock = QLabel()
        self.clock.setObjectName("desktopClock")
        self.date = QLabel()
        self.layout_box.addWidget(self.clock)
        self.layout_box.addWidget(self.date)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)

    def refresh(self):
        now = QDateTime.currentDateTime()
        self.clock.setText(now.toString("HH:mm"))
        self.date.setText(now.toString("ddd d MMM yyyy"))

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)


class ChatWidget(DesktopWidget):
    """Mirror only the active conversation's cached preview and shared composer."""
    def __init__(self, parent):
        super().__init__("Apollo Chat", parent, (380, 340))
        self.workspace = None
        self.open_chat = lambda: None
        self.send_chat = lambda: None
        self.extra_busy = lambda: False
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setAccessibleName("Recent Apollo conversation")
        self.transcript.setMinimumHeight(0)
        self.transcript.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.layout_box.addWidget(self.transcript, 1)
        self.draft = QPlainTextEdit()
        self.draft.setPlaceholderText("Ask Apollo…")
        self.draft.setFixedHeight(58)
        self.layout_box.addWidget(self.draft)
        self.status = QLabel("No chat connected")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.layout_box.addWidget(self.status)
        controls = QHBoxLayout()
        self.full_button = QPushButton("Open chat")
        self.full_button.clicked.connect(lambda: self.open_chat())
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("primaryAction")
        self.send_button.clicked.connect(self._send)
        controls.addWidget(self.full_button)
        controls.addStretch(1)
        controls.addWidget(self.send_button)
        self.layout_box.addLayout(controls)
        self.draft.textChanged.connect(self._draft_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh)

    def bind(self, workspace, open_chat, send_chat, extra_busy):
        self.workspace = workspace
        self.open_chat, self.send_chat, self.extra_busy = open_chat, send_chat, extra_busy
        workspace.composer.textChanged.connect(self._sync_draft)
        self._sync_draft()
        self.refresh()

    def _sync_draft(self):
        if self.workspace:
            value = self.workspace.composer.text()
            if value != self.draft.toPlainText():
                self.draft.setPlainText(value)

    def _draft_changed(self):
        if self.workspace:
            value = self.draft.toPlainText()
            if value != self.workspace.composer.text():
                self.workspace.composer.setText(value)

    def _send(self):
        w = self.workspace
        if not w or w.busy or w.io_busy or self.extra_busy():
            return
        if w.pending_attachments or w.include_canvas.isChecked():
            self.open_chat()
            w.status.setText("Review your staged files or canvas in Chat before sending.")
            return
        if self.draft.toPlainText().strip():
            self.send_chat()
        self.refresh()

    def refresh(self):
        if self.window().isMinimized():
            return
        w = self.workspace
        if not w:
            self.send_button.setEnabled(False)
            self.draft.setReadOnly(True)
            return
        rows = w.desktop_preview()
        text = "\n\n".join(("You" if role == "user" else "Apollo") + ": " + content for role, content in rows)
        text = text or "Start a conversation with Apollo."
        if self.transcript.toPlainText() != text:
            bar = self.transcript.verticalScrollBar()
            old = bar.value()
            follow = old >= bar.maximum()-20
            self.transcript.setPlainText(text)
            bar.setValue(bar.maximum() if follow else old)
        busy = w.busy or w.io_busy or self.extra_busy()
        review = bool(w.pending_attachments or w.include_canvas.isChecked())
        mode = "Temporary chat" if w.session_store.temporary else "Current conversation"
        self.status.setText(mode + (" · Working…" if busy else " · Review files in Chat" if review else " · Ready"))
        self.draft.setReadOnly(busy)
        self.send_button.setEnabled(not busy)
        self.send_button.setText("Review" if review else "Send")

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_draft()
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)


WIDGET_STYLE = """
QFrame#desktopWidget { background: #0b2326; border: 1px solid #17675d; border-radius: 10px; }
QFrame#desktopWidget QPlainTextEdit { min-height: 0; padding: 6px; }
QLabel#desktopWidgetHandle { font-weight: 600; color: #b9f8e9; padding: 3px; }
QLabel#desktopClock { font-size: 32px; font-weight: 600; }
QPushButton#desktopWidgetClose { padding: 0; font-size: 18px; border: 0; background: transparent; }
"""
