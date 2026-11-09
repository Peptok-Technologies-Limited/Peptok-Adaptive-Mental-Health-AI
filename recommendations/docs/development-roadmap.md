# Recommendation development roadmap

Stages 1-3 have reference implementations in this repository. Completion means the documented service/test foundations exist; it does not mean production deployment, clinical validation, or live PAMHA module integrations.

| Stage | Deliverable | Gate |
| --- | --- | --- |
| 1. Taxonomy and contracts — implemented | Four pillars, categories/subcategories/types, eligibility IDs, schemas, governance, and docs. | Registry and focused tests pass; no clinical catalog claims. |
| 2. Models and approval workflow — implemented | Central and pillar-specific models, source/evidence/eligibility/safety/feedback records, validation, and approval transitions. | Workflow is in-memory; durable workflow state and authenticated approval actors remain deployment work. |
| 3. Pillar services/API — reference implementation | Four independently owned service surfaces for content, coping tools, professional help, and support groups, hosted with a tenant-scoped SQLite repository and WSGI adapter for local reference use. | Functional tests pass. Co-hosting is not a deployment or licensing requirement. SQLite is plaintext, provider adapters are injected, and production security/recovery review is outstanding. |
| 4. PAMHA-Adapt coordination — reference implementation | Consent-aware context, independent pillar-contract candidate retrieval, fail-closed Safety, cross-pillar eligibility, deterministic heuristic ranking, preferences, explanations, and feedback/history routes. | Focused tests pass; the coordinator is not clinically validated, and PAMHA module/provider adapters are not live integrations. Pillars remain usable independently. |
| 5. Production persistence and operations | Select encrypted durable storage; operationalize retention, backups, audit retention, deletion propagation, recovery, observability, and migrations. | Security/privacy review and restore/deletion tests pass. |
| 6. Platform adapters | Connect licensed content catalogs, PAMHA-Verify, PAMHA-Safety, booking, referrals, human handoff, facilitator checks, notifications, and community operations. | Provider-specific contracts, failure handling, and ownership are tested; no adapter reports unconfirmed success. |
| 7. PAMHA module integrations | Versioned connections with Insights, Score, Memory, Knowledge, Safety, Verify, and later Converse. | Consent, tenant isolation, deletion, and failure semantics validated end-to-end. |
| 8. SDK and evaluation | Publish platform contracts, operational metrics, monitoring, refresh/removal, and release governance. | Authentication remains integration-owned; engagement is never represented as clinical effectiveness. |

Do not begin with speculative clinical scoring, foundation-model training, or a Peptok-specific interface. Do not populate production catalogues until rights, review, Safety, and platform-specific availability are confirmed.
