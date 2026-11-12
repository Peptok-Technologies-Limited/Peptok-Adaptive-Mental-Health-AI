# PAMHA corpus source approval worklist

**Status:** Historical source decision and candidate-acquisition record. Its
2026-11-10 general-language-only objective was superseded on 2026-11-12 by the
mental-health-aware foundation objective recorded in the
[corpus governance document](corpus-acquisition-governance.md). This record
is not itself an approval or a rejection; current decisions must be recorded
under the [three-authority workflow](data-governance/three-authority-dataset-approval.md).
**Historical scope:** English-only, from-scratch general-language foundation pretraining.
**Decision date:** 2026-11-10; strategic objective superseded 2026-11-12.

Use this worklist with the [corpus acquisition governance policy](corpus-acquisition-governance.md).
Keep sensitive raw material and decision records in access-controlled
storage. Do not commit signed contracts, participant records, private
correspondence, or sensitive corpus content to this repository. Evidence
references are useful when available but are not a prerequisite for recording
an officer's decision.

## Gate status

| Requirement | Current state | Owner / action |
|---|---|---|
| Objective | From-scratch Stage A broad-language pretraining with a measured mental-health share, followed by higher-concentration Stage B DAPT | Strategic direction updated 2026-11-12; not a training authorization |
| Language | English only | Recorded scope decision; tokenize/measure only from a future approved corpus |
| Target age range | 14–68 inclusive | Project scope stated; includes minors aged 14–17, requiring explicit legal/privacy/ethical review and source suitability decisions |
| Jurisdictions | UK, US, EU, plus unspecified “major English-speaking countries” | Data Compliance Officer to identify relevant jurisdictions; seek specialist advice when a specific issue warrants it |
| Deployment scope | Social, therapist, employee wellbeing, healthcare/wellbeing, research/institution, and API platform types | Must not be treated as approved for each deployment; downstream use-specific risk and validation remain required |
| Data Compliance Officer | Internal authority | Assess provenance, ownership, licence/permission scope, privacy, and restrictions by activity |
| Approved Mental Health Professional | Internal authority | Assess clinical suitability, safety, accuracy, and filtering needs |
| CEO | Internal authority | Make the final executive decision within legal and contractual limits |
| External legal advice | Not a standing prerequisite | Obtain advice when the responsible officers identify a material question requiring specialist interpretation |
| Evidence storage | Existing records retained; no common repository established | Use controlled storage where needed; absence of an attachment is not a rejection reason |
| Current source approvals | No three-authority approvals recorded by this historical worklist | Check the registry for current purpose- and document-specific decisions |
| Eligible-token inventory | None recorded here | Count only after the relevant use-specific workflow and reproducible processing checks are complete |

The earlier owner-selected eligibility rule in this worklist is superseded.
An upstream licence declaration is evidence for the Data Compliance Officer,
not an automatic company approval. Likewise, missing licence paperwork is an
unresolved question, not proof that the dataset is prohibited. Do not
represent internal approval as creating third-party permission or overriding
actual restrictions.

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
| PG-EN | Project Gutenberg English titles/editions | Candidate discovery only; not approved or acquired for this review | Review item/edition status and public-domain basis for relevant jurisdictions; present gaps to the Data Compliance Officer, without treating missing jurisdiction evidence alone as prohibition; separate source trademark/branding from content rights |
| WIKI-EN | English Wikipedia text | Hold; not approved or acquired | Qualified counsel to decide CC BY-SA/GFDL share-alike, attribution, distribution, and commercial model implications |
| PMC-OA | Individually licensed PMC articles | Candidate for a bounded scientific-text subset, not sufficient as the general corpus | Per-article licence and third-party rights; privacy; permitted commercial text/data mining; authorized PMC retrieval; route unclear items to the Data Compliance Officer for a scoped decision |
| CV-EN | Exact English Mozilla Common Voice release, text only | Hold; not approved or acquired | Obtain release-specific terms, sentence provenance, contributor consent and use scope; exclude audio and speaker metadata unless separately approved |
| HF-FLEURS | Google FLEURS, pinned revision `70bb2e84b976b7e960aa89f1c648e09c59f894dd`; English `train.tsv` only | A bounded text-only candidate was downloaded to Git-ignored `data/raw/candidates/google-fleurs/70bb2e84b976b7e960aa89f1c648e09c59f894dd/`. The official card declares CC BY 4.0. The supplied `fleurs.py` is absent from the current revision. PAMHA's text screens retained 1,293 unique English records (~28,884 whitespace-delimited words) from 2,518 rows; 916 exact duplicate rows, 293 short records, 14 telephone-pattern hits, and 4 non-English records were excluded. The candidate is in `data/quarantine/candidates/google-fleurs/<revision>/`, with hashes and reason-coded exclusions, and is explicitly not training-eligible. BPE, Unigram, and WordPiece exploratory experiments were subsequently trained at requested vocabulary sizes 512, 1,024, and 2,048; results are in `tokenizer_experiments_exploratory/experiment_report.json`. All use the same candidate texts for training and evaluation, have no approved PAMHA split, and are not production handoff artifacts. This ASR transcript subset is far too small and narrow for general-language foundation pretraining. | Do not promote to a training release or select a production tokenizer from these measurements. If retained as a future auxiliary source, verify the dataset-card licence scope and attribution, review screening false positives, retain the text-only field selection, and include it only in a substantially larger corpus after cross-source duplicate/group-split checks. Never acquire its audio for this objective. |
| HF-ARXIV-NLP | `lysandre/arxiv-nlp` at Hugging Face revision `c7a2e68263d13db10671379c23cf2a8ea0e12789` | Excluded from from-scratch pretraining: this is a fine-tuned GPT-2 checkpoint, not a corpus. Its README says it was fine-tuned on approximately 80 MB of parsed arXiv computational-linguistics papers. The repository metadata and README do not declare a licence for the checkpoint or underlying paper text. `config.json` alone is not training data; do not download or use its pretrained weights. | No use for this objective. Any future consideration of the underlying papers requires a separately identified, lawfully acquired text corpus and article-level rights review; the model repository does not establish those rights. |

