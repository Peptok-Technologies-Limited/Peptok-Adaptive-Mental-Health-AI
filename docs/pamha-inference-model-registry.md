# PAMHA Inference — Model Registry and Loading (Stage 2)

## Status and scope

Stage 2 adds local model-version registration, JSON Schema validation, artifact integrity checks, a safe inference-weight format, a PAMHA-Core architecture adapter, CPU model loading, runtime lifecycle management, activation, deprecation, and rollback. Activation and serving now also fail closed unless the host injects a trusted release verifier.

This is a local, single-process development/reference component. It does not expose an inference API, authenticate callers, provide tenant isolation, host a production model, or demonstrate trained-model quality. No trained checkpoint was available in the repository when this stage was implemented. The included test weights are synthetic and only verify infrastructure behavior.

## Components and storage

- `ModelRegistry` persists manifests and lifecycle/audit events in SQLite. Checkpoints and tokenizer files stay in a local approved storage root; large model files are never stored in SQLite.
- `LocalArtifactStore` resolves POSIX-style relative references beneath that root and rejects absolute paths, traversal, and symlinks resolving outside it. `ArtifactStore` is the interface for a future approved object-store implementation.
- `model-manifest.schema.json` is the version 1 JSON Schema. `validate_manifest()` applies it with JSON Schema Draft 2020-12 validation and additional cross-field checks. Unsupported schema versions are rejected; a future version needs a versioned schema and explicit migration/reader policy, not silent coercion.
- `ModelLoader` maps `(architecture, architecture_version)` to an explicit adapter. The initial adapter is `pamha_core.decoder_transformer@1`. Other architectures can supply an adapter without registering model names or checkpoint paths in code.
- `ModelManager` combines persistent lifecycle state with process-local loaded models and inference leases. Registry/lifecycle records persist across process restarts; loaded weights and leases do not.

The local database, model files, and audit history need operator-controlled filesystem permissions and backup/deletion policies. The local SQLite database is not an authentication, multi-tenant, or hostile-process isolation boundary.

## Manifest v1

Every manifest requires:

- Stable `model_id` and immutable `model_version`, plus model name/family.
- Architecture identifier/version and JSON model config.
- Tokenizer ID/version, vocabulary size, tokenizer type/path, checksums for tokenizer files, and exact special-token IDs.
- Context length, checkpoint path/format/SHA-256.
- Supported devices and precisions.
- Validation and deployment status, description, limitations.

Optional fields include parameter count, creation/registration/validation timestamps, capabilities, and validation report. Registration overwrites caller-supplied lifecycle status with `registered`/`pending` and assigns a registration timestamp. Secrets and private training data do not belong in manifests.

`validation_status=passed` records technical compatibility only: checksum,
schema, tokenizer/configuration, tensor-shape, and readiness checks. It is not
quality, safety, legal, clinical, or deployment approval.

Example shape:

```json
{
  "schema_version": 1,
  "model_id": "pamha-core",
  "model_name": "PAMHA-Core",
  "model_family": "language-model",
  "model_version": "0.1.0",
  "architecture": "pamha_core.decoder_transformer",
  "architecture_version": 1,
  "model_config": {
    "vocab_size": 21255, "context_length": 512, "width": 1280,
    "layers": 24, "heads": 20, "feed_forward_dim": 5120, "dropout": 0.1
  },
  "parameter_count": 500000000,
  "tokenizer_id": "pamha-core-tokenizer",
  "tokenizer_version": "prepared-dataset-version",
  "vocabulary_size": 21255,
  "context_length": 512,
  "checkpoint_path": "artifacts/pamha-core/0.1.0/model-state.pt",
  "checkpoint_format": "pytorch_state_dict_v1",
  "checkpoint_checksum": "<64 lowercase hexadecimal characters>",
  "tokenizer": {
    "type": "sentencepiece",
    "path": "artifacts/pamha-core/0.1.0/tokenizer",
    "files": {
      "tokenizer.json": "<64 lowercase hexadecimal characters>",
      "tokenizer.model": "<64 lowercase hexadecimal characters>"
    },
    "special_tokens": {"pad_id": 0, "bos_id": 1, "eos_id": 2, "unk_id": 3}
  },
  "supported_devices": ["cpu"],
  "supported_precisions": ["fp32"],
  "validation_status": "pending",
  "deployment_status": "registered",
  "description": "Set by the model owner.",
  "limitations": ["A manifest is not evidence of clinical validation."]
}
```

The example is illustrative, not a registered model or claim that a compatible artifact exists.

## Checkpoint compatibility and trust boundary

