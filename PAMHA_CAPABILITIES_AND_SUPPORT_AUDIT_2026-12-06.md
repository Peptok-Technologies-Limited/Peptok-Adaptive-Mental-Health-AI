# PAMHA Capabilities and Supporting Implementation Audit

**Audit date:** 2026-12-06

**Repository:** `Peptok-Technologies-Limited/Peptok-Adaptive-Mental-Health-AI`

**Branch / commit reviewed:** `feature/pamha-knowledge-system` / `d28f5b4`

## Executive summary

PAMHA-Core is a substantial **backend research and integration foundation**.
It contains code for a randomly initialized decoder Transformer, tokenizer and
training workflows, governed corpus preparation, local/reference inference,
tenant-scoped service contracts, deterministic Score and Insights prototypes,
governed Knowledge scaffolding, Recommendations services, and ten bounded
intelligence-engine interfaces.

That software foundation is not equivalent to a trained PAMHA model or a
launched mental-health AI product. The repository does **not** establish an
approved training corpus, trained domain-specific model, independent clinical
or safety performance, or production deployment. Several capabilities depend
on host-provided identity, consent, Safety, Verify, storage, and other providers.
The README and runtime catalogs explicitly distinguish these boundaries.

**Bottom line:** PAMHA can support local development, synthetic testing,
integration prototyping, governed data workflows, and future model research.
It is not currently evidenced as suitable for clinical decision-making,
screening, crisis detection, treatment, or unsupervised end-user mental-health
support.

## Status at a glance

| Question | Repository evidence | Status |
|---|---|---|
| Is a model architecture implemented? | Configurable, decoder-only PyTorch Transformer and initialization tooling. | **Yes — architecture/tooling** |
| Is there a trained PAMHA model? | No trained checkpoint or approved production model release is established in the workspace. | **No** |
| Can the repository train a model? | A generic causal-language-model trainer can train against verified prepared data. | **Yes — workflow exists; real PAMHA training is blocked by data approval and has not been demonstrated** |
| Is mental-health specialization implemented? | A distinct DAPT lifecycle, SFT, preference optimization, and alignment pipeline are absent. | **No** |
| Are mental-health domain results validated? | Evaluation scaffolding and review procedures exist, but no independent model-performance results are supplied. | **No** |
| Are platform APIs and reference services present? | Versioned WSGI APIs, SDKs, service contracts, catalogs, and local/reference implementations exist. | **Yes — integration surfaces, not proof of deployed services** |
| Is production deployment demonstrated? | No live deployment, production provider fleet, or approved model release is evidenced. | **No** |

## Capabilities built and what supports them

### 1. Foundation-model research and training

**Built:** A configurable decoder-only Transformer with causal attention,
token/position embeddings, normalization and feed-forward blocks; random
initialization; tokenizer implementations and tokenizer training experiments;
and a causal next-token training workflow.

The training path verifies prepared dataset manifests, checksums, source split
isolation, tokenizer identity, and approval records before consuming train and
validation data. Checkpoint support includes resume state, integrity checks,
HMAC signatures, checkpoint roles, provenance manifests, and recovery history.
General-language evaluation and synthetic benchmarking utilities are also
present.

**Boundary:** These are reusable model-development tools. They do not prove
the model has learned language or mental-health knowledge. No approved corpus
or trained PAMHA checkpoint is established. Dedicated domain-adaptive
pretraining, supervised fine-tuning, preference optimization, and alignment
are not implemented as complete pipelines.

### 2. Governed data preparation

**Built:** A local source/document registry, provenance and rights metadata,
purpose-specific authority decisions, document versioning, quality checks,
tenant-scoped preparation, train/validation/test separation, quarantine
controls, tokenizer fitting on the training split, and versioned manifests.
The workflow is designed to operate on locally registered files rather than
download datasets.

**Boundary:** Governance code supports decisions and records; it does not
grant rights or make a source approved by itself. A real, approved and
versioned training corpus is not established in the checkout. Local SQLite
and filesystem controls are not substitutes for production access isolation,
encrypted storage, or an external authority's legal and clinical decisions.

### 3. Model inference and serving

**Built:** A local model registry and artifact loader, manifest and tokenizer
validation, checksum/signature checks, configurable CPU/GPU loading, a
generation engine, tenant/model authorization contracts, request bounds,
health/metrics primitives, and a synchronous authenticated WSGI reference API.
A Python client and OpenAPI contract are included.

**Boundary:** No trained model is supplied for serving. The API is synchronous
and local/reference; streaming, cancellation, distributed request
coordination, production identity/secret lifecycle, and a live deployment are
not established. An API route or model-loader implementation is not evidence
that a qualified model is available.

