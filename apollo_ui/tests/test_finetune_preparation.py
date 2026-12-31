import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from apollo_finetune_curriculum import tasks, examples, FAMILIES, FAMILY_SPLIT
from apollo_finetune_preflight import prepare_pilot, audit_pilot, system_probe
from apollo_finetune_evaluate import evaluate, compare
from modules.cognitive_skills.module import Module


class FineTunePrepTests(unittest.TestCase):
    def test_default_pilot_balanced_and_family_disjoint(self):
        rows=tasks()
        self.assertEqual(rows,tasks())
        self.assertEqual(len(rows),720)
        self.assertEqual(len({r["question"] for r in rows}),720)
        self.assertEqual(len({r["id"] for r in rows}),720)
        self.assertEqual(Counter(r["split"] for r in rows),{"train":360,"validation":180,"heldout":180})
        for skill,families in FAMILIES.items():
            self.assertEqual(len(families),4)
            self.assertEqual(Counter(r["split"] for r in rows if r["skill"]==skill),{"train":40,"validation":20,"heldout":20})
        data=examples(rows)
        self.assertTrue(all("completion" not in row and "answer" not in row for row in data["heldout"]))
        for split in ("train","validation"):
            self.assertTrue(all(FAMILY_SPLIT[row["metadata"]["family"]]==split for row in data[split]))
        self.assertFalse({r["metadata"]["family"] for r in data["train"]}&{r["metadata"]["family"] for r in data["heldout"]})
        self.assertEqual({r["id"] for r in data["heldout_keys"]},{r["metadata"]["id"] for r in data["heldout"]})

    def test_independent_label_spot_checks(self):
        # Parse representative numeric, spatial and pattern tasks using
        # independent arithmetic, rather than accepting generator answers blindly.
        checked=Counter()
        for row in tasks(seed=91,samples_per_family=10):
            f,q,a=row["family"],row["question"],row["answer"]
            if f=="inventory":
                x,y,z=map(int,re.findall(r"\d+",q))
                self.assertEqual(a,x*y-z)
            elif f=="unit_rates":
                w,x,y,z=map(int,re.findall(r"\d+",q))
                self.assertEqual(a,w*x+y*z)
            elif f=="percent_discount":
                cost,pct=map(int,re.findall(r"\d+",q))
                self.assertEqual(a,cost-cost*pct//100)
            elif f=="multi_step_budget":
                budget,x,y,z,w=map(int,re.findall(r"\d+",q))
                self.assertEqual(a,budget-x*y-z*w)
            elif f=="quarter_turn":
                x,y=map(int,re.findall(r"\((-?\d+),(-?\d+)\)",q)[0])
                self.assertEqual(a,[-y,x] if "counterclockwise" in q else [y,-x])
            elif f=="reflection":
                x,y=map(int,re.findall(r"\((-?\d+),(-?\d+)\)",q)[0])
                self.assertEqual(a,[x,-y] if "x-axis" in q else [-x,y])
            elif f=="composed_transform":
                (x,y),(c,d)=[tuple(map(int,v)) for v in re.findall(r"\((-?\d+),(-?\d+)\)",q)]
                self.assertEqual(a,[c-y,d+x])
            elif f=="translation":
                (x,y),(c,d)=[tuple(map(int,v)) for v in re.findall(r"\((-?\d+),(-?\d+)\)",q)]
                self.assertEqual(a,[x+c,y+d])
            elif f in {"arithmetic","geometric","alternating_steps","interleaved_progressions"}:
                seq=json.loads(re.search(r"\[[\d, ]+\]",q).group())
                if f=="arithmetic": self.assertEqual(a,2*seq[-1]-seq[-2])
                elif f=="geometric": self.assertEqual(a,seq[-1]*seq[-1]//seq[-2])
                elif f=="alternating_steps": self.assertEqual(a,seq[-1]+seq[-2]-seq[-3])
                else: self.assertEqual(a,[2*seq[-2]-seq[-4],2*seq[-1]-seq[-3]])
            elif f=="set_intersection":
                left,right=map(json.loads,re.findall(r"\[[\d, ]+\]",q))
                self.assertEqual(a,[x for x in left if x in right])
            elif f=="duplicate_index":
                import ast
                vals=ast.literal_eval(re.search(r"\[.*\]",q).group())
                self.assertEqual(a,next(i+1 for i,v in enumerate(vals) if v in vals[:i]))
            elif f=="exact_match":
                left,right=re.search(r"identifier (\w+) with (\w+)\.",q).groups()
                self.assertEqual(a,"yes" if left==right else "no")
            elif f=="first_difference":
                left,right=re.search(r"Compare (\w+) and (\w+)\.",q).groups()
                self.assertEqual(a,next(i+1 for i,pair in enumerate(zip(left,right)) if pair[0]!=pair[1]))
            else:
                continue
            checked[f]+=1
        self.assertEqual(len(checked),16)
        self.assertEqual(sum(checked.values()),160)

    def test_immutable_bundle_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("apollo_finetune_preflight.system_probe",return_value={}):
                result=prepare_pilot(root,samples=5)
                path=Path(root)/result["path"]
                self.assertEqual(result["training_gate"],"BLOCKED")
                self.assertFalse(result["reused"])
                self.assertTrue(prepare_pilot(root,samples=5)["reused"])
                self.assertEqual(audit_pilot(path)["dataset_fingerprint"],result["dataset_fingerprint"])
                (path/"train.jsonl").write_text("{}\n")
                with self.assertRaises(ValueError): audit_pilot(path)
                with self.assertRaises(ValueError): prepare_pilot(root,samples=5)

    def test_modified_manifest_cannot_authorize_training(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("apollo_finetune_preflight.system_probe",return_value={}):
                result=prepare_pilot(root,samples=5)
            path=Path(root)/result["path"]
            manifest=json.loads((path/"manifest.json").read_text())
            manifest["training_gate"]="APPROVED"
            (path/"manifest.json").write_text(json.dumps(manifest))
            self.assertEqual(audit_pilot(path)["training_gate"],"BLOCKED")

    def test_evaluation_and_cross_pilot_comparison(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("apollo_finetune_preflight.system_probe",return_value={}):
                result=prepare_pilot(root,samples=5)
                other=prepare_pilot(root,seed=123,samples=5)
            path=Path(root)/result["path"]
            keys=[json.loads(line) for line in (path/"heldout_keys.jsonl").read_text().splitlines()]
            perfect=[{"id":r["id"],"response":json.dumps({"answer":r["answer"],"method":"fixture"})} for r in keys]
            invalid=[{"id":r["id"],"response":"not JSON"} for r in keys]
            score=evaluate(path,perfect); zero=evaluate(path,invalid)
            self.assertEqual(score["accuracy"],100)
            self.assertEqual(zero["accuracy"],0)
            self.assertEqual(zero["invalid"],45)
            self.assertTrue(compare(zero,score)["comparable"])
            self.assertFalse(compare(zero,score)["release_eligible"])
            missing=evaluate(path,perfect[:-1])
            self.assertFalse(compare(score,missing)["comparable"])
            with self.assertRaises(ValueError): evaluate(path,perfect+[perfect[0]])
            with self.assertRaises(ValueError): evaluate(path,[{"id":"unknown","response":"{}"}])
            with self.assertRaises(ValueError): compare(score,evaluate(Path(root)/other["path"],[]))

    def test_probe_respects_user_config_and_no_secret_output(self):
        with tempfile.TemporaryDirectory() as root:
            base=Path(root)
            (base/"config.json").write_text(json.dumps({"model":"default:7b","ollama_url":"http://localhost:11434","api_key":"secret-no"}))
            (base/"storage"/"state").mkdir(parents=True)
            (base/"storage"/"state"/"user_config.json").write_text(json.dumps({"model":"selected:7b","ollama_url":"http://127.0.0.1:11434","token":"secret-no"}))
            with patch("apollo_finetune_preflight.shutil.which",return_value=None):
                result=system_probe(base)
            self.assertEqual(result["configured_model"],"selected:7b")
            self.assertTrue(result["configured_endpoint_is_loopback"])
            self.assertNotIn("secret-no",json.dumps(result))
            self.assertFalse(result["model_revision_verified"])

    def test_module_exposes_preparation_not_training(self):
        with tempfile.TemporaryDirectory() as root:
            lab=Module({"base_dir":root})
            with patch("apollo_finetune_preflight.system_probe",return_value={}):
                result=lab.run("prepare_finetune_pilot",{})
            self.assertEqual(result["summary"]["total_items"],720)
            self.assertEqual(result["training_gate"],"BLOCKED")
            self.assertTrue(any(t["name"]=="finetune_preflight" for t in lab.tools()))

    def test_prep_receipt_visible_in_notebook_without_training_claim(self):
        from apollo_notebook import finetune_entries
        with tempfile.TemporaryDirectory() as root:
            with patch("apollo_finetune_preflight.system_probe",return_value={}):
                prepare_pilot(root,samples=5)
            entries=finetune_entries(Path(root))
            self.assertEqual(len(entries),1)
            self.assertEqual(entries[0]["state"],"Prepared manifest; training blocked")
            self.assertIn("Train: 90",entries[0]["bullets"][0])

    def test_model_client_respects_user_config_and_keeps_local_only(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as root:
            base=Path(root)
            (base/"config.json").write_text(json.dumps({"model":"default:7b","ollama_url":"http://localhost:11434"}))
            (base/"storage"/"state").mkdir(parents=True)
            user=base/"storage"/"state"/"user_config.json"
            user.write_text(json.dumps({"model":"selected:7b","ollama_url":"http://127.0.0.1:11434"}))
            lab=Module({"base_dir":root})
            client=Mock()
            factory=Mock(return_value=client)
            with patch.dict(sys.modules,{"ollama_client":SimpleNamespace(OllamaClient=factory)}):
                self.assertIs(lab._make_client(),client)
                factory.assert_called_once_with("http://127.0.0.1:11434","selected:7b",temperature=0,num_ctx=4096)
                self.assertTrue(client.strict_model)
                user.write_text(json.dumps({"model":"selected:7b","ollama_url":"https://example.com"}))
                with self.assertRaises(PermissionError): lab._make_client()

    def test_reject_out_of_bounds_without_writes(self):
        with tempfile.TemporaryDirectory() as root:
            for seed,n in ((-1,20),(2026,4),(2026,51),(True,20)):
                with self.assertRaises(ValueError): prepare_pilot(root,seed,n)
            self.assertFalse((Path(root)/"storage").exists())


if __name__=="__main__": unittest.main()
