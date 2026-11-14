# PAMHA-Core corpus ingestion

## Repository audit

The corpus workflow already lives in `src/pamha_core/data/`:

- `registry.py` maintains tenant-scoped SQLite source/document records, source-file checksums, human approval history, and processing events.
- `extractors.py` reads local TXT, Markdown, JSON, JSONL, CSV, HTML, PDF, and DOCX files; it does not fetch URLs.
- `cleaning.py` normalizes Unicode and whitespace and provides quality, language, PII/sensitive-pattern, exact-hash, and near-duplicate helpers.
- `preparation.py` screens approved documents, preserves source-document boundaries and attribution, splits by registered document, trains SentencePiece on the training split, writes versioned JSONL/Hugging Face data, manifests and quality reports, and verifies prepared data.
- `cli.py`, `prepare_corpus.py`, `train.py`, and `docs/corpus-preparation.md` expose and describe the existing governed workflow. Training already accepts a verified prepared dataset rather than raw files.
- `tests/test_corpus_registry.py`, `tests/test_data.py`, and `tests/test_prepared_dataset.py` cover registry approval, screening helpers, tenant separation, and prepared-data integrity.

The existing implementation is local-only and stores originals at their registered paths. Source acquisition and training eligibility remain separate. Training preparation requires all three current authority decisions for the exact document set and `tokenizer_fitting` purpose; uploaded evidence documents are optional and legacy Founder/document reviews remain historical.

## Gaps addressed

1. Source metadata did not record acquisition method or distinguish commercial-use permission from explicit AI-training permission. Public-domain sources had no jurisdiction-specific verification gate.
2. The category vocabulary lacked explicit educational-material and Peptok-owned-original collections. Preparation had no category-composition control.
3. Sensitive patterns were quarantined but could not be redacted under an explicit, auditable processing choice.
4. Source and prepared-document metadata did not have dedicated JSON Schemas.
5. Existing tests primarily tested helper/registry behavior; a synthetic end-to-end approved ingestion and a sample report were missing.

## Implementation plan

1. Extend the existing registry with migration-safe provenance fields and separate use-specific decisions from the Data Compliance Officer, Approved Mental Health Professional, and CEO. Missing attachments or unresolved questions are not automatic rejection; actual restrictions remain in force.
2. Add machine-readable source/document metadata schemas and the two missing collection categories.
3. Add deterministic category composition limits and optional direct-PII redaction while keeping quarantine as the default; continue quarantining sensitive narratives and possible minors' personal context.
4. Add synthetic end-to-end and negative tests for the legal gates, composition, redaction, provenance, report, and versioned outputs.
5. Update the CLI, source metadata example, corpus instructions, and provide a clearly synthetic sample ingestion report.

Public accessibility, a licence label, or a software approval flag will not be treated as legal clearance. The workflow records evidence and reviewer attestations; it does not provide legal advice or decide whether a source is lawful to train on.

## Delivered state

The plan above is implemented in the existing data pipeline. Prepared manifests use schema v10 and require a structured per-document governance assessment, a source-quality assessment, and current three-authority decisions for the exact use and document hash. Dataset classes restrict eligible training purposes; class, quality review, source rights, document outcomes, and reason-coded disposition records are bound into versioned, signed releases. Disposition snapshots contain hashes and reasons, not excluded text, and verification checks them against the registry ledger. HMAC-SHA256 verification rejects edits made without the externally held signing key. Set `PAMHA_DATASET_MANIFEST_KEY` and `PAMHA_DATASET_MANIFEST_KEY_ID` from an external secret manager for preparation and verification. The held-out test split remains protected by AES-256-GCM. Set `PAMHA_TEST_SET_KEY` and `PAMHA_TEST_SET_KEY_ID` from an external secret store to prepare a release; keep the test key unavailable to training operators and provide it only to authorized evaluation. Verification checks current authority decisions, explicit source restrictions, privacy/poisoning screening, and file integrity. Legacy review rows and pre-v10 prepared releases remain unchanged, but do not satisfy the current training gate; re-record approvals and prepare a new release. Use `--compare-dataset` for cross-corpus duplicate screening. Category limits are deterministic and recorded in the manifest. PII redaction is opt-in; quarantine remains the default. End-to-end tests use synthetic text, and the [sample report](examples/corpus-ingestion-report-synthetic.json) is not evidence that any real corpus has been ingested or approved.