The training pipeline writes version-3 `checkpoint.pt` files with model/config, optimizer, scheduler, scaler, RNG, step/epoch/token progress, tokenizer identity and file hashes, dataset version, training configuration, run identity, and software versions. A SHA-256 sidecar detects corruption and a separate HMAC-SHA256 signature authenticates the checkpoint before loading. `PAMHA_CHECKPOINT_SIGNING_KEY_ID` and `PAMHA_CHECKPOINT_SIGNING_KEY` must be injected from an external secret store to train or verify these artifacts; the key is distinct from the dataset-manifest key. A checksum without a valid signature is insufficient. The file remains a training-resume artifact, not the registry's inference format. Legacy version-1 and version-2 training checkpoints remain readable through the restricted weights-only loader, but lack the format-3 authenticated integrity guarantee.

Registry execution uses `pytorch_state_dict_v1`: a PyTorch file containing only a string-to-tensor model state dictionary. Loading uses `torch.load(..., weights_only=True)`, after verifying the registered SHA-256. It rejects non-tensor entries, missing/unexpected keys, tensor shape/type mismatch, config-vocabulary/context mismatch, incompatible embedding/output dimensions, and failed CPU readiness forward passes. The architecture adapter is an allowlist; manifest contents never select or execute arbitrary Python classes.

To convert a trusted training run, an operator must explicitly attest to the source artifact's provenance. The converter verifies the checkpoint checksum and, for format v3, the HMAC signature; it reads the training checkpoint with PyTorch's restricted `weights_only=True` loader, then writes only the model state dictionary. It does not execute arbitrary pickle globals. Never register externally supplied or untrusted checkpoints. Conversion creates a new file without overwriting an existing destination:

```python
from pathlib import Path
from pamha_core.inference import export_training_checkpoint

export = export_training_checkpoint(
    Path("checkpoints/run/checkpoint.pt"),
    Path("model-storage/artifacts/pamha-core/0.1.0/model-state.pt"),
    trusted_source=True,  # Only for a verified, access-controlled training run.
)
print(export["checkpoint_checksum"])
```

The local `generate()` helper reconstructs compatible training checkpoints using the shared loader, verifies version-3 checkpoint signatures and checksum plus tokenizer file digests, and checks tokenizer IDs against the model vocabulary. It remains a local convenience function: it does not consult the registry manifest or provide a service API. Registry generation continues to use the independently validated inference artifact.

A checksum detects modification relative to the registered digest; it does not prove who trained or approved the artifact. The registry does not implement manifest signatures, remote trust roots, or supply-chain attestations. `ModelManager.activate()` and active-model loading therefore require an injected `ModelReleaseVerifier`. Its host implementation must independently verify a signed release attestation bound to the exact model/checkpoint/tokenizer artifacts and the required data-rights, evaluation, safety, and deployment approvals. Missing, negative, malformed, or unavailable verification fails closed. No verifier or trust root is supplied by this repository; a WSGI host must pass it to `create_app(release_verifier=...)`. Protect manifests, SQLite, artifacts, and the conversion environment with access controls. The registry rejects reuse of a checkpoint path for a second registered model version. Writes outside the registry are not blocked by Python; use filesystem/object-store immutability and ACLs for deployment-grade protection.

## Tokenizer and model compatibility

Validation resolves only the tokenizer referenced in the manifest, verifies every declared file digest (including `tokenizer.json`; SentencePiece also requires `tokenizer.model`), loads that exact implementation, and compares type, vocabulary size, and pad/BOS/EOS/UNK IDs. SentencePiece's embedded `dataset_version`, when present, must equal `tokenizer_version`. A probe encode must produce only in-vocabulary IDs. A byte tokenizer has fixed implementation metadata; its file hash and declared tokenizer version bind the registered artifact.

The architecture adapter checks model config against manifest vocabulary and context lengths and validates PAMHA-Core embedding and output-projection dimensions. The strict checkpoint key/shape checks enforce all remaining parameter dimensions (layers, heads, width, learned position embedding, normalization, and tied weights); weights are never reshaped or silently dropped. Technical compatibility does not validate tokenizer semantic provenance, model quality, safety, or clinical suitability.

## Lifecycle and versioning

```text
REGISTERED -> VALIDATING -> AVAILABLE -> LOADING -> ACTIVE
                  |              |          |          |
                  v              v          v          v
          FAILED_VALIDATION   DISABLED  LOADING_FAILED  UNLOADING
                                ^          |              |
                                +----------+---- AVAILABLE/DEPRECATED
```

`DEPRECATED` can retain an existing active deployment pointer, but selecting it for activation/rollback requires `allow_deprecated=True`. Deployment selection is stored separately from lifecycle state so a deprecated version may remain the current deployment until explicitly replaced.

