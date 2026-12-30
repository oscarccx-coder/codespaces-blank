"""Work interpretation remains a proposal; approved dispatch uses real services."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from apollo_action_router import (ActionRouter, Proposal, heuristic_proposal,
    latest_receipt, parse_model_proposal, planner_messages, should_offer_plan)
from apollo_research_report import collect_sources, synthesize, verify, queries_for
from modules.project_studio.module import Module as Foundry
from modules.workflow_intelligence.module import Module as Workflows

QUOTE = "Retrieval combines a question with relevant documents to produce a grounded answer."
GOAL = "Investigate whether retrieval helps improve model answers"


def source_fixture(query, filename, limit):
    return {"source_pages_fetched":2,"saved":{"saved":True,"filename":filename},
            "sources":[{"url":"https://example.org/paper","title":"Paper","text":QUOTE},
                       {"url":"http://127.0.0.1/private","title":"Private","text":QUOTE}]}


def research_model(messages):
    data = json.loads(messages[1]["content"])
    assert len(data["sources"]) == 1
    return json.dumps({"findings":[{"claim":"Retrieval can combine documents and questions.",
                        "source_id":1,"quote":QUOTE}],"limitations":"One independent source, not proof.",
                       "follow_up":"What are the limitations?"})


class InterpretationTests(unittest.TestCase):
    def test_natural_task_and_identity(self):
        examples = [
            ("Plan things to make yourself better","self_upgrade_plan"),
            ("Upgrade yourself and work on your code","self_upgrade_candidate"),
            ("I want a program for managing bookings","foundry_build"),
            ("Plan a booking system","foundry_plan"),
            ("Investigate the evidence for retrieval in depth","deep_research_report"),
            ("Keep researching machine learning until I stop","learning"),
        ]
        for question, route in examples:
            with self.subTest(question=question):
                self.assertEqual(heuristic_proposal(question).route,route)
                self.assertTrue(should_offer_plan(question))
        self.assertFalse(should_offer_plan("What is retrieval?"))
        self.assertFalse(should_offer_plan("Thanks"))
        self.assertTrue(should_offer_plan("I have an idea for how the laboratory should automate repetitive tasks."))

    def test_followup_uses_adjacent_owner_topic(self):
        history=[{"role":"user","status":"complete","content":"Plan a booking application"},
                 {"role":"assistant","status":"complete","content":"We can use a database."}]
        p=heuristic_proposal("Start coding",history)
        self.assertEqual(p.route,"foundry_build")
        self.assertEqual(p.goal,"Plan a booking application")
        self.assertIsNone(heuristic_proposal("Start coding",[]))

    def test_public_planner_excludes_private_history(self):
        history=[{"role":"user","status":"complete","content":"private device key","metadata":{}},
                 {"role":"assistant","status":"complete","content":"public reply","metadata":{"backend":"gateway","external_untrusted":True}}]
        payload=planner_messages("Public research",history,public_only=True)
        self.assertIn("public reply",payload[1]["content"])
        self.assertNotIn("private device key",payload[1]["content"])
        self.assertIn("not a human",payload[0]["content"])

    def test_model_cannot_choose_tools_scope_or_project_id(self):
        fields={"route":"foundry_build","goal":"Create app","title":"App","understanding":"A new app"}
        self.assertEqual(parse_model_proposal(json.dumps(fields),"model").route,"foundry_build")
        for extra in ({"owner_confirmed":True},{"project_id":2},{"tool":"shell"}):
            with self.assertRaises(ValueError):
                parse_model_proposal(json.dumps({**fields,**extra}),"model")
        with self.assertRaises(ValueError):
            parse_model_proposal(json.dumps({**fields,"route":"shell"}),"model")
        self.assertIsNone(parse_model_proposal(json.dumps({**fields,"route":"chat"}),"model"))

    def test_receipt_requires_actual_local_record(self):
        receipt={"route":"foundry_plan","id":7}
        def message(backend):
            return {"role":"assistant","status":"complete","metadata":{"backend":backend,"action_receipt":receipt}}
        self.assertIsNone(latest_receipt([message("gateway")]))
        self.assertEqual(latest_receipt([message("local_action_router")]),receipt)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.fetch=Mock(side_effect=source_fixture)
        self.foundry=Foundry({"base_dir":self.root})
        self.addCleanup(self.foundry.store.close)
        self.manager=SimpleNamespace(execute=lambda m,a,args:self.fetch(**args),
                                      get_module=lambda name:{"enabled":True,"instance":self.modules[name]} if name in self.modules else None)
        self.workflow=Workflows({"base_dir":self.root,"validation":True,
                                 "runtime":SimpleNamespace(_manager=self.manager)})
        self.workflow._generate=research_model
        self.addCleanup(self.workflow.close)
        self.modules={"workflow_intelligence":self.workflow,"project_studio":self.foundry}
        self.open_app=Mock()
        self.router=ActionRouter(self.manager,self.open_app)

    def test_unapproved_cannot_start_work(self):
        p=Proposal("research_report",GOAL,"Research","Public evidence")
        with self.assertRaises(PermissionError):
            self.router.start(p)
        self.assertEqual(self.workflow.service.store.list(),[])
        self.fetch.assert_not_called()
        with self.assertRaises(PermissionError):
            self.foundry.owner_chat_start(title="App",brief="Build an app")
        self.assertEqual(self.foundry.store.list_projects(),[])

    def test_deep_research_runs_real_durable_service(self):
        p=Proposal("deep_research_report",GOAL,"Investigate","Public evidence")
        receipt, run=self.router.start(p,owner_confirmed=True)
        self.assertEqual(run["state"],"QUEUED")
        for _ in range(5):
            run=self.workflow.service.tick()
            if run["state"] in ("COMPLETED","BLOCKED"): break
        self.assertEqual(run["state"],"COMPLETED",run.get("last_error"))
        self.assertEqual(self.fetch.call_count,3)
        self.assertEqual([c.kwargs["query"] for c in self.fetch.call_args_list],queries_for(GOAL,True))
        saved=self.root/run["stages"][-1]["result"]["artifact"]
        report=saved.read_text(encoding="utf-8")
        self.assertIn("https://example.org/paper",report)
        self.assertNotIn("127.0.0.1",report)
        self.assertIn("not independently verified",report)
        self.assertEqual(self.router.control(receipt,"status")["state"],"COMPLETED")

    def test_missing_quote_blocks_report(self):
        self.workflow._generate=lambda msgs: json.dumps({"findings":[{"claim":"Something",
            "source_id":1,"quote":"This made-up quotation was not present in the retrieved evidence."}],
            "limitations":"Unknown","follow_up":"Look again"})
        p=Proposal("research_report",GOAL,"Research","Public evidence")
        receipt,_=self.router.start(p,owner_confirmed=True)
        for _ in range(4):
            run=self.workflow.service.tick()
            if run["state"]=="BLOCKED": break
        self.assertEqual(run["state"],"BLOCKED")
        self.assertFalse((self.root/"storage"/"workflow_outputs"/(receipt["id"]+".md")).exists())

    def test_foundry_handoff_exact_project_and_plan_only(self):
        project=self.foundry.store.add_project("Existing","Existing requirements")["project"]
        pid=project["id"]
        self.foundry._chat_start=Mock(return_value={"project_id":pid,"state":"MEETING","summary":"Started kickoff"})
        p=Proposal("foundry_plan","Plan a booking application","Booking","Plan only",project_id=pid)
        receipt,_=self.router.start(p,owner_confirmed=True)
        self.open_app.assert_called_once_with("project_studio")
        self.foundry._chat_start.assert_called_once_with("Booking","Plan a booking application",pid,False)
        self.assertEqual(receipt["id"],pid)
        self.assertEqual(len(self.foundry.store.list_projects()),1)
        self.foundry._chat_control=Mock(return_value={"state":"PAUSED"})
        self.router.control(receipt,"pause")
        self.foundry._chat_control.assert_called_once_with(pid,"pause")

    def test_assessment_requires_existing_project(self):
        with self.assertRaises(ValueError):
            self.router.start(Proposal("foundry_assessment","Assess readiness","Assess","Read only"),owner_confirmed=True)


try:
    from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QLineEdit
    from PySide6.QtCore import QTimer
except ImportError:
    QApplication=None


@unittest.skipIf(QApplication is None,"Qt unavailable")
class ReviewDialogTests(unittest.TestCase):
    def test_checkbox_required_and_edit_revokes_consent(self):
        from apollo_action_review import review_action
        app=QApplication.instance() or QApplication([])
        outcomes=[]
        def examine():
            dialog=app.activeModalWidget()
            try:
                check=dialog.findChild(QCheckBox,"apolloActionConsent")
                start=dialog.findChild(QPushButton,"primaryAction")
                outcomes.append((check.isChecked(),start.isEnabled()))
                check.setChecked(True)
                outcomes.append(start.isEnabled())
                dialog.findChild(QLineEdit).setText("New title")
                outcomes.append((check.isChecked(),start.isEnabled()))
            finally:
                dialog.reject()
        QTimer.singleShot(0,examine)
        result=review_action(None,Proposal("foundry_plan","Plan an app","App","Plan only"),"Plan an app",[])
        self.assertEqual(outcomes,[(False,False),True,(False,False)])
        self.assertIsNone(result)
