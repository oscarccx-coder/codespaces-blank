"""Qt Update Centre integration: click real button and run Git against local remote.

Offline Qt/Git test on Windows and Linux. No owner installation is changed.
"""
from __future__ import annotations

import os
import importlib.util
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(shutil.which("git") and importlib.util.find_spec("PySide6"), "Qt and Git required")
class UpdateCentreButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_git_update_button_fast_forwards_disposable_checkout(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QPushButton, QMessageBox, QLabel
        from modules.update_manager.module import Module
        from tests.test_git_updater_windows import WindowsMainGitUpdateTests

        # The shared fixture creates two throwaway local Git clones and a
        # bare remote, all under a path containing spaces and parentheses.
        fixture = WindowsMainGitUpdateTests("test_real_local_origin_fast_forward_from_numbered_setup")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture._make_remote_update()
        base = fixture.install / "apollo_ui"
        self.assertEqual((fixture.install / "README.md").read_text(), "version one\n")

        module = Module({"base_dir": base})
        panel = module.build_ui()
        self.addCleanup(panel.close)
        buttons = {button.text(): button for button in panel.findChildren(QPushButton)}
        self.assertIn("Update from Git (main)", buttons)
        self.assertIn("Update & restart (Git main)", buttons)
        qprocesses = panel.findChildren(QProcess)
        self.assertEqual(len(qprocesses), 1)
        qprocess = qprocesses[0]

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as approved, patch.object(QMessageBox, "warning") as warned:
            buttons["Update & restart (Git main)"].click()
            deadline = time.monotonic() + 20
            observed_running = False
            while time.monotonic() < deadline:
                self.app.processEvents()
                if qprocess.state() != QProcess.ProcessState.NotRunning:
                    observed_running = True
                # Git may briefly unlink README while replacing it on Windows.
                # Read its final identity only after the child has finished.
                if qprocess.state() == QProcess.ProcessState.NotRunning and approved.call_count == 1:
                    break
                time.sleep(0.03)
            self.app.processEvents()
            from PySide6.QtWidgets import QPlainTextEdit
            trace = "\n".join(
                editor.toPlainText()[-2200:] for editor in panel.findChildren(QPlainTextEdit)
            )
            trace += "\n" + "\n".join(
                label.text() for label in panel.findChildren(QLabel)
            )
            trace += "\nQProcess: " + qprocess.errorString()
            self.assertEqual(qprocess.state(), QProcess.ProcessState.NotRunning, trace)
            self.assertEqual((fixture.install / "README.md").read_text(), "version two\n", trace)
            self.assertEqual(approved.call_count, 1)
            self.assertIn("SHA256-verified private backup", approved.call_args_list[0].args[2])
            backups = fixture.install.parent / "Apollo-Private-Backups"
            self.assertTrue(backups.is_dir(), "Git update must create an external backup")
            self.assertTrue(list(backups.glob("apollo-*/apollo-backup-manifest.json")))
            warned.assert_not_called()
            self.assertTrue(observed_running or (fixture.install / "README.md").read_text() == "version two\n")

        output = "\n".join(label.text() for label in panel.findChildren(QLabel))
        self.assertIn("Restart required", output)
        from PySide6.QtWidgets import QProgressBar
        bar = panel.findChild(QProgressBar, "updateProgressBar")
        self.assertEqual(bar.maximum(), 6)
        self.assertEqual(bar.value(), 6)
        self.assertIn("restart required", bar.format())
        # Check again: code 0 without an actual commit advance is not an install.
        buttons["Check Git main"].click()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and qprocess.state() != QProcess.NotRunning:
            self.app.processEvents()
            time.sleep(.03)
        self.app.processEvents()
        self.assertIn("already up to date", panel.findChild(QLabel, "updateActivity").text())


    def test_update_restarts_after_one_confirmation_and_waits_for_close(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QPushButton, QMessageBox, QLabel
        from tests.test_git_updater_windows import WindowsMainGitUpdateTests
        from modules.update_manager.module import Module
        fixture = WindowsMainGitUpdateTests("test_real_local_origin_fast_forward_from_numbered_setup")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture._make_remote_update()
        host = Mock(pages={}, chat_workspace=None, _git_update_running=False,
                    _running_git_commit=fixture._git("-C", str(fixture.install), "rev-parse", "HEAD").stdout.strip())
        host.close.return_value = False  # Simulate a graceful close veto.
        base = fixture.install / "apollo_ui"
        panel = Module({"base_dir": base}).build_ui(ui_context={"apollo_window": host})
        self.addCleanup(panel.close)
        button = panel.findChild(QPushButton, "primaryAction")
        process = panel.findChild(QProcess)
        helper = Mock()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as approved, \
             patch("apollo_git_restart.schedule_restart", return_value=helper) as launch:
            button.click()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not helper.terminate.called:
                self.app.processEvents()
                time.sleep(.03)
            self.app.processEvents()
            self.assertEqual(process.state(), QProcess.NotRunning)
            self.assertEqual((fixture.install / "README.md").read_text(), "version two\n")
            self.assertEqual(approved.call_count, 1)
            latest = fixture._git("-C", str(fixture.install), "rev-parse", "HEAD").stdout.strip()
            launch.assert_called_once_with(base.resolve(), latest)
            host.close.assert_called_once()
            helper.terminate.assert_called_once()
            self.assertIn("Restart required", panel.findChild(QLabel, "updateActivity").text())
            self.assertFalse(host._git_update_running)
            # Retry now that the host can close; no second Git merge is run.
            host.close.return_value = True
            panel.findChild(QPushButton, "gitRestartNow").click()
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(host.close.call_count, 2)

    def test_backup_ui_controls_are_visible_and_not_model_callable(self):
        from PySide6.QtWidgets import QPushButton
        from modules.update_manager.module import Module
        with tempfile.TemporaryDirectory(prefix="Apollo backup UI ") as location:
            base = Path(location) / "apollo_ui"
            base.mkdir()
            module = Module({"base_dir": base})
            panel = module.build_ui()
            try:
                preview = panel.findChild(QPushButton, "gitBackupPreview")
                restore = panel.findChild(QPushButton, "gitRestoreMissing")
                self.assertIsNotNone(preview)
                self.assertIsNotNone(restore)
                self.assertEqual(preview.text(), "Preview backup and recovery blockers")
                names = {entry["name"] for entry in module.tools()}
                self.assertFalse(any("backup" in name or "restore" in name for name in names))
            finally:
                panel.close()

    def test_github_pat_input_is_masked_and_owner_only(self):
        from PySide6.QtWidgets import QLineEdit
        from modules.update_manager.module import Module
        with tempfile.TemporaryDirectory(prefix="Apollo GitHub vault UI ") as location:
            base = Path(location) / "apollo_ui"
            base.mkdir()
            app = Module({"base_dir": base})
            panel = app.build_ui()
            try:
                field = panel.findChild(QLineEdit, "githubTokenInput")
                self.assertIsNotNone(field)
                self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
                self.assertFalse(field.text())
                self.assertFalse(any(
                    "token" in tool["name"].casefold() or
                    "credential" in tool["name"].casefold()
                    for tool in app.tools()))
            finally:
                panel.close()

    def test_zip_install_offers_bootstrap_and_requires_approval(self):
        from PySide6.QtWidgets import QPushButton, QMessageBox
        from modules.update_manager.module import Module
        with tempfile.TemporaryDirectory(prefix="Apollo original ZIP ") as location:
            root = Path(location)
            base = root / "Old Apollo" / "apollo_ui"
            base.mkdir(parents=True)
            (base / "main.py").write_text("# old install\n", encoding="utf-8")
            (base / "storage").mkdir()
            (base / "storage" / "memory.txt").write_text("preserved", encoding="utf-8")
            (base / "Setup").mkdir()
            (base / "Setup" / "21_INSTALL_GIT_SOURCE.bat").write_text("@echo off\n")
            page = Module({"base_dir": base}).build_ui()
            try:
                buttons = {button.text(): button for button in page.findChildren(QPushButton)}
                self.assertIn("Install Git source (no release)", buttons)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
                    buttons["Install Git source (no release)"].click()
                self.assertEqual(question.call_count, 1)
                self.assertFalse((root / "Apollo-Git").exists())
                self.assertEqual(
                    (base / "storage" / "memory.txt").read_text(encoding="utf-8"),
                    "preserved"
                )
            finally:
                page.close()


if __name__ == "__main__":
    unittest.main()
