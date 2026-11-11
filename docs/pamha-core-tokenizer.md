# PAMHA-Core tokenizer training

## Status and corpus requirement

PAMHA-Core has a standalone tokenizer experiment path that verifies the prepared corpus manifest, fits only approved `train.jsonl` records, and evaluates on the disjoint approved `validation.jsonl` split. The default experiment is from-scratch byte-level BPE at 16K, 32K, and 48K requested vocabulary sizes. It never fetches a vocabulary or tokenizer from a model hub.

There is currently no eligible prepared corpus or production tokenizer in this checkout. An explicitly exploratory experiment was run on 1,293 screened English ASR transcripts from a pinned, quarantined FLEURS candidate. It compared BPE, Unigram, and WordPiece at small vocabulary sizes, using the same records for fitting and evaluation. These in-sample artifacts are not a selected tokenizer, do not qualify for model-training handoff, and do not establish tokenizer quality for general-language foundation pretraining. The local corpus registry still has no approved documents, and the existing prepared-corpus manifest is ineligible. Synthetic tests exercise algorithms and artifact handling only; they are not tokenizer training data for PAMHA-Core. See [PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md](../PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md) for the dated local-state and hash snapshot.

The source-specific `acquire_mesh_candidate.py` workflow downloads the pinned 2026 NLM MeSH descriptor release resumably, stores the original under Git-ignored `data/raw/candidates/`, and extracts unique descriptor terms to Git-ignored quarantine. Its output is explicitly marked `pending` and `training_eligible: false`; it is not an approved 5,000-term benchmark until rights/attribution review is recorded. OpenStax Psychology 2e is not used: its official preface identifies CC BY-NC-SA 4.0, which is not compatible with this commercial objective absent separate permission. See the [source register](../configs/tokenizer-source-register.json).

## Approach assessment

| Approach | Advantages | Trade-offs | PAMHA-Core use |
|---|---|---|---|
| Byte-level BPE | Reversible byte mapping preserves case and Unicode without normalization and represents unseen UTF-8 text without an unknown-token fallback. | A fixed byte alphabet consumes vocabulary slots; compression and specialist coverage depend on corpus size and composition. | Default from-scratch experiment; uses the existing PAMHA loader API and special-token IDs. |
| SentencePiece BPE | Strong compression for frequent words and phrases; effective for mixed general and specialist text. | NFKC normalization changes some input spellings; rare terms can fragment. | Optional comparison candidate, not byte-level BPE. |
| Unigram language model | Competing segmentations can be scored; often handles ambiguous subword boundaries and rare terms flexibly. | More complex probabilistic segmentation; needs corpus-specific comparison and consistent inference implementation. | Trained and measured alongside BPE by the experiment runner. |
| WordPiece | Familiar, deterministic greedy subword segmentation; explicit continuation pieces. | Word boundary and normalization choices affect names and multilingual text; may have more unknowns or weaker compression on this corpus. | Trained and measured as a comparison candidate using Hugging Face Tokenizers. |

Byte-level BPE is the default because it matches the requested tokenizer design while preserving the existing model-facing API and special-token IDs. The previously available SentencePiece BPE, Unigram, and WordPiece experiments remain available for explicit comparisons. Do not treat the default as evidence that it is the best tokenizer. Compare results on a sufficiently large, approved corpus before selecting a release artifact.

## Train and compare

Install the tokenizer extra, then train against the output of the governed corpus workflow:

```powershell
python -m pip install -e ".[tokenizer]"
python train_tokenizer.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --output data/tokenizers/pamha-core-corpus-v1
```

The default [experiment config](../configs/tokenizer-training.json) trains byte-level BPE at 16k, 32k, and 48k requested vocabulary sizes and selects the 32k experiment for inspection. This is an experiment setting, not a production selection. Override the grid to compare the legacy algorithms when needed:

```powershell
python train_tokenizer.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --output data/tokenizers/experiment-v2 --algorithms bytelevel_bpe bpe unigram wordpiece --vocab-sizes 16000 32000 48000 --selected-algorithm bytelevel_bpe --selected-vocab-size 32000
```

The default experiment also samples the approved train records toward the configured 40/20/25/10/5 category targets. Every source must have a reviewed `tokenizer_category` in the source registry. Sampling is deterministic, uses a fixed Unicode word-and-punctuation reference counter, does not duplicate records, caps each source's contribution, and records achieved proportions and deviations. It fails instead of silently training when a category is absent, source caps prevent the target, or the configured deviation tolerance is missed. Documents remain intact; actual category ratios can therefore differ slightly from targets. The full prepared train-split hash and the sampled-record identity hash are both recorded.

