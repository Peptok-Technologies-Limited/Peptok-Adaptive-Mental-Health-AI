# PAMHA Repository Audit

**Audit date:** 2026-12-07<br>
**Repository:** PAMHA-Core<br>
**Purpose:** Describe what PAMHA is being built to support, what the checkout implements today, and the evidence and gaps that separate the two.

## Executive summary

PAMHA is being built as **platform-neutral mental-health intelligence and model infrastructure**: a proprietary language model developed from random initialization, governed data and knowledge systems, reusable service APIs, and integration components that other mental-health and wellbeing platforms can consume. It is not designed as an end-user application, a clinical provider, or a Peptok-only feature. Peptok is described as the first integration and reference implementation.

The repository is a substantial development foundation, not a released mental-health model or a clinically validated product. It contains working generic model/training mechanics, corpus governance and preparation tools, reference WSGI APIs, deterministic score/insight prototypes, recommendation services, and provider-gated intelligence interfaces. **The checkout does not establish an approved training corpus, a trained PAMHA model, a production tokenizer, an approved mental-health knowledge release, clinical validation, or a deployed production service.**

The most important distinction is between *service code and contracts* and *the capability users might infer from those surfaces*. Several engines are adapters around external providers. Safety does not detect crises; the reasoning and emotional engines do not establish clinical facts; score and insight prototypes are not validated instruments; and a route or catalog entry is not evidence that the required provider is live.

## Audit basis and confidence

This audit draws on the source tree, API/catalog contracts, tests, configurations, deployment and Terraform files, repository documentation, and the current local data registry/artifact inventory. The source inventory contains 173 Python files under `src/pamha_core`, 89 Python test files, and 60 Markdown files under `docs`. The code was searched repository-wide and key execution paths were inspected; this is a capability/readiness audit, **not** a line-by-line formal code review, penetration test, legal opinion, clinical review, or deployment assessment.

The full test suite completed: **776 passed, 11 skipped**. Skips include environment-dependent database/GPU coverage; passing synthetic and unit tests does not establish production operation, clinical validity, or model capability.

The local data registry currently reports:

| Registry evidence | Current local state |
| --- | ---: |
| Sources | 2; both have pending health-content review |
| Documents | 11; all pending approval and unprocessed |
| Approval-history entries | 0 |
| Processing events | 0 |
| Prepared training dataset | Not present |
| Checkpoints | Only the repository placeholder; no model checkpoint |

Candidate and quarantined data do exist locally, including material associated with Kaggle mental-health datasets, MentalChat16K, MedlinePlus, PMC, MeSH, and exploratory language/tokenizer work. Their presence, hashes, source terms, or parser output do not constitute permission to train. Several source and tokenizer plans explicitly leave use-specific rights, privacy, and review unresolved.

## What PAMHA is intended to support

The repository describes integration targets including mental-health social platforms, therapist platforms, employee wellbeing systems, healthcare/wellbeing applications, research and mental-health institutions, and third-party applications. A host platform remains responsible for its identity, user experience, consent authority, data lifecycle, and clinical or emergency workflows. PAMHA's reusable APIs are intended to provide bounded capabilities within those host systems.

The long-term model objective is broader than a chatbot: build foundational language capability while deliberately developing mental-health understanding, then specialize and align it through governed stages. Conversation is one downstream capability, not the model's definition. The proposed development program has six layers:

1. **Foundation model:** random initialization, decoder Transformer, tokenizer, causal language-model training, and checkpoint lineage.
2. **Mental-health specialization:** general-language foundation training with a measured domain share, followed by domain-adaptive continued pretraining.
3. **Post-training and alignment:** instruction fine-tuning, expert-reviewed conversations, preference optimization where justified, and qualified human handoff behavior.
4. **Safety and evaluation:** independent mental-health, safety, reliability, fairness, privacy, and release evaluation.
5. **Data and knowledge infrastructure:** rights and provenance governance, versioned corpora, taxonomy, evidence and retrieval.
6. **Research and compute infrastructure:** reproducible experiments, hardware qualification, artifact management, inference, and integration.

These are intended layers, not a claim that all six are production-complete.

