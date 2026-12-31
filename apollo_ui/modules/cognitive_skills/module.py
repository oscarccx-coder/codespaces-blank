"""Cognitive skills lab, loaded by Apollo's existing module manager.

Only a new isolated local Ollama client receives synthetic questions. No
gateway fallback, real user data, tools, answer keys or model training.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
import threading
import time
import uuid
from apollo_cognitive_skills import SKILLS, VERSION, NOTICE, guide, apply_operation, generate_items, messages, decode, score
from apollo_capability_policy import local_endpoint

TIMEOUT = 120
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
            tool("apply_operation","Apply exact arithmetic, spatial rotation, ordered-list reversal, arithmetic progression or string comparison; no LLM.",
                 {"operation":{"type":"string","enum":OPS},"values":{"type":"array","items":{}}},["operation","values"]),
            tool("start_assessment","Start one bounded synthetic assessment with the configured loopback local model. Check assessment_status afterward; no web, tools or IQ score."),
            tool("stop_assessment","Stop the active cognitive assessment without a scored result."),
            tool("assessment_status","Read current or latest model assessment and per-skill evidence; not a human IQ score."),
            tool("history","Read the last 20 cognitive assessment records."),
            tool("index_knowledge","Save the nine reasoning methods as knowledge and capability links using the enabled Memory Bank and Knowledge Graph. No test answers or proficiency claims."),
        ]

    def _manager(self):
        return getattr(self.runtime,"_manager",None) or self.context.get("module_manager")

    def _make_client(self):
        from ollama_client import OllamaClient
        config=json.loads((self.base/"config.json").read_text(encoding="utf-8"))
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
            if self.active: return dict(self.active)
            if self.last_result: return dict(self.last_result)
            history=self._recent()
            return history[0] if history else {"state":"not_tested","notice":NOTICE}

    def start(self):
        with self.lock:
            if self.closed: raise RuntimeError("Cognitive module is closed.")
            if self.active: return {"state":"busy","run_id":self.active["run_id"]}
            client=self._make_client()
            items=generate_items()
            ident=uuid.uuid4().hex
            record={"run_id":ident,"state":"running","created_at":utc(),"model":client.model,
                    "protocol":VERSION,"per_skill":2,"notice":NOTICE,"mode":"local_model_no_tools"}
            _write(self.out/(ident+".json"),record)
            self.active=record
            self.client=client
            self.cancelled=False
            self.timed_out=False
            self.worker=threading.Thread(target=self._assess,args=(client,items,record),daemon=True,name="ApolloCognitiveSkills")
            self.worker.start()
            return dict(record)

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

    def _assess(self, client, items, record):
        start=time.perf_counter()
        timer=threading.Timer(TIMEOUT,self._timeout,args=(record["run_id"],))
        timer.daemon=True
        timer.start()
        result=None
        error=None
        try:
            speed=[i for i in items if i["skill"]=="processing_speed"]
            main=[i for i in items if i["skill"]!="processing_speed"]
            answers={}
            models=set()
            speed_seconds=None
            for batch in (main,speed):
                with self.lock:
                    if self.cancelled or self.timed_out: raise RuntimeError("Stopped")
                batch_start=time.perf_counter()
                reply=client.chat_once(messages(batch))  # no tools, no answer key
                elapsed=time.perf_counter()-batch_start
                message=reply.get("message") or {}
                if message.get("tool_calls"):
                    raise ValueError("Model attempted a tool call")
                decoded=decode(message.get("content"))
                # Only accept answer IDs that occurred in this call.
                answers.update({i["id"]:decoded[i["id"]] for i in batch if i["id"] in decoded})
                models.add(str(reply.get("model") or client.model)[:200])
                if batch is speed: speed_seconds=round(elapsed,3)
            if len(models)!=1: raise ValueError("Model changed during assessment")
            result=score(items,answers)
            result["reported_model"]=next(iter(models))
            result["processing_speed_seconds"]=speed_seconds
        except Exception as exc:
            # Only exception type is written; never persist provider bodies/keys.
            error=type(exc).__name__
        finally:
            timer.cancel()
        with self.lock:
            if self.cancelled or self.timed_out:
                record.update(state="timed_out" if self.timed_out else "cancelled")
            elif error:
                record.update(state="failed",error=error)
            else:
                record.update(state="complete",**result)
            record.update(finished_at=utc(),elapsed_seconds=round(time.perf_counter()-start,3))
            try:
                _write(self.out/(record["run_id"]+".json"),record)
                self.last_result=dict(record)
            except OSError:
                self.last_result={"run_id":record["run_id"],"state":"failed","error":"ReportWriteError","notice":NOTICE}
            finally:
                self.active=None
                self.client=None

    def index_knowledge(self):
        manager=self._manager()
        if not manager: raise RuntimeError("Apollo Module Manager is unavailable.")
        results={"memory":0,"graph":0,"warnings":[]}
        for item in guide():
            name=item["name"]
            method=item["method"]
            try:
                manager.execute("memory_bank","store_memory",{
                    "name":"Cognitive skill: "+name,
                    "content":method+" Example: "+item["application"]+" This is a reasoning method, not evidence of proficiency.",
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
        if action=="skill_guide": return {"skills":guide(a.get("skill")),"notice":NOTICE}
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
        assert len(self.tools())==7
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
        from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QPlainTextEdit
        from PySide6.QtCore import QTimer
        page=QWidget(parent)
        root=QVBoxLayout(page)
        root.addWidget(QLabel("Cognitive Skills Lab"))
        notice=QLabel(NOTICE)
        notice.setWordWrap(True)
        root.addWidget(notice)
        row=QHBoxLayout()
        run=QPushButton("Run local assessment")
        stop=QPushButton("Stop")
        index=QPushButton("Add methods to knowledge")
        for button in (run,stop,index): row.addWidget(button)
        root.addLayout(row)
        status=QLabel("Ready")
        status.setWordWrap(True)
        root.addWidget(status)
        output=QPlainTextEdit()
        output.setReadOnly(True)
        root.addWidget(output,1)
        def fire(action):
            try:
                manager=self._manager() or (ui_context or {}).get("module_manager")
                if not manager: raise RuntimeError("Module manager unavailable.")
                result=manager.execute("cognitive_skills",action,{})
                status.setText(json.dumps(result,ensure_ascii=False)[:400])
            except Exception as exc: status.setText(str(exc)[:400])
            refresh()
        def refresh():
            report=self.status()
            busy=report.get("state")=="running"
            run.setEnabled(not busy)
            stop.setEnabled(busy)
            lines=["State: "+report["state"],"Model: "+report.get("model","Not assessed"),""]
            if report.get("error"): lines.append("Error: "+str(report["error"]))
            if report.get("state")=="complete":
                lines.append(f"Accuracy: {report['correct']}/{report['total']} ({report['accuracy']}%) · Total latency: {report['elapsed_seconds']} s")
                lines.append(f"String comparison batch: {report.get('processing_speed_seconds', 'unavailable')} s (includes model/hardware latency)")
            for item in guide():
                domain=report.get("domains",{}).get(item["id"])
                lines.append(item["name"]+(" — "+str(domain["accuracy"])+"%" if domain else " — Not assessed"))
                lines.extend([item["method"],"Example: "+item["application"],""])
            if report.get("practice_recommendations"):
                lines.extend(["Practice next: "+", ".join(SKILLS[x["skill"]][0] for x in report["practice_recommendations"])])
            text="\n".join(lines)
            if text != output.toPlainText(): output.setPlainText(text)
        run.clicked.connect(lambda:fire("start_assessment"))
        stop.clicked.connect(lambda:fire("stop_assessment"))
        index.clicked.connect(lambda:fire("index_knowledge"))
        timer=QTimer(page)
        timer.timeout.connect(refresh)
        timer.start(1000)
        refresh()
        return page
