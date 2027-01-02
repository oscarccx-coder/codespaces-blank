"""Apollo's integrated chat workspace, backed by real local conversations/tools."""
import html
import json
from pathlib import Path
import re
import secrets
import time

from PySide6.QtCore import Qt, QTimer, QObject, QRunnable, Signal, Slot, QUrl, QByteArray, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QTextDocument, QTextCursor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QCheckBox, QListWidget,
    QListWidgetItem, QSplitter, QTabWidget, QMenu, QFileDialog, QInputDialog,
    QMessageBox, QApplication, QDialog, QGraphicsOpacityEffect, QSizePolicy)
from apollo_home_core import ApolloChatCore

from apollo_chat_store import ChatStore
from apollo_chat_files import extract_attachment, build_chat_context, table_summary, export_canvas
from apollo_personality import personality_instruction
from ollama_client import OllamaClient
from workers import ChatTask
from apollo_gateway_chat import GatewayChatTask
from apollo_intelligence_gateway import GatewayError, PublicJob


class Composer(QPlainTextEdit):
    returnPressed = Signal()
    filesDropped = Signal(list)

    def text(self):
        return self.toPlainText()

    def setText(self, text):
        self.setPlainText(text)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.returnPressed.emit(); event.accept()
        else:
            super().keyPressEvent(event)

    def canInsertFromMimeData(self, source):
        return source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if paths:
                self.filesDropped.emit(paths); return
        super().insertFromMimeData(source)


class SafeTranscript(QTextBrowser):
    """Model output cannot load files/remote images or navigate automatically."""
    def loadResource(self, resource_type, name):
        return QByteArray()


def markdown_html(text):
    # Images are attachments, not auto-fetched resources embedded by a model.
    text = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"[Image: \1]", str(text))
    document = QTextDocument()
    document.setMarkdown(text, QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML)
    body = document.toHtml()
    return re.search(r"<body[^>]*>(.*)</body>", body, re.S).group(1)


class BackgroundSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    completed = Signal()


class BackgroundTask(QRunnable):
    def __init__(self, fn):
        super().__init__(); self.fn = fn; self.signals = BackgroundSignals()

    @Slot()
    def run(self):
        try:
            self.signals.finished.emit(self.fn())
        except Exception as exc:
            self.signals.failed.emit(str(exc))
        finally:
            self.signals.completed.emit()


class ScopedChatManager:
    """Keep existing tools but prohibit implicit recall from the legacy chat pool."""
    def __init__(self, manager):
        self.manager = manager
    def __getattr__(self, name):
        return getattr(self.manager, name)
    def get_module(self, name):
        return None if name == "chat_memory_module" else self.manager.get_module(name)
    def ollama_tools(self):
        return [t for t in self.manager.ollama_tools()
                if not str((t.get("function") or {}).get("name", "")).startswith("chat_memory_module__")]
    def execute(self, module, action, arguments):
        if module == "chat_memory_module":
            raise PermissionError("This chat uses only its own conversation history.")
        return self.manager.execute(module, action, arguments)
    def execute_tool(self, name, arguments):
        if name.startswith("chat_memory_module__"):
            raise PermissionError("This chat uses only its own conversation history.")
        return self.manager.execute_tool(name, arguments)


