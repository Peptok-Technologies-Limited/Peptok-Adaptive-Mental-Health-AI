# PAMHA-Core Comprehensive Technical Audit

**Audit date:** 2026-11-09  
**Scope:** Repository contents at `136809b` (`Add held-out corpus evaluation framework`), current local checkout, read-only inspection  
**Overall finding:** PAMHA-Core has a substantial software prototype for governed data preparation, a configurable randomly initialized decoder Transformer, tokenizer training, causal training, evaluation, and inference. It is not a trained model. There is no approved corpus, trained tokenizer, model checkpoint, or model-quality evidence in this checkout. The first legitimate training run is therefore **blocked by training-data readiness**.

This audit distinguishes code paths and synthetic tests from real assets and empirical model results. Percentages and future resource estimates are planning judgments, not measurements or probabilities. No training was run and no data was acquired.

**Model-size implementation update (2026-12-06):** the previously adopted
firm 500M requirement has since been replaced by configurable inclusive
`ModelSizePolicy` bounds. The default profile remains 500,000,000 parameters,
but the default policy imposes no 500M floor; the hardware-qualification
profile retains an explicit 500M bound. Candidate profiles and benchmark
tooling now exist, but there is still no approved target hardware, policy
threshold, or quality evidence. The exact 500M/600M/750M dimensions and
planning estimates are in
[`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md);
these configurations are not model-size approvals.

## 1. Executive summary

The repository contains:

- A local SQLite source/document register, human-review evidence fields, format extraction, cleaning, duplicate screening, PII-pattern screening, deterministic document-group splitting, manifests, and integrity verification.
- BPE and Unigram through SentencePiece and WordPiece through Hugging Face Tokenizers, with tokenizer artifacts and comparative metrics.
- A configurable decoder-only Transformer with causal attention, tied token/output embeddings, deterministic random initialization, and tests for causal masking and gradients.
- A training loop with shifted targets, document-isolated windows, AdamW, warmup/cosine scheduling, gradient accumulation, clipping, CUDA mixed precision, validation, structured local logs, checkpoints, and resume support.
- A held-out evaluator, a model inference/reference serving stack, model registry code, and CPU container configuration.

However:

1. `data/` and `checkpoints/` contain only `.gitkeep`; there are no prepared splits, approved source records, trained tokenizer artifacts, or model checkpoints.
2. Corpus and model integration tests deliberately use synthetic fixtures and do not establish legal clearance, corpus-scale behavior, or model capability.
3. There is a concrete compatibility gap in the default path: corpus preparation creates a built-in SentencePiece tokenizer without a standalone tokenizer `artifact.json`; training permits that tokenizer, but unseen evaluation unconditionally calls the standalone-artifact validator. Thus a default-tokenizer training checkpoint is not accepted by the new unseen evaluator.
4. The project CI does not run the corpus-ingestion, training-data, architecture, or unseen-evaluation tests as a full suite. The local complete suite passed during this audit, but that is not equivalent to CI coverage or production qualification.
5. The repository has no mental-health benchmark results, human expert evaluations, clinical validation, safety measurements, or evidence of useful generation.

**Can PAMHA-Core legally and technically begin a real training run today using an approved dataset? NO.** The infrastructure can execute synthetic integration runs, but no approved corpus is present or evidenced. The data rights and actual source content must be established before training.

**Training-readiness classification: INFRASTRUCTURE PROTOTYPE.** It is a credible foundation for a small experimental run after the data prerequisite is met and the default-tokenizer evaluation integration is corrected and tested. It is not ready for large-scale foundation-model training.

## 2. Repository inventory

The tracked repository includes:

| Area | Contents and audit interpretation |
|---|---|
| Root entry points | `prepare_corpus.py`, `train_tokenizer.py`, `initialize_model.py`, `train.py`, `evaluate.py`, `generate.py`, and `benchmark.py` expose data/model workflows. See [`README.md`](./README.md). |
| `src/pamha_core/data/` | Registry, extraction, cleaning, splitting, preparation and CLI modules. No production data is checked in. |
| `src/pamha_core/tokenizer/` | Byte test/legacy tokenizer, SentencePiece and WordPiece wrappers, training and artifact validation. |
| `src/pamha_core/model/`, `configs/` | Transformer, initialization, model/training config classes, sample configs and JSON schemas. |
| `src/pamha_core/training/` | Dataset windows, precision selection, checkpointing, trainer and synthetic CUDA benchmark utility. |
| `src/pamha_core/evaluation/` | Validation helper, held-out unseen evaluator, and existing inference-generation contract evaluation. |
| `src/pamha_core/inference/` | Local/model-registry loading, generation, API/service, storage, security, observability and performance components. These are software surfaces, not evidence of a trained model. |
| `recommendations/`, other `src/pamha_core` packages | Separate recommendation, score, insights, verification and related platform prototypes. They must not be counted as foundation-model capability; the README explicitly describes important services as provisional or unimplemented. |
| `configs/`, `docs/`, `examples/` | Versioned schemas/configurations, implementation guidance and example clients. Examples are not production evaluation or deployment evidence. |
| `tests/` | Broad automated contract and synthetic integration coverage. The complete local suite reported **220 passed** on the audit date. |
| `.github/workflows/ci.yml`, `Dockerfile`, `compose.yaml` | Selective CI checks and a CPU inference container. They do not provision distributed model-training infrastructure. |
| `data/`, `checkpoints/` | Only `.gitkeep` files exist in the working checkout and are tracked. `deployment/state/` contains no files. |

The workspace also contains ignored development/build directories (for example `.venv`, `venv`, caches, `build` and `dist`). They are not corpus or model assets and are excluded from this audit.

## 3. Component-by-component implementation audit

| Component | Status | Evidence | Tests / verification | Outstanding work |
|---|---|---|---|---|
| Source registration and legal-review record | IMPLEMENTED BUT NOT FULLY VERIFIED | [`registry.py`](./src/pamha_core/data/registry.py#L19) stores source/document details and evidence hashes; [`preparation.py`](./src/pamha_core/data/preparation.py#L99) enforces required attestations. | Synthetic registry and ingestion tests; no real source reviewed. | Acquire sources; obtain real, accountable rights review and evidence. Software fields do not establish legal truth. |
| Corpus extraction and cleaning | IMPLEMENTED BUT NOT FULLY VERIFIED | [`extractors.py`](./src/pamha_core/data/extractors.py#L38) supports text/markup, JSON/JSONL, CSV, HTML, PDF and DOCX; [`cleaning.py`](./src/pamha_core/data/cleaning.py#L16) normalizes text. | Synthetic file-format and cleaning tests. | Test representative real files and language/domain quality; protect originals and review extraction failures. |
| PII and sensitive-content screening | PARTIALLY IMPLEMENTED | Regex identifiers, narrative markers and redaction/quarantine are in [`cleaning.py`](./src/pamha_core/data/cleaning.py#L9). The module itself says direct-identifier redaction is not comprehensive. | Synthetic examples only. | Add documented human privacy review and risk-based controls; regex screening cannot reliably identify all PII, patient material, children’s data, or sensitive narratives. |
| Exact/near-duplicate controls | IMPLEMENTED BUT NOT FULLY VERIFIED | [`cleaning.py`](./src/pamha_core/data/cleaning.py#L97) uses five-word shingles; preparation uses duplicate detection and split-group assignments. | Synthetic duplicate tests. | Validate threshold and false-positive/negative behavior on approved, representative corpora; preserve reviewer workflow for candidates. |
| Dataset splitting, versioning, manifest | IMPLEMENTED BUT NOT FULLY VERIFIED | [`splitting.py`](./src/pamha_core/data/splitting.py#L6); [`preparation.py`](./src/pamha_core/data/preparation.py#L481) computes version identity and hashes; verification checks provenance and source-document isolation. | Synthetic preparation and integrity tests. | No real prepared version exists. Add operational provenance/retention controls and test larger datasets. |
| Tokenizer implementation and training | IMPLEMENTED BUT NOT FULLY VERIFIED | [`tokenizer.py`](./src/pamha_core/tokenizer/tokenizer.py#L9), [`training.py`](./src/pamha_core/tokenizer/training.py#L335). | Synthetic tokenizer tests, including artifact and round-trip behavior. | No corpus-trained tokenizer, selected empirical winner or measured real-corpus coverage exists. |
| Decoder architecture and random initialization | COMPLETE AND VERIFIED for the small software contract only | [`transformer.py`](./src/pamha_core/model/transformer.py#L37); [`initialization.py`](./src/pamha_core/model/initialization.py#L12). | Shape, gradient, reproducible initialization, tied weights and causality tests. | No trained model, large-scale test, or evidence of linguistic capability. |
| Causal training implementation | IMPLEMENTED BUT NOT FULLY VERIFIED | [`trainer.py`](./src/pamha_core/training/trainer.py#L108); [`data.py`](./src/pamha_core/training/data.py#L26). | Synthetic interruption/resume integration test; full local suite passed. | No real-data run; correct the default-tokenizer-to-evaluator incompatibility; measure behavior at intended corpus scale. |
| Checkpoint and resume | IMPLEMENTED BUT NOT FULLY VERIFIED | [`checkpoint.py`](./src/pamha_core/training/checkpoint.py#L26) saves model, optimizer, scaler and RNG state. | Synthetic interruption/resume test. | Only local filesystem storage is evident; document trusted-checkpoint boundary and validate restore on intended hardware/software. |
| Quantitative held-out evaluation | PARTIALLY IMPLEMENTED | [`unseen.py`](./src/pamha_core/evaluation/unseen.py#L677) evaluates test documents and writes reports. | Synthetic fixtures; no real checkpoint or test corpus. | Fix tokenizer handoff for built-in tokenizer path; test real artifacts; audit leakage sensitivity and establish independent data. |
| Qualitative/clinical/safety evaluation | DOCUMENTED ONLY / NOT IMPLEMENTED as evidence | Evaluator supplies prompts and a review template; it does not supply completed expert findings. See [`pamha-core-evaluation.md`](./docs/pamha-core-evaluation.md). | No human or clinical assessment present. | Define qualified reviewers, protocols, risk thresholds, and approval criteria. |
| Inference integration | IMPLEMENTED BUT NOT FULLY VERIFIED | [`inference/generate.py`](./src/pamha_core/inference/generate.py#L17), inference registry and service modules. | Unit/contract tests; no trained PAMHA-Core checkpoint in checkout. | Load and benchmark a legitimately trained model; test real end-to-end serving, operations and safety. |
| Experiment tracking | PARTIALLY IMPLEMENTED | Trainer writes local JSONL/JSON manifests and checkpoint history. | Synthetic training test. | No remote tracking, centralized run comparison, artifact store or durable experiment operations are configured. |
| Hardware/distributed training | PARTIALLY IMPLEMENTED | CPU and CUDA paths, fp16/bf16 checks in [`precision.py`](./src/pamha_core/training/precision.py#L8). | CPU tests; no reported CUDA training run. | No distributed/multi-GPU strategy, streaming/sharded data, cluster job orchestration or measured throughput. |
| Deployment | IMPLEMENTED BUT NOT FULLY VERIFIED | CPU-only inference container in [`Dockerfile`](./Dockerfile#L1), constrained local service in [`compose.yaml`](./compose.yaml#L1). | CI builds container; no trained model is shipped or served. | Production storage, model delivery, monitoring and operational qualification remain. |
| CI/release validation | PARTIALLY IMPLEMENTED | [`ci.yml`](./.github/workflows/ci.yml#L11) runs selected inference/model-registry and recommendation checks. | Local audit test run: 220 passed. | CI omits core corpus-ingestion, training-data, architecture and unseen-evaluation tests; no training/GPU qualification job. |

## 4. Training-data and corpus readiness

### What exists

The code has a useful governance workflow:

- Source and document metadata include original location, author/rightsholder, license/version, commercial-use and AI-training permission, acquisition method/date, category, raw-file hash, reviewer, evidence reference/hash, and review details. See [`registry.py`](./src/pamha_core/data/registry.py#L42) and [`preparation.py`](./src/pamha_core/data/preparation.py#L140).
- Preparation rejects documents without explicit training permissions and evidence-backed required checks, applies source/document approval and health-content review gates, verifies raw-source hashes, extracts text, normalizes, checks quality/PII/sensitive patterns, identifies language, deduplicates, splits by source document, and emits versioned manifests. See [`preparation.py`](./src/pamha_core/data/preparation.py#L99) and [`preparation.py`](./src/pamha_core/data/preparation.py#L156).
- Verification checks manifest/file checksums, approval evidence, commercial/AI permissions, public-domain jurisdiction review, tokenizer binding, processed-text hashes and split isolation. See [`preparation.py`](./src/pamha_core/data/preparation.py#L586).
- Raw source documents are registered by path and are kept separate from generated prepared splits, as documented in [`README.md`](./README.md#L28).

### What is absent or not established

- There are no actual source documents, registry database, evidence files, prepared dataset, train/validation/test JSONL files, or model checkpoints in the tracked or working `data/` and `checkpoints/` directories.
- The governance document explicitly states no external corpus has been downloaded, registered or approved and lists prospective sources as requiring terms/provenance review: [`corpus-acquisition-governance.md`](./docs/corpus-acquisition-governance.md#L3).
- The synthetic reviewer/evidence fixture is explicitly marked “not legal clearance” in [`test_corpus_ingestion.py`](./tests/test_corpus_ingestion.py#L34).
- Public availability, a dataset’s general-purpose license label, or a Boolean approval value is not proof of commercial AI-training rights. Actual legal review is an external human responsibility; the README makes this boundary explicit at [`README.md`](./README.md#L39).
- PII handling is pattern-based and explicitly non-comprehensive. It is not a substitute for source governance, consent/authority checks, or human review.

### Required conclusion

**Can PAMHA-Core legally and technically begin a real training run today using an approved dataset? NO.**

The software can technically train when supplied with a valid prepared dataset, but this checkout contains no such dataset. A first legitimate run requires, at minimum:

1. Select and acquire only source material with documented rights for the intended commercial AI training, including exact release/version and permitted transformations.
2. Preserve original source location, author/publisher, license/version, attribution, acquisition details, source-file hash and required restriction data.
3. Complete and retain accountable human review and evidence for each source/document; verify public-domain status by relevant jurisdiction; do not infer rights from accessibility.
4. Exclude private or confidential conversations, personal medical/therapy records, unauthorized user material and children’s personal information unless separately established authority and safeguards permit it.
5. Run preparation, manually review rejection/quarantine/PII and quality reports, then verify the exact versioned manifest, split isolation and hashes.
6. Train and select a tokenizer on the approved train split, bind its version/checksum to the exact prepared dataset, and smoke-test model vocabulary compatibility.
7. Resolve the default tokenizer/evaluator compatibility issue if a held-out evaluation is part of the end-to-end acceptance gate.
8. Record a reproducible training configuration and confirm available CPU/GPU storage, memory and runtime before launching.

## 5. Tokenizer readiness

| Question | Finding |
|---|---|
| Architecture | BPE and Unigram use SentencePiece; WordPiece uses Hugging Face Tokenizers. These are ordinary software libraries trained locally, not downloaded pretrained vocabularies. |
| Special-token consistency | SentencePiece/WordPiece reserve PAD=0, BOS=1, EOS=2, UNK=3; loader checks IDs. ByteTokenizer is for tests/legacy support. |
| Corpus integration | Experiment runner verifies a prepared dataset and reads only approved train records. Artifacts record corpus/dataset identity and file checksums. |
| Evaluation | Reports byte compression, token counts, UNK rate, speed, round trips and fixed specialist-term coverage. The experiment code evaluates candidates on the same train documents used to fit them ([`training.py`](./src/pamha_core/tokenizer/training.py#L285)); these are descriptive in-sample measures, not independent generalization evidence. |
| Current readiness | **Functional tokenizer-training infrastructure; not a trained PAMHA production tokenizer.** No approved corpus or artifact exists in this checkout. |
| Selection | Config chooses BPE/21,255 to match the default profile as an initial candidate, not an experimentally selected winner. No real-corpus BPE/Unigram/WordPiece comparison has been run. |

**Verdict:** the code can train a tokenizer from a future eligible corpus. PAMHA-Core does not currently have a corpus-trained vocabulary or evidence that a specific algorithm/vocabulary is best. A tokenizer’s existence as code is not tokenizer training.

## 6. Model architecture and initialization

The model is a decoder-only Transformer with token embeddings, learned positional embeddings or rotary embeddings, causal scaled-dot-product attention, multi-head QKV projections, feed-forward blocks, residual connections, LayerNorm/RMSNorm options, tied input/output embeddings, and cross-entropy over aligned targets. See [`transformer.py`](./src/pamha_core/model/transformer.py#L37) and [`transformer.py`](./src/pamha_core/model/transformer.py#L92).

Initialization is seeded locally and initializes unique model parameters; no pretrained model weights are loaded in the training constructor. The test changes a future token and confirms earlier logits are unchanged, checks gradients and tied embeddings, and verifies seeded reproducibility: [`test_model_architecture.py`](./tests/test_model_architecture.py#L16).

Measured parameter counts from instantiating the actual configs and summing `model.parameters()`:

| Shipped configuration | Parameters | FP32 weights alone | Rough FP32 AdamW parameter/gradient/moment storage (16 bytes/parameter) |
|---|---:|---:|---:|
| [`model-small.json`](./configs/model-small.json) | 601,436,160 | 2,294.30 MiB | 9,177.19 MiB |
| Model in [`default.json`](./configs/default.json) | 500,000,000 | 1,907.35 MiB | 7,629.39 MiB |

These are parameter-state estimates only; they exclude activations, temporary attention tensors, allocator overhead, data tensors, CUDA context, checkpoint copies and runtime services. The small config has a 128-token context and default has a 512-token context. The default is width 1,280 with 24 layers and a 21,255-token configured vocabulary. Parameter-count compliance does not establish training readiness or foundation-model quality.

**What is verified:** architecture construction, shape/loss, gradients, causal mask behavior, deterministic initialization, serialization of an initial state.  
**What is not verified:** meaningful language prediction, training convergence on real data, GPU training, scaling efficiency, long-context performance or mental-health reasoning.

## 7. End-to-end training pipeline audit

Implemented path:

1. Verify the prepared manifest and ensure the training configuration’s validation fraction matches the prepared split.
2. Load train/validation documents only; build document-isolated shifted windows. Test text is not loaded by the trainer. [`trainer.py`](./src/pamha_core/training/trainer.py#L108), [`data.py`](./src/pamha_core/training/data.py#L26).
3. Instantiate the randomly initialized model and AdamW; compute shifted next-token loss; support warmup/cosine or constant learning rate, gradient accumulation, clipping and optional CUDA autocast/scaling.
4. Validate on sampled validation windows, log structured JSONL/JSON metrics, and save checkpoints containing model/optimizer/scaler/RNG plus run identity and state.
5. Resume after checking run identity and restoring checkpoint state.

**Training-readiness classification: INFRASTRUCTURE PROTOTYPE.** The trainer is credible software and the local suite includes synthetic interruption/resume coverage, but no real approved-data training has been executed. It is not a demonstrated production training pipeline or large-scale pretraining stack.

### Important integration finding

The default preparation path builds a SentencePiece tokenizer in the prepared corpus and records tokenizer metadata, but does not create a standalone tokenizer `artifact.json` ([`preparation.py`](./src/pamha_core/data/preparation.py#L498)). Training explicitly permits using that tokenizer when `tokenizer_dir` is omitted ([`trainer.py`](./src/pamha_core/training/trainer.py#L127)) and only copies `artifact.json` when one exists ([`trainer.py`](./src/pamha_core/training/trainer.py#L232)). The unseen evaluator, however, always calls `validate_tokenizer_for_dataset()` on the checkpoint directory ([`unseen.py`](./src/pamha_core/evaluation/unseen.py#L688)); that validator immediately reads `artifact.json` and requires standalone artifact metadata ([`training.py`](./src/pamha_core/tokenizer/training.py#L409)).

Therefore the documented default-tokenizer training path can produce a checkpoint that the new unseen evaluator refuses to evaluate. The independent-tokenizer path may satisfy that artifact contract. This is a **high-priority evaluation integration defect**, not evidence that the optimizer loop itself cannot train. It should be fixed and regression-tested before claiming the complete train-to-held-out-evaluation path is ready.

### Other limitations

- `CausalLanguageDataset` tokenizes all train and validation documents into in-memory tensors. It is not a streaming or sharded large-corpus loader.
- No distributed or multi-GPU optimizer/data-parallel training is implemented. No cluster/cloud job controller is configured.
- The trainer reports sampled-window validation, not a full deterministic pass over every validation token; reviewers should interpret validation metrics accordingly.
- Checkpoint restore uses `torch.load(..., weights_only=False)` in [`checkpoint.py`](./src/pamha_core/training/checkpoint.py#L46). Resume files must be trusted and protected; do not load untrusted pickle-based checkpoint files.
- The run records configuration/data/tokenizer identity and package-level version, but there is no complete environment lock, source-control commit binding, external experiment tracker or tested cross-hardware bitwise reproducibility.

## 8. Evaluation and model quality

### Implemented

- Training and validation loss/perplexity, gradient norm, learning rate, token counters, duration and GPU-memory reporting where CUDA is available.
- The new unseen evaluator scores each test document separately, computes next-token cross entropy/perplexity, top-1/top-k, category/language/length and novelty-proxy breakdowns, and records configuration and provenance.
- Exact normalized-text, sampled word-span fragment and five-word-shingle near-duplicate screening across train/validation/test.
- Optional fixed-prompt greedy generations and a pending human-review template.

### Not demonstrated

- No actual validation or test text, loss, perplexity, accuracy, generation examples, memorization report or evaluation chart exists for a trained PAMHA-Core model.
- No independent mental-health/psychology benchmark, terminology benchmark, safety benchmark, fairness study, crisis-response assessment, qualified reviewer report or clinical validation exists.
- Language-model loss does not establish language understanding, factuality, safe behavior, cultural validity, clinical competence or therapeutic efficacy.
- Novel terminology is approximated by words absent from training and by tokenizer IDs absent from training. The document-level lexical proxy does not isolate loss on those terms.
- The leakage screen is heuristic, can miss paraphrases/short overlaps, and can flag boilerplate. Near-duplicate helper returns one earlier match per later document rather than a complete all-pairs review set; the report should be treated as screening, not proof of independence.

**Evaluation readiness verdict:** useful evaluation infrastructure exists, but it has not been demonstrated on genuine held-out PAMHA-Core data/checkpoints. The default-tokenizer incompatibility above currently obstructs one normal training/evaluation route.

## 9. Compute and infrastructure readiness

### Repository evidence

- CPU training is supported and the container is intentionally CPU-only (`PAMHA_DEVICE=cpu`, fp32) in [`Dockerfile`](./Dockerfile#L4).
- CUDA selection is automatic unless CPU is forced; fp16/bf16 are restricted to CUDA, with bf16 capability checked ([`precision.py`](./src/pamha_core/training/precision.py#L15)).
- CUDA precision benchmark utility uses synthetic random tokens, and reports throughput only; it is not a corpus benchmark ([`benchmark.py`](./src/pamha_core/training/benchmark.py#L11)).
- No distributed-training implementation, cloud training configuration, run orchestrator, external checkpoint store, or reported actual GPU benchmark was found.
- Local compose has a 2-CPU/4-GB inference service limit; that is an inference reference deployment limit, not a training capacity statement ([`compose.yaml`](./compose.yaml#L22)).

### Indicative planning ranges

These ranges are estimates for planning, not measured compatibility guarantees. Actual memory depends on sequence length, batch, optimizer, implementation, CUDA kernels, and model size. The parameter-only estimates above are not full GPU-memory estimates.

| Stage | Plausible starting resource | What it can establish |
|---|---|---|
| Software smoke tests, existing 1-14M configurations, context 128-256 | CPU can execute synthetic correctness tests; these configurations are for code/infrastructure validation only, not pretraining candidates. | End-to-end mechanics and code correctness only; no pretraining-quality evidence. |
| Policy-selected pretraining candidate | The 500M/600M/750M dimension-only candidates require a qualified CUDA GPU; initial capacity planning is 48-80 GB for 500M/600M and 80 GB-class for 750M, subject to measured activation and optimizer memory. These are planning estimates, not minimum-size requirements or measured fit results. | A controlled from-scratch experiment only after approved data, tokenizer, and evaluation gates; no guaranteed capability. |
| Larger proprietary pretraining, roughly 1B-10B+ parameters and billions to tens/hundreds of billions of tokens | Multi-GPU 80-GB-class accelerator cluster or equivalent distributed memory, high-throughput storage/network, fault-tolerant orchestration and substantial compute budget. For orientation, 16 bytes/parameter of FP32 Adam-like state alone is about 16 GB per 1B parameters before activations; sharding/mixed precision alter the estimate. | A scalable model-development program, not guaranteed competitive or clinically competent behavior. |

The immediate essential infrastructure is first to secure and review a lawful,
sufficiently broad corpus, qualify the tokenizer and local pipeline, and select
an authorized model-size policy and target GPU. Synthetic CPU tests may
validate software mechanics but are not a substitute for target-hardware
measurements or a pretraining experiment. Distributed training and larger
compute should wait for evidence that data quality, tokenizer, architecture
and evaluation justify them.

## 10. Proprietary foundation-model maturity

Percentages below are evidence-weighted maturity judgments on the requested 0-100 scale. They measure implementation/evidence maturity, not capability probability. Data, empirical quality, safety and deployment receive more strategic weight than documentation.

| Dimension | Estimate | Basis |
|---|---:|---|
| A. Proprietary architecture | 25% | PAMHA has a custom, conventional small decoder Transformer implementation and configurable options, but no architecture-scale research or trained result. |
| B. Proprietary training | 20% | A random-init causal trainer exists; no approved-data training run has occurred. |
| C. Proprietary data assets | 0% | No approved, usable corpus or corpus-derived asset is present. |
| D. Tokenizer ownership | 20% | Local training/versioning code exists; no real corpus tokenizer has been trained or selected. |
| E. Training infrastructure | 25% | CPU/CUDA small-run features, logs, checkpoints and resume exist; no real run, distributed training or operational tracking. |
| F. Foundation-model capability | 0% | No trained model or capability result exists. |
| G. Mental-health specialization | 0% | No trained domain competence or benchmark evidence exists. |
| H. Safety and responsible behavior | 5% | Some data-governance and inference guardrail code exists; no learned safety evaluation, risk performance or clinical governance evidence. |
| I. Evaluation and validation | 10% | Quantitative framework and synthetic tests exist; no genuine held-out results or expert assessments. |
| J. Independent inference/deployment | 15% | Independent inference/reference API, registry and CPU container exist; no trained model is served or qualified. |
| K. Scalability | 5% | Configurable architecture and CUDA precision exist; no distributed path or scaling evidence. |
| L. Commercial readiness | 0% | No trained, evaluated, safety-reviewed, legally sourced model or validated commercial capability. |

**Overall proprietary-foundation-model journey estimate: approximately 8-10%.** The low aggregate reflects the absence of the core assets (approved data and trained model) and capability evidence. Functioning repository code is necessary, but it is a minority of the full product.

## 11. Distance from the first legitimate training run

| Minimum condition | Status |
|---|---|
| Approved training corpus with accountable provenance and commercial AI-training rights | **Outstanding; critical blocker.** |
| Verified, versioned train/validation/test corpus and integrity manifest | Implemented, but no actual dataset/version exists. |
| Tokenizer trained from the actual approved corpus | Training pipeline implemented; **not done**. |
| Compatible model configuration and random initialization | Implemented and synthetic-tested. |
| End-to-end shifted causal training and validation | Implemented and synthetic integration-tested; no real run. |
| Checkpoint save/reload/resume | Implemented and synthetic-tested; trusted-checkpoint handling required. |
| Available compute confirmed against intended corpus and config | **Unknown / not verified.** CPU path exists; no production hardware benchmark. |
| Reproducible configuration and logs | Partially present locally; software/hardware/source revision capture is incomplete. |
| Held-out evaluation after training | Evaluator exists but must be fixed/tested for default built-in tokenizer path; no data/checkpoint. |

**Distance estimate:** approximately **70% of the small-run software scaffolding is implemented**, but only around **40-45% of the end-to-end first-run prerequisites are complete** when rights-cleared data, corpus-bound tokenizer and compute confirmation are counted as essential gates. These are weighted estimates, not measured progress. A missing lawful corpus is a hard stop, not a minor percentage gap.

### Recommended order and effort

1. Resolve and test the tokenizer/evaluator handoff and close the focused CI coverage gaps: **1-3 engineering days**.
2. Acquire candidate data, get legal/rights review, verify provenance/permissions and conduct privacy/content review: **schedule-dependent; likely weeks to months**, with substantial non-engineering reviewer time. No honest duration can be guaranteed before sources are selected.
3. Prepare, inspect and sign off an initial versioned corpus: **2-5 engineering days** once source records and approvals are ready.
4. Train/compare real tokenizer candidates and select from corpus metrics: **1-3 engineering days**, plus compute/runtime and review.
5. Run a small controlled training experiment, checkpoint/resume test and held-out evaluation: **1-3 engineering days** after all prior gates, plus training wall time.

These estimates assume a small pilot corpus, existing local code and an already available compatible workstation/GPU. They do not include legal review duration, licensing negotiation, large-scale data acquisition or foundation-model pretraining.

## 12. Gap to a fully fledged proprietary mental-health foundation model

### Horizon 1 — First trainable PAMHA-Core prototype

- **Capabilities:** random-init decoder trains on approved data, records a reproducible run, resumes, and scores a genuinely held-out split.
- **Engineering:** fix tokenizer handoff, add end-to-end acceptance test, check actual hardware, document trust boundaries and preserve exact artifacts.
- **Data:** small, diverse, rights-cleared seed corpus with source-level approvals, privacy/content review and adequate split sizes.
- **Infrastructure:** CPU or single modest GPU, local durable storage, environment lock, structured logs and manual monitoring.
- **Evaluation:** validation/test loss, leakage review, basic qualitative review, known limits.
- **Risks:** corpus too small or imbalanced; random-init model may generate mostly incoherent text; validation uncertainty; legal rights unresolved.
- **Indicative effort/resources:** weeks of calendar time dominated by source selection and review; about 1-3 engineering weeks after data is ready; small workstation/GPU.
- **Completion criteria:** reproducible training from random weights on a verified corpus, tokenizer/model version binding, recoverable checkpoint, untouched test evaluation, documented no-clinical-competence claim.

### Horizon 2 — Credible proprietary mental-health language model

- **Capabilities:** robust general language modeling plus measurable mental-health education terminology/context performance; not automatically a clinical product.
- **Engineering:** improve architecture/training stability, data pipeline throughput and monitoring; domain/task evaluation, adversarial and safety testing, model cards and governed releases.
- **Data:** substantially larger, legally clear general-language and specialist corpus with balanced languages/cultures, expert-curated mental-health content, documented provenance and deduplication.
- **Infrastructure:** measured multi-GPU or high-memory single-node training, artifact storage, run tracking, backup and reproducible evaluation.
- **Evaluation:** independent benchmarks, qualified mental-health reviewers, bias/cultural assessment, memorization/privacy analysis, safety protocol and regression suite.
- **Risks:** high data/compute cost; quality/rights mismatches; false confidence in proxy metrics; harmful or unsupported generation.
- **Indicative effort/resources:** multi-quarter research/engineering effort and dedicated domain/legal/safety staff; tens to hundreds of millions of parameters and billions-ish of carefully managed tokens are illustrative research scales, not guarantees.
- **Completion criteria:** repeatable improvement on pre-registered independent benchmarks and reviewer criteria, with safety failures understood/mitigated and clear deployment limitations.

### Horizon 3 — Fully fledged proprietary foundation model

- **Capabilities:** broadly useful, scalable, independently controlled model with demonstrated general/domain performance across languages, tasks and applications.
- **Engineering:** mature distributed pretraining, data lifecycle and deletion/rights processes, evaluation and safety gates, serving optimization, observability, incident response, versioning and rollback.
- **Data:** very large, diverse, maintained, commercially licensed/owned corpus, potentially billions to tens/hundreds of billions of tokens depending on target scale and quality.
- **Infrastructure:** accelerator cluster, high-throughput parallel storage/network, orchestration, fault tolerance, checkpoint sharding/retention and operational security.
- **Evaluation:** rigorous independent general-language/domain/safety/fairness assessments, human expert studies and continuing post-deployment monitoring. Clinical claims require a separate validation and regulatory analysis.
- **Risks:** capital and energy expenditure, inadequate data rights/quality, memorization, harmful failure modes, cultural undercoverage, model lifecycle and liability.
- **Indicative effort/resources:** a multi-year, cross-functional program; roughly 1B-10B+ parameters and large multi-GPU compute are planning examples only. A competitive foundation model cannot be promised from this repository or a small pilot dataset.
- **Completion criteria:** audited rights and data lifecycle, repeatable scale training, pre-specified quality/safety thresholds independently met, secure independent inference, lifecycle operations and an approved commercial claim scope.

## 13. Prioritized gaps, risks and technical debt

| Priority | Finding and evidence | Consequence | Blocks first run? | Blocks long-term development? | Recommended resolution |
|---|---|---|---|---|---|
| CRITICAL BLOCKER | No approved corpus, registry or prepared dataset in checkout; only `data/.gitkeep`; governance doc says none approved ([governance](./docs/corpus-acquisition-governance.md#L3)). | Training on an approved PAMHA dataset cannot begin; synthetic data would not satisfy the goal. | **Yes** | **Yes** | Secure source-specific rights, approval evidence, privacy review and prepare a verified first corpus. |
| HIGH PRIORITY | Default built-in tokenizer training path produces no standalone artifact, while unseen evaluator requires one ([preparation](./src/pamha_core/data/preparation.py#L498), [trainer](./src/pamha_core/training/trainer.py#L129), [evaluator](./src/pamha_core/evaluation/unseen.py#L688), [validator](./src/pamha_core/tokenizer/training.py#L409)). | Normal default training output can fail held-out evaluation, breaking the expected end-to-end pipeline. | Not for optimizer execution; **yes for complete evaluated run** | Yes | Align default and standalone tokenizer artifact/provenance contracts; test both training modes through evaluator. |
| HIGH PRIORITY | No real tokenizer or model checkpoint; data and checkpoint directories are placeholders. | No evidence of actual training, language ability, domain fit or performance. | **Yes** (first run requires the data and tokenizer) | **Yes** | Train only after data gate; maintain explicit experiment and release boundaries. |
| HIGH PRIORITY | Privacy detection is pattern-based and explicitly incomplete ([cleaning](./src/pamha_core/data/cleaning.py#L44)). | Sensitive narratives, indirect identifiers and minors’ data could evade automated screening. | Requires human-approved data checks | **Yes** | Maintain source controls, qualified privacy review, quarantine procedures and incident/retention policies; never treat regex success as proof of de-identification. |
| HIGH PRIORITY | No independent mental-health, safety, bias, cultural or clinical evaluation evidence. | Cannot support claims of competence or safe care-related behavior. | No for technical smoke run; yes for domain claims | **Yes** | Establish specialist evaluation and safety gates before capability/deployment claims. |
| HIGH PRIORITY | CI does not exercise core corpus/trainer/unseen evaluation tests as a full suite ([CI](./.github/workflows/ci.yml#L27)). | Regressions in critical model-development paths can merge without CI detection. | No, but weakens assurance | **Yes** | Add focused tests and a full supported dependency/test job; add real accelerator CI only when appropriate. |
| MEDIUM | Tokenizer candidate metrics evaluate on the same train documents used to fit each candidate ([tokenizer training](./src/pamha_core/tokenizer/training.py#L285)). | Aggregate compression/speed/round-trip results describe training distribution and can overstate representativeness. | No | Yes | Add a separately held-out, approved tokenizer comparison set and keep specialist probes clearly distinct. |
| MEDIUM | Data tensors for all train/validation documents are materialized in memory ([data](./src/pamha_core/training/data.py#L29)). | Limits corpus scale and may exhaust RAM before GPU memory becomes limiting. | No for small corpus | Yes | Profile real corpus; add streaming/sharded or indexed storage when needed. |
| MEDIUM | Resume uses pickle-capable `weights_only=False` ([checkpoint](./src/pamha_core/training/checkpoint.py#L50)). | Loading a maliciously replaced checkpoint can execute unsafe deserialization behavior. | No for trusted local runs | Yes | Treat checkpoints as trusted-only, protect storage/access, and consider a safer format/strict validation. |
| MEDIUM | No distributed training or external training orchestration found. | Larger models/corpora cannot be efficiently trained or recovered at scale. | No for small run | **Yes** | Defer until prototype results justify work; then design sharding, orchestration and checkpoint storage. |
| MEDIUM | Held-out leakage detection is heuristic and near-duplicate candidate output is not exhaustive. | “No candidates” is not proof of independence; candidate list may not show every pair. | No | Yes | Add explicit manual review and independent provenance checks; improve exhaustive/clustered candidate analysis before publishing a claim. |
| MEDIUM | Reproducibility metadata does not bind a complete environment lock/source commit/hardware for every run. | Exact rerun/comparison may be difficult across package and hardware changes. | No, but weakens experiment | Yes | Capture source revision, dependency lock, hardware/driver, deterministic settings and immutable artifact hashes. |
| LOW / MEDIUM | Repository-wide Ruff check reports 254 findings; a focused `F,I` check over model/data/tokenizer/training/evaluation entry points reported 8 findings, including import ordering and F821 reports in `training/benchmark.py`. | Broad lint debt reduces signal; CI intentionally uses narrower selectors and excludes many core modules. | No immediate data gate | Medium | Triage findings by changed code and runtime evidence; do not equate style findings with model failure. |
| LOW | Local/container deployment is CPU-only and constrained; this is suitable as a reference service, not training infrastructure. | Cannot infer production throughput or scale. | No | Medium | Benchmark with an actual trained checkpoint and workload before production sizing. |

### Test and lint facts

- Full local test command during this audit: **220 passed in 24.57s**.
- Whole-repository Ruff command: **254 findings**; this includes existing/style-rule findings across unrelated packages.
- Focused core `F,I` selector command: **8 findings**. This audit did not edit implementation code or attempt to repair baseline lint.
- CI has selected tests, not the complete local suite; the corpus-ingestion and new unseen-evaluation tests are absent from its listed pytest selectors.

## 14. Dependency-aware development roadmap

Effort estimates below are engineering effort, except where source/legal review is explicitly called out. Calendar time depends on external rights holders, reviewers, data access, compute procurement and approvals.

| Phase | Objective and main tasks | Dependencies | Deliverables and acceptance criteria | Estimated effort / primary risks |
|---|---|---|---|---|
| 1. Close immediate training-readiness gaps | Fix default-tokenizer artifact/evaluation contract; add integration tests for built-in and standalone tokenizers; broaden CI around corpus/trainer/evaluator; document trusted checkpoint and run metadata. | Existing implementation. | Both tokenizer routes train, save and pass held-out evaluator setup on synthetic fixtures; tests run in CI. | 1-3 engineering days. Risk: divergent artifact formats and test mocks hiding real behavior. |
| 2. Acquire, approve and prepare first corpus | Select sources; verify exact commercial AI rights, attribution, jurisdiction, consent and privacy; register evidence; prepare, review quarantine and composition. | Legal/rights holders and subject/privacy reviewers. | Approved versioned manifest; audited source/document records; no unreviewed content; train/validation/test source isolation. | 2-8+ weeks calendar may be reasonable planning range, highly dependent on rights. Legal and acquisition lead time is unknown. |
| 3. Train and compare real tokenizer candidates | Run BPE/Unigram/WordPiece vocabulary grid against approved version; evaluate on a held-out approved split and fixed specialist probes; review and select. | Phase 2 corpus and Phase 1 integration. | Reproducible candidate artifacts, report, selection rationale and artifact checksum. | 1-3 engineering days plus compute/review. Risk: tiny or unrepresentative corpus makes all comparisons misleading. |
| 4. Complete and verify end-to-end training pipeline | Validate exact data/tokenizer binding, memory/runtime, train/validation correctness, checkpoint save/resume, environment capture, and eval compatibility. | Phases 1-3. | Repeated synthetic and small approved-data integration runs; test split untouched; one-command run procedure. | 2-5 engineering days. Risk: real corpus shape reveals memory/quality issues absent from synthetic tests. |
| 5. Conduct first controlled random-initialization run | Freeze config, seed, data/tokenizer/model identity; run small model; monitor loss, validation, resources and checkpoints; stop on integrity issues. | Approved corpus, selected tokenizer, confirmed compute. | Signed run manifest and checkpoint; logs show finite optimization and reproducible recovery; no claim beyond measured result. | 1-3 engineering days plus run wall time. Risk: no capability gain from small data/compute. |
| 6. Establish evaluation and reproducibility | Fix held-out pipeline; pre-register metrics; review leakage; compare controlled baselines; preserve environment/source/model/data identities; run human quality review. | Phases 4-5 and sufficient held-out examples. | Versioned quantitative reports, confidence/context/limitations, reviewer records; no clinical overclaim. | 1-3 engineering weeks including review design. Risk: test set too small or not independent. |
| 7. Develop mental-health domain competence | Curate expert-approved psychoeducation, emotional literacy, psychology and culturally grounded material; design task benchmarks; perform specialist review and controlled training experiments. | Credible general training baseline and Phase 2 governance. | Measurable gains on independent domain tasks with reviewer-defined safety boundaries. | Several months or longer; needs mental-health, language/cultural and data-governance expertise. |
| 8. Improve scale, capability and safety | Scale only after quality evidence; profile accelerator training; improve data throughput, stability, evaluation, red-teaming and safety procedures. | Phases 6-7 and funded compute/data program. | Scaling curves, reproducible larger runs, safety/fairness reports and release gates. | Quarters to years depending ambition. Risk: compute/data cost without useful performance. |
| 9. Integrate with PAMHA Inference and wider ecosystem | Package compatible tokenizer/model manifests; serve controlled generation; establish model compatibility, auth, observability, rollback and domain-specific request boundaries. | A trained model and approved evaluation/release gate. | Independently operated deployment with tested model-version lifecycle and measured performance. | 2-8 engineering weeks plus operational review. |
| 10. Enterprise model operations and commercial readiness | Establish license audits, privacy/retention/deletion, model/version governance, incident response, capacity planning, security, customer terms and continual evaluation. | Stable model, evaluation and deployment. | Operational controls audited; commercial claims match verified model evidence and jurisdictional obligations. | Multi-quarter ongoing program; legal/security/operations staffing is essential. |

**Shortest credible path:** Phase 1 in parallel with lawful source acquisition/review; then Phase 2; only then Phase 3 and a small Phase 4/5 run. Do not spend on large-scale compute before the data and measured small-run quality justify it.

## 15. Final executive scorecard

| Assessment | Finding |
|---|---|
| Repository implementation maturity | Solid early engineering prototype; multiple distinct PAMHA service packages are present. |
| Data pipeline maturity | Governance-oriented implementation exists; no operational approved corpus. |
| Approved training corpus readiness | **0 / not ready**. |
| Tokenizer readiness | Training software exists; no production/corpus-trained tokenizer. |
| Model architecture readiness | Small configurable random-init Transformer is implemented and synthetic-tested. |
| Training pipeline readiness | Infrastructure prototype; not demonstrated on approved data. |
| Evaluation readiness | Quantitative evaluator implemented; synthetic-only; default-tokenizer handoff defect remains. |
| Compute readiness | CPU and CUDA code paths; actual target hardware unknown; no distributed training. |
| First training run readiness | **Blocked** by corpus and tokenizer; run/evaluation interface needs closure. |
| Proprietary model maturity | Approximately 8-10% overall by weighted evidence estimate. |
| Mental-health specialization maturity | No demonstrated model specialization. |
| Safety and validation maturity | Data safeguards are partial; no model safety/clinical validation. |
| Independent deployment readiness | Reference API/container/registry code exists; no trained PAMHA model is deployed. |
| Commercial foundation-model readiness | **Not ready**; no trained model, performance evidence, safety validation or approved data asset. |

### Direct answers

1. **What has PAMHA-Core genuinely achieved?** It has built substantial software infrastructure for governed corpus preparation, tokenizer training, random-init Transformer construction, small causal training, checkpointing, evaluation and independent inference surfaces. The 220 passing local tests support software contracts, mostly with synthetic fixtures.
2. **Single biggest obstacle to first real training?** No legally approved, provenance-verified corpus is present.
3. **What percentage of first-run infrastructure is complete?** About **70% of software scaffolding**, but only **40-45% of weighted end-to-end prerequisites**. Data approval and a corpus-trained tokenizer are hard gates.
4. **What percentage of the overall foundation-model journey is complete?** About **8-10%** by weighted maturity evidence. This is an expert estimate, not a measured KPI.
5. **Is PAMHA-Core a model, architecture, training framework, or combination?** It is an **early-stage combination**: a model architecture implementation plus training/data/tokenizer/evaluation infrastructure. It is not currently a trained language model.
6. **What must happen next?** Close the tokenizer/evaluation integration gap while acquiring, legally reviewing and preparing the first approved corpus; then train/compare the tokenizer and run a controlled small experiment.
7. **What should we avoid spending on now?** Large distributed compute, broad commercial claims, model scaling, or custom pretraining infrastructure before rights-cleared data, small-run results and independent evaluation demonstrate a reason to scale.
8. **Most realistic path to a genuinely proprietary mental-health foundation model?** Establish legally durable data rights and diverse expert-reviewed datasets first; prove a small random-init training/evaluation loop; iterate against independent general/domain/safety benchmarks; scale compute and model only when measured quality and data justify it; then qualify independent serving and commercial operations.

## 16. Evidence appendix and limitations

### Primary source evidence

- Architecture and causal mechanism: [`transformer.py`](./src/pamha_core/model/transformer.py#L37), [`transformer.py`](./src/pamha_core/model/transformer.py#L92), [`initialization.py`](./src/pamha_core/model/initialization.py#L12).
- Config and training constraints: [`configs/__init__.py`](./src/pamha_core/configs/__init__.py#L11), [`configs/default.json`](./configs/default.json), [`configs/model-small.json`](./configs/model-small.json).
- Data provenance and approval: [`registry.py`](./src/pamha_core/data/registry.py#L42), [`preparation.py`](./src/pamha_core/data/preparation.py#L99), [`preparation.py`](./src/pamha_core/data/preparation.py#L586).
- Cleaning limitations: [`cleaning.py`](./src/pamha_core/data/cleaning.py#L9).
- Tokenizer candidate training and verification: [`tokenizer.py`](./src/pamha_core/tokenizer/tokenizer.py#L9), [`training.py`](./src/pamha_core/tokenizer/training.py#L183), [`training.py`](./src/pamha_core/tokenizer/training.py#L335), [`training.py`](./src/pamha_core/tokenizer/training.py#L409).
- Training and recovery: [`trainer.py`](./src/pamha_core/training/trainer.py#L108), [`data.py`](./src/pamha_core/training/data.py#L26), [`checkpoint.py`](./src/pamha_core/training/checkpoint.py#L26).
- Evaluation boundaries: [`unseen.py`](./src/pamha_core/evaluation/unseen.py#L164), [`unseen.py`](./src/pamha_core/evaluation/unseen.py#L677), [`pamha-core-evaluation.md`](./docs/pamha-core-evaluation.md).
- Data status: [`corpus-acquisition-governance.md`](./docs/corpus-acquisition-governance.md#L3), [`README.md`](./README.md#L28), [`data/.gitkeep`](./data/.gitkeep), [`checkpoints/.gitkeep`](./checkpoints/.gitkeep).
- Test and CI scope: [`test_model_architecture.py`](./tests/test_model_architecture.py#L16), [`test_corpus_ingestion.py`](./tests/test_corpus_ingestion.py#L64), [`test_unseen_evaluation.py`](./tests/test_unseen_evaluation.py#L26), [`ci.yml`](./.github/workflows/ci.yml#L27).

### Verification performed

- Repository status was clean before writing this report; current commit was `136809b`.
- `python -m pytest -q`: **220 passed**.
- Parameter counts were calculated by instantiating the actual model with each shipped model configuration and summing trainable parameter tensor sizes.
- Repository-wide Ruff check: 254 reported findings; focused core lint check also reported findings as noted above.
- No corpus download, model training, external benchmark, GPU test, or credential inspection was performed.

### Assumptions and limitations

- A repository audit cannot independently validate external rights-holder claims or the legal meaning of a license; no real approvals were available for examination.
- No customer, deployment, compute-provider or source-acquisition environment was audited beyond tracked repository content and the current local presence/absence of data/checkpoint files.
- Memory and scale ranges are engineering estimates. Actual training throughput and total cost require hardware-specific benchmark runs after data readiness.
- The maturity percentages are weighted expert judgments. They should be replaced by milestone evidence as the project progresses.
