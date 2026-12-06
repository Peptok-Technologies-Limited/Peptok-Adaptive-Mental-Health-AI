# PAMHA Foundation Pretraining Readiness Assessment

**Assessment date:** 2026-11-09
**Scope:** Readiness assessment and planning; no model training was started,
and no data or model weights were changed.

**Milestone update (2026-11-14):** the synthetic corpus-to-tokenizer-to-training
pipeline, signed-checkpoint/resume path (including recovery from a missing
latest checkpoint), and configured model-profile tests pass (22 targeted
tests). The test interpreter reports PyTorch 2.15.0 CPU-only, eight CPU cores,
and no CUDA device. The new
[`configs/training/hardware-qualification-500m.json`](configs/training/hardware-qualification-500m.json)
is an exact 500,000,000-parameter candidate profile; it has not been run on
accelerator hardware, so memory fit and throughput remain unmeasured. Synthetic
test optimization is not a real-corpus foundation-model pretraining run; no
such pretraining has begun. Signing material is still supplied by the
deployment's external secret store; no production key or provider integration
has been configured.

**Synthetic data-pipeline validation (2026-11-14):** 28 focused tests pass for
fixture-only ingestion, quarantine, exact/near-duplicate filtering, split-group
isolation across train/validation/test, manifest signing and verification, and
pending-document exclusion from a successfully prepared dataset. No quarantined
local dataset candidates were used.

**Configuration implementation update (2026-11-09):** after this assessment,
`configs/default.json` and `ModelConfig()` were set to exactly 500,000,000
trainable parameters; `configs/model-small.json` was set to 601,436,160.
Current parameter counts and dimensions are detailed in
[`PAMHA_PARAMETER_COUNT_AUDIT.md`](PAMHA_PARAMETER_COUNT_AUDIT.md). The data,
hardware, scale-readiness, and no-quality-guarantee conclusions remain.

**Model-size policy update (2026-12-06):** the unconditional 500M training
floor has been replaced by configurable minimum/maximum bounds. The default
policy has no 500M floor; the 500M hardware-qualification profile opts into
that bound explicitly. Added 600M/750M comparison profiles and a reproducible
multi-profile benchmark/report path. These tools have not been run on CUDA or
approved task-quality data; no model-size policy or acceptance thresholds have
been approved, so all candidates remain unqualified. This update supersedes
older statements below that described 500M as a mandatory floor.

## Executive summary

PAMHA has a technically valid, from-random-initialization, decoder-only
Transformer and a working code path for causal next-token optimization. The
architecture is suitable as a research baseline for causal language-model
pretraining. Its core mechanics include causal scaled-dot-product attention,
shifted next-token targets, cross-entropy, gradient backpropagation, AdamW,
validation, and checkpoint/resume support.

**PAMHA is not ready to conduct meaningful foundation pretraining.** The
repository has no approved broad-language or mental-health knowledge corpus,
no prepared corpus, no corpus-trained tokenizer, no trained model checkpoint,
and no demonstrated GPU training environment. The available mental-health
datasets are either small conversational resources or heterogeneous material
with unresolved rights, provenance, privacy, and quality concerns; they do
not substitute for either broad-language coverage or a curated mental-health
knowledge corpus. The current training path is single-process, loads and
tokenizes the full split in memory, samples windows with replacement, and has
not been profiled for large runs. Activation checkpointing is available in
the current trainer, but has not been validated at target scale; distributed
training is not implemented.

