"""Safe phase-zero fine-tuning preparation for Apollo.

This script generates an immutable, auditable synthetic pilot and detects local
prerequisites. It does not start training, touch model weights, install software,
download models, send data, switch the active model or access user memories.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from apollo_finetune_curriculum import PROTOCOL, FAMILIES, FAMILY_SPLIT, tasks, examples, digest
from apollo_capability_policy import local_endpoint

FILES=("train.jsonl","validation.jsonl","heldout.jsonl","heldout_keys.jsonl")
PACKAGES=("torch","transformers","datasets","accelerate","peft","trl","bitsandbytes")
GATES=(
    "Pin the exact approved base model revision, tokenizer, license and original Ollama digest.",
    "Validate CUDA/VRAM/disk and a pinned training environment on the owner's machine.",
    "Expand and review a diverse, licensed training corpus plus general assistant and Apollo-task retention examples.",
    "Freeze a baseline on hidden cognitive and Apollo regression sets; approve acceptance thresholds.",
    "Review dataset hashes, retention mix, training limits and explicit owner approval for a separate candidate adapter.",
)


def _jsonl(rows):
    return "".join(json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":"))+"\n" for row in rows).encode("utf-8")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _safe_root(base, create=False):
    folder=Path(base).resolve()
    for part in ("storage","training","cognitive_finetune"):
        folder=folder/part
        if folder.is_symlink(): raise ValueError("Fine-tuning prep refuses symlinked storage.")
        if create: folder.mkdir(exist_ok=True)
    return folder


def _summary(rows):
    counts=Counter(r["split"] for r in rows)
    skill_counts={split:dict(Counter(r["skill"] for r in rows if r["split"]==split))
                  for split in ("train","validation","heldout")}
    return {"total_items":len(rows),"split_counts":dict(counts),"skill_counts":skill_counts,
            "family_counts":dict(Counter(r["family"] for r in rows)),
            "families":{k:[f for f,v in FAMILY_SPLIT.items() if v==k] for k in ("train","validation","heldout")}}


def _bundle_bytes(seed,samples):
    rows=tasks(seed,samples)
    splits=examples(rows)
    data={f:_jsonl(splits[f.removesuffix(".jsonl")]) for f in FILES}
    # Assert actual output is disjoint in rows, IDs, and task families, not just in labels.
    seen_ids=set(); seen_prompts=set(); seen_families=set()
    for split in ("train","validation","heldout"):
        records=splits[split]
        ids={r["metadata"]["id"] for r in records}
        prompts={digest(r["prompt"]) for r in records}
        families={r["metadata"]["family"] for r in records}
        if len(ids)!=len(records) or len(prompts)!=len(records) or seen_ids&ids or seen_prompts&prompts or seen_families&families:
            raise ValueError("Dataset split leakage or duplicate problem.")
        seen_ids.update(ids);seen_prompts.update(prompts);seen_families.update(families)
    if {k["id"] for k in splits["heldout_keys"]}!={r["metadata"]["id"] for r in splits["heldout"]}:
        raise ValueError("Held-out keys do not match held-out prompts.")
    return data,_summary(rows)


def system_probe(base):
    base=Path(base).resolve()
    result={"platform":platform.system(),"python":platform.python_version(),
            "disk_free_gib":round(shutil.disk_usage(base).free/(1024**3),1),
            "cuda_probe":"unavailable","gpus":[],"packages":{},"configured_model":None,
            "configured_endpoint_is_loopback":None,"model_revision_verified":False}
    cfg=base/"config.json"
    user_cfg=base/"storage"/"state"/"user_config.json"
    try:
        if (not cfg.is_symlink() and cfg.is_file() and cfg.stat().st_size<=1024*1024
                and not user_cfg.is_symlink() and (not user_cfg.exists() or user_cfg.stat().st_size<=1024*1024)):
            from apollo_config import ApolloConfigStore
            data=ApolloConfigStore(base).load()
            if isinstance(data,dict):
                model=str(data.get("model") or "")
                if re.fullmatch(r"[A-Za-z0-9._:/-]{1,180}",model): result["configured_model"]=model
                try: local_endpoint(data.get("ollama_url","http://127.0.0.1:11434")); result["configured_endpoint_is_loopback"]=True
                except (PermissionError,ValueError): result["configured_endpoint_is_loopback"]=False
    except (ValueError,OSError): pass
    command=shutil.which("nvidia-smi")
    if command:
        try:
            r=subprocess.run([command,"--query-gpu=name,memory.total,memory.free,driver_version","--format=csv,noheader,nounits"],
                             capture_output=True,text=True,timeout=4,check=True)
            for line in r.stdout.splitlines()[:16]:
                name,total,free,driver=(v.strip() for v in line.split(","))
                result["gpus"].append({"name":name[:100],"total_mib":int(total),"free_mib":int(free),"driver":driver[:40]})
            if result["gpus"]: result["cuda_probe"]="nvidia_smi_only"
        except (OSError,ValueError,subprocess.SubprocessError): result["cuda_probe"]="failed"
    for name in PACKAGES:
        try: result["packages"][name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: result["packages"][name]=None
    return result


def candidate_recipe():
    return {
        "candidate":"Qwen/Qwen2.5-Coder-7B-Instruct (provisional; verify exact active model first)",
        "method":"QLoRA supervised fine-tuning of an isolated adapter",
        "quantization":"4-bit NF4, double quantization; compute dtype validated by preflight",
        "max_sequence_length":1024,"micro_batch":1,"gradient_accumulation":8,
        "lora_rank":8,"lora_alpha":16,"lora_dropout":0.05,
        "learning_rate":0.00005,"max_smoke_steps":20,"max_first_pilot_epochs":1,
        "target_modules":"q_proj,k_proj,v_proj,o_proj (verify model architecture)",
        "loss":"completion-only; validate tokenizer chat template and EOS",
        "gradient_checkpointing":True,"optimizer":"paged_adamw_8bit (if compatible)",
        "network_upload":False,"automatic_promotion":False,
        "notice":"Starting proposal, not a tested VRAM fit or runnable locked trainer configuration.",
    }


def audit_pilot(path):
    folder=Path(path)
    if folder.is_symlink() or not folder.is_dir(): raise ValueError("Expected a regular pilot directory.")
    manifest_path=folder/"manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file() or manifest_path.stat().st_size>100000:
        raise ValueError("Invalid pilot manifest.")
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("protocol")!=PROTOCOL: raise ValueError("Unsupported pilot protocol.")
    seed=manifest["seed"]; samples=manifest["samples_per_family"]
    expected,summary=_bundle_bytes(seed,samples)
    if manifest.get("summary")!=summary or manifest.get("sha256")!={f:_sha(v) for f,v in expected.items()}:
        raise ValueError("Manifest does not match the deterministic curriculum.")
    for file,content in expected.items():
        p=folder/file
        if p.is_symlink() or not p.is_file() or p.stat().st_size!=len(content) or p.read_bytes()!=content:
            raise ValueError("Pilot content differs from expected: "+file)
    # Never trust a modified manifest's self-asserted training permission.
    return {"valid":True,"protocol":PROTOCOL,"summary":summary,
            "dataset_fingerprint":digest({f:_sha(v) for f,v in expected.items()}),
            "family_split_verified":True,"training_gate":"BLOCKED",
            "blocking_requirements":list(GATES)}


def prepare_pilot(base,seed=2026,samples=20):
    base=Path(base).resolve()
    contents,summary=_bundle_bytes(seed,samples)  # validates bounds before disk writes
    root=_safe_root(base,create=True)
    ident=f"{PROTOCOL}-seed{seed}-n{samples}"
    dest=root/ident
    if dest.exists() or dest.is_symlink():
        receipt=audit_pilot(dest)
        return {**receipt,"reused":True,"path":dest.relative_to(base).as_posix(),
                "system":system_probe(base),"recipe":candidate_recipe()}
    manifest={"protocol":PROTOCOL,"seed":seed,"samples_per_family":samples,
              "created_utc":datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "source":"Apollo deterministic synthetic curriculum; no private data",
              "summary":summary,"sha256":{f:_sha(data) for f,data in contents.items()},
              "training_gate":"BLOCKED","blocking_requirements":list(GATES),
              "recipe":candidate_recipe()}
    temp=Path(tempfile.mkdtemp(prefix=".pilot-",dir=root))
    try:
        for filename,content in contents.items(): (temp/filename).write_bytes(content)
        (temp/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
        audit_pilot(temp)
        # Rename, not overwrite: each pilot ID is immutable.
        temp.rename(dest)
    except Exception:
        if temp.exists(): shutil.rmtree(temp)
        raise
    receipt=audit_pilot(dest)
    return {**receipt,"reused":False,"path":dest.relative_to(base).as_posix(),
            "system":system_probe(base),"recipe":candidate_recipe()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-dir",default=str(Path(__file__).resolve().parent))
    p.add_argument("--prepare",action="store_true",help="Write an immutable synthetic pilot to private storage.")
    p.add_argument("--seed",type=int,default=2026)
    p.add_argument("--samples-per-family",type=int,default=20)
    p.add_argument("--audit",help="Audit an existing pilot ID under local cognitive_finetune storage.")
    args=p.parse_args()
    if args.prepare and args.audit: p.error("Choose one action.")
    if args.audit:
        if not re.fullmatch(r"pilot-1-seed[0-9]+-n[0-9]+",args.audit): p.error("Use a pilot ID, not an arbitrary path.")
        result=audit_pilot(_safe_root(args.base_dir)/args.audit)
    elif args.prepare:
        result=prepare_pilot(args.base_dir,args.seed,args.samples_per_family)
    else:
        result={"training_gate":"BLOCKED","blocking_requirements":list(GATES),
                "system":system_probe(args.base_dir),"recipe":candidate_recipe()}
    print(json.dumps(result,indent=2,ensure_ascii=False))


if __name__=="__main__":
    main()
