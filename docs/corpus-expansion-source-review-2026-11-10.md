# Corpus expansion: source and acquisition review

**Review date:** 2026-11-10  
**Disposition:** Planning and documentation acquisition only. No new dataset
payloads were downloaded, no existing candidate was re-downloaded, no
source/document approval was changed, and no document is approved for training
by this review. This is a technical and licensing-evidence summary, not legal
advice.

On 2026-11-10, the user self-identified as PAMHA's CEO and attested to internal
management approval of all listed source candidates for **tokenizer fitting
only**. This organizational authorization is recorded in the machine-readable
plan. The user's identity and delegated authority were not independently
authenticated. The attestation does not grant third-party rights, prove
contributor authority or participant consent, clear privacy/clinical issues,
or satisfy the source/document evidence gates. Accordingly, legal, privacy,
clinical, and technical review statuses remain unchanged, all candidate
`training_eligible` values remain false, and no candidate may enter tokenizer
fitting until its applicable gates are met. It is not approval for foundation
pretraining or SFT.

The machine-readable, planning-only register is
[`corpus-expansion-acquisition-plan.json`](../configs/corpus-expansion-acquisition-plan.json).
It records independent legal, privacy, clinical, and technical review statuses,
pinned upstream revisions, evidence hashes, and the next-step constraints for
each source. It is not a source-registration or approval record.

## Repository and acquisition infrastructure audit

The worktree was clean at `e91cdde3afa627f5611e33cc8ba2fd36fc1380f9` on
`feature/pamha-knowledge-system` before this review.

- [`src/pamha_core/data/acquisition.py`](../src/pamha_core/data/acquisition.py)
  has an atomic acquisition manifest, SHA-256 verification, resumable bounded
  downloads, source-specific size limits, PMC OAI and PubMed search controls,
  explicit PMC article filtering, MeSH and MedlinePlus candidate acquisition,
  and reasoned failures. Its source policy and command choices are
  hard-coded. Hugging Face dataset repository acquisition is not implemented.
- The existing acquisition manifest has one MedlinePlus source archive
  (2026-11-10; SHA-256
  `a29b98cd647927fe5307c613f7436c702b91e69b53839aeb2f604a11a2d77266`)
  and five PMC article packages. It does not show a new acquisition for any
  of the five Hugging Face sources. The existing PMC record's generic `CC BY`
  manifest field does not retain the precise license version; the separate
  article review does. Preserve that per-article evidence and do not overwrite
  the old manifest.
- The local MeSH 2026 candidate is separately checksum-verified: 16,812,612
  bytes, SHA-256
  `ccd4d0d33bebfd4c836a59e7dd0c635b1d4e20c4f5a6abc55e2eb0ba4c8716dd`;
  extraction yielded 267,012 unique terms. Neither archive nor terms were
  downloaded again.
- The 1,015 MedlinePlus summary candidates and five PMC articles are already
  represented in local reports and manifests. The PMC set comprises
  PMC5756279, PMC4396192, PMC4422873, PMC3968440, and PMC5243875. Their
  independent technical review says four article notices cite CC BY 4.0 and
  PMC3968440 cites CC BY 2.0; all five remain pending rights/privacy review.
- Existing MentalChat16K and Kaggle source material is present in local raw
  and quarantine storage and is already discussed in the rights register and
  training-state reports. No copy of it was downloaded in this review.
- [`src/pamha_core/data/registry.py`](../src/pamha_core/data/registry.py) and
  [`src/pamha_core/data/preparation.py`](../src/pamha_core/data/preparation.py)
  keep source/document approval, evidence references, hashes, expiry,
  processing, and preparation checks separate. [`--all-approved`](../src/pamha_core/data/acquisition.py)
  does not download anything when no source is explicitly approved. The
  training path verifies prepared approval snapshots.
