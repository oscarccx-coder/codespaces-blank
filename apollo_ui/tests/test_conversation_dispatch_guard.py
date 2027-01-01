"""Regression cases from the January 2027 Apollo capability assessment.

These tests use no AI provider, tools, or real projects. The separate Qt tests
exercise the integrated ChatWorkspace send and review paths.
"""
import json
import unittest
from unittest.mock import Mock

from apollo_action_router import (
    ActionRouter, Proposal, conversation_only_reason, heuristic_proposal,
    parse_model_proposal, resolve_action_proposal, should_offer_plan,
)

ROBOT = ("I am thinking about building a robotic arm. Let's discuss the idea, "
         "but do not start a project or create a work order.")
QUESTIONS = (
    ROBOT,
    "Actually, I would rather build something that could eventually help you interact "
    "with the physical world. What would you change about your plan?",
    "Three computers in the laboratory have stopped communicating with the server. "
    "All three can communicate with each other, and a fourth computer can still "
    "communicate with the server. What can you deduce, and what would you investigate first?",
    "I have 240 components. I need to build 12 devices that each require 18 components. "
    "Five per cent of my original components are defective and unusable. Can I complete "
    "the project, and how many usable components would remain?",
    "I believe sound harmonics combined with quantum entanglement could create a gateway "
    "to another universe. How would you investigate my theory scientifically?",
    "I want a program for booking requests, but do not create a work order.",
    "We could build a robot, however never start a new project.",
    "Create a website? Let's discuss the idea.",
    "I want you to become better at programming. Present the plan before starting.",
    "Build a robot but don't start yet.",
)

class DispatchGuardTests(unittest.TestCase):
    def test_assessment_prompts_are_conversation_not_work(self):
        for question in QUESTIONS:
            with self.subTest(question=question):
                self.assertTrue(conversation_only_reason(question))
                self.assertIsNone(heuristic_proposal(question))
                self.assertIsNone(heuristic_proposal(question, forced=True))
                self.assertFalse(should_offer_plan(question))

    def test_positive_approved_work_remains_available(self):
        cases = {
            "Build an application for laboratory inventory. Do not modify core files.": "foundry_build",
            "Design a booking system": "foundry_plan",
            "Investigate the evidence for retrieval in depth": "deep_research_report",
            "Plan things to make yourself better": "self_upgrade_plan",
            "Keep researching machine learning until I stop": "learning",
        }
        for question, route in cases.items():
            with self.subTest(question=question):
                self.assertFalse(conversation_only_reason(question))
                self.assertTrue(should_offer_plan(question))
                self.assertEqual(heuristic_proposal(question).route, route)

    def test_chat_model_decision_is_not_overridden(self):
        fallback = heuristic_proposal("Build a robot project")
        self.assertIsNotNone(fallback)
        model_reply = json.dumps(dict(route="chat", goal="", title="", understanding="Discussion"))
        decision = parse_model_proposal(model_reply, "model")
        self.assertIsNone(resolve_action_proposal(decision, fallback))
        self.assertIs(resolve_action_proposal(decision, fallback, forced=True), fallback)
        self.assertIs(resolve_action_proposal(fallback, fallback), fallback)

    def test_dispatch_guard_even_if_confirmation_or_model_is_wrong(self):
        manager = Mock()
        router = ActionRouter(manager, Mock())
        proposed = Proposal("foundry_build", "Build a robot", "Robot", "Model proposal")
        for question in QUESTIONS:
            with self.subTest(question=question):
                with self.assertRaises(PermissionError):
                    router.start(proposed, owner_confirmed=True, original_request=question)
        with self.assertRaises(PermissionError):
            router.start(Proposal("foundry_build", ROBOT, "Robot", "Wrong route"),
                         owner_confirmed=True)
        with self.assertRaises(PermissionError):
            router.start(proposed)
        manager.get_module.assert_not_called()
        router.open_app.assert_not_called()

    def test_followup_cannot_restart_a_discussion_only_goal(self):
        history = [{"role": "user", "status": "complete", "content": ROBOT}]
        self.assertIsNone(heuristic_proposal("Go ahead", history))
        self.assertFalse(should_offer_plan("Go ahead", history))


if __name__ == "__main__":
    unittest.main()