## Capability inventory: code and evidence today

### 1. Foundation model, tokenizer, and training

**Implemented mechanics**

- `PAMHACore` is a randomly initialized, decoder-only causal Transformer with tied input/output token embeddings, causal attention using PyTorch SDPA, configurable positional encoding, normalization/activation choices, dropout, and optional activation checkpointing.
- The default configuration is documented as the 500-million-parameter baseline: 24 layers, width 1,280, 20 attention heads, a 21,255-token vocabulary, and a 512-token context. This is a configuration target, not a trained model or measured capability. Larger 600M/750M configurations and cost estimates are planning/qualification material.
- The tokenizer package supports training/evaluating tokenizers and comparing BPE, Unigram, and WordPiece workflows. Corpus preparation requires SentencePiece for a trainable prepared dataset and binds tokenizer artifacts to dataset manifests.
- Generic causal next-token training includes validation, checkpointing/resume, reproducibility metadata, precision controls, gradient accumulation, activation checkpointing, and bounded OOM retry behavior.
- Separate training mechanics exist for domain-adaptive pretraining (DAPT), supervised fine-tuning (SFT), and DPO-style preference alignment. Stage entry points enforce relevant approved-data/provenance checks.
- Training and model artifacts carry dataset/tokenizer identity and checkpoint lineage checks. A host-injected model release verifier is required for inference activation.

**Not established**

- There are no PAMHA weights, approved trained tokenizer, or approved prepared corpus in the checkout. The default training configuration therefore does not mean the model has been trained.
- There is no evidence of an approved broad-language/domain mixture, an accepted training-scale corpus, a completed DAPT/SFT/alignment run, or a specialist-reviewed conversational dataset.
- Distributed training, qualified long-context operation, production-grade experiment orchestration, and target-hardware performance are not established. The current context default is 512; higher context targets in roadmap documents are not current performance claims.
- No external pretrained weights are used as model initialization; the intended foundation is from-scratch.

### 2. Dataset acquisition, governance, and preparation

The repository is building a governed pipeline for identifying, acquiring, reviewing, cleaning, preparing, and versioning model and knowledge data.

**Implemented mechanics**

- A local SQLite registry records sources, documents, rights declarations, purpose-specific approval decisions, processing outcomes, and audit history. Tenant identifiers are carried into registry operations.
- Source/document metadata covers provenance, licensing and permitted uses, commercial and AI-training permission, category, privacy, clinical review, and quality. Approval is purpose-specific, and the approval workflow separates compliance, clinical, and executive authority decisions.
- Corpus preparation supports local text sources and extraction paths for formats such as JSON/JSONL, CSV, HTML, PDF, and DOCX; cleaning and checks include PII/sensitive-pattern findings, quality screening, language identification, poisoning heuristics, and duplicate analysis.
- Prepared releases are split into train/validation/test, manifest- and hash-bound, and checked for source/document split isolation. Tokenizer fitting is restricted to training data; prepared artifacts include dataset manifests and quality reports.
- Acquisition code supports bounded retrieval paths for MedlinePlus, PubMed, PMC, and related candidate review. Acquisition is separate from rights approval and training eligibility.

**Current state and limits**

- The local registry’s 2 sources and 11 documents remain pending/unprocessed with no approval or processing history. This does not account for every locally held candidate asset; it does establish that this registry is not a cleared training release.
- External candidate material and exploratory tokenizers are present under local raw/quarantine/tokenizer areas. Candidate preparation or a downloadable public dataset does not waive item-level rights, privacy, or clinical review.
- The documented workflow requires separate approvals for tokenizer fitting, foundation pretraining, DAPT, SFT, preference alignment, and model evaluation. An approval for one purpose is not blanket approval for another.
- The three-authority process is a governance mechanism, not proof that its reviewers have independently verified the rights, privacy, or clinical soundness of every source.

### 3. Inference, model registry, and developer interfaces

**Implemented mechanics**

