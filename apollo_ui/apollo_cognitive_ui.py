"""Read-only cognitive state inspector, rendered by the existing chat workspace."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QProgressBar,
                               QScrollArea, QPlainTextEdit)
from apollo_cognitive_dynamics import LABELS, exploration_drive


class CognitivePanel(QWidget):
    def __init__(self, state):
        super().__init__()
        self.state = state
        root = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.PlainText)
        root.addWidget(self.summary)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        self.bars = {}
        for key, label in LABELS.items():
            layout.addWidget(QLabel(label))
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            bar.setFormat("%v / 100")
            self.bars[key] = bar
            layout.addWidget(bar)
        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.setPlaceholderText("No cognitive events yet.")
        layout.addWidget(QLabel("Recent causes (UTC)"))
        layout.addWidget(self.history)
        layout.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll)
        self.refresh()

    def refresh(self):
        snapshot = self.state.snapshot()
        scores = snapshot["scores"]
        for key, bar in self.bars.items():
            bar.setValue(scores[key])
        self.summary.setText(
            "Estimated behavioural states, not actual feelings or confidence in facts. "
            f"Exploration drive: {exploration_drive(scores)}/100. "
            "Research still respects the standing Odyssey permission and budget."
            if snapshot["available"] else "State unavailable; displaying neutral defaults.")
        self.history.setPlainText("\n".join(f"{row['at']} · {row['event'].replace('_', ' ')}"
                                            for row in snapshot["history"]))
