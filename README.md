# PAMHA-Core

PAMHA's long-term objective is a proprietary language model, independently initialized and trained, whose foundational knowledge and learned representations are deliberately developed for mental-health understanding while retaining broad language capability. Conversation is one downstream capability, not the definition of the model or the platform. PAMHA-Core is reusable model and platform infrastructure developed and owned by Peptok Technologies Limited; it is not an end-user application or a Peptok-only feature. Peptok is the first integration and reference implementation, not PAMHA's architectural boundary.

This repository currently provides training and evaluation infrastructure, a causal Transformer toolkit, auditable corpus preparation, tenant-scoped registry operations, WSGI assessment/verification/score/insight APIs, a synchronous inference reference API, text/voice-transcript/base64-audio Converse provider contracts, built-in optional Whisper/pyttsx3 voice adapters, a Python SDK, and versioned contracts. It does not yet demonstrate a trained PAMHA language model, a clinically reviewed corpus, or domain-specific model evaluation. PAMHA-Score and PAMHA-Insights are provisional deterministic prototypes, not clinically validated services; their definitions and limits are in [the methodology guide](docs/pamha-insights-score.md). Verification requires reviewed category mappings and authorized external providers. PAMHA-Memory has a standalone `/v1/memory` product API backed by the governed State Model; PAMHA-Adapt has a reference surface; PAMHA-Safety and PAMHA-Converse are provider-gated integration boundaries. Converse exposes `/v1/converse/conversations` as its canonical route; `/v1/knowledge/conversations` remains a compatibility reference route. Live conversations require configured external generation, safety, consent, answer-validation, and host escalation providers. The separate [PAMHA Recommendations reference implementation](recommendations/README.md) includes a scoped coordinator, four local pillar service surfaces, API and SDK, but is not a deployed product and has no live Safety or Verify integrations. See [the platform architecture](docs/pamha-architecture.md) for deployment boundaries.

The runtime [capability catalog](src/pamha_core/platform_api_catalog.json) distinguishes provider-gated and reference modules from mounted service adapters and local reference routes. Missing safety, professional-verification, host-consent, speech-recognition, or speech-synthesis providers fail closed; an API mount or catalog entry is not evidence of a live provider or hosted product capability.

Corpus preparation uses local registered files and does not download source datasets. No external pretrained model is used.

## Six architectural layers

PAMHA's development is organized into six architectural layers: **(1) Foundation
Model**, **(2) Mental-health Specialisation**, **(3) Post-training and
Alignment**, **(4) Safety and Evaluation**, **(5) Data and Knowledge
Infrastructure**, and **(6) Research and Compute Infrastructure**. The first
three develop the model and its behavior; the fourth supplies independent
evidence and safety governance; the fifth governs data and knowledge
resources; the sixth supplies reproducible research, compute, artifacts, and
runtime infrastructure. The `src/pamha_core/` tree now has dedicated package
boundaries for these responsibilities while retaining existing public
`pamha_core.*` import paths. Some directories are extension points rather
than implemented capabilities. Generic training, retrieval, or API code does
not imply that domain training, alignment, or safety evaluation is complete.

The [architecture documentation](docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md)
is the entry point, with the [package map](docs/architecture/PAMHA_PACKAGE_ARCHITECTURE.md),
[dependency map](docs/architecture/PAMHA_DEPENDENCY_MAP.md),
[data and training flows](docs/architecture/PAMHA_DATA_AND_TRAINING_FLOW.md),
[security and governance architecture](docs/architecture/PAMHA_SECURITY_AND_GOVERNANCE_ARCHITECTURE.md),
the [compute and scalability guide](docs/architecture/PAMHA_COMPUTE_AND_SCALABILITY.md),
and [architectural debt register](docs/architecture/PAMHA_ARCHITECTURAL_DEBT.md).

## Multi-platform deployments

