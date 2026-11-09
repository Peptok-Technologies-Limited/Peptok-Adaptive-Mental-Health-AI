# Commercial release and tenant-state governance

This specification is not an implemented administrative workflow. The API has no tenant-state management endpoint; only an authorized external operator/control plane can eventually perform these transitions.

## Proposed states

| State | Allowed activity |
|---|---|
| `sandbox` | Synthetic data and isolated non-production credentials only. |
| `evaluation` | Technical evaluation under a written evaluation scope; no real user data unless separately approved. |
| `pilot` | Limited supervised user population only after written technical, security, privacy, safety, content and commercial approvals. |
| `production_approved` | Production activation after all approval evidence is current and support/monitoring/recovery are operational. This repository has no production-ready deployment. |
| `suspended` | Deny new recommendation data operations pending authorized review; preserve legally required operational/audit records. |
| `terminated` | Revoke credentials, close entitlements, execute agreed export/erasure and contract exit, and record approvals. |

## Required approvals before production

1. **Technical:** architecture, deployed endpoint, migration, API/SDK compatibility, load/recovery, tenant isolation and rollback.
2. **Security:** identity, scopes, secret lifecycle, threat model, vulnerability review, audit, monitoring and incident response.
3. **Privacy:** purpose, lawful basis/roles as assessed by counsel, minimization, consent/revocation, retention, access, export/erasure, processors and locations.
4. **Safety:** qualified review of use case/population, live authoritative Safety adapter, human escalation ownership, failure exercises and stop criteria.
5. **Content/professional/group suitability:** source and distribution rights, review/expiry/removal, age/locale eligibility, verification source/freshness, group safeguards/moderation responsibility.
6. **Customer configuration:** tenant identity, enabled package, policy, environment, limits, regions, contacts and tested credentials.
7. **Commercial/legal:** approved agreement/license/DPA, pricing/usage definition, support coverage, contract scope and authorized signatories.
8. **Operations:** on-call/support owner, dashboards/alerts, backup/restore test, support route, incident runbook and service measures.

Evidence must be stored in an access-controlled system with an owner, version, date, review expiry and reference from the tenant state. Package choice cannot disable mandatory Safety, privacy or security controls. Only separately authorized operators may transition a tenant, with reason and auditable approval; sales personnel and customer request payloads must not be able to activate production.

## Current state

The local demo hardcodes two ephemeral fixture principals. It is not a tenant control plane. No real tenant may be created or promoted through the repository. Stage 7 readiness remains **Development-only**.
