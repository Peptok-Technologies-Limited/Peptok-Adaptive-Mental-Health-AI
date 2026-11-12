# PAMHA training lifecycle

**Status:** Proposed stage gates. No data acquisition, training, or deployment is authorized by this document.

## Repository baseline and non-negotiable boundary

The repository already has a configurable randomly initialized decoder Transformer, tokenizer training from corpus text, human-approved corpus ingestion, deterministic document splits, causal training with validation-only monitoring, format-v2 checkpoint/resume support, and an unseen-document evaluator. The implemented path is a **single-process experimental pipeline**, not a distributed pretraining system. There is no approved external corpus, trained checkpoint, or evidence of useful model capability in the checkout.

Continue the strategic constraint: PAMHA weights, tokenizer, and all training stages originate in PAMHA. Ordinary software frameworks and kernels may be used. No pretrained checkpoint or embedding initialization may enter any PAMHA lineage. Any external text source—including model-generated text—must separately pass corpus rights, privacy, quality, and provenance review.

## Stage gates

| Stage | Work and repository relationship | Exit evidence required before proceeding |
|---|---|---|
| **0. Strategy and ownership** | Approve exact initial languages, audiences, intended uses, model-size ceiling, risk posture, accountable owners, and non-goals. Keep PAMHA as the foundation/API product and Peptok as a client application. | Signed scope, roles, data stewardship and clinical/safety governance; explicit from-scratch prohibition on pretrained parameter assets. |
| **1. Source acquisition and governance** | Extend existing source review only after identifying rights-cleared general-language, domain, multilingual and conversational sources. No acquisition until reviewer approval. | Every source has exact version, provenance, item-level licence/permission evidence, commercial/AI-training approval, privacy/ethics decision, and a recorded reviewer. |
| **2. Cleaning, deduplication, and dataset versioning** | Reuse the existing approval-gated registry/preparation pipeline. Add source-aware, person/trial-aware and cross-stage duplicate analysis where needed. Split documents before windows. | Immutable manifest and hashes; no unresolved disallowed sources; duplicate/leakage disposition; language/category/quality/PII reports; train/validation/test isolation verified. |
| **3. Tokenizer development** | Reuse BPE/Unigram/WordPiece comparison; expand metrics for language-level fertility and script preservation. Train only on approved training documents. | Selected tokenizer with its own immutable hash/version, documented normalization and special IDs, coverage and held-out segmentation review, and no leakage from validation/test. |
| **4. Base architecture and systems qualification** | Retain decoder family and random initialization. Implement and version optimization, checkpointing, data streaming, instrumentation, KV cache, distributed support as justified. | Causal/gradient/device tests; reproducible initialization; checkpoint-resume test; determinism statement; memory/performance benchmarks; architecture/config and license inventory. |
| **5. Initial experiments** | Start with tiny synthetic software tests, then approved data pilots at multiple sizes. Compare tokenizers, model sizes, context, precision, optimizer and sample ratios. | Finite/stable loss; train and validation curves; held-out data lower loss than pre-registered simple baselines; no leakage; measured tokens/sec, VRAM and checkpoint costs; independent review of experiment quality. |
| **6. Foundation pretraining** | Select size only after measured token inventory and scaling pilots. Train from fresh random weights on approved broad general-language mixture; keep the test set closed. | Run manifests bind code/config/data/tokenizer/seed; complete checkpoint lineage; training and validation reports; no unauthorized data; no unresolved instability or leakage; independent reproduction of selected metrics. |
| **7. Mental-health domain adaptation** | Continue training from PAMHA's own base checkpoint using separately approved knowledge/educational material. Maintain source-aware mixture and replay/general data to reduce forgetting. This is adaptation of PAMHA's own weights, not a pretrained external model. | Domain loss and knowledge evaluations improve against PAMHA base without unacceptable general-language regression; provenance and held-out domain test integrity; subject-matter sign-off. |
| **8. Instruction and conversational training** | Use expert-authored/approved demonstrations and carefully governed MentalChat16K-like candidate data only after clearance. This is supervised post-training of the PAMHA base model. | Blind practitioner/user-centered rubric results, reliable uncertainty and boundary behavior, no split contamination, privacy review, and documented regression comparisons. |
| **9. Alignment and safety training** | Train on policy examples and adversarial cases, then validate with separate independent red-team sets. Safety controls should also include runtime policy, refusal/escalation design, and human procedures; do not rely on weights alone. | Independent safety assessment across languages and risk classes; critical failure handling approved by accountable clinical/safety governance; residual risks, escalation limitations, and monitoring/rollback process accepted. |
| **10. Final evaluation and release** | Evaluate a locked candidate against untouched test sets, benchmarks, qualitative panels, bias/robustness suites, and API operational tests. Create a signed immutable release manifest. | Reproducible report, licensing/provenance record, safety and security approvals, API load/availability testing, rollback package, release notes, model card/limitations, and formal release decision. |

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

Training loss decline is a necessary optimization signal, not proof of language understanding or mental-health quality. At the base stage require:

1. Stable, finite optimization and auditable run/checkpoint continuity.
2. Lower held-out token loss than a pre-registered byte/unigram or small n-gram baseline on the same text and tokenizer convention.
3. No unexplained train/validation divergence; thresholds are set using pilot curves before the full run.
4. Reproducible scaling evidence across at least two model sizes or compute budgets.
5. Zero unresolved exact document overlap and explicit disposition of all near-duplicate candidates.
6. A complete data/source-rights inventory and no unapproved training examples.

At domain/conversation stages, use separate content and safety acceptance criteria in [`PAMHA_MODEL_EVALUATION_FRAMEWORK.md`](PAMHA_MODEL_EVALUATION_FRAMEWORK.md). The clinical and safety decision-makers must set numerical cutoffs before seeing candidate results. Do not retro-fit a passing threshold after results arrive.

## Current limits to address before scale

- `src/pamha_core/training/trainer.py` is local single-process training; no distributed job orchestration is implemented.
- `CausalLanguageDataset` samples windows in memory and is appropriate for tests/small local corpora; a multi-billion-token streaming/sharded loader is required for large corpora.
- The trainer reports useful run/validation/checkpoint history but must be profiled for large-run throughput, data-loader behavior, and reproducibility on target hardware.
- The current model lacks activation checkpointing controls, KV-cache inference, and GQA.
- The local SQLite registry, files, and WSGI server are single-host reference infrastructure, not hosted multi-tenant operations.

## Existing implementation references

- [`docs/pamha-core-corpus-ingestion.md`](docs/pamha-core-corpus-ingestion.md)
- [`docs/pamha-core-tokenizer.md`](docs/pamha-core-tokenizer.md)
- [`docs/pamha-core-model.md`](docs/pamha-core-model.md)
- [`docs/pamha-core-training.md`](docs/pamha-core-training.md)
- [`docs/pamha-core-evaluation.md`](docs/pamha-core-evaluation.md)
- [`docs/pamha-inference-model-registry.md`](docs/pamha-inference-model-registry.md)
