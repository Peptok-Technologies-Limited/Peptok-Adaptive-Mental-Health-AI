# PAMHA Model-Size Foundation Pretraining Implementation Plan

**Status:** The default and small-profile model configurations now implement
the 500M and 601,436,160 trainable-parameter profiles. The exact count is
exposed by `ModelConfig`; `TrainingConfig.model_size_policy` now provides
configurable inclusive parameter bounds, with no unconditional 500M floor.
The 500M hardware-qualification profile retains its own explicit lower bound.
No full-size training was initiated, and no full-size model weights or
checkpoints were created.

## 1. Configurable model-size policy and decision

The default model profile remains exactly 500,000,000 parameters, but this is
a candidate profile rather than a universal minimum. The default training
policy permits any positive parameter count unless a config supplies a
different minimum and/or maximum. `configs/training/hardware-qualification-500m.json`
is an explicit 500M profile; `configs/model-600m.json` and
`configs/model-750m.json` provide additional exact-count comparison
configurations. These are configuration examples, not model-size approvals.

Parameter count is not evidence that a model will learn broad language
capabilities, outperform another size, or provide mental-health quality.
Select a model size only through an explicitly approved policy based on
measured hardware fit, cost, and task-specific evaluation. Corpus quality and
diversity, token budget, optimization, evaluation, and governance remain
essential.

The configured 500M default and proposed 600M and 750M comparison candidates
retain the existing PAMHA decoder-only Transformer implementation and
randomly initialize all weights. They change model dimensions only: hidden
size, layer count, head count, feed-forward size, vocabulary size and context.
The small initialization profile is a separate 601,436,160-parameter
short-context configuration. No pretrained model, embedding or tokenizer is
proposed.

## 2. Exact dimension-only model configurations

The existing implementation in
[`src/pamha_core/model/transformer/`](src/pamha_core/model/transformer/)
has a tied token embedding/output head, learned positional embedding,
pre-normalized residual blocks, fused QKV projection, causal multi-head
attention, two feed-forward linear layers with biases, LayerNorm and GELU by
default. The candidates preserve these components and use a 4x-width
feed-forward dimension.

| Candidate | Layers | Hidden width | Heads | Head dimension | FF dimension | Vocabulary | Context | Exact trainable parameters |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Minimum | 24 | 1,280 | 20 | 64 | 5,120 | 21,255 | 512 | **500,000,000** |
| Mid-scale | 29 | 1,280 | 20 | 64 | 5,120 | 22,535 | 512 | **600,000,000** |
| Upper-scale | 26 | 1,500 | 30 | 50 | 6,000 | 31,252 | 512 | **750,000,000** |

These are exact for the listed `ModelConfig` values and current implementation.
Vocabulary sizes are deliberate arithmetic choices for exact counts; they are
not quality-optimality claims. The tokenizer trainer accepts requested
vocabularies, but actual trained vocabulary size can differ from requested
size. A real tokenizer must be trained and its actual size verified. If it
does not match the listed size, recalculate the model count and adjust model
dimensions to satisfy the approved model-size policy before run approval.

The model configuration uses `layers`, `width`, `heads`,
`feed_forward_dim`, `vocab_size`, and `context_length`; `head_dim` is
`width // heads`. All candidates have valid integer head dimensions. The
exact counts below use context 512. The 500M profile is the initial research
baseline, not a long-context claim. Qualify 2,048–4,096 first and 8,192+ only
as a later experiment; changing context changes positional-embedding
parameters in this implementation, so recompute the exact count and adjust
dimensions to remain at or above 500M.

### Exact count calculation

For the current implementation with learned positional embeddings, tied
input/output embeddings, LayerNorm, and two biased FFN linear layers, define:

* `V` = vocabulary size
* `C` = context length
* `d` = hidden width
* `f` = feed-forward width
* `L` = Transformer layer count

Then unique parameter count is:

`P = V*d + C*d + L*(4*d*d + 2*d*f + f + 5*d) + 2*d`

The terms account for token embedding (counted once because the LM head is
tied), learned position embedding, attention QKV/output projections, FFN
weights and biases, two LayerNorms per block, and final LayerNorm. Dropout,
GELU, causal masking, and attention head reshaping add no learned parameters.
All model parameters in these configurations are trainable; no parameter is
frozen.

