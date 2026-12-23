"""Speak Centre model controls share the real Chat inference backend.
External requests still require approval of the current public-only message.
"""
from PySide6.QtWidgets import QWidget, QGridLayout, QComboBox, QLabel, QPushButton


class SpeakModelControls(QWidget):
    def __init__(self, workspace, gateway, open_gateway, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.gateway = gateway
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setColumnStretch(1, 1)
        self.backend = QComboBox()
        for index in range(workspace.backend.count()):
            self.backend.addItem(workspace.backend.itemText(index), workspace.backend.itemData(index))
        self.backend.currentIndexChanged.connect(self._select_backend)
        workspace.backend_changed.connect(self.sync_backend)
        self.chat_model = QComboBox()
        self.chat_model.setObjectName("speakChatModel")
        self.chat_model.setAccessibleName("Active chat model")
        self.chat_model.setToolTip("Choose an installed model for this chat on Apollo's configured Ollama endpoint.")
        self.refresh = QPushButton("Refresh models")
        self.refresh.clicked.connect(workspace.refresh_models)
        self.specialist = QComboBox()
        self.specialist.setObjectName("speakGatewayModel")
        self.specialist.setAccessibleName("Gateway specialist model")
        self.specialist.setPlaceholderText("Discover models in Gateway")
        self.specialist.setToolTip("Select the actual Gateway model for an individually approved public prompt.")
        self.open_gateway = QPushButton("Gateway")
        self.open_gateway.setToolTip("Open Gateway connection, provider review and isolated specialist jobs.")
        self.open_gateway.clicked.connect(open_gateway)
        self.route_status = QLabel()
        self.route_status.setWordWrap(True)
        for widget in (self.chat_model, self.specialist):
            # Very long provider IDs must not force the Speak page wider.
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(10)
        layout.addWidget(QLabel("Inference"), 0, 0)
        layout.addWidget(self.backend, 0, 1, 1, 2)
        layout.addWidget(QLabel("Ollama model"), 1, 0)
        layout.addWidget(self.chat_model, 1, 1)
        layout.addWidget(self.refresh, 1, 2)
        layout.addWidget(QLabel("Gateway model"), 2, 0)
        layout.addWidget(self.specialist, 2, 1)
        layout.addWidget(self.open_gateway, 2, 2)
        layout.addWidget(self.route_status, 3, 0, 1, 3)
        self.chat_model.currentTextChanged.connect(self._select_chat)
        self.specialist.currentTextChanged.connect(self._select_specialist)
        workspace.models.currentTextChanged.connect(self.sync_chat)
        workspace.models_changed.connect(self.sync_chat)
        gateway.model.currentTextChanged.connect(self.sync_gateway)
        gateway.models_changed.connect(self.sync_gateway)
        self.sync_chat()
        self.sync_gateway()
        self.sync_backend()

    def _select_backend(self, index):
        if not self.workspace.busy and not self.workspace.io_busy:
            self.workspace.backend.setCurrentIndex(
                self.workspace.backend.findData(self.backend.itemData(index)))

    def sync_backend(self):
        old = self.backend.blockSignals(True)
        self.backend.setCurrentIndex(self.backend.findData(self.workspace.effective_inference_backend()))
        self.backend.blockSignals(old)
        self.set_busy(self.workspace.busy or self.workspace.io_busy)

    @staticmethod
    def _sync(source, target, include_current=False):
        selected = source.currentText()
        items = [source.itemText(i) for i in range(source.count())]
        if selected and include_current and selected not in items:
            items.append(selected)
        previous = target.blockSignals(True)
        try:
            if items != [target.itemText(i) for i in range(target.count())]:
                target.clear()
                target.addItems(items)
            target.setCurrentIndex(target.findText(selected))
            target.setToolTip(selected or target.accessibleName())
        finally:
            target.blockSignals(previous)

    def sync_chat(self, *_):
        self._sync(self.workspace.models, self.chat_model, include_current=True)

    def sync_gateway(self, *_):
        self._sync(self.gateway.model, self.specialist)
        self.set_busy(self.workspace.busy or self.workspace.io_busy)

    def _select_chat(self, model):
        if model and not (self.workspace.busy or self.workspace.io_busy):
            self.workspace.models.setCurrentText(model)

    def _select_specialist(self, model):
        if (model and not (self.workspace.busy or self.workspace.io_busy)
                and self.gateway.thread is None and model in self.gateway.available):
            self.gateway.model.setCurrentText(model)

    def set_busy(self, busy):
        remote = self.workspace.effective_inference_backend() == "gateway"
        self.route_status.setVisible(remote)
        if remote:
            self.route_status.setText(self.workspace.inference_status())
        self.backend.setEnabled(not busy)
        self.chat_model.setEnabled(not busy and not remote)
        self.refresh.setEnabled(not busy and not remote)
        self.specialist.setEnabled(not busy and remote and self.gateway.thread is None and bool(self.gateway.available))
