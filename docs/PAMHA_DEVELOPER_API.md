# PAMHA Developer API

## Purpose and availability boundary

PAMHA is designed to be an authenticated backend for Peptok and external mental-health platforms. The repository provides a versioned API composition layer over independently configured capability WSGI applications. It is an integration surface, not a hosted developer portal: deployment, tenant onboarding, credential lifecycle, provider configuration, and production operations remain the responsibility of the PAMHA operator.

`pamha_core.platform_api.create_platform_wsgi_app()` accepts mounted service applications by stable service ID and provides:

| Route/header | Purpose |
| --- | --- |
| `GET /v1/capabilities` | Capability status, route prefixes, scope names, and whether required WSGI apps are mounted |
| `GET /v1/engines` | Ten-system responsibilities, maturity, dependencies, current/proposed routes, and related mounted services |
| `GET /v1/engines/{system_id}` | One system descriptor |
| `GET /openapi.json` | OpenAPI 3.1 contract for platform discovery and engine-catalog APIs |
| `GET /v1/engine-openapi.json` | OpenAPI for the configured, authenticated ten-engine operations |
| `X-Correlation-ID` | Validated inbound or generated per-request correlation identifier, echoed downstream and in the response |
| `X-PAMHA-API-Version: v1` | Version marker for versioned platform routes |

The capability catalog is packaged at `src/pamha_core/platform_api_catalog.json`; the ten-engine registry is `src/pamha_core/engine_catalog.json`. Their discovery schemas are documented in `src/pamha_core/platform_api_openapi.json`. The engine OpenAPI is generated from configured operations and includes each operation's request-data schema. Maturity describes repository implementation, not clinical validation, production readiness, provider health, or entitlement. Mounted-service fields mean only that the corresponding WSGI application was supplied to this gateway instance.

The `product_capabilities` field in `GET /v1/capabilities` is the product-module status catalog, distinct from the service API inventory. PAMHA-Memory, PAMHA-Safety, and platform-wide PAMHA-Adapt have their documented reference or integration boundaries. PAMHA-Converse is a provider-gated integration boundary: `/v1/converse/conversations` is its canonical route, while `/v1/knowledge/conversations` remains a compatibility reference surface. Live conversations require external generation, trusted safety assessment, host-authoritative consent verification, independent answer validation, and host-owned escalation. Missing providers never produce a successful safety or consent decision; affected operations fail closed.

## Capability inventory

The following inventory describes API adapters and integration boundaries, not the implementation status of the named product modules above.

| Capability | Repository status | Current boundary |
| --- | --- | --- |
| PAMHA-Converse | Integration boundary | Canonical `/v1/converse/conversations` route (with `/v1/knowledge/conversations` compatibility route); requires external generation and safety, live host consent, independent answer validation, and host escalation |
| Emotion | Integration boundary | Consent-gated engine route; a trusted emotion provider is required |
| Assessment | Reference available | Generic structured assessment contract and injected processor |
| Insight | Reference available | Descriptive structured-observation analysis; not clinical conclusions |
| Recommendation | Reference available | Scoped recommendation and supporting routes; provider/catalog configuration required |
| Knowledge | Reference available | Governed taxonomy, retrieval, and optional guarded generation |
| Screening | Not implemented | No validated screening workflow or endpoint |
| Therapist/professional assistance | Reference available | Provider-backed professional verification and professional-service routes; not a suitability guarantee |
| Enterprise | Integration boundary | Privileged, tenant-scoped aggregate route; aggregate provider and privacy review required |
| Safety adapter | Integration boundary | Trusted external safety decisions can gate work and trigger a host-provided workflow; no PAMHA-Safety product, crisis detector, or standalone Safety API |

The runtime catalog reports `mounted: true` only when every service listed as required for that capability is mounted. A mounted API can still be unavailable because of its own configuration or external dependencies. The first-party production composition requires Memory; the deployment must provide its tenant-isolated durable State Model and live consent dependencies.

## Composition and security

Mount configured service apps using stable IDs such as `assessments`, `engines`, `inference`, `insights`, `knowledge`, `memory`, `recommendations`, `scores`, and `verification`. The generic gateway supports optional services; the first-party production composition requires `commercial`, `inference`, `insights`, `knowledge`, `memory`, `recommendations`, and `scores` in addition to the ten engines. The gateway dispatches by the route prefixes in the catalog. It does not authenticate or authorize requests itself; each protected service must authenticate the bearer credential and enforce its own tenant, consent, and scope policy. Do not mount an API service behind a public listener without its required authenticator and deployment controls.

### OIDC bearer authentication

The existing provider adapter is AWS Cognito. Other OIDC/OAuth2 providers can be integrated through the same trusted `Authenticator` callback (`access_token -> TenantPrincipal`), but PAMHA does not discover issuers or trust arbitrary JWT claims automatically. A provider adapter must validate signature, issuer, audience/client, expiry, token use, revocation, and trusted tenant/role/scope claims before producing a `TenantPrincipal`.

For Cognito deployments, configure `PAMHA_COGNITO_REGION`, `PAMHA_COGNITO_USER_POOL_ID`, `PAMHA_COGNITO_APP_CLIENT_ID`, and the signed tenant/role/scope claims described in [API application security](api-application-security.md). Use the same `authenticate_tenant` callback when constructing each protected API application:

