# PAMHA corpus source approval worklist

**Status:** Source decision and candidate-acquisition record; no source in this
worklist is yet a PAMHA training-eligible corpus release.
**Scope:** English-only, from-scratch general-language foundation pretraining.
**Decision date:** 2026-11-10.

Use this worklist with the [corpus acquisition governance policy](corpus-acquisition-governance.md).
Keep raw material and approval evidence in restricted storage. Do not commit
signed contracts, participant records, private correspondence, or sensitive
corpus content to this repository. Store only an evidence reference and
checksum in PAMHA's registry after the organization's authorized evidence
repository and reference convention are established.

## Gate status

| Requirement | Current state | Owner / action |
|---|---|---|
| Objective | From-scratch general-language foundation pretraining | Recorded scope decision; not a training authorization |
| Language | English only | Recorded scope decision; tokenize/measure only from a future approved corpus |
| Target age range | 14–68 inclusive | Project scope stated; includes minors aged 14–17, requiring explicit legal/privacy/ethical review and source suitability decisions |
| Jurisdictions | UK, US, EU, plus unspecified “major English-speaking countries” | Legal reviewer to enumerate covered countries/territories and governing requirements |
| Deployment scope | Social, therapist, employee wellbeing, healthcare/wellbeing, research/institution, and API platform types | Must not be treated as approved for each deployment; downstream use-specific risk and validation remain required |
| Legal reviewer | Anebo Amutuhaire nominated | Verify qualification, role, and delegated authority; no decision recorded |
| Privacy reviewer | Not assigned | Assign accountable reviewer |
| Clinical/data steward | Not assigned | Assign qualified reviewer for health-related material and any claims of clinical suitability |
| Evidence repository | Not established | Establish access-controlled storage, retention, versioning, and reference convention |
| Current source approvals | None | All current specialized sources remain pending; see component worklist |
| Eligible-token inventory | None | No source may be counted until documented approvals, bounded acquisition, and reproducible filtering are complete |

**Owner-selected eligibility rule (2026-11-10):** For general-language sources,
do not require case-by-case organizational sign-off when the exact, pinned
source release has an explicit licence that permits AI training and commercial
use, and the licence scope, attribution obligations, provenance, and safety
conditions are evidenced. Public availability by itself is not a licence.
This rule does not waive privacy/content screening, exclusion of sensitive or
unauthorized records, duplicate/group-split checks, or release verification.
The current registry and preparation implementation still require a human
`approved` review record; this policy change has not yet been implemented in
the runtime gate.

**No-go:** Do not fit a tokenizer or train on candidate files. Raw downloads
may be bounded and pinned under Git-ignored `data/raw/candidates/`; normalized
or screened outputs must remain under Git-ignored `data/quarantine/candidates/`
until the runtime eligibility path and corpus release checks are complete.
Existing parser outputs and candidate packages are not training approvals.

## Source and subset worklist

Each row requires a separate disposition. A decision for one file, synthetic
subset, licence, or intended task does not transfer to another.