`Not selected` means no approval for this first objective; it is not an
affirmative legal finding that the material is unusable for all purposes.
`Excluded` applies only to the current objective and must remain excluded
unless an authorized, documented decision changes the disposition.

## Required checks for each source/subset

Record findings for applicable checks and make uncertainty visible. Mark
`unknown` as unresolved for the Data Compliance Officer; do not convert it to
`true` based on a general licence label, public availability, dataset-card
statement, or parser acceptance. Unknown is not itself a finding of
prohibition.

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

### B. Compliance and contractual assessment

- [ ] Known applicable licence/terms and version recorded; note missing
  documents without treating their absence as proof of prohibition.
- [ ] The Data Compliance Officer assesses ownership, database,
  text/data-mining, privacy/publicity, contractual/platform, and third-party
  rights for the relevant components.
- [ ] Commercial machine-learning and AI-training permission scopes assessed;
  unresolved scope is presented for a decision, not converted to `false`.
- [ ] Adaptation, derived data, model weights, outputs, redistribution,
  attribution, and share-alike obligations assessed.
- [ ] Source-specific restrictions, prohibited uses, territory, term, and
  termination/withdrawal conditions documented.
- [ ] Public-domain status, if claimed, verified by jurisdiction and item.
- [ ] Actual restrictions and unresolved rights questions recorded, with
  available options presented to the Data Compliance Officer; exclusion is
  use-specific and based on an actual restriction or recorded decision.

### C. Privacy, security, and data-subject rights

- [ ] Personal/sensitive information, special-category data, identifiers,
  pseudonyms, free-text narratives, and linkage risks assessed.
- [ ] Data origin, lawful authority, notice/consent basis, and purpose
  compatibility documented.
- [ ] Minors aged 14–17 explicitly assessed: source collection age, consent or
  other legal basis, guardian/ethics requirements where applicable, and whether
  their records are excluded.
- [ ] Re-identification risk, minimization, access controls, retention,
  deletion, withdrawal, and incident-response considerations assessed by the
  Data Compliance Officer.
- [ ] Privacy review covers original data and generated/derived candidate
  records; parser screening is not treated as privacy approval.

### D. Clinical, safety, and data stewardship

- [ ] The Approved Mental Health Professional assesses relevance and
  appropriateness for the proposed objective and target age/geography.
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

The SQLite registry is the append-only record for each officer decision. Use
one exact document set and one purpose per decision; optional evidence
references may support the rationale but are not mandatory attachments.

```yaml
source_id: ""
document_ids: []
purpose: "" # internal_research | tokenizer_fitting | foundation_model_pretraining | supervised_finetuning
authority_role: "" # Data Compliance Officer | Approved Mental Health Professional | Chief Executive Officer
identity: ""
decision: "" # APPROVED_FOR_TRAINING | APPROVED_WITH_CONDITIONS | DEFERRED | REJECTED | RESTRICTED_BY_LAW_OR_LICENCE
decided_at: ""
rationale: ""
conditions: []
evidence_references: []
expires_at: null
```

Each of the three authorities records a separate decision for the same
document set and purpose. A conditional approval must name its permitted
scope; approval for one purpose does not transfer to another. The derived
status remains pending until all three current decisions are present. Actual
third-party or legal restrictions must be recorded and respected; missing
paperwork alone is not proof of prohibition. The registry does not
authenticate the supplied identity, so access must be limited to authorized
operators.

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
  assessed by the Data Compliance Officer, with specialist advice sought
  only if a material question requires it.
- [ ] Data Compliance Officer, Approved Mental Health Professional, and CEO
  identities are authorized to record decisions.
- [ ] Every proposed source, release, and subset has three separate current
  decisions for its exact intended use and document set.
- [ ] At least one sufficiently broad English general-language corpus is
  approved for the exact planned foundation-training use.
- [ ] Approved corpus is acquired and processed under its permitted
  conditions; all source files are hash-bound and access-controlled.
- [ ] Measured eligible-token inventory and language/source/category
  representation are independently reviewed.
- [ ] Current raw/quarantine candidates remain excluded unless they separately
  pass their own approval gates.

**Historical outcome (2026-11-10):** This worklist did not record any
three-authority source approvals or eligible-token inventory. It is not a
current decision record; check the registry for later decisions before use.
