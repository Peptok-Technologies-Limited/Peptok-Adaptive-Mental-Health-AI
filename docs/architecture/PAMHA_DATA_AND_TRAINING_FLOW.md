# PAMHA Data and Training Flow

## Dataset lifecycle

```mermaid
flowchart TD
    A["Local source files + source metadata"] --> B["Register source and documents"]
    B --> C["Record purpose-specific authority decisions"]
    C --> D{"Required approvals and rights checks pass?"}
    D -- No --> Q["Restricted, quarantined, or not prepared"]
    D -- Yes --> E["Extract and normalize documents"]
    E --> F["Quality, privacy, sensitive-data and poisoning checks"]
    F --> G["Assign source/document groups to train, validation, test"]
    G --> H["Fit tokenizer using training split"]
    H --> I["Write split files, tokenizer and signed manifest"]
    I --> J["Verify manifest, checksums, identity and approvals"]
    J --> K["Verified prepared dataset"]
    K --> L["Layer 2 Stage A: broad pretraining + measured domain share"]
    K --> M["Layer 2 Stage B: higher-concentration DAPT"]
    K --> N["Layer 3 SFT / alignment datasets"]
    K --> O["Layer 4 evaluation-only sets"]
```

The concrete pipeline is implemented primarily in
[`src/pamha_core/data/`](../../src/pamha_core/data/), with tokenizer operations
in [`src/pamha_core/tokenizer/`](../../src/pamha_core/tokenizer/) and the CLI
in [`prepare_corpus.py`](../../prepare_corpus.py). The Layer 2 arrow is a
proposed use of approved data, not an implemented DAPT workflow. Layer 5 owns
the corpus lifecycle and provenance; layers 2–4 consume stage-specific,
purpose-approved releases.

### Implemented controls and boundaries

- Source registration and approval decisions are purpose-specific; a
  tokenizer-fitting decision is not authorization for foundation pretraining
  or supervised fine-tuning.
- Extraction, cleaning, privacy/sensitive-pattern checks, and document-group
  splitting are part of preparation. Items that fail checks may be rejected or
  quarantined instead of silently entering the training corpus.
- The prepared dataset records split/tokenizer metadata and checksums; signing
  uses externally supplied keys. Verification is part of the training handoff.
- `training/data.py` creates causal next-token windows without crossing
  document boundaries. `training/trainer.py` verifies prepared data and
  approvals before training.
- Local raw files, registries, prepared datasets, checkpoints, and secret keys
  require controlled storage and retention outside the source repository.

These controls provide application-level evidence and integrity checks. They
do not independently prove a source's rights, replace human review, guarantee
de-identification, or provide storage-level access control.

## Model-training lifecycle

```mermaid
flowchart LR
    A["Layer 1: architecture + 500M baseline config"] --> C["Initialize from random weights"]
    B["Layer 5: approved broad-language + mental-health data"] --> D["Fit and version tokenizer"]
    D --> C
    B --> E["Verified train / validation / locked test splits"]
    C --> F["Causal language-model training"]
    D --> F
    E --> F
    F --> G["Resume checkpoint + logs"]
    G --> H["Layer 4: held-out evaluation and artifact checks"]
    H --> I{"Foundation gates pass?"}
    I -- No --> F
    I -- Yes --> J["Layer 6: versioned base checkpoint"]
    J -. "planned Stage B: higher-concentration DAPT" .-> K["Layer 2: specialized checkpoint"]
    K -. "planned SFT / preference alignment" .-> L["Layer 3: aligned model"]
    L --> M["Layer 4: independent safety/evaluation gates"]
    M --> N["Layer 6: registry / inference runtime"]
```

The current executable training path is `initialize_model.py` /
`train.py` -> `pamha_core.model` + `pamha_core.tokenizer` +
`pamha_core.training`, using output from `prepare_corpus.py`. Checkpoint
promotion/loading is handled by the inference registry/loader. Evaluation is
available through `evaluate.py` and `pamha_core.evaluation`.

| Stage | Status | Evidence / limitation |
| --- | --- | --- |
| Foundation architecture, 500M baseline and random initialization | Implemented | `pamha_core.model.initialization` and `initialize_model.py`; initialization is not trained capability. |
| Stage A broad pretraining with measured mental-health share | Planned | Generic causal trainer exists; mixture, approvals, scale and capability evidence do not. |
| Stage B higher-concentration DAPT | Planned | No distinct Layer 2 stage, artifact lineage, objective or promotion criteria. |
| Layer 3 SFT, expert conversation and preference alignment | Planned | No instruction-response, conversation, preference-optimization or human-handoff training pipeline. |
| Layer 4 model, safety and independent expert evaluation | Partial / planned | Held-out LM and security evaluation tools exist; independent mental-health capability and safety program does not. |
| Layer 5 data and knowledge infrastructure | Partial / experimental | Governed corpus pipeline and local knowledge store exist; candidate data remains unapproved and no eligible training corpus is present. |
| Layer 6 compute, reproducibility and runtime | Partially implemented | Single-machine resource controls, synthetic benchmark, checkpoint and local inference registry exist; GPU/500M scale and production operation are unverified. |

Do not treat example corpora, demonstration configuration, or successful unit
tests as approval to train. Existing detailed gates and scale constraints are
recorded in [`PAMHA_FOUNDATION_MODEL_ROADMAP.md`](../../PAMHA_FOUNDATION_MODEL_ROADMAP.md)
and the corpus governance documentation.

The current 512-token default is retained as a tested configuration, not the
long-term context target. Qualify 2,048–4,096 first with representative long
documents and measured GPU memory/throughput; treat 8,192+ as a later
experiment. PyTorch SDPA is present, but FlashAttention backend availability
and performance must be measured on target hardware.
