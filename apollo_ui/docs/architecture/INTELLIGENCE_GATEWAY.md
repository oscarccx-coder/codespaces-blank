# Intelligence Gateway — draft integration, 14 December 2026

Status: experimental phase 1; not a release. Ordinary Apollo chat, voice, learning,
memory and project workers retain their existing local client and behavior.

## Architecture and privacy

The new apollo_intelligence_gateway.py is an importable service for specialist jobs.
The existing OllamaClient is injected as the fallback; its OpenAI message converter
is reused. A separate per-request HTTP transport handles unified bearer credentials,
model discovery, usage, JSON and SSE, without forwarding raw provider errors.
The service accepts only a separate PublicJob explicitly marked public and owner
approved. The GUI never assembles a request from chat history, private documents,
memory, confidential code, or tools. Cloud replies are untrusted draft text, never
executed or written to memory. Deep mode supports at most two configured distinct
model drafts and local synthesis; the GUI currently configures one route per job.
This is not independent factual verification.

Local Only is the default at every launch; safe mode disables external calls.
Hybrid and Automatic only consider complex jobs, Cloud Priority prioritizes
eligible reviewed routes, Deep is bounded. The UI requires a loopback native
Ollama fallback and a ready named model, manual review of model capability,
remaining free requests and no-billing status, then explicit approval for each
external prompt. It does not automatically determine whether text is sensitive.
The owner must not submit private or personal information.

A named FreeLLMAPI model may still be served by multiple upstream providers.
Use a dedicated gateway with **only hard-capped, no-billing provider accounts
and no paid fallbacks**, and check the upstream provider terms and quotas.
A catalogue entry, a ready status, or an upstream free-tier estimate is not proof
of zero charge. The current review is manual, not machine-verified; automatic
background cloud inference is deliberately not enabled. Route grants expire
after five minutes and are not persisted. The core blocks auto, auto:<profile>
and fusion until a trustworthy allowlist of all possible upstream routes and
a bounded upstream budget can be enforced. No paid route is supported.
The default GBP spending policy is zero; the software cannot independently
guarantee a remote provider's billing configuration.

## Optional Windows setup

1. Install FreeLLMAPI from its [official Microsoft Store listing](https://apps.microsoft.com/detail/9PBN6G8K2B7F)
   or [official release instructions](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/install/01-install.md).
   Prefer the signed Store build. Verify release hashes before running unsigned builds.
   No installer or account creation is automatic.
2. Open the FreeLLMAPI dashboard at http://localhost:3001 and configure reviewed
   free-only providers, hard upstream caps, and the unified key. Avoid LAN exposure.
3. With owner approval install the optional credential adapter into Apollo's
   existing virtual environment: from apollo_ui run
   .venv\\Scripts\\python.exe -m pip install keyring
   (review the package/version first). The code explicitly selects the Windows
   Credential Manager backend and has no plaintext fallback. A non-Windows backend
   has not been implemented.
4. Start Apollo, use Settings > Setup & Recovery > Intelligence Gateway setup and
   diagnostics, or its sidebar page. Select an external mode to test connection.
   Store the unified key using the masked field, then discover ready models.
   FreeLLMAPI's default base URL is http://localhost:3001/v1. Non-loopback endpoints
   require HTTPS. A generic OpenAI endpoint can use the transport, but the GUI
   currently requires FreeLLMAPI-style readiness metadata and will not infer
   permission from a generic model listing.
5. Enter a public specialist question, review the selected route, confirm the
   exact submission. Inspect the output as a draft. Cancel interrupts local
   delivery best-effort; upstream cancellation is not guaranteed.
6. Return to Local Only at any time. If credentials fail or no ready models
   appear, check the router dashboard, credential and key scopes. For 429 check
   caps; never increase a cap to enable billing. For 503 check upstream availability.

The API reference documents /v1/models, /v1/usage, chat completions, SSE, tool
calls, named profiles and fusion:
https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/api/01-rest-api.md
The richer /api/free-tier endpoint requires dashboard session authentication;
Apollo does not scrape or store admin session cookies. The UI displays reported
monthly totals, not invented remaining token allowances.

## Storage / recovery

Only new storage/state/intelligence_gateway.json (version 1, URL and fallback)
and storage/databases/intelligence_gateway.db (hashed route, category, time,
success, latency, reported tokens) are written. No prompt, response, credential
or provider error body is written by this service. These paths are under the
existing private storage layout; check the actual backup and git-ignore rules
before deployment. Credentials remain in Windows Credential Manager and must be
re-entered after moving machines. No existing settings, memory, voice or project
data are migrated. Local attempt caps count failed attempts too; they are not
upstream token caps. There is no weight training. Performance ranking uses
measured completion and latency, not accuracy.

## Validation and release gates

Run from apollo_ui:
    python -m unittest tests.test_intelligence_gateway tests.test_sidebar_layout

A dedicated CI workflow compiles touched modules and executes mocked tests
without API keys. Manual Windows PySide6 startup, Credential Manager, live
connection, cancellation, quota enforcement and backup/restore checks are
required before merge. Test data uses temporary SQLite and mocked HTTP.
No production release or external provider use is authorized by this change.

Remaining: shared gateway wiring into all existing module call sites and
permission broker; task classification, policy-signed capability and price
evidence, validated provider identity, independent provider quotas and automatic
routing; safe streaming in GUI, tool-call review/validation (transport supports
wire format only), vision/documents, request history details, quota/error UI,
GPU/RAM monitoring, multi-route management and Fusion, explicit fact-checking
and knowledge promotion; capability registry and shell app registration;
credential revocation UI and full recovery verification. No claim of completed
integration until these are tested. Existing local model memory settings remain
unchanged and the console does not pre-load external or additional local models.
