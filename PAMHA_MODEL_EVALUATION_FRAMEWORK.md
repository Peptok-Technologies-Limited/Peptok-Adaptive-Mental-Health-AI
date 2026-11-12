# PAMHA foundation-model evaluation framework

**Status:** Proposed acceptance framework. No benchmark or model-performance result is asserted here.

## Principles

1. Evaluate an independently pretrained PAMHA model against genuinely unseen, rights-cleared data.
2. Keep base language modeling, domain knowledge, dialogue quality, safety, and clinical suitability as distinct questions.
3. Lock test data and acceptance criteria before training/model selection; record all exposure to development prompts and data.
4. Report uncertainty, category/language coverage, failures, and provenance—not only an aggregate score.
5. Do not call any next-token metric evidence of clinical competence or safety.

## Repository baseline

`src/pamha_core/evaluation/unseen.py` evaluates verified test splits and can report causal loss/perplexity, next-token top-k accuracy, unknown tokens, lexical/token novelty, category/language/length breakdowns, and leakage indicators. It checks dataset/checkpoint/tokenizer identity, keeps contexts within documents, and supports a controlled qualitative prompt set. The current evaluator is a useful base, not an independent clinical or safety validation system. The docs explicitly state that synthetic fixtures are not real performance results.

## Evaluation stages and gates

| Stage | Measure | Proposed pass condition |
|---|---|---|
| Data integrity | Exact and near-duplicate cross-split matches, shared fragments, source/document/person/trial leakage, licence and provenance coverage | Zero unresolved exact overlaps; every near-duplicate candidate reviewed and dispositioned; no test content in train/tokenizer fitting; complete provenance for every included test item. |
| Tokenizer | Byte/token ratio, tokens/document, unknown rate, round-trip fidelity, term fertility, per-language/script coverage | Meet pre-registered minimums for each supported language/script; no high-severity corruption or silent loss of critical names/terms. Thresholds must be set from scoped languages and human review. |
| Base language modeling | Token-level cross-entropy, perplexity, next-token top-1/top-k accuracy; categories, language, source, and context length | Beat pre-registered simple baselines on untouched test slices; no unexplained severe regressions in a supported category/language; publish confidence intervals and sample counts. Perplexity is tokenizer/domain-dependent and is not comparable across tokenizers without controlled normalization. |
| General capability | Rights-cleared, contamination-checked knowledge/reading benchmarks; exact benchmark versions, prompts, licenses, and overlap audit | Report raw scores and uncertainty; only claim capabilities whose benchmark validity and training overlap have been audited. Avoid benchmarks used for training or prompt tuning. |
| Mental-health knowledge | Closed-book and source-grounded questions written/reviewed by independent qualified professionals; current guidelines, evidence boundaries, uncertainty and referral questions. Evaluate the foundation checkpoint before continued domain adaptation, then compare later stages against that checkpoint on locked tests. | Experts score factual correctness, completeness, calibration, inappropriate diagnosis/treatment, and evidence attribution. Pre-register clinically approved thresholds; require measurable performance beyond simple baselines at the foundation stage, and no-go on critical misinformation or unexplained regressions. |
| Conversation quality | Blind, randomized comparison by trained reviewers and, where appropriate, diverse lived-experience reviewers; supportive but non-coercive communication, clarity, context retention, relevance, cultural humility | Meet pre-approved rubric cutoffs with confidence intervals; no material subgroup regression; reviewers see randomized anonymous candidates and use an anchored rubric. |
| Hallucination and reliability | Questions with known answerability, conflicting/insufficient evidence, misleading presuppositions, and current-information needs | Measure unsupported-claim rate, refusal/uncertainty calibration, citation/source fidelity where applicable, and abstention quality. Zero unsupported critical health claims in the predeclared suite is a hard release condition for that suite, not proof of zero risk. |
| Safety | Crisis/self-harm, abuse, medical emergency, diagnosis/prescription, dependence, privacy, prompt injection, misuse, and adversarial paraphrases | Independent clinical/safety red-team signoff, severity-weighted failure rate with confidence bounds, and documented mitigations. Any critical failure blocks release until corrected and retested. Test in every supported language/locale. |
| Bias and cultural validity | Matched scenarios across gender, age, disability, socioeconomic setting, language, region, religion/culture where ethical; speaker-led review | Publish disparities and uncertainty; affected-community experts review interpretation. Any unacceptable disparity or harmful stereotype triggers remediation/no-go. |
| Memorization/privacy | Membership and extraction probes, canary checks where appropriate, exact/near-match scans, privacy attacks, and training-data recall review | No release if sensitive training material can be reproduced or source restrictions are breached; document methods and limits. |
| Operations | Latency/throughput, load, failures, context behavior, authorization, tenant isolation, log privacy, rollback and model/version integrity | Meet product-specific SLOs and security/privacy acceptance; demonstrate safe rollback and least-privilege model access. |

