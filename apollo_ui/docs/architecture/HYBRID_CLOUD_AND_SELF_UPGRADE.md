# Apollo hybrid cloud + self-upgrade readiness

Status: implementation candidate. This does not provision a machine, subscribe
to an inference plan, share private material, or deploy a production update.

## Target architecture

- Windows Apollo keeps its UI, memory, knowledge, scheduler, modules, camera,
  voice profiles, local playback, Foundry and approvals on the PC.
- Optional managed hosted models or a private GPU server perform remote inference.
  The existing Ollama configuration accepts native Ollama endpoints. Do not
  expose a naked Ollama HTTP server on the internet.
- A separate optional private XTTS process generates WAV data on an owner-managed
  server. Desktop Voice Imprint plays the resulting file and continues using
  the existing playback envelope. Default voice generation remains local.
- Existing FreeLLMAPI Intelligence Gateway remains public-job-only and
  no-billing by design. No paid automatic background routing is added here.

A remote model necessarily receives the prompt and any included context. Keeping
the database local does **not** mean the content of an inference request stays
on the PC. Ordinary Apollo Chat can assemble prior messages, memory excerpts,
attachments, project instructions and tool results. Use managed models only
with an owner-approved data/billing scope; until comprehensive per-task consent
and quotas are implemented, keep managed cloud trials to synthetic or reviewed
public-only work, do not connect sensitive records or automatic background
missions, and do not silently route the main model. A trusted self-managed
GPU host is the preferred target for broader workloads, subject to explicit
approval for sensitive transfers. Local Ollama stays available for offline or
private work. Switching endpoints is manual, not automatic failover.

## A. First benchmark managed inference (optional)

Ollama Cloud works with the local signed-in Ollama daemon. Review
https://ollama.com/pricing and https://docs.ollama.com/quickstart before opening
an account or purchasing any plan. Local models have no cloud usage charge;
managed model calls can incur charges and quotas. Sign in only after approval,
choose an explicit reviewed installed cloud model, and use a **synthetic**
benchmark. The command's default refuses cloud-tagged models.

From apollo_ui on Windows, use Apollo's existing venv Python:

    .venv\Scripts\python.exe apollo_server_link.py benchmark --port 11434 --model qwen2.5-coder:7b
    .venv\Scripts\python.exe apollo_server_link.py benchmark --port 11434 --model <installed-cloud-tag> --approve-managed-cloud-benchmark

Replace the angle-bracket placeholder. Do not run the second command until
the provider's usage price and budget have been approved. The benchmark sends
only three fixed arithmetic/coding prompts, bounded output and no history,
tools, attachments or private memory. It reports exact-match score, median
reported generation tokens/s and median wall time. This is a small smoke
benchmark, not a general reasoning benchmark. Different models should not be
compared on speed alone. A managed plan cannot host a custom XTTS service.

## B. Private GPU inference

Pick a reviewed server with Linux, working NVIDIA drivers, Ollama, a private
persistent model directory, and direct OpenSSH with a verified host key.
Use a provider capable of direct TCP SSH forwarding. On a rented instance
do not expose port 11434 or port 8767 publicly; allow SSH keys only. Verify host
identity through the provider before using the tunnel; do not switch off host
key checking. Set a provider-side spending limit where supported, and terminate
or stop the billed resource according to the provider's actual billing rules
when no longer needed. An SSH disconnect alone does **not** stop rental billing.

For a foreground Ollama server on Linux, after reviewing/installing Ollama:

    bash server/serve_private_ollama.sh

For a systemd installation, review server/ollama-private.service.example as an
override. Restart only with owner approval. Ollama binds 127.0.0.1:11434, cloud
features disabled, one parallel request and one resident model. Explicitly
pull a chosen reviewed *local-to-server* model after checking disk, license,
cost and memory. Never automatically pull or switch models. Inspect the GPU
with nvidia-smi and ollama ps.

On the desktop, verify SSH host key and configure key authentication first.
Run from apollo_ui (placeholders are intentional):

    .venv\Scripts\python.exe apollo_server_link.py connect --host <server-dns-or-ip> --user <ssh-user> --ssh-port <port>

Leave this terminal running. The command forwards from 127.0.0.1:11435 on the
PC to 127.0.0.1:11434 on the server; it never opens a public Ollama port.
A second terminal:

    .venv\Scripts\python.exe apollo_server_link.py probe --port 11435
    .venv\Scripts\python.exe apollo_server_link.py benchmark --port 11435 --model <installed-model>

Once the model, privacy boundary and budget are reviewed, the existing desktop
Settings > General Ollama URL can be set to http://127.0.0.1:11435. Refresh
Installed Models, select the exact remote model, then Save Settings & Model.
Existing conversations can have their own model selector; verify that selection
too. Do not use public/non-HTTPS inference endpoints. Use the original
http://127.0.0.1:11434 and original installed model to return to local mode.
The tunnel helper does not change settings itself. No credentials are stored
in Apollo configuration. No automated provisioning or billing integration.

## C. Optional private XTTS

The XTTS service wraps Apollo's existing XTTSEngine. It is a single-owner,
single-reference experimental service, not a multi-tenant public TTS API.
Choose a GPU that can fit the LLM and XTTS at once or reserve a separate GPU.
Measure resident VRAM and latency; both services will compete for GPU capacity.
Use an isolated Linux Python environment with reviewed torch CUDA wheels and
the repo's XTTS pins (requirements_xtts.txt is the known Windows contract;
verify Linux wheel availability and compatibility before installation).
Do not install or download models automatically. Check the Coqui XTTS-v2
model license before use: https://huggingface.co/coqui/XTTS-v2/blob/main/LICENSE.txt
(the public model license restricts use to non-commercial purposes).
Keep the model and explicitly consented WAV reference on a private volume.
Never upload another person's recording without permission, or copy an entire
voice profile/dataset, and do not use unverified checkpoint files.

