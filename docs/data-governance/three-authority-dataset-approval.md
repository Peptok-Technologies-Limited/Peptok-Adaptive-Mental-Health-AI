# Three-authority dataset approval governance

## Authority

PAMHA dataset approval is an internal company governance responsibility
exercised separately by:

1. The Data Compliance Officer, for provenance, ownership, licence and
   permissions, privacy/data protection, and restrictions by activity.
2. The Approved Mental Health Professional, for clinical relevance, accuracy,
   safety, quality, and required annotation, filtering, or exclusion.
3. The Chief Executive Officer (CEO), for strategic suitability, acquisition
   and development authorization, and the final executive decision.

Copilot and other software may assist with implementation or assessment
materials, but have no approval or rejection authority. The authority CLI
requires a Cognito access token and derives identity from its verified issuer
and subject claims; it checks the tenant, mapped authority role, and recent
MFA before recording a decision. Each of the three roles must use a distinct
authenticated subject. Restrict registry access to authorized operators and
retain the original decision records.

These are internal decisions only. They do not create licences, grant
third-party rights, satisfy contract terms, override applicable law, or amount
to legal clearance. Where an actual restriction applies, record it as
`RESTRICTED_BY_LAW_OR_LICENCE` for the affected use and present available
options to the responsible officers. A missing licence attachment or
unresolved assessment is not proof that use is prohibited and does not by
itself reject a dataset. An external legal opinion is not mandatory for every
dataset.

## Use-specific workflow

Record one decision for a source, an exact set of registered documents, one
purpose, and one authority. Supported purposes are `internal_research`,
`tokenizer_fitting`, `foundation_model_pretraining`,
`domain_adaptive_pretraining`, `supervised_finetuning`,
`preference_alignment`, `model_evaluation`, and `commercial_deployment`;
approval of one does not authorize another. `model_evaluation` is reserved for
`evaluation_only` datasets and uses the distinct `APPROVED_FOR_EVALUATION`
decision. It does not permit training, tokenizer fitting, or deployment.
Internal research is limited to human review and analysis and does not
authorize model or tokenizer training; its decisions must be conditional and
state the human-only scope explicitly.

Each decision records the officer role, verified issuer/subject identity, date,
decision, rationale, conditions, optional evidence references, document IDs
and the registered SHA-256 for each document, current licence/source-quality
review IDs, dataset class, and optional expiry. A conditional approval must
identify its conditions. Evidence references are helpful but not mandatory,
and the workflow does not require an uploaded licence document, external legal
opinion, or fabricated clearance.

## Dataset roles and quality review

The source `dataset_class` is distinct from its topical `category` and does
not itself approve a use. Classes map conservatively to model-training
purposes:

| Dataset class | Permitted purpose for consideration |
|---|---|
| `general_language_pretraining` | `tokenizer_fitting`, `foundation_model_pretraining`, `domain_adaptive_pretraining` |
| `psychology_academic_research`, `mental_health_education`, `clinical_guidance_reference` | `tokenizer_fitting`, `foundation_model_pretraining`, `domain_adaptive_pretraining`, with approved health-content review |
| `governed_conversational_data`, `synthetic_training_examples` | `supervised_finetuning` only |
| `human_reviewed_instruction` | `supervised_finetuning`, `preference_alignment` |
| `synthetic_tokenizer_corpus` | `tokenizer_fitting` only, with the provenance and quality gates in the [synthetic tokenizer corpus policy](synthetic-tokenizer-corpus.md) |
| `evaluation_only` | `model_evaluation` only; no training purpose |
| `unclassified` | No model-training or evaluation purpose |

These are eligibility limits, not approvals; every purpose still requires
current decisions from all three authorities. For an evaluation set, the
three decisions must explicitly authorize `model_evaluation`, and the
approval snapshot must still be current when evaluation review is submitted.
In particular, tokenizer
approval does not authorize foundation pretraining, DAPT, SFT, or preference
alignment. Preference datasets must contain human-reviewed preference labels.
Internal research remains human-only and does not authorize model or tokenizer
training.

A source-quality assessment is also required before model-training approval.
It records 0–5 scores for provenance, content quality, representativeness,
contamination, and safety, plus reviewer, date, rationale, and optional
evidence references. The 0–100 aggregate is an auditable evidence aid, not a
legal, privacy, safety, or clinical clearance and not a substitute for
authority decisions. Assessments are historical; a new assessment invalidates
decisions bound to the prior review. Dataset-class and quality-review changes
are captured in approval snapshots and prepared-release identity.

The preparation pipeline records each document/item outcome (accepted,
quarantined, rejected, duplicate, or failed) with a reason and content hashes,
without putting excluded text in the disposition ledger. Signed prepared
manifests bind that ledger to a processing run, and verification checks it
against the registry. See [corpus preparation operations](../corpus-preparation.md)
for registration and CLI details. Clinical records, private conversations,
and sensitive personal narratives require specific lawful authority, privacy
safeguards, and approval; they must never be treated as ordinary training
material.

The current status is derived from the latest unexpired decisions for each
authority, document, and purpose:

| Status | Meaning |
|---|---|
| `PENDING_COMPLIANCE_REVIEW` | No current Data Compliance Officer decision |
| `PENDING_CLINICAL_REVIEW` | Compliance decision exists; no current Approved Mental Health Professional decision |
| `PENDING_CEO_APPROVAL` | Compliance and clinical decisions exist; no current CEO decision |
| `APPROVED_FOR_TRAINING` | All three authorities approved this specific purpose |
| `APPROVED_WITH_CONDITIONS` | All three authorities approved this purpose with conditions, or training is scoped by a recorded commercial-use restriction |
| `DEFERRED` | An authority deferred its decision |
| `REJECTED` | An authority rejected this purpose |
| `RESTRICTED_BY_LAW_OR_LICENCE` | An authority recorded a restriction, or source metadata records an explicit prohibition |

