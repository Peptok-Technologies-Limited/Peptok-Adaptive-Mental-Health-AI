# Recommendation validation rules

`RecommendationValidationService` validates a `RecommendationBundle` against the loaded `RecommendationRegistry`. Validation is deterministic contract/governance checking, not clinical assessment, risk scoring, ranking, or effectiveness validation.

## Always-checked constraints

1. A bundle and its central record use the expected model types.
2. Pillar, category, subcategory, recommendation type, and eligibility rule IDs resolve to the taxonomy and have consistent parent relationships.
3. Source and evidence IDs match linked records; referenced evidence resolves uniquely.
4. Source provenance exists; explicitly prohibited commercial use or redistribution is rejected.
5. Eligibility metadata points to the same recommendation; age bounds are ordered; supplied context must satisfy age, population, geography, consent, and exclusion criteria.
6. Safety metadata points to the same record; restricted/unresolved/escalation conditions cannot be represented as ordinary eligible content.
7. Pillar-specific detail matches the pillar and the same recommendation ID.
8. Professional verification cannot be asserted without an authorized verifier and timestamp. Human escalation must be a PAMHA-Safety-authorized escalation record.

## Approval-ready gates

Calling `validate(..., require_approval_ready=True)` additionally requires the appropriate lifecycle state, a registered and approved source, explicit commercial-use and delivery permissions, eligibility rules, target populations, reviewed evidence when attached, safety metadata, pillar details, and applicable pillar-specific review/verification conditions. Unknown permissions are not treated as granted.

The workflow calls approval-ready validation before approval/activation. `draft` records can be structurally checked without implying they are eligible to serve. Safety restrictions cannot be bypassed by relevance or priority values.

## Context behavior

`EligibilityContext` accepts only explicitly provided age, population, geography, consents, and matched exclusions. Missing values are not guessed. The context object can check constraints but is not an identity, consent, or authentication provider; integrators must provide authorized inputs.

Failures raise explicit `ValueError` or `PermissionError`; no success-shaped fallback recommendation is generated.
