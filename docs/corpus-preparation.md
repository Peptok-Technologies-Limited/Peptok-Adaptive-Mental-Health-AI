# Corpus preparation operations

## Scope

The preparation CLI operates only on local files already registered in SQLite. It does not crawl URLs, call Hugging Face Hub, or download source corpora. `source_url` is provenance metadata, not an acquisition mechanism. Every registry command requires `--tenant-id`; use a stable identifier assigned by a trusted integration, not a value accepted from an untrusted request body. Existing registry rows without a tenant column are migrated to tenant `local`. Do not register private journals, personal conversations, therapist communications, or minors' personal information without documented lawful basis and explicit authorization.

## Registry and approval

Use `prepare_corpus.py init`, `register-source`, `register-document`, `review-document`, and `show-document`, each with `--tenant-id`. Source metadata includes source type, publisher, origin/location, URL, known rights holder, licence/version, separate commercial-use and AI-training permission, acquisition method/date, restrictions, attribution, category, and health-content review state. See the [source metadata schema](../configs/corpus-source.schema.json) and [processed document schema](../configs/corpus-document.schema.json). Every registered source file is SHA-256 hashed; each prepared document carries both that source-file hash and its processed-text hash. Re-register changed source files; preparation rejects a changed checksum.

Collections are represented by category: `general_language`, `educational_material`, `mental_health_education`, `psychology_behavioural_science`, `emotional_wellbeing`, `emotional_literacy`, `stress_anxiety_education`, `mindfulness_relaxation`, `coping_skills`, `healthy_relationships`, `social_wellbeing`, `african_cultural_linguistic_wellbeing`, and `peptok_owned_original` (plus the existing `self_awareness_emotional_literacy` and `youth_wellbeing_education` categories). Source type is a separate provenance field, so owned material should use `source_type: peptok_owned`; categorization does not itself imply approval.

A document starts `pending`. Only a human review can change the status. `approved` requires explicit commercial-use and AI-training permission at source level, reviewer/date, evidence reference and SHA-256, review notes, and affirmative checks for ownership, licence, commercial use, AI training, attribution, modification/redistribution, privacy/data protection, exclusion of private user content, and exclusion of minors' personal information. Every review also records whether public-domain status applies; a public-domain source requires a jurisdiction and jurisdiction-specific verification evidence and notes. Local evidence files are hash-verified. An HTTP(S) evidence reference is not fetched or verified by the tool; preserve a reviewed local copy and use its checksum where possible. Approval remains an organizational/legal decision, never an inference from public access or a licence label.

Statuses are `pending`, `approved`, `rejected`, `restricted`, `expired`, and `reassessment_required`. An approval with a past expiry date is marked expired during preparation and excluded. Record reassessment by adding a new review-history row through `review-document`.

## Supported inputs

- TXT and Markdown: UTF-8, with optional `charset-normalizer` fallback.
- JSON: one object or a list of objects; structured data requires `--text-field`.
- JSONL/NDJSON: each record is one extracted item and requires `--text-field`.
- CSV: each row is one extracted item and requires `--text-field`.
- HTML: scripts, navigation, headers, footers, forms, and other boilerplate are removed with BeautifulSoup.
- PDF: text is extracted page by page with pypdf. Scanned/image-only pages are not OCR'd and extraction failures are recorded.
- DOCX: paragraphs are extracted with python-docx.

`--name-field` preserves a structured record title when available. Every extracted item retains its registry document/source IDs, source-file hash, name, source/publisher, URL, licence, acquisition method, training permissions, attribution, category, approval evidence, and processed-content checksum.

## Screening and disposition

Text is Unicode NFKC-normalized; line endings and whitespace are normalized. Empty/short, low-alphabetic-ratio, or corrupted text is rejected with a reason. Exact duplicates use SHA-256 over normalized case-folded text. Near-duplicate screening uses word-shingle Jaccard similarity and a configurable threshold; matches are quarantined. Email, telephone, government-ID-shaped, IP, first-person clinical narrative, private/confidential personal content, and minor-personal-context patterns are screening indicators, not reliable PII detection. By default, detected direct identifiers and sensitive narratives are quarantined without copying text into reports. An explicit `--pii-action redact` option replaces recognized email, telephone, government-ID, and IP patterns with typed placeholders, then rechecks the text. Sensitive narratives, possible minors' personal context, and residual identifiers remain quarantined. Pattern screening is not comprehensive; review source content under access controls, exclude private or unauthorized user material, and never treat absence of a match as proof that text is safe. Language-identification failures are quarantined. For health-related categories, the source must have a separate approved subject-matter review state.

Dataset composition can cap the number of registered source documents selected for each category, deterministically by seed and document ID. A missing category limit means no cap; a limit of zero excludes the category. For example, provide `--composition-json configs/corpus-composition.json` with `{"category_limits":{"general_language":5000,"educational_material":1000,"peptok_owned_original":500}}`. Composition filtering happens at source-document granularity so related records/pages remain together. Category counts and the chosen limits are recorded in the manifest and quality report.

The SQLite `approval_history` and `processing_events` tables retain decisions, run IDs, outcomes, and failure reasons. Raw files remain at their original registered locations. Prepared text is written only after screening to a new version directory; the tool refuses to overwrite an existing version.

## Versioned preparation

A preparation version (manifest schema v3) is derived from source checksums, accepted document checksums, split assignments, rights metadata, category limits, PII action, and software/configuration identity unless an explicit version is supplied. Whole registered source documents are assigned deterministically to train, validation, or test with the seed; all structured records/pages from one registered source document stay in that split. At least three unique registered source documents are required. The SentencePiece BPE tokenizer is trained on train split text only; there is no implicit byte fallback. Hugging Face `DatasetDict` is exported alongside canonical JSONL.

Output files include `dataset_manifest.json`, `quality_report.json`, `quality_report.md`, `train.jsonl`, `validation.jsonl`, `test.jsonl`, `tokenizer/`, and `hf_dataset/`. Outputs are stored at `<output>/<tenant-scope-hash>/<dataset-version>`; the manifest carries the same opaque tenant-scope hash, not the tenant's identifying name. It records source/legal inventory, document outcomes, counts, language and category distributions, split distributions, estimated token counts, processing configuration, software versions, and SHA-256 for output files. `prepare_corpus.py verify` validates the manifest checksum, split files, tokenizer files/version, explicit training permissions, approval evidence, source-document hashes, processed-text hashes, and split isolation. Older manifest versions without explicit AI-training permission must be reviewed and regenerated under the current requirements. This is an integrity check, not a cryptographic signature against a malicious editor who can rewrite files and recompute hashes.

## Training boundary

`train.py` and `evaluate.py` require a prepared dataset directory and verify it before loading examples. Training does not accept raw manifests or pending/restricted inputs. The prepared test split is not used for training or validation loss. Checkpoints record dataset and tokenizer identities; evaluation rejects a dataset version that differs from the training run.
