"""Independent exact-answer grading for the immutable Apollo pilot held-out set.

Consumes local predictions from an already-run model. Never invokes an LLM,
installs a trainer, uploads data or promotes a model. Pilot scores are not a
release gate and do not measure human IQ.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from apollo_cognitive_skills import SKILLS, correct, decode
from apollo_finetune_preflight import audit_pilot

MAX_PREDICTION_BYTES=4*1024*1024


def _read_lines(path):
    p=Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size>MAX_PREDICTION_BYTES:
        raise ValueError("Expected a bounded regular JSONL file.")
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(pilot,predictions):
    receipt=audit_pilot(pilot)
    directory=Path(pilot)
    prompts=_read_lines(directory/"heldout.jsonl")
    keys={r["id"]:r["answer"] for r in _read_lines(directory/"heldout_keys.jsonl")}
    attempts={}
    for row in predictions:
        if not isinstance(row,dict) or set(row)!={"id","response"}:
            raise ValueError("Each prediction must contain exactly id and response.")
        ident=row["id"]
        if not isinstance(ident,str) or ident not in keys or ident in attempts:
            raise ValueError("Unknown or duplicate held-out prediction ID.")
        attempts[ident]=row["response"]
    scores={name:{"correct":0,"total":0,"missing":0,"invalid":0} for name in SKILLS}
    for prompt in prompts:
        ident=prompt["metadata"]["id"]
        skill=prompt["metadata"]["skill"]
        row=scores[skill]
        row["total"]+=1
        if ident not in attempts:
            row["missing"]+=1
            continue
        try:
            response=decode(attempts[ident])
            if set(response)!={"answer","method"} or not isinstance(response["method"],str) or not 1<=len(response["method"])<=600:
                raise ValueError("Invalid response format.")
            row["correct"]+=int(correct(response["answer"],keys[ident]))
        except (ValueError,TypeError):
            row["invalid"]+=1
    for row in scores.values(): row["accuracy"]=round(100*row["correct"]/row["total"],2)
    n=sum(row["total"] for row in scores.values())
    c=sum(row["correct"] for row in scores.values())
    missing=sum(row["missing"] for row in scores.values())
    invalid=sum(row["invalid"] for row in scores.values())
    return {"protocol":receipt["protocol"],"dataset_fingerprint":receipt["dataset_fingerprint"],"correct":c,"total":n,"accuracy":round(100*c/n,2),
            "macro_accuracy":round(sum(row["accuracy"] for row in scores.values())/len(scores),2),
            "missing":missing,"invalid":invalid,"full_coverage":not missing,
            "domains":scores,"release_eligible":False,
            "notice":"Exact-answer pilot grading. The method is format-checked, not graded for reasoning quality. No model is promoted."}


def compare(baseline,candidate):
    if (baseline["protocol"]!=candidate["protocol"] or baseline["total"]!=candidate["total"]
            or baseline["dataset_fingerprint"]!=candidate["dataset_fingerprint"]):
        raise ValueError("Compare only evaluations of the same audited pilot.")
    if not baseline["full_coverage"] or not candidate["full_coverage"]:
        return {"comparable":False,"reason":"Both runs must cover every held-out item.","release_eligible":False}
    domain_changes={k:round(candidate["domains"][k]["accuracy"]-baseline["domains"][k]["accuracy"],2)
                    for k in SKILLS}
    return {"comparable":True,"baseline_accuracy":baseline["accuracy"],"candidate_accuracy":candidate["accuracy"],
            "change_pp":round(candidate["macro_accuracy"]-baseline["macro_accuracy"],2),
            "domain_changes_pp":domain_changes,"release_eligible":False,
            "notice":"Pilot-only comparison; regression suite, representative retention data, repeat evaluations and human approval remain mandatory."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("pilot")
    p.add_argument("baseline_predictions")
    p.add_argument("--candidate")
    a=p.parse_args()
    baseline=evaluate(a.pilot,_read_lines(a.baseline_predictions))
    out={"baseline":baseline}
    if a.candidate:
        candidate=evaluate(a.pilot,_read_lines(a.candidate))
        out.update(candidate=candidate,comparison=compare(baseline,candidate))
    print(json.dumps(out,indent=2))


if __name__=="__main__": main()
