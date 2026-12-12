# PAMHA Platform Runtime

PAMHA Core provides a platform-independent synchronous WSGI serving layer. It
does not import or require the Peptok application runtime. Deployment code
supplies configured service applications, authenticators, providers, and
deployment-owned readiness checks.

## Application factory

Implement a trusted deployment factory with this interface:

```python
def build_application(*, settings, secrets):
    # Resolve required credentials through secrets.get_secret("NAME").
    # Configure the ten intelligence engines and their approved providers.
    # Construct one PostgresTenantRateLimiter using the shared database adapter.
    # Build each mounted protected API, including Memory, via
    # application_factories; each factory receives that same limiter.
    # Return create_pamha_platform_wsgi_app(..., applications={},
    #     application_factories=..., rate_limiter=shared_limiter).
    ...
```

Set `PAMHA_DEPLOYMENT_FACTORY=your_deployment.module:build_application` and run
the packaged WSGI entry point with a WSGI server such as Gunicorn:

```text
gunicorn pamha_core.wsgi:application --bind 0.0.0.0:8000
```

Install the optional serving dependency (`pip install .[serve]`) when Gunicorn
is not already supplied by the deployment image.

The factory path is deployment configuration and must not be derived from an
HTTP request. `PAMHA_SECRET_PROVIDER_FACTORY` can name a deployment-managed
secret-provider factory. Without it, `EnvironmentSecretProvider` reads only
explicitly requested values such as `PAMHA_SECRET_JWT_SIGNING_KEY`; it never
logs secret values. Production deployments should inject a managed secret
provider rather than store secrets in source control or static configuration.

## First-party production composition

The repository-owned composition entry point is
`pamha_core.production:build_application`. Configure
`PAMHA_DEPLOYMENT_FACTORY=pamha_core.production:build_application` and point
`PAMHA_PRODUCTION_ADAPTERS_FACTORY` at a trusted deployment module that returns
a `ProductionProviderBundle`. That bundle supplies a tenant credential
provider, migration-checksum reader, and builders for the required capability
APIs and ten engine providers. Credentials, model artifacts, identity,
safety/escalation, and service-specific storage adapters remain deployment-owned.

The composer creates one tenant-bound `PostgresDatabase`, one shared
`PostgresTenantRateLimiter`, the durable `PostgresSecurityAuditSink`, and a
`PostgresKnowledgeVectorIndex`, then passes them through the same runtime
context to every service builder. Startup fails
unless all ten engines, all required mounted APIs (including Memory), shared
durable encrypted idempotency storage, tenant-isolation/data-protection
declarations, and per-service readiness checks are supplied. The Memory
provider must use a durable, tenant-isolated, encrypted State Model repository
and verify its consent dependencies. The Knowledge provider must declare
that it uses the shared PostgreSQL vector index. These provider declarations
are startup gates, not independent proof of adapter behavior. Readiness checks
run before the application is returned and continue to back `/health/ready`.

Run `python -m pamha_core.data.migrate_postgres` as a separate deployment step
using the restricted migration identity before starting workers. Do not give
web workers DDL credentials. The adapter bundle's
`read_migration_checksums` callback must return the installed migration
versions and checksums and should use a read-only verification credential.
Database and service-provider encryption flags are deployment declarations,
not proof of cloud configuration.

The result is a `ManagedWSGIApplication`. The process supervisor must call
`close()` during orderly shutdown; it closes provider resources and database
pools, attempts every close even after an error, and raises if cleanup fails.
The composition API does not ship a model-release verifier, Knowledge
PostgreSQL repository, identity provider, or safety/escalation provider.
Their adapters must be supplied and independently integration-tested; the
composition contract does not certify their behavior or a live deployment.

## Bounded Knowledge vector retrieval

`ProductionRuntimeContext.knowledge_vector_index` provides an extension-free
PostgreSQL exact-cosine backend for deployment-owned Knowledge adapters. Apply
migration `009_knowledge_vector_index` before startup. The table has a
tenant/model/version/chunk B-tree index and forced row-level security; each
query also binds the requested tenant and checks it against the authenticated
database role.

The default per-tenant indexed-vector cap is 10,000 rows, query work is capped
at 5,000,000 vector-component products, batches are capped at 500 embeddings,
and results at 100 candidates. Requests exceeding a corpus or work budget fail
explicitly; they are not silently truncated. Query deadlines are bounded to
five seconds and respect the enclosing request deadline. Upserts and chunk
deletions are idempotent and tenant-scoped. The adapter must keep this derived
index synchronized with approved ingestion, source revocation, and erasure;
it must fail closed if synchronization cannot be confirmed.

