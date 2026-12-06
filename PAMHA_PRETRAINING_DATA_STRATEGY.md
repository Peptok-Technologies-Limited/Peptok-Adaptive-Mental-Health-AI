# PAMHA pretraining data strategy

**Status:** Acquisition and governance plan only. No data was fetched, ingested, or approved for this report.

## Current repository evidence

The repository has a human-reviewed, tenant-scoped corpus registry and an approval-gated preparation pipeline. It records provenance, rights evidence, source/document hashes, review outcomes, quality reports, and document-level train/validation/test splits. Tokenizer training reads only the training split, and model training reads the train and validation splits while reserving test data.

The governance documentation states that no external corpus is downloaded, registered, or approved; `data/` contains only `.gitkeep`. Therefore there is no PAMHA pretraining corpus, learned production tokenizer, or trained checkpoint in the current checkout. Pipeline tests use synthetic fixtures and are not training evidence.

## Required data layers

Do not treat one small mental-health dialogue set as a foundation-model corpus. PAMHA needs large, diverse broad-language data and curated mental-health knowledge in its foundation-training design, plus distinct, carefully governed datasets for deeper specialization and downstream behavior.

| Layer | What it should teach | Candidate content and controls |
|---|---|---|
| **A. General-language pretraining** | Syntax, common vocabulary, reading comprehension patterns, world-language coverage, and broad writing styles | Large rights-cleared, high-quality books, reference material, educational text, public information, and appropriately licensed web/document corpora. Preserve item-level provenance; deduplicate aggressively; remove boilerplate and low-quality or unsafe material. This is the volume-critical layer. |
| **B. Mental-health foundation share and DAPT** | Stage A: foundational mental-health vocabulary and concepts in broad context. Stage B: deeper psychological concepts, evidence interpretation, conditions, approaches/limitations, emotional language, social determinants, cultural context, and diverse experiences. | Use rights-cleared psychology/psychiatry education, research, public-health material, licensed clinical guidance, and reviewed service information. Stage A includes a measured proportion in the broad corpus; Stage B continues from the Stage A checkpoint on a separately governed, higher-concentration corpus. Keep opinions, case narratives, and evidence levels distinguishable; capture source date, jurisdiction, audience, and epistemic status. |
| **C. Conversational and instruction data** | Following requests, supportive tone, concise explanations, uncertainty, asking clarifying questions, and interaction patterns | Expert-authored or rights-cleared dialogues, synthetic dialogues reviewed by qualified practitioners, and approved conversation datasets. Keep this for Layer 3 supervised post-training, not as a substitute for either pretraining stage. Strip identifiers and avoid imitating named people or copyrighted style. |
| **D. Safety and crisis-response data** | Recognition of urgent-risk language, safe boundaries, de-escalation, escalation and referral behavior, and refusal of unsafe requests | Clinician-authored policy examples, validated safety protocols, jurisdiction-specific crisis-resource references, adversarial test cases, and expert-reviewed synthetic examples. Govern Layer 3 safety training separately from Layer 4 evaluation-only sets. Never infer that a few crisis examples make a model safe. |
| **E. Instruction, preference and evaluation sets** | Behavioral instructions, qualified preferences, independent measures of knowledge, safety, reliability, fairness, and boundaries | Human-reviewed instruction datasets belong to Layer 3; qualified preference datasets are optional experiments; evaluation-only data must remain isolated under Layer 4. Record all sets and purposes separately. |
| **F. African and multilingual context** | Languages, scripts, code-switching, local idiom, family/community context, and region-specific support references | Rights-cleared language resources and educational materials developed or reviewed with speakers and local subject-matter experts. Record language, dialect/region, source, permission, and reviewer. Include a language only when meaningful training and evaluation coverage exist; do not generalize one community's expression to a continent. |

Data amounts and mixtures must be set after source discovery and tokenization. Stage A should use broad, high-quality general-language data plus an intentionally selected share of mental-health and psychology material. Stage B should continue from the same model with a higher concentration of governed domain material. Determine proportions through controlled pilots and held-out evaluations of both general-language capability and mental-health understanding; do not set arbitrary ratios, let a small dialogue set stand in for domain knowledge, or equate conversation tuning with DAPT. Track source quality, exclusions and lineage per stage; keep human-reviewed instruction, preference, synthetic and evaluation-only data under separate purpose-specific approval and processing rules.

Clinical records, private conversations and sensitive personal narratives are
not ordinary training material. Require a specific lawful authority,
privacy/ethics safeguards, purpose-specific approval and a documented
necessity decision; otherwise exclude them. Evaluation-only datasets must
remain isolated from tokenizer fitting, training and model selection.

## The named datasets

### Kaggle “Mental Health” dataset

The prompt does not provide a Kaggle URL, owner, dataset slug, version, or licence. The repository has no matching registered source. Kaggle hosts many distinct datasets with similar names; it is therefore **not possible to assess this dataset specifically** or claim that it is suitable or commercially trainable.

