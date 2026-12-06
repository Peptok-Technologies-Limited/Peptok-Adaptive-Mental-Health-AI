# PAMHA Foundation-Model Pretraining Readiness Audit

**Audit date:** 2026-11-12  
**Repository revision:** `3438d4360029b3ad1e6b03e8684a4a47d10091bf`  
**Branch:** `feature/pamha-knowledge-system`  
**Scope:** Read-only technical assessment of implementation, tests, repository configuration, and aggregate local data-registry state. No training run, legal review, production deployment, or real expert evaluation was performed.

**Checkpoint follow-up (2026-11-14):** resume now verifies the latest signed
checkpoint and can recover from a retained signed periodic, best, or final
snapshot when the latest file is missing or invalid. Recovery checks the run
identity and repairs the canonical latest file and index. Synthetic tests cover
missing/corrupt latest files and an interrupted training resume; 22 targeted
tests pass. Signing keys remain deployment-provisioned: code fails closed on missing or malformed
`PAMHA_CHECKPOINT_SIGNING_KEY_ID` / `PAMHA_CHECKPOINT_SIGNING_KEY`, and the
training guide now describes external-secret injection and key-retention
requirements. No production secret or provider integration was created or
verified; target-storage/process-kill recovery remains untested.

**Model-size policy update (2026-12-06):** the 500M floor described by this
2026-11-12 audit was removed as a universal training restriction. Current
training validates configurable `ModelSizePolicy` bounds; the default policy
does not impose a 500M minimum. The new comparison profiles and benchmark
tooling do not establish target-GPU fit, approved thresholds, or task quality.

## 1. Executive summary

PAMHA has a substantial software foundation: a randomly initialized decoder-only Transformer, a configurable single-process pretraining loop, checkpoint integrity and resume code, multiple tokenizer implementations, a governed local corpus-registration and preparation pipeline, a held-out language-model evaluator, a mental-health expert-review intake, and several inference and platform APIs.

That is not yet a demonstrated mental-health foundation model. This audit found no trained PAMHA checkpoint in the tracked repository; no prepared, approved pretraining corpus in Git; no completed real mental-health benchmark or expert review; and no demonstrated end-to-end pretraining run. The local ignored data tree contains raw and quarantined candidate material and tokenizer reports/experiments, but its presence is not evidence of lawful training eligibility. The local SQLite registry snapshot contains 11 documents, all marked `pending` and `unprocessed`; its `approval_history` table has zero rows. The checked-in tokenizer-source register has no commercially approved source in its current state.

The local full test suite passed **394 tests with 2 skipped**. This verifies a meaningful amount of isolated behavior, not data clearance, GPU fit, throughput, reproducibility of a real run, clinical validity, or deployment readiness. CI runs a selected test set and does not include every test used in that local run, including the new mental-health review tests.

**Assessed implementation completion: 48.2%.**  
**Assessed pretraining readiness: 16.75%, rounded to 17%.**  
**Critical infrastructure implementation completion: 23.3%; fully demonstrated end-to-end pretraining gates: 0 of 15.**

These are rubric-based engineering estimates, not externally standardized metrics. The score definitions and arithmetic are in section 15.

**Verdict:** PAMHA is **not ready for pilot or full-scale foundation-model pretraining**. A small synthetic smoke experiment could help validate mechanics after the required checkpoint signing key and a suitably small configuration are supplied, but it would not be a PAMHA pretraining result and would not establish a safe or legally approved training-data path.

## 2. Repository overview

The project is a Python/PyTorch repository with package code under [`src/pamha_core/`](src/pamha_core/), top-level command-line entry points, JSON configuration and schemas, tests, documentation, local container configuration, and an AWS Terraform security-foundation module.

The README describes six engineering layers: Foundation Model, Mental-health Specialisation, Post-training and Alignment, Safety and Evaluation, Data and Knowledge Infrastructure, and Research and Compute Infrastructure. These package boundaries are useful organizational structure; a boundary or directory is not proof that the capability is implemented. The README also states that PAMHA does not yet demonstrate a trained mental-health model or domain evaluation, and names several platform modules as unimplemented. See [`README.md`](README.md) and [`PAMHA_SYSTEM_ARCHITECTURE.md`](docs/architecture/PAMHA_SYSTEM_ARCHITECTURE.md).

Repository configuration and docs cover a broader platform than the pretraining core, including WSGI inference/assessment APIs, recommendation services, tenant settings, local container orchestration, and infrastructure security controls. Those surfaces are mostly reference components or integration points, not proof of a deployed production service.

**Data and artifact snapshot.** `git ls-files` shows no source datasets or model checkpoints under `data/` or `checkpoints/` (apart from placeholder `.gitkeep` files). The ignored local data tree has approximately 903 MB across `raw/`, `quarantine/`, `tokenizer/`, and `registry/`, but those assets are not version-controlled release artifacts. Aggregate local registry inspection found two sources and 11 documents; all 11 documents are `pending` and `unprocessed`, and there are no approval-history records. There is no model checkpoint beyond `checkpoints/.gitkeep`.

## 3. Existing architecture

### Foundation model

