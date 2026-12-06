# Complete Implementation Roadmap

## Sequencing rule

The order is dependency-driven, not a commitment to build every proposed capability. First prove a safe, deterministic, minimal service boundary. Select ML only where a validated product requirement cannot be met transparently with deterministic rules or curated content. Training is blocked until rights, evaluation and product decisions are approved. Clinical, risk, private-message and enterprise functions are separately gated; they do not inherit approval from a wellbeing pilot.

## Phases

### Phase 0 — Founder decisions, scope and data readiness

**Goal:** settle ownership and permitted use before expanding endpoints or using candidate data.

- Decide whether PAMHA is model-agnostic, internally trained, externally provided or hybrid.
- Decide the 500M parameter constraint using benchmark evidence, feasibility, cost and approved use.
- Select initial capabilities. Recommended initial slice: deterministic check-in trends, habit counts and curated-resource recommendations.
- Assign product, clinical/safety, privacy/legal, data, security and operations owners.
- Reconcile the current data register, source permissions, privacy/clinical review, evaluation rights and tokenizer/model state.
- Preserve quarantined status for unresolved candidate data; no training or tokenizer fitting.

**Exit:** signed scope and ownership; data disposition records; explicit “not in scope” list; parameter/provider decision or a documented deferral that does not block deterministic work.

### Phase 1 — Shared service, contract, security and deployment foundation

**Goal:** make the existing integration real and verifiable without overclaiming model capability.

- Define common tenant/subject mapping, purpose/consent references, service authentication, schema versions, idempotency, trace IDs, errors and deletion semantics.
- Publish OpenAPI/shared schemas for Insights, recommendations, privacy erasure, generation and capability discovery.
- Deploy a real PAMHA service with supported health/readiness, authenticated tenant context, secrets rotation, logging redaction, rate/size limits, monitoring and rollback.
- Prove Peptok can call the deployment using synthetic test subjects; prove unavailable/misconfigured engines fail closed.
- Reconcile strict response schemas, nullable values, response extras and error codes across clients.
- Add cross-system contract and tenant-isolation tests in CI.

**Exit:** authenticated integration tests pass in non-production; every endpoint advertises configured capability; no claim that unconfigured generation is available.

#### Required PAMHA API serving work (PAM-001–PAM-012)

The codebase already has relevant building blocks; the work below completes and verifies the platform rather than re-creating existing APIs. **All twelve are mandatory for the serving-layer success criterion.** The source implementation update adds a unified WSGI gateway, operation orchestration, schema validation, optional durable idempotency, and an independent WSGI entry point. Source-level tests pass, but none is marked deployment-complete until it passes in an independently deployed, Peptok-compatible environment.

| ID | Current state and evidence | Required change, owner and likely files | Dependencies / verification / blocking |
|---|---|---|---|
| PAM-001 — Complete unified serving layer | Source implemented: `platform_api.py` composes services; `intelligence/runtime.py` composes all ten engines; `wsgi.py` is the PAMHA-owned server entry point and `deployment.py` loads a deployment-owned factory. PeptokApps' FastAPI stub remains separate. | Deploy and configure all required service applications and production ingress. Owner: PAMHA platform/operations. | Depends PAM-002, 004–007, 011–012. Verify all expected Peptok routes against staging, not only health. **Deployment gate remains open.** |
| PAM-002 — API versioning/backward compatibility | Source implemented for v1 routing, request/response contract versions, `X-PAMHA-API-Version`, and additive capability readiness metadata. No v2 or consumer-version matrix is claimed. | Publish deprecation policy and add consumer-driven compatibility tests across releases. Owner: Joint. | Depends PAM-006. Verify old and current clients against staging. **Compatibility gate remains open.** |
| PAM-003 — Central request orchestration | Source implemented in `intelligence/orchestration.py` for operation-level deadlines, failure handling, safe retries and circuit breakers. It is not a multi-engine workflow/DAG orchestrator. | Define and implement only approved cross-capability workflows, cancellation and partial-failure semantics. Owner: PAMHA architecture. | Depends PAM-005–008. Verify deterministic traces and failure injection. **Workflow design remains open.** |
| PAM-004 — Capability registration/service discovery | Source implemented: static capability/engine catalogs now report mounted state and configured readiness as `ready`, `not_ready`, or `unknown`; `/health/ready` uses deployment callbacks. Model/provider and tenant-enabled states are not inferred. | Supply real provider/dependency checks and tenant-specific enablement metadata. Owner: PAMHA platform. | Depends PAM-001, 011. Verify the catalog against actual staging providers and disabled tenants. **Deployment gate remains open.** |
| PAM-005 — Configurable capability execution/routing | Source implemented for startup-configured service prefixes and per-operation execution policy; configuration is immutable for a running process and does not itself enforce every tenant capability profile. | Wire reviewed tenant policy and deployment routing into the factory; define reload behavior if required. Owner: PAMHA platform/security. | Depends PAM-004, 011. Verify enabled/disabled capability and tenant isolation cases. **Tenant-policy integration remains open.** |
| PAM-006 — Standardized validation/serialization | Source implemented for strict JSON parsing, per-operation Draft 2020-12 request schemas, and a common engine response serializer. Other service APIs retain their own schemas/contracts. | Add shared cross-repository fixtures and prevent contract drift for Insights, recommendations, inference and knowledge. Owner: Joint. | Depends PAM-002. Verify valid, invalid, null and unknown-field fixtures in both repositories. **Cross-service contract gate remains open.** |
| PAM-007 — Central error handling | Source implemented for normalized gateway failures, authentication/rate-limit dependency errors, engine timeouts, unavailable engines and safe unexpected-error responses. Service-defined response contracts are preserved. | Reconcile upstream error taxonomies with Peptok without changing existing contracts silently. Owner: Joint. | Depends PAM-002, 006. Verify every status and error mapping across routes. **Cross-service mapping remains open.** |
| PAM-008 — Timeouts/retries/circuit breakers | Source implemented for gateway deadlines, response limits, GET/HEAD-only retries, service breakers, and per-engine operation policies. Synchronous WSGI deadlines are cooperative; hard interruption is deployment-owned. | Configure provider timeouts and WSGI/ingress hard limits; verify half-open recovery and retry exhaustion in staging. Owner: PAMHA platform + Peptok client. | Depends PAM-009. **Production timeout gate remains open.** |
| PAM-009 — Idempotency | Source implemented for opt-in engine operations through `IdempotencyStore`, including key conflict, in-progress, completed replay and TTL behavior. SQLite is local/test-only; production requires a shared encrypted adapter. | Configure the production persistence adapter and enable keys only for reviewed operations. Owner: Joint. | Depends PAM-006, 008. Verify concurrent duplicates and timeout-after-commit in the production adapter. **Production storage gate remains open.** |
| PAM-010 — Structured logging/tracing/observability | Source implemented for redacted JSON request logs, nested trace/span context, bounded metrics and optional authorized Prometheus export. External trace collection, dashboards and SLOs are not included. | Connect deployment telemetry, alerts and agreed SLOs; verify no prompt, subject or token leakage. Owner: Joint Operations. | Depends PAM-001, 008. **Operations gate remains open.** |
| PAM-011 — Configuration and secrets management | Source implemented for validated environment-based runtime settings, a secret-provider protocol, explicit environment-secret adapter and optional deployment-provided secret factory. Secret rotation is provider/deployment-owned. | Configure managed secrets, rotation, least privilege and environment separation. Owner: PAMHA Security/Operations. | Depends PAM-001, 012. Verify missing/invalid configuration fails without exposing values. **Secret lifecycle gate remains open.** |
| PAM-012 — Independent PAMHA deployment | Source implemented: PAMHA Core exposes `pamha_core.wsgi:application` and a deployment-owned app factory; no Peptok runtime import is required. No cloud environment was deployed or verified. | Build and operate PAMHA-owned image, networking, database, scaling, rollback and on-call procedures. Owner: PAMHA Operations. | Depends PAM-001, 011. Verify a clean deployment without Peptok runtime/database, then run authenticated contract tests. **Deployment gate remains open.** |

