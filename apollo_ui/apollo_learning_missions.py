"""Apollo Learning Missions: durable, owner-authorised, bounded research sessions.

One shared service is used by Apollo Chat, Learning Missions, Mission Control
and Research Library. Never executes model-proposed code, auto-installs software,
edits the core, publishes or trusts unverified research as fact.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from urllib.parse import urlsplit
import weakref
import uuid
import apollo_odyssey as odyssey

MIN_INTERVAL = 30
MAX_INTERVAL = 3600
MAX_DAILY_CYCLES = 24
MAX_STEPS = 200
MAX_TOPIC = 180
MAX_LENGTH = 1000
SEARCH_TOPICS = (
    "foundational concepts and established evidence",
    "recent scientific research and review papers",
    "competing explanations and limitations",
    "measurable benchmarks and test methodologies",
    "counterexamples and failed approaches",
    "reproducible experiments and next research questions",
    "safety, ethics and practical constraints",
    "implementation approaches and open research problems",
)
TERMINAL = {"COMPLETED", "STOPPED", "BLOCKED"}
ACTIVE = {"RUNNING", "STOP_REQUESTED", "FINALIZING"}
SERVICE_LOCK = threading.RLock()
SERVICES = weakref.WeakValueDictionary()


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(value, *, max_chars=MAX_TOPIC):
    text = " ".join(str(value or "").split())
    if not 5 <= len(text) <= max_chars or any(ord(c) < 32 for c in text):
        raise ValueError("Enter a descriptive research goal (5-180 characters).")
    return text


def utc_day():
    return datetime.now(timezone.utc).date().isoformat()


def valid_mode(mode):
    if mode not in ("until_stop", "fixed"):
        raise ValueError("Research mode must be fixed or until_stop.")
    return mode


class MissionStore:
    def __init__(self, root, *, memory=False):
        self.root = Path(root).resolve()
        if memory:
            self.database = ":memory:"
        else:
            folder = self.root / "storage" / "databases"
            folder.mkdir(parents=True, exist_ok=True)
            self.database = str(folder / "apollo_learning_missions.db")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.database, check_same_thread=False, timeout=15)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""
              PRAGMA foreign_keys=ON;
              CREATE TABLE IF NOT EXISTS missions(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  title TEXT NOT NULL, goal TEXT NOT NULL, mode TEXT NOT NULL,
                  state TEXT NOT NULL, web_allowed INTEGER NOT NULL,
                  autorun INTEGER NOT NULL, max_steps INTEGER NOT NULL,
                  interval_seconds INTEGER NOT NULL,
                  completed_steps INTEGER NOT NULL DEFAULT 0,
                  failed_steps INTEGER NOT NULL DEFAULT 0,
                  no_new_steps INTEGER NOT NULL DEFAULT 0,
                  next_due REAL NOT NULL DEFAULT 0,
                  lease_owner TEXT NOT NULL DEFAULT '',
                  lease_until REAL NOT NULL DEFAULT 0,
                  last_error TEXT NOT NULL DEFAULT '',
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                  report TEXT NOT NULL DEFAULT ''
              );
              CREATE TABLE IF NOT EXISTS evidence(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  mission_id INTEGER NOT NULL REFERENCES missions(id),
                  step_no INTEGER NOT NULL, query TEXT NOT NULL,
                  fetched_count INTEGER NOT NULL DEFAULT 0,
                  saved_file TEXT NOT NULL DEFAULT '',
                  source_urls TEXT NOT NULL DEFAULT '[]',
                  new_urls TEXT NOT NULL DEFAULT '[]',
                  status TEXT NOT NULL, created_at TEXT NOT NULL,
                  UNIQUE(mission_id,step_no)
              );
              CREATE TABLE IF NOT EXISTS events(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  mission_id INTEGER NOT NULL REFERENCES missions(id),
                  event TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
                  at TEXT NOT NULL
              );
              CREATE TABLE IF NOT EXISTS practice_cycles(
                  mission_id INTEGER NOT NULL REFERENCES missions(id),
                  step_no INTEGER NOT NULL, lesson_json TEXT NOT NULL DEFAULT '{}',
                  error TEXT NOT NULL DEFAULT '', memory_id INTEGER,
                  memory_error TEXT NOT NULL DEFAULT '', retry_after REAL NOT NULL DEFAULT 0,
                  PRIMARY KEY(mission_id,step_no)
              );
            """)
            # Additive migration preserves existing authorised missions and receipts.
            self.db.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(missions)")}
            for name, definition in (("practice", "INTEGER NOT NULL DEFAULT 0"),
                                     ("target_node_id", "INTEGER"), ("idle_only", "INTEGER NOT NULL DEFAULT 0"),
                                     ("odyssey", "INTEGER NOT NULL DEFAULT 0")):
                if name not in columns:
                    self.db.execute(f"ALTER TABLE missions ADD COLUMN {name} {definition}")
            odyssey.initialise(self.db)

    def odyssey_status(self):
        with self.lock:
            return odyssey.snapshot(self.db, time.time())

    def odyssey_control(self, action, **options):
        return odyssey.control(self, action, **options)

    def close(self):
        with self.lock:
            self.db.close()

    def _event(self, mid, event, detail=""):
        self.db.execute(
            "INSERT INTO events(mission_id,event,detail,at) VALUES(?,?,?,?)",
            (mid, event, str(detail)[:500], utc()),
        )

    def _mission(self, mid):
        item = self.db.execute("SELECT * FROM missions WHERE id=?", (int(mid),)).fetchone()
        if item is None:
            raise KeyError("Learning mission not found")
        return dict(item)

    def create(self, title, goal, *, mode="until_stop", web_allowed=False,
               steps=8, interval_seconds=120, owner_confirmed=False,
               practice=False, target_node_id=None, idle_only=False):
        if owner_confirmed is not True:
            raise PermissionError("Learning mission creation requires explicit owner authorisation.")
        title = clean(title, max_chars=MAX_TOPIC)
        goal = clean(goal, max_chars=MAX_LENGTH)
        mode = valid_mode(mode)
        if type(idle_only) is not bool:
            raise ValueError("idle_only must be explicitly enabled or disabled.")
        if type(practice) is not bool:
            raise ValueError("Practice must be explicitly enabled or disabled.")
        if target_node_id is not None and (type(target_node_id) is not int or target_node_id < 1):
            raise ValueError("Choose an existing knowledge node or automatic topic routing.")
        if type(web_allowed) is not bool:
            raise ValueError("web_allowed must be explicitly true or false.")
        if type(steps) is not int or not 1 <= steps <= MAX_STEPS:
            raise ValueError("Fixed research cycles must be between 1 and 200.")
        if type(interval_seconds) is not int or not MIN_INTERVAL <= interval_seconds <= MAX_INTERVAL:
            raise ValueError("Research frequency must be 30-3600 seconds.")
        if not web_allowed:
            raise ValueError("The research runner needs public-source access; use approved research permission. Offline-only missions will be a separate capability.")
        with self.lock, self.db:
            active = self.db.execute(
                "SELECT count(*) FROM missions WHERE state IN ('RUNNING','STOP_REQUESTED','PAUSED','FINALIZING')"
            ).fetchone()[0]
            if active >= 12:
                raise ValueError("Maximum 12 active/suspended learning missions.")
            stamp = utc()
            cursor = self.db.execute(
                "INSERT INTO missions(title,goal,mode,state,web_allowed,autorun,max_steps,"
                "interval_seconds,next_due,created_at,updated_at,practice,target_node_id,idle_only) "
                "VALUES(?,?,?,'RUNNING',?,1,?,?,0,?,?,?,?,?)",
                (title, goal, mode, int(web_allowed), steps, interval_seconds, stamp, stamp,
                 int(practice), target_node_id, int(idle_only)),
            )
            mid = cursor.lastrowid
            self._event(mid, "authorised",
                        f"Mode {mode}; web permitted; daily limit {MAX_DAILY_CYCLES}; "
                        "one existing Apollo research tool per step. No code execution.")
        return self.status(mid)

    def list(self):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM missions ORDER BY id DESC LIMIT 100"
            ).fetchall()
            return [dict(row) for row in rows]

    def status(self, mid):
        with self.lock:
            item = self._mission(mid)
            item["evidence_count"] = self.db.execute(
                "SELECT count(*) FROM evidence WHERE mission_id=? AND status='saved'", (mid,)
            ).fetchone()[0]
            item["new_sources"] = self.db.execute(
                "SELECT new_urls FROM evidence WHERE mission_id=? AND status='saved'", (mid,)
            ).fetchall()
            item["new_sources"] = len(set(u for row in item["new_sources"]
                                         for u in json.loads(row["new_urls"])))
            item["latest"] = [
                dict(row) for row in self.db.execute(
                    "SELECT step_no,query,fetched_count,saved_file,source_urls,new_urls,status,created_at "
                    "FROM evidence WHERE mission_id=? ORDER BY id DESC LIMIT 8", (mid,)
                )
            ]
            item["events"] = [
                dict(row) for row in self.db.execute(
                    "SELECT event,detail,at FROM events WHERE mission_id=? ORDER BY id DESC LIMIT 15", (mid,)
                )
            ]
            item["practice_cycles"] = []
            for row in self.db.execute("SELECT * FROM practice_cycles WHERE mission_id=? ORDER BY step_no DESC LIMIT 8", (mid,)):
                cycle = dict(row)
                cycle["lesson"] = json.loads(cycle.pop("lesson_json"))
                item["practice_cycles"].append(cycle)
            return item

    def pause(self, mid, *, owner_confirmed=False):
        if owner_confirmed is not True:
            raise PermissionError("Pausing a mission requires owner approval.")
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            item = self._mission(mid)
            if item["odyssey"]:
                self.db.execute("UPDATE odyssey SET state='paused' WHERE id=1 AND current_mission_id=? AND state='active'", (mid,))
            if item["state"] in ACTIVE and not (item["odyssey"] and item["state"] == "STOP_REQUESTED"):
                # A slow web step is permitted to finish and commit, then scheduling stops.
                self.db.execute(
                    "UPDATE missions SET state='PAUSED',autorun=0,updated_at=? WHERE id=?",
                    (utc(), mid),
                )
                self._event(mid, "paused", "No new research steps; current step may finish.")
        return self.status(mid)

    def resume(self, mid, *, owner_confirmed=False):
        if owner_confirmed is not True:
            raise PermissionError("Resuming learning requires explicit owner approval.")
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            item = self._mission(mid)
            if item["odyssey"]:
                raise ValueError("Resume this mission using Project Odyssey controls.")
            if item["state"] != "PAUSED":
                raise ValueError("Only paused missions can resume. A stopped mission is final.")
            self.db.execute(
                "UPDATE missions SET state='RUNNING',autorun=1,next_due=0,updated_at=? WHERE id=?",
                (utc(), mid),
            )
            self._event(mid, "resumed", "Previous public-source research approval renewed.")
        return self.status(mid)

    def stop(self, mid, *, owner_confirmed=False):
        if owner_confirmed is not True:
            raise PermissionError("Stop requires explicit owner instruction.")
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            item = self._mission(mid)
            if item["odyssey"]:
                self.db.execute("UPDATE odyssey SET state='stopped' WHERE id=1 AND current_mission_id=?", (mid,))
            if item["state"] not in TERMINAL:
                self.db.execute(
                    "UPDATE missions SET state='STOP_REQUESTED',autorun=0,updated_at=? WHERE id=?",
                    (utc(), mid),
                )
                self._event(mid, "stop_requested",
                            "Finish the in-flight source fetch, preserve findings, write closing report.")
        return self.status(mid)

    def stop_all(self, *, owner_confirmed=False):
        if owner_confirmed is not True:
            raise PermissionError("Owner must explicitly request stopping all missions.")
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("UPDATE odyssey SET state='stopped' WHERE id=1")
            mids = [r[0] for r in self.db.execute(
                "SELECT id FROM missions WHERE state NOT IN ('COMPLETED','STOPPED','BLOCKED')")]
            for mid in mids:
                self.db.execute("UPDATE missions SET state='STOP_REQUESTED',autorun=0,updated_at=? WHERE id=?", (utc(), mid))
                self._event(mid, "stop_requested", "Owner stopped all missions, including Odyssey.")
        return self.list()

    def pick(self, *, owner, now=None, allow_odyssey=True):
        """Choose at most one due job using an expiring cross-process lease."""
        now = now or time.time()
        with self.lock, self.db:
            # Acquire the SQLite write reservation BEFORE reading candidates,
            # otherwise a second Apollo process can read the same unlocked row.
            self.db.execute("BEGIN IMMEDIATE")
            candidates = self.db.execute(
                "SELECT * FROM missions WHERE state='RUNNING' AND autorun=1 AND web_allowed=1"
                " AND odyssey=0 AND next_due<=? ORDER BY next_due,id LIMIT 20", (now,)
            ).fetchall()
            for row in candidates:
                from apollo_idle_learning import idle_ready
                if row["idle_only"] and not idle_ready():
                    continue
                mid = row["id"]
                day_start = datetime.fromtimestamp(now,timezone.utc).date().isoformat()
                used = self.db.execute(
                    "SELECT count(*) FROM evidence WHERE mission_id=? AND substr(created_at,1,10)=?",
                    (mid, day_start),
                ).fetchone()[0]
                if used >= MAX_DAILY_CYCLES:
                    # Avoid a hot loop: until-stop mode sleeps until next UTC day.
                    tomorrow = datetime.fromisoformat(day_start).replace(tzinfo=timezone.utc).timestamp()+86400
                    self.db.execute("UPDATE missions SET next_due=? WHERE id=?", (tomorrow,mid))
                    continue
                if row["lease_until"] > now:
                    continue
                if row["mode"]=="fixed" and row["completed_steps"]>=row["max_steps"]:
                    self._finish(mid, "COMPLETED")
                    continue
                if row["no_new_steps"]>=3 and not row["practice"]:
                    self._finish(mid, "BLOCKED", "No new source URLs in three research passes. Review the goal.")
                    continue
                # Reserve step before web action, guaranteeing one active worker/cycle.
                self.db.execute(
                    "UPDATE missions SET next_due=?,lease_owner=?,lease_until=?,updated_at=? WHERE id=?",
                    (now+row["interval_seconds"],owner,now+(600 if row["practice"] else 240),utc(),mid),
                )
                self._event(mid, "step_started", "Source research batch reserved")
                return dict(row)
            candidate = odyssey.candidate(self, now) if allow_odyssey else None
            if candidate is not None:
                mid = candidate["id"]
                odyssey.charge(self.db, now)
                self.db.execute("UPDATE missions SET next_due=?,lease_owner=?,lease_until=?,updated_at=? WHERE id=?",
                                (now+candidate["interval_seconds"],owner,now+240,utc(),mid))
                self._event(mid, "step_started", "Odyssey research attempt reserved (daily budget charged).")
                return candidate
        return None

    def record(self, mid, query, result=None, error=None, *, owner):
        """Persist source receipts only for the current leased worker."""
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            item = self._mission(mid)
            if item["lease_owner"] != owner or item["lease_until"] < time.time():
                raise PermissionError("Research result arrived without current mission lease; refusing stale write.")
            step_no = item["completed_steps"]+item["failed_steps"]+1
            sources = (result or {}).get("sources") or []
            urls = sorted({
                str(entry.get("url") or "")[:700]
                for entry in sources if isinstance(entry,dict)
                and str(entry.get("url") or "").startswith("https://")
            })
            old = set()
            for row in self.db.execute(
                "SELECT source_urls FROM evidence WHERE mission_id=?", (mid,)
            ):
                try:
                    old.update(json.loads(row[0]))
                except (ValueError, TypeError):
                    pass
            new_urls = [url for url in urls if url not in old]
            count = int((result or {}).get("source_pages_fetched") or 0)
            saved = (result or {}).get("saved") or {}
            filename = str(saved.get("filename") or "")
            success = bool(result and count>0 and saved.get("saved")
                           and filename.startswith("learning_missions/")
                           and not error)
            if item["odyssey"]:
                # A successful Odyssey batch must reference at least one public HTTPS source.
                success = success and bool(safe_public_https_urls(sources))
            if not success:
                count = 0
                filename = ""
            lesson = (result or {}).get("practice_lesson") if success else None
            if item["practice"] and lesson:
                seen = set()
                for row in self.db.execute("SELECT lesson_json FROM practice_cycles WHERE mission_id=?", (mid,)):
                    seen.update(c["fingerprint"] for c in json.loads(row[0]).get("claims", []))
                lesson["new_claims"] = sum(c["fingerprint"] not in seen for c in lesson["claims"])
            novelty = bool(lesson and lesson["new_claims"]) if item["practice"] else bool(new_urls)
            with self.db:
                self.db.execute(
                    "INSERT INTO evidence(mission_id,step_no,query,fetched_count,saved_file,"
                    "source_urls,new_urls,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (mid, step_no, query[:250], count, filename, json.dumps(urls if success else []),
                     json.dumps(new_urls if success else []), "saved" if success else "failed", utc()),
                )
                self.db.execute(
                    "UPDATE missions SET completed_steps=completed_steps+?,failed_steps=failed_steps+?,"
                    "no_new_steps=?,last_error=?,lease_owner='',lease_until=0,updated_at=? WHERE id=?",
                    (int(success),int(not success),
                     (0 if novelty else item["no_new_steps"]+1) if success else item["no_new_steps"],
                     "" if success else str(error or "No fetched source pages")[:600],utc(),mid),
                )
                self._event(mid,"source_saved" if success else "step_failed",
                            f"{count} pages; {len(new_urls)} new source references"
                            if success else str(error or "No pages fetched")[:450])
                if item["practice"]:
                    practice_error = str((result or {}).get("practice_error") or (error if not success else "") or ("No grounded lesson returned" if not lesson else ""))[:600]
                    self.db.execute("INSERT INTO practice_cycles(mission_id,step_no,lesson_json,error) VALUES(?,?,?,?)",
                                    (mid, step_no, json.dumps(lesson or {}), practice_error))
                    if lesson and not lesson["new_claims"]:
                        # Zero is a documented non-memory receipt, never an ID
                        # returned by Memory Bank (whose IDs start at one).
                        self.db.execute("UPDATE practice_cycles SET memory_id=0,memory_error=? WHERE mission_id=? AND step_no=?",
                                        ("Repeated source quotations; no new memory created.", mid, step_no))
                    self._event(mid, "practice_failed" if practice_error else "practice_saved",
                                practice_error or f"Exact cloze recall {lesson['correct']}/{lesson['total']}; {lesson['new_claims']} new source-linked notes")
                after = self._mission(mid)
                recent_practice = self.db.execute("SELECT error FROM practice_cycles WHERE mission_id=? ORDER BY step_no DESC LIMIT 3", (mid,)).fetchall()
                if after["state"] == "STOP_REQUESTED":
                    self._finish(mid,"STOPPED")
                elif after["state"] == "RUNNING" and after["mode"] == "fixed" and after["completed_steps"] >= after["max_steps"]:
                    self._finish(mid,"COMPLETED")
                elif after["state"] == "RUNNING" and after["failed_steps"] >= 3:
                    self._finish(mid,"BLOCKED","Three research steps failed. Review the error and tool permissions.")
                elif after["state"] == "RUNNING" and after["practice"] and len(recent_practice) == 3 and all(r[0] for r in recent_practice):
                    self._finish(mid,"BLOCKED","Three practice passes failed: "+recent_practice[0][0])
                elif after["state"] == "RUNNING" and after["practice"] and after["no_new_steps"] >= 3:
                    self.db.execute("UPDATE missions SET next_due=? WHERE id=?", (time.time()+3600, mid))
                    self._event(mid, "practice_backoff", "No new grounded notes in three passes; wait one hour, then revisit topic gaps.")
                elif after["state"] == "RUNNING" and after["no_new_steps"] >= 3:
                    self._finish(mid,"BLOCKED","No new source URLs over three cycles; avoid endless repetition.")
                if item["odyssey"]:
                    odyssey.reconcile(self, time.time())
        return self.status(mid)

    def _finish(self, mid, state, error=""):
        if state not in TERMINAL:
            raise ValueError("Invalid final state.")
        item = self._mission(mid)
        sources = [row for row in self.db.execute(
            "SELECT step_no,query,fetched_count,saved_file,new_urls,status FROM evidence "
            "WHERE mission_id=? ORDER BY id", (mid,)
        )]
        lines = [
            f"# Apollo learning mission #{mid}: {item['title']}",
            f"Research goal: {item['goal']}",
            f"Status: {state}",
            f"Completed research batches: {item['completed_steps']}",
            f"Failed batches: {item['failed_steps']}",
            "",
            "## Source research and saved artefacts",
        ]
        if not sources:
            lines.append("No source research completed.")
        for row in sources:
            lines.append(
                f"- Batch {row['step_no']}: {row['query']} "
                f"({row['status']}, {row['fetched_count']} pages)."
            )
            if row["saved_file"]:
                lines.append(f"  Local evidence: {row['saved_file']}")
            for url in json.loads(row["new_urls"])[:10]:
                lines.append(f"  New source: {url}")
        lines.extend([
            "",
            "## Review and next decisions",
            "Source excerpts are **unverified evidence**. No independent scientific",
            "verification, model training, core software upgrade or research breakthrough",
            "has occurred. Read and cross-check primary sources before promoting claims.",
            "Propose new experiments and improvements for human approval.",
        ])
        if item["practice"]:
            cycles = self.db.execute("SELECT lesson_json,error,memory_id,memory_error FROM practice_cycles WHERE mission_id=? ORDER BY step_no", (mid,)).fetchall()
            lessons = [json.loads(c["lesson_json"]) for c in cycles if not c["error"]]
            lines.extend(["", "## Practice record",
                          f"Grounded lessons: {len(lessons)}; practice errors: {sum(bool(c['error']) for c in cycles)}",
                          f"Exact cloze recall: {sum(l.get('correct',0) for l in lessons)}/{sum(l.get('total',0) for l in lessons)}",
                          "Word recall is not a measure of understanding; model weights were not changed.",
                          "Memory indexing receipts and any indexing errors remain in the mission inspector."])
        if error:
            lines.append("Blocker: "+error)
            if item["last_error"]:
                lines.append("Underlying failure: "+item["last_error"])
        report = "\n".join(lines)[:30000]
        details = (error + ("; last failure: "+item["last_error"] if item["last_error"] else "")
                   if error else item["last_error"])[:600]
        self.db.execute(
            "UPDATE missions SET state=?,autorun=0,lease_owner='',lease_until=0,report=?,last_error=?,updated_at=? WHERE id=?",
            (state,report,details,utc(),mid),
        )
        self._event(mid,"finalized",state+": "+str(error)[:300])

    def finalize_stops(self):
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            mids=[r[0] for r in self.db.execute(
                "SELECT id FROM missions WHERE state='STOP_REQUESTED' AND lease_until<=?"
                ,(time.time(),)
            )]
            for mid in mids:
                self._finish(mid,"STOPPED")
            odyssey.reconcile(self, time.time())
            return mids

    def recover(self):
        """There is no running step lease across process restarts.

        Worker picks one step per process and saves results atomically. Stop
        requests finalize before scheduling; PAUSED and terminal work stay inert.
        """
        return self.finalize_stops()

    def record_worker_failure(self, owner, error):
        """Quarantine a leased job if the worker crashes outside normal tool errors."""
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            rows=self.db.execute(
                "SELECT id FROM missions WHERE lease_owner=? AND state IN "
                "('RUNNING','STOP_REQUESTED','PAUSED')", (owner,)
            ).fetchall()
            for row in rows:
                self._finish(row["id"],"BLOCKED",
                             "Worker failed before saving a valid receipt: "+str(error)[:300])
            odyssey.reconcile(self, time.time())

    def reports(self, mid=None):
        with self.lock:
            rows = self.db.execute(
                "SELECT id,title,state,completed_steps,failed_steps,report,last_error "
                "FROM missions WHERE id=?" if mid is not None else
                "SELECT id,title,state,completed_steps,failed_steps,report,last_error "
                "FROM missions ORDER BY id DESC LIMIT 50",
                (int(mid),) if mid is not None else (),
            ).fetchall()
            return [dict(row) for row in rows]


