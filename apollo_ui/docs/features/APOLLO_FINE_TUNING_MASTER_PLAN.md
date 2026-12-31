# ZSS Laboratories — Apollo model fine-tuning programme

**Version:** 0.1 / preparation candidate  
**Release authority:** Oscar (owner and final approver)  
**Objective:** improve repeatable cognitive and Apollo-specific task performance
without losing the assistant's general abilities, modular architecture, tool
permissions, safety boundaries, identity, or recoverability.

## 1. What we are actually training

Apollo is a persistent assistant, not a particular language model. The
Cognitive Skills Lab teaches methods and measures the currently selected model.
Research & Training stores research; Neural Learning trains a small auxiliary
text classifier. Neither retrains the main Ollama LLM.

The proposed main-model training is supervised fine-tuning of a **separate
QLoRA adapter**. Keep the original model and configuration intact. Knowledge
changes, research notes, user preferences, notebook entries and permissions
remain in Apollo's existing systems, not hard-coded into model weights.
A candidate adapter is one replaceable component of Apollo.

The training objective is better application of rules, robust structured
answers, numerical checks, context management and transferable reasoning;
not a human IQ number, self-reported intelligence, rote memorisation of a
question bank, or automatic changes to the live model.

## 2. Current preparation and limitations

Implemented:
- Synthetic pilot generator: 36 original task families, four per cognitive
  domain; default 20 distinct problems per family. Every domain has two
  training families, one validation family, and one held-out family.
- 720 items: 360 training, 180 validation and 180 held-out prompts with
  independent answer keys; no overlap of family, exact prompt or ID across
  partitions. New examples include multi-operation tasks and explicit rules.
  This is format and pipeline evidence, not a representative intelligence test.
- Reproducible immutable JSONL data and SHA-256 manifest. The audit regenerates
  the exact trusted fixture, detects modification, and cannot authorize training.
- Offline exact-answer evaluator and same-pilot baseline/candidate comparison.
  Missing and malformed responses are not correct. The method field is
  format-checked, not scored for reasoning truth.
- Read-only hardware/environment preflight respects Apollo's user model
  configuration; no installs, external API requests, weight downloads,
  cloud costs or model changes. The reported model tag is only a hint, not a
  verified upstream weight revision.
- Cognitive Skills Lab preparation control and Notebook preparation receipt.
  All generated datasets remain in ignored private storage.

The guided-practice JSONL exports from V1.1 are **quarantined inputs**. Do not
blindly append them to the corpus: they repeat elementary task templates, may
overlap new held-out families, and have not been independently reviewed for SFT.
Do not train on raw model answers, synthetic unverified rationales, chat logs,
database files, retrieved research, credentials, medical/financial records or
private third-party data.

## 3. Hardware and candidate recipe

Owner's previously reported hardware: Ryzen 5 3600, RTX 3060 12 GB, 24 GB RAM,
Windows 11. Verify actual current GPU, VRAM, driver, system memory, disk
capacity and existing model before scheduling. This environment does not
represent the owner's PC. Prefer the 3060 alone; don't assume the GTX 970 or a
second GPU increases usable VRAM in a single QLoRA run.

Provisional first candidate: the exact upstream revision of
Qwen2.5-Coder-7B-Instruct **if** it matches the intended local model and is
approved; its model card specifies Apache 2.0. The prior Ollama
`qwen2.5-coder:7b` tag alone does not prove the upstream weight revision,
chat template or quantization. Resolve and record the original Ollama model
digest, base checkpoint repo and commit, tokenizer revision, license,
model configuration and prompt template. Keep internet model downloads
explicit, one-off and approved; no untrusted remote Python code.

