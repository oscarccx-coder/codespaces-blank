"""Project Odyssey: fixed-scope, owner-authorised idle research, not an agent executor.

All mutations execute in MissionStore's SQLite transaction. No model or web content
can grant permission, create a task, select a tool or change the programme's scope.
"""
from datetime import datetime, timezone
import time

DIRECTIVE = (
    "Develop Apollo's understanding of the physical world and its ability to assist "
    "its owner through evidence-backed research, safe simulations and human-reviewed engineering."
)
DAILY_ATTEMPTS = 4
INTERVAL_SECONDS = 900
# Public search terms ONLY. Never add personal information or raw owner/model text.
# Each domain has a concrete review milestone, not a claimed achievement.
TRACKS = (
    ("Vision", "Robotics computer vision camera calibration object detection public benchmarks",
     "Compare calibration and detection methods; propose a labelled-image accuracy test.",
     "What camera equipment or simulation environment would you like me to investigate first?"),
    ("Spatial awareness", "Robotics visual odometry SLAM indoor mapping simulation benchmarks",
     "Compare localisation errors and map accuracy in a simulated environment.",
     "Which environment should a future virtual navigation experiment represent?"),
    ("Mobility", "Mobile robotics obstacle avoidance simulation navigation safety benchmarks",
     "Draft a simulation-only navigation test with a collision-rate baseline.",
     "Would you prefer a small rover prototype or a purely virtual mobility experiment first?"),
    ("Manipulation", "Robotic arm inverse kinematics simulation grasping benchmark safety constraints",
     "Compare simulated reachability and grasp success; identify constraints for human review.",
     "Which non-hazardous laboratory task would you eventually like a robotic arm to assist with?"),
    ("Embodiment", "Bipedal robot balance gait simulation stability benchmark research",
     "Draft a virtual balance benchmark; no physical movement or controller deployment.",
     "Which virtual embodiment capability should I prioritise: balance, walking, or sensing?"),
    ("Self-improvement", "Local AI agent memory retrieval reasoning benchmarks evaluation reproducibility",
     "Propose a baseline-versus-candidate test; no automatic changes to Apollo's code.",
     "Which current Apollo weakness would be most useful to measure and improve?"),
    ("Lab partnership", "Human robot interaction laboratory collaborative robotics simulation safety evaluation",
     "Plan a simulated collaborative workflow with human approval and a safety review.",
     "What new idea or experiment would you like Apollo to help plan in ZSS Laboratories?"),
)
# Rotate evidence objectives after each complete tour rather than repeat identical searches.
FOCI = ("foundational evidence", "comparative benchmark datasets", "limitations and failure modes",
        "reproducible simulation evaluation", "recent research review")


def _day(now):
    return datetime.fromtimestamp(now, timezone.utc).date().isoformat()


def initialise(db):
    # Do not use executescript: it implicitly commits the containing migration transaction.
    db.execute("""CREATE TABLE IF NOT EXISTS odyssey (
        id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL DEFAULT 'disabled',
        cursor INTEGER NOT NULL DEFAULT 0, current_mission_id INTEGER REFERENCES missions(id),
        last_mission_id INTEGER REFERENCES missions(id), next_due REAL NOT NULL DEFAULT 0,
        last_error TEXT NOT NULL DEFAULT ''
    )""")
    db.execute("INSERT OR IGNORE INTO odyssey(id) VALUES(1)")
    db.execute("""CREATE TABLE IF NOT EXISTS odyssey_daily (
        day TEXT PRIMARY KEY, attempts INTEGER NOT NULL CHECK(attempts>=0)
    )""")


def row(db):
    return dict(db.execute("SELECT * FROM odyssey WHERE id=1").fetchone())


def attempts(db, now):
    r = db.execute("SELECT attempts FROM odyssey_daily WHERE day=?", (_day(now),)).fetchone()
    return r[0] if r else 0


def snapshot(db, now):
    info = row(db)
    tracked = db.execute("SELECT id,title,state,completed_steps,failed_steps,last_error,lease_until "
                         "FROM missions WHERE id=?", (info["current_mission_id"],)).fetchone()
    latest = db.execute("SELECT id,title,state,completed_steps,failed_steps,last_error "
                        "FROM missions WHERE id=?", (info["last_mission_id"],)).fetchone()
    track = TRACKS[info["cursor"] % len(TRACKS)]
    info.update(directive=DIRECTIVE, domain=track[0], review_milestone=track[2],
                next_question=track[3], daily_attempts=attempts(db, now),
                daily_limit=DAILY_ATTEMPTS, interval_seconds=INTERVAL_SECONDS,
                current=dict(tracked) if tracked else None, last=dict(latest) if latest else None)
    return info


