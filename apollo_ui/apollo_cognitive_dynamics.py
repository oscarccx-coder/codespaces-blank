"""Persistent, bounded behavioural heuristics. Never an authority or an executor.

Scores describe estimated workload/drives, not emotions, consciousness, answer
accuracy or hardware utilisation. Only fixed event labels and scores persist.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

BASE = {"curiosity": 65, "stimulation": 50, "initiative": 65,
        "confidence": 50, "uncertainty": 50, "creativity": 60,
        "focus": 60, "persistence": 65, "load": 0, "self_improvement": 75,
        "scepticism": 65}
LABELS = {"curiosity": "Curiosity", "stimulation": "Intellectual stimulation",
          "initiative": "Initiative", "confidence": "Operational confidence",
          "uncertainty": "Operational uncertainty", "creativity": "Creativity",
          "focus": "Focus", "persistence": "Persistence", "load": "Estimated load",
          "self_improvement": "Self-improvement drive", "scepticism": "Scepticism"}
EVENTS = {"simple_request", "complex_request", "normal_request", "work_started",
          "request_finished", "request_failed", "request_stopped",
          "research_saved", "research_failed"}
HISTORY_LIMIT = 100


def difficulty(text):
    """Transparent text-complexity proxy, NOT a judgement of user intelligence."""
    words = re.findall(r"\b\w+\b", str(text or "")[:6000])
    signals = len(re.findall(r"\b(?:compare|calculate|derive|implement|verify|design|debug|research|simulate|analyse|analyze)\b",
                             str(text or "")[:6000], re.I))
    return min(100, 12 + min(65, len(words)*2) + min(30, signals*12))


def transition(prior, event):
    if event not in EVENTS:
        raise ValueError("Unknown cognitive event")
    state = dict(prior)
    changes = {
        "simple_request": {"stimulation": -12, "curiosity": 8, "creativity": 3, "load": 12},
        "normal_request": {"stimulation": 3, "focus": 4, "load": 25},
        "complex_request": {"stimulation": 10, "focus": 8, "uncertainty": 3, "load": 45},
        "work_started": {"initiative": 4, "focus": 6, "stimulation": 5},
        "request_finished": {"load": -100, "confidence": 1, "uncertainty": -1},
        "request_failed": {"load": -100, "confidence": -8, "uncertainty": 10,
                           "self_improvement": 5, "persistence": 3, "scepticism": 4},
        "request_stopped": {"load": -100},
        "research_saved": {"curiosity": 3, "stimulation": 5, "persistence": 2},
        "research_failed": {"uncertainty": 5, "scepticism": 4, "self_improvement": 3},
    }[event]
    if event.endswith("_request"):
        state["load"] = 0
    for key, delta in changes.items():
        state[key] = min(100, max(0, state[key]+delta))
    return state


def state_path(root):
    return Path(root).resolve() / "storage" / "databases" / "apollo_cognitive_dynamics.db"


def decode(raw):
    values = json.loads(raw)
    if not isinstance(values, dict) or set(values) != set(BASE):
        raise ValueError("Invalid cognitive state")
    if any(type(v) is not int or not 0 <= v <= 100 for v in values.values()):
        raise ValueError("Invalid cognitive scores")
    return values


class CognitiveState:
    def __init__(self, root):
        self.path = state_path(root)

    def observe(self, event):
        if event not in EVENTS:
            raise ValueError("Unknown cognitive event")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Short-lived connection; concurrent UI and mission writers serialize.
        db = sqlite3.connect(self.path, timeout=0.25)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS cognitive_events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, event TEXT NOT NULL, scores TEXT NOT NULL)")
                row = db.execute("SELECT scores FROM cognitive_events ORDER BY id DESC LIMIT 1").fetchone()
                state = transition(decode(row[0]) if row else BASE, event)
                db.execute("INSERT INTO cognitive_events(at,event,scores) VALUES(?,?,?)",
                           (datetime.now(timezone.utc).isoformat(timespec="seconds"), event, json.dumps(state)))
                db.execute("DELETE FROM cognitive_events WHERE id NOT IN (SELECT id FROM cognitive_events ORDER BY id DESC LIMIT ?)", (HISTORY_LIMIT,))
            return state
        finally:
            db.close()

    def observe_request(self, text):
        score = difficulty(text)
        return self.observe("simple_request" if score < 35 else "complex_request" if score >= 65 else "normal_request")

    def snapshot(self):
        if not self.path.is_file():
            return {"scores": dict(BASE), "history": [], "available": True}
        try:
            db = sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True, timeout=0.25)
            try:
                rows = db.execute("SELECT at,event,scores FROM cognitive_events ORDER BY id DESC LIMIT 12").fetchall()
            finally:
                db.close()
            return {"scores": decode(rows[0][2]) if rows else dict(BASE),
                    "history": [{"at": a, "event": e, "scores": decode(s)} for a,e,s in rows],
                    "available": True}
        except (sqlite3.Error, OSError, ValueError):
            return {"scores": dict(BASE), "history": [], "available": False}


def exploration_drive(state):
    return round(state["curiosity"] * (100-state["stimulation"]) / 100)


def response_instruction(state, *, concise=False, high_stakes=False):
    base = ("\nCognitive Dynamics: behavioural heuristics only, not feelings or evidence of factual accuracy. "
            "Never change permissions, claim research or work occurred without receipts, or ignore the owner's constraints. ")
    if concise or high_stakes:
        return base + "Stay focused, direct and appropriately cautious; do not add unsolicited exploration."
    if state["uncertainty"] >= 60:
        base += "Verify assumptions and explicitly distinguish known facts from uncertainty. "
    if exploration_drive(state) >= 45:
        base += "After answering, offer at most one relevant overlooked question or test if useful; do not launch work from this impulse. "
    if state["creativity"] >= 70:
        base += "Consider an alternative approach when the request benefits from it. "
    return base + "Do not prolong simple answers; follow user intent and evidence."


def curiosity_focus(root):
    """Only a fixed public evidence focus. Never leaks chat or private context."""
    snap = CognitiveState(root).snapshot()
    if not snap["available"] or not snap["history"]:
        return None
    scores = snap["scores"]
    if scores["uncertainty"] >= 65:
        return "independent validation and contradictory evidence"
    if exploration_drive(scores) >= 45:
        return "open research questions and unresolved limitations"
    return None
