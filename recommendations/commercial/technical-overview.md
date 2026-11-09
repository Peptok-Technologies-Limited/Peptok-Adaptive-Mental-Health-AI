# Enterprise technical overview

This overview describes the repository reference architecture and a proposed deployment boundary. It is not evidence that a customer-hosted or PAMHA-hosted production environment exists.

## Architecture

```text
Integrating platform
  - user identity, user interface, notice/consent, owned content
       |
       | TLS + server-side bearer credential
       v
Customer/operator API gateway (not supplied)
  - TLS, distributed quotas, network controls, request timeout
       |
       v
Host authenticator (injected; credential service not supplied)
  - validates token and binds it to TenantPrincipal/scopes
       |
       v
PAMHA Recommendations WSGI API (/v1/recommendations)
  - input/schema checks, tenant context, request ID, API errors
       |
       v
PAMHA-Adapt recommendation-scoped reference coordinator
  - consented context + tenant policy
  - required PAMHA-Safety decision (injected; not deployed)
  - candidate generation from four independent pillar services
  - eligibility gates + deterministic heuristic ranking + explanation
       |
       +--> REC-001 Content catalog
       +--> REC-002 Coping Tools
       +--> REC-003 Professional Help (Verify provider required)
       +--> REC-004 Support Groups
       |
       +--> Repository (SQLite reference; plaintext at rest)
       +--> Optional process-local request metrics

Response: structured references, explanations, eligibility and limits
Integrating platform resolves authorized resources and renders its own UI
```

In the local sandbox, SQLite and all provider adapters are temporary fixtures. The diagram does not imply a deployed cloud, gateway, shared data plane, or independent microservices.

## Integration flow

1. The integrating platform keeps identity and consent records; it maps users to opaque tenant-local references and obtains any required consent.
2. Its trusted server sends a bearer token over HTTPS and a versioned JSON request with only minimized, purpose-authorized short-code facts.
3. The host authenticator validates credential, active tenant and least-privilege scopes before creating a trusted `TenantPrincipal`.
4. The coordinator independently checks purpose-specific consent, calls the required Safety provider and then queries enabled pillar services.
5. Eligibility is applied before heuristic prioritization; explanations describe the implemented match factors and their limits.
6. The API returns structured recommendations/resource references. The customer owns rendering and resolves content from its licensed source.
7. Feedback/preferences and optional analytics use their separately authorized API routes and purposes.

Raw journal text and narrative context are not accepted as recommendation facts. Consent references do not themselves prove consent; the host must supply a trusted verifier. A Safety failure must not result in ordinary recommendations.

## API, SDK and tenant architecture

- Current contract: `POST /v1/recommendations/generate` and `/refresh`; retrieval/explanation/history/preferences/feedback; separate pillar resource routes; liveness at `/v1/health`. See [API reference](../docs/api-reference.md).
- SDK: server-side Python `PAMHAClient`; no TypeScript, mobile or browser SDK is supplied. Retry is bounded to GET calls; keep the token on the server. See [developer sandbox](developer-sandbox.md).
- Tenant boundary: the authenticated principal supplies tenant and scopes; request bodies do not choose a tenant. The host must bind each credential to one active tenant. Local cross-tenant tests do not establish production database isolation.
- Storage: SQLite JSON reference repository, plaintext at rest. No production schema migration, encrypted datastore, backup or recovery process is supplied.
- Usage: optional bounded process-local metrics; no durable usage ledger, entitlement enforcement or billing.

## Consent, privacy, security and Safety

Implemented reference controls include scoped principal checks, input/request size validation, no-store/security headers, SDK HTTPS default, cross-origin redirect rejection, optional process-local rate limiting, purpose-check interfaces, metadata audit records and subject deletion operations. They do not constitute a security certification or deployed privacy program. See [security and privacy](../docs/security-and-privacy.md).

Production responsibilities not provided include credential lifecycle, tenant admin, encrypted keys/storage, distributed limits, logging/monitoring, privacy/legal review, consent registry and withdrawal propagation, deletion across backups/third parties, live Safety/human escalation, live Verify, and incident/on-call operations. Safety remains mandatory even when a package enables only one pillar.

## Deployment options

Currently available: run the synthetic demo on loopback. A technically capable integrator could construct a self-hosted reference composition and supply all required host adapters, but no production support for that path is verified.

Proposed future options (subject to architecture, security and cost validation): shared multi-tenant managed service or customer-dedicated deployment. Neither is implemented. No cloud provider, data region, hosting model, uptime, throughput, latency, recovery target or deployment price is established.
