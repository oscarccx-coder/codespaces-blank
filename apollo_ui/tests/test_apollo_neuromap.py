"""NeuroMap clean-public-source and optional embedded WebEngine smoke tests."""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QFileDialog

from apollo_module_catalog import group_for
from apollo_neuromap_ui import allowed_local, external_url_allowed, build_neuromap, _PROFILES

BASE = Path(__file__).resolve().parents[1]
SOURCE = BASE / "modules" / "neuromap" / "neuromap.html"


class NeuroMapContractTests(unittest.TestCase):
    def test_manifest_and_no_model_tools_or_seeded_progress(self):
        folder = SOURCE.parent
        manifest = json.loads((folder / "manifest.json").read_text())
        self.assertEqual(manifest["id"], "neuromap")
        self.assertTrue(manifest["ui"]["enabled"])
        self.assertEqual(group_for("neuromap"), "Memory & Learning")
        spec = importlib.util.spec_from_file_location("neuromap_test_module", folder / "module.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        instance = module.Module({"base_dir": str(BASE)})
        self.assertEqual(instance.tools(), [])
        self.assertIn("clean public profile", instance.self_test())
        with self.assertRaises(KeyError):
            instance.run("import_profile", {})

    def test_embedded_url_allowlist(self):
        self.assertTrue(allowed_local(QUrl.fromLocalFile(str(SOURCE)), SOURCE))
        self.assertFalse(allowed_local(QUrl.fromLocalFile(str(BASE / "settings.json")), SOURCE))
        self.assertFalse(allowed_local(QUrl("https://example.org"), SOURCE))
        for url in ("http://example.org", "https://user:pass@example.org", "file:///etc/passwd",
                    "javascript:alert(1)", "data:text/html,hello"):
            self.assertFalse(external_url_allowed(QUrl(url)), url)
        self.assertTrue(external_url_allowed(QUrl("https://example.org/docs")))


@unittest.skipUnless(os.environ.get("APOLLO_TEST_WEBENGINE") == "1",
                     "Opt-in GUI smoke test: APOLLO_TEST_WEBENGINE=1")
class NeuroMapWebTests(unittest.TestCase):
    def test_atlas_profile_lesson_memory_and_json_export(self):
        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView
        except ImportError:
            self.skipTest("Qt WebEngine unavailable")
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            base = Path(directory)
            source = base / "neuromap.html"
            shutil.copy2(SOURCE, source)
            root = build_neuromap(base, source)
            view = root.findChild(QWebEngineView)
            self.assertIsNotNone(view)

            def wait_for_load(action):
                loop = QEventLoop()
                result = []
                def done(ok):
                    result.append(ok)
                    loop.quit()
                view.loadFinished.connect(done)
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(loop.quit)
                timer.start(15000)
                action()
                loop.exec()
                timer.stop()
                view.loadFinished.disconnect(done)
                self.assertEqual(result, [True])

            def js(code):
                loop = QEventLoop()
                result = []
                def done(value):
                    result.append(value)
                    loop.quit()
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(loop.quit)
                timer.start(5000)
                view.page().runJavaScript(code, done)
                loop.exec()
                timer.stop()
                self.assertEqual(len(result), 1, code)
                return result[0]

            try:
                wait_for_load(lambda: (root.resize(1000, 750), root.show()))
                self.assertEqual(js("document.title"), "ZSS NeuroMap")
                self.assertEqual(js("hitNodes.length"), 9)
                self.assertEqual(js("AREAS.length"), 6)
                self.assertEqual(js("new Set(AREAS.map(a=>a.color)).size"), 6)
                self.assertEqual(js("state.history.length"), 0)
                self.assertEqual(js("state.memory.length"), 0)
                self.assertEqual(js("selectArea('Electronics');areaTopics(selectedArea).length"), 4)
                self.assertEqual(js("selectedArea"), "Electronics")
                record = '{"history":[{"id":"e1","ok":true,"at":1234,"note":"Test"}],"notes":{},"memory":[]}'
                for _ in range(2):
                    self.assertEqual(js(f"mergeNeuroMapProfile({record}).history"), 1)
                self.assertTrue(js("try{mergeNeuroMapProfile({});false}catch(e){true}"))
                self.assertEqual(js("go('Lessons','e1');start();answer(0);state.history.length"), 2)
                self.assertEqual(js("go('Memory training');beginMemory('reverse');"
                                    "recallMemory();document.getElementById('recall').value=memoryRound.answers.join(' ');"
                                    "scoreMemory();state.memory.length"), 1)
                wait_for_load(view.reload)
                self.assertEqual(js("state.history.length"), 2)
                self.assertEqual(js("state.memory.length"), 1)
                target = base / "profile.json"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "JSON")):
                    js("exportData();true")
                    from PySide6.QtTest import QTest
                    for _ in range(100):
                        QTest.qWait(50)
                        if target.exists() and target.stat().st_size:
                            break
                exported = json.loads(target.read_text())
                self.assertEqual(len(exported["history"]), 2)
                self.assertEqual(len(exported["memory"]), 1)
            finally:
                root.close()
                root.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                profile, _ = _PROFILES.pop(str(base.resolve()))
                profile.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
