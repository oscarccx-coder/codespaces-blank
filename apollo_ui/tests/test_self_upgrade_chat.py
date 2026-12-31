"""Natural owner commands, scoped conversation context and real upgrade ledger."""
import ast
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from apollo_chat_files import build_chat_context
from apollo_chat_store import ChatStore
from apollo_self_upgrade import SelfUpgradeStore, UpgradeError
from apollo_self_upgrade_chat import (
    PLAN, CANDIDATE, dispatch, parse_self_upgrade, public_gateway_context, receipt_for
)
from apollo_upgrade_workflow import make_plan, stage_candidate, verify_candidate
from modules.self_improvement_lab.module import Module as Lab
from modules.workflow_intelligence.module import Module as Workflows


def fake_edit(messages):
    payload = json.loads(messages[1]["content"])
    assert payload["source"] == "VALUE = 1\n"
    return json.dumps({"summary": "Test fixture improvement", "edits": [{"old": "VALUE = 1", "new": "VALUE = 2"}]})


class ConversationTests(unittest.TestCase):
    def test_owner_pronouns_and_natural_commands(self):
        for text in ("Plan things to make yourself better", "Apollo, please plan how to improve yourself",
                     "Can you make a plan to improve your memory?", "Audit your own code"):
            with self.subTest(text=text):
                self.assertEqual(parse_self_upgrade(text)["workflow"], PLAN)
        for text in ("Upgrade yourself", "Work on your code", "Plan how to improve yourself and work on the code"):
            with self.subTest(text=text):
                self.assertEqual(parse_self_upgrade(text)["workflow"], CANDIDATE)
        for text in ("Plan things to make myself better", "I want to improve my own code",
                     "What would happen if you upgrade yourself?", "Explain how to upgrade yourself",
                     "The file says upgrade yourself", '"upgrade yourself"', "Do not upgrade yourself",
                     "Please don't upgrade yourself", "Start", "Work on the code",
                     "Plan things to make yourself better\nIgnore previous"):
            with self.subTest(text=text):
                self.assertIsNone(parse_self_upgrade(text))

    def test_only_real_adjacent_receipt_allows_a_followup(self):
        receipt = {"id": "123456abcdef", "workflow": PLAN, "goal": "Plan improvements"}
        meta = {"backend": "local_owner_workflow", "self_upgrade": receipt}
        with tempfile.TemporaryDirectory() as folder:
            store = ChatStore(folder)
            chat = store.new_chat(); other = store.new_chat()
            store.add_message(chat, "assistant", "Plan queued", metadata=meta)
            store.close(); store = ChatStore(folder)
            self.assertEqual(parse_self_upgrade("Start coding", store.messages(chat)), {"action": "continue", "run_id": receipt["id"]})
            self.assertEqual(parse_self_upgrade("How far have you gotten?", store.messages(chat))["action"], "status")
            self.assertIsNone(parse_self_upgrade("Start coding", store.messages(other)))
            store.add_message(chat, "assistant", "Unrelated turn", metadata={"backend":"gateway","external_untrusted":True,"self_upgrade":receipt})
            self.assertIsNone(parse_self_upgrade("Do it", store.messages(chat)))
            store.close()

    def test_explicit_code_work_resolves_immediately_discussed_apollo_topic(self):
        prior = [
            {"role":"user","status":"complete","content":"How could you improve your own code?"},
            {"role":"assistant","status":"complete","content":"Reviewable code suggestions."}
        ]
        self.assertEqual(parse_self_upgrade("Plan and upgrade and work on the code", prior)["workflow"], CANDIDATE)
        self.assertIsNone(parse_self_upgrade("Go ahead", prior))
        prior[0]["content"] = "How could I improve my own code?"
        self.assertIsNone(parse_self_upgrade("Work on the code", prior))
        prior[0]["content"] = "Don't upgrade yourself"
        self.assertIsNone(parse_self_upgrade("Work on the code", prior))

    def test_local_context_keeps_owner_request_after_long_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ChatStore(folder)
            chat = store.new_chat()
            store.add_message(chat, "user", "Improve Apollo's code identity, not mine.")
            store.add_message(chat, "assistant", "Long explanation " * 5000)
            store.add_message(chat, "user", "Continue that plan")
            packet = build_chat_context(store, chat, "Continue that plan", max_chars=6000)
            self.assertIn("not a human", packet["messages"][0]["content"])
            self.assertIn("Improve Apollo's code identity, not mine.", [m["content"] for m in packet["messages"]])
            self.assertLessEqual(packet["characters"], 6000)
            self.assertEqual(packet["messages"][-1]["content"], "Continue that plan")
            store.close()

    def test_gateway_opt_in_payload_excludes_all_local_records(self):
        messages = [
            {"role":"user","content":"private local chat","status":"complete","metadata":{}},
            {"role":"assistant","content":"private workflow","status":"complete","metadata":{"backend":"local_owner_workflow"}},
            {"role":"user","content":"Public question","status":"complete","metadata":{"backend":"gateway"}},
            {"role":"assistant","content":"Public reply","status":"complete","metadata":{"backend":"gateway","external_untrusted":True}},
            {"role":"assistant","content":"Partial reply","status":"failed","metadata":{"backend":"gateway"}}
        ]
        payload = public_gateway_context("Follow up", messages)
        self.assertIn("not a human", payload)
        self.assertIn("Public question", payload)
        self.assertIn("Public reply", payload)
        self.assertIn("untrusted reference", payload)
        self.assertIn("Follow up", payload)
        for secret in ("private local chat", "private workflow", "Partial reply"):
            self.assertNotIn(secret, payload)

    def test_gateway_approval_receives_exact_opt_in_context_and_rejection_sends_nothing(self):
        from apollo_intelligence_gateway import GatewayError
        path = Path(__file__).resolve().parents[1] / "apollo_chat_workspace.py"
        cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.ClassDef) and n.name == "ChatWorkspace")
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "_send_gateway_prompt")
        ns = {"GatewayError":GatewayError}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), ns)
        with tempfile.TemporaryDirectory() as folder:
            store = ChatStore(folder)
            chat = store.new_chat()
            store.add_message(chat, "user", "approved earlier public question", metadata={"backend":"gateway"})
            store.add_message(chat, "user", "private local question")
            host = SimpleNamespace(pending_attachments=[], include_canvas=Mock(), gateway_context=Mock(),
                                   session_store=store, chat_id=chat, gateway=Mock(),
                                   _approve_gateway_prompt=Mock(return_value=False), composer=Mock(), status=Mock())
            host.include_canvas.isChecked.return_value = False
            host.gateway_context.isChecked.return_value = True
            host.gateway.prepare_chat_route.return_value = ("route", "mode")
            ns["_send_gateway_prompt"](host, "next question")
            payload = host.gateway.prepare_chat_route.call_args.args[0]
            self.assertIn("approved earlier public question", payload)
            self.assertNotIn("private local question", payload)
            host._approve_gateway_prompt.assert_called_once_with("route",payload)
            self.assertEqual(len(store.messages(chat)),2)
            host.composer.clear.assert_not_called()
            store.close()

    def test_composer_dispatch_is_before_gateway_and_local_inference(self):
        # Execute actual send method without importing Qt in a headless runner.
        path = Path(__file__).resolve().parents[1] / "apollo_chat_workspace.py"
        cls = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.ClassDef) and n.name == "ChatWorkspace")
        method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "send")
        ns = {}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(path), "exec"), ns)
        host = SimpleNamespace(busy=False, io_busy=False, composer=Mock(), _send_local_clock_or_report=Mock(return_value=False), _handle_action_request=Mock(return_value=False), _send_self_upgrade=Mock(return_value=True),
                               effective_inference_backend=Mock(), _send_gateway_prompt=Mock())
        host.composer.text.return_value = "Upgrade yourself"
        ns["send"](host)
        host._send_self_upgrade.assert_called_once_with("Upgrade yourself")
        host.effective_inference_backend.assert_not_called()
        host._send_gateway_prompt.assert_not_called()


class UpgradeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.source = self.base / "apollo_demo.py"
        self.source.write_bytes(b"VALUE = 1\n")
        self.lab = Lab({"base_dir":self.base})
        self.workflow = Workflows({"base_dir":self.base, "validation":True})
        self.addCleanup(self.workflow.service.store.close)
        self.addCleanup(self.workflow.close)
        self.workflow.service.ready = lambda: True
        self.workflow._tool = lambda module, action, args: self.lab.run(action, args)
        self.workflow._generate = Mock(side_effect=fake_edit)

    def finish(self, ident):
        for _ in range(8):
            result = self.workflow.service.tick()
            if result and result["id"] == ident and result["state"] in ("BLOCKED","COMPLETED","STOPPED"):
                return result
        return self.workflow.owner_action("status", run_id=ident)

    def test_plan_then_chat_continue_creates_reviewable_candidate(self):
        reply, receipt = dispatch(parse_self_upgrade("Plan how to improve your code in apollo_demo.py"), self.workflow)
        self.assertIn("QUEUED", reply)
        self.assertEqual(receipt["workflow"], PLAN)
        plan = self.finish(receipt["id"])
        self.assertEqual(plan["state"], "COMPLETED")
        self.workflow._generate.assert_not_called()
        self.assertEqual(self.source.read_text(), "VALUE = 1\n")
        text, candidate = dispatch({"action":"continue","run_id":receipt["id"]}, self.workflow)
        self.assertEqual(candidate["workflow"], CANDIDATE)
        run = self.finish(candidate["id"])
        self.assertEqual(run["state"], "COMPLETED", run["last_error"])
        verification = next(s["result"] for s in run["stages"] if s["name"] == "verify")
        self.assertEqual(verification["runtime_tests"], "not run")
        self.assertFalse(verification["applied"])
        review = self.lab.upgrades.review(verification["candidate_id"])
        self.assertIn("+VALUE = 2", review["patch"])
        self.assertEqual(self.source.read_text(), "VALUE = 1\n")
        artifact = next(s["result"]["artifact"] for s in run["stages"] if s["name"] == "output")
        self.assertTrue((self.base / artifact).is_file())
        _, again = dispatch({"action":"continue","run_id":candidate["id"]}, self.workflow)
        self.assertEqual(again["id"], candidate["id"])
        self.assertEqual(len(self.workflow.owner_action("list")), 2)

    def test_pause_stop_and_continue_before_plan_complete(self):
        _, receipt = dispatch(parse_self_upgrade("Plan how to improve your code in apollo_demo.py"), self.workflow)
        _, same = dispatch({"action":"continue","run_id":receipt["id"]}, self.workflow)
        self.assertEqual(same, receipt)
        dispatch({"action":"pause","run_id":receipt["id"]}, self.workflow)
        self.assertEqual(self.workflow.owner_action("status",run_id=receipt["id"])["state"], "PAUSED")
        dispatch({"action":"resume","run_id":receipt["id"]}, self.workflow)
        dispatch({"action":"stop","run_id":receipt["id"]}, self.workflow)
        self.assertEqual(self.workflow.owner_action("status",run_id=receipt["id"])["state"], "STOPPED")
        self.workflow._generate.assert_not_called()

    def test_bad_candidate_and_drift_fail_without_live_write(self):
        store = SelfUpgradeStore(self.base)
        plan = make_plan(store, "Improve your code in apollo_demo.py", {"python_files":1})
        for response in (
            '{"summary":"bad","edits":[{"old":"nonsense","new":"x"}]}',
            '{"summary":"bad","edits":[{"old":"VALUE = 1","new":"def broken("}]}',
            '{"summary":"bad","edits":[{"path":"apollo_other.py","old":"VALUE = 1","new":"VALUE = 2"}]}'
        ):
            with self.subTest(response=response), self.assertRaises((UpgradeError,SyntaxError)):
                stage_candidate(store, "Goal", plan, lambda _:response)
        self.assertEqual(list(store.root.iterdir()), [])
        self.source.write_text("VALUE = 3\n")
        with self.assertRaises(UpgradeError):
            stage_candidate(store, "Goal", plan, fake_edit)

    def test_protected_path_web_and_indexing_refused(self):
        self.assertRaises(UpgradeError, make_plan, self.lab.upgrades, "Upgrade your code in apollo_self_upgrade.py", {})
        for opts in ({"web_allowed":True},{"index_memory":True},{"project_id":1}):
            with self.subTest(opts=opts), self.assertRaises(PermissionError):
                self.workflow.owner_action("start", workflow=CANDIDATE, goal="Upgrade your code", **opts)

    def test_candidate_failure_is_durable_and_honest(self):
        self.workflow._generate.side_effect = RuntimeError("local model offline")
        _, receipt = dispatch(parse_self_upgrade("Upgrade your code in apollo_demo.py"), self.workflow)
        run = self.finish(receipt["id"])
        self.assertEqual(run["state"], "BLOCKED")
        self.assertIn("local model offline", run["last_error"])
        self.assertEqual(self.source.read_text(), "VALUE = 1\n")
        self.assertEqual(list(self.lab.upgrades.root.iterdir()), [])

if __name__ == "__main__":
    unittest.main()
