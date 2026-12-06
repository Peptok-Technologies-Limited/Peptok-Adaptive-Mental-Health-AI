# PAMHA Inference — Stage 1 audit and architecture

**Status:** Architecture proposal based on the repository state inspected on 2026-11-09.
**Scope:** Audit and specification only. This document does not implement a registry, serving API, or production runtime.

**Model configuration update (2026-12-06):** The current default profile is 24 layers,
1,280-wide with 20 heads, FFN width 5,120, context 512 and configured
vocabulary 21,255 (exactly 500,000,000 trainable parameters). Training
validates tokenizer-adjusted parameter counts against configurable
`ModelSizePolicy` bounds; the default policy imposes no 500M floor. The
historical audit findings below predate this change.

## Executive summary

The repository is not starting from zero: it contains a compact decoder-only Transformer, two tokenizer implementations, a governed corpus-preparation pipeline, a resumable training checkpoint, and a single-request local text-generation function. These are useful research/runtime building blocks, but they do not constitute an independent model-serving service.

No trained checkpoint or prepared dataset is present in the repository workspace; `checkpoints/` and `data/` contain only `.gitkeep`. Therefore, this audit could not establish that a trained PAMHA-Core model exists, can be loaded in a deployed environment, or produces meaningful language. Existing tests exercise a small synthetic model and checkpoint. There are no inference-specific tests, streaming or cancellation interfaces, model registry, model lifecycle, deployment configuration, or inference API.

A more immediate blocker was found: the checked-in default training configuration specifies `precision`, while the `TrainingConfig` imported by the training code is defined in `src/pamha_core/configs/__init__.py` and has no such field. The targeted test `tests/test_precision.py::test_training_config_validates_precision` fails with `TypeError: TrainingConfig.__init__() got an unexpected keyword argument 'precision'`. As `train.py` loads that same default config through `TrainingConfig.from_json`, normal training startup is blocked until the duplicate configuration definitions are reconciled. This Stage 1 work records the issue; it does not change training code.

The recommended direction is to preserve the existing PyTorch model and local generation path, resolve the configuration blocker, define a deployable artifact format and compatibility contract, and only then build the registry/loader and serving layers. PAMHA Inference should execute models and report execution facts; PAMHA-Converse, PAMHA-Safety, PAMHA-Knowledge, PAMHA-Memory, and PAMHA-Adapt retain their separate responsibilities.

## 1. Audit scope and evidence

Inspected the model, configuration, tokenizer, corpus verification, training, checkpoint, generation, evaluation, command-line entry points, package metadata, CI workflow, tests, and current artifact/deployment directories. Findings below distinguish repository facts from recommendations.

| Area | Verified repository state |
| --- | --- |
| Model | `src/pamha_core/model/transformer/` implements `PAMHACore`, a decoder-only causal Transformer with learned position embeddings, causal scaled-dot-product attention, residual blocks, and a tied input/output token embedding. |
| Configuration | `ModelConfig` validates positive dimensions, head divisibility, and dropout range. There are two competing modules named `pamha_core.configs`: `src/pamha_core/configs.py` and `src/pamha_core/configs/__init__.py`. Python imports the package directory; its `TrainingConfig` uses legacy `amp` and lacks `precision`, unlike the sibling module. |
| Default model/training settings | `configs/default.json` requests vocabulary 21,255, context 512, width 1,280, 24 layers, 20 heads, FFN width 5,120, dropout 0.1, 1,000 training steps, batch size 16, and `precision: "fp32"`; the exact count is 500,000,000 trainable parameters. Training replaces the configured vocabulary with the prepared tokenizer's actual vocabulary and validates the result against its configurable model-size policy. These settings are configuration, not evidence of a trained model's quality or suitability. |
| Tokenizers | `src/pamha_core/tokenizer/tokenizer.py` supports byte and SentencePiece tokenizers. Corpus preparation requires SentencePiece and trains it from the training split only. Metadata records tokenizer type, vocabulary and special-token IDs; prepared-dataset verification checks the tokenizer corpus digest against the train split. |
| Dataset provenance | The prepared dataset manifest schema is version 2 (`configs/prepared-dataset.schema.json`). Training calls `verify_prepared_dataset`, checks the validation split setting, and records dataset and tokenizer identities in the run/checkpoint metadata. Dataset manifest hashes provide integrity checks, not signed provenance against an editor able to rewrite files and recompute hashes. |
| Training | `train.py` calls `TrainingConfig.from_json` and `pamha_core.training.train`. The trainer seeds Python/PyTorch, selects CUDA when available unless `--cpu` is set, uses AdamW and supports configured fp32/fp16/bf16 precision. The default configuration import mismatch currently prevents loading the checked-in config. |
| Checkpoints | `src/pamha_core/training/checkpoint/` saves `checkpoint.pt` with `format_version: 1`, model state, model config, optimizer/scaler states, step, seed, run identity/manifest, and RNG state. Saving uses a temporary file and atomic replace. Resume checks format version and run identity. |
| Local generation | `src/pamha_core/inference/generate.py` loads `checkpoint.pt`, constructs the model, loads its state and tokenizer, checks vocabulary-size equality, then performs autoregressive generation on CPU or CUDA. It supports temperature sampling, top-k/top-p filtering, repetition penalty, maximum new tokens, and EOS termination. It reloads the model on every call. |
| APIs | REST/JSON WSGI adapters exist for other PAMHA capabilities; none exposes model inference. No inference API, internal service contract, TypeScript SDK, or OpenAPI inference specification exists. |
| Runtime/deployment | `pyproject.toml` requires Python >=3.10 and `torch>=2.0`; SentencePiece is an optional extra. The repository has no FastAPI, Pydantic, Docker/container, model-serving, or monitoring dependency/configuration. Current standard-library WSGI utilities elsewhere in the project are documented for local/reference use, not production serving. |
| Tests/CI | Tests cover tokenizer round trips, checkpoint save/restore and identity mismatch, model forward/context checks, evaluation, and precision helpers. No tests exercise `pamha_core.inference.generate`. CI's selected tests do not include the model/training tests. The precision test currently fails as described above. |
| Artifacts/hardware | No prepared dataset or trained checkpoint is present; only `.gitkeep` files exist under `data/` and `checkpoints/`. No GPU execution, actual model load, model output quality, latency, throughput, or memory result was established by this audit. |

