# Security and privacy specification

This specification describes the current reference implementation and required deployment controls. It is not a security certification.

## Identity, authorization, and tenant boundaries

The API authenticates a bearer token through an injected authenticator and accepts only a trusted `TenantPrincipal`. Services check tenant scope and named capability scopes; tenant identifiers are derived from that principal, not the request payload. Private coping, preparation, membership, and feedback records are owner-scoped where applicable. Deployments must use least-privilege scopes, rotate/revoke credentials, and prevent callers from forging principals.

Consent is verified through an injected `ConsentVerifier` for defined purposes. Consent references alone are not proof of consent. Integrations must enforce revocation, purpose limitation, notice, and age/safeguarding policies before data collection or disclosure. Deletion operations are intentionally possible without an active data-use consent.

## Sensitive data and storage

Journal entries, gratitude records, professional preparation, and other private items may contain sensitive personal data. Do not place direct identifiers in opaque references or send free text to unrelated providers. SQLite stores JSON records and history in plaintext; the current repository does not encrypt data at rest. Sensitive SQLite repositories now refuse to initialize unless `PAMHA_ENVIRONMENT` explicitly identifies a local development or testing environment. This is a deployment guard, not an encrypted backend. Production and staging require an independently secured repository with encrypted storage, protected keys/backups, database-enforced tenant isolation, access monitoring, restore/deletion procedures, and an approved retention schedule. See [Database and storage security](../../docs/database-and-storage-security.md).

Wellbeing outcome scores are sensitive self-reported data. The optional outcome service accepts only total scores under a configured, externally reviewed protocol, requires a distinct purpose-specific consent, applies configured retention, and stores records under the subject owner so subject erasure removes them. Do not enable it with the local plaintext SQLite repository in a real-user deployment. Aggregate reports suppress small cohorts, but are still sensitive derived data; manage their access, retention, and any downstream exports under the study's approved protocol.

Private records may be assigned expiry and the repository supports expiry purging. Scheduling that purge is an operator responsibility. Subject erasure deletes owned current records and record history in that tenant. Metadata-only audit events remain, because they do not contain the record body. External copies, caches, logs, backups, analytics, and platform-controlled data require separate deletion propagation.

## Audit, transport, and input handling

Repository mutation audit records include tenant, actor reference, operation, record type/reference, and timestamp—not record content. They are stored in the same SQLite database and are not tamper-resistant; reads are not comprehensively audited. Treat references and metadata as sensitive operational data. API writes require JSON and bounded request size; configure a smaller limit where appropriate. The recommendations API applies an in-process default tenant request limit and bounds private history pages to 100 records. These are defense-in-depth only: use shared distributed quotas, export-specific authorization, alerts, TLS, safe gateway/body limits, timeouts, structured operational logging, and incident monitoring in production. Do not log authorization headers or sensitive request/response bodies.

The WSGI adapter returns no-store, request ID, `X-Content-Type-Options`, `X-Frame-Options`, and `Referrer-Policy` headers. Unauthorized responses include `WWW-Authenticate: Bearer`. The recommendations API defaults to a bounded process-local per-tenant sliding-window limit after authentication. `create_production_wsgi_app` rejects this default unless a deployment-wide limiter is injected; the host must provide and operate that shared limiter. These headers and the limiter do not replace TLS, CSP for any future UI, secure cookie policy, or deployment hardening.

The server-side SDK requires HTTPS by default (loopback HTTP is opt-in for development) and rejects cross-origin redirects to prevent forwarding bearer credentials to a different origin.

## Safety and professional verification

PAMHA-Safety owns crisis assessment, safety restrictions, and authorization for human escalation. Ordinary recommendations and this API must not independently classify crisis risk or treat a coping activity as a crisis response. Escalations require an injected Safety authorizer and a configured handoff provider; actual delivery must be confirmed by that provider. If no provider is available, the operation fails rather than claiming a handoff occurred.

Professional qualification claims are not independently certified by AI. Discovery requires current status from an injected PAMHA-Verify/authorized verification lookup. The integration must check jurisdiction, credential scope, freshness, and expiry. Facilitator eligibility likewise requires an authorized lookup before group activation. User-facing claims must clearly state what was checked, by whom, and when.

## Lifecycle and content governance

Content starts as draft. Rights, source verification, editorial review, age/locale suitability, expiry, and availability remain separate gates. Changes reset approvals where needed. Professional/group status transitions use version checks, and expired or suspended records should not be served. Operators must configure periodic review, rights withdrawal, source refresh, stale verification, removal propagation, and incident response.

## Required pre-production review

Before any real-user deployment, obtain security/privacy review for the threat model, storage encryption, authentication and authorization, consent and deletion, retention, logging, external processors, age/safeguarding policy, provider failure handling, clinical content review, and jurisdictional obligations. Run security and recovery testing against the chosen production backend. These repository tests establish functional behavior only.

See the [production architecture](production-architecture.md), [deployment/release requirements](deployment-and-release.md), [operations runbook](operations-runbook.md), and [readiness assessment](production-readiness.md). No penetration test or security certification is claimed.