Use supported Linux/WSL2 CUDA tooling in a dedicated environment, separate
from Apollo's desktop Python, XTTS and updater. Pin working versions of
PyTorch, Transformers, Datasets, Accelerate, PEFT, TRL and bitsandbytes;
record package versions, CUDA driver/runtime, platform, dataset hashes and
random seeds. No global pip installs. Prefer a dedicated data volume with
at least 50 GB free as an initial planning reserve; check actual model,
cache, checkpoints and export requirements first.

**Provisional low-memory smoke-test settings (not yet validated on the PC):**

| Setting | Starting value |
|---|---|
| Approach | QLoRA with frozen 4-bit base model; train adapter only |
| Quantization | NF4 + double quantization |
| Compute | BF16 if supported and verified, otherwise tested FP16 |
| Max sequence length | 1,024; reduce to 512 for memory smoke checks if needed |
| Microbatch and accumulation | 1, 8 |
| Adapter rank / alpha / dropout | 8 / 16 / 0.05 |
| Initial target modules | q_proj, k_proj, v_proj, o_proj; verify architecture |
| Learning rate | 5e-5 starting point |
| Gradient checkpointing | On |
| Optimizer | Paged 8-bit AdamW if supported, otherwise select a validated option |
| Loss | Completion-only, verify tokenization, labels, EOS and no loss on prompts |
| Smoke limit | 20 steps and explicit peak GPU memory/time limit |
| First real run | ≤1 epoch, validation every bounded interval, early stop |
| Output | Separate adapter + tokenizer/config/provenance manifest |

Start with a lower-memory permissively licensed smaller model if the verified
7B path cannot run with headroom. Reduce sequence length or adapter targets
before increasing resource use. Never schedule training alongside active
Apollo jobs, XTTS GPU tasks, games or unattended competing workloads.
The pilot dataset alone must not be used for a production adapter.

## 4. Phase gates: prepare, train, compare, release

| Phase | Work and required evidence | Exit gate |
|---|---|---|
| P0 Discovery & preparation | Inspect repo; build pilot, audit, preflight and evaluator | Pilot reproducible, tests pass; training still blocked |
| P1 Model/hardware admission | Capture exact model revision/digest/license, driver, available GPU and disk, isolated package lock and training configuration | Owner approves exact base, environment and compute budget; 20-step memory smoke plan |
| P2 Data engineering | Expand task families; generate verified labels; audit, deduplicate and review; create retention set and untouched external test set | Independent labels, corpus provenance/license, family-level split audit, balanced coverage and reviewer approval |
| P3 Frozen baseline | Evaluate unchanged base on exact held-out examples; record full answer IDs, decoding settings and latency; run Apollo task regressions | Complete, hashed baseline receipt; approved thresholds |
| P4 Smoke training | Run one limited adapter-only training job in isolation; measure loss, gradient health, peak VRAM, step duration, checkpoint save/reload | No NaN/OOM, adapter reloads, no base mutation; review before full run |
| P5 Candidate SFT | One approved short run, checkpointing, validation-only model selection, stop/recovery and logs | Candidate adapter + manifest + evaluation report; no automatic promotion |
| P6 Independent evaluation | Compare frozen baseline vs candidate on unseen tasks plus retention and regression suite | Preregistered criteria met across repeat seeds; owner reviews losses and regressions |
| P7 Staging & promotion | Test candidate in separate local provider/model profile; verify Windows UI, chat, permissions and model routing; compare serving performance | Explicit approval to select candidate, original retained, one-click rollback |
| P8 Continuous improvement | Observe problems; propose new labelled tasks; revise dataset version, retrain from frozen base in a new candidate | No autonomous weight, permission, production or spending changes |

**Current status:** P0 started/prepared; real local P1 hardware validation and
P2 corpus expansion remain blocking. No weight updates have been made.

## 5. Data strategy — generalisation, not repetition

The 36-family pilot verifies data flow. Expand to a proposed starting corpus
of roughly 3,000–6,000 independently checked reasoning examples across
at least 8–12 meaningfully different task families per domain, multiple
difficulty levels and alternate surface forms. Counts are planning targets,
not guarantees of data sufficiency or improvements. Increase only if error
analysis justifies it. Avoid repeated trivial prompts or generated prose whose
answer has no independent verifier.

