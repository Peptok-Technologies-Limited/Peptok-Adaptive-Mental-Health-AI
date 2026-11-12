# Operations and incident-response runbook

This is an operator procedure template, not proof that production infrastructure or on-call operations exist. Assign named human owners and adapt the steps to the selected hosting, database, identity, Safety, Verify, consent, logging and backup providers before launch.

For event categories, immutable audit requirements, incident roles, and exercise
criteria, see [Security monitoring, audit, and incident response](../../docs/security-monitoring-and-incident-response.md).

## Routine operations

1. Monitor the gateway, application, database, PAMHA-Safety and PAMHA-Verify independently. `/v1/health` is liveness only; it is not dependency readiness.
2. Alert on authentication failure spikes, 429 rates, 5xx responses, stale/failed Safety and Verify providers, database errors, backup failures, unusual tenant activity, and deletion/export backlog.
3. Use request IDs for correlation. Do not log bearer tokens, private journal or conversation text, therapist communications, full request/response payloads, or unnecessary wellbeing facts.
4. Verify retention purge and privacy deletion propagation through application storage, provider copies, event stores, exports, caches and backups.
5. Review tenant access, scopes, quotas, integration health and credential age through the host's controlled administrative plane. This repository does not implement that plane.

## Credential compromise

1. Human incident commander confirms affected integration and scope.
2. Revoke the credential at the authoritative issuer immediately; disable the tenant/integration if revocation is uncertain.
3. Preserve security metadata and request IDs without copying secrets or private user payloads.
4. Rotate any dependent secrets, validate issuer/audience/scope configuration, and test with a newly provisioned credential.
5. Assess tenant-scoped access and data exposure with authorized privacy/security staff.
6. Notify affected organizations/people and regulators as required by legal counsel and applicable contracts/law.
7. Record timeline, impact, decisions, corrective action and approval. Do not claim incident closure until revocation and access review are verified.

## Safety or verification provider outage

1. Confirm provider outage via its authorized health channel.
2. Keep recommendation generation fail-closed when Safety cannot provide a current affirmative decision. Do not bypass or replace the Safety adapter.
3. Exclude professional candidates when verification is missing, stale or unavailable.
4. Communicate service limitations to integration operators; use a separately governed crisis pathway if the platform has one.
5. Restore only after provider health and policy/version compatibility are checked. Review affected request IDs.

## Data exposure or privacy incident

1. Restrict access and isolate affected tenant/service using the host control plane.
2. Preserve necessary audit evidence under restricted access; avoid exporting affected health data into tickets or chat.
3. Identify data categories, tenants, time range, recipients, processors and copies with privacy/security leads.
4. Revoke compromised credentials and close the access path; do not delete evidence before the incident lead authorizes preservation.
5. Execute correction, export, erasure and notification obligations with the tenant and qualified counsel.
6. Validate downstream deletion and backup expiry; document any irrecoverable residual backup copies and expiry.

## Database corruption / accidental deletion

1. Stop writes or isolate the affected service; do not overwrite the last known-good backup.
2. Record current database, migration and artifact versions.
3. Restore encrypted backup to an isolated environment; validate integrity, tenant boundaries, counts, migration compatibility and deletion state.
4. Obtain owner approval before switching production traffic.
5. Reconcile writes since the backup using authorized logs/queues; do not replay private events without purpose and consent.
6. Record measured recovery time and data-loss interval. RTO/RPO remain undefined until tested against the chosen infrastructure.

## Failed deployment

1. Halt rollout and route traffic only to a compatible last-known-good artifact.
2. Do not roll back application code against an incompatible database schema; use the tested migration compatibility procedure.
3. Check liveness, readiness, Safety/Verify/consent dependency health, tenant-isolation smoke tests and representative API/SDK operations.
4. Keep promotion blocked until a human release owner approves remediation and verifies the rollback path.

## API outage

1. Use gateway and service telemetry to identify whether the fault is auth, storage, Safety, Verify, or application.
2. Fail closed for Safety and fail safely for professional verification; never provide fabricated recommendations.
3. Prefer disabling non-critical analytics separately; analytics outage must not silently alter recommendation or safety decisions.
4. Communicate status and recovery updates to tenant contacts; retain only operational metadata needed to diagnose.
5. Complete post-incident review and add regression/fault tests before closure.

## Backup, restore, RTO and RPO

No production backup implementation or restoration test exists in this repository. Backup frequency, encryption, immutable copies, retention, access separation, and geographic placement must be selected by the operator. RTO/RPO are **not established**; do not publish targets until restore drills measure them. Test both accidental deletion and database corruption in an isolated environment before customer production.
