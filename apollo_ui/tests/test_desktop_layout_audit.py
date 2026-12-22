"""Real offscreen Qt smoke tests for the Apollo shell and installed module UIs.

This intentionally creates a fresh source-only installation, with no private
runtime data, no real Ollama/GPU, network blocked, and no external tool actions.
It checks initial screen construction and tab layout, not every interaction.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import importlib.util
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import Qt, QThread, QThreadPool
    from PySide6.QtWidgets import (QApplication, QWidget, QPushButton, QCheckBox,
                                 QTabWidget, QScrollArea, QLabel, QVBoxLayout)
    from PySide6.QtTest import QTest
    QT_AVAILABLE = True
except ImportError:
    QT_AVAILABLE = False

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(QT_AVAILABLE, "Qt desktop dependencies required")
class ProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_background_probe_does_not_block_and_is_single_flight(self):
        from apollo_ui_probe import UiProbe
        probe = UiProbe()
        release = threading.Event()
        received = []
        probe.result.connect(lambda key, value, error: received.append(
            (key, value, error, QThread.currentThread() == self.app.thread())))
        def work():
            release.wait(2)
            return 42
        try:
            start = time.monotonic()
            self.assertTrue(probe.start("first", work))
            self.assertFalse(probe.start("duplicate", work))
            self.assertLess(time.monotonic() - start, .5)
            QTest.qWait(30)
            self.assertEqual(received, [])
            release.set()
            deadline = time.monotonic() + 3
            while not received and time.monotonic() < deadline:
                QTest.qWait(15)
            self.assertEqual(received, [("first", 42, None, True)])
            self.assertFalse(probe.running)
        finally:
            release.set()
            probe.stop()
            QThreadPool.globalInstance().waitForDone(3000)

    def test_module_ui_snapshot_never_waits_for_a_running_tool(self):
        from module_manager import ModuleManager
        manager = ModuleManager.__new__(ModuleManager)
        manager._lock = threading.RLock()
        instance = object()
        manager._loaded = {"voice": {"enabled": True, "instance": instance}}
        held = threading.Event()
        release = threading.Event()
        def busy_tool():
            with manager._lock:
                held.set()
                release.wait(2)
        thread = threading.Thread(target=busy_tool)
        thread.start()
        try:
            self.assertTrue(held.wait(1))
            start = time.monotonic()
            self.assertIsNone(manager.try_ui_records("voice"))
            self.assertLess(time.monotonic() - start, .5)
        finally:
            release.set()
            thread.join(3)
        self.assertIs(manager.try_ui_records("voice")["voice"]["instance"], instance)

    def test_display_timer_stops_when_page_hidden(self):
        from apollo_ui_probe import VisiblePoll
        widget = QWidget()
        count = []
        poll = VisiblePoll(widget, 20, lambda: count.append(1))
        self.assertFalse(poll.timer.isActive())
        widget.show()
        QTest.qWait(80)
        self.assertTrue(poll.timer.isActive())
        self.assertGreater(len(count), 0)
        widget.hide()
        QTest.qWait(30)
        self.assertFalse(poll.timer.isActive())
        before = len(count)
        QTest.qWait(80)
        self.assertEqual(before, len(count))
        widget.close()


@unittest.skipUnless(QT_AVAILABLE, "Qt desktop dependencies required")
class DesktopLayoutTests(unittest.TestCase):
    def test_core_and_module_pages_at_compact_and_standard_sizes(self):
        app = QApplication.instance() or QApplication([])
        app.setStyle("Fusion")
        # Copy only the reviewed source tree. Explicitly exclude all runtime state
        # from the original installation, even if legacy files are Git-tracked.
        with tempfile.TemporaryDirectory(prefix="apollo-desktop-audit-", ignore_cleanup_errors=True) as tmp:
            source = Path(tmp) / "apollo_ui"
            shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns(
                "storage", "Audio", "workspace", "models", "data", "__pycache__",
                ".venv", "venv", ".git", ".pytest_cache", "*.db", "*.sqlite*",
                "*.log", "*.wav", "*.mp3", "*.pth", "*.safetensors", "ui_state.json",
                "modules_state.json",
            ))
            spec = importlib.util.spec_from_file_location("apollo_desktop_audit_main", source / "main.py")
            main = importlib.util.module_from_spec(spec)
            win = None
            from ollama_client import OllamaClient
            with patch.object(OllamaClient, "models", return_value=[]), \
                    patch.object(OllamaClient, "is_running", return_value=False), \
                    patch.object(socket.socket, "connect", side_effect=OSError("Offline UI audit")), \
                    patch.dict(os.environ, {"APOLLO_SAFE_MODE": "0"}):
                spec.loader.exec_module(main)
                try:
                    win = main.ApolloWindow()
                    for name in ("core_activity_timer", "gpu_timer", "automation_timer",
                                 "learning_timer", "background_intelligence_timer", "timer",
                                 "status_timer", "system_jobs_timer"):
                        getattr(win, name).stop()
                    win.show()
                    pages = []
                    issues = []
                    tabs_checked = set()

                    def verify(page, label):
                        app.processEvents()
                        for control in page.findChildren(QWidget):
                            if not control.isVisible() or not control.isVisibleTo(page):
                                continue
                            if not isinstance(control, (QPushButton, QCheckBox, QLabel)):
                                continue
                            if isinstance(control, QLabel):
                                pixmap = control.pixmap()
                                if (control.wordWrap() or control.textFormat() == Qt.RichText
                                        or (pixmap is not None and not pixmap.isNull())):
                                    continue
                            text = control.text()
                            if not text or len(text) > 400:
                                continue
                            hint = control.minimumSizeHint()
                            # Fixed-size icons intentionally use their explicit geometry.
                            width = min(hint.width(), control.maximumWidth())
                            height = min(hint.height(), control.maximumHeight())
                            if control.width() + 4 < width or control.height() + 4 < height:
                                issues.append(f"{label}: {text[:70]} "
                                              f"{control.width()}x{control.height()} < {width}x{height}")

                    def visit_tabs(page, label):
                        visited = set()
                        def visit():
                            verify(page, label)
                            for tab in page.findChildren(QTabWidget):
                                if not tab.isVisible() or id(tab) in visited:
                                    continue
                                visited.add(id(tab))
                                original = tab.currentIndex()
                                for index in range(tab.count()):
                                    tab.setCurrentIndex(index)
                                    app.processEvents()
                                    tabs_checked.add((label, tab.tabText(index)))
                                    visit()
                                if original >= 0:
                                    tab.setCurrentIndex(original)
                        visit()

                    # Test the actual sidebar, including wrapped custom labels,
                    # 180px preference, and icon-only mode, not just page contents.
                    from apollo_sidebar_button import SidebarButton
                    old = win.sidebar_state.state()
                    win.resize(1366, 768)
                    for sidebar_width, collapsed in ((180, False), (220, False), (300, False), (180, True)):
                        win.sidebar_state.apply(old["order"], old["hidden"],
                            {"Gateway": "Advanced intelligence specialist gateway"},
                            width=sidebar_width, collapsed=collapsed)
                        win._refresh_sidebar()
                        app.processEvents()
                        verify(win.sidebar_frame, f"sidebar {sidebar_width} / {collapsed}")
                        for button in win.sidebar_frame.findChildren(SidebarButton):
                            if not button.isVisible() or collapsed:
                                continue
                            width = button.width() - 2 * button.PAD - button.ICON_WIDTH
                            layout, text_height = button.text_layout(width)
                            self.assertLessEqual(text_height, button.height() - 8,
                                                 f"Sidebar text clipped: {button._title}")
                    win.sidebar_state.apply(old["order"], old["hidden"],
                        {"Gateway": old["labels"].get("Gateway", "")},
                        width=old["width"], collapsed=old["collapsed"])
                    win._refresh_sidebar()

                    for width, height in ((1366, 768), (900, 600)):
                        win.resize(width, height)
                        app.processEvents()
                        for key, page in list(win.pages.items()):
                            if key.startswith("module::"):
                                continue
                            win.switch_page(key)
                            if key == "Chat":
                                # Let the core's finite entry animation finish.
                                QTest.qWait(550)
                            visit_tabs(page, f"{key} {width}x{height}")
                            if key in {"Chat", "Speak"} and width == 1366:
                                self.assertEqual(page.verticalScrollBar().maximum(), 0,
                                                 f"{key} composer should fit at normal laptop resolution")
                        self.assertEqual((win.width(), win.height()), (width, height))

                    # Exercise the production launch route, not just individual widgets.
                    available = win.module_manager.ui_modules()
                    self.assertTrue(available)
                    module_id = available[0]["id"]
                    app_key = "module::" + module_id
                    win.switch_page("Apps")
                    self.assertIs(win.stack.currentWidget(), win.desktop_page)
                    self.assertFalse(win.sidebar_frame.isVisible())
                    win.open_module_app(module_id, exact=True)
                    opened = win.pages[app_key]
                    self.assertIs(win.stack.currentWidget(), opened)
                    self.assertIn(app_key, win.desktop_taskbar.keys())
                    win.switch_page("Apps")
                    win.open_module_app(module_id, exact=True)
                    self.assertIs(win.stack.currentWidget(), opened)
                    win._close_desktop_view(app_key)
                    self.assertEqual(win._current_page_key(), "Apps")
                    self.assertNotIn(app_key, win.desktop_taskbar.keys())
                    self.assertIs(win.dynamic_module_pages[module_id], opened)
                    win.rebuild_module_ui()
                    self.assertNotIn(app_key, win.pages)

                    # Build every installed UI-capable module in the actual host,
                    # exercising nested tabs as well as the default surface.
                    win.resize(900, 600)
                    for info in win.module_manager.ui_modules():
                        key = info["id"]
                        page = win._build_module_page_widget(info)
                        if not isinstance(page, QScrollArea):
                            issues.append(f"{key}: UI did not build")
                            if page is not None:
                                page.deleteLater()
                            continue
                        pages.append(key)
                        win.stack.addWidget(page)
                        win.stack.setCurrentWidget(page)
                        visit_tabs(page, key)
                        win.stack.removeWidget(page)
                        page.deleteLater()
                        app.processEvents()
                    self.assertGreaterEqual(len(pages), 40)
                    self.assertGreaterEqual(len(tabs_checked), 30)
                    self.assertFalse(issues, "\n".join(issues))
                    print(f"Desktop audit: {len(pages)} module UIs, {len(tabs_checked)} tab cases, 12 core pages at two sizes")
                finally:
                    if win is not None:
                        win.close()
                        # The application-wide theme filter belongs to this fixture;
                        # release it before other tests create independent windows.
                        app.removeEventFilter(win.theme_controller)
                        win.theme_controller._timer.stop()
                        win.deleteLater()
                        app.processEvents()
                    QThreadPool.globalInstance().waitForDone(5000)


if __name__ == "__main__":
    unittest.main()