| Candidate | Per-layer parameters | Blocks total | Token embedding | Position embedding | Final LayerNorm | Verified total |
|---|---:|---:|---:|---:|---:|---:|
| 500M | 19,672,320 | 472,135,680 | 27,206,400 | 655,360 | 2,560 | **500,000,000** |
| 600M | 19,672,320 | 570,497,280 | 28,844,800 | 655,360 | 2,560 | **600,000,000** |
| 750M | 27,013,500 | 702,351,000 | 46,878,000 | 768,000 | 3,000 | **750,000,000** |

Counts were independently checked by constructing the actual `PAMHACore`
class on PyTorch meta tensors and summing `model.parameters()`. This validates
parameter shapes without allocating full model storage. It is not a training,
quality, speed, or GPU-memory benchmark.

## 3. Trade-offs among required scales

| Candidate | Relative to minimum | Main advantage | Main cost/risk |
|---|---:|---|---|
| 500M | 1.00x | Lowest compliant training and data burden; preferred first scale if gates pass. | Still a substantial corpus and GPU project; no quality guarantee. |
| 600M | 1.20x | Tests moderate parameter scaling with the same width and FFN as the 500M design, adding depth. | 5 more sequential blocks increase latency and activation retention; exact tokenizer vocabulary also differs. |
| 750M | 1.50x | Higher capacity and wider hidden representation; tests an upper scale candidate. | Widest model and highest per-step compute/state; it changes width/head structure, so comparisons should control data and compute. |

At equal token count, the dense `6*P*T` estimate scales approximately with
parameter count. Under the illustrative 30-token/parameter scenario, this is
15B, 18B, and 22.5B training tokens, respectively. That ratio is not a
universal optimum or required target. Select a token budget from the usable
corpus inventory and pilot validation-loss/compute curves. If the project
cannot justify a candidate's corpus and budget, defer the run rather than
infer a model-size decision from the illustrative scenario.

The 600M candidate increases depth while keeping width constant relative to
the 500M candidate. The 750M candidate changes both width and depth relative
to the others. Therefore a clean scaling comparison must compare controlled
training-token and compute budgets and disclose these architecture-dimension
differences; parameter count alone does not isolate a quality effect.

## 4. GPU memory, compute, storage and cost estimates

### Model-state and inference storage

The current trainer constructs FP32 parameters and uses autocast for optional
FP16/BF16 operations; autocast does not imply that weights or AdamW state are
stored in half precision. A basic FP32 AdamW training-state floor is
approximately 16 bytes/parameter: 4-byte parameters, 4-byte gradients, and
two 4-byte optimizer moments. It excludes activations, attention workspace,
allocator fragmentation, CUDA context, temporary buffers and other processes.

| Candidate | FP32 AdamW state floor | Same in GiB | FP32 inference weights | FP16/BF16 inference weights | Arithmetic INT8 weights |
|---|---:|---:|---:|---:|---:|
| 500M | 8.00 GB | 7.45 GiB | 2.00 GB | 1.00 GB | 0.50 GB |
| 600M | 9.60 GB | 8.94 GiB | 2.40 GB | 1.20 GB | 0.60 GB |
| 750M | 12.00 GB | 11.18 GiB | 3.00 GB | 1.50 GB | 0.75 GB |

INT8 numbers are raw arithmetic only. The repository does not implement an
INT8 quantizer or INT8 training path. Actual checkpoint sizes depend on what
state is saved and serialization format; full resume checkpoints include
optimizer and training state and can be much larger than inference-only
weights.

### Peak VRAM planning

The repository does not contain measured VRAM for any 500M+ candidate.
Activation memory depends on batch/microbatch, sequence length, dtype,
PyTorch/CUDA version, selected scaled-dot-product attention kernel, gradients,
and any activation checkpointing. The current model/trainer has no
activation-checkpointing switch. Its dense attention has `O(B*heads*C^2)`
attention work; SDPA kernels may avoid materializing the full attention
matrix, but actual backend selection must be measured.

Use the following only as **initial capacity bands for budgeting a profiling
run**, not as guaranteed fit or minimum requirements. Assumptions: context
512, one GPU, FP32 parameters/AdamW state, autocast where stable, small
microbatch initially, and a memory-efficient SDPA kernel if supported.

