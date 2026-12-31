"""Cognitive skills lab, loaded by Apollo's existing module manager.

Only a new isolated local Ollama client receives synthetic questions. No
gateway fallback, real user data, tools or current evaluation answer keys.
Guided practice uses checked lessons and prior exercise corrections only.
"""
from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
import uuid
from apollo_cognitive_skills import SKILLS, VERSION, NOTICE, guide, apply_operation, generate_items, messages, decode, score
from apollo_capability_policy import local_endpoint
from apollo_cognitive_training import TRAINING_NOTICE, curriculum, make_session, feedback, guided_messages, training_examples, compare

TIMEOUT = 120
TRAINING_TIMEOUT = 600
SOURCE = "Apollo Cognitive Skills Lab"
OPS = ["sum", "rotate_ccw_90", "reverse", "next_arithmetic", "strings_equal"]


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


class Module:
    def __init__(self, context=None):
        self.context = context or {}
        self.base = Path(self.context.get("base_dir", ".")).resolve()
        self.runtime = self.context.get("runtime")
        self.out = self.base / "storage" / "reports" / "cognitive_skills"
        self.out.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active = None
        self.last_result = None
        self.worker = None
        self.client = None
        self.cancelled = False
        self.timed_out = False
        self.closed = False
        # A process restart cannot turn a previously interrupted run into a result.
        for path in (() if self.context.get("validation") else self.out.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("state") == "running":
                    record.update(state="interrupted", finished_at=utc())
                    _write(path,record)
            except (OSError, ValueError, AttributeError):
                continue

    def tools(self):
        def tool(name, description, properties=None, required=None):
            schema={"type":"object","properties":properties or {}}
            if required: schema["required"]=required
            return {"name":name,"description":description,"parameters":schema}
        return [
            tool("skill_guide","Read nine cognitive skill methods and examples for Apollo's current task.",
                 {"skill":{"type":"string","enum":list(SKILLS)}}),
            tool("finetune_preflight","Read local hardware and proposed isolated adapter configuration. No downloads, installs, training or model changes."),
            tool("prepare_finetune_pilot","Generate and audit the private synthetic fine-tuning pilot (720 items), with independent family-level splits. Does not start training."),
            tool("training_curriculum","Read worked examples and reusable training procedures for all nine cognitive skills.",
                 {"skill":{"type":"string","enum":list(SKILLS)}}),
            tool("start_training","Start a bounded local training session: independent baseline, guided practice with correction, held-out guided evaluation and unaided retest. Does not modify model weights.",
                 {"rounds":{"type":"integer","minimum":1,"maximum":3},"index_methods":{"type":"boolean","description":"Index worked lesson methods in enabled local knowledge modules (default true)."}}),
            tool("apply_operation","Apply exact arithmetic, spatial rotation, ordered-list reversal, arithmetic progression or string comparison; no LLM.",
                 {"operation":{"type":"string","enum":OPS},"values":{"type":"array","items":{}}},["operation","values"]),
            tool("start_assessment","Start one bounded synthetic assessment with the configured loopback local model. Check assessment_status afterward; no web, tools or IQ score."),
            tool("stop_assessment","Stop the active cognitive assessment or guided training session."),
            tool("assessment_status","Read current or latest model assessment and per-skill evidence; not a human IQ score."),
            tool("history","Read the last 20 cognitive assessment records."),
            tool("index_knowledge","Save the nine reasoning methods as knowledge and capability links using the enabled Memory Bank and Knowledge Graph. No test answers or proficiency claims."),
        ]

    def _manager(self):
        return getattr(self.runtime,"_manager",None) or self.context.get("module_manager")

    def _make_client(self):
        from ollama_client import OllamaClient
        from apollo_config import ApolloConfigStore
        config=ApolloConfigStore(self.base).load()
        url=local_endpoint(config.get("ollama_url","http://127.0.0.1:11434"))
        model=str(config.get("model") or "").strip()
        if not model: raise ValueError("Configure a local model in Apollo first.")
        client=OllamaClient(url, model, temperature=0, num_ctx=4096)
        client.strict_model=True
        client.num_predict=768
        return client

    def _recent(self):
        out=[]
        for path in sorted(self.out.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:20]:
            try:
                value=json.loads(path.read_text(encoding="utf-8"))
                if isinstance(value,dict): out.append(value)
            except (OSError,ValueError): continue
        return out

    def status(self):
        with self.lock:
            if self.active: return deepcopy(self.active)
            if self.last_result: return deepcopy(self.last_result)
            history=self._recent()
            return history[0] if history else {"state":"not_tested","notice":NOTICE}

    def start(self):
        return self._launch("assessment")

    def start_training(self, rounds=2, index_methods=True):
        if type(rounds) is not int or not 1 <= rounds <= 3:
            raise ValueError("Choose 1–3 guided practice rounds.")
        if type(index_methods) is not bool: raise ValueError("index_methods must be true or false.")
        return self._launch("training", rounds, index_methods)

    def _launch(self, kind, rounds=None, index_methods=False):
        with self.lock:
            if self.closed: raise RuntimeError("Cognitive module is closed.")
            if self.active: return {"state":"busy","run_id":self.active["run_id"]}
            client=self._make_client()
            payload=make_session(rounds) if kind=="training" else generate_items()
            ident=uuid.uuid4().hex
            record={"run_id":ident,"state":"running","created_at":utc(),"model":client.model,
                    "protocol":VERSION,"per_skill":2,"notice":NOTICE,"mode":"local_model_no_tools"}
            if kind=="training":
                record.update(mode="cognitive_training",training_rounds=rounds,
                              training_notice=TRAINING_NOTICE,phase="baseline",
                              completed_stages=0,total_stages=len(payload),stages=[])
                manager=self._manager()
                if index_methods and manager:
                    try:
                        record["knowledge_index"]=manager.execute("cognitive_skills","index_knowledge",{})
                    except Exception as exc:
                        record["knowledge_index"]={"warning":type(exc).__name__}
                else:
                    record["knowledge_index"]={"state":"not_requested" if not index_methods else "manager_unavailable"}
            _write(self.out/(ident+".json"),record)
            self.active=record
            self.client=client
            self.cancelled=False
            self.timed_out=False
            target=self._train if kind=="training" else self._assess
            self.worker=threading.Thread(target=target,args=(client,payload,record),daemon=True,name="ApolloCognitiveSkills")
            self.worker.start()
            return deepcopy(record)

    def _timeout(self,ident):
        with self.lock:
            if self.active and self.active["run_id"]==ident:
                self.timed_out=True
                self.client.cancel_generation()

    def stop(self):
        with self.lock:
            if not self.active: return {"state":"idle"}
            self.cancelled=True
            self.client.cancel_generation()
            return {"state":"stopping","run_id":self.active["run_id"]}

    def _check_running(self):
        with self.lock:
            if self.cancelled or self.timed_out or self.closed:
                raise RuntimeError("Stopped")

    def _evaluate(self, client, items, corrections=None):
        """Run separate fresh contexts; keep model and grading independent."""
        speed=[i for i in items if i["skill"]=="processing_speed"]
        main=[i for i in items if i["skill"]!="processing_speed"]
        answers={}
        models=set()
        speed_seconds=None
        for batch in (main,speed):
            if not batch: continue
            self._check_running()
            batch_start=time.perf_counter()
            prompt=messages(batch) if corrections is None else guided_messages(batch,corrections)
            reply=client.chat_once(prompt)
            elapsed=time.perf_counter()-batch_start
            self._check_running()
            message=reply.get("message") or {}
            if message.get("tool_calls"): raise ValueError("Model attempted a tool call")
            decoded=decode(message.get("content"))
            answers.update({i["id"]:decoded[i["id"]] for i in batch if i["id"] in decoded})
            models.add(str(reply.get("model") or client.model)[:200])
            if batch is speed: speed_seconds=round(elapsed,3)
        if len(models)!=1: raise ValueError("Model changed during assessment")
        result=score(items,answers)
        result["reported_model"]=next(iter(models))
        result["processing_speed_seconds"]=speed_seconds
        return result,answers

    def _finish(self, record, start, result, error):
        with self.lock:
            if self.cancelled or self.timed_out or self.closed:
                record.update(state="timed_out" if self.timed_out else "cancelled")
            elif error:
                record.update(state="failed",error=error)
            else:
                # Export only after successful, uncancelled completion. These
                # temporary reference examples never enter the report itself.
                examples=result.pop("_practice_examples",None)
                if examples is not None:
                    try:
                        result["training_dataset"]=self._save_practice_examples(record["run_id"],examples)
                    except OSError:
                        result["dataset_warning"]="Could not save verified practice dataset."
                record.update(state="complete",**result)
                if record.get("mode")=="cognitive_training": record["phase"]="complete"
            record.update(finished_at=utc(),elapsed_seconds=round(time.perf_counter()-start,3))
            try:
                _write(self.out/(record["run_id"]+".json"),record)
                self.last_result=deepcopy(record)
            except OSError:
                self.last_result={"run_id":record["run_id"],"state":"failed","error":"ReportWriteError","notice":NOTICE}
            finally:
                self.active=None
                self.client=None

    def _run_worker(self, record, timeout, work):
        start=time.perf_counter()
        timer=threading.Timer(timeout,self._timeout,args=(record["run_id"],))
        timer.daemon=True
        timer.start()
        result=None
        error=None
        try:
            result=work()
        except Exception as exc:
            # Never persist raw model output or provider errors.
            error=type(exc).__name__
        finally:
            timer.cancel()
        self._finish(record,start,result,error)

    def _assess(self, client, items, record):
        self._run_worker(record,TIMEOUT,lambda:self._evaluate(client,items)[0])

    def _checkpoint(self, record, *, phase, evaluated=None):
        with self.lock:
            self._check_running()
            record["phase"]=phase
            if evaluated is not None:
                record["stages"].append(evaluated)
                record["completed_stages"]=len(record["stages"])
            _write(self.out/(record["run_id"]+".json"),record)

    def _save_practice_examples(self, ident, examples):
        """Private supervised reference dataset; no baseline/held-out questions."""
        folder=self.base/"storage"/"training"/"cognitive_skills"
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/(ident+".jsonl")
        temp=path.with_suffix(".tmp")
        temp.write_text("".join(json.dumps(row,ensure_ascii=False)+"\n" for row in examples),encoding="utf-8")
        temp.replace(path)
        return {"path":str(path.relative_to(self.base)).replace("\\","/"),
                "examples":len(examples),"source":"Verified synthetic practice labels only",
                "model_weights_modified":False}

    def _train(self, client, stages, record):
        def work():
            reports={}
            corrections={}
            practice_data=[]
            model=None
            for stage in stages:
                name,mode,items=stage["id"],stage["mode"],stage["items"]
                self._checkpoint(record,phase=name)
                result,answers=self._evaluate(client,items,None if mode=="unaided" else corrections)
                if model is not None and model!=result["reported_model"]:
                    raise ValueError("Model changed during training")
                model=result["reported_model"]
                reports[name]=result
                receipt={"stage":name,"mode":mode,**result}
                if name=="baseline" or mode=="practice":
                    # Correct only already graded exercises. Never use the
                    # held-out evaluation/retest as future teaching material.
                    corrections=feedback(items,answers)
                    receipt["corrected_skills"]=list(corrections)
                if mode=="practice":
                    practice_data.extend(training_examples(items))
                self._checkpoint(record,phase=name,evaluated=receipt)
            baseline=reports["baseline"]
            guided=reports["guided_evaluation"]
            unaided=reports["unaided_retest"]
            self._check_running()
            report={**unaided,"baseline":baseline,"guided_evaluation":guided,
                    "unaided_retest":unaided,"comparison":compare(baseline,guided,unaided)}
            # The worker finish gate exports these only if the run succeeds.
            report["_practice_examples"]=practice_data
            return report
        self._run_worker(record,TRAINING_TIMEOUT,work)

    def index_knowledge(self):
        manager=self._manager()
        if not manager: raise RuntimeError("Apollo Module Manager is unavailable.")
        results={"memory":0,"graph":0,"warnings":[]}
        for item in curriculum():
            name=item["name"]
            method=item["method"]
            try:
                manager.execute("memory_bank","store_memory",{
                    "name":"Cognitive skill: "+name,
                    "content":method+" Technique: "+item["technique"]+" Worked example: "+item["worked_example"]+" Application: "+item["application"]+" This is a reasoning method, not evidence of proficiency.",
                    "summary":method,"memory_type":"cognitive_skill","source":SOURCE,
                    "source_ref":VERSION+"/"+item["id"],"tags":["cognitive skills","reasoning"],"importance":1.5})
                results["memory"]+=1
            except Exception as exc:
                results["warnings"].append("Memory Bank / "+item["id"]+": "+type(exc).__name__)
            try:
                manager.execute("knowledge_graph","add_relation",{
                    "subject":"Apollo Cognitive Skills Lab","relation":"provides reasoning method for",
                    "object":name,"source":SOURCE+" "+VERSION,"confidence":1.0})
                results["graph"]+=1
            except Exception as exc:
                results["warnings"].append("Knowledge Graph / "+item["id"]+": "+type(exc).__name__)
        return results

    def run(self, action, arguments=None):
        a=arguments or {}
        if action=="skill_guide": return {"skills":curriculum(a.get("skill")),"notice":NOTICE}
        if action=="training_curriculum": return {"lessons":curriculum(a.get("skill")),"notice":TRAINING_NOTICE}
        if action=="finetune_preflight":
            from apollo_finetune_preflight import system_probe, candidate_recipe, GATES
            return {"training_gate":"BLOCKED","blocking_requirements":list(GATES),
                    "system":system_probe(self.base),"recipe":candidate_recipe()}
        if action=="prepare_finetune_pilot":
            from apollo_finetune_preflight import prepare_pilot
            with self.lock:
                if self.active: return {"state":"busy","run_id":self.active["run_id"]}
                return prepare_pilot(self.base)
        if action=="start_training": return self.start_training(a.get("rounds",2),a.get("index_methods",True))
        if action=="apply_operation": return {"result":apply_operation(a["operation"],a["values"])}
        if action=="start_assessment": return self.start()
        if action=="stop_assessment": return self.stop()
        if action=="assessment_status": return self.status()
        if action=="history":
            with self.lock: return {"runs":self._recent()}
        if action=="index_knowledge": return self.index_knowledge()
        raise KeyError(action)

    def self_test(self):
        items=generate_items(seed=42)
        assert len(items)==18
        assert score(items,{i["id"]:i["answer"] for i in items})["correct"]==18
        assert len(self.tools())==11
        return "Cognitive skills contracts passed (no model invoked)."

    def close(self):
        with self.lock:
            self.closed=True
            if self.active:
                self.cancelled=True
                self.client.cancel_generation()
            worker=self.worker
        if worker and worker is not threading.current_thread():
            worker.join(timeout=2)

    def build_ui(self,parent=None,ui_context=None):
        from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QPlainTextEdit,QSpinBox,QProgressBar
        from PySide6.QtCore import QTimer
        page=QWidget(parent)
        root=QVBoxLayout(page)
        root.addWidget(QLabel("Cognitive Skills Lab"))
        notice=QLabel(NOTICE)
        notice.setWordWrap(True)
        root.addWidget(notice)
        row=QHBoxLayout()
        run=QPushButton("Quick assessment")
        train=QPushButton("Train & evaluate")
        rounds=QSpinBox()
        rounds.setRange(1,3)
        rounds.setValue(2)
        rounds.setPrefix("Rounds: ")
        stop=QPushButton("Stop")
        index=QPushButton("Add methods to knowledge")
        for control in (run,train,rounds,stop): row.addWidget(control)
        root.addLayout(row)
        prep=QPushButton("Prepare fine-tuning pilot (no model changes)")
        root.addWidget(index)
        root.addWidget(prep)
        progress=QProgressBar()
        progress.setRange(0,100)
        root.addWidget(progress)
        training_note=QLabel("Training uses checked lessons, practice corrections and new evaluation questions. It does not modify model weights.")
        training_note.setWordWrap(True)
        root.addWidget(training_note)
        status=QLabel("Ready")
        status.setWordWrap(True)
        root.addWidget(status)
        output=QPlainTextEdit()
        output.setReadOnly(True)
        root.addWidget(output,1)
        def fire(action, arguments=None):
            try:
                manager=self._manager() or (ui_context or {}).get("module_manager")
                if not manager: raise RuntimeError("Module manager unavailable.")
                result=manager.execute("cognitive_skills",action,arguments or {})
                if action=="prepare_finetune_pilot" and result.get("valid"):
                    counts=result["summary"]["split_counts"]
                    status.setText(f"Pilot audited: {counts['train']} train / {counts['validation']} validation / {counts['heldout']} held out. "
                                   f"Saved in {result['path']}. Weight training blocked pending data, GPU, baseline and approval gates.")
                else:
                    status.setText(json.dumps(result,ensure_ascii=False)[:400])
            except Exception as exc: status.setText(str(exc)[:400])
            refresh()
        def refresh():
            report=self.status()
            busy=report.get("state")=="running"
            run.setEnabled(not busy)
            train.setEnabled(not busy)
            rounds.setEnabled(not busy)
            index.setEnabled(not busy)
            prep.setEnabled(not busy)
            stop.setEnabled(busy)
            if report.get("mode")=="cognitive_training":
                total=max(1,report.get("total_stages",1))
                progress.setRange(0,100)
                progress.setValue(round(100*report.get("completed_stages",0)/total))
                progress.setFormat("%p% · "+str(report.get("phase","Training")).replace("_"," ").title())
            elif busy:
                progress.setRange(0,0)
            else:
                progress.setRange(0,100)
                progress.setValue(100 if report.get("state")=="complete" else 0)
                progress.setFormat("%p%")
            lines=["State: "+report["state"],"Model: "+report.get("model","Not assessed"),""]
            if report.get("error"): lines.append("Error: "+str(report["error"]))
            if report.get("mode")=="cognitive_training":
                lines.extend([f"Training phase: {report.get('phase','unknown')}",
                              f"Completed stages: {report.get('completed_stages',0)}/{report.get('total_stages',0)}", ""])
                for receipt in report.get("stages",[]):
                    lines.append(f"{receipt['stage'].replace('_',' ').title()}: {receipt['correct']}/{receipt['total']} ({receipt['accuracy']}%)")
                comp=report.get("comparison")
                if comp:
                    lines.extend(["",f"Guided evaluation change: {comp['guided_change_pp']:+.1f} percentage points",
                                  f"Unaided retest change: {comp['unaided_change_pp']:+.1f} percentage points",comp["notice"]])
                    if report.get("training_dataset"):
                        lines.append(f"Saved {report['training_dataset']['examples']} verified practice examples for future model training.")
                indexed=report.get("knowledge_index",{})
                if indexed.get("memory") is not None:
                    lines.append(f"Lessons indexed: Memory Bank {indexed['memory']}/9; Knowledge Graph {indexed['graph']}/9.")
                lines.append("")
            if report.get("state")=="complete":
                lines.append(f"Accuracy: {report['correct']}/{report['total']} ({report['accuracy']}%) · Total latency: {report['elapsed_seconds']} s")
                lines.append(f"String comparison batch: {report.get('processing_speed_seconds', 'unavailable')} s (includes model/hardware latency)")
            for item in curriculum():
                domain=report.get("domains",{}).get(item["id"])
                comparison=report.get("comparison",{}).get("domains",{}).get(item["id"])
                if comparison:
                    total=comparison["total"]
                    lines.append(f"{item['name']} — baseline {comparison['baseline_correct']}/{total}; guided {comparison['guided_correct']}/{total}; unaided {comparison['unaided_correct']}/{total}")
                else:
                    lines.append(item["name"]+(" — "+str(domain["accuracy"])+"%" if domain else " — Not assessed"))
                lines.extend([item["technique"],"Worked example: "+item["worked_example"],""])
            if report.get("practice_recommendations"):
                lines.extend(["Practice next: "+", ".join(SKILLS[x["skill"]][0] for x in report["practice_recommendations"])])
            text="\n".join(lines)
            if text != output.toPlainText(): output.setPlainText(text)
        run.clicked.connect(lambda:fire("start_assessment"))
        train.clicked.connect(lambda:fire("start_training",{"rounds":rounds.value()}))
        stop.clicked.connect(lambda:fire("stop_assessment"))
        index.clicked.connect(lambda:fire("index_knowledge"))
        prep.clicked.connect(lambda:fire("prepare_finetune_pilot"))
        timer=QTimer(page)
        timer.timeout.connect(refresh)
        timer.start(1000)
        refresh()
        return page
