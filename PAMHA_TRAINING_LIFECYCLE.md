# PAMHA training lifecycle

**Status:** Proposed stage gates. No data acquisition, training, or deployment is authorized by this document.

## Repository baseline and non-negotiable boundary

The repository already has a configurable randomly initialized decoder Transformer, tokenizer training from corpus text, human-approved corpus ingestion, deterministic document splits, causal training with validation-only monitoring, format-v2 checkpoint/resume support, and an unseen-document evaluator. The implemented path is a **single-process experimental pipeline**, not a distributed pretraining system. There is no approved external corpus, trained checkpoint, or evidence of useful model capability or mental-health understanding in the checkout.

The target is a proprietary PAMHA language model whose development combines
broad-language foundation training, a measured mental-health share in that
foundation, higher-concentration domain-adaptive pretraining (DAPT), and
separate post-training/alignment. Do not treat chatbot fine-tuning as a
substitute for either pretraining stage. Conversational behavior is a
downstream capability, evaluated separately from mental-health knowledge.

Continue the strategic constraint: PAMHA weights, tokenizer, and all training stages originate in PAMHA. Ordinary software frameworks and kernels may be used. No pretrained checkpoint or embedding initialization may enter any PAMHA lineage. Any external text source—including model-generated text—must separately pass corpus rights, privacy, quality, and provenance review.

## Stage gates

| Stage | Work and repository relationship | Exit evidence required before proceeding |
|---|---|---|
| **0. Strategy and ownership** | Approve exact initial languages, audiences, intended uses, model-size ceiling, risk posture, accountable owners, and non-goals. Keep PAMHA as the foundation/API product and Peptok as a client application. | Signed scope, roles, data stewardship and clinical/safety governance; explicit from-scratch prohibition on pretrained parameter assets. |
| **1. Source acquisition and governance** | Extend existing source review only after identifying rights-cleared general-language, domain, multilingual and conversational sources. No acquisition until reviewer approval. | Every source has exact version, provenance, item-level licence/permission evidence, commercial/AI-training approval, privacy/ethics decision, and a recorded reviewer. |
| **2. Cleaning, deduplication, and dataset versioning** | Reuse the existing approval-gated registry/preparation pipeline. Add source-aware, person/trial-aware and cross-stage duplicate analysis where needed. Split documents before windows. | Immutable manifest and hashes; no unresolved disallowed sources; duplicate/leakage disposition; language/category/quality/PII reports; train/validation/test isolation verified. |
| **3. Tokenizer development** | Reuse BPE/Unigram/WordPiece comparison; expand metrics for language-level fertility and script preservation. Train only on approved training documents. | Selected tokenizer with its own immutable hash/version, documented normalization and special IDs, coverage and held-out segmentation review, and no leakage from validation/test. |
| **4. Base architecture and systems qualification** | Retain decoder family and random initialization. The current single-machine trainer has configurable resource settings, worker loading, activation checkpointing, CUDA OOM microbatch retry, and periodic checkpoint retention. Streaming, KV cache, and distributed support remain separate future work and are not part of this phase. | Causal/gradient/device tests; reproducible initialization; checkpoint-resume test; determinism statement; memory/performance benchmarks on target hardware; architecture/config and license inventory. See the [compute and scalability guide](docs/architecture/PAMHA_COMPUTE_AND_SCALABILITY.md). |
| **5. Initial experiments** | Start with tiny synthetic software tests, then approved data pilots at multiple sizes. Compare tokenizers, model sizes, context, precision, optimizer and sample ratios. | Finite/stable loss; train and validation curves; held-out data lower loss than pre-registered simple baselines; no leakage; measured tokens/sec, VRAM and checkpoint costs; independent review of experiment quality. |
| **6. Stage A foundation pretraining** | Select size only after measured token inventory and scaling pilots. Train from fresh random weights on broad general-language data with an experimentally selected, approved mental-health share; lock tests. | Run manifests bind code/config/data/tokenizer/seed/mixture; checkpoint lineage; general-language and mental-health knowledge reports; no unauthorized data, instability or leakage; independent reproduction. |
| **7. Stage B DAPT** | Continue from the Stage A PAMHA checkpoint using a separately approved, higher-concentration mental-health and psychology corpus. Measure mixtures and use broad-language replay where needed to control forgetting. | Domain knowledge improves over Stage A without unacceptable general-language regression; stage-specific lineage, held-out tests and subject-matter sign-off. |
| **8. Post-training and alignment** | Run SFT with curated instructions and expert-reviewed conversations. Evaluate qualified preference optimization (such as DPO) only if justified; RL is not a first-release prerequisite. Train uncertainty, boundaries, and qualified-human handoff behavior. | Independent behavior review, reliable uncertainty/handoff behavior, clean splits, privacy review, and documented regressions; conversational fluency is not evidence of domain knowledge. |
| **9. Safety and evaluation** | Treat safety/evaluation as a dedicated layer. Use independent expert reviews, locked test and red-team suites, and ongoing release monitoring; training examples and evaluation sets have separate manifests. | Safety/fairness/reliability/boundary thresholds set in advance; critical failure blocks promotion; accountable clinical/safety governance accepts residual risks and response plans. |
| **10. Research infrastructure and release** | Reproduce accepted experiments with manifests, measured resource use, checkpoint recovery and model registry; only then promote through the runtime/API boundary. | Reproducible report, licensing/provenance record, security and safety approvals, operational testing, rollback, model card/limitations, and formal release decision. |

