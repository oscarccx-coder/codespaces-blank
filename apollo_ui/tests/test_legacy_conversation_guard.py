"""Regression coverage for legacy File Builder routing and owner-only recall.

Extract the actual worker class methods headlessly, like the repository's
existing composer-dispatch test. No real projects, model or tool calls run.
"""
import ast
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from apollo_action_router import conversation_only_reason, heuristic_proposal, should_offer_plan
from apollo_chat_files import build_chat_context
from apollo_chat_store import ChatStore
from apollo_conversation_reasoning import working_memory_packet

RECALL = ("Review my previous messages only, ignoring your own previous answers. "
          "List the equipment I already own, my maximum budget, my intended objective "
          "and any restrictions I gave you. State which information I have not provided. "
          "Do not make recommendations yet.")
CORRECT = ("You've made some mistakes in your previous response. Review everything we've discussed, "
           "identify what you've overlooked, check your calculations and revise your recommendations. "
           "Explain why you made those mistakes and how you could prevent them next time.")
FIRST = ("I am considering building a robotic arm using motors salvaged from an old printer and a Raspberry Pi. "
         "Let's discuss the possibilities. Do not start a project or create a work order.")
BUDGET = ("I have a budget of £30 for the first prototype, and I want you to eventually be able to see what "
          "the arm is doing. Given what we've already discussed, which components should we prioritise and why?")

def worker_class():
    path = Path(__file__).resolve().parents[1] / "workers.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ChatTask")
    kept = {
        "_last_user_text", "_project_name_from_message", "_project_name_mentioned",
        "_project_edit_intent", "_looks_like_project_edit_followup", "_adjacent_project_turn",
        "_project_update_target", "_is_retry_phrase", "_explicit_project_update",
        "_looks_like_real_file_build_request", "_looks_like_module_build_request",
        "_looks_like_project_to_module_request", "_run_with_modules", "_select_tools",
    }
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in kept]
    cls.bases = []
    ns = {"re": re}
    exec(compile(ast.Module(body=[cls], type_ignores=[]), str(path), "exec"), ns)
    return ns["ChatTask"]

class LegacyRoutingTests(unittest.TestCase):
    def worker(self, question, prior=()):
        w = worker_class()()
        w.owner_text = question
        w.messages = list(prior) + [{"role":"user", "content":question}]
        w._workspace_projects = Mock(return_value=["GravityLab", "Other"])
        w._persistent_active_project = Mock(return_value="GravityLab")
        w._normal_stream = Mock(return_value="actual conversational answer")
        w.module_manager = Mock()
        w._cancelled = False
        # Legacy path must not even select a stale target on a read-only turn.
        w._resolved_user_request = Mock(return_value=question)
        return w

    def test_exact_recall_and_correction_are_read_only_at_both_layers(self):
        for q in (RECALL, CORRECT, FIRST, BUDGET):
            with self.subTest(q=q):
                self.assertTrue(conversation_only_reason(q))
                self.assertFalse(should_offer_plan(q))
                self.assertIsNone(heuristic_proposal(q, forced=True))
                w = self.worker(q)
                self.assertIsNone(w._explicit_project_update())
                self.assertEqual(w._run_with_modules(), "actual conversational answer")
                self.assertEqual(w._select_tools([{"function":{"name":"file_builder__write_files"}}]), [])
                w._workspace_projects.assert_not_called()
                w._persistent_active_project.assert_not_called()
                w._normal_stream.assert_called_once_with(w.messages)
                self.assertEqual(w.module_manager.mock_calls, [])

    def test_no_substring_or_negated_action_matches(self):
        for q in ("Make equipment cheaper", "Make recommendations about the UI",
                  "Review the equipment. Do not make recommendations yet.",
                  "Do not update GravityLab", "What about fixing the UI?",
                  "What is an API?"):
            with self.subTest(q=q):
                self.assertFalse(worker_class()._looks_like_project_edit_followup(q))
                self.assertIsNone(self.worker(q)._explicit_project_update())

    def test_explicit_named_or_active_project_remains_available(self):
        for q in ("Update GravityLab", "Please add a reset button to GravityLab",
                  "Change the UI in the active project"):
            with self.subTest(q=q):
                w = self.worker(q)
                self.assertEqual(w._explicit_project_update()["project"], "GravityLab")

    def test_implicit_edit_needs_adjacent_owner_evidence(self):
        named = [{"role":"user","content":"Build a Python project called GravityLab"},
                 {"role":"assistant","content":"Created workspace/GravityLab"}]
        w = self.worker("Add a reset button", named)
        self.assertEqual(w._explicit_project_update()["project"], "GravityLab")
        w._persistent_active_project.assert_not_called()
        unrelated = named + [{"role":"user","content":"What is the weather?"},
                             {"role":"assistant","content":"Fine weather."}]
        w = self.worker("Add a reset button", unrelated)
        self.assertIsNone(w._explicit_project_update())
        w._persistent_active_project.assert_not_called()
        w = self.worker("Add a reset button")
        self.assertIsNone(w._explicit_project_update())
        w._persistent_active_project.assert_not_called()

    def test_multiple_named_projects_are_ambiguous(self):
        w = self.worker("Update GravityLab and Other")
        self.assertIsNone(w._explicit_project_update())
        w._persistent_active_project.assert_not_called()

    def test_explicit_research_and_recommendations_remains_a_work_request(self):
        q = "Investigate public evidence about model retrieval and make recommendations"
        self.assertFalse(conversation_only_reason(q))
        self.assertEqual(heuristic_proposal(q).route, "research_report")

    def test_retry_cannot_replay_a_global_project(self):
        w = self.worker("Try again")
        self.assertIsNone(w._explicit_project_update())
        w._workspace_projects.assert_not_called()
        w = self.worker("Try again", [{"role":"user","content":"Update GravityLab"},
                                       {"role":"assistant","content":"Failed"}])
        self.assertEqual(w._explicit_project_update()["project"],"GravityLab")

    def test_conversion_requires_positive_intent(self):
        cls = worker_class()
        self.assertTrue(cls._looks_like_project_to_module_request("Convert GravityLab into an Apollo module"))
        self.assertFalse(cls._looks_like_project_to_module_request("What is the GravityLab module?"))
        self.assertFalse(cls._looks_like_project_to_module_request("Discuss how to turn it into a module"))

class OwnerContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = ChatStore(self.tmp.name)
        self.addCleanup(self.store.close)
        self.chat = self.store.new_chat()
        self.store.add_message(self.chat, "user", FIRST)
        self.store.add_message(self.chat, "assistant", "Assistant guess: buy a new Raspberry Pi for £40.")
        self.store.add_message(self.chat, "user", BUDGET)
        self.store.add_message(self.chat, "assistant", "Assistant guess: budget is £80; workspace/GravityLab.")

    def test_owner_review_excludes_assistant_memory_canvas_and_other_chats(self):
        other = self.store.new_chat()
        self.store.add_message(other,"user","OTHER CHAT SECRET")
        self.store.add_message(self.chat,"user",RECALL)
        packet = build_chat_context(self.store,self.chat,RECALL,
            memory_packet={"text":"SAVED MEMORY SECRET"},canvas="CANVAS SECRET",canvas_enabled=True)
        serial = json.dumps(packet,ensure_ascii=False)
        for fact in ("£30","Raspberry Pi","motors salvaged","Do not start a project","see what"):
            self.assertIn(fact,serial)
        for excluded in ("Assistant guess","£40","£80","GravityLab","SAVED MEMORY SECRET","CANVAS SECRET","OTHER CHAT SECRET"):
            self.assertNotIn(excluded,serial)
        self.assertTrue(all(m["role"]!="assistant" for m in packet["messages"]))
        self.assertEqual(packet["sources"],[])

    def test_owner_evidence_precedes_long_assistant_text(self):
        self.store.add_message(self.chat,"assistant","irrelevant assistant verbosity "*500)
        question = "Which components should we prioritise and why?"
        self.store.add_message(self.chat,"user",question)
        packet = build_chat_context(self.store,self.chat,question,max_chars=6000)
        system = packet["messages"][0]["content"]
        self.assertIn("Same-chat working memory",system)
        self.assertIn("£30",system)
        self.assertIn("Raspberry Pi",system)
        self.assertNotIn("Assistant guess",system)
        self.assertLessEqual(packet["characters"],6000)

    def test_working_memory_preserves_latest_correction(self):
        turns=[{"id":1,"status":"complete","role":"user","content":"I have a budget of £30."},
               {"id":2,"status":"complete","role":"assistant","content":"Budget is £100."},
               {"id":3,"status":"complete","role":"user","content":"Actually, my budget is £45."}]
        evidence=working_memory_packet("What is my budget?",turns)
        self.assertIn("£30",evidence)
        self.assertIn("£45",evidence)
        self.assertNotIn("£100",evidence)
        self.assertLess(evidence.index("£30"),evidence.index("£45"))

if __name__ == "__main__":
    unittest.main()
