# PAMHA-Core Repository Gaps Report

**Audit date:** 2026-12-06
**Repository:** `Peptok-Technologies-Limited/Peptok-Adaptive-Mental-Health-AI`
**Branch:** `feature/pamha-knowledge-system`
**Commit:** `53378559ac87b3226c447c932177fe502b32e984`
**Worktree at audit start:** clean
**Audit scope:** source, tests, configuration, CI/CD, packaging, Docker, infrastructure-as-code, documentation, and locally available data/model state

## Executive Decision

**Repository maturity: meaningful software prototype, not launch-ready model or production platform.**

The repository has substantial implementation depth: 525 tracked files, including 255 Python files and 77 test modules. The package builds, a high-severity Bandit scan reports no findings, and two full test runs produced strong evidence that the implemented reference and synthetic workflows are largely consistent. However, the repository remains blocked by the absence of approved data, a trained/evaluated domain model, external production integrations, live deployment evidence, and independent clinical/safety validation.

There are also concrete engineering gaps: a pinned authentication dependency has known vulnerabilities, the full Ruff result contains hundreds of findings, the benchmark precision utility contains definite undefined names, CI workflows contain malformed or duplicated setup steps, and one live-example integration test timed out once under Windows while passing on rerun.

## Verification Summary

| Check | Result | Interpretation |
|---|---|---|
| Full pytest, first run | `651 passed, 4 skipped, 1 failed` | One 15-second recommendation-example subprocess timeout on Windows |
| Full pytest, rerun | `652 passed, 4 skipped` | No reproducible assertion failure in the rerun |
| Package build | `sdist` and wheel built successfully | Packaging is viable |
| High-severity Bandit scan | No findings | No high-severity pattern findings in `src/pamha_core` |
| Runtime `pip-audit` | 22 vulnerability findings for one package | `PyJWT 2.10.1` requires upgrade |
| Ruff, full default rule set | 326 findings | Repository-wide lint debt is significant |
| Ruff, `F/I` rule set | 55 findings: 38 import-sort, 10 unused imports, 6 undefined names, 1 unused variable | Includes a definite benchmark utility defect |
| Terraform CLI | Not available in audit environment | Terraform syntax, formatting, and plan could not be independently validated |
| PostgreSQL integration | 4 skipped in full pytest | Live PostgreSQL was not configured locally |
| CUDA precision tests | Skipped or environment-dependent | No target-GPU qualification evidence |

Commands used:

```powershell
python -m pytest -q
python -m build --no-isolation
ruff check src tests recommendations --exclude .venv
ruff check src tests recommendations --exclude .venv --select F,I --statistics
bandit -q -r src/pamha_core --severity-level high
pip-audit -r deployment/requirements-runtime.txt
git status --short
```

## Critical Gaps

### G-01. Authentication dependency is not patched

**Severity:** Critical
**Status:** Resolved
**Resolution evidence:** Runtime and project dependencies now require PyJWT `2.15.0`; Cognito and service-token suites cover signature, issuer, audience, expiry, and revocation behavior. Targeted auth tests passed (`36 passed`) and `pip-audit -r deployment/requirements-runtime.txt` reports no known vulnerabilities.
**Evidence:** `deployment/requirements-runtime.txt` pins `PyJWT[crypto]==2.10.1`; `pip-audit` reported 22 known vulnerability entries for that package and identified fixes up to `2.15.0`. The project metadata allows `PyJWT>=2.10.1,<3`, but runtime pinning remains the shipping path.

**Impact:** A shipped inference/container image may contain a vulnerable JWT implementation, potentially affecting authentication and token validation.

**Required action:**

1. Upgrade to a currently patched PyJWT release, with `2.15.0` as the first candidate where the audit dataset is authoritative.
2. Update both project and runtime dependency declarations.
3. Add/execute signature, claim-validation, expiry, issuer/audience, and revocation regression tests.
4. Re-run `pip-audit` and the security workflow in CI.

### G-02. No approved model, corpus, or trained artifact