- Generic extraction supports TXT/Markdown, JSON/JSONL, CSV, HTML, PDF, and
  DOCX; Parquet/Hugging Face Hub handling is not implemented in the generic
  corpus extractor. No selected new source was registered in SQLite because
  none has cleared its source-specific rights, privacy, and content gates.
- Existing governance states that candidate acquisition is not training
  approval. All source dispositions below remain `training_eligible: false`;
  the five proposed Hugging Face sources are recorded in a separate
  planning-only register instead of modifying existing review decisions.

## Evidence captured

For reproducibility, public documentation only was fetched from the official
Hugging Face revision URLs and official NLM, MedlinePlus, PMC, Creative
Commons, and Apache sites. The capture contains five pinned Hub metadata
responses, five dataset cards, the repository `LICENSE` files present for
OASST1 and Medical Psychology, and relevant official source/licence pages,
including CC0 1.0 and MIT license references: **24 files / 1,288,369 bytes**.
No dataset Parquet, CSV, JSONL, archive, or
article text was acquired during this review.

The files are in the Git-ignored local directory
`data/tokenizer/source-evidence/2026-11-10-expansion`. Its evidence manifest
SHA-256 is
`94cf8f5b6ec204da36e803b9b6accc5ea0fc31bd5910b8ea19aa905f7c0b9a04`.
The machine-readable plan lists each pinned dataset card/metadata and relevant
licence-document hash. The evidence directory is not committed; preserve it in
controlled project evidence storage alongside this report.

## Source-by-source assessment

### 1. PleIAs Common Corpus

- **Identity/version:** `PleIAs/common_corpus`, pinned Hub revision
  `307910e4c5d040d6f318e6edf2a2b97849155771` (last modified 2026-05-06).
  The card reports about 2.27 trillion tokens, 10,000 dataset files, multiple
  languages, and six collections: OpenCulture, OpenGovernment, OpenSource,
  OpenScience, OpenWeb, and Open Semantic.
- **Rights evidence:** The Hub metadata has no dataset-wide `license` field
  and the pinned repository has no separate `LICENSE` file. Its card claims
  that content is uncopyrighted or freely licensed, may be used commercially,
  and has document-level `license`/provenance metadata. The listed licences
  are heterogeneous; this is not one blanket licence. The card says original
  URLs are available for most records, not all.
- **Commercial/derivative terms:** Potentially usable subsets may exist, but
  no record is rights-cleared here. A record's precise licence, version,
  source, rights holder, territorial/public-domain basis, attribution, and
  derivative constraints must be checked. Do not equate the card's aggregate
  claim with a rights determination for an individual work.
- **Privacy/content:** The card acknowledges biases/toxic content despite
  filtering. The collections include web, code, legal, science, historical
  and cultural material. The English subset and mental-health relevance,
  document-level provenance completeness, privacy risks, and deduplication
  have not been independently measured.
- **Fit/decision:** Promising scale for general English and possibly
  specialist text; not presently a PAMHA-approved corpus. Do not clone the
  multi-terabyte collection. First inspect schemas and a very small
  revision-pinned metadata sample; design a documented record-level review
  before retrieving text. Route missing or ambiguous rights/source metadata
  to the Data Compliance Officer. Its absence is an unresolved assessment,
  not proof that the record is prohibited; decide any permitted scope or
  restriction from the available facts.
- **Status:** Documentation pinned; data not acquired; legal, privacy, topic,
  and payload technical reviews pending.

### 2. OpenAssistant OASST1

- **Identity/version:** `OpenAssistant/oasst1`, pinned revision
  `fdf72ae0827c1cda404aff25b6603abec9e3399b` (2023-05-02). The card
  describes 161,443 human-generated/annotated messages from more than 13,500
  volunteers in 35 languages. The ready export has 88,838 messages; the HF
  Parquet train/validation splits contain 84,437/4,401 rows. The card gives
  71,956 English messages in the full-language distribution.
