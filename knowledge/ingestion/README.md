# Knowledge ingestion

`KnowledgeRepository` implements local document ingestion using PAMHA's existing `extract_documents`, `clean_text`, `pii_findings`, and `sensitive_data_findings` helpers. It preserves the uploaded bytes in a tenant-derived managed directory, computes a SHA-256 checksum, records processing/audit events, and creates pending item versions with source locators. The implementation uses a separate SQLite database and does not change the training-corpus registry.

## Workflow and safeguards

1. Register a schema-valid source with pending rights and review states.
2. A reviewer approves rights and clinical status. Processing fails closed unless commercial AI and knowledge-retrieval permissions are explicitly permitted, an evidence reference is present, and review is current.
3. Ingest a document with item metadata. Unapproved sources may be retained but are not processed. Extraction and known-pattern privacy screening failures are recorded; they do not create approved content.
4. Review each resulting item. Approval requires a currently eligible source and an approved or explicitly not-required clinical status; only then is the retrieval index built.
5. Update source metadata or item content by creating a new pending version; a source update invalidates retrieval eligibility until rights/clinical review is completed. Withdraw by creating a new governed source/item state. Historical versions remain in the database.

Use `ingest_file` or `ingest_bytes` for local ingestion and `reprocess_document` for a failed or previously blocked document after its source is eligible. The WSGI admin endpoints provide the corresponding reviewer operations. Raw documents contain copyrighted content and may contain sensitive text; restrict filesystem/database access, establish retention and backups, and do not ingest private user conversations. Existing PII/sensitive-pattern checks are not comprehensive and do not replace human privacy review.

The built-in API limits request bodies to 5 MB and direct repository document bytes to 20 MB by default. Base64 encoding means a single document sent through the API is limited to less than 3.75 MB. Direct repository callers may set the document limit; API callers cannot override it. No third-party extractor or embedding service is used. If separately enabling local embeddings, verify the model's license, intended use, source processing rights, and operational handling. The implementation does not validate human rights judgments or provide a production migration, scheduler, encrypted storage, or backup policy.

The separate corpus-preparation pipeline remains for model-training data and is not the knowledge ingestion path. See [the corpus-preparation guide](../../docs/corpus-preparation.md).
