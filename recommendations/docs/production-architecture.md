# Production deployment architecture

## Deployment shape

Use a modular application deployment as the initial target. The repository currently ships framework-neutral Python services and a WSGI application factory, not separately deployable microservices. Co-hosting the four pillar services is a deployment convenience, not a domain ownership requirement. Split a component only when scale, security isolation, independent release, or service ownership justifies the operational cost.

```text
Integrating platform
  -> TLS/API gateway (WAF, IP controls, body/time limits, distributed quotas)
  -> host authentication adapter (credential validation -> TenantPrincipal)
  -> PAMHA WSGI application
       -> PAMHA-Adapt coordinator
       -> Content / Coping / Professional Help / Support Groups services
       -> encrypted durable repository (tenant partition/row controls)
       -> injected PAMHA-Safety / PAMHA-Verify / consent providers
       -> optional event and operations telemetry
```

The platform gateway and credential authority are outside this repository. Do not pass tenant identity from an untrusted request body. The injected authenticator must bind every credential to one active tenant and a least-privilege scope set.

## Responsibilities and trust boundaries

| Component | Responsibility | Trust/failure boundary |
|---|---|---|
| API gateway | TLS termination, distributed rate/quota enforcement, request limits, upstream timeout, abuse controls. | Must reject abuse before expensive application work. The in-process limiter is an extra local guard, not a substitute. |
| Authenticator | Validate issuer, audience, expiry, revocation and credential-to-tenant binding; produce trusted `TenantPrincipal`. | Failure denies access. Credential issuance/rotation and admin role workflows are not implemented here. |
| PAMHA WSGI API | Versioned JSON contract, input validation, request ID, authorization entrypoint, error mapping. | No direct browser-origin/CORS or cookie-auth policy is provided. |
| PAMHA-Adapt | Coordinate candidate generation, consented context, eligibility, PAMHA-Safety gate, explainable ranking. | Safety errors fail closed. Ranking cannot override Safety or eligibility. |
| Four pillar services | Own their respective resource catalogs/workflows and domain eligibility. | May run in the same process now; each retains independent contracts and ownership. |
| PAMHA-Safety | Authoritative risk disposition and escalation policy. | Must be separately deployed, monitored, timeout-bounded, and fail closed for ordinary recommendation generation. |
| PAMHA-Verify | Authoritative professional credential checks. | Missing/stale/failed verification excludes the professional; AI does not certify credentials. |
| Consent provider | Verify purpose-specific current consent and withdrawal. | Consent references alone are not authorization. Failure denies the data-dependent operation. |
| Repository | Persist tenant-owned records and audit metadata. | Current SQLite implementation is plaintext and reference-only. Production needs encrypted durable storage, backups, migrations, access control, and tested restore. |
| Evaluation/analytics | Accept explicitly consented minimized events and aggregate by tenant. | Optional and non-critical to recommendation delivery; failures should not block core generation. Current implementation is synchronous and local. |
| Operators | Provision tenants/secrets, configure integrations, monitor, respond and approve releases. | Human-controlled functions; PAMHA provides no tenant-admin portal or privileged cross-tenant console. |

## Request/data flows

1. The gateway applies transport security, request size/time constraints and distributed tenant/IP quotas.
2. The authenticator verifies a bearer credential and binds it to tenant/scopes.
3. The application applies its optional process-local tenant limit, parses bounded JSON and authorizes requested operations.
4. Private data operations consult current purpose-specific consent and tenant/owner-scoped repository operations.
5. Recommendation generation obtains required PAMHA-Safety disposition before ordinary delivery, requests candidates from pillar services, applies eligibility and ranks eligible candidates.
6. API responses contain opaque resource references. The integrating platform resolves and renders only resources it is permitted to deliver.
7. Event analytics are submitted separately by an authorized host under a distinct consent purpose; analytics failures must not be used as a fallback recommendation result.

## Failure behavior

- Authentication or authorization failure: deny with generic response; never disclose credential status or tenant metadata.
- PAMHA-Safety failure, stale or invalid result: fail closed; no ordinary recommendations.
- PAMHA-Verify failure: omit/unavailable professional candidates; do not imply verified status.
- Consent failure/revocation: deny access/collection for the affected purpose.
- Non-critical event/reporting failure: record operationally and continue unrelated recommendation work; never fabricate event success.
- Repository failure: return service unavailable; do not fall back to in-memory or fabricated data.
- Analytics and request metrics are currently optional in-process reference components; they are not durable and do not support shared replicas.

## Deployment requirements not supplied here

A production operator must select and verify an HTTPS gateway, maintained WSGI server, encrypted database/storage and backups, identity/credential service, consent authority, PAMHA-Safety and PAMHA-Verify adapters, secret manager, distributed rate limiter, observability backend, deployment platform, migration process, and incident-response ownership. No cloud vendor or infrastructure size is selected because there is no measured load/cost evidence.