- **Rights evidence:** Apache-2.0 is declared in the pinned card and a
  repository `LICENSE` file is present. Apache-2.0 grants commercial
  reproduction, modification, and distribution rights subject to its terms
  (including retaining notices and marking modified files). But the card and
  license alone do not prove that the project had authority to license every
  volunteer message or every quoted/third-party passage.
- **Privacy/content:** This is human conversational material, not synthetic.
  The schema includes user IDs, message/tree identifiers, role, language,
  deletion/review indicators, and text. Contributor consent terms, retention/
  deletion scope, personal or sensitive disclosures, health-related content,
  and records quoted from other works need source-level/privacy review. Do
  not use IDs as personal data in PAMHA; preserve only opaque lineage needed
  for tree-group splitting and audit.
- **Fit/decision:** A possible conversational-English candidate, but not a
  mental-health corpus and not approved for general pretraining. If clearance
  is established, select a pinned English-only ready subset, exclude spam,
  deleted, negative-review and sensitive/private content, preserve message
  provenance, and split by complete conversation tree.
- **Status:** Card, metadata, and Apache license captured; dataset payload
  not acquired; legal, privacy, quality, and content reviews pending.

### 3. MentalChat16K

- **Identity/version:** `ShenLab/MentalChat16K`, pinned current metadata
  revision `5f60cd380cfc58f0f12d44892bed41ee3670a70a` (2025-07-14). The
  repository contains two materially different components. The project already
  has local candidate files; none were downloaded or replaced here.
- **Declared rights:** The card metadata says MIT, but the pinned repository
  has no standalone `LICENSE` file. More importantly, the bundle combines
  synthetic dialogues with summaries derived from human clinical-trial
  interviews. A repository-level license label cannot establish a right to
  commercial use of those underlying interviews.
- **Synthetic Data 10K:** The card says 9,775 conversations were generated
  with GPT-3.5 Turbo using an adapted Airoboros framework. This is a synthetic
  claim, not proof of no memorized personal data, seed-data rights, model
  output rights, or independent clinical safety. Keep it separate from
  Interview Data 6K and consider only after legal, leakage/privacy, and
  clinician review; it is more appropriate for a distinct specialist
  evaluation/SFT objective than general foundation text.
- **Interview Data 6K:** The card says 6,338 Q&A pairs were derived from 378
  interview transcripts of behavioral-intervention sessions with caregivers
  of people in palliative/hospice care, using recordings and model-generated
  summaries. This is participant-derived sensitive health-context material,
  even if described as anonymized. No explicit commercial-AI-training consent,
  trial/institution authorization, or robust re-identification assessment was
  established by the captured card. Do not acquire or use this component
  unless those permissions and safeguards are documented.
- **Status:** Existing candidate retained unchanged. Rights and privacy remain
  pending; interview component is blocked from acquisition/use pending
  explicit trial authorization, consent scope, lawful basis, and privacy
  review. Clinical review remains separate.

### 4. Synthetic Mental Health SFT

- **Identity/version:** `hllzmz/synthetic-mental-health-convos`, pinned
  revision `eaddfb3f46ba46f81cc0ea8dfc2785b2e36b985f` (2025-12-11).
  Metadata describes an English JSON dataset in the 1K–10K size band.
- **Rights evidence:** Apache-2.0 is declared in card metadata, but there is
  no repository `LICENSE` file. The README describes synthetic roleplay
  generated through a teacher/judge pipeline, names several teacher/judge
  model families, and says seed material is based on standardized clinical
  definitions. It does not provide sufficient source/seed licenses, exact
  model versions and applicable output terms, generation records, or evidence
  that the dataset publisher can license every record.
- **Privacy/content:** Synthetic scenarios still require leakage screening
  and review of demographic/health narratives. The card's safety and quality
  claims are not independent validation; it covers crisis management and
  mental-health interactions, so unsafe advice and clinical factuality need
  qualified review.
- **Fit/decision:** Clearly described as SFT-oriented; not suitable as a
  general foundation tokenizer corpus without a distinct governance decision.
  Do not acquire payload until provenance and all rights are documented.
