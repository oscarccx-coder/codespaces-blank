from pathlib import Path
import tempfile
import unittest
from apollo_self_upgrade import SelfUpgradeStore, checked_rel, UpgradeError
from apollo_upgrade_pretest import audit, pretest, candidate_id
from apollo_foundry_sandbox import snapshot_fingerprint
from apollo_workflows import WorkflowStore
from apollo_action_router import heuristic_proposal

class CandidatePretestTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.original=(Path(__file__).resolve().parents[1]/"apollo_model_memory.py").read_bytes()
        self.source=self.root/"apollo_model_memory.py";self.source.write_bytes(self.original)
        self.store=SelfUpgradeStore(self.root)
        self.proposal=self.store.stage("Test change","Test regression harness",[{"path":self.source.name,"content":self.original.decode()+"\n# candidate\n"}])
        self.ident=Path(self.proposal["folder"]).name
        self.calls=[]
    def runner(self,root,kind):
        self.assertEqual(kind,"unit")
        self.assertTrue((root/"tests"/"test_pretest.py").is_file())
        self.calls.append((root/self.source.name).read_bytes())
        self.assertFalse((root/"storage").exists())
        return {"status":"passed","executed_project_code":True,"source_digest":snapshot_fingerprint(root),"output":"Ran 3 tests in 0.01s\nOK"}
    def test_source_matched_baseline_candidate_and_no_install(self):
        result=pretest(self.store,audit(self.store,self.ident),runner=self.runner)
        self.assertTrue(result["contract_passed"])
        self.assertEqual(self.calls,[self.original,self.original+b"\n# candidate\n"])
        self.assertEqual(self.source.read_bytes(),self.original)
        self.assertFalse(result["applied"])
        self.assertFalse(result["release_approved"])
    def test_baseline_failure_does_not_run_candidate(self):
        def fail(root,kind):
            self.calls.append(root)
            return {"status":"unavailable","executed_project_code":False}
        result=pretest(self.store,audit(self.store,self.ident),runner=fail)
        self.assertEqual(result["status"],"baseline_unavailable")
        self.assertEqual(len(self.calls),1)
        self.assertIsNone(result["candidate"])
    def test_zero_or_mismatched_receipt_rejected(self):
        def invalid(root,kind):
            return {"status":"passed","executed_project_code":True,"source_digest":"wrong","output":"Ran 0 tests"}
        self.assertFalse(pretest(self.store,audit(self.store,self.ident),runner=invalid)["contract_passed"])
    def test_unsupported_not_executed(self):
        p=self.root/"apollo_demo.py";p.write_text("X=1")
        staged=self.store.stage("Other","No maintained harness",[{"path":p.name,"content":"X=2"}])
        result=pretest(self.store,audit(self.store,Path(staged["folder"]).name),runner=self.runner)
        self.assertEqual(result["status"],"unsupported")
        self.assertEqual(self.calls,[])
    def test_source_drift_blocks(self):
        receipt=audit(self.store,self.ident); self.source.write_bytes(b"changed")
        with self.assertRaises(ValueError):pretest(self.store,receipt,runner=self.runner)
        self.assertEqual(self.calls,[])
    def test_owner_only_exact_route(self):
        workflows=WorkflowStore(self.root,memory=True);self.addCleanup(workflows.close)
        goal="candidate "+self.ident
        with self.assertRaises(PermissionError):workflows.start("self_upgrade_pretest",goal)
        with self.assertRaises(ValueError):workflows.start("self_upgrade_pretest","candidate random",owner_confirmed=True)
        with self.assertRaises(PermissionError):workflows.start("self_upgrade_pretest",goal,owner_confirmed=True,web_allowed=True)
        self.assertEqual(workflows.start("self_upgrade_pretest",goal,owner_confirmed=True)["state"],"QUEUED")
        self.assertEqual(heuristic_proposal("Pre-test "+goal).route,"self_upgrade_pretest")
        with self.assertRaises(UpgradeError):checked_rel("apollo_upgrade_pretest.py")