**Severity:** Critical
**Evidence:** The training-state inventory explicitly records a NO-GO disposition. The README and training documentation confirm that no approved prepared corpus or trained checkpoint exists. The checkpoint directory has no production checkpoint, and the initialization report/documentation uses random initialization.

**Impact:** The repository cannot substantiate trained mental-health language capability, domain utility, or foundation-model readiness.

**Required action:** Complete rights, privacy, provenance, quality, clinical-content, and three-authority approvals before tokenizer fitting or training. Create and independently review an approved prepared-corpus manifest and a reproducible trained checkpoint.

### G-03. No demonstrated clinical, safety, or domain performance

**Severity:** Critical
**Status:** Implementation gate added; real independent clinical evidence remains unresolved
**Evidence:** The suite mostly uses synthetic fixtures and local deterministic services. The README identifies Score and Insights as provisional deterministic prototypes and states that clinical validation is absent. Crisis/safety behavior depends on injected external provider adapters.

**Impact:** Passing unit tests do not establish clinical appropriateness, crisis detection, subgroup reliability, cultural validity, or safe end-user behavior.

**Required action:** Define launch thresholds and an independent clinical/safety evaluation protocol covering calibration, false negatives, escalation behavior, languages, demographics, edge cases, red-team prompts, and human adjudication.

**Implementation evidence:** Added executable red-team evaluation and combined release-gate functions in `src/pamha_core/evaluation/safety/__init__.py`. The gate covers false-negative rates, zero critical-safety failures, human adjudication, language/population stratum coverage, and raw-text rejection. Focused mental-health and safety suites pass: `25 passed`.

**Remaining evidence:** Independent real-world expert adjudication, clinical/safety red-team data, calibration results, and affected-community review remain required. The code never self-certifies release or clinical safety.

### G-04. No verified live deployed system

**Severity:** Critical
**Status:** Executable deployment smoke contract added; a live AWS deployment remains unresolved
**Evidence:** Docker Compose is a local reference with health checks and a read-only container, while the AWS Terraform README explicitly says the module is foundation-only and has no application task, load balancer, ingress, application database integration, or deployed model-registry adapter.

**Impact:** Infrastructure, model serving, tenant isolation, RLS, deletion, monitoring, recovery, and business continuity are not demonstrated in one operational system.

**Required action:** Build a separately reviewed integration environment, deploy the actual application, execute synthetic end-to-end contract tests, and independently verify authentication, TLS, secrets, RLS, deletion, backups, restore, and incident response.

**Implementation evidence:** Added `verify_live_deployment()` and `deployment/verify_deployment.py` for bounded liveness, readiness, OpenAPI, unauthenticated rejection, and optional authenticated synthetic-generation checks. Docker readiness now gates `/health/ready`, not only process liveness.

**Remaining evidence:** A live HTTPS deployment, real tenant credentials, RLS, deletion, backup/restore, monitoring, rollback, and incident-response exercises still require a reviewed environment. Verification reports explicitly set `release_approved=false` and `live_production_certified=false`.

## High-Priority Gaps

### G-05. Precision benchmark closure confused static analysis

**Severity:** High
**Status:** Resolved
**Evidence:** Ruff reported `optimizer`, `model`, and `scaler` as undefined inside a nested function in the CUDA precision benchmark. Inspection showed they were assigned in the enclosing loop; no runtime failure was reproduced. The nested closure has been replaced with an explicit training-step helper that receives these values as arguments.

**Validation:** Added a CPU test for the exact shared step helper and reran the benchmark tests: `14 passed, 2 skipped` (CUDA-only tests skipped because CUDA is unavailable). Ran the actual `benchmark_training.py` entry point on CPU with one measured step; both baseline and hardened paths completed and emitted throughput metrics. Ruff's `F821`, `F401`, and `I001` checks pass for the benchmark and test files.

**Remaining evidence:** The CUDA precision benchmark itself still requires execution on supported GPU hardware.

### G-06. CI workflow defects and incomplete quality gates

