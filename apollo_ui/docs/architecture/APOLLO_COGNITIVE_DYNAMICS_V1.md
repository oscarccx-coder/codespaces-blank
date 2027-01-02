# Apollo Cognitive Dynamics V1 — candidate

## Owner-facing operation

- Open chat **Inspector → Cognitive**. Eleven live heuristic scores and twelve recent timestamped causes are visible; 100 events are retained in local SQLite. Scores are not consciousness, measured IQ, factual confidence, or GPU usage.
- With saved chat, Tools and Understand work requests enabled, direct owner requests such as “Build a booking management app”, “Plan a booking system”, “Research fusion reactors”, and “Research public sources on battery simulation methods” use existing registered app adapters without a second approval click. The exact source scope and actual run ID are stored in the chat receipt. Foundry opens and starts its existing bounded kickoff/draft pipeline. A direct “Build it” after an adjacent completed directly started plan reuses the exact project ID. A clear owner build follow-up to an unstarted neighbouring scope can create a new project; no assistant text supplies scope.
- “Keep researching public sources on the Casimir effect until I stop” starts an existing persistent learning mission. Use the work panel for status, pause, stop and resume.
- “Understand work requests” controls automatic interpretation per saved chat; its off position disables this new automatic route. The explicit Review work plan button remains available. Temporary chats, disabled tools, attachments/canvas and Gateway routing do not receive automatic grants. Ambiguous/protected requests retain the existing review or conversational path. Existing approval boundaries, public payload review, physical control, purchases, deployment, runtime execution and self-upgrades remain intact. No generic OS/browser/third-party app automation is introduced.
- Project Odyssey must already have standing owner public-research permission. Curiosity influences the choice of public evidence angle within its existing, rotating domains. It cannot change the programme's four-attempt daily cap, cooldown, owner-task priority, stop/pause or permission broker. A saved research receipt changes cognitive state. Arbitrary model-generated topics are not sent externally.

## Architecture

- `apollo_cognitive_dynamics.py`: deterministic bounded transition table; short SQLite transactions; fixed event names; no chat text, credentials or tool handles. Read failures display defaults; writes are non-critical to work. State signals are applied to local response instructions, not tool authority or truth claims.
- `apollo_cognitive_ui.py`: scrollable read-only inspector. No added permanent width/height to the chat layout.
- `apollo_auto_dispatch.py`: owner-text validation, fresh scope and exact title, public-query restrictions and a conservative protected-action veto. Model output cannot start this path or choose project IDs. `ActionRouter.start_automatic` recomputes the proposal at the boundary and delegates to existing registered apps. Existing manual review and owner-only methods are not relaxed.
- `apollo_odyssey.py` and `apollo_learning_missions.py`: use only fixed evidence-focus phrases and real saved research counts; preserve existing lease and budget logic.
- Regenerating a chat answer is conversation-only; must not launch a duplicate project.

## Verification and limits

Targeted Linux regression suite: 190 discovered, 168 passed, 22 skipped (Qt/optional environment). New tests use real temporary Foundry and workflow stores with simulated worker kickoff and mock public research; no real model, website, external data, live core modifications or hardware control. Windows CI on the original candidate passed the new Qt automatic-start/receipt test; two cognitive tests reached their assertions but failed during temporary database cleanup. The connections and cleanup ordering are corrected; rerun required. The existing main baseline reproduces the separate sidebar, Speak/desktop and updater failures. No merge/release is implied by the candidate.

Before release: verify Qt test on Windows; exercise real local Ollama and ensure Foundry opens with the correct project and real kickoff, then pause/stop and confirm the state resumes after restart. Inspect cognitive panel at desktop and smaller sizes, and confirm no second project is created by answer regeneration. Confirm Odyssey has prior owner authorization and no research attempt while paused. The automatic interpreter deliberately handles a bounded set of clear work commands, not unrestricted natural-language computer control.