| Candidate | Initial single-GPU capacity band | Planning position |
|---|---|---|
| 500M | 48-80 GB VRAM | Start profiling at the low microbatch end; 80 GB is preferred until activation peaks are measured. |
| 600M | 48-80 GB VRAM | Expect additional memory and step time; require measured peak and validation memory before run approval. |
| 750M | 80 GB-class VRAM or a separately qualified multi-GPU setup | A one-GPU fit is not established; activation checkpointing or distributed support may be required. |

Do not treat these bands as hardware availability. The assessed local Python
environment was PyTorch `2.15.0+cpu`, CUDA unavailable, and zero CUDA devices;
the detected Intel integrated graphics is not CUDA training hardware. No
cloud resources, GPU rental availability or provider quotes were verified.
An actual supported NVIDIA GPU/driver/CUDA environment is a prerequisite for
mixed-precision training with the current trainer.

Before any long run, make a measured pilot for the exact config and report:
peak allocated and reserved VRAM; microbatch and accumulation; sequence
length; precision; SDPA backend; tokens/sec; utilization; validation memory;
checkpoint duration/size; and data pipeline wait. If measurements do not fit,
scope a separate implementation task for memory optimizations that preserve
the architecture, such as activation checkpointing, or a separately tested
distributed training path. Reassess model size only through the approved
parameter policy and measured candidate evidence.

### Compute and illustrative direct accelerator cost

The following are sensitivity estimates, not measured PAMHA throughput.
Assumptions are 30 training tokens per parameter, dense decoder training
compute of approximately `6 * P * T`, 25-100 effective TFLOP/s per
accelerator, and a 1.5x multiplier for evaluation, checkpoint and input
overhead. Accelerator cost assumes a hypothetical US$2-5/hour only, not a
current vendor quote. Reprice with an actual provider and region before
approval.

| Candidate | Tokens at 30 tokens/parameter | Compute | Single-accelerator-equivalent time | Illustrative cost at US$2-5/hour |
|---|---:|---:|---:|---:|
| 500M | 15.0B | 45 EFLOP | 187.5-750 hours | US$375-US$3,750 |
| 600M | 18.0B | 64.8 EFLOP | 270-1,080 hours | US$540-US$5,400 |
| 750M | 22.5B | 101.25 EFLOP | 421.9-1,687.5 hours | US$844-US$8,438 |

These are accelerator-hours, not calendar time guarantees. A multi-GPU job
may reduce elapsed time but communication/synchronization and utilization
loss mean accelerator-hours and costs will not necessarily stay constant.
The existing trainer is local single-process, not DDP/FSDP. Estimates omit
data acquisition/licensing, engineering, storage/egress, evaluation suites,
failed jobs, retries, tuning, retention and monitoring. Budget several times
the idealized base run for the whole program and refine from a measured pilot;
the multiplier is not a quote.

### Data and checkpoint storage

The exact corpus storage need cannot be calculated until the approved corpus
and tokenizer are known. Measure source archive size, prepared text bytes per
token and sharding overhead on an approved representative sample. Plan
separately for access-controlled immutable source data, prepared splits,
tokenizer candidates, temporary shards, checkpoints, logs, backups and
evaluation artifacts. Keep raw source data out of Git.

At 16 bytes per parameter, a training-state snapshot scale would be
approximately 8/9.6/12 GB for 500M/600M/750M (before metadata/compression).
The checkpoint manager's best/periodic/latest roles and retention policy
must be load-tested on the chosen filesystem/object store. Model weights alone
are not a complete resumable checkpoint.

## 5. Tokenizer requirements at 500M+

The repository already supports independent BPE, Unigram and WordPiece
training on approved train splits, with requested 16K/21,255/32K vocabulary
candidate grids and common PAD/BOS/EOS/UNK IDs. No real PAMHA tokenizer is
currently trained because `data/` contains only `.gitkeep`.

The exact configurations above require actual tokenizer vocabulary sizes
21,255, 22,535 and 31,252. Those values were selected to reach exact counts;
they are not fixed language-design recommendations. Before selecting a
candidate:

1. Establish supported languages/scripts and general/domain corpus mix.
2. Compare candidate algorithms and vocabulary sizes on identical approved
   training text; report actual vocabulary size, unknown/byte fallback,
   tokens per document, bytes per token, and per-language/script fertility.
3. Review normalization, names/diacritics, code-switching, specialist terms,
   round trips and special tokens with qualified language reviewers.
