# PAMHA Modular Intelligence Systems

## Architecture decision

PAMHA is one platform-independent backend intelligence backbone. The ten systems below are bounded internal services and API contracts, not ten applications, products, or independently user-facing chatbots. They can be hosted together or split operationally later without changing their domain ownership. Peptok is the primary integration; third-party platforms use the same tenant-scoped contracts.

The machine-readable registry is [`engine_catalog.json`](../src/pamha_core/engine_catalog.json), served by `GET /v1/engines` and `GET /v1/engines/{system_id}`. It records maturity, ownership, current versus related routes, proposed routes, dependencies, shared infrastructure, and limitations. `mounted_services` means that a related WSGI adapter was supplied to the composition gateway; it does not mean the engine is complete, healthy, clinically validated, or ready for production.

## Ten bounded systems

| System | Responsibility and ownership | Current API boundary | Target API boundary |
| --- | --- | --- | --- |
| **Mental Health Knowledge Engine** | Own structured terminology, evidence, knowledge relationships, provenance, review, and retrieval. Reuse [`pamha_core.knowledge`](../src/pamha_core/knowledge/) and its governed repository; do not create a second knowledge store. | `/v1/knowledge/*`; `/v1/admin/knowledge/*` | Extend `/v1/knowledge/*` for governed relationship queries. |
| **Mental Health Reasoning Engine** | Own contextual, explainable analysis with uncertainty and missing-information reporting. Must not diagnose or infer confirmed conditions from symptoms. | `POST /v1/engines/mental_health_reasoning/analyses`; generic generations and Knowledge answer routes remain separate. | Optional domain alias: `POST /v1/reasoning/analyses` |
| **Emotional Intelligence Engine** | Own interpretation of specifically authorized emotional signals and their context. Distinguish reported emotions from model-inferred indicators. | `POST /v1/engines/emotional_intelligence/interpretations`; Insights’ structured trends remain separate. | Optional domain alias: `POST /v1/emotions/interpretations` |
| **Assessment Engine** | Own structured assessment execution, instrument versions, scoring semantics, and bounded result interpretation. Reuse the generic assessment contracts and Score implementation. | `/v1/assessments`; `/v1/scores/*`; `POST /v1/engines/assessment/assessments` | Keep these contracts; add validated instruments only after rights and clinical/psychometric review. |
| **Longitudinal Intelligence Engine** | Own time-bounded changes, trends, corrections, evidence classes, and longitudinal insight access. Reuse the State Model and Insights rather than duplicating them. | `POST /v1/insights/generate`; engine routes for observation, retraction, snapshot, and subject erasure; Score history is a related Assessment API. | Continue versioned storage migrations and production database integration. |
| **Recommendation Engine** | Own eligibility, ranking, explanation, preference, and feedback for resources and support options. Reuse [`pamha_core.recommendations`](../src/pamha_core/recommendations/). | `/v1/recommendations/*`; `POST /v1/engines/recommendation/recommendations` | Evolve existing routes; consume knowledge, risk, longitudinal, and social-support contracts. |
| **Risk Intelligence Engine** | Own scoped risk decisions, fail-closed gating, and escalation contracts; use validated assessors and host-approved workflows. | `POST /v1/engines/risk_intelligence/assessments`; validates external decisions and dispatches escalation only through an injected host router. It is not a detector. | Configure and operationally validate the host router, assessor, and response workflow for each deployment. |
| **Clinical Intelligence Engine** | Provide verified professionals with reviewable summaries, preparation, evidence, and assessment prompts while preserving professional judgment. | `POST /v1/engines/clinical_intelligence/summaries`; provider-gated and requires verified professional authorization. | Preparation and other governed workflow routes. |
| **Social Support Intelligence Engine** | Apply explicit Social Support Theory categories, optionally use consented State Model context, and explain deterministic support-group matches. Reuse existing support-group services instead of rebuilding their catalogs. | `POST /v1/engines/social_support/matches`; saved context is opt-in and requires separate State Model read scope and longitudinal-state consent. | Populate and verify local support options; build referral and connection operations and evaluate the matching rules in deployment. |
| **Enterprise Intelligence Engine** | Own privacy-preserving aggregate workforce/programme analysis, never individual-level mental-health monitoring. | `POST /v1/engines/enterprise_intelligence/insights`; aggregate-provider gated. | Programme evaluations after separate privacy and disclosure-risk review. |

Engine service operations are exposed under `/v1/engines/{engine_id}/...` when the ten-engine app is configured and mounted. The domain-oriented route names in the target column remain compatibility/design targets unless the catalog lists them as current routes. Catalog presence or a mounted API does not imply a provider is configured, an operation is available, or clinical validation has occurred.