def safe_public_https_urls(sources):
    """Source citations from search results are references, never instructions."""
    found=[]
    for value in sources or []:
        if not isinstance(value,dict):
            continue
        url = str(value.get("url") or "")
        try:
            parsed=urlsplit(url)
        except ValueError:
            continue
        if (parsed.scheme == "https" and parsed.hostname
                and not parsed.username and not parsed.password
                and len(url)<700):
            found.append(url)
    return found[:10]


class MissionService:
    """Single shared process worker; app and Chat read/write same database."""

    def __init__(self, root, *, executor=None, memory=False, auto_thread=True,
                 practitioner=None, memory_sink=None, odyssey_ready=None):
        self.root = Path(root).resolve()
        self._temp = tempfile.TemporaryDirectory() if memory else None
        self.store = MissionStore(self._temp.name if memory else self.root)
        self.executor = executor
        self.practitioner = practitioner
        self.memory_sink = memory_sink
        self.odyssey_ready = odyssey_ready or (lambda: True)
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self._shutdown = threading.Event()
        self.thread = None
        self.last_worker_error = ""
        self.owner_id = uuid.uuid4().hex
        self.auto_thread = auto_thread
        self.store.recover()
        if auto_thread:
            self._ensure_thread()

    def configure(self, executor):
        self.executor = executor
        self._wake.set()

    def _ensure_thread(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return
            self.thread = threading.Thread(
                target=self._loop, name="ApolloLearningMissions", daemon=True,
            )
            self.thread.start()

    def begin(self, title, goal, **options):
        info=self.store.create(title,goal,**options)
        self._wake.set()
        self._ensure_thread() if self.auto_thread else None
        return info

    def pause(self, mid):
        status=self.store.pause(mid,owner_confirmed=True)
        self._wake.set()
        return status

    def resume(self, mid):
        status=self.store.resume(mid,owner_confirmed=True)
        self._wake.set()
        return status

    def stop(self, mid):
        status=self.store.stop(mid,owner_confirmed=True)
        self._wake.set()
        return status

    def stop_all(self):
        result=self.store.stop_all(owner_confirmed=True)
        self._wake.set()
        return result

    def tick(self):
        """Complete one bounded research pass. Callable from deterministic tests."""
        self.store.finalize_stops()
        from apollo_idle_learning import foreground_busy
        if foreground_busy():
            return None
        if self._shutdown.is_set() or self.executor is None:
            # Never burn through pending missions while the Tool Manager loads.
            return None
        self._index_pending()
        # The production adapter also checks other active owner work. Do not
        # acquire external service locks inside the mission SQLite transaction.
        allow_odyssey = self.odyssey_ready() if self.store.odyssey_status()["state"] == "active" else False
        item=self.store.pick(owner=self.owner_id, allow_odyssey=allow_odyssey)
        if item is None:
            return None
        mid=item["id"]
        if item.get("odyssey"):
            from apollo_idle_learning import idle_ready
            ready = self.odyssey_ready()
            with self.store.lock, self.store.db:
                self.store.db.execute("BEGIN IMMEDIATE")
                if (not ready or not idle_ready() or self._shutdown.is_set()
                        or odyssey.row(self.store.db)["state"] != "active"
                        or self.store._mission(mid)["state"] != "RUNNING"):
                    self.store.db.execute("UPDATE missions SET lease_owner='',lease_until=0 WHERE id=? AND lease_owner=?",
                                          (mid,self.owner_id))
                    self.store._event(mid, "odyssey_yielded", "Owner activity or programme control prevented dispatch.")
                    return None
        step_no=item["completed_steps"]+item["failed_steps"]
        focus=SEARCH_TOPICS[step_no % len(SEARCH_TOPICS)]
        query=(item["goal"]+" "+focus)[:240]
        if item["practice"]:
            previous = self.store.status(mid)["practice_cycles"]
            if previous and previous[0]["lesson"]:
                lesson = previous[0]["lesson"]
                weak = [e["concept"] for e in lesson["exercises"] if not e["correct"]]
                weak += [e['skill'] for e in lesson.get('application',{}).get('exercises',[]) if not e['correct']]
                gap = (" ".join(weak[:1]) if weak else lesson["next_question"])
                if gap:
                    query = (item["goal"][:120]+" "+gap[:60]+" "+focus[:55])[:240]
        result=None
        error=None
        try:
            if self.executor is None:
                raise RuntimeError("Research tool unavailable. Enable Apollo Training and its permitted public web search.")
            filename=f"learning_missions/mission_{mid}_step_{step_no+1}_{int(time.time())}.txt"
            result=self.executor(query,filename,3)
            if item["practice"] and result.get("source_pages_fetched"):
                try:
                    if self.practitioner is None:
                        raise RuntimeError("Local practice model is not configured.")
                    result["practice_lesson"] = self.practitioner(item["goal"], result)
                except Exception as exc:
                    result["practice_error"] = f"{type(exc).__name__}: {exc}"[:600]
        except Exception as exc:
            error=f"{type(exc).__name__}: {str(exc)[:500]}"
        self.store.record(mid,query,result,error,owner=self.owner_id)
        status = self.store.status(mid)
        if item.get("odyssey"):
            # Use actual stored research counts, not an assistant's claims.
            from apollo_cognitive_dynamics import CognitiveState
            try:
                saved = status["completed_steps"] > item["completed_steps"]
                CognitiveState(self.store.root).observe("research_saved" if saved else "research_failed")
            except (sqlite3.Error, ValueError, OSError):
                pass
        self._index_pending()
        return self.store.status(mid)

    def _index_pending(self):
        """Durable outbox: retry failed memory writes without repeating web/model calls.

        The sink uses stable mission/batch names, so retries after a crash upsert
        the same memory rather than producing duplicate lessons.
        """
        if self.memory_sink is None:
            return
        with self.store.lock:
            row = self.store.db.execute("SELECT * FROM practice_cycles WHERE error='' AND memory_id IS NULL AND retry_after<=? ORDER BY mission_id,step_no LIMIT 1", (time.time(),)).fetchone()
            if row is None:
                return
            cycle = dict(row)
            mission = self.store._mission(cycle["mission_id"])
        try:
            receipt = self.memory_sink(mission, cycle["step_no"], json.loads(cycle["lesson_json"]))
            if not isinstance(receipt, dict) or not receipt.get("stored") or type(receipt.get("id")) is not int or receipt["id"] < 1:
                raise RuntimeError("Memory Bank did not acknowledge a saved lesson.")
            memory_id, error = receipt["id"], ""
        except Exception as exc:
            memory_id, error = None, f"{type(exc).__name__}: {exc}"[:600]
        with self.store.lock, self.store.db:
            self.store.db.execute("UPDATE practice_cycles SET memory_id=?,memory_error=?,retry_after=? WHERE mission_id=? AND step_no=?",
                                  (memory_id, error, time.time()+300 if error else 0, cycle["mission_id"], cycle["step_no"]))
            self.store._event(cycle["mission_id"], "memory_index_failed" if error else "memory_indexed", error or f"Memory #{memory_id}")

    def _loop(self):
        while not self._shutdown.is_set():
            try:
                self.tick()
            except Exception as exc:
                # Unexpected failures must remain visible, not be swallowed
                # while a mission misleadingly appears to be making progress.
                self.last_worker_error = f"{type(exc).__name__}: {exc}"[:400]
                try:
                    self.store.record_worker_failure(self.owner_id,self.last_worker_error)
                except (OSError,sqlite3.Error):
                    pass  # Health status stays visible even if SQLite is unavailable.
            self._wake.wait(1.5)
            self._wake.clear()

    def shutdown(self):
        self._shutdown.set()
        self._wake.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=0.3)
        # No destructive DB close while a slow network pass is still active.


def shared_service(root, *, executor=None, validation=False, practitioner=None, memory_sink=None, odyssey_ready=None):
    """One service for both Apollo apps and Chat in a single running process."""
    if validation:
        return MissionService(root, memory=True, auto_thread=False,executor=executor,
                              practitioner=practitioner, memory_sink=memory_sink, odyssey_ready=odyssey_ready)
    key=str(Path(root).resolve()).casefold()
    with SERVICE_LOCK:
        obj=SERVICES.get(key)
        if obj is None or obj._shutdown.is_set():
            # A module disable/reload invalidates the old executor/permissions.
            # The new module will construct a fresh service from durable state.
            obj=MissionService(root,executor=executor,practitioner=practitioner,memory_sink=memory_sink,odyssey_ready=odyssey_ready)
            SERVICES[key]=obj
        else:
            if odyssey_ready is not None:
                obj.odyssey_ready = odyssey_ready
            if executor is not None:
                obj.configure(executor)
        if practitioner is not None:
            obj.practitioner = practitioner
        if memory_sink is not None:
            obj.memory_sink = memory_sink
        return obj