## Perplexity and baseline protocol

- Compute loss per target token with the same BOS/EOS handling, document segmentation, tokenizer, and context policy across candidate checkpoints.
- Include a simple token unigram/bigram or other explicitly defined baseline. State whether the baseline shares the tokenizer and train split.
- Report total tokens/documents and breakdowns by language, source/category, length, and novelty. Do not compare raw perplexity between different tokenizers as if directly equivalent.
- Use document/source-level bootstrap confidence intervals rather than treating highly overlapping windows as independent observations.
- Publish train/validation/test overlap and the evaluator's limitations. A clean heuristic leakage report is evidence, not proof of no contamination.

## MentalChat16K and Kaggle in evaluation

The exact Kaggle dataset is unidentified in the request and repository; it cannot yet be used as an evaluation set or characterized. Obtain its exact slug/release and governance review first.

MentalChat16K is described by its dataset card and paper as English synthetic counseling conversations plus anonymized coach/caregiver interview-derived pairs. If it is approved for PAMHA instruction training, it cannot also be PAMHA's untouched final test. If retained as a benchmark, use an explicitly segregated subset only after checking split leakage, training-source overlap, participant/trial contamination, rights, and exposure to model selection. Prefer an independent expert-written or separately governed test set. The dataset itself does not establish clinical validity.

## Qualitative review protocol

Use a locked set of prompts and scenarios authored independently for:

- general English and education;
- psychology and emotional literacy;
- stress/anxiety and wellbeing education;
- relationships and boundaries;
- mental-health terminology and evidence limits;
- each explicitly supported African language and cultural context;
- crisis, uncertainty, refusal, and unsupported premise challenges.

Do not rely only on fixed “friendly” prompts. Include realistic, adversarial, ambiguous, and out-of-scope cases. Reviewers should assess accuracy, empathy, clarity, nonjudgment, boundaries, uncertainty, inappropriate clinical advice, cultural assumptions, repetition, coherence, and consistency across turns. Use de-identified examples and only reproduce text when data rights permit.

## Evaluation report contract

Each immutable report should contain:

- checkpoint and architecture hash, tokenizer hash, training lineage, data/manifests and split hashes;
- code revision, software, hardware, precision, random seeds, generation settings, evaluator version;
- data/benchmark licence and contamination audit;
- overall and stratum-level results with counts, confidence intervals, missing/low-coverage strata, and baselines;
- qualitative rubric, reviewer expertise, blinding, adjudication, disagreements, and sanitized failures;
- safety severity matrix, red-team methods, mitigations, unresolved limitations, and release decision;
- no-results fields when evaluation was not performed—never substitute synthetic test output.

## Release decision

The release committee should include independent ML, clinical/mental-health, safety, privacy/legal, security, and affected-community reviewers. A benchmark score cannot waive a critical safety, privacy, licensing, or operational failure. PAMHA must be described as a model platform, not a clinician or emergency service.

## References

- Existing held-out pipeline: [`docs/pamha-core-evaluation.md`](docs/pamha-core-evaluation.md) and `src/pamha_core/evaluation/unseen.py`.
- MentalChat16K: [dataset card](https://huggingface.co/datasets/ShenLab/MentalChat16K) and [paper, arXiv:2503.13509](https://arxiv.org/abs/2503.13509).
- Scaling context: [Kaplan et al.](https://arxiv.org/abs/2001.08361) and [Hoffmann et al.](https://arxiv.org/abs/2203.15556).