PAMHA-Core's tenant-aware contracts and APIs are intended to integrate with mental-health social platforms, independent therapist platforms, employee mental-wellbeing systems, healthcare and wellbeing applications, research and mental-health institutions, and third-party applications. Integrators retain their own identity, consent, user experience, and data lifecycle. These are integration targets, not claims that PAMHA supplies each platform's end-user product or clinical workflow.

The versioned [tenant deployment settings schema](configs/tenant-deployments.schema.json) and [example configuration](deployment/tenant-deployments.example.json) let an operator declare a tenant's platform type, enabled assessment capabilities, and signal-size limit. Load the non-secret configuration with `TenantDeploymentSettingsProvider.from_file(...)` and inject it into `AssessmentService`. Only explicitly enabled capabilities are accepted. API authentication and scopes remain the responsibility of a trusted authenticator; do not put credentials in this settings file. This static JSON provider is a configuration adapter, not production secret management, dynamic tenant provisioning, or enforced storage isolation.

The initial [developer API foundation](docs/PAMHA_DEVELOPER_API.md) provides an optional WSGI composition gateway, runtime capability and [ten-system catalogs](docs/PAMHA_INTELLIGENCE_SYSTEMS.md), and discovery OpenAPI document. It preserves per-service authentication and contracts; it is not a production API gateway, and some listed capabilities remain unimplemented or require host-provided safety and generation services.

The [commercial enforcement layer](docs/PAMHA_COMMERCIAL_ENFORCEMENT.md) adds draft/approved/published pricing, PIC reservations and usage, tenant-scoped API customers and keys, longitudinal MAU metering, invoices, and verified payment-event interfaces. It is not a live billing service until an operator configures tenant provisioning, a payment provider, and approved pricing publication.

## Install

Use a stable Python release supported by the installed PyTorch and Hugging Face Datasets versions. Install a PyTorch build suitable for the machine, then install the project extras:

```powershell
python -m pip install -r requirements.txt
```

The `corpus` extra provides Hugging Face Datasets, SentencePiece, encoding detection, HTML/PDF/DOCX extraction, and language identification. SentencePiece is mandatory for a trainable prepared dataset; byte-tokenizer fallback is not used by preparation or training.

The optional `voice` extra provides the built-in local providers:

```powershell
python -m pip install -e ".[voice]"
```

Set `PAMHA_BUILTIN_VOICE=1` to enable both providers for Converse audio routes.
The Whisper recognizer uses `PAMHA_WHISPER_MODEL` (default `base`) and optional
`PAMHA_WHISPER_DEVICE=cpu|cuda`. The pyttsx3 synthesizer uses
`PAMHA_VOICE_RATE` (default `175`) and `PAMHA_VOICE_VOLUME` (default `1.0`).
Whisper models are downloaded on first use and require FFmpeg; voice providers
remain optional and all missing-provider paths fail closed.

PAMHA also includes conservative local crisis phrase screening for explicit
self-harm, suicide, and imminent-danger language. A detected signal returns an
escalation-required result and routes through the configured host
escalation/handoff workflow; it does not generate ordinary chat text and does
not claim clinical diagnosis. The detector does not replace an independently
validated safety provider or jurisdiction-specific emergency protocol.

PAMHA-Converse external generation, safety, consent, and answer validation are
enabled by configuring all four HTTPS endpoints:

```powershell
$env:PAMHA_EXTERNAL_GENERATION_URL="https://providers.example/v1/converse/generation"
$env:PAMHA_EXTERNAL_SAFETY_URL="https://providers.example/v1/converse/safety"
$env:PAMHA_EXTERNAL_CONSENT_URL="https://providers.example/v1/converse/consent"
$env:PAMHA_EXTERNAL_VALIDATION_URL="https://providers.example/v1/converse/validation"
$env:PAMHA_EXTERNAL_PROVIDER_BEARER_TOKEN="..."
$env:PAMHA_EXTERNAL_PROVIDER_TIMEOUT_SECONDS="10"
```

Partial external configuration fails startup. The adapters use POST contracts:
`/generate`, `/assess`, `/lookup`, and `/validate`. Responses must use strict
JSON shapes and opaque decision/chunk references. HTTP redirects are refused.

