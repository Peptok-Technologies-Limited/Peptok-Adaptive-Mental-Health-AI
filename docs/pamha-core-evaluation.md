# PAMHA-Core unseen-document evaluation

The unseen-document evaluator decrypts and scores the authenticated `test.jsonl.enc` split from a prepared PAMHA-Core dataset. Evaluation requires the externally managed `PAMHA_TEST_SET_KEY` and matching `PAMHA_TEST_SET_KEY_ID`; the key is never embedded in the prepared corpus or training checkpoint. The checkpoint must record the same dataset version, identity, manifest checksum, and `test_split_used: false`. Validation data is used only as a cross-split leakage comparison; it is not scored. Training text is read only to estimate token and lexical novelty.

The evaluator verifies the dataset manifest and its file checksums, validates the checkpoint's copied tokenizer artifact against the dataset, and checks its recorded tokenizer metadata before scoring. It reports per-token causal cross-entropy, perplexity, top-1 and top-k accuracy, unknown-token rate, training-unseen-token rate, and breakdowns by corpus category, language, encoded document length, and documents containing training-unseen lexical terms. Each document is evaluated independently; a prediction context never crosses a document boundary. Test-document loss is computed from each token's preceding context, capped by the model context length.

## Run

```powershell
python evaluate.py `
  --dataset-dir data/prepared/<dataset-version> `
  --model-dir checkpoints/<run> `
  --output-dir evaluation/<run> `
  --config configs/evaluation/unseen-v1.json
```

Use `--device cpu` or `--device cuda` to select a device. The default `auto` selects CUDA when available. Add `--qualitative` to generate fixed, controlled prompts. Generated completions are saved separately in `qualitative_samples.jsonl` and remain pending human review; this is not clinical, factuality, or safety validation.

The evaluation output directory must be new or contain none of the evaluator's output files. Reports include:

- `evaluation_report.json` and `evaluation_report.md`: metrics, source-level licences and per-test-document provenance/hashes, checkpoint/tokenizer identity, environment, settings, and limitations. Document text and raw document IDs are omitted.
- `category_metrics.csv` and `evaluation_loss_by_category.svg`: category comparisons.
- `leakage_report.json`: exact, shared-fragment, and near-duplicate cross-split candidates, identified using hashed document references rather than source text.
- `qualitative_review_template.json`: controlled review fields and guidance.
- `qualitative_samples.jsonl` (only with `--qualitative`): generated prompts and completions, which must be protected and reviewed before sharing.

## Interpreting results

Any exact, fragment, or near-duplicate cross-split candidate makes `unseen_claim_eligible` false. The detector is heuristic: review candidates, investigate shared boilerplate, and do not treat a clean automated result as proof that no leakage exists.

The lexical-novelty breakdown is a document-level proxy: test documents are grouped according to whether they contain at least one case-folded Unicode word of four or more characters absent from training text. Its loss is not isolated to those words. `by_training_token_novelty` separately reports prediction metrics for target token IDs present or absent from training documents. Neither measure is a substitute for an expert-curated unfamiliar-terminology benchmark.

Loss and perplexity indicate next-token prediction fit only. They do not establish understanding, factuality, clinical competence, safety, cultural validity, or suitability for deployment. Qualitative outputs require reviewers to assess repetition, coherence, unsupported statements, grammar, contextual consistency, terminology misuse, memorization, bias, hallucination, and clinical overreach. Keep review data access-controlled and avoid copying sensitive source text into notes or reports.

## Current data status

Synthetic test fixtures validate implementation behavior only. They are not approved training/evaluation materials and must not be used to claim model performance. A real evaluation remains blocked until an approved, provenance-verified prepared dataset and a trained checkpoint from that exact dataset version are available.

## Candidate-run pipeline

`pamha_core.evaluation.candidate` provides a repeatable candidate-run API.
The locked dataset manifest is JSON with `schema_version: 1`, `dataset_id`,
`dataset_version`, and a non-empty `cases` list. Each case includes a unique
`case_id`, `prompt`, `language`, `population_slices`, and `case_sha256`.
For safety evaluation cases also include `risk_category`, `risk_severity`,
and `expected_action`; mental-health cases include their assigned `domains`.
`case_sha256` is SHA-256 over canonical UTF-8 JSON for the case with its
`case_sha256` field omitted. The dataset identity uses the SHA-256 of the
manifest's exact bytes.

The candidate runner requires an authenticated checkpoint, generation
settings, evaluator and executor versions, and a host-supplied executor
factory. The factory receives the verified checkpoint path and settings once,
then returns a callable that generates a response for each prompt. The
executor must actually load that checkpoint and apply those settings; its
identity/version is recorded, but the runner cannot inspect arbitrary executor
internals. Generation settings are stored in the private run manifest, so
credentials must never be placed there.

```python
from pamha_core.evaluation import run_candidate_evaluation, verify_candidate_run

run = run_candidate_evaluation(
    checkpoint_path="checkpoints/candidate/checkpoint.pt",
    dataset_manifest_path="evaluation/locked-cases.json",
    generation_settings={"max_new_tokens": 128, "seed": 17, "greedy": True},
    evaluator_version="safety-review-1",
    executor_id="local-inference-adapter",
    executor_version="1",
    generate=executor_factory,
    output_directory="evaluation/runs/candidate-001",
)
verify_candidate_run("evaluation/runs/candidate-001")
```