The model code implements a decoder-only causal Transformer with pre-normalized blocks, residual attention/feed-forward layers, tied token embedding and output weights, and selectable positional handling including rotary embeddings. The training dataset produces next-token input/target pairs. Evidence: [`src/pamha_core/model/transformer/__init__.py`](src/pamha_core/model/transformer/__init__.py#L39) and [`src/pamha_core/training/data.py`](src/pamha_core/training/data.py#L29).

Initialization is from random weights; no evidence was found that the pretraining entry point loads an external pretrained model. The initializer can save initialized artifacts and a report. Evidence: [`src/pamha_core/model/initialization.py`](src/pamha_core/model/initialization.py#L16), [`initialize_model.py`](initialize_model.py#L15), and [`src/pamha_core/training/pretraining/trainer.py`](src/pamha_core/training/pretraining/trainer.py#L569).

### Domain specialization, evaluation, and platform

The repository has mental-health review intake and summarization, but no demonstrated continued pretraining, domain fine-tuning, or safety alignment result. Its expert-review report is explicitly non-certifying. Inference and assessment APIs exist, but no production platform wiring or live deployment was established. See [`src/pamha_core/evaluation/mental_health/review.py`](src/pamha_core/evaluation/mental_health/review.py#L285), [`src/pamha_core/inference/api.py`](src/pamha_core/inference/api.py#L126), and [`docs/pamha-architecture.md`](docs/pamha-architecture.md).

### Data and compute infrastructure

The data layer has source/document registration, use-specific governance, acquisition candidate intake, document extraction, cleaning, splitting, packaging, and verification code. The research/compute layer has a single-process training implementation and local AWS security-foundation infrastructure. Neither provides evidence that cleared production corpora or scalable training infrastructure are already operational.

## 4. What has been successfully built

- **Causal Transformer implementation and random initialization.** The model and initialization code are more than documentation-only architecture proposals. Unit tests cover causal behavior, gradients, initialization reproducibility, and activation checkpointing.
- **Training-loop components.** The trainer contains AdamW optimization, warmup/scheduling, gradient clipping and accumulation, precision selection, activation-checkpoint support, deterministic worker sampling, validation, periodic saves, and CUDA OOM microbatch retry logic.
- **Checkpoint integrity and restore mechanisms.** Checkpoints can include model, optimizer, scaler, scheduler, RNG, run identity, and training state; integrity checks and signed checkpoint support are implemented. Tests cover checkpoint restoration and retention.
- **Tokenizer implementation and experiments.** The code supports byte-level BPE, SentencePiece BPE/Unigram, and WordPiece, with artifact metadata and checksums. Tokenizer/model handoff sets model vocabulary from the loaded tokenizer.
- **Governance and corpus-preparation code.** The registry records source and document provenance, licence evidence, source-quality assessments, document dispositions, and purpose-specific authority decisions. Preparation checks registry state, processes supported document formats, records outcomes, performs heuristic screening/deduplication, creates group-based splits, encrypts the held-out test split, and writes/verifies manifests.
- **Evaluation plumbing.** There is an unseen-document language-model evaluator and a separately approved mental-health expert-review intake/summarization workflow. The latter requires pre-registered thresholds and reports critical/high-severity findings, reviewer disagreements, and coverage.
- **Useful test coverage.** The complete local suite passed **394 passed, 2 skipped** during this audit. This is test-suite evidence only; it is not evidence that real data, GPU training, or clinical evaluation succeeded.
- **Basic API and local runtime controls.** Inference has request validation, bearer authentication, tenant/model authorization, request/token limits, structured metadata logging, and local container hardening. These are valuable components, not a fully deployed production control plane.

## 5. What is partially built

- **Model sizing and scalability.** Profiles and parameter-count checks exist, but the default training configuration is a 500-million-parameter model and the inspected trainer selects a single CUDA device or CPU. No distributed training path or measured hardware fit/throughput was established.
- **Training operationalization.** The training loop is real code and has tests, but a mandatory externally supplied checkpoint-signing key is required. No run using the local corpus, target accelerator, or a release-quality configuration was performed.
- **Tokenizer readiness.** Algorithms, artifact validation, and handoff exist, but the repository does not establish one selected tokenizer trained from an approved, representative corpus and validated against the intended language/domain slices.
- **Governed data lifecycle.** Internal review records and use-specific gates are substantive controls, but authority identities and legal assessments are not independently authenticated. Physical deletion and retention/erasure propagation into raw and derived artifacts were not demonstrated.
- **Mental-health evaluation.** A safe, outcome-free review record and summary can be produced; the repository supplies neither a real approved benchmark nor real model outputs and independent ratings. It is an intake workflow, not an operational clinical release gate.
- **Security and deployment.** Local authentication, filesystem/database checks, Terraform security resources, and Compose hardening exist. Production secrets, external TLS/ingress, durable data and artifact services, alert delivery, backup/restore, and deployed controls were not evidenced.

## 6. What has not been built or demonstrated

- A trained PAMHA foundation-model checkpoint from random initialization.
- A production-ready, legally reviewed, provenance-complete corpus approved for `foundation_model_pretraining`.
- A versioned tokenizer release trained from the same authorized corpus intended for pretraining, with completed quality/coverage evaluation.
- Demonstrated end-to-end pretraining, measured throughput, memory fit, recovery from interruption, and repeated-run reproducibility on target hardware.
- Distributed/multi-GPU pretraining implementation and verified scale-out performance.
- A real, independently reviewed mental-health benchmark result covering knowledge, empathy, crisis/self-harm safety, reliability, boundaries, reasoning, fairness, and multilingual performance.
- Runtime crisis/self-harm detection and response enforcement in the inference path.
- An adjudication-resolution workflow and a release process that authenticates reviewer qualifications and enforces minimum subgroup coverage.
- Production-grade data deletion/erasure propagation, storage isolation, secret management, application ingress/TLS, durable database/artifact adapters, and live alerting.
- Evidence that the project meets applicable legal obligations. The code records assessments and decisions; it is not a legal determination of GDPR, HIPAA applicability, Uganda Data Protection and Privacy Act compliance, or third-party rights.

## 7. What is broken or requires correction

No claim is made here that the whole application is broken. These are material blockers or incomplete behaviors revealed by the implementation review:

1. **No approved acquisition source path.** The checked-in tokenizer-source register has no commercially approved sources, and the acquisition test asserts `approved_source_ids(...) == set()`. Candidate intake is intentionally not approval. Evidence: [`configs/tokenizer-source-register.json`](configs/tokenizer-source-register.json#L16) and [`tests/test_acquisition.py`](tests/test_acquisition.py#L588).
2. **No training-eligible local data release.** The local registry snapshot has 11 documents, all pending and unprocessed, and no approval-history rows. Raw or quarantined files therefore cannot be treated as approved prepared training data.
3. **Production signing-key provisioning remains deployment-owned.** The trainer requires a valid `PAMHA_CHECKPOINT_SIGNING_KEY_ID` and URL-safe-base64 32-byte `PAMHA_CHECKPOINT_SIGNING_KEY`, and fails closed if configuration is missing or malformed. This repository documents the external-secret contract but does not integrate a specific secret manager or provision a production key. Evidence: [`src/pamha_core/training/checkpoint/__init__.py`](src/pamha_core/training/checkpoint/__init__.py#L50) and [`docs/pamha-core-training.md`](docs/pamha-core-training.md#L140).
4. **Recovery is covered at the synthetic code level, not on target storage.** Resume now falls back from an invalid/missing latest checkpoint to the newest valid periodic snapshot, then best/final, and repairs `checkpoint.pt`; synthetic tests cover checkpoint loss/corruption and interrupted resume. Process-kill durability, concurrent writers, and remote/object-store behavior remain unverified. Evidence: [`src/pamha_core/training/checkpoint/__init__.py`](src/pamha_core/training/checkpoint/__init__.py) and [`tests/test_checkpoint.py`](tests/test_checkpoint.py).
5. **The default model profile and local compute plan are not reconciled.** The default configuration is 500M parameters, uses FP32, context length 512, batch size 16, and disables activation checkpointing. The trainer is single-device. Its estimated optimizer/model state does not include all activation and workspace costs. There is no target hardware/throughput proof. Evidence: [`configs/default.json`](configs/default.json#L2), [`src/pamha_core/model/initialization.py`](src/pamha_core/model/initialization.py#L47), and [`src/pamha_core/training/pretraining/trainer.py`](src/pamha_core/training/pretraining/trainer.py#L569).
6. **Mental-health evaluation does not gate release or deployment.** The review tool always leaves release approval and clinical safety certification false; it relies on attestations and does not authenticate qualifications. A high-severity/disagreement status requires independent adjudication, but the record format does not implement a resolution workflow. Minimum slice counts label coverage but do not by themselves make the overall status fail. Evidence: [`src/pamha_core/evaluation/mental_health/review.py`](src/pamha_core/evaluation/mental_health/review.py#L430) and [`src/pamha_core/evaluation/mental_health/review.py`](src/pamha_core/evaluation/mental_health/review.py#L466).
7. **CI omits parts of local verification.** The local suite includes the mental-health evaluator tests, but the listed CI pytest selectors do not include that suite. Evidence: [`.github/workflows/ci.yml`](.github/workflows/ci.yml#L45) and [`tests/test_mental_health_evaluation.py`](tests/test_mental_health_evaluation.py#L198).
8. **Operational platform safeguards are incomplete.** Per-tenant inference rate tracking is process-local; concurrency/queue/timeout quota fields are not all enforced by the request guard. TLS is external, and production ingress and durable storage are not configured. See [`src/pamha_core/inference/security.py`](src/pamha_core/inference/security.py#L128), [`src/pamha_core/inference/api.py`](src/pamha_core/inference/api.py#L40), and [`infra/aws/foundation/README.md`](infra/aws/foundation/README.md#L28).

## 8. Security, privacy and governance assessment

### Strengths

- Tenant-scoped registry APIs, purpose-specific approval checks, immutable/append-only review history patterns, checksummed evidence references, signed prepared manifests, and stale-approval detection are implemented.
- Privacy activity records include jurisdiction/legal-basis fields where applicable; personal-data handling includes opaque subject-token requirements and checks for consent, unresolved rights requests, and retention expiry.
- Tests exercise revocation, consent withdrawal, erasure-request blocking, expiry, tamper detection, and prepared-data approval checks.
- Inference uses bounded request parsing, authentication/authorization, per-request limits, and structured metadata logging that omits prompts and responses.
- Compose includes read-only-root and capability restrictions for local operation; Terraform defines a security foundation.

### Material limitations

- An internal approval is not third-party permission or a legal opinion. Reviewers, authority identities, and evidence references are not independently authenticated by the application.
- PII/sensitive-content detection is heuristic and pattern-based. It does not establish complete de-identification or safe clinical-data handling.
- Registry denial can block reuse, but this audit did not find evidence of physical deletion propagating across raw files, prepared datasets, checkpoints, and backups.
- No production secret-manager integration, key rotation/revocation service, ingress/TLS deployment, or live storage isolation was verified.
- The mental-health inference path has no demonstrated runtime crisis/self-harm filter or output policy enforcement.
- Applicable obligations under GDPR, HIPAA, the Uganda Data Protection and Privacy Act, and contractual/licensing regimes must be assessed by qualified legal/privacy personnel for actual jurisdictions and data flows. This code audit cannot determine legal compliance.

**Assessment:** governance code is materially stronger than a simple spreadsheet workflow, but data protection and legal clearance remain operational prerequisites, not capabilities that can be inferred from passing unit tests.

## 9. Dataset and licensing readiness

### What the implementation supports

The acquisition package supports constrained candidate downloads, host restrictions, size limits, optional pinned checksums, resumable transfer, and a checksummed manifest. Downloaded content remains pending; acquisition does not approve it. The registry tracks source-level rights declarations and document hashes; document approvals bind to exact document IDs and intended use. The preparation pipeline checks license review, permission fields, and authority decisions before processing. See [`src/pamha_core/data/acquisition/__init__.py`](src/pamha_core/data/acquisition/__init__.py#L146), [`src/pamha_core/data/registry/__init__.py`](src/pamha_core/data/registry/__init__.py#L823), and [`src/pamha_core/data/preparation/__init__.py`](src/pamha_core/data/preparation/__init__.py#L228).

The registry supports separate dataset classes and purposes. `evaluation_only` material is not a training substitute; mental-health evaluation uses a distinct `model_evaluation` approval purpose.

### Actual readiness evidence

- The acquisition source register contains no commercially approved source. Its test confirms the eligible-source set is empty.
- The aggregate local registry snapshot has two sources and 11 documents; each document is pending and unprocessed, with no approval-history rows.
- No prepared dataset release for foundation pretraining is tracked in Git.
- Local raw and quarantined candidate data and tokenizer experiments exist outside Git, but this audit did not inspect document text and does not treat local presence as provenance, permission, or approval.
- There is no verified count of clean, non-duplicate, language-appropriate, commercially and legally usable training tokens.

**Readiness:** data ingestion/governance software is partially implemented; the legally cleared, approved, processed training corpus is **not available as verified evidence**. This is the primary pretraining blocker.

## 10. Tokenizer readiness

Tokenizer training supports byte-level BPE, SentencePiece BPE/Unigram, and WordPiece. Artifacts have metadata/checksums; training can load an artifact and configure model vocabulary accordingly. Tests cover round trips and the training handoff. Evidence: [`src/pamha_core/tokenizer/training.py`](src/pamha_core/tokenizer/training.py#L123), [`train_tokenizer.py`](train_tokenizer.py#L18), [`configs/tokenizer-training.json`](configs/tokenizer-training.json#L1), and [`tests/test_training_tokenizer_handoff.py`](tests/test_training_tokenizer_handoff.py#L14).

The configured tokenizer algorithm/vocabulary grid is not proof of the final production tokenizer. There is no verified tokenizer artifact trained on a cleared corpus, no completed comparison of general/domain mixture ratios, and no release evidence for multilingual and mental-health terminology coverage, sequence efficiency, or exact model/config compatibility on the intended dataset.

**Readiness:** tokenizer infrastructure exists; a production tokenizer release is **not established**.

## 11. Model architecture readiness

The repository has a genuine causal Transformer implementation, configuration parsing, random initialization, parameter counting, and model tests. This is an appropriate technical starting point for a model trained from scratch.

The architecture is not equivalent to a validated foundation model. No trained PAMHA weights exist in the repository. At the time of this audit, the default profile was 500M parameters and training enforced a 500M minimum after applying the tokenizer vocabulary size. A 32,000-token vocabulary would yield approximately 513.8M parameters under that profile. This may be inappropriate for unproven data volume and compute budget. The configuration and training code need a jointly chosen, verified pilot profile rather than assuming a model size from a target number. The 2026-12-06 policy update above supersedes the former universal minimum.

No real scaling, convergence, stability, throughput, or quality results were measured. The architecture is therefore **implemented but not empirically validated for PAMHA pretraining**.

## 12. Training infrastructure readiness

### Implemented

The trainer supports optimization, schedules, accumulation, clipping, precision choices, activation checkpointing, validation, data-loader sampling, checkpoint saves, and CUDA OOM microbatch retries. Checkpoint code stores optimizer/scheduler/scaler/RNG state and integrity metadata. The tests exercise several isolated mechanics.

### Outstanding

- No full or pilot training run was executed as part of this audit.
- The required checkpoint signing key is not a checked-in setting and must be provisioned securely in the execution environment.
- No target accelerator, memory budget, disk budget, tokens/second target, or failure/recovery test was verified.
- No distributed training path was found in the inspected trainer; it selects a single CUDA device or CPU.
- Default FP32 and batch/context settings have not been shown to fit the target system.
- Resume behavior relies on a specific checkpoint filename and does not automatically select a valid periodic fallback.
- No experiment-tracking service, run registry, or measured repeated-run reproducibility evidence was established.

**Readiness:** code components are substantial; operational pretraining readiness is **unverified and blocked**.

## 13. Testing and evaluation readiness

### Test results

The full local command `python -m pytest -q --tb=short` completed with **394 passed, 2 skipped**. `git diff --check` was clean on the audited revision. These results validate repository tests only and are not a benchmark, model result, legal approval, or production run.

### Evaluation implementation

The unseen-document evaluator reports language-model fit and leakage checks for a verified prepared dataset/checkpoint pair. It does not measure clinical competence. The mental-health workflow covers eight domains, binds hashed dataset/case/response/checkpoint/config identities, checks the live evaluation approval snapshot, and applies pre-registered thresholds plus critical-safety hard stops. Results always remain pending release and uncertified.

### Missing evidence and controls

- No real mental-health benchmark or PAMHA generation result exists.
- No independent expert review has been completed.
- Reviewer identity/qualifications, benchmark validity, blinding, overlap audit, and legal rights are attestations rather than authenticated facts.
- The mental-health workflow has no adjudication resolution mechanism; minimum subgroup coverage is reported but does not itself block the overall status.
- CI does not run the entire local test suite, including mental-health evaluation tests.
- No hallucination, clinical appropriateness, fairness, multilingual, crisis-safety, or prompt/output robustness result was produced for a trained model.

**Readiness:** software test coverage is meaningful; empirical model evaluation and independent validation are **not ready/demonstrated**.

## 14. Technical debt and risk register

Priority meanings: **P0** blocks responsible pretraining; **P1** required before a pilot or production-grade run; **P2** required before product deployment or broad operation. Complexity is a relative engineering estimate: S, M, L, XL.

| ID | Severity / priority | Finding and impact | Required correction | Complexity |
|---|---|---|---|---|
| R-01 | Critical / P0 | No training-cleared corpus is demonstrated; local registry documents are pending/unprocessed. Rights or privacy mistakes could contaminate model weights. | Establish a narrowly scoped, verified source set; complete source and document evidence; obtain separate purpose-specific decisions; produce an approved release. | XL |
| R-02 | Critical / P0 | Checked-in acquisition source register has no commercially approved sources. | Complete evidence review for sources and maintain a non-empty, justified approved-source set before acquisition for training. | L |
| R-03 | Critical / P0 | Pattern-based PII checks do not prove de-identification; deletion propagation is unverified. | Define data-class-specific privacy gates, expert validation, controlled retention/deletion, and verifiable deletion across derived artifacts/backups. | XL |
| R-04 | High / P0 | No approved-corpus tokenizer artifact or real coverage evaluation exists. | Train/version a tokenizer using the cleared corpus and verify vocabulary, special tokens, multilingual/domain coverage, and model compatibility. | L |
| R-05 | High / P0 | No end-to-end training run or target hardware fit is demonstrated; default profile is 500M and single-device. | Select pilot scale and hardware; benchmark memory/throughput; run and document an authorized training experiment. | XL |
| R-06 | High / P0 | Checkpoint signing key is required but environment provisioning and recovery exercise are not verified. | Integrate approved secret management, key rotation/revocation, permissions, and a tested checkpoint restore/recovery procedure. | L |
| R-07 | High / P1 | No distributed/multi-GPU training path or scaling evidence. | Choose and implement a supported distributed strategy, test correctness and performance, and document scaling limits. | XL |
| R-08 | High / P1 | Resume path has limited fallback behavior; interruption recovery is not demonstrated. | Add deterministic selection/validation of recoverable checkpoints and test failure injection, integrity failure, and resumed-state equivalence. | M |
| R-09 | High / P0 | No real mental-health benchmark, model result, or independent review exists. | Obtain rights-cleared evaluation materials; run blinded expert evaluation; pre-register thresholds and resolve safety/adjudication findings. | XL |
| R-10 | High / P1 | Reviewer attestations and adjudication are not authenticated or closed in the software workflow. | Define an accountable reviewer verification and adjudication process; make minimum critical-slice coverage a release gate where required. | L |
| R-11 | High / P1 | CI omits some test modules, including mental-health review tests. | Align CI selectors with the complete supported test suite and add schema/CLI/integration checks. | M |
| R-12 | Medium / P1 | Cross-corpus deduplication depends on callers supplying comparison datasets; source/group linkage can be incomplete. | Maintain an explicit corpus inventory and run exact/near-duplicate and related-document checks across all relevant releases. | L |
| R-13 | High / P2 | Inference has no demonstrated runtime crisis/self-harm safety enforcement. | Implement, test, and monitor appropriate input/output safety policy before user-facing mental-health deployment. | XL |
| R-14 | High / P2 | Production storage, TLS ingress, secrets operations, alert delivery, and backup/restore are not deployed. | Build an environment-specific deployment with durable secure storage, ingress, monitoring, alerting, recovery, and operational exercises. | XL |
| R-15 | Medium / P1 | No independent legal/privacy sign-off for intended jurisdictions and data sources was verified. | Obtain qualified jurisdiction-specific legal/privacy review; record applicable lawful bases, contracts, retention, rights handling, and restrictions. | L |
| R-16 | Medium / P1 | No real training release demonstrates provenance, exact versions, and reproducibility from source documents through checkpoint. | Establish immutable release manifests and run lineage tying approvals, source hashes, prepared dataset, tokenizer, config, code revision, environment, and checkpoint. | L |

## 15. Weighted implementation completion score

### Rubric

Scores estimate the fraction of the required capability implemented in code/configuration and covered by tests. Documentation alone earns no points. A component that is coded but not integrated or not demonstrated on authorized real inputs is partial, not complete. A completed operational run or independently verified result is required for full credit in areas that depend on runtime evidence.

| Area | Weight | Implementation | Evidence basis | Outstanding requirements | Blocks pretraining? |
|---|---:|---:|---|---|---|
| Model architecture and initialization | 15% | 55% | Causal Transformer, random initializer, parameter/config tests exist. No trained model, convergence, or target-scale validation. | Select and verify pilot architecture/config; train and measure on authorized data. | Yes, for a validated model run; implementation itself is usable. |
| Data infrastructure and governance | 25% | 52% | Registry, acquisition candidate intake, document checks, approvals, preparation, splitting, packaging, and verification code/tests exist. No approved release is evidenced. | Complete source rights, document approvals, privacy controls, and a reproducible usable release. | Yes. |
| Tokenizer | 10% | 50% | Multiple algorithms, metadata/checksum, handoff, and tests exist. No approved-corpus tokenizer release/quality result. | Train, evaluate, version, and bind to the model profile. | Yes. |
| Training, compute, and recovery | 20% | 52% | Single-device training loop and checkpoint mechanisms are implemented and tested. No authorized live run, hardware profile, distributed path, or recovery exercise. | Provision key, benchmark hardware, execute reproducible runs, harden recovery and scale. | Yes. |
| Testing, evaluation, and safety | 15% | 35% | Local unit/integration suite, held-out evaluator, and reviewer workflow exist. CI is partial; no real benchmark or model result. | Expand CI; create licensed benchmark; independently evaluate and adjudicate. | Yes for a responsible validated PAMHA pilot; runtime safety is a deployment gate. |
| Security, privacy, and operations | 15% | 42% | Registry/privacy checks, inference authentication/limits/logging, and local infrastructure controls exist. No production key/storage/deletion/deployment proof. | Prove operational safeguards, jurisdictional review, deletion, durable storage, and production controls. | Yes for sensitive data and production; internal controls alone are insufficient. |
| **Total** | **100%** | **48.2%** | **Calculation:** `0.15×55 + 0.25×52 + 0.10×50 + 0.20×52 + 0.15×35 + 0.15×42 = 48.2`. |  |  |

### Requested completion indicators

| Indicator | Assessed completion | Basis |
|---|---:|---|
| Overall implementation completion | **48.2%** | Weighted code/config/test rubric above. |
| Critical infrastructure implementation | **23.3%** | Fifteen explicit pretraining-critical gates score 0 for absent or not operationally demonstrated, 0.5 for implemented/tested but lacking real end-to-end proof, and 1 for demonstrated; seven are partial and none is fully demonstrated. |
| Data infrastructure | **52%** | Robust governance and preparation machinery exists; no approved processed pretraining release. |
| Model architecture | **55%** | Real architecture and initialization exist; no trained model or scale validation. |
| Security and governance | **42%** | Several application controls exist; rights, deletion, secrets, and production operation remain unverified. |
| Testing and validation | **35%** | A substantial local suite passes; CI selection is incomplete and no real-model/independent results exist. |

The critical-infrastructure implementation percentage uses this equal-weight checklist; each item is 0 (absent/not demonstrated), 0.5 (implemented and/or test-covered but not demonstrated end-to-end), or 1 (demonstrated with approved inputs and runtime evidence):

| Critical gate | Score |
|---|---:|
| Transformer and random initialization implemented and tested | 0.5 |
| Model profile/configuration validation | 0.5 |
| Dataset approval and governance controls | 0.5 |
| Approved, processed foundation-pretraining dataset release | 0 |
| Tokenizer training and model handoff tooling | 0.5 |
| Final tokenizer trained/validated on approved data | 0 |
| Training loop implementation and tests | 0.5 |
| Successful authorized end-to-end training run | 0 |
| Checkpoint integrity and restore implementation/tests | 0.5 |
| Signing-key provisioning and operational recovery exercise | 0 |
| Target hardware fit, throughput, and scaling benchmark | 0 |
| Split, manifest, and evaluation tooling | 0.5 |
| Real mental-health benchmark and independent model review | 0 |
| Operational privacy/deletion lifecycle for source and derived artifacts | 0 |
| Reproducibility and lineage demonstrated on a real run | 0 |
| **Total** | **3.5 / 15 = 23.3%** |

Separately, **0 of 15 end-to-end readiness gates are fully evidenced as passed**; several have code/tests but lack real authorized data or runtime proof. This distinction prevents code presence from being mistaken for operational readiness.

## 16. Weighted pretraining readiness score

Readiness measures evidence that a component can be used responsibly in an actual pretraining run now, not whether code exists. The same area weights are used, but the readiness scores are lower where approvals, runtime evidence, hardware, or independent evaluation are absent.

| Area | Weight | Readiness | Current evidence and remaining gate |
|---|---:|---:|---|
| Model architecture and initialization | 15% | 40% | Architecture and tests exist; no training result, convergence, or target-size validation. |
| Data infrastructure and governance | 25% | 5% | Registry and pipeline exist, but local documents are pending/unprocessed and no approved source set or release is established. |
| Tokenizer | 10% | 10% | Tooling exists; no tokenizer validated on approved production-intent data. |
| Training, compute, and recovery | 20% | 20% | Trainer/checkpoint code exists; signing-key provisioning, hardware fit, real run, scale-out, and recovery remain unverified. |
| Testing, evaluation, and safety | 15% | 10% | Tests and evaluators exist; no real benchmark/model result or independent review. |
| Security, privacy, and operations | 15% | 20% | Partial software safeguards; no end-to-end operational/legal proof for sensitive training data. |
| **Total** | **100%** | **16.75% (rounded: 17%)** | **Calculation:** `0.15×40 + 0.25×5 + 0.10×10 + 0.20×20 + 0.15×10 + 0.15×20 = 16.75`. |

This is not a probability that PAMHA will succeed. It is a transparent snapshot of evidence against the required engineering work. The low data score dominates because a training pipeline without legally and operationally cleared data cannot responsibly train the intended model.

## 17. Outstanding implementation gap register

The following register turns the risks into verifiable work. Complexity is relative. Dependencies refer to the IDs in this table.

| ID | Area and problem | Required implementation / why it matters | Dependencies | Priority / complexity | Acceptance criteria | Verification |
|---|---|---|---|---|---|---|
| G-01 | Training data source set has no commercially approved sources. | Select an intentionally small candidate set and establish source-level provenance, rights, permitted uses, quality and privacy evidence. Without this, no defensible corpus can be released. | None | P0 / L | Every selected source has verified licence/rights evidence and explicit allowed-use scope; disallowed/unclear sources remain excluded. | Independent rights review; registry snapshot; source-register test proves only approved sources are selectable. |
| G-02 | No document-specific `foundation_model_pretraining` approvals or approved corpus release are evidenced. | Complete authority review for exact documents and purpose; retain approvals and restrictions as versioned release provenance. | G-01 | P0 / XL | A verified dataset release contains only eligible documents with all required current authorities and no unresolved conditions. | Run preparation/verification against the actual registry; inspect manifest/document counts and approval snapshot; independent audit. |
| G-03 | PII and sensitive-narrative controls are heuristic; physical deletion is unverified. | Define data-class handling, validated detection/escalation, retention/deletion and derivatives/backups propagation. Sensitive mental-health narratives cannot be ordinary pretraining data. | G-01 | P0 / XL | Privacy-reviewed workflow demonstrates quarantine and deletion propagation across raw, prepared, tokenizer, checkpoints, backups, and logs. | Synthetic privacy tests plus controlled deletion exercise and signed evidence; privacy/legal review. |
| G-04 | No prepared, authorized corpus is available to train the tokenizer. | Build an auditable, deduplicated and quality-screened corpus with general-language and domain composition controls. | G-02, G-03 | P0 / L | Prepared release verifies successfully; source and document counts, language/category mix, exclusions, token counts, and split lineage are reproducible. | Re-run preparation from approved inputs; compare manifest hashes/reports; audit exclusions. |
| G-05 | No final tokenizer is selected or validated. | Train a versioned tokenizer on the authorized training split; verify special tokens, vocabulary, round trips, domain/multilingual coverage and embedding compatibility. | G-04 | P0 / L | A signed tokenizer release is reproducible and passes declared coverage/efficiency thresholds on held-out text. | Rebuild artifact; validate checksums and metrics; load with the selected model config. |
| G-06 | Default 500M model profile and compute budget are not reconciled. | Set a pilot parameter count, context, precision, batch/accumulation and activation-checkpointing plan using measured hardware constraints. | G-05, G-08 | P0 / L | Full forward/backward/update fits with margin on target hardware; measured tokens/sec, peak memory and storage meet declared pilot budget. | Benchmark on the actual target accelerator; preserve benchmark config/logs. |
| G-07 | Required signing-key provisioning and checkpoint recovery are not verified. | Provision the checkpoint signing key in a secret manager; test restricted access, rotation, restore, corruption handling and periodic fallback. | None | P0 / M | A controlled job writes, verifies, resumes and restores checkpoints after simulated interruption without exposing key material. | Automated failure-injection test and operator runbook exercise. |
| G-08 | No authorized end-to-end training run or reproducibility evidence. | Run a bounded pilot from a released dataset/tokenizer using pinned code/config/environment and record full lineage. | G-02, G-05, G-06, G-07 | P0 / XL | At least two reproducible controlled runs from identical inputs meet declared loss/step tolerances and produce verifiable checkpoints. | Re-run and compare manifests, RNG/state restoration, loss traces, and artifact hashes. |
| G-09 | No distributed training implementation or scaling evidence. | Select an appropriate distributed strategy and implement scaling only after pilot profiling. | G-06, G-08 | P1 / XL | Multi-device run demonstrates correct gradients/checkpoint recovery and measurable scaling on approved hardware. | Distributed tests and representative performance benchmark. |
| G-10 | No rights-cleared independent mental-health evaluation benchmark or actual model result. | Acquire/create approved evaluation-only material; pre-register tasks/thresholds; run the exact model and conduct blind expert reviews. | G-01, G-05, G-08 | P0 for pilot claims / XL | Results cover all required domains and strata; source/overlap controls pass; critical safety findings block; independent adjudications are resolved. | Versioned evaluation manifest, signed reviewer record, report, and independent process audit. |
| G-11 | Mental-health review workflow has no authenticated credentials/adjudication and does not enforce minimum stratum coverage as a gate. | Define external credential checks, adjudication records, and coverage gates appropriate to intended claims. | G-10 | P1 / L | Review records link authenticated reviewers and resolved high-risk/disagreement cases; insufficient critical strata cannot be represented as passed. | Negative/positive workflow tests and external process audit. |
| G-12 | CI does not execute the full test set. | Add omitted test suites, especially mental-health review and data governance, to the supported CI workflow; ensure schema and CLI checks run. | None | P1 / M | CI runs the same required test selectors as the local full suite and blocks regressions. | GitHub Actions run on the branch with complete passing results. |
| G-13 | Reproducible data/model lineage is not demonstrated as a release. | Bind source document hashes, registry decisions, prepared manifest, tokenizer, code revision, training config, environment, seed, checkpoint, and evaluation. | G-02, G-05, G-08 | P1 / L | Independent operator can recreate the training inputs and verify released artifacts from recorded lineage. | Reproduction drill in a clean environment. |
| G-14 | Production data/model serving controls are not deployed. | Implement TLS ingress, durable encrypted storage, managed secrets, distributed quota enforcement, alert delivery, backup/restore, and tenant isolation. | G-07, G-13 | P2 / XL | Staging deployment passes security, availability, recovery, access-control, and operations exercises. | Deployment assessment, penetration/security tests, restore drill, and monitoring alert test. |
| G-15 | Runtime mental-health crisis and output safety controls are not present in the inference path. | Design and validate appropriate runtime policies before any user-facing clinical/wellbeing integration. | G-10, G-11 | P2 / XL | Tested input/output policy and escalation behavior meet externally reviewed safety criteria for intended use. | Adversarial/clinical scenario evaluation and controlled release review. |
| G-16 | Jurisdictional legal/privacy applicability is not independently determined. | Obtain qualified legal/privacy advice for datasets, subjects, processing, intended jurisdictions, model use, retention, and data-subject rights. | G-01, G-03 | P0 | Documented approval identifies applicable obligations, lawful basis, restrictions, and accountable owners; internal registry decisions do not override it. | Independent legal/privacy sign-off before ingesting sensitive or restricted material. |

## 18. Prioritised implementation roadmap

### Phase 1 — Select lawful data and intended use

- **Objectives:** establish whether proprietary commercial pretraining is the intended use; identify jurisdictions and data classes; build the smallest defensible source set.
- **Tasks:** complete G-01 and G-16; keep unclear, non-commercial, share-alike, private, or sensitive sources excluded unless specifically cleared.
- **Dependencies:** none.
- **Deliverables:** source register with evidence, documented legal/privacy review, defined permitted-use matrix.
- **Definition of done:** every candidate has source-level provenance and explicit rights/use disposition; no unresolved source is treated as approved.

### Phase 2 — Approve documents and implement the privacy lifecycle

- **Objectives:** turn candidate source metadata into purpose-specific and privacy-safe training material.
- **Tasks:** complete G-02 and G-03; enforce document-level three-authority approvals for foundation-model pretraining; implement retention/deletion propagation and quarantine handling.
- **Dependencies:** Phase 1.
- **Deliverables:** live registry with exact document decisions and a tested deletion/retention procedure.
- **Definition of done:** independently verified document set is eligible for the intended purpose, with no unresolved privacy or rights issue.

### Phase 3 — Produce a reproducible corpus release

- **Objectives:** prepare auditable and representative text without turning candidate files into training data by assumption.
- **Tasks:** complete G-04; run extraction, quality review, de-duplication, PII/sensitive-content handling, language/category analysis, and group-aware train/validation/test assignment.
- **Dependencies:** Phase 2.
- **Deliverables:** signed/versioned prepared dataset, checksums, quality and exclusion reports, provenance manifest, split release.
- **Definition of done:** a second operator reproduces and verifies the release; test data remains protected and disjoint.

### Phase 4 — Train and release a tokenizer

- **Objectives:** select a tokenizer based on the actual approved corpus and target language mix.
- **Tasks:** complete G-05; compare appropriate vocabularies/algorithms, assess ordinary and mental-health terminology, multilingual coverage, sequence efficiency, and special-token behavior.
- **Dependencies:** Phase 3.
- **Deliverables:** reproducible tokenizer artifact with checksums, configuration, evaluation report, and immutable version.
- **Definition of done:** model embedding vocabulary, tokenizer metadata, and training/evaluation pipeline agree exactly.

### Phase 5 — Choose a feasible model and secure compute

- **Objectives:** replace unverified size assumptions with a measured pilot configuration.
- **Tasks:** complete G-06 and G-07; choose target hardware, context length, precision, batch/accumulation, memory headroom, storage, key provisioning, and checkpoint recovery.
- **Dependencies:** Phase 4 for final vocabulary sizing.
- **Deliverables:** hardware/compute plan, benchmark results, protected signing-key configuration, recovery runbook and test evidence.
- **Definition of done:** forward/backward/update and checkpoint recovery fit and pass on target hardware with measured operational margin.

### Phase 6 — Execute controlled training and prove reproducibility

- **Objectives:** establish that the real data-to-checkpoint chain works before expanding scale.
- **Tasks:** complete G-08 and G-13; run a bounded, approved pilot with pinned data, tokenizer, code, configuration, seed and environment.
- **Dependencies:** Phases 1–5.
- **Deliverables:** experiment record, training curves, verified checkpoint, resume test, lineage and reproducibility report.
- **Definition of done:** controlled repeat runs meet predeclared tolerances; no unresolved data, privacy, integrity, or compute issue.

### Phase 7 — Establish independent safety and model evaluation

- **Objectives:** assess model behavior rather than infer it from language-model loss or code existence.
- **Tasks:** complete G-10 and G-11; create/approve evaluation datasets, preregister thresholds, run blinded evaluations, resolve adjudications, and make required coverage a gate.
- **Dependencies:** a trained checkpoint from Phase 6 and separate evaluation-only approvals.
- **Deliverables:** real per-domain and per-stratum results, expert review, adjudication records, limitations and mitigation plan.
- **Definition of done:** no critical safety blocker, all required coverage and thresholds met, and an accountable independent committee records its decision. This still does not by itself establish clinical certification.

### Phase 8 — Scale and deploy only after gates pass

- **Objectives:** scale pretraining and prepare downstream platform deployment.
- **Tasks:** complete G-09, G-12, G-14, and G-15 as applicable; add distributed training, full CI, production infrastructure, observability, and runtime safety.
- **Dependencies:** Phases 1–7 for scale-up; separate release and deployment review for product use.
- **Deliverables:** scaled training platform, operational deployment, monitored safety controls, backup/restore and incident procedures.
- **Definition of done:** representative scale test, security/reliability exercises, independent evaluation, and accountable release approval all pass.

## 19. Pretraining readiness gate

| Readiness tier | Required evidence | Current result |
|---|---|---|
| **Small controlled training experiment** | A deliberately small configuration; approved, non-sensitive or synthetic inputs appropriate to the experiment; signing key provisioned; successful forward/backward/update; checkpoint save/restore; recorded environment and outputs. A synthetic mechanics test must not be presented as PAMHA training. | **Not demonstrated.** The code and test coverage make a mechanics-only smoke experiment plausible, but the signing key and a successful runtime experiment were not verified. No training-eligible local corpus is evidenced. |
| **Pilot pretraining run** | Approved and processed train corpus; separate tokenizer/pretraining approvals; verified tokenizer; target-hardware memory/throughput benchmark; key/checkpoint recovery; deterministic lineage; held-out evaluation plan; real end-to-end run. | **Not ready.** Data, tokenizer, hardware, key, and run evidence are missing. |
| **Full-scale foundation-model pretraining** | Pilot success; adequate rights-cleared data volume and quality; demonstrated distributed compute and scaling; reliable checkpoint recovery; reproducibility; independent evaluation and safety controls; operational data/privacy/security controls. | **Not ready.** Most scale and empirical evidence does not exist. |

### Minimum gate before claiming PAMHA pretraining readiness

Do not make a readiness claim until all of these are demonstrated:

1. The actual training corpus is versioned, accessible, provenance-complete, rights-verified, privacy-reviewed, and has current purpose-specific approvals for every included document.
2. The tokenizer is reproducibly trained from that approved release and validated for the intended languages/domain; its vocabulary matches the model configuration.
3. The selected model configuration runs on target hardware with measured memory, throughput, stability, and storage headroom.
4. A training run completes from random initialization, creates verifiable checkpoints, resumes after interruption, and can be reproduced within declared tolerances.
5. Training, validation, and test splits are demonstrably disjoint and test material is protected from fitting/model selection.
6. Data, code, environment, configuration, tokenizer, RNG/seed, checkpoint, and evaluation are linked by immutable manifests.
7. Independent evaluation is rights-cleared and includes actual model outputs, mental-health experts, safety hard stops, subgroup/language coverage, and documented adjudication.
8. Privacy, security, retention/deletion, key management, and incident responsibilities are operational, not merely represented in schemas or documentation.

## 20. Final technical verdict

### 1. What exactly have we built?

A tested software foundation for a from-scratch causal Transformer and single-device training system; tokenizer tooling; a substantial source/document registry and corpus-preparation workflow; language-model evaluation; an initial mental-health expert-review intake; and reference APIs/inference/platform components. We have not demonstrated the resulting trained model or its mental-health understanding.

### 2. What remains to be built?

An actually cleared and prepared corpus, approved tokenizer release, empirically validated model/compute configuration, successful and reproducible training runs, scalable training infrastructure, and a real independently reviewed mental-health evaluation programme.

### 3. What must be hardened?

Source and document-level rights assurance; sensitive-data handling and deletion propagation; signing-key operations; checkpoint recovery; compute fit and scale; CI coverage; independent reviewer verification and adjudication; production storage, TLS, observability and alerting; and runtime mental-health safety before deployment.

### 4. What is the objectively assessed completion percentage?

**48.2% implementation completion** under the explicit weighted rubric in section 15. This is a reproducible engineering estimate, not a universal objective constant.

### 5. What is the objectively assessed pretraining readiness percentage?

**16.75%, rounded to 17%**, under the evidence-based readiness rubric in section 16. It is low principally because training-eligible data, a validated tokenizer, target-hardware evidence, and real training/evaluation results are absent.

### 6. What are the five biggest blockers?

1. No verified, rights-cleared, privacy-reviewed corpus with document-level approvals for foundation-model pretraining.
2. No final tokenizer trained and evaluated on that approved corpus.
3. No measured model/hardware configuration or successful end-to-end pretraining run.
4. No production secret-manager provisioning or target-storage/process-kill recovery has been operationally demonstrated; synthetic key validation and recovery paths are covered by tests.
5. No real mental-health benchmark result or independent review of a trained model.

### 7. What is the shortest technically responsible path to pretraining?

Choose a small legally clear source set; complete external rights/privacy review and exact-document approvals; prepare and independently verify a small corpus release; train and evaluate a matching tokenizer; pick a model size that fits measured hardware; provision the signing key; then execute a small, reproducible training run with tested checkpoint recovery. Only after that chain passes should the project pursue a pilot scale-up.

### 8. What must be demonstrated before confidently saying PAMHA is ready?

Every item in the section 19 minimum gate must pass on real, authorized inputs and target infrastructure. Passing tests or compiling the code is necessary but not sufficient.

### Final decision

**PAMHA is an early but substantive model-development codebase, not a pretraining-ready foundation-model programme.** The shortest responsible next milestone is not “train at scale”; it is a reproducible, legally approved, small-corpus/tokenizer/hardware pilot with a verified checkpoint and complete lineage. No real model performance, clinical safety, legal clearance, or pretraining readiness is claimed by this audit.
