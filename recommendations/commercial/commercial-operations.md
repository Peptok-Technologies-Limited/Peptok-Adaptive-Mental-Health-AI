# Enterprise administration and commercial analytics

## Administration capability audit

No operator console, tenant registry/control plane, credential issuer, commercial entitlement service or support request system exists in this repository. Do not represent a source database or test fixture as an authorized administrative workflow.

| Operator need | Current state | Required before customer production |
|---|---|---|
| View tenant status and configuration | Missing; principal and policy are supplied by the host at request time | Tenant registry with restricted administrative roles, audit trail and approval. |
| Create/suspend/reactivate tenant | Missing | Authenticated operator-only lifecycle workflow, reason, dual approval for production and immutable history. |
| Issue/rotate/revoke credentials | Host authenticator is injected; lifecycle missing | Authoritative issuer, short-lived/rotatable secrets, revocation testing and non-secret audit metadata. |
| Configure module entitlements | Local policy provider supports pillar allow-lists; no license enforcement plane | Server-side entitlement validation with fail-closed defaults, package/version and effective dates. |
| Review integration health | `/v1/health` is liveness; `/status` is local service configuration | Readiness/dependency checks, operator-controlled telemetry and alert ownership. |
| Review support requests | Missing | Approved ticketing, role-based access, redaction and retention. |
| Inspect private wellbeing records | No commercial admin surface | Keep unavailable by default. Any exceptional operational access requires purpose, authorization, minimization, audit and suitable legal basis. |
| Record administrator actions | Application audit is record-operation metadata; no tenant admin audit | Dedicated immutable admin event ledger, actor, purpose, tenant, timestamp and before/after configuration references. |

## Analytics and metering

Separate the following measurements and permissions:

- **Product/API usage:** request counts, status, route category, latency and authenticated tenant. The optional Stage 6 `RequestMetrics` is in-memory, bounded and process-local; records are volatile and not suitable as a billing ledger.
- **Recommendation lifecycle:** displayed/viewed/feedback events are caller-submitted, metadata-only, purpose-consented and tenant-scoped. PAMHA does not automatically observe display or engagement.
- **Customer adoption:** sandbox integration milestones, enabled package, integration status, support burden and renewal feedback. No CRM or customer lifecycle tracker exists.
- **Customer satisfaction:** separately collected survey/support evidence; not equivalent to recommendation feedback.
- **Wellbeing/clinical outcomes:** require a suitable research design, oversight, consent and validated measures. Do not infer them from request volume or product engagement.
- **Commercial revenue:** report only from a reconciled signed contract/invoice/accounting source. There are no evidenced sales or revenue records.
- **Infrastructure cost:** model as an assumption until hosting, provider quotes and actual allocation are measured.

Before billing, implement durable tenant usage records, well-defined billable events, idempotency, failed/retried request treatment, entitlement checks, retention, reconciliation and customer-visible reports. Avoid capturing narratives or user-level wellbeing facts for commercial reporting.
