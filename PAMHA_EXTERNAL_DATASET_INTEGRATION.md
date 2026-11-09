# PAMHA external dataset integration

**Purpose:** Define a safe, reproducible path for the supplied Kaggle archive and MentalChat16K within PAMHA's existing model lifecycle. This report does not approve data or initiate training.

## Current determination

| Dataset | Actual status in this task | PAMHA status |
|---|---|---|
| Kaggle Mental Health, version 1 | User-supplied ZIP inspected in place and hashed; no extraction or transformation. | Rights/provenance pending; not registered, prepared, or approved. |
| MentalChat16K | GitHub, Hugging Face metadata, README/card, file listing, and license declarations reviewed. | Data files not acquired into PAMHA; interview-data authority/consent/privacy permissions unresolved; not registered or approved. |

Neither dataset is suitable for general foundation-model pretraining. The Kaggle archive may contain candidates for narrower training/evaluation after source-by-source clearance. MentalChat16K is at most a candidate for supervised conversational/domain experiments after two distinct source-subset reviews.

## Existing PAMHA pipeline fit

The current pipeline already supplies useful controls:

- [`DatasetRegistry`](src/pamha_core/data/registry.py) records source/document identifiers, original paths and SHA-256, source URL/rightsholder, licence, explicit commercial-ML and AI-training permission, acquisition method, approval history, and processing events.
- [`extract_documents`](src/pamha_core/data/extractors.py) reads CSV/JSON when a declared `text_field` is provided. It returns a single text string per record, not a rich multi-turn supervised example with labels and item-level source metadata.
- [`prepare_corpus`](src/pamha_core/data/preparation.py) rejects unapproved records, requires documented approval evidence, screens quality/PII/sensitive content, records hashes, splits by document, and writes versioned manifests.
- [`train.py`](src/pamha_core/training/trainer.py) consumes prepared text for next-token language modeling; it does not implement conversation-specific supervised fine-tuning with turn masks, instruction/response loss masks, safety labels, or preference optimization.

Thus, existing corpus extraction can help inspect simple text after approval, but it is **not** a sufficient ingestion/training adapter for these heterogeneous CSVs. No production pathway should flatten all fields into text or convert every row into a dialogue.

## Proposed staged ingestion design

### 1. Immutable raw zone

- Keep the Kaggle archive at its supplied external path, unchanged; retain its SHA-256 and exact Kaggle version metadata. Do not copy raw data into Git.
- For MentalChat16K, do not fetch CSVs until source approval is documented. If approved, store raw files in restricted, non-Git storage with immutable object/version identifiers and checksums.
- Keep publisher card, repository commit, license text, terms, evidence, and reviewer decisions as separate provenance artifacts.

### 2. Source-specific staging adapters (after permission)

Implement adapters that read data without changing raw assets, validate headers/types, and emit normalized *candidate* records plus a disposition ledger:

**Kaggle adapter**

- Treat each of the seven CSVs and the one JSON file as separate source components until an upstream provenance map proves otherwise.
- Map only documented fields. Preserve Q/A as separate `prompt` and `response`; keep `source`, `source_dataset`, labels, class, survey metadata, and original row ID in structured metadata.
- Treat `conversations_training.json` as a duplicate representation of `conversations_training.csv`, not an independent source.
- Do not convert numeric `topic`, `emotion`, `act`, sentiment, or class codes into semantic labels without an authoritative codebook.
- Exclude the Reddit export from text training: all `text` cells are blank and `author`/account metadata is present.
- Separate survey/statistical records from text and avoid turning group estimates/CI fields into fabricated prose.

**MentalChat16K adapter**

- Keep `Synthetic_Data_10K.csv` and `Interview_Data_6K.csv` in separate source partitions, each with its own approval and review status.
- Validate the actual header and content only after acquisition approval. The card gives counts but PAMHA has not verified schema or content.
- Preserve `instruction`, `input`, and `output` as separate fields if those are confirmed; do not concatenate away turn boundaries.
- Preserve transcript/participant/group IDs if provided. If source grouping is absent, do not claim a leakage-safe split for the interview-derived subset until the publisher provides a mapping or an approved alternative grouping method.

### 3. Candidate and quarantine zones

Suggested storage areas, outside version control and protected by access control:

```text
data/external/raw/<source-id>/<release>/       # immutable originals
data/external/staging/<source-id>/<release>/   # parser output; never trainable
data/external/reports/<source-id>/<release>/   # schema, quality, duplicate, PII reports
data/external/approved/<source-id>/<release>/  # only after documented review
data/prepared/<dataset-identity>/<version>/    # existing verified PAMHA manifest + splits
```

