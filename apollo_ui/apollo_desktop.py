"""Apollo's native desktop launcher and taskbar. No module execution on discovery."""
from PySide6.QtCore import Qt, QSize, Signal, QRect
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QLineEdit, QComboBox,
    QListWidget, QListWidgetItem, QListView, QPushButton, QTabBar, QStyle,
    QAbstractItemView, QFrame, QSizePolicy, QStyledItemDelegate,
)
from apollo_module_catalog import group_for

CORE_GROUPS = {
    "Chat": "Everyday", "Medical": "Everyday", "Train": "Memory & Learning",
    "Web": "Memory & Learning", "Coding": "Coding", "Memory": "Memory & Learning",
    "Modules": "System", "System": "System", "Settings": "System", "Gateway": "System",
}
CATEGORIES = ("All", "Pinned", "Everyday", "Coding", "Memory & Learning", "System", "Advanced")
ICONS = {
    "Everyday": QStyle.SP_FileDialogContentsView,
    "Coding": QStyle.SP_ComputerIcon,
    "Memory & Learning": QStyle.SP_FileDialogDetailedView,
    "System": QStyle.SP_DriveHDIcon,
    "Advanced": QStyle.SP_FileDialogListView,
}


def desktop_entries(catalog):
    """Map registry records to stable page keys, including unavailable apps."""
    rows = []
    for app in catalog:
        if app.get("kind") == "module":
            module_id = app["module_id"]
            key = "module::" + module_id
            group = group_for(module_id)
        else:
            key = app["target"]
            group = CORE_GROUPS.get(key, "Everyday")
        rows.append(dict(app, key=key, group=group))
    if not any(row["key"] == "Hub" for row in rows):
        rows.append(dict(key="Hub", title="Home Dashboard", group="Everyday", kind="core",
                         available=True, description="Open your personalised Apollo dashboard and live overview."))
    if not any(row["key"] == "Gateway" for row in rows):
        rows.append(dict(key="Gateway", title="Intelligence Gateway", group="System",
                         kind="core", available=True, description="Manage model providers and diagnostics."))
    return sorted(rows, key=lambda row: (row["title"].casefold(), row["key"]))


def matching_entries(rows, query="", group="All"):
    terms = query.casefold().split()
    return [row for row in rows if (group == "All" or row["group"] == group)
            and all(term in " ".join(str(row.get(field, "")) for field in
                    ("title", "description", "group", "key")).casefold() for term in terms)]


class AppTileDelegate(QStyledItemDelegate):
    """Draw names in the whole tile, not Qt's icon-width text rectangle."""
    def __init__(self, parent):
        super().__init__(parent)
        self.icons = True
        self.theme = None

    def colour(self, source, role="accent"):
        return QColor(self.theme.color(source, role) if self.theme else source)

    def sizeHint(self, option, index):
        return QSize(158, 104) if self.icons else QSize(260, 56)

    def paint(self, painter, option, index):
        row = index.data(Qt.UserRole)
        if not isinstance(row, dict):
            return super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        painter.setPen(self.colour("#24caae" if selected else "#17675d" if hover else "#0d3c39"))
        painter.setBrush(self.colour("#0c3935" if selected else "#0b282a" if hover else "#0a2223"))
        painter.drawRoundedRect(rect, 7, 7)
        available = bool(row.get("available"))
        icon_size = 32 if self.icons else 28
        icon_x = rect.center().x() - icon_size // 2 if self.icons else rect.left() + 10
        icon_y = rect.top() + 8 if self.icons else rect.center().y() - icon_size // 2
        icon_rect = QRect(icon_x, icon_y, icon_size, icon_size)
        painter.setPen(self.colour("#17675d"))
        painter.setBrush(self.colour("#103536"))
        painter.drawRoundedRect(icon_rect.adjusted(-3, -3, 3, 3), 7, 7)
        # Native icons remain recognisable; category descriptions are always textual.
        icon = index.data(Qt.DecorationRole)
        if icon is not None:
            icon.paint(painter, icon_rect)
        painter.setFont(option.font)
        painter.setPen(self.colour("#e7fffb" if available else "#91bdb6", "text"))
        title = str(row["title"])
        if self.icons:
            title_rect = QRect(rect.left()+6, icon_rect.bottom()+7, rect.width()-12, rect.height()-(52 if available else 65))
            painter.save()
            painter.setClipRect(title_rect)
            painter.drawText(title_rect, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, title)
            painter.restore()
            if not available:
                painter.setPen(self.colour("#e5a2a2", "text"))
                small = QFont(option.font)
                small.setPointSizeF(max(8, small.pointSizeF()-2))
                painter.setFont(small)
                painter.drawText(rect.adjusted(4, 0, -4, -2), Qt.AlignHCenter | Qt.AlignBottom, "Unavailable")
        else:
            left = icon_rect.right()+13
            title_rect = QRect(left, rect.top()+6, rect.right()-left-6, 20)
            painter.drawText(title_rect, Qt.AlignVCenter,
                             option.fontMetrics.elidedText(title, Qt.ElideRight, title_rect.width()))
            painter.setPen(self.colour("#9fc8c1" if available else "#e5a2a2", "text"))
            painter.drawText(QRect(left, rect.top()+27, rect.right()-left-6, 17),
                             Qt.AlignVCenter, row["group"] + ("" if available else " · Unavailable"))
        painter.restore()


