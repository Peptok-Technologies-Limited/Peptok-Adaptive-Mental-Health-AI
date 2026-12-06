# PAMHA System Architecture

## Purpose and boundary

PAMHA's long-term technical objective is a proprietary language model whose
foundational knowledge and learned representations are deliberately developed
for mental-health understanding, alongside broad language capability.
Conversation is one downstream capability, not the model's defining
objective. PAMHA is organized into six distinct architectural layers with
dedicated package boundaries. Some layer packages remain extension points;
their presence does not imply an implemented capability.

The diagrams describe the checked-in implementation and its declared
boundaries. They do not imply that planned or experimental capabilities are
available in production.

## The six architectural layers

```mermaid
flowchart TB
    subgraph L1["Layer 1 — Foundation Model"]
        L1A["Decoder-only Transformer, configuration, scaling"]
        L1B["Tokenizer, token/position embeddings, attention, normalization, feed-forward"]
        L1C["Causal language-model objective and initialization"]
        L1D["Base weights and checkpoint lineage"]
        L1A --> L1D
        L1B --> L1D
        L1C --> L1D
    end

    subgraph L2["Layer 2 — Mental-health Specialisation"]
        L2A["Stage A: broad pretraining with measured domain share"]
        L2B["Stage B: domain-adaptive continued pretraining"]
        L2A --> L2B
    end

    subgraph L3["Layer 3 — Post-training and Alignment"]
        L3A["Supervised instruction fine-tuning"]
        L3B["Expert-reviewed mental-health conversations"]
        L3C["Qualified preference optimization"]
        L3D["Safety-specific training and human handoff behavior"]
    end

    subgraph L4["Layer 4 — Safety and Evaluation"]
        L4A["Independent mental-health evaluation"]
        L4B["Safety, fairness, reliability and boundary suites"]
        L4C["Expert review, release gates and monitoring"]
    end

    subgraph L5["Layer 5 — Data and Knowledge Infrastructure"]
        L5A["Purpose-specific corpus registry and governance"]
        L5B["Domain knowledge and evidence resources"]
        L5C["Versioned datasets, quality, provenance and releases"]
    end

    subgraph L6["Layer 6 — Research and Compute Infrastructure"]
        L6A["Experiment tracking and reproducibility manifests"]
        L6B["GPU, training orchestration and benchmarking"]
        L6C["Checkpoint storage/recovery and model registry"]
        L6D["Inference/runtime and integration infrastructure"]
    end

    L5A --> L5C
    L5B --> L5C
    L5C -->|"approved general + measured domain mixture"| L1C
    L1D -->|"versioned PAMHA base checkpoint"| L2A
    L5C -->|"approved higher-concentration domain corpus"| L2B
    L2B --> L3A
    L3A --> L3B
    L3B --> L3C
    L3C --> L3D
    L1D --> L4A
    L2B --> L4A
    L3D --> L4B
    L4A --> L4C
    L4B --> L4C
    L6A --> L1D
    L6B --> L1C
    L6B --> L2B
    L6C --> L1D
    L4C -->|"promotion evidence"| L6C
    L6C --> L6D
```

The arrows describe intended data, artifact, and evidence flow, not current
production capabilities. Layer 2 uses two stages: broad foundation training
includes a measured share of approved mental-health and psychology material;
domain-adaptive pretraining then increases the concentration and depth.
Mixture proportions must be selected experimentally. Layer 3 changes
instruction-following and behavior; it is not a substitute for domain
knowledge. Layer 4 evaluates independently and can block promotion. Layer 5
owns governed data and knowledge assets. Layer 6 supplies research and compute
infrastructure; runtime and integration interfaces consume approved artifacts
but do not own model training. The repository has no approved training corpus,
trained PAMHA weights, or clinical capability evidence. DAPT, SFT, and
preference-alignment mechanics now exist, but no approved stage datasets or
trained stage checkpoints are established. Qualified long-context/
FlashAttention configuration, distributed training, and integrated
mental-health safety assessment and escalation also remain outstanding. A
fail-closed adapter accepts externally issued decisions; it does not detect
risk, perform clinical triage, or deliver human escalation.

## Current implementation and status