| ID | Source / subset | First-objective disposition | Required decision before any use |
|---|---|---|---|
| KAG-ARCHIVE | Kaggle Mental Health v1 ZIP | Container only; not a unit of approval or training | Decompose into upstream source components; confirm uploader authority, licences, source lineage, and restrictions for each member |
| KAG-INTENTS | `combined_intents.json` | Not selected for foundation pretraining; pending for any later task | Rights/provenance, label definitions, sensitive/crisis-content review; separate decision for model training vs evaluation |
| KAG-PAIRS-CSV | `conversations_training.csv` | Not selected for foundation pretraining; pending for any later task | Upstream rights, user-content authority/consent, privacy, source lineage, group IDs, duplicate controls, and clinical/safety review |
| KAG-PAIRS-JSON | `conversations_training.json` | Duplicate representation; do not count as a separate source or add its apparent volume | Same source decision as the CSV; document duplicate identity and prevent double counting |
| KAG-DIALOGUES | `dialogues_training.csv` | Not selected for foundation pretraining; pending for any later task | Upstream rights/provenance, authoritative numeric label codebooks, privacy, and task-specific clinical/safety review |
| KAG-COMPREHENSIVE | `mental_health_comprehensive.csv` | Not selected for foundation pretraining; pending for any later task | Resolve mixed source lineage and field semantics; per-source rights and privacy; define any permitted structured-data task |
| KAG-CONVERSATIONS | `mental_health_conversations.csv` | Not selected for foundation pretraining; pending for any later task | Verify upstream source/rights, privacy, consent, provenance, duplicates, and safety/clinical suitability |
| KAG-REDDIT | `reddit_mental_health_combined.csv` | Excluded from this training objective; do not ingest or use | Earlier inspection found account-identifying metadata and blank post text. Any future reconsideration needs a new, explicit privacy/legal review |
| KAG-SENTIMENT | `sentiment_analysis.csv` | Not selected for foundation pretraining; pending for any later task | Verify upstream rights/provenance, label meanings, privacy, and a distinct task rationale |
| MC-SYNTH | MentalChat16K `Synthetic_Data_10K.csv` | Separate pending subset; not selected for foundation pretraining | Verify dataset rights beyond the card label, generation provenance, privacy, intended use, quality, and clinical/safety suitability before any separate SFT decision |
| MC-INTERVIEW | MentalChat16K `Interview_Data_6K.csv` | Separate pending subset; not selected for foundation pretraining | Require trial/data-controller authority; consent scope; participant privacy and re-identification review; commercial AI-training and derivative/model permissions; retention, withdrawal, and transcript-level grouping |
| PG-EN | Project Gutenberg English titles/editions | Candidate discovery only; not approved or acquired for this review | Review item/edition status in each target jurisdiction; public-domain basis; source terms and trademark separation; exclude unclear or non-public-domain items |
| WIKI-EN | English Wikipedia text | Hold; not approved or acquired | Qualified counsel to decide CC BY-SA/GFDL share-alike, attribution, distribution, and commercial model implications |
| PMC-OA | Individually licensed PMC articles | Candidate for a bounded scientific-text subset, not sufficient as the general corpus | Per-article licence and third-party rights; privacy; permitted commercial text/data mining; authorized PMC retrieval; exclude unclear items |
| CV-EN | Exact English Mozilla Common Voice release, text only | Hold; not approved or acquired | Obtain release-specific terms, sentence provenance, contributor consent and use scope; exclude audio and speaker metadata unless separately approved |
| HF-FLEURS | Google FLEURS, pinned revision `70bb2e84b976b7e960aa89f1c648e09c59f894dd`; English `train.tsv` only | A bounded text-only candidate was downloaded to Git-ignored `data/raw/candidates/google-fleurs/70bb2e84b976b7e960aa89f1c648e09c59f894dd/`. The official card declares CC BY 4.0. The supplied `fleurs.py` is absent from the current revision. PAMHA's text screens retained 1,293 unique English records (~28,884 whitespace-delimited words) from 2,518 rows; 916 exact duplicate rows, 293 short records, 14 telephone-pattern hits, and 4 non-English records were excluded. The candidate is in `data/quarantine/candidates/google-fleurs/<revision>/`, with hashes and reason-coded exclusions, and is explicitly not training-eligible. BPE, Unigram, and WordPiece exploratory experiments were subsequently trained at requested vocabulary sizes 512, 1,024, and 2,048; results are in `tokenizer_experiments_exploratory/experiment_report.json`. All use the same candidate texts for training and evaluation, have no approved PAMHA split, and are not production handoff artifacts. This ASR transcript subset is far too small and narrow for general-language foundation pretraining. | Do not promote to a training release or select a production tokenizer from these measurements. If retained as a future auxiliary source, verify the dataset-card licence scope and attribution, review screening false positives, retain the text-only field selection, and include it only in a substantially larger corpus after cross-source duplicate/group-split checks. Never acquire its audio for this objective. |
| HF-ARXIV-NLP | `lysandre/arxiv-nlp` at Hugging Face revision `c7a2e68263d13db10671379c23cf2a8ea0e12789` | Excluded from from-scratch pretraining: this is a fine-tuned GPT-2 checkpoint, not a corpus. Its README says it was fine-tuned on approximately 80 MB of parsed arXiv computational-linguistics papers. The repository metadata and README do not declare a licence for the checkpoint or underlying paper text. `config.json` alone is not training data; do not download or use its pretrained weights. | No use for this objective. Any future consideration of the underlying papers requires a separately identified, lawfully acquired text corpus and article-level rights review; the model repository does not establish those rights. |