**Implementation update:** the source implementation and full local test suite pass (652 passed, 4 skipped). This is not deployment evidence; no live deployment, production secret backend, production idempotency adapter, or Peptok staging contract run was verified.

**Serving-layer acceptance:** mark the layer ready only after PAM-001 through PAM-012 each has deployment evidence and the six applicable readiness gates in [05_MODEL_EVALUATION_AND_ACCEPTANCE_FRAMEWORK.md](./05_MODEL_EVALUATION_AND_ACCEPTANCE_FRAMEWORK.md) are passed. A source-level class, route catalog, optional Gunicorn extra, or health-only process is insufficient.

#### Host identity, authorization, consent and lifecycle work (PAM-013–PAM-024)

The following source implementations fill in the host-platform security
contracts. PAMHA verifies host-supplied identity and consent decisions; it does
not own Peptok accounts, permission UX, consent UX, or the host consent
database. Deployment, Peptok adapter, and live integration evidence remain
separate gates.

| ID | Source implementation | Required integration and acceptance evidence |
|---|---|---|
| PAM-013 — Host identity mapping | `identity.py` provides verified-claim-to-`TenantPrincipal` mapping, explicit tenant/scope/role maps, and a host verifier adapter. Existing Cognito validation remains available. | Peptok must supply a verifier for its own issuer/keys and configure claim mappings. Verify invalid issuer/audience/expiry and unknown tenant denial in staging. |
| PAM-014 — Service-to-service authentication | `ServiceTokenAuthenticator` issues and validates issuer/audience-bound HS256 tokens, maximum five-minute lifetime, allowlisted clients/tenants/scopes, and shared revocation checks in production. | Provision/rotate HMAC keys from managed secrets; require TLS/mTLS, deploy shared revocation storage, and test expired, revoked, wrong-audience, wrong-tenant, and excessive-scope tokens. |
| PAM-015 — Tenant isolation | Existing `TenantPrincipal`, tenant authorization, tenant-bound Postgres credentials and RLS remain the enforcement base. New identity mapping fails closed when configured tenant mappings omit a host tenant. | Verify every production database target has tenant RLS and tenant-bound credentials; run cross-tenant API and storage tests. |
| PAM-016 — Pseudonymous subject references | `PseudonymousSubjectMapper` derives tenant- and namespace-scoped HMAC-SHA256 `psn:v1` references without retaining the host identifier. | The host adapter must pseudonymize request subject references consistently, keep the HMAC key in managed secrets, and plan coordinated migration on key rotation. |
| PAM-017 — Capability authorization scopes | Existing engine operations and service APIs enforce declared scopes; `HostIdentityMapper` maps host scopes explicitly and drops unmapped scopes when a mapping is configured. | Publish Peptok-to-PAMHA scope mapping and verify each route's positive and negative authorization cases. |
| PAM-018 — Purpose-bound data access | Engine routes bind purpose to the operation, and existing subject data services check their declared purposes. The host consent contract includes the purpose in every decision lookup. | Reconcile purposes across Peptok data collection, consent UI, and PAMHA service catalog; prove cross-purpose access is denied. |
| PAM-019 — Standard consent verification | `HostConsentVerifier` implements the shared host-authoritative lookup contract; no PAMHA consent store or UX is added. | Implement the Peptok adapter and test unavailable provider, mismatched decision, missing consent, and revocation. |
| PAM-020 — Consent expiry and revocation | Every verifier call checks active status, grant time, mandatory timezone-aware expiry, and revocation; no decision cache can outlive host state. | Verify expiry-boundary and revoke-during-request behavior against the real host provider. |
| PAM-021 — Authorization before processing | The common intelligence API authorizes scope and consent before invoking handlers; existing assessment, score, insights, recommendation and state services retain their own service-level authorization. | Run cross-service authorization tests with real service composition, including non-engine APIs, before release. |
| PAM-022 — Access and processing audit | The intelligence API records authorization outcomes and operation start/completion/failure through `SecurityAuditSink`; PostgreSQL persistence is tenant-scoped and append-only. It omits request text and consent references; hosted subject references must be pseudonymous, and the log sink omits them. | Inject a durable sink in production, apply migration `004_security_audit.sql`, test outage fail-closed behavior, retention/access controls, and audit all separately mounted services. |
| PAM-023 — Deletion and retraction propagation | The durable deletion coordinator persists a tombstone, retries registered targets, and verifies absence. The longitudinal erasure route now requires that coordinator instead of deleting only state locally. Staging/production coordinators must require recommendation, score, longitudinal-state and knowledge targets. Existing state retractions remain event-based. | Register every persistent target and test request idempotency, partial failure/retry, verified absence, tombstone enforcement, and host-triggered erasure/retraction flows. |
| PAM-024 — Host security integration contracts | `HostTokenVerifier`, `HostIdentityMapper`, `HostConsentProvider`, `HostConsentRecord`, service-token policy, audit sink, and deletion coordinator protocols define the adapter boundaries. | Peptok must implement and contract-test adapters; verify no Peptok runtime import or PAMHA-owned host account/consent store is introduced. |

