# Data retention, deletion, backup, and restore

## Status and guardrails

This is a repository-grounded design and implementation baseline, not a legal
opinion, production deployment, or claim of UK GDPR or Ugandan-law compliance.
Retention periods for personal-data categories remain unapproved. The example
configuration marks its values as proposed, and the 30-day backup window is a
planning proposal only. No existing records are deleted and no lifecycle or
backup policy is activated by this change.

The sensitive SQLite repositories are restricted to local development and test
environments by `require_local_sqlite`. Code includes PostgreSQL adapters for
recommendation records and wellbeing scores, a tenant-role RLS/tombstone
migration, and a durable deletion ledger/coordinator with target receipts. A
recovery operation can replay a verified tombstone manifest against the
configured deletion targets before restored services accept traffic. CI
exercises a disposable PostgreSQL dump/restore and checks deletion requests,
tombstones, receipts, and RLS state. Terraform defines a private, encrypted
RDS instance but has not been applied; Knowledge and external-processor
targets, live RDS reconciliation, and production workload wiring remain
unverified. Therefore real-user data remains blocked from the included storage
implementations.

## Repository data inventory

| Data and category | Current location / copies | Current deletion or expiry behavior | Gaps and treatment |
|---|---|---|---|
| Journals, coping activities, preferences, recommendations, support-group records, feedback | Tenant-scoped JSON in `recommendation_records`; edited versions in `recommendation_record_history`; metadata-only `recommendation_audit_events`; SQLite for local use or PostgreSQL in the new production adapter. | Individual record deletion and subject-wide deletion remove current and history rows. `purge_expired` removes expired rows. Some service constructors previously supplied fixed 90/180/365-day TTLs; these are now optional/configurable instead of legal defaults. | SQLite is local/test only. The coordinator verifies this store and scores only; audit identifiers may remain, and the durable tombstone/request ledger intentionally retains subject references. Knowledge, external processors, backups, and account state are not coordinated. No account export or inactivity worker exists. |
| Mood/behavior summaries and wellbeing scores | `score_records.result_json`, including dimensions, coverage, subject/consent references, and prior-score links. | Tenant/subject-scoped history deletion exists. There is no scheduled TTL. | A PostgreSQL score adapter is registered as a deletion target. Live RDS validation and integration with account lifecycle remain outstanding; no approved scheduled TTL exists. |
| Knowledge source documents and derived search data | SQLite `sources`, `documents`, `items`, `contents`, `chunks`, `chunk_search` FTS index, and JSON embeddings. Original document bytes are written separately below `documents_dir`. A manual SQLite backup copies only the database. | Source withdrawal restricts future processing but does not erase raw files, prior content, chunks, embeddings, or FTS entries. There is no subject-level ownership field or account erasure operation. | Treat content and vectors as sensitive. Do not ingest personal journals into this repository until ownership, deletion, and processor contracts exist. A custom `EmbeddingProvider` may call an external processor; no provider receipt/deletion contract is defined. |
| Corpus governance, consent, and rights records | SQLite data registry: source/document metadata, privacy activities, consent records, subject tokens, request history, authority decisions, processing events. Raw corpus files and prepared datasets/manifests are outside the registry at configured paths. | Retention assessment expiry blocks preparation/verification; privacy request workflows record actions. Registry dispositions do not delete external files or derived datasets. | An opaque subject token is still linkable by the controller. Include raw files, prepared JSONL/Arrow/HF datasets, tokenizers, checkpoints, and reports in source-specific withdrawal/erasure reviews. |
| Candidate language cache | `document-language-profile-cache.sqlite`: SHA-256 key derived from normalized full text plus language profile. | Cache invalidation is algorithm-version based; no source-to-cache deletion index exists. | A digest is not anonymization. Treat as sensitive and either key it by source/document for deletion or disable persistence for personal data. |
| Inference/model registry | SQLite model/version/deployment metadata and event history; model files and manifests live in configured filesystem/object paths. | Model version/deployment lifecycle exists; it is not a user-data deletion mechanism. | Keep model artifacts separate from live user stores. Training-data lineage and any required retraining/unlearning assessment must be recorded outside the registry. |
| In-memory longitudinal state and request processing | Process memory; no durable queue/cache implementation was found in the repository. | Subject deletion is process-local. Restart clears memory. | Deployment telemetry, crash dumps, worker memory, and external queues are not observable here and must be inventoried by the integrating platform. |
| Logs and audit output | Application logging includes operational messages, exception traces, actor/tenant references, and resource identifiers; deployment log sinks are external. | No repository-wide log retention or deletion propagation policy exists. | Never log raw journals or request bodies. Configure redaction, access control, retention, and deletion/hold behavior at each deployed log sink. |
| Object storage, vector service, and queues | No built-in S3/object store, external vector database, or durable queue adapter was found. Knowledge stores embeddings and FTS content in SQLite; an embedding provider is injectable. | Not applicable inside this repository; deployment integrations may add copies. | Every deployed provider/storage/queue must be registered as a deletion target and provide a verifiable erase operation before processing personal data. |
| Backups and operational logs | Knowledge has a manual SQLite database backup helper; it does not include raw document files. The Terraform foundation defines a KMS-encrypted/versioned model-artifact bucket with a configurable 90-day noncurrent-version expiry default, 365-day CloudWatch log defaults, and versioned audit/access-log buckets without object expiry. These are configuration defaults, not user-data database backups. | No managed database backup/restore or expiry worker exists. No data-deletion reconciliation is connected to artifact versions or logs. | Do not change these existing values without approval. Review whether artifact/checkpoint lineage can contain personal data, approve audit-log periods, and configure deletion/expiry evidence. The example separately proposes daily encrypted RDS backups with a maximum rolling 30-day retention, pending approval. Immutable backups must be tombstone-reconciled before restored data is exposed. |

