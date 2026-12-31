import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from apollo_cognitive_skills import SKILLS, generate_items
from apollo_cognitive_training import curriculum, make_session, guided_messages, feedback
from modules.cognitive_skills.module import Module


class SessionModel:
    model="test-local-model"
    def __init__(self, stages, *, block_at=None, switch_at=None):
        self.answers={i["question"]:i["answer"] for stage in stages for i in stage["items"]}
        self.calls=[]
        self.cancel_event=threading.Event()
        self.blocking=threading.Event()
        self.block_at=block_at
        self.switch_at=switch_at

    def chat_once(self, prompt):
        # The fake grader knows the fixture keys; this isn't a real model run.
        index=len(self.calls)
        self.calls.append(prompt)
        if index==self.block_at:
            self.blocking.set()
            self.cancel_event.wait(2)
            raise RuntimeError("stopped")
        items=json.loads(prompt[1]["content"])
        # Baseline answers deliberately missing, later rounds correct.
        result={} if index<2 else {i["id"]:self.answers[i["question"]] for i in items}
        model="other-model" if index==self.switch_at else self.model
        return {"message":{"content":json.dumps(result)},"model":model}

    def cancel_generation(self):
        self.cancel_event.set()


class CognitiveTrainingTests(unittest.TestCase):
    def test_all_9_lesson_cards_and_disjoint_stage_items(self):
        self.assertEqual({row["id"] for row in curriculum()},set(SKILLS))
        self.assertTrue(all(row["technique"] and row["worked_example"] for row in curriculum()))
        for rounds in (1,2,3):
            stages=make_session(rounds)
            self.assertEqual(len(stages),rounds+3)
            seen=set()
            for stage in stages:
                items=stage["items"]
                self.assertEqual(len(items),18)
                self.assertEqual({i["skill"] for i in items},set(SKILLS))
                keys={i["item_key"] for i in items}
                self.assertFalse(seen.intersection(keys))
                seen.update(keys)

    def test_training_prompt_contains_previous_correction_not_current_key(self):
        stages=make_session(1)
        diagnostic=stages[0]["items"]
        practice=stages[1]["items"]
        corrections=feedback(diagnostic,{})
        prompt=guided_messages(practice,corrections)
        self.assertEqual(set(corrections),set(SKILLS))
        for row in corrections.values():
            self.assertIn(row["question"],prompt[0]["content"])
        for q in practice:
            self.assertNotIn(q["question"],prompt[0]["content"])
        self.assertTrue(all(set(q)=={"id","question"} for q in json.loads(prompt[1]["content"])))

    def test_training_reports_before_after_and_exports_practice_only(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            stages=make_session(2)
            model=SessionModel(stages)
            with patch.object(lab,"_make_client",return_value=model), patch("modules.cognitive_skills.module.make_session",return_value=stages):
                started=lab.run("start_training",{"rounds":2,"index_methods":False})
                self.assertEqual(started["phase"],"baseline")
                lab.worker.join(3)
            report=lab.status()
            self.assertEqual(report["state"],"complete")
            self.assertEqual(report["completed_stages"],5)
            self.assertEqual(report["comparison"]["baseline_accuracy"],0)
            self.assertEqual(report["comparison"]["guided_accuracy"],100)
            self.assertEqual(report["comparison"]["unaided_accuracy"],100)
            self.assertEqual(report["comparison"]["guided_change_pp"],100)
            self.assertEqual(len(report["comparison"]["domains"]),9)
            self.assertEqual(len(model.calls),10)
            # Baseline and unaided retest do not receive lessons or any past answer key.
            for index in (0,1,8,9):
                self.assertNotIn("teaching notes",model.calls[index][0]["content"])
                self.assertTrue(all(set(q)=={"id","question"} for q in json.loads(model.calls[index][1]["content"])))
            # All guided calls receive lessons. Exact questions in a new stage
            # never occur in that stage's system teaching notes.
            for index in range(2,8):
                prompt=model.calls[index]
                self.assertIn("teaching notes",prompt[0]["content"])
                for question in json.loads(prompt[1]["content"]):
                    self.assertNotIn(question["question"],prompt[0]["content"])
            data=report["training_dataset"]
            self.assertFalse(data["model_weights_modified"])
            self.assertEqual(data["examples"],36)
            rows=[json.loads(line) for line in (Path(directory)/data["path"]).read_text(encoding="utf-8").splitlines()]
            practice={i["question"]:i["answer"] for stage in stages if stage["mode"]=="practice" for i in stage["items"]}
            heldout={i["question"] for stage in stages if stage["mode"]!="practice" for i in stage["items"]}
            self.assertEqual(len(rows),len(practice))
            for row in rows:
                question=row["messages"][1]["content"]
                self.assertIn(question,practice)
                self.assertNotIn(question,heldout)
                self.assertEqual(json.loads(row["messages"][2]["content"]),practice[question])
            self.assertEqual(Module({"base_dir":directory}).status()["comparison"],report["comparison"])

    def test_stop_mid_training_retains_partial_receipt_no_final_score(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            stages=make_session(1)
            fake=SessionModel(stages,block_at=2)
            with patch.object(lab,"_make_client",return_value=fake), patch("modules.cognitive_skills.module.make_session",return_value=stages):
                lab.start_training(1,False)
                self.assertTrue(fake.blocking.wait(1))
                self.assertEqual(lab.status()["completed_stages"],1)
                self.assertEqual(lab.start()["state"],"busy")
                lab.stop()
                lab.worker.join(3)
            report=lab.status()
            self.assertEqual(report["state"],"cancelled")
            self.assertEqual(report["completed_stages"],1)
            self.assertNotIn("comparison",report)
            self.assertNotIn("training_dataset",report)

    def test_training_timeout_and_model_switch_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            stages=make_session(1)
            fake=SessionModel(stages,block_at=0)
            with patch.object(lab,"_make_client",return_value=fake), patch("modules.cognitive_skills.module.make_session",return_value=stages),patch("modules.cognitive_skills.module.TRAINING_TIMEOUT",0.02):
                lab.start_training(1,False)
                lab.worker.join(3)
            self.assertEqual(lab.status()["state"],"timed_out")
            fake=SessionModel(stages,switch_at=2)
            with patch.object(lab,"_make_client",return_value=fake),patch("modules.cognitive_skills.module.make_session",return_value=stages):
                lab.start_training(1,False)
                lab.worker.join(3)
            self.assertEqual(lab.status()["state"],"failed")
            self.assertNotIn("comparison",lab.status())

    def test_knowledge_index_permission_and_notebook_summary(self):
        from apollo_notebook import cognitive_entries
        class Manager:
            def __init__(self): self.calls=[]
            def execute(self,module,action,args):
                self.calls.append((module,action,args))
                raise PermissionError("blocked")
        with tempfile.TemporaryDirectory() as directory:
            manager=Manager()
            lab=Module({"base_dir":directory,"module_manager":manager})
            stages=make_session(1)
            fake=SessionModel(stages)
            with patch.object(lab,"_make_client",return_value=fake),patch("modules.cognitive_skills.module.make_session",return_value=stages):
                lab.start_training(1)
                lab.worker.join(3)
            self.assertEqual(manager.calls,[("cognitive_skills","index_knowledge",{})])
            self.assertEqual(lab.status()["knowledge_index"]["warning"],"PermissionError")
            receipt=cognitive_entries(Path(directory))[0]
            self.assertEqual(receipt["kind"],"Cognitive training")
            self.assertIn("Baseline: 0.0%", " ".join(receipt["bullets"]))
            self.assertIn("unaided fresh retest: 100.0%", " ".join(receipt["bullets"]))

    def test_reject_invalid_rounds_and_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            for rounds in (0,4,True,"2"):
                with self.assertRaises(ValueError): lab.start_training(rounds)
            with self.assertRaises(ValueError): lab.start_training(2,"yes")


if __name__=="__main__":
    unittest.main()
