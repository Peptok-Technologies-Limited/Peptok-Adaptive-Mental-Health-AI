# PAMHA Platform Architecture

> This document describes existing service and deployment boundaries. For the
> six-layer PAMHA model-development architecture—Foundation Model,
> Mental-health Specialisation, Post-training and Alignment, Safety and
> Evaluation, Data and Knowledge Infrastructure, and Research and Compute
> Infrastructure—see the
> [system architecture](architecture/PAMHA_SYSTEM_ARCHITECTURE.md) and its
> [package map](architecture/PAMHA_PACKAGE_ARCHITECTURE.md).

## Product boundary

PAMHA (Peptok Adaptive Mental Health AI) is proprietary backend intelligence infrastructure developed and owned by Peptok Technologies Limited. Its long-term technical objective is a proprietary language model whose foundation is deliberately developed for mental-health understanding alongside broad language capability; the [foundation-model roadmap](../PAMHA_FOUNDATION_MODEL_ROADMAP.md) defines this direction and its evidence gates. It is designed to provide reusable mental-wellness capabilities to multiple independent applications, digital-wellness platforms, healthcare organizations, and other authorized integrations. PAMHA is not a chatbot or end-user mental-health application.

Peptok is the first customer-facing integration and reference implementation. It does not define PAMHA's tenant model, APIs, data model, authentication, user experience, or business rules. Integrators retain control of their users, permissions, consent, data lifecycle, and presentation of outputs. These service contracts consume model and data capabilities from the six layers; they do not substitute for model training or independent evaluation.

## Capability boundaries

Capabilities are independently versioned services or packages with explicit inputs, outputs, permissions, and operational dependencies. They must not depend on another integrator's database, identity provider, UI, or product-specific behavior.

| Capability | Current repository state | Intended boundary |
| --- | --- | --- |
| PAMHA-Core | Transformer, tokenizer, training/evaluation, governed corpus preparation, tenant-scoped registry, integration contracts | Reusable foundational model and data tooling; not a user-facing application |
| PAMHA Inference | Local model registry, manifest/checkpoint/tokenizer validation, CPU/GPU-configurable loader, single-process lifecycle manager, and a synchronous authenticated WSGI reference API. No trained artifact or production deployment is present in the workspace; streaming is not implemented. | Independent model execution and serving; no conversation orchestration, safety decisions, or implicit data retention |
| PAMHA-Insights | Deterministic evidence-cited trend/topic rules, purpose-specific consent, tenant-aware REST adapter and SDK | Provisional descriptive insights over structured authorized inputs; no raw-text analysis or clinical conclusions |
| PAMHA-Score | Deterministic 13-indicator self-report scoring, insufficient-data handling, purpose-specific consent, tenant-scoped derived history/deletion, REST adapter and SDK | Provisional unvalidated measurement prototype; not a clinical or diagnostic scale |
| PAMHA-Memory | Not implemented | Optional, tenant-isolated state with explicit retention and deletion controls |
| PAMHA-Safety | Not implemented | Independent safety evaluation and escalation signals; not a substitute for clinical or emergency services |
| PAMHA-Adapt | Platform-wide module not implemented; a scoped recommendation coordinator exists in the local reference implementation | Configurable adaptation policies that do not assume a particular platform workflow |
| PAMHA-Converse | Not implemented | Optional conversational infrastructure; integrations retain their UI and user relationship |
| PAMHA-Verify | Provider-backed orchestration, category policy, evidence risk flags, auditable reports, REST routes and SDK methods | Professional-category-aware identity, qualification, registration, licence, standing, experience and reference checks |

The framework-neutral `AssessmentService` and `AssessmentProcessor` protocol in `pamha_core.integration` are the general extension boundary. PAMHA-Insights and PAMHA-Score are separate packages (`pamha_core.insights` and `pamha_core.score`) with independent engines, contracts, consent gates, and WSGI adapters. They do not depend on the Transformer or each other; Score exposes its indicator normalization definitions for compatible Insights comparisons. The Score method is deterministic and owned by Score; Insights cannot change or override it.

The versioned [PAMHA Knowledge Architecture](PAMHA_KNOWLEDGE_ARCHITECTURE.md) defines a separate governed taxonomy and local knowledge reference implementation. The implementation provides tenant-isolated SQLite storage, rights/review-gated ingestion, FTS5 keyword retrieval, optional local embeddings, a citation-checked RAG boundary, and authenticated WSGI routes; it is not a populated knowledge corpus or training input. Its Insights and Score routes remain taxonomy declarations, and no existing PAMHA module currently performs knowledge retrieval. The injected RAG safety and generation interfaces are integration boundaries, not implementations of PAMHA-Safety or clinically validated behavior.

The [PAMHA Recommendation Framework](PAMHA_RECOMMENDATION_FRAMEWORK.md) defines four structured recommendation pillars and their eligibility and provenance contracts. The separate [Recommendations reference implementation](../recommendations/README.md) provides local pillar services, a versioned API/SDK and recommendations-scoped orchestration; it is not the platform-wide Adapt module or a hosted production integration. PAMHA-Safety must override ordinary recommendations, and professional listings depend on PAMHA-Verify or an authorized verifier. Neither Safety nor Verify is operationally integrated here.