This inventory describes repository code only. It cannot discover cloud account
resources, customer-controlled exports, gateway logs, identity-provider
records, support systems, or third-party processor copies.

## Target data lifecycle and deletion propagation

The production design is an authenticated, idempotent workflow. A request is
not complete until every applicable target reports verified absence or a
documented, approved legal exception:

1. Authenticate the requester and verify account/subject ownership through the
   integrating identity provider. Resolve the request to a tenant-scoped,
   opaque subject reference; do not place journal text or direct identifiers
   in the deletion ledger.
2. Record a durable deletion request and tombstone in the encrypted RDS
   control store. Immediately block new reads, writes, recommendations,
   embeddings, exports, and training ingestion for the subject. Tombstones
   must be checked by online APIs and background jobs before creating derived
   data.
3. Check for an approved legal hold. A hold must identify the applicable
   records, legal basis, authorizing reviewer, review/expiry date, and access
   restrictions. Hold only the minimum required records; continue deletion of
   all other data. A hold does not authorize ordinary processing.
4. Dispatch idempotent deletion tasks to registered targets: recommendation
   records and histories; wellbeing scores; user-linked profiles, summaries,
   preferences and analytics; knowledge chunks, FTS rows, embeddings and raw
   files; local caches; and each external processor or storage service.
   Training pipelines must reject tombstoned subjects and record exclusion
   evidence for future dataset builds.
5. Each target returns a metadata-only receipt. The coordinator independently
   queries for remaining subject-linked rows/files/index entries and records
   `verified_absent`, `exception_held`, or `retry_required`. Do not mark the
   request complete while any target is unverified.
6. Produce a portable data export from authorized source adapters before
   erasure when requested. Export only the authenticated subject's data,
   exclude other tenants and secrets, record the export receipt, and apply a
   short-lived download policy approved by the controller. No cross-store
   account export endpoint currently exists.
7. Keep a protected audit record containing request ID, a protected subject
   reference, category, target, request/completion timestamps, outcome,
   backup-expiry state, and minimized exception reference. Never copy deleted
   journal content into the audit record.
8. Before restoring a backup, restore into an isolated/quarantined environment,
   apply migrations, replay all deletion tombstones newer than the backup,
   run target-specific absence checks, and only then permit service traffic.
   Record the restore and deletion reconciliation evidence.
9. Keep training datasets logically separate from live records. For data
   already incorporated into an approved model, preserve lineage and perform
   a documented legal/technical assessment of exclusion, retraining, or other
   mitigation; do not promise model unlearning unless it is validated.

