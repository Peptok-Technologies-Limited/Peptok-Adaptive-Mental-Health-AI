# PAMHA from-scratch foundation-model roadmap

**Decision requested:** Approve this as a staged research direction—not as approval to acquire data, spend on compute, deploy a model, or claim production readiness.

## Product and model boundary

PAMHA is the foundational AI platform. The PAMHA model is independently initialized and trained; the PAMHA API is the access and execution layer. Peptok is one first-party application/customer, not the platform itself. Third-party applications should receive versioned API capabilities without access to internal weights, training data, infrastructure, or checkpoint credentials.

The strategy explicitly does **not** use a pretrained external foundation model, embeddings, or tokenizer. PyTorch, tokenizer libraries, and accelerator kernels are software dependencies, not learned model parameters. Training PAMHA from scratch still requires substantial, rights-cleared general-language text; mental-health dialogue data alone is insufficient.

## Where the repository stands

| Area | Observed state | Roadmap treatment |
|---|---|---|
| Model | Randomly initialized configurable decoder Transformer; test coverage for causal behavior and serialization. | Retain family; improve and version before scaling. |
| Tokenizer | BPE/Unigram/WordPiece experiment path, bound to approved corpus manifests. | Retain; make language/script evaluation more rigorous and fit only from PAMHA training text. |
| Data | Approval-gated registry, cleaning, splitting, manifest/hash preparation. No external source approved; no prepared corpus in checkout. | Make rights-cleared general corpus the first major program gate. |
| Training | Causal next-token training, mixed precision options, accumulation, validation logs, checkpoints and resume. Local/single-process. | Retain for an at-least-500M qualification run; build streaming and distributed capacity only if measurements require it. |
| Evaluation | Held-out document evaluator with loss, perplexity, accuracy, breakdowns, and leakage reporting. | Retain for LM evidence; add independent domain, conversational, safety, privacy, and clinical review. |
| Registry | Versioned local manifest, artifact verification, lifecycle state, single-host SQLite and local storage. | Retain as development contract; add managed immutable storage, signatures/attestations, and deployment governance. |
| API | Authenticated synchronous `POST /v1/generations`, authorization, request/token limits, health/metrics routes. | Retain as reference; evolve into secure production inference API with isolation, streaming/cancellation, capacity controls and operational SLOs. |
| Safety/conversation | PAMHA-Safety, Memory, and Converse documented as unimplemented; inference is not a safety system or conversation service. | Build as independent platform capabilities; do not imply the base model alone supplies them. |
| Data/model evidence | `data/` and `checkpoints/` contain placeholders only. No trained PAMHA model, approved corpus, clinical/safety validation, or production deployment. | Make these explicit release blockers. |