### What works, is partial, or is missing

**Implemented building blocks:** model forward pass and context upper bound; tokenizer encode/decode and metadata; prepared-data verification; checkpoint save/resume for training; a local, non-streaming generation function; CPU model/evaluation tests.

**Partial or unsafe to treat as a serving contract:** checkpoint compatibility is established through Python object contents and `load_state_dict`, not a versioned external model manifest. Generation checks only vocabulary size between tokenizer and model and does not verify tokenizer file digests, tokenizer identity, model/checkpoint version, or a signed artifact manifest. The model loader deserializes a full PyTorch checkpoint with `weights_only=False`; artifacts must therefore be trusted, and this loading pattern is inappropriate for arbitrary uploaded checkpoints.

**Missing:** functional default-config training until the duplicate config issue is fixed; a trained/validated artifact; inference test coverage; safe inference-only export; model registry and lifecycle; robust load/unload/reload behavior; configurable model selection; bounded concurrency and queueing; request-level limits; streaming, cancellation, and stop sequences; deterministic request-scoped seeds; authenticated inference API; tenant/model permissions; operational metrics and deployment.

## 2. Official purpose and module boundaries

**PAMHA Inference — Model Execution and Serving Infrastructure** is the independent capability that accepts an authorized execution request, resolves a validated model deployment, tokenizes input with that model's exact tokenizer, runs generation, and returns a structured result.

| Component | Owns | Does not own |
| --- | --- | --- |
| PAMHA-Core | Model architecture and weights produced by training; model-specific tokenizer compatibility and training provenance. | Serving authentication, tenant policy, conversational state, or safety decisions. |
| PAMHA Inference | Registry/loader/runtime, tokenization for the selected artifact, generation controls, request lifecycle, execution resource limits, model/version selection interface, and execution telemetry. | Conversation orchestration, clinical judgments, safety assessment, retrieval, user memory, recommendations, or model training. |
| PAMHA-Converse | Conversation turn and dialogue orchestration; calls Inference when generation is required. | Model weight loading and low-level runtime management. |
| PAMHA-Safety | Independent safety policy, restriction/withholding decisions, and authorized escalation. | Being replaced by output text generation or a sampling filter in Inference. |
| PAMHA-Knowledge | Authorized evidence retrieval and provenance. | Training the model implicitly or being conflated with prompt/model execution. |
| PAMHA-Memory | Consent-controlled contextual state, retention, and deletion. | Implicit prompt retention or model-training reuse by Inference. |
| PAMHA-Adapt | Cross-module recommendation/adaptation coordination. | Selecting clinical action by interpreting raw model output as a diagnosis. |
| Integrating platform | Its users, identity, consent, UI, customer-owned content, and authorized use of outputs. | Supplying an untrusted tenant identity in the request body as authentication. |

