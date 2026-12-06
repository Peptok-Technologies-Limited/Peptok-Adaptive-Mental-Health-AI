# PAMHA Knowledge Architecture and Taxonomy

## Status and purpose

This specification establishes the versioned knowledge taxonomy, governance contract, and local reference implementation for PAMHA. The machine-readable source of truth is the repository's [`knowledge/`](../knowledge/) directory. The repository now includes a tenant-isolated SQLite knowledge store, ingestion and review workflow, keyword and optional local-vector retrieval, bounded authenticated routes, liveness/readiness checks, subject deletion, and a grounded-response boundary. It does not supply an approved clinical knowledge corpus, a clinical safety service, or production hosting.

PAMHA-Core model training, the governed knowledge corpus, retrieval infrastructure, and module behavior remain separate concerns. Adding or updating a knowledge item never adds it to foundation-model training. Ingestion and retrieval are local; optional semantic retrieval requires an operator-provided local embedding model. No model download, training, or external processing is performed by this implementation.

## Taxonomy

The 21 domain IDs, descriptions, scope boundaries, keywords, and applicable populations are maintained in [`domains.json`](../knowledge/taxonomy/domains.json). Subdomain definitions are in [`subdomains.json`](../knowledge/taxonomy/subdomains.json); typed relationships are in [`domain_relationships.json`](../knowledge/taxonomy/domain_relationships.json). Identifiers are stable machine interfaces: do not rename or repurpose an ID without a taxonomy version change and migration.

| Collection | Coverage |
| --- | --- |
| Clinical and Scientific Knowledge | Psychology, psychiatry, clinical mental health, psychopathology, neuroscience, research |
| Human Behaviour and Wellbeing | Emotional intelligence, stress/anxiety, positive psychology, behaviour, sleep/physical wellbeing, relationships, personal development |
| Therapeutic and Professional Knowledge | Psychotherapy/counselling, trauma, dependencies, ethics, treatments |
| Assessment and Measurement Knowledge | Mental-health assessment and screening |
| Safety and Crisis Knowledge | Crisis intervention, safeguarding, clinical pathways, professional ethics |
| Cultural and Contextual Knowledge | Cross-cutting cultural, linguistic, developmental, geographic, and socioeconomic context across all 21 domains |

Collection membership is intentionally overlapping. The eight target cross-cutting intelligence capabilities are represented in [`capabilities.json`](../knowledge/taxonomy/capabilities.json), alongside evidence governance as a separate supporting capability; none is an additional subject domain. Taxonomy declarations do not mean the computational capability is implemented.

## Module routing

[`module_mappings.json`](../knowledge/taxonomy/module_mappings.json) declares candidate domain and capability routes. Insights and Score are marked `implemented_mapping_only`: their existing APIs do not perform knowledge retrieval. Converse, Safety, and Adapt are marked `planned`, consistent with the [platform architecture](pamha-architecture.md). These mappings are not clinical policy, capability implementation, or authorization to serve content. Module owners must validate the route against purpose, consent, safety, and implementation before enabling retrieval.

## Governed records and provenance

[`source.schema.json`](../knowledge/schemas/source.schema.json) and [`knowledge-item.schema.json`](../knowledge/schemas/knowledge-item.schema.json) define machine-readable metadata, enforced at runtime by `TaxonomyRegistry`. Items record taxonomy, evidence classification, confidence, populations and age groups, locale/language, limitations, review state, content checksum, and version. Source records include publisher/author, publication and review dates, distinct commercial/retrieval/redistribution/training permissions, permission evidence reference, rights review, and clinical review. `KnowledgeRepository` persists tenant-scoped source and item versions, source documents, content, chunks, processing events, and audit events. Use explicit `unknown`/`pending` values; the code cannot establish that human rights or clinical judgments are correct.

Review APIs derive reviewer identity and authority from the authenticated `TenantPrincipal`, not request-supplied role labels. Rights and clinical source decisions use separate role/scope pairs and must be made by different principals. Item content, clinical, and safety decisions are separate versioned operations; the three reviewers must be distinct. Each decision requires the expected record version, so stale review requests conflict instead of silently applying to newer metadata. Item safety review defaults to `pending`, and retrieval fails closed until an authorized Safety reviewer records `approved` or `not_required`. Legacy items missing the safety state remain ineligible. The host authenticator is responsible for validating reviewer competence before issuing the role claim.

The checked-in [`source registry`](../knowledge/sources/source_registry.json) remains empty. Schema validity does not establish licensing, evidence quality, clinical approval, or production eligibility. Apply the [evidence standards](../knowledge/governance/evidence_standards.md), [clinical review policy](../knowledge/governance/clinical_review.md), and [update policy](../knowledge/governance/update_policy.md). The repository keeps historical versions and filters withdrawn/restricted material from retrieval. Use the SQLite backup method before operational maintenance; no production backup schedule, encryption-at-rest, or multi-instance coordination is provided here.

## Ingestion and retrieval

The local implementation uses the existing document extractors and data-cleaning helpers, preserves originals in a tenant-derived directory, screens extracted text for known PII/sensitive patterns, and stores review-pending knowledge items. The SQLite FTS5 index powers keyword retrieval. Optional sentence-transformer embeddings can be enabled with an operator-provided local model; semantic quality and model rights are not verified by code. Retrieval applies source/item rights, current-review, safety-review, population, geography, language, and purpose filters before returning provenance. These safeguards are not a complete privacy classifier or a clinically validated quality system.

