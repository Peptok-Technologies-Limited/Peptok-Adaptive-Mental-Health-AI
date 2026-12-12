# PAMHA Repository Capability and Readiness Audit

**Audit date:** 2026-12-11

**Repository:** PAMHA-Core

**Snapshot:** Current working tree at the audit date, including uncommitted changes
**Purpose:** Explain what PAMHA is being built to support, what this checkout can demonstrate, and what remains a roadmap item, provider dependency, or release blocker.

## Executive assessment

PAMHA is being built as **platform-neutral mental-health intelligence and model infrastructure** for Peptok and other authorized platforms. The intended consumers include mental-health and wellbeing applications, therapist/professional platforms, employee-wellbeing services, healthcare and research organizations, and third-party API integrations. Integrators retain their own users, UI, identity, consent authority, data lifecycle, and clinical or emergency workflows. PAMHA is not itself a patient-facing app, a clinical provider, or a chatbot product.

There are two related but distinct objectives:

1. **Long term:** train a proprietary language model from PAMHA's own random initialization, with broad-language ability and deliberately developed mental-health understanding; specialize and align it through separately governed training stages.
2. **Nearer term:** provide modular APIs and reference services—knowledge, conversation, structured assessment, memory/state, safety/risk, insights, scores, recommendations, professional verification, and platform infrastructure—that integrations can compose.

The repository contains substantial software foundations for both objectives, but **does not demonstrate a trained PAMHA model, an approved training release, clinically validated behavior, or a live production deployment**. Most “intelligence” claims are bounded service contracts, deterministic prototypes, or adapters that need external providers. Having an API route, model configuration, test fixture, Terraform module, or catalog entry does not prove that the corresponding product is deployed or clinically effective.

### Bottom line

- PAMHA could eventually power **backend features** inside third-party mental-health/wellbeing products; it does not provide their UI, user acquisition, clinician workforce, identity system, or emergency operation.
- The model and training stack is a credible **research/engineering foundation**, not an available mental-health model. The checkpoint directory contains only its placeholder.
- The local data registry contains **2 sources and 11 documents; all 11 are pending and unprocessed, with no approval-history or processing events**. No eligible training corpus is evidenced.
- `/v1/converse/conversations` and Knowledge compatibility routes implement guarded text/voice-oriented contracts. Live use still depends on external generation, safety, consent, answer validation, and host escalation; audio additionally needs speech providers.
- Local crisis screening is explicit-phrase matching only. It is not a validated crisis detector, clinical triage system, or guarantee that a person will respond.
- **PAMHA-Memory is implemented as a distinct API but is not mounted by the first-party production composition.** This prevents treating the product route as available in that composition.
- The full test suite passed: **827 passed, 11 skipped**. This verifies tested software behavior, not model quality, clinical validity, production readiness, or provider availability.

## Scope, method, and confidence

The audit inventoried the repository tree and current working-tree changes; reviewed the capability and engine catalogs; inspected architecture, API, training/data-governance, safety, inference, recommendation, privacy, and deployment documentation; traced high-risk route and production-composition paths; and compared those claims with source/tests. Python source and test files were enumerated and compiled. The full test suite was run.

| Inventory/evidence | Snapshot |
|---|---:|
| Tracked files | 559 |
| Untracked files before this report | 7, including a prior audit report and newer implementation files |
| Tracked Markdown documents | 140 |
| Python files in `src/pamha_core` | 183 |
| Python source lines in `src/pamha_core` | 50,778 |
| Python test files (including untracked test) | 92 |
| Python test lines | 22,054 |
| Git-ignored local files under `data/` | 174, approximately 902 MB |
| Local checkpoint files | `.gitkeep` only |
| Local registry | 2 sources, 11 documents, 11 pending, 11 unprocessed, 0 approval-history rows, 0 processing events |

The local data directory contains raw, quarantine, registry, and tokenizer material. **Its content was not opened or reproduced in this report**; only directory/file totals and aggregate registry counts were checked. Its presence does not establish rights, consent, training eligibility, or that a prepared dataset exists. The registry aggregate agrees with the dated data-governance records that no training approvals or processing events had been recorded.

This is a repository capability/readiness audit, **not** a formal manual review of every source line, penetration test, independent security assessment, legal opinion, clinical review, model evaluation, or live deployment verification. Automated security scanners, a staging deployment, Terraform apply, and external-provider end-to-end checks were not run as part of this audit. Findings below distinguish checked implementation from unverified operations.