The execution path must not silently persist prompts or outputs, update weights, or use requests for training. Inference execution is not permission for those purposes.

## 3. Target architecture

```text
Authorized internal PAMHA service or external platform
  - obtains end-user consent/purpose under its own policy
  - sends minimized request with server-side credential
       |
       v
PAMHA Inference API / internal service adapter
  - authenticates caller through injected host authenticator
  - derives tenant and scopes from verified principal
  - validates payload, limits, timeout and request lifecycle
       |
       v
Request manager
  - tenant/model authorization and deployment-policy resolution
  - bounded admission, concurrency and cancellation
       |
       +------ Model registry
       |         manifest, immutable artifact references, status
       |         active deployment/configuration and rollback
       |
       +------ Model loader
       |         checksum/signature policy, format/config validation
       |         tokenizer compatibility, safe load/unload/reload
       |
       v
Model execution runtime
  - model + exact tokenizer loaded on an explicit CPU/GPU device
  - context and memory checks; inference mode; generation engine
  - optional stream adapter; no conversation memory
       |
       v
Structured result + request/version/token/timing metadata
  - no prompt/response retention by default
  - logs and metrics exclude mental-health text

Separate policy integrations:
  PAMHA-Safety decides safety restrictions/escalation
  PAMHA-Converse owns turns and conversation context
  PAMHA-Knowledge provides separately authorized retrieval
```

Stage 2–3 should remain a small Python package/service composition. Registry, loading, tokenization, execution, and generation can start as explicit Python interfaces inside one deployable unit. Do not create mandatory microservices, distributed caches, continuous batching, or a custom scheduler before a measured need exists. Safety gating is an explicit integration contract: a missing/failed required safety decision must not be interpreted by Inference as permission to proceed.

## 4. Component responsibilities and interfaces

1. **Inference request manager:** validate schema and limits; resolve caller's model entitlement from authenticated tenant context; assign request ID/deadline; choose the allowed model deployment; report accepted/running/completed/cancelled/failed states. Never trust a request-body tenant ID.
2. **Model registry:** expose immutable model-version records and deployment status; record artifact and tokenizer references/digests, compatibility metadata, validation evidence, and lifecycle changes. Store artifacts in a controlled filesystem/object store; keep paths/URLs out of caller-controlled input.
3. **Model loader:** load only registry-approved immutable artifacts; validate manifest schema, expected architecture, config, checkpoint format, tensor names/shapes/dtypes, and tokenizer identity before activation; fail closed on mismatch. Load/unload/reload must be atomic from the request manager's perspective so in-flight work is not silently switched mid-request.
4. **Tokenization engine:** resolve tokenizer only from the selected model manifest; verify exact files and special-token IDs; reject IDs outside model vocabulary; count prompt tokens before scheduling; decode only generated output according to the same tokenizer. Never accept arbitrary caller-provided token IDs from external clients.
5. **Execution runtime:** construct and retain a bounded set of loaded model instances; call `eval()` and inference/no-grad mode; enforce context, device, memory and concurrency policies; return structured execution errors. The first implementation may support one model instance/device per worker.
6. **Generation engine:** expose validated greedy and sampling configurations, maximum output tokens, EOS and stop-sequence behavior, request-scoped reproducibility when supported, and explicit finish reasons. Defaults and hard limits are deployment policy, not caller-overridable without bounds.
7. **Streaming engine:** later stream incremental text/events with request IDs, backpressure, disconnect detection and cancellation. A disconnected/partially streamed request is not reported as successfully completed. This is Stage 4, not present today.
8. **Performance manager:** initially bound queue/concurrency and expose CPU/GPU selection. Establish baseline before adding batch scheduler, KV cache, prefix cache, quantization or continuous batching.
9. **Observability:** capture request ID, tenant pseudonymous identifier, model/version, status/error class, prompt/completion token counts, queue/load/generation durations, and device. Avoid prompt, completion, raw user identifiers, journal text, or retrieved sensitive content in logs. Metrics must aggregate without leaking tenant-specific small cohorts.

Recommended internal interfaces (names illustrative, not implemented):

```text
ModelRegistry.resolve(model_id, version_or_deployment, principal) -> ModelRecord
ModelLoader.validate_and_load(record, device_policy) -> LoadedModel
TokenizerAdapter.encode/decode(text_or_ids, manifest) -> token data/text
GenerationEngine.generate(loaded_model, token_ids, options, deadline) -> GenerationResult
InferenceService.generate(principal, request) -> GenerationResult
```