**Implementation update:** PAM-013–PAM-024 now have source-level contracts and
enforcement for the shared intelligence API. Production is intentionally
blocked unless a durable audit sink and coordinated deletion service are
configured. The host token/consent adapters, managed keys, database migration,
all-target registration, and Peptok staging contract tests are not deployment
evidence and remain release gates. Audit logging on separately mounted
non-engine APIs must also be verified before claiming complete platform-wide
audit coverage.

### Phase 2 — Deterministic wellbeing and longitudinal minimum

**Goal:** ship bounded summaries with exact, explainable arithmetic and no free-text inference.

#### Longitudinal ingestion and analysis work (PAM-025–PAM-039)

The source implementation extends the existing provenance-preserving
`StateObservation` model; it does not make PAMHA the host application's
identity, consent, or observation source of truth. Host-specific field and
code mappings must be explicitly configured. The implemented trend and
temporal algorithms are deterministic; protective-factor associations require
reviewed ordinal scales and remain descriptive, not causal.

| ID | Source implementation | Integration and acceptance evidence still required |
|---|---|---|
| PAM-025 — Observation ingestion API | Versioned single-record and bounded batch routes are exposed by `LongitudinalIntelligenceEngine`; batches are limited to 100 and persisted atomically. | Configure Peptok mappings and verify request/response compatibility, duplicate replay, malformed batch rollback and service authentication in staging. |
| PAM-026 — Canonical observation schema | `StateObservation` enforces opaque IDs, coded values, evidence class, purpose, consent reference, provenance and timezone-aware timestamps. | Agree on the shared Peptok vocabulary and maintain contract fixtures in both repositories. |
| PAM-027 — Host data adapters | `MappedHostObservationAdapter` and `ObservationAdapterRegistry` translate only configured structured fields; unmapped codes fail closed and narratives are not persisted. | Supply reviewed Peptok-to-canonical mappings and verify them against real host payloads without copying user content into PAMHA. |
| PAM-028 — Provenance and source attribution | Canonical records retain source reference, source class, method version, record time and recording principal. | Define stable, pseudonymous Peptok source-reference conventions and test traceability to authorized host records. |
| PAM-029 — Classification and metadata | Canonical keys/value codes and `EvidenceClass` distinguish reports, preferences, platform observations, inferences and professional evidence. | Jointly version the controlled vocabularies; reject unsupported codes rather than inferring meaning. |
| PAM-030 — Temporal normalization | Adapters parse offset-bearing ISO 8601 timestamps and normalize observations to UTC; analyses require an explicit IANA timezone. | Test daylight-saving boundaries and confirm Peptok's timestamp semantics, including late-arriving records. |
| PAM-031 — Data quality | Schemas and models validate identity, code shape, evidence class, consent, timestamp order, future time, batch consistency, size and idempotent observation IDs. | Add Peptok contract tests for its complete payload variants and data-quality rejection behavior. |
| PAM-032 — Longitudinal storage | In-memory, local-only SQLite and tenant-RLS PostgreSQL repositories implement atomic batch writes, history, retractions and consent tombstones. | Apply migrations `003_longitudinal_state.sql` and `005_state_consent_revocation.sql`; verify tenant credentials, RLS and concurrent revoke/ingest behavior on staging PostgreSQL. |
| PAM-033 — Historical retrieval | Snapshot reads support `since`, `as_of`, a maximum 5,000-record page, consent filtering and an explicit truncation flag. Engine responses default to a 1,000-record bound. | Agree on pagination/window semantics and verify large-history behavior and client handling of truncation. |
| PAM-034 — State reconstruction | The state model reconstructs history/current values by key and evidence class while respecting cutoffs, expiry and retractions. | Compare reconstructed snapshots with Peptok's authorized source observations and approved correction semantics. |
| PAM-035 — Change and trend detection | Deterministic categorical transitions and configured-scale trends compare daily means across first and last time-window segments; outputs cite source observation IDs. | Review scale semantics and thresholds per observation key; test sparse, missing and contradictory data. No ML or causal claim is made. |
| PAM-036 — Temporal pattern analysis | Deterministic weekday and day-part counts use the caller-supplied timezone and require observations across at least three local dates. | Validate timezone, reporting-frequency bias and whether each product surface may display these summaries. |
| PAM-037 — Protective/contextual associations | Configured paired-key Pearson associations require at least five paired local dates, keep evidence classes separate, and expose scale/causality limitations. | Approve each scale and pair with clinical/privacy owners; verify subgroup and missingness behavior before enabling. No generic protective-factor claim is enabled by default. |
| PAM-038 — Correction, deletion and revocation | Retractions preserve correction history; consent revocation atomically removes scoped observations/retractions, records an actor/tombstone, and blocks re-ingestion. PostgreSQL uses transaction advisory locks plus tenant RLS. | Register the route with Peptok's revocation event, test failure/retry and race behavior against real PostgreSQL, and verify coordinated subject erasure across every persistent target. |
| PAM-039 — Evidence references | Snapshot and analysis results link to authorized observation IDs; analysis references are bounded to 100 and output truncation is explicit. | Verify host-side evidence resolution/authorization and ensure clients do not treat provenance as clinical proof. |

**Implementation update:** PAM-025–PAM-039 have source-level implementations
and focused local tests. No Peptok-specific mappings, production PostgreSQL
migration, staging host-consent callback, cross-repository contract run, or
deployment evidence has been completed. The deterministic analyzer is
configurable and deliberately abstains from ranking unscaled categories or
calling associations causal. The current full local suite reports 641 passed
and 4 skipped; the skipped PostgreSQL integration tests leave the migration
and concurrent database behavior unverified against a live server.

