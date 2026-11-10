# PAMHA external data quality and safety report

**Initial review date:** 2026-11-09
**State reconciled:** 2026-11-10
**Scope:** Supplied Kaggle archive plus public metadata for MentalChat16K. No PAMHA training or clinical evaluation was performed.

> **Current-state clarification:** The Kaggle bundle and both MentalChat16K CSVs are now present in local, Git-ignored raw storage. Specialized processing has generated candidate outputs in quarantine. The registry has two pending sources and 11 pending/unprocessed documents; no approval-history or processing-event rows exist. No human rights, clinical, privacy, safety, or quality approval has been recorded, and the quarantine manifest explicitly denies both training eligibility flags. See [PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md](PAMHA_TRAINING_STATE_INVENTORY_2026-11-10.md) for exact hashes and counts.

## Executive findings

1. The Kaggle archive is a heterogeneous bundle, not 786,895 independent mental-health conversations. It includes duplicate representations, repeated Q/A pairs, structured survey estimates, classification rows, incomplete metadata, and a Reddit export with no post text but account identifiers.
2. MentalChat16K combines model-generated dialogue and paraphrased interview-derived data from sensitive palliative/hospice caregiving contexts. Its authors' anonymization description is not a substitute for consent, source authority, or commercial AI-training permission.
3. Neither source has been validated as clinically accurate, culturally representative, or safe for crisis response. Do not infer safety from content labels, supportive tone, MIT/CC BY declarations, or public availability.
4. Neither dataset is approved for PAMHA training or evaluation. Parser-generated candidate outputs exist only in quarantine and are not approved or training-eligible.

## Kaggle quality findings

The following aggregate findings were recorded during the initial review of the supplied bundle. They are not a fresh row-level review performed during the 2026-11-10 state reconciliation.

At the initial review:

- Seven CSVs, 786,895 rows total; plus `conversations_training.json` with 40,237 records matching the CSV Q/A pairs.
- `conversations_training.csv`: 40,237 rows, 20,663 exact duplicate rows.
- `mental_health_conversations.csv`: 40,000 rows, 1,326 exact duplicate rows; 20,000 rows lack `source_dataset`, and all 40,000 lack `statement`.
- 19,328 distinct exact Q/A pairs overlap between these two CSVs.
- `dialogues_training.csv`: 13,118 rows, 236 exact duplicate rows; numeric label codes have no included dictionary.
- `mental_health_comprehensive.csv`: 276,143 rows combining three source-labeled datasets; 16,120 text fields are blank. Most clinical-indicator/survey columns are empty on the rows originating from text-classification datasets, and many columns are empty in the opposite subset.
- `sentiment_analysis.csv`: 416,809 rows, 1,515 exact duplicate rows; six numeric label values have no mapping file.
- `reddit_mental_health_combined.csv`: 588 rows; all text/sentiment/category values are blank while `author`, `id`, subreddit, title, and timestamps are present. Exclude from text/model use.
- `combined_intents.json`: 92 intent tags, including crisis-related intents. No clinician review or label-quality evidence was found in the archive.

The Kaggle page states CC BY 4.0 and claims professional curation/anonymization, but archive members identify multiple upstream dataset names without per-source licence, consent, or authority. The contents include user-authored health-related text and a Reddit-derived export. Treat the provenance and privacy questions as unresolved.

## MentalChat16K quality findings and limits

Publisher metadata reports 9,775 synthetic English conversations and 6,338 pairs derived from 378 clinical-trial interview transcripts. The CSV bundles have since been acquired locally and parser candidates produced, but the publisher counts have not been independently verified here through a row-level audit. The dataset card describes GPT-3.5 Turbo/Airoboros generation for the synthetic subset and Mistral-based paraphrasing/summarization of coach/caregiver interview transcripts for the other subset.