These are contracts, not a commitment to preserve these exact Python names.

## 5. Model manifest and lifecycle specification

### Required manifest fields

The Stage 2 manifest should be JSON with a schema version. It is deployment metadata, distinct from both the training run manifest and the prepared-dataset manifest.

| Field | Requirement |
| --- | --- |
| `manifest_schema_version` | Version of the manifest contract. |
| `model_id`, `name`, `model_version` | Stable, non-tenant-specific model identity and immutable semantic or release version. |
| `architecture_id`, `architecture_version`, `architecture_config` | Allowlisted implementation identity and validated dimensions. Current first candidate: `pamha_core.decoder_transformer` with the exact config needed to instantiate `PAMHACore`. |
| `checkpoint` | Storage reference, format identifier/version, byte size, SHA-256 digest; authenticity/signature metadata where deployment requires it. Do not accept client-supplied paths. |
| `tokenizer` | Stable tokenizer ID/version/type; vocabulary size; pad/BOS/EOS/UNK IDs; all tokenizer file references and SHA-256 digests; training corpus digest/provenance reference when available. |
| `context_length` | Must match the architecture config and be a positive bounded integer. |
| `execution` | Allowlisted devices and supported precision/dtypes, plus any runtime compatibility constraints. A manifest declaration alone does not establish hardware support. |
| `provenance` | Training run ID, PAMHA-Core package/source version, dataset identity/manifest digest, registration timestamp and artifact origin. Do not include raw user or corpus text. |
| `lifecycle` | Current status and status timestamps; status changes are audited, not edited without history. |
| `validation` | Compatibility-check results, test/evaluation report references, reviewer/approver identities as appropriate, dates, and policy version. Passing technical validation is not clinical validation. |

Example shape (illustrative only; it is not an approved or registered model):

```json
{
  "manifest_schema_version": 1,
  "model_id": "pamha-core",
  "name": "PAMHA-Core",
  "model_version": "0.1.0",
  "architecture_id": "pamha_core.decoder_transformer",
  "architecture_version": 1,
  "architecture_config": {
    "vocab_size": 21255,
    "context_length": 512,
    "width": 1280,
    "layers": 24,
    "heads": 20,
    "feed_forward_dim": 5120,
    "dropout": 0.1
  },
  "parameter_count": 500000000,
  "checkpoint": {
    "format": "pytorch-state-dict",
    "format_version": 1,
    "artifact_ref": "registry-controlled://models/pamha-core/0.1.0/weights",
    "sha256": "<64 lowercase hexadecimal characters>"
  },
  "tokenizer": {
    "tokenizer_id": "pamha-core-tokenizer",
    "version": "dataset-bound-version",
    "type": "sentencepiece",
    "vocabulary_size": 21255,
    "special_tokens": {"pad_id": 0, "bos_id": 1, "eos_id": 2, "unk_id": 3},
    "files": [
      {"name": "tokenizer.model", "sha256": "<64 lowercase hexadecimal characters>"},
      {"name": "tokenizer.json", "sha256": "<64 lowercase hexadecimal characters>"}
    ]
  },
  "context_length": 512,
  "execution": {"devices": ["cpu"], "precisions": ["fp32"]},
  "provenance": {
    "training_run_id": "<opaque run identifier>",
    "dataset_identity": "<opaque digest>",
    "dataset_manifest_sha256": "<64 lowercase hexadecimal characters>",
    "pamha_core_version": "0.1.0"
  },
  "lifecycle": {"status": "registered", "registered_at": "<RFC 3339 timestamp>"},
  "validation": {"status": "not_validated", "reports": []}
}
```

The concrete JSON Schema, identifier policy, signature/attestation scheme, artifact storage format, retention, and migration rules are Stage 2 decisions. Do not publish this example as an actual model record.

### Lifecycle

```text
REGISTERED -> VALIDATING -> AVAILABLE -> ACTIVE
                  |              |          |
                  v              v          v
           FAILED_VALIDATION   DISABLED   DISABLED

AVAILABLE or ACTIVE -> DEPRECATED -> DISABLED
```

- `REGISTERED`: metadata/artifact reference received; not loadable for normal requests.
- `VALIDATING`: integrity, architecture, config, tokenizer and runtime checks in progress.
- `AVAILABLE`: validated immutable version; not necessarily selected for traffic.
- `ACTIVE`: selected by an explicit deployment policy for authorized callers. Activation is an auditable deployment operation, not a property inferred from file presence.
- `DEPRECATED`: no new default selection; existing pinned use follows a documented migration/retirement policy.
- `DISABLED`: immediately ineligible for new requests; unload after in-flight work resolves or is safely cancelled.
- `FAILED_VALIDATION`: failed validation, with reason and report reference; cannot activate.