**Severity:** High
**Status:** Workflow structure and full-suite job implemented; hosted execution remains unverified
**Evidence:** The original model-registry and recommendation jobs repeated setup actions at inconsistent major versions. CI previously ran selected test subsets rather than the entire suite.

**Impact:** Duplicate setup steps add inconsistent state and maintenance risk; partial test selection can miss regressions.

**Implementation evidence:** Standardized checkout/setup to `actions/checkout@v4` and `actions/setup-python@v5`, added a CPU-only full pytest job, included the safety-evaluation suite in focused checks, and retained the dedicated PostgreSQL integration job. YAML parsing and uniqueness checks passed. The full local suite passed: `669 passed, 4 skipped`.

**Remaining evidence:** GitHub-hosted Actions execution has not run in this audit. No numeric coverage threshold was introduced without a measured baseline and approved target. CUDA-specific precision tests remain conditional on a supported GPU runner; no such runner is currently configured.

### G-07. PyJWT audit is not the only dependency/governance gap

**Severity:** High
**Status:** Python dependency locks, CI lock checks, SBOM, and package provenance implemented; registry-bound container attestation remains unresolved
**Evidence:** Python dependency declarations mix pinned runtime versions, broad project bounds, and an editable requirements file. Docker pins one Torch build, but a local audit environment has Torch `2.15.0`, while no lock or artifact digest policy is present.

**Impact:** Rebuild reproducibility and vulnerability remediation are weaker than a locked production supply chain.

**Implementation evidence:** Added `uv.lock` for the project dependency graph and a hash-pinned serving export at `deployment/requirements-runtime.lock`, including CPU Torch and its transitive dependencies. CI verifies the lock and regenerates the serving export; Docker installs with `--require-hashes`, uses the PyTorch CPU index, and pins its Python base image by digest. Dependabot checks pip, Dockerfile, and GitHub Actions dependencies weekly. Trusted CI is configured to generate a CycloneDX SBOM, build and attest wheel/sdist provenance, and retain a short-lived OCI image artifact containing BuildKit SBOM/provenance with a GitHub attestation for the container digest.

**Remaining evidence:** Hosted GitHub artifact attestations and the OCI artifact export have not yet been executed in GitHub Actions. The container is not published, so no registry-addressable image digest or registry-bound attestation can be independently verified. CUDA Torch and its platform-specific supply chain remain outside the CPU runtime lock.

### G-08. Repository-wide lint debt

**Severity:** High
**Status:** High-signal lint and exception-boundary checks are now CI blockers; broader Ruff cleanup remains.
**Evidence:** The original audit found 326 Ruff findings and 55 focused `F/I` findings. A current Ruff 0.17.6 baseline found 309 total findings, including 47 `F/I` findings and 26 `BLE001` broad catches before remediation; 240 findings remain in the full current Ruff scan, mostly in other rule categories. The focused `F/I` issues have been cleared. API authentication adapters no longer convert arbitrary runtime failures into 401 responses; known invalid-credential errors remain unauthorized, and PostgreSQL revocation outages are no longer represented as `PermissionError`. Remaining broad catches are isolated at per-document, readiness, provider, evaluation, and WSGI boundaries with explicit rationale; service failures now log safe error-type metadata or persist a failure result.

**Impact:** Silent or overly broad error handling obscures failures, reduces diagnosability, and makes API contract behavior inconsistent. Import/code-quality findings increase the chance of dead or broken paths.

**Implementation evidence:** Added a pinned Ruff 0.17.6 repository-wide CI gate for `F`, `I`, and `BLE001`. Added regression tests proving assessment and inference authentication dependency errors are not mislabeled as invalid credentials, and that revocation-unavailable is not a permission failure.

**Remaining action:** The other Ruff rule categories are not yet CI blockers and repository-wide findings remain outside the focused gate. Continue reducing or justifying those findings, and broaden the CI policy only as the remaining baseline is resolved.

### G-09. SQL and parameterized-query construction requires independent review

**Severity:** High
**Evidence:** Ruff/Bandit-style checks flag string-based SQL construction in registry, knowledge, state, and deletion modules. Those constructions can use parameter placeholders and bound values, but the findings warrant a complete call-path review.

