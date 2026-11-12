# PAMHA from-scratch model architecture

**Status:** Research recommendation, not an approved production specification
**Decision constraint:** Every PAMHA model parameter and the PAMHA tokenizer are to be trained within the PAMHA project. No pretrained model weights, embeddings, or tokenizer are an initialization source.

## Executive recommendation

Keep the repository's decoder-only, causal Transformer as the first architecture family. The firm minimum for every proposed pretraining model is **500 million trainable parameters**. The committed `configs/default.json` now configures exactly 500,000,000 trainable parameters; `configs/model-small.json` configures 601,436,160. The previous 13.8M default is historical only. Do not reduce the minimum to fit hardware or available data; if 500M+ cannot be supported, pause until the required resources exist.

PAMHA's objective is a proprietary language model whose foundational knowledge and learned representations are deliberately developed for mental-health understanding alongside broad language capability. That orientation must be present in the approved foundation data mixture and evaluated before later domain adaptation; it is not established by conversational fine-tuning. The configured 500M default and the 600M/750M comparison candidates are specified in [`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md). They use the existing model implementation, not new architecture components. They remain unqualified until the actual tokenizer vocabulary, approved broad-language and mental-health knowledge corpora, and GPU measurements are verified. A 500M parameter count does not guarantee foundation-model quality.

## What exists in the repository

`src/pamha_core/model/transformer/` implements a decoder-only Transformer with:

- token embeddings and tied input/output embeddings;
- learned position embeddings or rotary position encoding;
- pre-normalized residual blocks;
- causal multi-head self-attention using PyTorch scaled-dot-product attention;
- a two-linear-layer feed-forward network;
- LayerNorm or RMSNorm, GELU/ReLU/SiLU, dropout, and explicit random initialization.

`src/pamha_core/configs/__init__.py` defines a configurable model and exact unique trainable-parameter count. `configs/default.json` is exactly 500M; `configs/model-small.json` is exactly 601,436,160 with a shorter context. Both configurations are random initialization profiles; no model in the checkout is trained or validated for mental-health use.

The current default context is 512 tokens. Treat the 500M model as the initial
research baseline and qualify 2,048–4,096-token contexts as the first long
context target against representative document lengths, quality and measured
GPU memory/throughput. Evaluate 8,192 or longer only in a later stage when
data and hardware justify it. The model uses PyTorch SDPA; investigate
FlashAttention or another efficient backend without changing the model
architecture, and benchmark the backend actually selected on target hardware.
Do not introduce MoE, complex multimodal processing, or distributed training
before a successful measured baseline.

The current model is a useful reference implementation, but before substantive pretraining it needs:

1. **A versioned architecture contract.** Freeze serialized config semantics and add explicit architecture/version migration tests.
2. **Rotary implementation review.** Independently test numerical behavior, odd/even dimensions, mixed precision, and context extrapolation. Do not assume simply increasing context is valid.
3. **Memory-aware training.** Measure the existing activation-checkpointing control, fused optimizer support where appropriate, and efficient input-pipeline behavior. Current resource options improve the single-machine path but do not yet establish 500M+ throughput or fit.
4. **Long-run optimization.** Add reproducible benchmark runs, model/optimizer throughput measurements, scheduler and data-sampling comparisons, and tests for data-loader determinism.
5. **Inference efficiency.** The current forward pass has no KV-cache contract, and the attention implementation is full multi-head attention rather than grouped-query attention. Implement and measure cache-aware generation, request-scoped random generators, and bounded batching before serving larger checkpoints.
6. **A gated architecture expansion.** Current feed-forward blocks are not SwiGLU and attention is not GQA. Add these only behind a new architecture version, with numerical and checkpoint compatibility tests.

## Proposed architecture choices

The exact 500M/600M/750M candidates in the implementation plan change
dimensions only and retain the current implementation's learned positional
embeddings, LayerNorm, GELU, standard multi-head attention, two-linear-layer
feed-forward blocks, and tied input/output embeddings. The alternatives below
are future experiments, not part of those exact counts. Any such change needs
an explicit architecture version, updated parameter arithmetic, and
verification that the resulting model still has at least 500M trainable
parameters.

