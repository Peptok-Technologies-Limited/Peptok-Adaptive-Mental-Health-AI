# PAMHA Recommendation Framework

## Status

This document summarizes the Stage 1 taxonomy, Stage 2 data-model foundation, and Stage 3 pillar services. Its machine-readable source of truth is [`recommendations/`](../recommendations/). Taxonomy, models, validation, SQLite/PostgreSQL repository implementations, approval services, and WSGI factories are implemented as reference capabilities. A fail-closed production assembly gate exists, but no production application is configured or deployed; live module/provider integrations remain external. See the [architecture](../recommendations/docs/architecture.md), [pillar implementation](../recommendations/docs/pillar-implementation.md), [API reference](../recommendations/docs/api-reference.md), [security and privacy](../recommendations/docs/security-and-privacy.md), [integration guide](../recommendations/docs/integration-guide.md), [taxonomy reference](../recommendations/docs/taxonomy-reference.md), [data models](../recommendations/docs/data-models.md), [schema reference](../recommendations/docs/data-schema.md), [validation rules](../recommendations/docs/validation-rules.md), [approval workflow](../recommendations/docs/approval-workflow.md), [versioning](../recommendations/docs/versioning.md), [module integration](../recommendations/docs/module-integration.md), [governance policy](../recommendations/governance/recommendation_policy.md), and [roadmap](../recommendations/docs/development-roadmap.md).

## Four official pillars

| ID | Pillar | Purpose |
| --- | --- | --- |
| REC-001 | Content | Relevant educational, psychoeducational, audio/visual, motivational, and personalized learning resources |
| REC-002 | Coping Tools | Optional reflection, gratitude, breathing, relaxation, habits, sleep, emotional skills, stress management, and goal tools |
| REC-003 | Professional Help | Verified professional discovery, preference-based matching, appointment preparation, referral, supported booking, and follow-up |
| REC-004 | Support Groups | Local/online group discovery, peer communities, topic groups, facilitated groups, moderated discussions, and group programmes |

Pillars contain categories and types, each declaring metadata requirements, eligibility rules, and supported delivery methods. IDs are stable interfaces; changes require a taxonomy version increment and migration.

## Recommendation contract and eligibility

The [`recommendation.schema.json`](../recommendations/schemas/recommendation.schema.json) defines the central platform-neutral record; [`recommendation-bundle.schema.json`](../recommendations/schemas/recommendation-bundle.schema.json) composes it with source, evidence, eligibility, Safety, and pillar-specific data. The [`feedback.schema.json`](../recommendations/schemas/feedback.schema.json) captures optional engagement and self-reported usefulness separately from clinical outcomes.

Eligibility is a gate, not a ranking score. Rules require relevant consent, age/locale fit, licensed and reviewed content, Safety permission, verified professional credentials/referrals, and group/facilitator safeguards as applicable. Unknown eligibility is not approval. Recommendation relevance and priority are not clinical effectiveness or risk urgency.

## Module relationship and precedence

PAMHA-Adapt is the intended owner of recommendation intelligence and presentation prioritization. This repository includes a recommendations-scoped local reference coordinator; it is not the deployed platform-wide Adapt module. Authorized context may include current wellbeing information, Insights, Score history when sufficient and appropriate, user preferences, prior feedback, age and safeguarding constraints, and Knowledge evidence. Minimize data, require purpose-specific consent, and do not infer missing facts.

PAMHA-Safety governs risk restrictions and human escalation. Its restrictions, withholding, or escalation decisions override all ordinary recommendation logic; Safety and crisis response are not a fifth recommendation pillar. PAMHA-Verify (or an authorized verifier) supplies scoped, current professional verification. PAMHA-Insights, PAMHA-Score, PAMHA-Memory, and PAMHA-Knowledge can contribute only through authorized, versioned interfaces. The platform supplies its own licensed catalog items, so the framework is not coupled to Peptok.

## Evaluation and development boundary

Engagement, completion, and user-reported usefulness may be tracked with consent and retention limits. These are not evidence that a recommendation treated a condition or improved clinical outcomes.

This repository includes tenant-scoped SQLite and PostgreSQL repository implementations, four pillar service surfaces, candidate generation, explainable heuristic PAMHA-Adapt ranking, feedback, audit/privacy operations, WSGI factories and a Python SDK. It does not include a UI, clinical scoring, live Safety/Verify/consent/module/provider connections, encrypted storage configuration, or a deployed production application. The durable approval service checks authenticated principal claims and uses repository versioning, but is not wired into the public API or deployment assembly. Production use requires the security, privacy, integration, and operational work described in the linked specifications; these tests do not establish clinical validation or production readiness.

The [PAMHA Proprietary Assets Evaluation Framework](PAMHA_PROPRIETARY_ASSETS_EVALUATION_FRAMEWORK.md) defines proposed measurable gates for support matching, feedback adaptation, Safety, and longitudinal state. It is an acceptance specification, not evidence that these capabilities are clinically validated or production ready.

See the [framework README](../recommendations/README.md) and [governance policy](../recommendations/governance/recommendation_policy.md).
