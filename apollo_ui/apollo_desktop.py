"""Apollo's native desktop launcher and taskbar. No module execution on discovery."""
from pathlib import Path
from PySide6.QtCore import Qt, QSize, Signal, QRect, QEvent
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QWidget, QLabel, QVBoxLayout, QHBoxLayout, QLineEdit, QComboBox,
    QListWidget, QListWidgetItem, QListView, QPushButton, QTabBar, QStyle,
    QAbstractItemView, QFrame, QSizePolicy, QStyledItemDelegate, QScrollArea,
    QStackedWidget, QStackedLayout, QGraphicsOpacityEffect, QMessageBox,
    QBoxLayout, QMenu,
)
from apollo_module_catalog import group_for
from apollo_home_core import ApolloCoreCanvas
from apollo_desktop_layout import DesktopLayoutStore
from apollo_desktop_board import ShortcutBoard
from apollo_sidebar_button import SidebarButton
from apollo_desktop_widgets import WidgetPreferences, ChatWidget, ClockWidget, WIDGET_STYLE

CORE_GROUPS = {
    "Speak": "Everyday", "Chat": "Everyday", "Medical": "Everyday", "Train": "Memory & Learning",
    "Web": "Memory & Learning", "Coding": "Coding", "Memory": "Memory & Learning",
    "Modules": "System", "System": "System", "Settings": "System", "Gateway": "System",
}
CATEGORIES = ("Desktop", "All", "Pinned", "Everyday", "Coding", "Memory & Learning", "System", "Advanced")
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
    if not any(row["key"] == "Speak" for row in rows):
        rows.append(dict(key="Speak", title="Speak", group="Everyday", kind="core",
                         available=True, description="Open Apollo's full-screen voice and conversation view."))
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
        fill = self.colour("#0c3935" if selected else "#0b282a" if hover else "#0a2223")
        fill.setAlpha(215 if selected or hover else 175)
        painter.setBrush(fill)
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
    widget_visibility_changed = Signal(str, bool)
    mode_changed = Signal(bool)

    def __init__(self, is_pinned, parent=None, *, layout_path=None, reduced_motion=False):
        super().__init__(parent)
        self.setObjectName("apolloDesktop")
        self.layout_store = DesktopLayoutStore(layout_path)
        self._board_active = False
        self.widget_preferences = WidgetPreferences(Path(layout_path).with_name('desktop_widgets.json') if layout_path else None)
        self.widgets = {}
        self._is_pinned = is_pinned
        self._rows = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 14)
        layout.setSpacing(12)
        title = QLabel("Apollo Desktop")
        title.setObjectName("desktopTitle")
        heading = QHBoxLayout()
        heading.addWidget(title)
        heading.addStretch()
        self.activity_label = QLabel("Apollo · Ready")
        self.activity_label.setObjectName("desktopActivity")
        self.activity_label.setTextFormat(Qt.PlainText)
        heading.addWidget(self.activity_label)
        self.heading_panel = QWidget()
        self.heading_panel.setLayout(heading)
        heading.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.heading_panel)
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
        self.actions_panel = QWidget()
        self.actions_panel.setLayout(actions)
        actions.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.actions_panel)

        self.count = QLabel()
        self.count.setObjectName("desktopCount")
        status_row = QHBoxLayout()
        status_row.addWidget(self.count, 1)
        self.reset_button = QPushButton("Reset layout")
        self.reset_button.setMinimumHeight(38)
        self.reset_button.clicked.connect(self._reset_layout)
        status_row.addWidget(self.reset_button)
        self.status_panel = QWidget()
        self.status_panel.setLayout(status_row)
        status_row.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.status_panel)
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
        self.apps.viewport().setObjectName("desktopAppsViewport")
        self.apps.viewport().setAutoFillBackground(False)
        self.board = ShortcutBoard(self.layout_store)
        self.board.selection_changed.connect(lambda _: self._selection_changed())
        self.board.open_requested.connect(self._open_key)
        self.board.layout_error.connect(self._show_layout_error)
        self.board_scroll = QScrollArea()
        self.board_scroll.setObjectName("desktopBoardScroll")
        self.board_scroll.setFrameShape(QFrame.NoFrame)
        self.board_scroll.setWidgetResizable(True)
        self.board_scroll.setWidget(self.board)
        self.board_scroll.viewport().setObjectName("desktopBoardViewport")
        self.board_scroll.viewport().setAutoFillBackground(False)
        self.views = QStackedWidget()
        self.views.setObjectName("desktopViews")
        self.views.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.views.addWidget(self.apps)
        self.views.addWidget(self.board_scroll)

        # The same CPU-painted core as Speak, behind the application layer.
        # It receives existing activity updates; no second speech engine.
        self.wallpaper = ApolloCoreCanvas()
        self.wallpaper.setObjectName("desktopWallpaper")
        self.wallpaper.expanded = True
        self.wallpaper.wallpaper = True
        self.wallpaper.show_side_labels = False
        self.wallpaper.setMinimumSize(0, 0)
        self.wallpaper.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.wallpaper.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.wallpaper.set_reduced_motion(reduced_motion)
        self.wallpaper_fade = QGraphicsOpacityEffect(self.wallpaper)
        self.wallpaper_fade.setOpacity(.45)
        self.wallpaper.setGraphicsEffect(self.wallpaper_fade)
        surface = self.surface = QFrame()
        surface.setObjectName("desktopSurface")
        surface.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        surface.setMinimumHeight(100)
        layers = self.layers = QStackedLayout(surface)
        layers.setContentsMargins(2, 2, 2, 2)
        layers.setStackingMode(QStackedLayout.StackAll)
        layers.addWidget(self.wallpaper)
        layers.addWidget(self.views)
        layers.setCurrentWidget(self.views)
        layout.addWidget(surface, 1)

        panel = self.details_panel = QFrame()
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
        self.pin_button = QPushButton("Pin to taskbar")
        self.desktop_pin_button = QPushButton("Add to desktop")
        self.manage_button = QPushButton("Modules")
        self.refresh_button = QPushButton("Refresh")
        for button in (self.open_button, self.desktop_pin_button, self.pin_button, self.manage_button, self.refresh_button):
            button.setMinimumHeight(38)
            button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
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
        self.desktop_pin_button.clicked.connect(self._toggle_desktop_shortcut)
        self.manage_button.clicked.connect(self.manage_requested.emit)
        self.refresh_button.clicked.connect(self.refresh_requested.emit)
        # Widgets live above the scroll viewport so their positions are independent
        # of shortcut scrolling and are not affected by an overlay taskbar.
        viewport = self.board_scroll.viewport()
        self.widgets = {"chat": ChatWidget(viewport), "clock": ClockWidget(viewport)}
        for key, widget in self.widgets.items():
            widget.hide()
            widget.close_requested.connect(lambda k=key: self.set_widget_enabled(k, False))
            widget.position_changed.connect(lambda k=key: self._save_widget_position(k))
        viewport.installEventFilter(self)
        self.board.setContextMenuPolicy(Qt.CustomContextMenu)
        self.board.customContextMenuRequested.connect(self._desktop_context_menu)
        self.board.shortcut_menu_requested.connect(self._shortcut_context_menu)
        self._set_mode()

    def bind_chat(self, workspace, open_chat, send_chat, extra_busy):
        self.widgets["chat"].bind(workspace, open_chat, send_chat, extra_busy)

    def show_desktop(self):
        self.search.clear()
        self.view_mode.setCurrentIndex(0)
        self.category.setCurrentText("Desktop")
        self._render()

    def show_catalog(self):
        self.category.setCurrentText("All")
        self.search.clear()
        self.search.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.board_scroll.viewport() and event.type() == QEvent.Resize:
            self._position_widgets()
        return super().eventFilter(watched, event)

    def _position_widgets(self):
        for key, widget in self.widgets.items():
            enabled, x, y = self.widget_preferences.values[key]
            visible = enabled and self._board_active
            if visible:
                widget.place(x, y)
            widget.setVisible(visible)
            if visible:
                widget.raise_()

    def set_widget_enabled(self, key, enabled):
        if key not in self.widgets:
            return
        _, x, y = self.widget_preferences.values[key]
        try:
            self.widget_preferences.replace(key, (bool(enabled), x, y))
        except (OSError, ValueError) as exc:
            self._show_layout_error(str(exc))
        self._position_widgets()
        self.widget_visibility_changed.emit(key, self.widget_preferences.values[key][0])

    def _save_widget_position(self, key):
        enabled, old_x, old_y = self.widget_preferences.values[key]
        x, y = self.widgets[key].normalized_position()
        dx, dy = self.widgets[key].bounds()
        try:
            self.widget_preferences.replace(key, (enabled, x if dx else old_x, y if dy else old_y))
        except (OSError, ValueError) as exc:
            self._show_layout_error(str(exc))
            self._position_widgets()

    def _populate_widget_menu(self, menu):
        for key, title in (("chat", "Apollo Chat"), ("clock", "Clock")):
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(self.widget_preferences.values[key][0])
            action.triggered.connect(lambda checked, k=key: self.set_widget_enabled(k, checked))

    def _desktop_context_menu(self, point):
        menu = QMenu(self)
        menu.addAction("All applications").triggered.connect(self.show_catalog)
        self._populate_widget_menu(menu.addMenu("Desktop widgets"))
        menu.addSeparator()
        menu.addAction("Reset shortcut layout").triggered.connect(self._reset_layout)
        menu.exec(self.board.mapToGlobal(point))

    def _shortcut_context_menu(self, key, global_point):
        self.board.select(key)
        row = self._selected()
        if not row:
            return
        menu = QMenu(self)
        menu.addAction("Open" if row.get("available") else "Inspect in Modules").triggered.connect(self._open)
        menu.addAction("Remove shortcut").triggered.connect(self._toggle_desktop_shortcut)
        if self.pin_button.isEnabled():
            menu.addAction(self.pin_button.text()).triggered.connect(self._pin)
        menu.addSeparator()
        menu.addAction("All applications").triggered.connect(self.show_catalog)
        menu.exec(global_point)

    def _set_clean_chrome(self):
        clean = self._board_active
        for panel in (self.heading_panel, self.actions_panel, self.status_panel, self.details_panel):
            panel.setVisible(not clean)
        self.layout().setContentsMargins(*( (0, 0, 0, 0) if clean else (22, 18, 22, 14)))
        self.layout().setSpacing(0 if clean else 12)
        self.layers.setContentsMargins(*( (0, 0, 0, 0) if clean else (2, 2, 2, 2)))
        self.surface.setProperty("cleanDesktop", clean)
        self.surface.style().unpolish(self.surface)
        self.surface.style().polish(self.surface)
        self.mode_changed.emit(clean)

    def set_apollo_theme(self, theme):
        self.delegate.theme = theme
        self.board.set_apollo_theme(theme)
        self.wallpaper.set_apollo_theme(theme)
        self.apps.viewport().update()

    def set_activity(self, activity):
        self.wallpaper.set_activity(activity)
        title = "Apollo · " + activity.title
        if self.activity_label.text() != title:
            self.activity_label.setText(title)

    def set_reduced_motion(self, reduced):
        self.wallpaper.set_reduced_motion(reduced)

    def _show_layout_error(self, message):
        QMessageBox.warning(self, "Apollo Desktop", message)

    def _reset_layout(self):
        if QMessageBox.question(self, "Reset desktop layout",
                "Restore the original shortcut positions? Installed apps and taskbar pins will not change.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            self.layout_store.reset()
            self._render()
        except (OSError, ValueError) as exc:
            self._show_layout_error(str(exc))

    def _toggle_desktop_shortcut(self):
        row = self._selected()
        if row is None:
            return
        key = row["key"]
        try:
            if key in self.layout_store.positions():
                self.layout_store.remove(key)
            else:
                self.layout_store.add(key, self.board.visible_columns())
            self._render()
        except (OSError, ValueError) as exc:
            self._show_layout_error(str(exc))

    def _open_key(self, key):
        row = next((row for row in self._rows if row["key"] == key), None)
        if row is None:
            return
        if row.get("available"):
            self.launch_requested.emit(key)
        else:
            self.manage_requested.emit()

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
        if self._board_active:
            return next((row for row in self._rows if row["key"] == self.board.selected_key), None)
        item = self.apps.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _render(self, *_):
        previous = self._selected()
        previous_key = previous["key"] if previous else None
        category = self.category.currentText()
        query = self.search.text().strip()
        positions = self.layout_store.positions()
        self._board_active = category == "Desktop" and not query and self.view_mode.currentIndex() == 0
        self.reset_button.setVisible(self._board_active)
        self._set_clean_chrome()
        if self._board_active:
            self.views.setCurrentWidget(self.board_scroll)
            self.board.set_rows(self._rows,
                lambda row: self.style().standardIcon(ICONS[row["group"]]), previous_key)
            count = len(self.board.buttons)
            self.count.setText(f"{count} shortcuts · Drag to arrange · Double-click to open" if count
                               else "No shortcuts. Choose All to add applications.")
            self._selection_changed()
            self._position_widgets()
            return
        self.views.setCurrentWidget(self.apps)
        self._position_widgets()
        rows = matching_entries(self._rows, query, "All" if category in ("Desktop", "Pinned") else category)
        if category == "Pinned":
            rows = [row for row in rows if self._is_pinned(row["key"])]
        elif category == "Desktop" and not query:
            rows = [row for row in rows if row["key"] in positions]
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
            if previous_key == row["key"]:
                self.apps.setCurrentItem(item)
        self.count.setText(f"{len(rows)} applications" if rows else "No matching applications")
        self._selection_changed()

    def _selection_changed(self, *_):
        row = self._selected()
        self.open_button.setEnabled(bool(row))
        self.desktop_pin_button.setEnabled(bool(row))
        self.pin_button.setEnabled(bool(row and row.get("available") and row["key"] not in ("Settings", "Hub", "Speak")))
        if not row:
            self.title.setText("Select an application")
            self.open_button.setText("Open")
            self.description.setText("Double-click an application to open it.")
            self.pin_button.setText("Pin to taskbar")
            self.desktop_pin_button.setText("Add to desktop")
            return
        self.title.setText(row["title"])
        status = "Ready" if row.get("available") else "Unavailable — inspect in Modules"
        self.description.setText(f"{row['group']}  ·  {status}\n{row.get('description', '')}")
        self.open_button.setText("Open" if row.get("available") else "Inspect in Modules")
        self.pin_button.setText("Unpin from taskbar" if self._is_pinned(row["key"]) else "Pin to taskbar")
        self.desktop_pin_button.setText("Remove from desktop" if row["key"] in self.layout_store.positions()
                                        else "Add to desktop")

    def _open(self):
        row = self._selected()
        if row:
            self._open_key(row["key"])

    def _pin(self):
        row = self._selected()
        if row and row.get("available") and row["key"] not in ("Settings", "Hub", "Speak"):
            self.pin_requested.emit(row["key"])
            self._render()


TASKBAR_EDGES = ("left", "right", "top", "bottom")
SIDE_DOCK_WIDTH = 210


def normalize_taskbar_edge(value):
    return value if isinstance(value, str) and value in TASKBAR_EDGES else "left"


class DesktopTaskbar(QFrame):
    """One dock with four orientations; one open-view registry in all of them."""
    activated = Signal(str)
    close_requested = Signal(str)
    favourites_requested = Signal()
    edge_requested = Signal(str)
    fullscreen_requested = Signal()
    quit_requested = Signal()
    catalog_requested = Signal()
    widget_requested = Signal(str, bool)
    auto_hide_requested = Signal(bool)

    def __init__(self, parent=None, *, edge="left"):
        super().__init__(parent)
        self.setObjectName("desktopTaskbar")
        self.edge = normalize_taskbar_edge(edge)
        self._foreground = None
        self._vertical_signature = None
        self._vertical_buttons = {}
        self.dock_layout = QBoxLayout(QBoxLayout.LeftToRight, self)
        self.dock_layout.setContentsMargins(10, 8, 10, 8)
        self.dock_layout.setSpacing(8)
        self.desktop = QPushButton("▦  Desktop")
        self.desktop.setCheckable(True)
        self.desktop.clicked.connect(lambda: self.activated.emit("Apps"))
        self.dock_layout.addWidget(self.desktop)
        self.speak = QPushButton("◉  Speak")
        self.speak.setCheckable(True)
        self.speak.clicked.connect(lambda: self.activated.emit("Speak"))
        self.dock_layout.addWidget(self.speak)

        self.open_apps_title = QLabel("Open apps")
        self.open_apps_title.setObjectName("taskbarSection")
        self.dock_layout.addWidget(self.open_apps_title)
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
        self.tabs.tabCloseRequested.connect(self._close)
        self.tabs.tabMoved.connect(lambda *_: self._refresh_vertical())
        self.dock_layout.addWidget(self.tabs, 1)

        self.tasks_scroll = QScrollArea()
        self.tasks_scroll.setObjectName("verticalTaskScroll")
        self.tasks_scroll.setFrameShape(QFrame.NoFrame)
        self.tasks_scroll.setWidgetResizable(True)
        self.tasks_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tasks_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.tasks_host = QWidget()
        self.tasks_host.setObjectName("verticalTaskHost")
        self.tasks_host_layout = QVBoxLayout(self.tasks_host)
        self.tasks_host_layout.setContentsMargins(0, 0, 0, 0)
        self.tasks_host_layout.setSpacing(4)
        self.tasks_host_layout.setAlignment(Qt.AlignTop)
        self.tasks_scroll.setWidget(self.tasks_host)
        self.dock_layout.addWidget(self.tasks_scroll, 1)

        self.favourites = QPushButton("Pinned apps")
        self.favourites.setToolTip("Open your pinned applications without leaving the desktop.")
        self.favourites_menu = QMenu(self.favourites)
        self.favourites_menu.aboutToShow.connect(self.favourites_requested.emit)
        self.favourites.setMenu(self.favourites_menu)
        self.dock_layout.addWidget(self.favourites)
        self.fullscreen = QPushButton("Full screen")
        self.fullscreen.setToolTip("Toggle fullscreen workspace (F11). Escape exits fullscreen.")
        self.fullscreen.clicked.connect(self.fullscreen_requested.emit)
        self.dock_layout.addWidget(self.fullscreen)
        self.options = QPushButton("Menu")
        self.options.setToolTip("Applications, desktop widgets and taskbar options · F10 reveals taskbar")
        self.options_menu = QMenu(self.options)
        self.options_menu.addAction("All applications").triggered.connect(self.catalog_requested.emit)
        widgets_menu = self.options_menu.addMenu("Desktop widgets")
        self.widget_actions = {}
        for key, title in (("chat", "Apollo Chat"), ("clock", "Clock")):
            action = widgets_menu.addAction(title)
            action.setCheckable(True)
            action.triggered.connect(lambda checked, k=key: self.widget_requested.emit(k, checked))
            self.widget_actions[key] = action
        self.options_menu.addSeparator()
        self.auto_hide_action = self.options_menu.addAction("Auto-hide taskbar")
        self.auto_hide_action.setCheckable(True)
        self.auto_hide_action.setChecked(True)
        self.auto_hide_action.triggered.connect(self.auto_hide_requested.emit)
        self.options_menu.addSeparator()
        self.edge_actions = {}
        for item in TASKBAR_EDGES:
            action = self.options_menu.addAction("Dock " + item)
            action.setCheckable(True)
            action.triggered.connect(lambda checked=False, edge=item: self.edge_requested.emit(edge))
            self.edge_actions[item] = action
        self.options_menu.addSeparator()
        self.options_menu.addAction("Close Apollo").triggered.connect(self.quit_requested.emit)
        self.options.setMenu(self.options_menu)
        self.dock_layout.addWidget(self.options)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda point: self.options_menu.exec(self.mapToGlobal(point)))
        for button in (self.desktop, self.speak, self.favourites, self.fullscreen, self.options):
            button.setMinimumHeight(34)
            button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.set_edge(self.edge)

    @property
    def vertical(self):
        return self.edge in ("left", "right")

    def set_edge(self, edge):
        self.edge = normalize_taskbar_edge(edge)
        vertical = self.vertical
        self.dock_layout.setDirection(QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight)
        self.tabs.setVisible(not vertical)
        self.tasks_scroll.setVisible(vertical)
        self.open_apps_title.setVisible(vertical)
        if vertical:
            self.setFixedWidth(SIDE_DOCK_WIDTH)
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        else:
            self.setMinimumWidth(0)
            self.setMaximumWidth(16777215)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for item, action in self.edge_actions.items():
            action.setChecked(item == self.edge)
        self._refresh_vertical()
        self.updateGeometry()

    def set_fullscreen(self, enabled):
        self.fullscreen.setText("Exit full screen" if enabled else "Full screen")

    def _index(self, key):
        return next((i for i in range(self.tabs.count()) if self.tabs.tabData(i) == key), -1)

    def _refresh_vertical(self):
        signature = tuple((self.tabs.tabData(i), self.tabs.tabText(i))
                          for i in range(self.tabs.count()))
        if signature != self._vertical_signature:
            previous_scroll = self.tasks_scroll.verticalScrollBar().value()
            self._vertical_signature = signature
            self._vertical_buttons.clear()
            while self.tasks_host_layout.count():
                item = self.tasks_host_layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().hide()
                    item.widget().deleteLater()
            if not signature:
                note = QLabel("No open apps")
                note.setObjectName("taskbarEmpty")
                self.tasks_host_layout.addWidget(note)
            for key, title in signature:
                row = QWidget()
                row.setObjectName("verticalTaskRow")
                layout = QHBoxLayout(row)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(3)
                button = SidebarButton()
                button.setCheckable(True)
                button.set_navigation("◈", title, False, SIDE_DOCK_WIDTH-20-18-28-3)
                button.setToolTip(title)
                button.clicked.connect(lambda checked=False, target=key: self.activated.emit(target))
                layout.addWidget(button, 1)
                close = QPushButton("×")
                close.setObjectName("taskClose")
                close.setFixedSize(27, 32)
                close.setToolTip("Close " + title + " view")
                close.setAccessibleName("Close " + title + " view")
                close.clicked.connect(lambda checked=False, target=key: self.close_requested.emit(target))
                layout.addWidget(close)
                self.tasks_host_layout.addWidget(row)
                self._vertical_buttons[key] = button
            self.tasks_scroll.verticalScrollBar().setValue(previous_scroll)
        for key, button in self._vertical_buttons.items():
            button.setChecked(key == self._foreground)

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
                self.tabs.setTabText(index, title)
                self.tabs.setTabToolTip(index, title)
                self.tabs.setCurrentIndex(index)
                self.tabs.setEnabled(True)
            else:
                self.tabs.setCurrentIndex(-1)
            self.tabs.setProperty("desktopForeground", key not in ("Apps", "Speak"))
            self.tabs.style().unpolish(self.tabs)
            self.tabs.style().polish(self.tabs)
        finally:
            self.tabs.blockSignals(False)
        self._refresh_vertical()

    def forget(self, key):
        index = self._index(key)
        if index >= 0:
            self.tabs.blockSignals(True)
            try:
                self.tabs.removeTab(index)
            finally:
                self.tabs.blockSignals(False)
            self._refresh_vertical()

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
QFrame#desktopSurface { background: #061617; border: 1px solid #135a53; border-radius: 8px; }
QFrame#desktopSurface[cleanDesktop="true"] { border: 0; border-radius: 0; }
QLabel#desktopActivity { color: #9ff7e5; font-weight: 600; }
QStackedWidget#desktopViews, QScrollArea#desktopBoardScroll, QWidget#desktopBoard,
QWidget#desktopBoardViewport, QListWidget#desktopApps, QWidget#desktopAppsViewport {
    background: transparent; border: 0px; }