Keep model versions immutable. Activate by moving a deployment pointer to a validated version, not by overwriting weights. Roll back by selecting a prior validated version and recording the actor, reason, time, compatibility policy, and affected deployment. Revalidate after runtime or architecture changes. Never automatically fall back to an unvalidated or merely present checkpoint.

## 6. API and integration contract proposal

No endpoint below currently exists. A versioned REST/JSON adapter can be added in Stage 4 after the model service interface is stable.

| Proposed route | Purpose/access |
| --- | --- |
| `GET /v1/inference/models` | List only model versions the authenticated principal may discover/use. |
| `GET /v1/inference/models/{model_id}` | Retrieve permitted immutable model metadata. |
| `GET /v1/inference/models/{model_id}/availability` | Deployment readiness/status; do not reveal host paths or internal secrets. |
| `POST /v1/inference/generate` | One non-streaming generation request. Model may be explicit only if principal is entitled; otherwise resolve server-side tenant deployment policy. |
| `POST /v1/inference/generate:stream` | Future streaming protocol, with explicit event and cancellation semantics. |
| `DELETE /v1/inference/requests/{request_id}` | Cancel an authorized in-flight request. |
| `GET /health/live`, `GET /health/ready` | Operational liveness/readiness; readiness checks allowed model/runtime state. |
| Restricted internal metrics endpoint/exporter | Operational metrics, never public tenant data or prompts. |

Suggested request fields:

```json
{
  "model": {"id": "pamha-core", "version": "0.1.0"},
  "input": {"text": "Caller-authorized input"},
  "generation": {
    "max_new_tokens": 64,
    "strategy": "sampling",
    "temperature": 0.8,
    "top_k": 40,
    "top_p": 0.9,
    "stop_sequences": []
  },
  "request_id": "caller-correlation-id"
}
```

Suggested response fields: `request_id`, resolved `model_id`/`model_version`, generated `text`, `finish_reason` (`eos`, `length`, `stop_sequence`, `cancelled`), usage token counts, and non-sensitive timing/status metadata. Do not include hidden chain-of-thought or claim clinical reasoning/effectiveness.

Validate byte/request size, prompt token count, generation parameter ranges, maximum total tokens, deadline, and caller quota before model execution. Use structured errors such as `invalid_request`, `unauthorized`, `model_not_found`, `model_unavailable`, `context_length_exceeded`, `rate_limited`, `capacity_exceeded`, `deadline_exceeded`, `cancelled`, and `inference_failed`. Errors must not include stack traces, filesystem paths, secrets, or submitted text.

### Versioning and client integration

Use `/v1` for the HTTP contract and explicit manifest schema version separately. Additive response fields may be compatible; changing tokenization, generation defaults, finish reasons, or model resolution policy needs a documented compatibility/release decision. Provide a Python client first for PAMHA services; add TypeScript or other SDKs only after the external contract stabilizes. Do not place long-lived credentials in browser/mobile clients.

PAMHA-Converse should call an internal typed service interface or authenticated service API. It owns conversation state and decides what context to pass. Other modules use narrowly scoped identities and APIs; none should load checkpoint files directly.

## 7. Security, privacy, and safety requirements

- **Authentication and tenant context:** the API boundary verifies credentials and creates a trusted principal with tenant, scopes, and permitted model deployments. No hardcoded Peptok tenant or privileged product branch.
- **Authorization:** authorize model discovery and each inference operation separately; enforce tenant-to-model policy on the server. Separate operational/admin lifecycle permissions from inference caller permissions.
- **Input/resource controls:** cap body bytes, prompt tokens, output tokens, deadline, concurrency, queue size, and per-tenant usage. Reject unsupported content types and malformed/non-finite generation parameters. Backpressure rather than unbounded memory queues.
- **Artifact trust:** accept only registry-controlled artifacts. Validate hashes and immutable version references before deserialization. A SHA-256 digest detects modification only when the expected digest is trusted; use signed manifests or an equivalent controlled approval chain for artifacts crossing trust boundaries. Do not load arbitrary pickle/PyTorch checkpoint files supplied by callers. Prefer an inference-only tensor format with a safe loader after compatibility is tested; convert training checkpoints in a controlled offline export step.
- **Data minimization:** no prompt/response storage by default. Keep prompts, outputs, journals, therapist communications, minors' information, and direct identifiers out of application logs, traces, metrics, and error messages. If a separately authorized retention feature is ever added, document purpose, consent, retention, deletion, region, access, and processor terms.
- **No training reuse:** inference inputs/outputs must not be used for training, fine-tuning, evaluation datasets, or human review by default. Any such use requires a distinct lawful/consented process and data governance.
- **Secrets and transport:** TLS at ingress; service credentials through a secret manager; rotation and revocation; least privilege; no secrets in logs or model manifests.
- **Audit:** record security-relevant model registration, validation, activation, disablement, rollback, access denial, and admin actions using pseudonymous actor/tenant references and no content.
- **Safety boundary:** PAMHA-Safety remains authoritative. Inference neither assigns risk nor substitutes generated text for a Safety decision. Define caller-specific Safety pre/post conditions and fail-closed behavior before a product allows the output to reach an end user. Inference availability is not a crisis response guarantee.
- **Operational isolation:** isolate model runtime from arbitrary code and untrusted model artifacts; enforce OS/container resource controls when deployment is introduced. Test cross-tenant access and model-authorization boundaries.

