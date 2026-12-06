# PAMHA Knowledge Implementation Gaps Report

**Audit date:** 2026-12-06

## Executive summary

Knowledge includes a substantial local reference implementation: governed
taxonomy and schemas, source/item review workflows, SQLite document and version
storage, keyword retrieval, optional local embeddings, authenticated API routes,
and an injected RAG boundary. It is not a production or clinically validated
knowledge service. The source registry is empty, the service is restricted to
local SQLite, and no reviewed corpus or retrieval-quality evaluation is
provided.

The code review also found implementation risks that are not fully addressed by
the documentation: untrusted reviewer-role labels can be recorded as clinical
approval; malformed safety results can pass through the RAG boundary; some
answer routes do not route escalations; and subject deletion can report success
while raw files remain on disk.

Do not use the Knowledge implementation to make clinical-quality, crisis
response, or production-readiness claims. Taxonomy labels and passing synthetic
tests are not evidence of clinically appropriate content or retrieval.

## Remediation status

The original K-01 reviewer-authorization gap has been addressed in the local
reference implementation: review roles and scopes now come from the trusted
`TenantPrincipal`, rights and clinical approvals are separate and assigned to
different actors, and content, clinical, and safety item reviews create
expected-version-bound records. Item safety review defaults to required, and
retrieval remains closed until an authorized Safety reviewer approves or marks
the review not required. The host authenticator must still verify reviewer
competence before issuing these claims; this repository does not validate
credentials or clinical qualifications. All other findings remain open.

Follow-up regression validation: the Knowledge taxonomy, repository, API, and
intelligence engine suites pass (**58 passed**).

## Scope and validation

Reviewed:

- `src/pamha_core/knowledge/`: taxonomy loading, ingestion, review, persistence,
  deletion, retrieval, embeddings, API, and RAG orchestration.
- `src/pamha_core/intelligence/engines/knowledge.py`: platform engine adapter.
- Knowledge schemas, taxonomy, source registry, governance/retrieval/ingestion
  docs, and Knowledge/API/engine tests.

Validation:

```text
pytest tests/test_knowledge_taxonomy.py tests/test_knowledge_repository.py
       tests/test_knowledge_api.py tests/test_intelligence_engines.py
       tests/test_intelligence_inference.py
55 passed
```

A focused runtime probe also confirmed that
`SafetyAssessment(allowed="deny")` is accepted and can produce a `grounded`
response with the generator called. This is a local contract test, not a
clinical or production evaluation.

## Findings

