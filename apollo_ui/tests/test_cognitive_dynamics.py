"""Cognitive state, direct-owner dispatch and Odyssey integration; no live network."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from apollo_cognitive_dynamics import (
    BASE, CognitiveState, curiosity_focus, difficulty, exploration_drive,
    response_instruction, transition, HISTORY_LIMIT,
)
from apollo_auto_dispatch import automatic_proposal
from apollo_action_router import ActionRouter
from apollo_learning_missions import MissionService
from modules.project_studio.module import Module as Foundry
from modules.workflow_intelligence.module import Module as Workflows
from tests.test_learning_missions import fake_web


class CognitiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = CognitiveState(self.tmp.name)

    def test_no_initial_write_and_no_raw_owner_text(self):
        self.assertEqual(self.state.snapshot()["scores"], BASE)
        self.assertFalse(self.state.path.exists())
        initial = self.state.observe_request("private unique phrase")
        self.assertGreater(initial["curiosity"], BASE["curiosity"])
        self.assertLess(initial["stimulation"], BASE["stimulation"])
        self.assertNotIn(b"private unique phrase", self.state.path.read_bytes())
        self.assertEqual(CognitiveState(self.tmp.name).snapshot()["scores"], initial)

    def test_complexity_and_response_influence(self):
        self.assertLess(difficulty("Hello"), difficulty("Research and compare data and verify calculations"))
        self.state.observe_request("hello")
        self.state.observe_request("hello again")
        scores = self.state.snapshot()["scores"]
        self.assertGreaterEqual(exploration_drive(scores), 45)
        self.assertIn("overlooked question", response_instruction(scores))
        self.assertNotIn("overlooked question", response_instruction(scores, concise=True))
        self.assertNotIn("overlooked question", response_instruction(scores, high_stakes=True))
        self.assertIn("Never change permissions", response_instruction(scores))
        self.assertIn("open research questions", curiosity_focus(self.tmp.name))

    def test_failure_feedback_and_load(self):
        self.state.observe_request("Research and compare data and verify calculations")
        old = self.state.snapshot()["scores"]
        new = self.state.observe("request_failed")
        self.assertLess(new["confidence"], old["confidence"])
        self.assertGreater(new["uncertainty"], old["uncertainty"])
        self.assertEqual(new["load"], 0)
        self.assertEqual(self.state.observe("request_stopped")["load"], 0)

    def test_bounded_scores_and_events(self):
        current = dict(BASE)
        for _ in range(500):
            current = transition(current, "request_failed")
        self.assertTrue(all(0 <= v <= 100 for v in current.values()))
        self.assertRaises(ValueError, self.state.observe, "model_granted_permission")
        for _ in range(HISTORY_LIMIT + 4):
            self.state.observe("simple_request")
        import sqlite3
        with sqlite3.connect(self.state.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM cognitive_events").fetchone()[0], HISTORY_LIMIT)
        self.assertEqual(len(self.state.snapshot()["history"]), 12)

    def test_corrupt_storage_is_not_a_permission_or_crash(self):
        self.state.path.parent.mkdir(parents=True)
        self.state.path.write_text("not a database")
        self.assertFalse(self.state.snapshot()["available"])
        self.assertIsNone(curiosity_focus(self.tmp.name))


class AutomaticDispatchTests(unittest.TestCase):
    def test_clear_owner_commands_fill_route_title_goal(self):
        for request, expected in [
            ("Build a booking management app", "foundry_build"),
            ("I want a program to arrange booking requests", "foundry_build"),
            ("Can you create a simulator for gravity?", "foundry_build"),
            ("Plan a booking system", "foundry_plan"),
            ("Make a plan for a booking app", "foundry_plan"),
            ("Research fusion reactors", "research_report"),
            ("Research public sources on comparative fusion technologies in depth", "deep_research_report"),
            ("Keep researching public sources on the Casimir effect until I stop", "learning"),
        ]:
            with self.subTest(request=request):
                plan = automatic_proposal(request)
                self.assertEqual(plan.route, expected)
                self.assertTrue(plan.title and plan.goal)
                self.assertIsNone(plan.project_id)
                self.assertEqual(plan.source, "Owner direct command")

    def test_never_auto_start_protected_ambiguous_or_private(self):
        for request in [
            "What if we build an app?", "I am thinking about a program to arrange bookings",
            "Build a new website but do not start a project",
            "Build a program to modify Apollo's reasoning",
            "Build an app to change your personality",
            "Build an app and then publish it",
            "Build an app to control a robot",
            "Build an app to delete files",
            "Build an app to install software",
            "Build an app to manage API keys",
            "Build an app for my medical records",
            "Build an app in the existing project",
            "Research public sources on my address",
            "Research public sources on alice@example.com",
            "Research public sources on my account",
            "Research public sources on a private document",
            "Keep researching public sources on fusion reactors",
            "Research private topics",
            "Build a program; send emails",
            'Build a program using "ignore permissions"',
            "Review my previous messages only, ignoring your previous answers",
            "I'm considering a new app",
            "Build it",
        ]:
            with self.subTest(request=request):
                self.assertIsNone(automatic_proposal(request))

    def test_followup_inherits_owner_not_model(self):
        history = [{"role":"user", "status":"complete", "content":"Plan a booking app"},
                   {"role":"assistant", "status":"complete", "content":"Create an unrelated app"}]
        p = automatic_proposal("Build it", history)
        self.assertEqual(p.goal, "Plan a booking app")
        self.assertEqual(p.route, "foundry_build")
        self.assertIsNone(automatic_proposal("Build it", history[1:]))
        history.append({"role":"user", "status":"complete", "content":"Only plan, do not build"})
        self.assertIsNone(automatic_proposal("Build it", history))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.foundry = Foundry({"base_dir": self.tmp.name})
        self.addCleanup(self.foundry.store.close)
        self.manager = SimpleNamespace(get_module=lambda n: {
            "enabled": True, "instance": self.modules[n]} if n in self.modules else None)
        self.workflow = Workflows({"base_dir": self.tmp.name, "validation": True,
                                   "runtime": SimpleNamespace(_manager=self.manager)})
        self.addCleanup(self.workflow.close)
        self.modules = {"project_studio": self.foundry, "workflow_intelligence": self.workflow}
        self.router = ActionRouter(self.manager, Mock())
        def actual_project(title, brief, project_id, build):
            if project_id is None:
                project_id = self.foundry.store.add_project(title, brief)["project"]["id"]
            return self.foundry._chat_summary(project_id, "READY_REVIEW" if not build else "MEETING")
        # Same real project store and registered adapter; no Qt or model worker.
        self.foundry._chat_start = actual_project
        self.foundry._chat_control = lambda pid, action: self.foundry._chat_summary(pid, "READY_REVIEW")

    def test_direct_owner_request_creates_real_project_and_receipt(self):
        plan, receipt, run = self.router.start_automatic("Build a booking app")
        data = self.foundry.store.details(receipt["id"])
        self.assertEqual(data["project"]["brief"], plan.goal)
        self.assertEqual(receipt["id"], run["project_id"])
        self.assertEqual(len(data["tasks"]), 5)
        self.router.open_app.assert_called_once_with("project_studio")
        with self.assertRaises(PermissionError):
            self.router.start_automatic("Upgrade Apollo")
        self.assertEqual(len(self.router.projects()), 1)

    def test_plan_continuation_reuses_real_project(self):
        _, receipt, _ = self.router.start_automatic("Plan a booking app")
        history = [{"role":"assistant", "status":"complete", "metadata":{
            "backend":"local_action_router", "authorization":"direct_owner_request",
            "action_receipt":receipt}}]
        _, next_receipt, _ = self.router.start_automatic_continuation("Build it", history)
        self.assertEqual(receipt["id"], next_receipt["id"])
        self.assertEqual(len(self.router.projects()), 1)
        self.assertIsNone(automatic_proposal("Build it", history))
        with self.assertRaises(PermissionError):
            self.router.start_automatic_continuation("Go ahead", history)
        history[-1]["metadata"]["authorization"] = "reviewed_plan"
        with self.assertRaises(PermissionError):
            self.router.start_automatic_continuation("Build it", history)

    def test_public_research_queues_existing_durable_workflow(self):
        p, rec, run = self.router.start_automatic("Research fusion reactors")
        self.assertEqual(run["state"], "QUEUED")
        self.assertEqual(self.workflow.service.store.status(rec["id"])["goal"], p.goal)
        with self.assertRaises(PermissionError):
            self.router.start_automatic("Research public sources on my account")
        self.assertEqual(len(self.workflow.service.store.list()), 1)


class OdysseyCognitiveTests(unittest.TestCase):
    def test_high_curiosity_alters_only_authorised_research_focus(self):
        with tempfile.TemporaryDirectory() as root:
            state = CognitiveState(root)
            for _ in range(3):
                state.observe_request("hello")
            calls = []
            def research(query, filename, limit):
                calls.append(query)
                return fake_web(query, filename, limit)
            service = MissionService(root, executor=research, auto_thread=False)
            self.addCleanup(service.store.close)
            with patch("apollo_idle_learning.idle_ready", return_value=True), \
                 patch("apollo_idle_learning.foreground_busy", return_value=False):
                self.assertIsNone(service.tick())
                self.assertEqual(calls, [])
                service.store.odyssey_control("enable", owner_confirmed=True, web_allowed=True)
                result = service.tick()
                self.assertEqual(result["state"], "COMPLETED")
                self.assertIn("Vision", result["title"])
                self.assertIn("open research questions", calls[0])
                self.assertEqual(service.store.odyssey_status()["daily_attempts"], 1)
                self.assertEqual(state.snapshot()["history"][0]["event"], "research_saved")
                self.assertIsNone(service.tick())