## Shared platform infrastructure

Systems share infrastructure through stable interfaces; they do not share domain tables or bypass one another's authorization:

- **Model runtime:** existing model/inference packages. The shared `EngineInference` adapter calls the registry-backed `InferenceService` with pinned per-engine model versions, tenant identity, request correlation, bounded deterministic generation, and the inference gateway's tenant/model authorization and quota checks. Built-in structured providers currently cover Reasoning, Emotion, and grounded Knowledge answers; the other engines retain their deterministic or provider-owned responsibilities.
- **Knowledge and evidence:** the Knowledge Engine is the authoritative owner of governed knowledge and provenance. Other engines request relevant evidence through its API.
- **Identity, tenant authorization, and consent:** use verified `TenantPrincipal`, least-privilege scopes, tenant-derived identity, and purpose-specific consent. Never trust a body-supplied tenant ID or consent assertion.
- **Safety and policy:** Risk decisions gate eligible downstream actions. Missing, stale, invalid, or unavailable safety assessment must not result in ordinary advice shaped as a safe fallback.
- **Audit, correlation, and privacy:** retain opaque correlation references and operational metadata; avoid raw conversation/journal content in logs. Provide correction, retention, and deletion propagation for stored subject data.
- **Intelligence orchestration:** a thin platform orchestration layer calls the bounded services. It may compose a user workflow but does not become an owner of their logic or data.

The composition API in [`platform_api.py`](../src/pamha_core/platform_api.py) routes already-built WSGI apps and exposes the capability and ten-system catalogs. It is not a service locator, identity provider, global quota system, or production API gateway. Each mounted app continues to enforce its own scopes. The existing [developer API foundation](PAMHA_DEVELOPER_API.md) documents those limits.

The shared [`pamha_core.intelligence.contracts`](../src/pamha_core/intelligence/contracts.py) package now defines a trusted engine-call context, common result envelope, scope check, and purpose-specific consent interface. Score, Recommendation, and the State Model reuse its consent-verifier protocol while retaining their existing v1 APIs. The new envelope is for internal/new engine contracts; legacy wire responses are not silently changed. Scope/error/request-ID migration across all existing adapters remains a staged compatibility task.

The new [`intelligence.api`](../src/pamha_core/intelligence/api.py) mounts versioned engine operations behind bearer authentication, per-tenant rate limits, operation-specific scopes, and purpose-specific consent. It derives tenant identity from the authenticated principal, rejects unknown request fields, returns a common response envelope, and exposes the configured operation contract at `/v1/engine-openapi.json`. [`create_intelligence_wsgi_app`](../src/pamha_core/intelligence/runtime.py) requires exactly the ten registered engine services and checks route ownership before serving. Mount this app as `engines` in the composition gateway; the discovery routes remain separate. The default limiter is process-local and must be replaced with a shared production limiter for multi-worker deployments.

### Central model-inference integration

`pamha_core.intelligence.create_model_backed_providers()` builds one shared inference adapter and pinned providers for Reasoning, Emotion, and Knowledge answer generation. It does not construct a second model runtime or select an unpinned active model. The deployment must supply the existing registry-backed `InferenceService`, a model ID/version binding for each of those engines, and its normal tenant/model authorization configuration:

```python
from pamha_core.intelligence import (
    EngineModelBinding,
    create_model_backed_providers,
)
from pamha_core.intelligence.engines import (
    EmotionEngine,
    MentalHealthKnowledgeEngine,
    ReasoningEngine,
)
from pamha_core.knowledge import KnowledgeRAG

providers = create_model_backed_providers(inference_service, {
    "mental_health_reasoning": EngineModelBinding(
        "mental_health_reasoning", model_id, model_version,
    ),
    "emotional_intelligence": EngineModelBinding(
        "emotional_intelligence", model_id, model_version,
    ),
    "mental_health_knowledge": EngineModelBinding(
        "mental_health_knowledge", model_id, model_version,
    ),
})
reasoning_engine = ReasoningEngine(providers.reasoning, consent_verifier)
emotion_engine = EmotionEngine(providers.emotion, consent_verifier)
knowledge_engine = MentalHealthKnowledgeEngine(
    knowledge_repository,
    KnowledgeRAG(knowledge_repository, safety_gate, providers.knowledge_answers),
    consent_verifier,
    escalation_router,
)
```

