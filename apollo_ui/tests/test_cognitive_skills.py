import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from apollo_cognitive_skills import SKILLS, generate_items, messages, score, decode, apply_operation
from modules.cognitive_skills.module import Module


class FakeClient:
    model="test-local-model"
    def __init__(self, content=None, blocking=False):
        self.content=content
        self.blocking=blocking
        self.cancel_event=threading.Event()
        self.calls=[]
    def chat_once(self, prompt):
        self.calls.append(prompt)
        if self.blocking:
            self.cancel_event.wait(2)
            raise RuntimeError("stopped")
        return {"message":{"content":self.content},"model":self.model}
    def cancel_generation(self):
        self.cancel_event.set()


class CognitiveTests(unittest.TestCase):
    def test_original_items_every_domain_and_seeds(self):
        a=generate_items(seed=7)
        b=generate_items(seed=8)
        self.assertEqual(a,generate_items(seed=7))
        self.assertNotEqual(a,b)
        self.assertEqual(len(a),18)
        self.assertEqual({i["skill"] for i in a},set(SKILLS))
        self.assertEqual(len({i["question"] for i in a}),18)
        for k in SKILLS:
            self.assertEqual(sum(i["skill"]==k for i in a),2)
        payload=json.loads(messages(a)[1]["content"])
        self.assertTrue(all(set(q)=={"id","question"} for q in payload))

    def test_grader_correct_missing_wrong_type(self):
        items=generate_items(seed=7)
        key={i["id"]:i["answer"] for i in items}
        self.assertEqual(score(items,key)["accuracy"],100)
        self.assertEqual(score(items,{})["accuracy"],0)
        number=next(i for i in items if type(i["answer"]) is int)
        key[number["id"]]=str(number["answer"])
        self.assertEqual(score(items,key)["correct"],17)
        self.assertEqual(len(score(items,{})["practice_recommendations"]),3)

    def test_decoder_rejects_invalid_and_duplicate(self):
        for raw in ("[]",'{"Q01": 1, "Q01": 2}',"bad", "x"*16001):
            with self.assertRaises(ValueError): decode(raw)
        self.assertEqual(decode('{"Q01": 1}'),{"Q01":1})

    def test_reusable_executors(self):
        self.assertEqual(apply_operation("rotate_ccw_90",[2,3]),[-3,2])
        self.assertEqual(apply_operation("next_arithmetic",[3,6,9]),12)
        self.assertEqual(apply_operation("sum",[3,6,9]),18)
        self.assertEqual(apply_operation("reverse",[1,2]),[2,1])
        self.assertEqual(apply_operation("strings_equal",["ab","aB"]),"no")
        for op,values in (("sum",[True]),("next_arithmetic",[1,2,4]),("unknown",[1])):
            with self.assertRaises(ValueError): apply_operation(op,values)

    def test_run_and_persist_and_no_answer_key_on_model_prompt(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            items=generate_items(seed=5)
            fake=FakeClient(json.dumps({i["id"]:i["answer"] for i in items}))
            with patch.object(lab,"_make_client",return_value=fake), patch("modules.cognitive_skills.module.generate_items",return_value=items):
                lab.start()
                lab.worker.join(3)
            result=lab.status()
            self.assertEqual(result["state"],"complete")
            self.assertEqual(result["correct"],18)
            self.assertEqual(len(fake.calls),2)
            self.assertIn("processing_speed_seconds",result)
            for call in fake.calls:
                self.assertTrue(all(set(q)=={"id","question"} for q in json.loads(call[1]["content"])))
            self.assertEqual(Module({"base_dir":directory}).status()["correct"],18)

    def test_cancel_and_concurrent_run(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            fake=FakeClient(blocking=True)
            with patch.object(lab,"_make_client",return_value=fake):
                lab.start()
                self.assertEqual(lab.start()["state"],"busy")
                lab.stop()
                lab.worker.join(3)
            self.assertEqual(lab.status()["state"],"cancelled")
            self.assertNotIn("accuracy",lab.status())

    def test_timeout_and_invalid_model_result(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            with patch.object(lab,"_make_client",return_value=FakeClient("not JSON")):
                lab.start()
                lab.worker.join(3)
            self.assertEqual(lab.status()["state"],"failed")
            with patch.object(lab,"_make_client",return_value=FakeClient(blocking=True)), patch("modules.cognitive_skills.module.TIMEOUT",0.01):
                lab.start()
                lab.worker.join(3)
            self.assertEqual(lab.status()["state"],"timed_out")

    def test_restart_marks_interrupted(self):
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            (lab.out/"run.json").write_text('{"state":"running"}')
            self.assertEqual(Module({"base_dir":directory}).status()["state"],"interrupted")

    def test_knowledge_uses_existing_permission_aware_manager(self):
        class Manager:
            def __init__(self): self.calls=[]
            def execute(self,module,action,args):
                self.calls.append((module,action,args))
                if module=="knowledge_graph": raise PermissionError()
        with tempfile.TemporaryDirectory() as directory:
            manager=Manager()
            lab=Module({"base_dir":directory,"module_manager":manager})
            report=lab.index_knowledge()
            self.assertEqual(report["memory"],9)
            self.assertEqual(report["graph"],0)
            self.assertEqual(len(report["warnings"]),9)
            self.assertEqual(len(manager.calls),18)
            self.assertTrue(all("proficiency" in a["content"] for m,_,a in manager.calls if m=="memory_bank"))

    def test_notebook_collects_completed_receipts_only(self):
        from apollo_notebook import cognitive_entries, capabilities
        with tempfile.TemporaryDirectory() as directory:
            lab=Module({"base_dir":directory})
            items=generate_items(seed=4)
            fake=FakeClient(json.dumps({i["id"]:i["answer"] for i in items}))
            with patch.object(lab,"_make_client",return_value=fake), patch("modules.cognitive_skills.module.generate_items",return_value=items):
                lab.start()
                lab.worker.join(3)
            (lab.out/"unfinished.json").write_text('{"state":"running"}')
            entries=cognitive_entries(Path(directory))
            self.assertEqual(len(entries),1)
            self.assertIn("18/18", " ".join(entries[0]["bullets"]))
            self.assertTrue(any(c["id"]=="cognitive" for c in capabilities({"cognitive_skills":{"enabled":True,"instance":lab}})))

    def test_module_manager_discovers_native_tools(self):
        from module_manager import ModuleManager
        from apollo_module_catalog import group_for
        with tempfile.TemporaryDirectory() as directory:
            base=Path(directory)
            modules=base/"modules"
            shutil.copytree(Path(__file__).resolve().parents[1]/"modules"/"cognitive_skills",modules/"cognitive_skills")
            manager=ModuleManager(modules,base/"state.json",context={"base_dir":str(base)})
            manager.reload()
            record=manager.get_module("cognitive_skills")
            self.assertIsNotNone(record)
            self.assertEqual(group_for("cognitive_skills"),"Memory & Learning")
            report=manager.execute("cognitive_skills","skill_guide",{})
            self.assertEqual(len(report["skills"]),9)
            self.assertEqual(manager.execute("cognitive_skills","apply_operation",{"operation":"sum","values":[1,2]})["result"],3)

    def test_local_endpoint_only(self):
        from apollo_capability_policy import local_endpoint
        self.assertEqual(local_endpoint("http://127.0.0.1:11434/"),"http://127.0.0.1:11434")
        with self.assertRaises(PermissionError): local_endpoint("https://example.com")


if __name__=="__main__":
    unittest.main()