class DesktopPage(QWidget):
    launch_requested = Signal(str)
    manage_requested = Signal()
    pin_requested = Signal(str)
    refresh_requested = Signal()

    def __init__(self, is_pinned, parent=None):
        super().__init__(parent)
        self.setObjectName("apolloDesktop")
        self._is_pinned = is_pinned
        self._rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(12)
        title = QLabel("Apollo Desktop")
        title.setObjectName("desktopTitle")
        layout.addWidget(title)
        actions = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find an application…")
        self.search.setAccessibleName("Search applications")
        self.search.setClearButtonEnabled(True)
        actions.addWidget(self.search, 1)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.setAccessibleName("Application category")
        actions.addWidget(self.category)
        self.view_mode = QComboBox()
        self.view_mode.addItems(["Icons", "List"])
        self.view_mode.setAccessibleName("Application view")
        actions.addWidget(self.view_mode)
        layout.addLayout(actions)

        self.count = QLabel()
        self.count.setObjectName("desktopCount")
        layout.addWidget(self.count)
        self.apps = QListWidget()
        self.apps.setObjectName("desktopApps")
        self.delegate = AppTileDelegate(self.apps)
        self.apps.setItemDelegate(self.delegate)
        self.apps.setMouseTracking(True)
        self.apps.setSelectionMode(QAbstractItemView.SingleSelection)
        self.apps.setResizeMode(QListView.Adjust)
        self.apps.setMovement(QListView.Static)
        self.apps.setWordWrap(True)
        self.apps.setUniformItemSizes(True)
        self.apps.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.apps.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.apps.setTextElideMode(Qt.ElideRight)
        self.apps.setAccessibleName("Installed Apollo applications")
        layout.addWidget(self.apps, 1)

        panel = QFrame()
        panel.setObjectName("desktopDetails")
        details = QVBoxLayout(panel)
        details.setContentsMargins(14, 10, 14, 10)
        self.title = QLabel("Select an application")
        self.title.setObjectName("desktopSelection")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.PlainText)
        details.addWidget(self.title)
        self.description = QLabel("Double-click an application to open it.")
        self.description.setTextFormat(Qt.PlainText)
        self.description.setWordWrap(True)
        details.addWidget(self.description)
        buttons = QHBoxLayout()
        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("primaryAction")
        self.pin_button = QPushButton("Pin shortcut")
        self.manage_button = QPushButton("Manage modules")
        self.refresh_button = QPushButton("Refresh")
        for button in (self.open_button, self.pin_button, self.manage_button, self.refresh_button):
            buttons.addWidget(button)
        buttons.addStretch()
        details.addLayout(buttons)
        layout.addWidget(panel)

        self.search.textChanged.connect(self._render)
        self.category.currentTextChanged.connect(self._render)
        self.view_mode.currentIndexChanged.connect(self._set_mode)
        self.apps.currentItemChanged.connect(self._selection_changed)
        self.apps.itemActivated.connect(lambda item: self._open())
        self.open_button.clicked.connect(self._open)
        self.pin_button.clicked.connect(self._pin)
        self.manage_button.clicked.connect(self.manage_requested.emit)
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        self._set_mode()

    def set_apollo_theme(self, theme):
        self.delegate.theme = theme
        self.apps.viewport().update()

    def refresh_pins(self):
        self._render()

    def set_catalog(self, catalog):
        self._rows = desktop_entries(catalog)
        self._render()

    def _set_mode(self, *_):
        icons = self.view_mode.currentIndex() == 0
        self.delegate.icons = icons
        self.apps.setViewMode(QListView.IconMode if icons else QListView.ListMode)
        self.apps.setFlow(QListView.LeftToRight if icons else QListView.TopToBottom)
        self.apps.setWrapping(icons)
        self.apps.setGridSize(QSize(166, 112) if icons else QSize())
        self.apps.setIconSize(QSize(36, 36) if icons else QSize(24, 24))
        self._render()

    def _selected(self):
        item = self.apps.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _render(self, *_):
        previous = self._selected()
        category = self.category.currentText()
        rows = matching_entries(self._rows, self.search.text(), "All" if category == "Pinned" else category)
        if category == "Pinned":
            rows = [row for row in rows if self._is_pinned(row["key"])]
        self.apps.clear()
        for row in rows:
            title = row["title"]
            available = bool(row.get("available"))
            display = title if available else title + "\nUnavailable"
            item = QListWidgetItem(self.style().standardIcon(ICONS[row["group"]]), display)
            item.setData(Qt.UserRole, row)
            item.setToolTip(f"{title}\n{row.get('description', '')}\n{row['group']} — "
                            + ("Ready" if available else "Unavailable"))
            self.apps.addItem(item)
            if previous and previous["key"] == row["key"]:
                self.apps.setCurrentItem(item)
        self.count.setText(f"{len(rows)} applications" if rows else "No matching applications")
        self._selection_changed()

    def _selection_changed(self, *_):
        row = self._selected()
        self.open_button.setEnabled(bool(row))
        self.pin_button.setEnabled(bool(row and row.get("available") and row["key"] not in ("Settings", "Hub")))
        if not row:
            self.title.setText("Select an application")
            self.open_button.setText("Open")
            self.description.setText("Double-click an application to open it.")
            self.pin_button.setText("Pin shortcut")
            return
        self.title.setText(row["title"])
        status = "Ready" if row.get("available") else "Unavailable — inspect in Modules"
        self.description.setText(f"{row['group']}  ·  {status}\n{row.get('description', '')}")
        self.open_button.setText("Open" if row.get("available") else "Inspect in Modules")
        self.pin_button.setText("Unpin shortcut" if self._is_pinned(row["key"]) else "Pin shortcut")

    def _open(self):
        row = self._selected()
        if row:
            if row.get("available"):
                self.launch_requested.emit(row["key"])
            else:
                self.manage_requested.emit()

    def _pin(self):
        row = self._selected()
        if row and row.get("available"):
            self.pin_requested.emit(row["key"])
            self._render()