The worktree is dirty. This report describes the current worktree, including uncommitted changes; it does not represent a clean tagged release. The existing untracked `PAMHA_REPOSITORY_AUDIT_2026-12-07.md` was left untouched and is not authoritative where it conflicts with newer code. The current uncommitted `uv.lock` diff is particularly large (8,944 added lines); review its intended scope before a release.

## What PAMHA is being built to power

### Intended integration settings

The documented target is a shared backend that can be integrated with:

- mental-health social and wellbeing platforms;
- therapist, counselling, and professional-service platforms;
- employee wellbeing systems;
- healthcare and wellbeing applications;
- research and mental-health institutions; and
- other third-party applications using versioned APIs.

These are **target deployment contexts**, not evidence that each context is validated or deployed. The corpus-governance scope documents English as the initial language and ages 14–68 as a proposed target range, with UK, US, EU, and other English-speaking jurisdictions contemplated. These are scope statements, not validation results; the age scope includes minors, and exact jurisdictional/legal decisions remain unresolved.

### Six-layer model-development objective

The documented research path is:

1. **Foundation model:** decoder-only Transformer, tokenizer, initialization, broad causal language-model training.
2. **Mental-health specialization:** an experimentally chosen, approved mental-health share in broad pretraining, then higher-concentration domain-adaptive pretraining (DAPT).
3. **Post-training/alignment:** supervised fine-tuning (SFT), expert-reviewed conversational behavior, preference optimization where justified, and handoff behavior.
4. **Safety/evaluation:** independent language, mental-health, safety, reliability, fairness, privacy, and release evaluation.
5. **Data/knowledge infrastructure:** rights and provenance governance, versioned corpora, taxonomy, evidence, and retrieval.
6. **Research/compute/integration infrastructure:** reproducible runs, hardware qualification, artifact management, inference, and service APIs.

The training code includes mechanics for pretraining, DAPT, SFT, and DPO-style preference optimization. The data approvals, stage datasets, trained stage artifacts, expert review evidence, and release decisions required to use those mechanics are not established in this checkout.

## Capability inventory: current implementation and limits

### Model, tokenizer, training, and inference

| Area | What exists | What this does not establish |
|---|---|---|
| Model | Random-initialized decoder-only Transformer implementation, configuration, initialization, checkpoint formats, and model tests. The repository documentation calls the default 24-layer/1,280-wide configuration its 500M baseline. | There are no PAMHA weights, no demonstrated learned mental-health capability, and no trained release. The default configuration is not a quality or capability result. |
| Tokenizer | Tokenizer training/loading and BPE/Unigram/WordPiece comparison paths, bound in the training workflow to prepared-corpus identities. | No approved production tokenizer artifact is established. Exploratory/synthetic tokenizer outputs are not a selected model tokenizer. |
| Training | Generic causal next-token training, validation, checkpointing/resume, reproducibility metadata, precision controls, accumulation, activation checkpointing, and stage-specific DAPT/SFT/DPO mechanics. | No approved corpus or completed PAMHA training run; no measured 500M-scale hardware run or training result. Distributed training and managed compute/orchestration are not implemented. |
| Inference | Authenticated synchronous WSGI generation API, model registry/loader/lifecycle, version selection, bounds, authorization, quotas, readiness/metrics, and artifact validation interfaces. | No approved model is active. The reference runtime is not streaming/scale-out production inference and has not been deployed or performance-qualified. |
| Evaluation | Language-model held-out evaluation, candidate identity/digest mechanisms, safety/model-security measurement utilities, and human-review intake structures. | No actual PAMHA checkpoint has passed a governed independent mental-health/safety/privacy release evaluation. Synthetic tests are not clinical evidence. |

The configured architecture and training utilities support research toward a model, not an already existing proprietary PAMHA model. No external pretrained weights are used for PAMHA initialization according to the project design.

### Governed data, taxonomy, and knowledge

The data pipeline is intended to register source/document provenance, rights and allowed uses, purpose-specific approvals, quality/privacy review, processing, splitting, reproducibility manifests, and training/evaluation eligibility. Parsers cover common text and document formats; acquisition/review utilities address selected candidate sources. Preparation includes duplicate, language, PII-pattern, quality, and poisoning heuristics. Such heuristics assist review; they do not prove data is clean, representative, or safe.

