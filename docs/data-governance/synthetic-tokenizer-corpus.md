# Synthetic tokenizer corpus governance

**Status:** Stage 1 engineering policy and enforcement. It creates an eligibility
path, not corpus approval, generation authorization, or tokenizer approval.
No synthetic corpus is authorized by this document.

## Purpose and class boundary

The registry class `synthetic_tokenizer_corpus` is eligible only for
`tokenizer_fitting`. It is not eligible for foundation-model pretraining,
supervised fine-tuning, evaluation, internal research, or commercial
deployment. The existing `synthetic_training_examples` class remains
supervised-fine-tuning-only. Existing classes and their purposes are unchanged.

Do not classify known generated content as `general_language_pretraining`,
`mental_health_education`, or another existing class to avoid the synthetic
requirements. Register a truthful synthetic class and submit it for the
purpose-specific three-authority process. The registry rejects synthetic
provenance attached to another class and rejects the synthetic class when its
required provenance or assessment is absent. Software cannot reliably infer
that unmarked text was generated; the source owner and reviewers must declare
origin truthfully and include it in the governance review.

Every source still requires the existing verified licence/permission review,
privacy activity, structured document governance review, source-quality
assessment, approved health-content review, and current decisions from the
Data Compliance Officer, Approved Mental Health Professional, and CEO for
`tokenizer_fitting`. These decisions are purpose-specific and expire or become
stale under the existing rules. Recording a synthetic decision for any other
purpose is rejected.

## Required synthetic provenance

Set `dataset_class` to `synthetic_tokenizer_corpus` and include
`synthetic_provenance` in source metadata:

| Field | Requirement |
|---|---|
| `generator_id` | Stable identity for the generator implementation or service. |
| `model_name`, `model_version` | Exact generator model and version/revision. |
| `generation_config` | Non-empty JSON configuration; do not include credentials. |
| `generation_config_sha256` | SHA-256 of canonical JSON (`sort_keys`, compact separators, UTF-8) for the configuration. |
| `prompt_version`, `prompt_sha256` | Version and SHA-256 of the exact prompt template. Do not store confidential prompt text in the registry. |
| `generated_at` | ISO-8601 timestamp with timezone. |
| `dataset_lineage` | One or more unique upstream/run identifiers, each with a SHA-256 digest. Include parent synthetic or source artifacts and transformations. |

`synthetic_quality_assessment` records assessor identity, rubric version,
assessment date, controlled evidence reference and checksum, sorted unique
registered source-file hashes, and their canonical corpus hash. The registry
checks those hashes against every currently registered file for the source.
Changing provenance, assessment, source membership, licence review, quality
review, or dataset class invalidates the prior authorization state; obtain new
reviews and three authority decisions.

## Stage 1 acceptance criteria

The version-1 assessment schema and registry enforce these declared,
evidence-backed metrics:

| Area | Gate |
|---|---|
| Corpus scale | At least 50 registered source files and 10,000 words. |
| Lexical diversity | At least 500 distinct words and distinct/total word ratio of at least 0.05. |
| Language/register diversity | At least 10 reviewed documents in each of `formal`, `plain_language`, `conversational`, and `community_variant`. The initial language scope remains English; this is register coverage, not multilingual authorization. |
| Domain coverage | At least 10 reviewed documents in each of `core_mental_health`, `wellbeing_and_coping`, and `help_seeking_and_support`. |
| Duplication | Exact duplicate rate at most 1%; near-duplicate rate at most 5%, measured at similarity threshold 0.9. |
| Contamination | At least one named, verified comparison corpus; exact overlap rate must be zero and near-overlap at most 1%. |
| Human quality and safety | At least 50 documents reviewed; quality score at least 80/100; safety score at least 90/100; zero critical safety issues. |
| Existing source-quality review | Existing 0–5 source dimensions must yield a score of at least 80/100. |

Preparation requires the named contamination references to match verified
prepared comparison-corpus identities, recomputes exact/near duplicate and
cross-corpus overlap rates using the normal screening pipeline, and fails if
observed rates exceed either the policy limit or the assessment's stricter
reported rate. The measured counts and rates are included in the prepared
manifest's processing configuration.

The linguistic-register, domain-coverage, word-count, and human quality/safety
scores are assessor-reported measurements, not claims independently computed
by the registry. Their evidence checksum must be available to the reviewers.
The existing source-quality assessment and clinical review remain mandatory.
Passing these numeric gates does not establish clinical truth, linguistic
competence, safety, rights, privacy, or readiness for pretraining.

## Approval, preparation, and revalidation

Use the established registry workflow; do not bypass `verify_prepared_dataset`
or directly create a manifest. The source schema is
[`corpus-source.schema.json`](../../configs/corpus-source.schema.json); the
prepared manifest uses schema v10 and includes synthetic metadata in its
signed source inventory and approval snapshot. The registry binds each
synthetic authority decision to a digest of the provenance and quality
assessment as well as the current licence review, source-quality review, and
dataset class. The prepared verifier rechecks the live registry snapshot and
all existing manifest, file-hash, provenance, split, and approval invariants.

The production tokenizer entry point remains
`train_tokenizer.py --dataset-dir <verified-prepared-dataset> --output <new-output>`.
It still verifies the prepared dataset and current `tokenizer_fitting`
approvals before fitting. Synthetic class authorization does not bypass the
trainer's configured composition requirements, evaluation, or any separate
production-readiness review.

The test registry helper permanently marks its tenant registry and generated
approval snapshots as test-fixture-only. Preparation and approval verification
reject those registries unless `PAMHA_ENVIRONMENT=testing`. Removing the
marker from a manifest does not help: revalidation against the marked registry
detects the mismatch. Test identities, test evidence, and test HMAC keys are
not production authorization.

## Migration and remaining human decisions

SQLite registries are migrated additively with synthetic metadata columns,
the synthetic-decision digest, a per-tenant test-fixture marker, and document
hashes on authority-decision records. Existing source classes, their
permissions, and existing records are not relabeled. Historical authority
decisions without recorded document hashes are stale and must be re-recorded;
the migration does not retroactively claim that reviewers approved a hash
which was not captured at decision time.
The prepared-dataset schema adds optional synthetic fields and an optional
test-fixture marker. Prior v9 releases do not satisfy the new document-hash
approval binding and must be reapproved and regenerated before training. A
synthetic corpus must be registered as a new source with complete provenance,
assessment, hashes, reviews, and fresh authority decisions; do not mutate an
existing non-synthetic source into this class.

Before any real synthetic corpus is prepared or tokenizer is fitted, accountable
reviewers must adopt this rubric, verify the assessor and evidence, decide the
generator/model's acceptability, confirm comparison-corpus suitability and
rights, and record genuine three-authority approval. This stage does not create
a generator, compute the assessor-reported semantic/quality metrics, authorize
real inputs, or run tokenizer training. Those remain explicit gates for later
stages.