Use the registry for individual source components and records. Set statuses to pending/restricted until evidence passes. Do not use the preparation CLI to convert pending rows. Preserve all records through reason-coded outcomes such as `source_permission_unverified`, `upstream_rights_unresolved`, `potential_direct_identifier`, `missing_text`, `duplicate_exact`, `invalid_schema`, `label_map_missing`, `safety_review_pending`, and `out_of_scope`. Retain record hashes and source IDs rather than copying sensitive text into the ledger.

### 4. Dataset version and split strategy

- Build a separate immutable manifest per source and per lifecycle role; bind it to raw file hash, source version, code revision, processing config, tokenizer, and output hashes.
- Split by source document before windows. For conversations, group at minimum by source conversation and, when available, user/session/author/transcript/trial. Never randomly split adjacent turns or copies from the same transcript across partitions.
- Deduplicate across every file in a source bundle and against existing PAMHA train/validation/test data before partition assignment. Keep one canonical row only after rights approval and record all duplicate member IDs and the reason for choosing the canonical form.
- Reserve evaluation groups before tuning; do not reuse the Kaggle overlaps or MentalChat conversations as both train and test.
- Use a separate supervised dataset format for instruction/conversation training. The existing causal text trainer is not a supervised fine-tuning runner.

## Recommended role assignment

| Source/subset | Pretraining | Domain adaptation | Instruction/SFT | Safety training | Evaluation |
|---|---|---|---|---|---|
| Kaggle `conversations_training` / `mental_health_conversations` | No | Conditional after permissions/review | Potential candidate after dedup, safety review, and SFT implementation | Not by default | Held-out subset only if not used elsewhere |
| Kaggle `combined_intents.json` | No | No current recommendation | Conditional intent/response experiments after codebook/source clearance | Not as validated crisis-response labels | Small classification benchmark only after label/source validation |
| Kaggle `dialogues_training.csv` | No | No | Not until numeric label maps/provenance obtained | No | Not until label meanings and source verified |
| Kaggle `mental_health_comprehensive.csv` | No | Structured source data is not text pretraining | No for generation | No | Possible structured-statistics benchmark only if source/license verified and task is appropriate |
| Kaggle `sentiment_analysis.csv` | No | Not mental-health knowledge evidence | Possible emotion classification only after label map/source clearance | No | Possible sentiment benchmark only after provenance, label definitions, and separation |
| Kaggle Reddit metadata export | No | No | No; text empty and author IDs present | No | No |
| MentalChat16K synthetic subset | No | Conditional, narrow | Potential candidate after rights and clinical review | Not a validated safety set | Not if used for any training/model selection |
| MentalChat16K interview-derived subset | No | Hold pending clinical-trial authorization | Hold pending consent/rights/privacy approval | No | Only possible separately approved research benchmark, not until rights and grouping verified |

## Quality, exclusion, and audit requirements

The archive review already detected 19,328 exact Q/A pairs shared between two Kaggle CSVs; 20,663 exact duplicate rows in `conversations_training.csv`; and duplicate rows in other tables. Keep files separate until upstream rights are established, then compute exact and near-duplicate clusters across source files and existing PAMHA partitions.

No candidate may be silently dropped. Each processing run must include:

- input files and hashes, parser/schema version, row count and stable row reference;
- accepted, quarantined, excluded, and duplicate counts with reason codes;
- blank-field/length/encoding/label-map reports;
- PII and sensitive-content pattern hits, manual-review disposition, and known detector limitations;
- language/topic/source distribution and class imbalance;
- transformation config and deterministic seed where relevant;
- source-level and split-level overlap report.

Direct-identifier pattern checks are triage only. A human privacy review is required for potentially identifiable user content; a regex “no hits” must not be used as approval.

## Why no adapter/code was added now

The registry requires positive, evidence-backed rights approval before a record can enter prepared training output. The Kaggle bundle has a top-level CC BY declaration but no complete source-level authority/permission inventory and contains personal/account metadata plus crisis-related text. MentalChat16K includes clinical-trial-derived material whose consent and commercial training authorization are not established by its repository/dataset-card MIT label.

Adding a general ingestion adapter that writes outputs before these gates could create a trainable-looking derivative and obscure provenance. No processing code, registry entries, staged data, or normalized copies were created. Implement the adapters after scope and rights review; test them with synthetic fixtures first, then approved data in isolated storage.

## Status

**Successfully inspected:** Kaggle archive structure/counts/quality signals; public MentalChat16K repository and dataset metadata.  
**Successfully integrated into PAMHA:** neither.  
**Awaiting approval:** both; MentalChat16K requires a specific clinical-trial-derived subset authorization.  
**Training started:** no.  
**Architecture changed:** no.