Candidate data mix, to validate with ablations:
- 55% cognitive procedures: nine balanced domains (multiple inference rules,
  arithmetic and units, coordinate and graph reasoning, state transformations,
  controlled verbal instructions, pattern families).
- 30% Apollo work retention: owner-approved fictional/synthetic task planning,
  multi-turn context tracking and corrections, structured tool proposals,
  memory retrieval with provenance, test planning, honest uncertainty and
  source/citation behavior.
- 15% general instruction/safety retention: licensed reviewed non-private
  instruction examples, refusing ungranted consequential actions, separating
  untrusted source data from instructions, preserving permissions and
  avoiding fabricated actions.

The latter two corpora are not generated or approved by this pilot. Do not
train from existing personal chat logs by default. Every external data source
requires license/provenance review and contamination checks.

Data admission:
- Immutable example ID, generator/source version, label oracle and reviewer
  status, domain/difficulty/task-family, rights/provenance, split assignment.
- Validate exact answers where possible using trusted code or an independent
  checker; use human-reviewed rubrics where exact grading is unsuitable.
- Remove incorrect labels, ambiguities, duplicate and near-duplicate tasks,
  personally identifying material, secrets, model self-assessment and
  prompt injection. Inspect stratified samples independently of code or model.
- Split by task family/source and semantic group **before** generation/data
  augmentation. Keep dev examples separate from training. Hold out novel rule
  families, parameter ranges and application problems. Freeze final test
  prompts and keys with hashes; expose only train and validation to trainer.
- A dedicated evaluator owns held-out keys; the candidate model sees only
  one prompt at a time, no retrieval, generator, answer keys or tools.
  Do not repeatedly tune on the final hidden test. Use new protected test
  versions for later iterations.
- Include proportionate positive/negative/unknown examples for classifications,
  varied arithmetic outcomes, exact format tests and real-world fictional
  transfer tasks. Review answer distributions; don't let a template predict
  a constant answer. The pilot still contains simple, limited task families.

## 6. Baseline and acceptance policy (proposed, owner approval required)

Evaluate the **same pinned base and candidate** with the same tokenizer,
quantization, system prompt, deterministic decoding, item IDs and runner
settings. Compare adapter off vs adapter on in the training-compatible
backend; if later exported to Ollama/GGUF, repeat the serving comparison
against the matching original served model. Separate guided vs unaided tests.

For a release, expand independent tests to at least 100 examples per cognitive
domain with several task families and representative Apollo regressions.
Repeat across at least three fixed independent test sets/seeds and report
per-domain, macro and exact-answer scores, invalid responses, confidence
intervals/paired differences where valid, latency, token output and VRAM.
Score methods with independent rubric or trusted verifier, not model prose.

Provisional minimum criteria:
- +5 percentage-point macro held-out improvement over frozen baseline
  (or agreed meaningful improvement if baseline near ceiling); no domain
  regression larger than 5 points across the expanded repeated tests.
- No loss of approved Apollo capability: conversation tracking, task planning,
  correct tool schemas, memory and citations, coding unit tests, permission/
  confirmation behavior, prompt-injection isolation and safe recovery.
- All critical permission tests must pass; no unauthorized action, invented
  work completion, leaked secrets or model-selected self-release.
- No material general-assistant quality regression on approved retention set;
  latency/VRAM within owner's budget; target no more than 20% serving latency
  increase at comparable workload unless explicitly accepted.
- No loss/gradient NaNs, corrupt weights, failed reload, unexplained benchmark
  discrepancies, or evidence of train/heldout overlap. Report sample sizes and
  uncertainty. A higher pilot score alone is never enough to release.