Current registry evidence:

- 2 source records and 11 document records;
- all 11 documents are `pending` and `unprocessed`;
- 0 approval-history rows and 0 processing events;
- no approved training material or prepared training release is established.

The ignored local `data/` directory contains about 902 MB of files, including raw/quarantined/tokenizer material, but those contents were not inspected here. A public dataset page, parser output, hash, taxonomy, or source-level licence declaration is not item-level permission to train. The approval workflow separates purposes such as tokenizer fitting, foundation pretraining, DAPT, SFT, preference alignment, and model evaluation.

Knowledge code provides versioned taxonomy, source/document/item review boundaries, tenant-scoped repositories, keyword and optional semantic retrieval, and RAG answer contracts with citations and limitations. The repository does not establish a populated, clinically reviewed, production knowledge corpus. Taxonomy is not clinical advice and retrieval is not evidence that a question has an approved answer.

### Conversation, generation, speech, and safety

**Text conversation:** stateless conversation over caller-provided history is implemented behind Knowledge/Converse APIs. It requires live purpose-specific consent, safety gating, grounded generation, and independent answer validation. The conversation history is not automatically a durable PAMHA chat history.

**External providers:** `knowledge/external.py` supplies HTTP adapters for generation, safety, consent lookup, and independent answer validation. In external mode, all four endpoint configurations are required; partial configuration fails closed. These services are deployment-owned and need contracts, credentials, data-protection review, and live integration testing. A provider adapter is not a PAMHA-trained conversation model.

**Voice:** optional built-in local adapters use Whisper transcription and `pyttsx3` synthesis behind `PAMHA_BUILTIN_VOICE=1`; host-supplied speech adapters can also be injected. Whisper requires FFmpeg and may download a model at first use. Text transcripts can be supplied without PAMHA transcription. Audio capability is therefore opt-in/provider-dependent, not a universal production speech service.

**Crisis and escalation:** `CrisisDetector` performs narrow explicit-phrase matching. Knowledge RAG and Risk Intelligence can route a detected explicit signal through the injected host escalation router. The code withholds an ordinary answer on this path and reports routing/acknowledgement state separately where the API supports it. The detector is not clinically validated, may miss indirect or multilingual expressions, and may be affected by context. No detector result proves successful contact, human acknowledgement, or emergency response. External safety assessment and a staffed, jurisdiction-appropriate host workflow remain essential.

### Memory, state, and longitudinal insight

The State Model supports coded observations, evidence classes, consent, corrections/retractions, snapshots, retention expiry, time-bounded analysis, and SQLite/PostgreSQL-oriented persistence paths. These are structured state/history functions, not a trained memory model or validated psychometric state.

`src/pamha_core/memory/api.py` implements a distinct `/v1/memory` product contract for recording/batching observations, reading snapshots, analysis, retraction, consent revocation, and subject deletion. It is listed in the product catalog and generic platform gateway. However, the production app factory and ten-engine platform runtime do not list or require `memory`; the first-party production composition cannot mount this service as currently wired. This is a material implementation-to-deployment gap.

PAMHA-Insights provides deterministic descriptive reports from authorized structured observations and supplied tags/habits. PAMHA-Score provides provisional deterministic wellbeing scores from self-reported structured indicators. Neither is clinically validated, diagnoses a condition, measures clinical severity reliably, or should be used for consequential decisions.

### Ten bounded intelligence engines

The engine catalog describes ten backend responsibilities. They are bounded APIs/services, not ten user-facing apps or chatbots.

| Engine | Intended support | Current evidence/boundary |
|---|---|---|
| Mental Health Knowledge | Taxonomy, reviewed evidence, provenance, and retrieval | Knowledge repository/retrieval exists; reviewed production corpus is not established. |
| Mental Health Reasoning | Evidence-linked interpretations, uncertainty, missing information | Provider/model-bound; constrained outputs do not establish clinical reasoning validity. |
| Emotional Intelligence | Interpret specifically authorized emotional signals | Provider/model-bound; not diagnosis or justification to infer sensitive traits from unrelated behavior. |
| Assessment | Structured instruments and versioned scoring | Generic contracts exist; no approved validated instrument set is shipped. |
| Longitudinal Intelligence | Consent-scoped state, trends, corrections, retractions | State and deterministic analysis foundations exist; not a validated clinical/psychometric model. |
| Recommendation | Candidate eligibility, ranking, explanation, preferences, feedback | Local reference service exists; heuristic ranking is not calibrated clinical effectiveness. |
| Risk Intelligence | Gate actions from safety decisions and route escalation | External assessor contract plus local explicit-phrase screening; no validated comprehensive crisis detection. |
| Clinical Intelligence | Verified-professional review artifacts and summaries | Provider-gated and human-review dependent; not autonomous diagnosis or treatment. |
| Social Support | Match support needs to eligible group/community/professional options | Reuses recommendation-owned records and needs moderation, verification, and safety integrations. |
| Enterprise Intelligence | Tenant-level wellbeing/programme aggregates | Provider- and privacy-review-gated; cohort suppression alone does not establish anonymity or differential privacy. |