#### Foundation model and governed training infrastructure (PAM-040–PAM-060)

The training stack is configurable and reproducible infrastructure, not a
trained mental-health foundation model. Default model initialization remains
random. PAM-042 now supports warm-starting only from an authenticated,
current-format PAMHA training checkpoint whose dataset and current training
approvals are verified; the checkpoint tokenizer and architecture must match.
Training authorization is rechecked before each step and optimizer update,
including the source dataset of a warm-start checkpoint.

| ID | Source implementation | Remaining acceptance gates |
|---|---|---|
| PAM-040 — Configurable model architecture | `ModelConfig` and `PAMHACore` provide configurable decoder-transformer dimensions, normalization, activation, positional encoding and activation checkpointing. | Validate design and capacity against an approved model objective; random initialization is not trained domain capability. |
| PAM-041 — Model and hyperparameter configuration | `ModelConfig` and `TrainingConfig` validate architecture and training settings; training runs serialize configuration and include it in run identity. | Approve model-size bounds and performance/cost/quality thresholds before an actual run. |
| PAM-042 — Initialization and pretrained checkpoint loading | `load_pretrained_checkpoint` verifies signed checkpoint integrity, architecture, dataset provenance, current training approvals and tokenizer identity; `train(..., pretrained_checkpoint=...)` uses it and records provenance in run identity/manifests. | Only compatible PAMHA signed checkpoints are supported; external weights require a separately approved import and provenance contract. |
| PAM-043 — Tokenizer training/versioning | BPE, Unigram and WordPiece experiments are gated by tokenizer-fitting approvals and produce versioned, checksummed artifacts. | No tokenizer fitting until the source corpus and rights are approved. |
| PAM-044 — Tokenizer/model compatibility | `validate_tokenizer_for_dataset`, training configuration checks and inference manifests/loaders validate tokenizer and model compatibility. | Keep compatibility checks in release CI for every supported tokenizer format. |
| PAM-045 — Dataset registration/versioning | `DatasetRegistry` registers governed sources/documents; prepared datasets have immutable `dataset_identity`, `dataset_version`, signed manifests and checksummed files. | Production storage/retention and an operational catalog across prepared dataset artifacts remain deployment/data-operations responsibilities. |
| PAM-046 — Dataset ingestion | Registry-backed acquisition, document extraction, corpus preparation and versioned prepared-split loading provide ingestion interfaces. | Approve each source and ingestion connector before use; no user journals or private messages enter this pipeline by default. |
| PAM-047 — Provenance and lineage | Prepared records and manifests retain source/document references, permissions, approvals, processing dispositions, lineage and checksums. | Preserve source records and signing keys under approved retention and access controls. |
| PAM-048 — Dataset quality | Preparation includes schema checks, text quality, PII/sensitive-data screening, poisoning review, deduplication, language detection, split isolation and reports. | Thresholds and human-review procedures must be approved for each corpus/task. |
| PAM-049 — Approval and authorization gates | Purpose-specific authority snapshots, license/quality checks, signed manifests and current registry checks fail closed for unapproved data. | Approve intended training purpose, source rights and evaluation split before training. |
| PAM-050 — Training data loading/batching | Document-isolated causal windows, deterministic sampling, batching, workers and gradient accumulation are implemented. | Verify throughput and resource bounds on the selected production hardware. |
| PAM-051 — Reproducible orchestration | Seeded training, run identity, software/config/data/tokenizer manifests, deterministic sampling and resumable scheduler state are implemented. | Record and reproduce an approved production run with pinned environment and data. |
| PAM-052 — Hardware-aware training | Device/precision resolution, memory/resource reporting, activation checkpointing and bounded CUDA OOM microbatch recovery are implemented. | Benchmark on approved hardware; estimates are not a capacity guarantee. |
| PAM-053 — Checkpointing/recovery | Atomic, checksummed, HMAC-signed checkpoints preserve model/optimizer/scheduler/scaler/RNG state; recovery verifies run identity. | Exercise recovery and key rotation in the production artifact store. |
| PAM-054 — Experiment tracking/metrics | Run manifests, JSONL training/validation/checkpoint histories, resource metrics, software versions and recovery events are persisted per run. | Connect retained artifacts to the production experiment-tracking and access-control environment. |
| PAM-055 — Model evaluation | Held-out validation, unseen-corpus evaluation and task-specific evaluation modules exist; the locked test split is encrypted and not used by pretraining. | Approved, human-reviewed evaluation corpora, subgroup analyses and task-specific acceptance thresholds are still required. |
| PAM-056 — Model artifact registry/versioning | Checksummed manifests, artifact storage interfaces and the SQLite model registry track model IDs, versions and artifact metadata. | Configure durable shared production storage and registry persistence. |
| PAM-057 — Promotion/rollback/release controls | Model lifecycle transitions, release verification, activation controls and rollback are implemented. | Demonstrate release/rollback against production deployment and authorized release policy. |
| PAM-058 — Model inference/serving | `ModelLoader`, `ModelManager` and inference APIs load only verified compatible artifacts and support controlled activation. | Configure and load an actually trained, approved model; no model is promoted by this source change. |
| PAM-059 — Model performance monitoring | Inference metrics, health/readiness, runtime benchmarks and resource observations exist. These are operational metrics, not model-quality or drift detection. | Configure production dashboards/alerts and add drift/quality monitoring only with approved, privacy-safe feedback data. |
| PAM-060 — Training authorization/revocation | Training verifies current purpose-specific approvals before steps, before optimizer updates, validation and checkpoint writes; warm-start source approvals are also rechecked. | Validate revocation timing and storage behavior in production; an authorization change occurring during an individual computation is observed at the next gate. |

**Implementation update:** PAM-040–PAM-060 have source-level infrastructure
for the listed stages, with PAM-042 and PAM-060 now closed by signed
checkpoint warm-start and repeated authorization checks. Focused tests cover
compatible warm-starts and denial after approval expires mid-step. No approved
mental-health corpus was used or required. Dataset approval, training,
task-specific evaluation, production persistence, release operation and
deployment evidence remain gates; the randomly initialized default model
must not be represented as a trained mental-health model.

