"""Small first-paint splash, separate from the heavyweight Apollo window."""
import json
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QSplashScreen

from apollo_theme import Theme
from apollo_core_render import paint_core


def saved_theme(base):
    for path in (Path(base) / "storage/state/ui_state.json", Path(base) / "ui_state.json"):
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                return Theme.from_state(state.get("appearance"))
        except (OSError, ValueError):
            pass
    return Theme()


class ApolloSplash(QSplashScreen):
    """Non-flashing branding and actual startup stages; no invented percentages."""
    def __init__(self, base, screen=None):
        theme = saved_theme(base)
        screen = screen or QApplication.primaryScreen()
        # Size within the display's available work area, including small screens.
        scale = min(1., screen.availableGeometry().width() / 640,
                    screen.availableGeometry().height() / 400) if screen else 1.
        scale = max(.25, scale)
        dpr = screen.devicePixelRatio() if screen else 1.
        pixmap = QPixmap(round(600 * scale * dpr), round(350 * scale * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(QColor(theme.color("#020605")))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor(theme.color("#276b43")), 1))
        painter.drawRoundedRect(QRectF(1, 1, 598, 348), 12, 12)
        paint_core(painter, theme, 300, 115, 57, power=.82, detail=.82)
        painter.setPen(QColor(theme.color("#d5ffe3", "text")))
        font = QFont("Segoe UI", 31)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 8)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(QRectF(15, 206, 570, 58), Qt.AlignCenter, "APOLLO")
        painter.setPen(QColor(theme.color("#7ba68d", "text")))
        painter.setFont(QFont("Segoe UI", 10))
        painter.drawText(QRectF(10, 267, 580, 25), Qt.AlignCenter, "ZSS LABORATORIES")
        painter.end()
        if screen:
            super().__init__(screen, pixmap, Qt.WindowStaysOnTopHint)
        else:
            super().__init__(pixmap, Qt.WindowStaysOnTopHint)
        self.setAccessibleName("Apollo starting")
        self._theme = theme
        self._scale = scale
        self._stage = "Starting Apollo…"

    def stage(self, message):
        self._stage = message
        self.repaint()
        QApplication.processEvents()

    def drawContents(self, painter):
        painter.save()
        painter.scale(self._scale, self._scale)
        painter.setFont(QFont("Segoe UI", 11))
        painter.setPen(QColor(self._theme.color("#a3cdb0", "text")))
        painter.drawText(QRectF(10, 298, 580, 34), Qt.AlignCenter, self._stage)
        painter.restore()

    def mousePressEvent(self, event):
        # Keep the splash visible until startup really reaches the handoff.
        event.accept()
