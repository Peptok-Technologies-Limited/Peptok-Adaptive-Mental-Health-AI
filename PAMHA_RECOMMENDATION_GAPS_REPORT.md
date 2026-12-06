# PAMHA Recommendations Implementation Gaps Report

## Executive summary

The repository contains substantial recommendation reference code: a four-pillar
taxonomy, typed models and validation, content/coping/professional/group services,
a consent-aware candidate coordinator, a deterministic ranker, feedback and
analytics, an SDK, and SQLite/PostgreSQL repository implementations.

The implementation is not a production-ready recommendation service. Key
controls are dependency-injected and not deployed. The remediation work on this
branch adds durable approval service logic, Safety handoff routing, evaluation
acceptance gates, and a fail-closed production assembly gate, and addresses
bounded history reset and refresh semantics. These code changes do not provide
an operational human handoff, real-world evaluation evidence, a production
deployment, calibrated ranking, analytics privacy budgets, or a distributed
limiter implementation.

No evidence here establishes clinical benefit, suitability, crisis response,
fairness, or production performance. Findings describe implementation and
release gaps; they are not claims that the recommendation system is deployed.

## Scope and validation

Reviewed:

- Recommendation contracts, context aggregation, candidate generation,
  interpretation, ranking, orchestration, and tenant policy loading.
- Content, coping, professional-help, support-group, feedback, privacy, audit,
  and escalation service boundaries.
- WSGI API, SDK, SQLite/PostgreSQL repositories, approval workflow, and
  evaluation/analytics code.
- Recommendation-specific tests, synthetic evaluation data, and the
  recommendation architecture, privacy, deployment, approval, and evaluation
  documentation.

Validation:

```text
Recommendation-focused pytest selection: 106 passed, 589 deselected
```

The passing tests establish local contract behavior with synthetic fixtures.
They do not establish production provider behavior, live database isolation,
ranking quality, clinical safety, or operational readiness.

## Summary by severity

| Severity | Count | Summary |
|---|---:|---|
| HIGH | 4 | Approval, escalation, evaluation, and production integration gaps were identified; code-level mitigations are partial and external evidence/integration remains outstanding. |
| MEDIUM | 5 | History reset and refresh semantics have code fixes; ranking calibration, analytics query disclosure, and deployment-wide rate limiting remain open. |

Severity counts describe the original audit. Status below reflects the remediation
code present on this branch. Source line references are from the original audit
snapshot and may have shifted.

## Findings

