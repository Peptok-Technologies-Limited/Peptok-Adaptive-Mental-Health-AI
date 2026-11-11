# MentalChat16K dataset report

**Review date:** 2026-11-09  
**Project repository:** [PennShenLab/MentalChat16K](https://github.com/PennShenLab/MentalChat16K)  
**Dataset host:** [Hugging Face: ShenLab/MentalChat16K](https://huggingface.co/datasets/ShenLab/MentalChat16K)  
**Disposition:** Metadata and repository reviewed; data files were not acquired into the PAMHA workspace. Do not ingest until clinical-trial data rights, consent, privacy, and commercial AI-training permission are independently verified.

## What was inspected

The public GitHub repository root contains a README, an MIT `LICENSE`, `.gitmodules`, and three git submodule pointers:

- `FastChat`
- `MentalChat16K_Main`
- `MentalChat16K_Synthetic_Data_Generation`

The repository root is research code and submodule references, not a local copy of the dataset CSVs. The Hugging Face dataset repository lists two CSV assets:

| Dataset file | Public repository metadata size | Card-described count |
|---|---:|---:|
| `Synthetic_Data_10K.csv` | 32,843,740 bytes | 9,775 synthetic counselor/client conversations |
| `Interview_Data_6K.csv` | 13,580,450 bytes | 6,338 Q/A pairs derived from 378 interview transcripts |

The dataset card describes **16,113 Q/A pairs** total. These are publisher-reported counts; PAMHA has not parsed the files, verified counts/schema, measured duplicates, or inspected individual records. This restraint is intentional because source permissions for the clinical-trial-derived material remain unresolved.

The Hugging Face API reports the dataset as public and not gated, and lists `license: mit`. Public/un-gated download availability is a technical access fact, not authorization for PAMHA commercial training. The root GitHub repository also declares MIT, but its license covers the repository's software under its terms; it does not by itself establish the rights of every dataset record or participant.

## Structure and provenance described by publishers

The dataset card and paper describe:

- **Synthetic subset (9,775):** English counselor/client-style dialogues generated with GPT-3.5 Turbo and an adapted Airoboros self-generation process; topics include relationships, anxiety, depression, intimacy, family conflict, and additional mental-health topics.
- **Interview-derived subset (6,338):** question/answer pairs paraphrased/summarized from 378 transcripts of behavioral-health coach/caregiver interventions associated with the PISCES clinical trial and palliative/hospice caregiving. The card says Mistral-7B-Instruct-v0.2 was used to paraphrase/summarize transcript pages.

The publisher's description reports that the original interview data came from human-transcribed audio recordings and was anonymized. Anonymization does not establish that the participants consented to commercial model training or that the uploader holds the necessary authorization for redistribution, transformation, and downstream model use.

The card presents the data as CSV and the repository API lists the two filenames above. Exact column names, data types, missingness, duplicate rate, stable transcript/participant identifiers, label maps, and record-level provenance have **not** been verified by PAMHA because the CSV contents were not obtained.

## License and access decision

The dataset card declares **MIT**. The parent GitHub project also contains an MIT license. However:

1. A repository-level license is not automatically proof that its owner controls rights to all included third-party data.
2. The 6,338 examples are derived from sensitive clinical-trial interviews. The dataset card/README reviewed here does not provide participant consent language, IRB/ethics scope, trial data-use agreement, original transcript copyright/ownership proof, or a specific commercial AI-training authorization for the interview subset.
3. The dataset card describes the synthetic conversations' generation process but does not independently establish that each generated example is accurate, safe, original, or suitable as clinical guidance.
4. The MIT label does not waive privacy, publicity, confidentiality, data-protection, or other rights that may apply. The actual MIT license terms also require preserving notices when distributing covered material.

**Decision:** Do not download the data into PAMHA or ingest it until the dataset owner/rightsholder and relevant clinical-trial data controller provide written, source-authoritative evidence of permitted use for the intended PAMHA training stages, including commercial AI training, modification, redistribution/derived-model restrictions, privacy/consent, and participant withdrawal/retention conditions. Qualified counsel and privacy/clinical reviewers should assess that evidence.

The technical access path is a public Hugging Face dataset repository with two LFS/Xet-backed CSV files; the GitHub project itself uses submodules for code. Do not treat cloning the code repository or downloading the public CSV as a substitute for source approval. No data assets were placed under PAMHA `data/`.

## PAMHA suitability

| Stage | Assessment |
|---|---|
| Foundation-model pretraining | **Not suitable.** Approximately 16K English Q/A examples cannot provide the broad language coverage, volume, and diversity for independently pretraining PAMHA. |
| Mental-health domain specialization | **Possible only after approval and expert quality review.** It may expose PAMHA's own pretrained base weights to selected domain-language examples, but it does not supply authoritative clinical knowledge by itself. |
| Conversational instruction / supervised tuning | **Potential narrow candidate after clearance.** Synthetic examples may be assessed separately from interview-derived examples. Do not combine without provenance-specific splits, quality controls, and source labels. |
| Safety training | **Not approved as a safety dataset.** Generated or paraphrased counseling responses are not validated crisis policies. The dataset description is not evidence that crisis responses are safe. |
| Evaluation / benchmark | **Potential research benchmark only if kept completely out of all training, model selection, prompt development, and tuning.** Its clinical-trial-derived subset still needs rights/privacy review; prefer independent, expert-created evaluation. |

## Quality and safety risks

- Synthetic examples inherit the generator and prompt's biases and failure modes; fluent supportive tone can mask incorrect or overconfident advice.
- Topics include depression, anxiety, grief, and caregiving. Review for diagnosis, medication advice, unsupported therapeutic claims, overdependence, crisis response, and failure to refer.
- The interview-derived subset concerns caregivers in palliative/hospice settings and is not representative of the general public or African linguistic/cultural contexts.
- There are 378 transcript sources for 6,338 pairs. If pairs from one source are split independently, near-duplicate/context leakage can inflate evaluation. A verified transcript/source grouping field is needed; if unavailable, this subset is unsuitable for a clean document-level split until the publisher supplies a grouping manifest.
- A model-generated response or paraphrase is not clinically validated because it was derived from a human conversation or generated by another model.

Require independent review by licensed/qualified mental-health professionals, privacy/legal assessment, and an external red-team before any use in domain or conversational tuning. Keep separate synthetic and interview-derived manifests and do not report these data as African or multilingual coverage.

## Reproducibility and attribution requirements

If later approved, record the exact Hugging Face revision/commit, both file SHA-256 hashes, dataset card/license snapshot and date, acquisition method, source subset, item/group IDs, all cleaning/filter decisions, deduplication report, tokenizer and split versions, attribution notice, and any restrictions. Split by transcript/participant/source group before creating windows. Keep all excluded records in a reason-coded ledger without copying sensitive source text into logs.

Citation: Xu et al., [*MentalChat16K: A Benchmark Dataset for Conversational Mental Health Assistance*](https://arxiv.org/abs/2503.13509), arXiv:2503.13509.

## Status

**Repository/card metadata inspected:** yes.  
**Dataset CSV contents downloaded to PAMHA:** no.  
**Source/licence permission verified for interview-derived records:** no.  
**Registered, processed, or approved:** no.  
**Training or evaluation run:** none.
