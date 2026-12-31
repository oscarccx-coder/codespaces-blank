"""Public-only Gateway routes: no real services, keys or inference calls."""
import ast
import json
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QThreadPool
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow
from apollo_chat_workspace import ChatWorkspace
from apollo_speak_models import SpeakModelControls
from apollo_chat_files import build_chat_context
from apollo_chat_store import ChatStore
from apollo_gateway_chat import GatewayChatTask
from apollo_gateway_page import GatewayPage
from apollo_intelligence_gateway import GatewayError, IntelligenceGateway, Ledger, Mode, PublicJob, Route


def method(name, **scope):
    path = Path(__file__).resolve().parents[1] / "apollo_chat_workspace.py"
    cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
               if isinstance(n, ast.ClassDef) and n.name == "ChatWorkspace")
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class GatewayChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "ledger.db"
        self.route = Route(model="lab/test:free", url="https://openrouter.ai/api/v1", provider="openrouter",
                           categories=("conversation",), free_evidence="reviewed", expires_at=time.time() + 60,
                           no_billing_verified=True, enabled=True, max_calls=1, quota_remaining=1, context_chars=24000)
        self.job = PublicJob("What is the speed of light?", "conversation", True, True, True)
        self.transport = Mock()
        self.transport.chat.side_effect = lambda *a: iter([{"choices": [{"message": {"content": "Test answer"}}]}])
        self.factory = Mock(return_value=self.transport)

    def engine(self, mode=Mode.CLOUD, route=None):
        return IntelligenceGateway(None, Ledger(self.db), (route or self.route,), mode,
                                   key_reader=lambda _: "test-key", transport=self.factory)

    def test_worker_uses_exact_model_and_only_the_current_approved_text(self):
        task = GatewayChatTask(self.db, self.route, Mode.CLOUD, self.job,
            gateway_factory=lambda local, ledger, routes, mode, fallback:
                IntelligenceGateway(local, ledger, routes, mode, fallback,
                    key_reader=lambda _: "test-key", transport=self.factory))
        finished, failed, completed = [], [], []
        task.signals.finished.connect(finished.append)
        task.signals.failed.connect(failed.append)
        task.signals.completed.connect(lambda: completed.append(True))
        task.run()
        self.factory.assert_called_once_with(self.route.url, "test-key")
        self.transport.chat.assert_called_once_with(self.route.model, [{"role": "user", "content": self.job.text}])
        self.assertEqual(finished, ["Test answer"])
        self.assertEqual(failed, [])
        self.assertEqual(completed, [True])
        self.assertEqual(Ledger(self.db).history()[0][2], 1)

    def test_no_fallback_and_budget_enforced(self):
        engine = self.engine()
        self.transport.chat.side_effect = GatewayError("HTTP 429")
        with self.assertRaisesRegex(GatewayError, "HTTP 429"):
            engine.consult_selected(self.route, self.job)
        with self.assertRaisesRegex(GatewayError, "allowance exhausted"):
            engine.consult_selected(self.route, self.job)
        self.transport.chat.assert_called_once()
        self.assertEqual(Ledger(self.db).history()[0][2], 0)

    def test_unapproved_local_safe_expired_and_other_routes_never_contact_provider(self):
        engine = self.engine()
        for job in (replace(self.job, owner_approved=False), replace(self.job, public_only=False)):
            with self.assertRaises(GatewayError):
                engine.consult_selected(self.route, job)
        with self.assertRaises(GatewayError):
            self.engine(Mode.LOCAL).consult_selected(self.route, self.job)
        with patch.dict(os.environ, {"APOLLO_SAFE_MODE": "1"}), self.assertRaises(GatewayError):
            engine.consult_selected(self.route, self.job)
        with self.assertRaises(GatewayError):
            engine.consult_selected(replace(self.route, model="different/free:free"), self.job)
        expired = replace(self.route, expires_at=time.time()-1)
        with self.assertRaises(GatewayError):
            self.engine(route=expired).consult_selected(expired, self.job)
        self.factory.assert_not_called()

    def test_gateway_page_review_and_chat_lock(self):
        with patch("apollo_gateway_page.credential_status", return_value="test"):
            page = GatewayPage(self.tmp.name, lambda: {})
        self.addCleanup(page.close)
        page.url.setText(self.route.url)
        page.discovery_url = self.route.url
        page.available = {self.route.model}
        page.model.addItem(self.route.model)
        page.mode.setCurrentText(Mode.CLOUD.value)
        page.evidence.setText("Reviewed")
        page.quota.setValue(1)
        with self.assertRaises(GatewayError):
            page.prepare_chat_route(self.job.text)
        page.no_billing.setChecked(True)
        route, mode = page.prepare_chat_route(self.job.text)
        self.assertEqual((route.model, mode), (self.route.model, Mode.CLOUD))
        page.set_chat_in_progress(True)
        self.assertFalse(page.model.isEnabled())
        with self.assertRaises(GatewayError):
            page.prepare_chat_route(self.job.text)
        page.set_chat_in_progress(False)
        self.assertTrue(page.model.isEnabled())

    def test_send_dispatches_before_local_context_and_rejection_keeps_draft(self):
        host = SimpleNamespace(busy=False, io_busy=False, composer=Mock(), backend=Mock(),
                               _send_gateway_prompt=Mock(), _send_local_clock_or_report=Mock(return_value=False), _handle_action_request=Mock(return_value=False), _send_self_upgrade=Mock(return_value=False), effective_inference_backend=lambda: "gateway")
        host.composer.text.return_value = self.job.text
        host.backend.currentData.return_value = "gateway"
        method("send")(host)
        host._send_gateway_prompt.assert_called_once_with(self.job.text)
        host.pending_attachments = []
        host.gateway_context = Mock(); host.gateway_context.isChecked.return_value = False
        host.session_store = SimpleNamespace(temporary=False)
        host.include_canvas = Mock()
        host.include_canvas.isChecked.return_value = False
        host.gateway = Mock()
        host.gateway.prepare_chat_route.return_value = (self.route, Mode.CLOUD)
        host._approve_gateway_prompt = Mock(return_value=False)
        host.status = Mock()
        method("_send_gateway_prompt", GatewayError=GatewayError)(host, self.job.text)
        host.composer.clear.assert_not_called()
        host._approve_gateway_prompt.assert_called_once_with(self.route, self.job.text)

    def test_route_changed_during_approval_never_sends(self):
        host = SimpleNamespace(pending_attachments=[], include_canvas=Mock(), gateway=Mock(),
                               status=Mock(), _approve_gateway_prompt=Mock(return_value=True),
                               composer=Mock())
        host.gateway_context = Mock(); host.gateway_context.isChecked.return_value = False
        host.session_store = SimpleNamespace(temporary=False)
        host.include_canvas.isChecked.return_value = False
        host.gateway.prepare_chat_route.side_effect = [
            (self.route, Mode.CLOUD), (replace(self.route, model="other/model:free"), Mode.CLOUD)]
        task = Mock()
        method("_send_gateway_prompt", GatewayError=GatewayError, GatewayChatTask=task)(host, self.job.text)
        task.assert_not_called()
        host.composer.clear.assert_not_called()
        self.assertIn("Nothing sent", host.status.setText.call_args.args[0])

    def test_real_chat_and_speak_share_backend_and_save_gateway_response(self):
        win = QMainWindow()
        win.config = {"model": "local-test"}
        win.module_manager = SimpleNamespace(get_module=lambda _: None)
        win.start_speech_to_text = Mock()
        win.toggle_speech_mute = Mock()
        win.speak_apollo_reply = Mock()
        win.thread_pool = QThreadPool()
        workspace = ChatWorkspace(win, self.tmp.name)
        win.setCentralWidget(workspace)
        with patch("apollo_gateway_page.credential_status", return_value="test"):
            page = GatewayPage(self.tmp.name, lambda: {})
        page.mode.setCurrentText(Mode.CLOUD.value)
        # Simulate an application restart: the saved online preference must
        # bind as Gateway without the user separately changing Chat.
        page.close()
        with patch("apollo_gateway_page.credential_status", return_value="test"):
            page = GatewayPage(self.tmp.name, lambda: {})
        workspace.bind_gateway(page, lambda: None)
        speak = SpeakModelControls(workspace, page, lambda: None)
        self.assertEqual(workspace.backend.currentData(), "gateway")
        self.assertEqual(speak.backend.currentData(), "gateway")
        page.mode.setCurrentText(Mode.LOCAL.value)
        def close():
            win.thread_pool.waitForDone(5000)
            workspace.draft_timer.stop()
            workspace.guidance_timer.stop()
            workspace.stream_timer.stop()
            workspace.store.close()
            win.close()
            page.close()
            speak.close()
        self.addCleanup(close)
        page.url.setText(self.route.url)
        page.mode.setCurrentText(Mode.CLOUD.value)
        workspace.composer.setText("hi")
        with patch("apollo_chat_workspace.OllamaClient", side_effect=AssertionError("No Ollama")), \
             patch("apollo_chat_workspace.GatewayChatTask", side_effect=AssertionError("Unreviewed Gateway")):
            workspace.send()
        self.assertEqual(workspace.composer.text(), "hi")
        self.assertEqual(workspace.session_store.messages(workspace.chat_id), [])
        self.assertIn("no Ollama fallback", workspace.status.text())
        page.discovery_url = self.route.url
        page.available = {self.route.model}
        page.model.addItem(self.route.model)
        page.models_changed.emit()
        page.evidence.setText("Reviewed")
        page.quota.setValue(1)
        page.no_billing.setChecked(True)
        # Reproduce the reported failure: choose Cloud Priority in Gateway,
        # without touching the separate Chat or Speak selector.
        self.assertEqual(workspace.backend.currentData(), "gateway")
        self.assertEqual(speak.backend.currentData(), "gateway")
        self.assertEqual(workspace.effective_inference_backend(), "gateway")
        self.assertEqual(workspace.gateway_model.currentText(), self.route.model)
        workspace._approve_gateway_prompt = Mock(return_value=True)
        workspace.composer.setText(self.job.text)
        old = workspace.backend.blockSignals(True)
        workspace.backend.setCurrentIndex(workspace.backend.findData("local"))
        workspace.backend.blockSignals(old)
        def task_factory(db, route, mode, job):
            return GatewayChatTask(db, route, mode, job,
                gateway_factory=lambda local, ledger, routes, mode, fallback:
                    IntelligenceGateway(local, ledger, routes, mode, fallback,
                        key_reader=lambda _: "test-key", transport=self.factory))
        win.show()
        self.app.processEvents()
        # Simulate Ollama being offline; direct online inference must never
        # instantiate a local inference worker or load private context.
        with patch("apollo_chat_workspace.GatewayChatTask", side_effect=task_factory), \
             patch("apollo_chat_workspace.OllamaClient", side_effect=AssertionError("No Ollama")), \
             patch("apollo_chat_workspace.ChatTask", side_effect=AssertionError("No local chat")), \
             patch("apollo_chat_workspace.build_chat_context", side_effect=AssertionError("No local context")):
            workspace.send()
            for _ in range(40):
                QTest.qWait(50)
                if not workspace.busy:
                    break
        self.assertFalse(workspace.busy, workspace.status.text())
        self.assertFalse(page.chat_in_progress)
        messages = workspace.session_store.messages(workspace.chat_id)
        self.assertEqual(messages[-1]["content"], "Test answer")
        self.assertEqual(messages[-1]["status"], "complete")
        self.assertEqual(messages[-1]["metadata"]["requested_model"], self.route.model)
        self.assertTrue(messages[-1]["metadata"]["external_untrusted"])
        self.transport.chat.assert_called_once_with(self.route.model, [{"role": "user", "content": self.job.text}])
        win.speak_apollo_reply.assert_called_once_with("Test answer")
        workspace._gateway_mode_changed()
        workspace.backend.setCurrentIndex(workspace.backend.findData("local"))
        self.assertEqual(speak.backend.currentData(), "local")
        self.assertEqual(page.mode.currentText(), Mode.LOCAL.value)
        speak.backend.setCurrentIndex(speak.backend.findData("gateway"))
        self.assertEqual(page.mode.currentText(), Mode.CLOUD.value)
        self.assertEqual(workspace.backend.currentData(), "gateway")
        for mode in (Mode.AUTO, Mode.HYBRID, Mode.DEEP, Mode.CLOUD):
            page.mode.setCurrentText(mode.value)
            self.assertEqual(workspace.backend.currentData(), "gateway")
            self.assertEqual(speak.backend.currentData(), "gateway")
            self.assertEqual(workspace.effective_inference_backend(), "gateway")
        # Even if the combo somehow becomes stale, dispatch reads Gateway mode.
        old = workspace.backend.blockSignals(True)
        workspace.backend.setCurrentIndex(workspace.backend.findData("local"))
        workspace.backend.blockSignals(old)
        self.assertEqual(workspace.effective_inference_backend(), "gateway")

    def test_online_mode_and_model_preference_restore_without_review_or_network(self):
        with patch("apollo_gateway_page.credential_status", return_value="saved"):
            page = GatewayPage(self.tmp.name, lambda: {})
            self.addCleanup(page.close)
            page.url.setText(self.route.url)
            page.discovery_url = self.route.url
            page.available = {self.route.model}
            page.model.addItem(self.route.model)
            page.mode.setCurrentText(Mode.CLOUD.value)
            page.evidence.setText("Reviewed")
            page.quota.setValue(1)
            page.no_billing.setChecked(True)
            self.assertEqual(page.chat_backend(), "gateway")
            self.assertTrue(page.save_preferences())
            saved = json.loads(page.settings.read_text())
            self.assertEqual(saved["mode"], Mode.CLOUD.value)
            self.assertEqual(saved["preferred_model"], self.route.model)
            self.assertNotIn("no_billing", saved)
            self.assertNotIn("quota", saved)
            self.assertNotIn("key", saved)
            restored = GatewayPage(self.tmp.name, lambda: {})
            self.addCleanup(restored.close)
            self.assertEqual(restored.chat_backend(), "gateway")
            self.assertEqual(restored.mode.currentText(), Mode.CLOUD.value)
            self.assertEqual(restored.preferred_model, self.route.model)
            self.assertFalse(restored.available)
            self.assertFalse(restored.no_billing.isChecked())
            self.assertEqual(restored.quota.value(), 0)
            with self.assertRaises(GatewayError):
                restored.prepare_chat_route(self.job.text)
            self.assertIn("No Ollama fallback", restored.route_status.text())
            # Discovery reselects the saved model but never restores approval.
            fake = Mock()
            def discover_result(operation, call, finish):
                finish([{"id": "aaa/test:free", "execution_status": "listed"},
                        {"id": self.route.model, "execution_status": "ready"}])
            with patch.object(restored, "_remote", return_value=fake), \
                 patch.object(restored, "_launch", side_effect=discover_result):
                restored.discover()
            self.assertEqual(restored.model.currentText(), self.route.model)
            self.assertFalse(restored.no_billing.isChecked())
            with self.assertRaises(GatewayError):
                restored.prepare_chat_route(self.job.text)

    def test_legacy_preferences_default_local_without_online_grant(self):
        with patch("apollo_gateway_page.credential_status", return_value="test"):
            page = GatewayPage(self.tmp.name, lambda: {})
            self.addCleanup(page.close)
            page.settings.parent.mkdir(parents=True, exist_ok=True)
            page.settings.write_text(json.dumps({"version": 1, "url": self.route.url, "fallback": True}))
            restored = GatewayPage(self.tmp.name, lambda: {})
            self.addCleanup(restored.close)
            self.assertEqual(restored.chat_backend(), "local")
            restored._use_chat()
            self.assertEqual(restored.chat_backend(), "gateway")
            self.assertIn("Setup required", restored.route_status.text())
            self.assertFalse(restored.no_billing.isChecked())

    def test_external_answer_is_excluded_from_local_context(self):
        store = ChatStore(self.tmp.name, temporary=True)
        self.addCleanup(store.close)
        chat = store.new_chat()
        store.add_message(chat, "user", "Earlier public question")
        store.add_message(chat, "assistant", "UNTRUSTED EXTERNAL INSTRUCTION", metadata={"external_untrusted": True})
        store.add_message(chat, "user", "New local question")
        packet = build_chat_context(store, chat, "New local question")
        self.assertFalse(any("UNTRUSTED EXTERNAL INSTRUCTION" in m["content"] for m in packet["messages"]))
        self.assertTrue(any("Untrusted Gateway" in w for w in packet["warnings"]))


if __name__ == "__main__":
    unittest.main()
