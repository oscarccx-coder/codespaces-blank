"""Overlay taskbar with idle concealment; fixed dock remains optional."""
import time
from PySide6.QtCore import Qt, QTimer, QRect
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QGridLayout, QWidget


class DesktopDockHost(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(0)
        self.grid.setRowStretch(1, 1)
        self.grid.setColumnStretch(1, 1)
        self.bar = None
        self.active = False
        self.auto_hide = True
        self.revealed = False
        self.last_use = 0.
        self.keyboard_engaged = False
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._poll)

    def attach(self, content, bar):
        self.bar = bar
        bar.setParent(self)
        self.grid.addWidget(content, 1, 1)
        self.apply()

    def set_edge(self, edge):
        self.bar.set_edge(edge)
        self.apply()

    def set_auto_hide(self, enabled):
        self.auto_hide = bool(enabled)
        self.bar.auto_hide_action.setChecked(self.auto_hide)
        self.apply()

    def set_active(self, active):
        active = bool(active)
        if active == self.active:
            return
        self.active = active
        self.revealed = False
        self.keyboard_engaged = False
        self.apply()

    def apply(self):
        if self.bar is None:
            return
        self.grid.removeWidget(self.bar)
        if self.active and not self.auto_hide:
            row, col = {"left": (1, 0), "right": (1, 2), "top": (0, 1), "bottom": (2, 1)}[self.bar.edge]
            self.grid.addWidget(self.bar, row, col)
            self.bar.show()
        elif self.active and self.revealed:
            self._position()
            self.bar.show()
            self.bar.raise_()
        else:
            self.bar.hide()
        self._update_timer()

    def _update_timer(self):
        if self.active and self.auto_hide and self.isVisible():
            self.timer.start()
        else:
            self.timer.stop()

    def _position(self):
        w, h = self.width(), self.height()
        if self.bar.vertical:
            width = self.bar.width()
            rect = QRect(0 if self.bar.edge == "left" else max(0, w-width), 0, width, h)
        else:
            height = min(h, max(48, self.bar.sizeHint().height()))
            rect = QRect(0, 0 if self.bar.edge == "top" else max(0, h-height), w, height)
        self.bar.setGeometry(rect)
        self.bar.raise_()

    def reveal(self, keyboard=False):
        if not self.active:
            return
        self.last_use = time.monotonic()
        self.revealed = True
        if self.auto_hide:
            self._position()
            self.bar.show()
            self.bar.raise_()
        if keyboard:
            self.keyboard_engaged = True
            self.bar.desktop.setFocus(Qt.ShortcutFocusReason)

    def _at_edge(self, point):
        if not self.rect().contains(point):
            return False
        return {"left": point.x() < 7, "right": point.x() >= self.width()-7,
                "top": point.y() < 7, "bottom": point.y() >= self.height()-7}[self.bar.edge]

    def tick(self, point, now, popup=False, pressed=False, keyboard=False):
        """Deterministic pointer/idle policy (also exercised without an OS cursor)."""
        if not self.active or not self.auto_hide:
            return
        edge = self._at_edge(point)
        inside = self.revealed and self.bar.geometry().contains(point)
        if edge or inside or (self.revealed and (popup or pressed or keyboard)):
            if not self.revealed:
                self.reveal()
            self.last_use = now
        elif self.revealed and now-self.last_use >= .65:
            self.revealed = False
            self.bar.hide()

    def _poll(self):
        if not self.isVisible() or self.window().isMinimized():
            return
        if not self.window().isActiveWindow() and QApplication.activePopupWidget() is None:
            if self.revealed:
                self.revealed = False
                self.bar.hide()
            return
        focus = QApplication.focusWidget()
        pressed = bool(QApplication.mouseButtons())
        if pressed or not (focus and self.bar.isAncestorOf(focus)):
            self.keyboard_engaged = False
        keyboard = self.keyboard_engaged
        # Keyboard reveal grants a longer initial grace period; tab navigation is
        # handled by normal Qt focus. Pointer use remains fully auto-hiding.
        self.tick(self.mapFromGlobal(QCursor.pos()), time.monotonic(),
                  popup=QApplication.activePopupWidget() is not None,
                  pressed=pressed, keyboard=keyboard)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.bar and self.active and self.auto_hide and self.revealed:
            self._position()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_timer()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)