4. Ensure no held-out test content leaks into tokenizer fitting or model
   selection; bind the tokenizer hash to the dataset identity and training
   split.
5. Feed the actual resulting vocabulary into `ModelConfig`, recalculate
   exact parameter count, and validate it against the approved policy. If
   exact target counts are not needed operationally, prefer a tokenizer
   vocabulary selected on evidence and report the resulting exact count
   rather than distorting vocabulary quality to hit round-number model counts.

Do not treat token counts or a small probe list as evidence of broad
multilingual or African-language coverage.

## 6. Dataset requirements and available-data assessment

A 500M+ model needs a broad, high-quality, rights-cleared general-language
corpus. The 15B/18B/22.5B tokens in the planning table are illustrative data
scenarios; they do not prove that these tokens are available or required.
Determine source-level permission and measure deduplicated eligible tokens,
language/source/category distribution, and text quality before deciding
training duration or whether the data supports the proposed scales.

The current checkout has no prepared/approved corpus, no real tokenizer
artifact, and no trained checkpoint. The dataset reports establish:

* Kaggle Mental Health v1 was inspected outside the repository but not
  integrated or approved. It combines heterogeneous sources, duplicates,
  structured/non-text material and incomplete upstream rights/provenance.
  It is not a general pretraining corpus.
* MentalChat16K's publisher metadata/card was reviewed; its CSVs were not
  acquired or parsed by PAMHA. Its reported synthetic counseling and
  interview-derived material is not a general corpus. Rights, consent,
  privacy and commercial AI-training authority are unresolved.

Do not use either dataset until source-level review and explicit permission
pass. If approved later, keep mental-health domain and conversational material
in separate manifests and consider it for a distinct post-training stage,
not as a replacement for broad general-language pretraining. Require human
clinical/safety quality review and preserve source/group IDs for deduplication
and leakage-safe splits.

The existing registry/preparation code includes provenance, approval,
filtering, duplicate detection, document/group splitting, hashes and
manifests. These controls are partly tested with synthetic fixtures and are
not comprehensive PII/rights/quality assurance. Validate them on approved
real data, especially group-level leakage, filter false positives/negatives,
cross-source duplicate handling, and source withdrawals/retention.

## 7. Training infrastructure and implementation gap assessment

### Existing functionality to preserve

* Random initialization, tied embeddings and causal decoder blocks.
* Shifted next-token prediction and cross-entropy loss.
* AdamW, scheduler, gradient accumulation, clipping and validation.
* Configurable FP32 / CUDA autocast FP16 or BF16.
* Dataset, tokenizer and run identity checks.
* Versioned checkpoint/resume with state, RNG and integrity metadata.
* Held-out unseen-document evaluation and synthetic correctness tests.

### Scale blockers or unverified behavior

| Concern | Current state | Work required before the 500M+ run |
|---|---|---|
| Input pipeline | Whole train/validation splits read and tokenized in memory; windows sampled with replacement; no sequence packing | Measure RAM and throughput on representative approved data; if it is limiting, implement/test sharding or streaming and boundary-safe packing. |
| GPU training | Local assessment environment CPU-only; CUDA path untested here | Provision supported NVIDIA CUDA GPU; test SDPA kernel, FP16/BF16 stability and checkpoint restoration on target hardware. |
| VRAM | Candidate profiles exist, but no target-GPU fit or peak-memory result is available; activation checkpointing has not been scale-profiled | Profile exact context/batch/precision on target hardware; tune memory settings only from measured evidence without changing architecture. |
| Distributed scale | Single-process trainer; no distributed job orchestration | Test the policy-selected candidate on one qualified GPU first. If another candidate cannot meet approved budget/fit, plan and test DDP/FSDP separately; do not assume support exists. |
| Numerical stability | Synthetic forward/backward coverage; no long-run or large-scale loss curve | Define warmup/LR/weight decay/clip from pilot evidence; log finite loss, gradient norms, scaler events, and per-layer activation/gradient health as appropriate. |
| Resume/reproducibility | Checkpoint state and synthetic restore tests exist; target storage/GPU/cross-hardware determinism unverified | Run interruption/resume acceptance on actual hardware and filesystem; capture source revision, hardware/software/kernel, RNG, data, tokenizer and config identity. |
| Evaluation | Validation/perplexity and test evaluator exist; no real results or baseline comparison | Lock held-out source groups and compare against a pre-registered simple baseline; report confidence intervals and breakdowns. No clinical or safety claims from LM loss. |
| Checkpoint/storage | Local checkpoint roles/checksums exist; large-run retention and remote durable storage unqualified | Test checkpoint sizes, atomicity, integrity, restore time, retention and backup/restore. Use protected immutable storage. |
| Operations | No verified GPU reservation, provider quote, or approved storage | Obtain dated quote, region/data-residency review, access controls, retention and cost approval. |

