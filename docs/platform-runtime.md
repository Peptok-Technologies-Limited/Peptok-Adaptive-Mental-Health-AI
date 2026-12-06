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
    # Mount inference, insights, knowledge, recommendations, and scores.
    # Return create_pamha_platform_wsgi_app(...).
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
knowledge, recommendations, and scores; assessment operations are also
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

The stateless `/v1/knowledge/conversations` route additionally requires a
configured host consent verifier and `subject_ref`/`consent_ref` for the
`pamha.conversation.process` purpose. The route checks consent before building
the bounded prompt and passes the verified context to the grounded generation
adapter; it does not persist conversation history.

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

## Timeouts and deployment boundaries

WSGI execution is synchronous. The gateway passes a monotonic deadline to
mounted services and returns a timeout response if a handler finishes late; it
cannot forcibly interrupt a Python handler already running. Providers must
honor the cooperative deadline, and the WSGI server/ingress must enforce a hard
worker timeout. Automatic gateway retries are limited to GET and HEAD. Engine
POST retries require an idempotency key and an explicitly retry-safe operation.

The gateway does not supply model weights, provider credentials, an external
database, clinical validation, or a live deployment. Those remain explicit
deployment and release gates.