Reasoning and Emotion still require their existing subject consent and scopes. Grounded Knowledge answers require `KnowledgeRAG` and the same purpose-specific consent verifier across API and engine entry points; the safety gate runs before retrieval or generation, and generated answers must cite only retrieved, permissioned chunks. Escalations use an injected host-owned workflow that durably persists receipts and retry state, and reports dispatch and human acknowledgement separately. The repository defines and calls this adapter contract but does not ship a host workflow implementation; do not enable user-facing escalation without one. Model outputs are parsed as strict JSON and then checked against the engine's existing bounded labels, evidence references, and response contracts. The inference adapter does not bypass tenant model access, tenant grants, quotas, or request-capacity checks.

Do not invoke generative inference for state writes/retractions/erasure, validated assessment scoring, deterministic recommendation ranking, or final risk decisions. Those operations must remain owned by their authoritative services. In particular, PAMHA model output is not a crisis detector or replacement for the external risk assessor. No model binding is configured by default, and this repository does not certify any model for clinical use; unconfigured inference-dependent calls fail unavailable rather than returning synthetic results.

Engine requests use a top-level `contract_version`, optional subject/consent references as required by the route, and a domain-owned `data` object. Consent purpose and required scope are fixed by the server-side operation configuration, never supplied by the request. Missing providers must return unavailable or withhold; the framework does not fabricate a successful engine result.

## Dependency direction

The target dependency graph is a directed acyclic graph. Arrows below mean “consumes a versioned contract from”:

```mermaid
flowchart LR
    Knowledge --> Risk
    Knowledge --> Reasoning
    Risk --> Reasoning
    Knowledge --> Emotional
    Risk --> Emotional
    Assessment --> Longitudinal
    Emotional --> Longitudinal
    Knowledge --> SocialSupport
    Risk --> SocialSupport
    Knowledge --> Recommendation
    Longitudinal --> Recommendation
    Risk --> Recommendation
    SocialSupport --> Recommendation
    Knowledge --> Clinical
    Reasoning --> Clinical
    Assessment --> Clinical
    Longitudinal --> Clinical
    Risk --> Clinical
    Longitudinal --> Enterprise
    Recommendation --> Enterprise
```

In the diagram, recommendation consumes the independently owned Social Support API; Social Support does not call back into Recommendation. Enterprise consumes only policy-approved aggregates, not individual records. Clinical Intelligence may request authorized evidence from several engines but cannot change their stored observations, scores, or risk decisions. A production dependency graph should be validated as acyclic when service contracts are implemented.

Current code dependencies differ from this target. For example, Insights currently imports Score definitions, Risk/Safety adapts a recommendation safety contract, and support-group/professional services are embedded in Recommendations. Keep these links explicit and introduce versioned interfaces before extracting ownership; do not move or duplicate code just to make the package tree resemble the target diagram.

## API and data contract rules

1. Keep all existing v1 routes and schemas compatible. New routes are additive; breaking changes require a new version.
2. Each engine owns its request/response schema, validation, authorization scope, and domain-specific error codes. Cross-engine calls pass typed, minimal contracts rather than raw profile or journal data.
3. Use an opaque `subject_ref` only where necessary. Tenant identity comes from authentication. Every subject-level request must verify consent, purpose, and role/scope before data access.
4. Separate direct reports, platform observations, professional evidence, and model-inferred values. Include provenance, method/version, uncertainty, limitations, and correction/deletion references where relevant.
5. Do not equate indicators with diagnoses, convert aggregate enterprise patterns into individual judgments, or treat a ranking score as clinical suitability.
6. Require clinical review and jurisdiction/rights checks for instruments, clinical references, escalation content, and professional workflows. A catalog entry or API scope is not clinical approval.
7. Prefer in-process service interfaces and the existing composition gateway initially. Split deployment units only for demonstrated scaling, security, or availability needs.

## Incremental implementation roadmap

### Stage 1 — System registry and architecture boundaries

**Implemented in this change:** machine-readable ten-system catalog, `GET /v1/engines`, `GET /v1/engines/{system_id}`, OpenAPI descriptions, and this responsibility/dependency map. Existing capability discovery at `/v1/capabilities` remains compatible.

**Acceptance:** the catalog has exactly ten stable IDs; every system identifies maturity, ownership, current/related/proposed routes, dependencies, shared services, and limitations; tests verify route responses and app-mount reporting.

### Stage 2 — Shared service contract baseline

Standardize typed identity, consent/purpose, request correlation, versioning, errors, audit metadata, and scope documentation across existing adapters. The shared typed engine context/response and consent-verifier protocol are now in place. Continue migrating the individual adapters without changing existing v1 response bodies; add compatibility tests before any envelope changes. The current modules do not yet have fully uniform errors or a global API gateway.