- Resolve the one-window/two-window mismatch. Either provide the minimum consented prior window from Peptok or explicitly build a PAMHA state contract with retention, correction and deletion.
- Keep Peptok as system of record for observations, habits and consent.
- Add only required observation types and provenance; keep messages, social activity and employee behavior excluded.
- Connect habit completion events under an explicit purpose, with timezone, duplicates, corrections and expiry semantics.
- Validate sparse-data abstention, trend threshold, evidence references, versioning and user-facing disclaimers.
- Test consent revocation races, correction/retraction, deletion and no-result behavior.

**Exit:** exact oracle tests pass; both windows are available and authorized; no causal or clinical claims; deletion and revocation tests pass.

### Phase 3 — Resource recommendations, content and social support bridge

**Goal:** return useful catalog references while Peptok retains the source of truth.

- Establish a Peptok-owned versioned wellness/resource/support catalogue contract, eligibility rules and expiry.
- Connect PAMHA recommendation and Social Support outputs to Peptok resource IDs; Peptok resolves and renders the content.
- Add user-selected preferences and purpose checks; preserve deterministic constraints and user control.
- For content tags/search, decide whether application-side taxonomy/filtering is sufficient before considering semantic classification.
- Keep community membership, notifications, moderation decisions, therapist publication and appeals in Peptok.

**Exit:** catalogue references resolve, stale/ineligible resources are excluded, privacy/consent tests pass, and all moderation/enforcement remains human/application-owned.

### Phase 4 — Model/provider selection and governed evaluation

**Goal:** establish evidence before enabling any free-text model capability.

- Choose model/provider and deployment region after privacy/security, rights, retention and cost review.
- Only if internal training is selected: approve sources, finalize tokenizer/training/evaluation splits, fix pipeline/evaluator contract defects, size compute and record reproducible run artifacts.
- Build human-reviewed held-out datasets for each intended label/task; approve annotation, subgroup coverage, thresholds and clinical review.
- Evaluate emotion/reasoning/journaling separately; pin model/tokenizer/prompt versions and calibrate abstention.
- Use shadow or supervised pilots with no autonomous clinical/risk actions.

**Exit:** every intended task independently meets its signed acceptance criteria; no critical safety/privacy defects; model registry, rollback and monitoring are operational.

### Phase 5 — Optional sensitive workflows, each with a separate gate

Potential work is independent and requires additional approval:

- Journal analysis: separate text consent, retention, deletion, user preview and redaction.
- PeptokAI conversational orchestration: register `PeptokAiModule` only after a real safety provider, approved model, grounding, prompt injection, refusal and escalation checks.
- Assessment scoring: instrument licensing, versioning and exact-reference validation.
- Clinical review: qualified human reviewer and auditable workflow.
- Risk/crisis: independently validated external assessor plus staffed host response, acknowledgement, jurisdictional guidance and outage procedures. PAMHA's current engine is a relay, not a detector.
- Public content moderation aid: human-in-the-loop, per-category evaluation and appeal. Keep private-message processing out of scope unless separately approved.
- Therapist intelligence: define role, workflow, professional accountability and client consent before implementation.

**Exit:** relevant expert owners sign off; end-to-end operational simulation passes; claims and user experience are bounded to validated role.

### Phase 6 — Enterprise and broad production operation

**Goal:** expand only after individual service behavior and privacy controls are proven.

- Define enterprise purpose, authorization, minimum cohort, complementary-cell suppression, repeated-query budget, membership changes and disclosure policy.
- Run privacy attack/differencing tests; ban individual employee/client scoring and employment/eligibility decisions.
- Establish workload SLOs, capacity, incident response, deletion SLAs, provider change review and recurring audits.
- Monitor only approved aggregate signals; re-evaluate every material model/provider/data/schema change.

**Exit:** privacy/security/clinical/product/operations approval, no unresolved high-severity issues, tested rollback and ongoing monitoring ownership.

## Work packages and dependencies

| ID | Work package / owner | Depends on | Priority | Exit evidence |
|---|---|---|---|---|
| R0-01 | Founder scope, product claims and 500M/provider decision — founders/product | — | P0 | Signed decision record; unresolved choices explicitly block only affected work. |
| R0-02 | Data-rights and candidate disposition — data/privacy/legal/clinical | R0-01 for intended use | P0 for training | Registry has auditable per-source/per-document decision; no unresolved candidate is training-eligible. |
| R0-03 | Capability ownership and data boundary — product/architecture | R0-01 | P0 | Peptok/PAMHA/provider responsibility matrix accepted. |
| R1-01 | Shared API, identity, tenant and consent contract — joint | R0-03 | P0 | Versioned schemas and negative tests published. |
| R1-02 | PAMHA deployment and secrets/observability — PAMHA platform | R1-01 | P0 | Live authenticated readiness/contract check with no secrets or payloads in logs. |
| R1-03 | Peptok client contract hardening — Peptok API | R1-01 | P0 | Cross-repository contract tests for current endpoints and failure modes. |
| R1-04 | Erasure and revocation lifecycle — joint | R1-01, R1-02 | P0 | Retryable, idempotent terminal erasure receipt and revocation race tests. |
| R2-01 | Insights observation-window correction — joint | R1-01, R1-03 | P1 | Valid, authorized comparison data and coverage tests; no fabricated trend. |
| R2-02 | Habit event adapter — Peptok source + PAMHA analytics | R1-01, R1-03, R2-01 | P1 | Exact completion summaries and correction/deletion replay. |
| R2-03 | Longitudinal state governance — joint | R1-01, R1-04, R2-01 | P1 | Retention, correction, retraction, consent and tenant tests pass. |
| R3-01 | Peptok-owned catalog contract — Peptok content owner | R0-03 | P1 | Versioned, licensed catalog and identifiers available to adapter. |
| R3-02 | Recommendation/resource adapter — joint | R1-01, R1-04, R3-01 | P1 | Refs resolve; hard eligibility/consent checks pass. |
| R3-03 | Social-support catalogue bridge — joint | R1-01, R3-01 | P2 | Eligible references only; no PAMHA group lifecycle or membership authority. |
| R4-01 | Model/provider decision and vendor review — founders/security/privacy | R0-01, R0-02 | P2 | Approved strategy, terms, region, retention and risk assessment. |
| R4-02 | Training/evaluation pipeline and data approval — PAMHA data/model | R0-02, R4-01 | P2, conditional | Reproducible pipeline, approved splits, evaluation and trained checkpoint. |
| R4-03 | Domain benchmark and clinical/safety acceptance — evaluation owners | R4-01; R4-02 if internal model | P2 | Signed task-specific thresholds/results and subgroup review. |
| R5-01 | Journal/emotion/reasoning endpoints — PAMHA + Peptok | R1-01, R1-04, R4-03 | P3 | Separate purpose, bounded schema, abstention and independent evaluation. |
| R5-02 | PeptokAI orchestration and safety provider — joint | R1-02, R4-01, R4-03 | P3 | Root module registration only after full gated E2/E3 evidence. |
| R5-03 | Clinical/assessment/risk workflows — joint + qualified specialists | R0-01, R1-01, R4-03 | P3 | Instrument/provider-specific validation and staffed operational sign-off. |
| R5-04 | Public moderation assistance — Peptok moderation owner | R1-01, R4-03 | P3 | Human review/appeals, category thresholds and no automated enforcement. |
| R6-01 | Enterprise aggregate privacy — joint/privacy owner | R1-01, R2-03, R4-03 | P3 | Differencing/privacy tests, cohort and query policy signed. |
| R6-02 | Production SLOs, incident and change governance — joint operations | R1-02 plus relevant capability exit | P0 before GA | On-call ownership, runbooks, rollback, dashboards and drills. |