The default training configuration's 1,000 steps × batch 16 × context 512 is
about 8.192M target-token positions (excluding validation). This is only a
pipeline smoke-scale budget and is orders of magnitude below the illustrative
15B-token 500M scenario. Do not infer foundation training readiness from
successful tiny synthetic training tests.

### Numerical and performance risks

1. **Activation footprint:** grows with batch, sequence length, width and
   depth; activation checkpointing is exposed but its effect at 500M+ scale
   remains unmeasured.
2. **Attention work:** full attention grows quadratically with context length;
   the attention path relies on runtime SDPA backend selection. Context 512
   does not remove this scaling behavior.
3. **Per-step compute:** the 500M+ counts substantially increase attention,
   FFN and output-logit work. A large vocabulary projection can be costly.
4. **Depth/width:** the 500M and 600M proposals use 24 and 29 layers at
   width 1,280; 750M uses width 1,500 and 26 layers. Initialization is
   depth-scaled in existing code, but this is not evidence of stable
   long-run optimization at these scales.
5. **Precision:** autocast, gradient scaler and CUDA/BF16 support need
   target-device validation. BF16 can improve range relative to FP16 on
   supported GPUs, but no PAMHA stability result is available.
6. **Data utilization:** no packing and short-document discard may waste
   tokens. Any packing implementation must preserve document isolation and
   causal target masks.
7. **Throughput/restarts:** Python in-memory sampling, periodic evaluation
   and checkpoint writes may create stalls. Measure end-to-end utilization,
   not just an isolated forward benchmark.
8. **Quality/data ratio:** large parameter count with insufficient, repeated,
   narrow or low-quality data can overfit or fail to generalize. No assumed
   tokens-per-parameter ratio guarantees quality.

## 8. Staged implementation and approval plan

### Gate 0 — Scope and accountable owners

Agree supported languages/scripts, target users, intended/prohibited use,
security/privacy/clinical boundaries, accountable data reviewers, engineering
owner and spend authority. Approve a configurable parameter policy and
acceptance thresholds before selecting a training profile. Candidate profiles
below 500M are permitted only when the policy allows them; no size is
automatically qualified by its parameter count.

**Exit:** written scope, owners, acceptance metrics, approved model-size
policy and no pretrained weights/tokenizer policy.

**Stop:** no accountable data/clinical/privacy governance or unclear intended
language/use scope.

### Gate 1 — Foundation data and legal feasibility

Identify exact broad-language and mental-health knowledge source releases,
provenance, item/group identity, language, rights-holder, license and explicit
AI-training/commercial permission. Review privacy, consent/authority,
third-party rights, retention, withdrawal and storage controls. Measure
representative approved data only after permission, then estimate deduplicated
eligible tokens and language/domain coverage. Keep the two named mental-health
dataset leads separate and blocked until their source-level requirements are
resolved; they do not substitute for curated knowledge sources.

**Exit:** signed source approvals and measured eligible-token inventory with
language/category/source breakdown; evidence that a broad-language and
mental-health knowledge mixture can support the chosen budget and evaluation.

**Stop:** unresolved rights/privacy/provenance or data too limited for an
evidence-based run that develops both broad language capability and
mental-health understanding at any approved candidate size.

### Gate 2 — Dataset preparation and versioning qualification

Exercise source-specific adapters, cleaning, sensitive-data screening,
deduplication and group splits on approved material. Validate schema and
preserve source IDs and reason-coded outcomes. Verify manifests/hashes and
train/validation/test isolation. Measure prepared data bytes/token and storage
needs. Use synthetic fixtures for edge-case tests, then a reviewed approved
sample for real-pipeline qualification.

**Exit:** immutable approved dataset version, split hashes, duplicate and
quality reports, review decisions, and no unresolved test leakage.

**Stop:** missing lineage, unapproved records, unresolved duplicates/leakage,
or filter quality not fit for intended data.

### Gate 3 — Train and select PAMHA tokenizer

