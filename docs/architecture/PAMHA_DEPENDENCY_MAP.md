# PAMHA Dependency Map

## Current source dependencies

The package graph below is an ownership-level summary of internal Python
imports. It is not a claim that every shown relationship is a stable public
API. Dependencies into shared infrastructure (contracts, security, and
configuration) are omitted from this compact diagram and listed afterward.

```mermaid
flowchart LR
    data["data preparation"]
    tokenizer["tokenizer"]
    model["model + configs"]
    training["training"]
    evaluation["evaluation"]
    inference["inference"]
    platform["API / integration / tenant config"]
    knowledge["knowledge"]
    score["score"]
    insights["insights"]
    recommendations["recommendations"]
    verification["verification"]
    client["client SDK"]
    shared["API security / rate limit / storage security"]

    data --> tokenizer
    tokenizer -. "deferred dataset validation" .-> data
    training --> data
    training --> tokenizer
    training --> model
    evaluation --> data
    evaluation --> tokenizer
    evaluation --> training
    inference --> model
    inference --> tokenizer
    inference --> training
    inference --> platform
    knowledge --> data
    knowledge --> platform
    score --> platform
    insights --> score
    insights --> platform
    recommendations --> platform
    verification --> platform
    client --> platform
    client --> score
    client --> insights
    client --> verification
    knowledge --> data
    platform --> shared
    knowledge --> shared
    score --> shared
    recommendations --> shared
    verification --> shared
```

The diagram is a read-time source scan, not a formally enforced dependency
policy. In particular, `data` and `tokenizer` are mutually connected through
deferred imports, and `knowledge` has a deferred repository/retriever
relationship. These are documented below.

## Dependency boundaries

| Dependency | Current reason | Architectural interpretation |
| --- | --- | --- |
| `data` -> `tokenizer` | Corpus preparation fits and records a tokenizer as part of producing a prepared dataset. | Valid workflow dependency, but tightly couples dataset production to a specific tokenizer API and implementation. |
| `knowledge` -> `data` | Knowledge repository ingestion reuses data cleaning, privacy-pattern checks, and document extraction. | Reuses existing controls, but makes platform knowledge ingestion depend on a corpus-preparation package. |
| `training` -> `data`, `tokenizer`, `model`, `configs` | Training verifies approved prepared data, loads tokenizer/model configuration, then optimizes the model. | Expected Layer 1 flow; the trainer currently reaches into data-preparation verification rather than a narrow versioned dataset contract. |
| `inference` -> `model`, `tokenizer`, `training.checkpoint` | Loader adapts the repository Transformer, tokenizer, and training checkpoint formats into registered serving artifacts. | Platform serving is coupled to Foundation Model implementations and training artifact format. Adapter/manifest contracts provide some separation but do not remove this dependency. |
| `evaluation` -> `data`, `tokenizer`, `model`, `training` | Evaluation verifies datasets, tokenizes inputs, evaluates models, and shares training helpers. | Layer 1 concern; ensure inference and training evaluation remain deliberately distinct. |
| `insights` -> `score` | Insights reuses Score's indicator definitions and normalization semantics. | Intentional method dependency, but it couples two independently described services and should be contract-versioned. |
| Service packages -> `api`, `integration`, `api_security`, `rate_limit`, `storage_security` | Shared request, tenant, JSON, rate-limit, and local-storage controls. | Cross-cutting platform utilities; avoid making these service-specific domain packages. |
| `client` -> score, insights, verification contracts | One SDK exposes multiple capability contracts. | Convenient aggregate client; it grows dependency surface as services are added. |

## Deferred import cycles

A source-level scan of the 98 Python files found two strongly connected
components. These are cycles in the dependency graph, but the relevant imports
are deferred inside functions/methods, so this finding does **not** by itself
mean Python module initialization currently fails.

1. **Corpus preparation <-> tokenizer training.** [`data/preparation/`](../../src/pamha_core/data/preparation/) imports the `pamha_core.tokenizer` package facade to call `make_tokenizer`. That facade imports [`tokenizer/training.py`](../../src/pamha_core/tokenizer/training.py); `validate_tokenizer_for_dataset` then imports `verify_prepared_dataset` from `data.preparation` locally. Keep this explicit when changing either public helper.
2. **Knowledge repository <-> retriever.** [`knowledge/repository.py`](../../src/pamha_core/knowledge/repository.py) imports `KnowledgeRetriever` locally when retrieval is requested; [`knowledge/retrieval.py`](../../src/pamha_core/knowledge/retrieval.py) imports repository types. The delayed imports currently defer module initialization, but the two roles are not independently importable at the behavioral boundary.

## Desired dependency direction

The intended six-layer responsibility flow is:

```text
Layer 5: governed datasets, knowledge sources and versioned releases
                 | approved, stage-specific data
                 v
Layer 1: architecture + tokenizer + broad foundation training
                 | immutable base checkpoint
                 v
Layer 2: domain-adaptive continued pretraining (DAPT)
                 | specialized checkpoint
                 v
Layer 3: SFT, preference optimization and aligned behavior
                 | candidate model
                 v
Layer 4: independent safety/evaluation gates and release decision
                 | approved artifact and evidence
                 v
Layer 6: experiment/compute infrastructure, model registry and runtime
```

Layer 6 supports reproducible work across Layers 1–4; Layer 4 can block
promotion; Layer 5 remains the authority for dataset provenance and purpose.
Shared libraries should be leaf dependencies. Platform modules may consume
approved model artifacts and contracts, but model development must not depend
on product workflows, tenant APIs, or application state. Today, the local
data/training pipeline and inference loader do not fully enforce that
separation.
