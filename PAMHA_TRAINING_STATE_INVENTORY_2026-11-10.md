# PAMHA training state inventory

**Snapshot time:** 2026-11-10 12:04 (+03:00)
**Purpose:** Record the Phase 0 training-data state and preserve a verifiable baseline before proceeding.
**Decision:** **NO-GO for training, tokenizer fitting, evaluation, or prepared-corpus creation from the current candidates.**

## Repository baseline

- Repository: `SinzaMobile/Peptok-Adaptive-Mental-Health-AI`
- Branch: `feature/pamha-knowledge-system`
- HEAD: `598b736e01667d5614f8addcfb10ad8ed2a37907`
- Tracked file count: 301
- Worktree was already dirty before this Phase 0 documentation update. The pre-existing 25 changed/untracked paths are recorded below. They are tenant-deployment and knowledge-system work and were not reverted or included in this training-state update.

```text
 M README.md
 M docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md
 M docs/pamha-architecture.md
 M knowledge/README.md
 M knowledge/ingestion/README.md
 M knowledge/retrieval/README.md
 M knowledge/schemas/knowledge-item.schema.json
 M knowledge/schemas/source.schema.json
 M knowledge/taxonomy/collections.json
 M knowledge/taxonomy/domains.json
 M pyproject.toml
 M src/pamha_core/knowledge/__init__.py
 M src/pamha_core/knowledge/registry.py
 M tests/test_knowledge_taxonomy.py
?? configs/tenant-deployments.schema.json
?? deployment/tenant-deployments.example.json
?? src/pamha_core/knowledge/api.py
?? src/pamha_core/knowledge/embeddings.py
?? src/pamha_core/knowledge/rag.py
?? src/pamha_core/knowledge/repository.py
?? src/pamha_core/knowledge/retrieval.py
?? src/pamha_core/tenant_config.py
?? tests/test_knowledge_api.py
?? tests/test_knowledge_repository.py
?? tests/test_tenant_config.py
```

The four data-readiness documents were clean before this update and were edited only to correct the local data-state description. This inventory is a new documentation file.

## Catalog, quarantine manifest, and registry

| Item | Local path | Bytes | SHA-256 |
|---|---|---:|---|
| Dataset catalog | `configs/mental-health-datasets.json` | 7,796 | `57c373c5a36bb2666e7dbd1db380f9e32004ef5620664f338cf82a530ac7243a` |
| Specialized-data quarantine manifest | `data/quarantine/mental_health/specialized/dataset_manifest.json` | 13,296 | `8a07e665dae3d4e4dc6cbe7eeef9cf419b5a7cabf479841badbcb30ea5132224` |
| Local SQLite registry | `data/registry/mental-health-datasets.sqlite` | 57,344 | `77c4816bd352ecf01945c9ecd1b7670ec910f4651e17a8293163ad8494ef2e1e` |

The manifest records schema version 1, status `quarantined_pending_legal_privacy_clinical_review`, `training_eligible: false`, `foundation_pretraining_eligible: false`, creation time `2026-11-09T15:44:13.381929+00:00`, and the same catalog SHA-256 shown above.

Registry facts read from SQLite metadata only:

| Registry table | Rows | State |
|---|---:|---|
| `sources` | 2 | Both sources have pending health-content review. Commercial ML-training and AI-training permission fields are unset (`NULL`). |
| `documents` | 11 | Every document is `approval_status=pending`, `processing_status=unprocessed`, with no processed hash or approval expiry. |
| `approval_history` | 0 | No source/document approval evidence is recorded. |
| `processing_events` | 0 | No successful or failed registry processing event is recorded. |

The source metadata records Kaggle's stated CC BY 4.0 and MentalChat16K's stated MIT metadata, while noting unresolved scope/underlying rights. Neither statement is recorded as positive PAMHA training permission.

## Ignored raw and quarantine data inventory

`data/raw/` and `data/quarantine/` are excluded by `.gitignore`. The SQLite registry at `data/registry/mental-health-datasets.sqlite` is also ignored by the existing `data/*` rule. No raw or quarantine file was copied to Git or into a prepared-corpus directory during Phase 0.

| Area | Files | Bytes |
|---|---:|---:|
| `data/raw/` | 43 | 450,341,225 |
| `data/quarantine/` | 10 | 96,605,265 |
| **Total** | **53** | **546,946,490** |

Per-file SHA-256 inventory of source and quarantine payloads (paths are relative to the repository root):

The raw totals include 29 files (32,735 bytes) inside `data/raw/mentalchat16k/source_repository/.git`; these are embedded repository metadata rather than dataset payloads and are included in the file/byte totals above, but not repeated in the payload hash table.