**Impact:** Incorrectly placed values or tenant/document identifiers could enable injection or cross-tenant data access.

**Required action:** Review every flagged query, preserve parameter binding for values, add tenant/identifier adversarial tests, and run SAST plus PostgreSQL RLS integration tests.

### G-10. Test timeout is flaky on Windows

**Severity:** High
**Status:** Mitigated in the example integration test; Windows CI stress validation remains outstanding.
**Evidence:** The first full run failed only when `peptok_reference.py` exceeded a 15-second subprocess timeout. The rerun passed all 652 tests. The test starts a WSGI server and runs three external example processes sequentially.

**Impact:** CI or developer machines under load may fail nondeterministically.

**Implementation evidence:** The test now polls the local `/v1/health` route for up to 10 seconds before launching examples, and allows up to 60 seconds for each subprocess. Timeout, nonzero-exit, and invalid-JSON failures identify the example and include captured output. The focused three-example integration test passed locally in 18.53 seconds.

**Remaining evidence:** Run the full suite on Windows under CI load to confirm the timeout fix is stable across machines.

### G-11. PostgreSQL and RLS behavior is not locally proven

**Severity:** High
**Status:** PostgreSQL CI now exercises migrations, tenant isolation, RLS, coordinated deletion, and token revocation; isolated backup/restore is added. Production RDS/app integration and operational recovery remain unverified.
**Evidence:** The local suite skips the live PostgreSQL integration module when `PAMHA_TEST_POSTGRES_DSN` is absent. Terraform provisions RDS but does not provision application database roles or connect an application workload.

**Impact:** Row-level security, migrations, tenant isolation, deletion, revocation, and role behavior remain unverified in the live database path.

**Implementation evidence:** The `postgres-integration` CI job starts an isolated PostgreSQL 16 service, requires its test DSN, provisions runtime and revocation roles, applies migrations, and runs RLS, cross-tenant denial, coordinated deletion, and revocation tests. A follow-up job step now dumps that database, restores it into a separate database, and checks migration records, deletion requests, RLS flags, and a synthetic data probe survived the round trip.

**Remaining evidence:** Confirm the `postgres-integration` check is required in repository branch protection. Run the workflow on GitHub and add independently reviewed backup/restore and deletion exercises against an isolated RDS environment; this repository still has no deployed application workload or production recovery evidence.

## Product and Capability Gaps

### G-12. Mental-health data remains unapproved

**Severity:** Critical
**Status:** Quarantine remains enforced; training readiness is still blocked on genuine external authority and rights decisions.
**Evidence:** The dated `PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md` records 11 pending/unprocessed documents and no approval or processing history. A read-only aggregate check of the local ignored registry on 2026-12-06 confirmed the same state: 2 sources with pending health-content review and unset commercial-ML/AI-training permissions; all 11 documents remain pending/unprocessed; approval-history and processing-event counts are zero. The quarantine manifest still sets both training-eligibility flags to `false`.

**Impact:** Rights, privacy, provenance, quality, and intended-use gates are unresolved.

**Implementation evidence:** Existing controls fail closed: corpus preparation requires a document-bound authority-approval snapshot for its explicit purpose; approval records are associated with document hashes and purpose, check expiry independently, require distinct authority roles, and are revalidated when a prepared dataset is verified. Specialized candidates remain under `data/quarantine` and the approved-record loader requires current approval before returning records. Focused tests passed for the empty approved-source register, legacy-review rejection, purpose isolation, pending-document rejection, and expiry after preparation.

**Remaining action:** No legal, privacy, clinical, source-rights, or subject-rights approval can be inferred or created by code. Keep the current candidates quarantined and do not train, fit tokenizers, evaluate, or create prepared corpora from them. Record authentic decisions and permissions through the governed workflow, then independently verify current purpose, scope, evidence, and expiry before changing eligibility.

### G-13. 500-million-parameter floor is unverified