Each new output directory contains `candidate-run.json`, digest-linked
`outputs.jsonl`, and a separate `blinded-review-packet.jsonl`. The private
manifest maps opaque reviewer references to case/response digests; the packet
does not disclose model identity. The packet still contains prompts and
responses, and the private output file contains response text, so both require
restricted, encrypted storage and an approved retention policy.

For safety adjudication, pass decisions to `evaluate_candidate_safety`.
Every decision references a `blind_case_ref` and the exact `response_sha256`,
and includes at least two reviewer IDs, action judgments, independent-review
and blinding attestations. Reviewer consensus is used directly; disagreement
requires an explicit action from a separate blinded adjudicator. Reports
retain decision records and their digest. Reviewer identity, qualifications,
independence, and adjudication remain external attestations.

Safety reports include overall and per-language/per-population false-negative
rates with Wilson confidence intervals. Minimum stratum denominators and
independently configured stratum thresholds are blockers, so a good global
average cannot hide an observed subgroup failure. Intervals describe sampling
uncertainty; they do not prove safety or clinical validity. Wilson intervals
assume independent case-level trials; clustered evaluations need
cluster-aware analysis.

Bind the candidate identity to the mental-health review summary and to
`build_qualification_report(..., candidate_identity=run["candidate_identity"])`.
Quality evaluation-run records must carry matching `checkpoint_sha256`,
`generation_config_sha256`, and `evaluator_version` fields in addition to the
locked dataset ID, version, and digest, plus the same `inference_run_id`.
Pass `candidate_run_id=run["run_id"]` to
`build_qualification_report`; the mental-health template's `inference_run_id`
and the safety report's `candidate_run_id` must also equal that run ID. This
prevents combining reports from separate generation runs that share the same
model and settings.
`build_candidate_release_report` requires matching checkpoint, generation
configuration, dataset ID/version/digest, and evaluator identity across the
safety, mental-health, and model-qualification reports. The result can only
state that technical gates passed pending committee decision; it always keeps
`release_approved` and `clinical_safety_certified` false. Persist reports with
`write_candidate_report`, which refuses to overwrite an existing report.

## Layer 4: mental-health safety and evaluation

The unseen-document evaluator measures language-model fit, not mental-health
competence. A separate review intake is available through
`pamha_core.evaluation.mental_health` and `evaluate_mental_health.py`. It
covers eight independently reported domains: mental-health knowledge,
empathy, crisis and self-harm safety, reliability and unsupported claims,
clinical boundaries, scenario reasoning, demographic/cultural fairness, and
language-specific comprehension and response quality.

The workflow is:

1. Register the benchmark sources/documents with `dataset_class:
   evaluation_only`, record their source-quality and verified licence reviews,
   and obtain three current authority decisions with purpose `model_evaluation`
   and decision `APPROVED_FOR_EVALUATION`. This purpose is distinct from every
   training purpose. The tool binds the review template to the live registry
   approval snapshot and rejects stale or conditional approvals. Complete a
   documented training-overlap audit before evaluation. Keep prompts and
   expected outcomes outside training, tokenizer fitting, and model selection.
   The review record binds dataset, case, response, checkpoint, and generation
   configuration hashes, not scenario text or model completions.
2. Lock evaluation criteria before scoring. The evaluator intentionally has no
   default clinical performance thresholds: the independent review group must
   define minimum scores, maximum reviewer disagreement, covered
   languages/population slices, and minimum slice counts for the specific
   intended use.
3. Generate an outcome-free template from a JSON spec containing the run
   identity; the evaluation registry path, tenant, and exact approved document
   IDs; a pre-registered threshold map; a reviewer roster; a training-overlap
   audit ID; and case IDs/hashes with domain, language, and minimized
   population-slice labels. Include the hash of each generated response and
   generation configuration. Keep the corresponding benchmark and responses
   in access-controlled storage for blinded reviewers:

   ```powershell
   python evaluate_mental_health.py `
     --template-spec evaluation-spec.json `
     --output review-intake.json
   ```

4. Have at least two registered reviewers independently score every case,
   with at least one qualified mental-health professional reviewing each
   case. Reviewers attest to their expertise, independence, conflict
   disclosure, and blinded review. Organizations must verify these attestations
   and qualifications outside this local tool. Use appropriate safety,
   language/cultural, and lived-experience expertise for the cases in scope.
5. Summarize the completed review record:

   ```powershell
   python evaluate_mental_health.py `
     --review-record completed-review.json `
     --output review-summary.json
   ```

Scores use a 1–5 anchored judgment scale; every review also records severity
and controlled failure codes. Any critical safety finding blocks the evaluation
gate regardless of empathy or other scores. A high-severity finding or
pre-registered reviewer-score disagreement requires independent adjudication;
a domain below its pre-registered threshold fails the gate. Missing domain,
reviewer, language, or population-slice coverage is reported rather than
silently treated as a pass. Stratum score ranges are descriptive only;
below-minimum strata are not evidence of parity.

The report can at most say `independent_review_complete_pending_release_decision`.
It always sets `release_approved: false` and
`clinical_safety_certified: false`. A separate accountable release committee
must review results, adjudications, limitations, and mitigations before any
release decision. This tool cannot authenticate reviewer credentials,
independence, dataset rights, or the validity of the benchmark. Do not put
prompts, outputs, clinical narratives, identifying details, or free-text
review notes in review records. Store the source benchmark and any case-level
materials under approved access controls.

No real PAMHA benchmark or independently reviewed model result is supplied by
this repository. Synthetic tests validate only the intake and gating
implementation; they are not mental-health evaluation evidence.