Before any acquisition, obtain the exact dataset page and version, data card, upstream source(s), item-level licence, uploader's rights authority, collection method, privacy/consent information, intended use restrictions, and known duplicates. Apply the existing corpus governance gates, including explicit commercial AI-training permission and human legal/privacy/domain review. A Kaggle account or public download link is not a training permission. If the dataset is a small survey or user/counseling conversation set, evaluate only for a narrowly defined post-training or held-out task after provenance review—not as general foundation pretraining.

### MentalChat16K

The [dataset card](https://huggingface.co/datasets/ShenLab/MentalChat16K) describes an English collection of two unlike parts: 9,775 synthetic counselor/client conversations generated using GPT-3.5 Turbo, and 6,338 question/answer pairs derived from 378 anonymized interviews involving behavioral health coaches and caregivers in palliative/hospice contexts. The [paper](https://arxiv.org/abs/2503.13509) describes this as a benchmark dataset combining synthetic counseling data and anonymized intervention transcripts.

**Recommended disposition: candidate for controlled instruction/conversation experiments after governance, not foundation pretraining.**

- Its scale and narrow conversational format do not supply the broad language coverage or billions of varied tokens required for from-scratch foundation pretraining.
- The synthetic subset reflects an external generator's distribution and may contain errors, repetitive phrasing, stereotyped scenarios, or unsupported counseling behavior. It can be a supervised-data candidate only after sampling and expert review; synthetic does not mean accurate or rights-clear by itself.
- The interview-derived subset has sensitive health/care context despite being described as anonymized. Before use, verify the clinical trial's consent, original transcript rights, release authority, de-identification adequacy, privacy/security conditions, permitted downstream commercial model training, and whether paraphrase/summarization changed or retained sensitive content. Exclude it if these cannot be demonstrated.
- The dataset card declares an MIT licence, but that metadata alone does not establish that the uploader holds all rights to underlying interview material or that participant consent permits commercial model training. Obtain authoritative provenance and qualified review before any use.
- If approved, use a document/person/trial-aware split and deduplicate against every other corpus split and post-training set. Do not put the same scenarios in tuning and evaluation. Use a separate independent evaluation set for claims.
- Do not use MentalChat16K as PAMHA test data if it is used for training, model selection, or prompt development.

This assessment is based on the public card and paper description, not on downloading or inspecting the dataset contents.

## Acquisition and preparation gates

1. **Specify the source.** Capture dataset/release identity, upstream provenance, format, language, category, source organization, and intended stage.
2. **Establish rights.** Review the actual licence and terms at the relevant item/release level, explicit AI-training and commercial permissions, database and third-party rights, derivative-data conditions, attribution, retention, withdrawal, and redistribution/model implications. Escalate ambiguity to counsel. Do not acquire while this is pending.
3. **Assess privacy and ethics.** Determine whether the data includes health, personal, biometric, minor, or other sensitive material; establish consent/authority, data minimization, de-identification limits, access controls, retention, and breach response. “Anonymized” is not a complete privacy determination.
4. **Register and approve.** Use the existing `DatasetRegistry`; require named legal, privacy, and subject-matter reviews as appropriate. Record evidence and hashes. Approval is an organizational decision, not an automatic property of a schema.
5. **Acquire locally through approved routes.** Keep original data access-controlled, separate from prepared output, and preserve exact acquisition date, method, version, and hashes. Do not automate scraping or use unofficial mirrors.
6. **Clean and deduplicate.** Normalize conservatively; quarantine uncertain PII and sensitive narratives; preserve source identifiers and licence records; perform exact, near-duplicate, and cross-source leakage checks. Build splits by source document, author/person/trial where applicable, before generating windows.
7. **Review and version.** Examine rejection/quarantine reports, source composition, language balance, duplicate rate, quality samples, sensitive-content findings, and dataset hashes. Freeze an immutable approved version before fitting the tokenizer.
8. **Separate lifecycle stages.** Keep foundation-mixture, domain-adaptation, instruction/safety, validation, and final-test manifests distinct. Record every exposure to evaluation material.

## Data volume feasibility gate

Use measured tokenizer output, not raw file size, to plan the data budget for the model size selected under the approved policy. As a rough planning reference, the compute scenarios in [`PAMHA_COMPUTE_AND_COST_ESTIMATES.md`](PAMHA_COMPUTE_AND_COST_ESTIMATES.md) use 30 training tokens per parameter as an illustrative budget: 15B tokens at 500M, 18B at 600M, and 22.5B at 750M. This is not a guarantee of quality or a universal optimum. If PAMHA cannot legally obtain enough quality- and language-appropriate data for the selected candidate, the proper response is to pause or defer; do not present synthetic expansion as an equivalent corpus.

## Governance references

- Existing rules and candidate-source status: [`docs/corpus-acquisition-governance.md`](docs/corpus-acquisition-governance.md).
- Existing workflow: [`docs/pamha-core-corpus-ingestion.md`](docs/pamha-core-corpus-ingestion.md) and [`docs/corpus-preparation.md`](docs/corpus-preparation.md).
- Existing implementation: `src/pamha_core/data/registry/`, `cleaning.py`, `preparation/`, and `splitting.py`.
- External references: [MentalChat16K dataset card](https://huggingface.co/datasets/ShenLab/MentalChat16K); [MentalChat16K paper, arXiv:2503.13509](https://arxiv.org/abs/2503.13509).
