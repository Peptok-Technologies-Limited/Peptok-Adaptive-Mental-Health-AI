# Kaggle Mental Health dataset report

**Review date:** 2026-11-09  
**Dataset page:** [Kaggle: Mental Health Conversational AI Training Dataset](https://www.kaggle.com/datasets/nguyenletruongthien/mental-health)  
**Dataset version reviewed:** 1 (Kaggle API reports last updated 2025-06-10)  
**Review scope:** Supplied archive at `D:\Abibama Technologies Projects\peptok\training dataset\archive.zip`; archive was inspected in place and was not extracted, modified, or copied into the repository.

## Disposition

**Not approved for training, evaluation, or redistribution.** Kaggle's current page/API declares CC BY 4.0, but the archive is an aggregation of multiple sources and includes Reddit-origin fields, third-party-derived datasets, and mental-health material. The archive contains no per-source licence, item-level permission, consent, or rights-holder evidence sufficient to establish the uploader's authority to license every included record for commercial AI training. Obtain source-level provenance and legal/privacy review before any use.

It is **not a foundation-model pretraining corpus**. Selected question/answer content could be evaluated for domain-specialization or supervised conversational training only after source-specific rights, privacy, safety, and quality review. Several files are better treated as structured-statistics/classification material, not natural-language generation data.

## Archive integrity and contents

- ZIP size: **96,858,618 bytes**.
- SHA-256: `b1d17f0df435ebd1f40399928d376095d5e3531b770bb0ed7fd449886e539bde`
- ZIP integrity check: passed (`testzip` found no corrupt member).
- Seven CSV files contain **786,895 file-level rows** in total. This is not a count of unique independent training examples.
- `conversations_training.json` contains 40,237 records corresponding, in order, to the `input`/`output` pairs in `conversations_training.csv`; it is a second representation, not an additional independent 40,237 examples.
- Kaggle advertises “510k+” records. The supplied archive's larger file-row sum reflects overlapping files, duplicate records, and different row types; do not report the archive total as unique examples.

| Archive member | Rows/records | Observed schema and issues |
|---|---:|---|
| `combined_intents.json` | 92 intents | Intent/tag/response-style structure; includes crisis-related and ordinary conversational tags. No separately documented licensing or clinical-validation metadata in the archive. |
| `conversations_training.csv` | 40,237 | `input`, `output`; 20,663 exact duplicate rows, leaving 19,574 distinct exact row values. Repeated question and answer values are common. Seven output rows matched a broad phone-number pattern and need manual review. |
| `conversations_training.json` | 40,237 | List of objects with `input`, `output`; same ordered Q/A content as the CSV. Do not ingest both. |
| `dialogues_training.csv` | 13,118 | `text`, `emotion`, `act`, `topic`; 236 exact duplicate rows. Text has 896 excess repeated normalized values. `topic` is an undocumented numeric code (values 1–10); `emotion`/`act` appear as numeric sequences. A label dictionary is missing. Broad phone matching on numeric label fields is a false-positive-prone check, not an identifier finding. |
| `mental_health_comprehensive.csv` | 276,143 | 19 columns, including survey/statistical fields (`Indicator`, `Group`, `State`, `Subgroup`, time periods, estimates/confidence intervals), `source`, `text`, `label`, `class`, and `Unnamed: 0`. Text is empty in 16,120 rows. The `source` field identifies 232,074 rows as `suicide_detection_processed.csv`, 27,977 as `mental_health_processed.csv`, and 16,092 as `indicators_of_anxiety_or_depression_processed.csv`. It is a mixed merge, not a single coherent text corpus. |
| `mental_health_conversations.csv` | 40,000 | `question`, `answer`, `source`, `source_dataset`, `statement`, `status`; `statement` empty in all rows; `source_dataset` and `status` empty in 20,000 each. Sources are split 20,000/20,000 between `combined_mental_health_processed.csv` and `student_mental_health_counseling_processed.csv`. Contains 1,326 exact duplicate rows. Two answer rows matched a broad phone-number pattern and need review. |
| `reddit_mental_health_combined.csv` | 588 | `id`, `subreddit`, `subreddit_type`, `title`, `text`, `author`, `score`, `created_utc`, `num_comments`, `sentiment`, `category`; `text`, `sentiment`, and `category` are empty in all 588 rows. `author` and post identifiers are present. Titles have three excess repeated values. Exclude; it is not usable text and includes account metadata. |
| `sentiment_analysis.csv` | 416,809 | `text`, `source`, `label`; all rows identify source only as `emotions_processed.csv`; labels are numeric 0–5 with no label map. 1,515 exact duplicate rows; 23,774 excess occurrences of normalized text (393,035 distinct nonempty text values). |

### Duplicate and overlap findings

- `conversations_training.csv` and `mental_health_conversations.csv` share **19,328 distinct exact question/answer pairs** after whitespace/case normalization. This is substantial cross-file leakage and duplication.
- `conversations_training.json` duplicates the Q/A content in its CSV counterpart.
- The entire archive has not been reduced to a unique-example count: text-only files, labels, survey rows, and conversations are not interchangeable records. The duplicates above are lower-bound measured overlaps, not a complete near-duplicate analysis.
- A production-quality deduplicator must normalize conservatively, preserve source references, compute exact and near-duplicate groups across files and future corpus versions, and record each exclusion. Do not silently drop duplicates.

## Topics, quality, privacy, and safety

Observed topical signals include anxiety/depression indicators, suicide/non-suicide labels, sentiment/emotion labels, student counseling, mental-health dialogues, and 92 intents such as `suicide`, `death`, `domesticviolence`, `griefandloss`, and `substanceabuse`. Numeric label semantics are not documented for the dialogue and sentiment tables. The comprehensive file mixes text with US survey estimates and metadata; survey rows are not dialogue.

The archive's phone-pattern checks found **nine candidate matches** in conversational output/answer fields (seven in `conversations_training.csv`, two in `mental_health_conversations.csv`). This deliberately broad regular expression can have false positives; the actual text was not reproduced in this report. Each candidate requires access-controlled manual review. Pattern screening is not comprehensive PII detection or proof of anonymization. `reddit_mental_health_combined.csv` contains author/account metadata even though its post text is blank. The embedded suicidal-ideation material is high-risk content and requires a separate expert safety review before any task-specific use.

The archive contains no source README or item-level licence/provenance file. `source` and `source_dataset` fields are partial attribution hints only; they do not prove source authorization. The owner description claims professionally curated, anonymized, ethically reviewed content, but these claims were not independently substantiated.

## Rights assessment

Kaggle's dataset page/API reports **Attribution 4.0 International (CC BY 4.0)** ([license deed](https://creativecommons.org/licenses/by/4.0/)). CC BY 4.0 generally permits commercial adaptation with attribution, but the licence does not automatically clear privacy, publicity, third-party rights, or records the uploader did not own or have authority to license. The supplied bundle contains source names indicative of multiple independently originated datasets, without their licences or row-level terms. Therefore the Kaggle-level CC BY declaration is insufficient for PAMHA approval.

Before reconsideration, obtain from the uploader/source owners:

1. A mapping from every archive member and row/source partition to its original source and version.
2. The authoritative licence and explicit commercial AI-training permission for each upstream source and any included text.
3. Proof of authority to sublicense/redistribute each source under CC BY 4.0, including source-specific attribution and modification requirements.
4. Collection, consent, de-identification, and permitted-use documentation for user-authored mental-health and Reddit-derived material.
5. A data dictionary for all numeric labels and a record of source-level exclusions/revisions.
6. Privacy/legal and independent mental-health expert review, with a specific determination for suicide/crisis examples.

## PAMHA compatibility

| Training/evaluation stage | Suitability now | Conditional future use |
|---|---|---|
| Foundation pretraining | **No** | Not a broad general-language corpus; heterogeneous, repeated, English-centric, and unresolved upstream rights. |
| Mental-health domain specialization | **No** | Potentially selected, rights-cleared educational/Q&A text after provenance, quality, PII, and expert review; survey measures should remain structured data. |
| Conversational instruction / supervised tuning | **No** | Potential deduplicated Q/A subset after rights and safety approval. Preserve speaker/turn structure and source metadata. |
| Safety training | **No** | Crisis labels alone are not safe-response demonstrations. Requires approved, clinician-authored/validated policies and response labels. |
| Evaluation/benchmarking | **No** | A separated, source-cleared subset could serve as a limited benchmark only if it is never used for training, prompt selection, or model selection and its labels are documented. |

## Integration boundary

The current PAMHA extractor can read CSV/JSON only when a `text_field` is specified; it would extract a single field and does not preserve paired turns, multiple metadata fields, per-row source boundaries, or label dictionaries as a structured supervised example. The corpus registry/preparer requires human review, explicit commercial-training and AI-training permission, evidence hashes, and approved documents. The correct next step is source-specific mapping/adapters and a quarantine/exclusion ledger **after** rights approval—not registering this entire bundle as an approved source.

## Status

**Inspected:** yes, in place; archive remains unchanged.  
**Prepared/normalized:** no.  
**Registered in PAMHA:** no.  
**Approved for training:** no.  
**Training/evaluation runs:** none.  
**Architecture changed:** no.