class DesktopTaskbar(QFrame):
    """One tab per opened view. Closing a tab never disables its module."""
    activated = Signal(str)
    close_requested = Signal(str)
    favourites_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("desktopTaskbar")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)
        self.desktop = QPushButton("▦  Desktop")
        self.desktop.setCheckable(True)
        self.desktop.clicked.connect(lambda: self.activated.emit("Apps"))
        row.addWidget(self.desktop)
        self.speak = QPushButton("◉  Speak")
        self.speak.setCheckable(True)
        self.speak.clicked.connect(lambda: self.activated.emit("Speak"))
        row.addWidget(self.speak)
        self.tabs = QTabBar()
        self.tabs.setObjectName("desktopTasks")
        self.tabs.setDocumentMode(False)
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.tabs.currentChanged.connect(self._activate)
        self.tabs.tabBarClicked.connect(self._activate)
        self._foreground = None
        self.tabs.tabCloseRequested.connect(self._close)
        row.addWidget(self.tabs, 1)
        self.favourites = QPushButton("Shortcuts")
        self.favourites.setCheckable(True)
        self.favourites.clicked.connect(self.favourites_requested.emit)
        row.addWidget(self.favourites)

    def _index(self, key):
        return next((i for i in range(self.tabs.count()) if self.tabs.tabData(i) == key), -1)

    def select(self, key, title):
        self._foreground = key
        self.desktop.setChecked(key == "Apps")
        self.speak.setChecked(key == "Speak")
        self.tabs.blockSignals(True)
        try:
            if key not in ("Apps", "Speak"):
                index = self._index(key)
                if index < 0:
                    index = self.tabs.addTab(title)
                    self.tabs.setTabData(index, key)
                    self.tabs.setTabToolTip(index, title)
                self.tabs.setCurrentIndex(index)
                self.tabs.setEnabled(True)
            else:
                # Keep open views clickable but avoid implying one is foreground.
                self.tabs.setCurrentIndex(-1)
            self.tabs.setProperty("desktopForeground", key not in ("Apps", "Speak"))
            self.tabs.style().unpolish(self.tabs)
            self.tabs.style().polish(self.tabs)
        finally:
            self.tabs.blockSignals(False)

    def forget(self, key):
        index = self._index(key)
        if index >= 0:
            self.tabs.blockSignals(True)
            try:
                self.tabs.removeTab(index)
            finally:
                self.tabs.blockSignals(False)

    def keys(self):
        return [self.tabs.tabData(i) for i in range(self.tabs.count())]

    def _activate(self, index):
        if index >= 0 and self.tabs.tabData(index) != self._foreground:
            self.activated.emit(self.tabs.tabData(index))

    def _close(self, index):
        if index >= 0:
            self.close_requested.emit(self.tabs.tabData(index))