## Governed Workflow

1. Initialize a local SQLite registry:

```powershell
python prepare_corpus.py init --registry data/private/registry.sqlite --tenant-id local
```

2. Create a source metadata JSON based on [registry-demonstration.json](configs/registry-demonstration.json), replace every demonstration value, remove `demonstration_only`, and register it. The example is not a real dataset or a license grant:

```powershell
python prepare_corpus.py register-source --registry data/private/registry.sqlite --tenant-id local --metadata-json data/private/source.json
```

3. Register each local source document. Source metadata records known provenance, licence declarations, and separately records commercial-use and AI-training permission. Unknown licence fields may be omitted and permission may be `null`; these values are presented for review, not treated as proof of prohibition. JSON, JSONL, and CSV inputs require an explicit `--text-field`:

```powershell
python prepare_corpus.py register-document --registry data/private/registry.sqlite --tenant-id local --source-id SOURCE_ID --path data/raw/document.jsonl --text-field text
```

4. Each authority records a separate decision for the exact document IDs and intended use, using their own short-lived Cognito access token. No licence attachment, SHA-256 evidence file, or external legal opinion is mandatory to record an internal decision. The sample below records unconditional tokenizer-fitting approvals; use `APPROVED_WITH_CONDITIONS` plus a JSON conditions array when appropriate. For production, configure the same shared revocation-provider factory for the CLI and inference service as described in [Cognito integration requirements](docs/api-application-security.md):

```powershell
python prepare_corpus.py record-authority-decision --registry data/private/registry.sqlite --tenant-id local --source-id SOURCE_ID --document-ids-json data/private/document-ids.json --purpose tokenizer_fitting --authority-role "Data Compliance Officer" --decision APPROVED_FOR_TRAINING --identity-token-file data/private/compliance-officer.access-token --decided-at YYYY-MM-DD --rationale "Record the provenance, rights, privacy and use-specific assessment."
python prepare_corpus.py record-authority-decision --registry data/private/registry.sqlite --tenant-id local --source-id SOURCE_ID --document-ids-json data/private/document-ids.json --purpose tokenizer_fitting --authority-role "Approved Mental Health Professional" --decision APPROVED_FOR_TRAINING --identity-token-file data/private/clinical-officer.access-token --decided-at YYYY-MM-DD --rationale "Record the clinical relevance, safety and quality assessment."
python prepare_corpus.py record-authority-decision --registry data/private/registry.sqlite --tenant-id local --source-id SOURCE_ID --document-ids-json data/private/document-ids.json --purpose tokenizer_fitting --authority-role "Chief Executive Officer" --decision APPROVED_FOR_TRAINING --identity-token-file data/private/ceo.access-token --decided-at YYYY-MM-DD --rationale "Record the strategic and executive decision."
```

Replace `YYYY-MM-DD` with the actual decision date. Each token file must come
from a different authorized subject and be protected as a credential.

The decisions are purpose-specific: `internal_research`, `tokenizer_fitting`, `foundation_model_pretraining`, and `supervised_finetuning` each require their own set of three decisions. `internal_research` is human-only and does not authorize model or tokenizer training. The CEO's decision is the final internal executive decision, not a waiver of legal, contractual, privacy, or third-party rights. An explicit source prohibition remains restricted; unresolved assessments go to the appropriate officer. Copilot is advisory only and cannot approve or reject a dataset.

5. Inspect current status and prepare a versioned corpus. Preparation and tokenizer experiments require the current three-authority approval for `tokenizer_fitting`; foundation model training separately requires all three `foundation_model_pretraining` approvals for each accepted document. PII/sensitive-pattern hits and uncertain language identification are quarantined. Failed parsing and quality rejections are recorded in the SQLite audit log and quality report:

