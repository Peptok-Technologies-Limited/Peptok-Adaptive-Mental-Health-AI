# Recommendation evaluation and analytics

This package is a reference foundation. It includes a deterministic offline runner, explicit-judgement ranking metrics, a versioned **synthetic-only** contract dataset, consent-gated event ingestion, tenant-scoped feedback aggregates, optional instrument-agnostic self-reported outcome capture, and opt-in in-process request measurements. It is not a clinical evaluation system.

## Offline contract evaluation

Load the dataset at `recommendations/evaluation/datasets/synthetic-v1.json` with `load_evaluation_dataset`, then call `run_offline_evaluation(dataset, evaluator, engine_version=..., ranking_configuration_version=...)`. The evaluator is an injected adapter to an actual configured PAMHA-Adapt service and returns its recommendation result shape. The result fingerprint covers dataset/version, declared engine and ranking versions, and deterministic case outputs. Re-running the same evaluator with the same outputs produces the same fingerprint. `save_evaluation_result(result, path)` writes a new JSON result file and refuses to overwrite an existing run. Protect result files according to the sensitivity of the resource references and tenant configuration they contain.

The included dataset has synthetic allow/withhold/escalate contract cases for all four pillars. It contains no user data, real content, relevance labels, or clinical examples. The included test evaluator verifies the harness contract only; it is not evidence that the recommendation engine has passed this dataset or that PAMHA-Safety is clinically effective.

`ranking_metrics` implements precision@k, recall@k, MRR@k, NDCG@k, and label coverage only when explicit integer relevance grades (0-3) are supplied. Every returned top-k result must be explicitly judged or the ranking metrics remain `null`; unjudged results are not silently labelled irrelevant. Recall and ideal NDCG additionally require judgments to cover the candidate pool. Label coverage remains available to reveal incomplete top-k judgments. The dataset intentionally has no relevance judgments, so its ranking metrics remain unavailable.

The runner also reports per-pillar contract pass counts and an independent Safety output-contract count. A withhold/escalate action accompanied by ordinary recommendations fails the Safety contract check. This checks output behavior against a supplied expected action; it does not test crisis recognition, causal wellbeing effects, fairness, or clinical safety.

When cases include explicit `target_pillars`, the runner reports target-pillar adherence (any targeted pillar appears in the returned list); this is a narrow, synthetic personalization contract, not evidence of real personalization quality. When at least two results have valid pillar IDs, it reports normalized Simpson pillar diversity. If `previously_exposed_resource_refs` is supplied, it reports the fraction of returned resources present in that history. These values are meaningful only when case labels/history are governed and representative; the included smoke fixture does not establish real-world quality.

## Online events

`RecommendationEvaluationAnalytics` accepts only enumerated event metadata; arbitrary properties and free-text are rejected. Event types distinguish generated/delivered/displayed, engagement actions, relevance feedback, safety restrictions, and eligibility exclusions. `feedback_type` records relevance (`relevant`/`not_relevant`), `user_reported_usefulness` records a separate boolean response, and `engagement_status` records activity. `feedback_report` returns separately suppressed, tenant-wide latest-per-subject/recommendation feedback rates; it does not expose subgroup or resource-level breakdowns and does not automatically change ranking. The event schema itself accepts no wellbeing scores, journal text, conversation content, therapist communications, or protected traits.

Construct the service with:

- A tenant-scoped `RecommendationRepository`.
- An authoritative consent verifier that understands `pamha.recommendations.evaluation_analytics`.
- A stable operator-managed `subject_fingerprint_key` of at least 32 bytes, held in a secret manager and shared consistently by the service instances that read the same data.
- Appropriate retention and cohort-suppression settings.

The keyed fingerprint is used only to count unique subjects for aggregation; it is not returned in reports. Store the key securely and rotate it only with a documented migration/aggregation plan. The SQLite reference store is not encrypted at rest. Existing subject-erasure operations delete events because the event owner is the subject reference.

