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
The model vocabulary size is set to the loaded tokenizer's vocabulary, then
the default training configuration enforces at least 500,000,000 trainable
parameters before constructing the model. The constructed trainable parameter
count is also checked against the validated configuration before optimization.
A tokenizer whose actual vocabulary
would put the count below the floor is rejected explicitly. A separately
trained tokenizer must match the verified corpus identity and train split
checksum. When the bundled tokenizer is used, training copies its files
and the exact prepared-dataset manifest into the run output; tokenizer
validation checks those copies against the dataset's recorded checksums.
Separately trained tokenizers continue to require their own verified
`artifact.json`. The unseen evaluator records the separate artifact hash as
`null` for a prepared-dataset tokenizer; its tokenizer files remain bound to
the prepared manifest. CUDA mixed precision is explicit: `fp16`/`bf16` require CUDA,
and bf16 additionally requires device support. CPU training uses fp32. For
limited memory, lower microbatch size and compensate with gradient
accumulation; use supported mixed precision where validated. Do not reduce the
model below 500M to fit hardware. If the required dimensions do not fit,
defer training until suitable hardware or a separately tested
activation-checkpointing/distributed implementation is available.

## Monitoring and outputs

The output directory must be empty for a new run. An existing run is never
silently overwritten. Outputs include:

- `run_manifest.json`: resolved model/training config, source dataset version
  and identity, configured and constructed trainable parameter counts,
  tokenizer metadata, eligible-window counts, source revision/dirty-state
  provenance, software and host/device/kernel details, planned and consumed
  token budgets, preparation/input document and window throughput, latest
  checkpoint measurements, recovery history, and explicit
  `test_split_used: false`.
- `training_history.jsonl`: structured training and validation events with
  losses, validation perplexity, learning rate, gradient norm, tokens processed,
  elapsed duration, tokens per second, peak process RSS, and peak
  allocated/reserved CUDA memory when available. Validation events expose the
  actual validation steps for cadence measurement. Non-finite loss, gradient,
  or gradient norm stops training with an explicit error.
- `validation_report.json`: latest validation result and whether it is the
  final optimizer step; validation perplexity is `exp(validation_loss)`.
- `checkpoint.pt`: atomically replaced latest resume checkpoint. Format v3
  stores model/config, optimizer, learning-rate scheduler, precision scaler,
  step, epoch, tokens, RNG state, tokenizer identity and file hashes, dataset
  version, full training configuration, run identity, and software versions.
- `checkpoint.pt.sha256`: SHA-256 integrity sidecar for accidental corruption
  detection.
- `checkpoint.pt.sig`: HMAC-SHA256 authentication signature bound to the
  configured signing-key ID. Format-v3 checkpoints are not loaded unless both
  the checksum and signature verify.
- `checkpoint_index.json`: role references for latest, best validation,
  periodic, and final checkpoints. The final role points at latest rather than
  making another full-size copy. Periodic and best snapshots use same-volume
  hard links where available, with a copy fallback; snapshot signatures are
  preserved alongside checksums.
- `periodic/checkpoint-step-*.pt`: interval snapshots, each with a matching
  checksum and signature sidecars.
- `checkpoint-best.pt`: best observed validation-loss snapshot, checksum, and
  signature.
- `checkpoint_history.jsonl`: each latest-checkpoint step and path, save
  duration, file size, and available memory measurements.
- `recovery_history.jsonl`: durable run-start/resume events, including the
  checkpoint step and consumed-token count at the start of each attempt.
- Copies of the verified dataset manifest and tokenizer assets used.

The inference loader reconstructs the model from the recorded architecture,
verifies the format-v3 checkpoint checksum and HMAC signature, tokenizer vocabulary/special-token IDs, and
the saved tokenizer asset hashes before returning the model and tokenizer. It
can load `"latest"`, `"best"`, `"final"`, or a selected `"periodic"` step:

```python
from pathlib import Path
from pamha_core.training import load_model_for_inference

model, tokenizer = load_model_for_inference(
    Path("checkpoints/pamha-core-run"),
    device="cpu",
    checkpoint_role="best",
)
```

Before training, checkpoint saving requires `PAMHA_CHECKPOINT_SIGNING_KEY_ID`
and `PAMHA_CHECKPOINT_SIGNING_KEY`. Generate a unique random 32-byte key,
URL-safe-base64 encode it, and inject it from an external secret store into
both the training and authorized checkpoint-verification environments. Keep
the raw key out of source control, command histories, logs, manifests, and
training artifacts. This checkpoint key is separate from the dataset
manifest-signing key. Protect the external key and checkpoint storage with
independent access controls; HMAC does not protect against a process or
operator that can read the signing key. Do not put the key in `.env` files,
CLI arguments, or shell profiles. Keep the same key ID and key material
available for every checkpoint that may need verification; this implementation
does not support a multi-key verification ring, so rotate only after artifacts
signed by the previous key are retired or separately re-signed.

Legacy format-v1 and format-v2 checkpoints remain readable with PyTorch's
restricted weights-only loader, but do not have the format-v3 authenticated
integrity guarantee. Treat them as trusted only after out-of-band provenance
verification; re-save trusted resumable runs in format v3 before production use.

These run records are instrumentation, not hardware qualification. No target
GPU benchmark has established end-to-end input throughput, validation cadence,
checkpoint storage performance, or capacity/cost for the approved 500M
configuration. Do not start production training until an eligible corpus and
approved isolated target environment are available and those measurements have
been recorded.

Validation uses reproducibly sampled windows from the validation partition and
does not update gradients. It runs initially and at `validation_every` steps
(defaulting to `log_every`), including the final step. The test partition is
reserved for a separately invoked final evaluation and is not included in the
training run.

Resume requires the original run manifest, a valid checkpoint checksum and
format-v3 signature, and exact matching configuration/dataset/tokenizer
identity. It first verifies the latest checkpoint; if it is missing or invalid,
the trainer tries retained periodic checkpoints from newest to oldest, then
the best and final roles. A fallback is accepted only when its signature,
checksum, index step, format, and run identity validate. The accepted snapshot
is copied back to `checkpoint.pt` and the latest index role is repaired before
training continues. If no candidate validates, resume fails explicitly rather
than starting over. Optimizer, scheduler, precision scaler, RNG, token count,
epoch, best validation loss, and elapsed time are restored; changing the run
identity or scheduler configuration is rejected. Checkpoints can move between
compatible CPU/CUDA environments, subject to PyTorch/model-format compatibility
and available memory. CUDA kernels may still have device/backend-specific
nondeterminism, so seed control is not a guarantee of bitwise equivalence
across hardware and software versions.

## Interpretation and limitations

Decreasing training loss only indicates optimization against the selected
next-token objective; it does not establish language understanding, reliable
mental-health knowledge, clinical validity, safety, or production readiness.
Training quality depends on approved corpus size, quality, rights, privacy,
composition, deduplication, and independent evaluation. Tokenizer and model
capacity, hardware memory, and runtime should be measured on the intended
environment before a substantial run.
