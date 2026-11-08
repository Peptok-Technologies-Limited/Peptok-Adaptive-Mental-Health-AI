# Data governance and privacy

## Human review is required

Public accessibility, downloadability, open access, or a permissive-looking licence does not by itself authorize commercial AI training. Peptok must assess ownership, exact licence/version, commercial ML-training permission, attribution, modification and redistribution terms, privacy/data-protection obligations, and the intended use. The registry stores the review decision, reviewer, date, evidence reference and evidence checksum, and affirmative review checks. These are audit records, not legal conclusions or automated proof. Escalate ambiguous or conflicting terms to qualified legal counsel; do not approve them by inference.

Do not register private user journals, personal conversations, therapist communications, or minors' personal information. Review all source material and collection context before approval. Health-related categories additionally require a separately approved subject-matter review state; do not present unverified medical claims as authoritative. Keep raw data and review evidence in access-controlled storage, minimize copies, define retention/deletion and incident procedures, and avoid committing any of these materials to Git.

## Screening limitations

The pipeline normalizes text, strips common HTML boilerplate, checks corruption/quality, identifies language, deduplicates, and screens for common email/telephone/identifier patterns plus limited sensitive-context patterns. Hits and inconclusive language detection are quarantined. These methods have false positives and false negatives. They are not anonymization, de-identification, a comprehensive sensitive-data classifier, or a substitute for human review. Review quarantine items under appropriate access controls; reports intentionally store identifiers/reasons/checksums rather than the quarantined text.

The registry records failures rather than silently dropping files. A source checksum change after registration fails processing and requires re-registration and review. Prepared manifests contain source/licence/provenance metadata and may themselves be sensitive. Store registry databases, evidence, raw files, prepared JSONL/Arrow files, tokenizers, checkpoints, and reports under the organization's approved access, retention, and deletion controls. `.gitignore` is a convenience, not an access-control boundary.

The pipeline is not a legal review service and does not determine whether any particular corpus may be used. No real source corpus or legal approval is included in this repository.