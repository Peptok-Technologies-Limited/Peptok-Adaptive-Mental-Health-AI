# PAMHA Compute and Scalability

## Scope and current boundary

This hardening makes the existing single-machine trainer more resource-aware.
It does not add Distributed Data Parallel (DDP), FSDP, DeepSpeed, multi-node
execution, cloud orchestration, or inference-service changes. The default
foundation configuration remains the existing 500M-parameter baseline.

The code detects CUDA when available and otherwise selects CPU. A CPU run is
useful for tests and small experiments; it is not a practical substitute for
full-scale foundation pretraining.

## Hardware guidance

| Use | Guidance |
| --- | --- |
| Development and CI | CPU-only is supported. Use synthetic data and an explicit small test model. |
| Single-GPU qualification | Target one CUDA GPU with at least 16 GB VRAM, only when the exact model/context/microbatch fit. This is a minimum test target, not a guarantee that every 500M configuration fits. |
| Preferred single-GPU training | 24 GB VRAM or more provides additional room for activations, workspaces, and allocator overhead. Benchmark the actual configuration before reserving hardware. |
| Larger systems | Larger single GPUs remain configurable. The trainer remains single-process and does not use multi-GPU scaling. |

For FP32 AdamW, weights, gradients, and two optimizer moments need roughly
16 bytes per parameter before activations and temporary workspaces. A 500M
model therefore has an approximate 8 GB state floor, not an 8 GB fit estimate.
Mixed-precision autocast does not reduce the FP32 parameter, gradient, and
optimizer-state footprint in the current trainer.

No CUDA device was available for this change's validation. The figures below
must not be treated as GPU performance results.

## Context and attention qualification

The current 512-token default is retained for compatibility and as the
500M-parameter research baseline; it is not the long-term context target.
First qualify 2,048–4,096 tokens with representative long narratives and
research documents, measuring peak VRAM, throughput, data utilization,
checkpoint/recovery behavior, and held-out quality. Evaluate 8,192 or more
only after those measurements justify the added cost. Longer learned
positional embeddings change the exact model parameter count, so recalculate
and validate the count against the approved model-size policy for each
qualified configuration.

The model uses PyTorch scaled-dot-product attention (SDPA). Investigate
FlashAttention or another compatible efficient backend without changing the
decoder architecture. Confirm which kernel the target PyTorch/CUDA build
actually selects and benchmark it at the intended sequence lengths; no
FlashAttention performance or compatibility is currently claimed.

Keep the initial program focused on the 500M dense decoder baseline. Defer
mixture-of-experts, complex multimodal processing, and distributed training
until that baseline is trained, reproducible, and evaluated.

## Configuration controls

All settings are in the versioned training JSON consumed by
[`train.py`](../../train.py); they can be changed without source edits.
Existing `batch_size`, `accumulation`, model `context_length`, `save_every`,
`precision`, and precision selection remain available. Additional settings:

| Setting | Default | Behavior |
| --- | --- | --- |
| `precision_fallback` | `"fp32"` | If requested FP16/BF16 is unsupported on the selected device, run FP32 and record the effective precision. `"error"` preserves fail-fast behavior. |
| `dataloader_workers` | `0` | Keeps current in-process sampling by default. A positive value enables worker-based loading with deterministic, resumable window indices. |
| `pin_memory` | `null` | `null` enables pinned host batches on CUDA and disables them on CPU; explicit `true`/`false` overrides the choice. |
| `prefetch_factor` | `2` | Number of batches prefetched per worker; used only when workers are enabled. |
| `activation_checkpointing` | `false` | Recomputes Transformer blocks during backward to trade additional compute for lower activation memory. Does not alter model weights or checkpoint format. |
| `oom_retries` | `2` | On a CUDA OOM during gradient accumulation, retries the same effective batch with smaller microbatches and correspondingly higher accumulation. If exhausted, writes a recovery checkpoint when safe and stops with guidance. |
| `checkpoint_retention` | `3` | Maximum periodic snapshots retained. `null` keeps all periodic snapshots; latest, best, and final roles remain separately managed. |
| `model_size_policy` | `{"minimum_trainable_parameters": 1, "maximum_trainable_parameters": null}` | Inclusive configurable bounds checked after actual tokenizer vocabulary handoff. Candidate size still requires an approved qualification policy; parameter count alone does not qualify a model. |

