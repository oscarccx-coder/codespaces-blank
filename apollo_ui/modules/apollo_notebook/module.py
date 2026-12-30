"""Apollo Notebook app; starts a bounded local documentation worker at load."""
from pathlib import Path
import threading

from apollo_notebook import Notebook, INTERVAL


class Module:
    def __init__(self, context=None):
        self.context=context or {}
        self.root=Path(self.context.get("base_dir") or ".").resolve()
        self.runtime=self.context.get("runtime")
        self.validation=bool(self.context.get("validation"))
        self.notebook=Notebook(self.root,memory=self.validation)
        self.stopped=threading.Event()
        self.wake=threading.Event()
        self.worker=None
        self.text=self.notebook.snapshot_text()
        self.status="Waiting for Apollo's local records."
        if not self.validation and self.runtime is not None:
            self.worker=threading.Thread(target=self._loop,name="ApolloNotebook",daemon=True)
            self.worker.start()

    def _manager(self):
        return getattr(self.runtime,"_manager",None)

    def refresh_once(self,manager=None):
        """Read display metadata and on-disk receipts, never invoke model tools."""
        manager=manager or self._manager()
        if manager is None or self.stopped.is_set():
            return False
        try:
            records=manager.try_ui_records()
            if records is None:
                self.status="Module manager busy; retrying automatically."
                return False
            changed=self.notebook.refresh(records,stop=self.stopped)
            if changed:
                self.text=self.notebook.snapshot_text()
            self.status="Automatically collected from local records. No tools or research launched."
            return changed
        except (ValueError,OSError,TypeError,KeyError,RuntimeError,AttributeError) as exc:
            self.status="Notebook refresh failed: "+type(exc).__name__+"; previous notes preserved."
            return False

    def _loop(self):
        # The app is loaded before runtime.attach_manager; retry once attached.
        while not self.stopped.is_set():
            self.wake.clear()
            self.refresh_once()
            self.wake.wait(INTERVAL if self._manager() is not None else 1)

    def close(self):
        self.stopped.set(); self.wake.set()
        if self.worker is not None and self.worker.is_alive():
            self.worker.join(timeout=.35)

    def tools(self):
        # Only a capability overview is made model-readable. The private
        # journal and owner notes are not available for tool-driven export.
        return [{"name":"notebook_capabilities","description":"Read Apollo Notebook's actual capability inventory, examples and module-availability states. Read-only; no notes, execution or permission changes.",
                 "parameters":{"type":"object","properties":{}}}]

    def run(self,action,arguments):
        if action!="notebook_capabilities": raise KeyError(action)
        return self.notebook.overview()

    def self_test(self):
        assert [tool["name"] for tool in self.tools()]==["notebook_capabilities"]
        assert "Future development" in self.notebook.snapshot_text()
        return "Local notebook, read-only capability tool, no implementation pipeline."

    def owner_note(self,title,note):
        if self.stopped.is_set():raise ValueError("Notebook module is closed.")
        self.notebook.add_owner_note(title,note)
        self.text=self.notebook.snapshot_text()

    def build_ui(self,parent=None,ui_context=None):
        from PySide6.QtCore import QTimer, Qt
        from PySide6.QtGui import QTextCursor
        from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
            QTextBrowser,QLineEdit,QInputDialog,QMessageBox,QApplication)
        page=QWidget(parent)
        layout=QVBoxLayout(page)
        heading=QLabel("Apollo Notebook")
        heading.setStyleSheet("font-size:22px;font-weight:700;")
        layout.addWidget(heading)
        intro=QLabel("Capabilities, examples, research and upgrade ideas · Automatically updated locally while Apollo runs.")
        intro.setWordWrap(True); layout.addWidget(intro)
        status=QLabel(self.status); status.setWordWrap(True); status.setTextFormat(Qt.PlainText)
        layout.addWidget(status)
        row=QHBoxLayout()
        refresh=QPushButton("Refresh now"); refresh.setObjectName("apolloNotebookRefresh")
        add=QPushButton("Add idea"); add.setObjectName("apolloNotebookAddIdea")
        copy=QPushButton("Copy document")
        row.addWidget(refresh); row.addWidget(add); row.addWidget(copy); row.addStretch()
        layout.addLayout(row)
        search_row=QHBoxLayout()
        search=QLineEdit(); search.setPlaceholderText("Find capabilities, ideas or run IDs")
        find=QPushButton("Find next")
        search_row.addWidget(search,1); search_row.addWidget(find)
        layout.addLayout(search_row)

        class LocalDocument(QTextBrowser):
            def loadResource(self,kind,url):
                # Never retrieve network resources or load arbitrary local URLs.
                return None

        browser=LocalDocument(); browser.setObjectName("apolloNotebookDocument")
        browser.setOpenLinks(False); browser.setOpenExternalLinks(False)
        browser.setMinimumHeight(260); layout.addWidget(browser,1)
        info=QLabel("Saved document: storage/apollo_notebook/Apollo Notebook.md")
        info.setWordWrap(True); layout.addWidget(info)
        last=[None]
        def update():
            status.setText(self.status)
            if self.text==last[0]: return
            scroll=browser.verticalScrollBar().value()
            preview=self.text
            if len(preview)>250000:
                preview=preview[:250000]+"\n\nPreview limited. Copy the full document or open the saved Markdown file."
            browser.setMarkdown(preview)
            browser.verticalScrollBar().setValue(scroll)
            last[0]=self.text
        def request_refresh():
            if self.worker is not None and not self.stopped.is_set():
                self.status="Collecting local records…"; self.wake.set()
            else:
                manager=(ui_context or {}).get("module_manager")
                self.refresh_once(manager)
            update()
        def add_note():
            title,ok=QInputDialog.getText(page,"Record an idea","Title")
            if not ok:return
            note,ok=QInputDialog.getMultiLineText(page,"Record an idea","Idea or observation")
            if not ok:return
            try:
                self.owner_note(title,note); update()
            except (OSError,ValueError) as exc:
                QMessageBox.warning(page,"Notebook note not saved",str(exc))
        def find_next():
            text=search.text().strip()
            if not text:return
            if not browser.find(text):
                cursor=browser.textCursor(); cursor.movePosition(QTextCursor.Start); browser.setTextCursor(cursor)
                if not browser.find(text):status.setText("No match in the displayed notebook.")
        refresh.clicked.connect(request_refresh); add.clicked.connect(add_note)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text))
        find.clicked.connect(find_next); search.returnPressed.connect(find_next)
        timer=QTimer(page); timer.setInterval(1800); timer.timeout.connect(update); timer.start()
        update()
        return page