### 4. Platform integration and access-control foundation

**Built:** Versioned assessment and engine contracts, tenant principals,
scope checks, purpose-specific consent interfaces, API catalogs, a composition
gateway, request correlation/version headers, deployment configuration
schemas, and a Python SDK. Cognito/OIDC integration adapters and PostgreSQL
RLS-oriented migrations are also present.

**Boundary:** PAMHA does not issue customer credentials, operate a tenant
identity service, or supply a production consent authority. The composition
gateway does not centralize downstream authorization. Static deployment
configuration is not dynamic provisioning or secret management. A tenant ID
or API mount does not prove tenant-isolated production storage.

### 5. Score and Insights

**Built:** Score calculates deterministic, versioned values from explicitly
structured self-reports, with coverage and insufficient-data handling.
Insights reports deterministic structured trends and recurring supplied topic
codes, with provenance, time windows, limitations, and consent checks.
Optional journal analysis requires an explicitly configured provider.

**Boundary:** Score is explicitly not clinically validated or psychometric.
Insights is descriptive, not causal or diagnostic. Neither is a validated
screening service, and neither provides crisis detection. Scores must not be
used for consequential eligibility or care decisions.

### 6. Knowledge and guarded retrieval

**Built:** A local governed taxonomy/repository, source and item review
workflows, versioned records, tenant-scoped SQLite storage, keyword retrieval,
optional local embeddings, authenticated API routes, and an injected RAG
boundary. Review records and permission checks can gate retrieval; generated
answers can be constrained to retrieved evidence.

**Boundary:** The repository is not a populated, clinically reviewed
knowledge base. Production persistence, retrieval-quality evidence, and
independently validated safety and answer-validation providers are absent.
The conversation route is a stateless integration reference, not a deployed
conversation product.

### 7. Recommendations and support-resource discovery

**Built:** Four local service pillars—Content, Coping Tools, Professional Help,
and Support Groups—plus schemas, validation, consent-aware orchestration,
eligibility filtering, a deterministic heuristic ranker, explanations,
preferences, feedback/history, evaluation scaffolding, an API, and an SDK.
Missing or invalid required Safety and consent decisions fail closed.

**Boundary:** This is a local reference implementation, not a hosted
recommendation product. Ranking is heuristic resource discovery, not clinical
suitability, urgency, or effectiveness. Safety handoff, professional
verification, booking, and other external workflows require configured
providers; a dispatch receipt is not evidence of human acknowledgement.
Platform-wide PAMHA-Adapt remains unimplemented.

### 8. State, verification, and the ten intelligence engines

The ten-engine layer is a set of bounded services and contracts—not ten
independent clinical AI products. The registry-backed central model adapter
can support **Reasoning, Emotion, and Knowledge answer generation** when a
tenant-authorized, pinned model and required providers are configured. Those
bindings are not configured by default. Other engines are deterministic or
provider-bound.

| Engine | What the repository supports | Important limit |
|---|---|---|
| Assessment | Structured assessment contracts and deterministic Score integration. | No approved, clinically validated instruments are supplied. |
| Clinical | Consent/role-gated request to create a provider-owned review artifact. | Artifact creation is not clinician review, diagnosis, or action. |
| Emotion | Bounded, consent-gated interpretation of authorized signals through an injected model provider. | No calibrated or subgroup-validated model result is established. |
| Enterprise | Tenant-scoped aggregate insight contracts and privacy controls. | A durable production privacy-budget provider and independent disclosure-risk evidence are not supplied. |
| Knowledge | Governed retrieval and optional guarded, evidence-cited answers. | No approved knowledge release or production safety/answer validator is supplied. |
| Longitudinal | Coded observations, retractions, snapshots, retention and deletion interfaces; local SQLite and PostgreSQL/RLS paths exist. | Trends/associations are exploratory, not a validated clinical state or PAMHA-Memory product. |
| Reasoning | Bounded, structured, evidence-referenced non-diagnostic analysis through central inference. | No clinically validated model or calibrated uncertainty is established. |
| Recommendation | Eligibility-constrained heuristic resource ranking and explanations. | Not treatment selection or proof of benefit; depends on external Safety decisions. |
| Risk | Validates current external safety decisions and can invoke an injected host router. | It does not detect crises or deliver emergency response. |
| Social Support | Reuses moderated group discovery and eligibility checks. | Live catalog, safety/facilitator checks, and availability depend on deployment providers. |

