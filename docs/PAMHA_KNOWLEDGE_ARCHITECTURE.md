# PAMHA Knowledge Architecture and Taxonomy

## Status and purpose

This specification establishes the initial, versioned knowledge taxonomy and governance contract for PAMHA. The machine-readable source of truth is the repository's [`knowledge/`](../knowledge/) directory. It defines what the system may organize and retrieve; it does not supply a clinical knowledge corpus or authorize training.

PAMHA-Core model training, the governed knowledge corpus, retrieval infrastructure, and module behavior are separate concerns. In particular, adding or updating an approved knowledge item must not silently add it to foundation-model training. Corpus ingestion, embedding, external processing, retrieval, and training each require their own permissions and controls.

## Taxonomy

The 20 domain IDs, descriptions, scope boundaries, keywords, and applicable populations are maintained in [`domains.json`](../knowledge/taxonomy/domains.json). Subdomain definitions are in [`subdomains.json`](../knowledge/taxonomy/subdomains.json); typed relationships are in [`domain_relationships.json`](../knowledge/taxonomy/domain_relationships.json). Identifiers are stable machine interfaces: do not rename or repurpose an ID without a taxonomy version change and migration.

| Collection | Coverage |
| --- | --- |
| Clinical and Scientific Knowledge | Psychology, psychiatry, clinical mental health, psychopathology, neuroscience, research |
| Human Behaviour and Wellbeing | Emotional intelligence, stress/anxiety, positive psychology, behaviour, sleep/physical wellbeing, relationships, personal development |
| Therapeutic and Professional Knowledge | Psychotherapy/counselling, trauma, dependencies, ethics, treatments |
| Assessment and Measurement Knowledge | Screening, measurement, and research evidence |
| Safety and Crisis Knowledge | Crisis intervention, safeguarding, clinical pathways, professional ethics |
| Cultural and Contextual Knowledge | Cross-cutting cultural, linguistic, developmental, geographic, and socioeconomic context |

Collection membership is intentionally overlapping. The nine cross-cutting capabilities (including cultural/linguistic, developmental, personalization, longitudinal, conversational, safety/risk, retrieval/reasoning, recommendation, and evidence-governance capabilities) are registered in [`capabilities.json`](../knowledge/taxonomy/capabilities.json); they are not additional subject domains.

## Module routing

[`module_mappings.json`](../knowledge/taxonomy/module_mappings.json) declares candidate domain and capability routes. Insights and Score are marked `implemented_mapping_only`: their existing APIs do not perform knowledge retrieval. Converse, Safety, and Adapt are marked `planned`, consistent with the [platform architecture](pamha-architecture.md). These mappings are not clinical policy, capability implementation, or authorization to serve content. Module owners must validate the route against purpose, consent, safety, and implementation before enabling retrieval.

## Governed records and provenance

[`source.schema.json`](../knowledge/schemas/source.schema.json) and [`knowledge-item.schema.json`](../knowledge/schemas/knowledge-item.schema.json) define machine-readable metadata. Every item links to a source and records a checksum, taxonomy assignment, evidence classification, confidence, populations, locale/language, review state, and version. Source records distinguish commercial AI use from model-training permission and include rights and clinical review states. Use explicit `unknown`/`pending` values rather than inferring approval.

The [`source registry`](../knowledge/sources/source_registry.json) is empty. Schema validity does not establish licensing, evidence quality, clinical approval, or production eligibility. Apply the [evidence standards](../knowledge/governance/evidence_standards.md), [clinical review policy](../knowledge/governance/clinical_review.md), and [update policy](../knowledge/governance/update_policy.md). Preserve version history and propagate withdrawal to all derived indexes.

## Ingestion and retrieval

Ingestion and retrieval are future capabilities, not implemented services. The [ingestion contract](../knowledge/ingestion/README.md) and [retrieval contract](../knowledge/retrieval/README.md) define minimum provenance, permission, filtering, and review expectations for those implementations. In particular:

- Validate IDs and provenance before indexing; registration is not approval.
- Filter on current rights, review status, population, location, language, and purpose before retrieval.
- Keep evidence quality distinct from semantic relevance and generated explanations.
- Carry item/source versions and provenance through chunks, embeddings, caches, and responses.
- Verify provider processing, region, and retention terms before external extraction or embedding.

## Validation and change control

Run `python -m pytest tests/test_knowledge_taxonomy.py` from the repository root to verify registry references, module routes, metadata classification, and source provenance. Update the registries and tests together. Increment `taxonomy_version` for meaning or identifier changes, document migrations, and never reuse retired IDs. See [`knowledge/README.md`](../knowledge/README.md) for directory conventions.
