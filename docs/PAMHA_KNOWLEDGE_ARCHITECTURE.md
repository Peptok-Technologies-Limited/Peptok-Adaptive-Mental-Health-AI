# PAMHA Knowledge Architecture and Taxonomy

## Status and purpose

This specification establishes the versioned knowledge taxonomy, governance contract, and local reference implementation for PAMHA. The machine-readable source of truth is the repository's [`knowledge/`](../knowledge/) directory. The repository now includes a tenant-isolated SQLite knowledge store, ingestion and review workflow, keyword and optional local-vector retrieval, a grounded-response boundary, and authenticated WSGI routes. It does not supply an approved clinical knowledge corpus, a clinical safety service, or production hosting.

PAMHA-Core model training, the governed knowledge corpus, retrieval infrastructure, and module behavior remain separate concerns. Adding or updating a knowledge item never adds it to foundation-model training. Ingestion and retrieval are local; optional semantic retrieval requires an operator-provided local embedding model. No model download, training, or external processing is performed by this implementation.

## Taxonomy

The 20 domain IDs, descriptions, scope boundaries, keywords, and applicable populations are maintained in [`domains.json`](../knowledge/taxonomy/domains.json). Subdomain definitions are in [`subdomains.json`](../knowledge/taxonomy/subdomains.json); typed relationships are in [`domain_relationships.json`](../knowledge/taxonomy/domain_relationships.json). Identifiers are stable machine interfaces: do not rename or repurpose an ID without a taxonomy version change and migration.

| Collection | Coverage |
| --- | --- |
| Clinical and Scientific Knowledge | Psychology, psychiatry, clinical mental health, psychopathology, neuroscience, research |
| Human Behaviour and Wellbeing | Emotional intelligence, stress/anxiety, positive psychology, behaviour, sleep/physical wellbeing, relationships, personal development |
| Therapeutic and Professional Knowledge | Psychotherapy/counselling, trauma, dependencies, ethics, treatments |
| Assessment and Measurement Knowledge | Mental-health assessment and screening |
| Safety and Crisis Knowledge | Crisis intervention, safeguarding, clinical pathways, professional ethics |
| Cultural and Contextual Knowledge | Cross-cutting cultural, linguistic, developmental, geographic, and socioeconomic context across all 20 domains |

Collection membership is intentionally overlapping. The eight target cross-cutting intelligence capabilities are represented in [`capabilities.json`](../knowledge/taxonomy/capabilities.json), alongside evidence governance as a separate supporting capability; none is an additional subject domain. Taxonomy declarations do not mean the computational capability is implemented.

## Module routing

[`module_mappings.json`](../knowledge/taxonomy/module_mappings.json) declares candidate domain and capability routes. Insights and Score are marked `implemented_mapping_only`: their existing APIs do not perform knowledge retrieval. Converse, Safety, and Adapt are marked `planned`, consistent with the [platform architecture](pamha-architecture.md). These mappings are not clinical policy, capability implementation, or authorization to serve content. Module owners must validate the route against purpose, consent, safety, and implementation before enabling retrieval.

## Governed records and provenance

[`source.schema.json`](../knowledge/schemas/source.schema.json) and [`knowledge-item.schema.json`](../knowledge/schemas/knowledge-item.schema.json) define machine-readable metadata, enforced at runtime by `TaxonomyRegistry`. Items record taxonomy, evidence classification, confidence, populations and age groups, locale/language, limitations, review state, content checksum, and version. Source records include publisher/author, publication and review dates, distinct commercial/retrieval/redistribution/training permissions, permission evidence reference, rights review, and clinical review. `KnowledgeRepository` persists tenant-scoped source and item versions, source documents, content, chunks, processing events, and audit events. Use explicit `unknown`/`pending` values; the code cannot establish that human rights or clinical judgments are correct.

The checked-in [`source registry`](../knowledge/sources/source_registry.json) remains empty. Schema validity does not establish licensing, evidence quality, clinical approval, or production eligibility. Apply the [evidence standards](../knowledge/governance/evidence_standards.md), [clinical review policy](../knowledge/governance/clinical_review.md), and [update policy](../knowledge/governance/update_policy.md). The repository keeps historical versions and filters withdrawn/restricted material from retrieval. Use the SQLite backup method before operational maintenance; no production backup schedule, encryption-at-rest, or multi-instance coordination is provided here.

## Ingestion and retrieval

The local implementation uses the existing document extractors and data-cleaning helpers, preserves originals in a tenant-derived directory, screens extracted text for known PII/sensitive patterns, and stores review-pending knowledge items. The SQLite FTS5 index powers keyword retrieval. Optional sentence-transformer embeddings can be enabled with an operator-provided local model; semantic quality and model rights are not verified by code. Retrieval applies source/item rights, current-review, population, geography, language, and purpose filters before returning provenance. These safeguards are not a complete privacy classifier or a clinically validated quality system.

The API is exposed through `pamha_core.knowledge.api.create_wsgi_app` and requires an authenticator callback that returns an existing `TenantPrincipal`. Routes cover taxonomy, search, optional guarded answer generation, source/document administration, reviews, updates, withdrawals, reprocessing, and audit events. Callers must provide actual credential verification and production deployment controls. See the [ingestion guide](../knowledge/ingestion/README.md) and [retrieval guide](../knowledge/retrieval/README.md).

The RAG boundary injects a safety gate and generator and abstains when either safety or approved evidence is unavailable. It checks generated citation IDs against retrieved chunks, but it does not assess whether a statement is clinically valid, detect crises, or replace PAMHA-Safety, human review, or emergency services. Knowledge retrieval is implemented as a foundation, not a validated reasoning capability. Cultural/linguistic, developmental, personalization, longitudinal, conversational, safety/risk, and recommendation computations remain unimplemented here; taxonomy declarations alone do not provide them.

## Validation and change control

Run `python -m pytest tests/test_knowledge_taxonomy.py tests/test_knowledge_repository.py tests/test_knowledge_api.py` from the repository root to verify registry references, metadata classification, tenant-isolated persistence, permissions, retrieval, API scopes, and safety/generation boundaries. Update registries and tests together. Increment `taxonomy_version` for meaning or identifier changes, document migrations, and never reuse retired IDs. See [`knowledge/README.md`](../knowledge/README.md) for setup and operational limits.