The exact search filters through the tenant/model/version index and computes
cosine scores in PostgreSQL, so work is bounded by the tenant quota without a
new vector extension or fixed model dimension. The local SQLite repository
remains restricted to development/testing and now rejects semantic searches
that exceed its local corpus/query budgets. The PostgreSQL backend has
synthetic isolation, ranking, quota, and work-budget integration tests. CI also
runs a maximum-quota benchmark using 10,000 synthetic 384-dimensional vectors;
it requires stable top results, a query below the five-second adapter deadline,
and peak traced Python allocations below 8 MiB. Hosted-corpus measurements are
still required before making scale claims.

## Configuration and contracts

`PlatformSettings.from_environment()` reads bounded serving configuration:

| Variable | Default | Purpose |
| --- | ---: | --- |
| `PAMHA_MAX_REQUEST_BYTES` | 1,048,576 | Maximum request content length |
| `PAMHA_MAX_RESPONSE_BYTES` | 2,097,152 | Maximum buffered upstream response |
| `PAMHA_REQUEST_TIMEOUT_SECONDS` | 60 | Cooperative gateway deadline |
| `PAMHA_SAFE_METHOD_RETRIES` | 1 | Retries for GET/HEAD only |
| `PAMHA_RETRY_BACKOFF_SECONDS` | 0.05 | Exponential retry delay base |
| `PAMHA_CIRCUIT_FAILURE_THRESHOLD` | 5 | Failures before opening a service circuit |
| `PAMHA_CIRCUIT_RECOVERY_SECONDS` | 30 | Circuit recovery interval |

The implemented public contract is `/v1`. Responses include
`X-PAMHA-API-Version: v1`; additive fields are introduced without changing
existing fields. New incompatible contracts require a separately implemented
major-version route rather than silently changing v1.

The platform gateway owns capability discovery, route dispatch, correlation,
request-size enforcement, bounded response buffering, normalized gateway
failures, API-version headers, and request telemetry. `GET /health/live` checks
process responsiveness. `GET /health/ready` reports configured service
composition; deployment-provided checks must verify actual dependencies and
providers. Mounted applications without checks are reported as `unknown`.
The production platform composition requires inference, engines, insights,
knowledge, Memory, recommendations, and scores; assessment operations are also
available through the configured engine application.
`GET /metrics` exports the gateway's aggregate Prometheus metrics when a
deployment supplies a metrics authorizer; otherwise it preserves the existing
inference-service metrics route when that service is mounted. Gateway metrics
omit tenant-identifying labels.

Engine operations declare Draft 2020-12 JSON schemas, scopes, consent purpose,
deadlines, and optional idempotency. Retryable POST operations must explicitly
declare both retry safety and idempotency. Idempotency response storage must be
shared across workers in production. The included SQLite store is restricted to
local/test environments because it persists operation responses; production
must inject an encrypted, access-isolated implementation of `IdempotencyStore`.
The included SQLite adapter requires `PAMHA_ENVIRONMENT` to be set to a local
environment such as `development` or `test`; it deliberately refuses
production use.

## Shared tenant rate limits

Every protected service app must receive the same deployment-wide limiter
instance so its requests consume one aggregate tenant budget across APIs. The
PostgreSQL implementation is `PostgresTenantRateLimiter`; apply migration
`007_tenant_rate_limit` before serving traffic. Build protected mounted APIs
through `application_factories` in `create_pamha_platform_wsgi_app`; each
factory receives the exact same `rate_limiter` instance that the platform
factory passes to Intelligence. In staging and production, prebuilt
`applications` are rejected because the platform cannot verify which limiter
they use. The default policy is 120 requests per tenant per 60-second sliding
window.

Staging and production reject a missing or non-distributed limiter at startup.
If the shared backend cannot provide a valid decision, protected routes return
503 rather than falling back to process-local accounting. The in-memory
`SlidingWindowTenantRateLimiter` is for development and tests only.

Run the PostgreSQL migration using the restricted migration identity before
starting application workers. Configure `PAMHA_ENVIRONMENT`, provide the
migration credential through `PAMHA_MIGRATION_DSN` to
`python -m pamha_core.data.migrate_postgres`, then construct
`PostgresTenantRateLimiter` with the tenant-bound `PostgresDatabase` used by
the service adapters. Runtime roles need the migration's least-privilege
`SELECT`, `INSERT`, and `DELETE` grants and must establish the same tenant
binding used by the RLS policy.

