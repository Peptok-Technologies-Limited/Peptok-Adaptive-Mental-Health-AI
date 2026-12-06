# Recommendation intelligence architecture

## Responsibility and boundaries

PAMHA-Adapt coordinates recommendation selection across REC-001 Content, REC-002 Coping Tools, REC-003 Professional Help, and REC-004 Support Groups. The engine retrieves existing eligible resources; it does not invent catalogue entries, diagnose, infer crisis risk, certify professionals, or execute clinical decisions.

The integrating platform remains responsible for authentication, tenant identity, consent lifecycle, user interface, deployment controls, and platform-specific resource resolution. Resources are identified through opaque references. No Peptok database, authentication scheme, or user interface is required.

## Request flow

1. The WSGI adapter authenticates and supplies a trusted `TenantPrincipal`.
2. The engine validates the request and resolves the tenant's versioned platform policy.
3. Consent is verified for recommendation personalization. Request facts must come from the platform or the user's direct report; module-origin facts require a trusted adapter.
4. The context aggregator collects current, consent-matched, provenance-bearing, minimized facts. Stale or unconsented facts are rejected; optional source failures are surfaced.
5. PAMHA-Safety evaluates the authorized context. Only an affirmative, current decision proceeds. Withholding and escalation decisions return no ordinary recommendations; a missing or invalid decision fails closed.
6. Candidate services enforce their domain gates: content lifecycle and rights, configured coping-tool populations, current professional verification and consent, and group availability/moderation/age requirements.
7. Platform and user preferences, Safety restrictions, category/pillar policy, and repeat filtering are applied before ranking.
8. The deterministic ranker computes factor-match proportions and a diverse selector caps the result size and per-pillar count.
9. The engine stores recommendation metadata, decision metadata, and bounded-lifetime records in the tenant-scoped repository and returns rationale, evidence references, provenance, and limitations.

## Trust and failure model

Eligibility and safety are gates, not ranking weights. Missing information must never be treated as satisfied eligibility. Adapter failures must not become fabricated resources, successful handoffs, or safety clearance. Provider errors are explicit in response status or unavailable-source/pillar metadata.

The initial ranker is a deterministic heuristic, not a calibrated model. Its API result exposes `ranking.factor_match_score` with method and configuration version; the score is an uncalibrated, unweighted factor-match ratio, not a probability. The central record's optional `relevance_score` is not populated by ranking. `priority_label`, confidence, engagement, and clinical effectiveness remain separate concepts; confidence is reported as uncalibrated. A high relevance label does not mean clinical urgency.

The current SQLite repository is a local reference backend and does not encrypt data at rest. External PAMHA modules and provider services are adapter interfaces, not implied live connections. Production deployment requires durable encrypted storage, operational deletion/retention, provider availability controls, security review, monitoring, and recovery procedures.
