"""Native Apollo AI Discovery application. All external actions are owner UI actions."""
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHeaderView, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSplitter, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from apollo_ai_discovery import CATEGORIES, PERMISSIVE, REVIEW, license_status

WATCH_INTERVAL = 15 * 60 * 1000
WATCH_COUNT = 6


class JobSignals(QObject):
    finished = Signal(str, object, str)


class Job(QRunnable):
    def __init__(self, kind, action):
        super().__init__()
        self.kind, self.action = kind, action
        self.signals = JobSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.kind, self.action(), "")
        except Exception as exc:
            self.signals.finished.emit(self.kind, None, str(exc))


class DiscoveryPage(QWidget):
    def __init__(self, service, parent=None, *, manager=None, host=None):
        super().__init__(parent)
        self.service, self.manager, self.host = service, manager, host
        self.busy = False
        self.job = None
        self.active_results = None
        self.watching = False
        self.watch_query = ""
        self.watches_left = 0
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(WATCH_INTERVAL)
        self.watch_timer.timeout.connect(self.watch_tick)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        heading = QLabel("AI Discovery")
        heading.setStyleSheet("font-size:23px; font-weight:700;")
        layout.addWidget(heading)
        subtitle = QLabel("Discover open-source AI · Acquire a pinned source snapshot · Review in Foundry")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        row = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItems(list(CATEGORIES))
        self.category.currentTextChanged.connect(lambda value: self.query.setText(CATEGORIES[value]))
        row.addWidget(self.category)
        self.query = QLineEdit(CATEGORIES["AI assistants"])
        self.query.setPlaceholderText("Search for a capability, framework or AI project")
        self.query.setMaxLength(160)
        self.query.returnPressed.connect(self.search)
        row.addWidget(self.query, 1)
        self.search_btn = self.button(row, "Search GitHub", self.search)
        layout.addLayout(row)
        actions = QHBoxLayout()
        self.watch_btn = self.button(actions, "Start watch", self.toggle_watch)
        self.suggest_btn = self.button(actions, "Apollo suggestions", self.suggestions)
        self.library_btn = self.button(actions, "Saved library", self.library)
        self.cancel_btn = self.button(actions, "Cancel operation", self.cancel)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.watch_label = QLabel("Watch off · Search is public and unauthenticated")
        self.watch_label.setWordWrap(True)
        layout.addWidget(self.watch_label)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0,0,0,0)
        self.count = QLabel("Saved candidates")
        lv.addWidget(self.count)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Repository", "Stars", "Licence", "Stage"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1,2,3):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.selected)
        lv.addWidget(self.table, 1)
        splitter.addWidget(left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(5,0,0,0)
        self.title = QLabel("Select a repository")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setStyleSheet("font-size:16px; font-weight:700;")
        self.title.setWordWrap(True)
        rv.addWidget(self.title)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Search GitHub or select a saved candidate.")
        self.evidence = QPlainTextEdit()
        self.evidence.setReadOnly(True)
        self.evidence.setPlaceholderText("Cloned README, licence and manifest evidence will appear here (untrusted text only).")
        tabs = QTabWidget()
        tabs.addTab(self.details, "Overview")
        tabs.addTab(self.evidence, "Source evidence")
        rv.addWidget(tabs, 1)
        self.source_btn = QPushButton("Review cloned source…")
        self.source_btn.clicked.connect(self.review_source)
        rv.addWidget(self.source_btn)
        self.clone_btn = QPushButton("Clone to staging")
        self.clone_btn.clicked.connect(self.acquire)
        rv.addWidget(self.clone_btn)
        self.handoff_btn = QPushButton("Create Foundry integration proposal")
        self.handoff_btn.clicked.connect(self.handoff)
        rv.addWidget(self.handoff_btn)
        links = QHBoxLayout()
        self.repo_btn = self.button(links, "View on GitHub", self.open_repository)
        self.foundry_btn = self.button(links, "Open Foundry", self.open_foundry)
        rv.addLayout(links)
        splitter.addWidget(right)
        splitter.setSizes([450, 450])
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        statusrow = QHBoxLayout()
        self.status = QLabel("Ready · no downloaded code is executed")
        self.status.setWordWrap(True)
        statusrow.addWidget(self.status, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(145)
        self.progress.hide()
        statusrow.addWidget(self.progress)
        layout.addLayout(statusrow)
        self.library()

    def button(self, layout, label, callback):
        button = QPushButton(label)
        button.clicked.connect(lambda checked=False: callback())
        layout.addWidget(button)
        return button

    def row(self):
        selected = self.table.currentRow()
        item = self.table.item(selected, 0) if selected >= 0 else None
        if item is None:
            return None
        try:
            return self.service.get(item.data(Qt.UserRole))
        except (ValueError, KeyError):
            return None

    def refresh_table(self, names=None):
        previous = self.row()
        rows = self.service.list()
        if names is not None:
            lookup = {row["name"].casefold(): row for row in rows}
            rows = [lookup[n.casefold()] for n in names if n.casefold() in lookup]
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        target = 0
        for index, row in enumerate(rows):
            self.table.insertRow(index)
            cells = [row["name"], f"{row['stars']:,}", row["license"], row["status"]]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if col == 0:
                    item.setData(Qt.UserRole, row["name"])
                self.table.setItem(index, col, item)
            if previous and previous["name"].casefold() == row["name"].casefold():
                target = index
        self.table.blockSignals(False)
        self.count.setText(f"{len(rows)} {'saved candidates' if names is None else 'search results'}")
        if rows:
            self.table.selectRow(target)
            self.table.setCurrentCell(target, 0)
        self.selected()

    def library(self):
        self.active_results = None
        self.refresh_table()

    def selected(self):
        row = self.row()
        self.evidence.clear()
        if row is None:
            self.title.setText("Select a repository")
            self.details.clear()
        else:
            self.title.setText(row["name"])
            size = row.get("size_kb")
            size = f"{size/1024:.1f} MiB (GitHub estimate)" if size is not None else "Unknown"
            lines = [
                row.get("description") or "No description supplied.", "",
                f"Language: {row['language']}", f"Stars: {row['stars']:,}",
                f"Licence: {row['license']} — {license_status(row['license'])}",
                f"Repository size: {size}", f"Last pushed: {row['updated'] or 'Unknown'}",
                f"Stage: {row['status']}", f"Source: {row['url']}",
            ]
            if row.get("commit"):
                lines += ["", f"Pinned commit: {row['commit']}",
                          "Cloned as an inert bare Git repository. No checkout or execution.",
                          "Static evidence only; runtime tests have not been run."]
                try:
                    evidence = self.service.evidence(row["name"])
                    chunks = []
                    for name, body in evidence.get("documents", {}).items():
                        chunks.append(f"--- {name} (untrusted, bounded excerpt) ---\n{body}")
                    self.evidence.setPlainText("\n\n".join(chunks) or "No supported root documents found.")
                except (ValueError, OSError, KeyError) as exc:
                    self.evidence.setPlainText(str(exc))
            if row.get("foundry_project"):
                lines.append(f"Foundry project #{row['foundry_project']} — proposal, not installed")
            self.details.setPlainText("\n".join(lines))
        self.update_controls(row)

    def update_controls(self, row=None):
        row = self.row() if row is None else row
        available = not self.busy and not self.service.closed.is_set()
        self.search_btn.setEnabled(available)
        self.category.setEnabled(available)
        self.query.setEnabled(available)
        self.watch_btn.setEnabled(available or self.watching)
        self.cancel_btn.setEnabled(self.busy)
        self.suggest_btn.setEnabled(available)
        self.library_btn.setEnabled(available)
        self.clone_btn.setEnabled(bool(available and row and not row.get("commit")
                                       and row["license"] in PERMISSIVE | REVIEW
                                       and not row.get("archived")))
        self.source_btn.setEnabled(bool(available and row and row.get("commit")))
        self.handoff_btn.setEnabled(bool(available and row and row.get("commit")
                                         and row.get("licence_file_present")
                                         and not row.get("foundry_project")))
        self.repo_btn.setEnabled(bool(row))
        self.foundry_btn.setEnabled(self.host is not None)

    def start(self, kind, function):
        if self.busy or self.service.closed.is_set():
            return
        self.busy = True
        self.progress.show()
        self.status.setText({"search": "Searching public GitHub repositories…",
                             "clone": "Cloning and inspecting a pinned source snapshot…",
                             "handoff": "Creating a Foundry integration project…",
                             "source": "Reading source text from the pinned clone…"}[kind])
        self.update_controls()
        self.job = Job(kind, function)
        self.job.signals.finished.connect(self.finished)
        QThreadPool.globalInstance().start(self.job)

    def finished(self, kind, result, error):
        self.busy = False
        self.job = None
        self.progress.hide()
        if self.service.closed.is_set():
            self.stop_watch()
            self.update_controls()
            return
        if error:
            self.status.setText(f"{kind.title()} stopped: {error}")
            # A timer must not repeatedly retry a rate limit or network error.
            if kind == "search":
                self.stop_watch()
        elif kind == "search":
            self.active_results = [r["name"] for r in result]
            self.refresh_table(self.active_results)
            self.status.setText(f"Found {len(result)} public repositories. Licence metadata is provisional.")
        elif kind == "clone":
            self.refresh_table(self.active_results)
            self.status.setText("Clone complete. Review the captured licence and source evidence before handoff.")
        elif kind == "source":
            from PySide6.QtWidgets import QDialog
            dialog = QDialog(self)
            dialog.setWindowTitle("Pinned source: " + result["name"])
            dialog.resize(850, 600)
            layout = QVBoxLayout(dialog)
            title = QLabel("Untrusted source text · commit " + result["commit"])
            title.setWordWrap(True)
            layout.addWidget(title)
            editor = QPlainTextEdit()
            editor.setReadOnly(True)
            editor.setPlainText(result["text"])
            layout.addWidget(editor, 1)
            close = QPushButton("Close")
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            self.status.setText("Source read only. No code executed.")
            dialog.exec()
        elif kind == "handoff":
            self.refresh_table(self.active_results)
            self.status.setText(f"Foundry project #{result} created. No code installed or run.")
        self.update_controls()

    def search(self):
        query = self.query.text().strip()
        if query:
            self.start("search", lambda: self.service.search(query))

    def toggle_watch(self):
        if self.watching:
            self.stop_watch()
            return
        value = self.query.text().strip()
        if not value:
            return
        if QMessageBox.question(self, "Approve bounded discovery",
            f"Search public GitHub for this exact topic every 15 minutes, up to six times while Apollo is running?\n\n{value}\n\nNo automatic clones, downloads or installations.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.watching = True
        self.watch_query = value
        self.watches_left = WATCH_COUNT
        self.watch_btn.setText("Stop watch")
        self.watch_timer.start()
        self.watch_tick()

    def watch_tick(self):
        if not self.watching:
            return
        if self.service.closed.is_set():
            self.stop_watch()
            return
        if self.busy:
            return
        if not self.watches_left:
            self.stop_watch()
            return
        query = self.watch_query
        self.watches_left -= 1
        self.watch_label.setText(f"Watch: {query} · {self.watches_left} scans remaining")
        self.start("search", lambda: self.service.search(query))
        if not self.watches_left:
            self.stop_watch()

    def stop_watch(self):
        self.watching = False
        self.watch_timer.stop()
        self.watch_btn.setText("Start watch")
        self.watch_label.setText("Watch off · Search is public and unauthenticated")

    def cancel(self):
        self.stop_watch()
        self.service.stop()
        self.status.setText("Cancellation requested; waiting for the current bounded operation.")

    def suggestions(self):
        records = self.service.suggestions()
        if not records:
            QMessageBox.information(self, "Apollo suggestions", "No staged search suggestions yet. Ask Apollo to suggest an AI capability to research.")
            return
        choices = [f"{x['query']} — {x['purpose']}" for x in records]
        chosen, ok = QInputDialog.getItem(self, "Apollo's proposed searches",
            "Choose a proposed search to review (nothing is sent yet):", choices, 0, False)
        if ok:
            self.query.setText(records[choices.index(chosen)]["query"])
            self.status.setText("Review the topic, then select Search GitHub or Start watch.")

    def acquire(self):
        row = self.row()
        if not row:
            return
        if QMessageBox.question(self, "Approve repository clone",
            f"Clone {row['name']} from public GitHub?\nLicence: {row['license']} (verify separately).\n"
            "A shallow bare clone is limited to 150 MiB and kept in private discovery storage. "
            "No checkout, dependency install, execution or production modification.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.start("clone", lambda: self.service.acquire(row["name"], row["license"]))

    def review_source(self):
        row = self.row()
        if not row or not row.get("commit"):
            return
        try:
            evidence = self.service.evidence(row["name"])
            files = sorted(evidence.get("source_files", {}))
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Source unavailable", str(exc))
            return
        if not files:
            QMessageBox.information(self, "No inline source files",
                evidence.get("source_listing_note") or "No supported code files were listed in this snapshot.")
            return
        filename, ok = QInputDialog.getItem(self, "Review pinned source",
            "Choose a source file to read as text:", files, 0, False)
        if ok:
            self.start("source", lambda: self.service.read_source(row["name"], filename))

    def handoff(self):
        row = self.row()
        if not row:
            return
        record = self.manager.get_module("project_studio") if self.manager else None
        instance = record.get("instance") if record and record.get("enabled") else None
        store = getattr(instance, "store", None)
        if store is None:
            QMessageBox.warning(self, "Foundry unavailable", "Enable Project Studio (Apollo Foundry) in Modules first.")
            return
        goal, ok = QInputDialog.getMultiLineText(self, "Integration goal",
            "What ability should Apollo gain? Review the licence and evidence first.")
        if not ok or not goal.strip():
            return
        if QMessageBox.question(self, "Approve Foundry proposal",
            f"Create a reviewable Foundry project for {row['name']} at {row['commit']}?\n\n"
            "You are approving a plan only. Licence verification, sandbox tests and separate deployment approval remain required.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.start("handoff", lambda: self.service.handoff(row["name"], goal, store))

    def open_repository(self):
        row = self.row()
        if row:
            from apollo_ai_discovery import repo_name, SHA
            url = "https://github.com/" + repo_name(row["name"])
            if SHA.fullmatch(row.get("commit","")):
                url += "/tree/" + row["commit"]
            QDesktopServices.openUrl(QUrl(url))

    def open_foundry(self):
        if self.host is not None:
            self.host.open_module_app("project_studio", exact=True)