| # | Severity | File | Lines | Gap | Status | Confidence |
|---|----------|------|-------|-----|--------|------------|
| R-01 | HIGH | [workflow.py](./src/pamha_core/recommendations/workflow.py); [approval-workflow.md](./recommendations/docs/approval-workflow.md) | 93-112, 246-247; 30 | The original workflow stored bundles/events only in process memory and authorized transitions from a caller-constructed `ApprovalActor`. | **Partial:** `DurableRecommendationApprovalService` now checks trusted principal scopes/roles, enforces distinct submitter/reviewer, and writes via optimistic version updates with retained history. It is not wired to the public API/deployment and repository history is not cryptographically tamper-proof. | 10/10 |
| R-02 | HIGH | [engine.py](./src/pamha_core/recommendations/intelligence/engine.py); [services.py](./src/pamha_core/recommendations/services.py) | 91-101; 1324-1359 | At audit time, Safety escalation returned a status and emitted no recommendations but did not dispatch to a handoff provider. A returned escalation status does not establish contact or acknowledgement. | **Partial:** generation now requires an injected router, dispatches the decision, and records the receipt; acknowledgement remains unknown and no production human-handoff provider/operations are demonstrated. | 9/10 |
| R-03 | HIGH | [synthetic-v1.json](./recommendations/evaluation/datasets/synthetic-v1.json); [test_recommendation_evaluation.py](./tests/test_recommendation_evaluation.py); [offline.py](./src/pamha_core/recommendations/evaluation/offline.py) | 1-71; 71-80, 109-150; 113-227 | The available evaluation evidence is synthetic, has no relevance judgments, and does not measure candidate/ranking quality, safety-detection performance, subgroup/language reliability, or clinical outcomes. | **Partial:** acceptance-policy gates and an engine-to-evaluator synthetic integration test exist. No reviewed real-world dataset or approved production thresholds/evaluation exists. | 10/10 |
| R-04 | HIGH | [deployment-and-release.md](./recommendations/docs/deployment-and-release.md); [security-and-privacy.md](./recommendations/docs/security-and-privacy.md); [PAMHA_RECOMMENDATION_FRAMEWORK.md](./docs/PAMHA_RECOMMENDATION_FRAMEWORK.md) | 5, 11; 13, 27, 35-37; 5, 34 | Production assembly and operations lack configured environment, secrets, release/rollback, deployed server, and live provider integrations. | **Partial:** `create_production_wsgi_app` now fails closed unless required repository/providers/shared limiter are injected. It is a dependency gate, not a configured or deployed application; migrations, secrets, operations, and independent review remain outstanding. | 10/10 |
| R-05 | MEDIUM | [engine.py](./src/pamha_core/recommendations/intelligence/engine.py) | 274-291 | The initial audit found `reset_history` could return successful partial deletion after a 500-record page. | **Addressed in code:** reset now processes successive pages and fails if a batch cannot make progress. This does not replace coordinated subject erasure across services. | 10/10 |
| R-06 | MEDIUM | [contracts.py](./src/pamha_core/recommendations/intelligence/contracts.py); [engine.py](./src/pamha_core/recommendations/intelligence/engine.py) | 143-193; 156-159 | The initial audit found `request_more` did not affect generation and refresh could repeat the same resources. | **Addressed in code:** refresh enables repeat exclusion when preference personalization is disabled; when personalization is enabled, ordinary generation already excludes prior exposures. | 10/10 |
| R-07 | MEDIUM | [ranking.py](./src/pamha_core/recommendations/intelligence/ranking.py); [contracts.py](./src/pamha_core/recommendations/intelligence/contracts.py) | 44-61, 74-98; 290-325 | The rank remains an unweighted lexical factor-match proportion. A score of 1.0 or `high_relevance` is not calibrated probability; user-facing interpretation and reviewed relevance evaluation are still required before consequential ordering. | **Open:** no calibration, reviewed relevance dataset, or approved quality claim. | 9/10 |
| R-08 | MEDIUM | [analytics.py](./src/pamha_core/recommendations/evaluation/analytics.py) | 227-279 | Exact counts for larger cohorts can be compared over overlapping query windows to infer small-subgroup differences. | **Open:** query controls or an approved privacy budget are not implemented. | 8/10 |
| R-09 | MEDIUM | [api.py](./src/pamha_core/recommendations/api.py); [security-and-privacy.md](./recommendations/docs/security-and-privacy.md) | 62-63; 21 | The default tenant rate limiter is in-process and not shared across workers/replicas. | **Partial:** production assembly rejects a non-distributed limiter, but a shared limiter implementation and its operational tests are not included. | 10/10 |

## Positive controls observed

- Tenant IDs used by the coordinator are taken from the authenticated principal;
  operations also check capability scopes.
- Personalization context is purpose-consent-gated, time-bounded, provenance
  checked, and restricted to coded facts rather than free-text narratives.
- Missing, stale, future-dated, or invalid Safety decisions fail closed for
  ordinary recommendation generation.
- Professional discovery requires current provider verification and availability;
  support groups require current community-safety and facilitator checks.
- Content and recommendation approvals require explicit rights/review metadata;
  unavailable required providers generally fail closed.
- The ranking and output contracts explicitly avoid presenting relevance as
  clinical urgency, diagnosis, treatment, or effectiveness.
- The documentation repeatedly labels SQLite, approval, analytics, and provider
  integrations as reference boundaries and lists pre-production requirements.

## Recommended remediation order

1. Establish an authenticated, durable, concurrency-safe approval authority with
   append-only decision history.
2. Connect Safety escalation decisions to an owned human-handoff workflow and
   expose dispatch/acknowledgement state separately from “escalation required.”
3. Before any quality claim, run the real candidate/ranking pipeline against a
   reviewed, rights-cleared, adjudicated dataset with relevance, safety,
   fairness, language, and subgroup acceptance thresholds.
4. Build and independently review production service assembly, provider
   contracts/timeouts, encrypted durable storage, tenant/RLS controls, secrets,
   monitoring, deletion, backup/restore, and rollback.
5. Make history reset complete or explicitly report partial results; give
   refresh an observable contract; address ranking calibration and aggregate
   query disclosure risk; and replace per-process quotas with deployment-wide
   enforcement.

## Release boundary

Treat recommendation outputs as heuristic resource discovery only. Keep the
system out of clinical decision-making and do not claim crisis intervention,
treatment effectiveness, or production readiness until the relevant independent
evaluation and operational controls are implemented and evidenced.