The [PAMHA Inference Stage 1 audit and architecture](pamha-inference-stage-1.md) distinguishes the existing local model-generation helper from the serving infrastructure. The [Stage 2 model registry and loading specification](pamha-inference-model-registry.md) documents the local reference registry/loader and its limits. The [Stage 8 deployment assessment](pamha-inference-stage-8.md) documents the synchronous API and current blockers; no trained checkpoint or production deployment is present in the workspace.

## Integration contract and access control

Integrations exchange versioned `AssessmentRequest` and `AssessmentResponse` objects, defined in Python and the language-neutral [assessment v1 JSON Schema](../configs/assessment-v1.schema.json). Requests identify an opaque `subject_ref`, an aware observation timestamp, explicitly requested capabilities, and JSON-compatible signals. Responses carry structured capability outputs, optional confidence, explanations, and safety flags. The service denies capabilities that are not enabled before invoking the processor. Do not put a tenant ID, direct identity, or consent assertion in the signal payload and treat it as trusted authorization.

An authentication adapter must validate credentials (for example, through the integrating organization's identity provider, scoped credentials, or mutual TLS) and construct a `TenantPrincipal` only after successful verification. `AssessmentService` checks an exact tenant match and the `assessments:submit` scope before invoking a processor. A `TenantSettingsProvider` resolves each tenant's enabled capabilities and signal-size limit; mismatched settings are rejected. `TenantDeploymentSettingsProvider` in `pamha_core.tenant_config` implements this contract for a versioned JSON configuration, with platform types for social, therapist, employee wellbeing, healthcare/wellbeing, research, third-party API, and custom deployments. These labels do not grant capabilities: each tenant must explicitly enable its assessment capabilities, and the settings provider has no role in authentication or scope assignment. Tenant identity is passed separately from user data. The WSGI adapter in `pamha_core.api` exposes `POST /v1/assessments` and requires an authenticator callback. The Python SDK in `pamha_core.client` leaves token acquisition and refresh to the integrating application. The JSON provider is static configuration only; credential issuance/rotation, identity-provider integration, dynamic tenant provisioning, and production settings/secret management remain deployment responsibilities.

The WSGI API and Python SDK expose the contracts over REST/JSON. PAMHA-Verify has separate submit and monitor scopes and uses tenant-specific category/jurisdiction settings. Every deployment must use a verifier that derives the tenant from validated credentials, apply least-privilege scopes, validate contract versions, rate-limit callers, and avoid logging signal payloads. Consent and purpose limitation must be verified against a trusted integration policy before submission; a client-supplied boolean is not proof of consent. Deploy behind TLS and a maintained production WSGI server; the standard-library WSGI server is suitable only for local development.

## Tenant isolation and storage

`DatasetRegistry` requires a tenant ID and scopes source, document, approval, and processing operations to it. Existing SQLite tables are migrated by assigning rows without a tenant column to `local`. Prepared-corpus outputs use an opaque tenant-scope directory and include its hash in the versioned manifest rather than a tenant name. The tenant filters and opaque directory reduce accidental cross-tenant access and naming collisions.

The SQLite registry is an application-level development/single-service store, not a hostile-code or database authorization boundary. Production deployments must prevent integrations from connecting directly to storage and use isolated per-tenant stores or a database with enforced row-level security and tenant-aware foreign keys. Raw files, review evidence, model state, caches, logs, backups, and deletion workflows require the same tenant boundary; scoping the registry alone does not isolate those systems.

Tenant-specific capability enablement, measurement permissions, retention, region, safety policy, and model/version selection belong in validated deployment configuration, not hardcoded platform branches. Configuration changes must be auditable and must not weaken authentication or tenant isolation. The current modules inject credential verifiers and consent verifiers but do not implement credential issuance, consent-management UI, or a production settings/secret service.

## Data control and output use

Only send the minimum information authorized for the requested capability. Prefer pseudonymous subject references and avoid direct identifiers. The integrating platform remains the controller of user permissions and the user-facing experience; PAMHA must not silently broaden purposes, retain input by default, or make decisions on a user's behalf. Each deployment must define retention, deletion propagation, data residency, access logging, incident handling, and model-improvement opt-in separately.

Outputs must identify their capability and version, distinguish model-derived estimates from facts, include meaningful explanations and limitations, and expose safety signals in a machine-readable form. PAMHA-Verify reports provider status separately from AI risk codes, flags unverified evidence, and never gives a final practitioner approval. The integrating organization must retain the report in its tenant-isolated audit system and apply its own access, retention, and human-review policy. Other wellness outputs are not diagnoses or a replacement for qualified care. Integrators decide how outputs are presented and when human review or escalation is appropriate.

## Deployment progression

Before a production multi-platform launch, add a credential-verifying API gateway, durable tenant configuration and secret management, production storage with enforced tenant isolation, contract-level compatibility tests, operational audit/retention controls, and separately packaged deployment images for each capability. Verify isolation across requests, background jobs, caches, object storage, logs, backups, and deletion paths. Add human-reviewed safety escalation and a scheduled score/monitoring workflow where required. No deployment should expose the current SQLite registry or infer authorization from a tenant ID supplied by a caller. Score and Insights have no model/psychometric validation, no built-in crisis detection, no background scheduler, and no data-at-rest encryption in this repository.