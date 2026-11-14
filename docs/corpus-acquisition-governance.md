# PAMHA-Core corpus acquisition and governance

## Current status

- The repository has an implemented local registry and approval-gated corpus
  preparation workflow; see [corpus preparation operations](corpus-preparation.md).
- As of 2026-11-10, Kaggle Mental Health and MentalChat16K source files are
  present in local, Git-ignored `data/raw`; parser-generated candidate records
  are present in `data/quarantine`. Both sources are registered in the local
  registry, but all 11 documents remain pending and unprocessed. There are no
  approval-history or processing-event records.
- No source or subset is approved for training. The quarantine manifest sets
  both training eligibility flags to false. These facts and the local hashes
  are recorded in
  [the Phase 0 inventory](../PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md).
- A bounded, text-only English FLEURS train-split candidate was downloaded at
  pinned revision `70bb2e84b976b7e960aa89f1c648e09c59f894dd` and screened into
  Git-ignored candidate quarantine. It is not a prepared release and is
  explicitly ineligible for training; see the
  [source-by-source worklist](corpus-source-approval-worklist.md).
- Other leads below remain research candidates; a public URL does not establish
  licence coverage or training eligibility.

For the explicit pre-processing scope, required reviewer decisions, and
evidence checklist before any real corpus content is processed, see the
[real-corpus processing governance package](data-governance/real-corpus-processing-package.md).
Synthetic corpora require the separate
[synthetic tokenizer corpus policy](data-governance/synthetic-tokenizer-corpus.md);
that policy establishes tokenizer-fitting eligibility only and does not itself
approve a generator, dataset, or tokenizer run.

## Phase 1 scope decision

The project owner confirmed the following initial training scope on
2026-11-10; population and jurisdiction details were supplied later the same
day. On 2026-11-12, the strategic objective was superseded: PAMHA is to be
developed as a proprietary language model whose foundation deliberately
develops mental-health understanding alongside broad language capability.
This change does not approve data, alter downstream clinical boundaries, or
authorize training.

| Decision | Recorded scope |
|---|---|
| First objective | From-scratch, two-stage model development: Stage A broad-language pretraining with an experimentally selected mental-health share, then Stage B higher-concentration domain-adaptive pretraining (DAPT). The 500M baseline is not authorized for a run until source approvals, corpus sufficiency, and target-hardware qualification are established. |
| Initial supported language | English only. This is a training-scope decision, not a claim that the model or PAMHA products are validated for English clinical use. |
| Intended role | A proprietary language model with foundational knowledge and learned representations deliberately developed for mental-health understanding, underlying future PAMHA products and integrations; not a standalone mental-health or clinical system. |
| Target age range | Ages 14–68 inclusive. This includes minors aged 14–17 and therefore requires explicit consideration of minors' data. The range is a proposed intended-use boundary, not a model validation result. People under 14 or over 68 are outside the stated target scope; this does not establish that the model will reliably refuse or avoid serving them. |
| Target jurisdictions | United Kingdom, United States, European Union, and additional “major English-speaking countries.” The additional countries are not enumerated, and the exact EU member-state / territorial and UK scope has not been specified. The Data Compliance Officer should identify relevant jurisdictions and seek specialist advice when a specific question warrants it. |
| Intended role and deployment | A mental-health-aware foundation language model underlying future PAMHA products and integrations. The intended platform types include social, therapist, employee wellbeing, healthcare/wellbeing, research/institution, and API deployments. These are not individually approved deployment contexts; each requires its own downstream assessment. |
| Non-goals | No autonomous diagnosis, treatment, clinical decision-making, or crisis response; no clinical-readiness claim; no SFT, preference optimization, or safety alignment in the pretraining stages; no capability claim for languages other than English. Stage A mental-health data and Stage B DAPT each require purpose-specific source approval and independent evaluation. Later behavior-training objectives require separate data and evaluation gates. |
| Accountable reviews | Data Compliance Officer: provenance, rights, privacy, and restrictions. Approved Mental Health Professional: clinical relevance, safety, and quality. CEO: strategic and final executive decision. Their decision identities are recorded by the workflow but are not authenticated by the CLI. |
| Evidence location | No shared evidence repository is established. Use access-controlled storage where needed; an uploaded evidence attachment is not a prerequisite for an officer's decision. Do not put confidential review documents or sensitive data in this Git repository. |