## 8. Technology assessment

| Technology | Recommendation | Rationale and caveat |
| --- | --- | --- |
| Python | Retain | Existing model, tokenizer, trainer and dependencies are Python. The package floor is 3.10; production selection should follow supported PyTorch/platform versions. |
| PyTorch | Retain for first runtime | Existing model is `torch.nn.Module`; dependency is `torch>=2.0`, and attention uses `scaled_dot_product_attention`. Verify CPU/CUDA operations against the exact supported matrix. |
| FastAPI | Candidate for a new external inference adapter, not an automatic choice | No FastAPI exists now. Async HTTP, request schemas and streaming are useful in Stage 4, but first stabilize a synchronous internal service and measure how model execution interacts with the event loop/thread pool. Keep model work off the event loop. Alternatively, reuse the repository's existing WSGI conventions for a simpler first non-streaming API. Decide at Stage 4 based on deployed server/operator needs. |
| Pydantic | Optional if FastAPI is chosen | Not currently a dependency. Could provide request validation but must enforce explicit token/resource limits and avoid coercion surprises. JSON Schema is useful for language-neutral contract publication. |
| Pytest | Retain | Already used. Add inference unit tests with tiny deterministic synthetic models, plus checkpoint-dependent integration tests gated on an explicitly supplied approved artifact. |
| SentencePiece | Retain for current prepared model artifacts | The training data pipeline requires it. The exact model file, metadata, special IDs and hashes must travel with the model version. |
| Checkpoint format | Separate training resume from inference release | Current `checkpoint.pt` carries optimizer/scaler/RNG state and uses pickle-based PyTorch serialization. Produce an inference-only export with explicit format/version and verified checksums; choose safe tensor serialization only after tests confirm tied-weight and loading behavior. |
| CUDA / CPU | Support CPU baseline; CUDA optional and capability-detected | Current scripts choose CUDA when available. No hardware matrix or GPU benchmark was available in this audit. Avoid claiming GPU support for a specific deployment until tested. |
| Docker | Defer until runtime/service boundary is implemented | No container build exists. Add reproducible image only when Stage 8 has a tested service, controlled model mounting and a deployment target. |
| Monitoring/profiling | Start with low-cardinality structured execution metrics and local profiling | No inference monitoring dependency or exporter exists. Keep sensitive content out; select a metrics backend only after hosting/operations decisions. |

## 9. Repository structure direction

Avoid creating a competing model implementation or duplicating the tokenizer. Evolve the current packages:

```text
src/pamha_core/
  model/                 existing PAMHA-Core architecture
  tokenizer/             existing tokenizer implementations
  training/              training and resumable training checkpoint
  inference/             current generate.py; later explicit service/runtime APIs
    registry/            model manifest parsing and lifecycle
    runtime/             model load/unload/device/context controls
    generation/          request options and decoding
    api/                 later HTTP adapter, separate from runtime
    schemas/             versioned contracts
    monitoring/           privacy-safe execution telemetry
tests/
  test_inference_*.py
  integration/           optional approved-checkpoint and hardware tests
docs/
  pamha-inference-stage-1.md
```

The nested layout is a direction, not a Stage 1 directory creation requirement. Keep model architecture in `model/`, tokenizer in `tokenizer/`, and training resume format in `training/`. Stage 2 should decide if nested packages are justified after defining concrete interfaces; avoid empty placeholder packages.

## 10. Testing and validation strategy

### Run immediately on CPU/synthetic inputs