`configs/model-debug.json` is a synthetic-only small configuration used by the
benchmark harness. It is not a production or foundation-model profile.

`benchmark_model_profiles.py` accepts multiple model configs and writes a
machine-readable comparison with training and forward-pass inference
throughput, CUDA peak memory, configuration hashes, hardware/software
metadata, and benchmark conditions. Supply the approved token budget and
current accelerator quote to estimate direct cost; supply one
`EvaluationRun` per profile and an authorized acceptance policy to evaluate
task-quality and pass/fail thresholds. Missing policy values or evaluation
evidence leave every profile unqualified. Synthetic measurements are never
qualification evidence.

Example target-GPU benchmark:

```powershell
python benchmark_model_profiles.py `
  --config configs/default.json `
  --config configs/model-600m.json `
  --config configs/model-750m.json `
  --device cuda --precision bf16 --warmup-steps 3 --steps 10 --repeats 3 `
  --acceptance-policy configs/training/model-size-acceptance.pending.json `
  --output artifacts/model-size-comparison.json
```

Use `benchmark_training.py` with the small debug profile for CPU mechanics
tests. Neither script establishes task quality or full-run capacity from
synthetic data. The local environment available for the current model-size
policy change has PyTorch CPU-only; the target-GPU example has not been run.

## Resource and recovery behavior

- The run manifest captures host/CPU, PyTorch/CUDA, GPU name/capability,
  available and total GPU memory, BF16 support, model-state floor estimate,
  requested/effective precision, batch/accumulation, worker/pinning/prefetch
  settings, checkpoint retention, and activation checkpointing.
- Training and validation records include step duration, steps/s, tokens/s,
  current and peak CUDA allocated/reserved memory, and process peak RSS.
- Gradient accumulation keeps the configured effective batch while CUDA OOM
  retries lower the GPU microbatch. The selected microbatch and retry events
  are written to run history and the run manifest.
- Validation can retry at smaller batches while evaluating the same total
  number of examples.
- OOM during an optimizer update is surfaced separately because partially
  updated optimizer state cannot safely be checkpointed. Resume from the last
  verified saved checkpoint; do not treat in-memory state as recoverable.
- Other failures (including an OOM before the first safe training checkpoint)
  are not hidden by CPU fallback. Adjust configuration and restart explicitly.
- Checkpoint format and public import paths are unchanged. Existing default
  resource settings are omitted from the run identity so legacy default
  checkpoints remain resumable; non-default resource settings are part of the
  identity and must match when resuming.

## Measurements from this change

The comparison below uses the same synthetic CPU-only workload for the
pre-hardening loop and the resource-aware loop. It is an engineering smoke
benchmark on a small model, not an estimate of 500M-model performance.

| Measurement | Baseline loop | Hardened default loop |
| --- | ---: | ---: |
| Hardware | Windows 11; Intel Family 6 Model 140; 8 logical CPUs; PyTorch 2.15.0+cpu; no CUDA | Same |
| Model | 469,504 parameters; 64-token context | Same |
| Batch | microbatch 2; accumulation 2; effective batch 4 | Same |
| Benchmark | 5 warmup + 50 measured steps, repeated 3 times; synthetic data; 4 PyTorch CPU threads | Same |
| Median throughput | 39.91 steps/s; 10,217 tokens/s | 41.12 steps/s; 10,526 tokens/s |

The median was 3.0% higher for the hardened path, but the per-run token
throughput ranges overlapped substantially (8,218–11,512 vs.
9,286–11,732 tokens/s). This is not a statistically established
improvement. CPU thread count, system load, PyTorch build, model, and batch
shape affect results. No CUDA memory, mixed-precision, or 500M-model
performance improvement is claimed.

## Validation and remaining limits

CPU tests cover deterministic sampler continuation, worker loading, gradient
accumulation, activation-checkpoint gradients, fallback precision selection,
checkpoint retention, and synthetic baseline/hardened benchmarking. CUDA
smoke coverage is conditional on a CUDA-enabled environment; no GPU was
available here.

The pipeline still tokenizes and holds prepared splits in host memory. Workers
can increase host RAM use, and there is no streaming/sharded corpus reader.
The optimizer state is FP32, there is no distributed training, and performance
at 16/24 GB VRAM remains to be measured with the target CUDA/PyTorch stack and
approved corpus. OOM retries cannot guarantee the selected model profile fits
on a 16 GB device.