`Not selected` means no approval for this first objective; it is not an
affirmative legal finding that the material is unusable for all purposes.
`Excluded` applies only to the current objective and must remain excluded
unless an authorized, documented decision changes the disposition.

## Required checks for each source/subset

Complete and retain evidence for all applicable checks. Mark `unknown` as
pending; do not convert unknown to `true` based on a general licence label,
public availability, dataset-card statement, or parser acceptance.

### A. Identity, provenance, and scope

- [ ] Exact source, publisher, release/version, acquisition date, stable URL,
  source revision, and file hashes recorded.
- [ ] Source owner/rightsholder and uploader authority established.
- [ ] All upstream works, datasets, contributors, collection methods, and
  transformation/model-generation provenance mapped.
- [ ] Member files and subsets are independently identifiable and separable.
- [ ] Intended use is explicitly specified: foundation pretraining, domain
  adaptation, SFT, safety training, or evaluation. Approve each role separately.
- [ ] Languages, age/population representation, geography, and known
  representativeness limits documented.
- [ ] Group identifiers allow split-by-work/document/conversation/participant
  as appropriate; missing grouping is recorded as a limitation.

### B. Legal and contractual review

- [ ] Applicable licence/terms and version preserved in the protected evidence
  repository.
- [ ] Copyright/ownership, database, text/data-mining, privacy/publicity,
  contractual/platform, and third-party rights assessed for each component.
- [ ] Explicit commercial machine-learning permission documented.
- [ ] Explicit AI-training permission documented, including training a model
  intended for commercial products/services.
- [ ] Adaptation, derived data, model weights, outputs, redistribution,
  attribution, and share-alike obligations assessed.
- [ ] Source-specific restrictions, prohibited uses, territory, term, and
  termination/withdrawal conditions documented.
- [ ] Public-domain status, if claimed, verified by jurisdiction and item.
- [ ] Every exclusion and unresolved rights question recorded; ambiguous items
  remain excluded or pending.

### C. Privacy, security, and data-subject rights

- [ ] Personal/sensitive information, special-category data, identifiers,
  pseudonyms, free-text narratives, and linkage risks assessed.
- [ ] Data origin, lawful authority, notice/consent basis, and purpose
  compatibility documented.
- [ ] Minors aged 14–17 explicitly assessed: source collection age, consent or
  other legal basis, guardian/ethics requirements where applicable, and whether
  their records are excluded.
- [ ] Re-identification risk, minimization, access controls, retention,
  deletion, withdrawal, and incident-response requirements approved.
- [ ] Privacy review covers original data and generated/derived candidate
  records; parser screening is not treated as privacy approval.

### D. Clinical, safety, and data stewardship

- [ ] Qualified reviewer assesses relevance and appropriateness for the
  approved objective and target age/geography.
- [ ] Diagnostic, treatment, medication, crisis, self-harm, or other high-risk
  content is identified and dispositioned.
- [ ] Unsafe, inaccurate, stigmatizing, biased, or fabricated content risks
  assessed; synthetic content is explicitly labeled as synthetic.
- [ ] Cultural/linguistic representation and known limitations assessed.
- [ ] Quality rubric, sample design, reviewer agreement, and exclusion
  decisions recorded; no claim of clinical validity from labels or tone.

### E. Technical eligibility (only after approvals)

- [ ] Exact approved source IDs, document IDs, fields, version, and hashes
  match registry evidence.
- [ ] Approved use role and expiry/withdrawal are enforced by preparation and
  training-time verification.
- [ ] Deduplication is measured across sources and against evaluation sets;
  group-level splits are established before token windows.
- [ ] Sensitive-content and privacy screening produces aggregate results and
  reason-coded exclusions, with reviewer disposition where required.
- [ ] Tokenizer/model input uses only approved training records; protected test
  data is not used for fitting or selection.
- [ ] Language and source/category distribution and eligible-token counts are
  measured reproducibly after all exclusions.

## Decision record template

Copy one record per source/subset and intended use. Do not use this blank
template as approval evidence.