class ChatWorkspace(QWidget):
    models_changed = Signal()
    backend_changed = Signal()

    def __init__(self, owner, base_dir):
        super().__init__()
        # Chat should occupy the viewport rather than request the transcript's
        # preferred height; its own growing transcript already scrolls.
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        from apollo_idle_learning import install_tracker
        install_tracker()
        self.owner, self.base_dir = owner, Path(base_dir)
        from apollo_action_router import ActionRouter
        self.action_router = ActionRouter(owner.module_manager, getattr(owner, "open_module_app", None))
        from apollo_cognitive_dynamics import CognitiveState
        self.cognitive_state = CognitiveState(base_dir)
        self.current_action_receipt = None
        self._bypass_action_review = False
        self.store = ChatStore(base_dir)
        self.session_store = self.store
        self.temp_store = None
        self.busy = False
        self.io_busy = False
        self.task = None
        self.gateway = None
        self._open_gateway = None
        self.background_tasks = []
        self.pending_attachments = []
        self.answer_id = None
        self.current_text = ""
        self.rendered_stream = ""
        self.activities = []
        self.packet = {}
        self._action_token = secrets.token_hex(16)
        self._loading = False
        self._has_loaded = False
        self._last_checkpoint = 0
        self._started = 0
        self._cancel_requested = False
        self.project_dialog = None
        self.inspector_dialog = None
        self._nav_choice = None
        legacy = self.store.import_legacy(getattr(owner, "chat_history", []))
        initial = self.store.preference("active_chat")
        try:
            if not initial:
                raise KeyError()
            self.store.chat(initial)
        except KeyError:
            existing = self.store.list_chats()
            initial = legacy or (existing[0]["id"] if existing else self.store.new_chat())
        self.chat_id = initial
        self._build()
        self.stream_timer = QTimer(self); self.stream_timer.setInterval(100)
        self.stream_timer.timeout.connect(self._flush_stream)
        self.draft_timer = QTimer(self); self.draft_timer.setSingleShot(True); self.draft_timer.setInterval(350)
        self.draft_timer.timeout.connect(self.save_draft)
        self.composer.textChanged.connect(self._draft_changed)
        self.canvas.textChanged.connect(self._draft_changed)
        self._refresh_projects(); self.load_chat(initial)
        self.guidance_timer = QTimer(self); self.guidance_timer.setInterval(30000)
        self.guidance_timer.timeout.connect(self._guidance_tick); self.guidance_timer.start()
        self.work_timer = QTimer(self); self.work_timer.setInterval(4000)
        self.work_timer.timeout.connect(self._refresh_work_status); self.work_timer.start()
        self.work_timer.timeout.connect(self._refresh_cognitive_panel)

    def _button(self, title, callback, layout):
        button = QPushButton(title); button.clicked.connect(callback); layout.addWidget(button)
        return button

    def _build(self):
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        title = QLabel("APOLLO"); title.setStyleSheet("font-size:23px;font-weight:700;color:#7ff0d7;")
        heading.addWidget(title); self.tagline = QLabel("Your local AI workspace"); heading.addWidget(self.tagline); heading.addStretch()
        self.connection_label = QLabel("Your selected Ollama model")
        self.connection_label.setWordWrap(True); self.connection_label.setMaximumWidth(200)
        heading.addWidget(self.connection_label)
        self._button("Chats", self.toggle_navigation, heading)
        self._button("Apps", self.apps_menu, heading)
        self._button("Preferences", self.preferences, heading)
        outer.addLayout(heading)
        self.core_header = ApolloChatCore()
        self.core_header.wake_changed.connect(lambda enabled: getattr(self.owner, '_toggle_wake_word', lambda _: None)(enabled))
        outer.addWidget(self.core_header)
        self.guidance_button = QPushButton("Apollo has a question")
        self.guidance_button.setObjectName("apollo_guidance_banner")
        self.guidance_button.clicked.connect(lambda: self.owner.open_module_app("suggestion_center"))
        self.guidance_button.hide(); outer.addWidget(self.guidance_button)
        splitter = QSplitter(Qt.Horizontal); self.splitter = splitter
        navigation = QWidget(); nav = QVBoxLayout(navigation); nav.setContentsMargins(0, 0, 8, 0)
        self.navigation = navigation
        # Let the splitter respect the layout minimum computed with the current
        # platform font and DPI. Stacked actions avoid competing for a narrow rail.
        self.new_button = self._button("+ New chat", lambda: self.new_chat(), nav)
        self.temporary_button = self._button("Temporary", lambda: self.new_chat(temporary=True), nav)
        self.search = QLineEdit(); self.search.setPlaceholderText("Search chats and messages")
        self.search.textChanged.connect(self.refresh_chats); nav.addWidget(self.search)
        self.project_filter = QComboBox(); self.project_filter.addItem("All projects", "")
        self.project_filter.currentIndexChanged.connect(self.refresh_chats)
        nav.addWidget(self.project_filter); self._button("+ Project", self.new_project, nav)
        self.show_archived = QCheckBox("Archived"); self.show_archived.toggled.connect(self.refresh_chats)
        nav.addWidget(self.show_archived)
        self.chats = QListWidget(); self.chats.setObjectName("apollo_chat_list")
        self.chats.itemClicked.connect(self._chat_selected); nav.addWidget(self.chats, 1)
        settings_button = self._button("Project settings", self.project_settings, nav)
        settings_button.setToolTip("Project instructions and sources")
        splitter.addWidget(navigation)
        centre = QWidget(); main = QVBoxLayout(centre); main.setContentsMargins(4, 0, 4, 0)
        top = QHBoxLayout()
        self.chat_title = QLabel("New chat"); self.chat_title.setStyleSheet("font-size:17px;font-weight:600;")
        top.addWidget(self.chat_title, 1)
        self._button("Inspector", self.toggle_inspector, top).setToolTip("Canvas, sources, activity and live cognitive statistics")
        self._button("Chat menu", self.chat_menu, top)
        main.addLayout(top)
        inference = QHBoxLayout()
        self.backend = QComboBox()
        self.backend.addItem("Ollama / configured chat", "local")
        self.backend.addItem("Intelligence Gateway", "gateway")
        self.backend.setToolTip("Choose the actual inference backend. Gateway sends an explicitly approved public prompt.")
        inference.addWidget(self.backend)
        self.gateway_model = QComboBox()
        self.gateway_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.gateway_model.setMinimumContentsLength(10)
        self.gateway_model.setPlaceholderText("Discover a Gateway model")
        inference.addWidget(self.gateway_model, 1)
        self.gateway_settings = QPushButton("Gateway settings")
        self.gateway_settings.clicked.connect(lambda: self._open_gateway() if self._open_gateway else None)
        inference.addWidget(self.gateway_settings)
        self.gateway_model.hide()
        self.gateway_settings.hide()
        main.addLayout(inference)
        self.gateway_notice = QLabel("Public prompt · approval required · No local chat, files, memory or tools sent.")
        self.gateway_notice.setWordWrap(True)
        self.gateway_notice.hide()
        main.addWidget(self.gateway_notice)
        self.gateway_context = QCheckBox("Include recent public Gateway conversation")
        self.gateway_context.setToolTip("Off by default. Only earlier approved Gateway messages are included; review the exact public payload each time. No local chat, memory, attachments or tools are sent.")
        self.gateway_context.hide()
        main.addWidget(self.gateway_context)
        self.backend.currentIndexChanged.connect(self._backend_selection_changed)
        self.gateway_model.currentTextChanged.connect(self._select_gateway_model)
        options = QHBoxLayout()
        self.models = QComboBox(); self.models.setEditable(True); self.models.setMinimumWidth(110)
        self.models.setToolTip("Choose an installed model. Selecting a name does not download it.")
        self.models.addItem(str(self.owner.config.get("model", "")))
        self.models.currentTextChanged.connect(self.save_options)
        options.addWidget(self.models, 1); self.model_refresh = self._button("↻", self.refresh_models, options)
        self.style = QComboBox(); self.style.addItems(["Balanced", "Concise", "Detailed"])
        self.style.currentTextChanged.connect(self.save_options); options.addWidget(self.style)
        self.mode = QComboBox(); self.mode.addItems(["Chat", "Auto", "Web research", "Deep research", "Coding", "Analyse files"])
        self.mode.setToolTip("Web research explicitly enables web lookup for this request. Coding uses Apollo's existing guarded tools.")
        options.addWidget(self.mode)
        self.memory_check = QCheckBox("Memory"); self.memory_check.setToolTip("Retrieve relevant saved knowledge; project sources remain separate.")
        self.tools_check = QCheckBox("Tools")
        for check in (self.memory_check, self.tools_check):
            check.toggled.connect(self.save_options); options.addWidget(check)
        main.addLayout(options)
        self.transcript = SafeTranscript(); self.transcript.setObjectName("apollo_chat_transcript")
        self.transcript.setOpenExternalLinks(False); self.transcript.setOpenLinks(False)
        self.transcript.anchorClicked.connect(self.anchor_clicked)
        self.transcript.setStyleSheet("QTextBrowser{background:#0b2224;border:1px solid #23514c;border-radius:12px;padding:16px;font-size:14px;}")
        main.addWidget(self.transcript, 1)
        self.attachments_list = QListWidget(); self.attachments_list.setMaximumHeight(55)
        self.attachments_list.setFlow(QListWidget.LeftToRight); self.attachments_list.hide()
        self.attachments_list.setToolTip("Files staged for the next message. Select a file and use Remove file to unstage it.")
        main.addWidget(self.attachments_list)
        work_controls = QHBoxLayout()
        self.auto_plan_check = QCheckBox("Understand work requests")
        self.auto_plan_check.setObjectName("apolloAutoPlan")
        self.auto_plan_check.setChecked(True)
        self.auto_plan_check.setToolTip("Automatically start explicit safe new projects and expressly public research. Ambiguous or protected requests still need review. Ordinary chat stays conversational.")
        self.auto_plan_check.toggled.connect(self._save_action_preference)
        work_controls.addWidget(self.auto_plan_check)
        self.plan_button = self._button("Review work plan", self._plan_from_composer, work_controls)
        self.plan_button.setObjectName("apolloReviewWorkPlan")
        self.plan_button.setToolTip("Interpret this request (or the latest owner message), choose an app, and review the exact scope before starting.")
        capability_hint = QLabel("Foundry · Research · Learning · Upgrades")
        capability_hint.setWordWrap(True)
        work_controls.addWidget(capability_hint,1)
        main.addLayout(work_controls)
        self.work_panel = QWidget()
        work_layout = QVBoxLayout(self.work_panel); work_layout.setContentsMargins(0, 1, 0, 1)
        self.work_label = QLabel(""); self.work_label.setWordWrap(True)
        self.work_label.setObjectName("apolloWorkStatus")
        self.work_label.setTextFormat(Qt.PlainText)
        work_layout.addWidget(self.work_label)
        work_buttons = QHBoxLayout()
        self.work_open = self._button("Open work", self._open_current_work, work_buttons)
        self.work_refresh = self._button("Status", lambda: self._refresh_work_status(force=True), work_buttons)
        self.work_pause = self._button("Pause", lambda: self._control_current_work("pause"), work_buttons)
        self.work_resume = self._button("Resume", lambda: self._control_current_work("resume"), work_buttons)
        self.work_stop = self._button("Stop", lambda: self._control_current_work("stop"), work_buttons)
        work_layout.addLayout(work_buttons)
        self.work_panel.hide(); main.addWidget(self.work_panel)
        self.composer = Composer(); self.composer.setObjectName("apollo_chat_composer")
        self.composer.setPlaceholderText("Ask Apollo… Enter sends · Shift+Enter adds a line · drop files here")
        self.composer.setMinimumHeight(82); self.composer.setMaximumHeight(135)
        self.composer.returnPressed.connect(self.send); self.composer.filesDropped.connect(self.attach_paths)
        main.addWidget(self.composer)
        controls = QHBoxLayout()
        self.attach_button = self._button("+ Files", self.attach_files, controls)
        self.remove_file_button = self._button("Remove", self.unstage_file, controls)
        self._button("Prompts", self.prompt_menu, controls)
        self.mic = self._button("🎙 Dictate", self.owner.start_speech_to_text, controls)
        self.voice = self._button("Voice", self.owner.toggle_speech_mute, controls)
        controls.addStretch()
        self.stop_button = self._button("Stop", self.stop, controls); self.stop_button.setEnabled(False)
        self.send_button = self._button("Send", self.send, controls); self.send_button.setObjectName("primaryAction")
        main.addLayout(controls)
        self.status = QLabel("Ready"); self.status.setWordWrap(True); main.addWidget(self.status)
        splitter.addWidget(centre)
        self.inspector = QTabWidget(); self.inspector.setMinimumWidth(260)
        canvas_page = QWidget(); cv = QVBoxLayout(canvas_page)
        cv.addWidget(QLabel("Canvas · edit here, then export with Save as"))
        self.canvas = QPlainTextEdit(); self.canvas.setObjectName("apollo_chat_canvas")
        self.canvas.setPlaceholderText("Open a response/code block here, edit it, then include it in your next request.")
        cv.addWidget(self.canvas, 1)
        self.include_canvas = QCheckBox("Include canvas in next request"); cv.addWidget(self.include_canvas)
        row = QHBoxLayout()
        self._button("Undo", self.canvas.undo, row); self._button("Redo", self.canvas.redo, row)
        self._button("Save as…", self.save_canvas, row); cv.addLayout(row)
        self.inspector.addTab(canvas_page, "Canvas")
        source_page = QWidget(); sl = QVBoxLayout(source_page)
        self.sources = QListWidget(); self.sources.currentItemChanged.connect(self.source_selected)
        self.source_text = QPlainTextEdit(); self.source_text.setReadOnly(True)
        sl.addWidget(self.sources, 1); sl.addWidget(self.source_text, 2)
        self._button("CSV / TSV statistics", self.quick_stats, sl)
        self.inspector.addTab(source_page, "Sources")
        self.activity = QPlainTextEdit(); self.activity.setReadOnly(True)
        self.inspector.addTab(self.activity, "Activity")
        from apollo_cognitive_ui import CognitivePanel
        self.cognitive_panel = CognitivePanel(self.cognitive_state)
        self.inspector.addTab(self.cognitive_panel, "Cognitive")
        self.inspector.currentChanged.connect(lambda _: self.cognitive_panel.refresh())
        splitter.addWidget(self.inspector); self.inspector.hide()
        splitter.setSizes([235, 800, 340]); outer.addWidget(splitter, 1)
        self.chat_fade = QPropertyAnimation(self)
        self.chat_fade.setDuration(460); self.chat_fade.setEasingCurve(QEasingCurve.OutCubic)
        self.chat_fade.finished.connect(self._finish_entry_fade)
        # Keep all existing shell/voice launch surfaces wired to this composer.
        self.owner.chat_input = self.composer; self.owner.chat_view = self.transcript
        self.owner.chat_model = self.connection_label; self.owner.chat_send_button = self.send_button
        self.owner.chat_mic_button = self.mic; self.owner.chat_voice_button = self.voice
        if hasattr(self.owner, "_update_speech_buttons"):
            self.owner._update_speech_buttons()
        for key, fn in (("Ctrl+N", lambda: self.new_chat()), ("Ctrl+F", self.search.setFocus),
                        ("Ctrl+Shift+C", self.copy_last), ("Escape", self.stop)):
            shortcut = QShortcut(QKeySequence(key), self); shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)

    def _draft_changed(self):
        if not self._loading:
            self.draft_timer.start()

    def save_draft(self):
        if not self._loading:
            self.session_store.update_chat(self.chat_id, draft=self.composer.text(), canvas=self.canvas.toPlainText())

    def bind_gateway(self, gateway, open_gateway):
        self.gateway, self._open_gateway = gateway, open_gateway
        gateway.models_changed.connect(self._sync_gateway_models)
        gateway.model.currentTextChanged.connect(self._sync_gateway_models)
        gateway.chat_route_requested.connect(self.select_gateway_backend)
        gateway.inference_state_changed.connect(self._backend_changed)
        gateway.mode_changed.connect(self._gateway_mode_changed)
        self._gateway_mode_changed()
        self._sync_gateway_models()

    def effective_inference_backend(self):
        # Read the Gateway's authoritative mode at dispatch time, not a
        # potentially stale or hidden combo box. Online modes never fall back.
        if self.gateway is not None:
            return self.gateway.chat_backend()
        return self.backend.currentData()

    def _gateway_mode_changed(self, *_):
        old = self.backend.blockSignals(True)
        try:
            self.backend.setCurrentIndex(self.backend.findData(self.effective_inference_backend()))
        finally:
            self.backend.blockSignals(old)
        self._backend_changed()

    def _backend_selection_changed(self, *_):
        if self.gateway is not None:
            self.gateway.set_chat_backend(self.backend.currentData())
            self._gateway_mode_changed()
        else:
            self._backend_changed()

    def select_gateway_backend(self):
        if self.gateway is not None:
            self.gateway.set_chat_backend("gateway")
            self._gateway_mode_changed()
        elif not self.busy and not self.io_busy:
            self.backend.setCurrentIndex(self.backend.findData("gateway"))

    def inference_status(self):
        if self.gateway is not None:
            return self.gateway.chat_route_status()
        return "Ollama / configured local inference."

    def selected_inference_model(self):
        if self.effective_inference_backend() == "gateway":
            selected = self.gateway.model.currentText() if self.gateway is not None else self.gateway_model.currentText()
            return "Gateway · " + (selected or "Setup required")
        return self.models.currentText().strip()

    def _sync_gateway_models(self, *_):
        if self.gateway is None:
            return
        source = self.gateway.model
        items = [source.itemText(i) for i in range(source.count())]
        previous = self.gateway_model.blockSignals(True)
        self.gateway_model.clear()
        self.gateway_model.addItems(items)
        self.gateway_model.setCurrentIndex(self.gateway_model.findText(source.currentText()))
        self.gateway_model.blockSignals(previous)
        self._sync_inference_controls()
        self.backend_changed.emit()

    def _select_gateway_model(self, model):
        if (self.gateway is not None and model in self.gateway.available
                and not self.busy and not self.io_busy and self.gateway.thread is None):
            self.gateway.model.setCurrentText(model)
        elif self.gateway is not None and model != self.gateway.model.currentText():
            self._sync_gateway_models()

    def _backend_changed(self, *_):
        self._sync_inference_controls()
        self.backend_changed.emit()

    def _sync_inference_controls(self):
        remote = self.effective_inference_backend() == "gateway"
        enabled = not self.busy and not self.io_busy
        self.backend.setEnabled(enabled)
        self.gateway_model.setVisible(remote)
        self.gateway_model.setEnabled(enabled and self.gateway is not None
                                     and self.gateway.thread is None and bool(self.gateway.available))
        self.gateway_settings.setVisible(remote)
        self.gateway_settings.setEnabled(self.gateway is not None)
        self.gateway_notice.setVisible(remote)
        self.gateway_context.setVisible(remote and not self.session_store.temporary)
        self.gateway_context.setEnabled(enabled and remote and not self.session_store.temporary)
        if remote:
            self.gateway_notice.setText(self.inference_status())
        self.models.setVisible(not remote)
        self.model_refresh.setVisible(not remote)
        self.models.setEnabled(enabled and not remote)
        self.mode.setEnabled(enabled and not remote)
        self.style.setEnabled(enabled and not remote)
        self.memory_check.setEnabled(enabled and not remote and not self.session_store.temporary)
        self.tools_check.setEnabled(enabled and not remote and not self.session_store.temporary)
        self.auto_plan_check.setEnabled(enabled and not self.session_store.temporary)
        self.plan_button.setEnabled(enabled and not self.session_store.temporary)
        self.work_open.setEnabled(enabled)
        active_model = getattr(getattr(self, "turn_client", None), "model", "") if self.busy else ""
        self.connection_label.setText(active_model or (self.selected_inference_model() if remote else "Your selected Ollama model"))
        self.connection_label.setToolTip(self.inference_status())

    def save_options(self, *_):
        if self._loading:
            return
        self.session_store.update_chat(self.chat_id, model=self.models.currentText().strip(),
            style=self.style.currentText(), memory=int(self.memory_check.isChecked()), tools=int(self.tools_check.isChecked()))

    def _refresh_projects(self):
        current = self.project_filter.currentData()
        self.project_filter.blockSignals(True); self.project_filter.clear(); self.project_filter.addItem("All projects", "")
        for project in self.store.projects():
            self.project_filter.addItem(project["title"], project["id"])
        self.project_filter.setCurrentIndex(max(0, self.project_filter.findData(current)))
        self.project_filter.blockSignals(False)

    def refresh_chats(self, *_):
        self.chats.clear()
        for chat in self.store.list_chats(self.search.text(), self.project_filter.currentData(), self.show_archived.isChecked()):
            item = QListWidgetItem(("★ " if chat["pinned"] else "") + chat["title"])
            item.setData(Qt.UserRole, chat["id"]); self.chats.addItem(item)
            if self.session_store is self.store and chat["id"] == self.chat_id:
                self.chats.setCurrentItem(item)

    def _chat_selected(self, item):
        if self.busy or self.io_busy:
            return
        self.load_chat(item.data(Qt.UserRole))

    def load_chat(self, chat_id, store=None):
        if hasattr(self.owner, '_pause_wake_word'):
            self.owner._pause_wake_word()
        if self.busy or self.io_busy or getattr(self.owner, "stt_task", None) is not None:
            return
        if hasattr(self, "draft_timer") and self._has_loaded:
            self.draft_timer.stop(); self.save_draft()
        previous_store = self.session_store
        self.session_store = store or self.store; self.chat_id = chat_id
        try:
            saved_pending = json.loads(self.session_store.preference("pending:" + chat_id, "[]"))
        except (ValueError, TypeError):
            saved_pending = []
        owned_ids = {a["id"] for a in self.session_store.attachments(chat_id=chat_id)}
        self.pending_attachments = [i for i in saved_pending if i in owned_ids] if isinstance(saved_pending, list) else []
        self._loading = True
        chat = self.session_store.chat(chat_id)
        self.chat_title.setText(("Temporary · " if self.session_store.temporary else "") + chat["title"])
        self.models.setCurrentText(chat["model"] or self.owner.config.get("model", ""))
        self.style.setCurrentText(chat["style"])
        self.memory_check.setChecked(bool(chat["memory"])); self.tools_check.setChecked(bool(chat["tools"]))
        self.auto_plan_check.setChecked(not self.session_store.temporary and self.session_store.preference("action_review:"+chat_id,"1") == "1")
        from apollo_action_router import latest_receipt
        self.current_action_receipt = latest_receipt(self.session_store.messages(chat_id))
        self.memory_check.setEnabled(not self.session_store.temporary); self.tools_check.setEnabled(not self.session_store.temporary)
        self.mic.setEnabled(not self.session_store.temporary and bool(getattr(self.owner, "_speech_module_ready", lambda: False)()))
        self.voice.setEnabled(not self.session_store.temporary)
        self.composer.setText(chat["draft"]); self.canvas.setPlainText(chat["canvas"])
        self._loading = False
        self._has_loaded = True
        if previous_store.temporary and previous_store is not self.session_store:
            previous_store.close()
            if self.temp_store is previous_store:
                self.temp_store = None
        if self.session_store is self.store:
            self.store.set_preference("active_chat", chat_id)
        self.current_text = ""; self.packet = {}; self.activities = []
        self.activity.clear(); self.refresh_chats(); self.refresh_attachments(); self.render()
        self.refresh_sources()
        self.status.setText("Temporary chat: history, tools and saved-memory retrieval are off." if self.session_store.temporary else "Saved on this computer · choose a model and start talking.")
        self._sync_inference_controls()
        self._refresh_work_status(force=True)
        self._guidance_tick()

    def new_chat(self, temporary=False):
        if self.busy or self.io_busy or getattr(self.owner, "stt_task", None) is not None:
            return
        self.save_draft()
        if temporary:
            self.temp_store = ChatStore(self.base_dir, temporary=True)
            ident = self.temp_store.new_chat(model=self.models.currentText())
            self.load_chat(ident, self.temp_store)
        else:
            ident = self.store.new_chat(project_id=self.project_filter.currentData() or None, model=self.models.currentText())
            self.load_chat(ident)

    def new_project(self):
        if self.busy or self.io_busy:
            return
        name, ok = QInputDialog.getText(self, "New project", "Project name:")
        if not ok or not name.strip():
            return
        instructions, ok = QInputDialog.getMultiLineText(self, "Project instructions", "Preferences and context for chats in this project:")
        if ok:
            ident = self.store.create_project(name, instructions)
            self._refresh_projects(); self.project_filter.setCurrentIndex(self.project_filter.findData(ident))
            self.new_chat()

    def project_settings(self):
        project_id = self.project_filter.currentData() or self.session_store.chat(self.chat_id)["project_id"]
        project = self.store.project(project_id) if project_id else None
        if not project:
            self.status.setText("Choose or create a project first."); return
        dialog = QDialog(self); dialog.setWindowTitle(project["title"] + " · instructions & sources"); dialog.resize(650, 550)
        layout = QVBoxLayout(dialog)
        instructions = QPlainTextEdit(project["instructions"]); layout.addWidget(instructions, 1)
        files = QListWidget(); layout.addWidget(files, 1)
        def reload():
            files.clear()
            for data in self.store.attachments(project_id=project_id):
                item = QListWidgetItem(data["name"]); item.setData(Qt.UserRole, data["id"]); files.addItem(item)
        row = QHBoxLayout()
        self._button("Add project sources", lambda: self.attach_files(project_id=project_id), row)
        def remove():
            if files.currentItem():
                self.store.remove_attachment(files.currentItem().data(Qt.UserRole)); reload()
        self._button("Remove selected", remove, row)
        def save():
            self.store.update_project(project_id, instructions.toPlainText()); dialog.accept()
        self._button("Save instructions", save, row); layout.addLayout(row)
        dialog.refresh_files = reload; self.project_dialog = dialog; reload(); dialog.open()

    def chat_menu(self):
        menu = QMenu(self)
        actions = (("Rename", self.rename_chat), ("Pin / unpin", self.pin_chat),
                   ("Archive / restore", self.archive_chat), ("Move to project", self.move_project),
                   ("Export Markdown", lambda: self.export_chat("markdown")),
                   ("Export JSON", lambda: self.export_chat("json")), ("Delete chat", self.delete_chat))
        for name, fn in actions:
            action = menu.addAction(name); action.triggered.connect(fn); action.setEnabled(not self.busy and not self.io_busy)
        menu.exec(self.chat_title.mapToGlobal(self.chat_title.rect().bottomLeft()))

    def rename_chat(self):
        chat = self.session_store.chat(self.chat_id)
        title, ok = QInputDialog.getText(self, "Rename chat", "Title:", text=chat["title"])
        if ok and title.strip():
            self.session_store.update_chat(self.chat_id, title=title); self.load_chat(self.chat_id, self.session_store)

    def pin_chat(self):
        chat = self.session_store.chat(self.chat_id)
        self.session_store.update_chat(self.chat_id, pinned=int(not chat["pinned"])); self.refresh_chats()

    def archive_chat(self):
        chat = self.session_store.chat(self.chat_id)
        self.session_store.update_chat(self.chat_id, archived=int(not chat["archived"])); self.refresh_chats()

    def move_project(self):
        if self.session_store.temporary:
            return
        projects = self.store.projects(); labels = ["No project"] + [p["title"] for p in projects]
        value, ok = QInputDialog.getItem(self, "Move chat", "Project:", labels, 0, False)
        if ok:
            index = labels.index(value)
            self.store.update_chat(self.chat_id, project_id=projects[index - 1]["id"] if index else None)
            self.refresh_chats()

    def delete_chat(self):
        if QMessageBox.question(self, "Delete chat", "Delete this chat and its attachment snapshots?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            old_store = self.session_store
            old_store.delete_chat(self.chat_id)
            self._loading = True
            self.chat_id = self.store.new_chat()
            self.session_store = self.store
            self._has_loaded = False
            self._loading = False
            self.load_chat(self.chat_id)

    def export_chat(self, format):
        name, _ = QFileDialog.getSaveFileName(self, "Export conversation", "Apollo_Chat." + ("json" if format == "json" else "md"))
        if name:
            Path(name).write_text(self.session_store.export(self.chat_id, format), encoding="utf-8")
            self.status.setText("Exported " + Path(name).name)

    def preferences(self):
        text, ok = QInputDialog.getMultiLineText(self, "Custom instructions", "Response preferences for saved chats:",
                                               self.store.preference("custom_instructions"))
        if ok:
            self.store.set_preference("custom_instructions", text[:3000])

    def _background(self, fn, callback):
        task = BackgroundTask(fn); self.background_tasks.append(task)
        task.signals.finished.connect(callback, Qt.QueuedConnection)
        task.signals.failed.connect(self._background_failed, Qt.QueuedConnection)
        task.signals.completed.connect(self._background_done, Qt.QueuedConnection)
        self.owner.thread_pool.start(task)

    @Slot(str)
    def _background_failed(self, error):
        self.status.setText(error)

    @Slot()
    def _background_done(self):
        self.io_busy = False
        self._set_busy(self.busy)
        self.model_refresh.setEnabled(not self.busy)
        # Keep references until their queued signals have been delivered.

    def refresh_models(self):
        if self.busy or self.io_busy:
            return
        self.io_busy = True; self.model_refresh.setEnabled(False)
        self.status.setText("Checking installed Ollama models…")
        self._background(lambda: self.owner.client.models(), self._models_ready)

    @Slot(object)
    def _models_ready(self, models):
        selected = self.models.currentText()
        self.models.blockSignals(True); self.models.clear(); self.models.addItems(models)
        self.models.setCurrentText(selected); self.models.blockSignals(False)
        self.models_changed.emit()
        self.status.setText(f"{len(models)} installed model(s). No downloads started.")

    def attach_files(self, checked=False, project_id=None):
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files", "", "Documents and images (*.txt *.md *.csv *.tsv *.pdf *.docx *.xlsx *.png *.jpg *.jpeg *.webp *.json *.py *.js *.ts);;All files (*)")
        if paths:
            self.attach_paths(paths, project_id=project_id)

    def attach_paths(self, paths, project_id=None):
        if self.busy or self.io_busy:
            return
        if len(paths) + len(self.pending_attachments) > 8:
            self.status.setText("Attach up to eight files per message."); return
        self.io_busy = True; self._attachment_target = project_id
        self._set_busy(False); self.status.setText("Reading attachment snapshots…")
        self._background(lambda: [extract_attachment(path) for path in paths], self._attachments_ready)

    @Slot(object)
    def _attachments_ready(self, attachments):
        for data in attachments:
            if self._attachment_target:
                if data["kind"] == "image":
                    self.status.setText("Attach project images to a specific message when you want vision analysis.")
                    continue
                self.store.add_attachment(data, project_id=self._attachment_target)
            else:
                self.pending_attachments.append(self.session_store.add_attachment(data, chat_id=self.chat_id))
        self.refresh_attachments(); self.refresh_sources()
        if self.project_dialog is not None and self.project_dialog.isVisible():
            self.project_dialog.refresh_files()
        self.status.setText("Files ready. Review the message, then Send.")

    def refresh_attachments(self):
        self.session_store.set_preference("pending:" + self.chat_id, json.dumps(self.pending_attachments))
        self.attachments_list.clear()
        for ident in self.pending_attachments:
            data = self.session_store.attachment(ident)
            item = QListWidgetItem(data["name"]); item.setData(Qt.UserRole, ident); self.attachments_list.addItem(item)
        self.attachments_list.setVisible(bool(self.pending_attachments))

    def unstage_file(self):
        if self.busy or self.io_busy:
            return
        item = self.attachments_list.currentItem()
        if item:
            ident = item.data(Qt.UserRole); self.pending_attachments.remove(ident)
            self.session_store.remove_attachment(ident); self.refresh_attachments(); self.refresh_sources()

    def refresh_sources(self):
        self.sources.clear()
        chat = self.session_store.chat(self.chat_id)
        sources = self.session_store.attachments(chat_id=self.chat_id)
        if chat["project_id"]:
            sources += self.session_store.attachments(project_id=chat["project_id"])
        for data in sources:
            item = QListWidgetItem(data["name"] + " · " + data["kind"])
            item.setData(Qt.UserRole, data); self.sources.addItem(item)
        remembered_sources = self.packet.get("sources", [])
        if not remembered_sources:
            for message in reversed(self.session_store.messages(self.chat_id)):
                if message["role"] == "assistant":
                    remembered_sources = message["metadata"].get("sources", [])
                    break
        for data in remembered_sources:
            if not any(s["id"] == data["id"] for s in sources):
                item = QListWidgetItem(data["name"]); item.setData(Qt.UserRole, data); self.sources.addItem(item)

    def source_selected(self, item, previous=None):
        if item:
            data = item.data(Qt.UserRole)
            self.source_text.setPlainText(data["name"] + "\n" + data.get("notice", "") + "\n\n" + data.get("content", data.get("excerpt", "Image attachment")))

    def quick_stats(self):
        item = self.sources.currentItem()
        if not item:
            return
        try:
            data = self.session_store.attachment(item.data(Qt.UserRole)["id"])
            self.source_text.setPlainText(json.dumps(table_summary(data), indent=2, ensure_ascii=False))
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))

    def toggle_inspector(self):
        if self.inspector.isVisible():
            self.inspector.hide()
            if self.inspector_dialog is not None:
                self.inspector_dialog.hide()
        else:
            self.show_inspector()

    def show_inspector(self, index=None):
        if self.width() < 1050:
            if self.inspector_dialog is None:
                self.inspector_dialog = QDialog(self)
                self.inspector_dialog.setWindowTitle("Apollo · Canvas, sources, activity and cognitive state")
                self.inspector_dialog.resize(650, 650)
                QVBoxLayout(self.inspector_dialog)
            self.inspector_dialog.layout().addWidget(self.inspector)
            self.inspector_dialog.show(); self.inspector.show()
        else:
            if self.inspector.parent() is not self.splitter:
                if self.inspector_dialog is not None:
                    self.inspector_dialog.hide()
                self.splitter.addWidget(self.inspector)
            self.inspector.show()
        if index is not None:
            self.inspector.setCurrentIndex(index)

    def toggle_navigation(self):
        self._nav_choice = not self.navigation.isVisible()
        self.navigation.setVisible(self._nav_choice)

    def heightForWidth(self, width):
        # The transcript/composer are individually scrollable. Use the minimum
        # readable layout height here, not each editor's preferred height, so
        # the Send row stays on screen at ordinary laptop resolutions.
        layout = self.layout()
        if layout is None:
            return super().heightForWidth(width)
        return max(self.minimumSizeHint().height(), layout.minimumHeightForWidth(width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "navigation"):
            self.navigation.setVisible(self._nav_choice if self._nav_choice is not None else self.width() >= 1000)
            self.tagline.setVisible(self.width() >= 1000)

    def save_canvas(self):
        name, _ = QFileDialog.getSaveFileName(self, "Save canvas", "Apollo_Canvas.md", "Markdown (*.md);;Text (*.txt);;Word (*.docx);;PDF (*.pdf);;CSV table to Excel (*.xlsx);;All files (*)")
        if name:
            try:
                export_canvas(name, self.canvas.toPlainText())
                self.status.setText("Saved " + Path(name).name)
            except (ValueError, OSError, ImportError) as exc:
                self.status.setText("Export failed: " + str(exc))

    def _guidance_tick(self):
        self.guidance_button.hide()
        if self.busy or self.session_store.temporary:
            return
        record = self.owner.module_manager.get_module("suggestion_center")
        if not record or not record.get("enabled") or not record.get("instance"):
            return
        questions = [i for i in record["instance"].store.list() if i["kind"] == "question" and i["status"] == "open"]
        if questions:
            self.guidance_button.setText("Apollo asks: " + questions[0]["title"][:140] + " · Open Suggestions")
            self.guidance_button.show()

    def apps_menu(self):
        menu = QMenu(self)
        for title, key in (("Knowledge & memory", "memory_bank"), ("Voice", "voice_center"),
                           ("Foundry", "project_studio"), ("Missions", "mission_control"),
                           ("Practice & learning", "learning_missions"),
                           ("Workflows & learning", "workflow_intelligence"),
                           ("Apollo Suggestions", "suggestion_center"),
                           ("Vision", "visual_learning"), ("Files", "file_manager"), ("Updates", "update_manager")):
            action = menu.addAction(title)
            record = self.owner.module_manager.get_module(key)
            action.setEnabled(bool(record and record.get("enabled")))
            action.triggered.connect(lambda checked=False, module=key: self.owner.open_module_app(module))
        menu.exec(self.connection_label.mapToGlobal(self.connection_label.rect().bottomRight()))

    def prompt_menu(self):
        menu = QMenu(self)
        for name, prompt in (("Explain", "Explain this clearly with an example:\n"),
                ("Research brief", "Research this question and cite the sources you actually use:\n"),
                ("Review code", "Review the attached code for bugs and explain the evidence:\n"),
                ("Analyse data", "Analyse the attached data. State the calculations and limitations.\n"),
                ("Experiment plan", "Plan a reproducible simulation with assumptions and measurable success criteria:\n"),
                ("Apollo upgrade plan", "Plan how to improve yourself"),
                ("Apollo code candidate", "Upgrade your own code to improve conversation identity")):
            menu.addAction(name).triggered.connect(lambda checked=False, text=prompt: self.composer.setText(text))
        menu.exec(self.composer.mapToGlobal(self.composer.rect().topLeft()))

    def _set_busy(self, busy):
        from apollo_idle_learning import chat_busy
        chat_busy(busy or self.io_busy)
        self.busy = bool(busy)
        enabled = not self.busy and not self.io_busy
        for widget in (self.chats, self.new_button, self.temporary_button, self.attach_button,
                       self.remove_file_button, self.models, self.mode, self.style, self.send_button):
            widget.setEnabled(enabled)
        self.composer.setReadOnly(not enabled)
        self.stop_button.setEnabled(self.busy and not self._cancel_requested)
        self.owner.chat_busy = self.busy
        if self.busy and hasattr(self.owner, '_pause_wake_word'):
            self.owner._pause_wake_word()
        if not self.busy:
            self.active_core_tool = ""
        elif hasattr(self.owner, "_core_error"):
            self.owner._core_error = ("", 0.0)
        self._sync_inference_controls()
        self.backend_changed.emit()
        self._guidance_tick()

    def _approve_gateway_prompt(self, route, question):
        box = QMessageBox(self.window())
        box.setWindowTitle("Approve Gateway question")
        box.setTextFormat(Qt.PlainText)
        preview = question if len(question) <= 500 else question[:500] + "… (open Show Details for the full message)"
        box.setText(f"Send this public-only message to {route.model} via {route.provider}?\n\n{preview}")
        scope = ("The exact reviewed payload includes the current question, Apollo identity and selected recent public Gateway conversation. "
                 if self.gateway_context.isChecked() and not self.session_store.temporary else
                 "Only the current message will be transmitted. ")
        box.setInformativeText(scope + "Destination: " + route.url +
            ". No local conversation, files, memory, tools or canvas. Confirm the entire payload contains no personal, "
            "confidential or secret information and the reviewed route remains free-only.")
        box.setDetailedText(question)
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def _send_gateway_prompt(self, question):
        # Check everything before creating a message, clearing a draft or
        # contacting any provider. No local context builder is invoked here.
        if not question:
            self.status.setText("Enter a public question for the selected Gateway model.")
            return
        if self.pending_attachments or self.include_canvas.isChecked():
            self.status.setText("Gateway sends only public text. Unstage files/disable canvas, or choose Ollama.")
            return
        if self.gateway is None:
            self.status.setText("Gateway is unavailable. Open Gateway settings.")
            return
        use_context = self.gateway_context.isChecked() and not self.session_store.temporary
        payload = question
        try:
            if use_context:
                from apollo_self_upgrade_chat import public_gateway_context
                payload = public_gateway_context(question, self.session_store.messages(self.chat_id))
            route, mode = self.gateway.prepare_chat_route(payload)
        except ValueError as exc:
            self.status.setText(str(exc) + " Draft retained.")
            return
        except GatewayError as exc:
            self.status.setText("Gateway selected · " + str(exc) + " Draft retained; no Ollama fallback.")
            return
        if not self._approve_gateway_prompt(route, payload):
            self.status.setText("Gateway request not approved. Draft retained; nothing sent.")
            return
        # A modal approval processes Qt events. If a route selection changed
        # in the meantime, never authorize a different endpoint or model.
        try:
            reviewed, current_mode = self.gateway.prepare_chat_route(payload)
            if (reviewed.url, reviewed.provider, reviewed.model, reviewed.categories,
                    reviewed.free_evidence, reviewed.max_calls, reviewed.quota_remaining, current_mode) != (
                    route.url, route.provider, route.model, route.categories,
                    route.free_evidence, route.max_calls, route.quota_remaining, mode):
                raise GatewayError("Gateway selection changed during approval. Review and resend.")
        except GatewayError as exc:
            self.status.setText("Gateway selected · " + str(exc) + " Nothing sent.")
            return
        job = PublicJob(payload, route.categories[0], owner_approved=True, public_only=True, complex=True)
        task = GatewayChatTask(self.gateway.db, route, mode, job)
        self.save_options()
        self.draft_timer.stop()
        self.session_store.add_message(self.chat_id, "user", question, metadata={"backend": "gateway", "public_context": use_context})
        self.packet = {"sources": [], "warnings": ["Gateway response is untrusted and is not automatically included in local model context."],
                       "history_messages": 0}
        self.turn_client = task
        self.current_text = ""; self.rendered_stream = ""; self.activities = []
        self._cancel_requested = False; self._started = time.monotonic(); self._last_checkpoint = self._started
        self.answer_id = self.session_store.add_message(self.chat_id, "assistant", "", "streaming",
            {"model": task.model, "backend": "gateway", "external_untrusted": True})
        self._loading = True; self.composer.clear(); self._loading = False
        self.session_store.update_chat(self.chat_id, draft="")
        self.task = task; self.owner.chat_task = task
        self.gateway.set_chat_in_progress(True)
        self._set_busy(True); self.render(); self.refresh_sources(); self.refresh_chats()
        approval_scope = "Approved public prompt and selected Gateway context" if use_context else "Approved current public prompt only"
        self.activity.setPlainText("Gateway model: " + task.model + "\n" + approval_scope + ". No local tools or fallback.")
        self.status.setText("Waiting for " + task.model + " · " + approval_scope)
        task.signals.chunk.connect(self.on_chunk, Qt.QueuedConnection)
        task.signals.finished.connect(self.on_finished, Qt.QueuedConnection)
        task.signals.failed.connect(self.on_failed, Qt.QueuedConnection)
        task.signals.completed.connect(self.on_completed, Qt.QueuedConnection)
        self.stream_timer.start()
        self.owner.thread_pool.start(task)

    def _save_action_preference(self, checked):
        if not self._loading and not self.session_store.temporary:
            self.session_store.set_preference("action_review:"+self.chat_id, "1" if checked else "0")

    def _refresh_work_status(self, force=False):
        receipt = self.current_action_receipt
        self.work_panel.setVisible(bool(receipt) and not self.session_store.temporary)
        if not receipt or self.session_store.temporary or (not force and not self.isVisible()):
            return
        try:
            result = self.action_router.control(receipt, "status")
            summary = self.action_router.summary(receipt, result)
            state = str(result.get("state","")).split(" · ")[0]
            self.work_label.setText(summary[:620])
            active = state in ("QUEUED","RUNNING","MEETING","PAUSED","BLOCKED")
            foundry = receipt["route"] in ("foundry_plan","foundry_build")
            self.work_pause.setEnabled(state in ("QUEUED","RUNNING","MEETING"))
            self.work_resume.setEnabled(state == "PAUSED" or (state == "BLOCKED" and not foundry))
            self.work_stop.setEnabled(active and not (foundry and state == "BLOCKED"))
        except (ValueError, RuntimeError, KeyError, PermissionError, OSError) as exc:
            self.work_label.setText("Saved work receipt · " + str(receipt["id"]) + "\nStatus unavailable: " + str(exc)[:300])
            for button in (self.work_pause,self.work_resume,self.work_stop):
                button.setEnabled(False)

    def _open_current_work(self):
        receipt = self.current_action_receipt
        if receipt:
            from apollo_action_router import ROUTES
            self.owner.open_module_app(ROUTES[receipt["route"]][1])
            if receipt["route"] in ("foundry_plan","foundry_build"):
                try:
                    self.action_router.module("project_studio").owner_chat_focus(receipt["id"])
                except (ValueError, RuntimeError, KeyError):
                    pass

    def _control_current_work(self, action):
        receipt = self.current_action_receipt
        if not receipt:
            return
        if action == "resume" and not self.tools_check.isChecked():
            self.status.setText("Enable Tools before resuming work.")
            return
        try:
            result = self.action_router.control(receipt, action)
            self.work_label.setText(self.action_router.summary(receipt,result)[:620])
            self._refresh_work_status(force=True)
        except (ValueError, RuntimeError, KeyError, PermissionError, OSError) as exc:
            self.status.setText("Work control failed: " + str(exc)[:300])

    def _refresh_cognitive_panel(self):
        if self.cognitive_panel.isVisible():
            self.cognitive_panel.refresh()

    def _cognitive_observe(self, event, question=None):
        if self.session_store.temporary:
            return
        import sqlite3
        try:
            if question is not None:
                self.cognitive_state.observe_request(question)
            else:
                self.cognitive_state.observe(event)
            self._refresh_cognitive_panel()
        except (OSError, sqlite3.Error, ValueError):
            # Cognitive scores never block the owner's work or chat.
            pass

    def _record_action_turn(self, question, answer, receipt, plan=None, *, automatic=False):
        self.save_options(); self.draft_timer.stop()
        self.session_store.add_message(self.chat_id, "user", question, metadata={"backend":"local_action_router"})
        metadata = {"backend":"local_action_router", "action_receipt":receipt}
        if plan is not None:
            from dataclasses import asdict
            metadata["approved_plan"] = asdict(plan)
            metadata["authorization"] = "direct_owner_request" if automatic else "reviewed_plan"
        self.session_store.add_message(self.chat_id,"assistant",answer,metadata=metadata)
        if receipt:
            self.current_action_receipt = receipt
        self.current_text = ""; self.packet = {}; self.activities = []
        self._loading = True; self.composer.clear(); self._loading = False
        self.session_store.update_chat(self.chat_id,draft="")
        self.render(); self.refresh_sources(); self.refresh_chats()
        self.activity.setPlainText(("Direct owner-requested automatic dispatch." if automatic else
                                    "Owner-reviewed local action.") + " Actual work progress is shown in the work panel.")
        self.status.setText("Work receipt saved." if receipt else "No new work receipt; see the reply.")
        self._refresh_work_status(force=True)
        if hasattr(self.owner,"hub_recent_chat"):
            self.owner.hub_recent_chat.setText("Apollo: "+answer[:220])
        self.owner.speak_apollo_reply(answer)

    def _review_and_start(self, question, suggestion):
        from apollo_action_review import review_action
        from apollo_action_router import ROUTES, conversation_only_reason
        from dataclasses import replace
        from apollo_conversation_reasoning import review_lines
        if conversation_only_reason(question):
            self.status.setText("Discussion only. No work was started.")
            return
        suggestion = replace(suggestion,deductions=review_lines(question,self.session_store.messages(self.chat_id)))
        plan = review_action(self.window(),suggestion,question,self.action_router.projects())
        if plan is None:
            self.status.setText("Plan not approved. Nothing started; draft retained.")
            return
        # Recheck tools at the actual approval boundary.
        if self.session_store.temporary or not self.tools_check.isChecked():
            self.status.setText("Tools are disabled. Nothing started.")
            return
        try:
            receipt, result = self.action_router.start(plan,owner_confirmed=True,original_request=question)
            answer = ("**Approved work order**\n\n" + self.action_router.summary(receipt,result) +
                      "\n\nUse the live work panel or open " + ROUTES[plan.route][0] +
                      ". Pause or stop at a safe operation boundary. No release is approved by this plan.")
        except (ValueError,RuntimeError,PermissionError,KeyError,OSError) as exc:
            self.status.setText("Could not start approved work: " + str(exc)[:500] + " Draft retained.")
            return
        self._record_action_turn(question,answer,receipt,plan)

    def _try_automatic_work(self, question):
        from apollo_auto_dispatch import automatic_proposal
        if self.effective_inference_backend() != "local":
            return False
        history = self.session_store.messages(self.chat_id)
        proposal = automatic_proposal(question, history)
        if proposal is None:
            return False
        if not self._action_availability():
            return True
        try:
            plan, receipt, result = self.action_router.start_automatic(question, history)
            answer = ("**Work started from your request**\n\n" +
                      self.action_router.summary(receipt, result) +
                      "\n\nThe scope is saved. Use the live work panel to inspect, pause or stop it. "
                      "This does not authorise release, installation or core changes.")
        except (ValueError, RuntimeError, PermissionError, KeyError, OSError) as exc:
            self.status.setText("Automatic start failed: " + str(exc)[:500] + " Draft retained; inspect app status before retrying.")
            self._cognitive_observe("request_failed")
            return True
        self._cognitive_observe("normal_request", question=question)
        self._cognitive_observe("work_started")
        self._cognitive_observe("request_finished")
        self._record_action_turn(question, answer, receipt, plan, automatic=True)
        return True

    def _plan_from_composer(self):
        if self.busy or self.io_busy:
            return
        question = self.composer.text().strip()
        if not question:
            question = next((m["content"] for m in reversed(self.session_store.messages(self.chat_id))
                             if m["role"] == "user" and m["status"] == "complete"), "")
        if not question:
            self.status.setText("Describe what Apollo should investigate, plan or build first.")
            return
        self._begin_action_interpretation(question,forced=True)

    def _action_availability(self):
        if self.session_store.temporary or not self.tools_check.isChecked():
            self.status.setText("Work plans need a saved chat with Tools enabled. Switch to Ollama to enable Tools, if necessary.")
            return False
        if self.pending_attachments or self.include_canvas.isChecked():
            self.status.setText("Review a text-only work scope. Unstage files/disable canvas first; nothing was sent or started.")
            return False
        return True

    def _begin_action_interpretation(self, question, forced=False):
        if not self._action_availability():
            return
        from apollo_action_router import (heuristic_proposal, planner_messages, parse_model_proposal,
                                          conversation_only_reason, resolve_action_proposal)
        if conversation_only_reason(question):
            self.status.setText("Discussion only. Send the message normally; no work was started.")
            return
        from urllib.parse import urlsplit
        from apollo_project_workers import MODEL_LOCK
        import threading
        history = self.session_store.messages(self.chat_id)
        if len(question)>6000:
            self.status.setText("Shorten the work request to 6,000 characters before reviewing a plan.")
            return
        inferred = heuristic_proposal(question,history,forced=False)
        fallback = inferred or heuristic_proposal(question,history,forced=True)
        if fallback is None:
            return
        remote = self.effective_inference_backend() == "gateway"
        if remote:
            # Only an explicitly approved public planning payload may leave
            # Apollo. No local history, code, files or saved memory are sent.
            messages = planner_messages(question,history if self.gateway_context.isChecked() else (),public_only=True)
            payload = messages[0]["content"] + "\n" + messages[1]["content"]
            try:
                if self.gateway is None:
                    raise GatewayError("Gateway is unavailable")
                route, mode = self.gateway.prepare_chat_route(payload)
                if not self._approve_gateway_prompt(route,payload):
                    self._review_and_start(question,fallback)
                    return
                reviewed, current_mode = self.gateway.prepare_chat_route(payload)
                if reviewed != route or current_mode != mode:
                    raise GatewayError("Gateway route changed during approval.")
                from apollo_intelligence_gateway import IntelligenceGateway, Ledger
                job = PublicJob(payload,route.categories[0],owner_approved=True,public_only=True,complex=True)
                gateway = self.gateway
                db = gateway.db
                gateway.set_chat_in_progress(True)
                def interpret():
                    try:
                        engine = IntelligenceGateway(None, Ledger(db), (route,), mode, False)
                        result = engine.consult_selected(route,job)
                        if result.get("requested_model") != route.model or not result.get("external_untrusted"):
                            raise ValueError("Unverified Gateway planning result")
                        return parse_model_proposal(result["message"]["content"], "Reviewed Gateway model"), ""
                    except Exception as exc:
                        return fallback, "Gateway interpretation unavailable: " + type(exc).__name__
            except (GatewayError,ValueError) as exc:
                self.status.setText("Gateway unavailable; using an editable local suggestion. " + str(exc)[:120])
                self._review_and_start(question,fallback)
                return
        else:
            cfg = dict(self.owner.config)
            chosen = self.models.currentText().strip() or cfg.get("model","")
            messages = planner_messages(question,history)
            gateway = None
            def interpret():
                try:
                    host = urlsplit(cfg.get("ollama_url","")).hostname
                except ValueError:
                    host = None
                if (host not in ("localhost","127.0.0.1","::1")
                        or "cloud" in chosen.casefold()):
                    return fallback, "Private planning is restricted to a local Ollama model; using editable rules."
                if not MODEL_LOCK.acquire(blocking=False):
                    return fallback, "Local workers are busy; using editable rules."
                timer = None
                try:
                    client = OllamaClient(cfg["ollama_url"],chosen,0.15,min(int(cfg.get("num_ctx",8192)),8192),
                                          cfg.get("num_batch",256),cfg.get("keep_alive","5m"))
                    client.strict_model = True; client.num_predict = 500
                    timer = threading.Timer(30,client.cancel_generation); timer.daemon=True; timer.start()
                    answer = client.chat_once(messages)["message"]["content"]
                    return parse_model_proposal(answer,"Local model interpretation"),""
                except Exception as exc:
                    return fallback,"Local model interpretation unavailable: " + type(exc).__name__
                finally:
                    if timer:
                        timer.cancel()
                    MODEL_LOCK.release()
        self.io_busy = True
        self._set_busy(False)
        self.status.setText("Understanding your request · Preparing an editable proposal; no work has started.")
        def interpreted(result):
            if gateway is not None:
                gateway.set_chat_in_progress(False)
            suggestion, warning = result
            suggestion = resolve_action_proposal(suggestion, fallback, forced=forced)
            if suggestion is None:
                # A model's valid chat decision beats keyword inference. Do not
                # run a second planning pass or expose mutating tools this turn.
                self.io_busy = False
                self._bypass_action_review = question
                QTimer.singleShot(0,self.send)
                return
            if warning:
                from dataclasses import replace
                suggestion = replace(suggestion,understanding=(suggestion.understanding + " " + warning)[:600])
            self._review_and_start(question,suggestion)
        self._background(interpret,interpreted)

    def _handle_action_request(self, question):
        from apollo_action_router import Proposal, should_offer_plan
        import re
        receipt = self.current_action_receipt
        if receipt and self.session_store.temporary is False:
            control = re.fullmatch(r"(status|progress|pause|resume|stop|how far have you (?:gotten|got)|how(?:'s| is) it going)[.!?]?",question,re.I)
            if control:
                action = control[1].lower()
                if action not in ("pause","resume","stop"):
                    action = "status"
                if action == "resume" and not self.tools_check.isChecked():
                    self.status.setText("Enable Tools before resuming work.")
                    return True
                try:
                    result = self.action_router.control(receipt,action)
                    self._record_action_turn(question,self.action_router.summary(receipt,result),receipt)
                except (ValueError,RuntimeError,KeyError,PermissionError,OSError) as exc:
                    self.status.setText("Current work control failed: " + str(exc)[:300])
                return True
            history = self.session_store.messages(self.chat_id)
            last_receipt = ((history[-1].get("metadata") or {}).get("action_receipt") if history else None)
            if last_receipt == receipt and receipt["route"] == "self_upgrade_candidate" and re.fullmatch(r"(?:pre[- ]?test|test it|test the candidate|start testing|test your upgrade)[.!]?",question,re.I):
                if not self._action_availability():
                    return True
                try:
                    result = self.action_router.control(receipt,"status")
                    stages = {s["name"]:s["result"] for s in result["stages"] if s["state"]=="DONE"}
                    if not stages.get("verify",{}).get("contract_passed"):
                        raise ValueError("Candidate is not ready for pretesting. Check its status first.")
                    ident = stages["upgrade_candidate"]["candidate_id"]
                    self._review_and_start(question,Proposal("self_upgrade_pretest","candidate "+ident,
                        "Pre-test Apollo candidate","Compare current code and the exact staged candidate in Docker.",
                        "Saved candidate receipt"))
                except (ValueError,RuntimeError,KeyError,PermissionError,OSError) as exc:
                    self.status.setText("Pretest unavailable: "+str(exc)[:300])
                return True
            if last_receipt == receipt and receipt["route"] in ("self_upgrade_plan","foundry_plan") and re.fullmatch(
                    r"(?:start coding|start work|work on (?:the code|it)|implement (?:it|the plan)|go ahead|build it)[.!]?",question,re.I):
                if not self._action_availability():
                    return True
                try:
                    result = self.action_router.control(receipt,"status")
                    if not str(result.get("state","")).startswith(("COMPLETED","READY_REVIEW")):
                        self.status.setText("The previous plan is not ready for implementation. Check work status.")
                        return True
                    if (receipt["route"] == "foundry_plan"
                            and self.auto_plan_check.isChecked()
                            and self.effective_inference_backend() == "local"
                            and (history[-1].get("metadata") or {}).get("authorization") == "direct_owner_request"
                            and re.fullmatch(r"(?:start coding|start work|implement (?:it|the plan)|build it)[.!]?", question, re.I)):
                        try:
                            plan, next_receipt, next_result = self.action_router.start_automatic_continuation(question, history)
                        except PermissionError:
                            # A planning-only or otherwise protected original
                            # scope still requires a reviewed change of intent.
                            pass
                        else:
                            self._cognitive_observe("work_started")
                            self._record_action_turn(question, "**Work continued from your request**\n\n" +
                                self.action_router.summary(next_receipt, next_result), next_receipt, plan, automatic=True)
                            return True
                    route = "self_upgrade_candidate" if receipt["route"]=="self_upgrade_plan" else "foundry_build"
                    pid = receipt["id"] if route=="foundry_build" else None
                    self._review_and_start(question, Proposal(route,receipt["goal"],receipt["title"],
                        "Implement the approved plan using its original goal; review the scope before coding.",
                        "Saved work receipt",pid))
                except (ValueError,RuntimeError,KeyError,PermissionError,OSError) as exc:
                    self.status.setText("Plan unavailable: "+str(exc)[:300])
                return True
        if self._bypass_action_review:
            self._bypass_action_review = False
            return False
        if not self.auto_plan_check.isChecked() or self.session_store.temporary or not self.tools_check.isChecked():
            return False
        if self.pending_attachments or self.include_canvas.isChecked():
            return False
        # Explicit self-upgrade start/continuation uses the dedicated parser.
        from apollo_self_upgrade_chat import parse_self_upgrade
        if parse_self_upgrade(question,self.session_store.messages(self.chat_id)) is not None:
            return False
        if self._try_automatic_work(question):
            return True
        if should_offer_plan(question,self.session_store.messages(self.chat_id)):
            self._begin_action_interpretation(question)
            return True
        return False

    def _send_self_upgrade(self, question):
        from apollo_self_upgrade_chat import parse_self_upgrade, dispatch
        command = parse_self_upgrade(question, self.session_store.messages(self.chat_id))
        if command is None:
            return False
        if self.session_store.temporary or not self.tools_check.isChecked():
            self.status.setText("Self-upgrade needs a saved chat with Tools enabled (switch to Ollama to enable Tools if necessary). Nothing started; draft retained.")
            return True
        if self.pending_attachments or self.include_canvas.isChecked():
            self.status.setText("Self-upgrade reads eligible Apollo source locally. Unstage files and disable canvas before starting; draft retained.")
            return True
        # This is an explicit local owner command, not an inference request.
        # It works regardless of the selected inference backend. The workflow
        # service is asynchronous and keeps a durable queue; no model calls here.
        record = self.owner.module_manager.get_module("workflow_intelligence")
        module = record.get("instance") if record and record.get("enabled") else None
        if command["action"] in ("start","continue"):
            from apollo_action_router import Proposal
            if command["action"] == "start":
                self._review_and_start(question,Proposal(command["workflow"],command["goal"],"Apollo self-improvement",
                    "You asked Apollo to improve its own software.", "Explicit self-upgrade instruction"))
                return True
            if module is not None:
                try:
                    run = module.owner_action("status",run_id=command["run_id"])
                    if run["workflow"] == "self_upgrade_plan" and run["state"] == "COMPLETED":
                        self._review_and_start(question,Proposal("self_upgrade_candidate",run["goal"],"Apollo self-improvement",
                            "Implement a candidate for the saved plan; review before starting.", "Saved workflow"))
                        return True
                except (ValueError,RuntimeError,PermissionError,KeyError,OSError) as exc:
                    self.status.setText("Could not read saved plan: " + str(exc)[:300])
                    return True
                # A continuation cannot create a candidate outside review.
                command = {"action":"status","run_id":command["run_id"]}
            else:
                self.status.setText("Enable Workflows & Learning to review this continuation.")
                return True
        self.save_options()
        self.draft_timer.stop()
        self.session_store.add_message(self.chat_id, "user", question, metadata={"backend": "local_owner_workflow"})
        answer, receipt = dispatch(command, module)
        metadata = {"backend": "local_owner_workflow"}
        if receipt:
            metadata["self_upgrade"] = receipt
        self.session_store.add_message(self.chat_id, "assistant", answer, metadata=metadata)
        self.current_text = ""; self.packet = {}; self.activities = []
        self._loading = True; self.composer.clear(); self._loading = False
        self.session_store.update_chat(self.chat_id, draft="")
        self.render(); self.refresh_sources(); self.refresh_chats()
        self.activity.setPlainText("Local owner self-upgrade workflow. No external model or public data transfer.")
        self.status.setText("Workflow receipt saved · check status in this chat or Workflows & Learning" if receipt else "No workflow receipt; see reply.")
        if hasattr(self.owner, "hub_recent_chat"):
            self.owner.hub_recent_chat.setText("Apollo: " + answer[:220])
        self.owner.speak_apollo_reply(answer)
        return True

    def send(self):
        if self.busy or self.io_busy:
            return
        question = self.composer.text().strip()
        from apollo_action_router import conversation_only_reason
        conversational = bool(conversation_only_reason(question) or
                              (question and getattr(self, "_bypass_action_review", False) == question))
        self._bypass_action_review = False
        if question and not conversational and self._handle_action_request(question):
            return
        if question and not conversational and self._send_self_upgrade(question):
            return
        if self.effective_inference_backend() == "gateway":
            self._send_gateway_prompt(question)
            return
        if not question and self.pending_attachments:
            question = "Describe and help me understand the attached files."
        if not question:
            return
        from apollo_workflows import route_request
        routing = ({'mode': 'Chat', 'reason': 'Conversation only; work and tools suppressed'} if conversational else
                   route_request(question, tools=self.tools_check.isChecked(), temporary=self.session_store.temporary))
        mode = 'Chat' if conversational else (routing['mode'] if self.mode.currentText() == 'Auto' else self.mode.currentText())
        if mode in ("Web research", "Deep research") and not self.tools_check.isChecked():
            self.status.setText("Enable Tools for web research, or choose Chat for a model-only answer.")
            return
        if sum(self.session_store.attachment(i)["kind"] == "image" for i in self.pending_attachments) > 4:
            self.status.setText("Send up to four image attachments per message.")
            return
        self.save_options(); self.draft_timer.stop()
        chat = self.session_store.chat(self.chat_id)
        metadata = {"attachments": list(self.pending_attachments)}
        self.session_store.add_message(self.chat_id, "user", question, metadata=metadata)
        self.pending_attachments = []; self.refresh_attachments()
        memory = None
        from apollo_conversation_reasoning import owner_history_review
        if chat["memory"] and not self.session_store.temporary and not owner_history_review(question):
            record = self.owner.module_manager.get_module("memory_bank")
            if record and record.get("enabled"):
                try:
                    memory = self.owner.module_manager.execute("memory_bank", "knowledge_context", {"query": question, "limit": 4, "max_chars": 3000})
                except Exception as exc:
                    self.status.setText("Saved memory unavailable: " + str(exc)[:140])
            if chat["tools"] and not conversational and hasattr(self.owner, "_apply_integrated_chat_learning"):
                self.owner._apply_integrated_chat_learning(question)
        config = self.owner.config
        self.packet = build_chat_context(self.session_store, self.chat_id, question,
            personality_instruction(config.get("sarcasm_level", 2)), memory,
            max_chars=max(6000, int(config.get("num_ctx", 8192)) * 3),
            canvas=self.canvas.toPlainText(), canvas_enabled=self.include_canvas.isChecked())
        # Temporary chat never persists or consults cognitive history.
        from apollo_cognitive_dynamics import BASE, response_instruction
        if not self.session_store.temporary:
            self._cognitive_observe("normal_request", question=question)
        scores = (BASE if self.session_store.temporary else self.cognitive_state.snapshot()["scores"])
        sensitive = bool(re.search(r"\b(?:medical|health|emergency|symptoms|insulin|diagnosis|financial|legal|safety)\b", question, re.I))
        self.packet["messages"][0]["content"] += response_instruction(
            scores, concise=self.style.currentText() == "Concise" or conversational,
            high_stakes=sensitive)
        if conversational:
            self.packet["messages"][0]["content"] += "\nAnswer conversationally. No work is authorised. Do not claim to have used tools, created files, or started tasks."
        if mode == "Web research":
            self.packet["messages"][-1]["content"] = "Search the web and cite real sources for this request: " + self.packet["messages"][-1]["content"]
        elif mode == "Coding":
            self.packet["messages"][-1]["content"] = "Coding workspace request: " + self.packet["messages"][-1]["content"]
        elif mode == "Analyse files":
            self.packet["messages"][0]["content"] += "\nExplain data calculations. Do not claim to execute Python unless an actual sandbox/tool result supports it."
        client = OllamaClient(config["ollama_url"], self.models.currentText().strip() or config["model"],
            config.get("temperature", 0.65), config.get("num_ctx", 8192), config.get("num_batch", 256), config.get("keep_alive", "5m"))
        client.strict_model = True
        self.turn_client = client
        self.current_text = ""; self.rendered_stream = ""; self.activities = []
        if self.mode.currentText() == 'Auto':
            self.activities.append({'tool':'workspace_route','result':json.dumps(routing)})
        self._cancel_requested = False; self._started = time.monotonic(); self._last_checkpoint = self._started
        self.answer_id = self.session_store.add_message(self.chat_id, "assistant", "", "streaming", {"model": client.model})
        self._loading = True; self.composer.clear(); self._loading = False
        self.session_store.update_chat(self.chat_id, draft="")
        self._set_busy(True); self.render(); self.refresh_sources(); self.refresh_chats()
        self.activity.setPlainText("Started model: " + client.model + ('\nAuto route: '+mode+' · '+routing['reason'] if self.mode.currentText() == 'Auto' else ''))
        self.status.setText("Working · " + str(self.packet["history_messages"]) + " earlier messages · " + str(len(self.packet["sources"])) + " sources" +
            (" · " + " ".join(self.packet["warnings"]) if self.packet["warnings"] else ""))
        manager = ScopedChatManager(self.owner.module_manager) if chat["tools"] and not self.session_store.temporary and not conversational else None
        self.task = ChatTask(client, self.packet["messages"], manager,
                             owner_text=question, work_mode=mode)
        self.owner.chat_task = self.task
        self.task.signals.chunk.connect(self.on_chunk, Qt.QueuedConnection)
        self.task.signals.finished.connect(self.on_finished, Qt.QueuedConnection)
        self.task.signals.failed.connect(self.on_failed, Qt.QueuedConnection)
        self.task.signals.tool_used.connect(self.on_tool, Qt.QueuedConnection)
        self.task.signals.tool_started.connect(self.on_tool_started, Qt.QueuedConnection)
        self.task.signals.completed.connect(self.on_completed, Qt.QueuedConnection)
        self.stream_timer.start(); self.owner.thread_pool.start(self.task)

    @Slot(str)
    def on_chunk(self, chunk):
        self.active_core_tool = ""
        if not self._cancel_requested:
            self.current_text += chunk

    def _flush_stream(self):
        if not self.answer_id or not self.busy:
            return
        delta = self.current_text[len(self.rendered_stream):]
        if delta:
            bar = self.transcript.verticalScrollBar(); follow = bar.value() >= bar.maximum() - 40
            cursor = QTextCursor(self.transcript.document()); cursor.movePosition(QTextCursor.End); cursor.insertText(delta)
            self.rendered_stream = self.current_text
            if follow:
                bar.setValue(bar.maximum())
        if time.monotonic() - self._last_checkpoint >= 0.6:
            self.session_store.update_message(self.answer_id, self.current_text, "streaming", self._turn_metadata())
            self._last_checkpoint = time.monotonic()

    def _turn_metadata(self):
        result = {"model": self.turn_client.model, "elapsed_seconds": round(time.monotonic() - self._started, 2),
                "metrics": self.turn_client.last_metrics, "tools": self.activities,
                "sources": self.packet.get("sources", []), "warnings": self.packet.get("warnings", [])}
        if getattr(self.turn_client, "backend", None) == "gateway":
            result.update(backend="gateway", external_untrusted=True, provider=self.turn_client.provider,
                          requested_model=self.turn_client.requested_model)
        return result

    @Slot(str)
    def on_finished(self, answer):
        self.current_text = str(answer or self.current_text).strip() or "The model returned no response."
        self.session_store.update_message(self.answer_id, self.current_text, "complete", self._turn_metadata())
        if getattr(self.turn_client, "backend", None) != "gateway" and not self._cancel_requested:
            self._cognitive_observe("request_finished")
        if not self.session_store.temporary:
            if hasattr(self.owner, "hub_recent_chat"):
                self.owner.hub_recent_chat.setText("Apollo: " + self.current_text[:220])
            self.owner.speak_apollo_reply(self.current_text)

    @Slot(str)
    def on_failed(self, error):
        if hasattr(self.owner, "_report_core_error"):
            self.owner._report_core_error("Chat: " + str(error))
        if getattr(self.turn_client, "backend", None) != "gateway":
            self._cognitive_observe("request_failed")
        self.current_text = self.current_text or ("Request failed: " + str(error))
        self.session_store.update_message(self.answer_id, self.current_text, "failed", self._turn_metadata())
        self.status.setText(str(error))

    @Slot(str)
    def on_tool_started(self, name):
        self.active_core_tool = name
        self.status.setText("Running " + name.replace("__", ".") + " · Stop waits for an active tool to reach its next boundary")

    @Slot(str, str)
    def on_tool(self, name, result):
        self.active_core_tool = ""
        try:
            payload = json.loads(result)
        except ValueError:
            payload = result
        self.activities.append({"tool": name, "result": str(result)[:10000]})
        self.activities = self.activities[-40:]
        if name == "training_module__explore_web_and_save" and isinstance(payload, dict):
            for source in payload.get("sources", []):
                if isinstance(source, dict) and source.get("fetched"):
                    url = source["url"]
                    if not any(s["id"] == url for s in self.packet.get("sources", [])):
                        self.packet.setdefault("sources", []).append({"id": url, "name": source["title"],
                            "excerpt": url, "notice": "Public page fetched for this research response."})
            self.refresh_sources()
        self.activity.setPlainText("\n\n".join(a["tool"] + "\n" + a["result"] for a in self.activities))
        chat = self.session_store.chat(self.chat_id)
        if chat["memory"] and not self.session_store.temporary and hasattr(self.owner, "_auto_bank_tool_result"):
            self.owner._auto_bank_tool_result(name, result)

    def stop(self):
        if self.task is not None and self.busy and not self._cancel_requested:
            self._cancel_requested = True; self.task.cancel(); self.stop_button.setEnabled(False)
            self.status.setText("Cancelling Gateway request; upstream work may not stop immediately."
                if getattr(self.turn_client, "backend", None) == "gateway" else
                "Stopping generation; any active tool must finish its current operation.")

    @Slot()
    def on_completed(self):
        self.stream_timer.stop()
        if self._cancel_requested:
            if getattr(self.turn_client, "backend", None) != "gateway":
                self._cognitive_observe("request_stopped")
            self.session_store.update_message(self.answer_id, self.current_text, "stopped", self._turn_metadata())
        self.task = None; self.owner.chat_task = None
        if getattr(self.turn_client, "backend", None) == "gateway" and self.gateway is not None:
            self.gateway.set_chat_in_progress(False)
        self._set_busy(False); self.render(); self.refresh_chats()
        if self._cancel_requested:
            self.status.setText("Stopped · partial answer saved" if not self.session_store.temporary else "Stopped · temporary answer retained for this session")
        else:
            metrics = self.turn_client.last_metrics
            message = next((m for m in self.session_store.messages(self.chat_id) if m["id"] == self.answer_id), None)
            if message and message["status"] == "complete":
                self.status.setText(f"{self.turn_client.model} · {time.monotonic() - self._started:.1f}s" +
                    (f" · {metrics['eval_count']} output tokens" if "eval_count" in metrics else "") +
                    (" · Temporary" if self.session_store.temporary else " · Saved"))
        self.composer.setFocus()

    def _action(self, name, message_id, label):
        return f'<a style="color:#87cfbf;text-decoration:none" href="apollo://{name}/{message_id}?token={self._action_token}">{label}</a>'

    def desktop_preview(self):
        # A bounded, in-memory projection of the existing chat. No additional
        # conversation, DB polling, model request or saved widget transcript.
        return [(role, (self.current_text if self.busy and ident == self.answer_id
                         else content)[-4000:]) for ident, role, content in
                getattr(self, "_desktop_recent", ())]

    def render(self):
        messages = self.session_store.messages(self.chat_id)
        self._desktop_recent = [(m["id"], m["role"], m["content"][-4000:]) for m in messages[-6:]]
        self._action_token = secrets.token_hex(16)
        chunks = []
        for message in messages:
            role = "You" if message["role"] == "user" else "Apollo"
            metadata = message["metadata"]
            badges = [metadata.get("model", ""), "" if message["status"] == "complete" else message["status"]]
            content = message["content"]
            # References become internal links only through this trusted renderer.
            body = markdown_html(content)
            if not metadata.get("external_untrusted"):
                body = re.sub(r"\[source:([a-f0-9]{32})\]", lambda m: self._action("source", m[1], "[source]"), body)
                body = re.sub(r"\[memory:(\d+)\]", lambda m: self._action("memory", m[1], "[memory:" + m[1] + "]"), body)
            actions = []
            if message["status"] != "streaming":
                actions += [self._action("copy", message["id"], "Copy")]
                if message["role"] == "user":
                    actions += [self._action("edit", message["id"], "Edit & branch")]
                else:
                    actions += [self._action("retry", message["id"], "Regenerate"),
                                self._action("canvas", message["id"], "Open in canvas")]
                    if not self.session_store.temporary:
                        actions += [self._action("speak", message["id"], "Read aloud")]
                    if re.search(r"```[^\n]*\n(.*?)```", content, re.S):
                        actions += [self._action("code", message["id"], "Copy code")]
            names = []
            for ident in metadata.get("attachments", []):
                try:
                    names.append(html.escape(self.session_store.attachment(ident)["name"]))
                except KeyError:
                    names.append("Removed attachment")
            chunks += [f'<div style="margin:14px 0;padding:12px;border-bottom:1px solid #214844;">'
                f'<p style="color:{"#b9d6ce" if role == "You" else "#70e2c4"};font-weight:bold">{role}'
                f' <span style="font-size:10px;color:#7e9e94;">{html.escape(" · ".join(b for b in badges if b))}</span></p>'
                + ("<p>📎 " + " · ".join(names) + "</p>" if names else "") + body +
                ("<p style='font-size:10px;color:#a9b7a0;'>" + html.escape(" ".join(metadata.get("warnings", []))) + "</p>"
                 if metadata.get("warnings") and message["status"] != "streaming" else "") +
                ("<p style='font-size:11px'>" + " &nbsp; · &nbsp; ".join(actions) + "</p>" if actions else "") + "</div>"]
        if not messages:
            chunks = ["<h2>What shall we work on?</h2><p>Ask a question, attach a file, start research, or build something in Foundry.</p><p>Your projects, conversations and editable work stay together here.</p>"]
        bar = self.transcript.verticalScrollBar(); old = bar.value(); follow = old >= bar.maximum() - 40
        document = "<html><body style='color:#e5f4ee;font-family:Segoe UI;font-size:14px;'>" + "".join(chunks) + "</body></html>"
        controller = getattr(self.owner, "theme_controller", None)
        self.transcript.setHtml(controller.theme.html(document) if controller else document)
        if follow or self.busy:
            bar.setValue(bar.maximum())
        else:
            bar.setValue(old)
        self.rendered_stream = "" if self.busy else self.current_text
        self.chat_title.setText(("Temporary · " if self.session_store.temporary else "") + self.session_store.chat(self.chat_id)["title"])

    def anchor_clicked(self, url):
        if url.scheme() in ("https", "http"):
            QDesktopServices.openUrl(url); return
        if url.scheme() != "apollo" or url.query() != "token=" + self._action_token or self.busy:
            return
        action, ident = url.host(), url.path().strip("/")
        if action in ("source", "memory"):
            source_id = "memory:" + ident if action == "memory" else ident
            for i in range(self.sources.count()):
                if self.sources.item(i).data(Qt.UserRole)["id"] == source_id:
                    self.show_inspector(1); self.sources.setCurrentRow(i); return
            return
        message = next((m for m in self.session_store.messages(self.chat_id) if m["id"] == ident), None)
        if message is None:
            return
        if action == "copy":
            QApplication.clipboard().setText(message["content"])
        elif action == "speak":
            self.owner.speak_apollo_reply(message["content"])
        elif action in ("canvas", "code"):
            blocks = re.findall(r"```[^\n]*\n(.*?)```", message["content"], re.S)
            text = blocks[0].rstrip() if blocks else message["content"]
            if action == "code":
                QApplication.clipboard().setText(text)
            else:
                if self.canvas.toPlainText().strip() and QMessageBox.question(self, "Replace canvas", "Replace the current canvas with this response?",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                self.canvas.setPlainText(text); self.show_inspector(0)
        elif action in ("edit", "retry"):
            self.branch_message(message, edit=action == "edit")

    def branch_message(self, message, edit=False):
        if self.busy or self.io_busy:
            return
        messages = self.session_store.messages(self.chat_id)
        if edit:
            question, ok = QInputDialog.getMultiLineText(self, "Edit & branch", "The original chat will be preserved:", message["content"])
            if not ok or not question.strip():
                return
            before = message["id"]
            source_message = message
        else:
            index = next(i for i, m in enumerate(messages) if m["id"] == message["id"])
            user = next((m for m in reversed(messages[:index]) if m["role"] == "user"), None)
            if not user:
                return
            question, before = user["content"], user["id"]
            source_message = user
        original_ids = source_message["metadata"].get("attachments", [])
        new_id, mapping = self.session_store.branch(self.chat_id, before, return_mapping=True)
        self.load_chat(new_id, self.session_store)
        self.pending_attachments = [mapping[ident] for ident in original_ids if ident in mapping]
        self.refresh_attachments()
        self.composer.setText(question)
        if not edit:
            # Regenerating an answer must never launch the original project again.
            self._bypass_action_review = question
        self.send()

    def copy_last(self):
        answers = [m for m in self.session_store.messages(self.chat_id) if m["role"] == "assistant"]
        if answers:
            QApplication.clipboard().setText(answers[-1]["content"])

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._animate_chat_entry)

    def _animate_chat_entry(self):
        if not self.isVisible(): return
        self.chat_fade.stop()
        reduced = bool(getattr(self.owner, 'ui_state', {}).get('core_reduced_motion', False))
        self.core_header.enter(getattr(self, '_entry_source', None), reduced)
        if reduced:
            self._finish_entry_fade(); return
        self._entry_effect = QGraphicsOpacityEffect(self.splitter)
        self._entry_effect.setOpacity(.05)
        self.splitter.setGraphicsEffect(self._entry_effect)
        self.chat_fade.setTargetObject(self._entry_effect); self.chat_fade.setPropertyName(b'opacity')
        self.chat_fade.setStartValue(.05); self.chat_fade.setEndValue(1.0); self.chat_fade.start()

    def _finish_entry_fade(self):
        self.chat_fade.setTargetObject(None)
        self.splitter.setGraphicsEffect(None)
        self._entry_effect = None

    def hideEvent(self, event):
        self.chat_fade.stop(); self._finish_entry_fade()
        super().hideEvent(event)

    def prepare_close(self):
        if self.busy:
            self.stop(); return False
        if self.io_busy:
            self.status.setText("Finish reading the current files before closing."); return False
        self.draft_timer.stop(); self.save_draft()
        return True

    def close_store(self):
        self.guidance_timer.stop()
        self.work_timer.stop()
        self.draft_timer.stop(); self.stream_timer.stop()
        if self.project_dialog is not None:
            self.project_dialog.close()
        if self.inspector_dialog is not None:
            self.inspector_dialog.close()
        self.store.close()
        if self.temp_store is not None:
            self.temp_store.close()




