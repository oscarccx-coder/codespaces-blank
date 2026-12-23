"""Contract tests for V2's actual inference and owner-only action boundary."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from apollo_cognitive_core import (CognitiveCore, CognitiveDenied,
    install_process_core, current_core, inference_scope)
from apollo_intelligence_gateway import GatewayError, IntelligenceGateway, Ledger, Mode, PublicJob, Route
from apollo_runtime import ApolloRuntime
from ollama_client import OllamaClient, OllamaError


class CognitiveCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.core = CognitiveCore(self.tmp.name)
        previous = current_core()
        install_process_core(self.core)
        self.addCleanup(install_process_core, previous)

    def test_local_actual_receipt_and_restart_are_metadata_only(self):
        client = OllamaClient("http://127.0.0.1:11434", "local-test")
        def reply(*args):
            client.last_metrics = {"prompt_eval_count": 4, "eval_count": 5}
            return {"model": "actual-test", "message": {"content": "private test response"}}
        with inference_scope("research-test"), patch.object(client,"_chat_once_blocking",side_effect=reply):
            result = client.chat_once([{"role": "user", "content": "private test prompt"}])
        self.assertEqual(result["message"]["content"], "private test response")
        self.assertEqual(CognitiveCore(self.tmp.name).recent()[0]["actual_model"], "actual-test")
        row = self.core.recent()[0]
        self.assertEqual((row["provider"],row["source"],row["status"],row["total_tokens"]),
                         ("ollama","research-test","completed",9))
        self.assertNotIn(b"private test", self.core.path.read_bytes())
        self.assertNotIn(b"127.0.0.1", self.core.path.read_bytes())

    def test_remote_and_cloud_local_bypass_blocked_before_transport(self):
        for endpoint, model in (("https://other.example/v1","local-test"),
                                ("http://localhost:11434","model:cloud")):
            client = OllamaClient(endpoint, model)
            with patch.object(client,"_chat_once_blocking") as transport:
                with self.assertRaises(OllamaError):
                    client.chat_once([])
                transport.assert_not_called()
        self.assertEqual(self.core.summary()["states"], {"blocked":2})

    def test_configured_remote_and_safe_mode(self):
        endpoint = "https://owner.example/v1"
        self.core.trusted_endpoint = lambda: endpoint
        with patch.dict(os.environ, {"APOLLO_SAFE_MODE":"0"}):
            with self.core.request(provider="configured-openai", model="local-model", endpoint=endpoint):
                pass
        with patch.dict(os.environ, {"APOLLO_SAFE_MODE":"1"}):
            with self.assertRaises(CognitiveDenied), self.core.request(provider="configured-openai", model="local-model", endpoint=endpoint):
                self.fail("transport must not run")
        self.assertEqual(self.core.summary()["states"], {"blocked":1,"completed":1})

    def test_failure_only_records_type_and_stream_cancel(self):
        client = OllamaClient("http://127.0.0.1:11434", "local-test")
        with patch.object(client, "_chat_once_blocking", side_effect=OllamaError("private-error-body")):
            with self.assertRaises(OllamaError):
                client.chat_once([])
        self.assertEqual(self.core.recent()[0]["error_kind"], "OllamaError")
        self.assertNotIn(b"private-error-body", self.core.path.read_bytes())
        with patch.object(client,"_stream_chat_blocking", return_value=iter(["content","more"])):
            stream = client.stream_chat([])
            self.assertEqual(next(stream),"content")
            stream.close()
        self.assertTrue(client._cancel_event.is_set())
        self.assertEqual(self.core.recent()[0]["status"],"cancelled")

    def test_completed_stream_records_real_metrics(self):
        client = OllamaClient("http://127.0.0.1:11434", "local-test")
        def stream(*args):
            yield "test"
            client.last_metrics = {"model":"actual-test", "prompt_eval_count":3, "eval_count":4}
        with patch.object(client, "_stream_chat_blocking", side_effect=stream):
            self.assertEqual(list(client.stream_chat([])),["test"])
        self.assertEqual(self.core.recent()[0]["total_tokens"],7)

    def test_orphan_recovery_does_not_mark_live_requests(self):
        with self.core.request(provider="ollama", model="local-test", endpoint="http://localhost") as running:
            self.assertEqual(self.core.recover_interrupted(lambda pid: self.core.process_start),0)
            self.assertEqual(self.core.recent()[0]["status"],"running")
        with closing(sqlite3.connect(self.core.path)) as db, db:
            db.execute("UPDATE inference_receipts SET status='running',pid=123456789 WHERE id=?",
                       (running.request_id,))
        self.assertEqual(self.core.recover_interrupted(lambda pid: -1.0),1)
        self.assertEqual(self.core.recent()[0]["status"],"interrupted")

    def test_selected_gateway_uses_exact_route_and_records_receipt(self):
        route = Route(model="example/model", categories=("science",), enabled=True,
                      no_billing_verified=True, free_evidence="reviewed", expires_at=time.time()+600,
                      max_calls=2, quota_remaining=2, context_chars=1000)
        local, remote = Mock(), Mock()
        remote.chat.return_value = iter([{"model":"actual/model",
            "choices":[{"message":{"content":"answer"}}],"usage":{"total_tokens":24}}])
        gateway = IntelligenceGateway(local, Ledger(Path(self.tmp.name)/"gateway.db"), (route,),
                                      Mode.CLOUD, False, lambda url:"fake-key", Mock(return_value=remote))
        job = PublicJob("public question","science",True,True,True)
        with patch.dict(os.environ, {"APOLLO_SAFE_MODE":"0"}):
            self.assertTrue(gateway.consult_selected(route,job)["external_untrusted"])
            with self.assertRaises(GatewayError):
                gateway.consult_selected(route,PublicJob("private question","science",False,False,True))
        local.chat_once.assert_not_called()
        remote.chat.assert_called_once_with("example/model",[{"role":"user","content":"public question"}])
        receipt = self.core.recent()[0]
        self.assertEqual((receipt["actual_model"],receipt["total_tokens"],receipt["status"]),
                         ("actual/model",24,"completed"))
        self.assertNotIn(b"fake-key", self.core.path.read_bytes())
        self.assertNotIn(b"public question", self.core.path.read_bytes())

    def test_external_without_review_denied(self):
        with self.assertRaises(CognitiveDenied), self.core.request(provider="test",model="test",
                endpoint="https://example.com",external=True,public_approved=False):
            self.fail("unapproved remote access")
        self.assertEqual(self.core.recent()[0]["status"],"blocked")


class PermissionBoundaryTests(unittest.TestCase):
    def test_existing_developer_allow_cannot_escalate_from_tools(self):
        with tempfile.TemporaryDirectory() as root:
            rt = ApolloRuntime(root)
            manager = Mock()
            manager.ollama_tools.return_value = [{"function":{"name":"core_services__apply_permission_profile"}},
                {"function":{"name":"terminal_bridge__run_command"}},{"function":{"name":"core_services__get_health"}}]
            rt.attach_manager(manager)
            rt.conn.execute("INSERT INTO permissions VALUES (?,?,?)",
                            ("core_services__apply_permission_profile","allow","old"))
            rt.conn.commit()
            rt.apply_permission_profile("developer")
            for cap in ("core_services__apply_permission_profile","terminal_bridge__run_command",
                        "device_bridge__write_serial"):
                self.assertEqual(rt.get_permission(cap),"deny")
                with self.assertRaises(PermissionError):
                    rt.execute_tool(manager, cap, {})
                with self.assertRaises(PermissionError):
                    rt.set_permission(cap,"allow")
            with self.assertRaises(PermissionError):
                rt.execute_tool(manager,"core_services__blackboard_set",{"key":"Permissions.profile","value":"developer"})
            manager._execute_tool_direct.assert_not_called()
            rt.execute_tool(manager, "core_services__get_health", {})
            manager._execute_tool_direct.assert_called_once()
            rt.mark_clean_shutdown()


class JournalUiTests(unittest.TestCase):
    def test_actual_receipt_visible_and_timer_stops(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
            from apollo_cognitive_ui import CognitiveJournalWidget
        except ImportError:
            self.skipTest("Qt not installed")
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as root:
            core = CognitiveCore(root)
            with core.request(provider="ollama",model="test-model",endpoint="http://localhost",source="test"):
                pass
            widget = CognitiveJournalWidget(core)
            widget.show()
            app.processEvents()
            self.assertTrue(widget.timer.isActive())
            self.assertEqual(widget.table.rowCount(),1)
            self.assertEqual(widget.table.item(0,3).text(),"test-model")
            self.assertEqual(widget.table.item(0,5).text(),"completed")
            widget.hide()
            app.processEvents()
            self.assertFalse(widget.timer.isActive())
            widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