The API is exposed through `pamha_core.knowledge.api.create_wsgi_app` and requires an authenticator callback that returns an existing `TenantPrincipal`. Review routes include `/v1/admin/knowledge/source-review`, `/source-clinical-review`, `/item-review`, `/item-clinical-review`, and `/item-safety-review`; each review payload contains `expected_version`, not a reviewer role. Rights, clinical, and safety routes require their corresponding reviewer role and `knowledge:review:rights`, `knowledge:review:clinical`, or `knowledge:review:safety` scope. Item content review requires `knowledge:review`. Routes also cover taxonomy, search, optional guarded answer generation, stateless text/transcript conversations, source/document administration, updates, withdrawals, reprocessing, and audit events. Callers must provide actual credential verification and production deployment controls. See the [ingestion guide](../knowledge/ingestion/README.md) and [retrieval guide](../knowledge/retrieval/README.md).

The RAG boundary injects a safety gate and generator and abstains when either safety or approved evidence is unavailable. Safety assessment runs before retrieval and generation. It checks generated citation IDs against retrieved chunks, but it does not assess whether a statement is clinically valid, detect crises, or replace PAMHA-Safety, human review, or emergency services. The conversation endpoint accepts caller-provided history without retaining it and supports voice transcripts only; it is hosted by the knowledge WSGI app, not mounted in `pamha_core.inference.service.create_app`. No deployment wiring currently connects that endpoint to the active model or supplies validated safety and escalation providers. Knowledge retrieval is implemented as a foundation, not a validated reasoning capability. Cultural/linguistic, developmental, personalization, longitudinal, conversational, safety/risk, and recommendation computations remain unimplemented here; taxonomy declarations alone do not provide them.

## Mental Health Issues & Conditions taxonomy integration

### Architecture audit

- The existing `knowledge/` contract is the authoritative domain taxonomy and governance layer. The new domain extends it; it does not introduce another knowledge store.
- `KnowledgeRepository` uses existing document extraction and cleaning helpers, stores separately from model-training corpora, and routes content through source/item review.
- The source and retrieval-item contracts are `source.schema.json` and `knowledge-item.schema.json`; the separate local store is tenant-scoped SQLite. No production clinical content is checked into the corpus.
- Retrieval uses SQLite FTS5 keyword search and optional operator-provided local embeddings. There is no hosted vector database in this implementation.
- Returned chunks preserve item/source versions, source locator, and attribution. Retrieval rechecks current rights and clinical/item approval; pending or unreviewed items are not eligible.
- Human source/item review operations exist in the authenticated knowledge API. Approval applies to a reviewed version; the API does not provide crisis detection or clinical validation.
- The existing API supports taxonomy, search, guarded answer generation, and review/administration routes. The added `/v1/knowledge/taxonomy/mental-health-issues` endpoint exposes taxonomy labels only; it is not an educational content retrieval endpoint.
- Corpus preparation and tokenizer fitting use separate governance paths. This taxonomy change does not authorize corpus ingestion or training. Existing purpose-specific three-authority controls remain applicable to training-corpus activities and are not bypassed or satisfied by this taxonomy import.

### Imported hierarchy and records

`Mental Health Knowledge` > `Mental Health Issues & Conditions` > 15 category subdomains. The imported source taxonomy contains 83 individual issue titles. The source page's 20 additional flat-list titles are maintained as separate `listing_labels`, linked to canonical issue IDs with typed relationships. This preserves exact repeated labels and similar-but-not-equivalent service titles without multiplying canonical issue records.

Each issue record carries a stable ID, canonical title, category ID, title aliases where present in the supplied catalogue, a type distinguishing conditions, topics, identity topics, services (including professional and medico-legal), assessments, and support information, taxonomy-only status, and pending clinical review. Taxonomy records intentionally contain no source-provenance metadata. No supplied title explicitly identifies a medico-legal service. `mental-health-issue-record.schema.json` defines the structured fields for future research, including definitions, symptoms, experiences, factors, impact, relationships/differentials, evidence and treatment approaches, wellness tools, specialisations, referrals, escalation, age applicability, clinical references, source provenance for non-taxonomy records, review assignments/timestamps/schedules, revocation, and version history. Corpus item schemas continue to require source references; missing clinical fields remain unpopulated and titles are not used to infer clinical facts.

### Version and migration report: 1.1.0 to 1.2.0

- Added the `mental_health_issues_conditions` domain, its 15 stable category subdomain IDs, and a typed relationship to the existing `clinical_mental_health` domain.
- Added the new domain to existing clinical-scientific and cross-cutting contextual collections. Existing domain and item IDs remain unchanged.
- Added the source-title taxonomy catalogue and validated structured-record schema. Listing-label duplicates remain explicit as labels and point to existing issue records; they do not become duplicate conditions.
- Added an authenticated taxonomy-only API endpoint and exposed subdomains through the existing domains response.
- The review metadata additions are backward-compatible at the SQLite table level. Existing item records without `safety_review_status` are fail-closed and must be reviewed before retrieval; no catalog item was inserted into a tenant corpus or retrieval index.
- The source registry remains empty. No clinical article content, clinical references, treatment guidance, or claims were imported. Taxonomy-only records have no source provenance; any future corpus material must retain source provenance and receive the existing rights and clinical reviews. This is not clinically complete or approved knowledge.
- No corpus ingestion, tokenizer fitting, model training, serving infrastructure, or existing knowledge content was changed.

## Validation and change control

Run `python -m pytest tests/test_knowledge_taxonomy.py tests/test_knowledge_repository.py tests/test_knowledge_api.py` from the repository root to verify registry references, metadata classification, tenant-isolated persistence, permissions, retrieval, API scopes, and safety/generation boundaries. Update registries and tests together. Increment `taxonomy_version` for meaning or identifier changes, document migrations, and never reuse retired IDs. See [`knowledge/README.md`](../knowledge/README.md) for setup and operational limits.
