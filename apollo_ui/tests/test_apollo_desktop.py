"""Native Qt shell tests; no Ollama, network or real module tools."""
import ast
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
import time
from tempfile import TemporaryDirectory
from unittest.mock import Mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QStackedWidget, QLineEdit, QVBoxLayout, QGridLayout, QMainWindow, QCheckBox, QLabel, QPlainTextEdit
from apollo_desktop import (DesktopPage, DesktopTaskbar, DESKTOP_STYLE, desktop_entries,
                            matching_entries, normalize_taskbar_edge)
from apollo_module_catalog import main_app_for
from apollo_desktop_layout import DesktopLayoutStore
from apollo_desktop_dock import DesktopDockHost
from apollo_desktop_widgets import WidgetPreferences
from apollo_desktop_board import CELL
from apollo_core_activity import CoreActivity, resolve_activity
from apollo_home_core import ApolloSpeakCore, ApolloCoreCanvas
from apollo_sidebar_button import SidebarButton
from apollo_sidebar import SidebarLayoutStore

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
        self.assertIn("Speak", [r["key"] for r in rows])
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

    def test_desktop_positions_swap_remove_and_persist(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "desktop_layout.json"
            store = DesktopLayoutStore(path)
            previous = store.positions()
            self.assertTrue(store.move("Chat", (6, 2)))
            self.assertTrue(store.move("Coding", (6, 2)))  # occupied cells swap
            self.assertEqual(store.positions()["Coding"], (6, 2))
            self.assertEqual(store.positions()["Chat"], previous["Coding"])
            self.assertFalse(store.move("Chat", (-1, 0)))
            store.add("module::project_studio", columns=7)
            store.remove("Hub")
            reopened = DesktopLayoutStore(path)
            self.assertEqual(reopened.positions(), store.positions())
            self.assertNotIn("Hub", reopened.positions())
            self.assertEqual(len(set(reopened.positions().values())), len(reopened.positions()))

    def test_personal_shortcuts_add_remove_independent_of_sidebar(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "desktop_layout.json"
            page = DesktopPage(lambda _: False, layout_path=path)
            self.addCleanup(page.close)
            page.set_catalog(CATALOG)
            page.category.setCurrentText("All")
            page.search.setText("project studio")
            page.apps.setCurrentRow(0)
            changed_sidebar = []
            page.pin_requested.connect(changed_sidebar.append)
            page.desktop_pin_button.click()
            key = "module::project_studio"
            self.assertIn(key, page.layout_store.positions())
            self.assertFalse(changed_sidebar)
            page.search.clear()
            page.category.setCurrentText("Desktop")
            self.assertIn(key, page.board.buttons)
            page.board.select(key)
            page.desktop_pin_button.click()
            self.assertNotIn(key, page.board.buttons)
            self.assertNotIn(key, DesktopLayoutStore(path).positions())
            self.assertFalse(changed_sidebar)

    def test_actual_mouse_drag_saves_grid_position_and_keeps_launch_separate(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "desktop_layout.json"
            catalog = CATALOG + [{"kind": "core", "target": "Chat", "title": "Chat",
                                  "available": True, "description": "Chat"}]
            page = DesktopPage(lambda _: False, layout_path=path)
            self.addCleanup(page.close)
            page.set_catalog(catalog)
            page.resize(1100, 650)
            page.show()
            QTest.qWait(80)
            button = page.board.buttons["Chat"]
            calls = []
            page.launch_requested.connect(calls.append)
            center = button.rect().center()
            QTest.mousePress(button, Qt.LeftButton, pos=center)
            QTest.mouseMove(button, center+QPoint(4*CELL.width(), -CELL.height()), delay=40)
            QTest.mouseRelease(button, Qt.LeftButton, pos=button.rect().center())
            self.assertEqual(page.layout_store.positions()["Chat"], (4, 0))
            self.assertEqual(calls, [])
            # Double-click opens, whereas merely dragging never executes a module.
            QTest.mouseDClick(button, Qt.LeftButton, pos=button.rect().center())
            self.assertEqual(calls, ["Chat"])
            page.close()
            reopened = DesktopPage(lambda _: False, layout_path=path)
            self.addCleanup(reopened.close)
            reopened.set_catalog(catalog)
            self.assertEqual(reopened.layout_store.positions()["Chat"], (4, 0))
            self.assertEqual(reopened.board.buttons["Chat"].pos(), QPoint(4*CELL.width()+6, 6))

    def test_live_wallpaper_tracks_existing_activity_and_stops_when_hidden(self):
        page = DesktopPage(lambda _: False)
        self.addCleanup(page.close)
        page.setStyleSheet(DESKTOP_STYLE)
        page.resize(900, 600)
        page.show()
        speaking = CoreActivity("speaking", "Speaking", "Voice playback", .8, True)
        page.set_activity(speaking)
        # Software painting under offscreen CI can delay the first timer tick.
        # Wait for the real observed animation instead of a fixed frame count.
        for _ in range(25):
            QTest.qWait(80)
            if page.wallpaper._level > 0:
                break
        self.assertEqual(page.wallpaper.activity, speaking)
        self.assertEqual(page.activity_label.text(), "Apollo · Speaking")
        self.assertGreater(page.wallpaper._level, 0)
        self.assertTrue(page.wallpaper.timer.isActive())
        page.hide()
        QTest.qWait(30)
        self.assertFalse(page.wallpaper.timer.isActive())
        page.show()
        page.set_reduced_motion(True)
        self.assertFalse(page.wallpaper.timer.isActive())
        self.assertTrue(page.wallpaper.reduced_motion)

    def test_wallpaper_handoff_preserves_motion_and_moves_to_full_theme_centre(self):
        page = DesktopPage(lambda _: False)
        self.addCleanup(page.close)
        page.resize(1100, 700)
        page.show()
        speak = ApolloCoreCanvas()
        speak.expanded = True
        speak.resize(800, 600)
        speak.move(50, 70)
        self.addCleanup(speak.close)
        activity = CoreActivity("speaking", "Speaking", "Playback", .7, True)
        page.set_activity(activity)
        page.wallpaper._phase = 2.4
        page.wallpaper._level = .67
        speak.prepare_handoff_from(page.wallpaper)
        sx, sy, sr = page.wallpaper.core_geometry()
        from PySide6.QtCore import QPointF
        origin = speak.mapFromGlobal(page.wallpaper.mapToGlobal(QPointF(sx, sy)))
        self.assertEqual(speak.activity, activity)
        self.assertEqual(speak._phase, 2.4)
        self.assertEqual(speak._level, .67)
        x, y, radius, power = speak.display_geometry()
        self.assertAlmostEqual(x, origin.x())
        self.assertAlmostEqual(y, origin.y())
        self.assertAlmostEqual(radius, sr)
        self.assertAlmostEqual(power, .45)
        speak.show()
        speak.start_handoff()
        for _ in range(30):
            QTest.qWait(60)
            if speak._handoff_origin is None:
                break
        self.assertEqual(speak.display_geometry(), (*speak.core_geometry(), 1.0))
        page.wallpaper.copy_motion_from(speak)
        self.assertEqual(page.wallpaper.core_motion(), speak.core_motion())
        speak.set_reduced_motion(True)
        speak.prepare_handoff_from(page.wallpaper)
        self.assertIsNone(speak._handoff_origin)

    def test_main_core_refresh_routes_observed_speech_to_desktop(self):
        desktop = Mock()
        desktop.isVisible.return_value = True
        host = SimpleNamespace(home_core=Mock(), desktop_page=desktop, isMinimized=lambda: False,
            module_manager=Mock(), chat_wake=Mock(enabled=False, capturing=False),
            speech_task=None, stt_task=None, chat_busy=False, _core_tool="", _core_error=("", 0.0),
            runtime=Mock(), speech_muted=False, client=SimpleNamespace(model="local-test"))
        host.home_core.isVisible.return_value = False
        host.runtime.active_capabilities.return_value = []
        voice = Mock()
        voice.playback_activity.return_value = {"playing": True, "level": .6, "level_available": True}
        host.module_manager.try_ui_records.return_value = {
            "voice_imprint_trainer": {"enabled": True, "instance": voice}}
        window_method("_refresh_home_core", resolve_activity=resolve_activity, time=time)(host)
        activity = desktop.set_activity.call_args.args[0]
        self.assertEqual(activity.state, "speaking")
        self.assertEqual(activity.level, .6)
        self.assertTrue(activity.level_available)
        host.home_core.set_activity.assert_not_called()

    def test_taskbar_switch_reopen_close_and_overflow(self):
        bar = DesktopTaskbar(edge="bottom")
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

    def test_left_dock_switches_closes_and_repositions_without_losing_tabs(self):
        dock = DesktopTaskbar()
        self.addCleanup(dock.close)
        self.assertEqual(dock.edge, "left")
        dock.resize(210, 600)
        dock.show()
        selected, closed = [], []
        dock.activated.connect(selected.append)
        dock.close_requested.connect(closed.append)
        dock.edge_requested.connect(dock.set_edge)
        dock.select("module::project_studio", "Project Studio")
        dock.select("Gateway", "Intelligence Gateway")
        dock.select("Apps", "Desktop")
        self.app.processEvents()
        self.assertTrue(dock.tasks_scroll.isVisible())
        self.assertFalse(dock.tabs.isVisible())
        self.assertEqual(dock.width(), 210)
        dock._vertical_buttons["Gateway"].click()
        self.assertEqual(selected, ["Gateway"])
        dock.select("Gateway", "Intelligence Gateway")
        self.assertTrue(dock._vertical_buttons["Gateway"].isChecked())
        row = dock._vertical_buttons["Gateway"].parentWidget()
        close = row.findChild(QWidget, "taskClose")
        close.click()
        self.assertEqual(closed, ["Gateway"])
        old_keys = dock.keys()
        for edge in ("bottom", "right", "top", "left"):
            dock.edge_actions[edge].trigger()
            self.app.processEvents()
            self.assertEqual(dock.edge, edge)
            self.assertEqual(dock.keys(), old_keys)
            self.assertTrue(dock.edge_actions[edge].isChecked())
            self.assertEqual(dock.tasks_scroll.isVisible(), edge in ("left", "right"))
        self.assertEqual(normalize_taskbar_edge("invalid"), "left")

    def test_all_dock_edges_keep_compact_desktop_usable(self):
        host = DesktopDockHost()
        self.addCleanup(host.close)
        page = DesktopPage(lambda _: False)
        page.set_catalog(CATALOG)
        bar = DesktopTaskbar()
        host.attach(page, bar)
        host.set_active(True)
        host.set_auto_hide(False)
        host.setStyleSheet(DESKTOP_STYLE)
        owner = SimpleNamespace(desktop_dock_host=host, _queue_ui_state_save=Mock())
        place = window_method("_set_desktop_taskbar_edge", normalize_taskbar_edge=normalize_taskbar_edge)
        for edge in ("left", "right", "top", "bottom"):
            place(owner, edge)
            host.resize(900, 600)
            host.show()
            self.app.processEvents()
            self.assertEqual(owner._desktop_taskbar_edge, edge)
            self.assertEqual((host.width(), host.height()), (900, 600))
            self.assertGreater(page.width(), 600)
            self.assertGreater(page.board_scroll.viewport().height(), 50)
            self.assertTrue(bar.isVisible())
        self.assertEqual(owner._queue_ui_state_save.call_count, 4)

    def test_auto_hide_overlay_no_desktop_reflow(self):
        host = DesktopDockHost()
        self.addCleanup(host.close)
        page = DesktopPage(lambda _: False)
        bar = DesktopTaskbar()
        host.attach(page, bar)
        host.set_active(True)
        host.resize(1000, 700)
        host.show()
        self.app.processEvents()
        host.timer.stop()
        for edge, point in (("left", QPoint(2, 350)), ("right", QPoint(997, 350)),
                            ("top", QPoint(500, 2)), ("bottom", QPoint(500, 697))):
            host.set_edge(edge)
            host.timer.stop()
            self.app.processEvents()
            before = page.geometry()
            self.assertEqual(before.size(), host.size())
            self.assertFalse(bar.isVisible())
            host.tick(point, 1.)
            self.assertTrue(bar.isVisible())
            self.assertEqual(page.geometry(), before)
            host.tick(QPoint(500, 350), 2., popup=True)
            self.assertTrue(bar.isVisible())
            host.tick(QPoint(500, 350), 2.3)
            self.assertTrue(bar.isVisible())
            host.tick(QPoint(500, 350), 3.)
            self.assertFalse(bar.isVisible())
            self.assertEqual(page.geometry(), before)
        host.reveal(keyboard=True)
        self.assertTrue(bar.isVisible())
        host.set_active(False)
        self.assertFalse(bar.isVisible())
        self.assertFalse(host.timer.isActive())

    def test_borderless_desktop_catalog_and_widget_persistence(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "desktop_layout.json"
            page = DesktopPage(lambda _: False, layout_path=path)
            self.addCleanup(page.close)
            page.set_catalog(CATALOG)
            page.resize(1000, 700)
            page.show()
            self.app.processEvents()
            self.assertEqual(page.surface.geometry(), page.rect())
            self.assertFalse(page.heading_panel.isVisible())
            self.assertFalse(page.details_panel.isVisible())
            self.assertFalse(page.widgets["chat"].isVisible())
            page.set_widget_enabled("chat", True)
            page.set_widget_enabled("clock", True)
            self.app.processEvents()
            widget = page.widgets["chat"]
            self.assertTrue(widget.isVisible())
            self.assertTrue(widget.timer.isActive())
            start = widget.pos()
            QTest.mousePress(widget.handle, Qt.LeftButton, pos=widget.handle.rect().center())
            QTest.mouseMove(widget.handle, widget.handle.rect().center()+QPoint(-180, 100), delay=40)
            QTest.mouseRelease(widget.handle, Qt.LeftButton, pos=widget.handle.rect().center())
            self.assertNotEqual(widget.pos(), start)
            saved = WidgetPreferences(path.with_name("desktop_widgets.json")).values["chat"]
            self.assertTrue(saved[0])
            self.assertAlmostEqual(saved[1], widget.normalized_position()[0])
            page.show_catalog()
            self.app.processEvents()
            self.assertTrue(page.heading_panel.isVisible())
            self.assertFalse(widget.isVisible())
            self.assertFalse(widget.timer.isActive())
            page.show_desktop()
            self.app.processEvents()
            self.assertTrue(widget.isVisible())
            page.resize(640, 480)
            self.app.processEvents()
            self.assertTrue(widget.parentWidget().rect().contains(widget.geometry()))
            reopened = DesktopPage(lambda _: False, layout_path=path)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.widget_preferences.values["chat"], saved)
            page.set_widget_enabled("chat", False)
            self.assertFalse(widget.isVisible())
            self.assertFalse(WidgetPreferences(path.with_name("desktop_widgets.json")).values["chat"][0])

    def test_chat_widget_shared_draft_preview_and_attachment_review(self):
        page = DesktopPage(lambda _: False)
        self.addCleanup(page.close)
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8"))
        app_style = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                         and any(isinstance(t, ast.Name) and t.id == "APP_STYLE" for t in node.targets))
        page.setStyleSheet(app_style + DESKTOP_STYLE)
        page.resize(900, 600)
        page.show()
        self.app.processEvents()
        composer = QPlainTextEdit()
        composer.text = composer.toPlainText
        composer.setText = composer.setPlainText
        owner = SimpleNamespace(composer=composer, busy=False, io_busy=False,
            session_store=SimpleNamespace(temporary=False), pending_attachments=[],
            include_canvas=QCheckBox(), status=QLabel(),
            desktop_preview=lambda: [("user", "Hello"), ("assistant", "Live answer")])
        send, full = Mock(), Mock()
        page.bind_chat(owner, full, send, lambda: False)
        page.set_widget_enabled("chat", True)
        widget = page.widgets["chat"]
        composer.setText("Existing draft")
        self.assertEqual(widget.draft.toPlainText(), "Existing draft")
        widget.draft.setPlainText("From desktop")
        self.assertEqual(composer.text(), "From desktop")
        widget.refresh()
        self.assertIn("Live answer", widget.transcript.toPlainText())
        self.app.processEvents()
        self.assertLess(widget.draft.geometry().bottom(), widget.status.geometry().top())
        self.assertLess(widget.transcript.geometry().bottom(), widget.draft.geometry().top())
        widget.send_button.click()
        send.assert_called_once()
        owner.pending_attachments = ["staged"]
        widget.refresh()
        widget.send_button.click()
        full.assert_called_once()
        send.assert_called_once()
        owner.pending_attachments = []
        owner.busy = True
        widget.refresh()
        self.assertTrue(widget.draft.isReadOnly())
        self.assertFalse(widget.send_button.isEnabled())
        owner.busy = False
        owner.session_store.temporary = True
        widget.refresh()
        self.assertIn("Temporary chat", widget.status.text())

    def test_speak_is_fullscreen_regardless_of_desktop_preference(self):
        state = {"full": False, "page": "Apps"}
        host = SimpleNamespace(_startup_centre_pending=False, _desktop_fullscreen_preferred=True,
            _current_page_key=lambda: state["page"], isFullScreen=lambda: state["full"],
            _set_speak_fullscreen=lambda enabled: state.update(full=enabled),
            _queue_ui_state_save=Mock(), switch_page=Mock())
        apply = window_method("_apply_desktop_fullscreen")
        toggle = window_method("_toggle_desktop_fullscreen")
        apply(host, "Apps")
        self.assertTrue(state["full"])
        apply(host, "Speak", "Apps")
        self.assertTrue(state["full"])
        apply(host, "Apps", "Speak")
        self.assertTrue(state["full"])
        toggle(host)
        self.assertFalse(state["full"])
        self.assertFalse(host._desktop_fullscreen_preferred)
        apply(host, "Speak", "Apps")
        self.assertTrue(state["full"])
        self.assertFalse(host._desktop_fullscreen_preferred)
        state["page"] = "Speak"
        window_method("_exit_speak_fullscreen")(host)
        host.switch_page.assert_called_once_with("Apps")
        self.assertFalse(host._desktop_fullscreen_preferred)
        state["page"] = "Apps"
        apply(host, "Apps", "Speak")
        self.assertFalse(state["full"])
        toggle(host)
        self.assertTrue(state["full"])
        window_method("_exit_speak_fullscreen")(host)
        self.assertFalse(state["full"])
        self.assertFalse(host._desktop_fullscreen_preferred)

    def test_live_speak_view_back_button_and_borderless_desktop_shell(self):
        host = QMainWindow()
        self.addCleanup(host.close)
        central = QWidget()
        host.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0,0,0,0)
        dock = DesktopDockHost()
        layout.addWidget(dock)
        content = QWidget()
        host.workspace_content_layout = QVBoxLayout(content)
        host.stack = QStackedWidget()
        host.workspace_content_layout.addWidget(host.stack)
        desktop = host.desktop_page = DesktopPage(lambda _: False)
        desktop.show_desktop()
        speak = host.home_core = ApolloSpeakCore()
        host.stack.addWidget(desktop)
        host.stack.addWidget(speak)
        host.desktop_taskbar = DesktopTaskbar()
        dock.attach(content, host.desktop_taskbar)
        host.desktop_dock_host = dock
        host.pages = {"Apps": desktop, "Speak": speak}
        host.sidebar_default_labels = {}
        host.sidebar_state = SimpleNamespace(display_label=lambda key, default: default)
        host._sync_workspace_statusbar = Mock()
        host._startup_centre_pending = False
        host._desktop_fullscreen_preferred = False
        host._speak_was_maximized = False
        state = {"page": "Apps"}
        host._current_page_key = lambda: state["page"]
        sync = window_method("_sync_desktop_chrome")
        host._sync_speak_fullscreen_chrome = lambda: sync(host, state["page"])
        host._set_speak_fullscreen = lambda enabled: window_method("_set_speak_fullscreen")(host, enabled)
        host.desktop_windows = Mock()
        def foreground(name):
            state["page"] = name
            sync(host, name)
        host._set_foreground_page = foreground
        host._apply_desktop_fullscreen = lambda name, previous: window_method("_apply_desktop_fullscreen")(host, name, previous)
        def switch(name):
            window_method("switch_page")(host, name)
        speak.desktop_requested.connect(lambda: switch("Apps"))
        host.resize(1000, 700)
        host.show()
        self.app.processEvents()
        switch("Speak")
        self.app.processEvents()
        self.assertIsNotNone(speak.canvas._handoff_origin)
        self.assertTrue(host.isFullScreen())
        self.assertTrue(speak.back_to_desktop.isVisible())
        self.assertFalse(dock.active)
        self.assertTrue(host.desktop_taskbar.isHidden())
        self.assertEqual(host.workspace_content_layout.contentsMargins().left(), 0)
        self.assertIn("Back to Desktop", speak.back_to_desktop.text())
        speak.draft.setPlainText("Do not lose this conversation draft.")
        QTest.mouseClick(speak.back_to_desktop, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(host.isFullScreen())
        self.assertTrue(dock.active)
        self.assertIs(host.stack.currentWidget(), desktop)
        self.assertEqual(speak.draft.toPlainText(), "Do not lose this conversation draft.")
        # Fullscreen desktop preference stays fullscreen through the round trip.
        host._desktop_fullscreen_preferred = True
        switch("Apps")
        switch("Speak")
        self.app.processEvents()
        QTest.mouseClick(speak.back_to_desktop, Qt.LeftButton)
        self.app.processEvents()
        self.assertTrue(host.isFullScreen())
        self.assertIs(host.stack.currentWidget(), desktop)

    def test_pinned_app_menu_uses_saved_labels_and_never_opens_sidebar(self):
        with TemporaryDirectory() as directory:
            parent = QWidget()
            self.addCleanup(parent.close)
            host = SimpleNamespace(switch_page=Mock())
            window_method("_build_shortcut_registry", QWidget=QWidget, SidebarButton=SidebarButton)(host, parent)
            self.assertTrue(host.shortcut_registry.isHidden())
            host.sidebar_state = SidebarLayoutStore(Path(directory))
            host.sidebar_state.apply(["Gateway", "Chat"], ["Chat"], {"Gateway": "Model control"})
            host.desktop_taskbar = DesktopTaskbar(parent)
            host._activate_desktop_key = Mock()
            host._show_desktop_catalog = Mock()
            host.open_sidebar_manager = Mock()
            window_method("_populate_desktop_shortcuts")(host)
            actions = host.desktop_taskbar.favourites_menu.actions()
            titles = [action.text() for action in actions]
            self.assertIn("Model control", titles)
            self.assertNotIn("Chat", titles)
            self.assertIn("All applications", titles)
            self.assertIn("Manage pinned apps", titles)
            next(action for action in actions if action.text() == "Model control").trigger()
            host._activate_desktop_key.assert_called_once_with("Gateway")
            self.assertTrue(host.shortcut_registry.isHidden())

    def test_legacy_speak_state_starts_on_desktop(self):
        host = SimpleNamespace(ui_state={"version": 2, "current_page": "Speak"},
                               pages={"Apps": object(), "Speak": object()}, switch_page=Mock())
        window_method("_restore_ui_state")(host)
        host.switch_page.assert_called_once_with("Apps")

    def test_real_qt_window_enters_and_exits_fullscreen(self):
        host = QMainWindow()
        self.addCleanup(host.close)
        host._speak_was_maximized = False
        host._sync_speak_fullscreen_chrome = Mock()
        host.show()
        self.app.processEvents()
        method = window_method("_set_speak_fullscreen")
        method(host, True)
        self.app.processEvents()
        self.assertTrue(host.isFullScreen())
        method(host, False)
        self.app.processEvents()
        self.assertFalse(host.isFullScreen())

    def test_layout_at_minimum_and_normal_window_size(self):
        host = QWidget()
        self.addCleanup(host.close)
        layout = QVBoxLayout(host)
        desktop = DesktopPage(lambda _: False)
        bar = DesktopTaskbar(edge="bottom")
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
                desktop.category.setCurrentText("All")
                desktop.search.setText("project studio")
                desktop.apps.setCurrentRow(0)
                self.app.processEvents()
                for control in (desktop.search, desktop.category, desktop.open_button,
                                desktop.desktop_pin_button, desktop.pin_button, desktop.manage_button):
                    self.assertGreaterEqual(control.width()+4, control.minimumSizeHint().width())
                    self.assertGreaterEqual(control.height()+4, control.minimumSizeHint().height())
                self.assertGreaterEqual(desktop.open_button.height(), 38)
                desktop.search.clear()
                desktop.category.setCurrentText("Desktop")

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
