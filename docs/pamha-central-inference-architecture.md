# PAMHA Central Inference Architecture

## Purpose and audit result

PAMHA Inference is the shared execution layer for model-backed capabilities.
It executes PAMHA-owned registered models; it is not a conversation product,
clinical decision-maker, safety policy, knowledge repository, or training
pipeline. External AI providers are not part of this design.

The repository already includes a PAMHA PyTorch decoder, tokenizer validation,
versioned model registry and lifecycle, model manager/leases, synchronous
generation, an authenticated WSGI API, tenant/model authorization, local
observability, evaluation/regression primitives, and a separate knowledge RAG
pipeline. A common internal inference contract and enforced runtime admission
limits were missing; they are now implemented below.

| Capability | Current state |
| --- | --- |
| Foundation model execution | Registry-backed PAMHA model loader and generation engine. No production-trained checkpoint is present in the repository, so output quality is unverified. |
| Specialized models | Registry/loader abstractions can represent model versions; no distinct specialized-model serving services or routing policy are configured. |
| Knowledge-grounded inference | `KnowledgeRAG` owns retrieval, safety-gate injection and citation validation. It is not implicitly invoked by raw text generation. |
| Contextual/longitudinal inference | Existing intelligence engines own their domain inputs and authorization. The inference contract accepts trusted caller/purpose context, but does not fetch or persist user history. |
| Composite inference | No cross-engine inference orchestrator or dependency graph is implemented. |
| Streaming/asynchronous jobs | Not implemented. The public inference adapter remains synchronous WSGI. |
| GPU execution | CPU/CUDA device and precision selection exist in the loader/runtime. No compatible production GPU deployment or performance result was verified. |
| Batching/autoscaling | Scheduler, batcher and KV-cache helpers are not connected to the generation loop/API. There is no autoscaling or distributed worker control plane. |
| Versioning/evaluation/rollback | Local model manifests, lifecycle/rollback and technical evaluation/regression primitives exist. Evaluation approval is not automatically enforced as a promotion gate. |
| Security/tenant isolation | Authenticated principal, model authorization, request limits and in-process per-tenant quotas exist. Admission concurrency is bounded per process; tenant state is not distributed. |
| Observability/cost | In-process metrics, sanitized structured logs and evaluation telemetry exist. Durable aggregation, cost accounting and billing are absent. |

## Shared execution path

```text
External platform or authorized PAMHA engine
        |
        | InferenceContext + GenerationRequest
        v
InferenceService contract
        |
        v
RegistryInferenceService
  - model/version authorization
  - per-tenant rate, concurrency and bounded-wait admission
  - prompt and generation limits
  - request-scoped telemetry
        |
        v
ModelManager -> ModelLoader -> PAMHA model + exact tokenizer
        |
        v
GenerationEngine -> structured GenerationResult
```

`InferenceService` is the internal contract for model generation. The WSGI
`POST /v1/generations` adapter now uses the same `RegistryInferenceService`
implementation intended for trusted internal callers; engine-specific code
should not load models, implement token sampling, or add its own model-serving
stack. Domain engines remain responsible for their own scopes, consent,
evidence validation, safety behavior and structured interpretation. The
inference context records the authenticated principal, caller, purpose and
request ID; callers handling subject data must enforce consent before invoking
the gateway.

Knowledge retrieval remains a separate capability: callers that need
grounding must use the authorized knowledge/RAG contract and preserve its
provenance and safety checks. Raw generation does not establish factual
grounding, clinical approval, or a recommendation's suitability.

## Implemented runtime safeguards

- Sampling uses a request-local `torch.Generator`. An explicit seed is
  repeatable without mutating PyTorch's process-global RNG; an omitted seed is
  generated independently per request.
- `RequestGuard` enforces the configured active-request limit independently
  for each tenant, bounds waiting requests, and returns an overload error on
  queue saturation or timeout. Rate-limit tracking is thread-safe. This is
  in-process admission, not cross-worker coordination.
- The public API and internal callers share model authorization, quota,
  prompt/context validation, execution and telemetry through one service.
- The API continues to return generic generation failures and does not expose
  prompt text through metrics or logs.

## Boundaries and staged work

1. **Shared contract and local gateway — implemented:** common typed request
   context, internal service protocol, registry-backed execution, and API
   integration.
2. **Intelligence adapter alignment — next:** adapt model-backed providers
   (where they are justified) to this contract. Do not make deterministic
   assessment, knowledge, risk, clinical, social-support or enterprise
   services call a generative model just to claim integration. Keep consent,
   safety and structured-output validation in their respective boundaries.
3. **Model governance — pending:** connect technical evaluation results to
   explicit promotion approval and preserve rollback/audit evidence. Clinical
   review is separate from technical model evaluation.
4. **Streaming and asynchronous inference — pending:** define cancellation,
   deadlines, idempotency, backpressure and partial-result safety semantics.
   Durable asynchronous work requires a shared queue/state store; none is
   introduced by this change.
5. **Performance and scale — pending:** establish baselines on approved
   checkpoints and target hardware before integrating KV cache, dynamic
   batching, GPU worker pools or autoscaling.
6. **Operational economics — pending:** add privacy-preserving usage/cost
   accounting and durable telemetry only after tenant identity, retention and
   deployment boundaries are established.

No external model provider, model download, corpus ingestion, tokenizer
fitting, training, clinical approval, or production deployment is enabled by
this implementation. Synthetic model tests validate runtime mechanics only;
they do not demonstrate clinical suitability, model quality, GPU readiness,
capacity, or production security.
