# Apollo AI Discovery 1.0

Open AI Discovery from Apollo Applications (Coding) or the sidebar. It is a
native internal desktop app and uses Apollo's existing theme and window manager.

## Workflow

1. Select a capability category or enter a specific public GitHub search.
   Search queries are sent to the public GitHub API, without API tokens.
   Apollo can propose search topics with the local `stage_search_suggestion`
   tool. Review the exact topic before sending it online.
2. Review repository name, activity, popularity, licence metadata and size.
   Popularity does not prove suitability, security or performance. Recognised
   SPDX licences are a screening signal only; review the actual licence and
   all relevant dependency, model and dataset terms.
3. Confirm **Clone to staging**. The app revalidates the public repository and
   licence, clones the current default branch shallowly into a bare Git
   repository, records the exact commit and captures bounded README/LICENCE
   and manifest text. **Review cloned source** reads a source blob as plain
   text from the pinned clone. It does not execute it.
4. Confirm **Create Foundry integration proposal**. Describe the exact
   desired Apollo capability. The existing Project Studio creates a real
   reviewable project with architecture, implementation, test, review and
   integration tasks and the source commit/clone reference. Foundry workers
   do not automatically receive or execute everything in the upstream repo.
5. Open Foundry, prepare an adapter or clean implementation, verify licence
   obligations, use its isolated test workflows and independently review
   every proposed change. Installing or publishing an adapter is a separate
   owner-approved operation. A cloned AI is not an active Apollo capability.

## Watch and safety

- Start Watch approves the visible search topic for at most six scans
  (one immediately, then every 15 minutes). The watch operates for this
  session only when the page is retained; Stop Watch ends it. It does not
  automatically restart, change topics, clone or install repositories.
- Cancel Operation requests cancellation; network calls may take until their
  timeouts, and Git subprocesses are stopped where supported.
- Searches return up to 25 results, and up to 250 candidates are retained.
  Clones are limited to 12 snapshots, with a 150 MiB per-snapshot and 600 MiB
  library monitoring budget. These are application-level checks, not hard
  OS filesystem quotas. Repositories without supported licence metadata,
  with unknown/excessive size or with changed identity/licence are refused.
- Git uses an unauthenticated HTTPS-only bare clone, isolated Git config,
  no submodules, hooks, checkout, dependency install or code execution.
  Storage is private and gitignored under
  `apollo_ui/storage/ai_discovery/`. No upstream files are placed in active
  or pending Apollo module directories.
- Apollo tools can list saved metadata/status and queue suggested searches.
  They cannot grant their own clone approval, send a search, read raw
  external source, execute or install another project's software.
- A bare clone is inert staging, not a general-purpose security sandbox;
  keep Git and Apollo updated and use isolated testing for actual execution.

Requires a working Git installation and network access to GitHub. Public API
limits, unavailable repositories and unsupported licences are reported in
the status area. There is no host execution fallback.