## Roadmap stop conditions

- Stop candidate training if permission, provenance, source withdrawal, privacy, evaluation or tokenizer provenance is unresolved.
- Stop any capability if its provider, model or catalogue is unavailable; return explicit unavailability.
- Stop journal/conversation/risk/clinical/enterprise work if intended use, accountability or purpose consent remains ambiguous.
- Stop production launch on any consent bypass, cross-tenant exposure, unhandled deletion, critical unsafe output or missing rollback.

## Phase 3 — Intelligence capability implementation (PAM-061–PAM-146)

The source tree already contains substantial deterministic insight, recommendation,
knowledge, longitudinal, safety-boundary, and evaluation code. Source presence is
not equivalent to a configured provider, approved model, validated instrument,
Peptok adapter, or production deployment. The following status is deliberately
split between code that can run locally and acceptance gates owned by Peptok,
qualified reviewers, external providers, or operations.

**Status key:** `Implemented` means the bounded source behavior and local tests
exist; `Partial` means the contract or reference implementation exists but a
specific integration, governance control, or capability is missing; `Blocked`
means the requested capability must not be enabled without an external approval
or provider. These are source-readiness statuses, not deployment sign-off.

### Core intelligence and assessment (PAM-061–PAM-080)

| ID | Source state | Remaining acceptance gate |
|---|---|---|
| PAM-061 | Implemented — structured evidence-aware Insights reports. | Peptok schema fixtures and staging contract test. |
| PAM-062 | Partial — emotion engine and central-inference provider adapter exist. | Configure a tenant-authorized, pinned model and complete domain-specific evaluation. |
| PAM-063 | Partial — reasoning contract and central-inference provider exist. | Configure approved inference and validate abstention, uncertainty, and safety behavior. |
| PAM-064 | Implemented — deterministic structured behavioral trends and temporal summaries. | Agree on authorized observation mappings and validate sparse-data behavior with Peptok fixtures. |
| PAM-065 | Implemented — habit completion summaries are deterministic and consent-gated. | Connect the host habit-history adapter; test correction and deletion propagation. |
| PAM-066 | Implemented — sleep indicators can use the deterministic trend pipeline. | Peptok must provide appropriately consented, normalized observations; no sleep diagnosis is implied. |
| PAM-067 | Partial — journaling provider interface and optional model adapter exist. | Configure an approved model, source-history adapter, consent, and independently reviewed evaluation. |
| PAM-068 | Implemented — longitudinal observations, reconstruction, retraction, and deterministic trend APIs exist. | Deploy tenant-isolated storage and run Peptok mapping, retention, and revocation tests. |
| PAM-069 | Implemented — context and provenance can be included in structured insights. | Confirm each host-supplied context field and purpose with Peptok. |
| PAM-070 | Implemented — engine and insight responses support evidence references. | Host references must resolve only through authorized Peptok APIs. |
| PAM-071 | Implemented — uncertainty, confidence basis, and limitations are represented. | Model-backed values remain uncalibrated until provider-specific evaluation passes. |
| PAM-072 | Implemented — versioned engine and service schemas are available. | Maintain joint consumer-driven contract fixtures for every mounted service. |
| PAM-073 | Implemented — versioned structured assessment request and tenant authorization contracts exist; instrument identifiers are optional additive v1 fields. | Configure an approved processor and connect host instrument identifiers. |
| PAM-074 | Partial — generic processor boundary and deterministic configurable scoring exist; no approved instrument ships with PAMHA. | Do not treat the separate provisional wellbeing score as a validated assessment. |
| PAM-075 | Partial — immutable instrument definitions and configurable weighted scoring rules are implemented; no third-party items or production rules are bundled. | Supply rights-cleared, instrument-specific rules and verify their approval references for each tenant. |
| PAM-076 | Partial — the registry keys instruments by exact version and scoring-rule version; registry persistence and administrative lifecycle are deployment-owned. | Configure authoritative version storage, retirement, change control, and audit history. |
| PAM-077 | Partial — answer ranges, reverse scoring, minimum completion, and non-diagnostic outputs are enforced. | Clinical scoring boundaries and interpretation require instrument-specific validation and sign-off. |
| PAM-078 | Partial — consent-gated score history and comparison exist. | Assessment processor outputs have no common persisted history; define this only with an approved instrument. |
| PAM-079 | Partial — instrument definitions require a psychometric evaluation reference and consult a live approval verifier. | Psychometricians must define evaluation methods, populations, thresholds, and approval evidence; no evaluation methodology is prescribed by this code. |
| PAM-080 | Partial — approved definitions require clinical approval metadata and fail closed unless current approval is verified. | Establish the accountable clinical governance workflow and durable approval registry; no instrument can be enabled by metadata alone. |

