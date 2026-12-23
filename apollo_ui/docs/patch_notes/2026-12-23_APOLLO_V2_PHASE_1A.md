# Apollo V2 Phase 1A — Cognitive control foundation

Development branch, owner review required. This is the first stage, not the complete Autonomous Cognitive Architecture.

## Working changes

- Existing ApolloRuntime owns CognitiveCore, installed before module loading. Existing OllamaClient stream/non-stream requests and reviewed Gateway external calls share a durable request lifecycle, including rejection, completion, failure, cancellation and recovery of proven orphaned requests.
- Control Center → Cognitive Activity shows the real request source, provider, requested/reported model, status, latency and reported token counts. The journal refreshes only while visible. No invented mental states.
- The new private database is storage/databases/cognitive_core.db; inference receipts contain identifiers and operational metadata only, not message content, network endpoints, credentials or error bodies. Existing memory and configuration databases are unchanged.
- Owner-only permission changes, profiles, updater source changes, unrestricted terminal execution, package installation, serial writes, termination and legacy schedule creation/removal cannot be delegated through the model tool bus even with an old allow row or Developer profile. Owner UI remains the separate permission management path. This is not an OS sandbox or full physical-actuation policy.
- Existing exact selected online Gateway calls never silently fall back to Ollama. The existing public-prompt approval and provider review remain mandatory; private native inference is restricted to loopback or the exact owner-configured endpoint. Safe mode disallows configured remote and external inference. Native cloud model aliases must use a reviewed public route.

## Verification (local Linux/offscreen Qt, controlled fake transports)

- 10/10 new Phase 1A tests pass, including the actual Qt journal panel, cancellation, restart durability, orphan recovery, safe mode, exact selected Gateway request and permission bypass rejection.
- 21 existing test modules, 287 tests, before/after: both runs 270 passed, 13 skipped, 2 failures and 2 errors. All four unchanged failures/errors are in Speak Center's pre-existing tests. No new failures in this targeted regression set.
- Baseline full single-process discovery hit a native Qt heap abort; isolated tests avoid that abort. Full suite, Windows interactive desktop, real provider credentials/routes and actual devices have not been certified.
- Health check passed on both baseline and Phase 1A. Source AST parsing and diff whitespace checks passed.

## Remaining work

Phase 1B migrates raw Foundry, visual, capability worker, server, OpenJarvis and companion transports, adds routing budgets, provider policies and typed autonomy grants. Background tasks must not silently send private content to a selected public provider. Five autonomy levels, full memory graph, curiosity scheduling, specialist consolidation and hardware/visualisation are later roadmap milestones, not completed claims. See docs/architecture/APOLLO_V2_ARCHITECTURAL_AUDIT.md.

## Rollback and privacy

Use the existing safe Git updater with verified private backups for an approved main release. Roll back with an owner-reviewed code revert and the safe updater; keep new and old private databases. No storage, media, workspace files or credentials belong in this change. Existing tracked legacy runtime data is a separate privacy cleanup requiring explicit owner approval.
