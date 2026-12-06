# PAMHA compute and cost estimates

**Status:** Order-of-magnitude planning model, not a vendor quote or approved infrastructure request. No hardware was provisioned and no training was run.

## Basis and assumptions

The configured 500M default and 601,436,160-parameter short-context
initialization profile are not evidence of trained capability or readiness.
A from-scratch run needs both a sufficiently large, rights-cleared corpus and
a training budget scaled to model size.

For a dense decoder-only Transformer, use the common rough training estimate:

> **Training FLOPs ≈ 6 × parameter count × training tokens**

The actual cost depends on architecture, sequence length, padding, optimizer, kernel, checkpointing, data-loader throughput, and hardware utilization. For planning only, this document uses **25–100 TFLOP/s effective training throughput per accelerator** (not peak advertised throughput), multiplies ideal single-accelerator time by **1.5** for save/eval/input/other overhead, and shows an illustrative **US$2–5 per accelerator-hour**. These are explicit sensitivity assumptions, not measured PAMHA throughput or a current guaranteed rental rate. Reprice with written quotes, regional taxes, storage, and availability before a decision.

Training token budgets below use **30 tokens per parameter** solely as a comparison scenario. Compute-optimal studies report scaling relationships, not a universally correct ratio for every corpus or objective; use the actual data/quality curve and run pilot measurements.

## Candidate scenarios

The 500M, 600M and 750M sizes in this report are candidate scenarios, not a
minimum policy. `TrainingConfig.model_size_policy` supports configurable
minimum and maximum parameter counts; the default policy has no 500M floor.
Exact dimensions and counts for the candidate profiles are in
[`PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md`](PAMHA_PRETRAINING_IMPLEMENTATION_PLAN.md).
Tokens are an illustrative 30 tokens/parameter scenario, not an approved
budget. “Single-accelerator-equivalent time” is a cost model, not a
recommendation that a candidate fits or should be trained on one GPU.

| Candidate | Exact parameters | Tokens at 30 tokens/param | Estimated dense training compute | Planning time at assumed effective throughput | Illustrative accelerator cost |
|---|---:|---:|---:|---:|---:|
| Minimum | 500,000,000 | 15.0B | 45 EFLOP | 187.5–750 accelerator-hours | ~$375–$3,750 |
| Mid-scale | 600,000,000 | 18.0B | 64.8 EFLOP | 270–1,080 accelerator-hours | ~$540–$5,400 |
| Upper-scale | 750,000,000 | 22.5B | 101.25 EFLOP | 421.9–1,687.5 accelerator-hours | ~$844–$8,438 |

The time interval is `(6 × parameters × tokens) / effective FLOP/s × 1.5 overhead`; cost is time multiplied by the assumed $2–$5 rate. A multi-GPU job can lower elapsed time but generally does not reduce accelerator-hours proportionally because of communication, synchronization, and utilization loss. The current model/trainer is single-process; multi-GPU execution requires separate implementation and testing. None of the candidate times or costs is measured PAMHA performance or a current vendor quote.

These estimates exclude:

- data discovery, rights review, cleaning, deduplication, expert review, and licensing;
- retries, tuning runs, tokenizer comparisons, validation/evaluation, safety red-teaming, and post-training;
- engineering and research staff, storage/egress, CPU/RAM, backups, networking, monitoring, taxes, and idle reservation;
- any separate GPU needed to serve the model.

Budget at least several times the ideal pretraining run for experiments and operational overhead, then revise from a measured pilot. The multiplier is a planning reserve, not a guarantee.

## Memory and storage planning

For FP32 AdamW, weights + gradients + two optimizer moments are roughly 16 bytes/parameter before activations and temporary buffers; mixed precision may add master weights or different optimizer storage. Approximate minimum model-state accounting:

| Candidate | FP32 AdamW model/gradient/moment state | Initial GPU planning range* | Inference weights at BF16/FP16 |
|---|---:|---:|---:|
| 500M | 8.0 GB | 48–80 GB GPU | 1.0 GB |
| 600M | 9.6 GB | 48–80 GB GPU | 1.2 GB |
| 750M | 12.0 GB | 80 GB-class GPU or separately qualified multi-GPU | 1.5 GB |

