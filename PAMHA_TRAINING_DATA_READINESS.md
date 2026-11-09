# PAMHA training data readiness

**Review date:** 2026-11-09  
**Decision scope:** Readiness of the supplied Kaggle bundle and MentalChat16K for PAMHA's existing from-scratch model lifecycle.

## Decision summary

| Dataset | Inspected | Source permission status | Processing status | Training readiness |
|---|---|---|---|---|
| Kaggle Mental Health v1 | Archive file list, row counts, schemas, blankness, exact duplicates, cross-file QA overlap, basic topic/source labels, basic PII-pattern triage | Kaggle page declares CC BY 4.0; upstream source/licensor authority, item-level permissions, and privacy evidence remain incomplete | Original ZIP unchanged; no registry entry, extraction, normalized output, or exclusion ledger | **NOT READY — hold for rights, provenance, privacy, and domain review** |
| MentalChat16K | GitHub root/submodule structure, README, MIT notices, Hugging Face metadata/card/file listing | Dataset card declares MIT; participant/source authority, consent and commercial AI-training permission for interview-derived material are unverified | Dataset CSV files not acquired into PAMHA; no registry entry or processing | **NOT READY — do not download/use until interview-subset clearance and licence scope verified** |

Neither dataset has been successfully integrated into PAMHA's train/validation/test pipeline. No model training, tokenizer fitting, benchmark run, or data approval occurred.

## Readiness gates

| Gate | Kaggle | MentalChat16K | Required evidence to pass |
|---|---|---|---|
| Exact identity/version | Pass: Kaggle slug, v1, archive SHA-256 recorded | Partial: public repo and HF dataset ID/revision observed; data files not downloaded | Preserve dated source/revision, file hashes, and terms snapshots. |
| Rights and commercial AI-training authority | **Fail/pending** | **Fail/pending**, especially interview-derived subset | Written source-owner authority and legal review per upstream source/subset; explicit commercial AI-training and derivative/model permissions. |
| Provenance completeness | **Fail**: seven CSVs mix several named sources; no mapping/license package | **Fail**: 378 interview transcript source group; consent/trial rights not documented in reviewed materials | Source/item lineage, rightsholder, collection/consent, version, restrictions, and attribution records. |
| Schema and source mapping | Partial inspection done; labels/codebooks missing | Metadata only; exact CSV schema not inspected | Dataset-specific schema validator, codebooks, stable IDs, and field semantics. |
| Privacy and sensitive content | **Fail/pending**: narratives, Reddit author IDs, candidate phone patterns | **Fail/pending**: claimed anonymized trial-derived health content | Data-protection review, PII assessment, consent/authority, minimization, retention/withdrawal controls. |
| Data quality and duplicates | **Fail for direct ingestion**: high duplicate rates and 19,328 cross-file exact Q/A pairs | Unknown until approved content access; group-level splitting required | Dedup report and human disposition; quality/safety sample review; reproducible exclusions. |
| Mental-health and safety review | **Pending** | **Pending** | Qualified independent clinical/safety review; crisis response policy and test suite. |
| Training format/pipeline fit | **Fail for direct ingestion**: current extractor flattens one text field; existing trainer is causal LM only | **Fail for direct ingestion**: conversational SFT format unsupported by current trainer | Source-specific adapters, structured conversation/SFT pipeline, per-record provenance, approval gate tests. |
| Split/leakage controls | **Fail/pending**: known duplicates must be grouped/deduplicated first | **Fail/pending**: 6,338 pairs from 378 transcripts; need source-group manifest | Group split before windows; test-set lock; cross-corpus leakage audit. |

## Allowed next steps

1. **Kaggle:** Request from the uploader a source-by-source manifest for every member, upstream licences and commercial-AI permission, rights authority for bundled text, consent/de-identification evidence, label codebooks, and a crisis-content safety statement. Legal/privacy and clinical reviewers decide whether to approve specific subsets. Keep the existing archive unchanged.
2. **MentalChat16K:** Ask the publisher/clinical-trial data controller for documentation of participant consent, IRB/ethics scope, ownership and permission for paraphrasing, redistribution, commercial model training, retention, and withdrawal. Resolve the meaning/scope of the MIT dataset-card declaration for each source subset. Until then, do not acquire the CSV assets into PAMHA.
3. Build and test parsers using synthetic fixtures only. The adapters must produce structured candidate records, preserve provenance and turns, and write reason-coded quarantine/exclusion reports before any approved preparation.
4. Implement a separate conversation supervised-training format/runner if the project approves supervised tuning. The current causal next-token pipeline can train on approved text, but does not provide instruction-response masking, conversation metrics, or safety supervision.
5. If any subset passes review, create a separate immutable manifest and storage version for it; do not combine it with the base pretraining corpus by default.

## Prohibited conclusions from current evidence

- The Kaggle page's “510k+” claim is not the measured number of unique examples in the supplied archive; it contains 786,895 CSV rows plus a duplicate JSON representation.
- CC BY 4.0 on the Kaggle page does not itself establish that every upstream source is covered or that no privacy/third-party rights remain.
- “Anonymized” in the MentalChat16K description does not establish consent for commercial AI training or eliminate re-identification risk.
- Supportive responses, generated examples, crisis-related labels, and dataset popularity do not establish clinical reliability or safety.
- Passing PAMHA synthetic tests does not establish that these external datasets are valid or that PAMHA has learned mental-health capability.

## Final status

**Dataset 1 (Kaggle): inspected; not integrated; awaiting source-level licensing and privacy/clinical approval.**  
**Dataset 2 (MentalChat16K): repository/card inspected; not acquired or integrated; awaiting interview-subset rights/consent and commercial AI-training authorization.**  
**PAMHA architecture modified:** no.  
**Data files overwritten or copied into the repository:** no.  
**Training initiated:** no.