**Minimum model constraint:** All future proposed PAMHA pretraining
configurations must contain at least **500 million trainable parameters**.
The current `configs/default.json` and `ModelConfig()` default are exactly
500,000,000 parameters; `configs/model-small.json` is 601,436,160 parameters.
Training enforces the 500M floor after the actual tokenizer vocabulary is
known. The prior 13.8M configuration is historical only. The exact
500M/600M/750M dimensions and estimates are recorded in
[`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md).
This floor is not a quality guarantee; if data or compute cannot support it,
defer rather than proposing a smaller pretraining model.

Evidence sources: [`docs/pamha-architecture.md`](docs/pamha-architecture.md), [`docs/pamha-core-model.md`](docs/pamha-core-model.md), [`docs/pamha-core-training.md`](docs/pamha-core-training.md), [`docs/pamha-core-evaluation.md`](docs/pamha-core-evaluation.md), and [`docs/pamha-inference-stage-8.md`](docs/pamha-inference-stage-8.md).

## Strategic recommendation

Proceed in this order:

1. **Governance first:** Identify exact datasets, obtain rights/consent evidence and expert reviewers, and determine whether any realistic general-language corpus can be legally used at the scale required.
2. **Start at the required floor:** After governance, data and hardware gates pass, profile the configured 500M default from random initialization. Historical sub-500M shapes may be used only as unit-test fixtures, never as training profiles.
3. **Use measured scaling evidence:** Compare the 500M, 600M and 750M PAMHA candidates on the same approved corpus and held-out protocol, at controlled token/compute budgets. The 30-token/parameter figures are planning scenarios, not promises of capability or universal data requirements.
4. **Stage mental-health specialization:** Establish general language modeling first; then train PAMHA's own weights on approved domain data and separately on supervised conversational/safety data. Keep test sets isolated.
5. **Build safety as a system:** Integrate policy, safe routing/escalation, expert review, monitoring, privacy controls, and adverse-event response. Do not make a clinical-safety claim based on instruction tuning alone.
6. **Release through an API boundary:** Promote only immutable, evaluated versions. External clients select authorized version IDs and send bounded requests; model files and training internals remain private.

## Roadmap and decision gates

### Gate 0 — Strategy and data feasibility

- Agree languages, intended users, intended/prohibited uses, safety posture, owners, and research budget.
- Identify exact Kaggle dataset URL/version; the current prompt's “Kaggle Mental Health dataset” is not specific enough to assess.
- Conduct legal/privacy/clinical review of all data leads before acquisition.
- Decide whether there is a feasible, rights-cleared general corpus for a 500M+ qualification run and a credible path toward the selected multi-billion-token budget.

**No-go:** no legally usable, diverse general-language corpus or no accountable safety/clinical governance.

### Gate 1 — Infrastructure qualification

- Validate corpus pipeline on approved material and document-level isolation.
- Compare tokenizer candidates on that material, including language-level metrics.
- Fix and version the base architecture; add benchmark instrumentation and memory-aware training before scale.
- Test the end-to-end run manifest, checkpoint restore, data integrity, and controlled evaluation.

**No-go:** any unapproved data, irreproducible state, leakage, broken resume, or resource projection without measured throughput.

### Gate 2 — 500M+ qualification and scaling experiment

- After all data and hardware gates pass, run the 500M candidate from random initialization on an approved representative token slice; do not substitute a sub-500M model to accommodate hardware.
- Compare 500M, 600M, and 750M dimensions/budgets, pre-registered simple baselines, and held-out categories.
- Record throughput, memory, stability, validation curves, tokenizer quality, and full cost.
- Decide whether the result justifies additional corpus acquisition and compute.

**No-go:** no measurable held-out improvement over baseline, inadequate corpus representation, unacceptable subgroup regressions, or cost/data requirements beyond approved budget.

### Gate 3 — Base pretraining

- Commit an immutable general-language corpus and model/token budget.
- Train the selected size from scratch with closed test data, versioned checkpoints, restart tests, and monitored compute.
- Obtain independent reproduction of held-out results.

**No-go:** training integrity failure, unresolved data source/licensing issue, serious leakage, or results not reproducible.

### Gate 4 — Domain and conversation capability

- Continue training from the PAMHA base checkpoint on approved domain material.
- Conduct supervised conversational and safety training using separate, reviewed sets.
- Evaluate factuality, hallucination, safety, cultural context, privacy, and general-capability regressions independently.

**No-go:** expert-defined critical error thresholds not met; any unresolved severe safety/privacy issue.

### Gate 5 — API service and release

- Build a production deployment architecture, tenant/key management, durable model registry/artifact storage, concurrency/batching, streaming/cancellation, rate/cost controls, telemetry, audit, rollback, incident response, and security testing.
- Deploy only an approved model version and publish API documentation, data/model cards, limitations, and operational commitments.
- Keep model weights, optimizer state, training corpora, and checkpoint APIs inaccessible to customers.

**No-go:** no independent validation, no operational/security signoff, or no safe rollback and incident process.

## API architecture boundary

Recommended request flow:

```text
Peptok / third-party client
    -> authenticated PAMHA API (tenant, scope, quota, version policy)
    -> safety/context orchestration (explicit, versioned and auditable)
    -> inference scheduler / model worker
    -> immutable, approved PAMHA model + tokenizer version
    -> response policy and telemetry (no raw-content logging by default)
```

The current WSGI API can be a contract prototype, but is synchronous and references a local registry/storage model. The Stage 8 deployment assessment identifies no streaming/cancellation, shared production identity/storage, multi-instance coordination, staging deployment, or verified model assets. Do not scale its local SQLite, process-local quotas, or worker state horizontally without redesign. API authentication must never become permission to read model files or checkpoint data.

## Main risks

- **Data volume and rights:** Suitable, rights-cleared general language is the critical path. Public availability and dataset-card licence labels do not resolve upstream rights or health-data privacy.
- **Capability expectations:** A small from-scratch model is unlikely to offer polished broad conversation; expectation-setting is essential.
- **Health harm:** Mental-health dialogue errors have higher stakes than ordinary text-generation errors. External clinical and safety governance is mandatory.
- **Multilingual overclaim:** A few African-language examples or token coverage do not demonstrate cultural or linguistic competence.
- **Cost extrapolation:** Compute estimates are sensitive to actual accelerator throughput, sequence length, system overhead, and restart/research runs.
- **Serving gap:** Local inference and registry tests do not establish a secure multi-tenant production API.
- **Contamination:** Training, prompt development, and public benchmark exposure can make held-out results invalid.

## Recommendation

The foundation has been laid at the **prototype infrastructure level**, but the essential scientific input—an approved, large, diverse corpus—and the empirical evidence for a useful model are absent. The defensible next step is a data-feasibility and governance decision, followed by measured 500M-or-larger from-scratch qualification runs only after data and hardware gates pass. Do not approve expensive pretraining, clinical chatbot deployment, or production claims until all gates above pass.

## Companion plans

- [`PAMHA_FROM_SCRATCH_MODEL_ARCHITECTURE.md`](PAMHA_FROM_SCRATCH_MODEL_ARCHITECTURE.md)
- [`PAMHA_PRETRAINING_DATA_STRATEGY.md`](PAMHA_PRETRAINING_DATA_STRATEGY.md)
- [`PAMHA_COMPUTE_AND_COST_ESTIMATES.md`](PAMHA_COMPUTE_AND_COST_ESTIMATES.md)
- [`PAMHA_TRAINING_LIFECYCLE.md`](PAMHA_TRAINING_LIFECYCLE.md)
- [`PAMHA_MODEL_EVALUATION_FRAMEWORK.md`](PAMHA_MODEL_EVALUATION_FRAMEWORK.md)
