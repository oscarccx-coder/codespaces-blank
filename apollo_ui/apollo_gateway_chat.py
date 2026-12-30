"""Explicitly approved, public-only Gateway turn for the existing Chat transcript.

This worker does not use ChatTask, local tools, memory retrieval, context builders,
attachments or stored history. The request contains exactly the approved public payload (a current question, optionally with owner-reviewed public Gateway context).
"""
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal, Slot
from apollo_intelligence_gateway import GatewayError, IntelligenceGateway, Ledger, PublicJob


class GatewayChatSignals(QObject):
    chunk = Signal(str)
    finished = Signal(str)
    failed = Signal(str)
    completed = Signal()


class GatewayChatTask(QRunnable):
    backend = "gateway"

    def __init__(self, db, route, mode, job, gateway_factory=IntelligenceGateway):
        super().__init__()
        self.setAutoDelete(False)
        self.db = Path(db)
        self.route = route
        self.mode = mode
        self.job = job
        self.provider = route.provider
        self.requested_model = route.model
        self.model = f"Gateway · {route.provider} · {route.model}"
        self.last_metrics = {}
        self.signals = GatewayChatSignals()
        self.stopped = threading.Event()
        self.engine = None
        self.gateway_factory = gateway_factory

    def cancel(self):
        self.stopped.set()
        if self.engine is not None:
            self.engine.cancel()

    @Slot()
    def run(self):
        try:
            if self.stopped.is_set():
                return
            if not isinstance(self.job, PublicJob) or not self.job.permitted():
                raise GatewayError("This public question requires explicit owner approval.")
            self.db.parent.mkdir(parents=True, exist_ok=True)
            self.engine = self.gateway_factory(None, Ledger(self.db), (self.route,), self.mode, False)
            if self.stopped.is_set():
                self.engine.cancel()
                return
            result = self.engine.consult_selected(self.route, self.job)
            if self.stopped.is_set():
                return
            if not result.get("external_untrusted") or result.get("requested_model") != self.route.model:
                raise GatewayError("Gateway returned an unverified inference route.")
            answer = result.get("message", {}).get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise GatewayError("The Gateway model returned no text.")
            self.signals.chunk.emit(answer)
            self.signals.finished.emit(answer)
        except GatewayError as exc:
            if not self.stopped.is_set():
                message = str(exc)
                if message == "HTTP 401":
                    message = "Gateway rejected the saved API key (401). Check Settings > API Keys."
                elif message == "HTTP 429":
                    message = "Gateway rate limit reached (429). Check the free plan quota."
                self.signals.failed.emit(message)
        except Exception:
            if not self.stopped.is_set():
                self.signals.failed.emit("Gateway request failed. Check the Gateway connection and local request statistics.")
        finally:
            self.signals.completed.emit()

