# Recommendation architecture

## Scope

Stages 1-4 establish taxonomy, data contracts, typed models, validation, an in-memory approval workflow, pillar services, a local SQLite repository, a versioned WSGI adapter, and a safety-gated recommendation-intelligence reference engine. This is not a production deployment: external PAMHA module adapters and providers are not installed, and no UI is included. Integrators retain authentication, consent decisions, content sources, presentation, and business rules.

The recommendation boundary returns platform-neutral records that reference resources through opaque IDs. A consuming platform resolves those references to its own permitted content or service. PAMHA must not require Peptok-specific resources or infrastructure.

## Service ownership and deployment

The four pillars are independent services with their own domain responsibilities, eligibility rules, records, and lifecycle. PAMHA-Adapt is the coordinator: it requests eligible candidates through pillar contracts, applies cross-pillar context and policy, and returns a coordinated response. Adapt does not become the owner of pillar catalogues or workflows, and a pillar remains usable without Adapt.

`recommendation-bundle.schema.json` defines an interoperable transport envelope for a recommendation and its pillar-specific details; it does not prescribe a shared database, process, or deployment unit. The current WSGI reference application composes all four service objects in one host for convenience. That implementation choice is not an architectural dependency. Production integrations may deploy and license pillar services independently and connect them to Adapt through versioned APIs or SDK contracts.

## Logical flow and implementation boundary

1. The WSGI adapter authenticates through the host integration and derives tenant/scopes from a trusted `TenantPrincipal`.
2. Service methods validate payloads and apply tenant-scoped permissions; private operations additionally require injected purpose-specific consent verification.
3. Pillar services maintain catalog, coping, professional, and group records with version checks and metadata-only audit events in the SQLite reference repository.
4. Content, professional, facilitator, booking, referral, and Safety/handoff gates use injected provider interfaces where configured. Without an adapter, these services do not claim a live external operation.
5. PAMHA-Adapt's reference orchestrator verifies personalization consent, combines normalized request facts and optional trusted context-source adapters, and rejects stale or unconsented facts. Raw journal and conversation narratives are not accepted.
6. It requires a current affirmative PAMHA-Safety decision; absent, failed, malformed, or stale decisions fail closed. Withholding/escalation decisions return no ordinary recommendations.
7. Each independently owned pillar service provides candidates and enforces its domain gates: content rights/lifecycle, coping population, current professional verification, and support-group moderation/age. Adapt applies cross-pillar user/platform policy before ranking.
8. The deterministic reference ranker applies unweighted factor matching and pillar-diverse selection. Its relevance score is a heuristic, not calibrated confidence, clinical urgency, or effectiveness.
9. Recommendation, decision, preference, and feedback records are tenant-scoped and retention-bounded in the reference repository. The integrator resolves opaque resource references and presents them.

Unknown eligibility is not approval. Safety checks and eligibility are gates, not weights in a relevance score. Relative priority is not clinical urgency or risk. Relevance, confidence, engagement, and clinical effectiveness are separate concepts.

## Boundaries and failure behavior

If consent, source rights, review state, age/locale fit, verification freshness, or Safety disposition cannot be established, the relevant candidate is not eligible. Missing context must not be inferred. Adapter failures must be surfaced to the integrator rather than converted to a fabricated recommendation or safety clearance.

An escalation is not an ordinary result selected by a ranking algorithm. A future Safety-authorized escalation contract must identify the policy decision and verified handoff destination, and must not promise a human response unless the receiving service confirms it.

The approval workflow is an executable in-memory reference implementation. It is not durable across process restarts and does not authenticate approval actors. The SQLite repository persists pillar and intelligence records, but stores JSON without encryption at rest. This shared local reference backend does not change the independent ownership boundary described above. Production use requires an external identity/authorization adapter, encrypted durable storage, operational controls, and security/privacy review. See the [intelligence architecture](../intelligence/architecture.md) for engine details.

## Versioning

Pillar/category/subcategory/type IDs are stable taxonomy identifiers. Schema and taxonomy versions evolve independently. Breaking record changes require a contract-version change and migration; old records must retain their original version and provenance. Resource changes, license changes, professional verification expiry, and group status changes invalidate dependent eligibility and cached references.
