# Peptok–PAMHA Integration Gap Analysis

## Current observed integration

Peptok's API contains a `PamhaClientService` with calls for:

- `POST /v1/insights/generate`
- `POST /v1/recommendations/generate`
- `POST /v1/recommendations/privacy`
- `POST /v1/generations` for generic model generation

The client uses bearer credentials, request/response validation, request/response byte caps and timeouts. Its existence proves a code path, not a reachable PAMHA deployment. The audit found no evidence that these requests reach a live PAMHA instance with compatible production services and a validated model.

### Serving implementation reconciliation

There are two different local serving artifacts. **PeptokApps** contains `pamha/serving/src/peptok_pamha/app.py`, a FastAPI app with only `GET /health`; its own description says model inference is not implemented. **PAMHA-Core** does not use FastAPI: it has a WSGI platform gateway (`src/pamha_core/platform_api.py`) which dispatches mounted service apps, reports `/v1/capabilities` and `/v1/engines`, and marks version/correlation headers. `src/pamha_core/intelligence/runtime.py` composes ten engine operations, and the stricter platform factory requires `inference`, `engines`, `knowledge` and `recommendations`.

Thus, it would be inaccurate to say PAMHA-Core has no API implementation. It is also inaccurate to treat the Peptok health-only FastAPI stub as an operational PAMHA API. The actual gap is configuration, deployment, contract compatibility and operational proof of the PAMHA-Core services that Peptok calls.

The Wellbeing service stores Peptok observations and consent, then sends an opaque subject reference, consent reference, selected check-in observations and time window. It rechecks insight consent before recording the completed report. For recommendation consent, it checks active consent and handles revocation during remote processing by requesting remote erasure. These are useful application safeguards; they do not prove that the remote service authenticates the same tenant, interprets the same purpose, retains no excess data, or completes erasure.

PeptokAI calls generic generation only after safety checks. Its safety service is deliberately unconfigured and returns service unavailable. The root `AppModule` registers Wellbeing but not `PeptokAiModule`; the source call path is therefore not an active root API workflow in the inspected configuration.

## Gaps and required resolutions

| Area | Observed gap | Required resolution and owner |
|---|---|---|
| Reachability / environment | Client configuration is optional and fails closed if absent. No live compatible deployment was verified. The Peptok-bundled `pamha/serving` app provides health behavior only, not the intelligence/Insights contract. | Platform owner identifies a real deployment, environment, service owner, base URL, credentials, data region, health/readiness and incident contact. Run authenticated smoke tests against that deployment. |
| API composition | PAMHA-Core has WSGI composition and distinct APIs already, but no verified live deployment serving Peptok's expected Insights, recommendation, privacy and inference routes together. `create_intelligence_wsgi_app` requires exactly ten engine providers; the full platform factory requires the core platform apps. The separate Peptok FastAPI app only answers `/health`. | PAMHA deployer publishes a versioned contract and capability/readiness report listing configured routes, provider/model readiness and unavailable services. Verify all Peptok calls against this deployment; do not mark a process health check as API readiness. |
| Authentication | Peptok uses a bearer token. PAMHA authenticators produce tenant principals and enforce scopes. No trusted identity-provider bridge, token audience/issuer contract, rotation mechanism or tenant mapping was evidenced across the boundary. | Joint security design: client-credentials or equivalent service auth, audience/issuer, short-lived secret rotation, tenant allowlist, subject pseudonymization, scope/purpose enforcement and mTLS/network policy as appropriate. Never forward a user session token as service authentication. |
| Identity and tenant | Peptok sends an opaque `subject_ref` and `consent_ref`; tenant identity is derived from the authenticated PAMHA principal. Peptok does not send an explicit tenant field in the current Insights body. | Define stable tenant mapping on authenticated principal, opaque subject derivation/rotation, subject collision isolation and cross-tenant denial tests. Avoid sending direct personal identifiers. |
| Consent / purpose | Peptok owns consent UX and records purpose values such as `WELLBEING_INSIGHTS` and `RECOMMENDATION_PERSONALIZATION`; PAMHA has separate purpose/scope checks. | Publish an exact purpose-to-scope mapping, consent version, issued/revoked time, expiry, allowed fields, retention, withdrawal behavior and audit receipt. PAMHA must reject absent, wrong-purpose, expired or revoked consent; Peptok remains the source of consent truth. |
| Insights payload | Peptok's strict `v1` request sends up to 500 direct-report observations and no `include_journal_analysis` or `include_habit_analysis` flags. PAMHA's API supports those optional flags, defaulting false. | Preserve explicit flags in a versioned schema and default off. Add a specific, user-controlled journaling/habit path only after separate data and safety approval. |
| Longitudinal window | Peptok's query selects only observations from `asOf - periodDays` through `asOf`; PAMHA trend code compares the selected period with the preceding period. The remote request therefore cannot produce a valid two-window trend from the observed Peptok call alone. | Either send the minimum authorized comparison-window observations or define a PAMHA-held state contract with retention, correction, revocation and deletion. Do not silently persist extra history. Add tests proving expected windows. |
| Response contract | Peptok validates its own `v1` response, requiring a numeric confidence and particular fields. PAMHA serializers include `tenant_id`; Peptok response schemas are permissive for extra response keys, but different strictness/null handling and recommendation-specific fields still need executable contract tests. | Generate/compare schemas from a single versioned OpenAPI or shared contract. Test null, unknown, missing, out-of-range and future-version fields for every endpoint. Document compatibility policy and rollout window. |
| Timeout / retries / idempotency | Client configures timeouts and limits; no shared request idempotency/correlation and retry semantics are evidenced. Remote retries can duplicate analysis or create ambiguous deletion state. | Add idempotency keys and trace IDs; define retryable errors, backoff, request expiry, duplicate behavior and cancellation. Never retry generation in a way that stores or charges twice without idempotency. |
| Errors and fallback | Client converts upstream failures to service errors. Recommendation erasure can return pending states. No product-level user messaging or operational queue evidence proves timely completion. | Define `unavailable`, `withheld`, `invalid`, `revoked`, `pending_erasure` and `complete` semantics. Fail closed; do not substitute a generic or cached result as a success. Track deletion retries to terminal status. |
| Data minimization | Check-in route sends opaque IDs, coded indicators and numeric values; recommendation route sends selected pillars and no user facts. This is a good minimal baseline. | Preserve; add schema allowlists, payload logging redaction and egress tests. Do not include names, messages, full journal text or social history by default. |
| Audit / traceability | Peptok writes audit events for local generation. PAMHA has engine request context and its own audit boundaries. | Correlate both sides using non-PII request ID, record model/methodology/contract versions, purpose and outcome category; keep raw user text out of logs. Define who can access traces and retention. |
| Erasure | Peptok exposes recommendation privacy erasure and locally handles remote pending status. No common deletion API/receipt for every PAMHA subsystem or all future journal/state paths was evidenced. | Define data inventory by purpose and service; propagate subject deletion/retraction to caches, history, indexes, logs where legally permitted, and provider subprocessors. Return verifiable completion or persistent pending/error state. |
| Capability discovery | PAMHA-Core exposes catalogs through `/v1/capabilities` and `/v1/engines`; mounted status reflects composition, not necessarily provider/model health or tenant entitlement. Peptok client uses fixed endpoints and does not consult the catalogs. | Extend/use capability metadata to represent actual configured/readiness state and version; Peptok gates workflows on the enabled capability and current readiness, not URL existence. |
| Timeouts, retries and circuit breakers | PAMHA has route-specific mechanisms: recommendation SDK timeout/retries and a circuit-breaker primitive; inference has queue/generation timeout settings. No uniform end-to-end policy across APIs/dependencies was verified. | Define request deadline budgets, safe retry classes, idempotency, cancellation and dependency breakers per route; expose retry/breaker outcomes. Do not retry side effects without idempotency. |
| Idempotency | Correlation/request IDs exist and deletion has a retryable request lifecycle; this is not a general API idempotency contract for generation or recommendations. | Define durable per-operation keys and duplicate response behavior where retries can repeat side effects or charges; test concurrent duplicate requests. |
| Logging and observability | Platform propagates correlation IDs; inference has structured safe-field logging and metrics. No production SLO or cross-system trace/dashboard was verified. | Joint dashboards for availability, latency, error/withheld rates, safety review, tenant-scoped volume, erasure queue and model version. Avoid content/subject IDs in metric labels; trace context across services and providers. |