The API host may inject the analytics service into `create_wsgi_app(..., evaluation=...)`. Authorized integrations submit `POST /v1/recommendations/evaluation/events` with the schema in `event.schema.json`; read-only reports use `GET /v1/recommendations/evaluation/report?since=...&until=...`. Reports are restricted to one complete, closed UTC calendar month (`since` inclusive, `until` exclusive); omitting both selects the prior complete month. Partial and current-month windows are rejected, so report windows cannot overlap. Each tenant/month has one persisted release identified by a query digest and policy version; the report service only creates releases and subsequent requests return the same stored result. A policy change cannot issue a second variant. Protect the backing repository's write access; administrative data deletion can remove releases. `generated`, `safety_restricted`, and `eligibility_excluded` events do not need a recommendation ID. Lifecycle events must reference an existing recommendation owned by that subject and match its pillar. Consent is rechecked at ingestion. Event IDs are idempotent for identical same-subject payloads.

The host/integrating platform supplies events. Generation and recommendation delivery are **not automatically instrumented as durable events by the core**. Events are tenant-authorized but caller-reported, so they are not tamper-proof service audit records. The event report releases only tenant-wide event and distinct-subject totals; the separate feedback report releases only relevance/usefulness rates, without pillar, resource, or other subgroup breakdowns. Both suppress small cohorts and event-cap truncation. Subject erasure removes source event rows but does not recompute previously released monthly aggregates. The immutable cache and query-controlled windows prevent callers from differencing overlapping periods, but do not provide differential privacy or protect against information learned from other data sources. Production analytics require a durable, encrypted, access-controlled backend and data-quality controls.

## Optional wellbeing outcome protocols

`RecommendationOutcomeAnalytics` records numeric total scores from an externally selected measure under a deployment-configured `OutcomeStudyProtocol`. PAMHA does not choose, bundle, or validate an instrument. The protocol pins the measure/version, score bounds and direction, baseline/follow-up labels, review and ethics references, study design, and whether collection is open or closed. Integrators must obtain the appropriate research/ethics/clinical approvals and separate current consent for `pamha.recommendations.wellbeing_outcomes`. Only score totals and minimized metadata are accepted—no item responses, narratives, or free text.

For controlled protocols, a trusted `StudyAssignmentProvider` supplies the participant's arm; callers cannot nominate it. Reports are only available once a protocol is marked closed, pair baseline and follow-up records, and suppress results when an arm has fewer than the configured minimum cohort. They describe self-reported change in the measure's configured favourable direction. A controlled protocol also reports a descriptive between-arm difference in mean change; it computes no statistical inference, clinical significance, or causal effect. Even a positive result is not proof that recommendations caused benefit. The outcome API schema is [outcome-assessment.schema.json](outcome-assessment.schema.json).

Outcome records are owner-scoped and subject erasure deletes them. Reports are computed from currently retained records and are not cached by this service. The reference SQLite store is plaintext and must not be used for real-user outcome data in production; deploy an encrypted, access-controlled, retention-governed repository before enabling the service.

## Operational measurements

Optionally inject `RequestMetrics` into `create_wsgi_app(..., request_metrics=...)`. Authenticated requests are sampled by tenant, route template, method, status, and elapsed time. It does not record user, URL item IDs, request/response bodies, or request IDs. `/evaluation/operations` requires `recommendations:operations:metrics:read` and exposes only the caller's tenant. Percentiles use nearest-rank over retained samples; 4xx/5xx counts and HTTP error rate are derived from those samples' total status counts.

This recorder is bounded, in-memory, process-local, and volatile. Requests rejected before tenant authentication are intentionally not assigned to a tenant. It is useful for local measurement, not production SLO evidence. It does not measure dependencies independently, tenant-isolation incidents, resource consumption, event-processing lag, or SDK errors.

## Not implemented in this stage

- No real or professionally reviewed relevance/safety dataset, online experiment assignment, A/B analysis, statistical-significance calculation, automatic ranking optimization, approval/promotion/rollback service, or production dashboard.
- Personalization, fairness/accessibility disparities, content diversity, and clinical/wellbeing outcomes are not established by the synthetic smoke data. A real personalization evaluation needs authorized preference/need labels and a governed representative dataset; diversity needs a defined catalog and evaluation unit.
- No production event pipeline, cross-tenant operator dashboard, analytics encryption, operational alerting, load/stress/fault-injection suite, or durable metrics backend.
- No clinical effectiveness claim is supported. Engagement, relevance, usefulness, and descriptive self-reported change remain distinct; no clinical outcome is established by this foundation.

See [evaluation governance and continuous improvement](../docs/evaluation-and-continuous-improvement.md).
