"""Native clickable navigation with readable, wrapping text at any sidebar width."""
from PySide6.QtCore import Qt, QRect, QSize, QPointF
from PySide6.QtGui import QPainter, QPalette, QTextLayout, QTextOption
from PySide6.QtWidgets import QPushButton, QSizePolicy, QStyle, QStyleOptionButton


class SidebarButton(QPushButton):
    """Keep the real QPushButton click, focus, checked and accessibility behavior."""
    PAD = 10
    ICON_WIDTH = 23

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("nav")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._title = ""
        self._icon = ""
        self._collapsed = False
        self._height = 38

    def set_navigation(self, icon, title, collapsed, available_width):
        self._title = str(title)
        self._icon = str(icon)
        self._collapsed = bool(collapsed)
        self.setText(title)  # Accessible name and keyboard navigation stay intact.
        self.setAccessibleName(title)
        self.ensurePolished()
        text_width = max(1, available_width - 2 * self.PAD - self.ICON_WIDTH)
        metrics = self.fontMetrics()
        _, height = self.text_layout(text_width)
        self._height = max(38, (metrics.height() if collapsed else height) + 16)
        self.setFixedHeight(self._height)
        self.updateGeometry()
        self.update()

    def text_layout(self, width):
        layout = QTextLayout(self._title, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        height = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width))
            line.setPosition(QPointF(0, height))
            height += line.height()
        layout.endLayout()
        from math import ceil
        return layout, ceil(height)

    def sizeHint(self):
        return QSize(80, self._height)

    def minimumSizeHint(self):
        return QSize(40, self._height)

    def paintEvent(self, event):
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        painter = QPainter(self)
        self.style().drawControl(QStyle.CE_PushButton, opt, painter, self)
        painter.setFont(self.font())
        painter.setPen(opt.palette.color(QPalette.ButtonText))
        rect = self.rect().adjusted(self.PAD, 4, -self.PAD, -4)
        if self._collapsed:
            painter.drawText(rect, Qt.AlignCenter, self._icon)
        else:
            icon = QRect(rect.left(), rect.top(), self.ICON_WIDTH, rect.height())
            painter.drawText(icon, Qt.AlignLeft | Qt.AlignVCenter, self._icon)
            text = rect.adjusted(self.ICON_WIDTH, 0, 0, 0)
            layout, height = self.text_layout(text.width())
            painter.setClipRect(text)
            layout.draw(painter, QPointF(text.left(), text.top() + (text.height() - height) / 2))
