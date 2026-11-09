# Stage 6 repository and evaluation audit

Audit date: 2026-11-09

## Verified implementation state

Stage 1-4 capabilities are recorded in [the Stage 5 audit](stage-5-audit.md). The in-progress Stage 5 working tree additionally contains the server-side Python SDK, API request-ID/liveness support, executable examples, and HTTP tests; these changes remain uncommitted. The current branch is `main`; no Stage 5 or Stage 6 commit/push was requested in this task.

Before Stage 6, the existing `RecommendationFeedbackService` stored consent-gated feedback records, and the engine stored recommendation/decision metadata. It had no platform-facing generated/displayed/viewed/started/completed event ingestion, deduplication contract, aggregate recommendation reporting, recommendation dataset runner, controlled experiments, or API request measurement. Existing `src/pamha_core/evaluation/evaluate.py` measures language-model validation loss only; it is unrelated to recommendation quality. No real recommendation event history, users, labels, or production performance baseline are evidenced in this repository.

Baseline for the current uncommitted Stage 1-5 worktree: **71 focused recommendation, SDK, API, and knowledge tests passed** before this Stage 6 implementation. This is test evidence only, not production or clinical evidence.

## Measurement gaps and constraints

- There are no real usage-event logs from which to calculate relevance, usefulness, exposure, conversion, safety failure rates, or production performance.
- Explicit feedback exists as a service model, but feedback/engagement have not been independently aggregated. Impressions and activity cannot be inferred from generated recommendation records.
- Ranking metrics require explicit relevance judgements. No labelled recommendation benchmark exists; unlabelled items cannot be treated as negatives.
- Safety is an injected PAMHA-Safety provider. This repository cannot independently establish crisis-detection performance or clinical safety.
- The Stage 5 SQLite store is a local reference database, not encrypted-at-rest production infrastructure. Its bounded list API is not suitable for unbounded analytics.
- Online experimentation, fairness claims, statistical significance, billing, and production monitoring have no operational implementation.

## Stage 6 implementation delivered

- `recommendations/evaluation/datasets/synthetic-v1.json` is a versioned, synthetic-only dataset with four distinct pillar contracts plus withhold/escalate output-contract cases.
- `src/pamha_core/recommendations/evaluation/offline.py` validates/version-checks datasets, runs an injected evaluator deterministically, persists results as non-overwriting JSON, reports per-pillar and safety contract checks, and fingerprints output. It implements precision@k, recall@k, MRR@k, NDCG@k, and label coverage only when judgments are sufficient; target-pillar adherence, normalized pillar diversity, and repetition against explicit previous-exposure references are also measurable when supplied. The synthetic dataset has no relevance judgments, so relevance-ranking metrics remain unavailable.
- `recommendations/evaluation/event.schema.json` and `RecommendationEvaluationAnalytics` implement closed metadata event validation, purpose-specific consent, principal-derived tenant scope, recommendation ownership/pillar checks, idempotency, retention, tenant aggregates, HMAC subject fingerprints, minimum-cohort suppression, and subject-erasure compatibility.
- `POST /v1/recommendations/evaluation/events` and `GET /v1/recommendations/evaluation/report` expose event intake and tenant-only aggregate reporting when the service is configured. The host supplies events; generation/delivery telemetry is not automatically captured.
- Optional `RequestMetrics` records bounded per-process authenticated request status/latency samples and exposes `GET /evaluation/operations` to the authenticated tenant with the metrics-read scope.
- `recommendations/docs/evaluation-and-continuous-improvement.md` defines evidence boundaries, per-pillar future review criteria, privacy, safety, operational, research, and improvement lifecycle requirements. `recommendations/evaluation/README.md` documents use and limits.

These are reference capabilities, not production quality evidence. Safety fixtures check expected action/output behavior only; they do not assess crisis recognition. Synthetic target-pillar, diversity, and repeat metrics are harness tests, not evidence of real personalization, content diversity, longitudinal repetition quality, clinical outcomes, fairness, statistical significance, or production performance.

## Validation and incomplete requirements

- Focused recommendation, evaluation, API, SDK, and knowledge-taxonomy suite: **85 passed**.
- Ruff `F` and `I` selectors on the changed Python sources/tests: passed.
- Pylance diagnostics on the changed production Python modules: no diagnostics. The signature compatibility check found all six `create_wsgi_app` call sites compatible.
- JSON parsing and `git diff --check`: passed.
- Complete repository pytest collection is blocked by missing `torch` when collecting `tests/test_precision.py` in the selected Python 3.16 environment (**1 collection error, 2 skipped**). Running the remaining suite while excluding the Torch-bound precision/model-evaluation modules yielded **129 passed, 1 skipped, 1 unrelated failure**: `tests/test_data.py::test_cleaning_normalizes_unicode_and_whitespace` (expected existing whitespace behavior differs). No unrelated data-cleaning change was made.

Stage 6 remains **partial**. There is no professionally reviewed relevance/safety dataset, representative personalization/diversity/fairness evidence, automatic engine adapter/CLI deployment, online experiment assignment or statistical analysis, approval/promotion/rollback service, cross-tenant operator dashboard, durable encrypted analytics, dependency/load/fault-injection benchmarks, or production telemetry. The local SQLite backend is not encrypted at rest; request metrics are volatile per process, and event reports are bounded/caller-reported. Safety evaluation cannot establish clinical or crisis-detection performance.