| Component | Initial recommendation | Rationale and caveat |
|---|---|---|
| Objective | Causal next-token prediction | Matches the existing trainer and provides a clear pretraining objective. |
| Backbone | Decoder-only Transformer | Reuse the current family and API loader; no external model weights. |
| Attention | Exact causal self-attention with an optimized SDPA/Flash-compatible kernel | The current code uses SDPA. Investigate FlashAttention or an equivalent efficient implementation while retaining the architecture; benchmark the actual selected PyTorch/CUDA kernel and sequence lengths. Avoid adding sparse attention before evidence that dense attention is a bottleneck. |
| Larger-model attention | Grouped-query attention (GQA), as a separately versioned feature | Reduces KV-cache memory for serving; not currently implemented. Compare quality and throughput against standard MHA on the same tokens. |
| Context | Retain 512 as current default; qualify 2,048–4,096 first; evaluate 8,192+ later | Longer contexts materially increase activation/attention cost and require suitable long-document data. Increase only after measured hardware, throughput, and held-out quality evidence. |
| Position | RoPE for the new model family | Supports relative-position behavior without learned position-embedding table growth. The current implementation has rotary support but needs independent numerical/mixed-precision and extrapolation tests. |
| Normalization | RMSNorm for the candidate large-model variant; keep LayerNorm as a baseline | RMSNorm is supported in code and removes mean-centering work. Select by measured stability and throughput, not convention. |
| MLP | SwiGLU candidate for scaled model; GELU baseline for current code | SwiGLU is not implemented. Add an explicit architecture version; compare optimization and held-out loss at equal compute. |
| Residual/init | Pre-norm residual blocks and depth-aware initialization | Existing code uses pre-norm and depth-scaled output projections. Validate activation/gradient statistics across depth. |
| Embeddings | Tied input/output weights for the first candidates | Already implemented and reduces parameters. Verify quality before considering untied heads. |
| Dropout | 0.0–0.1, tuned on held-out documents | Current default is 0.1. Select through a controlled experiment, not a copied convention. |

These are engineering starting points, not claims of a novel or clinically specialized architecture. Model behavior will be determined primarily by approved data, training, and post-training evaluation.

## Candidate configurations

The exact 500M default, 600M comparison candidate and 750M comparison
candidate are maintained in
[`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md)
and counted against the current model implementation. Earlier 1.44M and 13.8M
profiles are historical and are no longer the committed profile dimensions.

## Tokenizer and language scope

The repository already trains SentencePiece BPE and Unigram plus WordPiece candidates from the approved training split, records artifact hashes, and evaluates compression, unknown tokens, round trips, and a small multilingual/specialist probe. The tokenizer should remain independently trained from PAMHA corpus text.

Before choosing vocabulary size:

- determine which languages and scripts are actually in the approved corpus and product scope;
- compare vocabulary candidates on identical approved training and held-out data, including the actual vocabulary sizes required by candidate configurations;
- include language-specific token fertility, byte coverage, name and diacritic preservation, code-switching, and per-language encoding rates;
- review normalization choices with speakers and language specialists; NFKC is not automatically harmless for every script;
- do not imply African-language competence from names or a short probe list.

Do not select vocabulary size only to obtain a round-number parameter count. If tokenizer evidence selects a different actual vocabulary size, recompute the model count and adjust dimensions while preserving at least 500M trainable parameters. If the planned coverage includes multiple African languages, measure each language's representation before promising coverage. Preserve exact tokenizer version, config, corpus identity, and hashes alongside every checkpoint.

## Random initialization and lineage

The existing initializer constructs fresh parameters with a supplied seed; it does not accept a checkpoint. The trainer records `pretrained_weights_used: false`. Retain this no-pretrained-weight invariant and extend release provenance to record:

- source-code revision and architecture version;
- initialization seed and initializer;
- tokenizer source corpus/version/hash and artifact hash;
- all pretraining and post-training dataset versions and item-level permissions;
- checkpoint parentage and training stages;
- software, compiler, kernel, accelerator, and precision details.

Forbid unreviewed external checkpoints and embedding imports by pipeline policy and release review. A trained tokenizer is a learned artifact too; train it from scratch on approved PAMHA data, not a pretrained model hub artifact.

## Decision gate

Approve the model size only after the corpus audit reports the usable deduplicated token count, language/category mix, and rights-cleared coverage. If corpus volume cannot support the chosen token budget, defer or reject the run; do not reduce the model below 500M trainable parameters or treat parameter count alone as evidence of foundation-model quality.

## References

- Repository model: [`src/pamha_core/model/transformer/`](src/pamha_core/model/transformer/), [`src/pamha_core/model/initialization.py`](src/pamha_core/model/initialization.py), [`docs/pamha-core-model.md`](docs/pamha-core-model.md).
- Repository tokenizer: [`src/pamha_core/tokenizer/training.py`](src/pamha_core/tokenizer/training.py), [`docs/pamha-core-tokenizer.md`](docs/pamha-core-tokenizer.md).
- Scaling context: [Kaplan et al., *Scaling Laws for Neural Language Models*](https://arxiv.org/abs/2001.08361); [Hoffmann et al., *Training Compute-Optimal Large Language Models*](https://arxiv.org/abs/2203.15556). These studies motivate scaling data and model compute together; their ratios are not PAMHA acceptance guarantees.