- A synchronous JSON WSGI inference API exposes authenticated `POST /v1/generations`, request/schema/prompt/token limits, model/version selection, tenant authorization and quotas, health/readiness, metrics, and an OpenAPI contract.
- Model registry and manager code support versioned model metadata, lifecycle/deployment status, loading, release verification, and guarded generation. Production serving is designed to fail closed without a configured release verifier and active required model.
- The Python client and API contracts provide an integration surface. The shared platform composer adds service discovery, capability/engine catalogs, correlation IDs, bounded request/response sizes, deadlines, safe-method retries, circuit breakers, and request telemetry.
- A production application factory validates adapters, database migrations, tenant isolation/durability/encryption declarations, readiness checks, shared rate limiting, idempotency, and audit dependencies before assembling services.

**Deployment boundary**

- The checked-in Docker/Compose inference reference is single-worker, synchronous, CPU-oriented, and locally configured; this is not horizontal scale, streaming/cancellation, capacity validation, or a production SLO.
- Production assembly is an adapter framework. It requires environment-supplied service/provider factories, credentials, migrations, data protection, and readiness; the repository does not establish those adapters have been deployed or validated.
- The production builder requires the inference, insights, knowledge, recommendations, and scores services plus the ten-engine composition. Assessment and professional verification APIs exist as reference surfaces but are not part of the production builder’s required mounted-service set.
- The Terraform foundation provisions infrastructure components, including private networking, S3 artifact/audit storage, KMS keys, RDS PostgreSQL, CloudTrail/flow logs, IAM, and alarms. Terraform definitions are not evidence that an environment is deployed, connected to the PAMHA runtime, or independently security-verified.

### 4. Ten backend intelligence engines

The engine catalog and WSGI engine composition define ten versioned service responsibilities. Most are **integration boundaries**: they validate and constrain requests/results, but depend on deployment-injected models, data, or external providers.

| Engine | Intended support and implementation boundary |
| --- | --- |
| Mental Health Knowledge | Taxonomy and permissioned retrieval with provenance, version, review state, and limitations. Local repository/retrieval foundations exist; there is no populated, clinically reviewed production knowledge release. |
| Mental Health Reasoning | Bounded evidence-linked interpretations, missing-information indicators, and uncertainty without diagnosis. It requires an injected reasoning provider; returned evidence references are checked against caller-supplied evidence. |
| Emotional Intelligence | Interpretation of explicitly authorized emotional signals while preserving reported versus inferred classes. Provider-gated; not diagnosis and not inference of sensitive traits from unrelated activity. |
| Assessment | Structured assessment contracts and instrument-specific versioning/scoring gates. Generic processors are injected; the reference ships with no approved instruments or validated screening workflow. |
| Longitudinal Intelligence | Consent-scoped observations, evidence classes, correction/retraction, snapshots, deletion, retention, and deterministic time-bounded trends/associations. Experimental/reference; not a validated psychometric model, and association does not establish causation. |
| Recommendation | Candidate generation/ranking with context, eligibility, preferences, explanations, feedback, and safety/consent gates. A local reference implementation exists; live safety and other providers are deployment responsibilities. |
| Risk Intelligence | Consume a current external risk decision and, when directed, route through a host-owned escalation adapter. It does **not** detect self-harm, suicide, abuse, or crisis; routing does not prove a human responded. |
| Clinical Intelligence | Provider-gated, consented, verified-professional summaries and review workflows. Requires human review; no autonomous clinical decision, diagnosis, or treatment selection. |
| Social Support | Match consented support needs/preferences to eligible peer, community, or professional opportunities. It reuses recommendation services and depends on moderation, eligibility, verification, and safety providers. |
| Enterprise Intelligence | Tenant-level wellbeing/programme aggregation with role/purpose gates, cohort thresholds, and privacy-budget mechanisms. Requires a trusted aggregate provider and privacy review; cohort suppression alone is not anonymity or a differential-privacy guarantee. |

### 5. API/product surfaces beyond the engines

The runtime service catalog includes:

- **Assessment API:** submits enabled structured signals; exact instrument scoring is unavailable without tenant-specific clinical and psychometric approval.
- **Scores API (PAMHA-Score):** calculates deterministic provisional wellbeing scores from self-reported structured indicators and offers history/deletion routes. The 13 indicators cover mood, stress/manageability, worry/anxiety impact, sleep/energy, perceived support/loneliness, functioning/concentration, and coping/recovery confidence. It requires coverage across dimensions/days and explicitly marks the result as not clinically validated.
- **Insights API (PAMHA-Insights):** produces deterministic descriptive reports from authorized structured observations, including changes across periods, recurring supplied topic tags, and logged habit activity. It does not interpret raw journal text or establish a clinical conclusion.
- **Knowledge API:** supports taxonomy, reviewed-source/document/item administration, provenance-aware search, optional guarded answer routes, and a text conversation route over caller-supplied history. Answer/conversation routes require injected consent, safety, and generation services; audio processing and crisis detection are not implemented.
- **Professional Verification API (PAMHA-Verify):** routes bounded, jurisdiction/category-specific professional claims to configured verification providers, supports monitoring, and returns pending/review/unable-to-verify states where evidence or a provider is missing. Verification is not final professional approval or a guarantee of suitability or quality.
- **Recommendations API:** offers the four local reference pillars described below.
- **Developer/platform API:** offers service and ten-engine discovery, OpenAPI, health, and composition routes; it is not a production API gateway that replaces each service’s authentication or contract.

The platform catalog also names PAMHA-Safety and screening as product/API targets, but they are not implemented as standalone PAMHA services.

### 6. Recommendations and support pillars

The local Recommendations reference contains four independently owned service surfaces:

1. **Content:** governed catalogues of educational resources with source, rights, editorial review, language, age, accessibility, and availability metadata.
2. **Coping tools:** consent-gated journaling, gratitude, bounded breathing sessions, habits, and related self-reflection/wellbeing tools.
3. **Professional help:** verification-aware discovery, preferences, preparation, referrals, and provider interfaces for booking and handoff.
4. **Support groups:** moderated group discovery, eligibility, membership lifecycle, capacity checks, and safety reporting.

The coordinator uses eligibility and policy restrictions, safety decisions, heuristic ranking, explanations, preferences, and feedback. The local storage/API/SDK and synthetic offline evaluation are development references, not a deployed product or validated intervention. External booking, real directories, facilitators, notifications, referrals, and safety/human handoff require live adapters.

The code/catalog explicitly distinguishes these pillar surfaces from **PAMHA-Adapt**. The wider platform Adapt product is not implemented; a local Recommendations coordinator does not make it a deployed adaptive product.

### 7. Knowledge, consent, privacy, and data lifecycle

- The knowledge package validates a machine-readable taxonomy and source/item schemas, tracks evidence and review states, supports retrieval and optional embeddings, and has SQLite/local plus PostgreSQL-oriented persistence paths. Taxonomy mappings are not equivalent to a reviewed corpus or clinical guidance.
- Purpose-specific consent checks are injected at subject-scoped service boundaries. Missing or unavailable consent/safety providers generally make protected operations unavailable rather than authorizing a fallback.
- Retention and deletion support includes policies, subject-deletion targets, and a PostgreSQL deletion coordinator spanning recommendation, score, longitudinal state, and knowledge stores. Actual host copies, backups, logs, caches, and external services remain the integrator’s responsibility.
- PostgreSQL migrations include tenant/security state, token revocation, longitudinal state, audit, consent revocation, tenant rate limiting, enterprise privacy budget, and vector-index support. RLS and migrations do not themselves prove correct credentials, operational encryption, backups, or deployment isolation.
- Shared runtime controls include Cognito/JWT integration, token revocation support, tenant/scoped authorization, strict JSON parsing, request limits, rate limiting, idempotency, audit hooks, timeout/circuit-breaker handling, and structured telemetry. These are implementation controls, not independent security assurance.

### 8. Explicitly unimplemented or unsupported product capabilities

The product catalog names these modules as not implemented:

- **PAMHA-Memory:** longitudinal State/history reference services exist, but they are not the PAMHA-Memory product module.
- **PAMHA-Safety:** no PAMHA-hosted crisis detector, emergency contact service, standalone Safety API, or emergency response operation.
- **PAMHA-Adapt:** no platform-wide adaptation product; Recommendations remains a local reference composition.
- **PAMHA-Converse:** no live conversation product; the guarded, stateless Knowledge route is a text-only integration reference.
- **Screening:** no endpoint/workflow backed by a validated screening instrument.

