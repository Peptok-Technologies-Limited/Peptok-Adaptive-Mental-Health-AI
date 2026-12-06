# PAMHA Repository Code-Only Prototype and Hardening Audit

**Audit date:** 2026-12-06

**Repository:** `Peptok-Technologies-Limited/Peptok-Adaptive-Mental-Health-AI`

**Baseline:** `feature/pamha-knowledge-system` at `d28f5b4`, plus the current
working-tree changes. The model-release-verifier environment factory is present
in the working tree; no production verifier implementation is present in
`src/`.

## Executive summary

PAMHA has substantial, testable engineering foundations: governed data
preparation, a general causal-language-model trainer, model/checkpoint
qualification primitives, versioned APIs, tenant and consent contracts,
provider boundaries for the ten engines, database migrations, CI security
scans, and local reference services. The repository also contains substantial
prototype implementations for Knowledge, Recommendations, Score, Insights,
and longitudinal state.

The next code work should focus on **making the existing boundaries enforce
their contracts consistently**, implementing the missing domain-training and
evaluation workflows, and supplying production-grade shared adapters and
assembly. The audit found three P0 Knowledge issues. The safety-assessment contract
finding has since been remediated in the current working tree; the remaining
highest-priority code risks are:

1. The standalone Knowledge answer route does not share the conversation
   route's consent and escalation workflow.
2. Knowledge erasure can remove database evidence, fail to unlink a raw file,
   and still appear complete to the cross-service deletion verifier.

Several provider-specific deployment integrations and live deployment
controls remain deployment-owned; the repository now includes a first-party
composition boundary but does not ship every production service adapter.

This report is about **code-addressable work**. No amount of additional code
alone can establish that a model is trained, clinically safe, effective, or
appropriate for real users. Rights-cleared data, qualified independent review,
human operations, and deployment evidence remain external requirements.

## Scope and limits

This repository-wide static audit used the capability report and existing
focused Knowledge, Recommendations, ten-engine, Docker, and test reports, then
rechecked the current implementation paths cited below. The workspace contains
163 package Python files, 81 Python test files, two GitHub Actions workflows,
Docker/Compose configuration, and an AWS Terraform foundation. This was not a
line-by-line review of every file, a security penetration test, or a live
deployment assessment.

The previous full-suite report records 705 passed and 2 CUDA-dependent tests
skipped; it was not rerun for this audit. The current working-tree inference
verifier change was separately validated with 9 focused tests and Ruff. The
Knowledge safety-contract remediation was validated with 48 Knowledge and
intelligence-inference tests, Ruff, and `git diff --check`. Passing synthetic
tests do not verify external providers, production behavior, or clinical
performance.

## Existing code that should be extended, not rebuilt

- The general pretraining workflow already checks prepared-data approvals,
  dataset identity, tokenizer metadata, source provenance, and checkpoint
  integrity.
- Engine and service boundaries commonly require authenticated tenant context,
  explicit scopes, consent references, bounded request schemas, and
  fail-closed missing-provider behavior.
- Recommendation production assembly requires PostgreSQL, a deployment-wide
  limiter, coordinated deletion, and key provider dependencies.
- Differentially private enterprise aggregation now has a tenant-isolated
  PostgreSQL budget ledger; production assembly, migration execution, backup
  operations, and post-restore release reconciliation remain deployment work.
- Cross-service deletion already has durable request/tombstone concepts and
  retry/receipt handling; the Knowledge filesystem target still needs to
  report and verify its own partial failures.
- The inference service now has a trusted factory-loading contract for
  `PAMHA_MODEL_RELEASE_VERIFIER_FACTORY`; the repository still supplies neither
  a production verifier nor a trained active model.

## Prioritized code-only backlog

### P0 — Make Knowledge safety-provider results fail closed — RESOLVED IN WORKTREE

**Finding:** `SafetyAssessment` previously had type annotations but no runtime
validation. `KnowledgeRAG.answer()` checked the result's class, then branched
on its flags using truthiness; a non-empty string in `allowed` could be treated
as an allow decision.