These are scope decisions only. They do not approve any dataset, create training
permission, or authorize acquisition, preparation, tokenizer fitting, or
training.

## Three-authority approval policy

The earlier owner-selected source-eligibility policy in this document is
superseded. Each training use requires separate decisions from the Data
Compliance Officer, Approved Mental Health Professional, and CEO for the
exact registered documents and purpose. Missing license attachments or
unresolved assessments go to the responsible officer; they are not automatic
rejections. An explicit restriction remains binding for the activity it
covers. Internal company decisions do not create third-party rights, override
contracts or law, or require an external legal opinion for every dataset.

The [source-by-source worklist](corpus-source-approval-worklist.md) is a
historical research record, not a decision substitute. Technical, privacy,
rights, and clinical checks continue to apply; acquisition is not training
approval.

## Phase 1 source and subset dispositions

The current specialized-data catalog groups unrelated material under two
source records. Every candidate remains pending; a publisher-level licence
label is not a subset decision. The distinctions below are required before
any future approval.

| Source / component | Decision for this foundation objective | Remaining source-level review |
|---|---|---|
| Kaggle ZIP archive | Container only; do not treat as one source record or one training unit. | Establish upstream rightsholders and terms separately for every member and underlying source before any future use decision. |
| Kaggle `combined_intents.json` | Not selected for general-language foundation pretraining; remains pending for any future task. | Source provenance, label definitions, rights, privacy, and qualified review of crisis-related intent/response content. |
| Kaggle `conversations_training.csv` | Not selected for general-language foundation pretraining; remains pending for any future task. | Verify every upstream component, authority, privacy/consent, and duplicate/group lineage. |
| Kaggle `conversations_training.json` | Duplicate representation of the CSV; do not count as an independent source or training volume. | Same source review as the CSV; retain duplicate relationship in any future disposition. |
| Kaggle `dialogues_training.csv` | Not selected for general-language foundation pretraining; remains pending for any future task. | Verify upstream source and rights, numeric label codebooks, privacy, and clinical/safety suitability. |
| Kaggle `mental_health_comprehensive.csv` | Not selected for general-language foundation pretraining; remains pending for any future task. | Resolve mixed source lineage, field semantics, rights, privacy, and whether any subset is appropriate for a separately approved task. |
| Kaggle `mental_health_conversations.csv` | Not selected for general-language foundation pretraining; remains pending for any future task. | Verify upstream source/rights, privacy, provenance, duplicates, and safety/clinical suitability. |
| Kaggle `reddit_mental_health_combined.csv` | Excluded from the current training objective; do not ingest or use. Earlier inspection found no post-text and account-identifying metadata. | Do not reconsider for another objective without a new privacy, rights, and suitability review. |
| Kaggle `sentiment_analysis.csv` | Not selected for general-language foundation pretraining; remains pending for any future task. | Verify upstream source and rights, label definitions, privacy, and intended evaluation/training task. |
| MentalChat16K `Synthetic_Data_10K.csv` | Separate pending subset; not selected for general-language foundation pretraining. | Verify data rights beyond the dataset-card label, synthetic-generation provenance, privacy, content quality, and clinical/safety suitability before any separate SFT decision. |
| MentalChat16K `Interview_Data_6K.csv` | Separate pending subset; not selected for general-language foundation pretraining. | Require source/trial-controller authority, participant consent scope, privacy/re-identification review, commercial AI-training permission, retention/withdrawal terms, and transcript-level grouping. It must not inherit any decision for the synthetic subset. |