## Enterprise privacy budget

Enterprise aggregate releases require `PostgresEnterprisePrivacyBudgetStore`
backed by the same tenant-bound `PostgresDatabase` used by the service. Apply
migration `008_enterprise_privacy_budget` before enabling the provider. The
adapter serializes reservations with a transaction-scoped tenant advisory
lock, rejects duplicate tenant/release IDs, and refuses cumulative
reservations above the lifetime epsilon maximum. The first reservation
persists that maximum; later calls cannot silently increase or alter the
tenant's configured budget. A policy change therefore requires an explicit,
reviewed database operation. Reservations are not refunded after success, even
if a later aggregate step fails; a duplicate release ID is rejected rather
than returning a cached output.

The database ledger is tenant-isolated by forced row-level security. The
runtime role may read and insert budget and release rows but cannot delete
ledger entries or modify a persisted maximum. Treat these rows as durable
audit records: do not expire or purge them while their noisy outputs may remain
available.

Both tables are part of the PostgreSQL database backup. CI verifies that
synthetic budget rows, release rows, and cumulative epsilon survive an isolated
`pg_dump`/`pg_restore`. A point-in-time restore can still omit releases made
after the backup even when an output from such a release was already published.
Before restored aggregation is enabled, reconcile against an independently
retained release record or WAL recovery point that covers all published
outputs; the database snapshot alone cannot establish that no privacy budget
was forgotten. The adapter does not provide production key management,
backup operations, or a production composition.

## Provider ownership and failure contract

The repository defines provider interfaces, not an operated provider fleet.
Before enabling any provider-backed route, the deployment owner must record a
named accountable team and on-call, provider and contract version, supported
tenant/jurisdiction and data classes, region/subprocessor, credential source
and rotation procedure, request deadline, retry/idempotency policy, breaker
scope and recovery behavior, alert destination, and synthetic failure-test
evidence. Unassigned ownership or missing operational evidence is a release
blocker; do not treat an injected callback as a production integration.

| Provider boundary | Required owner | Failure behavior | Retry rule |
| --- | --- | --- | --- |
| Identity/JWKS and token revocation | Identity/security operator | Reject authentication when keys or shared revocation state cannot be trusted | No application retry for authentication; use bounded provider timeouts and the identity provider's documented JWKS refresh |
| Purpose-specific consent | Host privacy/consent operator | Deny or return unavailable before subject data is processed | No consent-result cache or automatic retry; every operation checks current host state |
| Safety assessment and escalation | Named safety owner and host escalation operator | Withhold or return unavailable for missing, stale, invalid, or failed decisions; never substitute a local heuristic | Do not retry side effects; assessor reads may retry only under an explicit idempotency/deadline contract |
| Professional verification | Verification-program owner | Return `unable_to_verify` and require review when no authorized source/provider can complete a claim | No automatic retry unless the provider contract makes the claim check idempotent |
| Generation, booking, and other external actions | Model-serving or owning product operator | Return unavailable; do not return success-shaped fallback data | No retry for POST/action requests without a shared idempotency key and explicit retry-safe contract |
| Secrets, database, and revocation storage | Platform/security operator | Fail startup or the affected operation closed; never log secret material | Rotation and failover are deployment-owned and must be tested against the real backing service |

`PlatformRequestOrchestrator` retries only GET/HEAD and applies a service-level
circuit breaker. Engine POST retries require declared retry safety and
idempotency. These controls do not create per-provider health checks or
per-provider breakers inside arbitrary mounted applications; provider adapters
must enforce their own bounded deadlines and, where needed, provider-scoped
breakers. Deployment readiness checks must verify configured providers rather
than merely confirming that a WSGI application is mounted.

Credential rotation must use an overlap window: provision the new credential,
allow both key IDs only for the planned overlap, switch issuance to the new
key, verify old and new credentials against the deployed verifier, then remove
the old key and confirm it is rejected. Rotate through the deployment's secret
manager and reload/restart consumers where required; `EnvironmentSecretProvider`
does not provide live reload or a rotation controller. Cognito JWKS rotation
must be verified against the actual pool and key-refresh behavior. The local
service-token test exercises overlap, new-key issuance, and old-key retirement;
it is not evidence of production credential rotation.

## Host identity, consent, audit, and deletion