The default profile has exactly 500,000,000 parameters, the short-context
initialization profile has 601,436,160, and training validates configurable
`ModelSizePolicy` bounds after tokenizer vocabulary handoff. The default
policy has no universal 500M minimum; the 500M hardware-qualification profile
opts into that minimum explicitly. The prior 13,808,640-parameter default is
historical only. The 500M/600M/750M dimension-only candidates are described
below and in
[`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md).

### Overall disposition

| Area | Status | Assessment |
|---|---|---|
| Causal Transformer architecture | **Fully implemented and verified (synthetic test scope)** | Appropriate baseline; no architectural rewrite is required for a first causal LM experiment. This does not verify model quality. |
| Tokenizer implementation | **Implemented but not sufficiently tested on target data** | Three independently trained tokenizer candidates and synthetic tests exist; no real corpus vocabulary or corpus-based result exists. |
| Corpus acquisition and approval | **Blocked by external data/resources** | No prepared corpus is in the repository; rights-cleared general-language supply is the main blocker. |
| Cleaning, filtering, deduplication, versioning | **Partially implemented** | Useful provenance and heuristic controls exist; not comprehensively validated on real corpora. |
| Training objective and optimization | **Implemented but not sufficiently tested at pretraining scale** | Causal loss/backprop/optimizer path is implemented; there is no real pretraining run or performance evidence. |
| Batching and input efficiency | **Partially implemented** | Fixed-length document-isolated windows work; no sequence packing or large-corpus streaming. |
| Checkpoint and resume | **Implemented but not sufficiently tested on target hardware/storage** | Versioned checkpointing and resume controls exist; no production-scale or CUDA interruption evidence. |
| Evaluation | **Partially implemented** | Held-out LM metrics and leakage checks exist; no real results, preregistered baseline comparison, or clinical/safety validation. |
| Sequence packing / streaming | **Missing** | No packed-sequence path or sharded/streaming data reader for large corpora. |
| Clinical/safety evaluation | **Missing** | No PAMHA clinical/safety evaluation result or validated safety-training pipeline is present. |
| Hardware and run scale | **Blocked by external resources / unverified** | The inspected Python environment is CPU-only; no target GPU or benchmark throughput has been established. |
| Candidate-size profiles and comparisons | **Configured; not scale-qualified** | The default policy permits configurable sizes; candidate profiles exist, while target-hardware memory/throughput and approved task quality remain unmeasured. |

In this report, **fully implemented and verified** means the stated
implementation has direct code and synthetic-test evidence; it does not mean
real-corpus training or model quality is proven. **Implemented but not
sufficiently tested** means a code path exists but the relevant target-data,
hardware, scale, or failure mode is unverified. **Partially implemented**
means important capabilities or coverage are absent. **Missing** means there
is no corresponding implemented capability/evidence in the inspected
repository. **Blocked by external resources/data** means progress requires
approved data, permissions, or hardware not present/verified here.

The assessment describes the current working tree, which was dirty at review
time, including changes to training, evaluation, tokenizer, and checkpoint
files. No clean commit hash was established; preserve this report with the
exact source revision before a future run.

## 1. Existing architecture suitability

`PAMHACore` in
[`src/pamha_core/model/transformer/`](src/pamha_core/model/transformer/)
is a randomly initialized decoder-only Transformer. It embeds token IDs,
optionally adds learned positional embeddings or applies rotary positions in
attention, runs pre-normalized residual blocks, and projects normalized
outputs to the vocabulary. The attention kernel is PyTorch scaled-dot-product
attention with `is_causal=True`. Each block has fused, bias-free QKV and
attention-output projections; a two-linear-layer feed-forward network with
biases; and configurable LayerNorm or RMSNorm. The language-model head is
tied to the input token-embedding weight.

The default configuration is 24 layers, width 1,280, 20 heads, feed-forward
width 5,120, vocabulary 21,255 and context 512, with learned position
embeddings, LayerNorm, GELU and dropout 0.1. Its exact count is **500,000,000
unique trainable parameters**. The shorter-context `model-small.json` profile
has 29 layers and exactly 601,436,160 parameters. During training, the
configured vocabulary is replaced by the tokenizer's actual vocabulary; the
default profile's `model_size_policy` validates its configured bounds after
that replacement. Its policy does not impose a 500M minimum.

**Technical conclusion:** This architecture can optimize causal next-token
likelihood and is a sound starting architecture for a small research
pretraining run. Its causal masking and output vocabulary shape align with
that objective. This conclusion is about implementation suitability, not
language ability, efficiency at scale, or mental-health quality.

**Preserve the architecture family for the requested scale investigation.**
The candidate configurations later in this report change dimensions only.
They retain tied embeddings, learned positions, pre-norm residual blocks,
standard multi-head causal attention, the existing two-linear-layer
feed-forward network, LayerNorm, GELU, and the same initialization path.
They do not require external weights or components such as GQA, SwiGLU, or a
replacement model.

### Architecture-specific readiness items

| Component | Current state | Readiness note |
|---|---|---|
| Causal attention | Implemented with PyTorch SDPA causal mode | Test coverage supports causal isolation; target-device kernels and throughput are unmeasured. |
| Query/key/value projections | One fused bias-free QKV projection; split into heads at runtime | The configured head count changes reshape, not projection parameter count. |
| Position handling | Learned embedding by default; rotary supported | Default context is 512. Rotary adds no learned parameters but needs numerical, mixed-precision, and longer-context validation before selecting it. |
| Feed-forward | Two linear layers, default `4 * width`, GELU | This is functional and consistent with the model's small baseline. |
| Normalization and biases | LayerNorm by default, RMSNorm supported | Parameter behavior is defined; alternatives have not been comparatively benchmarked. |
| Weight sharing | LM head shares the token embedding parameter | Correctly avoid double-counting the shared matrix. |
| External/pretrained weights | None in initialization path | Initialization is random; no pretrained model is required or introduced. |
| Model API/scale features | No activation checkpointing, KV cache, GQA, or distributed trainer | KV cache is primarily inference efficiency; lack of activation checkpointing and distribution constrains larger training. These are engineering gaps, not proof the current model cannot train. |

## 2. Tokenizer readiness

Tokenizer training is implemented in
[`src/pamha_core/tokenizer/training.py`](src/pamha_core/tokenizer/training.py)
and loading/encoding in
[`src/pamha_core/tokenizer/tokenizer.py`](src/pamha_core/tokenizer/tokenizer.py).
The experiment path supports independently trained SentencePiece BPE and
Unigram plus WordPiece, fits only on the approved corpus training split, and
binds candidate artifacts to the dataset identity and training-split hash.
The config in
[`configs/tokenizer-training.json`](configs/tokenizer-training.json)
compares requested vocabularies of 16K, 21,255 and 32K; BPE/21,255 matches
the default model's configured vocabulary but is not a measured winner. A
requested size is not evidence
that a corpus-trained vocabulary of that exact size has been produced.

The reserved special-token IDs are consistent across supported implementations:

| ID | Purpose | SentencePiece | WordPiece |
|---:|---|---|---|
| 0 | Padding | `<pad>` | `[PAD]` |
| 1 | Beginning of sequence | `<s>` | `[BOS]` |
| 2 | End of sequence | `</s>` | `[EOS]` |
| 3 | Unknown token | `<unk>` | `[UNK]` |

The tokenizer evaluator reports byte compression, tokens per document,
unknown-token frequency, encode throughput, normalized round-trip fidelity,
and a fixed specialist probe. These metrics provide a useful engineering
baseline. They do **not** establish adequate token fertility, vocabulary
allocation, script coverage, or language quality for PAMHA's intended
language set. In particular, a probe containing African names is not evidence
of African-language coverage. The documented normalization and SentencePiece
byte-fallback settings also need deliberate review for every intended
language/script. The corpus-preparation path does not enable SentencePiece
byte fallback by default.

**Status:** Tokenizer algorithms and artifact handling are implemented;
synthetic-only tests exist. No trained PAMHA tokenizer or real-corpus
comparison exists because there is no approved corpus in `data/`. Vocabulary
size, normalization, algorithm, and language suitability remain open until
measured on approved train/held-out text.

## 3. Corpus, mental-health data, and governance

The repository's `data/` directory contains only `.gitkeep`; there is no
prepared dataset or registered, approved general-language corpus. A
foundation model requires broad, diverse, rights-cleared language data at a
scale commensurate with the selected model. General-language text must be the
base; mental-health dialogue can at most contribute to a later, separately
governed domain or supervised conversational stage.

### Existing mental-health data leads

These are described by repository reports; their presence as a report is not
approval or successful integration.

| Lead | Evidence available in repository reports | Appropriate potential role | Current blocker |
|---|---|---|---|
| Kaggle Mental Health v1 | [`PAMHA_KAGGLE_DATASET_REPORT.md`](PAMHA_KAGGLE_DATASET_REPORT.md) describes a supplied archive inspected outside the repository. It notes mixed structured and conversational files, duplicate representations/overlap, incomplete source mapping and label semantics. | Selected conversational examples or a narrow structured task only after source-by-source clearance and adaptation. | Upstream rights, commercial AI-training authority, privacy/consent, and provenance are unresolved. The archive is not in the repository's `data/` pipeline. Its file-row total is not a unique-example or token count. |
| MentalChat16K | [`PAMHA_MENTALCHAT16K_REPORT.md`](PAMHA_MENTALCHAT16K_REPORT.md) records publisher-reported counts of 9,775 synthetic dialogues and 6,338 interview-derived Q/A pairs; PAMHA did not acquire or parse the CSV contents. | Possible separately reviewed domain/SFT candidate; not foundation pretraining and not an approved safety dataset. | Rights, participant consent, clinical-trial authority, privacy, record/group IDs, and commercial AI-training permission are unresolved, particularly for interview-derived material. |

Neither source is a complete general-language foundation corpus. Synthetic
counseling fluency does not establish accuracy or safety. MentalChat16K's
reported count is not an independently verified count. Dataset-card or
Kaggle-level license metadata alone does not clear rights in each upstream
source, sensitive record, or participant contribution. Do not acquire,
ingest, tokenize, or train these sources until the documented source-level
approval gates pass.

### Existing data pipeline

The corpus registry and preparation path record provenance/approval evidence,
extract declared text fields, screen records, generate reports and hashes,
deduplicate, split documents, and verify prepared manifests. The cleaning
code uses Unicode/whitespace normalization, regex-based PII/sensitive-content
checks, text-quality heuristics, exact normalized-text hashes, and
five-word-shingle Jaccard near-duplicate detection. Splitting is by registered
source-document group before token windows.

These are meaningful controls, but they are **heuristics**, not complete PII
discovery, rights review, clinical review, or semantic quality assurance.
The dedup and filter policies need a real-corpus review and documented
false-positive/false-negative analysis. Tests primarily exercise synthetic
fixtures. Inspection found no real corpus through which to establish
end-to-end quality or leakage behavior; some quality-filter branches and
end-to-end exact-duplicate exclusion lack dedicated test coverage.

**Versioning status:** Dataset preparation writes manifests, split files,
hashes, and reports, and verification checks integrity and approval
conditions. Hashes detect changes but are not signatures or proof of source
authority. No real immutable PAMHA dataset version exists in this checkout.
Large-corpus storage, backups, retention, access controls, and source
withdrawal behavior must be qualified before acquisition.

## 4. Training objective and optimization

The training path in
[`src/pamha_core/training/trainer.py`](src/pamha_core/training/trainer.py)
uses randomly initialized model weights. `CausalLanguageDataset` in
[`src/pamha_core/training/data.py`](src/pamha_core/training/data.py)
encodes each document with BOS/EOS, draws fixed-length contexts within one
document, and uses the next token at each position as the target. The model
computes cross-entropy over aligned target IDs; the loop backpropagates,
accumulates microbatch gradients, clips gradients, and updates with AdamW.
Warmup and cosine or constant learning-rate schedules are configurable.

**Implemented:** the autoregressive next-token objective, cross-entropy,
backpropagation, optimizer update, gradient clipping, validation logging,
random initialization, configuration validation, and CPU FP32 path.

**Limitations:**

* The default config requests 1,000 optimizer steps, batch size 16,
  accumulation 1, context 512. If run to that limit, it processes
  `1,000 * 16 * 512 = 8,192,000` target-token positions (excluding validation).
  This is a pipeline experiment budget, not foundation pretraining.
* Windows are sampled with replacement; an "epoch" is a nominal step
  calculation, not a guarantee of visiting every window once.
* Documents no longer than the configured context are excluded. There is no
  sequence packing; short-document token utilization may be poor.
* The trainer reads whole train and validation splits and tokenizes documents
  into in-memory structures. There is no streaming/sharded corpus reader,
  distributed job, or data-loader pipeline for billions of tokens.
* Mixed precision is CUDA-only; FP16 uses gradient scaling and BF16 checks
  CUDA support. The local configured runtime was PyTorch `2.15.0+cpu` with
  CUDA unavailable. No mixed-precision or GPU throughput test was possible
  from that environment.
* Activation checkpointing is available in the trainer but has no target-scale
  measurement. The current model computes dense causal attention;
  memory/throughput depend strongly on context length, batch size, dtype,
  device and SDPA kernel selection.

No actual PAMHA training was run as part of this assessment.

## 5. Batching, context, and efficiency

The current default context is 512 tokens. Dataset windows contain exactly
that many inputs and next-token targets, and do not cross document boundaries.
This keeps training targets causally aligned and avoids cross-document
contamination. The approach is appropriate for correctness tests but
does not pack multiple documents into a sequence or stream large corpora.

For a large, diverse corpus, plan source-aware sharding, deterministic
document-level shuffling, token-budget accounting, and sequence packing only
with correct boundary/masking semantics. Evaluate any longer context against
long-document data and GPU memory, rather than assuming it improves quality.
The default context is 512 tokens; the 601M initialization profile uses 128.
Increasing
context, width, or batch size raises runtime memory/work without guaranteeing
better held-out quality.

## 6. Checkpointing, resume, and reproducibility

The checkpoint implementation has a versioned format with integrity hashes,
atomic writes, model/optimizer/scheduler/scaler state, step and token counts,
RNG state, run identity, and dataset/tokenizer metadata. The run identity
protects against resuming with changed configuration or data identity.
Checkpoint roles include latest, best, periodic, and final. Synthetic tests
cover restoration, identity mismatch, corruption detection and role
management; a synthetic interrupted/resumed integration path is present.

Remaining gaps:

* A synthetic restore test is not evidence of long-run filesystem reliability,
  crash recovery, or large checkpoint retention behavior.
* CUDA RNG restoration and resume equivalence on target hardware are not
  established; cross-hardware bitwise reproducibility is not claimed.
* RNGs are seeded/captured/restored, but deterministic backend/kernel settings
  are not enabled. The training guide notes possible backend nondeterminism.
* The recorded run metadata does not fully bind source commit, accelerator,
  kernel/compiler and environment details needed for exact run reproduction.
* Checksum integrity is not a digital signature or trusted provenance.

**Status:** Functional implementation and synthetic coverage exist; target
hardware, interrupted real-run behavior, storage failure behavior and
independent reproduction remain unverified.

## 7. Evaluation readiness

Training evaluates sampled validation windows initially and periodically and
reports loss and perplexity; it records that the test split was not used for
training. The separate unseen-document evaluator checks prepared data and
checkpoint identity and reports per-token causal loss/perplexity,
next-token accuracy, token novelty, category/language/length breakdowns, and
leakage candidates. It avoids crossing document boundaries. The reports
explicitly warn that LM metrics do not establish clinical competence or
safety.

**Implemented:** validation loss/perplexity, held-out test evaluator,
provenance checks, split-leakage candidates, and synthetic evaluation tests.

**Missing or not demonstrated:** any real held-out results; a pre-registered
byte/unigram/n-gram baseline comparison; confidence intervals; an
independent, locked test set; real cross-source contamination analysis;
expert-reviewed mental-health, clinical, safety, privacy, or multilingual
evaluation; and quality gates for deciding between model sizes. The external
framework in [`PAMHA_MODEL_EVALUATION_FRAMEWORK.md`](PAMHA_MODEL_EVALUATION_FRAMEWORK.md)
is a proposal, not evidence that these evaluation suites have run.

## 8. Exact candidate scaling configurations and estimates

The default and short-context profile below are implemented dimension-only
configurations for the existing model, not trained or quality-qualified
specifications. The 600M and 750M rows remain comparison candidates. Each was counted by
constructing `PAMHACore` on PyTorch meta tensors and summing the actual
parameter shapes, avoiding large memory allocation. The requested minimum is
500 million trainable parameters. Candidate vocabulary sizes below are
explicit configuration values chosen to make the parameter counts exact.
Training enforces the minimum against the actual tokenizer vocabulary. The
default and comparison candidates use context 512; the separately named small
initialization profile uses context 128. All retain the present architecture
components.

| Candidate | Layers | Width | Heads | FF width | Vocab | Context | Exact trainable parameters |
|---|---:|---:|---:|---:|---:|---:|---:|
| Configured default | 24 | 1,280 | 20 | 5,120 | 21,255 | 512 | **500,000,000** |
| Short-context initialization profile | 29 | 1,280 | 20 | 5,120 | 24,041 | 128 | **601,436,160** |
| Mid-scale comparison | 29 | 1,280 | 20 | 5,120 | 22,535 | 512 | **600,000,000** |
| Upper-scale comparison | 26 | 1,500 | 30 | 6,000 | 31,252 | 512 | **750,000,000** |

These are exact counts for the listed dimensions and the current model
implementation, not measured tokenizer/model artifacts. The unusual exact
vocabulary sizes are deliberate arithmetic choices, not a recommendation that
those vocabulary sizes are optimal. If the selected tokenizer's actual
vocabulary differs, recompute the count and choose dimensions within the
approved model-size policy.

For the present learned-position, tied-embedding, LayerNorm architecture, let
`V` be vocabulary, `C` context, `d` width, `f` feed-forward width, and `L`
layers. The model parameter count is:

`V*d + C*d + L*(4*d^2 + 2*d*f + f + 5*d) + 2*d`

This includes attention projections, feed-forward weights and biases,
per-block LayerNorm weights/biases and final LayerNorm. The token-embedding
matrix is counted once; the tied output head is not counted twice. The
formula agrees with instantiation of the current code for these configs.

### Token, compute, model-state, storage and cost scenarios

To compare scales only, the table uses the planning document's illustrative
**30 training tokens per parameter**, dense-transformer compute estimate
`6 * parameters * tokens`, and assumed effective throughput of 25-100
TFLOP/s per accelerator with 1.5x overhead, and illustrative rental rates of
US$2-5 per accelerator-hour. These are scenario calculations, not PAMHA
throughput, a recommended token ratio, a current vendor quote, or a guaranteed
quality threshold. The 30-token/parameter budget is not automatically
appropriate for these scales or the corpus that PAMHA eventually approves.

| Candidate | Scenario tokens | Approx. compute | Time at assumed throughput | Illustrative accelerator cost | FP32 AdamW state floor* | Raw FP32 weights | Raw FP16/BF16 weights | Raw INT8 weights** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 500M | 15.0B | 45 EFLOP | 187.5-750 accelerator-hours | US$375-US$3,750 | 8.0 GB | 2.0 GB | 1.0 GB | 0.5 GB |
| 600M | 18.0B | 64.8 EFLOP | 270-1,080 accelerator-hours | US$540-US$5,400 | 9.6 GB | 2.4 GB | 1.2 GB | 0.6 GB |
| 750M | 22.5B | 101.25 EFLOP | 421.9-1,687.5 accelerator-hours | US$844-US$8,438 | 12.0 GB | 3.0 GB | 1.5 GB | 0.75 GB |

`*` The FP32 AdamW state floor uses 16 bytes/parameter for weights, gradients,
and two optimizer moments. It excludes activations, temporary attention
buffers, allocator fragmentation, CUDA context, and other process memory.
Mixed precision in this code uses autocast and does not by itself establish
that model/optimizer state fits in a specific GPU. For a rough decimal GB
display, `1 GB = 1,000,000,000 bytes`; the state floors are 7.45, 8.94 and
11.18 GiB, respectively. Inference-only weights use 4 bytes/parameter for
FP32 and 2 for FP16/BF16. `**` INT8 values are arithmetic only; no quantizer
or INT8 training path is claimed. Full resumable checkpoints may be of the
same order as model plus optimizer state and need measured filesystem sizing.

Time is `6 * P * T / effective_FLOP/s * 1.5`. Cost multiplies that
single-accelerator-equivalent time by the assumed US$2-5/hour range. This
excludes data acquisition/rights work, storage/egress, retries, tuning runs,
evaluation, engineering time, and distributed communication overhead.

### Hardware assessment

The local Python environment reported PyTorch `2.15.0+cpu`, `torch.cuda.is_available() == False`,
zero CUDA devices and no CUDA build. Windows reported an Intel Iris Xe
integrated graphics adapter; this does not establish CUDA training capacity.
No cloud GPU inventory or provider availability was inspected. Therefore the
repository has **no verified GPU capacity for the proposed run**.

Initial capacity bands below are rough planning allowances for profiling at
context 512, not minimum requirements or measured peak memory. Mixed
precision is autocast in the current trainer; model weights and AdamW state
remain FP32, so use the FP32 AdamW state floor when planning training VRAM.
Activation checkpointing is not currently exposed by the trainer.

| Candidate | State floor (GB) | Initial one-GPU planning band | Qualification |
|---|---:|---:|---|
| 500M | 8.0 | 48-80 GB | 48 GB is only a profiling hypothesis with small microbatch and measured SDPA memory; 80 GB provides more headroom. |
| 600M | 9.6 | 48-80 GB | Profile microbatch, validation, checkpoint, and activation peaks before selection. |
| 750M | 12.0 | 80 GB-class | Single-GPU fit is not established; may require activation checkpointing, lower microbatch, or a separately implemented/tested distributed path. |

The model-state floor is not the GPU requirement. A representative pilot must
measure peak allocated/reserved memory, tokens/sec, validation runtime,
checkpoint duration/size, data loading, and sustained effective FLOP/s on the
actual GPU/software stack. No exact data storage estimate is possible until
the permitted corpus and its measured bytes-per-token are known. Allow
separate protected capacity for raw sources, prepared/sharded splits,
tokenizer candidates, checkpoints, logs and backups.

These candidates are **not currently runnable evidence**: the existing local
environment has no CUDA device, the trainer has no distributed execution, and
the 500M/600M/750M configurations have not been forwarded, trained, or
memory-profiled on target hardware.

## 9. Readiness gaps and decision gates

### Blocking before a first meaningful run

1. Select the intended language and use scope and assign data/privacy/clinical
   decision owners.
2. Obtain and approve a broad, general-language corpus with complete source
   provenance, rights for the intended AI/commercial use, privacy conditions,
   and enough usable deduplicated tokens for a defined pilot.
3. Keep mental-health leads segregated; resolve source-level rights and
   safety/quality review before considering any records for later stages.
4. Produce a real immutable prepared-dataset version, reviewed deduplication
   and quality reports, explicit split isolation, and approved retention/
   withdrawal handling.
5. Train and compare tokenizer candidates on that approved train split;
   decide languages, normalization, special-token policy, and vocabulary from
   measured corpus results.
6. Identify actual CUDA hardware and qualify exact model/batch/context/
   precision memory and throughput. Keep a reproducible CPU path for tests.
7. Freeze configuration, training token budget, locked test set, simple LM
   baselines, checkpoint lineage and reproducibility metadata before training.

### Scale-specific gates

* The committed default is a 500M candidate, not an unconditional minimum.
  Apply the approved configurable policy and compare candidate sizes only
  after the approved corpus, token budget, and hardware are known.
* Confirm that useful, permitted token supply supports the chosen run; the
  30-token/parameter figures above are planning scenarios, not a rule.
* At 500M and above, the single-process/in-memory trainer is a material
  systems risk. Qualify one-device memory/throughput and data capacity first;
  propose a distributed path only as a separate, tested engineering project
  if measured evidence requires it. Model size must follow the approved
  policy rather than an unmeasured hardware constraint.
* Keep domain, instruction, safety and evaluation sources in separate
  manifests and splits. A dialogue dataset must not simultaneously be used
  for tuning, model selection, and a final evaluation claim.

## 10. Evidence and limits

This assessment inspected model/config, tokenizer, data preparation,
training, checkpoint, evaluation, tests, and existing readiness/compute
reports. Parameter-shape counts and local Python/CUDA capability were checked
programmatically. **No test suite or training job was run for this assessment**;
test coverage descriptions above are based on inspected test code and
existing documentation. No external data was fetched, no corpus was
acquired, and no model weights or checkpoints were created.

Key source references:

* Model/config: [`src/pamha_core/model/transformer/`](src/pamha_core/model/transformer/),
  [`src/pamha_core/configs/__init__.py`](src/pamha_core/configs/__init__.py),
  [`configs/default.json`](configs/default.json).
* Tokenizer: [`src/pamha_core/tokenizer/training.py`](src/pamha_core/tokenizer/training.py),
  [`src/pamha_core/tokenizer/tokenizer.py`](src/pamha_core/tokenizer/tokenizer.py),
  [`configs/tokenizer-training.json`](configs/tokenizer-training.json).
* Data: [`src/pamha_core/data/cleaning.py`](src/pamha_core/data/cleaning.py),
  [`src/pamha_core/data/preparation/`](src/pamha_core/data/preparation/),
  [`src/pamha_core/data/registry/`](src/pamha_core/data/registry/).
* Training/checkpoint: [`src/pamha_core/training/trainer.py`](src/pamha_core/training/trainer.py),
  [`src/pamha_core/training/data.py`](src/pamha_core/training/data.py),
  [`src/pamha_core/training/checkpoint/`](src/pamha_core/training/checkpoint/),
  [`src/pamha_core/training/precision.py`](src/pamha_core/training/precision.py).
* Evaluation: [`src/pamha_core/evaluation/unseen.py`](src/pamha_core/evaluation/unseen.py),
  [`docs/pamha-core-evaluation.md`](docs/pamha-core-evaluation.md).
* Tests: [`tests/test_model_architecture.py`](tests/test_model_architecture.py),
  [`tests/test_training_data.py`](tests/test_training_data.py),
  [`tests/test_checkpoint.py`](tests/test_checkpoint.py),
  [`tests/test_tokenizer.py`](tests/test_tokenizer.py),
  [`tests/test_data.py`](tests/test_data.py),
  [`tests/test_corpus_ingestion.py`](tests/test_corpus_ingestion.py).
* Related planning evidence: [`PAMHA_TRAINING_DATA_READINESS.md`](PAMHA_TRAINING_DATA_READINESS.md),
  [`PAMHA_PRETRAINING_DATA_STRATEGY.md`](PAMHA_PRETRAINING_DATA_STRATEGY.md),
  [`PAMHA_TRAINING_LIFECYCLE.md`](PAMHA_TRAINING_LIFECYCLE.md),
  [`PAMHA_COMPUTE_AND_COST_ESTIMATES.md`](PAMHA_COMPUTE_AND_COST_ESTIMATES.md).