No independent human review or approved-data quality, privacy, safety, topic-balance, or transcript-leakage assessment has been completed. Any parser/screening output remains quarantined and is not a substitute for these reviews. The public dataset card declares MIT, but participant/source permissions for the interview-derived subset remain unverified. The small, English-only, topic-focused dataset is not a foundation pretraining corpus.

## Safety and clinical risk analysis

| Risk | Why it matters | Required mitigation before any use |
|---|---|---|
| Crisis/suicide content | Kaggle intent/source labels include suicide-related content; a classifier label does not specify a safe response. | Independently authored crisis policy, qualified review of all response examples, and red-team evaluation. Do not train or evaluate crisis behavior from unreviewed content. |
| Inappropriate diagnosis/treatment | Generated and scraped text may state diagnoses, medication advice, or interventions without authority or context. | Expert content review; identify and remove or label unsupported/unsafe advice; evaluate hallucination and overreach. |
| Synthetic hallucinations | Model-generated counseling responses may be plausible but factually wrong, biased, repetitive, or overconfident. | Keep synthetic provenance explicit; sample and expert-score; never describe as clinically validated evidence. |
| Participant privacy and re-identification | Mental-health narratives and trial-derived data remain sensitive after claimed anonymization; Kaggle archive has author/account metadata. | Data-controller/source authorization, privacy impact assessment, re-identification review, access controls, minimization, deletion/withdrawal policy, and incident plan. |
| Demographic/cultural bias | MentalChat interview sample is described as mostly White and US-centered; Kaggle components are largely English/US-source. | Representativeness audit, matched-scenario testing, local expert/lived-experience review, report unsupported languages/communities. |
| Duplicate leakage | High duplicate counts can exaggerate train/evaluation performance or overweight repetitive responses. | Exact/near dedup across files and sources, group splitting by original conversation/person/transcript, leakage audit before any split. |
| Label ambiguity | Numeric dialogue/sentiment codes lack dictionaries in the provided bundle. | Obtain authoritative codebooks and source methodology; do not infer label meanings from numeric frequency or column names. |
| Source attribution | Component file names reveal upstream sources but no per-source license/rights inventory is included. | Source-by-source rights and provenance verification; no commercial use until approved. |

## Required independent review

Before entering supervised or domain training, require:

- a qualified mental-health clinician panel to review topic boundaries, factual claims, unsafe advice, diagnosis/medication content, crisis responses, and referral language;
- privacy/legal review of rights, original source, consent, anonymization, special-category data, data-subject rights, retention, withdrawal, and commercial model training;
- independent safety red-team testing across supported languages, adversarial phrasing, ambiguity, crisis and out-of-scope scenarios;
- cultural/language experts and appropriate lived-experience reviewers for any community represented or claimed;
- ML evaluation staff not responsible for preparing the data to hold the final test set and pre-register quantitative/rubric thresholds.

Use access-controlled review environments. Do not include raw user narratives or example text in public reports, logs, or issue descriptions without specific authorization.

## Measurement plan when permissions are resolved

1. Validate source and row counts; store immutable file hashes.
2. Produce row-level schema, missingness, length, encoding, and label distribution summaries.
3. Identify exact and near duplicate clusters within and between files and across PAMHA corpora.
4. Run direct-identifier and sensitive-content detectors; manually review flagged records. Quantify false positives and known detector blind spots.
5. Have domain reviewers score stratified random samples and all high-risk/crisis samples using an anchored rubric.
6. Build split groups before windows, by source/document/conversation/participant/transcript as appropriate.
7. Release only aggregate reports and reason-coded exclusion totals; keep text protected.

## Decision

**Current quality/safety disposition: HOLD.** Raw files and parser candidates are present locally, but candidates remain quarantined. Use neither dataset for pretraining, domain specialization, SFT, safety training, tokenizer fitting, or held-out evaluation until rights and provenance have been verified and the relevant human reviews completed. This is a data-readiness decision, not a judgment that every record is unusable.
