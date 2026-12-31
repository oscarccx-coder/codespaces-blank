"""Notebook records real local receipts, never runs research or candidates."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from apollo_notebook import Notebook, capabilities, md, collect
from apollo_workflows import WorkflowStore
from apollo_learning_missions import MissionStore
from apollo_project_studio import StudioStore
from apollo_suggestions import SuggestionStore
from apollo_self_upgrade import SelfUpgradeStore
from modules.apollo_notebook.module import Module


def records(*names):
    return {name:{"enabled":True,"instance":object()} for name in names}


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.notebook=Notebook(self.base)
        self.all_records=records("apollo_notebook","workflow_intelligence","training_module",
                         "project_studio","learning_missions","self_improvement_lab","memory_bank","suggestion_center")
        self.workflow=WorkflowStore(self.base); self.addCleanup(self.workflow.close)
        self.missions=MissionStore(self.base); self.addCleanup(self.missions.close)
        self.foundry=StudioStore(self.base); self.addCleanup(self.foundry.close)
        self.suggestions=SuggestionStore(self.base); self.addCleanup(self.suggestions.close)

    def test_capabilities_and_examples_have_actual_dependency_states(self):
        caps={c["id"]:c for c in capabilities(records("workflow_intelligence"))}
        self.assertIn("Unavailable",caps["research_report"]["state"])
        self.assertIn("training_module",caps["research_report"]["state"])
        self.assertTrue(caps["self_upgrade_candidate"]["example"])
        caps={c["id"]:c for c in capabilities(self.all_records)}
        self.assertIn("prerequisites untested",caps["self_upgrade_candidate"]["state"])
        self.assertIn("No live Apollo edits",caps["self_upgrade_candidate"]["limits"])

    def test_refresh_persists_workflow_receipts_and_deduplicates(self):
        actual=self.workflow.start("self_upgrade_plan","Improve Apollo memory",owner_confirmed=True)
        unrelated=self.workflow.start("research_report","Research restaurant menu prices",web_allowed=True,owner_confirmed=True)
        job=self.workflow.pick("test")
        self.assertEqual(job[0],actual["id"])
        self.workflow.finish(*job,"test",{"summary":"Read 12 eligible files","python_files":12})
        self.assertTrue(self.notebook.refresh(self.all_records))
        doc=self.notebook.snapshot_text()
        self.assertIn("Improve Apollo memory",doc)
        self.assertNotIn(unrelated["id"],doc)
        self.assertNotIn("restaurant menu prices",doc)
        self.assertIn("Planning or static checks only",doc)
        before=(self.notebook.folder/"notebook.json").read_bytes()
        self.assertFalse(self.notebook.refresh(self.all_records))
        self.assertEqual(before,(self.notebook.folder/"notebook.json").read_bytes())
        new=Notebook(self.base)
        self.assertEqual(new.snapshot_text(),doc)
        self.assertEqual(len(new.state["entries"]),1)
        self.assertEqual((new.folder/"Apollo Notebook.md").read_text(encoding="utf-8"),doc)
        self.notebook.refresh({})
        self.assertIn("Improve Apollo memory",self.notebook.snapshot_text())
        self.assertIn("past notebook notes retained",self.notebook.snapshot_text())

    def test_research_with_hallucination_has_no_checked_findings(self):
        run=self.workflow.start("research_report","Research Apollo memory methods",owner_confirmed=True,web_allowed=True)
        for stage,result in [("sources",{"summary":"Fetched"}),
                             ("synthesis",{"findings":[{"claim":"Plausible but unverified assertion","source_id":1}],"summary":"Draft"})]:
            job=self.workflow.pick("test");self.assertEqual(job,(run["id"],stage))
            self.workflow.finish(*job,"test",result)
        job=self.workflow.pick("test"); self.workflow.finish(*job,"test",error="Missing exact quote")
        self.notebook.refresh(self.all_records)
        doc=self.notebook.snapshot_text()
        self.assertIn("No completed quotation",doc)
        self.assertNotIn("Plausible but unverified assertion",doc)

    def test_completed_evidence_report_and_future_pretesting(self):
        run=self.workflow.start("deep_research_report","Research Apollo memory methods",owner_confirmed=True,web_allowed=True)
        stages=[("sources",{"summary":"Fetched"}),("synthesis",{"findings":[{"claim":"A retrieval method may help","source_id":1}],
                        "limitations":"One source only.","follow_up":"Compare alternatives."}),
                ("verify",{"contract_passed":True,"summary":"Checked one exact quote; truth unverified."}),
                ("output",{"artifact":"storage/workflow_outputs/"+run["id"]+".md"})]
        for stage,result in stages:
            job=self.workflow.pick("test");self.assertEqual(job,(run["id"],stage))
            self.workflow.finish(*job,"test",result)
        self.notebook.refresh(self.all_records)
        doc=self.notebook.snapshot_text()
        self.assertIn("A retrieval method may help",doc)
        self.assertIn("not independently verified",doc)
        self.assertIn("One source only",doc)
        self.assertIn("Future development",doc)
        self.assertIn("not an enabled Notebook action",doc)

    def test_ingests_learning_foundry_and_saved_suggestions(self):
        mission=self.missions.create("Apollo research","Improve Apollo reasoning",owner_confirmed=True,web_allowed=True)
        self.missions.create("Private topic","Restaurant operations",owner_confirmed=True,web_allowed=True)
        with self.missions.db:
            self.missions.db.execute("INSERT INTO practice_cycles(mission_id,step_no,lesson_json) VALUES(?,?,?)",(
                mission["id"],1,json.dumps({"correct":1,"total":2,"claims":[{"summary":"Retrieval practice note","fingerprint":"fixture"}],
                "limitations":"Recall only","next_question":"Try different samples"})))
        self.foundry.add_project("Apollo Dashboard","Create an Apollo capability viewer")
        self.foundry.add_project("Private client","Client confidential prototype")
        suggestion=self.suggestions.add("proposal","Apollo memory plan","Improve Apollo memory","Evidence is preliminary")
        self.suggestions.add("question","Unrelated question","Restaurant plans","Ask owner")
        runtime=self.base/"storage"/"databases"/"apollo_runtime.db"
        with closing(sqlite3.connect(runtime)) as db, db:
            db.executescript("CREATE TABLE goals(id INTEGER,title TEXT,status TEXT,priority INTEGER,updated_at TEXT);"
                             "CREATE TABLE initiative_goal_meta(goal_id INTEGER,desired_outcome TEXT,success_metric TEXT);")
            db.execute("INSERT INTO goals VALUES(1,'Apollo robotics research','active',70,'2026-12-30')")
            db.execute("INSERT INTO initiative_goal_meta VALUES(1,'Explore Apollo sensors','Evidence report')")
        self.notebook.refresh(self.all_records)
        doc=self.notebook.snapshot_text()
        for expected in ("Apollo research","Retrieval practice note","Apollo Dashboard","Apollo memory plan","Apollo robotics research","Evidence report"):
            self.assertIn(expected,doc)
        for private in ("Restaurant operations","Client confidential prototype","Unrelated question"):
            self.assertNotIn(private,doc)
        self.suggestions.review(suggestion["id"],"dismissed")
        self.notebook.refresh(self.all_records)
        self.assertEqual(self.notebook.state["entries"][f"suggestion:{suggestion['id']}"]["state"],"dismissed")

    def test_candidate_summary_no_source_or_execution(self):
        source=self.base/"apollo_demo.py";source.write_text("VALUE = 1\n")
        stage=SelfUpgradeStore(self.base).stage("Apollo demo upgrade","Candidate summary only",[
            {"path":"apollo_demo.py","content":"VALUE = 2\n"}])
        self.notebook.refresh(self.all_records)
        doc=self.notebook.snapshot_text()
        self.assertIn("Candidate summary only",doc)
        self.assertIn("Staged candidate",doc)
        self.assertNotIn("VALUE = 2",doc)
        self.assertEqual(source.read_text(),"VALUE = 1\n")

    def test_owner_note_escaping_and_private_capability_tool(self):
        self.notebook.add_owner_note("Note","![remote](https://example.org/a.png) <img src='https://example.org/x'> token=secret-here")
        self.assertNotIn("secret-here",self.notebook.snapshot_text())
        self.assertIn(r"\!\[remote\]",self.notebook.snapshot_text())
        self.assertNotIn("remote",json.dumps(self.notebook.overview()))
        self.assertIn("credential redacted",self.notebook.state["entries"][next(iter(self.notebook.state["entries"]))]["bullets"][0])

    def test_symlink_rejected_and_corrupt_source_preserves_history(self):
        self.notebook.add_owner_note("Keep","Persist this idea")
        note=self.notebook.snapshot_text()
        target=self.base/"outside";target.write_text("do not overwrite")
        path=self.notebook.folder/"Apollo Notebook.md";path.unlink()
        try:path.symlink_to(target)
        except OSError:self.skipTest("OS prevents symlinks")
        with self.assertRaises(ValueError):self.notebook.refresh(self.all_records)
        self.assertEqual(target.read_text(),"do not overwrite")


class ModuleTests(unittest.TestCase):
    def test_validation_does_not_write_or_start(self):
        with tempfile.TemporaryDirectory() as directory:
            module=Module({"base_dir":directory,"validation":True})
            self.assertIsNone(module.worker)
            self.assertFalse((Path(directory)/"storage").exists())
            self.assertEqual(module.tools()[0]["name"],"notebook_capabilities")
            with self.assertRaises(KeyError):module.run("implement",{})
            module.close()

    def test_background_without_opening_ui_and_manager_busy_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            manager=SimpleNamespace(try_ui_records=Mock(side_effect=[None,records("apollo_notebook")]))
            runtime=SimpleNamespace(_manager=manager)
            with patch("modules.apollo_notebook.module.INTERVAL",.02):
                module=Module({"base_dir":directory,"runtime":runtime})
                try:
                    until=time.monotonic()+2
                    while time.monotonic()<until and "Automatically collected" not in module.status:
                        time.sleep(.02)
                    self.assertIn("Automatically collected",module.status)
                    self.assertGreaterEqual(manager.try_ui_records.call_count,2)
                    self.assertIn("Modules enabled",module.text)
                    self.assertTrue((Path(directory)/"storage"/"apollo_notebook"/"Apollo Notebook.md").is_file())
                finally:module.close()
                self.assertFalse(module.worker.is_alive())

    def test_widget_shows_document_and_owner_note(self):
        os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
        try:
            from PySide6.QtWidgets import QApplication,QTextBrowser,QPushButton
            from PySide6.QtTest import QTest
        except ImportError:self.skipTest("Qt not installed")
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            module=Module({"base_dir":directory,"validation":True})
            page=module.build_ui()
            page.show()
            browser=page.findChild(QTextBrowser,"apolloNotebookDocument")
            self.assertIn("How I can help",browser.toPlainText())
            self.assertIsNotNone(page.findChild(QPushButton,"apolloNotebookRefresh"))
            module.owner_note("Improve memory","Investigate retrieval latency")
            QTest.qWait(1900)
            self.assertIn("Investigate retrieval latency",browser.toPlainText())
            page.close();page.deleteLater();app.processEvents()
            module.close()