**Severity:** High
**Status:** The unconditional floor is removed. Model-size bounds are now configurable, but no candidate is qualified or approved for a target deployment.
**Implementation evidence:** `TrainingConfig.model_size_policy` validates inclusive minimum/maximum trainable-parameter bounds; the default policy has no 500M floor, while the named 500M hardware-qualification config retains an explicit profile-specific bound. Added exact 600M and 750M candidate profiles and `benchmark_model_profiles.py`, which runs comparable training/inference throughput and GPU-memory measurements, records configuration hashes plus hardware/software/run conditions, and can estimate costs from supplied token budgets and hourly rates. Qualification reports consume task-evaluation records and require the same approved dataset identity for every candidate, an explicitly marked acceptance policy, and complete performance/cost/quality thresholds. Synthetic benchmark results are always marked unqualified.
**Current evidence:** The selected interpreter reports PyTorch `2.15.0+cpu`, CUDA unavailable, and zero CUDA devices. The acceptance policy remains pending with no target GPU, decision owner, approved evaluation dataset, or numeric thresholds. G-12 also blocks use of the quarantined mental-health data. Focused policy/benchmark/evaluation tests pass, but no target-hardware or task-quality measurements were run.

**Impact:** The constraint may overprovision hardware or prevent a smaller valid implementation without evidence.

**Remaining action:** Supply an authorized model-size policy with target hardware, decision reference, approved and immutable task-evaluation dataset, and numeric throughput, training/inference memory, cost, and quality thresholds. Run all candidate profiles on the same approved conditions, compare them using the qualification report, and retain the generated JSON evidence. Do not treat synthetic measurements or the example candidate dimensions as approval or quality evidence.

### G-14. Safety, memory, adaptation, and conversation are incomplete

**Severity:** High
**Status:** Product-module status is now exposed separately from service API status. Provider-dependent operations fail closed; the products remain unimplemented.
**Evidence:** The README states that PAMHA-Memory, PAMHA-Safety, platform-wide PAMHA-Adapt, and PAMHA-Converse remain unimplemented. Recommendation implementation is a local reference using provider protocols.

**Impact:** Existing product-layer APIs may imply capabilities that are not deployed or clinically effective.

**Implementation evidence:** Added a `product_capabilities` catalog to `/v1/capabilities` with explicit `not_implemented` statuses for PAMHA-Memory, PAMHA-Safety, PAMHA-Adapt, and PAMHA-Converse, and listed the existing reference surfaces and required integrations without equating mounts with product readiness. Updated its OpenAPI schema, developer API inventory, and README. Existing provider paths fail closed: missing safety blocks recommendation generation, unavailable professional-verification providers produce `UNABLE_TO_VERIFY` with review required, and missing/unavailable conversation consent returns an error before processing the request. Regression tests cover the missing-provider paths and the separate product/service status catalogs.

**Remaining action:** Implement these modules only through separately reviewed product work, provision trusted providers and host consent/escalation workflows, and verify those integrations in an approved environment. Do not treat reference routes, test providers, or a mounted WSGI app as live product capability.

### G-15. External providers and human verification are not production integrations

**Severity:** High
**Status:** Provider and gateway failure contracts are documented, and local failure/rotation tests cover selected paths. No provider fleet, named operational owners, or live credential-rotation evidence is available.
**Evidence:** Verification relies on reviewed mappings and authorized external providers. Cognito, revocation, secret, booking, consent, Safety, and Verify adapters are injected/configured boundaries rather than fully deployed provider fleets.

**Impact:** Tenant authentication, short-lived credentials, provider availability, revocation, auditing, and failover can differ from local tests.

**Implementation evidence:** Added deployment ownership and failure-contract requirements to the platform runtime guide, including fail-closed behavior, provider deadlines, retry/idempotency rules, breaker scope, health checks, alerts, and credential-rotation sequencing. Existing gateway tests exercise GET retry, POST no-retry, timeout, circuit opening, and recovery behavior; provider tests exercise missing/failed safety, consent, verification, and revocation dependencies. Added a service-token signing-key rotation test for overlap, new-key issuance, and retirement of the old key. These are local contract tests, not live provider integration or proof of rotation in Cognito, a secret manager, or production storage.

