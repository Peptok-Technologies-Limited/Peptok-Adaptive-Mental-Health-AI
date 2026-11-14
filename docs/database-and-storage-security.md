# Database and storage security

## Status and scope

PAMHA's repository includes SQLite implementations for recommendation records,
wellbeing scores, and tenant knowledge documents. Recommendation data can
include journals, therapy preparation, and other highly sensitive health
information. SQLite files and their journals are not encrypted by this
application. The PostgreSQL adapter enforces certificate-verified TLS and the
migration defines RLS; Terraform defines managed encryption for a private RDS
instance, but those resources have not been provisioned. Protected
backup/restore deletion, a tamper-resistant audit sink, and production
deployment verification are not implemented.

The sensitive SQLite repositories now require an explicit local environment
(`development`, `dev`, `testing`, `test`, or `local`) and refuse to initialize
when `PAMHA_ENVIRONMENT` is absent or names any other environment. This is a
fail-closed deployment gate, not encryption. It deliberately means these
repositories cannot be used for production or staging health data; a secured
production repository adapter must be selected before deployment.

The local Compose configuration binds inference state to the host and listens
on loopback. It is a local reference setup, not a production storage or network
security profile.

The selected production direction for sensitive repositories is AWS RDS for
PostgreSQL with KMS encryption and database row-level security. Code now
includes tenant-role PostgreSQL adapters for recommendation records and scores,
an explicit checksum-tracked migration with RLS/tombstones, and a durable
deletion coordinator for those two stores. Terraform also defines an encrypted,
private RDS instance. None of these AWS resources have been applied, and the
adapters have not been verified against a deployed RDS environment. Knowledge
documents, external processors, backups, logs, caches, and model artifacts
remain outside the deletion coordinator. See the
[retention, deletion, backup, and restore design](data-retention-and-deletion-architecture.md)
for the data inventory, tombstone flow, and remaining gates.

Migration `002_token_revocations.sql` adds tenant-isolated PostgreSQL storage
for Cognito token revocations. It stores hashes of `jti` and `origin_jti`, gives
read, write, and expiry-maintenance operations separate database roles, and
does not grant these privileges to `pamha_runtime`. The runtime checker performs
a database lookup for each authentication and has no positive-result cache.
`origin_jti` records require an explicit expiry from the trusted Cognito session
lifecycle; cleanup may remove them only after that expiry. The schema and
provider are implemented, but no production reader/writer/maintenance login,
session-expiry integration, cleanup schedule, or deployed RDS connection has
been configured or independently verified.

The repository also contains an unapplied Terraform network/logging/artifact
foundation with isolated data subnets and a reserved PostgreSQL security-group
path. It does not create RDS or a database-specific KMS key, and no application
database identity or adapter is connected. Its artifact/log/audit KMS keys and
the reserved network path must not be interpreted as production storage
controls or as evidence that AWS resources have been deployed.

## Existing application controls

- Recommendation, score, and knowledge queries derive tenant scope from the
  authenticated principal and use tenant-qualified database queries.
- Recommendation APIs now apply a default in-process limit of 120 requests per
  tenant per minute. Private journal, gratitude, habit, and recommendation
  history requests are capped at 100 records per response.
- Recommendation writes, updates, deletes, retention purges, and subject
  erasures produce metadata-only audit events in the same SQLite database.
  Reads are not yet comprehensively audited, and an administrator able to
  modify the database can alter or remove these events.
- These controls reduce accidental cross-tenant access and constrain routine
  API harvesting. They do not constrain a compromised process with direct
  access to its database file, stop a database administrator, or provide
  cluster-wide rate enforcement. In-memory rate limiting is local to one
  process and can be bypassed across workers or replicas.

## Required production architecture

Do not process real journals, therapy notes, or other user health data until
all of the following are implemented and independently verified:

1. **Encrypted transport:** terminate TLS at an approved gateway or database
   endpoint, require TLS for every service-to-service and application-to-
   database connection, validate certificates, and disable plaintext fallback.
   The WSGI application itself is not a TLS terminator.
2. **Encrypted storage and key isolation:** use a production database and
   storage service with encryption at rest. Keep encryption keys in a managed
   KMS/HSM, separate from database backups and application configuration;
   scope key use to the workload and data partition that needs it, and test
   rotation and revocation. Do not treat disk encryption alone as protection
   from a running compromised process.
3. **Independent data boundaries:** separate sensitive journals/therapy notes
   from model artifacts, general knowledge content, analytics, and operational
   logs. Give each service a distinct workload identity and least-privilege
   database role. Prefer tenant- or cell-scoped credentials and keys so one
   service identity cannot read the entire PAMHA environment.
4. **Database-enforced tenant isolation:** use row-level security or a
   physically isolated database/schema per tenant where supported. The
   PostgreSQL migration maps database login roles to tenants and derives the
   tenant from `session_user`; it does not trust an application-settable
   tenant GUC. The token-revocation migration provides separate RLS-scoped
   reader, writer, and maintenance roles. Provision each login through a
   restricted administrator and test that missing or mismatched role mappings
   are denied. Application-only `WHERE tenant_id = ?` predicates are not
   database RLS.
5. **Auditing:** record authenticated actor, tenant, action, resource category,
   decision, and time for sensitive reads, writes, exports, administrative
   changes, and denied access. Never copy journal text, credentials, or raw
   request bodies into logs. Stream events to an independently administered,
   append-only/tamper-evident audit destination and alert on unusual bulk reads.
6. **Backups and restore:** encrypt backups with separately controlled keys,
   restrict backup and restore identities, retain immutable/offline copies,
   document expiry/deletion propagation, and regularly test isolated restores
   and recovery objectives. Include journal/WAL-consistent snapshots and
   verify that restore tools do not expose data to ordinary application roles.
7. **Extraction controls:** enforce quotas at a shared gateway or distributed
   limiter, scope quotas to authenticated principal and tenant, require a
   separate audited export permission for any bulk export, alert on anomalous
   read volume, and test bypass across replicas. The repository currently has
   no bulk export API.

Before accepting a deployment, test database policies with cross-tenant
negative cases, measure restore and deletion behavior across backups, verify
TLS and key policies from the deployed workload, and exercise a compromised
service identity against every other data store. Keep the results and residual
risks in the release record.

## Acceptance status

The application has tenant-qualified access paths and basic request/page
bounds, and it prevents the included sensitive SQLite backends from being
selected for staging or production. PostgreSQL adapters and database-enforced
tenant isolation are implemented in code, but still need live database
integration validation and an independently reviewed deployment. Comprehensive
read auditing, protected-backup deletion/restore, distributed extraction
controls, Knowledge ownership/deletion, and deployment verification are
unfinished. Therefore the Priority 5 acceptance criterion is **not yet met**:
a production component-compromise assessment has not been performed, and these
development repositories must not hold real-user data.
