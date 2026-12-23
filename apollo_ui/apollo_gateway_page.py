"""Experimental specialist console; deliberately separate from private chat history."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QCheckBox, QPlainTextEdit, QSpinBox, QMessageBox, QScrollArea)

from apollo_intelligence_gateway import (CATEGORIES, GatewayError, IntelligenceGateway,
    Ledger, Mode, OpenAITransport, PublicJob, Route, load_key, save_key, remove_key, validate_url, provider_for)
from ollama_client import OllamaClient


class _Worker(QObject):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, call):
        super().__init__()
        self.call = call

    @Slot()
    def run(self):
        try:
            self.done.emit(self.call())
        except GatewayError as exc:
            self.failed.emit(str(exc))
        except Exception:
            self.failed.emit("Operation failed. Check configuration and local service.")


PROVIDER_PRESETS = (
    ("FreeLLMAPI (local)", "http://localhost:3001/v1"),
    ("OpenRouter — named free models", "https://openrouter.ai/api/v1"),
    ("Groq — free-plan text models", "https://api.groq.com/openai/v1"),
    ("Custom /v1 endpoint", None),
)
PROVIDER_LINKS = {
    "https://openrouter.ai/api/v1": ('<a href="https://openrouter.ai/keys">Create API key</a>'
        ' · <a href="https://openrouter.ai/collections/free-models">Free models</a>'
        ' · <a href="https://openrouter.ai/docs/faq">Limits</a>'),
    "https://api.groq.com/openai/v1": ('<a href="https://console.groq.com/keys">Create API key</a>'
        ' · <a href="https://console.groq.com/docs/rate-limits">Free plan limits</a>'),
    "http://localhost:3001/v1": '<a href="https://github.com/tashfeenahmed/freellmapi">FreeLLMAPI setup</a>',
}


class GatewayPage(QWidget):
    models_changed = Signal()
    credentials_changed = Signal()
    chat_route_requested = Signal()
    inference_state_changed = Signal()
    mode_changed = Signal(str)

    def __init__(self, base_dir, config_reader):
        super().__init__()
        self.base_dir = Path(base_dir)
        self.config_reader = config_reader
        self.thread = None
        self.chat_in_progress = False
        self.operation = None
        self.settings = self.base_dir / "storage" / "state" / "intelligence_gateway.json"
        self.db = self.base_dir / "storage" / "databases" / "intelligence_gateway.db"
        self.ledger = None
        self.available = set()
        self.discovery_url = None
        self.preferred_model = ""
        self.preferred_model_url = ""
        root = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        scroll.setWidget(inner)
        root.addWidget(scroll)
        layout.addWidget(QLabel("Intelligence Gateway"))
        note = QLabel("Choose Local Only for Ollama, or any online mode for the selected Gateway model in Chat & Speak. "
                      "Online chat sends only individually approved public prompts, with no Ollama fallback. "
                      "Memories, attachments, tools and project context stay local. Free-only routes.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.mode = QComboBox()
        self.mode.addItems([m.value for m in Mode])
        self.provider = QComboBox()
        for title, endpoint in PROVIDER_PRESETS:
            self.provider.addItem(title, endpoint)
        self.provider_links = QLabel()
        self.provider_links.setWordWrap(True)
        self.provider_links.setOpenExternalLinks(True)
        self.url = QLineEdit("http://localhost:3001/v1")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Paste API key (saved in Windows Credential Manager)")
        self.key_status = QLabel()
        self.key_status.setWordWrap(True)
        self.model = QComboBox()
        self.model.setEditable(False)
        self.model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model.setMinimumContentsLength(12)
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.evidence = QLineEdit()
        self.evidence.setPlaceholderText("Provider free-tier terms or evidence reference")
        self.quota = QSpinBox()
        self.quota.setRange(0, 1000)
        self.quota.setValue(0)
        self.cap = QSpinBox()
        self.cap.setRange(1, 10)
        self.cap.setValue(2)
        self.no_billing = QCheckBox("Free-only plan and quota reviewed")
        self.no_billing.setToolTip("Confirm this account, model and all upstream fallbacks are free-only, with no billing enabled.")
        self.fallback = QCheckBox("Isolated jobs only: fall back to Ollama if a specialist fails")
        self.fallback.setChecked(True)
        self.complex = QCheckBox("Complex task (eligible for Hybrid / Automatic)")
        layout.addWidget(QLabel("Provider"))
        layout.addWidget(self.provider)
        layout.addWidget(self.provider_links)
        for title, widget in [("Mode (shared with Chat & Speak)",self.mode),("Endpoint",self.url),("Credential",self.key),
                              ("Discovered model (review before use)",self.model),("Reviewed task capability",self.category),
                              ("Free-tier evidence (not independently verified by Apollo)",self.evidence),
                              ("Reviewed remaining request allowance",self.quota),("Local attempts per 24h",self.cap)]:
            layout.addWidget(QLabel(title))
            layout.addWidget(widget)
            if widget is self.key:
                layout.addWidget(self.key_status)
        for w in (self.no_billing, self.fallback, self.complex):
            layout.addWidget(w)
        self.status = QLabel("Not connected.")
        self.status.setWordWrap(True)
        self.route_status = QLabel()
        self.route_status.setWordWrap(True)
        layout.addWidget(self.route_status)
        layout.addWidget(self.status)
        self.buttons = []
        for title, fn in [("Save settings & API key",self.save_settings),
                          ("Test connection / save key & discover models",self.discover),
                          ("Read reported monthly usage",self.usage),
                          ("Show local request statistics",self.stats)]:
            b = QPushButton(title)
            b.clicked.connect(fn)
            layout.addWidget(b)
            self.buttons.append(b)
        use_chat = QPushButton("Use selected model in Chat & Speak")
        use_chat.clicked.connect(self._use_chat)
        layout.addWidget(use_chat)
        self.buttons.append(use_chat)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("Enter a public-only specialist question. Do not paste private information.")
        layout.addWidget(self.prompt)
        b = QPushButton("Run isolated specialist job")
        b.clicked.connect(self.run_job)
        self.buttons.append(b)
        layout.addWidget(b)
        self.stop = QPushButton("Cancel request")
        self.stop.clicked.connect(self.cancel)
        self.stop.setEnabled(False)
        layout.addWidget(self.stop)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output)
        layout.addStretch()
        self.load_preferences()
        self._sync_provider_preset()
        self.provider.currentIndexChanged.connect(self._select_preset)
        self.url.textChanged.connect(self.invalidate)
        self.url.editingFinished.connect(self.refresh_key_status)
        self.credentials_changed.connect(self.refresh_key_status)
        self.refresh_key_status()
        self.mode.currentTextChanged.connect(self._mode_changed)
        self.model.currentTextChanged.connect(self._model_changed)
        self.category.currentTextChanged.connect(lambda _: self.no_billing.setChecked(False))
        self.evidence.textChanged.connect(self._review_changed)
        self.no_billing.toggled.connect(self._review_changed)
        self.quota.valueChanged.connect(self._review_changed)
        self.cap.valueChanged.connect(self._review_changed)
        self.inference_state_changed.connect(self._refresh_route_status)
        self._refresh_route_status()

    def chat_backend(self):
        """Authoritative routing choice, independent of the mirrored UI controls."""
        return "local" if self.mode.currentText() == Mode.LOCAL.value else "gateway"

    def set_chat_backend(self, backend):
        # Preserve the specific online mode if already selected. Selecting
        # Gateway from Chat/Speak is itself an explicit online-mode choice.
        if backend == "gateway" and self.chat_backend() == "local":
            self.mode.setCurrentText(Mode.CLOUD.value)
        elif backend == "local" and self.chat_backend() != "local":
            self.mode.setCurrentText(Mode.LOCAL.value)

    def _use_chat(self):
        self.set_chat_backend("gateway")
        self.chat_route_requested.emit()
        self.status.setText("Gateway selected for Chat & Speak. " + self.chat_route_status())

    def _mode_changed(self, mode):
        self.save_preferences(announce=False)
        self._refresh_route_status()
        self.mode_changed.emit(mode)
        self.inference_state_changed.emit()

    def _model_changed(self, model):
        self.no_billing.setChecked(False)
        if model in self.available and self.discovery_url == self.url.text():
            self.preferred_model, self.preferred_model_url = model, self.discovery_url
            self.save_preferences(announce=False)
        self._review_changed()

    def _review_changed(self, *_):
        self.inference_state_changed.emit()

    def chat_route_status(self):
        if self.chat_backend() == "local":
            return "Chat & Speak: Local Only (Ollama)."
        mode = self.mode.currentText()
        if os.environ.get("APOLLO_SAFE_MODE") == "1":
            return mode + " · External requests blocked by safe mode. No Ollama fallback."
        if self.chat_in_progress:
            return mode + " · Gateway request running."
        if self.thread is not None:
            return mode + " · Wait for the current Gateway operation."
        try:
            route = self.reviewed_route()
        except GatewayError:
            return mode + " · Setup required: discover a model and review the free plan/quota. No Ollama fallback."
        return mode + " · " + route.model + " · Reviewed route; approve each public question. No Ollama fallback."

    def _refresh_route_status(self):
        self.route_status.setText(self.chat_route_status())

    def _select_preset(self, _index):
        endpoint = self.provider.currentData()
        if endpoint:
            self.url.setText(endpoint)
            self.refresh_key_status()
        else:
            self.provider_links.setText("Enter a trusted OpenAI-compatible /v1 endpoint.")

    def _sync_provider_preset(self):
        endpoint = self.url.text().rstrip("/")
        previous = self.provider.blockSignals(True)
        index = self.provider.findData(endpoint)
        self.provider.setCurrentIndex(index if index >= 0 else self.provider.count() - 1)
        self.provider.blockSignals(previous)
        self.provider_links.setText(PROVIDER_LINKS.get(endpoint, "Enter a trusted /v1 endpoint."))

    def invalidate(self):
        self.key.clear()
        self.key_status.setText("Endpoint changed. Check or save its API key.")
        self._sync_provider_preset()
        self.available.clear()
        self.discovery_url = None
        if self.preferred_model_url != self.url.text():
            self.preferred_model = self.preferred_model_url = ""
        self.model.clear()
        self.no_billing.setChecked(False)
        self.status.setText("Endpoint changed. Recheck connection.")
        self.models_changed.emit()
        self._review_changed()

    def load_preferences(self):
        try:
            data = json.loads(self.settings.read_text(encoding="utf-8"))
            validate_url(data["url"])
            self.url.setText(data["url"])
            self.fallback.setChecked(data.get("fallback") is not False)
            preferred = data.get("preferred_model", "")
            if isinstance(preferred, str) and preferred:
                self.preferred_model, self.preferred_model_url = preferred, self.url.text()
            # Restore routing preference only. Discover and review the free route
            # anew each launch; no credentials, grants, quota or approval restored.
            mode = data.get("mode", Mode.LOCAL.value)
            if mode in tuple(m.value for m in Mode):
                self.mode.setCurrentText(mode)
        except (OSError, ValueError, KeyError, TypeError, GatewayError):
            pass

    def save_preferences(self, announce=True):
        try:
            validate_url(self.url.text())
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.settings.with_suffix(".tmp")
            preferred = self.preferred_model if self.preferred_model_url == self.url.text() else ""
            tmp.write_text(json.dumps({"version":2, "url":self.url.text(), "fallback":self.fallback.isChecked(),
                                       "mode":self.mode.currentText(), "preferred_model":preferred}, indent=2),
                           encoding="utf-8")
            os.replace(tmp,self.settings)
            if announce:
                self.status.setText("Preferences saved. Your API key stays in Windows Credential Manager.")
            return True
        except Exception:
            self.status.setText("Preferences could not be saved. Changes apply for this session only.")
            return False

    def refresh_key_status(self):
        self.key_status.setText(credential_status(self.url.text()))

    def store_key(self):
        try:
            save_key(self.url.text(), self.key.text())
            self.invalidate()
            self.credentials_changed.emit()
            self.status.setText("API key saved and verified in Windows Credential Manager.")
            return True
        except GatewayError as exc:
            self.status.setText(str(exc))
            return False

    def save_settings(self):
        # A blank field is not a removal request. Keep the existing saved key.
        if self.key.text().strip() and not self.store_key():
            return False
        return self.save_preferences()

    def _launch(self, operation, call, finish):
        if self.thread is not None or self.chat_in_progress:
            return
        self.operation = operation
        self.thread = QThread(self)
        self.worker = _Worker(call)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.finish_callback = finish
        self.worker.done.connect(self._deliver)
        self.worker.failed.connect(self._report_failure)
        self.worker.done.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._finished)
        for button in self.buttons:
            button.setEnabled(False)
        self.stop.setEnabled(True)
        self.status.setText("Request running...")
        self.thread.start()
        self.inference_state_changed.emit()

    @Slot(str)
    def _report_failure(self, message):
        if message == "HTTP 401":
            message = "Provider rejected the API key (401). Replace it in Settings > API Keys."
        elif message == "HTTP 429":
            message = "Provider rate limit reached (429). Check the free plan limits; do not enable billing."
        self.status.setText(message)

    @Slot(object)
    def _deliver(self, result):
        self.finish_callback(result)

    @Slot()
    def _finished(self):
        self.thread.deleteLater()
        self.thread = None
        self.operation = None
        for button in self.buttons:
            button.setEnabled(not self.chat_in_progress)
        self.stop.setEnabled(False)
        self.inference_state_changed.emit()

    def _remote(self):
        if os.environ.get("APOLLO_SAFE_MODE") == "1" or self.mode.currentText() == Mode.LOCAL.value:
            raise GatewayError("Select an external mode outside safe mode before contacting a gateway.")
        url = self.url.text()
        key = load_key(url)
        if not key:
            raise GatewayError("No saved API key. Enter it and click Save settings & API key.")
        return OpenAITransport(url, key)

    def discover(self):
        try:
            if os.environ.get("APOLLO_SAFE_MODE") == "1" or self.mode.currentText() == Mode.LOCAL.value:
                raise GatewayError("Select an external mode outside safe mode before contacting a gateway.")
            if not self.save_settings():
                return
            transport = self._remote()
            url = self.url.text()
            def finish(items):
                if self.url.text() != url:
                    return
                self.available = {x["id"] for x in items if x["execution_status"] in ("ready", "listed")
                                  and x["id"] not in ("auto","fusion") and not x["id"].startswith("auto:")}
                self.discovery_url = url
                preferred = self.preferred_model if self.preferred_model_url == url else ""
                old = self.model.blockSignals(True)
                try:
                    self.model.clear()
                    self.model.addItems(sorted(self.available))
                    if preferred in self.available:
                        self.model.setCurrentText(preferred)
                finally:
                    self.model.blockSignals(old)
                self._model_changed(self.model.currentText())
                self.models_changed.emit()
                self.status.setText(f"Connected. {len(self.available)} eligible named models listed. Availability is not proof of zero cost, plan status or capability.")
            self._launch(transport, lambda: transport.discover(True), finish)
        except GatewayError as exc:
            self.status.setText(str(exc))

    def usage(self):
        try:
            transport = self._remote()
            def finish(data):
                self.output.setPlainText(json.dumps(data, indent=2))
                self.status.setText("Provider-reported monthly totals; missing metrics are unavailable.")
            self._launch(transport, transport.usage, finish)
        except GatewayError as exc:
            self.status.setText(str(exc))

    def stats(self):
        try:
            self.db.parent.mkdir(parents=True, exist_ok=True)
            rows = Ledger(self.db).summary()
            self.output.setPlainText("category | attempts | successful responses | avg seconds | reported tokens\n" +
                                     "\n".join(" | ".join(str(x) if x is not None else "unknown" for x in row) for row in rows))
        except Exception:
            self.status.setText("Local statistics unavailable.")

    def reviewed_route(self):
        """Snapshot only the owner-reviewed named route; never read or log a key."""
        if (self.discovery_url != self.url.text() or self.model.currentText() not in self.available
                or not self.no_billing.isChecked() or not self.evidence.text().strip()
                or self.quota.value() <= 0):
            raise GatewayError("Open Gateway and discover a named model, enter free-tier evidence and remaining quota, then tick Free-only plan and quota reviewed.")
        route = Route(model=self.model.currentText(), url=self.url.text(),
            provider=provider_for(self.url.text()), categories=(self.category.currentText(),),
            free_evidence=self.evidence.text(), expires_at=time.time()+300,
            no_billing_verified=True, enabled=True, max_calls=self.cap.value(),
            quota_remaining=self.quota.value(), context_chars=24000)
        if not route.eligible(self.category.currentText(), 1):
            raise GatewayError("The selected named model is not eligible on this free-only route.")
        return route

    def prepare_chat_route(self, question):
        if self.thread is not None or self.chat_in_progress:
            raise GatewayError("Wait for the current Gateway request to finish.")
        mode = Mode(self.mode.currentText())
        if mode == Mode.LOCAL or os.environ.get("APOLLO_SAFE_MODE") == "1":
            raise GatewayError("Gateway is in Local Only or safe mode. Choose an external mode in Gateway, or use Ollama.")
        if not question.strip() or len(question) > 24000:
            raise GatewayError("Enter a public question up to 24,000 characters.")
        return self.reviewed_route(), mode

    def set_chat_in_progress(self, busy):
        self.chat_in_progress = bool(busy)
        enabled = not self.chat_in_progress and self.thread is None
        for widget in (*self.buttons, self.mode, self.provider, self.url, self.key,
                       self.model, self.category, self.evidence, self.quota, self.cap,
                       self.no_billing, self.fallback, self.complex):
            widget.setEnabled(enabled)
        if busy:
            self.status.setText("Selected Gateway model is answering in Chat. Stop or review the result there.")
        elif self.thread is None:
            self.status.setText("Chat request finished. Check Chat for the result or error.")
        self.inference_state_changed.emit()

    def run_job(self):
        try:
            mode = Mode(self.mode.currentText())
            cfg = self.config_reader()
            parts = urlsplit(cfg["ollama_url"])
            if parts.hostname not in ("localhost","127.0.0.1","::1") or parts.path.rstrip("/"):
                raise GatewayError("This console requires a native loopback Ollama fallback.")
            local = OllamaClient(cfg["ollama_url"], cfg["model"], cfg.get("temperature",.65),
                                 cfg.get("num_ctx",8192), cfg.get("num_batch",256), cfg.get("keep_alive","5m"))
            text = self.prompt.toPlainText().strip()
            if not text or len(text) > 24000:
                raise GatewayError("Enter a question up to 24,000 characters.")
            routes = ()
            approved = False
            if mode != Mode.LOCAL and os.environ.get("APOLLO_SAFE_MODE") != "1":
                route = self.reviewed_route()
                approved = QMessageBox.question(self, "External inference permission",
                    "Send only the question shown in this console to the selected gateway? Confirm it is public, contains no confidential or personal information, and all upstream routes are free-only.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
                if not approved:
                    return
                routes = (route,)
            else:
                mode = Mode.LOCAL
            self.db.parent.mkdir(parents=True, exist_ok=True)
            gateway = IntelligenceGateway(local, Ledger(self.db), routes, mode, self.fallback.isChecked())
            job = PublicJob(text,self.category.currentText(),approved,approved,self.complex.isChecked())
            self.no_billing.setChecked(False)
            def finish(result):
                self.output.setPlainText(str(result.get("message",{}).get("content","")))
                self.status.setText("Untrusted external draft; not verified or saved to memory." if result.get("external_untrusted") else "Local result; not independently verified.")
            self._launch(gateway,lambda: gateway.collaborate(job),finish)
        except GatewayError as exc:
            self.status.setText(str(exc))
        except Exception:
            self.status.setText("Could not start specialist job.")

    def cancel(self):
        if self.operation is not None:
            self.operation.cancel()
            self.status.setText("Cancellation requested. Upstream work may not stop immediately.")


def credential_status(endpoint):
    try:
        return ("API key saved for this endpoint (Windows Credential Manager)." if load_key(endpoint)
                else "No API key saved for this endpoint.")
    except GatewayError as exc:
        return str(exc)


class GatewayKeySettings(QWidget):
    """Manage provider credentials without sending a network request."""
    def __init__(self, gateway, open_gateway):
        super().__init__()
        self.gateway = gateway
        layout = QVBoxLayout(self)
        heading = QLabel("AI Gateway API keys")
        layout.addWidget(heading)
        note = QLabel("Keys are stored in the current Windows user's Credential Manager, never in "
                      "Apollo's settings files, backups or Git. Saving changes does not send a cloud request.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.provider = QComboBox()
        for title, url in PROVIDER_PRESETS:
            self.provider.addItem(title, url)
        self.links = QLabel()
        self.links.setOpenExternalLinks(True)
        self.links.setWordWrap(True)
        self.endpoint = QLineEdit()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Paste new API key; leave blank to keep saved key")
        self.status = QLabel()
        self.status.setWordWrap(True)
        for title, widget in (("Provider", self.provider), ("API endpoint", self.endpoint), ("API key", self.key)):
            layout.addWidget(QLabel(title))
            layout.addWidget(widget)
            if widget is self.provider:
                layout.addWidget(self.links)
        layout.addWidget(self.status)
        save = QPushButton("Save API key & settings")
        save.clicked.connect(self.save)
        layout.addWidget(save)
        remove = QPushButton("Remove saved API key")
        remove.clicked.connect(self.remove)
        layout.addWidget(remove)
        open_button = QPushButton("Open Gateway to test connection")
        open_button.clicked.connect(open_gateway)
        layout.addWidget(open_button)
        layout.addStretch()
        self.provider.currentIndexChanged.connect(self._choose)
        self.endpoint.textChanged.connect(self._changed)
        self.endpoint.editingFinished.connect(self.refresh)
        self.gateway.url.textChanged.connect(self._follow_gateway)
        self.gateway.credentials_changed.connect(self.refresh)
        self._follow_gateway(self.gateway.url.text())
        self.refresh()

    def _choose(self, _index):
        url = self.provider.currentData()
        if url:
            self.endpoint.setText(url)
            self.refresh()
        else:
            self.links.setText("Enter a trusted OpenAI-compatible /v1 endpoint.")

    def _changed(self, endpoint):
        self.key.clear()
        index = self.provider.findData(endpoint.rstrip("/"))
        previous = self.provider.blockSignals(True)
        self.provider.setCurrentIndex(index if index >= 0 else self.provider.count() - 1)
        self.provider.blockSignals(previous)
        self.links.setText(PROVIDER_LINKS.get(endpoint.rstrip("/"), "Enter a trusted /v1 endpoint."))
        self.status.setText("Endpoint changed. Check or save its API key.")

    def _follow_gateway(self, endpoint):
        self.endpoint.setText(endpoint)

    def refresh(self):
        self.status.setText(credential_status(self.endpoint.text()))

    def save(self):
        if self.gateway.thread is not None or self.gateway.chat_in_progress:
            self.status.setText("Wait for the current Gateway request to finish before changing credentials.")
            return
        endpoint = self.endpoint.text().strip()
        try:
            validate_url(endpoint)
            changed_key = bool(self.key.text().strip())
            if changed_key:
                save_key(endpoint, self.key.text())
                self.key.clear()
            elif not load_key(endpoint):
                raise GatewayError("Enter an API key for this endpoint.")
            self.gateway.url.setText(endpoint)
            if changed_key:
                self.gateway.invalidate()
            self.gateway.key.clear()
            if not self.gateway.save_preferences():
                raise GatewayError("Key saved, but preferences could not be written.")
            self.gateway.credentials_changed.emit()
            self.status.setText("API key and provider settings saved. Open Gateway to test the connection.")
        except GatewayError as exc:
            self.status.setText(str(exc))

    def remove(self):
        if self.gateway.thread is not None or self.gateway.chat_in_progress:
            self.status.setText("Wait for the current Gateway request to finish before changing credentials.")
            return
        endpoint = self.endpoint.text().strip()
        if QMessageBox.question(self, "Remove API key", "Remove the saved key for this endpoint from Windows?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            remove_key(endpoint)
            self.key.clear()
            if self.gateway.url.text().rstrip("/") == endpoint.rstrip("/"):
                self.gateway.invalidate()
            self.gateway.credentials_changed.emit()
            self.status.setText("Saved API key removed.")
        except GatewayError as exc:
            self.status.setText(str(exc))
