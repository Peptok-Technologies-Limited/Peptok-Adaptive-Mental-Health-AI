# PAMHA Security and Governance Architecture

## Governance spans all six layers

```mermaid
flowchart TB
    subgraph G["Cross-layer governance"]
        rights["Dataset rights, purpose and authority"]
        privacy["Privacy, minimisation and retention"]
        safety["Safety policy and human review"]
        provenance["Data/model provenance and integrity"]
        access["Identity, tenant isolation and least privilege"]
        eval["Independent evaluation and release decisions"]
    end
    subgraph L1["Layer 1 — Foundation Model"]
        model["Architecture, base training and model lineage"]
    end
    subgraph L2["Layer 2 — Mental-health Specialisation"]
        specialist["Approved mixed-data foundation and DAPT"]
    end
    subgraph L3["Layer 3 — Post-training and Alignment"]
        alignment["SFT, preference and behavior training"]
    end
    subgraph L4["Layer 4 — Safety and Evaluation"]
        evaluation["Independent evaluation and release gates"]
        domain_eval["Domain, safety and expert evidence"]
    end
    subgraph L5["Layer 5 — Data and Knowledge Infrastructure"]
        corpus["Registered datasets and knowledge sources"]
        specialist_data["Purpose-specific corpus releases"]
    end
    subgraph L6["Layer 6 — Research and Compute Infrastructure"]
        train["Reproducible compute, runs and checkpoints"]
        serve["Registry, runtime and integration infrastructure"]
    end
    rights --> corpus
    privacy --> corpus
    corpus --> specialist_data
    specialist_data --> model
    specialist_data --> specialist
    provenance --> train
    train --> model
    model --> specialist
    specialist --> alignment
    alignment --> domain_eval
    eval --> evaluation
    safety --> domain_eval
    evaluation --> domain_eval
    domain_eval --> serve
    access --> serve
    privacy --> serve
    provenance --> serve
```

The figure is a governance target: some boxes are controls or responsibilities,
not implementations already present in all layers.

## Evidence in the current repository

| Concern | Status | Source evidence | What it establishes / does not establish |
| --- | --- | --- | --- |
| Dataset source and purpose approvals | Implemented | [`src/pamha_core/data/registry/`](../../src/pamha_core/data/registry/), [`src/pamha_core/data/preparation/`](../../src/pamha_core/data/preparation/), [`docs/data-governance/three-authority-dataset-approval.md`](../data-governance/three-authority-dataset-approval.md) | Approval records gate preparation and training. They do not independently establish legal rights or replace accountable human decisions. |
| Data quality and privacy screening | Partially implemented | [`src/pamha_core/data/cleaning.py`](../../src/pamha_core/data/cleaning.py), [`src/pamha_core/data/privacy.py`](../../src/pamha_core/data/privacy.py) | Provides configured screens and validation; pattern-based checks cannot guarantee absence of personal or sensitive data. |
| Dataset and checkpoint integrity | Implemented | [`src/pamha_core/data/preparation/`](../../src/pamha_core/data/preparation/), [`src/pamha_core/training/checkpoint/`](../../src/pamha_core/training/checkpoint/) | Signed manifests/checkpoint sidecars and hashes support integrity checks when keys are correctly managed. They do not attest to model quality or secure key custody. |
| API tenant authorization | Partially implemented | [`src/pamha_core/integration.py`](../../src/pamha_core/integration.py), [`src/pamha_core/api_security.py`](../../src/pamha_core/api_security.py), [`src/pamha_core/inference/security.py`](../../src/pamha_core/inference/security.py) | Code provides request/auth boundaries. Production identity-provider integration, key lifecycle, network controls, and tenant data isolation must be supplied and verified by deployments. |
| Local knowledge rights and retrieval permissions | Experimental | [`src/pamha_core/knowledge/repository.py`](../../src/pamha_core/knowledge/repository.py), [`src/pamha_core/knowledge/rag.py`](../../src/pamha_core/knowledge/rag.py) | Local repository records source/retrieval permissions and checks a configured safety interface. It is not a production safety service or populated clinical knowledge system. |
| Safety model, escalation service, safety alignment | Planned | No standalone `pamha_core.safety` package; only the injected RAG `SafetyGate` contract exists. | Do not treat generated outputs, retrieval filters, or API security as mental-health safety alignment. |
| Clinical and domain evaluation | Planned / unverified | [`src/pamha_core/evaluation/`](../../src/pamha_core/evaluation/) and [`src/pamha_core/inference/security_evaluation.py`](../../src/pamha_core/inference/security_evaluation.py) | Code provides local evaluation surfaces. Independent clinical validation, broad subgroup evidence, and production monitoring are not established by their existence. |
| Production operational controls | Unverified | [`Dockerfile`](../../Dockerfile), [`compose.yaml`](../../compose.yaml), deployment configuration | Local hardened-container examples are not evidence of a reviewed production environment, operational resilience, incident response, or managed secrets. |

## Security boundaries by layer

1. **Foundation Model:** protect model architecture/configuration, base
   checkpoints, lineage, tokenizer artifacts, and training state.
2. **Mental-health Specialisation:** use separately approved and versioned
   domain sources; preserve parent-checkpoint lineage and prevent data leakage
   across foundation, DAPT, and evaluation stages.
3. **Post-training and Alignment:** govern instruction, conversation,
   preference, and safety-training examples by purpose; require expert review
   and preserve parent-model/data provenance.
4. **Safety and Evaluation:** keep final tests and red-team sets access
   controlled and independent; record evaluator version, expert decisions,
   failures, and explicit release/no-go outcomes.
5. **Data and Knowledge Infrastructure:** enforce source-level rights,
   purpose, privacy, retention, sensitive-data restrictions, provenance,
   exclusion records, and review decisions. Clinical records and private
   conversations are not ordinary training material.
6. **Research and Compute Infrastructure:** protect datasets/checkpoints,
   signing keys, GPU credentials, run logs, registry and runtime access. Keep
   tenant identity and least privilege at serving boundaries; avoid logging
   sensitive payloads.

Security and governance controls do not collapse into one "mental-health app"
layer. A product API cannot substitute for governed model training, and a
trained model cannot substitute for platform authorization or safety policy.
