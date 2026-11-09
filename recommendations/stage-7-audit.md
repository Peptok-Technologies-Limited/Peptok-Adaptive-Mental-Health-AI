# Stage 7 production-readiness audit

Audit date: 2026-11-09

## Scope and evidence

This audit reviews the current source, test suite, API/SDK, recommendation records, analytics, GitHub repository assets, and deployment configuration. Tests are local functional evidence; no production environment or credentials were available. No penetration test, external security review, privacy/legal assessment, restore test, staging deployment, or representative capacity test was performed.

## Previous-stage capability status

| Stage | Status | Evidence and limitation |
|---|---|---|
| 1 — Taxonomy/governance | Implemented and tested | JSON taxonomies/schemas and docs exist. This is a contract foundation, not a populated professionally reviewed catalogue. |
| 2 — Models/validation/approval | Partially implemented | Typed models and validation are exercised; approval workflow is in-memory and does not provide durable authenticated reviewer identity. |
| 3 — Four pillar services | Implemented as a local reference composition | Four service surfaces and API routes exist. SQLite JSON persistence is plaintext and provider services are injected; it is not an independently hosted production service. |
| 4 — PAMHA-Adapt | Implemented reference, not production validated | Coordinator and heuristic ranker call pillar services; Safety, Verify and context modules depend on host-supplied adapters. No clinical validation. |
| 5 — API/SDK/integration | Partially implemented | WSGI contract, server-side Python SDK, examples and tenant isolation tests exist. Host-owned auth/credential lifecycle, consent registry, durable storage, external deployment, rate-limiting boundary were previously absent; an optional process-local tenant limiter is added in this stage. |
| 6 — Evaluation/analytics | Partially implemented | Synthetic offline runner and optional event/metrics APIs exist. No real labelled dataset, durable telemetry, experiments, safety study, or production performance evidence. |

## Verified architectural and operational gaps

- No application entry point, supported production WSGI server selection, container, environment manifests, migration framework, deploy scripts, staging/production configuration, or deployment pipeline existed at audit start.
- GitHub Actions/CI and dependency lock files were absent. `requirements.txt` points at editable project extras; dependencies are not locked reproducibly.
- `TenantPrincipal` is trusted only if the host authenticator is correctly implemented. PAMHA has no tenant registry, API credential issuance/rotation/revocation, admin roles, tenant suspension/configuration API, quota policy, or integration health diagnostics.
- Database access is a local SQLite repository with plaintext JSON, no encryption-at-rest, no production migration/backup/restore automation, and no tested recovery objectives. SQLite + process-local metrics/rate limiters are unsuitable as shared multi-replica enterprise state.
- PAMHA-Safety, PAMHA-Verify, consent, booking, handoff, and external resource integrations are contracts/providers, not live integrations. Safety failure must remain fail-closed.
- API body-size bounds and request correlation exist. Rate limiting is now available as an optional bounded per-process reference implementation; it is not distributed and does not replace gateway/IP controls.
- No production alerts, dashboards, distributed tracing, persistent metrics, incident tracking, usage metering/billing, background-job system, load tests, stress tests, fault-injection tests, or restore evidence.
- The Stage 6 event reporting surface is consent-gated and tenant-scoped but caller-submitted, bounded, and backed by the local repository unless the host supplies another implementation.
- No actual deployment or customer pilot has occurred. No penetration test or security certification is claimed.

## Stage 7 changes in this repository

- Added `SlidingWindowTenantRateLimiter`: thread-safe, bounded, per-process per-tenant sliding-window decisions. The WSGI application accepts an injected limiter, returns generic 429 errors and `Retry-After`, and retains host/gateway flexibility.
- Added `WWW-Authenticate: Bearer` on unauthorized API responses and `X-Frame-Options: DENY` / `Referrer-Policy: no-referrer` response headers.
- Added deterministic limiter and API response tests.
- Added this audit, a per-area production-readiness checklist, modular deployment architecture, deployment/release requirements, operator/incident runbook, and validation-only GitHub Actions workflow.

No external tenant administration, key lifecycle, encrypted persistence, CI/CD deployment, infrastructure, production secrets, billing, or distributed services were fabricated. The workflow has not yet been executed by GitHub; it does not deploy. Bandit is configured for CI static security analysis, and Dependabot is configured for weekly dependency/action update PRs; neither GitHub workflow nor Dependabot alerts were verified remotely. A dedicated dependency vulnerability scan and pinned dependency lock are still absent.

## Prioritized remediation plan

1. **Block external customer production:** security/privacy threat model and professional review; host identity/credential issuance, revocation and tenant administration; encrypted durable database with migrations and tested backups; live PAMHA-Safety/Verify and consent integrations; distributed rate limiting and gateway controls.
2. **Before staging:** reproducible environment and deployment artifact, pinned supported dependencies, CI test/static/security scans, readiness/dependency diagnostics, structured redacted logs, deployment/rollback procedure, provider outage exercises.
3. **Before external pilot:** tenant-scoped durable operational metrics and usage metering, tenant admin access boundaries, restore validation and incident tabletop, representative concurrency/latency tests, SDK/API compatibility/deprecation process, data export/erasure verification.
4. **Before commercial scale:** enterprise provisioning, quotas/plans, audit and support operations, cross-region/legal review, billing integration, capacity/cost tests, independent penetration test and remediation sign-off.

## Validation evidence and blockers

- The complete test selection configured in `.github/workflows/ci.yml` passed locally on CPython 3.11.18: **93 passed**.
- Ruff reported no F-rule violations across recommendation sources/selected tests and no I-rule violations in the changed Python modules/tests.
- Bandit scanned `src/pamha_core/recommendations`: **0 findings** after the SDK redirect boundary was restricted to the configured origin.
- Source distribution and wheel built successfully with `python -m build --no-isolation`.
- CI and Dependabot YAML parsed successfully; `git diff --check` passed.
- Pylance reported no diagnostics in changed production Python files. Its selected environment did not resolve `pytest` in the two test modules; the tests were executed in an isolated Python 3.11 environment.

The GitHub workflow itself and Dependabot were not executed remotely. A dedicated dependency vulnerability audit, pinned dependency lock, full repository suite, staging deployment, recovery test and representative performance test remain outstanding. Full repository testing may remain subject to the known missing-Torch and unrelated whitespace test environment findings in [the Stage 6 audit](stage-6-audit.md).
