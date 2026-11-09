# External platform integration

## What is available

The repository includes a versioned WSGI integration boundary at `/v1/recommendations`, a server-side Python SDK, and example client programs. The SDK calls existing recommendation generation, refresh, retrieval, explanation, history, preference, dismissal, feedback, reset, status, liveness, evaluation-event, and tenant-report operations. Generation invokes the PAMHA-Adapt coordinator injected into the WSGI application; it does not return built-in demo resources.

The four pillars remain independent services. PAMHA-Adapt coordinates their existing service contracts. An integrating platform owns its user interface, pseudonymous identity mapping, authentication lifecycle, consent records, and any source catalogues it contributes.

## Not included in this stage

There is no self-service tenant registration API, tenant credential issuance/rotation endpoint, built-in API-key database, persisted user registry, consent creation/withdrawal API, billing service, or production rate limiter. A consent-gated reference evaluation-event and aggregate-report API is documented below, but it does not replace production usage analytics. An operator must provision tenant identity, scopes, active/inactive policy, and a trusted bearer-token authenticator outside this API. Tenant policies are provided to the engine by the configured policy provider. Consent references are verified by the injected purpose-specific consent provider.

Do not treat the local SQLite implementation as a production multi-customer deployment. It does not encrypt data at rest. Production must use appropriate durable encrypted storage, TLS, a maintained WSGI server, platform-side rate limiting, monitored provider adapters, backups, retention/deletion propagation, and security/privacy review.

## Server-side Python SDK

The repository is Python-first and has no TypeScript toolchain or package. The supported SDK is therefore Python and uses the standard library only:

```python
from pamha_core.recommendations import PAMHAClient

client = PAMHAClient(
    "https://pamha.example",
    token=server_side_token,  # Load from a server secret manager.
)
result = client.generate({
    "subject_ref": "platform-user:opaque",
    "consent_ref": "consent:opaque",
    "focus_pillars": ["REC-001", "REC-002"],
    "facts": [],
})
```

`subject_ref` is an opaque tenant-local reference supplied by the platform; it is not registered at PAMHA. The platform must obtain and verify consent through its own consent authority, and PAMHA must independently authorize the supplied reference through its configured consent provider. The SDK never stores credentials on disk. Keep its bearer token on a trusted server; never bundle it in browser or mobile application code. For local development only, `allow_insecure_http=True` permits loopback HTTP.

The client uses a configurable timeout, bounded retries for GET requests only, typed API/connection exceptions, and an optional request-metadata event hook. It does not automatically retry writes, which could create duplicate records or feedback.

## Executable examples

The local synthetic [sandbox demo](../commercial/developer-sandbox.md) uses the actual WSGI API and SDK but is not an external customer environment. Deploy-again examples under `examples/` call the same implemented SDK operations and public API contract. They require a real PAMHA base URL, a provisioned tenant bearer token, a platform-owned opaque user reference, and a consent reference accepted by the configured consent provider. A platform policy must enable the requested pillars. No deploy-again example embeds test credentials or returns demonstration recommendations.

- `generic_platform.py`: requests configured pillars for a pseudonymous external user.
- `wellness_platform.py`: requests Content and Coping Tools only.
- `peptok_reference.py`: invokes the generic flow with environment-supplied values; it receives no privileged core behavior.

Examples are deploy-against scripts, not live integrations. Without an operational PAMHA endpoint and valid tenant configuration/provider adapters, they cannot complete a production recommendation request.

The examples read `PAMHA_BASE_URL`, `PAMHA_API_TOKEN`, `PAMHA_SUBJECT_REF`, `PAMHA_CONSENT_REF`, and `PAMHA_USER_REPORTED_NEEDS` from the process environment. `PAMHA_USER_REPORTED_NEEDS` accepts comma-separated, platform-normalized identifier codes, not narrative text. `PAMHA_AGE` is optional and should be provided only when the platform has permission and age is necessary to evaluate a resource's eligibility. `PAMHA_FOCUS_PILLARS` optionally overrides the generic example's all-pillar default. `PAMHA_ALLOW_INSECURE_HTTP=1` works only for loopback development.

## Implemented API paths

The API keeps the existing route prefix `/v1/recommendations` rather than introducing a duplicate `/api/v1` surface:

- `POST /generate`, `POST /refresh`
- `GET /{recommendation_id}`, `GET /{recommendation_id}/explain`
- `GET /history`, `POST /history/reset`
- `GET /preferences`, `POST /preferences`
- `POST /dismiss`, `POST /{recommendation_id}/feedback`
- `GET /status` (authenticated, tenant/scoped engine status)
- `GET /v1/health` (unauthenticated process liveness only; not dependency readiness)

Every response carries an `X-Request-ID`. The caller-provided identifier is accepted only when it matches a bounded safe-character format; otherwise the API generates one. The SDK passes a random request ID and exposes request metadata to its event hook. Structured API errors include a stable error code and the request ID is returned in the response header.

History currently supports a bounded `limit`, not cursor pagination. Status does not expose usage metrics. See the [API reference](../docs/api-reference.md) for existing pillar routes and request contracts.

## Evaluation and operations reporting

When configured, the API can accept metadata-only events under `/v1/recommendations/evaluation/events` and return tenant-scoped aggregates at `/evaluation/report`. Event ingestion requires an independent purpose-specific consent decision and an explicit least-privilege scope. The online event fields contain no free text; see the [evaluation specification](../docs/evaluation-and-continuous-improvement.md) and [event schema](../evaluation/event.schema.json).

`RequestMetrics` is an optional bounded in-memory WSGI observer that reports authenticated request status counts and nearest-rank P50/P95/P99 latency from retained samples via `/evaluation/operations`. It is process-local, volatile, and not a production monitoring or SLO service. The reference report is capped, minimum-cohort-suppressed, and not encrypted at rest in the SQLite backend. The core does not automatically capture engine generations/deliveries; the integrating host supplies events. No billing, durable analytics pipeline, cross-tenant operator dashboard, or production performance claims are included.

An event submission requires an independent current consent decision and should contain only the fields in the closed schema. For example, after the platform has shown an owned recommendation and obtained evaluation-analytics consent:

```python
client.evaluation_event({
    "event_id": "platform-event:opaque",
    "subject_ref": "platform-user:opaque",
    "consent_ref": "consent:opaque",
    "recommendation_id": "recommendation:opaque",
    "pillar_id": "REC-001",
    "event_type": "displayed",
    "occurred_at": "2026-11-09T12:00:00Z",
})
```

Do not submit journal entries, conversation text, therapist communications, or sensitive characteristics. A reported safety restriction is not a PAMHA-Safety directive or an escalation event; Safety response must never wait for analytics consent or event ingestion.

The offline evaluation runner and synthetic dataset are documented in [recommendations/evaluation/README.md](../evaluation/README.md). Empty relevance metrics are reported as unavailable; no labels or user event results are fabricated.

## Tenant isolation and safety

The host authenticator must validate each bearer token, bind it to exactly one active tenant, and return a trusted `TenantPrincipal` with least-privilege scopes. Tenant identifiers in request bodies are not used to select the tenant. Repository and service operations use the authenticated principal's tenant, and private subject operations require owner-scoped references plus consent checks.

Generation requires a fresh affirmative PAMHA-Safety adapter decision. Missing, invalid, stale, or failed Safety is not an allow result; withhold/escalate directives return no ordinary recommendations. These guarantees depend on correctly configured trusted adapters; this repository does not include deployed Safety, identity, Verify, or consent services. Professional discovery uses the existing verification-aware service and excludes records without a current verifier result.

Liveness does not prove that the database, Safety, Verify, or any external provider is ready. Operators must monitor those dependencies separately.

## Production integration checklist

- Provision an isolated tenant and least-privilege scopes through the host's trusted operator process.
- Issue and store unique, revocable tenant credentials outside application code; use TLS and rotate credentials through the host authenticator.
- Configure and verify the tenant policy and supported pillars/categories/populations.
- Connect an authoritative consent verifier and PAMHA-Safety adapter; test revocation and failure behavior.
- Configure PAMHA-Verify for professional discovery and validate jurisdiction/freshness policies.
- Deploy behind a maintained WSGI server and API gateway with request/body limits, rate limits, timeouts, TLS, and abuse monitoring.
- Use encrypted durable storage, tested backups, migrations, retention/deletion propagation, audit controls, and incident response.
- Configure alerts/metrics outside this API until the usage/telemetry provider is implemented.
- Never interpret relevance, priority, feedback, or engagement as clinical effectiveness.