| Layer | Component | Status | Evidence and boundary |
| --- | --- | --- | --- |
| 1 — Foundation Model | Decoder Transformer and 500M baseline configuration | Implemented | [`src/pamha_core/model/`](../../src/pamha_core/model/) and [`configs/default.json`](../../configs/default.json) define the initial decoder-only architecture and baseline; the count/config do not establish trained capability. |
| 1 — Foundation Model | Configuration, embeddings, attention, normalization and feed-forward blocks | Implemented | [`src/pamha_core/configs/__init__.py`](../../src/pamha_core/configs/__init__.py), [`src/pamha_core/model/embeddings/`](../../src/pamha_core/model/embeddings/), and [`src/pamha_core/model/transformer/`](../../src/pamha_core/model/transformer/). No MoE or multimodal architecture is proposed for the baseline. |
| 1 — Foundation Model | Tokenizer and language-model initialization | Implemented | [`src/pamha_core/tokenizer/`](../../src/pamha_core/tokenizer/) and model initialization provide train/load and random-init paths; no approved production tokenizer artifact exists. |
| 1 — Foundation Model | Context 2,048–4,096 initial target; 8,192+ exploratory | Planned | Current default is 512. Longer contexts require benchmarked memory, throughput, data-length and quality support; the targets are not current performance claims. |
| 1 — Foundation Model | Efficient attention | Partially implemented | Model uses PyTorch SDPA; runtime backend selection is not evidence that FlashAttention is installed, selected, or qualified on target hardware. |
| 1 — Foundation Model | Base weights and checkpoint lineage | Partially implemented | [`src/pamha_core/training/checkpoint/`](../../src/pamha_core/training/checkpoint/) supports local checkpoint roles/resume; no trained PAMHA weights are established. Model activation and active serving now require a host-injected release verifier, but no verifier, trust root, approved corpus, trained release, or independent quality/safety result is supplied. |
| 2 — Mental-health Specialisation | Stage A broad-language pretraining with a measured mental-health share | Planned | Generic causal training exists. No approved broad/domain mixture, source-scale corpus, or measured ratio is available. |
| 2 — Mental-health Specialisation | Stage B domain-adaptive continued pretraining (DAPT) | Mechanics implemented | [`training/domain_adaptation`](../../src/pamha_core/training/domain_adaptation/) has a purpose-approval gate, deterministic resume, and parent-checkpoint lineage; no approved domain corpus or trained DAPT checkpoint is established. |
| 3 — Post-training and Alignment | Prompt-masked SFT and DPO-style preference optimization | Mechanics implemented | [`training/fine_tuning`](../../src/pamha_core/training/fine_tuning/) and [`alignment`](../../src/pamha_core/alignment/) implement training mechanics; signed human-reviewed stage data, approvals, and a trained aligned checkpoint remain outstanding. RL is not a baseline prerequisite. |
| 3 — Post-training and Alignment | Professional handoff behavior and safety-specific training | Planned | Preference-training mechanics do not establish safety-specific training, professional handoff behavior, or supported model behavior. |
| 4 — Safety and Evaluation | General-language and domain model evaluation | Partially implemented | [`src/pamha_core/evaluation/`](../../src/pamha_core/evaluation/) provides held-out LM evaluation, candidate-run identity binding, digest-linked outputs, and independent mental-health expert-review intake. No approved real benchmark or actual-model result is established. |
| 4 — Safety and Evaluation | Safety, reliability, boundaries and independent expert review | Partially implemented | Safety metrics now include per-language/population false-negative rates and confidence intervals with minimum-coverage and subgroup gates; combined candidate reports remain pending committee decision. Reviewer credentials/independence are not authenticated, and no validated benchmark, clinical certification, or deployment safety system is supplied. |
| 4 — Safety and Evaluation | Five proposed proprietary assets and acceptance framework | Partially implemented | [`PAMHA_PROPRIETARY_ASSETS_EVALUATION_FRAMEWORK.md`](../PAMHA_PROPRIETARY_ASSETS_EVALUATION_FRAMEWORK.md) defines proposed evaluation gates. Initial external-decision Safety adapter and State Model prototype (including local-only SQLite persistence) have synthetic tests; the thresholds require independent ratification and no clinical or production validation is claimed. |
| 5 — Data and Knowledge Infrastructure | Corpus registry, approval, preparation and versioning | Partially implemented | [`src/pamha_core/data/`](../../src/pamha_core/data/) has governance and preparation controls; candidate datasets remain unapproved and no eligible training corpus is present. |
| 5 — Data and Knowledge Infrastructure | Domain knowledge store and retrieval | Experimental | [`src/pamha_core/knowledge/`](../../src/pamha_core/knowledge/) supplies local repository/retrieval foundations; no populated, clinically reviewed knowledge release or training connection is established. |
| 5 — Data and Knowledge Infrastructure | Longitudinal State Model | Production candidate | [`src/pamha_core/state/`](../../src/pamha_core/state/) provides tenant/consent-checked observations, retractions, actor attribution, retention expiry, and time-bounded projections with separate evidence classes. [`state/storage.py`](../../src/pamha_core/state/storage.py) provides local SQLite persistence; [`state/postgres.py`](../../src/pamha_core/state/postgres.py) provides tenant-RLS PostgreSQL persistence and the state migration enables RLS, tombstones, audit events, and coordinated deletion. Independent psychometric validation and clinical certification remain required. |
| 5 — Data and Knowledge Infrastructure | Purpose-specific data classes and releases | Partially implemented | [`src/pamha_core/data/registry/`](../../src/pamha_core/data/registry/) now separates training and `model_evaluation` approvals; evaluation-only data cannot enter training. Reproducible preparation binds class, source-quality review and document dispositions. Acquisition, independent legal review and production release operations remain external requirements. |
| 6 — Research and Compute Infrastructure | Single-machine training, benchmark and checkpoint recovery | Partially implemented | [`src/pamha_core/training/`](../../src/pamha_core/training/) includes CPU/GPU-aware controls and synthetic benchmarking; GPU/500M-scale behavior is unverified. |
| 6 — Research and Compute Infrastructure | Experiment tracking, orchestration and GPU resource management | Planned | Manifests and local logs provide a baseline; experiment platform, automated orchestration and managed GPU scheduling are absent. |
| 6 — Research and Compute Infrastructure | Distributed training | Not implemented | Deliberately deferred until a 500M single-machine baseline and measured need are established. |
| 6 — Research and Compute Infrastructure | Model registry, inference and integration runtime | Partially implemented | [`src/pamha_core/inference/`](../../src/pamha_core/inference/), [`src/pamha_core/api.py`](../../src/pamha_core/api.py), and [`src/pamha_core/client.py`](../../src/pamha_core/client.py) provide local/reference surfaces; no trained release or production deployment is verified. |