The repository also does not establish audio/speech processing, crisis triage, clinical diagnosis, treatment selection, autonomous clinician actions, or a validated model’s ability to provide mental-health understanding.

## Readiness findings and recommended order of work

### Release blockers

1. **Resolve data rights and governance before training.** Decide supported languages, intended uses, and commercial scope; verify source/item rights, privacy, provenance, quality, representativeness, and clinical suitability; then record current use-specific approvals and create a reproducible dataset release. Do not promote quarantined candidates by inference from public availability or a source-level license label.
2. **Create and verify the model evidence chain.** Qualify the tokenizer and target hardware, run controlled from-scratch pilots, establish a reproducible Stage A corpus/model checkpoint, and separately gate DAPT, SFT, and preference alignment. None is evidenced as completed.
3. **Build independent evaluation evidence.** The evaluation packages cover pieces of language-model, safety, candidate, and expert-review workflows, but no actual PAMHA checkpoint has passed an approved mental-health/safety/fairness/privacy release suite. A passing code test is not a model release decision.
4. **Supply and validate production integrations.** Configure trusted authentication, consent, safety assessment, escalation, generation/reasoning, professional verification, durable storage, keys, monitoring, and operational ownership. Ensure the intended services are actually mounted: the production builder does not currently require the separate assessment or verification APIs.
5. **Complete operational qualification.** Validate PostgreSQL RLS and migrations, encryption and key lifecycle, backups/restores, deletion propagation, load/capacity, hard worker timeouts, availability/rollback, incident response, and the deployed AWS topology. The checked-in runtime is a synchronous reference, not scale evidence.

### Maintainability and architecture watch items

The architecture debt register identifies concrete seams worth managing as capabilities grow: import cycles between preparation/tokenizer and knowledge repository/retrieval; coupling between training, tokenizer, and corpus preparation; checkpoint serialization shared by training and inference; overlapping evaluation frameworks; repeated service-specific API glue; overlapping rate-limit implementations; multiple independent registries/storage models; and Insights depending on Score internals. These are maintainability risks, not evidence that the current tests fail. Keep service ownership and versioned contracts explicit rather than implying that one registry, API, or evaluator proves every layer.

## Overall conclusion

PAMHA is being built to support a **governed, reusable mental-health intelligence platform and an eventual from-scratch foundation model**, with services that can be integrated into third-party wellbeing and mental-health products. The repository already contains meaningful engineering foundations—training mechanics, data controls, reference service APIs, recommendations, longitudinal analysis, model serving, and security/deployment scaffolding.

The present evidence supports describing PAMHA as **development infrastructure plus local/reference prototypes and provider contracts**. It does not support describing PAMHA as a trained mental-health model, clinically validated decision-support system, crisis service, deployed multi-tenant product, or production-ready care platform.

## Key source references

- [Project README](./README.md) — project boundary and governed workflow.
- [System architecture](./docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md) and [architectural debt register](./docs/architecture/PAMHA_ARCHITECTURAL_DEBT.md).
- [Platform API capability catalog](./src/pamha_core/platform_api_catalog.json) and [ten-engine catalog](./src/pamha_core/engine_catalog.json).
- [Foundation model roadmap](./PAMHA_FOUNDATION_MODEL_ROADMAP.md), [training lifecycle](./PAMHA_TRAINING_LIFECYCLE.md), and [training state inventory](./PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md).
- [Dataset registry](./src/pamha_core/data/registry/__init__.py), [model implementation](./src/pamha_core/model/transformer/__init__.py), [production composition](./src/pamha_core/production.py), and [inference service](./src/pamha_core/inference/service.py).
- [Recommendations overview](./recommendations/README.md), [Score engine](./src/pamha_core/score/engine.py), [Insights engine](./src/pamha_core/insights/engine.py), and [risk engine](./src/pamha_core/intelligence/engines/risk.py).