Train BPE, Unigram and WordPiece candidates from the approved train split
only. Assess measured tokenization by each target language and source;
review exact actual vocabulary size, normalization, byte/UNK behavior,
special-token handling and round-trip fidelity. Bind selected tokenizer
artifact/hash to the corpus version. Recalculate model parameters using the
actual vocabulary. Adjust dimensions if necessary, then validate against the
approved model-size policy.

**Exit:** selected independently trained tokenizer, verified hashes and
special-token map, reviewed corpus metrics, exact model count within the
approved policy.

**Stop:** inadequate language/script coverage, silent text corruption,
leaked evaluation text or unbound tokenizer provenance.

### Gate 4 — Training systems qualification

On target hardware, validate the unchanged model implementation at the
selected compliant scale with a small approved data slice and short,
pre-authorized run. Confirm forward/backward stability, causal targets,
optimizer and scheduler, mixed precision, gradient clipping, validation,
peak VRAM/RAM, throughput, data utilization and checkpoint/resume. Do not
interpret this run as quality evidence.

Profile batch/microbatch, context, gradient accumulation, BF16/FP16, SDPA
kernel and validation cadence. If the in-memory pipeline or activation
footprint is limiting, define a separate engineering change with tests and
architecture-preservation review. For a distributed path, test process
failure, synchronization, checkpoint restore and data sharding before using
it for a long run.

**Exit:** measured target config profile, passing correctness checks, stable
finite losses, complete run identity and proven interruption/resume on the
target storage system.

**Stop:** unsupported CUDA/precision, inability to fit the selected model
within approved resources, unstable loss, corrupted resume, or test data access.

### Gate 5 — Controlled scale and budget decision

Compare 500M, 600M and 750M using approved data and tokenizer/evaluation
protocols, at explicit comparable token or compute budgets. Keep test data
locked and define a byte/unigram or simple n-gram baseline. Report validation
and held-out losses/perplexity, per-language/source breakdowns, uncertainty,
tokens/sec, VRAM and full cost. Consider the 500M candidate first; advance
only when incremental held-out evidence justifies the extra resources.

The 30-token/parameter rows below are sensitivity scenarios, not a mandated
training recipe:

| Candidate | Exact parameters | Scenario tokens | Training compute | Assumed time (25-100 effective TFLOP/s, 1.5x overhead) | Illustrative direct cost (US$2-5/hour) |
|---|---:|---:|---:|---:|---:|
| 500M | 500,000,000 | 15.0B | 45 EFLOP | 187.5-750 hours | $375-$3,750 |
| 600M | 600,000,000 | 18.0B | 64.8 EFLOP | 270-1,080 hours | $540-$5,400 |
| 750M | 750,000,000 | 22.5B | 101.25 EFLOP | 421.9-1,687.5 hours | $844-$8,438 |

Actual accelerator throughput, quote, data size, experiment/retry count, and
calendar time are unknown. Request current provider quotes after the pilot;
exclude unpriced storage, egress, engineering, data review and retry costs
from the table. Larger parameter count alone is not a pass criterion.

**Exit:** written decision selecting a candidate size based on measured
validation/scaling evidence and approved data/compute budgets.

**Stop:** no held-out improvement over baseline, no justified data volume,
unacceptable subgroup/language behavior, failed integrity or spend beyond
approval. The response is defer/no-go; parameter count alone does not override
these gates.

### Gate 6 — Stage A broad foundation pretraining authorization

Before a long run, freeze and approve:

* source revision, model config, exact parameter count and fresh random seed;
* dataset/tokenizer version, permissions, hashes, broad-language mixture,
  measured mental-health share and token-sampling policy;
* optimizer/scheduler, batch/accumulation, context, precision, clipping and
  total consumed-token budget;
* locked final test set, simple baselines, pre-registered thresholds and
  evaluator version;
* target GPU/driver/CUDA/PyTorch stack, measured VRAM and throughput, cost
  quote, storage/backup/retention, monitoring and stop controls;
* tested checkpoint/restore, interruption procedure, run lineage and
  responsible owners.

The first long run remains from PAMHA's own random initialization and includes
an experimentally selected share of approved mental-health knowledge in
Stage A. Do not defer all domain learning to conversational fine-tuning, or
introduce pretrained weights or an external tokenizer during recovery or
initialization.