PAMHA-Verify similarly provides provider-backed verification orchestration,
category policy, evidence flags, reports, routes, and SDK methods. It does not
guarantee professional suitability or make a final approval without authorized
external evidence and human governance.

## Supporting engineering and operational assets

- **Testing:** Synthetic/unit coverage spans model, data, API, engine,
  recommendation, and governance code.
- **Database:** PostgreSQL migrations and RLS code are present. The latest full
  local test run included PostgreSQL integration and an isolated PostgreSQL 17
  backup/restore exercise; this is not evidence of production RDS operation.
- **Security and supply chain:** The latest test report records a clean runtime
  `pip-audit`, high-severity Bandit scan, selected Ruff checks, lock/export
  consistency, and a valid CycloneDX SBOM.
- **Deployment assets:** Docker/Compose and Terraform foundations and operator
  documentation exist. Local Docker/image scans and Terraform/Checkov
  validation were not run because the required tools were unavailable; no AWS
  deployment was performed.

The complete suite most recently collected 707 tests: **705 passed, 2
CUDA-dependent tests skipped, 0 failed**. The inference example was exercised
against a local WSGI API using a synthetic credential and deterministic
DummyEngine. These checks show implementation consistency for tested paths;
they do not establish clinical appropriateness, user outcomes, production
reliability, or real-model behavior. See
[the full repository test report](./FULL_REPO_TEST_REPORT_2026-12-06.md).

## Explicitly unavailable or unproven product capabilities

- A trained, independently evaluated PAMHA model and approved training corpus.
- Distinct mental-health DAPT, expert-reviewed SFT, preference optimization,
  alignment, and model-safety training pipelines.
- Independently validated clinical, safety, subgroup, demographic, and
  multilingual performance.
- PAMHA-Memory, PAMHA-Safety, platform-wide PAMHA-Adapt, and PAMHA-Converse as
  deployed product modules. Existing State, risk-adapter, recommendations, and
  Knowledge conversation routes are not substitutes for those products.
- PAMHA-provided crisis detection, clinical triage, emergency dispatch,
  treatment advice, or a validated screening workflow.
- Production identity/consent administration, provider fleet, multi-worker
  rate limiting, durable monitoring/alerting, and verified customer hosting.
- Proven end-to-end production retention, erasure, backup/restore, incident
  recovery, or RPO/RTO performance.

## Appropriate current positioning

Describe PAMHA-Core as **backend R&D and integration infrastructure with local
reference capabilities**. It can support synthetic testing, internal
prototyping, governed data workflow development, and future training and
service integration once required approvals and providers exist. Do not
advertise it as a clinically validated mental-health model, crisis service,
treatment system, or production-ready end-user application.

## Source map

- [Project README](./README.md) — product boundary, governed workflow, and
  current model/data limitations.
- [System architecture](./docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md) and
  [package architecture](./docs/architecture/PAMHA_PACKAGE_ARCHITECTURE.md) —
  six-layer status and implementation boundaries.
- [Model architecture](./docs/pamha-core-model.md) and
  [training workflow](./docs/pamha-core-training.md) — model, initialization,
  training, and checkpoint support.
- [Platform architecture](./docs/pamha-architecture.md),
  [developer API](./docs/PAMHA_DEVELOPER_API.md), and
  [ten-engine design](./docs/PAMHA_INTELLIGENCE_SYSTEMS.md) — integration and
  service boundaries.
- [Capability catalog](./src/pamha_core/platform_api_catalog.json) and
  [engine catalog](./src/pamha_core/engine_catalog.json) — machine-readable
  status and limitations.
- [Score and Insights methodology](./docs/pamha-insights-score.md) and
  [Recommendations implementation status](./recommendations/README.md) —
  intended use and maturity limits.
- [Ten-engine gaps audit](./PAMHA_TEN_ENGINE_GAPS_REPORT.md),
  [Knowledge gaps audit](./PAMHA_KNOWLEDGE_GAPS_REPORT.md), and
  [Recommendations gaps audit](./PAMHA_RECOMMENDATION_GAPS_REPORT.md) —
  implementation-level caveats.
- [Full repository test report](./FULL_REPO_TEST_REPORT_2026-12-06.md) —
  current automated test and local validation evidence.

## Source notes

This audit is based on the current README, architecture documentation,
machine-readable capability and engine catalogs, implementation boundaries,
and the latest full test report. The older
[repository gaps report](./PAMHA_REPOSITORY_GAPS_REPORT.md) records an earlier
commit and earlier verification counts; its historical findings should not be
used as current test or dependency status without rechecking.
