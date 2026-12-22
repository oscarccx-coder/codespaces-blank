"""Personal desktop canvas with draggable, grid-snapped native shortcuts."""
from PySide6.QtCore import Qt, Signal, QPoint, QRect, QSize
from PySide6.QtGui import QColor, QPainter, QFont
from PySide6.QtWidgets import QAbstractButton, QWidget, QApplication, QScrollArea
from apollo_desktop_layout import MAX_COLUMNS, MAX_ROWS

CELL = QSize(142, 100)
MARGIN = 6


class ShortcutButton(QAbstractButton):
    def __init__(self, row, icon, board):
        super().__init__(board)
        self.row = row
        self.key = row["key"]
        self.board = board
        self.setText(row["title"])
        self.setIcon(icon)
        self.setAccessibleName("Desktop shortcut: " + row["title"])
        self.setToolTip(row["title"] + "\n" + str(row.get("description", "")))
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(CELL.width()-2*MARGIN, CELL.height()-2*MARGIN)
        self._press = None
        self._offset = QPoint()
        self._dragging = False
        self.clicked.connect(lambda: board.select(self.key))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda point: board.shortcut_menu_requested.emit(self.key, self.mapToGlobal(point)))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.board.select(self.key)
            self._press = event.globalPosition().toPoint()
            self._offset = event.position().toPoint()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is not None and event.buttons() & Qt.LeftButton:
            point = event.globalPosition().toPoint()
            if not self._dragging and (point - self._press).manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
                self.setDown(False)
                self.raise_()
                self.setCursor(Qt.ClosedHandCursor)
            if self._dragging:
                local = self.board.mapFromGlobal(point) - self._offset
                self.move(max(0, min(self.board.width()-self.width(), local.x())),
                          max(0, min(self.board.height()-self.height(), local.y())))
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._press = None
            self._dragging = False
            self.setDown(False)
            self.setCursor(Qt.PointingHandCursor)
            self.board.drop_shortcut(self.key, self.geometry().center())
            event.accept()
            return
        self._press = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not self._dragging:
            self._press = None
            self.board.open_requested.emit(self.key)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.board.open_requested.emit(self.key)
            return
        moves = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                 Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if event.modifiers() & Qt.ControlModifier and event.key() in moves:
            col, row = self.board.store.positions()[self.key]
            dc, dr = moves[event.key()]
            self.board.move_shortcut(self.key, (max(0, min(MAX_COLUMNS-1, col+dc)),
                                                   max(0, min(MAX_ROWS-1, row+dr))))
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        selected = self.board.selected_key == self.key or self.hasFocus()
        hover = self.underMouse()
        def colour(source, role="accent", alpha=255):
            theme = self.board.theme
            value = QColor(theme.color(source, role) if theme else source)
            value.setAlpha(alpha)
            return value
        if selected or hover or self._dragging:
            p.setPen(colour("#24caae" if selected else "#17675d", alpha=190))
            p.setBrush(colour("#0c3935" if selected else "#0b282a", alpha=150))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 7, 7)
        icon_rect = QRect((self.width()-34)//2, 6, 34, 34)
        p.setPen(colour("#17675d"))
        p.setBrush(colour("#103536", alpha=215))
        p.drawRoundedRect(icon_rect.adjusted(-3, -3, 3, 3), 7, 7)
        self.icon().paint(p, icon_rect)
        available = bool(self.row.get("available"))
        name_rect = QRect(5, 46, self.width()-10, self.height()-46-(13 if not available else 1))
        p.setPen(colour("#e7fffb" if available else "#91bdb6", "text"))
        p.setFont(self.font())
        # A dark backing maintains a legible label even over the animated core.
        p.setBrush(colour("#061617", alpha=180))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(name_rect.adjusted(0, -2, 0, 0), 5, 5)
        p.setPen(colour("#e7fffb" if available else "#91bdb6", "text"))
        p.setClipRect(name_rect)
        p.drawText(name_rect, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.text())
        p.setClipping(False)
        if not available:
            p.setPen(colour("#e5a2a2", "text"))
            small = QFont(self.font())
            small.setPointSizeF(max(8, small.pointSizeF()-2))
            p.setFont(small)
            p.drawText(self.rect().adjusted(0, 0, 0, -1), Qt.AlignHCenter | Qt.AlignBottom, "Unavailable")
        p.end()


class ShortcutBoard(QWidget):
    selection_changed = Signal(str)
    open_requested = Signal(str)
    layout_changed = Signal()
    shortcut_menu_requested = Signal(str, QPoint)
    layout_error = Signal(str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.theme = None
        self.selected_key = None
        self.buttons = {}
        self.setObjectName("desktopBoard")
        self.setAccessibleName("Personal desktop — drag shortcuts to arrange")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)

    def set_rows(self, rows, icon_for, selected=None):
        for button in self.buttons.values():
            button.hide()
            button.deleteLater()
        self.buttons.clear()
        positions = self.store.positions()
        for row in rows:
            if row["key"] not in positions:
                continue
            button = ShortcutButton(row, icon_for(row), self)
            self.buttons[row["key"]] = button
            button.show()
        self.selected_key = selected if selected in self.buttons else None
        self._position_buttons()

    def select(self, key):
        self.selected_key = key if key in self.buttons else None
        for button in self.buttons.values():
            button.update()
        self.selection_changed.emit(self.selected_key or "")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.select("")
        super().mousePressEvent(event)

    def _position_buttons(self):
        positions = self.store.positions()
        cells = [positions[key] for key in self.buttons if key in positions]
        columns = max((cell[0]+1 for cell in cells), default=1)
        rows = max((cell[1]+1 for cell in cells), default=1)
        self.setMinimumSize(columns*CELL.width(), rows*CELL.height())
        for key, button in self.buttons.items():
            col, row = positions[key]
            button.move(col*CELL.width()+MARGIN, row*CELL.height()+MARGIN)
            button.update()

    def drop_shortcut(self, key, point):
        cell = (max(0, min(MAX_COLUMNS-1, point.x()//CELL.width())),
                max(0, min(MAX_ROWS-1, point.y()//CELL.height())))
        self.move_shortcut(key, cell)

    def move_shortcut(self, key, cell):
        try:
            changed = self.store.move(key, cell)
        except (OSError, ValueError) as exc:
            changed = False
            self.layout_error.emit("Could not save shortcut position: " + str(exc))
        self._position_buttons()
        if changed:
            self.layout_changed.emit()

    def set_apollo_theme(self, theme):
        self.theme = theme
        for button in self.buttons.values():
            button.update()

    def visible_columns(self):
        parent = self.parentWidget()
        width = parent.width() if parent is not None else self.width()
        return max(1, width // CELL.width())
