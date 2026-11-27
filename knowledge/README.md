# PAMHA Knowledge System

This directory is the authoritative, versioned taxonomy and governance contract for PAMHA knowledge. It is not itself a populated document corpus or PAMHA-Core training material. The checked-in source registry is intentionally empty; no source or clinical content is approved by this specification. A local knowledge service is implemented in `src/pamha_core/knowledge`.

## Contents

- `taxonomy/`: domain/subdomain registry, six collections, cross-cutting capabilities, relationships, module routing declarations, and the Mental Health Issues & Conditions catalogue.
- `sources/`: governed source registry. Register sources only after rights and review requirements are met.
- `schemas/`: JSON Schemas for source records, retrieval-ready item metadata, and structured mental-health issue records.
- `governance/`: evidence, clinical/safety review, and lifecycle requirements.
- `ingestion/` and `retrieval/`: implementation guidance and known limitations for the local service.
- `tests/`: taxonomy and metadata contract tests.

Machine-readable files use JSON, matching the repository's existing contract conventions and avoiding a YAML parser dependency. Validate the registry from the repository root with `python -m pytest tests/test_knowledge_taxonomy.py`.

## Separation of concerns

1. **Taxonomy** identifies topics and scope.
2. **Knowledge corpus** is separately permissioned and reviewed. The checked-in registry is empty; operators add sources and materials to a separately configured tenant-scoped SQLite store.
3. **Knowledge retrieval** is implemented as keyword retrieval with optional, operator-configured local embeddings. The module mappings remain routing declarations, not live module integrations.
4. **PAMHA-Core** is model/training infrastructure. Taxonomy or retrieved knowledge is not fed into model training unless separately authorized, reviewed, and explicitly configured.
5. **PAMHA modules** apply relevant knowledge only within their capabilities, consent, safety policy, and limitations.

## Mental Health Issues & Conditions taxonomy

The taxonomy is an additive domain in the existing registry: 15 category subdomains contain 83 issue titles. The 20 additional flat-list titles are retained separately as listing labels, with explicit links to related canonical taxonomy entries. Clinical conditions, topics, identity topics, professional/medico-legal services, assessments, and support-information labels have distinct record types; a relationship does not assert clinical equivalence. No supplied title explicitly identifies a medico-legal service.

The catalogue in `taxonomy/mental_health_issues_conditions.json` is taxonomy-only and carries no source-provenance metadata. Its intended future purpose is to organize evidence-based, clinically reviewed education and support for understanding, coping, prevention where supported, recovery, and appropriate referral. The catalogue itself contains labels, not clinical guidance or outcome guarantees, and remains pending clinical review. Its authenticated read-only taxonomy endpoint is `/v1/knowledge/taxonomy/mental-health-issues`. The endpoint does not retrieve clinical education and its existence does not approve any record. Source provenance and rights review remain mandatory for corpus documents and substantive knowledge items.

`schemas/mental-health-issue-record.schema.json` defines the record fields available for later evidence-backed completion, including aliases, clinical references, review assignment/status, approval time, review schedule, version history, and escalation/referral fields. Taxonomy-only records omit provenance; any non-taxonomy clinical record must include source provenance. Clinical fields are intentionally unpopulated. This is not a clinically complete domain or a source-registry entry.

The taxonomy version is 1.2.0. No database migration, corpus ingestion, tokenizer fitting, model training, or clinical approval is included. See the [architecture and migration note](../docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md#mental-health-issues--conditions-taxonomy-integration).

## Local implementation

`KnowledgeRepository` creates a separate SQLite store and managed raw-document directory; it never reuses or modifies the training-corpus registry. A fresh database is initialized at schema version 1. Initialization refuses an unversioned non-empty database. Use `KnowledgeRepository.backup()` before operational changes. No schema migration beyond the initial version, scheduled backup, encryption-at-rest, or production storage service is included.

The workflow is: register a pending source; review rights and clinical status; ingest a supported document; review each pending extracted item; retrieve only approved/current/permissioned material. Source updates reset rights and clinical review to pending; withdrawal and item updates preserve versions. The existing text screen checks known PII and sensitive-data patterns, but is not a comprehensive privacy detector.

The WSGI adapter is created by `pamha_core.knowledge.api.create_wsgi_app(repository, authenticate)`. The authentication callback must verify the bearer credential and return a `TenantPrincipal` whose tenant is taken from trusted identity, never request JSON. Supported scopes are `knowledge:read`, `knowledge:answer`, `knowledge:redistribute`, `knowledge:admin`, `knowledge:review`, and `knowledge:audit`. Host-level TLS, credential issuance/rotation, persistence hardening, monitoring, and deployment are outside this library.

Keyword search works without optional dependencies. Install `pamha-core[knowledge]` only when using `SentenceTransformerProvider`, and provide a separately approved model already present locally with an operator-assigned model version; model downloads are disabled. The RAG adapter requires an injected safety gate and generator, abstains on missing safety/evidence, and validates citation references, but is not a crisis detector or clinically validated service.

Start at [the architecture specification](../docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md). See the [source governance policy](governance/evidence_standards.md), [clinical review policy](governance/clinical_review.md), [update policy](governance/update_policy.md), [ingestion guidance](ingestion/README.md), and [retrieval guidance](retrieval/README.md).