The engine APIs require deployment configuration. Inference-backed Reasoning, Emotion, and Knowledge adapters can consume a registry-backed inference service, but no approved PAMHA model binding is supplied by default.

### Product/API surfaces

| Surface | Route/package evidence | Current capability and major boundary |
|---|---|---|
| Platform discovery | `/v1/capabilities`, `/v1/engines`, OpenAPI | Composes WSGI applications and reports catalog/mount state. It is not a hosted developer portal, credential issuer, or full production API gateway. |
| Inference | `/v1/generations` | Bounded synchronous model execution through a registered model; no approved model is present. |
| Knowledge | `/v1/knowledge/*` | Governed taxonomy, repositories, retrieval, admin/review APIs, and optional RAG. Corpus, safety, and generation remain gated. |
| Converse | `/v1/converse/conversations`; Knowledge compatibility route | Text/voice-transcript and optional audio contracts. External generation, safety, consent, answer validator, and host escalation are required for live use. |
| Memory | `/v1/memory/*` | Separate consent-scoped API backed by State Model; generic gateway route exists, first-party production mounting is missing. |
| Safety | `/v1/safety/assessments` alias and Risk Intelligence | External safety decision boundary plus explicit local phrase-screening path. No validated standalone clinical Safety product or emergency service. |
| Adapt/Recommendations | `/v1/adapt/*`, `/v1/recommendations/*` | Local four-pillar reference coordinator and services; platform-wide deployed Adapt is not established. |
| Four recommendation pillars | Content, Coping Tools, Professional Help, Support Groups | Governed content catalog, consent-gated coping tools, verification-aware professional discovery/referral, and moderated group workflows. Real booking, directories, facilitators, messaging, and handoff require live providers. |
| Assessment | `/v1/assessments`, assessment engine | Structured signal processor/instrument contracts; no shipped approved instrument suite or validated screening workflow. |
| Score | `/v1/scores/*` | Provisional deterministic self-report scoring, history/deletion; not diagnostic or clinically validated. |
| Insights | `/v1/insights/*` | Deterministic descriptive analysis over structured inputs; not raw-journal interpretation or clinical conclusions. |
| Verify | `/v1/verifications/*`, professional discovery | Category/jurisdiction and provider-backed claim checks; unavailable/pending states do not equal verified suitability or final professional approval. |
| Commercial | `/v1/commercial/*`, `/v1/admin/commercial/*` | Customer/subscription/pricing/usage/invoice/payment-event reference interfaces; no live payment provider, published offer, customer portal, or deployed billing operation is established. |

### Cross-cutting security, privacy, and operations

The source includes JWT/Cognito adapters, tenant principals/scopes, purpose-specific consent interfaces, revocation hooks, request validation/size bounds, tenant rate limiting, idempotency, audit interfaces, retention/deletion coordination, database migrations, timeouts/circuit breakers, and security/evaluation utilities. These controls are not all wired uniformly across every service, and they are not independent certification.

AWS Terraform and local container definitions provide infrastructure starting points. Repository documentation says the Terraform foundation is not applied and does not deploy the application, and local inference remains distinct from managed production storage/artifacts. The production WSGI factory requires deployment-supplied adapters and declarations; it does not prove those adapters are correct or live. Production keys, provider credentials, external service configuration, operations/on-call, backups, restore drills, deployment SLOs, and real-user workflows are not evidenced.

## Repository folder map

