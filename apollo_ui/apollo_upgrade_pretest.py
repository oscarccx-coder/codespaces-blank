"""Owner-reviewed, source-matched Docker pretests. No host code execution or apply.

Only modules with independent, maintained regression harnesses are eligible.
A pass is limited evidence, not a release approval or an adversarial-code guarantee.
"""
from pathlib import Path, PurePosixPath
import re
import tempfile
from apollo_self_upgrade import sha, _safe_path, _read
from apollo_foundry_sandbox import run_sandbox, snapshot_fingerprint

GOAL = re.compile(r"candidate ([a-f0-9]{32})")
HARNESS = {
    "apollo_personality.py": """
import unittest
from apollo_personality import normalize_sarcasm_level, personality_instruction
class PersonalityRegression(unittest.TestCase):
    def test_bounds(self):
        for value, expected in [(-10,0), (999,3), ('bad',1), (None,1), ('2',2)]:
            self.assertEqual(normalize_sarcasm_level(value), expected)
    def test_instruction(self):
        for value in range(4):
            text = personality_instruction(value)
            self.assertIsInstance(text,str)
            self.assertIn('Never mock',text)
            self.assertIn('fabricate',text)
""",
    "apollo_model_memory.py": """
import unittest
from apollo_model_memory import normalize_profile, resolved_options, memory_advice
class MemoryRegression(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(normalize_profile('unknown'),'balanced')
        self.assertEqual(resolved_options({})['num_ctx'],8192)
    def test_limits(self):
        self.assertEqual(resolved_options({'num_ctx':999999,'num_batch':0,'keep_alive':'bad'}),
                         {'num_ctx':32768,'num_batch':16,'keep_alive':'5m'})
    def test_memory_advice(self):
        self.assertIn('Low free RAM',memory_advice(2,24,'large'))
""",
}

def candidate_id(goal):
    match = GOAL.fullmatch(str(goal))
    if not match:
        raise ValueError("Specify an exact staged candidate: candidate <32-character ID>.")
    return match[1]

def audit(store, ident):
    review = store.review(ident)
    if not review["ok"]:
        raise ValueError("Candidate or live source changed; restage before testing.")
    unsupported = sorted(set(review["hashes"]) - set(HARNESS))
    new = [p for p,digest in review["originals"].items() if digest is None]
    return {"candidate_id":ident, "fingerprint":review["fingerprint"],
            "files":sorted(review["hashes"]), "unsupported":unsupported+new,
            "summary":"Source review complete. Independent runtime tests exist for supported modules only."}

def _passed(result, digest, count):
    matches = re.findall(r"Ran (\d+) tests?\b",str(result.get("output","")))
    return (result.get("status")=="passed" and result.get("executed_project_code") is True
            and result.get("source_digest")==digest and matches and int(matches[-1])==count)

def pretest(store, audited, *, runner=run_sandbox):
    ident = audited["candidate_id"]
    fresh = audit(store,ident)
    if fresh["fingerprint"] != audited["fingerprint"]:
        raise ValueError("Candidate fingerprint changed since audit.")
    result = {"candidate_id":ident,"fingerprint":fresh["fingerprint"],"files":fresh["files"],
              "applied":False,"release_approved":False,"contract_passed":False,
              "status":"unsupported","baseline":None,"candidate":None,
              "summary":"No independent regression harness for: "+", ".join(fresh["unsupported"])}
    if fresh["unsupported"]:
        return result
    review = store.review(ident)
    if not review["ok"] or review["fingerprint"] != fresh["fingerprint"]:
        raise ValueError("Source changed before snapshot.")
    with tempfile.TemporaryDirectory(prefix="apollo-pretest-") as tmp:
        roots = [Path(tmp)/"baseline",Path(tmp)/"candidate"]
        harness = "\n".join(HARNESS[p] for p in fresh["files"])
        count = len(re.findall(r"^    def test_",harness,re.M))
        result["harness_sha256"] = sha(harness.encode())
        result["expected_tests"] = count
        for root in roots:
            (root/"tests").mkdir(parents=True)
            (root/"tests"/"test_pretest.py").write_bytes(harness.encode())
        for p in fresh["files"]:
            original = store.original(p)
            candidate = _read(_safe_path(store._folder(ident)/"candidate",PurePosixPath(p)))
            if original is None or sha(original)!=review["originals"][p] or sha(candidate)!=review["hashes"][p]:
                raise ValueError("Exact source snapshot verification failed.")
            (roots[0]/p).write_bytes(original)
            (roots[1]/p).write_bytes(candidate)
        for key,root in zip(("baseline","candidate"),roots):
            digest = snapshot_fingerprint(root)
            receipt = runner(root,"unit")
            result[key] = {**receipt, "expected_source_digest":digest}
            if not _passed(receipt,digest,count):
                result["status"] = key+"_"+str(receipt.get("status","incomplete"))
                if receipt.get("status")=="passed":
                    result["status"] = key+"_unverified"
                result["summary"] = key.title()+" pretest did not produce a passing, source-matched receipt; no release approved."
                return result
        final = audit(store,ident)
        if final["fingerprint"]!=fresh["fingerprint"]:
            raise ValueError("Source changed after testing; results are stale.")
        result.update(status="passed",contract_passed=True,
                      summary=f"Baseline and candidate each passed {count} independent regression tests in Docker. Narrow evidence only; no installation or release.")
    return result
