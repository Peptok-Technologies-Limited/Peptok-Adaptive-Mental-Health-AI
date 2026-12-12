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

The ranker is a deterministic heuristic, not a calibrated or outcome-optimized model. It first orders candidates by matches to directly reported needs and goals, then by the existing unweighted factor-match ratio; per-pillar limits apply without overriding that order. The API exposes both scores and the ordering method. They represent contextual matching only, not measured wellbeing outcomes, a probability, or clinical effectiveness. The central record's optional `relevance_score` is not populated by ranking. `priority_label`, confidence, engagement, and clinical effectiveness remain separate concepts; confidence is reported as uncalibrated. A high relevance label does not mean clinical urgency, and feedback does not automatically change ranking.

The current SQLite repository is a local reference backend and does not encrypt data at rest. External PAMHA modules and provider services are adapter interfaces, not implied live connections. Production deployment requires durable encrypted storage, operational deletion/retention, provider availability controls, security review, monitoring, and recovery procedures.

## Social Support Theory, context, and matching

The Social Support engine uses four explicit Social Support Theory categories: emotional, instrumental, informational, and appraisal. The caller must select a structured support type for the current request; PAMHA does not infer a need from conversation text or reuse a past support type as a current need. The response includes a brief, non-diagnostic purpose and interaction guidance. `listening_without_advice` is honored as a preference to listen unless the person explicitly asks for advice.

Current request values take precedence over saved context. Saved context is read only when `use_saved_context` is explicitly enabled, through the injected `StateModelSocialSupportContextProvider`. It reads only the current coded values for `social_support.topic`, `social_support.language`, `social_support.geography`, `social_support.group_format`, and `social_support.support_preference`, and only when their evidence is a direct report or user preference. Model-inferred and platform-observed values are ignored. The read requires the State Model's `state:snapshot:read` scope and separate `pamha.longitudinal_state` consent in addition to social-support discovery authorization. No raw narrative or age is loaded from memory; age eligibility must use the current request.

Matching first filters by explicitly selected support type and preference, then applies the catalog's topic, language, geographic, age, and format constraints. It ranks the bounded set of up to 100 catalog results by exact topic match, then related topic match, then stable resource reference, and returns at most the requested result limit. Each result exposes its rank and matched structured factors. This rule-based ordering is not a probability, clinical judgment, measure of support quality, or evidence that a resource improves wellbeing. Catalog moderation, availability, and verification remain service-owned eligibility gates; no referral or human handoff is implied.