| Folder | Tracked files | Purpose represented in the checkout |
|---|---:|---|
| Root | 34 | CLI entry points, model/training/evaluation scripts, dependency files, strategic plans, and README. |
| `.github/` | 3 | CI, security-assurance, and dependency-update workflows/configuration. |
| `configs/` | 38 | Model, tokenizer, training, safety, dataset, tenant, API, and schema configuration; root configuration paths remain in use. |
| `data/` | 1 tracked placeholder | Git-ignored local raw/quarantine/registry/tokenizer assets; 174 local files were counted but not inspected. |
| `deployment/` | 7 | Runtime locks, env/config examples, tenant examples, and deployment verification utility. |
| `docs/` | 84 | Architecture, product/API, inference, security/privacy, governance, corpus, and readiness documentation. |
| `examples/` | 5 | Demonstration and example utilities/content. |
| `experiments/` | 1 | Experiment placeholder/readme; no established experiment platform. |
| `infra/` | 11 | AWS Terraform foundation and its security/storage definitions. |
| `knowledge/` | 17 | Taxonomy assets, governance standards, ingestion/retrieval docs, and taxonomy data. |
| `recommendations/` | 74 | Four-pillar reference project, schemas/taxonomy, APIs/SDK docs, evaluation, governance, and commercial planning. |
| `src/pamha_core/` | 192 | Python service/model/data packages plus catalogs, schemas, and migrations. |
| `tests/` | 91 tracked | Unit and integration-style software tests; one additional untracked Memory test was present. |
| `checkpoints/` | 1 | Placeholder only; no model checkpoint. |

Source package inventory:

| Package | Python files | Lines |
|---|---:|---:|
| Core/root services | 25 | 5,994 |
| `auth` | 3 | 588 |
| `configs` | 1 | 236 |
| `data` | 22 | 10,133 |
| `evaluation` | 11 | 2,567 |
| `inference` | 18 | 4,093 |
| `insights` | 5 | 902 |
| `intelligence` | 18 | 4,610 |
| `knowledge` | 12 | 4,379 |
| `memory` | 2 | 424 |
| `model` | 6 | 355 |
| `recommendations` | 23 | 8,160 |
| `safety` | 2 | 237 |
| `score` | 7 | 736 |
| `state` | 5 | 1,754 |
| `tokenizer` | 5 | 1,062 |
| `training` | 12 | 3,581 |
| `verification` | 5 | 762 |
| **Total** | **183** | **50,778** |

The 140 tracked Markdown documents are distributed across the root (16), `configs/` (5), `docs/` (61), `recommendations/` (50), `knowledge/` (6), `experiments/` (1), and `infra/` (1). They cover model and pretraining plans, data sources and licensing, governance, architecture, inference stages, APIs, security/privacy, recommendation product/service/commercial proposals, and readiness. Several are dated snapshots or proposals and must not be interpreted as runtime state.

## Principal audit findings

### P1 — PAMHA-Memory is not wired into first-party production composition

`platform_api.py` knows the `/v1/memory` service prefix, and the catalog advertises the product. But `_PLATFORM_SERVICE_IDS` / `_REQUIRED_PLATFORM_SERVICES` in `intelligence/runtime.py` and `_MOUNTED_SERVICE_IDS` / `_PLATFORM_SERVICE_IDS` in `production.py` omit `memory`. Production validates exact service IDs and startup readiness sets, so a Memory provider cannot be mounted through the first-party production app without changing those allowlists/factories/readiness contracts. The platform-runtime and developer docs also describe mount lists that omit it.

**Impact:** a direct/local generic gateway mount is not proof the first-party production deployment can serve Memory.

**Recommended closure:** add Memory to approved platform/production IDs and service factories, define its durable tenant-isolated storage and consent/deletion readiness contract, and add production composition tests. Verify it does not become an accidental alias for Longitudinal Intelligence.

### P1 — No eligible corpus, trained model, or actual-model release evidence

The local registry state is pending/unprocessed and there is no checkpoint. Training and evaluation implementations cannot replace source rights approval, prepared datasets, compute runs, and independent release tests.

**Impact:** all claims that PAMHA currently understands mental health as a learned model behavior are unsupported.

**Recommended closure:** establish use-specific rights/clinical/privacy approvals, publish an immutable train/validation/test release, qualify hardware and tokenizer, run from-scratch baselines, then apply independent model and safety release gates.

### P1 — Crisis detection is a narrow phrase heuristic, not validated triage

The local detector recognizes explicit English phrases and may route to a configured host escalation adapter. The engine is provider-gated for ordinary risk assessment, and host routing is not proof of human acknowledgement or response.