- Configuration construction, strict manifest parsing, dimensional invariants, architecture allowlist, and invalid/unknown fields.
- Tiny model forward pass, logits shape, context boundary, invalid token IDs, CPU execution and `eval()`/inference mode behavior.
- Tokenizer encode/decode, tokenizer file integrity, special-token IDs, exact model/tokenizer vocabulary compatibility and mismatch rejection.
- Inference-only checkpoint export/load, missing/corrupt files, hash mismatch, missing/unexpected tensor keys, shape/dtype mismatch, and load-state failure handling.
- Generation options: greedy determinism, sampling bounds, top-k/top-p, output-token cap, EOS, stop sequences, context handling, finish reasons, and no completion claim after cancellation.
- Loader lifecycle: concurrent initial load, failed load cleanup, atomic activation/reload/disable, in-flight request behavior, unload and rollback.
- Request limits, deadline/cancellation, queue backpressure, structured error shape, and no sensitive request text in logs.
- Authentication principal/model permissions and cross-tenant negative tests using two synthetic principals.
- CLI/API contract tests and OpenAPI/schema parity when those interfaces are implemented.

### Requires a real approved checkpoint

- Load the exact exported PAMHA-Core model and its tokenizer; compare model output with the training implementation on fixed token inputs.
- Check numerical tolerance across supported devices/precisions, context limit and generation regression.
- Evaluate language quality separately with a governed evaluation set; do not infer clinical validation from loss or fluent output.
- Test export provenance against training run/dataset/tokenizer identities and verify expected integrity/signature behavior.

### Requires target hardware/environment

- CPU/GPU correctness for each supported PyTorch/CUDA/driver/device matrix.
- Peak and steady memory, model load time, first-token latency, tokens/sec, p50/p95/p99 end-to-end latency, queue behavior, concurrency, overload and process restart.
- Streaming disconnect/cancellation, backpressure, readiness/liveness, deployment rollback, resource limits, and tenant isolation under the actual production topology.

Report model quality separately from serving performance. Synthetic random weights verify software mechanics only; they do not demonstrate a useful language model, mental-health suitability, or clinical validity.

## 11. Risks, dependencies, and unresolved decisions

### Verified blockers/risks

1. **Training configuration collision (blocking):** `configs.py` and `configs/__init__.py` define divergent classes. The import used by training resolves to the package directory, which rejects the checked-in `precision` property. The targeted precision test fails; default training config cannot be loaded as written.
2. **No actual model artifact:** no prepared corpus or trained checkpoint is present. Architecture compatibility and real generation cannot be confirmed.
3. **Untrusted checkpoint deserialization:** the current generator calls `torch.load(..., weights_only=False)`. Only trusted, access-controlled checkpoints may be used; Stage 2 should establish a safe inference artifact/export path before any uploadable model registry.
4. **Tokenizer identity is under-checked at inference:** vocabulary-size equality does not prove tokenizer identity; same-sized tokenizers can assign different IDs. Verify exact tokenizer artifact digests/manifest identity.
5. **No serving limits or API:** `generate()` has no external request admission, tenant auth, queue, request deadline, cancellation, or deployment-level output cap. A caller can request a large token count in this local helper.
6. **No inference test or CI gate:** generation, model reload, tokenizer mismatch and deployment boundary lack automated inference coverage; CI's current selection does not catch the precision regression.
7. **No deployment evidence:** no container, serving server, production runtime, model registry, GPU/CPU support matrix, security review, latency benchmark or monitoring backend is established.

### Decisions required before later implementation stages

- Which Python/PyTorch versions, operating systems, CPU architectures, CUDA versions, and minimum hardware are supported?
- Is the first deployment single-process/self-hosted, customer-dedicated, or managed multi-tenant? Which topology and data region?
- Which artifact signing/approval chain and inference-only checkpoint format are approved?
- Is model version selected by a caller, a tenant deployment pointer, or both with authorization?
- Which authentication provider, secret rotation, tenant credential lifecycle and rate/quota policy will be used?
- What request-content retention policy, privacy/legal review, and data deletion behavior apply?
- Which safety integration is required before generated outputs can be delivered to end users, and what is its fail-closed contract?
- Which model quality evaluation is governed and approved for a language model trained on the eventual dataset?
- Is FastAPI justified for the external adapter, or should the first API follow existing WSGI patterns?
- What operational service levels, capacity goals, and incident ownership are required?

## 12. Implementation roadmap for Stages 2–8