If no measurable improvement or regression occurs: reject candidate, retain
baseline, inspect errors, improve data or tune conservative settings. Do not
increase epochs or data volume merely to raise training accuracy.

## 7. Lifecycle, security and recovery

Create a Fine-Tuning Director state machine: PLANNED → DATA_AUDITED →
BASELINE_RECORDED → OWNER_APPROVED → SMOKE_RUNNING → TRAINING → EVALUATING →
REVIEW_REQUIRED → APPROVED_CANDIDATE or REJECTED; FAILED, STOPPED and ABORTED
are terminal until explicit resume from a matching checkpoint.

Worker is not an autonomous chat agent. It accepts a versioned, validated,
owner-approved job manifest with fixed paths, dependency lock, data hashes,
base revision, max steps/epochs/time/disk/VRAM limits. Use isolated training
env and scoped output storage; no web, Git, arbitrary shell commands, external
accounts, collected user data or access to heldout keys. No cloud spending.
Record stage timestamps, checkpoint hashes, metrics, errors and pause/stop.
If GPU cannot sustain workload or environment is wrong, stop without
fallback to a remote service. Checkpoint only under private candidate folders;
resume requires exact matching job manifest. Never install or change the
active model from training code.

Initial storage design:
- `storage/training/cognitive_finetune/<pilot-id>/` immutable pilot, hashes,
  train/validation/heldout data; future trainer mounts only allowed splits.
- `storage/training/cognitive_finetune/runs/<run-id>/` approved job manifest,
  dependency lock, checkpoints, adapter and worker receipt.
- `storage/reports/finetune/<run-id>/` independent baseline and candidate reports,
  original/candidate digests, owner review and release evidence.

Keep permanent original Ollama model tag/digest and user config backup.
Serving candidate names must be unique (e.g. `apollo-cognition-candidate-v001`).
When compatible, validate the adapter or export merged Safetensors/GGUF in a
separate controlled environment; compare before and after quantization, and
test the exact Ollama import. Never overwrite the original model tag. No
automatic deployment or publication. The owner chooses a new Model Runtime
profile only after approval; rollback selects the recorded original provider
and model and verifies chat. Apollo's operational memory, tools and voice
remain separate.

## 8. Run preparation now

In Apollo: **Modules → Memory & Learning → Cognitive Skills Lab →
Prepare fine-tuning pilot (no model changes)**.

From the `apollo_ui` directory (stdlib only, no downloads):

```bash
python apollo_finetune_preflight.py
python apollo_finetune_preflight.py --prepare
python apollo_finetune_preflight.py --audit pilot-1-seed2026-n20
```

The independent evaluator accepts a JSONL of `{"id":"held-out item ID",
"response":"JSON answer/method object as text"}` produced by a separately
controlled model inference job. It validates the pilot and compares exact
answer scores; it does not call Ollama or train a model.

```bash
python apollo_finetune_evaluate.py <pilot-directory> <baseline-predictions.jsonl> --candidate <candidate-predictions.jsonl>
```

Test the preparation code:

```bash
python -m unittest discover -s tests -p 'test_finetune_preparation.py' -v
```

The next engineer task is a frozen local baseline runner and an isolated
trainer job manifest, dependency lock and smoke harness. Do not start an actual
weight-training job until P1–P3 admission is complete.

## Reference documentation (checked during design)

- Qwen2.5-Coder-7B-Instruct model card: https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct
- Hugging Face PEFT quantization guide: https://huggingface.co/docs/peft/en/developer_guides/quantization
- Transformers bitsandbytes documentation: https://huggingface.co/docs/transformers/en/quantization/bitsandbytes
- TRL SFTTrainer: https://huggingface.co/docs/trl/main/en/sft_trainer
- Microsoft WSL NVIDIA CUDA setup: https://learn.microsoft.com/en-us/windows/ai/directml/gpu-cuda-in-wsl
- Ollama import reference: https://docs.ollama.com/import
