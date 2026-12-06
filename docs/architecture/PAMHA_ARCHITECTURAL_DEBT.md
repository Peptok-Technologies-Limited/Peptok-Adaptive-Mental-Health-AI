# PAMHA Architectural Debt

## Scope and evidence

This is an evidence-based maintainability register, not a security audit. It
reflects the current source layout and imports. No source packages were moved
for this documentation change.

## Current issues

| Concern | Evidence | Impact | Recommendation |
| --- | --- | --- | --- |
| Layer ownership spans related packages | Foundation model code, inference, and integrations remain under `src/pamha_core/`; `data/` and `knowledge/` have cross-layer responsibilities. | New work can attach model development to platform features or imply that a platform prototype is a model capability. | Maintain the physical package map in [`PAMHA_PACKAGE_ARCHITECTURE.md`](PAMHA_PACKAGE_ARCHITECTURE.md) and keep cross-layer ownership explicit in package docs and interfaces. |
| Deferred import cycles | `data/preparation.py` imports `pamha_core.tokenizer`; `tokenizer/__init__.py` re-exports `tokenizer.training`; `validate_tokenizer_for_dataset` imports `data.preparation`. `knowledge/repository.py` imports `KnowledgeRetriever` locally; `knowledge/retrieval.py` depends on repository types. | More difficult isolation/testing and a greater chance that innocuous facade/import changes introduce initialization failures. | Introduce narrow dataset-manifest and knowledge-repository protocols or move shared contracts to leaf modules; avoid importing implementation packages through broad `__init__.py` facades. |
| Training, data preparation, and tokenizer responsibilities are coupled | Training stages call data-preparation verification and import model/tokenizer/checkpoint code; corpus preparation fits a tokenizer while writing the dataset. | A corpus-format or tokenizer change can affect several training/verification paths; structured SFT/preference data still requires a signed stage-specific manifest contract. | Keep the shared signed dataset contract explicit and maintain separate tokenizer fitting, base pretraining, DAPT, SFT, and preference stage entry points. |
| Serving is coupled to training artifacts | `inference/loader.py` imports `training.checkpoint` to load/export checkpoint payloads. | A training checkpoint format change has serving compatibility implications; training serialization is part of the serving boundary. | Keep an explicit, versioned serving artifact export/import contract and test compatibility independently of resume checkpoints. |
| Evaluation responsibilities overlap | `pamha_core.evaluation`, `pamha_core.inference.evaluation`, `training.trainer` validation helpers, tokenizer benchmarking, and inference security evaluation each evaluate different objects. | Names and metrics can be conflated; no single evaluation entry point proves model, domain, safety, and service quality. | Document scope and evidence per evaluator; later consolidate shared metric utilities without erasing distinct release suites. |
| API glue is repeated across service packages | `api.py` exists in root, inference, knowledge, score, insights, recommendations, and verification packages; shared API/security utilities exist alongside service-specific adapters. | Repeated route parsing, response behavior, and auth wiring can drift; consistency is not guaranteed by common contracts. | Define shared adapter conventions and contract tests; keep service policies in their owning package rather than centralizing domain behavior. |
| Rate limiting has overlapping ownership | Shared `pamha_core/rate_limit.py` exists alongside `pamha_core/recommendations/rate_limit.py`. | Similar responsibility may evolve independently and give callers different behavior. | Compare consumers and semantics before future consolidation; preserve compatibility if a shared implementation becomes authoritative. |
| Multiple registries and storage abstractions | Separate data, inference, knowledge, recommendation, and score packages each own registry/storage code. | "Registry" means different things; shared deployment/state assumptions may become difficult to operate consistently. | Keep domain-owned persistence separate where semantics differ; standardize tenant, migration, backup, retention, and audit contracts at platform boundaries. |
| Insights depends on Score internals | `insights/engine.py` imports Score indicator definitions and normalization. | A Score internal change may silently alter Insights behavior despite nominally separate services. | Extract a versioned indicator contract or explicitly version and test the dependency. |
| Client SDK aggregates independent service contracts | `client.py` imports contracts from integration, score, insights, and verification. | A single SDK couples release cadence and dependency surface to all included services. | Keep the aggregate SDK stable and consider optional capability clients only if packaging/release needs justify it. |
| Local synchronous serving is not a scale-out architecture | `inference/service.py`, `inference/manager.py`, [`Dockerfile`](../../Dockerfile), and [`compose.yaml`](../../compose.yaml) describe a local/single-process reference deployment. | In-process model lifecycle and local configuration/storage do not supply horizontal scaling, queueing, streaming, distributed state, capacity planning, or production SLOs. | Keep production topology outside the model package; add measured serving capacity, deployment isolation, managed artifacts/secrets, and operational evidence before production claims. |
| Layer 2 release flow is missing | No domain-specific training, safety-alignment, or conversational-training package exists; general training code is reusable but generic. | Base-model and specialized-model claims can become confused; no independent promotion gate exists for domain behavior. | Introduce a separate, versioned specialization workflow and evaluation manifest before calling a model domain-specialized. |
| Tests are organized by package, not layer | Repository-wide `tests/` includes individual package test files but no layer-level release suite. | End-to-end evidence can remain fragmented and layer ownership/status is hard to assess. | Add layer-oriented acceptance suites as workflows mature; retain current package tests and public import checks. |

## Optional future package structure (proposal only)

The following is a possible organization of the six logical layers,
**not implemented** by this change. It would require explicit migration
planning, compatibility shims, and import/API tests:

```text
PAMHA/
  src/pamha_core/
    model/               # Layer 1: architecture, tokenizer, base objective
    specialization/      # Layer 2: Stage A mixture and Stage B DAPT
    alignment/           # Layer 3: SFT, conversations, preference methods
    evaluation/          # Layer 4: independent capability and safety suites
    data/                # Layer 5: governance, corpus and knowledge assets
    research/            # Layer 6: experiments, compute and orchestration
    runtime/             # Layer 6: registry, inference and integrations
    shared/
      contracts/
      security/
  configs/
    model/ tokenizer/ datasets/ training/ evaluation/ safety/
  data/                  # controlled, versioned data releases; not source control
  checkpoints/            # protected model artifacts
  experiments/            # reproducible run records and reports
  docs/architecture/
  tests/
```

Possible target dependency: `shared` is a leaf; Layers 2 and 3 consume
versioned model artifacts; Layer 4 evaluates without owning training; Layer 5
provides approved data releases; Layer 6 supplies compute and runtime services
without coupling model code to product state. Existing `pamha_core.*` import
paths would need compatibility re-exports or a separately versioned major
migration. No source move, rename, duplicate package, shim, or API change is
part of this proposal.

## Maintenance rule

When implementation changes, update the layer/status mapping only after
checking the source and tests. A roadmap statement is not evidence that a
capability is implemented, and a passing test is not a production-readiness or
clinical-validation claim.
