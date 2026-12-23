"""Apollo V2 inference control plane. Metadata only: never prompt, reply, URL or key.

The runtime installs one broker in its desktop process before loading modules.
Existing clients retain their transport, streaming and cancellation contracts.
Provider-specific pricing/approval constraints remain in IntelligenceGateway.
"""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
import uuid

from apollo_storage import StorageLayout


class CognitiveDenied(PermissionError):
    """An inference/action boundary refused a request before transport access."""


# Model-supplied booleans and stored Developer permissions cannot grant these.
# Owner-only means not exposed through the model/automation action bus; existing
# owner UI uses separate methods. Some operations have no approved UI yet.
OWNER_ONLY = frozenset({
    "core_services__set_permission",
    "core_services__apply_permission_profile",
    "core_services__clear_module_quarantine",
    "update_manager__configure_update_source",
    "terminal_bridge__run_command",
    "dependency_manager__install_package",
    "dependency_manager__install_into_env",
    "device_bridge__write_serial",
    "process_manager__terminate_process",
    "automation_engine__create_automation",
    "automation_engine__remove_automation",
})


def owner_only(capability):
    return str(capability).lower() in OWNER_ONLY


def protected_state_key(key):
    return str(key).strip().casefold().startswith(("permissions.", "cognition."))


_source = ContextVar("apollo_inference_source", default="local-client")
_process_lock = threading.RLock()
_process_core = None
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,159}$")


def _identifier(value, default="unknown"):
    value = str(value or "")
    if not _ID.fullmatch(value) or value.lower().startswith(("sk-", "ghp_", "github_pat_", "bearer")):
        return default
    return value


def current_core():
    with _process_lock:
        return _process_core


def install_process_core(core):
    """Trusted application startup only; no model/tool API installs a broker."""
    global _process_core
    with _process_lock:
        _process_core = core


def uninstall_process_core(core):
    global _process_core
    with _process_lock:
        if _process_core is core:
            _process_core = None


@contextmanager
def inference_scope(source):
    token = _source.set(_identifier(source))
    try:
        yield
    finally:
        _source.reset(token)


def _process_start(pid):
    # psutil is already an Apollo requirement. Unknown is not proof of death.
    try:
        import psutil
        try:
            return psutil.Process(pid).create_time()
        except psutil.NoSuchProcess:
            return -1.0
        except (psutil.AccessDenied, OSError):
            return None
    except ImportError:
        return None


def _token_count(value):
    return value if type(value) is int and 0 <= value <= 10**9 else None


@dataclass
class Receipt:
    request_id: str
    actual_model: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None

    def metrics(self, metrics=None, *, actual_model=None, total_tokens=None):
        values = metrics or {}
        self.actual_model = _identifier(actual_model or values.get("model"), "")
        self.input_tokens = _token_count(values.get("prompt_eval_count"))
        self.output_tokens = _token_count(values.get("eval_count"))
        self.total_tokens = _token_count(total_tokens)
        if self.total_tokens is None and self.input_tokens is not None and self.output_tokens is not None:
            self.total_tokens = self.input_tokens + self.output_tokens