```python
from pamha_core.auth.cognito import (
    CognitoAuthenticator,
    load_shared_token_revocation_checker,
)
from pamha_core.intelligence.runtime import create_intelligence_wsgi_app
from pamha_core.platform_api import create_platform_wsgi_app

authenticator = CognitoAuthenticator.from_environment(
    revocation_checker=load_shared_token_revocation_checker(),
)
authenticate = authenticator.authenticate_tenant

# Construct each protected WSGI service with `authenticate`.
engine_app = create_intelligence_wsgi_app(engine_services, authenticate)
platform_app = create_platform_wsgi_app({
    "engines": engine_app,
    "knowledge": knowledge_app,
    "recommendations": recommendations_app,
    # Mount only configured services.
})
```

In production, the shared revocation checker is required by the Cognito adapter. The identity provider or trusted token-customization layer must issue tenant identity, roles, scopes, and any required MFA evidence; never accept those values from client-controlled headers or request bodies. PAMHA does not issue developer API keys, provision organizations, manage OIDC clients, or implement an account portal.

An external client first discovers available capabilities using the public metadata route, then sends its provider-issued access token to the selected protected API:

```http
GET /v1/capabilities HTTP/1.1
Host: api.example.org
Accept: application/json
```

Protected engine calls use `Authorization: Bearer <access-token>`, JSON, a `contract_version` of `v1`, and the route-specific body documented by `/v1/engine-openapi.json`. Subject-scoped operations also require server-verified `subject_ref` and `consent_ref`; tenant identity is derived from the token. Tokens must carry only the scopes required by the organization and enabled capability.

For example, Knowledge retrieval is not subject-scoped and requires the `knowledge:read` scope:

```http
POST /v1/engines/mental_health_knowledge/search HTTP/1.1
Host: api.example.org
Authorization: Bearer <access-token>
Content-Type: application/json

{"contract_version":"v1","data":{"query":"stress and sleep","mode":"keyword","top_k":5}}
```

Knowledge-grounded answer generation is a separate, consent-scoped operation. It is exposed only when the operator configures a safety gate, the existing knowledge repository, a PAMHA central-inference model binding, and a trusted consent verifier. The client cannot choose a model or submit a tenant ID:

```http
POST /v1/engines/mental_health_knowledge/answers HTTP/1.1
Host: api.example.org
Authorization: Bearer <access-token>
Content-Type: application/json

{"contract_version":"v1","subject_ref":"opaque-subject","consent_ref":"opaque-consent","data":{"query":"What are evidence-based ways to manage stress?","top_k":5}}
```

The answer is generated only after the configured safety gate and permissioned knowledge retrieval succeed. It is general education, must cite retrieved chunks, and is not diagnosis or treatment. The operator must also configure the existing registry-backed inference service and grant the tenant access to the pinned model version; no model is selected or provisioned by this route.

The catalog lists implemented scopes to help integrators request least privilege. Its scope list is service-wide; the exact scope depends on the route and operation. Scope listing does not grant authorization. For example, conversation requires both `knowledge:read` and `knowledge:answer`; knowledge redistribution has additional service-specific requirements. Tenant provisioning, credential issuance/rotation, consent verification, and authorization policy remain host responsibilities.

The gateway standardizes its own discovery errors as:

```json
{"error": "not_found", "message": "Resource not found", "request_id": "opaque-correlation-id"}
```

For backwards compatibility, downstream API response bodies are passed through unchanged. Their error body conventions are therefore not yet fully uniform; clients should follow each capability's contract. The gateway adds `X-Correlation-ID`, `X-PAMHA-API-Version`, and `Cache-Control: no-store` when the service has not supplied them. `X-Correlation-ID` is for support tracing, is not a user or tenant identifier, and must not contain personal data.

Service-level in-process rate limits and authorization remain independent. This composition layer does not provide a distributed API gateway, global quotas, tenant onboarding, credential management, audit persistence, production health aggregation, or retries. Place it behind a production gateway and TLS; use durable, coordinated rate limits and production identity/policy systems before external launch. A mounted capability is not necessarily usable: provider-gated engines return unavailable until their trusted providers are configured.

## OpenAPI and compatibility

The static OpenAPI document describes capability discovery. The configured engine app serves operation-specific input schemas separately at `/v1/engine-openapi.json`. The static platform document is not a merged OpenAPI contract for every legacy service: inference has its own detailed OpenAPI contract, while other APIs rely on their module contracts and schemas. The gateway preserves those service contracts rather than inventing request or response fields. Publish and compatibility-test per-capability OpenAPI documents before advertising the entire platform as one stable external contract.

All current HTTP capability routes use `/v1`. Additive fields can be introduced within v1 only when existing clients remain compatible. Breaking changes require a new versioned route/contract and a migration window; do not infer lifecycle or stability guarantees from the current `v1` marker alone.

## Validation

Run `python -m pytest tests/test_platform_api.py tests/test_intelligence_api.py` to validate mounted-app reporting, route dispatch, correlation/version headers, discovery and configured engine OpenAPI, and platform error envelopes. These tests do not establish production readiness, security certification, or clinical validity.