- **Status:** Documentation pinned only; legal, privacy, and clinical reviews
  pending; payload not acquired.

### 5. Medical Psychology

- **Identity/version:** `169Pi/medical_psychology`, pinned revision
  `23b2b004ac7f5a4dd15d342a5f428f490eb96e62` (2025-09-19). The card reports
  296,499 English examples and approximately 260 million tokens, with
  `prompt`, `complex_cot`, and `response` fields.
- **Rights evidence:** Apache-2.0 is declared in metadata/card and a
  repository `LICENSE` file is present. The card says the material is
  synthetic and produced by advanced distillation, but does not identify
  source corpora, teacher models, output rights, licensed source material, or
  a record-level provenance trail. Apache-2.0's permissions do not resolve
  these underlying rights questions.
- **Privacy/content:** The synthetic claim must be tested for memorized text
  or patient-like personal information. Clinical chain-of-thought and
  diagnostic/treatment examples require independent clinician review for
  factuality, unsafe recommendations, bias, and inappropriate reasoning.
  The card itself says content reflects standards at generation time and
  requires verification against current guidelines.
- **Fit/decision:** Not a general-English corpus; potentially a separate
  specialist SFT/evaluation candidate only after strong provenance and
  clinical gates. No bulk acquisition is justified now.
- **Status:** Card, metadata, and license captured; no payload acquired;
  lineage, privacy, and clinical reviews pending.

### 6. NLM MeSH 2026

- **Identity/version:** Existing MeSH 2026 descriptor archive and extracted
  candidate are technically verified; do not download again. The exact
  archive and term hashes/counts are in the planning register and existing
  MeSH review.
- **Rights evidence/terms:** NLM's downloaded-data terms require the
  conspicuous statement “Courtesy of the U.S. National Library of Medicine,”
  prohibit implied NLM endorsement, and require current data or a clear
  notice if redistributed data are not current. The terms say no fees or
  royalties are paid; that statement is not a complete affirmative
  commercial-training or derivative-database grant. The NLM data page and
  terms were captured.
- **Fit/decision:** Useful controlled medical terminology, but not prose
  volume. Rights in contributed terms, commercial ML training, and derived
  vocabulary remain unresolved. Keep its existing candidate status pending.
- **Status:** Technically verified; legal and intended-use review pending;
  no approval change.

### 7. MedlinePlus

- **Identity/version:** Existing 2026-11-10 English health-topic XML and
  1,015 extracted summaries are already present and technically reviewed.
  Do not download the same release again.
- **Rights evidence/terms:** NLM identifies summaries on health-topic pages
  as public domain under U.S. law and permits reuse of that non-copyrighted
  content, while requesting the specified MedlinePlus/NLM attribution and no
  implied endorsement. The same page distinguishes copyrighted A.D.A.M.
  articles, drug monographs, and protected images. XML feed availability is
  not a blanket license for every field or linked item.
- **Fit/decision:** Short, useful consumer-health English, but small in
  volume. Restrict any future candidate preparation to the exact whitelisted
  summary field; resolve applicable non-U.S. rights, third-party material,
  and existing flagged records. Keep existing legal and document approvals
  pending.
- **Status:** Technically reviewed candidate; source/jurisdiction and
  record-level review pending; no approval change.

### 8. PMC Open Access Subset

- **Identity/version:** Existing five article candidates are preserved, not
  re-downloaded. Article IDs and license notices are recorded in the existing
  `data/tokenizer/reports/pmc-article-review.json` and acquisition manifest.
- **Rights evidence/terms:** PMC says licenses vary by article and its OAI
  API supplies reusable full text only when permitted. Its current article
  datasets page describes CC0, CC BY, CC BY-SA, and CC BY-ND categories as
  commercially usable, while CC BY-NC family licenses are non-commercial
  only. This plan deliberately uses the narrower requested CC0/exact-version
  CC BY filter. Each article still needs licensor and third-party-content
  checks; separately credited content is not automatically covered.