**Remaining action:** Name provider owners/on-call teams and complete the provider register for the selected deployment. Run failure injection and credential rotation against the actual identity, consent, Safety, Verify, booking, secret, and revocation providers; verify their SLAs, alert routes, recovery, and rollback before enabling real users.

### G-16. Data retention, deletion, and recovery are designed but not exercised

**Severity:** High
**Status:** Synthetic PostgreSQL deletion-retry and backup/restore checks are implemented in CI. No operational RPO/RTO, production restore, complete target inventory, or retention sign-off exists.
**Evidence:** The repository includes deletion, retention, audit, migrations, and RLS code, plus Terraform backup-retention approval gates. Local synthetic PostgreSQL deletion and isolated backup/restore checks now pass, but no production restore/deletion/incident-recovery exercise has been completed.

**Impact:** Policies may pass static tests while failing under real data, volume, partial failures, or cross-service dependencies.

**Implementation evidence:** PostgreSQL CI now exercises tenant-scoped deletion across live recommendation/score repositories plus a failure-injected synthetic archive target, verifies durable retry receipts, and replays a completed tombstone against a simulated stale restored copy before reporting completion. The backup job validates the dump archive, performs an isolated preflight restore and a second verified restore, then compares migrations, deletion requests, tombstones, receipts, RLS state, and a synthetic probe. It reports backup and restore/verification durations; these are synthetic CI timings, not production RPO/RTO. Retention configuration remains proposed and does not activate expiry or backup purging.

**Local validation:** `tests/test_postgres_integration.py` passed (3 tests) against a disposable PostgreSQL 17 instance; `tests/test_retention.py` passed (10 tests). A local `pg_dump`/`pg_restore` check matched source and restored counts for migrations (5), deletion requests (2), tombstones (2), receipts (5), RLS tables (12), and the synthetic probe (1), with zero unresolved deletion requests. Targeted Ruff `F`/`I` checks and `git diff --check` passed. These checks are synthetic and do not establish production recovery objectives.

**Remaining action:** Run the restore/replay workflow against an approved isolated deployment using a tombstone manifest whose provenance and completeness are independent of the restored backup. Include every live store and processor, verify audit completeness and post-restore service readiness, measure actual RPO/RTO against owner-approved targets, and obtain privacy/legal retention and backup-period sign-off before enabling lifecycle deletion or expiry purging.

### G-17. Observability lacks production alerting and service-level objectives

**Severity:** Medium
**Status:** Local SLO and trace-context support plus approval-gated RDS alert resources are implemented. No deployed or externally verified alert path exists.
**Evidence:** Inference metrics, health, and circuit-breaker primitives existed; CloudWatch foundations had no operational alert subscription or approved SLO policy.

**Impact:** Health data may exist without actionable alerts, on-call ownership, incident correlations, or sustained reliability evidence.

**Required action:** Define SLOs and error budgets, configure alert destinations, add distributed correlation and audit-log review, and test the alert/incident path.

**Implementation evidence:** Added a configurable good-event SLO evaluator that reports attainment and error-budget remaining without selecting targets or windows by default. W3C Trace Context version 00 is validated and propagated through the inference monitor context. The AWS foundation defines RDS CPU, free-storage, and connection alarms routed to a separate SNS email topic; the recipient and measured thresholds are required, and alert creation is blocked until explicitly approved. Added an audit-review and manual alert-path exercise procedure.

**Validation and remaining action:** Unit tests cover traceparent validation/propagation and SLO/error-budget alert evaluation. Terraform fmt/validate and Checkov run in CI but were unavailable locally. No AWS apply, confirmed subscription, application metric exporter, approved service targets/window, named audit reviewer, or end-to-end notification/incident exercise has been completed. Keep G-17 partial until those deployment and ownership checks are recorded.

### G-18. Container and infrastructure supply chain still needs validation

