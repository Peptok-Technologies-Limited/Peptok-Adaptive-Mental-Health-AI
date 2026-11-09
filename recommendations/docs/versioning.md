# Recommendation versioning and lifecycle

Version dimensions are separate and must not be conflated:

- **Schema version** (`schema_version`): wire-contract version, currently `v1`. A breaking field/type change requires a new schema version and migration path.
- **Record version** (`record_version`): semantic version of an individual recommendation record. Changes to content, source, eligibility, permissions, safety, evidence, or pillar details must produce a traceable record revision.
- **Taxonomy identifiers**: stable pillar/category/subcategory/type IDs. Taxonomy evolution is managed separately from record/schema versions; do not silently repurpose an existing ID.
- **Approval events**: the Stage 2 approval workflow is in-memory and exports events without persistence. The separate Stage 3 SQLite repository persists metadata-only create/update/delete events and version history for supported records.

Keep the version originally supplied with every stored record and retain source/evidence/reviewer provenance for that revision. Revalidate dependent records when a source license, age/locale scope, Safety review, professional credential, group moderation status, or external resource changes or expires.

Suspension prevents continued serving while preserving audit history. Archival is terminal in the current workflow. Rights withdrawal, stale verification, unresolved safety concerns, or invalidated eligibility should trigger suspension/removal through the owning deployment service; do not silently replace a record with an unreviewed one.

The current models validate supported schema version and non-empty record version. The SQLite repository supports optimistic updates, retained record history for selected record types, and expiry purge operations. Database encryption, schema migration, scheduling expiry purges, audit retention, backup/recovery, and downstream cache invalidation remain deployment responsibilities.