PAMHA does not create host users, tenants, permissions, or consent records.
`HostPlatformAuthenticator` composes a host token verifier with
`HostIdentityMapper`; the verifier is responsible for signature, issuer,
audience, expiry, and token-use checks. Tenant, scope, and role mappings are
explicit configuration. `PseudonymousSubjectMapper` derives tenant- and
purpose-scoped `psn:v1` references using a deployment-managed HMAC key. Host
adapters must pseudonymize both the authenticated subject and every user
`subject_ref` sent in an API request. Key rotation requires a coordinated
reference migration. Hosted intelligence request contexts reject subject
references that do not match the `psn:v1` format.

`ServiceTokenAuthenticator` issues and verifies audience-bound HS256
service-to-service tokens with a maximum five-minute lifetime, explicit
tenant/client/scope allowlists, and a shared revocation checker in production.
Keys must come from the deployment secret provider, and service calls still
require TLS/mTLS at the transport boundary.

`HostConsentVerifier` calls the host's authoritative consent provider for each
subject-scoped operation. It verifies tenant, subject, consent reference,
purpose, active status, revocation, grant time, and mandatory expiry. A missing
or revoked consent denies processing; provider or invalid-decision failures
fail closed as unavailable. All built-in subject-scoped service checks use the
same verifier contract in hosted environments. PAMHA does not cache, issue, or
revoke host consent.

PAMHA-Converse exposes `/v1/converse/conversations` as its canonical route;
`/v1/knowledge/conversations` is retained as a compatibility reference route.
Both require the configured host consent verifier and `subject_ref`/`consent_ref`
for the shared `pamha.knowledge.answer` purpose. The Converse path also requires
configured external generation, trusted safety assessment, and independent
answer validation. Consent is checked before grounded answer processing;
conversation history remains stateless. Missing or unavailable providers fail
closed before an ordinary reply is returned.

Knowledge escalation dispatch is delegated to an injected host-owned workflow.
Its `route` operation must be idempotent on request ID, persist provider
receipts and retry state, and return a dispatch status separately from a human
acknowledgement status. The authenticated Knowledge API exposes scoped
`GET /v1/knowledge/escalations/{handoff_ref}`,
`POST /v1/knowledge/escalations/{handoff_ref}/retry`, and
`POST /v1/knowledge/escalations/{handoff_ref}/acknowledge` operations. The
host adapter must enforce tenant isolation and verify acknowledgement events;
a router receipt or successful dispatch is never evidence of human contact.
The repository does not ship a host workflow implementation, so escalation
remains unavailable until a durable adapter is configured.

The shared engine API emits authorization and processing audit events without
request text or consent references. Durable audit records include only the
pseudonymous subject reference (hosted requests enforce `psn:v1`); the
structured log sink omits subject references. Inject
`PostgresSecurityAuditSink` (or another durable `SecurityAuditSink`) for
production; the default structured-log sink is for local and non-production
use. Migration `004_security_audit.sql` creates tenant-isolated append-only
records. The longitudinal erasure route requires a coordinated deletion
service; staging and production deletion coordinators must require
recommendation, score, longitudinal-state, and knowledge targets. Erasure
requests persist tombstones before fan-out and expose retry/verification status.

Knowledge raw-file erasure writes per-file outbox receipts before removing
database references. Failed unlinks remain retryable and the subject-presence
check stays true until pending receipts are resolved and filesystem absence is
verified. The Knowledge deletion API returns `status: partial` with pending
file counts on failure; repeating the subject deletion retries the outbox.
`deleted_knowledge_records` counts primary database rows deleted on that call
(audit, processing, document, item, content, and chunk rows), excluding raw
files, outbox receipts, and FTS index rows. A retry that only removes files
therefore reports zero newly deleted database records.

## Timeouts and deployment boundaries

WSGI execution is synchronous. The gateway propagates the earliest monotonic
request deadline through a context available to in-process providers. The
recommendations and PAMHA HTTP clients cap socket timeouts and safe retries by
the remaining total budget; Cognito JWKS fetches use the remaining budget, and
PostgreSQL pool checkout and statement execution are bounded by it. SQLite
lock waits use the remaining budget, and its progress handler interrupts
long-running statements after the deadline. PostgreSQL statement timeouts
cancel the active server-side statement. The gateway also records a late
synchronous handler as a circuit-breaker failure and returns a timeout
response, but cannot forcibly terminate an arbitrary blocked Python callback.
Providers must honor the deadline; the WSGI server/ingress must enforce a hard
worker timeout as the final boundary. Automatic gateway retries are limited to
GET and HEAD. Engine POST retries require an idempotency key and an explicitly
retry-safe operation.

The gateway does not supply model weights, provider credentials, an external
database, clinical validation, or a live deployment. Those remain explicit
deployment and release gates.
