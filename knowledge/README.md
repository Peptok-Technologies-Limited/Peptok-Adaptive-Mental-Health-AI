# PAMHA Knowledge System

This directory is the authoritative, versioned taxonomy and governance contract for PAMHA knowledge. It is not a document corpus, a vector index, or PAMHA-Core training material. The initial source registry is intentionally empty; no source or clinical content is approved by this specification.

## Contents

- `taxonomy/`: domain/subdomain registry, six collections, cross-cutting capabilities, relationships, and module routing declarations.
- `sources/`: governed source registry. Register sources only after rights and review requirements are met.
- `schemas/`: JSON Schemas for source records and retrieval-ready item metadata.
- `governance/`: evidence, clinical/safety review, and lifecycle requirements.
- `ingestion/` and `retrieval/`: contracts for future pipelines; no ingestion/indexing service is implemented here.
- `tests/`: taxonomy and metadata contract tests.

Machine-readable files use JSON, matching the repository's existing contract conventions and avoiding a YAML parser dependency. Validate the registry from the repository root with `python -m pytest tests/test_knowledge_taxonomy.py`.

## Separation of concerns

1. **Taxonomy** identifies topics and scope.
2. **Knowledge corpus** contains separately permissioned, reviewed source material. It is not populated here.
3. **Knowledge retrieval** is a future service that will filter approved material and return provenance. The module mappings are routing declarations only, not live integrations.
4. **PAMHA-Core** is model/training infrastructure. Taxonomy or retrieved knowledge is not fed into model training unless separately authorized, reviewed, and explicitly configured.
5. **PAMHA modules** apply relevant knowledge only within their capabilities, consent, safety policy, and limitations.

Start at [the architecture specification](../docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md). See the [source governance policy](governance/evidence_standards.md), [clinical review policy](governance/clinical_review.md), and [update policy](governance/update_policy.md).