- Registration only records metadata and references; it never validates or executes a model.
- Validation calculates/rechecks artifact checksums, validates schema/tokenizer/config/tensor compatibility, constructs on CPU, and runs a small readiness forward pass.
- Loading rechecks digests and compatibility. CPU is the baseline. CUDA is accepted only when declared and available; bfloat16 CUDA also checks device support. Unsupported or failing settings raise errors.
- Activation loads the candidate before atomically changing the per-model active-version pointer. A failed candidate load leaves the prior active pointer and version intact.
- Explicit versions support upgrades and rollback; a newer version is not assumed to be better.
- A `lease()` prevents deactivation/unload while a manager-tracked operation is in flight. All runtime users must use leases. This is a process-local guard, not a cross-process scheduler.
- Deactivation removes the active pointer and unloads the process-local model. CUDA cache cleanup is requested when available; the code does not claim that deleting references guarantees physical GPU memory release.
- Startup marks interrupted validation/loading operations failed; interrupted unloads with an existing active pointer are restored as active metadata and can be loaded lazily.
- Every registration/state transition records a timestamp and cause. Metadata updates are limited to description, limitations, and capabilities.

## Local API usage

```python
from pathlib import Path
from pamha_core.inference import ModelLoader, ModelManager, ModelRegistry

registry = ModelRegistry(Path("model-storage"))
registry.register(manifest)  # See the manifest schema; artifacts must already be under the root.
manager = ModelManager(registry, ModelLoader(registry), release_verifier)
report = manager.validate("pamha-core", "0.1.0")
loaded = manager.activate("pamha-core", "0.1.0", cause="operator-approved release")

with manager.lease("pamha-core", "0.1.0") as model:
    prompt_ids = model.tokenizer.encode("PAMHA")
    # Stage 3 will provide the typed generation API; Stage 2 only loads the model.

manager.deactivate("pamha-core", "0.1.0", cause="operator deactivation")
```

For version discovery use `registry.versions("pamha-core")` or `registry.list_models()`. `registry.discover_checkpoints()` reports `.pt` files within the approved `artifacts/` directory, with size and digest; discovery does not register or execute them. To roll back, validate the prior version if needed and call `manager.rollback(model_id, previous_version, cause=...)`. Include `allow_deprecated=True` only for an explicitly authorized exception.

The `loaded` model exposes the underlying PyTorch module and tokenizer for integration/testing; Stage 2 does not provide a generation method or external API. Do not call `.generate` or claim a serving interface exists.

## Configuration collision resolved

Stage 1 identified duplicate `pamha_core.configs` definitions. The import actually used by training resolves to the `configs/` package, whose `TrainingConfig` had an obsolete `amp` field while the trainer and default JSON use `precision`. Stage 2 removes the unreachable sibling `configs.py` and adds the validated `precision` field to the imported package definition. The existing training/resume checkpoint structure is unchanged; the model configuration test and default configuration loading are covered by tests.

## Known limitations and security

- No trained checkpoint or approved prepared dataset is present in the repository; synthetic tests only prove format/loading mechanics. The external release verifier and its trust roots are also deployment-specific and are not supplied.
- Registry, SQLite, lifecycle locks, active model map, and leases target one local process/host. No auth, tenant isolation, cross-process load coordination, distributed storage, API, or production secret management.
- CUDA and production hardware behavior have not been established by the CPU tests.
- Model artifacts are immutable by convention and verified at registration/validation/load time; external actors with write access can still modify local files. Deployment storage ACLs, signature/approval workflow, safe retention/deletion, and backups are not implemented.
- `torch.load(weights_only=True)` limits pickle object construction for both conversion and inference artifacts but does not replace trusted artifact provenance or protect against resource exhaustion from oversized tensor files. Apply deployment file-size and memory limits before loading.
- Runtime state is process-local. Restart requires reloading the active version; no service startup/readiness hook is included.
- No dynamic batching, quantization, streaming, request limits, online cache eviction, inference API, or external SDK is implemented.
- Passing technical validation does not establish model capability, mental-health safety, clinical validity, legal permissions, or production readiness. An injected release verifier is a fail-closed integration contract, not evidence that any PAMHA release has passed those gates.

## Tests and next stage

Run the targeted suite with a Python environment containing the project, PyTorch, jsonschema, and pytest:

```powershell
python -m pytest tests/test_model_registry.py tests/test_tokenizer.py tests/test_checkpoint.py tests/test_model_evaluation.py tests/test_precision.py
```

The suite covers manifest/schema rejection, duplicate registration, path traversal, artifact checksum and tensor-shape mismatch, tokenizer mismatch, synthetic CPU loading/readiness, lifecycle, in-flight unload prevention, version activation/rollback, failed-upgrade preservation, and trusted training-checkpoint conversion. CUDA tests should run only where supported hardware is available.

**Stage 3:** add a typed, reusable core generation interface over a manager lease; migrate the existing local generator without breaking its behavior; add generation-option/context/EOS tests against tiny synthetic weights; do not claim a capable mental-health model without an approved trained checkpoint and separate quality evaluation.
