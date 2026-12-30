# Project Odyssey — persistent research programme

Odyssey is a standing objective for Apollo to better understand the physical world
and contribute to ZSS Laboratories. It is **not** a conscious desire, an unrestricted
agent, a robot controller, a self-modifying process, or a claim of new capabilities.

## Owner workflow

1. Enable Learning Missions and the existing public-source Training capability in
   Apollo. Open **Project Odyssey…** from Learning Missions, Mission Control or the
   Initiative Director.
2. Read the scope, tick standing public-source consent and press **Enable**.
   The programme is disabled on a fresh installation or migration.
3. After five idle minutes without interaction and no active chat, Odyssey may
   reserve one public-source batch. Owner-directed research comes first; active
   runtime tools, Foundry workers, and due owner schedules defer Odyssey.
4. Review actual receipts and reports in Learning Missions. Initiative Director
   supplies domain-specific review proposals, asks occasional owner questions and
   posts local notifications. Answers can inform later *local* reflection, not
   automatically authorise further actions.
5. Pause, resume with renewed consent, or stop any time. Stop All Missions also
   stops the programme. An already dispatched bounded fetch may finish; no new
   Odyssey batch starts while paused/stopped. Apollo must be running.

## Architecture and constraints

- Seven tracks: vision, spatial awareness, mobility, manipulation, bipedal
  embodiment, AI self-improvement and laboratory partnership. Each completed
  source batch advances the persisted cursor. Later tours vary the research focus.
- SQLite schema is additive to the existing private Learning Missions database.
  Mission association, cursor, one active cycle, UTC-day reservation budget,
  cooldown, control state and errors survive restart. No separate scheduler or
  parallel research executor.
- Four attempts per UTC day, 15 minutes minimum between reservations, three
  source pages per request, one evidence batch per cycle. Failed and interrupted
  reservations count towards the budget. Three failed research passes block the
  current cycle until explicitly reviewed and resumed; expired leases are
  quarantined rather than blindly replayed. No automatic catch-up of missed days.
- Existing Training permission broker controls each fetch. Queries are curated
  public topics only, not raw personal guidance, retrieved text, executable
  commands or model-generated tool selections. Odyssey does not use a cloud model.
  Existing optional local reflection can suggest plans, not act on them.
- Research success means that a saved source receipt with a public HTTPS
  reference was received. It does not mean a claim was independently verified,
  a model was trained, a robot was built, or a simulation was actually run.
  Simulation/engineering design, Foundry execution, changes to live files,
  purchases, sensitive data and physical control require separately approved work.
- There is no external messaging, auto-purchasing, device movement or unsupervised
  production deployment. Existing runtime permissions remain authoritative.
- The initial research route is deterministic and bounded. Sensory processing,
  actual simulation execution, robotics prototyping and custom autonomous
  topic-generation are potential later stages, not delivered in this release.

## Local checks

From apollo_ui:
```sh
python -m unittest -v tests.test_odyssey tests.test_learning_missions tests.test_idle_learning tests.test_initiative_director tests.test_initiative_scheduler tests.test_suggestions tests.test_practice_mode
QT_QPA_PLATFORM=offscreen python -m unittest -v tests.test_windows_learning_ui
python apollo_health_check.py --root .
python tools/check_release_bundle.py
```

The tests use temporary databases and simulated web receipts; no private files,
live physical hardware, paid providers or live site requests are needed. The
Windows-labelled Qt tests also run headlessly on Linux with PySide6 installed.
