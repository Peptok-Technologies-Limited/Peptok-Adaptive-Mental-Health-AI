# PAMHA-Core corpus ingestion

## Repository audit

The corpus workflow already lives in `src/pamha_core/data/`:

- `registry.py` maintains tenant-scoped SQLite source/document records, source-file checksums, human approval history, and processing events.
- `extractors.py` reads local TXT, Markdown, JSON, JSONL, CSV, HTML, PDF, and DOCX files; it does not fetch URLs.
- `cleaning.py` normalizes Unicode and whitespace and provides quality, language, PII/sensitive-pattern, exact-hash, and near-duplicate helpers.
- `preparation.py` screens approved documents, preserves source-document boundaries and attribution, splits by registered document, trains SentencePiece on the training split, writes versioned JSONL/Hugging Face data, manifests and quality reports, and verifies prepared data.
- `cli.py`, `prepare_corpus.py`, `train.py`, and `docs/corpus-preparation.md` expose and describe the existing governed workflow. Training already accepts a verified prepared dataset rather than raw files.
- `tests/test_corpus_registry.py`, `tests/test_data.py`, and `tests/test_prepared_dataset.py` cover registry approval, screening helpers, tenant separation, and prepared-data integrity.

The existing implementation is local-only, stores originals at their registered paths, never downloads unapproved datasets, and requires a human review with evidence before preparation. These components are retained rather than replaced.

## Gaps addressed

1. Source metadata did not record acquisition method or distinguish commercial-use permission from explicit AI-training permission. Public-domain sources had no jurisdiction-specific verification gate.
2. The category vocabulary lacked explicit educational-material and Peptok-owned-original collections. Preparation had no category-composition control.
3. Sensitive patterns were quarantined but could not be redacted under an explicit, auditable processing choice.
4. Source and prepared-document metadata did not have dedicated JSON Schemas.
5. Existing tests primarily tested helper/registry behavior; a synthetic end-to-end approved ingestion and a sample report were missing.

## Implementation plan

1. Extend the existing registry with migration-safe provenance fields and strict approval gates. Keep all approval decisions human-reviewed, evidence-backed, and fail-closed.
2. Add machine-readable source/document metadata schemas and the two missing collection categories.
3. Add deterministic category composition limits and optional direct-PII redaction while keeping quarantine as the default; continue quarantining sensitive narratives and possible minors' personal context.
4. Add synthetic end-to-end and negative tests for the legal gates, composition, redaction, provenance, report, and versioned outputs.
5. Update the CLI, source metadata example, corpus instructions, and provide a clearly synthetic sample ingestion report.

Public accessibility, a licence label, or a software approval flag will not be treated as legal clearance. The workflow records evidence and reviewer attestations; it does not provide legal advice or decide whether a source is lawful to train on.

## Delivered state

The plan above is implemented in the existing data pipeline. Prepared manifests use schema v5, binding accepted source documents to a checksum-protected snapshot of current approval state, using registered split-group identifiers, and storing the held-out test split under AES-256-GCM encryption. Set `PAMHA_TEST_SET_KEY` and `PAMHA_TEST_SET_KEY_ID` from an external secret store to prepare a release; keep the key unavailable to training operators and provide it only to authorized evaluation. Verification rechecks approval expiry, revocation, source permissions, review history, and local evidence hashes before training. Use `--compare-dataset` for cross-corpus duplicate screening. Older manifests must be reassessed and regenerated. Category limits are deterministic and recorded in the manifest. PII redaction is opt-in; quarantine remains the default. End-to-end tests use synthetic text and test-only evidence, and the [sample report](examples/corpus-ingestion-report-synthetic.json) is not evidence that any real corpus has been ingested or cleared.
