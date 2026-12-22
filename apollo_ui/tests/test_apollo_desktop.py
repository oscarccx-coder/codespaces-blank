"""Native Qt shell tests; no Ollama, network or real module tools."""
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QStackedWidget, QLineEdit, QVBoxLayout
from apollo_desktop import DesktopPage, DesktopTaskbar, DESKTOP_STYLE, desktop_entries, matching_entries
from apollo_module_catalog import main_app_for

CATALOG = [
    {"kind": "module", "module_id": "project_studio", "title": "Project Studio",
     "description": "Build and review projects", "available": True},
    {"kind": "module", "module_id": "learning_missions", "title": "Autonomous Learning Missions",
     "description": "Research questions and evidence", "available": True},
    {"kind": "module", "module_id": "memory_bank", "title": "Memory Bank",
     "description": "Memory", "available": False},
    {"kind": "core", "target": "Coding", "title": "Workshop", "description": "Code", "available": True},
]


def window_method(name, **scope):
    # Same isolated-method approach as the existing Speak tests, so no local
    # databases, GPU probes, real modules or network services are started.
    path = Path(__file__).resolve().parents[1] / "main.py"
    cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
               if isinstance(n, ast.ClassDef) and n.name == "ApolloWindow")
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_catalog_search_and_categories(self):
        rows = desktop_entries(CATALOG)
        self.assertIn("Gateway", [r["key"] for r in rows])
        self.assertIn("Hub", [r["key"] for r in rows])
        self.assertEqual([r["key"] for r in matching_entries(rows, "research evidence")],
                         ["module::learning_missions"])
        self.assertEqual(len(matching_entries(rows, "", "Coding")), 2)
        self.assertEqual(len(matching_entries(rows, "nowhere")), 0)

    def test_launcher_search_open_unavailable_and_pin(self):
        pinned = set()
        page = DesktopPage(pinned.__contains__)
        self.addCleanup(page.close)
        page.set_catalog(CATALOG)
        opened, inspected = [], []
        page.launch_requested.connect(opened.append)
        page.manage_requested.connect(lambda: inspected.append(True))
        page.pin_requested.connect(lambda key: pinned.remove(key) if key in pinned else pinned.add(key))
        page.search.setText("project studio")
        self.assertEqual(page.apps.count(), 1)
        page.apps.setCurrentRow(0)
        page.open_button.click()
        self.assertEqual(opened, ["module::project_studio"])
        page.pin_button.click()
        self.assertIn("module::project_studio", pinned)
        page.search.clear()
        page.category.setCurrentText("Pinned")
        self.assertEqual(page.apps.count(), 1)
        page.apps.setCurrentRow(0)
        page.pin_button.click()
        self.assertEqual(page.apps.count(), 0)
        page.category.setCurrentText("All")
        page.search.setText("memory bank")
        page.apps.setCurrentRow(0)
        self.assertFalse(page.pin_button.isEnabled())
        page.open_button.click()
        self.assertEqual(inspected, [True])
        self.assertEqual(len(opened), 1)

    def test_taskbar_switch_reopen_close_and_overflow(self):
        bar = DesktopTaskbar()
        self.addCleanup(bar.close)
        selected, closed = [], []
        bar.activated.connect(selected.append)
        bar.close_requested.connect(closed.append)
        bar.resize(900, 60)
        bar.show()
        bar.select("Coding", "Workshop")
        bar.select("module::project_studio", "Project Studio")
        bar.select("Coding", "Workshop")
        self.assertEqual(bar.keys(), ["Coding", "module::project_studio"])
        bar.select("Apps", "Desktop")
        index = bar._index("Coding")
        # Previously selected tab can reopen from Desktop (not only on change).
        QTest.mouseClick(bar.tabs, Qt.LeftButton, pos=bar.tabs.tabRect(index).center())
        self.assertEqual(selected[-1], "Coding")
        bar.select("Coding", "Workshop")
        bar.tabs.tabCloseRequested.emit(index)
        self.assertEqual(closed, ["Coding"])
        bar.forget("Coding")
        self.assertEqual(bar.keys(), ["module::project_studio"])
        for i in range(25):
            bar.select(f"module::{i}", "A long application title " + str(i))
        self.app.processEvents()
        self.assertLessEqual(bar.minimumSizeHint().width(), 900)
        self.assertTrue(bar.tabs.usesScrollButtons())

    def test_layout_at_minimum_and_normal_window_size(self):
        host = QWidget()
        self.addCleanup(host.close)
        layout = QVBoxLayout(host)
        desktop = DesktopPage(lambda _: False)
        bar = DesktopTaskbar()
        layout.addWidget(desktop, 1)
        layout.addWidget(bar)
        host.setStyleSheet(DESKTOP_STYLE)
        desktop.set_catalog(CATALOG)
        for w, h in ((900, 600), (1366, 768)):
            host.resize(w, h)
            host.show()
            self.app.processEvents()
            self.assertEqual((host.width(), host.height()), (w, h))
            for mode in ("Icons", "List"):
                desktop.view_mode.setCurrentText(mode)
                self.app.processEvents()
                self.assertFalse(host.grab().isNull())
                self.assertGreater(desktop.apps.viewport().height(), 50)
                for control in (desktop.search, desktop.category, desktop.open_button,
                                desktop.pin_button, desktop.manage_button):
                    self.assertGreaterEqual(control.width()+4, control.minimumSizeHint().width())

    def test_module_is_lazy_cached_and_uses_main_stack(self):
        stack = QStackedWidget()
        self.addCleanup(stack.close)
        built = []
        def build(info):
            built.append(info["id"])
            page = QWidget()
            page.draft = QLineEdit(page)
            return page
        record = {"enabled": True, "instance": object(), "manifest": {"name": "Project Studio"}}
        manager = Mock()
        manager.get_module.return_value = record
        manager.module_has_ui.return_value = True
        host = SimpleNamespace(module_manager=manager, dynamic_module_pages={}, pages={},
                               sidebar_default_labels={}, stack=stack,
                               _build_module_page_widget=build, switch_page=Mock())
        launch = window_method("open_module_app", main_app_for=main_app_for)
        launch(host, "project_studio", exact=True)
        page = host.pages["module::project_studio"]
        page.draft.setText("Retain this draft")
        launch(host, "project_studio", exact=True)
        self.assertEqual(built, ["project_studio"])
        self.assertIs(host.pages["module::project_studio"], page)
        self.assertEqual(page.draft.text(), "Retain this draft")
        self.assertEqual(stack.count(), 1)
        host.switch_page.assert_called_with("module::project_studio")

    def test_legacy_settings_app_restores_to_full_width(self):
        manager = Mock()
        manager.get_module.return_value = {"enabled": True, "instance": object()}
        host = SimpleNamespace(ui_state={"version": 1, "current_page": "Settings", "settings_tab": 2,
                                        "current_app_open": True, "current_app_module": "project_studio"},
                               module_manager=manager, switch_page=Mock(), open_module_app=Mock())
        window_method("_restore_ui_state")(host)
        host.switch_page.assert_called_once_with("Apps")
        host.open_module_app.assert_called_once_with("project_studio", exact=True)


if __name__ == "__main__":
    unittest.main()
