# Apollo Cognitive Skills Lab — v1.1

This module supplements (does not replace) Reasoning Director's fixed practice
bank and Benchmark Suite's infrastructure regressions.

Open **Modules → Memory & Learning → Cognitive Skills Lab**:

- **Quick assessment:** 18 original independently graded tasks (two per domain).
- **Train & evaluate:** choose 1–3 guided practice rounds (default two), then
  start a complete training and evaluation session.
- **Stop:** cancel the current local session, without fabricating a completed
  score.
- **Add methods to knowledge:** index the nine worked lesson cards in Memory
  Bank and Knowledge Graph. A guided session also requests this indexing by
  default, through the existing permission-aware manager.

Chat can discover the skill guide, training curriculum, exact helper operations,
assessment/training start, stop, status, history and knowledge indexing through
the ordinary module tool catalog. All UI actions route through the Module Manager.

## What is assessed and taught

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

## Training session

1. **Unaided diagnostic:** 18 fresh exercises, no lessons or previous answers.
2. **Guided practice:** each round includes all nine skill techniques, worked
   examples, and checked corrections for missed skills from the last completed
   diagnostic or practice round. 18 new questions per round.
3. **Guided evaluation:** 18 new questions, with the lesson methods and the
   previous practice corrections. This measures transfer with guidance.
4. **Unaided retest:** 18 new questions in fresh contexts with no lessons or
   previous answers. This is an additional unaided sample, not proof of
   persistent learning.

Two rounds gives five stages and 90 questions. A 1–3 round session uses
72–108 questions. Each stage has independent question/answer grading; no
exercise key is reused in a later stage, and verbal target words are kept
distinct even when the option order differs. The small item families are
deliberately elementary and may share underlying rules. The model never gets
the current answer key, even during guided practice. Only previous completed
diagnostic/practice mistakes receive checked corrections, and held-out evaluation
questions are not used as teaching data.

Each stage saves a receipt, including per-domain and overall accuracy, model
identity, protocol version, string-comparison latency, and up to three
weak-skill practice suggestions. The finished report compares baseline vs.
guided evaluation vs. unaided retest, including percentage-point differences
and per-domain counts. Completed receipts are visible in Apollo Notebook.
A cancelled, timed-out, failed or interrupted session has no final comparison.

The app stores checked methods in private local Memory Bank/Knowledge Graph
if permitted; normal work tools can retrieve the curriculum. Each completed
training session also writes independently labelled **practice-only** examples
to `storage/training/cognitive_skills/<run-id>.jsonl` for future supervised
fine-tuning. This dataset contains only synthetic question/verified-answer
pairs. It excludes baseline, evaluation and unaided-retest questions and does
not include model guesses, user conversations or private data. It needs further
quality/coverage review and a model-specific training pipeline before use.

## Limits and controls

The assessment uses a new, strict, configured loopback Ollama client with
temperature zero, 4096 context and capped output; no gateway failover,
tools, browser, retrieved private memory or code execution. Only one
assessment/training session per loaded module can run. Both are cancellable.
A quick assessment has a 120-second timeout and a training session a
600-second timeout. There is no automatic schedule or model-weight update.

This is **not a human IQ test**. Text spatial tasks are not visual perception,
ordered-list manipulation is not a human memory-span measure, and string
comparison latency includes the model, server and hardware stack. These are
small samples with different randomized problems. Compare multiple sessions
using the same protocol, model and settings, and do not interpret a one-off
score increase as evidence of retained learning. A guided score measures
performance with lesson support; the unaided retest does not prove that the
model learned permanently. Model-weight changes require a separate
model-specific training and validation process, saved baseline and explicit
owner approval.

Older reports from protocol 1.0 remain visible but must not be compared as
equivalent to 1.1 because the item generation changed.

## Tests

From apollo_ui:

```
python -m unittest discover -s tests -p 'test_cognitive*.py' -v
python -m unittest discover -s tests -p test_apollo_notebook.py -v
```

Real Ollama and Windows GUI smoke tests require the owner's local environment.

## Main-model fine-tuning preparation (V1.2)

The **Prepare fine-tuning pilot (no model changes)** control generates and
audits a private, independently labelled 720-item pilot with 36 task families,
plus a read-only hardware/configuration preflight. It intentionally does not
train weights, download packages or promote a model. See
[APOLLO_FINE_TUNING_MASTER_PLAN.md](APOLLO_FINE_TUNING_MASTER_PLAN.md) for the
full phased strategy, data admission gates, QLoRA candidate recipe and
rollback requirements.