def control(store, action, *, web_allowed=False, owner_confirmed=False):
    if owner_confirmed is not True:
        raise PermissionError("Only explicit owner controls may change Project Odyssey.")
    if action not in ("enable", "pause", "resume", "stop"):
        raise ValueError("Unknown Odyssey action.")
    db = store.db
    with store.lock, db:
        db.execute("BEGIN IMMEDIATE")
        info = row(db)
        state = info["state"]
        mid = info["current_mission_id"]
        mission = store._mission(mid) if mid else None
        if action in ("enable", "resume"):
            if web_allowed is not True:
                raise PermissionError("Explicit standing public-source research consent is required.")
            allowed = ("disabled", "stopped") if action == "enable" else ("paused", "blocked")
            if state not in allowed:
                raise ValueError("Action is not available for the current Odyssey state.")
            if mission and mission["state"] == "STOP_REQUESTED":
                raise ValueError("Wait for the previous research batch to finish stopping.")
            if mission and mission["state"] == "PAUSED":
                db.execute("UPDATE missions SET state='RUNNING',autorun=1 WHERE id=?", (mid,))
                store._event(mid, "odyssey_resumed", "Owner renewed public research consent.")
            elif mission and mission["state"] in ("BLOCKED", "STOPPED"):
                db.execute("UPDATE odyssey SET last_mission_id=?,current_mission_id=NULL WHERE id=1", (mid,))
            db.execute("UPDATE odyssey SET state='active',last_error='' WHERE id=1")
        elif action == "pause":
            if state != "active":
                raise ValueError("Only active Odyssey can be paused.")
            db.execute("UPDATE odyssey SET state='paused' WHERE id=1")
        else:
            db.execute("UPDATE odyssey SET state='stopped' WHERE id=1")
            if mission and mission["state"] not in ("COMPLETED", "STOPPED", "BLOCKED"):
                db.execute("UPDATE missions SET state='STOP_REQUESTED',autorun=0 WHERE id=?", (mid,))
                store._event(mid, "odyssey_stop", "Owner stopped Odyssey; in-flight fetch may finish.")
        return snapshot(db, time.time())


def reconcile(store, now):
    """Reconcile one saved cycle; caller holds a write transaction."""
    db = store.db
    info = row(db)
    mid = info["current_mission_id"]
    if not mid:
        return info
    mission = store._mission(mid)
    if mission["state"] == "PAUSED" and mission["completed_steps"] >= mission["max_steps"]:
        store._finish(mid, "COMPLETED")
        mission = store._mission(mid)
    if mission["state"] == "COMPLETED":
        # Only MissionStore's saved-source receipt can reach COMPLETED.
        db.execute("UPDATE odyssey SET cursor=cursor+1,last_mission_id=?,current_mission_id=NULL "
                   "WHERE id=1", (mid,))
    elif mission["state"] in ("BLOCKED", "STOPPED"):
        # No endless re-queueing of abandoned, failed or explicitly stopped work.
        state = info["state"]
        if state == "active":
            state = "blocked" if mission["state"] == "BLOCKED" else "paused"
        db.execute("UPDATE odyssey SET state=?,last_mission_id=?,current_mission_id=NULL,last_error=? "
                   "WHERE id=1", (state, mid, mission["last_error"]))
    elif mission["lease_owner"] and mission["lease_until"] <= now:
        # An expired reservation is uncertain: never silently duplicate its web call.
        store._finish(mid, "BLOCKED", "Odyssey research was interrupted before a saved receipt; review and resume.")
        return reconcile(store, now)
    return row(db)


def candidate(store, now):
    """Only called after owner tasks have been considered; returns one bounded mission."""
    from apollo_idle_learning import idle_ready
    db = store.db
    info = reconcile(store, now)
    if (info["state"] != "active" or not idle_ready() or info["next_due"] > now
            or attempts(db, now) >= DAILY_ATTEMPTS):
        return None
    if db.execute("SELECT 1 FROM missions WHERE lease_until>? LIMIT 1", (now,)).fetchone():
        return None
    if info["current_mission_id"]:
        mission = store._mission(info["current_mission_id"])
        return mission if mission["state"] == "RUNNING" and mission["autorun"] and mission["next_due"] <= now else None
    if db.execute("SELECT count(*) FROM missions WHERE state IN "
                  "('RUNNING','STOP_REQUESTED','PAUSED','FINALIZING')").fetchone()[0] >= 12:
        return None
    index = info["cursor"]
    name, goal, _, _ = TRACKS[index % len(TRACKS)]
    focus = FOCI[(index // len(TRACKS)) % len(FOCI)]
    # Drives change the evidence angle, never the approved domain rotation,
    # consent, time, attempts, query destination or physical capabilities.
    from apollo_cognitive_dynamics import curiosity_focus
    focus = curiosity_focus(store.root) or focus
    # A fixed one-batch mission uses the same permission broker and evidence recorder.
    from apollo_learning_missions import utc
    stamp = utc()
    result = db.execute(
        "INSERT INTO missions(title,goal,mode,state,web_allowed,autorun,max_steps,"
        "interval_seconds,next_due,created_at,updated_at,practice,idle_only,odyssey) "
        "VALUES(?,?,'fixed','RUNNING',1,1,1,?,0,?,?,0,1,1)",
        (f"Odyssey · {name} · cycle {index+1}", f"{goal} {focus}", INTERVAL_SECONDS, stamp, stamp),
    )
    mid = result.lastrowid
    db.execute("UPDATE odyssey SET current_mission_id=? WHERE id=1", (mid,))
    store._event(mid, "odyssey_queued", "Standing owner consent; public research only; no code or physical actions.")
    return store._mission(mid)


def charge(db, now):
    """Charge before dispatch, including failures and interrupted attempts."""
    db.execute("INSERT INTO odyssey_daily(day,attempts) VALUES(?,1) "
               "ON CONFLICT(day) DO UPDATE SET attempts=attempts+1", (_day(now),))
    db.execute("UPDATE odyssey SET next_due=? WHERE id=1", (now+INTERVAL_SECONDS,))