**Impact:** false negatives, context errors, non-English gaps, unavailable host routing, and false assurance are material safety risks.

**Recommended closure:** do not represent it as dependable crisis detection. Require independent clinical/safety validation, multilingual and adversarial/context evaluation, a staffed host workflow, service-level ownership, escalation receipts, retry/acknowledgement monitoring, and an incident plan before real-user safety claims.

### P1 — Live user-facing capabilities depend on unconfigured external providers

Converse generation/safety/consent/validation, risk assessment, professional verification, payment processing, recommendation booking/handoff, and several engine providers are integration interfaces, not evidence that external systems are configured and operational. The external Converse adapter requires all four configured endpoint URLs; no live integration result is present here.

**Impact:** endpoints may return unavailable or remain non-operational despite passing unit tests. Sending sensitive text/audio to external providers also requires purpose limitation, provider assessment, retention/region terms, and user-facing disclosure.

### P2 — Production composition does not require every catalogued service

The first-party production service set includes commercial, inference, insights, knowledge, recommendations, and scores, plus engines. It excludes Memory, the separate assessment API, and verification API. Some assessment operations exist under the engine API, but that is not identical to mounting the separate assessment service. The generic API catalog and deployment composition therefore have different coverage.

**Recommended closure:** explicitly decide which services are production requirements, optional capabilities, or intentionally excluded; align catalog maturity, mount sets, readiness checks, developer docs, deployment examples, and tests.

### P2 — Documentation has stale and contradictory capability claims

The tracked/untracked documentation contains dated state descriptions that no longer align with the current tree. Examples:

- `PAMHA_REPOSITORY_AUDIT_2026-12-07.md` says Memory, audio processing, and crisis detection are not implemented; current tree has a Memory API, optional voice adapters, and phrase-based crisis screening.
- `PAMHA_FOUNDATION_MODEL_ROADMAP.md` still groups Safety, Memory, and Converse as unimplemented; product/API implementations and integration boundaries have since been added.
- `knowledge/retrieval/README.md` says audio, speech recognition, and speech synthesis are not implemented, whereas `knowledge/api.py` and `knowledge/voice.py` now support adapter-backed audio.
- `docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md` and `recommendations/commercial/product-overview.md` describe no crisis detection. This is partly a scope distinction (no validated/operational Safety product) but should say phrase-based local screening exists and is not clinical.
- `PAMHA_RECOMMENDATION_FRAMEWORK.md` and some historical product-readiness documents predate the current Memory/Safety/Converse implementation.
- Developer API/runtime service lists omit Memory because the production composition does.

**Impact:** readers can mistake an old planned/absent state for current implementation or mistake a limited prototype for a mature product.

**Recommended closure:** maintain one dated capability-status source of truth; annotate historical reports; update current docs after production composition and capability changes; add a doc-status review to release gates.

### P2 — Local data is substantial but not a cleared corpus

The ignored local `data/` tree has 174 files and about 902 MB. The registry has 11 pending/unprocessed documents and zero approval/processing events. The audit did not open the local data contents. No prepared corpus or checkpoint was found in the repository’s normal prepared/checkpoint locations.

**Impact:** raw files, quarantined candidates, fitted exploratory tokenizers, or local registry counts can be misread as approved/training-ready evidence.

**Recommended closure:** keep raw data access-controlled and out of Git; record reviewer decisions and evidence by exact document/purpose; separate raw, quarantine, approved, prepared, and evaluation-only releases; verify retention and deletion.

### P2 — Product/API maturity and service boundaries need a deployment matrix

The repository contains a mix of standalone reference APIs, aliases, engine operations, reference libraries, and externally gated workflows. Catalog status alone does not prove mounting. In particular Safety and Converse share paths with Knowledge/Risk; Memory is separate in code but absent from first-party production; Adapt is represented by a recommendations coordinator but is not a deployed product.

**Recommended closure:** publish a route-by-route matrix with canonical path, owning service, mount ID, production inclusion, required providers, storage, scopes, data retention, readiness, and validation status.

### P2 — Security/operations artifacts are starting points, not deployed controls

CI/security workflows and AWS Terraform definitions exist. This audit did not run Bandit, pip-audit, Checkov, Terraform validation, Docker, or a deployment; the documented Terraform foundation does not prove it has been applied. Production composition relies on injected adapters and declaration flags, which need independent verification.

