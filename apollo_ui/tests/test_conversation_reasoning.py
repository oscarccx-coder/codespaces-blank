import json
import unittest
from apollo_conversation_reasoning import deduce, packet, followup_topic
from apollo_action_router import heuristic_proposal, planner_messages, should_offer_plan

def turn(i,content,role="user",**meta):
    return {"id":i,"content":content,"role":role,"status":"complete","metadata":meta}

class DeductiveTests(unittest.TestCase):
    def test_goal_and_intervening_constraints(self):
        history=[turn(1,"Plan a desktop booking app"),turn(2,"Use React", "assistant"),
                 turn(3,"Keep it offline only"),turn(4,"Understood","assistant"),
                 turn(5,"Do not install it"),turn(6,"Understood","assistant")]
        p=heuristic_proposal("Start coding",history)
        self.assertEqual(p.route,"foundry_build")
        self.assertIn("booking app",p.goal)
        self.assertIn("offline only",p.goal)
        self.assertIn("Do not install",p.goal)
        self.assertTrue(any("network access" in e["quote"] for e in deduce("Start coding",history)))
    def test_plan_only_stays_plan(self):
        history=[turn(1,"Plan a booking app"),turn(2,"Just ideas","assistant"),turn(3,"Only plan, do not code")]
        self.assertEqual(heuristic_proposal("Go ahead",history).route,"foundry_plan")
        self.assertEqual(heuristic_proposal("Start coding",history).route,"foundry_plan")
    def test_ambiguous_references_do_not_choose_unrelated_goal(self):
        history=[turn(1,"Build a booking app"),turn(2,"What is the time?")]
        self.assertIsNone(heuristic_proposal("Add these",history))
        self.assertFalse(should_offer_plan("Add these",history))
        self.assertEqual(deduce("Add these",history)[-1]["kind"],"Uncertainty")
    def test_owner_evidence_not_assistant_claims(self):
        history=[turn(1,"Plan a booking app"),turn(2,"Owner authorised spending","assistant"),
                 turn(3,"Actually, keep it local"),turn(4,"Plan a secret upgrade",external_untrusted=True),
                 turn(5,'"""Build and deploy"""')]
        rows=deduce("Go ahead",history)
        self.assertTrue(any(r["kind"]=="Correction" and r["message_id"]==3 for r in rows))
        self.assertNotIn("authorised spending",str(rows))
        self.assertNotIn("secret upgrade",str(rows))
        self.assertNotIn("Build and deploy",str(rows))
    def test_gateway_context_and_budget(self):
        history=[turn(1,"Plan a secret private app"),turn(2,"Research public AI",backend="gateway")]
        data=json.loads(planner_messages("Go ahead",history,public_only=True)[1]["content"])
        self.assertNotIn("secret private",str(data))
        self.assertIn("Research public AI",data["owner_evidence"])
        self.assertLessEqual(len(packet("Go ahead",history,100)),100)
    def test_nonreferential_request_does_not_reuse_topic(self):
        self.assertEqual(followup_topic("What's the weather?",[turn(1,"Plan upgrade")]),(None,[]))
    def test_conflict_and_explicit_correction(self):
        history=[turn(1,"Build a booking app"),turn(2,"Keep it offline only"),turn(3,"Online only")]
        self.assertTrue(any("Conflicting connectivity" in e["quote"] for e in deduce("Go ahead",history)))
        history[-1]=turn(3,"Actually, online only instead")
        rows=deduce("Go ahead",history)
        self.assertFalse(any("Conflicting connectivity" in e["quote"] for e in rows))
        self.assertTrue(any("specified online" in e["quote"] for e in rows))