To prepare a clean source bundle, from apollo_ui:

    .venv\Scripts\python.exe server/export_headless.py <new-absolute-path-outside-apollo_ui> --voice

The exporter copies only a fixed allowlist of reviewed Python files (plus voice
worker, requirements and a sanitized config), and generates a SHA-256 manifest.
No storage, recordings, model weights, Git history, credentials, or user_config
are copied. Do not rsync or upload Apollo's entire checkout, including old
tracked data. Further review source before transferring. The optional basic
headless companion in the bundle is intentionally not a complete Apollo host.

On the server, after verifying the bundle files, install the compatible XTTS
runtime in a dedicated venv, place the approved model and one authorized
reference outside code and use an owner-private token directory with mode 0700:

    python server/remote_xtts.py --model-dir /private/xtts-v2 --reference /private/approved-reference.wav --token-file /private/xtts-token --device cuda

The token is generated once with private file permissions; it is never printed.
Read it locally on the server, transfer it privately to the owner UI using the
verified SSH connection, never paste it in an AI prompt, issue, log or Git.
The server is loopback-only; it requires bearer authentication, limits text
and request size, allows only known language/tuning fields, uses one fixed
reference, and serializes synthesis. Requests cannot specify model, reference or
output paths. Generated server-side WAVs are temporary and removed after use;
provider/runtime logging and storage security must still be reviewed. GPU
mode fails rather than silently falling back to CPU.

Open a tunnel with --voice as well (local port 18767 to server port 8767):

    .venv\Scripts\python.exe apollo_server_link.py connect --host <server> --user <ssh-user> --ssh-port <port> --voice

In Apollo > Apps > Voice Imprint Lab > Advanced Settings > Private server XTTS,
select the matching saved profile; choose Enable remote XTTS for selected
profile, read and confirm the session transfer/cost warning, enter the token.
No recording is automatically uploaded. The token and selected profile are
kept in memory only; other voices continue local. Text for that profile is
sent only while the owner-enabled session is active; disable the session
before sensitive text, after use, or if the host is not trusted. Restart
or Disable remote XTTS returns to the local setting.

The client sends bounded text chunks and supported tuning, validates 24 kHz
mono PCM WAVs, joins them, then the existing local playback and optional
FFmpeg depth/EQ/gain path are reused. This is full-WAV synthesis, not streaming.
Stopping speech cancels local delivery/playback; the server may still finish
the current chunk. No silent fallback or retries if remote generation fails.
Use Disable remote XTTS to return to the installed local voice. Live GPU voice
quality, latency, cancellation, security and Windows UI tests remain required.

## D. Owner-approved self-upgrade lifecycle

Self-Improvement Lab now stages narrow allowlisted Python edits, including
coordinated changes; blocks sensitive paths, symlinks and overlarge/duplicate
candidates; hashes original and proposed bytes; checks Python syntax, exact
manifest files and source drift. Neither staging nor verification runs code.
Old drafts remain readable, but must be restaged to create a reviewed candidate.

1. A learning/initiative mission may use existing audit/proposal/staging tools.
   Model-callable actions only create local candidate artifacts; no Git branch,
   upload, production changes or spending.
2. In the Lab's Proposals tab select the staged proposal and Review candidate.
   Read the exact diff and review fingerprint. Static success is not a runtime
   test. If originals or candidates changed, restage.
3. Owner approved Export reviewed patch creates a digest-bound patch/receipt.
   Owner approved Prepare local Git candidate branch creates an isolated
   temporary Git index seeded from HEAD; validates patch application and
   resulting exact file bytes; writes a candidate commit on a new branch.
   It does not check out the branch, change the active index or modify live
   source. A source mismatch including CRLF is refused; do not force it.
   Git author identity must already be configured.
4. Review candidate code and test changes in isolation (Foundry sandbox for
   scoped projects, independently reviewed CI for full Apollo). No self-reported
   static test is accepted as runtime proof.
5. Only after explicit publish approval and repository privacy review, push
   the candidate branch, create a PR, inspect independent checks/benchmarks,
   and obtain owner merge approval. Do not auto-push: the canonical repository
   has legacy tracked private paths, and a normal Git branch inherits its
   history. No new private data should be committed.
6. Existing verified source updater / signed release path installs the
   reviewed main version after approval, with its existing backup/recovery.
   Keep previous release and post-install check. No direct self-rewrite.

The next stage is a durable, budgeted mission-to-candidate scheduler with
evidence-based prioritisation and independent regression/latency comparison,
stale-against-main prevention at publication, scoped knowledge promotion,
controlled remote routing and recovery. A developer cannot infer liability for
sensitive transfer or grant authority by generating a patch. Approval/export
is an ordinary owner UI action, not a model tool. The review receipt records
what was prepared, not an unforgeable authorisation credential. Containers and
separate OS accounts remain necessary for untrusted execution.

## Validation

From apollo_ui:

    python -m unittest tests.test_server_readiness tests.test_self_upgrade_candidates tests.test_remote_xtts -v

Tests cover fixed loopback ports, SSH host verification arguments, synthetic
benchmarks, minimal sanitized export and headless start, candidate drift,
tampering, protected paths, actual local Git candidate commit and unchanged
active index/working source, authenticated XTTS mock HTTP synthesis, profile
mapping, no automatic recording upload, long reply splitting and tuning limits.
No external provider, cloud model, paid service, real CUDA XTTS or production
deployment was tested in this implementation. Run the existing full Apollo CI
suite and the desktop acceptance checks before release.