QListWidget#desktopApps { padding: 5px; }
QListWidget#desktopApps::item { margin: 3px; padding: 7px; border-radius: 6px;
    border: 1px solid transparent; background: transparent; }
QListWidget#desktopApps::item:hover { background: #0b282a; border: 1px solid #17675d; }
QListWidget#desktopApps::item:selected { background: #0c3935; border: 1px solid #24caae; }
QFrame#desktopDetails, QFrame#desktopTaskbar { background: #0a2223;
    border: 1px solid #135a53; border-radius: 8px; }
QFrame#desktopTaskbar { border-radius: 0; }
QFrame#desktopTaskbar QPushButton { padding: 7px 12px; border-radius: 6px; }
QFrame#desktopTaskbar QPushButton:checked { background: #0c3935; border: 1px solid #24caae; }
QLabel#taskbarSection { color: #9fc8c1; background: transparent; font-weight: 600; padding: 6px 3px; }
QLabel#taskbarEmpty { color: #91bdb6; background: transparent; padding: 6px 3px; }
QScrollArea#verticalTaskScroll, QWidget#verticalTaskHost, QWidget#verticalTaskRow {
    background: transparent; border: 0px; }
QFrame#desktopTaskbar QPushButton#taskClose { padding: 0px; background: transparent;
    border: 1px solid transparent; color: #9fc8c1; font-size: 18px; }
QFrame#desktopTaskbar QPushButton#taskClose:hover { color: #e5a2a2; border: 1px solid #17675d; }
QTabBar#desktopTasks::tab { padding: 8px 12px; min-width: 70px;
    max-width: 200px; border-radius: 5px; }
QTabBar#desktopTasks::tab:selected { border-bottom: 2px solid #24caae; }
QTabBar#desktopTasks[desktopForeground="false"]::tab:selected {
    background: #081f20; color: #9fc8c1; border-color: #135a53; }
""" + WIDGET_STYLE