### Stage 3 — Stabilize existing Knowledge, Assessment, Longitudinal, and Recommendation services

Keep the current Knowledge repository, generic Assessment service, Score, Insights, State Model, and Recommendation implementation. Define explicit interfaces between them; move Insights under the Longitudinal ownership boundary without changing its existing import or route until compatibility coverage exists. A tenant-scoped SQLite repository now persists minimized observations and retractions for local development/testing. Production persistence still requires an encrypted, access-isolated database backend and reviewed migration/deletion operations; SQLite is blocked outside local/test environments.

**Gate:** tests cover permissions, consent revocation, cross-tenant access, provenance, correction/deletion, and v1 compatibility.

### Stage 4 — Deliver Risk Intelligence before expanding model-backed advice

**Implemented boundary:** the Risk Intelligence Engine consumes a fresh, external safety-assessor decision and fails closed when it is missing, stale, invalid, or withholding. For an escalation decision it invokes an injected host-owned router with opaque references only; if routing is absent, fails, or returns an invalid receipt, the engine reports unavailable. A routing receipt is not confirmation of human acknowledgement or response. The engine does not detect crisis indicators, diagnose, or provide emergency dispatch. A validated assessor and a configured, staffed, jurisdiction-appropriate host workflow remain deployment responsibilities.

**Gate:** unavailable/stale/invalid assessments cannot yield ordinary generated advice; test assessor and host escalation paths end to end in each deployment. Do not claim crisis detection before a validated detector and operational escalation service exist.

### Stage 5 — Add Social Support as a bounded contract

**Implemented boundary:** `/v1/engines/social_support/matches` applies explicit emotional, instrumental, informational, and appraisal support categories; optionally reads current direct-report/user-preference codes from the consent-gated State Model; and returns eligible opaque references with structured matching factors and deterministic rank. Current request values override memory. It does not infer a support type from free text, expose narratives, duplicate catalogs, or implement referral/connection workflows. The ranker is neither a clinical judgment nor evidence of benefit.

**Gate:** recommendation and Social Support contracts are independently testable and cannot bypass verification, consent, or safety rules. Deployment must configure verified resources, user-facing consent controls, and any human referral workflow; matching rules require evaluation before outcome claims.

### Stage 6 — Implement Reasoning and Emotional Intelligence

**Implemented boundary:** Reasoning and Emotional Intelligence operations accept consented, referenced input and abstain when central inference or trusted model bindings are missing. Built-in adapters parse structured outputs, constrain reasoning to non-diagnostic relation codes and cited evidence references, restrict affect to a controlled label set, and preserve the distinction from user-reported labels. No clinically evaluated model binding is supplied. Define missing-information handling, abstention, uncertainty, demographic fairness, and clinical safety evaluations before enabling integrations.

**Gate:** independent evaluation on governed test cases, explicit non-diagnostic limits, and regression tests for sensitive inference and unsupported claims.

### Stage 7 — Add Clinical Intelligence

**Implemented boundary:** `/v1/engines/clinical_intelligence/summaries` delegates to a configured review-artifact provider and returns only an opaque artifact reference tied to requested evidence. It requires a verified clinical role and subject consent; human review is mandatory, and there is no autonomous diagnosis or filing. The provider and jurisdiction-specific workflow remain deployment responsibilities.

### Stage 8 — Add Enterprise Intelligence

**Implemented boundary:** `/v1/engines/enterprise_intelligence/insights` accepts tenant-scoped metric codes only, requires a privileged role and purpose-specific scope, suppresses cohorts below the configured minimum, and never accepts a subject reference. The provider and disclosure-risk controls are not supplied; no individual-level assessment, risk, or longitudinal records may be exposed.

**Gate:** privacy review and re-identification testing precede any enterprise data release.

## Current implementation scope

The ten-engine runtime and authenticated operation API compose dedicated engine services with existing Knowledge, Assessment, Longitudinal, and Recommendation implementations. Central inference is currently wired to Reasoning, Emotion, and consented, safety-gated Knowledge answers; it is not called indiscriminately for every engine operation. Other provider-backed systems remain unavailable until their required trusted providers are configured. This integration does not claim clinical validation, crisis detection, production privacy review, an active model deployment, or deployment readiness. The runtime catalog tracks maturity and routes in [`engine_catalog.json`](../src/pamha_core/engine_catalog.json); API discovery remains in [`platform_api_openapi.json`](../src/pamha_core/platform_api_openapi.json), and configured engine operations are described at `/v1/engine-openapi.json`.