To supply the specialist benchmark, pass a JSON file with at least 5,000 unique terms, `terms_sha256`, `term_count`, and a `source` object containing exact source name, URL, version, licence, approved review status, reviewer, evidence reference, and evidence SHA-256:

```powershell
python train_tokenizer.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --output data/tokenizers/experiment-v3 --specialist-benchmark data/benchmarks/approved-mesh-terms.json
```

The loader rejects a missing/invalid checksum, duplicate or undersized term list, or non-approved benchmark source. Without that asset, experiments use only the small built-in probes and the report explicitly marks the 5,000-term criterion outstanding. Recording approval fields is not a substitute for actually validating the source release and evidence.

The command refuses an existing output path. `selected/` is the independently stored artifact for model training; `candidates/<algorithm>-vocab-<size>/` contains each candidate. The top-level `evaluation_report.json` contains the complete comparison. Each candidate contains:

- `tokenizer.json`: PAMHA-Core loader metadata, special IDs, algorithm, dataset identity/version, training-split hash, and tokenizer version.
- `tokenizer.model` and `tokenizer.vocab` for SentencePiece BPE/Unigram; `tokenizer.model.json` and `vocab.txt` for byte-level BPE and WordPiece.
- `token_to_id.json`, `tokenizer_config.json`, `training.log`, `evaluation.json`, and an integrity-checked `artifact.json`.

The tokenizer version is derived from the serialized model and vocabulary/config assets. Fitting reads only the verified train split; evaluation reads only the verified validation split, and neither split is mixed with the locked test set. Both split hashes and the dataset identity are recorded. Rerunning with changed corpus, tokenizer configuration, or versioned corpus output yields a separately identified artifact.

## Evaluation

Each candidate report measures:

- UTF-8 bytes per content token (higher means better byte compression for the same text; BOS/EOS excluded from the denominator).
- Average encoded tokens per document.
- UNK frequency across all encoded IDs.
- Single-process encode documents/second and tokens/second; these are hardware-dependent.
- Exact round-trip rate against original text for byte-level BPE, or NFKC-normalized text for legacy normalized candidates, and mean character similarity.
- Coverage of a small fixed English/scientific/mental-health/Unicode probe list. This is not the required verified 5,000-term specialist benchmark; benchmark qualification remains outstanding.
- Grouped metrics for each language and tokenizer-category represented in the validation split. Missing source categories are not inferred from text.

These are engineering indicators, not a complete measure of tokenizer quality. Inspect specialist terms, Unicode/name behavior, and corpus-specific unknowns alongside the aggregate metrics. Compare vocabulary sizes using the same corpus and text probes; larger vocabularies are not assumed to be better. The exploratory FLEURS results use in-sample evaluation and must not be interpreted as generalization results or as sufficient evidence for selecting PAMHA-Core's tokenizer.

## Special tokens and APIs

All implementations reserve the same IDs:

| ID | Byte-level BPE / SentencePiece token | WordPiece token | Purpose |
|---:|---|---|---|
| 0 | `<pad>` | `[PAD]` | Batch padding |
| 1 | `<s>` | `[BOS]` | Beginning of sequence |
| 2 | `</s>` | `[EOS]` | End of sequence |
| 3 | `<unk>` | `[UNK]` | Unknown input |

`load_tokenizer(path)` loads an artifact without a model checkpoint. `encode(text, add_bos=True, add_eos=True)` and `decode(ids)` preserve this convention. Byte-level BPE uses a reversible byte alphabet and no text normalization; other algorithms retain their recorded normalization behavior. Existing byte-tokenizer utilities remain for infrastructure tests and legacy artifacts; they are not a substitute for the trained tokenizer.

To train a model with the standalone tokenizer, use the same verified corpus version and pass the selected artifact:

```powershell
python train.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --tokenizer-dir data/tokenizers/pamha-core-corpus-v1/selected --config configs/default.json --output checkpoints/pamha-core-run
```

Training verifies that the tokenizer's dataset identity and training-split checksum exactly match the corpus. Model vocabulary size is set from the loaded tokenizer, then the configured 500M minimum is enforced before model construction; an actual vocabulary too small to meet the floor causes training to stop explicitly. Tokenizer assets and metadata are copied into the training run for inference compatibility. The inference registry loader supports SentencePiece BPE/Unigram and WordPiece artifacts and verifies the declared special IDs and checksums.

## Validation and release boundary

Synthetic tests cover round-trip behavior and artifact loading, but do not constitute training data or produce a release tokenizer. A trained tokenizer must not be marked production-ready until an eligible approved dataset version, requested corpus composition, 5,000-term benchmark, disjoint validation metrics, and independent artifact verification are available and reviewed. See the [foundation tokenizer audit](foundation-tokenizer-audit.md) for current acquisition and corpus gaps.