| Path | Bytes | SHA-256 |
|---|---:|---|
| `data/raw/kaggle_mental_health/archive.zip` | 96,858,618 | `b1d17f0df435ebd1f40399928d376095d5e3531b770bb0ed7fd449886e539bde` |
| `data/raw/kaggle_mental_health/extracted/combined_intents.json` | 75,917 | `40a871128a2adc414764c91990627f109f0a582005ac111380870ed45ed9b135` |
| `data/raw/kaggle_mental_health/extracted/conversations_training.csv` | 18,589,203 | `432052f5c45ddebeccfa2d9ae6f34d5f5283ca7b1521004620fadcbaa823ce12` |
| `data/raw/kaggle_mental_health/extracted/conversations_training.json` | 20,307,409 | `0917067062beeb48cf2fceb6584cb9f1161a9e11db66c2d6d86bb2cb18100ad9` |
| `data/raw/kaggle_mental_health/extracted/dialogues_training.csv` | 7,087,868 | `0ac1a93b788ebaef21e9980c671a030cf7bea957c44f8973085b7e2a93f3da96` |
| `data/raw/kaggle_mental_health/extracted/mental_health_comprehensive.csv` | 188,121,700 | `3506acd1aa8571e37eb918f2e715c4496ab394c5b3f44c62414deaf19e19caaf` |
| `data/raw/kaggle_mental_health/extracted/mental_health_conversations.csv` | 21,188,465 | `7cec3198c01efe4fb7f2bcb27625a84fe4e40e47b14ab6f32ffc93b5ccdfdf5a` |
| `data/raw/kaggle_mental_health/extracted/reddit_mental_health_combined.csv` | 65,851 | `08c3d3b008b3e7f1a19afbef4b933025b4781ecada0234ed961f4f0258c09e38` |
| `data/raw/kaggle_mental_health/extracted/sentiment_analysis.csv` | 51,584,070 | `2d54b6563db56475ed3ae0f7946d846ec1ed0fe1de65848c1b12e608f0bca8c5` |
| `data/raw/mentalchat16k/Interview_Data_6K.csv` | 13,580,450 | `7a2192299807ab2aa202a51dcc5b8b4cb35d1ee6b6eb38e9573be0aa51dc4992` |
| `data/raw/mentalchat16k/source_repository/.gitmodules` | 408 | `4aabb17b98c0a032731893ce6490b6634923624f25792e693e2f9950bd185c71` |
| `data/raw/mentalchat16k/source_repository/LICENSE` | 1,089 | `2e41bd3098e9da6e7e56a5091785ba942468a2d4e357595cdb145e668b9f75b0` |
| `data/raw/mentalchat16k/source_repository/README.md` | 3,702 | `97e704d56fd0683a71271c254e20da5d9409543c81d10f492254de441b00073f` |
| `data/raw/mentalchat16k/Synthetic_Data_10K.csv` | 32,843,740 | `52273a1d682986013dd6ad077be8a79075bb1877a022cbb33d170527b7fdadea` |
| `data/quarantine/mental_health/specialized/dataset_manifest.json` | 13,296 | `8a07e665dae3d4e4dc6cbe7eeef9cf419b5a7cabf479841badbcb30ea5132224` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/combined_intents.jsonl.gz` | 12,512 | `c8a1795eebc452aa408903f9bd7dea5ac47a36b35423fe9fc1777319b861e820` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/conversations_training.jsonl.gz` | 3,136,771 | `0c51efdecae49bf42d5edcf6d772453a9299cac605ff79ea15d6b76a7a8584b9` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/dialogues_training.jsonl.gz` | 2,363,922 | `773dfcca83db15e8bfe473688d623642caf2e0fd1c333ab73ca1194de18cdaac` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/mental_health_comprehensive.jsonl.gz` | 58,283,664 | `86f2d1cfabfac03097ad8e8957b5bfedb63eb467533aa59a201b465fa90036bb` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/mental_health_conversations.jsonl.gz` | 59 | `a706515bf4116dcb55af591d674c7a63c090634f8152900597da91749a8346ca` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/reddit_mental_health_combined.jsonl.gz` | 61 | `070849617afd49e59388f7625435316f3f606a7d029645f5b95728dd5f91a6ce` |
| `data/quarantine/mental_health/specialized/kaggle_mental_health/sentiment_analysis.jsonl.gz` | 21,655,595 | `eeed060109e34654b3b0b06ad2e129f5841e539d8c81a6816a26dc2560e20c7e` |
| `data/quarantine/mental_health/specialized/mentalchat16k/Interview_Data_6K.jsonl.gz` | 3,094,131 | `b185c3652d56a7dc61669ff4439990db475b4c66c6675f3f5ed17e2c553dbf56` |
| `data/quarantine/mental_health/specialized/mentalchat16k/Synthetic_Data_10K.jsonl.gz` | 8,045,254 | `914582bfc1124344f3977b1824e007de765e7c43fbe3eecc9dd9b0c58970e765` |

> Hashes identify the local files only. They are not evidence of rights, provenance completeness, privacy clearance, data quality, or training suitability. The raw and quarantine contents remain unapproved.

## Phase 0 disposition

- **Present:** source files, Kaggle extracted members, and parser-generated quarantine candidates.
- **Not present:** an approved prepared corpus, approved tokenizer, or model checkpoint.
- **Not authorized:** training, tokenizer fitting, evaluation, or moving quarantine candidates into prepared data.
- **Not changed by this phase:** raw, extracted, quarantine, registry, tenant-profile, and knowledge-system data/code.
- **Next gate:** reconcile and review source rights, privacy, and clinical evidence before any candidate is promoted. Keep unresolved records quarantined.