| # | Severity | File / lines | Gap and impact | Confidence |
|---|---|---|---|---:|
| K-01 | HIGH (remediated in follow-up) | [api.py](./src/pamha_core/knowledge/api.py), [repository.py](./src/pamha_core/knowledge/repository.py) | Original finding: Source/item review endpoints accepted caller-supplied `reviewer_role`. Follow-up now requires trusted role/scope claims, separates source rights and clinical decisions and their actors, versions review operations against `expected_version`, and gates every item on explicit Safety review. The host remains responsible for ensuring that issued reviewer claims represent verified competence. | 10/10 |
| K-02 | HIGH | [rag.py](./src/pamha_core/knowledge/rag.py#L16), [rag.py](./src/pamha_core/knowledge/rag.py#L112) | `SafetyAssessment` has no runtime validation for its boolean fields, and `KnowledgeRAG` checks only that the object is an instance of that dataclass. A malformed provider result such as `SafetyAssessment(allowed="deny")` is truthy, bypasses the block condition, and was observed reaching generation and returning `grounded`. A faulty adapter or malformed response can therefore fail open at the safety boundary. | 10/10 |
| K-03 | HIGH | [api.py](./src/pamha_core/knowledge/api.py#L128), [knowledge.py](./src/pamha_core/intelligence/engines/knowledge.py#L165) | Escalation routing is implemented for `/v1/knowledge/conversations`, but the standalone `/v1/knowledge/answer` route only returns `escalation_required`; it does not call the configured router or expose dispatch state. The platform engine adapter maps `escalation_required` to `WITHHELD` and drops the escalation reference/state. Thus the same RAG escalation can be routed, merely signalled, or hidden depending on entry point; none of those responses confirms human acknowledgement. | 9/10 |
| K-04 | HIGH | [repository.py](./src/pamha_core/knowledge/repository.py#L276), [repository.py](./src/pamha_core/knowledge/repository.py#L341), [api.py](./src/pamha_core/knowledge/api.py#L484) | `delete_subject` removes database rows and commits before unlinking raw documents. If `Path.unlink` raises `OSError`, the code logs and continues, then the API returns success; the remaining file is no longer tracked by the database for retry. The returned `deleted_knowledge_records` count also excludes item, content, chunk, and FTS rows that the operation deletes. This makes deletion completion unverifiable and its count misleading. | 10/10 |
| K-05 | HIGH | [source_registry.json](./knowledge/sources/source_registry.json), [README.md](./knowledge/README.md#L3), [retrieval README](./knowledge/retrieval/README.md#L7) | There is no approved source or clinical corpus in the repository. The retrieval tests use synthetic fixtures; the documented service has no semantic/retrieval-quality evaluation, validated clinical safety service, or evidence that ranking works across populations, languages, and subgroups. The taxonomy is organizational metadata only. Content quality, clinical suitability, safety, and fairness remain unproven. | 10/10 |
| K-06 | HIGH | [repository.py](./src/pamha_core/knowledge/repository.py#L94), [storage_security.py](./src/pamha_core/storage_security.py#L8), [deployment architecture](./docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md#L32) | The repository is a local SQLite implementation, and `require_local_sqlite` rejects use outside local development/testing. No production persistence backend, migration path, encryption configuration, multi-instance coordination, or deployed service assembly is present. The authenticated WSGI factory alone is not production deployment. | 10/10 |
| K-07 | MEDIUM | [api.py](./src/pamha_core/knowledge/api.py#L128), [api.py](./src/pamha_core/knowledge/api.py#L156), [knowledge.py](./src/pamha_core/intelligence/engines/knowledge.py#L103) | The standalone `/v1/knowledge/answer` route accepts caller text under `knowledge:read` and `knowledge:answer` scopes but does not invoke a consent verifier or bind a subject/consent reference. The conversation route does require purpose-specific consent, and the platform engine answer operation does too. If the standalone route is used for user-originated or personal mental-health queries, it bypasses those explicit consent controls. | 9/10 |
| K-08 | MEDIUM | [retrieval.py](./src/pamha_core/knowledge/retrieval.py#L109), [retrieval.py](./src/pamha_core/knowledge/retrieval.py#L126), [retrieval.py](./src/pamha_core/knowledge/retrieval.py#L167) | `top_k` bounds returned results, not work performed. Keyword retrieval considers up to 1,000 candidates; semantic retrieval loads and scores every tenant vector. Metadata validation then performs additional per-candidate database lookups/connections. Query cost can grow with corpus size despite a small `top_k`, and no corpus quota, load benchmark, or production capacity target is supplied. | 9/10 |

## Positive controls observed

- Tenant identity is taken from the authenticated `TenantPrincipal`, and SQL
  values are parameterized. FTS terms are quoted before binding.
- Rights, redistribution permission, source/item review state, expiry, and
  current item versions are checked during retrieval.
- Source/item changes create new versions and reset review eligibility.
- Embedding models are operator-supplied locally; remote model downloads and
  remote code execution are disabled by the adapter.
- Conversation processing requires a host consent verifier and fails closed
  when it is unavailable. The RAG layer abstains when no safety gate,
  answer-validator, or eligible evidence is available.
- The docs consistently identify taxonomy-only material, local storage, and
  provider interfaces as limitations rather than validated product features.

These controls do not resolve the findings above or establish production
readiness.

## Recommended remediation order

1. Bind source and clinical review decisions to trusted reviewer claims and
   permission scopes; enforce competence, independence, and version-specific
   decision records.
2. Validate every safety assessment at runtime and make malformed/unavailable
   provider results fail closed before retrieval or generation.
3. Use one escalation workflow across all answer entry points. Persist dispatch
   and acknowledgement separately; never treat an escalation flag or router
   receipt as confirmed human contact.
4. Make erasure completion observable and retryable across database rows, raw
   files, indexes, backups, and any derived data; return counts that match the
   documented contract.
5. Keep retrieval disabled for real users until rights-cleared content and an
   independent evaluation protocol cover relevance, safety, fairness,
   languages, populations, and failure cases.
6. Before production, provide encrypted durable storage, migrations, tenant
   isolation, backup/restore, monitoring, shared rate limiting, and reviewed
   deployment wiring.
7. Bound retrieval work and benchmark latency, memory, and cost against
   representative corpus sizes.

## Release boundary

Treat Knowledge as local, governed-retrieval scaffolding. Do not represent it
as a clinical knowledge base, crisis detector, validated conversational
service, or production-ready feature until the content, independent
evaluation, safety workflow, privacy controls, and operational requirements
above are implemented and evidenced.
