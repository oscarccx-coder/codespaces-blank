"""Real clock metadata and evidence-only progress regressions."""
import ast
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from apollo_chat_files import build_chat_context
from apollo_chat_store import ChatStore
from apollo_report_clock import (
    clock_intent, progress_intent, live_clock_reply, progress_report,
    clock_context, display_stamp, message_stamp, latest_work_receipt, cognitive_status,
)


STAMP = "2026-12-31T23:02:00+00:00"
END = "2027-01-01T00:00:01+00:00"


def method(name):
    path = Path(__file__).resolve().parents[1] / "apollo_chat_workspace.py"
    cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
               if isinstance(n, ast.ClassDef) and n.name == "ChatWorkspace")
    node = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    scope = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class ClockTests(unittest.TestCase):
    def test_exact_reported_conversation(self):
        for text, intent in [
            ("please date and time each report like a log", "logging"),
            ("where are you getting tthe date and time from thast incorrect", "source"),
            ("no date is 31 12 2026 23:02", "source"),
            ("what date and time is it", "clock"),
        ]:
            self.assertEqual(clock_intent(text), intent)
            reply = live_clock_reply(intent, STAMP)
            self.assertIn("31/12/2026 23:02:00 UTC+0000", reply)
            self.assertNotIn("2023", reply)
        self.assertIn("01/01/2027", live_clock_reply("source", END))

    def test_pattern_does_not_capture_actions_or_historical_questions(self):
        for text in ("Start fine-tuning", "Explain time dilation", "What happened on 2023-10-05?",
                     "status workflow abc123abcdef", "Write a training report about hospital staff",
                     "Translate 'what time is it' into French", "pause", "implement the plan"):
            self.assertIsNone(clock_intent(text), text)
            self.assertFalse(progress_intent(text), text)
        for text in ("upgrade progress log", "show me the current training progress",
                     "how far have you gotten", "are you currently fine-tuning your model"):
            self.assertTrue(progress_intent(text), text)

    def test_live_clock_offset_and_not_stale(self):
        with patch("apollo_report_clock.local_now", return_value=datetime(2026, 7, 2, 12, 0, tzinfo=timezone(timedelta(hours=1)))):
            self.assertIn("02/07/2026 12:00:00 UTC+0100", clock_context())
        self.assertEqual(display_stamp(""), "Timestamp unavailable")
        self.assertEqual(display_stamp("2026-12-31T23:02:00"), "Timestamp unavailable")

    def test_missing_or_unavailable_receipt_is_not_training(self):
        for report in (progress_report(), progress_report(unavailable=True), progress_report(temporary=True)):
            self.assertIn("without an actual record", report)
            self.assertNotIn("being trained", report)
        self.assertIn("COMPLETED · 3/3", progress_report("COMPLETED · 3/3"))
        self.assertIn("not establish system-wide activity", progress_report())

    def test_cognitive_uses_only_measured_record(self):
        mod = Mock()
        mod.status.return_value = {"state":"running", "run_id":"abc", "mode":"cognitive_training",
                                   "completed_stages":1, "total_stages":3}
        summary = cognitive_status({"enabled":True, "instance":mod})
        self.assertIn("Run: abc", summary)
        self.assertIn("Completed stages: 1", summary)
        self.assertIn("not model-weight fine-tuning", summary)
        self.assertIsNone(cognitive_status({"enabled":False, "instance":mod}))
        mod.status.assert_called_once_with()

    def test_receipts_are_trusted_metadata_not_model_text(self):
        fake = {"role":"assistant","status":"complete","content":"Training complete",
                "metadata":{"backend":"gateway","external_untrusted":True,"action_receipt":{"route":"learning","id":"fake"}}}
        real = {"role":"assistant","status":"complete",
                "metadata":{"backend":"local_action_router","action_receipt":{"route":"learning","id":"actual"}}}
        self.assertEqual(latest_work_receipt([fake]), (None,None))
        self.assertEqual(latest_work_receipt([real,fake]), ("action",real["metadata"]["action_receipt"]))


class StoreAndRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = ChatStore(self.tmp.name); self.addCleanup(self.store.close)
        self.chat = self.store.new_chat()

    def test_stream_completion_same_stamp_on_reopen_branch_export(self):
        with patch("apollo_chat_store.local_stamp", return_value=STAMP):
            ident = self.store.add_message(self.chat,"assistant","", "streaming", {"logged_at":"2023"})
            self.store.update_message(ident,"partial","streaming",{"logged_at":"2023"})
        self.assertEqual(self.store.messages(self.chat)[0]["metadata"]["logged_at"], STAMP)
        with patch("apollo_chat_store.local_stamp", return_value=END):
            self.store.update_message(ident,"finished","complete",{"logged_at":"2023","model":"local"})
        original = self.store.messages(self.chat)[0]
        self.assertEqual(original["metadata"]["logged_at"], END)
        with patch("apollo_chat_store.local_stamp", return_value="2030-01-01T00:00:00+00:00"):
            follow = self.store.add_message(self.chat,"user","next")
            branch = self.store.branch(self.chat,follow)
        copied = self.store.messages(branch)[0]
        self.assertEqual(copied["created_at"],original["created_at"])
        self.assertEqual(message_stamp(copied),message_stamp(original))
        self.assertIn("01/01/2027 00:00:01",self.store.export(branch))
        reopened = ChatStore(self.tmp.name); self.addCleanup(reopened.close)
        self.assertEqual(message_stamp(reopened.messages(self.chat)[0]),message_stamp(original))

    def test_local_context_uses_live_date_despite_old_message(self):
        self.store.add_message(self.chat,"assistant","Date: 2023-10-05")
        with patch("apollo_report_clock.local_stamp", return_value=STAMP):
            packet = build_chat_context(self.store,self.chat,"What is the date?")
        self.assertIn("LIVE APPLICATION CLOCK",packet["messages"][0]["content"])
        self.assertIn("31/12/2026 23:02",packet["messages"][0]["content"])
        self.assertIn("not evidence of execution",packet["messages"][0]["content"])

    def host(self, question, store=None, chat=None):
        store = store or self.store
        host = SimpleNamespace(busy=False,io_busy=False,composer=Mock(),pending_attachments=[],
                               include_canvas=Mock(),session_store=store,chat_id=chat or self.chat,
                               save_options=Mock(),draft_timer=Mock(),render=Mock(),refresh_sources=Mock(),
                               refresh_chats=Mock(),activity=Mock(),status=Mock(),action_router=Mock(),
                               owner=SimpleNamespace(module_manager=Mock(),speak_apollo_reply=Mock()),
                               _handle_action_request=Mock(return_value=False),
                               _send_self_upgrade=Mock(return_value=False),_send_gateway_prompt=Mock(),
                               effective_inference_backend=lambda:"gateway")
        host.owner.module_manager.get_module.return_value=None
        host.include_canvas.isChecked.return_value=False
        host.composer.text.return_value=question
        host._send_local_clock_or_report=lambda q:method("_send_local_clock_or_report")(host,q)
        return host

    def test_direct_clock_request_bypasses_gateway_and_records_local_time(self):
        host = self.host("no date is 31 12 2026 23:02")
        with patch("apollo_report_clock.local_stamp",return_value=STAMP):
            method("send")(host)
        reply=self.store.messages(self.chat)[-1]
        self.assertIn("31/12/2026 23:02",reply["content"])
        self.assertEqual(reply["metadata"]["backend"],"local_report_clock")
        host._send_gateway_prompt.assert_not_called()
        host._handle_action_request.assert_not_called()
        host.owner.module_manager.get_module.assert_not_called()

    def test_receipt_status_read_only_and_temporary_chat_private(self):
        self.store.add_message(self.chat,"assistant","Work receipt",metadata={
            "backend":"local_action_router","action_receipt":{"route":"learning","id":"actual"}})
        host=self.host("upgrade progress log")
        host.action_router.summary.return_value="RUNNING · 2 saved batches"
        method("send")(host)
        host.action_router.control.assert_called_once_with({"route":"learning","id":"actual"},"status")
        self.assertIn("RUNNING · 2 saved batches",self.store.messages(self.chat)[-1]["content"])
        temp=ChatStore(self.tmp.name,temporary=True); self.addCleanup(temp.close)
        host=self.host("upgrade progress log",temp,temp.new_chat())
        method("send")(host)
        host.action_router.control.assert_not_called()
        host.owner.module_manager.get_module.assert_not_called()
        host.owner.speak_apollo_reply.assert_not_called()
        self.assertIn("Temporary chat",temp.messages(host.chat_id)[-1]["content"])

    def test_missing_receipt_no_fabricated_work_and_no_gateway(self):
        host=self.host("are you currently fine-tuning your model")
        method("send")(host)
        self.assertIn("No verified work receipt",self.store.messages(self.chat)[-1]["content"])
        host._send_gateway_prompt.assert_not_called()
        host.action_router.control.assert_not_called()


if __name__ == "__main__":
    unittest.main()