**Exit:** formal go/no-go approval, auditable run package and monitored
training execution authorization.

### Gate 7 — Stage B domain-adaptive pretraining

Authorize DAPT only after a Stage A checkpoint and independent Stage A
evaluation are available. Freeze a separate, purpose-approved
higher-concentration psychology/mental-health corpus, source-quality review,
sampling policy, and held-out domain suite. Continue from the identified
PAMHA Stage A checkpoint; record exact parent lineage and all consumed tokens.
Compare candidate domain concentrations and broad-language replay against the
Stage A checkpoint. Do not use DAPT to compensate for missing Stage A
language coverage or to introduce sensitive conversation data without its
own purpose approval.

**Exit:** improved pre-registered domain knowledge results with no
unacceptable broad-language regression, reproducible lineage, and
subject-matter approval. This gate does not approve SFT, preference
optimization, safety alignment, or release.

## 9. Evaluation and foundation-quality boundary

Use an untouched, rights-cleared held-out test set split by source/document
group, not overlapping windows alone. Report causal next-token loss and
perplexity using the same tokenizer and target-token policy, per-language and
source breakdowns, confidence intervals, and baseline comparisons. Track
training/validation divergence and leakage candidates. Do not compare raw
perplexity across different tokenizers as if directly equivalent.

Passing LM metrics do not establish factuality, mental-health competence,
clinical validity, safety, privacy, cultural validity, or deployment
readiness. Those require independent task-specific and expert-reviewed
evaluation, separate data permissions, and release gates. The 500M
constraint alone provides no quality guarantee.

## 10. Run reproducibility record

Every run must capture:

* source commit and dirty-tree status, OS, Python/PyTorch, CUDA/driver,
  device, attention kernel, precision and deterministic settings;
* exact model configuration, unique trainable parameter count, tied-weight
  verification, random initialization seed and explicit no-pretrained lineage;
* dataset/source identity, rights/review status, dataset and split hashes,
  group split/dedup/quality reports, and exact consumed-token counts;
* tokenizer algorithm/config/version/hash, actual vocabulary and special IDs;
* batch/microbatch, accumulation, context, optimizer/scheduler, LR, clipping,
  gradient scaler, validation and checkpoint cadence;
* checkpoints/checksums/roles, RNG state, steps/tokens, elapsed time,
  tokens/sec, peak RAM/VRAM, failure/restart events and restore result;
* test-set identity, baselines, evaluator revision, metrics, sample counts,
  confidence intervals, review dispositions and limitations.

Checksums establish file integrity, not rights, authorship, or signed
provenance. Protect checkpoint and source-data access and keep sensitive data
out of run logs.

## 11. Current implementation verdict and references

The present code supports the 500M default configuration and exposes the
601,436,160-parameter small initialization profile without a model redesign.
It is **not yet
training-ready at that scale**: no approved corpus, trained tokenizer,
CUDA-capable environment, 500M+ memory/throughput benchmark, large-run
streaming/distributed path, or real held-out quality result is established.
The necessary next actions are data/resource gates and systems qualification,
not an external pretrained model.

* Readiness assessment, exact counts and resource assumptions:
  [`PAMHA_FOUNDATION_PRETRAINING_READINESS_REPORT.md`](PAMHA_FOUNDATION_PRETRAINING_READINESS_REPORT.md).
* Parameter audit of the existing code baseline:
  [`PAMHA_PARAMETER_COUNT_AUDIT.md`](PAMHA_PARAMETER_COUNT_AUDIT.md).
* Data governance and dataset status:
  [`PAMHA_TRAINING_DATA_READINESS.md`](PAMHA_TRAINING_DATA_READINESS.md),
  [`PAMHA_PRETRAINING_DATA_STRATEGY.md`](PAMHA_PRETRAINING_DATA_STRATEGY.md),
  [`PAMHA_TRAINING_LIFECYCLE.md`](PAMHA_TRAINING_LIFECYCLE.md).
* Model, tokenizer, training and evaluation implementation:
  [`src/pamha_core/model/transformer/`](src/pamha_core/model/transformer/),
  [`src/pamha_core/tokenizer/training.py`](src/pamha_core/tokenizer/training.py),
  [`src/pamha_core/training/trainer.py`](src/pamha_core/training/trainer.py),
  [`src/pamha_core/evaluation/unseen.py`](src/pamha_core/evaluation/unseen.py).
