# PAMHA-Core tokenizer training

## Status and corpus requirement

PAMHA-Core now has a standalone, reproducible tokenizer experiment and training path. It reads only `train.jsonl` from an existing, verified corpus version, checks the corpus manifest and training-split checksum, and rejects any training row whose approval status is not `approved`. It never fetches a vocabulary or tokenizer from a model hub.

There is currently no eligible prepared corpus or production tokenizer in this checkout. An explicitly exploratory experiment was run on 1,293 screened English ASR transcripts from a pinned, quarantined FLEURS candidate. It compared BPE, Unigram, and WordPiece at small vocabulary sizes, using the same records for fitting and evaluation. These in-sample artifacts are not a selected tokenizer, do not qualify for model-training handoff, and do not establish tokenizer quality for general-language foundation pretraining. The local corpus registry still has no approved documents, and the existing prepared-corpus manifest is ineligible. Synthetic tests exercise algorithms and artifact handling only; they are not tokenizer training data for PAMHA-Core. See [PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md](../PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md) for the dated local-state and hash snapshot.

## Approach assessment

| Approach | Advantages | Trade-offs | PAMHA-Core use |
|---|---|---|---|
| BPE | Strong compression for frequent words and phrases; effective for mixed general and specialist text; word-boundary behavior is practical; already used by the corpus-preparation and training pipeline. | Rare terms split into several pieces; quality and vocabulary allocation depend on corpus composition. | Recommended initial candidate and existing integration default. This is a compatibility-informed baseline, not a measured final winner. |
| Unigram language model | Competing segmentations can be scored; often handles ambiguous subword boundaries and rare terms flexibly. | More complex probabilistic segmentation; needs corpus-specific comparison and consistent inference implementation. | Trained and measured alongside BPE by the experiment runner. |
| WordPiece | Familiar, deterministic greedy subword segmentation; explicit continuation pieces. | Word boundary and normalization choices affect names and multilingual text; may have more unknowns or weaker compression on this corpus. | Trained and measured as a comparison candidate using Hugging Face Tokenizers. |

BPE is the default candidate because it reuses PAMHA-Core's existing SentencePiece BPE path and keeps the first model integration simple. Do not treat this as experimental evidence that BPE is best. Compare the candidate report on the approved corpus before locking an algorithm or vocabulary size. SentencePiece's NFKC normalization and high character coverage, and WordPiece's NFKC normalization, are recorded in the artifacts; neither guarantees that every script or name is represented without UNK.

## Train and compare

Install the tokenizer extra, then train against the output of the governed corpus workflow:

```powershell
python -m pip install -e ".[tokenizer]"
python train_tokenizer.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --output data/tokenizers/pamha-core-corpus-v1
```

The default [experiment config](../configs/tokenizer-training.json) evaluates BPE, Unigram, and WordPiece at 16k, 21,255, and 32k requested vocabulary sizes. It selects BPE/21,255 to match the configured 500M default model; this is an initial candidate, not an evidence-based tokenizer winner. Override the comparison grid only when needed:

```powershell
python train_tokenizer.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --output data/tokenizers/experiment-v2 --algorithms bpe unigram wordpiece --vocab-sizes 16000 21255 32000 --selected-algorithm unigram --selected-vocab-size 21255
```

The command refuses an existing output path. `selected/` is the independently stored artifact for model training; `candidates/<algorithm>-vocab-<size>/` contains each candidate. The top-level `evaluation_report.json` contains the complete comparison. Each candidate contains:

- `tokenizer.json`: PAMHA-Core loader metadata, special IDs, algorithm, dataset identity/version, training-split hash, and tokenizer version.
- `tokenizer.model` and `tokenizer.vocab` for SentencePiece BPE/Unigram; `tokenizer.model.json` and `vocab.txt` for WordPiece.
- `token_to_id.json`, `tokenizer_config.json`, `training.log`, `evaluation.json`, and an integrity-checked `artifact.json`.

The tokenizer version is derived from the serialized model and vocabulary/config assets. The training corpus is the verified train split only; validation and test splits are not used to fit the vocabulary. Corpus hashes and dataset identity bind a tokenizer to its source version. Rerunning with changed corpus, tokenizer configuration, or versioned corpus output yields a separately identified artifact.

## Evaluation

Each candidate report measures:

- UTF-8 bytes per content token (higher means better byte compression for the same text; BOS/EOS excluded from the denominator).
- Average encoded tokens per document.
- UNK frequency across all encoded IDs.
- Single-process encode documents/second and tokens/second; these are hardware-dependent.
- Exact round-trip rate against NFKC-normalized text and mean character similarity.
- Coverage of a fixed English/scientific/mental-health/African-name/Unicode evaluation probe list. Probe terms are evaluation-only and are not added to training.

These are engineering indicators, not a complete measure of tokenizer quality. Inspect specialist terms, Unicode/name behavior, and corpus-specific unknowns alongside the aggregate metrics. Compare vocabulary sizes using the same corpus and text probes; larger vocabularies are not assumed to be better. The exploratory FLEURS results use in-sample evaluation and must not be interpreted as generalization results or as sufficient evidence for selecting PAMHA-Core's tokenizer.

## Special tokens and APIs

All implementations reserve the same IDs:

| ID | SentencePiece token | WordPiece token | Purpose |
|---:|---|---|---|
| 0 | `<pad>` | `[PAD]` | Batch padding |
| 1 | `<s>` | `[BOS]` | Beginning of sequence |
| 2 | `</s>` | `[EOS]` | End of sequence |
| 3 | `<unk>` | `[UNK]` | Unknown input |

`load_tokenizer(path)` loads an artifact without a model checkpoint. `encode(text, add_bos=True, add_eos=True)` and `decode(ids)` preserve this convention. WordPiece decoding exposes `[UNK]` rather than silently deleting unknown text. Existing byte-tokenizer utilities remain for infrastructure tests and legacy artifacts; they are not a substitute or fallback for the trained production tokenizer.

To train a model with the standalone tokenizer, use the same verified corpus version and pass the selected artifact:

```powershell
python train.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --tokenizer-dir data/tokenizers/pamha-core-corpus-v1/selected --config configs/default.json --output checkpoints/pamha-core-run
```

Training verifies that the tokenizer's dataset identity and training-split checksum exactly match the corpus. Model vocabulary size is set from the loaded tokenizer, then the configured 500M minimum is enforced before model construction; an actual vocabulary too small to meet the floor causes training to stop explicitly. Tokenizer assets and metadata are copied into the training run for inference compatibility. The inference registry loader supports SentencePiece BPE/Unigram and WordPiece artifacts and verifies the declared special IDs and checksums.

## Validation and release boundary

Synthetic tests cover English, scientific and mental-health terms, African names, numbers/symbols, Unicode, empty and long text, all three algorithms, artifact integrity, and independent load/encode/decode. They do not produce a release tokenizer. A trained tokenizer must not be marked production-ready until the intended approved dataset version is available, the experiment grid completes, corpus-derived metrics are reviewed, and the selected artifact is independently verified.
