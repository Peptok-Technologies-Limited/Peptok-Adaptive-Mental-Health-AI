# Stage 4 architecture assessment

## Repository findings

- Stages 1-3 provide a validated four-pillar taxonomy, typed recommendation/feedback models, pillar services, a tenant-scoped SQLite reference repository, and a WSGI API.
- Content search returns only active, available, editorially approved records with explicit commercial and platform-delivery permission. Coping exposes available tool identifiers; its private journal records must not be used by recommendation context.
- Professional search excludes records unless an injected verification lookup returns current verified status. Matching is consent-gated and preference-based. Group search returns active, available, moderated groups and can apply age, language, and geography filters.
- Tenant identity and authorization use `TenantPrincipal`/scoped services; consent is checked through injected verifiers. SQLite does not provide production encryption.
- Insights and Score have contracts/services but no recommendation adapter. Verify has a verification service but is not wired to recommendation discovery. Knowledge has a taxonomy registry but no retrieval service.
- No implemented PAMHA-Adapt, Memory, or Safety service is present. Existing recommendation Safety and Verify hooks are provider protocols only; they are not configured deployments.

## Design decision

Add a modular recommendation-intelligence package that orchestrates the existing services through their public interfaces. Accept only normalized, timestamped, provenance-bearing context facts authorized for recommendation use; never pull journals, therapist communications, or raw conversation content. Optional source adapters may enrich context, but their unavailable/error state is explicit. Require a Safety adapter for generation and refresh; unavailable, malformed, or restrictive Safety results withhold ordinary recommendations rather than degrading open.

Generate candidates only from the active platform tenant's actual content catalogue, registered coping tool identifiers, currently verified professionals, and eligible moderated groups. The orchestration layer must not fabricate resources, availability, evidence, diagnoses, clinical scores, or provider verification. Apply eligibility filters before ranking.

Use a versioned per-platform scoring policy separate from application code. The initial reference strategy is deterministic and interpretable, not empirically calibrated: factor contributions are named and returned; configuration must not be described as clinically validated. Keep recommendation relevance/confidence separate from priority and Safety disposition. Selection limits, disabled pillars/categories, dismissal/repetition controls, and preferences are tenant-configurable.

Persist only recommendation metadata and normalized feedback/preferences using the existing tenant-scoped repository. Keep explanations free of private narratives; enforce purpose-specific consent, owner scope, configured retention/deletion, and audit metadata. Add versioned routes to the existing WSGI app rather than another API surface.

## Integration boundary

This stage can provide adapter protocols and a working core against the available pillar services. Live aggregation from Insights, Score, Memory, Knowledge, PAMHA-Safety, and PAMHA-Verify remains an external integration unless a trusted adapter is explicitly configured. In particular, no recommendation is returned without an affirmative current Safety disposition.