```powershell
python prepare_corpus.py show-approval-status --registry data/private/registry.sqlite --tenant-id local --document-id DOCUMENT_ID --purpose tokenizer_fitting
python prepare_corpus.py prepare --registry data/private/registry.sqlite --tenant-id local --output data/prepared --dataset-name approved-corpus --seed 42 --validation-fraction 0.1 --test-fraction 0.1 --vocab-size 8000
python prepare_corpus.py verify --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION
```

Optionally cap category contributions with `--composition-json configs/corpus-composition.json`; omitted categories are uncapped, and a zero limit excludes that category. Direct-identifier screening quarantines by default; `--pii-action redact` opts into pattern-based replacement while sensitive narratives remain quarantined. Pass the tenant identity from a trusted integration context; do not take it from an untrusted request body. Each registry query is tenant-scoped, existing unscoped registry rows migrate to the `local` tenant, and prepared corpora are written beneath a one-way tenant-scope directory. These application checks do not replace filesystem/database permissions or production database row-level security. The output contains train/validation/test JSONL, a Hugging Face `DatasetDict`, a SentencePiece BPE model trained on the training split only, `dataset_manifest.json`, and JSON/Markdown quality reports. Raw documents stay at their registered paths. Registry databases, evidence, raw data, prepared corpora, and checkpoints are ignored by Git; store them in access-controlled storage with appropriate retention/deletion controls.

See the [three-authority dataset approval governance](docs/data-governance/three-authority-dataset-approval.md), [PAMHA-Core causal language-model training guide](docs/pamha-core-training.md), [PAMHA-Core model architecture and random initialization guide](docs/pamha-core-model.md), [corpus acquisition and governance register](docs/corpus-acquisition-governance.md), [corpus ingestion audit, implementation, and synthetic report](docs/pamha-core-corpus-ingestion.md), [corpus preparation operations](docs/corpus-preparation.md), [PAMHA-Core tokenizer training, experiment and evaluation workflow](docs/pamha-core-tokenizer.md), [tokenizer training configuration](configs/tokenizer-training.json), [source metadata schema](configs/corpus-source.schema.json), [processed document schema](configs/corpus-document.schema.json), and [prepared manifest schema](configs/prepared-dataset.schema.json), as well as [the platform architecture](docs/pamha-architecture.md), [PAMHA Inference Stage 1 audit and architecture](docs/pamha-inference-stage-1.md), [PAMHA Inference model registry and loading](docs/pamha-inference-model-registry.md), [PAMHA Inference Stage 7 evaluation, monitoring and reliability](docs/pamha-inference-stage-7.md), [PAMHA Inference Stage 8 deployment and enterprise readiness](docs/pamha-inference-stage-8.md), [PAMHA Knowledge Architecture](docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md), [PAMHA Recommendation Framework](docs/PAMHA_RECOMMENDATION_FRAMEWORK.md), [PAMHA Recommendations implementation and commercial readiness](recommendations/README.md), [PAMHA-Verify](docs/pamha-verify.md), [Insights and Score](docs/pamha-insights-score.md), and [data-and-privacy.md](docs/data-and-privacy.md).

## Train, Evaluate, Generate

Training and evaluation accept only verified prepared corpus versions:

```powershell
python train.py --dataset-dir data/prepared/DATASET_VERSION --config configs/default.json --output checkpoints/run
python evaluate.py --dataset-dir data/prepared/DATASET_VERSION --model-dir checkpoints/run --batch-size 16
python generate.py --model-dir checkpoints/run --prompt "A short prompt" --top-k 40 --top-p 0.9 --repetition-penalty 1.1
```

Training verifies manifest, source-document split isolation, approval records, tokenizer identity, and all checksums before loading data. The test split remains separate from training and validation. Resume requires the same dataset and tokenizer identities. Run `python benchmark.py` to compare supported CUDA precision modes on synthetic data; this is a performance utility, not a corpus benchmark.

## Tests

```powershell
python -m pytest
```

Core registry and cleaning tests use synthetic local files only. End-to-end corpus preparation requires the `corpus` extra and synthetic documents with three-authority decision fixtures; never use demonstration metadata as real clearance.