## Training-run controls

Every run should record:

- architecture name/version, complete config, parameter count, initialization method/seed, source-code commit, and software/hardware/kernel versions;
- ordered dataset manifests, split hashes, source/license and review status, deduplication result, tokenizer hash/version, exact number of consumed tokens and sampling policy;
- optimizer, schedule, batch/accumulation, precision, clipping, checkpoints, RNG states, validation events, elapsed time, memory, and error/restart events;
- parent model checkpoint and stage if continuing from a PAMHA checkpoint; otherwise an explicit fresh initialization marker;
- the exact list of evaluation sets used for prompt/model selection, never merely a dataset name.

Every prepared corpus must first pass the signed schema-v7 dataset gate:
source/document provenance and permitted-use decisions, a structured privacy
and de-identification assessment, the versioned poisoning screen, current
three-authority approval for the exact training purpose, split/file integrity,
and documented least-privilege storage controls. Preparation and training both
require `PAMHA_DATASET_MANIFEST_KEY` and its key ID from an external secret
manager; never store the key with the data. Pattern-based privacy and poisoning
screens are heuristic and do not replace qualified review. The local CLI does
not set filesystem ACLs or authenticate reviewer identities.

Reserve final tests before training starts. Do not generate overlapping windows before the document/source split. Do not tune against the final test set. Re-running after a changed manifest or tokenizer must create a new run identity.

## Training acceptance policy

Training loss decline is a necessary optimization signal, not proof of language understanding or mental-health quality. At the foundation stage require:

1. Stable, finite optimization and auditable run/checkpoint continuity.
2. Lower held-out token loss than a pre-registered byte/unigram or small n-gram baseline on the same text and tokenizer convention.
3. No unexplained train/validation divergence; thresholds are set using pilot curves before the full run.
4. Reproducible scaling evidence across at least two model sizes or compute budgets.
5. Zero unresolved exact document overlap and explicit disposition of all near-duplicate candidates.
6. A complete data/source-rights inventory and no unapproved training examples.
7. Pre-registered mental-health knowledge evaluations showing measurable capability beyond simple baselines, reported alongside—not substituted for—broad-language results.

At domain/conversation stages, use separate content and safety acceptance criteria in [`PAMHA_MODEL_EVALUATION_FRAMEWORK.md`](PAMHA_MODEL_EVALUATION_FRAMEWORK.md). The clinical and safety decision-makers must set numerical cutoffs before seeing candidate results. Do not retro-fit a passing threshold after results arrive.

## Current limits to address before scale

- `src/pamha_core/training/trainer.py` is local single-process training; no distributed job orchestration is implemented.
- `CausalLanguageDataset` samples windows in memory and is appropriate for tests/small local corpora; a multi-billion-token streaming/sharded loader is required for large corpora.
- The trainer reports useful run/validation/checkpoint history but must be profiled for large-run throughput, data-loader behavior, and reproducibility on target hardware.
- KV-cache inference and GQA are not implemented. Activation checkpointing is available in the training path, but its memory/throughput trade-offs remain unverified at target scale.
- The local SQLite registry, files, and WSGI server are single-host reference infrastructure, not hosted multi-tenant operations.

## Existing implementation references

- [`docs/pamha-core-corpus-ingestion.md`](docs/pamha-core-corpus-ingestion.md)
- [`docs/pamha-core-tokenizer.md`](docs/pamha-core-tokenizer.md)
- [`docs/pamha-core-model.md`](docs/pamha-core-model.md)
- [`docs/pamha-core-training.md`](docs/pamha-core-training.md)
- [`docs/pamha-core-evaluation.md`](docs/pamha-core-evaluation.md)
- [`docs/pamha-inference-model-registry.md`](docs/pamha-inference-model-registry.md)
