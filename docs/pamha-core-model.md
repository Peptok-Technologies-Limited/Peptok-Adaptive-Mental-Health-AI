# PAMHA-Core randomly initialized decoder model

## Status

The repository implements a configurable decoder-only Transformer and a
reproducible random-initialization command. Its weights are an untrained
initialization, not a language model with useful language or mental-health
capability. Training remains blocked until a verified, approved corpus is
available; see [corpus acquisition and governance](corpus-acquisition-governance.md).

The committed default training configuration has exactly **500,000,000
trainable parameters**. The `model-small.json` initialization profile has
**601,436,160** parameters and a shorter context; it is not small by parameter
count. These are candidate profiles, not a universal model-size minimum.
`TrainingConfig.model_size_policy` validates configured bounds after
substituting the tokenizer's actual vocabulary size. The default policy has no
500M floor; the hardware-qualification profile opts into that minimum
explicitly.

## Architecture

`PAMHACore` uses learned token embeddings; an optional learned positional
embedding or rotary positional encoding; pre-normalized residual decoder
blocks; causal multi-head self-attention using PyTorch scaled-dot-product
attention; a two-layer feed-forward network; final normalization; and a
vocabulary projection tied to the token embedding weights. The causal mask is
applied by the attention kernel (`is_causal=True`), so each position can attend
only to itself and earlier positions.

Configurable options in `ModelConfig`:

| Setting | Supported values | Default |
|---|---|---|
| Vocabulary, context, width, layers, heads | Positive integers | 21,255 / 512 / 1,280 / 24 / 20 |
| Feed-forward dimension | Positive integer; omitted means `4 * width` | `4 * width` |
| Activation | `gelu`, `relu`, `silu` | `gelu` |
| Normalization | `layernorm`, `rmsnorm` | `layernorm` |
| Positional encoding | `learned`, `rotary` | `learned` |
| Dropout | `0 <= p < 1` | `0.1` |

Rotary encoding requires an even head dimension. Newly initialized models can
use the [model config](../configs/model-small.json) with 24,041 vocabulary
entries, 128 context tokens, width 1,280, 29 layers, 20 heads, and a 5,120-unit
feed-forward network.

## Random initialization and reproducibility

The model constructor explicitly resets all distinct trainable parameters:
matrix and embedding weights use zero-mean normal initialization (`std=0.02`),
attention and feed-forward residual output projections use a depth-scaled
standard deviation, normalization scales use normal initialization around one,
and biases are zero. The token embedding and language-model output projection
are a single shared parameter. No pretrained tokenizer, embedding, checkpoint,
or model parameters are loaded by this initialization path.

Use the command below to create a fresh, standalone initialization artifact:

```powershell
python initialize_model.py --config configs/model-small.json --output checkpoints/pamha-core-random-small --seed 42 --device cpu
```

The output directory must not already exist. It contains:

- `model.pt`: PyTorch state dict only (load with `weights_only=True`).
- `model_config.json`: complete architecture configuration.
- `initialization_report.json`: seed, parameter count, storage estimate,
  configuration, and checks for finite/random-varying weights and tied
  embeddings.

The seed is applied inside a forked PyTorch RNG context so creating an
initialization does not change the caller's CPU random stream. The report's
checks validate parameter properties and initialization metadata; they cannot
prove the history of an arbitrary externally supplied file. The initialization
command itself starts from a newly constructed model and never accepts a
checkpoint as input.

## Parameter and memory estimate

The [default training config](../configs/default.json) has exactly
**500,000,000** trainable parameters. Its FP32 weights require 2,000,000,000
bytes and the basic 16-byte/parameter FP32 AdamW state floor is 8,000,000,000
bytes, excluding activations and runtime overhead.

The shorter-context small profile has **601,436,160** trainable parameters.
Its FP32 weights require 2,405,744,640 bytes and the same theoretical FP32
AdamW state floor is 9,622,978,560 bytes. These are storage arithmetic, not
measured VRAM peaks. Actual training memory depends on sequence length, batch
size, precision, hardware, and implementation. Rotary attention uses
PyTorch's scaled-dot-product kernel; available memory-efficient kernels vary
by device.

The checked-in [sample parameter report](examples/model-initialization-report-small.json)
is marked historical and describes the retired pre-500M profile; it is not
the current `model-small.json` configuration. Running the command above
produces a report with the actual selected profile and seed.

Choose batch size and precision for the available hardware and measure peak
memory before any run. Select parameter bounds only through the approved
model-size policy. Parameter counts do not estimate the amount or legality of
training data required.

## Validation and limitations

Automated tests cover configuration validation, learned and rotary position
handling, LayerNorm and RMSNorm, forward shape/loss, gradients, CPU execution,
context limits, seeded reproducibility, tied weights, random parameter checks,
state-dict save/load, and causal isolation (changing a later token leaves
earlier-position logits unchanged).

This is a compact reference Transformer, not a claim of state-of-the-art
architecture or clinical validity. It has no trained representations, no
demonstrated mental-health reasoning, and no production readiness claim. Model
quality must be established through governed corpus training and appropriate
evaluation after approved data becomes available.