The PostgreSQL coordinator persists tombstones, request status, and
target-by-target receipts, and can invoke recommendation and score adapters.
`reapply_tombstones` accepts a recovery manifest only after the deployment
independently verifies its provenance and completeness, reopens each deletion
request, and requires every configured target to verify absence. Run it in an
isolated restore environment with service traffic disabled; failure must block
readiness. Its completion status means only those registered targets verified
absence; it does not establish cross-store or whole-account erasure. Knowledge
data currently lacks subject ownership, so it cannot safely satisfy account
erasure without a schema/ingestion change. A manifest stored only in the same
stale backup cannot prove that it contains tombstones created after that
backup.

The enterprise differential-privacy budget is also durable release evidence.
Its tenant policy and per-release epsilon ledger are included in PostgreSQL
backups and have no automatic expiry. Restored services must reconcile releases
published after the selected backup against an independently retained release
record or a WAL recovery point before allowing new aggregates; otherwise a
restore could forget already-spent privacy budget.

## Retention configuration

[`data-retention-policy.example.json`](../configs/data-retention-policy.example.json)
is a versioned per-environment template. It separates active-account maximum
age from inactive-account grace periods by data category. Unresolved periods
are `null`; this means no scheduled age deletion is authorized, not that
indefinite retention has been approved. The runtime
[`DataRetentionPolicy`](../src/pamha_core/data/governance/retention.py) loader
validates the selected environment. Service construction in staging and
production fails without an environment-matched policy; production also
requires the policy status to be `approved`. A policy marked `proposed` never
produces automatic record expiry. The deployment composition root must load
the policy (for example with `DataRetentionPolicy.from_environment()`) and
inject it into each service.

The example proposes (but does not activate) daily backups and a 30-day
rolling expiry. `purge_expired` remains false while the backup policy is
proposed. Neither the configuration nor the code applies a lifecycle rule to
AWS. The controller must approve category periods, account inactivity notice
and grace, audit retention, backup retention, and any legal-hold policy before
changing the environment file to `approved`.

The existing hardcoded 90/180/365-day service retention defaults have been
removed in favor of explicit overrides or injected category policy. An
unconfigured service does not silently choose a statutory period. Data
retention configuration is not an account-lifecycle service and does not by
itself detect inactive accounts or delete data.

## Proposed RDS backup and disaster-recovery policy

Subject to explicit operational approval:

- RDS PostgreSQL in private subnets, TLS certificate validation, KMS-managed
  encryption at rest, restricted backup roles, and no public database access.
- Daily encrypted backups; proposed maximum rolling retention: 30 days.
  Treat this as a service operational proposal, not a legal retention period.
- Keep backup key administration separate from routine application roles.
  Restrict restore and export to a separately audited recovery role.
- Test isolated restore, tenant isolation, application recovery, deletion
  tombstone replay, and backup-expiry evidence on a documented schedule.
- Expired backups are purged only after the retention setting is approved and
  a non-production policy test demonstrates the selected AWS lifecycle.
- Deletion is immediate in active systems after verification. A copy in an
  immutable backup remains unavailable to normal operation and must not be
  reintroduced on restore; record its scheduled expiry and verify deletion
  after expiry.
- Define and approve RPO/RTO, cross-region copy rules, legal-hold exceptions,
  key revocation behavior, and whether an AWS Backup vault lock is required.

These are design requirements only. Terraform now defines an RDS database and
database-specific KMS key, but they have not been provisioned. No AWS Backup
plan, database IAM role, alarm, or destructive lifecycle policy was applied.

## Deletion verification and acceptance evidence

For each deletion request, the release-ready coordinator must retain a
target-by-target receipt and prove:

- no active or historical user payload remains in each primary database;
- derived profile, recommendation, score, summary, embedding, FTS, cache, and
  index rows are absent or appropriately anonymized;
- object files and external processor copies return a verifiable deletion
  receipt;
- training manifests exclude the subject and affected source; model lineage
  records any required mitigation assessment;
- immutable backups are tombstone-protected until expiry and are absent after
  expiry; and
- an isolated restore replays tombstones before its readiness check succeeds.

Automated tests should seed synthetic subject data in every target, request
erasure, verify each target and audit outcome, restore a pre-deletion snapshot,
and verify the tombstone blocks reappearance. Tests must use synthetic data
and must never issue destructive commands against production resources.

