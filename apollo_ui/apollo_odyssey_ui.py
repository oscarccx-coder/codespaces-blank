"""Explicit owner-only Project Odyssey controls, shared by existing Apollo apps."""

def show_odyssey(service, parent=None):
    from datetime import datetime, timezone
    import sqlite3
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                                   QCheckBox, QPushButton, QPlainTextEdit, QMessageBox)
    from apollo_odyssey import DIRECTIVE, TRACKS
    dlg = QDialog(parent)
    dlg.setWindowTitle("Project Odyssey")
    dlg.resize(620, 550)
    layout = QVBoxLayout(dlg)
    title = QLabel("Project Odyssey — continuing purpose")
    title.setStyleSheet("font-size: 19px; font-weight: bold;")
    layout.addWidget(title)
    description = QLabel(DIRECTIVE + " Research runs only after five idle minutes while Apollo is open. "
                         "An in-flight fetch can finish when you return, pause or stop. "
                         "No code changes, spending, device control or cloud-model calls are authorised.")
    description.setWordWrap(True)
    layout.addWidget(description)
    status = QPlainTextEdit()
    status.setObjectName("odyssey_status")
    status.setReadOnly(True)
    layout.addWidget(status, 1)
    consent = QCheckBox("I authorise recurring public-source research (maximum 4 attempts per UTC day).")
    consent.setObjectName("odyssey_web_consent")
    layout.addWidget(consent)
    buttons = {}
    controls = QHBoxLayout()
    for action, label in (("enable", "Enable"), ("pause", "Pause"), ("resume", "Resume"), ("stop", "Stop")):
        button = QPushButton(label)
        button.setObjectName("odyssey_" + action)
        controls.addWidget(button)
        buttons[action] = button
    layout.addLayout(controls)
    close = QPushButton("Close")
    close.clicked.connect(dlg.accept)
    layout.addWidget(close)
    def refresh():
        from apollo_idle_learning import idle_ready
        try:
            data = service.store.odyssey_status()
        except (sqlite3.Error, RuntimeError) as exc:
            status.setPlainText("Mission service unavailable: "+str(exc))
            for button in buttons.values():
                button.setEnabled(False)
            return
        current = data["current"]
        last = data["last"]
        readiness = ("paused or not enabled" if data["state"] != "active" else
                     "idle window available; waits for owner work" if idle_ready() else "waiting for owner inactivity")
        lines = [
            f"Programme: {data['state'].upper()}",
            f"Research readiness: {readiness}",
            f"Public research attempts today: {data['daily_attempts']}/{data['daily_limit']}",
            f"Minimum delay between attempts: {data['interval_seconds']//60} minutes",
            f"Saved source cycles: {data['cursor']} (not verified discoveries)",
            f"Current focus: {data['domain']}",
            f"Review objective: {data['review_milestone']}",
            f"Current mission: #{current['id']} — {current['state']}" if current else "Current mission: none",
            f"Last mission: #{last['id']} — {last['state']}" if last else "Last mission: none",
            f"Next attempt no earlier than: {datetime.fromtimestamp(data['next_due'], timezone.utc).isoformat(timespec='minutes')}" if data["next_due"] else "Next attempt: when eligible",
            f"Last error: {(current or {}).get('last_error') or data['last_error'] or 'none'}",
            "",
            "Research programme: " + " → ".join(t[0] for t in TRACKS),
            "",
            "Owner questions and evidence-review proposals appear in Apollo Initiative Director.",
            "Source receipts and reports appear in Learning Missions. No model training is claimed.",
        ]
        value = "\n".join(lines)
        if status.toPlainText() != value:
            status.setPlainText(value)
        phase = data["state"]
        stopping = bool(current and current["state"] == "STOP_REQUESTED")
        buttons["enable"].setEnabled(phase in ("disabled", "stopped") and consent.isChecked() and not stopping)
        buttons["resume"].setEnabled(phase in ("paused", "blocked") and consent.isChecked() and not stopping)
        buttons["pause"].setEnabled(phase == "active")
        buttons["stop"].setEnabled(phase in ("active", "paused", "blocked"))
    def change(action):
        try:
            service.store.odyssey_control(action, web_allowed=consent.isChecked(), owner_confirmed=True)
            consent.setChecked(False)
            refresh()
        except Exception as exc:
            QMessageBox.warning(dlg, "Project Odyssey", str(exc))
    for action, button in buttons.items():
        button.clicked.connect(lambda checked=False, a=action: change(a))
    consent.toggled.connect(refresh)
    timer = QTimer(dlg)
    timer.setInterval(2000)
    timer.timeout.connect(refresh)
    timer.start()
    refresh()
    try:
        dlg.exec()
    finally:
        timer.stop()
        dlg.deleteLater()
