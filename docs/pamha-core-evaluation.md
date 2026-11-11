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