- **Operational limits:** Use only PMC-authorized OAI-PMH, E-Utilities,
  BioC, or Cloud services for automated retrieval; no more than 3 requests
  per second, no concurrent requests, and >100-request workloads outside
  weekday 05:00–21:00 U.S. Eastern peak hours. Existing pacing and resumable
  counters should be retained.
- **Fit/decision:** Relevant full-text research, but the existing five are
  a small pilot. Article-level licenses are not corpus-wide approval. Resume
  only as candidate acquisition after respecting the operating window and
  recording every article-level decision.
- **Status:** Five technically verified candidate articles; rights, privacy,
  third-party, and quality decisions remain pending.

## Acquisition and governance gaps

1. The acquisition manager does not fetch Hugging Face datasets or cards as a
   structured operation. This review captured source documentation separately
   without enabling dataset payload downloads.
2. The generic extractor does not read Parquet. Adding Hugging Face/Parquet
   acquisition later must be revision-pinned, byte-bounded, hash-verified,
   record-provenance preserving, and must write only pending candidates.
3. Hub `license:` metadata and standard license files establish a declared
   repository-level term, not the authority of the uploader over all
   underlying user/contributor/third-party text.
4. MentalChat16K must be split into separate source/review units for its
   synthetic and clinical-interview components. Existing records were not
   edited in this review.
5. Candidate counts, card claims, or technical tests cannot replace the
   separate decisions of the Data Compliance Officer, Approved Mental Health
   Professional, and CEO for an intended use. Keep rights/privacy, clinical,
   and technical findings distinct; an external legal opinion is not a
   routine prerequisite.

## Recommended next steps

1. **Do not bulk-download any of the five new Hugging Face corpora yet.**
   Obtain source/rights-holder statements addressing commercial model
   training, adaptation, third-party contributions, and redistribution.
2. **Prioritize a tightly bounded Common Corpus feasibility sample** after
   validating schema and per-record license/source metadata. Route missing or
   ambiguous records to the Data Compliance Officer rather than excluding
   them automatically; record any actual restrictions or use-specific
   conditions. Its collection size makes whole-repository download
   inappropriate.
3. **Present OpenAssistant contributor/rightsholder and privacy findings** to
   the responsible officers before any training use; if the officers approve
   an appropriately scoped activity, use the ready English subset and
   group/screen at conversation-tree level.
4. **Assess MentalChat16K's interview component separately**, including
   trial/data-controller authority and participant consent scope. Do not
   assume consent covers commercial AI training; record any actual limits and
   present permitted options to the officers. Assess the synthetic component
   independently for provenance, rights, privacy, and clinical suitability.
5. **Keep the two other synthetic/medical SFT sources out of the foundation
   tokenizer corpus for now.** Require generation lineage, source/model
   licenses, privacy leakage checks, and independent clinical review before
   considering them for a separately governed SFT/evaluation stage.
6. **Do not redownload MeSH, MedlinePlus, or the five PMC packages.** Present
   their existing rights/privacy findings for the relevant officers'
   decisions. Continue PMC discovery only through authorized NCBI interfaces;
   preserve each article's license metadata without using an automated
   license allowlist as an approval veto.
7. Once source-specific evidence is complete, register each source and
   document through the SQLite registry. Obtain separate purpose-specific
   decisions from all three authorities before training use; missing evidence
   alone does not force rejection. No tokenizer fitting or model training was
   performed.

## Validation

- Captured and hashed 22 official documentation/metadata files; no dataset
  payloads were acquired in this task.
- No source, document, or existing approval status was changed.
- The recorded CEO management authorization is a historical authorization to
  consider candidates only; it is not the three-authority approval required
  for tokenizer fitting and does not change third-party rights.
- No tokenizer training was started.
- Tests and configuration validation are reported with the task results.
