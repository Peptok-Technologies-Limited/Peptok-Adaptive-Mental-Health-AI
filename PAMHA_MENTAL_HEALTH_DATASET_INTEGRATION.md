# PAMHA Mental-Health Dataset Integration Report

## Status

Both requested datasets are physically present in local, Git-ignored storage. The attached Kaggle archive was preserved and extracted. MentalChat16K's GitHub repository was cloned and its linked Hugging Face data files were downloaded at a pinned revision. Both collections were parsed, screened, normalized, registered, and kept in quarantine.

**Neither dataset is approved or training-eligible. No training was run, and the Transformer architecture was not changed.**

## Acquisition and provenance

### MentalChat16K

- GitHub source: [PennShenLab/MentalChat16K](https://github.com/PennShenLab/MentalChat16K)
- Cloned GitHub commit: `5823a172905cee4c583acaf1662286e92c680ffb`
- The GitHub README points to [ShenLab/MentalChat16K on Hugging Face](https://huggingface.co/datasets/ShenLab/MentalChat16K/tree/5f60cd380cfc58f0f12d44892bed41ee3670a70a) for the actual CSV data; the GitHub root contains repository documentation, a license, and submodule references rather than the dataset CSVs.
- Downloaded Hugging Face revision: `5f60cd380cfc58f0f12d44892bed41ee3670a70a`
- Local source clone: `data/raw/mentalchat16k/source_repository/`
- Actual data files: `data/raw/mentalchat16k/`

| File | Bytes | SHA-256 |
|---|---:|---|
| `Interview_Data_6K.csv` | 13,580,450 | `7a2192299807ab2aa202a51dcc5b8b4cb35d1ee6b6eb38e9573be0aa51dc4992` |
| `Synthetic_Data_10K.csv` | 32,843,740 | `52273a1d682986013dd6ad077be8a79075bb1877a022cbb33d170527b7fdadea` |

Both downloaded file hashes match the Hugging Face LFS object IDs for the pinned revision.

### Attached Kaggle archive

- Source page: [Kaggle `nguyenletruongthien/mental-health`](https://www.kaggle.com/datasets/nguyenletruongthien/mental-health)
- The supplied attachment, `archive.zip`, was copied unchanged to `data/raw/kaggle_mental_health/archive.zip`; no Kaggle archive download was performed.
- Archive size: **96,858,618 bytes**
- Archive SHA-256: `b1d17f0df435ebd1f40399928d376095d5e3531b770bb0ed7fd449886e539bde`
- Extraction directory: `data/raw/kaggle_mental_health/extracted/`
- All 8 archive entries were path-checked, extracted, and verified against their archive contents and sizes.

| Extracted file | Bytes | SHA-256 |
|---|---:|---|
| `combined_intents.json` | 75,917 | `40a871128a2adc414764c91990627f109f0a582005ac111380870ed45ed9b135` |
| `conversations_training.csv` | 18,589,203 | `432052f5c45ddebeccfa2d9ae6f34d5f5283ca7b1521004620fadcbaa823ce12` |
| `conversations_training.json` | 20,307,409 | `0917067062beeb48cf2fceb6584cb9f1161a9e11db66c2d6d86bb2cb18100ad9` |
| `dialogues_training.csv` | 7,087,868 | `0ac1a93b788ebaef21e9980c671a030cf7bea957c44f8973085b7e2a93f3da96` |
| `mental_health_comprehensive.csv` | 188,121,700 | `3506acd1aa8571e37eb918f2e715c4496ab394c5b3f44c62414deaf19e19caaf` |
| `mental_health_conversations.csv` | 21,188,465 | `7cec3198c01efe4fb7f2bcb27625a84fe4e40e47b14ab6f32ffc93b5ccdfdf5a` |
| `reddit_mental_health_combined.csv` | 65,851 | `08c3d3b008b3e7f1a19afbef4b933025b4781ecada0234ed961f4f0258c09e38` |
| `sentiment_analysis.csv` | 51,584,070 | `2d54b6563db56475ed3ae0f7946d846ec1ed0fe1de65848c1b12e608f0bca8c5` |

## Schemas and measured record counts

Counts below are parsed rows/objects from the files, not counts advertised by dataset pages. The Kaggle sum is **827,224 file-level rows/objects**, including duplicate representations; it is not a unique-example count.

### MentalChat16K

Both CSVs have `instruction`, `input`, and `output` columns.

| File | Parsed rows | Incomplete required input/output | Exact normalized duplicate records | Retained screened candidates |
|---|---:|---:|---:|---:|
| Interview data | 6,310 | 0 | 78 | 5,902 |
| Synthetic data | 9,774 | 27 | 0 | 9,337 |

The GitHub README describes 6,338 interview-derived and 9,775 synthetic Q/A pairs (16,113 total). The downloaded files contain **16,084 rows**, 29 fewer than those README figures. The discrepancy is recorded, not filled or inferred.

### Kaggle Mental Health

| File | Parsed rows/objects | Schema | Notable quality findings |
|---|---:|---|---|
| `combined_intents.json` | 92 intents | JSON `intents` array; `tag`, `patterns`, `responses`, `source` | 13 records lack a required tag, patterns, or responses; 77 retained after screening |
| `conversations_training.csv` | 40,237 | `input`, `output` | 20,395 exact duplicate records excluded by normalized-payload screening; 19,319 retained |
| `conversations_training.json` | 40,237 | JSON list of input/output records | Audited; duplicate representation of the CSV; no second processed copy emitted |
| `dialogues_training.csv` | 13,118 | `text`, `emotion`, `act`, `topic` | 236 exact normalized payload duplicates excluded; 12,869 retained |
| `mental_health_comprehensive.csv` | 276,143 | 19 columns, including `source`, `text`, `label`, and `class` | Mixed, non-conversational schema; 16,120 rows lack `text`; 17 invalid; 390 exact duplicates excluded; 251,781 retained as mixed/structured text candidates |
| `mental_health_conversations.csv` | 40,000 | `question`, `answer`, `source`, `source_dataset`, `statement`, `status` | All Q/A fields are populated, but normalized Q/A pairs duplicate content in the canonical conversation CSV; no second copy emitted |
| `reddit_mental_health_combined.csv` | 588 | `id`, subreddit/title/text/author and metadata | All 588 rows have empty `text`; no content emitted |
| `sentiment_analysis.csv` | 416,809 | `text`, `source`, `label` | 1,515 exact normalized duplicates excluded; 414,841 retained |

Exact duplicate checks found **19,571** distinct normalized text matches between the two `conversations_training` representations, and **19,337** distinct Q/A matches between `mental_health_conversations.csv` and the canonical conversation data. The processor excludes duplicate rows within configured conversation groups and does not combine unrelated task datasets. Near-duplicate or semantic-duplicate detection was not performed.

## Screening and processing

The reproducible catalog is [configs/mental-health-datasets.json](./configs/mental-health-datasets.json). Intake code and commands are in [src/pamha_core/data/specialized.py](./src/pamha_core/data/specialized.py) and [src/pamha_core/data/cli.py](./src/pamha_core/data/cli.py).

Processing used PAMHA's text normalization, quality checks, email/telephone/government-ID/IP pattern checks, personal-clinical-narrative/minor/private-content pattern checks, and exact normalized-payload deduplication. No record text was written to this report or command output. Records flagged by those checks were excluded from normalized candidates; the unchanged originals remain in raw storage. The detection is heuristic, is not comprehensive de-identification, and is not a substitute for human privacy or clinical review. Pattern counts can overlap and may include false positives.

| Dataset/file | PII-pattern rows excluded | Sensitive-personal-pattern rows excluded | Incomplete/missing-text | Invalid | Exact duplicates excluded | Normalized candidates |
|---|---:|---:|---:|---:|---:|---:|
| MentalChat interview | 2 | 328 | 0 | 0 | 78 | 5,902 |
| MentalChat synthetic | 11 | 399 | 27 | 0 | 0 | 9,337 |
| Kaggle intents | 1 | 1 | 13 | 0 | 0 | 77 |
| Kaggle conversations CSV | 7 | 516 | 0 | 0 | 20,395 | 19,319 |
| Kaggle conversations JSON | 7 | 516 | 0 | 0 | 39,714 | 0 (duplicate representation) |
| Kaggle dialogues | 0 | 13 | 0 | 0 | 236 | 12,869 |
| Kaggle comprehensive | 2 | 7,833 | 16,120 missing text | 17 | 390 | 251,781 |
| Kaggle mental-health conversations | 2 | 516 | 0 | 0 | 39,482 | 0 (duplicate Q/A content) |
| Kaggle Reddit | 0 | 0 | 588 missing text | 0 | 0 | 0 |
| Kaggle sentiment | 0 | 453 | 0 | 0 | 1,515 | 414,841 |

Normalized outputs are separate, compressed JSONL files under `data/quarantine/mental_health/specialized/`, with source IDs, original record IDs, source URLs, and source-file checksums. The local [dataset manifest](data/quarantine/mental_health/specialized/dataset_manifest.json) records per-file output sizes and hashes. All 9 emitted files were decompressed and line-count-checked against the manifest; **714,126 candidate records** were verified across **96,591,969 compressed bytes**. Empty outputs for the duplicated Kaggle Q/A and missing Reddit text are intentional.

## Licensing, privacy, and governance

### MentalChat16K

- The GitHub repository's [MIT license](https://github.com/PennShenLab/MentalChat16K/blob/5823a172905cee4c583acaf1662286e92c680ffb/LICENSE) is explicitly a license for software and associated documentation.
- The Hugging Face dataset card at the pinned revision labels the dataset `MIT`. The repository README describes the dataset as intended for research and says the interview component was paraphrased from 378 PISCES clinical-trial transcripts involving caregivers in palliative or hospice care.
- These statements do **not** resolve whether the dataset license authoritatively covers the interview-derived records, participant consent for model training, trial/IRB restrictions, privacy rights, or commercial use. The README's anonymization claim is not independent verification.
- Modification, commercial/AI training, and redistribution permissions therefore remain **unknown** pending confirmation from the rights holder and appropriate privacy/ethics review.

### Kaggle Mental Health

- Kaggle's dataset metadata reports **[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)** for version 1. CC BY 4.0 permits sharing/adaptation, including commercial use, subject to attribution, a license link, and indication of changes.
- The license does not itself establish that the uploader owned or could license all included third-party material, nor does it settle privacy, publicity, consent, platform, or data-protection rights. Kaggle's descriptive claims that content is anonymized and ethically reviewed were not independently verified.
- The Reddit export has author-related fields and no post body text in all 588 rows; it was not emitted as candidate content.
- Redistribution and model training remain blocked until the uploader's authority, source provenance, and applicable third-party/privacy rights are confirmed.

The PAMHA source registry contains 11 raw-file documents across both datasets. Dataset permissions are unknown and health-content review is pending. The existing approval gates are intentionally not bypassed. No raw or processed dataset files were added to Git; the existing `.gitignore` excludes `data/raw/`, `data/quarantine/`, and other local data storage. Git LFS was not configured because these restricted/local corpora are intentionally untracked.

## Training-pipeline integration and limits

- `configs/mental-health-datasets.json` defines independent dataset identities, source files, normalized task formats, attribution, candidate SFT/conversation/classification/evaluation roles, and explicitly disables foundation-pretraining inclusion.
- `prepare-specialized` normalizes and screens data into quarantine. `discover-specialized` lists the configured collections. `load_approved_specialized_records(...)` refuses pending or expired approvals and verifies source and processed-file checksums.
- Reproducible commands from the repository root:
  ```powershell
  $env:PYTHONPATH = 'src'
  .\.venv\Scripts\python.exe -m pamha_core.data.cli prepare-specialized --catalog configs\mental-health-datasets.json --workspace-root .
  .\.venv\Scripts\python.exe -m pamha_core.data.cli discover-specialized --catalog configs\mental-health-datasets.json --workspace-root .
  ```
- Both datasets currently report `pending`, no available roles, and `training_eligible: false`. Foundation-pretraining eligibility is false.
- These outputs are **review candidates, not train-ready splits**. No leakage-safe evaluation split was created; evaluation loading is rejected until source-grouped holdouts are designed and reviewed. The current model trainer consumes PAMHA's generic approved text-corpus format and is not a role-aware conversational SFT/evaluation trainer. A dedicated task-specific training adapter, group-aware splits, and clinical benchmark validation remain future work after legal/privacy/clinical clearance.
- The initial registry entries deliberately store AI-training and commercial-training permissions as unknown. Following documented clearance, use PAMHA's existing source/document review workflow to register explicit permissions and approval evidence for the matching raw-file hashes; do not infer permission from this report or edit the registry directly.
- Neither collection was added to foundation pretraining, no optimizer or model-training job was started, and no Transformer changes were made.

## Verification

- MentalChat GitHub clone checked out the pinned commit; both actual dataset files were downloaded from the repository-linked Hugging Face host and their hashes matched host LFS metadata.
- Kaggle attachment archive was copied and hash-checked, safely extracted, and all 8 extracted entries matched the archive.
- All 11 raw documents and all emitted processed outputs were hash-verified; compressed output line counts matched reported retained-record counts.
- PAMHA registry state: 11 documents, all `pending`.
- `discover-specialized`: both identities found; both training-ineligible; no available roles.
- `pytest tests\\test_specialized_data.py -q`: **3 passed**, covering screening/deduplication, approval blocking, idempotency, and safe extraction. Catalog JSON validation passed. Pylance diagnostics for the changed intake, CLI, and test files were empty.
- No model training was run.

## Outstanding actions

1. Obtain written rights, consent, and license-scope confirmation for MentalChat16K's interview-derived records and the Kaggle dataset's underlying third-party content.
2. Complete human PII/privacy review and clinical safety review; decide whether individual source files should be restricted or rejected.
3. Design source/group-aware train, validation, and evaluation splits, especially for paraphrases from shared interviews and duplicated conversational data.
4. Implement and validate a task-specific SFT/evaluation training adapter before making any normalized candidates trainer-eligible.
5. Re-run the governed preparation workflow only after the above approvals; do not promote the current quarantine files directly to training.
