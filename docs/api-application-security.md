# API and application security

## Status

This is a repository-level control inventory, not an OWASP ASVS verification
report, API Security Top 10 assessment, penetration test, or certification.
The APIs are WSGI adapters intended to sit behind a production gateway. Their
authenticator callbacks must validate credentials and return trusted
`TenantPrincipal` objects. The repository includes an AWS Cognito access-token
verifier; it does not provide browser login, cookie sessions, TLS termination,
or a deployed identity provider.

## Implemented application controls

- **Authentication and authorization:** routes that handle user or tenant data
  require bearer authentication and trusted tenant principals. Service
  methods enforce tenant identity and named scopes; the tenant identifier is
  not taken from request bodies. Invalid authentication returns a generic
  `401`, while an authenticated principal missing a required scope receives
  `403`. The Cognito verifier checks RS256 signatures against the pool JWKS,
  issuer, app client, access-token use, lifetime, and configured tenant, role,
  scope, and MFA claims. Inference supports Cognito mode with per-tenant
  role/scope policy intersection. Other API adapters can use
  `CognitoAuthenticator.authenticate_tenant` as their trusted authenticator.
- **Rate limiting:** assessment, recommendation, knowledge, insight, score,
  and professional-verification APIs default to a bounded in-process limit of
  120 requests per tenant per minute; inference has its own tenant quotas.
  Applications can inject a limiter where the API supports it. In-process
  state is not shared across workers or replicas, and unauthenticated traffic
  cannot be keyed by tenant. Production requires shared gateway/IP protection
  and distributed principal/tenant quotas with monitoring.
- **Input validation:** JSON media types, request-body size limits, request
  fields, enumerations, tenant scopes, and service-level domain constraints
  are checked. API JSON parsing rejects duplicate object keys and non-standard
  numeric constants. SQL queries use bound values. These checks do not replace
  endpoint-by-endpoint schema verification or fuzzing.
- **Uploads:** knowledge ingestion accepts only supported text/document
  extensions, rejects path-like names, strictly decodes base64, and applies a
  request-size limit before parsing. The file is stored under a generated
  identifier, not the submitted filename. This does not establish file
  authenticity or make PDF/DOCX/parser resource exhaustion impossible; the
  production ingestion worker should be isolated, resource-limited, and
  monitored.
- **Response handling:** API responses use `Cache-Control: no-store`,
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and
  `Referrer-Policy: no-referrer` where the adapters support the shared
  response behavior. Auth failures do not echo credentials.
- **Session and CSRF scope:** the repository APIs use bearer credentials, not
  browser cookies, and do not implement login or server-side sessions.
  Therefore cookie-session CSRF defenses are not applicable to these routes
  as currently designed. If a browser cookie/session integration is added, it
  must use secure/HttpOnly/SameSite cookies, CSRF tokens or strict Origin
  checks, and session rotation/invalidation; do not silently reuse the bearer
  API design for browser sessions.
- **Account enumeration:** no account registration, password-reset, or login
  endpoint exists in this repository, so account-enumeration behavior cannot
  be verified here. The external identity provider must use generic
  authentication and recovery responses and rate-limit those flows.

## OWASP verification plan and current status

| Area | Repository evidence | Status / remaining verification |
|---|---|---|
| ASVS V1/V2: architecture and authentication | Cognito RS256/JWKS access-token verifier, trusted-principal adapters, short token lifetime, configurable MFA/claims, optional revocation callback. | Partial. Configure and verify the actual pool, token customization, shared revocation backend, key lifecycle and service identity; ASVS control-by-control assessment is not performed. |
| ASVS V4: access control | Tenant and scope checks in service/API layers; tests cover tenant mismatch and missing scopes. | Partial. Test every object/administrative route against deployed roles; application predicates are not database RLS. |
| ASVS V5/V10: validation and malicious input | Strict JSON parser, schema/domain validation, bounded bodies, bound SQL values. | Partial. Add versioned fuzz/property tests and verify every route/input type. |
| ASVS V8/V9: data protection and communications | No-store responses; TLS is required at production gateway/integration boundaries. | Open for deployment. Validate TLS, secret handling, logging, and sensitive response handling on the live topology. |
| ASVS V11: business logic and files | Knowledge upload allowlist, path-name rejection, bounded request body. | Partial. Isolate parsers; test malformed/oversized/compressed documents and malware policy. |
| ASVS V14: configuration | Hardened local inference container and deployment gates are documented. | Open. Review production headers, CORS, proxy trust, timeouts, secrets, and environment-specific configuration. |
| API1: Broken object-level authorization | Tenant-scoped service calls and owner-scoped private-record lookups. | Partial; test all identifiers and every route with cross-tenant/cross-owner cases. |
| API2: Broken authentication | Cognito access tokens are validated by the repository verifier; other adapters accept injected trusted authenticators. | Partial. Identity-pool provisioning, account lifecycle, key/credential rotation and revocation storage remain deployment responsibilities. |
| API3/API5: property/function authorization | Strict request fields and named scopes on sensitive/admin functions. | Partial; verify all route/scope combinations and default-deny policies. |
| API4: unrestricted resource consumption | Body limits, request quotas, page bounds, model quotas. | Partial; distributed enforcement, parser limits, concurrency and expensive-operation budgets remain. |
| API6: sensitive business flows | Consent and workflow gates exist for relevant domain operations. | Requires abuse-case and integration testing. |
| API7: SSRF | No general URL-fetch endpoint is exposed by these API adapters. | Reassess whenever URL retrieval/provider integrations are introduced; enforce outbound allowlists and egress controls. |
| API8/API10: configuration and unsafe API consumption | JSON-only boundaries; provider callbacks are injected. | Deployment/provider verification remains; protect upstream credentials and validate provider responses. |
| API9: inventory and versioning | Versioned `/v1` paths and OpenAPI for inference. | Maintain an API inventory, deprecation policy, and gateway route inventory for every service. |