**Remediation:** `SafetyAssessment` now validates strict boolean flags,
identifier-shaped reason codes, opaque decision references, and escalation
consistency both at construction and when each provider result enters RAG.
Malformed results and provider contract/connection/time-out failures are logged
without query text and produce `safety_unavailable` before retrieval or
generation. The standalone answer API now returns HTTP 503 for that status.

**Validation:** Regression tests inject string/`None` flags, invalid escalation
references, invalid runtime-mutated assessments, and a timed-out provider;
they verify no answer is generated. The API test verifies HTTP 503.

Evidence: [SafetyAssessment validation](./src/pamha_core/knowledge/rag.py#L16),
[RAG result handling](./src/pamha_core/knowledge/rag.py#L130),
[API unavailable response](./src/pamha_core/knowledge/api.py#L146),
[regression tests](./tests/test_knowledge_repository.py#L548).

### P0 — Unify Knowledge answer consent and escalation behavior

**Current state:** `/v1/knowledge/conversations` requires purpose-specific
consent and routes `escalation_required` through a handoff helper. The separate
`/v1/knowledge/answer` path checks scopes, but does not verify subject consent
or dispatch an escalation; it returns an `escalation_required` flag. The
Knowledge engine adapter maps blocked/escalated results to `WITHHELD` without
preserving dispatch or acknowledgement state.

**Code work:** Put answer processing behind one orchestration path that applies
the same consent, safety, and dispatch rules for every user-originated entry
point. Return dispatch state and acknowledgement state separately; persist
provider receipts and retries. Do not equate an escalation decision or router
receipt with human contact.

**Done when:** API and engine tests prove identical consent and escalation
semantics across answer, conversation, and engine calls, including unavailable
router, dispatch failure, retry, and acknowledgement cases.

**Implementation status:** The working tree now routes API answer, conversation,
and engine calls through shared consent and escalation orchestration. Dispatch
and acknowledgement are separate fields; scoped status, retry, and acknowledgement
operations are proxied to a host-owned router. The repository does not ship that
durable host adapter, so provider receipt persistence, retries, and verified
human acknowledgement remain deployment dependencies and this gap is not
considered production-resolved.

Evidence: [knowledge API answer route](./src/pamha_core/knowledge/api.py#L152),
[conversation route](./src/pamha_core/knowledge/api.py#L198),
[shared orchestration](./src/pamha_core/knowledge/orchestration.py#L121),
[Knowledge engine adapter](./src/pamha_core/intelligence/engines/knowledge.py#L111).

### P0 — Make Knowledge raw-file erasure observable and retryable

**Current state:** Previously, `KnowledgeRepository.delete_subject()` removed
database records before unlinking raw files, suppressed unlink errors, and
returned an ambiguous count. `contains_subject()` checked only database audit
events, so a remaining raw file could evade the coordinator's absence check.

**Code work:** Persist a per-file deletion receipt/outbox before deleting its
database reference. Make unlink failures visible in the deletion outcome and
retry them idempotently. Verify filesystem absence as well as database state,
and align deletion counts with a documented definition.

**Done when:** A test forces unlink failure, confirms erasure remains partial
and retryable, then confirms a later retry removes the file and only then
reports completion.

**Implementation status:** The working tree adds a version-2 per-file deletion
outbox in the same transaction that removes Knowledge database references.
Failed or unsafe unlinks remain pending and raise an explicit partial-erasure
error; repeating deletion retries those receipts. `contains_subject()` includes
pending receipts and verifies the filesystem path for completed receipts. The
API reports `status`, deleted database-row count, and pending raw-file count.
The count is the primary rows deleted from Knowledge audit, processing,
document, item, content, and chunk tables during that call; it excludes raw
files, outbox receipts, and FTS index rows. The cross-service adapter preserves
that count while letting the coordinator verify that pending files remain.

Evidence: [subject-presence check](./src/pamha_core/knowledge/repository.py#L302),
[Knowledge deletion](./src/pamha_core/knowledge/repository.py#L325),
[cross-service deletion adapter](./src/pamha_core/data/deletion.py#L103),
[failure-and-retry tests](./tests/test_knowledge_repository.py#L446),
[API partial-erasure response](./src/pamha_core/knowledge/api.py#L273).

### P1 — Implement domain adaptation, supervised fine-tuning, and alignment

**Code status: Implemented; data and capability qualification remain open.**
Added purpose-approved DAPT, prompt-masked SFT, and DPO-style preference
training. The shared stage runner verifies signed prepared data and
purpose-specific approval snapshots, enforces train-split membership and
tokenizer identity, chains authenticated checkpoints, and resumes optimizer
and RNG state. Checkpoints retain parent-checkpoint and approved-dataset
provenance.

The prepared-data pipeline does not yet create or adjudicate stage-specific
prompt/response or preference examples. Those records must be included in the
signed manifest file inventory and carry source-document and training-split
provenance. Passing synthetic tests validates mechanics only; it is not model
quality, clinical safety, or launch evidence.

Evidence: [DAPT objective and entry point](./src/pamha_core/training/domain_adaptation/__init__.py#L16),
[SFT dataset and objective](./src/pamha_core/training/fine_tuning/__init__.py#L17),
[preference dataset and DPO objective](./src/pamha_core/alignment/__init__.py#L20),
[shared approval/checkpoint runner](./src/pamha_core/training/stages.py#L305),
[stage-chain and resume regression test](./tests/test_training_stages.py#L230),
[purpose-specific approval registry](./src/pamha_core/data/registry/__init__.py#L73).

### P1 — Turn evaluation primitives into an auditable candidate pipeline

**Code status: Candidate pipeline mechanics implemented; evaluation evidence
and external governance remain open.** Candidate runs bind an authenticated
checkpoint digest, canonical generation-settings digest, locked manifest
digest/version, evaluator version, and executor version. Outputs are persisted
by case digest, with a separate reviewer packet that omits model identity.
Safety decisions must reference the exact response digest, include at least
two independently attested, blinded reviewer decisions, and require a
separate blinded adjudicator for disagreement. Overall and
language/population-stratum false-negative rates
include Wilson confidence intervals; minimum coverage and stratum-specific
thresholds independently block a global-average pass. Mental-health,
safety, and model-qualification reports are combined only when candidate
identities and exact candidate run IDs match. The aggregate can report
technical gates passed pending committee review, but cannot approve release
or certify clinical safety.

The harness does not authenticate reviewer credentials or independence, and
the repository still has no independently adjudicated real evaluation set,
candidate model evidence, or clinical certification. Raw candidate outputs
and reviewer packets contain sensitive text and require controlled storage.

Evidence: [candidate runner](./src/pamha_core/evaluation/candidate.py#L272),
[persisted-run verification](./src/pamha_core/evaluation/candidate.py#L154),
[candidate safety adjudication](./src/pamha_core/evaluation/candidate.py#L442),
[non-approving aggregate report](./src/pamha_core/evaluation/candidate.py#L582),
[subgroup rates and confidence bounds](./src/pamha_core/evaluation/safety/__init__.py#L36),
[candidate identity in qualification](./src/pamha_core/training/qualification.py#L122),
[candidate pipeline regression tests](./tests/test_candidate_evaluation.py#L104).

### P1 — Enforce timeouts at provider boundaries

**Code status: Request-path timeout propagation is implemented; hard
termination of arbitrary synchronous handlers remains deployment-owned.**
Platform and intelligence orchestration share the earliest monotonic deadline.
The PAMHA and recommendations HTTP clients bound socket calls and GET retries
by the remaining total budget; Cognito JWKS requests temporarily use the
remaining timeout; PostgreSQL pool checkout and active statements are bounded
by remaining time. SQLite lock waits use the same budget, and long-running
statements are interrupted when it expires. An overrun is counted by the
circuit breaker and mapped to a timeout response. Unsafe methods are not
automatically retried.

The synchronous WSGI boundary still cannot stop an arbitrary blocked Python
callback. Provider calls without a cancellable client-level timeout can occupy
a worker until the WSGI server or ingress applies its hard worker limit.
Connect/read phases use the client library's socket timeout where that library
does not expose separate controls. External secret-provider clients must also
be constructed with bounded SDK connect/read timeouts.

Evidence: [request deadline helpers](./src/pamha_core/timeouts.py#L11),
[operation orchestrator](./src/pamha_core/intelligence/orchestration.py#L100),
[platform request orchestrator](./src/pamha_core/platform_runtime.py#L147),
[PostgreSQL adapter](./src/pamha_core/data/postgres.py#L126),
[Cognito JWKS adapter](./src/pamha_core/auth/cognito.py#L307),
[recommendations HTTP client](./src/pamha_core/recommendations/sdk.py#L340),
[SQLite adapters](./src/pamha_core/timeouts.py#L47),
[platform timeout tests](./tests/test_platform_runtime.py),
[recommendations SDK tests](./tests/test_recommendation_sdk.py).

### P1 — Supply a deployment-wide tenant rate limiter — CODE AND COMPOSITION IMPLEMENTED

**Code status:** `PostgresTenantRateLimiter` now uses a tenant-scoped
PostgreSQL event ledger and transaction advisory locks for atomic sliding
windows, with a default of 120 requests per 60 seconds. Tenant IDs are stored
exactly and protected by forced row-level security; hashed advisory-lock keys
can at most serialize unrelated tenants and never merge their budgets. All
protected API factories accept the shared limiter and fail closed with 503
when its decision cannot be verified. Staging and production startup reject a
missing or non-distributed limiter. `create_pamha_platform_wsgi_app` now
accepts factories for every independently mounted protected API and supplies
each factory the same limiter instance it gives Intelligence. Staging and
production reject prebuilt mounted applications, since their limiter wiring
cannot be verified at the composition boundary. Factory output and service
IDs are checked before mounting.

The PostgreSQL migration and multi-process integration test are present, but
the integration suite requires `PAMHA_TEST_POSTGRES_DSN` and has not been run
in this environment. A deployment must apply migration
`007_tenant_rate_limit` with the restricted migration identity before startup
and construct the limiter with the tenant-bound PostgreSQL adapter. Real
cross-process enforcement and database role/RLS setup still require a
PostgreSQL-backed staging run. The in-process limiter remains for
development/testing only.

Evidence: [local and shared limiter contracts](./src/pamha_core/rate_limit.py),
[PostgreSQL adapter](./src/pamha_core/data/rate_limit.py),
[tenant-isolated ledger migration](./src/pamha_core/data/migrations/postgresql/007_tenant_rate_limit.sql),
[factory-based platform composition](./src/pamha_core/intelligence/runtime.py),
[deployment wiring contract](./docs/platform-runtime.md#shared-tenant-rate-limits),
[multi-process integration test](./tests/test_postgres_integration.py),
[limiter configuration tests](./tests/test_rate_limit.py).

### P1 — Implement the durable enterprise privacy-budget adapter

**Code status: PostgreSQL ledger implemented; production wiring and recovery
reconciliation remain open.** `PostgresEnterprisePrivacyBudgetStore` uses a
tenant-scoped PostgreSQL policy row and immutable release ledger. A
transaction-scoped advisory lock serializes concurrent reservations; duplicate
tenant/release IDs and cumulative overspend are rejected. The persisted
lifetime cap cannot be silently raised or changed by runtime credentials.
Forced RLS and restricted runtime grants isolate tenants. PostgreSQL
integration tests exercise parallel distinct and duplicate reservations, cap
enforcement, tenant isolation, and transaction rollback. CI's isolated
database restore compares budget and release counts plus cumulative epsilon.

The migration must still be applied and the same tenant-bound database wired
into the deployment-owned enterprise provider factory. A point-in-time restore
can forget releases whose outputs were published after the backup; operators
must reconcile an independently retained release record or WAL recovery point
before enabling aggregation. The code and synthetic tests do not establish
production backup/restore operations or an approved privacy policy.

Evidence: [privacy budget contract](./src/pamha_core/intelligence/engines/enterprise.py),
[PostgreSQL budget adapter](./src/pamha_core/data/enterprise_budget.py),
[ledger migration](./src/pamha_core/data/migrations/postgresql/008_enterprise_privacy_budget.sql),
[PostgreSQL integration tests](./tests/test_postgres_integration.py),
[runtime and restore guidance](./docs/platform-runtime.md#enterprise-privacy-budget).

### P1 — Add a first-party production composition and provider adapters

**Code status: Provider-agnostic composition implemented; concrete adapters
and target-account deployment remain open.** `pamha_core.production` is a
first-party WSGI factory that creates a tenant-bound PostgreSQL database,
shared PostgreSQL limiter, durable PostgreSQL audit sink, and governed platform
gateway. Typed provider contracts require all ten engines, all required
mounted services, shared durable encrypted idempotency storage, tenant/data
protection declarations, startup migration verification, per-service
readiness checks, and explicit shutdown resources. Missing dependencies or
failed startup checks reject assembly. Database migrations remain a separate
restricted-identity deployment step; workers verify them rather than running
DDL. A managed application exposes idempotent `close()` for the process
supervisor.

The provider declarations are deployment assertions, not independent proof of
encryption or tenant isolation. The repository still does not ship concrete
production identity, Knowledge PostgreSQL, safety/escalation, or
model-release-verification adapters. The PostgreSQL composition integration
test is wired into CI but was skipped locally without
`PAMHA_TEST_POSTGRES_DSN`; no live target-account deployment has been tested.

Evidence: [first-party production composition](./src/pamha_core/production.py),
[runtime contract and deployment steps](./docs/platform-runtime.md#first-party-production-composition),
[unit composition tests](./tests/test_production.py),
[PostgreSQL composition integration test](./tests/test_postgres_integration.py),
[existing deployment factory loader](./src/pamha_core/deployment.py),
[Recommendation assembly gate](./src/pamha_core/recommendations/deployment.py),
[inference entry point](./src/pamha_core/inference/service.py),
[Docker entry point](./Dockerfile).

### P2 — Bound Knowledge retrieval work by corpus size

**Code status: Bounded PostgreSQL retrieval mechanics implemented; representative
performance evidence remains open.** `PostgresKnowledgeVectorIndex` exposes an
exact-cosine backend through the first-party production context, and production
composition rejects a Knowledge provider that does not declare use of the
shared index. A composite tenant/model/version index and forced RLS scope reads
and writes; the backend enforces a 10,000-vector per-tenant corpus cap, a
5,000,000 vector-component query-work cap, bounded batches and result count,
and request-deadline-aware timeouts. Stable tie ordering, tenant isolation,
quota rejection, and work budget rejection have synthetic PostgreSQL
integration coverage. Provider declarations remain attestations, not proof of
adapter behavior. The local SQLite path also rejects excessive query size,
term count, corpus size, and semantic work; it remains restricted to
development/testing.

Deployment-owned Knowledge adapters must synchronize approved ingestion,
source revocation, and deletion with the derived PostgreSQL index. CI includes
a maximum-quota synthetic benchmark (10,000 vectors, 384 dimensions) requiring
stable results, under-five-second query time, and under-8-MiB traced Python
allocations. The backend scores exact cosine similarity over the bounded tenant
corpus; measure hosted corpus latency and memory and tune quotas before making
scale claims. It is not a vector-database or production Knowledge repository
replacement.

Evidence: [PostgreSQL retrieval backend](./src/pamha_core/knowledge/postgres_retrieval.py),
[tenant-index migration](./src/pamha_core/data/migrations/postgresql/009_knowledge_vector_index.sql),
[local retrieval budgets](./src/pamha_core/knowledge/retrieval.py),
[PostgreSQL integration coverage](./tests/test_postgres_integration.py),
[runtime and deployment requirements](./docs/platform-runtime.md#bounded-knowledge-vector-retrieval).

### P2 — Keep recommendation scores interpretable and analytics private

**Code status: Heuristic score naming and query-controlled monthly aggregate
releases implemented; ranking evidence and differential privacy remain open.**
The ranking response now exposes `ranking.factor_match_score`, its algorithm
and configuration version, and `calibrated: false`; the ranking heuristic is
not copied into the central record's `relevance_score`. Analytics accepts only
one complete, closed UTC calendar month per query, releases only tenant-wide
event and distinct-subject totals, suppresses small cohorts and event-limit
overruns, and persists one result per tenant/month with query and policy
identities. Repeated reads return the stored result, and a changed policy
cannot generate a second release for that month.

This query-control design prevents differencing through overlapping report
windows and subgroup partitions; it is not differential privacy and does not
protect against auxiliary information or administrative deletion/tampering of
the backing repository. Subject erasure removes source events but does not
recompute an already released aggregate. Scores remain uncalibrated; ranking
quality requires an external adjudicated relevance dataset.

Evidence: [ranking implementation](./src/pamha_core/recommendations/intelligence/ranking.py),
[serialized ranking response](./src/pamha_core/recommendations/intelligence/engine.py),
[monthly analytics releases](./src/pamha_core/recommendations/evaluation/analytics.py),
[regression tests](./tests/test_recommendation_evaluation.py).

### P2 — Close runtime and operational verification gaps

**Implementation status:** The inference monitor now emits low-cardinality
CloudWatch Embedded Metric Format events for request totals, successful
requests, and latency. The Docker image selects this exporter; local
development can disable it. The AWS foundation defines availability, p95
latency, and error-budget-burn alarms using these metrics. Thresholds, the
evaluation window, SLO approval, and an approved alert destination are
explicit operator inputs; no service target has been invented.

CI now builds one OCI artifact, loads its Linux/amd64 image, checks the loaded
config digest against BuildKit metadata, and runs an acceptance harness with a
test-only synthetic model and verifier. It checks non-root identity,
read-only root, writable state ownership, readiness, authenticated and
unauthenticated generation, protected metrics, EMF metric output, SIGTERM
exit, and Docker build-context exclusions. Trivy scans the OCI artifact from
that same build.
`.dockerignore` now excludes root/nested `.env`, Terraform state, and
`.tfvars` patterns.

**Status:** Code and CI workflow mechanics are implemented; hosted CI has not
yet demonstrated a passing run for these changes. Docker and Terraform are
unavailable in the local environment, so local container execution and
Terraform formatting/provider validation remain outstanding. The foundation
does not deploy an application task or connect its stdout to CloudWatch; real
metric ingestion, alarm evaluation, SNS confirmation/delivery, and measured
SLO performance require a reviewed deployment and operating baseline. The
synthetic model is packaging evidence only, not model-quality or clinical
evidence.

Evidence: [in-process metrics](./src/pamha_core/inference/observability.py#L47),
[EMF exporter](./src/pamha_core/inference/observability.py#L226),
[application alarms](./infra/aws/foundation/observability.tf#L120),
[container CI job](./.github/workflows/ci.yml#L87),
[Docker build exclusions](./.dockerignore#L1).

## Suggested implementation order

1. Complete integration and deployment validation for Knowledge consent,
   escalation, and raw-file erasure controls.
2. Connect candidate-run reports to the independently approved dataset and
   stage-specific evaluation protocol; the harness mechanics exist, but real
   adjudicated data and capability evidence remain open.
3. Finish deployment wiring and operational verification for provider
   timeouts, shared rate limiting, and the enterprise privacy-budget store.
4. Supply and review concrete providers, then run the production composition
   integration suite against the deployment's PostgreSQL and identity setup.
5. Bound retrieval/ranking analytics, then confirm hosted container acceptance
   and connect the exporter/alarms to a reviewed deployment before any
   deployment-readiness claim.

## Explicitly outside this code-only backlog

The following cannot be solved by repository code alone: an approved
rights-cleared corpus, a trained and independently assessed model, clinical
and subgroup evaluation evidence, verified reviewer competence, a real human
handoff/on-call operation, production credentials and cloud account settings,
and demonstrated recovery or service-level performance. Code can make those
inputs traceable, enforceable, and reproducible; it cannot manufacture the
underlying evidence or operational authority.

## Conclusion

PAMHA has ample code work available beyond training a model. The immediate
engineering priorities are to harden safety and erasure contracts, complete
the mental-health training/evaluation pipeline, and supply concrete providers
for the first-party production composition. Until those and the
external evidence gates are met, keep Score, Insights, Knowledge,
Recommendations, and the ten engines positioned as reference/prototype
infrastructure rather than validated mental-health capabilities.