```yaml
decision_record_version: 1
decision_id: ""
source_id: ""
subset_id: ""
source_name: ""
release_or_revision: ""
file_or_item_scope: []
intended_use: "" # foundation_pretraining | domain_adaptation | sft | safety | evaluation
objective_and_model: "PAMHA from-scratch English foundation model"
target_age_range: "14-68 inclusive; minors 14-17 require explicit review"
target_jurisdictions: [] # exact countries/territories; do not use "major countries"
language_scope: ["English"]
source_sha256_or_manifest_ref: ""
source_terms_evidence_ref: ""
privacy_evidence_ref: ""
clinical_steward_evidence_ref: ""
legal_decision:
  reviewer_name: ""
  role_and_qualification: ""
  decision: "pending" # approved | approved_with_exclusions | rejected | pending
  reviewed_at: ""
  evidence_ref: ""
  evidence_sha256: ""
  commercial_ml_training_permission: null
  ai_training_permission: null
  attribution_and_model_terms: ""
  restrictions_and_expiry: ""
privacy_decision:
  reviewer_name: ""
  role_and_qualification: ""
  decision: "pending"
  reviewed_at: ""
  evidence_ref: ""
  evidence_sha256: ""
  minors_data_disposition: ""
  retention_withdrawal_controls: ""
clinical_data_steward_decision:
  reviewer_name: ""
  role_and_qualification: ""
  decision: "pending"
  reviewed_at: ""
  evidence_ref: ""
  evidence_sha256: ""
  content_risk_and_quality_disposition: ""
  population_and_cultural_limits: ""
approved_fields: []
excluded_items_or_reasons: []
permitted_processing_and_retrieval: ""
required_attribution: ""
approval_expiry_or_recheck_date: ""
final_disposition: "pending" # approved | approved_with_exclusions | rejected | pending
registry_source_id: ""
registry_document_ids: []
decision_notes: ""
```

Final disposition must not be `approved` unless every required reviewer has
issued an affirmative, source- and use-specific decision, evidence is retained
and checksum-verified, and the registry can represent the exact approved
subset. If the existing registry cannot represent separate subsets without
over-broad permission, keep them pending and extend it through a reviewed
backward-compatible change before recording approval.

## Reviewer decision form

For each reviewer, complete one copy:

```text
Decision ID:
Source / subset / exact release:
Intended use and model:
Exact items, files, fields, and exclusions:
Jurisdictions and age groups reviewed:
Reviewer name / role / qualification:
Decision: APPROVED | APPROVED WITH EXCLUSIONS | REJECTED | PENDING
Reasoned findings and conditions:
Evidence reference (protected repository):
Evidence SHA-256:
Decision date:
Expiry / re-review trigger:
Signature or auditable confirmation reference:
```

## Eligible-token and representation inventory

No values are currently available. Populate only after source approvals,
bounded acquisition, deduplication, and governed preparation. Do not estimate
eligible tokens from raw file sizes, publisher claims, quarantined candidate
counts, or unreviewed parser output.

| Source/subset ID | Approved release | Approved documents/items | Excluded | Exact/near duplicates removed | English tokens train | English tokens validation | English tokens locked test | Other languages | Age/population/geography limits | Manifest/hash |
|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| — | No approved source | 0 | — | — | 0 | 0 | 0 | None measured | Not measured | None |

For every future inventory, report the tokenizer/counting method and version,
normalization, split-before-window method, deduplication scope, source/category
mix, content exclusions, uncertainty/measurement limits, and independent
reviewer. Token volume is a readiness input, not a sufficient quality,
diversity, legality, or safety decision by itself.

## Phase 1 exit checklist

- [ ] Exact population and deployment scope approved, including 14–17 minor
  considerations.
- [ ] Exact target countries/territories enumerated and legal obligations
  reviewed.
- [ ] Legal, privacy, and qualified clinical/data-steward reviewers assigned,
  qualified, and authorized.
- [ ] Protected evidence repository and auditable reference convention
  established.
- [ ] Every proposed source, release, and subset has a separate completed
  decision record for its intended role.
- [ ] At least one sufficiently broad English general-language corpus is
  approved for commercial AI foundation training.
- [ ] Approved corpus is acquired and processed under its permitted
  conditions; all source files are hash-bound and access-controlled.
- [ ] Measured eligible-token inventory and language/source/category
  representation are independently reviewed.
- [ ] Current raw/quarantine candidates remain excluded unless they separately
  pass their own approval gates.

**Current outcome: BLOCKED.** The legal reviewer is nominated but qualification
and authority are unverified; privacy and clinical/data-steward reviewers are
unassigned; the exact jurisdiction list and evidence repository are
unresolved; and no source/subset has approval. No eligible-token inventory
exists.
