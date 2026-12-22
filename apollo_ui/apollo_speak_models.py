"""Compact Speak Centre model controls, sharing Chat and Gateway state.

Selecting a specialist never routes private chat to the external Gateway.
Requests still use its isolated public-only console and per-call approval.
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
        self.specialist.setToolTip("Select a discovered specialist. Gateway jobs are separate from private chat and still require approval.")
        self.open_gateway = QPushButton("Gateway")
        self.open_gateway.setToolTip("Open Gateway connection, provider review and isolated specialist jobs.")
        self.open_gateway.clicked.connect(open_gateway)
        for widget in (self.chat_model, self.specialist):
            # Very long provider IDs must not force the Speak page wider.
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(10)
        layout.addWidget(QLabel("Chat model"), 0, 0)
        layout.addWidget(self.chat_model, 0, 1)
        layout.addWidget(self.refresh, 0, 2)
        layout.addWidget(QLabel("Specialist"), 1, 0)
        layout.addWidget(self.specialist, 1, 1)
        layout.addWidget(self.open_gateway, 1, 2)
        self.chat_model.currentTextChanged.connect(self._select_chat)
        self.specialist.currentTextChanged.connect(self._select_specialist)
        workspace.models.currentTextChanged.connect(self.sync_chat)
        workspace.models_changed.connect(self.sync_chat)
        gateway.model.currentTextChanged.connect(self.sync_gateway)
        gateway.models_changed.connect(self.sync_gateway)
        self.sync_chat()
        self.sync_gateway()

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
        if model and self.gateway.thread is None and model in self.gateway.available:
            self.gateway.model.setCurrentText(model)

    def set_busy(self, busy):
        self.chat_model.setEnabled(not busy)
        self.refresh.setEnabled(not busy)
        self.specialist.setEnabled(not busy and self.gateway.thread is None and bool(self.gateway.available))
