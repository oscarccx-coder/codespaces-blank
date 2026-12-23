"""Owner-facing live inference receipts; no fabricated activity."""
from datetime import datetime
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QTableWidget,
                               QTableWidgetItem, QHeaderView, QAbstractItemView,
                               QPushButton)


class CognitiveJournalWidget(QWidget):
    def __init__(self, core, parent=None):
        super().__init__(parent)
        self.core = core
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Started", "System", "Provider", "Requested model",
                                              "Reported model", "Status", "Latency", "Tokens"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for index, width in enumerate((135, 160, 135, 165, 165, 100, 90, 80)):
            self.table.setColumnWidth(index, width)
        layout.addWidget(self.table, 1)
        refresh = QPushButton("Refresh activity")
        refresh.clicked.connect(self.refresh)
        layout.addWidget(refresh)
        note = QLabel("Actual model requests recorded by the Cognitive Core. Blank metrics were not reported by the provider. Legacy transports are not all integrated yet.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        try:
            summary, rows = self.core.summary(), self.core.recent(100)
        except Exception:
            self.summary.setText("Cognitive activity is temporarily unavailable.")
            return
        counts = summary["states"]
        self.summary.setText("Last 24 hours • " + " · ".join(
            f"{counts.get(status, 0)} {status}" for status in
            ("running", "completed", "failed", "blocked", "cancelled", "interrupted")))
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            values = (datetime.fromtimestamp(row["started"]).strftime("%d %b %H:%M:%S"),
                      row["source"], row["provider"], row["requested_model"], row["actual_model"],
                      row["status"], f'{row["latency_ms"]} ms' if row["latency_ms"] is not None else None,
                      row["total_tokens"])
            for j, value in enumerate(values):
                item = QTableWidgetItem("—" if value is None else str(value))
                if row["error_kind"]:
                    item.setToolTip(row["error_kind"])
                self.table.setItem(i, j, item)
