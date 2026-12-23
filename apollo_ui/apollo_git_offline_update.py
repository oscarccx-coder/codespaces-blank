"""Visible, owner-initiated updater which waits for Apollo to shut down.

No Git mutation occurs before the previous Apollo process exits. The existing
guarded Git helper remains responsible for the backup, preflight and merge.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from apollo_git_restart import COMMIT, NOTICE_ENV, local_head
from apollo_update import updater_python


def schedule_offline_update(base: Path, checkout: Path):
    base, checkout = Path(base).resolve(), Path(checkout).resolve()
    script = base / "apollo_git_offline_update.py"
    if not script.is_file() or not (base / "launch_apollo.pyw").is_file():
        raise FileNotFoundError("Apollo's external update window or launcher is missing.")
    if not (checkout / ".git").exists() or base not in (checkout, checkout / "apollo_ui"):
        raise ValueError("Apollo is not in the expected Git checkout.")
    # Confirm the new process has built its progress UI before closing Apollo.
    # Use a unique temporary handshake outside the private snapshot.
    with tempfile.TemporaryDirectory(prefix="apollo-update-ready-") as folder:
        ready = Path(folder) / "ready"
        log_path = Path(tempfile.gettempdir()) / "Apollo_Git_Offline_Update.log"
        with log_path.open("a", encoding="utf-8") as log:
            worker = subprocess.Popen(
                [updater_python(base), "-u", str(script), "--wait-pid", str(os.getpid()),
                 "--root", str(checkout), "--ready-file", str(ready)],
                cwd=str(base), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                               | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)),
                start_new_session=os.name != "nt")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if worker.poll() is not None:
                raise RuntimeError("External updater stopped during startup. See " + str(log_path))
            if ready.is_file():
                return worker
            time.sleep(0.05)
        worker.terminate()
        worker.wait(timeout=5)
        raise RuntimeError("External updater did not become ready. See " + str(log_path))


def verified_outcome(exit_code, normal_exit, lines, actual_head):
    """A zero exit code alone never authorises a successful restart notice."""
    markers = {}
    for line in lines:
        for key in ("HEAD", "TARGET", "INSTALLED HEAD"):
            prefix = "[" + key + "] "
            if line.startswith(prefix):
                markers[key] = line[len(prefix):].strip()
    head, target, installed = (markers.get(key, "") for key in ("HEAD", "TARGET", "INSTALLED HEAD"))
    if exit_code != 0 or not normal_exit:
        return "failed", None
    if not all(COMMIT.fullmatch(value) for value in (head, target)):
        return "unverified", None
    if (any(line.startswith("[UPDATED]") for line in lines)
            and COMMIT.fullmatch(installed) and head != target == installed == actual_head
            and any(line.startswith("[BACKUP VERIFIED]") for line in lines)
            and any(line.startswith("[RESTORE CHECK]") for line in lines)):
        return "updated", installed
    if (head == target == actual_head
            and any(line.startswith("[UP-TO-DATE]") for line in lines)):
        return "current", None
    return "unverified", None


def launch_apollo(base, commit=None):
    base = Path(base).resolve()
    if commit and (not COMMIT.fullmatch(commit) or local_head(base) != commit):
        raise RuntimeError("Installed source has changed again; review the checkout first.")
    python = Path(updater_python(base))
    if os.name == "nt" and python.with_name("pythonw.exe").is_file():
        python = python.with_name("pythonw.exe")
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env.pop(NOTICE_ENV, None)
    if commit:
        env[NOTICE_ENV] = commit
    return subprocess.Popen([str(python), str(base / "launch_apollo.pyw")],
                            cwd=str(base), env=env, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                            start_new_session=os.name != "nt")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--wait-pid", required=True, type=int)
    parser.add_argument("--ready-file", type=Path)
    args = parser.parse_args(argv)
    base = Path(__file__).resolve().parent
    checkout = args.root.resolve()
    if base not in (checkout, checkout / "apollo_ui") or not (checkout / ".git").exists():
        parser.error("Unknown Apollo checkout.")
    if args.wait_pid <= 0 or args.wait_pid == os.getpid():
        parser.error("Invalid previous Apollo PID.")

    import threading
    from apollo_updater import wait_for_pid
    from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import (QApplication, QLabel, QPlainTextEdit, QProgressBar,
                                   QPushButton, QVBoxLayout, QWidget)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Apollo Update")
    app.setStyle("Fusion")

    class Signals(QObject):
        parent_exited = Signal(bool)

    class UpdateWindow(QWidget):
        # Never kill a Git process or abandon a backup partway through.
        def closeEvent(self, event):
            if self.active:
                self.status.setText("Please wait until the update or safety check finishes.")
                event.ignore()
            else:
                event.accept()

    window = UpdateWindow()
    window.active = True
    window.resize(700, 490)
    window.setWindowTitle("Apollo • Source update")
    window.setStyleSheet("""
        QWidget {background:#101c20;color:#d5ebe7;font-size:13px;}
        QLabel {padding:4px;}
        QPlainTextEdit {background:#0a1418;border:1px solid #31544e;border-radius:6px;padding:6px;}
        QProgressBar {border:1px solid #31544e;border-radius:5px;text-align:center;min-height:24px;}
        QProgressBar::chunk {background:#176d60;border-radius:4px;}
        QPushButton {background:#155b51;border:1px solid #3b9988;padding:10px;border-radius:6px;}
        QPushButton:disabled {color:#79938e;background:#162b2a;}
    """)
    layout = QVBoxLayout(window)
    title = QLabel("APOLLO  /  SYSTEM UPDATE")
    title.setStyleSheet("font-size:19px;font-weight:700;")
    layout.addWidget(title)
    window.status = QLabel("Waiting for Apollo to close its databases and background tasks…")
    window.status.setWordWrap(True)
    layout.addWidget(window.status)
    progress = QProgressBar()
    progress.setRange(0, 5)
    progress.setValue(0)
    layout.addWidget(progress)
    output = QPlainTextEdit()
    output.setReadOnly(True)
    output.setMaximumBlockCount(2500)
    layout.addWidget(output, 1)
    note = QLabel("Local diagnostic log: " + str(Path(tempfile.gettempdir()) / "Apollo_Git_Main_Update.log"))
    note.setWordWrap(True)
    layout.addWidget(note)
    start = QPushButton("Start Apollo normally")
    start.setEnabled(False)
    layout.addWidget(start)

    process = QProcess(window)
    process.setProcessChannelMode(QProcess.MergedChannels)
    lines = []
    pending = ""
    installed = None
    signals = Signals()

    def update_line(line):
        lines.append(line)
        if line.startswith("[UPDATE] Fetching"):
            progress.setValue(1)
            window.status.setText("Fetching latest approved source from Git main…")
        elif line.startswith("[BACKUP] Writing"):
            progress.setValue(2)
            window.status.setText("Creating and verifying a private backup…")
        elif line.startswith("[BACKUP PROGRESS]"):
            window.status.setText("Backing up private files: " + line.removeprefix("[BACKUP PROGRESS] "))
        elif line.startswith("[UPDATE] Fast-forwarding"):
            progress.setValue(3)
            window.status.setText("Installing Apollo source…")
        elif line.startswith("[RESTORE"):
            progress.setValue(4)
            window.status.setText("Checking and recovering missing private files…")

    def read_output(final=False):
        nonlocal pending
        chunk = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if chunk:
            output.moveCursor(QTextCursor.End)
            output.insertPlainText(chunk.replace("\r", "\n"))
            output.moveCursor(QTextCursor.End)
        rows = (pending + chunk.replace("\r", "\n")).split("\n")
        pending = "" if final else rows.pop()
        for line in rows:
            update_line(line)

    def relaunch():
        try:
            launch_apollo(base, installed)
            window.active = False
            window.close()
        except (OSError, RuntimeError, ValueError) as exc:
            window.active = False
            start.setEnabled(True)
            window.status.setText("Could not restart Apollo: " + str(exc))

    def finished(code, status):
        nonlocal installed
        read_output(final=True)
        window.active = False
        outcome, installed = verified_outcome(code, status == QProcess.NormalExit,
                                              lines, local_head(checkout))
        if outcome in ("current", "updated"):
            window.active = True
            progress.setValue(5)
            window.status.setText("Update verified. Restarting Apollo…" if installed else
                                  "Apollo is already up to date. Reopening Apollo…")
            QTimer.singleShot(1000, relaunch)
        else:
            progress.setFormat("Stopped — review details")
            cause = next((line for line in reversed(lines) if line.startswith("[ERROR]")),
                         next((line for line in reversed(lines) if line.startswith("[STOPPED]")),
                              "No verified update outcome was received."))
            window.status.setText("Update not confirmed (exit " + str(code) + "). " + cause)
            start.setEnabled(True)

    def failed_to_start(error):
        if error == QProcess.FailedToStart:
            window.active = False
            window.status.setText("Could not start the Git updater: " + process.errorString())
            start.setEnabled(True)

    def parent_exited(ok):
        if not ok:
            window.active = False
            window.status.setText("Apollo is still running. No update was attempted. Close other Apollo windows and try again.")
            # Do not launch a duplicate instance while the original is alive.
            return
        window.status.setText("Apollo closed. Checking source and backup safety…")
        process.setWorkingDirectory(str(checkout))
        process.setProgram(updater_python(base))
        env = QProcessEnvironment.systemEnvironment()
        for k, v in (("GIT_TERMINAL_PROMPT", "0"), ("GCM_INTERACTIVE", "Never"),
                     ("PYTHONUNBUFFERED", "1"), ("PYTHONIOENCODING", "utf-8:backslashreplace")):
            env.insert(k, v)
        process.setProcessEnvironment(env)
        process.setArguments(["-u", str(base / "apollo_git_source_update.py"), "--root",
                              str(checkout), "--repair-recovery", "--no-pause"])
        process.start()

    process.readyReadStandardOutput.connect(read_output)
    process.finished.connect(finished)
    process.errorOccurred.connect(failed_to_start)
    start.clicked.connect(relaunch)
    signals.parent_exited.connect(parent_exited)
    window.show()
    if args.ready_file:
        args.ready_file.touch(exist_ok=False)
    threading.Thread(target=lambda: signals.parent_exited.emit(wait_for_pid(args.wait_pid, timeout=120)),
                     daemon=True).start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