DESKTOP_STYLE = """
QWidget#apolloDesktop { background: #07191a; }
QLabel#desktopTitle { font-size: 26px; font-weight: 700; }
QWidget#apolloDesktop QLabel { background: transparent; }
QLabel#desktopCount { color: #9fc8c1; font-size: 12px; }
QLabel#desktopSelection { color: #e7fffb; font-size: 16px; font-weight: 700; }
QListWidget#desktopApps { background: #061617; border: 1px solid #135a53;
    border-radius: 8px; padding: 5px; }
QListWidget#desktopApps::item { margin: 3px; padding: 7px; border-radius: 6px;
    border: 1px solid transparent; background: transparent; }
QListWidget#desktopApps::item:hover { background: #0b282a; border: 1px solid #17675d; }
QListWidget#desktopApps::item:selected { background: #0c3935; border: 1px solid #24caae; }
QFrame#desktopDetails, QFrame#desktopTaskbar { background: #0a2223;
    border: 1px solid #135a53; border-radius: 8px; }
QFrame#desktopTaskbar QPushButton { padding: 7px 12px; border-radius: 6px; }
QFrame#desktopTaskbar QPushButton:checked { background: #0c3935; border: 1px solid #24caae; }
QTabBar#desktopTasks::tab { padding: 8px 12px; min-width: 70px;
    max-width: 200px; border-radius: 5px; }
QTabBar#desktopTasks::tab:selected { border-bottom: 2px solid #24caae; }
QTabBar#desktopTasks[desktopForeground="false"]::tab:selected {
    background: #081f20; color: #9fc8c1; border-color: #135a53; }
"""
