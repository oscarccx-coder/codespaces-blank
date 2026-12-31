# Apollo Cognitive Skills Lab — v1

This module supplements (does not replace) Reasoning Director's fixed practice
bank and Benchmark Suite's infrastructure regressions.

Open **Modules → Memory & Learning → Cognitive Skills Lab** to run one local
assessment or to index the nine methods in Memory Bank and Knowledge Graph.
Chat can discover the skill guide, exact helper operations, assessment start,
stop, status, history and knowledge indexing through the ordinary module
tool catalog. All UI actions route through the existing Module Manager.

## What is assessed

| Skill | Synthetic exercise | Practical method |
|---|---|---|
| Logical reasoning | Entailment: yes/no/unknown | Check conclusions against premises |
| Verbal comprehension | Controlled antonym choices | Interpret meanings and constraints |
| Numerical reasoning | Integer batch arithmetic | Quantify and verify |
| Spatial reasoning | 2D coordinate rotation | Explicit coordinate transforms |
| Fluid reasoning | Newly supplied mapping | Apply unfamiliar rules |
| Working memory | Ordered list manipulation in visible context | Preserve and update context |
| Processing speed | Exact string comparison | Verify identifiers |
| Pattern recognition | Stated arithmetic progression | Check a defined pattern class |
| Abstract reasoning | Property-based classification | Apply invariant rules to new cases |

Each run creates 18 fresh shuffled original items (two per domain). The
independent grader never trusts model self-scoring. Prompts contain question
IDs and synthetic question text only. Exact answers and raw model responses
are not persisted. Per-domain correct/total and overall accuracy, model
identity, protocol version, total latency and separately timed string-comparison batch, and up to three weak-skill
practice suggestions are saved locally under ignored storage. Completed
receipts are visible in the Apollo Notebook. The knowledge indexing action
is explicit and idempotent via existing memory/graph APIs; it records
methods, not claims of demonstrated mastery.

The two calls run in fresh contexts; only the string comparisons are separately timed.
The assessment uses a new, strict, configured loopback Ollama client with
temperature zero, 4096 context and capped output; no gateway failover,
tools, browser, retrieved private memory, or code execution. Only one
assessment per loaded module can run. It can be stopped; a 120-second
timer cancels generation. Failed, cancelled or interrupted runs receive
no score. The app does not automatically schedule tests or train models.

The score is **not human IQ**. The benchmark is small and elementary; text
spatial tasks are not visual perception, list manipulation is not a human
memory-span measure, and batch latency measures the whole local
model/server/hardware stack. Compare scores only over repeated samples with
the same protocol and comparable model settings; avoid treating a single
run as competence. New questions alone do not change model weights.
Improvement comes through reusable procedures and verified practice, with
later candidate upgrades subject to separate independent regression tests
and explicit owner approval.

## Tests

From apollo_ui:
```
python -m unittest discover -s tests -p test_cognitive_skills.py -v
```

Real Ollama and Windows GUI smoke tests require the owner's local environment.