## Cognito integration requirements

Set `PAMHA_AUTH_MODE=cognito` for inference and configure
`PAMHA_COGNITO_REGION`, `PAMHA_COGNITO_USER_POOL_ID`, and
`PAMHA_COGNITO_APP_CLIENT_ID`. The default maximum access-token lifetime is
five minutes. Configure the Cognito app client accordingly; longer-lived
tokens are rejected. Set `PAMHA_TENANT_POLICY_FILE` to a reviewed policy file
following [tenant-authorization-policies.example.json](../deployment/tenant-authorization-policies.example.json).
The effective inference permissions are the intersection of token scopes and
the configured grants for the token's mapped roles.

Cognito does not natively assert this application's tenant and MFA policy.
Configure a trusted Pre Token Generation trigger or equivalent token
customization to emit the tenant claim, mapped groups/roles, scopes and MFA
evidence. Set `PAMHA_COGNITO_TENANT_CLAIM`, `PAMHA_COGNITO_ROLES_CLAIM`,
`PAMHA_COGNITO_SCOPES_CLAIM`, `PAMHA_COGNITO_MFA_CLAIM`,
`PAMHA_COGNITO_MFA_VALUES`, and `PAMHA_COGNITO_ROLE_MAPPING` to match that
signed claim contract. Do not copy tenant or role values from request headers.
Only trusted provider-generated claims count as MFA evidence.

Production inference startup requires an injected shared
`TokenRevocationChecker`; connect it to the deployed credential-revocation
store and check Cognito `jti`/`origin_jti` against current revocation state.
The repository does not supply that store, Cognito pool configuration, MFA
challenge flow, account disablement workflow, or automated key rotation.
Short token lifetimes bound exposure but do not replace revocation.
`PAMHA_AUTH_MODE=static` is limited to development/testing.
For an embedded production dataset CLI, pass the same shared checker to
`pamha_core.data.cli.main(revocation_checker=...)`; direct production CLI
invocation without it is rejected.

For registry authority decisions, the CLI requires `--identity-token-file`,
derives the recorded identity from the configured Cognito issuer and signed
subject, and requires a mapped authority role plus recent MFA. The command
fails closed if the token, role, tenant, or MFA is invalid. The database
registry itself has no user/session authentication; protect the database file
and filesystem with deployment ACLs.

## Pre-production acceptance

Before real-user or production use:

1. Perform and record an OWASP ASVS verification at an agreed level and an API
   Security Top 10 threat-based review; map each applicable requirement to
   evidence, owner, test, and residual-risk decision.
2. Verify authenticator behavior with invalid, expired, wrong-audience,
   wrong-issuer, revoked, and insufficient-scope credentials. Use the real
   identity provider and test tenant/object boundary cases on each route.
3. Configure TLS, trusted proxy boundaries, CORS allowlists (if a browser
   client exists), request/response timeouts, body limits, and distributed
   rate limits at the gateway. Do not trust caller-supplied forwarding or
   identity headers outside that boundary.
4. Test JSON ambiguity, malformed content, oversized requests, content-type
   confusion, SQL/HTML injection handling, path traversal filenames, parser
   exhaustion, duplicate uploads, and authorization on administrative routes.
5. If browser sessions are added, perform CSRF and session-fixation testing.
   If account lifecycle routes are added, test enumeration-resistant login
   and recovery behavior.
6. Run independent security testing against the deployed topology and close or
   formally accept high/critical findings before release.

Accordingly, current controls reduce several common application risks, but
Priority 6 is **not fully accepted**: no independent ASVS/API Top 10
verification or production deployment assessment has been completed.