The `verify_subject_deletion` utility produces a metadata-only verification
report with an HMAC-protected subject fingerprint. PostgreSQL integration tests
exercise tenant isolation, coordinated deletion, target failure/retry, and
replay of a completed deletion tombstone against a synthetic restored target.
The CI job performs an isolated `pg_dump`/`pg_restore`, checks migration,
deletion request, tombstone, receipt, RLS, and probe counts, and emits backup
and restore-test durations. These are test-environment smoke measurements, not
production RPO/RTO evidence. No external processor receipt protocol or live
restore gate is deployed. Tombstones and the deletion ledger retain
tenant-scoped subject references to prevent recreation and support retries;
their retention/minimization period requires explicit approval. Accordingly,
this remains partial evidence, not proof of complete deletion propagation or
operational recovery.

## Legal and operational decisions still open

- Controller-by-controller lawful basis, purpose, notices, consent/withdrawal
  requirements, and applicable UK GDPR / Ugandan-law erasure exceptions.
- Approved active-account periods and inactivity definition, notification,
  grace, and account closure behavior for every data category.
- Data subject identity/ownership verification and authenticated export
  workflow, format, delivery channel, and export expiry.
- Legal-hold authority, evidentiary scope, periodic review interval, and
  deletion after the hold ends.
- Formal approval of the proposed 30-day backup period, RPO/RTO, immutable
  backup configuration, cross-region copies, and deletion evidence.
- Review of existing Terraform defaults: 90-day noncurrent model-artifact
  versions, 365-day CloudWatch application/flow-log retention, and no configured
  object expiry for S3 audit/access logs. No current production setting was
  changed.
- RDS account/region, VPC/subnets, KMS key ownership/rotation, database
  migration strategy, service roles, RLS policy, and operational monitoring.
- Subject-key propagation across stores and external processors, including
  provider data-processing agreements, deletion APIs, and receipts.
- Retention of pseudonymous deletion/audit records and how to reconcile legal
  accountability with minimization after account erasure.
- Training lineage and model remediation when data has already been used in a
  model; technical feasibility and legal necessity require case-specific
  review.
- Deployment inventory for customer exports, gateways/logs, analytics,
  support systems, queues, and other resources outside this repository.

Obtain qualified UK and Ugandan privacy/legal review before approving periods
or exceptions. Storage limitation, purpose limitation, minimization, and
erasure are deployment obligations; a configurable file or passing test does
not establish compliance.

## Implementation and deployment checklist

- [ ] Implement PostgreSQL repositories and migrations; enforce tenant RLS in
  the database and test missing, forged, and cross-tenant context.
- [ ] Provision the approved RDS environment only after region, residency,
  account boundaries, key ownership, retention, RPO/RTO, and budget are signed
  off. Connect only workload-scoped database identities; do not reuse the
  foundation's reserved security-group rule as proof of deployment.
- [ ] Build a durable deletion ledger/coordinator, tombstones, per-store
  adapters, knowledge ownership/deletion indexing, external processor
  receipts, and retry/reconciliation behavior.
- [ ] Implement authenticated export, account inactivity, legal holds, and
  retention scheduling only after the controller approves the policy values.
- [ ] Add isolated backup restore, tombstone replay, target absence checks, and
  backup expiry verification. Keep expiry purging disabled until approval and
  a successful non-production lifecycle test.
- [ ] Review the existing 90-day artifact-version and 365-day CloudWatch
  defaults, plus non-expiring S3 audit/access logs; change no existing setting
  until the owner approves the new values and verifies the plan.
- [ ] Run security-sensitive approval, identity, authorization, privacy, and
  deletion tests in CI; add secret/history scanning, SBOM generation, and
  provenance attestations before treating CI as a production release gate.
- [ ] Add XML byte/decompression/time limits and process isolation; validate
  acquisition host and egress policy. Redirects are currently refused.
- [ ] Evaluate memorization and membership-inference risk against each release
  model using a documented, privacy-reviewed test set and acceptance threshold.
- [ ] Verify credential rotation/revocation, privileged MFA, alert ownership,
  and incident/restore runbooks in the deployed Cognito/AWS environment.

Each checkbox requires an owner, test or deployment evidence, and a recorded
acceptance decision. These tasks do not authorize deployment, production data
handling, or changes to existing retention values.