| Stage | Scope and exit gate |
| --- | --- |
| **2 — Registry and loading** | First reconcile the configuration collision. Specify and validate a versioned model manifest; separate resumable training checkpoints from inference exports; bind architecture/config/tokenizer/files using digests and trusted artifact provenance; implement an explicit registry/lifecycle and CPU load/unload/reload. Exit only when invalid, corrupt, untrusted, or incompatible artifacts fail closed and tiny synthetic tests pass. |
| **3 — Core inference engine** | Refactor the existing local generator behind a typed service; preserve behavior with regression tests; add explicit greedy/sampling policies, EOS/stop/context/token limits, deterministic request options, structured results/errors, inference-mode and device checks. Validate with synthetic weights; do not claim model quality until an approved trained checkpoint exists. |
| **4 — API and streaming** | Decide HTTP framework and auth boundary; implement versioned request/response and model discovery/availability; bounded timeouts/errors; add streaming and cancellation with truthful completion state; publish OpenAPI and initial Python client. Ensure this calls the reusable runtime rather than duplicating model loading. |
| **5 — Performance** | Benchmark baseline first. Add bounded concurrency/queue and device resource accounting; optimize only measured bottlenecks. Consider dynamic batching/KV cache/quantization after correctness and memory tests demonstrate benefit and quality impact. |
| **6 — Security and multi-tenant serving** | Add verified tenant principal, model entitlements, credential/rotation integration, per-tenant quotas, request bounds, content-free audit logs, and tenant isolation tests. Complete threat/privacy review and integrate Safety policy; Peptok remains an ordinary tenant. |
| **7 — Evaluation and reliability** | Separate quality evaluation from serving performance; versioned model regression suite, CPU/GPU correctness, latency/throughput/memory, error/availability metrics, tracing without content, load/restart tests, and operational alerting. Require approved evaluation data and no clinical-effectiveness claims. |
| **8 — Production readiness** | Choose hosting/region and reproducible dev/staging/prod; container/deployment automation, artifact promotion/rollback, secrets, backup/recovery, SLO/capacity, incident/on-call, privacy/legal/security approvals, customer integration docs and release governance. Gate production launch on a compatible trained model and a completed readiness review. |

Stages are sequential gates, not assumptions. Re-audit actual code and artifacts before starting each stage. PAMHA Inference should not be described as production-ready until Stage 8 evidence demonstrates that status.

## 13. Stage 1 completion report

- **Inspected:** model, configuration definitions, tokenizer, training pipeline/checkpoint, local generation/evaluation, CLI entry points, prepared dataset manifest/verifier, package dependencies, tests, CI, deployment/artifact directories, and PAMHA module architecture.
- **What exists:** PyTorch causal Transformer, tokenizer pipeline, approved-corpus preparation/verification, resumable training-checkpoint code, and a local generation function.
- **What works in the targeted validation:** 9 of 10 selected tokenizer/checkpoint/model/evaluation/precision tests passed; the precision configuration test failed on the imported `TrainingConfig` definition. These tests use small/synthetic models and do not establish trained-model quality.
- **What is incomplete/missing:** actual dataset and checkpoint, validated inference artifact, serving API/registry/lifecycle, streaming/cancellation, inference tests/CI, auth/tenant isolation for inference, limits/queueing, deployment, monitoring, and hardware/performance evidence.
- **Architecture decisions:** keep inference independent of product UI and conversational state; reuse PAMHA-Core/PyTorch; model/version and tokenizer are immutable paired artifacts; trusted service boundary derives tenant/model access; do not silently retain or train on requests; Safety/Converse/Knowledge/Memory/Adapt remain distinct.
- **Compatibility risks:** duplicate config modules; pickle-based full checkpoint; tokenizer compatibility currently reduced to vocabulary size; checkpoint format tied to training internals; no actual artifact against which to validate.
- **Next stage:** fix and test the configuration collision before Stage 2 registry work, then build manifest/loader/export around a tiny synthetic checkpoint and later verify against a real approved checkpoint. Proceed beyond this Stage 1 specification only after review/approval.

Stage 1 is complete as an architecture/audit deliverable, not as implementation or production readiness. No Stage 2–8 code was implemented.

## Stage 2 follow-up

The configuration collision identified above was resolved in Stage 2: the active `pamha_core.configs` package now exposes the `precision` field expected by the trainer, and the unreachable sibling `configs.py` duplicate was removed. The legacy local generator now uses PyTorch's restricted `weights_only=True` loader; the registry converter and loader also use restricted loading. The current registry/loader implementation and its limitations are documented in [PAMHA Inference — Model Registry and Loading](pamha-inference-model-registry.md). A trained checkpoint remains absent, so Stage 1's artifact and quality limitations still apply.
