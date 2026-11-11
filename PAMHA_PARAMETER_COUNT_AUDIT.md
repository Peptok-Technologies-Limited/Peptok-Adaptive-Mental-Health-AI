# PAMHA Exact Model Parameter Count Audit

## Current configured profiles

The configured PAMHA default now has **exactly 500,000,000 trainable
parameters**. The `model-small.json` initialization profile has **exactly
601,436,160 trainable parameters**, as requested. The second profile is
shorter-context, not smaller in parameter count.

Counts were verified against `sum(parameter.numel() for parameter in
PAMHACore(config).parameters())` using the repository's selected PyTorch
2.15.0+cpu interpreter and PyTorch's meta device. All parameters have
`requires_grad=True`; the tied input/output embedding is counted once.
Targeted model-profile, architecture, and precision tests passed. No model
weights for either full-size profile were allocated on CPU/GPU, no PAMHA
foundation training was started, and no full-size checkpoint was created.

| Profile | Config file | Vocabulary | Context | Width | Layers | Heads | FFN width | Trainable parameters |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Default training / `ModelConfig()` default | `configs/default.json` | 21,255 | 512 | 1,280 | 24 | 20 | 5,120 | **500,000,000** |
| Small initialization profile | `configs/model-small.json` | 24,041 | 128 | 1,280 | 29 | 20 | 5,120 | **601,436,160** |

Both use learned positional embeddings, LayerNorm, GELU, standard causal
multi-head attention, two biased feed-forward linear layers per block, and
tied embeddings. These choices match the current `PAMHACore` implementation.

## Exact parameter calculation

For vocabulary `V`, context `C`, hidden width `d`, feed-forward width `f`, and
layer count `L`, the current implementation's LayerNorm profile has:

`P = V*d + C*d + L*(4*d*d + 2*d*f + f + 5*d) + 2*d`

The terms account for the tied token/output matrix once, learned position
embeddings, bias-free fused QKV and attention output projections, two
feed-forward projections and their biases, two LayerNorms per block, and the
final LayerNorm.

| Component | Default profile | Small initialization profile |
|---|---:|---:|
| Token embedding (also tied LM head) | 27,206,400 | 30,772,480 |
| Learned positional embedding | 655,360 | 163,840 |
| Transformer blocks | 472,135,680 (24 × 19,672,320) | 570,497,280 (29 × 19,672,320) |
| Final LayerNorm | 2,560 | 2,560 |
| **Total unique trainable parameters** | **500,000,000** | **601,436,160** |

Attention head count changes the reshape and attention computation, not the
number of projection parameters at a fixed width. Dropout, activations, and
causal masking add no trainable parameters.

## Tokenizer handoff and enforcement

The model's configured default vocabulary is 21,255, and
`configs/tokenizer-training.json` selects that requested vocabulary.
SentencePiece or WordPiece may produce a different actual vocabulary size.
Training replaces the configured vocabulary with the actual tokenizer size,
then checks `minimum_trainable_parameters` before constructing or optimizing
the model. If the resulting count is below 500,000,000, training stops with an
explicit `ValueError`; the model is never silently trained below the floor.
If the actual vocabulary is larger, the model count increases by 1,280
parameters per additional token and remains compliant.

The model-count calculation is available as
`ModelConfig.trainable_parameter_count`. Every `TrainingConfig` defaults to a
500,000,000 minimum and rejects a lower configured minimum. After tokenizer
handoff, training checks the actual model count before model construction.

## Storage floor (theoretical)

Raw weight storage is parameter count multiplied by bytes per element.
Estimated FP32 AdamW state uses 16 bytes/parameter for weights, gradients,
and two optimizer moments. These exclude activations, temporary buffers,
allocator overhead, CUDA context, and serialization metadata; they are not
measured VRAM peaks.

| Profile | FP32 weights | BF16/FP16 weights | FP32 AdamW state floor |
|---|---:|---:|---:|
| Default (500,000,000) | 2.00 GB | 1.00 GB | 8.00 GB (7.45 GiB) |
| Small (601,436,160) | 2.406 GB | 1.203 GB | 9.623 GB (8.96 GiB) |

## Historical baseline

Before these configuration changes, `configs/default.json` described a
13,808,640-parameter model and `configs/model-small.json` described a
1,436,160-parameter model. Those counts are historical only; neither
configuration remains the current committed profile.

## Verification

Focused verification constructs both configured model shapes on PyTorch's
meta device and sums the actual unique model parameters. Run the tests with:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_model_profiles.py tests\test_model_architecture.py tests\test_precision.py -q
```

This verifies configuration/model parameter counts and existing small-model
architecture behavior; it does not allocate full model weights or measure
training throughput, GPU memory, or model quality.
