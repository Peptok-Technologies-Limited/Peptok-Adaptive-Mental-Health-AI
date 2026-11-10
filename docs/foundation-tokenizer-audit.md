# Foundation tokenizer implementation audit

**Audit date:** 2026-11-10  
**Scope:** Existing PAMHA tokenizer, corpus acquisition/preparation, model integration, local data state, and the attached foundation-tokenizer brief.

## Findings

| Area | Existing implementation | Gap or risk |
|---|---|---|
| Corpus governance | SQLite source/document registry, document approval history, expiry/revocation snapshots, provenance, reason-coded preparation outcomes, group-based splits, locked test handling, and manifest verification are implemented. | No approved, immutable tokenizer corpus release is available. The runtime requires document-level approval evidence and a matching current registry snapshot. |
| Local data | `data/raw/` contains about 452 MB, including Kaggle Mental Health and MentalChat16K material. `data/quarantine/` contains about 99 MB, including candidate and exploratory FLEURS outputs. These paths are Git-ignored. | Local presence is not source approval. The existing Kaggle, MentalChat16K, and FLEURS material is not a suitable substitute for an approved, broad English foundation corpus; do not train on it through the production path. |
| Acquisition and extraction | The registry accepts source/licence/provenance metadata. Generic extractors support TXT, Markdown, JSON/JSONL, CSV, HTML, PDF, and DOCX. A bounded source-specific acquisition CLI now supports MeSH candidates, explicit PMC OA IDs, query-limited PubMed abstracts, and the official MedlinePlus compressed XML feed. | Acquired records remain pending and training-ineligible. PMC extraction preserves package/license provenance but requires third-party rights checks; PubMed abstracts require record-level reuse review; MedlinePlus summary candidates require jurisdictional review. OpenStax Psychology 2e acquisition is blocked for commercial use absent separate written permission. |
| Corpus composition | Preparation screens quality, language, PII/sensitive patterns, exact/near duplicates, and group splits. It supports category document limits. | There is no tokenizer-specific sampler enforcing the requested 40/20/25/10/5 mix, reference-token accounting, or source contribution caps. |
| Tokenizer training | A reproducible experiment runner trains SentencePiece BPE/Unigram and WordPiece from the verified training split, writes checksummed artifacts, and uses the PAMHA special-token IDs. Existing inference/model interfaces load these artifacts. | The BPE path is not byte-level BPE. The default experiment sizes are 16,000/21,255/32,000 rather than 16,000/32,000/48,000. Current evaluation reuses training documents, so its reported quality is in-sample. |
| Evaluation | Reports include compression, unknown-token frequency, round-trip metrics, speed, and a small fixed probe list. | There is no disjoint validation evaluation by language/domain and no verified 5,000-term specialist benchmark. The current probes cannot establish specialist vocabulary performance. |
| Model integration | The model derives its vocabulary size from the loaded tokenizer; training and inference preserve PAD/BOS/EOS/UNK IDs 0/1/2/3 and verify tokenizer/corpus provenance. | Any new tokenizer serialization must retain the current loader and handoff contract. |

## Implementation plan

1. Retain the current approved-corpus and provenance gates; do not promote candidate files or fabricate review evidence.
2. Add a from-scratch byte-level BPE implementation using the existing tokenizer library and PAMHA special-token IDs.
3. Use the approved training split for fitting and the separate validation split for evaluation; record hashes for both.
4. Configure comparable 16K, 32K, and 48K BPE experiments, and report actual—not requested—vocabulary sizes.
5. Add reference-token composition accounting, source caps, and a versioned specialist-term benchmark interface. Do not claim that a 5,000-term benchmark or the requested corpus proportions are satisfied until verified assets and sufficient source coverage exist.
6. Acquire and prepare only source releases with explicit, compatible rights and complete provenance. Keep acquisitions outside Git. Do not mark the tokenizer production-ready until source eligibility, corpus release, evaluation, and independent artifact verification pass.

## Current execution boundary

The [source register](../configs/tokenizer-source-register.json) records official source pages and decisions. Review found a material error in the attached recommendation: the official OpenStax Psychology 2e preface states **CC BY-NC-SA 4.0**, not CC BY 4.0, so it is rejected for commercial-core use unless separate written permission is obtained. MedlinePlus explicitly distinguishes public-domain summaries from copyrighted A.D.A.M. articles, drug monographs, and images. PMC licences vary by article and automated retrieval is restricted to its authorized services. MeSH's download terms require NLM attribution and non-endorsement; they are not by themselves a blanket commercial-training approval.

The recommendations do not supply source-specific approval records, exact pins/checksums, complete attribution/third-party assessments, or enough eligible corpus material. General English and everyday conversational sources are not identified. Therefore production acquisition/preparation/training is blocked on source evidence and the existing registry gate. Implementation can proceed without weakening that gate.

## Implementation and candidate work completed

- Added byte-level BPE training with byte fallback, preserved Unicode/case, PAMHA special-token IDs, validation-only evaluation, actual vocabulary reporting, and 16K/32K/48K defaults.
- Added source-level tokenizer category provenance and deterministic composition sampling against the configured 40/20/25/10/5 targets, including a reference-token definition, source cap, tolerance checks, and recorded composition statistics.
- Added an approved-source benchmark loader that requires at least 5,000 unique terms and verifies its term-list hash and review evidence fields.
- Added a resumable acquisition and extraction path for the official 2026 NLM MeSH descriptor file. The 16,812,612-byte source was acquired to ignored candidate storage; its SHA-256 is `ccd4d0d33bebfd4c836a59e7dd0c635b1d4e20c4f5a6abc55e2eb0ba4c8716dd`. Extraction produced 267,012 unique terms with SHA-256 `823ab7d253b5a8f7311bc60bdaaaf868ce9dbb0fcc893677356266f9dfe768da`. Both files remain quarantined/pending; this is not an approved benchmark or training source.
- Added `python -m pamha_core.data.acquisition` for bounded, resumable official-source acquisition with checksums, storage limits, a local manifest, retry logging, and verification. PMC supports explicit PMCIDs and bounded E-utilities topic searches; OAI-PMH front matter is checked before CC0/CC BY full-text retrieval. The workflow preserves in-progress reports and rate-limits PMC requests. PubMed requires a bounded query; MedlinePlus selects the newest official compressed health-topic XML and extracts English summary candidates. All outputs remain pending and training-ineligible. `--all-approved` downloads nothing while no source is explicitly recorded as approved. OpenStax Psychology 2e is blocked because its published license is CC BY-NC-SA 4.0.
- Added document-level MedlinePlus and MeSH candidate-review reports, a proposed conversational-English acquisition register, and a corpus-readiness snapshot. The current snapshot is in the [corpus readiness report](corpus-readiness-report.md); the PMC pilot stopped after five verified article candidates during the weekday peak window and is explicitly incomplete.

No foundation tokenizer was trained or selected. The configured corpus ratios cannot be met from current sources without additional approved sources in all five buckets, and the 5,000-term MeSH-derived benchmark cannot be used until its NLM rights/attribution review is recorded.
