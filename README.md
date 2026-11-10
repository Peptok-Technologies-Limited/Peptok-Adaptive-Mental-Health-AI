# PAMHA-Core

PAMHA is proprietary, platform-agnostic mental-wellness intelligence infrastructure developed and owned by Peptok Technologies Limited. PAMHA-Core is one reusable backend capability package; it is not a chatbot, end-user application, or Peptok-only feature. Peptok is the first integration and reference implementation, not PAMHA's architectural boundary.

This repository currently provides a causal Transformer toolkit, auditable corpus preparation, tenant-scoped registry operations, WSGI assessment/verification/score/insight APIs, a synchronous inference reference API, a Python SDK, and versioned contracts. PAMHA-Score and PAMHA-Insights are provisional deterministic prototypes, not clinically validated services; their definitions and limits are in [the methodology guide](docs/pamha-insights-score.md). Verification requires reviewed category mappings and authorized external providers. PAMHA-Memory, PAMHA-Safety, the platform-wide PAMHA-Adapt module, and PAMHA-Converse remain unimplemented. The separate [PAMHA Recommendations reference implementation](recommendations/README.md) includes a scoped coordinator, four local pillar service surfaces, API and SDK, but is not a deployed product and has no live Safety or Verify integrations. See [the platform architecture](docs/pamha-architecture.md) for deployment boundaries.

Corpus preparation uses local registered files and does not download source datasets. No external pretrained model is used.

## Multi-platform deployments

PAMHA-Core's tenant-aware contracts and APIs are intended to integrate with mental-health social platforms, independent therapist platforms, employee mental-wellbeing systems, healthcare and wellbeing applications, research and mental-health institutions, and third-party applications. Integrators retain their own identity, consent, user experience, and data lifecycle. These are integration targets, not claims that PAMHA supplies each platform's end-user product or clinical workflow.

The versioned [tenant deployment settings schema](configs/tenant-deployments.schema.json) and [example configuration](deployment/tenant-deployments.example.json) let an operator declare a tenant's platform type, enabled assessment capabilities, and signal-size limit. Load the non-secret configuration with `TenantDeploymentSettingsProvider.from_file(...)` and inject it into `AssessmentService`. Only explicitly enabled capabilities are accepted. API authentication and scopes remain the responsibility of a trusted authenticator; do not put credentials in this settings file. This static JSON provider is a configuration adapter, not production secret management, dynamic tenant provisioning, or enforced storage isolation.

## Install

Use a stable Python release supported by the installed PyTorch and Hugging Face Datasets versions. Install a PyTorch build suitable for the machine, then install the project extras:

```powershell
python -m pip install -r requirements.txt
```

The `corpus` extra provides Hugging Face Datasets, SentencePiece, encoding detection, HTML/PDF/DOCX extraction, and language identification. SentencePiece is mandatory for a trainable prepared dataset; byte-tokenizer fallback is not used by preparation or training.

## Governed Workflow

1. Initialize a local SQLite registry:

```powershell
python prepare_corpus.py init --registry data/private/registry.sqlite --tenant-id local
```

2. Create a source metadata JSON based on [registry-demonstration.json](configs/registry-demonstration.json), replace every demonstration value, remove `demonstration_only`, and register it. The example is not a real dataset or a license grant:

```powershell
python prepare_corpus.py register-source --registry data/private/registry.sqlite --tenant-id local --metadata-json data/private/source.json
```

3. Register each local source document. Source metadata records acquisition method and separately records commercial-use and AI-training permission; `source_type` distinguishes Peptok-owned, licensed educational, jurisdiction-verified public-domain, open-access research, and other reviewed sources. JSON, JSONL, and CSV inputs require an explicit `--text-field`:

```powershell
python prepare_corpus.py register-document --registry data/private/registry.sqlite --tenant-id local --source-id SOURCE_ID --path data/raw/document.jsonl --text-field text
```

4. A qualified human reviewer assesses rights, explicit commercial-use and AI-training permission, attribution, modification/redistribution, privacy, and the exclusion of private user content and minors' personal information. Public-domain sources additionally require jurisdiction-specific verification. Save the evidence locally, compute its SHA-256, and submit a review decision with a JSON details file containing all required checks (`ai_training_permission` and `public_domain_verified` included) plus `review_notes`:

```powershell
Get-FileHash data/private/evidence/permission.pdf -Algorithm SHA256
python prepare_corpus.py review-document --registry data/private/registry.sqlite --tenant-id local --document-id DOCUMENT_ID --status approved --reviewer "Reviewer or role" --reviewed-at 2026-11-08 --evidence-ref data/private/evidence/permission.pdf --evidence-sha256 SHA256_FROM_GET_FILE_HASH --details-json data/private/review.json
```

An `approved` status is an accountable human attestation, not proof generated by software. Source permission must explicitly allow commercial machine-learning training. Restricted or unknown terms are not approval. Legal review is the integrating organization's responsibility; this software is not legal advice.

5. Prepare a versioned corpus. Only explicitly approved, unexpired documents with complete review evidence are eligible. PII/sensitive-pattern hits and uncertain language identification are quarantined. Failed parsing and quality rejections are recorded in the SQLite audit log and quality report:

```powershell
python prepare_corpus.py prepare --registry data/private/registry.sqlite --tenant-id local --output data/prepared --dataset-name approved-corpus --seed 42 --validation-fraction 0.1 --test-fraction 0.1 --vocab-size 8000
python prepare_corpus.py verify --dataset-dir data/prepared/TENANT_SCOPE_HASH/DATASET_VERSION
```

Optionally cap category contributions with `--composition-json configs/corpus-composition.json`; omitted categories are uncapped, and a zero limit excludes that category. Direct-identifier screening quarantines by default; `--pii-action redact` opts into pattern-based replacement while sensitive narratives remain quarantined. Pass the tenant identity from a trusted integration context; do not take it from an untrusted request body. Each registry query is tenant-scoped, existing unscoped registry rows migrate to the `local` tenant, and prepared corpora are written beneath a one-way tenant-scope directory. These application checks do not replace filesystem/database permissions or production database row-level security. The output contains train/validation/test JSONL, a Hugging Face `DatasetDict`, a SentencePiece BPE model trained on the training split only, `dataset_manifest.json`, and JSON/Markdown quality reports. Raw documents stay at their registered paths. Registry databases, evidence, raw data, prepared corpora, and checkpoints are ignored by Git; store them in access-controlled storage with appropriate retention/deletion controls.

See the [PAMHA-Core causal language-model training guide](docs/pamha-core-training.md), [PAMHA-Core model architecture and random initialization guide](docs/pamha-core-model.md), [corpus acquisition and governance register](docs/corpus-acquisition-governance.md), [corpus ingestion audit, implementation, and synthetic report](docs/pamha-core-corpus-ingestion.md), [corpus preparation operations](docs/corpus-preparation.md), [PAMHA-Core tokenizer training, experiment and evaluation workflow](docs/pamha-core-tokenizer.md), [tokenizer training configuration](configs/tokenizer-training.json), [source metadata schema](configs/corpus-source.schema.json), [processed document schema](configs/corpus-document.schema.json), and [prepared manifest schema](configs/prepared-dataset.schema.json), as well as [the platform architecture](docs/pamha-architecture.md), [PAMHA Inference Stage 1 audit and architecture](docs/pamha-inference-stage-1.md), [PAMHA Inference model registry and loading](docs/pamha-inference-model-registry.md), [PAMHA Inference Stage 7 evaluation, monitoring and reliability](docs/pamha-inference-stage-7.md), [PAMHA Inference Stage 8 deployment and enterprise readiness](docs/pamha-inference-stage-8.md), [PAMHA Knowledge Architecture](docs/PAMHA_KNOWLEDGE_ARCHITECTURE.md), [PAMHA Recommendation Framework](docs/PAMHA_RECOMMENDATION_FRAMEWORK.md), [PAMHA Recommendations implementation and commercial readiness](recommendations/README.md), [PAMHA-Verify](docs/pamha-verify.md), [Insights and Score](docs/pamha-insights-score.md), and [data-and-privacy.md](docs/data-and-privacy.md).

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

Core registry and cleaning tests use synthetic local files only. End-to-end corpus preparation requires the `corpus` extra and synthetic documents with reviewer fixtures; never use the demonstration metadata as real clearance.