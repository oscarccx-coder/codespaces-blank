"""Speak mode navigation, shared drafts, full-screen restoration and voice handoff."""
import ast
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from apollo_sidebar import SidebarLayoutStore
from apollo_core_activity import CoreActivity
from apollo_chat_voice import ChatWakeController

ROOT = Path(__file__).resolve().parents[1]


def window_method(name):
    source = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    cls = next(n for n in source.body if isinstance(n, ast.ClassDef) and n.name == "ApolloWindow")
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    scope = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "main.py", "exec"), scope)
    return scope[name]


class SpeakModeTests(unittest.TestCase):
    def test_speak_is_fixed_even_with_existing_sidebar_preferences(self):
        with TemporaryDirectory() as root:
            store = SidebarLayoutStore(root)
            store.apply(["Chat"], ["Speak", "Chat"], {"Speak": "Other"})
            restored = SidebarLayoutStore(root)
            self.assertTrue(restored.is_visible("Speak"))
            self.assertEqual(restored.display_label("Speak", "Speak"), "Speak")
            self.assertFalse(restored.set_visible("Speak", False))
            self.assertNotIn("Speak", restored.ordered(["Speak", "Chat"]))
            self.assertFalse(restored.is_visible("Chat"))

    def test_fullscreen_restores_previous_window_state_and_chrome(self):
        method = window_method("_set_speak_fullscreen")
        for maximized in (False, True):
            host = Mock()
            state = {"full": False}
            host.isFullScreen.side_effect = lambda: state["full"]
            host.isMaximized.return_value = maximized
            host.showFullScreen.side_effect = lambda: state.update(full=True)
            host.showNormal.side_effect = host.showMaximized.side_effect = lambda: state.update(full=False)
            host._sync_speak_fullscreen_chrome.side_effect = lambda: window_method("_sync_speak_fullscreen_chrome")(host)
            method(host, True)
            host.topbar.setVisible.assert_called_with(False)
            host.speak_exit_shortcut.setEnabled.assert_called_with(True)
            method(host, False)
            (host.showMaximized if maximized else host.showNormal).assert_called_once()
            host.topbar.setVisible.assert_called_with(True)
            host.speak_exit_shortcut.setEnabled.assert_called_with(False)
            host.sidebar_frame.hide.assert_not_called()

    def test_switching_to_an_app_exits_fullscreen_and_updates_tab(self):
        host = Mock()
        host.pages = {"Speak": object(), "Chat": object(), "System": object()}
        host.nav_buttons = {key: Mock() for key in host.pages}
        host._current_page_key.return_value = "Speak"
        host.isFullScreen.return_value = True
        window_method("switch_page")(host, "System")
        host._set_speak_fullscreen.assert_called_once_with(False)
        host.stack.setCurrentWidget.assert_called_once_with(host.pages["System"])
        host.nav_buttons["System"].setChecked.assert_called_once_with(True)
        host.speak_fullscreen_shortcut.setEnabled.assert_called_once_with(False)

    def test_send_uses_same_chat_and_does_not_send_hidden_attachments(self):
        host = Mock(stt_task=None)
        workspace = host.chat_workspace
        workspace.busy = workspace.io_busy = False
        workspace.pending_attachments = []
        workspace.include_canvas.isChecked.return_value = False
        host.chat_wake.capturing = False
        host.home_core.draft.toPlainText.return_value = "Review this"
        send = window_method("_send_from_speak")
        send(host)
        host.send_chat.assert_called_once()
        host.send_chat.reset_mock()
        workspace.pending_attachments = ["file"]
        send(host)
        host.switch_page.assert_called_once_with("Chat")
        host.send_chat.assert_not_called()
        workspace.pending_attachments = []
        host.stt_task = object()
        send(host)
        host.send_chat.assert_not_called()

    def test_wake_word_keeps_speak_visible_and_preserves_draft(self):
        monitor = Mock()
        monitor.snapshot.return_value = {"state": "listening", "supported": True, "error": ""}
        monitor.drain_events.return_value = [{"kind": "wake"}, {"kind": "command", "text": "Test voice"}]
        agent = Mock(owner_enabled=True, monitor=monitor, wake_word="apollo")
        workspace = SimpleNamespace(core_header=Mock(), session_store=SimpleNamespace(temporary=False),
                                    chat_id="first", io_busy=False, status=Mock(), composer=Mock())
        workspace.composer.text.return_value = "Existing draft"
        owner = SimpleNamespace(chat_workspace=workspace, module_manager=Mock(), runtime=Mock(),
                                speech_task=None, stt_task=None, chat_busy=False, _stt_waiting_for_wake=False,
                                _closing=False, home_core=Mock(), switch_page=Mock(), isMinimized=lambda: False,
                                _current_page_key=lambda: "Speak")
        owner.module_manager.get_module.return_value = {"enabled": True, "instance": agent}
        owner.runtime.get_permission.return_value = "allow"
        controller = ChatWakeController(owner)
        controller.agent = agent
        controller.pump({})
        owner.switch_page.assert_not_called()
        workspace.composer.setText.assert_called_once_with("Existing draft\nTest voice")
        owner.home_core.draft.setFocus.assert_called_once()
        self.assertIn("review", workspace.status.setText.call_args.args[0])


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires PySide6")
class SpeakWidgetTests(unittest.TestCase):
    def test_large_core_and_controls_render_and_draft_sync(self):
        from PySide6.QtWidgets import QApplication
        from apollo_home_core import ApolloSpeakCore
        app = QApplication.instance() or QApplication([])
        panel = ApolloSpeakCore()
        self.addCleanup(panel.close)
        panel.resize(640, 480)
        panel.show()
        app.processEvents()
        self.assertTrue(panel.canvas.expanded)
        self.assertTrue(panel.canvas.timer.isActive())
        panel.set_activity(CoreActivity("speaking", "Speaking", "Voice playback", .7, True))
        self.assertFalse(panel.grab().isNull())
        for control in (panel.fullscreen, panel.chat, panel.listen, panel.mute, panel.motion,
                        panel.draft, panel.send, panel.wake):
            self.assertTrue(panel.rect().contains(control.geometry()))
        changed = Mock()
        panel.draft.textChanged.connect(changed)
        panel.sync_draft("Review voice")
        self.assertEqual(panel.draft.toPlainText(), "Review voice")
        changed.assert_not_called()
        panel.set_fullscreen(True)
        self.assertEqual(panel.fullscreen.text(), "Exit full screen")
        panel.hide()
        app.processEvents()
        self.assertFalse(panel.canvas.timer.isActive())

    def test_speak_model_controls_share_chat_and_gateway_without_sending(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QWidget
        from PySide6.QtCore import Signal
        from apollo_speak_models import SpeakModelControls
        from apollo_gateway_page import GatewayPage
        app = QApplication.instance() or QApplication([])
        class Workspace(QWidget):
            models_changed = Signal()
            def __init__(self):
                super().__init__()
                self.models = QComboBox(self)
                self.models.setEditable(True)
                self.models.addItems(["local-a", "local-b"])
                self.busy = self.io_busy = False
                self.refresh_models = Mock()
        with TemporaryDirectory() as root:
            workspace = Workspace()
            gateway = GatewayPage(root, lambda: {})
            gateway.available = {"worker-a", "worker-b"}
            gateway.model.addItems(sorted(gateway.available))
            gateway.no_billing.setChecked(True)
            opener = Mock()
            controls = SpeakModelControls(workspace, gateway, opener)
            controls.chat_model.setCurrentText("local-b")
            self.assertEqual(workspace.models.currentText(), "local-b")
            workspace.models.setCurrentText("local-a")
            self.assertEqual(controls.chat_model.currentText(), "local-a")
            controls.specialist.setCurrentText("worker-b")
            self.assertEqual(gateway.model.currentText(), "worker-b")
            self.assertFalse(gateway.no_billing.isChecked())
            self.assertEqual(workspace.models.currentText(), "local-a")
            controls.open_gateway.click()
            opener.assert_called_once()
            controls.refresh.click()
            workspace.refresh_models.assert_called_once()
            gateway.invalidate()
            self.assertFalse(controls.specialist.isEnabled())
            self.assertEqual(controls.specialist.count(), 0)
            self.assertIsNone(gateway.thread)
            controls.close()
            workspace.close()
            gateway.close()

    def test_gateway_provider_selection_clears_previous_key_and_discovery(self):
        from PySide6.QtWidgets import QApplication
        from apollo_gateway_page import GatewayPage
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            gateway = GatewayPage(root, lambda: {})
            gateway.key.setText("unsaved-secret")
            gateway.available = {"old-model"}
            gateway.model.addItem("old-model")
            gateway.no_billing.setChecked(True)
            gateway.provider.setCurrentIndex(1)
            self.assertEqual(gateway.url.text(), "https://openrouter.ai/api/v1")
            self.assertEqual(gateway.key.text(), "")
            self.assertEqual(gateway.available, set())
            self.assertFalse(gateway.no_billing.isChecked())
            self.assertIn("https://openrouter.ai/keys", gateway.provider_links.text())
            gateway.provider.setCurrentIndex(2)
            self.assertEqual(gateway.url.text(), "https://api.groq.com/openai/v1")
            self.assertIn("https://console.groq.com/keys", gateway.provider_links.text())
            self.assertIsNone(gateway.thread)
            gateway.close()


    def test_gateway_settings_save_api_key_and_restore_without_plaintext(self):
        from PySide6.QtWidgets import QApplication
        from apollo_gateway_page import GatewayPage, GatewayKeySettings
        app = QApplication.instance() or QApplication([])
        records = {}
        vault = Mock()
        vault.set_password.side_effect = lambda s, a, key: records.__setitem__((s, a), key)
        vault.get_password.side_effect = lambda s, a: records.get((s, a))
        with TemporaryDirectory() as root, patch("apollo_intelligence_gateway.windows_credentials", return_value=vault):
            gateway = GatewayPage(root, lambda: {})
            settings = GatewayKeySettings(gateway, Mock())
            settings.provider.setCurrentIndex(2)
            settings.key.setText("groq-test-only")
            settings.save()
            self.assertEqual(gateway.url.text(), "https://api.groq.com/openai/v1")
            self.assertEqual(settings.key.text(), "")
            self.assertIn("saved", settings.status.text())
            self.assertIn("saved", gateway.key_status.text())
            self.assertNotIn("groq-test-only", gateway.settings.read_text())
            settings.close()
            gateway.close()
            restarted = GatewayPage(root, lambda: {})
            self.assertEqual(restarted.url.text(), "https://api.groq.com/openai/v1")
            self.assertEqual(restarted.mode.currentText(), "Local Only")
            self.assertEqual(restarted.key.text(), "")
            self.assertIn("saved", restarted.key_status.text())
            restarted.mode.setCurrentText("Cloud Priority")
            self.assertEqual(restarted._remote().key, "groq-test-only")
            restarted.model.addItem("old-model")
            restarted.no_billing.setChecked(True)
            restarted.key.setText("replacement-test-only")
            with patch.object(restarted, "_launch") as launch:
                restarted.discover()
                launch.assert_called_once()
                self.assertEqual(launch.call_args.args[0].key, "replacement-test-only")
                self.assertEqual(restarted.key.text(), "")
                self.assertFalse(restarted.no_billing.isChecked())
                self.assertEqual(restarted.model.count(), 0)
            restarted.close()

    def test_gateway_failed_save_preserves_masked_input_and_does_not_discover(self):
        from PySide6.QtWidgets import QApplication
        from apollo_gateway_page import GatewayPage
        from apollo_intelligence_gateway import GatewayError
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            gateway = GatewayPage(root, lambda: {})
            gateway.provider.setCurrentIndex(2)
            gateway.mode.setCurrentText("Cloud Priority")
            gateway.key.setText("test-retry")
            with patch("apollo_gateway_page.save_key", side_effect=GatewayError("Cannot save")), \
                    patch.object(gateway, "_launch") as launch:
                gateway.discover()
                launch.assert_not_called()
                self.assertEqual(gateway.key.text(), "test-retry")
                self.assertEqual(gateway.status.text(), "Cannot save")
            gateway.close()


if __name__ == "__main__":
    unittest.main()