The three approvals must all be present for a training use. Re-recording an
authority decision appends a new history entry and supersedes only that
authority's current decision for the selected documents and purpose. Pending,
deferred, rejected, and restricted records are never silently promoted.

Before any record can enter a prepared corpus, its approved document review
must also contain a structured `governance_assessment` documenting provenance,
licence/use review, privacy review, de-identification assessment, poisoning
review, and restricted access. Preparation then runs privacy and poisoning
screens and records integrity/version metadata. The assessment is a human
review record, not a software guarantee that an anonymisation method is
effective or that heuristic screening finds every threat.

An explicit `false` commercial-training permission is recorded as a scope
restriction: it does not automatically veto a specifically approved
non-commercial tokenizer, pretraining, or fine-tuning activity, and any such
approval is reported as conditional. It does restrict
`commercial_deployment`; a training approval never authorizes that purpose.
An explicit `false` AI-training permission blocks model/tokenizer training;
it does not by itself decide whether human-only internal research is
permitted. The Data Compliance Officer must assess the actual terms and define
any allowed scope; these distinctions do not override a broader restriction
in a licence, contract, or law. Unknown permission, an absent licence
document, or a missing jurisdictional note is presented for assessment and is
not silently treated as `false`. Privacy screening, provenance checks,
checksum verification, extraction integrity, and purpose-specific safety
controls remain in force.

## Recording decisions

Register the source and documents using `prepare_corpus.py init`,
`register-source`, and `register-document`. If terms are unknown, omit
`license_name`/`license_version` or record them as `"unknown"`; permission
fields may be `null`. Preserve what is known and make outstanding questions
visible to the officer rather than inventing answers.

Create `document-ids.json` containing only the exact registered document IDs.
Record each officer's decision separately, using a distinct short-lived access
token issued to that authority:

```powershell
python prepare_corpus.py record-authority-decision `
  --registry data/private/registry.sqlite --tenant-id local `
  --source-id SOURCE_ID --document-ids-json data/private/document-ids.json `
  --purpose tokenizer_fitting `
  --authority-role "Data Compliance Officer" `
  --decision APPROVED_WITH_CONDITIONS `
  --identity-token-file data/private/compliance-officer.access-token `
  --decided-at YYYY-MM-DD `
  --rationale "Assessment and remaining considerations." `
  --conditions-json data/private/conditions.json
```

Use the corresponding role values `Approved Mental Health Professional` and
`Chief Executive Officer` and each officer's own token file for their separate
records. The token must be a signed Cognito access token with the configured
tenant and role claims, valid lifetime, and recent MFA. `conditions.json` is a
JSON array of clear conditions; omit it for unconditional decisions. Optional
evidence references can be passed as a JSON string array using
`--evidence-references-json`. A SHA-256 checksum or external legal opinion is
not a mandatory prerequisite for recording an internal decision. Keep token
files in access-controlled temporary storage and remove them after use.

Inspect the latest status and full append-only history with:

```powershell
python prepare_corpus.py show-approval-status `
  --registry data/private/registry.sqlite --tenant-id local `
  --document-id DOCUMENT_ID --purpose tokenizer_fitting

python prepare_corpus.py show-authority-decisions `
  --registry data/private/registry.sqlite --tenant-id local `
  --source-id SOURCE_ID --document-id DOCUMENT_ID --purpose tokenizer_fitting
```

Corpus preparation and tokenizer experiments use the `tokenizer_fitting`
status. Foundation model training separately requires
`foundation_model_pretraining` approvals for every accepted source document;
specialized-data loading uses `supervised_finetuning`. Each activity requires
all three approvals for that exact purpose. Training records and rechecks its
own approval snapshot, so tokenizer-fitting approval does not authorize
foundation pretraining. Historical document reviews and earlier management
decisions remain in their original tables and do not satisfy the new workflow.
Existing pending records remain pending until the three officers make and
record their own decisions. Legacy evidence references remain historical:
missing attachment files neither authorize a use nor block a new authority
assessment.

## Training release integrity and access

Prepared dataset manifests use schema v10 and require an HMAC-SHA256 signature.
Set `PAMHA_DATASET_MANIFEST_KEY` to a URL-safe base64 key of at least 32 bytes
and `PAMHA_DATASET_MANIFEST_KEY_ID` to its non-empty identifier from an
external secret manager for both preparation and every later verification.
Keep this key outside the repository, registry, dataset, and logs, and restrict
it to authorized data stewards and training jobs. The signature authenticates
the manifest and its recorded file hashes; training recomputes file hashes
before consuming the train/validation records. The training run manifest binds
the dataset version, manifest digest, signature, approval snapshot, config,
tokenizer, code revision, software, hardware, and seed.

The CLI authenticates authority decisions but does not manage Cognito account
lifecycle or set a universal filesystem ACL. Enforce least-privilege access on
the registry, raw corpus, prepared releases, and signing key in the
deployment/storage layer, and record that access-control review in each
document's governance assessment. A hash or signature does not substitute for
backups, immutable storage, or protecting the signing key. Older unsigned
prepared releases must be regenerated before training. Decisions made before
document hashes were added to the authority ledger are treated as stale and
must be re-recorded for the exact registered document content.

The registry API appends authority decisions and does not provide an update
command. SQLite is not a tamper-evident audit store: an operator with direct
write access to the database can alter or remove records. Production operators
must restrict database access and send appropriately minimized decision and
authentication events to access-separated, tamper-evident audit storage. That
external audit service and its retention/alerting policy are deployment
responsibilities, not supplied by this repository.