The 2026-11-10 local-registry snapshot recorded no affirmative decisions in
the legacy approval-history table; source permission fields were unknown and
the 11 registered documents were pending/unprocessed. That historical record
does not determine current three-authority status. Do not invent permission
facts; record each officer's actual decision and rationale, including
unresolved questions and any conditions.

## English general-language source shortlist

No broad general-language source is yet sufficient for a prepared training
release. The FLEURS English train split has been acquired as a bounded
text-only candidate, but its measured scale and ASR-specific content make it
unsuitable as the general foundation corpus. Exploratory BPE, Unigram, and
WordPiece candidates were fit on this quarantined text only to compare
algorithms; those in-sample artifacts are explicitly not a selected or
production tokenizer. No eligible-token inventory is available.

| Candidate | Potential contribution | Disposition and decision gate |
|---|---|---|
| [Project Gutenberg](https://www.gutenberg.org/policy/permission.html) | English literary and historical prose; potentially a substantial public-domain subset. | Candidate only. Its permissions page says most ebooks are US public domain and warns users outside the US to confirm rights locally. Present title/edition and jurisdiction questions to the Data Compliance Officer; missing jurisdiction evidence is unresolved, not proof of prohibition. Separate Project Gutenberg trademark/branding from content rights. |
| [English Wikipedia](https://en.wikipedia.org/wiki/Wikipedia:Copyrights) | Broad encyclopedic English prose. | Candidate for authority review. Wikipedia documents CC BY-SA 4.0 and GFDL terms with attribution and share-alike obligations; compatibility with PAMHA's commercial model and distribution has not been decided. The Data Compliance Officer may seek specialist advice if needed; no routine external legal opinion is required. |
| [PMC Open Access Subset](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/) | Scientific/medical language, not broad general prose. | Candidate only for a separately bounded scientific subset. Review per-article licence, third-party material, privacy, and PMC retrieval terms; not sufficient alone for a general-language corpus. |
| [Mozilla Common Voice dataset documentation](https://github.com/common-voice/cv-dataset/blob/main/README.md) | Contributed sentences that may add spoken-language text coverage. | Hold. It is not a broad general-text corpus; verify exact release terms, sentence provenance, contributor consent, and any restrictions before considering text-only use. Do not ingest audio or speaker metadata by default. |
| [Google FLEURS](https://huggingface.co/datasets/google/fleurs) | English speech-recognition transcriptions only; not broad general prose. | Pinned English `train.tsv` screened as a candidate; 1,293 unique English texts (~28,884 whitespace-delimited words) remain after exclusions and exact deduplication. The official dataset card declares CC BY 4.0, but this candidate is too small/narrow for foundation training and is not an immutable prepared release. Candidate hashes and reason-coded exclusions are recorded in the source worklist and local quarantine manifest. |

This shortlist is not a recommendation to combine these sources. The first
objective needs enough appropriately licensed, diverse English text; the
eligible source mix must be determined after review. No corpus tokens may be
counted as eligible from current raw or quarantined candidates.

The current registry requires separate decisions from the three designated
authorities for each training use, but does not require an uploaded evidence
document or checksum. Unknown rights information is recorded for assessment;
explicit restrictions remain binding. Preparation verifies source and output
hashes; a public URL or download alone does not establish approval.

## Initial external-source screening

| Candidate | Potential collection | Official evidence reviewed | Initial disposition |
|---|---|---|---|
| [PMC Open Access Subset](https://pmc.ncbi.nlm.nih.gov/tools/openftlist/) | Psychology, mental-health education, and scientific language | [PMC Article Datasets](https://pmc.ncbi.nlm.nih.gov/tools/textmining/) identifies licence classes it lists as commercial-use allowed and says licence terms vary; [PMC copyright notice](https://pmc.ncbi.nlm.nih.gov/about/copyright/) says to follow each article's copyright and licence statement and restricts automated retrieval to designated services. | **Candidate, not approved.** Preserve each article's licence and assess its exact scope, third-party content, and privacy. Non-commercial terms may restrict commercial uses, but metadata classification or absent terms alone is not a PAMHA rejection; the Data Compliance Officer records the actual scope and options. Screen for personal or sensitive health information and illustrations or quoted third-party works. Follow PMC's authorized retrieval route; do not crawl article pages. |
| [Mozilla Common Voice dataset documentation](https://github.com/common-voice/cv-dataset/blob/main/README.md) | Possible general-language and African-language text coverage | The [scripted-speech dataset documentation](https://github.com/common-voice/cv-dataset/blob/main/datasets/scripted-speech/README.md) describes contributed sentences, source metadata, and optional speaker demographics; downloads are directed to Mozilla Data Collective. The documentation reviewed here did not establish the terms applicable to every sentence or release. | **Hold for terms and provenance review. Not approved.** Obtain the exact release's data card/terms and verify the rights covering each text sentence, source, applicable contributor consent, release version, and any restrictions before acquisition. For a text-only use, assess whether sentence-level provenance and consent can be retained; do not ingest speaker metadata or audio by default. |

These are deliberately narrow leads, not a claim that either resource is ready
for commercial model training. The Creative Commons [CC BY 4.0 deed](https://creativecommons.org/licenses/by/4.0/)
allows commercial sharing and adaptation subject to attribution, but notes
that other rights may still limit use. The [CC0 deed](https://creativecommons.org/publicdomain/zero/1.0/)
likewise warns that it does not verify copyright status or waive privacy and
publicity rights. Review the specific work, licensor authority, privacy, and
other applicable rights rather than treating a licence name as complete
clearance.

No African-language text source has passed this initial documentation and
rights screen. Continue discovery with per-work provenance and licence evidence;
do not use social-media posts, personal conversations, or other user-generated
material merely because it is publicly viewable.

## Approval gates

1. **Identify a source without acquiring its content.** Record the exact
   dataset/release, publisher/rightsholder, official landing page, terms and
   licence version, source type, intended PAMHA collection, acquisition method,
   and expected jurisdictions.
2. **Bounded candidate acquisition.** Candidate files may be downloaded into
   access-controlled, Git-ignored `data/raw/candidates/` at a pinned source
   revision for inspection. This is not permission to place content in Git,
   prepare a training release, fit a tokenizer, or train. Preserve official
   terms, hashes, subset/field scope, and exclusions. Public availability alone
   is not a rights basis.
3. **Establish source eligibility before release preparation.** Under the
   project-owner policy, a non-health general-language source may bypass
   case-by-case organizational sign-off only when its exact licence explicitly
   permits AI training, commercial use, and adaptation; licence scope and
   attribution are evidenced; and provenance, privacy, and safety checks pass.
   Missing or ambiguous information is surfaced to the responsible officer
   for a decision; it is not itself a finding of prohibition. Actual terms
   and legal restrictions remain binding.
4. **Acquire and screen locally.** Keep originals access-controlled and
   separate from prepared text. Record the acquisition date/method and source
   hashes. Inspect schema and licence metadata, retain item-level provenance,
   route unresolved rights questions to the Data Compliance Officer, and
   review privacy/PII and health-content risks. Exclude only where an actual
   restriction or a recorded authority decision requires exclusion.
5. **Prepare and verify a new version.** Use the existing governed CLI to
   produce a versioned corpus. Review rejection/quarantine and quality reports;
   verify manifest, file/content hashes, recorded decisions, PII outcomes,
   source isolation, and category composition. Do not start tokenizer
   experiments until the prepared version has three current decisions for
   tokenizer fitting and the runtime verifies that approval snapshot.

## Evidence to retain per source

Use the existing [source schema](../configs/corpus-source.schema.json) and
[document schema](../configs/corpus-document.schema.json), including:

- exact source/release name, publisher/rightsholder, origin URL, and acquisition
  method/date;
- licence name/version and identifier, the official licence URL or the path
  and SHA-256 of locally preserved licence text, and a source-level verification
  status/review record; a conventional `LICENSE` file per dataset is not
  required;
- source-level commercial-use, modification, redistribution, and attribution
  terms, plus commercial-ML and AI-training permissions; retain separate source
  records where licences differ rather than applying a corpus-wide licence;
- known commercial-use and AI-training permissions (unknown is permitted as
  an unresolved value), restrictions, attribution obligations, and
  jurisdictional information where applicable;
- the three named authority identities, decision dates, rationales,
  conditions, current status, optional evidence references, and expiry;
- original-file checksum, stable item identifiers, privacy/PII screening
  decision, health-content review status, and any exclusions.

Licence verification is independent of tokenizer-fitting and
foundation-model-pretraining approvals. Each purpose needs its own current
three-authority decisions, bound to the source's current licence review. A
verified licence is not an approval, and decisions made against an earlier
licence review do not carry forward to a new review. The prepared dataset
manifest records its version, source inventory, document outcomes, processing
configuration, split and output hashes. A successful integrity verification
proves consistency with recorded data; it is not legal advice or a substitute
for source review.

## Next actions

1. Use the three designated authorities for separate purpose-specific
   decisions. Keep identities and decision records access-controlled; an
   external legal opinion or evidence repository is not required for every
   source.
2. Resolve the 14–68 scope's minor-data requirements, the exact covered
   countries/territories, and which deployment settings the first model is
   actually intended to support. These questions remain relevant to downstream
   use even when a general-language source passes the source-licence rule.
3. Decide whether to pursue each English source candidate above. Pin its exact
   release and available terms; route unknown rights information to the Data
   Compliance Officer and preserve any actual restrictions. Do not equate
   unresolved documentation with prohibition.
4. If any specialized dataset is pursued for a later task, split its source
   decisions first. Register MentalChat synthetic and interview-derived
   subsets independently; split Kaggle files by verified upstream source
   rather than inheriting the bundle's top-level licence.
5. Use the implemented registry/preparation workflow; do not bypass its
   three-authority checks with hand-edited registry state.
6. Acquire and measure appropriately licensed, access-controlled general
   sources; record exclusions, attribution, deduplication, and token/language/
   source composition. The FLEURS candidate alone is far too small.
7. Compare measured usable-token volume against the selected model/training
   budget and benchmark target hardware. Do not commit to a 500M run until
   these measurements and independent evaluation gates pass.

## Bounded source acquisition

The acquisition manager stores original files under Git-ignored
`data/tokenizer/raw/`, extracted candidates under
`data/tokenizer/extracted/`, and checksummed acquisition metadata in
`data/tokenizer/acquisition-manifest.json`. It does not write to approved,
training, or validation directories and never grants training eligibility.

From the repository root:

```powershell
python -m pamha_core.data.acquisition --list
python -m pamha_core.data.acquisition --source medlineplus
python -m pamha_core.data.acquisition --source medlineplus --resume
python -m pamha_core.data.acquisition --source medlineplus --reprocess
python -m pamha_core.data.acquisition --source mesh
python -m pamha_core.data.acquisition --source pmc --pmcid PMC1234567
python -m pamha_core.data.acquisition --source pubmed --query '"anxiety"[Title/Abstract]' --limit 100
python -m pamha_core.data.acquisition --status
python -m pamha_core.data.acquisition --report
python -m pamha_core.data.acquisition --verify
python -m pamha_core.data.acquisition --all-approved
```

PMC retrieval supports explicit PMCID values and bounded topic searches via
E-utilities. Article front matter is checked through the official OAI-PMH
service and its licence metadata is retained for review; missing, mixed, and
non-commercial declarations do not automatically prevent candidate
acquisition. Third-party content still needs review. PubMed acquisition
requires a bounded query and is capped at 1,000 records; abstracts remain
rights-pending candidates. MedlinePlus retrieval selects the latest official
compressed health-topic feed, but only English full-summary fields are emitted as
candidates; embedded site links and other elements are not copied into those
records. The original XML package is retained unchanged. MeSH acquisition
retains NLM attribution and non-endorsement requirements. OpenStax Psychology
2e's CC BY-NC-SA 4.0 terms restrict commercial use. Any proposed use outside
that scope must be decided by the authorities without representing their
decision as a licence override.

Use `--resume` with the same source arguments to resume an interrupted raw
download. Existing raw files are checksum-verified and reused.
`--reprocess` rebuilds derived candidates from existing raw files without
changing the originals. The default total raw-download storage cap is 1 GiB
and can be changed with `--max-total-bytes`; extracted-file sizes are tracked
separately, so check free disk space before reprocessing large sources. The
per-file raw-download limit can be changed with `--max-file-bytes`. The
manifest's verification command checks
recorded raw-file hashes; it does not certify source rights, extraction
correctness, corpus quality, or training approval. The source register
currently contains no commercially approved source, so `--all-approved`
intentionally acquires nothing. This acquisition selector is not a substitute
for the three-authority training workflow. Large PubMed baseline and PMC bulk archives
are not fetched automatically; the configured disk budget and rights
constraints require bounded, individually justified retrieval.

## Candidate review and bounded PMC discovery

The candidate review is reproducible with:

```powershell
python -m pamha_core.data.candidate_review --medlineplus --mesh
```

It writes separate MedlinePlus document-level and MeSH integrity reports
under `data/tokenizer/reports/`. MedlinePlus records are checked against the
pinned source XML for title, summary text, per-topic URL, release, and required
attribution; language, extraction quality, duplicates, and PII patterns are
also screened. English source records without summaries are reported
separately. MeSH review recomputes descriptor/synonym counts and candidate
hashes. These reports do not approve any dataset for training.

PMC discovery uses NCBI E-utilities for bounded topic searches and the
official [PMC OAI-PMH service](https://pmc.ncbi.nlm.nih.gov/tools/oai/) for
article-level `pmc_fm` license metadata followed by the `pmc` full-text XML.
Each discovered article's metadata is retained and candidate acquisition may
proceed without a blanket license allowlist. Search and retrieval are
sequential and rate-limited; this does not approve any article for training.
The default query
set is in `configs/pmc-search-queries.json`.

An example bounded 500-article target (not a claim that 500 articles will be
available or acquired) is:

```powershell
python -m pamha_core.data.acquisition --pmc-search `
  --per-topic-limit 100 --max-candidates 2000 --max-articles 500 `
  --max-file-bytes 67108864 --max-total-bytes 1073741824
```

The run writes an article-level discovery report and appends its results to
the acquisition manifest. Actual downloaded, extracted, rejected, and failed
counts must be read from those outputs; the configured target is not an
acquisition result. Article license metadata does not establish rights to
embedded third-party material, privacy suitability, or training eligibility.
All downloaded articles remain pending review and training-ineligible.
The `--max-total-bytes` budget bounds raw source files; extracted files are
measured in reports but do not consume that raw-download cap.

Progress reports persist candidate IDs, topic matches, per-article outcomes,
and per-run event counts. `continuation_counters` accumulates newly persisted
candidate IDs, inspected records, rejections, verified extractions, search
errors, download failures, extraction failures, and metadata/processing
errors across resumptions. When a legacy report lacks historical counters,
the historical totals remain `null`; continuation counters explicitly exclude
unrecorded pre-continuation history rather than converting unknown history to
zero. Resume with the same query configuration and report path; successful
packages already in the acquisition manifest are reused, not redownloaded.

The proposed everyday-English sources and their review gates are recorded in
[`conversational-english-acquisition-proposal.json`](../configs/conversational-english-acquisition-proposal.json).
It prioritizes original Peptok-owned or commissioned writing with written
commercial training rights, and records why public conversational or
educational datasets remain conditional, on hold, or excluded. It is a
proposal only; it does not authorize acquisition. Do not scrape private
conversations or sensitive personal disclosures.
