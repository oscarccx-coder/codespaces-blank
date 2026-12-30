# Apollo Notebook

Open **Apollo Notebook** in the desktop application catalogue (Everyday) or
the pinned-app menu. Its module is enabled by default, like other accepted
modules, unless the owner disables it or boots in safe mode.

The Notebook is a private local document and capability index. It is not
a new model, a research scheduler or an autonomous code executor.

- Its capability list uses the actual Chat work-route registry and live
  module availability, with example user requests, steps and limitations.
  An enabled module does not guarantee a working provider, installed model,
  tool permission or successful execution.
- Every 30 seconds while the module is enabled, a daemon reads recent
  Apollo-related records from the existing local workflow, learning,
  Foundry, Developer Lab, Suggestions and Initiative databases/workspaces.
  It does not call web research, a language model, or tools to collect.
- Records carry their source ID, status, summaries and evidence limitations.
  Research findings are included only when a recorded quotation-check
  contract passed; this is not independent factual verification. Source-
  linked practice notes are also unverified. Staged candidates and proposals
  are not installed features or runtime test results.
- The owner can record ideas with **Add idea**, search the document, copy
  the complete Markdown, and request an immediate refresh.
- The private JSON index and derived Markdown live in
  `storage/apollo_notebook/notebook.json` and
  `storage/apollo_notebook/Apollo Notebook.md`. Updates are atomic per
  file. The index is authoritative and the document is regenerated on
  restart. Records are keyed by source ID so status changes update entries
  without duplicate copies. Past entries survive disabled/unavailable sources.
- Collection is bounded (up to 250 recent rows per source per pass;
  recent practice batches per related mission; 3,000 retained entries and a
  12 MiB per-file budget). It does not promise exhaustive capture of historic
  records or automatic classification of every possible self-related topic.
  Unrelated work and raw chat history are not intentionally collected.
  The model-facing read-only capability tool does not disclose personal
  notes, source excerpts or candidate code. Keep private storage out of Git.
- The Notebook's suggested future implementation/pre-testing checklist is
  documentation only. It never stages, executes, tests, merges, installs or
  publishes an upgrade. Continue using the existing approved Developer Lab
  candidate/review workflow until a separately authorised pre-testing pipeline
  is built and evaluated.