Statuses are evidence labels, not quality ratings:

- **Implemented** — a local code path exists for the described responsibility.
- **Partially implemented** — a useful subset exists, while named prerequisites
  or production capabilities remain absent.
- **Experimental** — a local reference or prototype exists without a validated
  or production-ready claim.
- **Planned** — intent is documented, but no dedicated implementation exists.
- **Unverified** — repository evidence does not establish that the capability
  or artifact exists; do not infer availability from configuration or code.

## Cross-layer concerns

Data rights, privacy, provenance, independent evaluation, safety governance,
reproducibility, tenant isolation, observability, and deployment controls
connect the six layers. Shared controls do not make the responsibilities
interchangeable:

- Layer 1 owns architecture, model configuration, tokenizer/embedding
  interface, base objectives, initialization and base artifacts.
- Layer 2 owns the staged general-to-domain training mixture and DAPT lineage.
- Layer 3 owns instruction following, conversational behavior and preference
  alignment, with qualified human handoff as an explicit behavior target.
- Layer 4 owns independent evaluation, safety evidence and promotion gates.
- Layer 5 owns data rights, governance, corpus releases and knowledge assets.
- Layer 6 owns experiment/compute systems, artifact storage/registry and
  runtime integration infrastructure. Its registry does not replace Layer 5's
  dataset registry or Layer 4's independent release decision.

The existing [platform architecture](../pamha-architecture.md) describes
service and deployment contracts that consume these layers; it is not an
additional model-development layer. The [package map](PAMHA_PACKAGE_ARCHITECTURE.md)
shows where the current shared packages sit without moving or renaming them.