## Canonical request / response contract requirements

Each intelligence API must define:

1. `contract_version`, request/correlation ID, authenticated tenant context and opaque subject reference.
2. Exact `purpose`, consent reference/version and the validated revocation semantics.
3. Allowlisted evidence with stable evidence references, origin/provenance, event timestamp, locale/timezone only where needed, and bounded size/count.
4. Explicit opt-in flags for each optional data modality; omitted means disabled.
5. Methodology/model/provider versions, output classification (`direct_report` vs `inferred`), uncertainty, limitations, abstention and evidence links.
6. Explicit result state (`available`, `withheld`, `unavailable`), rather than empty/success-shaped fallback.
7. Retention and deletion contract, idempotency, rate limits, response expiry and compatibility rules.

Do not pass free text through the check-in API. Journaling and conversation are distinct high-sensitivity endpoints with separate purposes and acceptance gates.

## Minimum end-to-end integration proof

The integration cannot be declared complete until a clean synthetic test environment demonstrates: service authentication and tenant separation; explicit consent accepted and revocation rejected; a valid Insights request and response; malformed/unknown schema rejected; one-period and two-period behavior correct; no unauthorized modality processing; recommendation catalogue references resolved only by Peptok; all service errors surfaced without fallback; privacy deletion reaches terminal completion; and each side can correlate the same non-identifying request ID. A separate PeptokAI gate is required before that module is registered.

## Evidence paths

- Peptok: `D:\Abibama Technologies Projects\peptok\PeptokApps\apps\api\src\modules\pamha-client\pamha-client.service.ts`, `...\wellbeing\wellbeing.service.ts`, `...\wellbeing\wellbeing.controller.ts`, `...\peptok-ai\peptok-ai.service.ts`, `...\peptok-ai\peptok-ai-safety.service.ts`, `...\app.module.ts`, `D:\Abibama Technologies Projects\peptok\PeptokApps\packages\pamha-contract\src\insights.ts`.
- PAMHA: `src/pamha_core/insights/api.py`, `src/pamha_core/insights/service.py`, `src/pamha_core/insights/engine.py`, `src/pamha_core/intelligence/runtime.py`, `src/pamha_core/intelligence/api.py`, `src/pamha_core/platform_api.py`, `src/pamha_core/inference/api.py`.