*Planning ranges include headroom, not measured peak memory. Activations and attention workspace depend strongly on batch × sequence length. The trainer exposes activation checkpointing, but its memory/throughput effect is unmeasured at target scale; attention has no KV cache/GQA. Measure actual peak memory for the exact build and config before booking capacity.

For data, plan working storage at **multiple times the compressed source size**: preserve restricted originals, approved normalized text, split files, tokenizer candidates, temporary shards, logs, checkpoints, and immutable backups separately. Text bytes per token vary by language, script, normalization, and tokenizer; determine the actual ratio from the approved corpus. A 1B-token text corpus could require several gigabytes for one text representation and significantly more for source/archive and intermediate copies. Do not use that rough estimate as a storage request; sample and measure first.

Checkpoint storage is also nontrivial: a full training checkpoint can be on the order of 16 bytes/parameter plus metadata, while inference-only BF16 weights are about 2 bytes/parameter. The checkpoint manager maintains latest/best/periodic/final roles; set retention limits and test filesystem/object-store behavior to avoid uncontrolled copies.

## Modest-hardware experiments before a large commitment

### CPU or smaller GPU

- Run existing tests, data preparation, tokenizer implementation/artifact
  checks, initialization reproducibility, causal masking, and save/resume on
  synthetic fixtures only. Synthetic text may exercise tokenizer software,
  but a tokenizer fitted on it is disposable engineering output—not PAMHA's
  tokenizer or a production-selection candidate.
- Fit and compare tokenizer candidates for PAMHA only on an approved corpus
  with current `tokenizer_fitting` decisions; synthetic tokenizer results do
  not satisfy that data gate.
- Profile tokenizer, preprocessing, evaluation, and inference independently.
- Select candidate sizes only through an approved model-size policy. A qualification run is permitted only after data approval and the target model fits safely; synthetic benchmarks exercise mechanics but cannot qualify production performance or quality.
- Measure tokens/sec, peak RAM/VRAM, checkpoint duration/size, and end-to-end utilization at several context/batch settings.

### Single 48–80 GB GPU

- Profile the 500M configuration first on a representative, approved and deduplicated corpus slice.
- Compare tokenizer candidates on approved text; compare the 500M, 600M and 750M configurations, context, precision, and accumulation while controlling token or compute budget and held-out evaluation.
- Measure sustained effective FLOP/s, per-language loss, tokens/sec, validation gap, memory headroom, and data-loader starvation.
- Test interrupted resume and checkpoint recovery from a copied artifact.
- Run controlled scaling pilots at two or more model sizes to estimate validation-loss versus compute. Use the measured curve to decide if a larger run is worthwhile.

Do not extrapolate throughput from a synthetic short benchmark or a vendor peak-FLOP number. Use representative sequence lengths, batch sizes, data, precision, and checkpoint cadence.

## Infrastructure recommendation

1. **Prototype locally or on one rented GPU.** Keep the corpus and credentials private; record all source identities and region/data residency conditions.
2. **Use rented GPU capacity only after data gate approval.** Compare on-demand vs interruptible capacity, availability guarantees, storage locality, transfer/egress, retention/deletion controls, isolation, and contract terms. A cheaper GPU is not cheaper if its memory forces a much slower or unreliable workflow.
3. **Use multi-GPU only after single-node scaling evidence.** Add distributed training (e.g. PyTorch DistributedDataParallel/FSDP) with interruption/restart and network stress tests. The repository currently implements a local single-process trainer, not distributed training.
4. **Keep training and serving separate.** Use immutable release artifacts in a protected registry/object store. The API should receive a model version identifier and execute an approved artifact; callers must never receive training checkpoints or storage credentials.
5. **Re-estimate at each gate.** Provider pricing and availability change. Request quotes for accelerator-hour, storage, egress, and reserved capacity with a timestamp before approving spend.

## External scaling references

- [Kaplan et al., *Scaling Laws for Neural Language Models*](https://arxiv.org/abs/2001.08361) studies loss trends with model size, data, and compute.
- [Hoffmann et al., *Training Compute-Optimal Large Language Models*](https://arxiv.org/abs/2203.15556) studies model/data allocation over 70M to 16B models and 5B to 500B tokens. Its conclusions are informative but do not validate the token mix, compute model, or performance targets proposed for PAMHA.