### Recommendations, knowledge, and social support (PAM-081–PAM-105)

| ID | Source state | Remaining acceptance gate |
|---|---|---|
| PAM-081 | Implemented — recommendation orchestration, context, candidates, safety filtering, and ranking exist. | Configure production storage, policy, and trusted providers. |
| PAM-082 | Implemented — typed context ingestion supports provenance, age, goals, needs, and preferences. | Peptok supplies consented, pseudonymous structured facts; no private-message ingestion. |
| PAM-083 | Partial — catalog service boundary and reference implementation exist. | Implement and contract-test the Peptok catalog adapter. |
| PAM-084 | Partial — professional discovery/verification contracts exist. | Configure the host-owned professional catalogue and verify the external verification source. |
| PAM-085 | Implemented — eligibility and consent filters run before candidate ranking. | Verify policy parity against Peptok's authoritative eligibility rules. |
| PAM-086 | Implemented — trusted safety directives can restrict or withhold recommendations. | Configure a current external assessor; retain fail-closed behavior on outage. |
| PAM-087 | Implemented — approved contextual facts and preferences affect ranking. | Provider-specific bias and relevance evaluation remains open. |
| PAM-088 | Implemented — reasons, provenance, and evidence references are returned. | Validate that linked host resources resolve and are displayable by the caller. |
| PAM-089 | Implemented — feedback contracts and tenant-scoped persistence exist. | Peptok must connect feedback and honor deletion/revocation. |
| PAM-090 | Partial — recommendation event evaluation and aggregate reports exist. | Complete online monitoring, relevance thresholds, and production alerting. |
| PAM-091 | Implemented — governed knowledge source/document ingestion and review workflow exist. | Production corpus population requires rights, clinical review, and release approval. |
| PAM-092 | Implemented — knowledge sources are registered with tenant scope and status. | Establish accountable source owners and scheduled review. |
| PAM-093 | Implemented — licensing, permissions, and source approval metadata are enforced. | Legal review must approve each production source and downstream use. |
| PAM-094 | Implemented — keyword retrieval and optional embedding retrieval are available. | Configure the approved embedding provider and production index/storage. |
| PAM-095 | Implemented — retrieval and generated answers return source/chunk citations. | Test citation fidelity against an approved corpus before release. |
| PAM-096 | Implemented — source and item versions are retained and checked at retrieval. | Define production retention and migration policy. |
| PAM-097 | Implemented — review, suspension, and revocation prevent stale items from retrieval. | Exercise withdrawal against all production replicas and caches. |
| PAM-098 | Partial — retrieval telemetry and tests exist; no governed relevance benchmark pipeline is complete. | Define a reviewed, rights-cleared evaluation set and release thresholds. |
| PAM-099 | Implemented — authenticated knowledge search and optional grounded-answer APIs exist. | Deploy reviewed sources and configured safety/generation providers. |
| PAM-100 | Partial — social-support engine emits eligible host resource references. | Configure a host group catalogue and evaluate matching outcomes. |
| PAM-101 | Partial — catalog protocol exists; no Peptok-specific production adapter is included. | Peptok owns and supplies the adapter, groups, membership, and lifecycle. |
| PAM-102 | Implemented — support-group eligibility is filtered by the host catalog and recommendation rules. | Verify age, geography, moderation, and suitability rules with Peptok. |
| PAM-103 | Implemented — moderated/safety-assessed group metadata can constrain eligibility. | Peptok owns moderation and safeguarding decisions; verify their freshness. |
| PAM-104 | Implemented — contextual resource candidates can include support groups. | Require consent and fail closed when catalogue safety metadata is stale or absent. |
| PAM-105 | Partial — recommendation evaluation exists but no support-matching-specific benchmark is defined. | Agree on safe, non-identifying success measures with the host and safeguarding owners. |

### Safety, conversation, enterprise, and platform integration (PAM-106–PAM-134)