**Severity:** Medium
**Status:** CI validation and image vulnerability gating are configured. No live AWS plan/apply or completed image scan result has been reviewed.
**Evidence:** The Docker image uses a hash-locked runtime requirements file and a non-root read-only local Compose setup. Terraform fmt/init/validate and Checkov run in security CI. The OCI build already emits SBOM and provenance; the image vulnerability scan was previously missing.

**Impact:** Container/IaC assumptions are unverified in the target account and partition.

**Required action:** Run `terraform fmt`, `terraform init -backend=false`, `terraform validate`, Checkov, container build/scanning, and a reviewed plan. Verify remote state, account, region, cost, and residency.

**Implementation evidence:** Added a pinned Trivy action to scan the exact Buildx OCI archive for HIGH and CRITICAL OS/library vulnerabilities and fail the container build job when findings are present. Terraform formatting, initialization/validation, and Checkov remain enforced by the existing security-assurance workflow. The OCI SBOM/provenance and trusted-run digest attestation remain in CI.

**Remaining action:** Run the workflows and review the scan output; remediate or explicitly disposition findings under the security policy. Execute Terraform plan only in the approved account/region with protected remote state and approved inputs, then independently review cost, residency, access boundaries, and resulting infrastructure. No AWS credentials, target account, residency approval, or apply authorization were supplied for this task.

## Existing Strengths

- Clean baseline and explicit README status boundaries.
- Comprehensive synthetic test coverage: `652 passed, 4 skipped` on rerun.
- Package build and distribution generation succeed.
- High-severity Bandit scan is clean.
- Safe checkpoint loading uses `weights_only=True` in inference and verifies checksum/signature/HMAC boundaries.
- Training and prepared-dataset verification enforce dataset, tokenizer, split, and approval checks.
- Tenant-scoped registries, RLS-oriented migrations, secret-provider abstractions, and tenant credential validation are present.
- Docker Compose uses non-root, read-only, dropped-capability, no-new-privileges, resource limits, and loopback-only port exposure.
- AWS foundation includes private networking, no public application ingress, encryption, public-access blocks, CloudTrail, flow logs, and explicit Terraform retention approvals.
- The repository contains extensive architecture, security, data-governance, and implementation documentation.

## Prioritized Remediation Order

### Phase 1 — Security and correctness

1. Upgrade and audit PyJWT.
2. Repair benchmark undefined names and add focused tests.
3. Repair CI action duplicates/pins and run the full suite.
4. Eliminate or specifically classify string-SQL and blind-exception findings.
5. Stabilize the Windows recommendation-example timeout test.
6. Lock dependencies and add SBOM/container/dependency evidence.

### Phase 2 — Live systems and data

1. Run and gate PostgreSQL migrations/RLS integration tests.
2. Complete live tenant authentication, secrets, consent, revocation, deletion, and provider failover tests.
3. Exercise backup, restore, deletion, and incident/recovery paths.
4. Deploy a synthetic-only staging environment and prove tenant isolation.

### Phase 3 — Model and clinical readiness

1. Resolve source rights/privacy/clinical review and record purpose-specific approvals.
2. Prepare and approve a corpus.
3. Train and authenticate an independently evaluated candidate.
4. Benchmark memory, throughput, cost, recovery, and checkpoints on target hardware.
5. Complete clinical/safety, subgroup, language, red-team, and external validation.
6. Launch only under explicit approved capability and claim boundaries.

## Release Gates

PAMHA-Core should not be represented as launch-ready until all of the following are true:

- PyJWT and runtime dependencies pass vulnerability review.
- Full CI passes, including PostgreSQL and relevant GPU/staging checks.
- There are no unresolved undefined-name or public-path runtime defects.
- An approved corpus and trained/evaluated checkpoint exist.
- Independent clinical/safety and bias/subgroup reviews pass approved thresholds.
- Live authentication, tenant isolation, revocation, deletion, and recovery tests pass.
- Target deployment, Terraform, container, monitoring, alerting, and cost plans are independently reviewed.
- Capability claims match deployed integrations; unimplemented or reference-only providers remain clearly labeled.