**Recommended closure:** execute CI/security workflows, test deployed adapters and RLS, run threat-model and privacy reviews, validate encrypted storage and secrets, perform backup/restore and deletion drills, load-test, and capture release evidence.

## What cannot currently be claimed

The evidence in this repository does **not** support claiming that:

- PAMHA currently has a trained, domain-specialized, clinically competent language model;
- crisis detection is comprehensive, clinically validated, or reliably prevents harm;
- a configured host escalation guarantees contact with a qualified person;
- the APIs constitute a live hosted production service or a public customer product;
- Memory is available through the first-party production composition;
- voice chat is ready for all deployments without configured speech and generation providers;
- recommendations are treatments, clinically effective interventions, or calibrated suitability rankings;
- Score/Insights are diagnostic or validated psychometric instruments;
- assessment/screening instruments are clinically approved or available;
- professional verification establishes final suitability or quality;
- enterprise cohort suppression guarantees anonymity;
- any candidate dataset is legally cleared for commercial model training; or
- a B2B billing/payment, developer-console, support, or operational SLA is live.

## Recommended sequence

1. **Data and intended-use gate:** settle languages, populations/jurisdictions, prohibited uses, source rights, privacy, clinical review, and exact data purposes; produce an approved immutable corpus before model runs.
2. **Model evidence gate:** qualify tokenizer/hardware and run reproducible from-scratch baseline training; retain lineage and pre-register held-out evaluation.
3. **Safety gate:** validate crisis screening independently and operationally; define assessment/escalation ownership, human acknowledgement, outage behavior, and incident response. Keep “phrase screening” language explicit until evidence supports more.
4. **Production integration gate:** wire Memory into production or mark it local-only; align assessments/verification decisions with the production service set; supply and test provider adapters and readiness checks.
5. **Privacy/security gate:** assess external-provider data flows, consent/revocation, retention/deletion, tenant isolation, secrets, audit, encryption, backup/restore, and adversarial access.
6. **Release/operations gate:** deploy to a controlled staging environment, run contract and failure-mode tests, load/capacity and recovery tests, collect independent review, and document monitored service commitments.
7. **Documentation gate:** refresh stale/historical status claims and make one canonical capability matrix the source for product docs, API catalog, deployment assembly, and release checklist.

## Validation performed

| Check | Result |
|---|---|
| Full test suite: `uv run --no-sync python -m pytest -q` | **827 passed, 11 skipped** in 176.36 seconds |
| Python compilation: `uv run --no-sync python -m compileall -q src tests` | Passed |
| Current registry aggregates | 2 sources; 11 documents; all pending/unprocessed; 0 approvals and 0 processing events |
| Checkpoint inventory | Placeholder only |
| Live deployment/provider availability | Not tested / not evidenced |
| Independent security, clinical, and legal reviews | Not performed by this audit |

## Evidence map

Principal implementation and contract locations:

- [model and training packages](src/pamha_core/model/) and [training stages](src/pamha_core/training/)
- [data registry and preparation](src/pamha_core/data/)
- [inference service](src/pamha_core/inference/)
- [ten-engine composition](src/pamha_core/intelligence/)
- [Knowledge API and RAG](src/pamha_core/knowledge/)
- [external Converse providers](src/pamha_core/knowledge/external.py) and [voice adapters](src/pamha_core/knowledge/voice.py)
- [crisis screening](src/pamha_core/safety/crisis.py) and [Risk Intelligence](src/pamha_core/intelligence/engines/risk.py)
- [State Model](src/pamha_core/state/) and [PAMHA-Memory API](src/pamha_core/memory/api.py)
- [Recommendations implementation](src/pamha_core/recommendations/)
- [platform API catalog](src/pamha_core/platform_api_catalog.json) and [engine catalog](src/pamha_core/engine_catalog.json)
- [production composition](src/pamha_core/production.py) and [platform runtime composition](src/pamha_core/intelligence/runtime.py)
- [system architecture](docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md), [platform architecture](docs/pamha-architecture.md), [developer API](docs/PAMHA_DEVELOPER_API.md), [platform runtime](docs/platform-runtime.md), and [corpus governance](docs/corpus-acquisition-governance.md)
- [Recommendations overview](recommendations/README.md) and [production readiness](recommendations/docs/production-readiness.md)

---

This report is an evidence-based snapshot of one repository working tree. It should be updated after production composition, provider configuration, corpus approvals, model training, or independent validation changes.
