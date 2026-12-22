"""Apollo desktop file browser: familiar local navigation with original styling."""
import os
import shutil
from pathlib import Path

from PySide6.QtCore import (QDir, QFile, QMimeData, QObject, QRunnable, QStandardPaths,
                            QThreadPool, Qt, QUrl, Signal)
from PySide6.QtGui import QDesktopServices, QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileSystemModel,
    QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QSplitter, QStackedWidget, QStyle, QTabWidget, QToolButton, QTreeView,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from apollo_file_explorer_fs import LocalFiles, TRANSFER_LOCK, drive_kind, drive_roots

CUT_MIME = "application/x-apollo-cut"


def files_from_mime(mime):
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


def size_label(value):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{value} B"
        value /= 1024


class TransferSignals(QObject):
    finished = Signal(object, str)


class TransferWorker(QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = TransferSignals()

    def run(self):
        try:
            result, error = self.operation(), ""
        except Exception as exc:
            result, error = None, str(exc)
        finally:
            TRANSFER_LOCK.release()
        self.signals.finished.emit(result, error)


class FileView(QTreeView):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setAlternatingRowColors(True)
        self.setSortingEnabled(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)

    def startDrag(self, _actions):
        paths = self.page.selected_paths()
        if not paths:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        # External drop targets can copy, never silently remove our originals.
        drag.exec(Qt.CopyAction, Qt.CopyAction)

    def dragEnterEvent(self, event):
        if files_from_mime(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = files_from_mime(event.mimeData())
        index = self.indexAt(event.position().toPoint())
        folder = self.page.current
        if index.isValid():
            index = index.siblingAtColumn(0)
            if self.page.model.isDir(index):
                folder = Path(self.page.model.filePath(index))
        if paths and folder:
            self.page.transfer(paths, folder, bool(event.modifiers() & Qt.ShiftModifier))
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()


class DestinationTree(QTreeWidget):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if files_from_mime(event.mimeData()):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and item.data(0, Qt.UserRole):
            self.dragEnterEvent(event)
        else:
            event.ignore()

    def dropEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        target = item.data(0, Qt.UserRole) if item else None
        paths = files_from_mime(event.mimeData())
        if target and paths:
            self.page.transfer(paths, Path(target), bool(event.modifiers() & Qt.ShiftModifier))
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()


class FileExplorerPage(QWidget):
    location_changed = Signal(str)

    def __init__(self, base, parent=None, *, open_window=None, open_classic=None,
                 initial_path=None):
        super().__init__(parent)
        self.files = LocalFiles(base)
        self.base = Path(base)
        self.open_window = open_window
        self.open_classic = open_classic
        self.current = None
        self.history = [None]
        self.position = 0
        self.busy = False
        self.worker = None
        self._shortcuts = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 6)
        layout.setSpacing(7)
        commands = QHBoxLayout()
        commands.setSpacing(4)
        layout.addLayout(commands)
        self._button(commands, "New window", self.new_window, "Ctrl+N")
        self._button(commands, "+ Folder", self.create_folder)
        self._button(commands, "Cut", lambda: self.copy_selection(True))
        self._button(commands, "Copy", self.copy_selection)
        self._button(commands, "Paste", self.paste)
        more = QToolButton()
        more.setObjectName("apolloExplorerMore")
        more.setText("More")
        more.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(more)
        menu.addAction("Rename", self.rename)
        menu.addAction("Move to Recycle Bin", self.recycle)
        hidden = menu.addAction("Show hidden files")
        hidden.setCheckable(True)
        hidden.toggled.connect(self.toggle_hidden)
        menu.addAction("Open in system file manager", self.open_system_manager)
        if open_classic:
            menu.addSeparator()
            menu.addAction("Apollo workspace tools", open_classic)
        more.setMenu(menu)
        commands.addWidget(more)
        commands.addStretch()
        nav = QHBoxLayout()
        layout.addLayout(nav)
        self.back = self._button(nav, "←", lambda: self.go_history(-1), "Back · Alt+Left")
        self.forward = self._button(nav, "→", lambda: self.go_history(1), "Forward · Alt+Right")
        self.up = self._button(nav, "↑", self.go_up, "Up · Alt+Up")
        self._button(nav, "↻", self.refresh, "Refresh · F5")
        self.address = QLineEdit()
        self.address.setPlaceholderText("Enter a drive or folder path")
        self.address.returnPressed.connect(self.address_entered)
        nav.addWidget(self.address, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter this folder")
        self.search.setMaximumWidth(200)
        self.search.textChanged.connect(self.filter_folder)
        nav.addWidget(self.search)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        self.sidebar = DestinationTree(self)
        self.sidebar.setObjectName("apolloExplorerSidebar")
        self.sidebar.setHeaderHidden(True)
        self.sidebar.setMinimumWidth(118)
        self.sidebar.itemClicked.connect(self.sidebar_open)
        splitter.addWidget(self.sidebar)
        self.content = QStackedWidget()
        splitter.addWidget(self.content)
        splitter.setSizes([180, 700])
        splitter.setStretchFactor(1, 1)
        self.overview = QWidget()
        overview_layout = QVBoxLayout(self.overview)
        overview_layout.setContentsMargins(0, 0, 0, 0)
        overview_layout.setSpacing(8)
        overview_layout.addWidget(QLabel("Quick access"))
        self.quick_grid = QGridLayout()
        self.quick_grid.setSpacing(6)
        overview_layout.addLayout(self.quick_grid)
        overview_layout.addWidget(QLabel("Devices and drives"))
        self.drives = DestinationTree(self)
        self.drives.setObjectName("apolloExplorerDrives")
        self.drives.setRootIsDecorated(False)
        self.drives.setAlternatingRowColors(True)
        self.drives.setHeaderLabels(["Name", "Type", "Free space", "Capacity"])
        self.drives.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            self.drives.header().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.drives.itemActivated.connect(lambda item, _: self.navigate(item.data(0, Qt.UserRole)))
        overview_layout.addWidget(self.drives, 1)
        self.content.addWidget(self.overview)
        self.model = QFileSystemModel(self)
        self.model.setReadOnly(True)
        self.model.setFilter(QDir.AllEntries | QDir.NoDotAndDotDot | QDir.AllDirs)
        self.model.setNameFilterDisables(False)
        self.view = FileView(self)
        self.view.setObjectName("apolloExplorerFiles")
        self.view.setModel(self.model)
        self.view.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.view.header().setMinimumSectionSize(45)
        for col, width in ((1, 90), (2, 120), (3, 155)):
            self.view.header().resizeSection(col, width)
        self.view.sortByColumn(0, Qt.AscendingOrder)
        self.view.doubleClicked.connect(self.open_index)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.context_menu)
        self.view.selectionModel().selectionChanged.connect(self.selection_status)
        self.content.addWidget(self.view)
        footer = QHBoxLayout()
        self.status = QLabel("Ready")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        self.location_status = QLabel()
        footer.addWidget(self.location_status)
        layout.addLayout(footer)
        for key, action in (("Ctrl+N", self.new_window), ("Alt+Left", lambda: self.go_history(-1)),
                            ("Alt+Right", lambda: self.go_history(1)), ("Alt+Up", self.go_up),
                            ("Ctrl+L", self.focus_address), ("F5", self.refresh)):
            self.shortcut(key, action, self)
        for key, action in (("Ctrl+C", self.copy_selection), ("Ctrl+X", lambda: self.copy_selection(True)),
                            ("Ctrl+V", self.paste), ("F2", self.rename), ("Delete", self.recycle)):
            self.shortcut(key, action, self.view)
        self.populate_drives()
        self.navigate(initial_path, record=False)

    def _button(self, layout, text, callback, tooltip=""):
        button = QPushButton(text)
        button.setToolTip(tooltip or text)
        if len(text) == 1:
            button.setObjectName("apolloExplorerNav")
            button.setAccessibleName(tooltip or text)
            button.setFixedWidth(40)
        button.clicked.connect(lambda checked=False: callback())
        layout.addWidget(button)
        return button

    def shortcut(self, key, action, parent):
        shortcut = QShortcut(QKeySequence(key), parent)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        shortcut.activated.connect(action)
        self._shortcuts.append(shortcut)

    def focus_address(self):
        self.address.setFocus()
        self.address.selectAll()

    def populate_drives(self):
        self.sidebar.clear()
        self.drives.clear()
        while self.quick_grid.count():
            child = self.quick_grid.takeAt(0).widget()
            if child:
                child.deleteLater()
        quick_index = 0
        style = self.style()
        folder_icon = style.standardIcon(QStyle.SP_DirIcon)
        disk_icon = style.standardIcon(QStyle.SP_DriveHDIcon)
        pc = QTreeWidgetItem(self.sidebar, ["This PC"])
        pc.setIcon(0, style.standardIcon(QStyle.SP_ComputerIcon))
        pc.setData(0, Qt.UserRole, "")
        quick = QTreeWidgetItem(self.sidebar, ["Quick access"])
        for name, kind in (("Home", QStandardPaths.HomeLocation),
                           ("Desktop", QStandardPaths.DesktopLocation),
                           ("Documents", QStandardPaths.DocumentsLocation),
                           ("Downloads", QStandardPaths.DownloadLocation),
                           ("Pictures", QStandardPaths.PicturesLocation),
                           ("Music", QStandardPaths.MusicLocation),
                           ("Videos", QStandardPaths.MoviesLocation)):
            path = QStandardPaths.writableLocation(kind)
            if path and Path(path).is_dir():
                item = QTreeWidgetItem(quick, [name])
                item.setData(0, Qt.UserRole, path)
                item.setIcon(0, folder_icon)
                button = QPushButton(folder_icon, name)
                button.setToolTip(path)
                button.clicked.connect(lambda checked=False, target=path: self.navigate(target))
                self.quick_grid.addWidget(button, quick_index // 3, quick_index % 3)
                quick_index += 1
        item = QTreeWidgetItem(quick, ["Apollo workspace"])
        item.setData(0, Qt.UserRole, str(self.base / "workspace"))
        item.setIcon(0, folder_icon)
        button = QPushButton(folder_icon, "Apollo workspace")
        button.clicked.connect(lambda: self.navigate(self.base / "workspace"))
        self.quick_grid.addWidget(button, quick_index // 3, quick_index % 3)
        group = QTreeWidgetItem(self.sidebar, ["Drives"])
        for root in drive_roots():
            kind = drive_kind(root)
            name = f"{kind} ({root.drive or str(root)})"
            item = QTreeWidgetItem(group, [f"{root.drive} · {kind}" if root.drive else (root.name or str(root))])
            item.setToolTip(0, name)
            item.setIcon(0, disk_icon)
            item.setData(0, Qt.UserRole, str(root))
            free = total = "—"
            if kind not in ("Network drive", "Removable drive", "Optical drive"):
                try:
                    usage = shutil.disk_usage(root)
                    free, total = size_label(usage.free), size_label(usage.total)
                except OSError:
                    pass
            row = QTreeWidgetItem(self.drives, [name, kind, free, total])
            row.setData(0, Qt.UserRole, str(root))
            row.setIcon(0, disk_icon)
        quick.setExpanded(True)
        group.setExpanded(True)

    def sidebar_open(self, item, _column):
        path = item.data(0, Qt.UserRole)
        if path is not None:
            self.navigate(path or None)

    def address_entered(self):
        raw = self.address.text().strip().strip('"')
        if not raw or raw.casefold() == "this pc":
            self.navigate(None)
        else:
            if os.name == "nt" and len(raw) == 2 and raw[1] == ":":
                raw += "\\"
            self.navigate(Path(os.path.expandvars(raw)).expanduser())

    def navigate(self, value, *, record=True):
        path = None
        if value:
            path = Path(value).expanduser().absolute()
            if not path.is_dir():
                self.address.setText(str(self.current) if self.current else "This PC")
                self.report(f"Folder unavailable: {path}")
                return False
        if record and path != self.current:
            self.history = self.history[:self.position + 1] + [path]
            self.position = len(self.history) - 1
        elif not record and len(self.history) == 1:
            self.history[0] = path
        self.current = path
        self.address.setText(str(path) if path else "This PC")
        self.search.clear()
        self.search.setEnabled(path is not None)
        self.up.setEnabled(path is not None)
        self.back.setEnabled(self.position > 0)
        self.forward.setEnabled(self.position < len(self.history) - 1)
        if path:
            index = self.model.setRootPath(str(path))
            self.view.setRootIndex(index)
            self.content.setCurrentWidget(self.view)
            self.location_status.setText(path.drive or path.anchor)
        else:
            self.content.setCurrentWidget(self.overview)
            self.location_status.setText(f"{self.drives.topLevelItemCount()} drive(s)")
        self.status.setText("Drag to copy · Shift + drag to move")
        self.location_changed.emit(path.name or str(path) if path else "This PC")
        return True

    def go_history(self, delta):
        index = self.position + delta
        if 0 <= index < len(self.history):
            old = self.position
            self.position = index
            if not self.navigate(self.history[index], record=False):
                self.position = old

    def go_up(self):
        if self.current:
            self.navigate(self.current.parent if self.current.parent != self.current else None)

    def refresh(self):
        self.populate_drives()
        self.navigate(self.current, record=False)

    def toggle_hidden(self, enabled):
        flags = QDir.AllEntries | QDir.NoDotAndDotDot | QDir.AllDirs
        if enabled:
            flags |= QDir.Hidden | QDir.System
        self.model.setFilter(flags)

    def open_system_manager(self):
        if self.current:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current)))

    def filter_folder(self, text):
        self.model.setNameFilters(["*" + text + "*"] if text else [])

    def selected_paths(self):
        if self.current is None:
            return []
        return [Path(self.model.filePath(i)) for i in self.view.selectionModel().selectedRows(0)]

    def selection_status(self, *_):
        if not self.busy:
            self.status.setText(f"{len(self.selected_paths())} selected · Drag to copy")

    def open_index(self, index):
        path = Path(self.model.filePath(index.siblingAtColumn(0)))
        if path.is_dir():
            self.navigate(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def new_window(self, path=None):
        if self.open_window:
            self.open_window(path if path is not None else self.current)

    def context_menu(self, point):
        menu = QMenu(self)
        paths = self.selected_paths()
        if len(paths) == 1 and paths[0].is_dir():
            menu.addAction("Open in new window", lambda: self.new_window(paths[0]))
        if paths:
            menu.addAction("Cut", lambda: self.copy_selection(True))
            menu.addAction("Copy", self.copy_selection)
            menu.addAction("Rename", self.rename)
            menu.addAction("Move to Recycle Bin", self.recycle)
            menu.addSeparator()
        menu.addAction("Paste", self.paste)
        menu.addAction("New folder", self.create_folder)
        menu.exec(self.view.viewport().mapToGlobal(point))

    def report(self, message):
        self.status.setText(str(message))
        QMessageBox.warning(self, "Apollo Files", str(message))

    def confirm(self, message):
        return QMessageBox.question(self, "Apollo Files", message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def copy_selection(self, cut=False):
        paths = self.selected_paths()
        if not paths:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        if cut:
            mime.setData(CUT_MIME, b"1")
        QApplication.clipboard().setMimeData(mime)
        self.status.setText(f"{len(paths)} item(s) {'cut' if cut else 'copied'} to clipboard")

    def paste(self):
        if not self.current:
            return
        mime = QApplication.clipboard().mimeData()
        if mime:
            self.transfer(files_from_mime(mime), self.current, mime.hasFormat(CUT_MIME))

    def start_operation(self, operation, message):
        if self.busy or not TRANSFER_LOCK.acquire(blocking=False):
            self.report("Another file operation is running. Please wait.")
            return
        self.busy = True
        self.status.setText(message)
        self.worker = TransferWorker(operation)
        self.worker.signals.finished.connect(self.operation_finished)
        QThreadPool.globalInstance().start(self.worker)

    def operation_finished(self, _result, error):
        self.busy = False
        self.worker = None
        if error:
            self.report(error)
        else:
            self.status.setText("File operation completed.")

    def transfer(self, paths, folder, move=False):
        if not paths:
            return
        action = "Move" if move else "Copy"
        if self.confirm(f"{action} {len(paths)} item(s) to:\n{folder}\n\nExisting files will never be overwritten."):
            self.start_operation(lambda: self.files.transfer(paths, folder, move=move), f"{action} in progress…")

    def create_folder(self):
        if self.current:
            folder = self.current
            name, ok = QInputDialog.getText(self, "New folder", "Folder name:")
            if ok:
                self.start_operation(lambda: self.files.new_folder(folder, name), "Creating folder…")

    def rename(self):
        paths = self.selected_paths()
        if len(paths) == 1:
            name, ok = QInputDialog.getText(self, "Rename", "New name:", text=paths[0].name)
            if ok and name != paths[0].name:
                self.start_operation(lambda: self.files.rename(paths[0], name), "Renaming…")

    def recycle(self):
        paths = self.selected_paths()
        if not paths or not self.confirm(f"Move {len(paths)} item(s) to the system Recycle Bin?\nNo permanent-delete fallback is used."):
            return
        def operation():
            checked = [self.files.guard(path, changing_item=True) for path in paths]
            for path in checked:
                file = QFile(str(path))
                if not file.moveToTrash():
                    raise OSError(f"Recycle Bin unavailable for {path}: {file.errorString()}")
        self.start_operation(operation, "Moving to Recycle Bin…")


class ExplorerTabs(QTabWidget):
    """Each tab owns its own directory, history, selection and file model."""
    def __init__(self, base, parent=None, *, open_window=None, open_classic=None, initial_path=None):
        super().__init__(parent)
        self.base = base
        self.open_window = open_window
        self.open_classic = open_classic
        self.setDocumentMode(True)
        self.setMovable(True)
        self.setTabsClosable(True)
        self.tabCloseRequested.connect(self.close_tab)
        plus = QToolButton(self)
        plus.setText("+")
        plus.setToolTip("New tab (Ctrl+T)")
        plus.clicked.connect(lambda: self.add_browser())
        self.setCornerWidget(plus, Qt.TopRightCorner)
        self.tab_shortcut = QShortcut(QKeySequence("Ctrl+T"), self)
        self.tab_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self.tab_shortcut.activated.connect(self.add_browser)
        self.add_browser(initial_path)

    @property
    def busy(self):
        return any(self.widget(i).busy for i in range(self.count()))

    def add_browser(self, path=None):
        page = FileExplorerPage(self.base, self, open_window=self.open_window,
                                open_classic=self.open_classic, initial_path=path)
        index = self.addTab(page, page.current.name or str(page.current) if page.current else "This PC")
        page.location_changed.connect(lambda name, p=page: self.setTabText(self.indexOf(p), name))
        self.setCurrentIndex(index)
        return page

    def close_tab(self, index):
        page = self.widget(index)
        if page.busy:
            page.status.setText("Wait for the file operation to finish.")
            return
        if self.count() == 1:
            page.navigate(None)
            return
        self.removeTab(index)
        page.deleteLater()