| ID | Source state | Remaining acceptance gate |
|---|---|---|
| PAM-106 | Implemented — risk and safety request/decision contracts are defined. | Keep these contracts distinct from a detector or emergency service. |
| PAM-107 | Partial — external assessor store/provider boundary exists; no assessor is bundled. | Integrate and validate a qualified external assessor for the intended jurisdiction/use. |
| PAM-108 | Implemented — current decisions can be withheld or routed through a host escalation boundary. | Host must own escalation routing and verify receipt-to-human-response operations. |
| PAM-109 | Partial — clinical review provider contract exists; no concrete clinical system is bundled. | Integrate an authorized provider and validate role, consent, and evidence controls. |
| PAM-110 | Partial — review artifacts require human review; the staffed approval workflow is external. | Configure host workflow, reviewer identity, audit, and response SLAs. |
| PAM-111 | Implemented — unavailable/withheld status and uncertainty are explicit. | Test all provider outage, stale decision, and malformed response paths in deployment. |
| PAM-112 | Implemented — recommendation and group matching can be restricted by safety directives. | Verify safety provider health and fail-closed behavior in staging. |
| PAM-113 | Partial — shared intelligence authorization/processing audit exists, not a dedicated safety-event workflow. | Configure durable audit storage and agree on safety event retention/access. |
| PAM-114 | Implemented — risk, clinical, recommendation, knowledge, and social routes withhold on missing critical dependencies. | Verify gateway, provider, and host-router outages end-to-end. |
| PAM-115 | Partial — shared operation orchestration and stateless RAG conversation flow exist; there is no general dialog planner. | Keep routing explicit; add only reviewed capability workflows. |
| PAM-116 | Partial — conversation currently routes to guarded knowledge answering, not arbitrary capability inference. | Peptok selects an approved capability; do not infer intent or call other services implicitly. |
| PAM-117 | Implemented — conversation processing is stateless, bounded, purpose-consent-verified, and passes trusted context to generation. | Deploy a host-authoritative consent verifier and verify no prompt/context logging. |
| PAM-118 | Implemented — knowledge RAG requires retrieved citations for generated answers. | Validate grounding and citation fidelity for the configured provider and corpus. |
| PAM-119 | Partial — safety gate and host escalation contracts exist; neither is a PAMHA-operated crisis service. | Integrate the assessor, router, local response content, and staffed operational workflow. |
| PAM-120 | Implemented — no conversation session or history is persisted by the API; caller supplies bounded history. | Peptok owns any session state, retention, deletion, and transcript controls. |
| PAM-121 | Blocked in this repository — Peptok's application/API module is not a PAMHA runtime dependency. | Peptok must integrate its client against PAMHA v1 contracts in its own repository. |
| PAM-122 | Partial — pinned model bindings and central inference adapters exist. | Configure approved model artifacts/providers, availability checks, and tenant policy. |
| PAM-123 | Implemented — a bounded concrete cohort aggregation provider now calculates approved metrics from a trusted source. | Deploy a tenant-isolated host contribution source; it is not included in PAMHA. |
| PAM-124 | Partial — complete-cohort aggregation, metric allowlists, range bounds, and no subject output are implemented. | Privacy review must assess repeated releases and re-identification; differential privacy is not claimed. |
| PAM-125 | Implemented — minimum cohort sizes are configurable and validated. | Choose and approve a threshold for each metric/use case. |
| PAM-126 | Implemented — undersized cohorts return no releasable count or metrics. | Add privacy review for combinations and repeated-query risks. |
| PAM-127 | Partial — tenant identity is checked at the engine/provider boundary. | Host data source must enforce tenant RLS and negative cross-tenant integration tests. |
| PAM-128 | Implemented — enterprise output contains aggregate numeric metrics only. | Keep employee-level records, subjects, and drill-downs outside the enterprise response/API. |
| PAM-129 | Implemented — identity/tenant and adapter configuration are platform-neutral contracts. | Each platform supplies and reviews its mapping and lifecycle adapter. |
| PAM-130 | Partial — versioned OpenAPI and capability catalogs are packaged. | Publish maintained external integration documentation and consumer-version policy. |
| PAM-131 | Implemented — host observation, consent, catalogue, safety, and enterprise source boundaries are injectable. | Implement and test each platform-specific adapter outside the shared core. |
| PAM-132 | Implemented — tenant-scoped capability configuration contracts exist. | Provision reviewed per-tenant settings and prove isolation in the deployment. |
| PAM-133 | Partial — rate limiting, service metrics, readiness, and API controls exist. | Set production quotas, SLOs, alert thresholds, and on-call response. |
| PAM-134 | Blocked pending host environment — no Peptok runtime or credentials are imported here. | Run authenticated third-party contract tests in a Peptok staging environment. |

### Test, release, and operational acceptance (PAM-135–PAM-146)

| ID | Source state | Remaining acceptance gate |
|---|---|---|
| PAM-135 | Implemented — focused unit tests cover major engines and services. | Maintain tests for each new provider/configuration branch. |
| PAM-136 | Implemented — JSON/OpenAPI schemas and route contract tests exist. | Keep Peptok consumer fixtures in CI. |
| PAM-137 | Blocked pending Peptok staging — no cross-repository authenticated run is evidenced. | Execute and retain Peptok-to-PAMHA contract test results. |
| PAM-138 | Partial — tenant-boundary tests and PostgreSQL RLS support exist. | Execute full cross-tenant tests against production-equivalent roles/storage. |
| PAM-139 | Implemented — consent, expiry, revocation, and failure paths have focused tests. | Verify live host-authoritative consent and revoke-during-request behavior. |
| PAM-140 | Partial — model/training evaluation infrastructure exists, but no approved mental-health model has passed evaluation. | Require an approved model, dataset, thresholds, subgroup analysis, and sign-off. |
| PAM-141 | Implemented — safety and provider-unavailable paths have focused tests. | Add host escalation drills and clinical/safety review before launch. |
| PAM-142 | Partial — component integrations are tested; a complete Peptok-to-provider-to-deletion workflow is not. | Add staging E2E tests covering authorization, output, audit, revocation, and erasure. |
| PAM-143 | Partial — inference/training benchmarks exist; serving API load tests do not. | Add deployment-specific latency, throughput, saturation, and recovery tests. |
| PAM-144 | Implemented — the repository test suite is the regression baseline. | Gate release on complete CI and reviewed model/API change reports. |
| PAM-145 | Implemented — liveness/readiness routes and dependency callbacks exist. | Configure real production checks and verify rollout/rollback behavior. |
| PAM-146 | Partial — structured metrics and Prometheus exposition exist; alert rules and incident operations do not. | Configure dashboards, alerting, SLOs, runbooks, and on-call ownership. |

### Current implementation delta and release decision

Source-level changes in the current worktree include:

- Knowledge answer, conversation, and engine entry points now share live host
  verification of `pamha.knowledge.answer` consent before RAG processing.
  Escalation responses expose dispatch and human-acknowledgement state
  separately, with scoped status, retry, and acknowledgement operations
  delegated to a host-owned workflow. That durable workflow is not shipped in
  this repository and remains a deployment dependency.
- `PrivacyPreservingEnterpriseAggregateProvider` performs deterministic
  aggregation over an injected host-owned source. It enforces approved metric
  ranges, tenant consistency, unique subjects, complete same-cohort coverage,
  cohort-size bounds, and minimum-size suppression. It does not persist
  contributions, provide differential privacy, or establish that a host source
  is itself safe.
- Production platform composition now requires the `/v1/scores` service. Score
  responses and the SDK explicitly carry `not_clinically_validated` status and
  non-diagnostic limitations; callers cannot construct a validated claim from
  the provisional result contract.
- Versioned assessment instrument definitions, configurable deterministic
  scoring rules, minimum-completion handling, and tenant-scoped live approval
  verification are available through `assessment_instruments.py`. Optional
  instrument identifiers flow through the v1 assessment API and SDK. No
  production instrument is bundled, and scoring returns no clinical
  interpretation; an unavailable or unapproved instrument fails closed.

The local changes do **not** make PAMHA fully integrated or production-ready for
PAM-061–PAM-146. A Peptok staging run, approved knowledge corpus, trained or
approved inference model, validated assessment instruments, external clinical
and risk providers, host-owned data/catalogue adapters, serving load tests, and
production alerting remain release gates. Do not mark the full capability set
complete until these gates have evidence.