class CognitiveCore:
    """Durable request lifecycle/broker. The existing Runtime owns this component."""
    def __init__(self, base_dir, trusted_endpoint=None):
        storage = StorageLayout(Path(base_dir).resolve())
        storage.ensure_layout()
        self.path = storage.databases / "cognitive_core.db"
        self.trusted_endpoint = trusted_endpoint or (lambda: "")
        self.session = uuid.uuid4().hex
        self.pid = os.getpid()
        self.process_start = _process_start(self.pid)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS inference_receipts(
                id TEXT PRIMARY KEY, session TEXT NOT NULL, pid INTEGER NOT NULL, process_start REAL,
                started REAL NOT NULL, finished REAL, source TEXT NOT NULL, provider TEXT NOT NULL,
                requested_model TEXT NOT NULL, actual_model TEXT, status TEXT NOT NULL,
                latency_ms INTEGER, input_tokens INTEGER, output_tokens INTEGER, total_tokens INTEGER,
                error_kind TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS cognitive_recent ON inference_receipts(started DESC)")
        self.recover_interrupted()

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def recover_interrupted(self, process_start=_process_start):
        """Only mark work orphaned when its original process is proven gone."""
        count = 0
        with closing(self._connect()) as db, db:
            rows = db.execute("SELECT id,pid,process_start FROM inference_receipts WHERE status='running'").fetchall()
            for row in rows:
                observed = process_start(row["pid"])
                if observed == -1.0 or (observed is not None and row["process_start"] is not None
                                         and abs(observed - row["process_start"]) > 1.0):
                    count += db.execute(
                        "UPDATE inference_receipts SET status='interrupted',finished=?,error_kind='ProcessExited' "
                        "WHERE id=? AND status='running'", (time.time(), row["id"])).rowcount
        return count

    def _authorize_private(self, endpoint, model):
        try:
            parts = urlsplit(str(endpoint))
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
                raise ValueError()
        except ValueError:
            raise CognitiveDenied("Invalid configured inference endpoint.") from None
        if "cloud" in str(model).casefold():
            raise CognitiveDenied("Cloud model names must use an individually reviewed public Gateway route.")
        if parts.hostname.lower() in ("localhost", "127.0.0.1", "::1"):
            return
        # Preserve an explicitly configured owner-managed remote Ollama/server
        # endpoint, but never permit an arbitrary module-selected private route.
        if str(endpoint).rstrip("/") != str(self.trusted_endpoint() or "").rstrip("/"):
            raise CognitiveDenied("Private inference is restricted to loopback or your configured model endpoint.")
        if os.environ.get("APOLLO_SAFE_MODE") == "1":
            raise CognitiveDenied("Remote inference is blocked by safe mode.")

    @contextmanager
    def request(self, *, provider, model, endpoint, source=None, public_approved=False,
                external=False, cancelled=None):
        """Authorize, reserve and finish a real inference request around its transport.

        Only provider adapters call this, never the LLM. No text, messages, URL,
        credential, tool arguments or exception body is written to the journal.
        """
        receipt = Receipt(uuid.uuid4().hex)
        started, mono = time.time(), time.monotonic()
        provider = _identifier(provider)
        source = _identifier(source or _source.get())
        model_name = _identifier(model)
        with closing(self._connect()) as db, db:
            db.execute("""INSERT INTO inference_receipts(id,session,pid,process_start,started,source,provider,
                         requested_model,status) VALUES(?,?,?,?,?,?,?,?,?)""",
                       (receipt.request_id, self.session, self.pid, self.process_start, started,
                        source, provider, model_name, "running"))
        status, error_kind = "completed", None
        try:
            if external:
                if os.environ.get("APOLLO_SAFE_MODE") == "1" or public_approved is not True:
                    raise CognitiveDenied("External inference requires an approved public prompt outside safe mode.")
            else:
                self._authorize_private(endpoint, model)
            yield receipt
            if cancelled is not None and cancelled():
                status = "cancelled"
        except CognitiveDenied as exc:
            status, error_kind = "blocked", type(exc).__name__
            raise
        except GeneratorExit:
            status = "cancelled"
            raise
        except BaseException as exc:
            status = "cancelled" if cancelled is not None and cancelled() else "failed"
            error_kind = _identifier(type(exc).__name__)
            raise
        finally:
            elapsed = max(0, round((time.monotonic() - mono) * 1000))
            with closing(self._connect()) as db, db:
                db.execute("""UPDATE inference_receipts SET finished=?,status=?,latency_ms=?,actual_model=?,
                    input_tokens=?,output_tokens=?,total_tokens=?,error_kind=? WHERE id=? AND status='running'""",
                    (time.time(), status, elapsed, receipt.actual_model or None,
                     receipt.input_tokens, receipt.output_tokens, receipt.total_tokens,
                     error_kind, receipt.request_id))

    def recent(self, limit=100):
        with closing(self._connect()) as db:
            return [dict(row) for row in db.execute(
                """SELECT id,started,finished,source,provider,requested_model,actual_model,status,latency_ms,
                   input_tokens,output_tokens,total_tokens,error_kind
                   FROM inference_receipts ORDER BY started DESC LIMIT ?""", (max(1, min(500, int(limit))),))]

    def summary(self, hours=24):
        cutoff = time.time() - max(1, min(168, int(hours))) * 3600
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT status,count(*) AS count FROM inference_receipts
                                 WHERE started>=? GROUP BY status""", (cutoff,)).fetchall()
            totals = db.execute("""SELECT avg(latency_ms) AS latency_ms,sum(total_tokens) AS tokens
                                   FROM inference_receipts WHERE started>=? AND status='completed'""",
                                (cutoff,)).fetchone()
        return {"hours": max(1, min(168, int(hours))), "states": {r["status"]: r["count"] for r in rows},
                "mean_completed_latency_ms": round(totals["latency_ms"]) if totals["latency_ms"] is not None else None,
                "reported_tokens": totals["tokens"]}
