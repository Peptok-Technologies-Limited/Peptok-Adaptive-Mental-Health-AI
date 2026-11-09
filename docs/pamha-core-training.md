# PAMHA-Core causal language-model training

## Status and data boundary

`train.py` trains the randomly initialized PAMHA-Core decoder Transformer using
shifted next-token labels and a verified prepared dataset. It uses only the
train and validation text splits. The prepared manifest is verified before
training, and an independently trained tokenizer can be bound to the exact
dataset identity and training-split hash.

There is currently no approved prepared corpus in this checkout. Consequently,
the pipeline can be tested end to end using synthetic fixtures, but a real
PAMHA-Core training run, production checkpoint, or model capability is not
claimed. Synthetic fixtures are not a substitute for approved training data.
See [corpus acquisition and governance](corpus-acquisition-governance.md).

## Dataset and causal objective

Corpus preparation splits whole source documents into train, validation, and
test partitions before training. The trainer verifies the versioned manifest,
then reads only `train.jsonl` and `validation.jsonl`; it never opens test text.
Each JSONL record retains a document boundary. The tokenizer encodes each
document separately with BOS/EOS. Windows are sampled only within an individual
document, so neither inputs nor shifted targets cross document boundaries.
Documents with no more than `context_length` encoded tokens are excluded from
window sampling and counted in `run_manifest.json`.

For each sampled token window, targets are shifted by one token:

```text
input:  [BOS, t1, t2, ...]
target: [t1,  t2, t3, ...]
```

The model's causal attention prevents access to future positions. Cross-entropy
is computed over the matching shifted target at every position. Gradient
accumulation averages the microbatch losses before each optimizer update.
Training windows are sampled with replacement; an epoch is reported as the
number of optimizer steps corresponding to one nominal pass over the eligible
windows (`ceil(window_count / (batch_size * accumulation))`), not a guarantee
that every window was visited exactly once.

## Configuration and hardware

The default [training config](../configs/default.json) supports optimizer
steps, batch size, gradient accumulation, learning rate, warmup, cosine or
constant scheduling, weight decay, gradient clipping, validation/logging and
checkpoint frequencies, seed, precision, and context length. Use either
`steps` or `epochs`, not both. For epoch-driven training set `"steps": null`
and provide a positive `"epochs"` value. `--steps` or `--epochs` can override
the selected goal from the CLI.

```powershell
python train.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --tokenizer-dir data/tokenizers/approved-run/selected --config configs/default.json --output checkpoints/pamha-core-run --cpu
python train.py --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION --tokenizer-dir data/tokenizers/approved-run/selected --config configs/default.json --output checkpoints/pamha-core-run --epochs 3 --resume --cpu
```

Omit `--tokenizer-dir` only to use the tokenizer bundled in the prepared corpus.
The model vocabulary size is set to the loaded tokenizer's vocabulary, and a
separately trained tokenizer must match the verified corpus identity and train
split checksum. CUDA mixed precision is explicit: `fp16`/`bf16` require CUDA,
and bf16 additionally requires device support. CPU training uses fp32. Lower
batch size, context length, or model width for limited memory; gradient
accumulation increases effective batch size without requiring the full batch
in memory at once.

## Monitoring and outputs

The output directory must be empty for a new run. An existing run is never
silently overwritten. Outputs include:

- `run_manifest.json`: resolved model/training config, source dataset version
  and identity, tokenizer metadata, eligible-window counts, and explicit
  `test_split_used: false`.
- `training_history.jsonl`: structured training and validation events with
  losses, validation perplexity, learning rate, gradient norm, tokens processed,
  elapsed duration, and peak CUDA memory when available.
- `validation_report.json`: latest validation result and whether it is the
  final optimizer step; validation perplexity is `exp(validation_loss)`.
- `checkpoint.pt`: atomically replaced resume checkpoint containing model,
  optimizer, scaler, global RNG state, step, and cumulative token/time counters.
- `checkpoint_history.jsonl`: each checkpoint step and path.
- Copies of the verified dataset manifest and tokenizer assets used.

Validation uses reproducibly sampled windows from the validation partition and
does not update gradients. It runs initially and at `validation_every` steps
(defaulting to `log_every`), including the final step. The test partition is
reserved for a separately invoked final evaluation and is not included in the
training run.

Resume requires the original run manifest, checkpoint, and exact matching
configuration/dataset/tokenizer identity. Optimizer, precision scaler, RNG,
token count, and elapsed-time state are restored; changing the run identity is
rejected rather than silently starting over. CUDA kernels may still have
device/backend-specific nondeterminism, so seed control is not a guarantee of
bitwise equivalence across hardware and software versions.

## Interpretation and limitations

Decreasing training loss only indicates optimization against the selected
next-token objective; it does not establish language understanding, reliable
mental-health knowledge, clinical validity, safety, or production readiness.
Training quality depends on approved corpus size, quality, rights, privacy,
composition, deduplication, and independent evaluation. Tokenizer and model
capacity, hardware memory, and runtime should be measured on the intended
environment before a substantial run.
