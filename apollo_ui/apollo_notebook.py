"""Private, read-only introspection journal for Apollo. No inference or actions.

The collector reads bounded, real local records and creates a Markdown document.
External source claims and generated plans remain suggestions, not capabilities,
test evidence or permission. Ordinary conversation and unrelated work are excluded.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import uuid

from apollo_action_router import ROUTES

INTERVAL = 30
MAX_DOCUMENT = 12 * 1024 * 1024
MAX_ENTRIES = 3000
SCAN_LIMIT = 250
SELF = re.compile(r"\b(?:apollo|zss laboratories|zss labs|self[- ](?:improvement|upgrade|learning)|yourself|your(?: own)? (?:code|software|memory|reasoning|capabilities|performance)|local ai assistant)\b", re.I)
SELF_WORKFLOWS = {"self_upgrade_pretest", "self_upgrade_plan", "self_upgrade_candidate", "configuration_audit", "application_benchmark"}

EXAMPLES = {
    "foundry_plan": "Plan a desktop booking application.",
    "foundry_build": "Build a small calculator with a graphical interface.",
    "research_report": "Research how local AI can use retrieval to improve answers.",
    "deep_research_report": "Investigate competing approaches to Apollo's memory in depth.",
    "learning": "Keep researching local AI memory until I stop.",
    "knowledge_brief": "Summarise what you have learned about your memory system.",
    "self_upgrade_plan": "Plan ways to improve your own conversation tracking.",
    "self_upgrade_candidate": "Develop a candidate upgrade for your own chat memory.",
    "self_upgrade_pretest": "Pre-test candidate <32-character candidate ID>.",
    "configuration_audit": "Audit your configuration and permissions.",
    "application_benchmark": "Benchmark your reasoning performance.",
    "foundry_assessment": "Assess the readiness of my selected Foundry project.",
}
EXTRA = (
    ("chat", "Main Chat · conversation and work review", (), "Explain an idea, then ask Apollo to review a work plan.",
     "Conversation context and explicit work approval; model answers may be wrong."),
    ("odyssey", "Project Odyssey · continuing research", ("learning_missions",), "Open Learning Missions and enable Project Odyssey.",
     "Owner opt-in, bounded idle public research; no unattended implementation or physical control."),
    ("memory", "Memory Bank · saved knowledge", ("memory_bank",), "Recall the notes I saved about our laboratory.",
     "Local saved records, not perfect recall or automatic model training."),
    ("cognitive", "Cognitive Skills Lab · reasoning practice", ("cognitive_skills",), "Open Cognitive Skills Lab and choose Train & evaluate.",
     "Nine synthetic text benchmarks, lessons, guided practice, independent retest and reusable methods; not a human IQ or proof of model-weight training."),
    ("finetune", "Fine-tuning pilot preparation", ("cognitive_skills",), "Open Cognitive Skills Lab and choose Prepare fine-tuning pilot.",
     "Synthetic datasets, independent split audit and hardware prerequisites only; no live model changes or training approval."),
    ("notebook", "Apollo Notebook · self documentation", ("apollo_notebook",), "Open the Notebook to review capabilities and proposals.",
     "Local documentation only; no code execution, research requests or changes to permissions."),
)
DEPENDENCIES = {
    "research_report": ("training_module",), "deep_research_report": ("training_module",),
    "learning": ("training_module",), "knowledge_brief": ("memory_bank",),
    "self_upgrade_plan": ("self_improvement_lab",), "self_upgrade_candidate": ("self_improvement_lab",),
    "foundry_assessment": ("project_studio",),
    "self_upgrade_pretest": ("self_improvement_lab",),
}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(value, limit=700):
    """Bound notes, strip control characters and common credential-shaped values."""
    value = " ".join(str(value or "").split())
    value = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", value)
    value = re.sub(r"(?i)\b(?:api[_ -]?key|password|token|secret)\s*[:=]\s*[^\s,;]+", "[credential redacted]", value)
    value = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b", "[credential redacted]", value)
    return value[:limit]


def md(value):
    # Text from records must not create Markdown links, HTML, images or commands.
    return re.sub(r'([\\`*_{}\[\]()<>#!|~&])', r'\\\1', clean(value, 2000))


def related(*values):
    return bool(SELF.search(" ".join(str(v or "")[:1500] for v in values)))


def enabled(records, name):
    item = records.get(name) or {}
    return bool(item.get("enabled") and item.get("instance") is not None)


def capabilities(records):
    result = []
    for key, (label, module, steps, limits) in ROUTES.items():
        required = (module, *DEPENDENCIES.get(key, ()))
        missing = [name for name in required if not enabled(records, name)]
        result.append({"id":key, "label":label, "state":"Modules enabled; prerequisites untested" if not missing else "Unavailable: " + ", ".join(missing),
                       "example":EXAMPLES[key], "steps":list(steps), "limits":limits})
    for key,label,required,example,limits in EXTRA:
        missing=[name for name in required if not enabled(records,name)]
        result.append({"id":key,"label":label,"state":"Modules enabled; prerequisites untested" if not missing else "Unavailable: "+", ".join(missing),
                       "example":example,"steps":[],"limits":limits})
    return result


def safe_path(base, *parts):
    path = Path(base)
    for part in parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Notebook refuses symlinked storage.")
    return path


def read_json(path, limit=MAX_DOCUMENT):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Notebook data must be a regular file.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Notebook file exceeds its size budget.")
    return json.loads(data.decode("utf-8"))


def atomic_text(path, value):
    data = value.encode("utf-8")
    if len(data) > MAX_DOCUMENT or path.is_symlink():
        raise ValueError("Notebook file is too large or symlinked.")
    fd, temp = tempfile.mkstemp(prefix=".notebook-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("Notebook destination became symlinked.")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def open_db(base, name):
    path = safe_path(base, "storage", "databases", name)
    if not path.is_file():
        return None
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def entry(key, kind, title, state, source, bullets, date):
    return {"key":key,"kind":kind,"title":clean(title,180),"state":clean(state,100),
            "source":clean(source,150),"bullets":[clean(b,950) for b in bullets if clean(b,950)][:12],
            "date":clean(date,40)}


def workflow_entries(base):
    db = open_db(base,"apollo_workflows.db")
    if db is None:
        return []
    found=[]
    with closing(db):
        for raw in db.execute("SELECT id,workflow,goal,state,updated_at FROM workflow_runs ORDER BY rowid DESC LIMIT ?", (SCAN_LIMIT,)):
            r=dict(raw); ident=r["id"]; kind=r["workflow"]
            if not re.fullmatch(r"[a-f0-9]{12}",str(ident)) or (kind not in SELF_WORKFLOWS and not related(r["goal"])):
                continue
            stages={}
            for st in db.execute("SELECT name,result_json FROM workflow_stages WHERE run_id=? AND state='DONE' ORDER BY ordinal",(ident,)):
                try:
                    d=json.loads(st["result_json"])
                    if isinstance(d,dict): stages[st["name"]]=d
                except (TypeError,ValueError):
                    continue
            bullets=[f"Goal: {r['goal']}", f"{len(stages)} committed stages. Status is from the workflow ledger."]
            for stage in ("upgrade_plan","upgrade_candidate"):
                info=stages.get(stage,{})
                if info.get("summary"):
                    bullets.append("Proposed work: " + str(info["summary"]))
            verification=stages.get("verify",{})
            if verification.get("contract_passed") is True:
                bullets.append("Recorded check: " + str(verification.get("summary") or "Workflow verification contract passed."))
            if kind == "self_upgrade_pretest":
                check=stages.get("pretest",{})
                bullets.append("Candidate pretest: "+str(check.get("status","not run"))+". "+str(check.get("summary","")))
                if check.get("candidate_id"): bullets.append("Candidate ID: "+str(check["candidate_id"]))
                bullets.append("A passing narrow regression test does not approve installation or release.")
            if kind in ("research_report","deep_research_report"):
                evidence=stages.get("synthesis",{})
                if verification.get("contract_passed") is True:
                    for item in (evidence.get("findings") if isinstance(evidence.get("findings"),list) else [])[:5]:
                        if isinstance(item,dict):
                            bullets.append("Source-backed claim (not independently verified): "+str(item.get("claim",""))+f" [source {item.get('source_id','?')}]")
                    if evidence.get("limitations"):
                        bullets.append("Limitations: "+str(evidence["limitations"]))
                    if evidence.get("follow_up"):
                        bullets.append("Suggested next question: "+str(evidence["follow_up"]))
                else:
                    bullets.append("No completed quotation-verification receipt yet; findings not treated as checked.")
            if kind in ("self_upgrade_plan","self_upgrade_candidate"):
                bullets.append("Planning or static checks only. No runtime pre-tests or installation authorised by this notebook.")
            artifact=stages.get("output",{}).get("artifact","")
            if artifact == f"storage/workflow_outputs/{ident}.md" or artifact == f"storage\\workflow_outputs\\{ident}.md":
                bullets.append("Saved report: "+artifact.replace("\\","/"))
            found.append(entry("workflow:"+ident,"Workflow / research",kind.replace("_"," ").title(),r["state"],
                               "Workflow "+ident,bullets,r["updated_at"]))
    return found


def learning_entries(base):
    db=open_db(base,"apollo_learning_missions.db")
    if db is None: return []
    found=[]
    with closing(db):
        for r in db.execute("SELECT id,title,goal,state,completed_steps,failed_steps,updated_at FROM missions ORDER BY id DESC LIMIT ?",(SCAN_LIMIT,)):
            if not related(r["title"],r["goal"]): continue
            ident=int(r["id"])
            found.append(entry(f"learning:{ident}","Ongoing learning",r["title"],r["state"],f"Learning mission #{ident}",
                 ["Goal: "+r["goal"],f"Saved batches: {r['completed_steps']}; failed batches: {r['failed_steps']}.",
                  "Review actual source receipts in Learning Missions; a saved batch does not prove mastery."],r["updated_at"]))
            # Retain each completed source-linked practice batch as a distinct
            # notebook record, rather than treating the latest batch as the whole history.
            for lesson_row in db.execute("SELECT step_no,lesson_json FROM practice_cycles WHERE mission_id=? AND error='' ORDER BY step_no DESC LIMIT 12",(ident,)):
                try:
                    lesson=json.loads(lesson_row["lesson_json"])
                    if not isinstance(lesson,dict) or not isinstance(lesson.get("claims"),list):continue
                    bullets=[f"Practice recall: {lesson.get('correct','?')}/{lesson.get('total','?')}; recall is not model training or mastery."]
                    for claim in lesson["claims"][:3]:
                        if isinstance(claim,dict) and claim.get("fingerprint") and claim.get("summary"):
                            bullets.append("Source-linked practice note (unverified): "+str(claim["summary"]))
                    bullets.append("Limitations: "+str(lesson.get("limitations","Not independently verified.")))
                    if lesson.get("next_question"): bullets.append("Suggested research question: "+str(lesson["next_question"]))
                    step=int(lesson_row["step_no"])
                    found.append(entry(f"practice:{ident}:{step}","Learning evidence",r["title"]+f" · batch {step}",
                        "Source-linked practice, not proof",f"Learning mission #{ident}, batch {step}",bullets,""))
                except (ValueError,TypeError,KeyError):continue
    return found


def odyssey_entries(base):
    db=open_db(base,"apollo_learning_missions.db")
    if db is None: return []
    with closing(db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='odyssey'").fetchone():
            return []
        from apollo_odyssey import snapshot
        import time
        info=snapshot(db,time.time())
        if info["state"]=="disabled" and not info.get("last") and not info.get("current"): return []
        bullets=[info["directive"],"Next research track: "+info["domain"],
                 "Review milestone: "+info["review_milestone"],"Question for owner: "+info["next_question"],
                 f"Daily attempts: {info['daily_attempts']}/{info['daily_limit']}.",
                 "Research only; no physical control, spending, or automatic software installation."]
        for k in ("current","last"):
            item=info.get(k)
            if item: bullets.append(f"{k.title()} mission #{item['id']}: {item['title']} · {item['state']} · {item['completed_steps']} saved batches.")
        if info["last_error"]: bullets.append("Last error: "+info["last_error"])
        return [entry("odyssey:1","Persistent research","Project Odyssey",info["state"],"Learning Missions · Odyssey ledger",bullets,"")]


def foundry_entries(base):
    db=open_db(base,"project_studio.db")
    if db is None: return []
    found=[]
    with closing(db):
        for r in db.execute("SELECT id,title,brief,state,updated_at FROM projects ORDER BY id DESC LIMIT ?",(SCAN_LIMIT,)):
            if not related(r["title"],r["brief"]): continue
            ident=int(r["id"]); counts=[]
            for t in db.execute("SELECT state,count(*) n FROM tasks WHERE project_id=? GROUP BY state",(ident,)):
                counts.append(f"{t['n']} {t['state']}")
            found.append(entry(f"foundry:{ident}","Foundry project",r["title"],r["state"],f"Foundry project #{ident}",
                 ["Goal: "+r["brief"],"Recorded tasks: "+", ".join(counts),
                  "Project/task state alone does not prove tests passed or a release was installed."],r["updated_at"]))
    return found


def proposal_entries(base):
    root=safe_path(base,"workspace","self_improvement")
    if not root.is_dir(): return []
    found=[]
    directories=[]
    for path in root.iterdir():
        if len(directories)>=SCAN_LIMIT*4: break
        if re.fullmatch(r"[a-f0-9]{32}",path.name) and not path.is_symlink() and path.is_dir():
            directories.append(path)
    directories.sort(key=lambda p:p.stat().st_mtime, reverse=True)
    for path in directories[:SCAN_LIMIT]:
        try: d=read_json(path/"proposal.json",128*1024)
        except (ValueError,OSError,UnicodeError): continue
        if not isinstance(d,dict): continue
        state="Staged candidate" if d.get("schema")==2 and d.get("status")=="staged" and d.get("id")==path.name else "Draft (not implemented)"
        found.append(entry("proposal:"+path.name,"Developer Lab proposal",d.get("title"),state,
                           "Developer Lab "+path.name,["Proposal: "+str(d.get("summary","")),
                           "Untrusted proposal text; no independent runtime test or release approval inferred."],d.get("created_at")))
    return found


def suggestion_entries(base):
    found=[]
    db=open_db(base,"apollo_suggestions.db")
    if db is not None:
        with closing(db):
            for r in db.execute("SELECT id,kind,title,prompt,reason,status,updated_at FROM suggestions ORDER BY id DESC LIMIT ?",(SCAN_LIMIT,)):
                if not related(r["title"],r["prompt"],r["reason"]):continue
                ident=int(r["id"])
                found.append(entry(f"suggestion:{ident}","Apollo suggestion",r["title"],r["status"],
                    f"Suggestion #{ident}",["Proposed action or question: "+r["prompt"],"Reason: "+r["reason"],
                    "A suggestion is not permission to implement or evidence of success."],r["updated_at"]))
    return found


def goal_entries(base):
    db=open_db(base,"apollo_runtime.db")
    if db is None:return []
    found=[]
    with closing(db):
        for r in db.execute("SELECT g.id,g.title,g.status,g.priority,g.updated_at,m.desired_outcome,m.success_metric "
                            "FROM goals g JOIN initiative_goal_meta m ON m.goal_id=g.id ORDER BY g.id DESC LIMIT ?",(SCAN_LIMIT,)):
            if not related(r["title"],r["desired_outcome"]):continue
            ident=int(r["id"])
            found.append(entry(f"goal:{ident}","Strategic goal",r["title"],r["status"],f"Initiative goal #{ident}",
                ["Desired outcome: "+r["desired_outcome"],"Success metric: "+r["success_metric"],
                 f"Owner priority: {r['priority']}. A goal is not authorisation or evidence of achieved work."],r["updated_at"]))
    return found


def cognitive_entries(base):
    folder = safe_path(base, "storage", "reports", "cognitive_skills")
    if not folder.is_dir():
        return []
    result = []
    for path in sorted(folder.glob("*.json"), key=lambda p:p.stat().st_mtime, reverse=True)[:15]:
        if path.is_symlink():
            continue
        data = read_json(path)
        if not isinstance(data, dict) or data.get("state") != "complete":
            continue
        ident = str(data.get("run_id", ""))
        if not re.fullmatch(r"[a-f0-9]{32}", ident) or path.stem != ident:
            continue
        domains = data.get("domains") or {}
        if not isinstance(domains, dict):
            continue
        bullets = [f"Model: {data.get('model', 'unknown')}; protocol: {data.get('protocol', 'unknown')}."]
        training = data.get("mode") == "cognitive_training"
        comparison = data.get("comparison") if training else None
        if isinstance(comparison,dict):
            bullets.append(f"Baseline: {comparison.get('baseline_accuracy')}%; lesson-assisted: {comparison.get('guided_accuracy')}%; unaided fresh retest: {comparison.get('unaided_accuracy')}%.")
            bullets.append("Guided in-context practice only, not weight training or human IQ. Differences on small samples do not establish retention.")
            by_domain=comparison.get("domains") or {}
            if isinstance(by_domain,dict):
                for name, values in by_domain.items():
                    if isinstance(values,dict):
                        bullets.append(f"{name.replace('_',' ').title()}: baseline {values.get('baseline_correct')}/{values.get('total')}, guided {values.get('guided_correct')}/{values.get('total')}, unaided {values.get('unaided_correct')}/{values.get('total')}.")
        else:
            bullets.extend([f"Synthetic accuracy: {data.get('correct')}/{data.get('total')}; batch latency: {data.get('elapsed_seconds')} seconds.",
                            "Text benchmark only; not a human IQ score or a claim of trained model weights."])
            for name, score in domains.items():
                if isinstance(score, dict):
                    bullets.append(f"{name.replace('_',' ').title()}: {score.get('correct')}/{score.get('total')}.")
        result.append(entry("cognitive:"+ident, "Cognitive training" if training else "Cognitive benchmark",
                            "Apollo cognitive training session" if training else "Apollo cognitive assessment",
                            "Completed guided practice and evaluation" if training else "Completed synthetic sample",
                            "storage/reports/cognitive_skills/"+path.name,
                            bullets, data.get("finished_at", "")))
    return result


def finetune_entries(base):
    folder=safe_path(base,"storage","training","cognitive_finetune")
    if not folder.is_dir(): return []
    output=[]
    for path in sorted(folder.glob("pilot-1-seed*-n*"),key=lambda p:p.stat().st_mtime,reverse=True)[:10]:
        if path.is_symlink() or not path.is_dir() or not re.fullmatch(r"pilot-1-seed[0-9]+-n[0-9]+",path.name):
            continue
        manifest=path/"manifest.json"
        if manifest.is_symlink() or not manifest.is_file(): continue
        data=read_json(manifest)
        if not isinstance(data,dict) or data.get("protocol")!="pilot-1": continue
        summary=data.get("summary") or {}
        counts=(summary.get("split_counts") or {}) if isinstance(summary,dict) else {}
        if not isinstance(counts,dict): continue
        output.append(entry("finetune:"+path.name,"Fine-tuning preparation","Apollo synthetic fine-tuning pilot",
                            "Prepared manifest; training blocked",
                            "storage/training/cognitive_finetune/"+path.name+"/manifest.json",
                            [f"Train: {counts.get('train')}; validation: {counts.get('validation')}; held out: {counts.get('heldout')}.",
                             "Run the independent audit before use. This is a preparation receipt, not model-training evidence.",
                             "Base identity, CUDA, representative retention data, baseline and explicit approval remain required."],
                            data.get("created_utc","")))
    return output


def collect(base,records):
    entries=[]; warnings=[]
    for module_id, reader in (("workflow_intelligence",workflow_entries),("learning_missions",learning_entries),("learning_missions",odyssey_entries),
                              ("project_studio",foundry_entries),("self_improvement_lab",proposal_entries),
                              ("suggestion_center",suggestion_entries),("suggestion_center",goal_entries),
                              ("cognitive_skills",cognitive_entries),("cognitive_skills",finetune_entries)):
        if not enabled(records,module_id):
            warnings.append(module_id+": disabled or unavailable; past notebook notes retained.")
            continue
        try:
            entries.extend(reader(base))
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,UnicodeError) as exc:
            warnings.append(module_id+": could not read current records ("+type(exc).__name__+"); past notes retained.")
    return capabilities(records),entries,warnings


def document(state):
    lines=["# Apollo Notebook","",
        "My local guide to what I can do, what I am learning about myself and what might improve me.",
        "", "## Long-term direction", "",
        "- Become more useful to the owner through research, reliable software and measurable learning.",
        "- Explore sensing, vision, robotics and simulations as research directions; no physical control or equipment purchases are implied.",
        "- Keep the owner's projects and goals distinct from my own software improvement proposals.",
        "", "## How I can help", "",
        "These are supported workflows, not proof that every engine is online. Work starts through an owner-reviewed plan.",
        ""]
    for c in state["capabilities"]:
        lines.extend(["### "+md(c["label"]),"- Status: "+md(c["state"]),"- Example: "+md(c["example"]),
                      "- Scope: "+md(c["limits"])])
        if c["steps"]: lines.append("- Work sequence: "+md(" → ".join(c["steps"])))
        lines.append("")
    lines.extend(["## My research, improvement ideas and actual work", "",
                  "Saved records are observations, suggestions or scoped receipts. They are not permissions or installed capabilities.", ""])
    rows=sorted(state["entries"].values(),key=lambda x:(x["date"],x["key"]),reverse=True)
    if not rows: lines.append("- No Apollo-related records have been collected yet.")
    for e in rows:
        lines.extend(["### "+md(e["title"]),"- "+md(e["kind"])+" · "+md(e["state"]),
                      "- Reference: "+md(e["source"])+" · "+md(e["date"])])
        lines.extend("- "+md(b) for b in e["bullets"])
        lines.append("")
    lines.extend(["## Future development: self-implementation with pre-testing", "",
                  "- Choose a specific improvement and define measurable success criteria.",
                  "- Make a backup and stage an isolated candidate; never change the running application.",
                  "- Perform static checks, independent unit/integration tests and sandbox smoke tests.",
                  "- Compare against the current version and save actual test results, failures and rollback instructions.",
                  "- Ask the owner to review before release. This pipeline is a future design, not an enabled Notebook action.",""])
    if state["warnings"]:
        lines.extend(["## Collection notes",""]+["- "+md(w) for w in state["warnings"]]+[""])
    lines.extend(["Last material update: "+md(state["updated_at"] or "Not yet collected"),
                  "", "Local document; private conversations, API keys, raw code and unrelated work are not intentionally collected."])
    return "\n".join(lines)+"\n"


class Notebook:
    def __init__(self,base,*,memory=False):
        self.base=Path(base).resolve(); self.memory=memory; self.lock=threading.RLock()
        self.state={"version":1,"updated_at":"","capabilities":capabilities({}),"entries":{},"warnings":[]}
        self.folder=None
        if not memory:
            self.folder=safe_path(self.base,"storage","apollo_notebook")
            self.folder.mkdir(parents=True,exist_ok=True)
            path=self.folder/"notebook.json"
            if path.exists() or path.is_symlink():
                data=read_json(path)
                if (not isinstance(data,dict) or data.get("version")!=1
                        or not isinstance(data.get("entries"),dict) or not isinstance(data.get("capabilities"),list)
                        or not isinstance(data.get("warnings"),list) or not isinstance(data.get("updated_at"),str)):
                    raise ValueError("Notebook data is invalid; existing file was not overwritten.")
                self.state=data
            # Regenerate the derived document on restart; JSON is authoritative.
            if not path.exists():
                atomic_text(path,json.dumps(self.state,ensure_ascii=False,indent=2))
            atomic_text(self.folder/"Apollo Notebook.md",document(self.state))

    def snapshot_text(self):
        with self.lock: return document(self.state)

    def overview(self):
        with self.lock:
            return {"capabilities":json.loads(json.dumps(self.state["capabilities"])),
                    "record_count":len(self.state["entries"]),
                    "notice":"Capability availability is not an online/test guarantee. The Notebook is documentation only."}

    def _commit(self,next_state):
        if next_state==self.state:
            if self.folder is not None:
                folder=safe_path(self.base,"storage","apollo_notebook")
                path=folder/"Apollo Notebook.md"
                if not path.is_file() or path.is_symlink():
                    atomic_text(path,document(self.state))
            return False
        next_state["updated_at"]=stamp()
        rendered=document(next_state)
        encoded=json.dumps(next_state,ensure_ascii=False,indent=2)
        if len(rendered.encode("utf-8"))>MAX_DOCUMENT or len(encoded.encode("utf-8"))>MAX_DOCUMENT:
            raise ValueError("Notebook capacity reached; existing document preserved.")
        if self.folder is not None:
            folder=safe_path(self.base,"storage","apollo_notebook")
            if (folder/"notebook.json").is_symlink() or (folder/"Apollo Notebook.md").is_symlink():
                raise ValueError("Notebook destination is symlinked; existing data preserved.")
            atomic_text(folder/"notebook.json",encoded)
            self.state=next_state  # authoritative even if derived document write fails
            atomic_text(folder/"Apollo Notebook.md",rendered)
        else:
            self.state=next_state
        return True

    def refresh(self,records,*,stop=None):
        caps,new_entries,warnings=collect(self.base,records)
        with self.lock:
            if stop is not None and stop.is_set(): return False
            entries=dict(self.state["entries"])
            for e in new_entries:
                if e["key"] not in entries and len(entries)>=MAX_ENTRIES:
                    warnings.append("Notebook entry cap reached; existing records retained. Export for review.")
                    break
                entries[e["key"]]=e
            next_state={**self.state,"capabilities":caps,"entries":entries,"warnings":warnings}
            return self._commit(next_state)

    def add_owner_note(self,title,note):
        title=clean(title,180); note=clean(note,950)
        if not title or not note: raise ValueError("Enter a title and a note.")
        key="owner:"+uuid.uuid4().hex
        with self.lock:
            if len(self.state["entries"])>=MAX_ENTRIES: raise ValueError("Notebook is full; existing data retained.")
            entries=dict(self.state["entries"])
            entries[key]=entry(key,"Owner idea",title,"Unreviewed idea","Owner note",[note],stamp())
            self._commit({**self.state,"entries":entries})
