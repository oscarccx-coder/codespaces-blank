"""Real Qt widgets for three Apollo mission apps on offscreen Windows CI."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtWidgets import QApplication,QPushButton,QLineEdit,QCheckBox,QPlainTextEdit,QMessageBox,QComboBox
from apollo_learning_missions import shared_service
from apollo_learning_mission_ui import mission_view


class LearningMissionsQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service=shared_service(self.temp.name,validation=True)
        self.addCleanup(self.cleanup_service)

    def cleanup_service(self):
        self.service.shutdown()
        self.service.store.close()
        if self.service._temp:
            self.service._temp.cleanup()

    def make_view(self, **kwargs):
        window=mission_view(self.service,**kwargs)
        # These standalone test pages have timer/slot closures. Destroy their
        # native widgets before QApplication and the service are torn down.
        import shiboken6
        self.addCleanup(lambda: shiboken6.delete(window))
        return window


    def test_odyssey_dialog_controls_require_consent_and_persist(self):
        from PySide6.QtWidgets import QDialog
        from apollo_odyssey_ui import show_odyssey
        def interact(dialog):
            consent=dialog.findChild(QCheckBox,"odyssey_web_consent")
            enable=dialog.findChild(QPushButton,"odyssey_enable")
            pause=dialog.findChild(QPushButton,"odyssey_pause")
            resume=dialog.findChild(QPushButton,"odyssey_resume")
            stop=dialog.findChild(QPushButton,"odyssey_stop")
            self.assertFalse(enable.isEnabled())
            consent.setChecked(True)
            self.assertTrue(enable.isEnabled())
            enable.click()
            self.assertEqual(self.service.store.odyssey_status()["state"],"active")
            pause.click()
            self.assertEqual(self.service.store.odyssey_status()["state"],"paused")
            self.assertFalse(resume.isEnabled())
            consent.setChecked(True)
            resume.click()
            self.assertEqual(self.service.store.odyssey_status()["state"],"active")
            stop.click()
            self.assertEqual(self.service.store.odyssey_status()["state"],"stopped")
            self.assertFalse(consent.isChecked())
            return 0
        with patch.object(QDialog,"exec",interact):
            show_odyssey(self.service)

    def test_learning_window_click_creates_real_mission_and_stop(self):
        window=self.make_view(kind="learning")
        buttons=window.findChildren(QPushButton)
        create=next(b for b in buttons if b.text()=="Authorise and start learning mission")
        name=next(w for w in window.findChildren(QLineEdit))
        goals=next(w for w in window.findChildren(QPlainTextEdit) if not w.isReadOnly())
        consent=next(w for w in window.findChildren(QCheckBox))
        name.setText("Reasoning model research")
        goals.setPlainText("Study evaluation methodologies for local LLMs")
        with patch.object(QMessageBox,"warning",return_value=QMessageBox.Ok):
            create.click()
        self.assertEqual(self.service.store.list(),[])
        consent.setChecked(True)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            create.click()
        item=self.service.store.list()[0]
        self.assertEqual(item["state"],"RUNNING")
        stop=next(b for b in buttons if b.text()=="Stop and finish report")
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            stop.click()
        self.assertEqual(self.service.store.status(item["id"])["state"],"STOP_REQUESTED")
        self.service.store.finalize_stops()
        self.assertEqual(self.service.store.status(item["id"])["state"],"STOPPED")
        window.close()

    def test_idle_self_study_button_creates_persisted_default_topic(self):
        window=self.make_view(kind="learning")
        next(w for w in window.findChildren(QCheckBox) if "authorise public" in w.text()).setChecked(True)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            next(b for b in window.findChildren(QPushButton) if b.text()=="Start idle self-study").click()
        mission=self.service.store.list()[0]
        self.assertEqual(mission["idle_only"],1)
        self.assertEqual(mission["practice"],1)
        self.assertEqual(mission["mode"],"until_stop")
        self.assertIn("local AI memory",mission["goal"])
        window.close()

    def test_control_and_library_inspect_same_actual_state(self):
        mid=self.service.begin("Independent research review",
                               "Compare memory evidence storage strategies",
                               mode="fixed",steps=2,web_allowed=True,
                               interval_seconds=120,owner_confirmed=True)["id"]
        control=self.make_view(kind="control")
        library=self.make_view(kind="library")
        self.assertTrue(any(str(mid) in b.item(i).text()
                            for b in control.findChildren(__import__(
                                "PySide6.QtWidgets",fromlist=["QListWidget"]).QListWidget)
                            for i in range(b.count())))
        self.assertIn("Research Library",
                      " ".join(w.text() for w in library.findChildren(
                          __import__("PySide6.QtWidgets",fromlist=["QLabel"]).QLabel)))
        control.close()
        library.close()

    def test_practice_start_preserves_selected_memory_destination(self):
        class Manager:
            def execute(self, module, action, arguments):
                return [{"id": 42, "kind": "project", "title": "Apollo engineering"}]
        window=self.make_view(kind="learning",manager=Manager())
        window.findChild(QCheckBox,"practice_mode").setChecked(True)
        destination=window.findChild(QComboBox,"practice_destination")
        destination.setCurrentIndex(1)
        window.findChildren(QLineEdit)[0].setText("Retrieval practice")
        next(w for w in window.findChildren(QPlainTextEdit) if not w.isReadOnly()).setPlainText("Research grounded retrieval methods")
        next(w for w in window.findChildren(QCheckBox) if "authorise public" in w.text()).setChecked(True)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            next(b for b in window.findChildren(QPushButton) if b.text()=="Authorise and start learning mission").click()
        saved=self.service.store.list()[0]
        self.assertEqual(saved["practice"],1)
        self.assertEqual(saved["target_node_id"],42)
        window.close()


if __name__=="__main__":
    unittest.main()

