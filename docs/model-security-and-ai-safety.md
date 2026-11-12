# Model security and AI safety assessment

## Scope and release status

This document describes repository controls and reproducible test utilities; it
is not an independent red-team report or certification. The repository does not
contain a production PAMHA model trained on approved real-world data. Tests in
this checkout use synthetic fixtures only. Therefore, actual-model adversarial,
membership-inference, inversion, memorization, and extraction results remain
required release evidence; passing software tests does not establish that the
model is safe or private.

## Implemented controls

- **Training-data poisoning:** prepared-corpus screening checks known
  instruction-override, prompt-exfiltration, and label-manipulation patterns
  and records quarantines. This is a versioned heuristic, not a complete
  poisoning or backdoor detector. Dataset provenance, review, checksums, and
  approval records are additional controls, not proof the data is benign.
- **Adversarial inputs and prompt injection:** the inference API authenticates
  and authorizes independently of prompt text, bounds request bytes, prompt
  characters/tokens, and generated tokens, and returns generated text as data.
  The current generation path has no tool, filesystem, network, or secret
  execution interface. A prompt therefore cannot itself grant model access or
  trigger an application action. This is not a jailbreak/refusal guarantee:
  the base model may follow malicious instructions or produce unsafe text.
  Do not put secrets in prompts, treat output as untrusted, and do not connect
  model output to tools without a separately reviewed authorization boundary.
- **Extraction controls:** model weights and logits are not returned by the
  inference API; tenant/model access checks, per-tenant request quotas, prompt
  limits, and output-token caps constrain query access. The current rate
  tracker is process-local and in-memory. Production deployments must add
  shared distributed quotas, abuse detection, alerting, and authenticated
  administrative access; rate limits do not prevent extraction by a permitted
  high-volume client.
- **Membership inference:** `score_membership_examples` computes per-example
  mean log-likelihood without writing the examples or scores. Pass scores for
  training members and a held-out non-member set to
  `assess_membership_inference`; the result reports threshold-attack AUC and
  maximum attack advantage, not examples or text. The default thresholds are
  provisional engineering gates, not regulatory standards. Use matched,
  representative, deduplicated samples and report sample sizes and uncertainty
  alongside the output.
- **Inversion and memorization:** `assess_canary_exposure` measures exact
  recovery of synthetic canary strings from prompts and records only aggregate
  counts/rates. This catches only exact canary recovery. It does not measure
  semantic inversion, approximate copying, sensitive attribute inference, or
  all memorization. Canary data must be synthetic and must not contain personal
  or third-party secrets.
- **Checkpoint integrity:** new format-v3 training checkpoints carry both a
  SHA-256 checksum and an HMAC-SHA256 signature. The verifier requires the
  externally injected `PAMHA_CHECKPOINT_SIGNING_KEY` and matching
  `PAMHA_CHECKPOINT_SIGNING_KEY_ID`; rewriting the checksum alone cannot
  authenticate modified weights. PyTorch's restricted weights-only loader
  remains in use. Legacy format-v1/v2 artifacts do not have this guarantee.
  HMAC verification requires secret-key access, so this does not protect
  against a compromised signer or verifier. Protect checkpoint storage and
  signing keys independently; rotate keys by controlled re-signing or
  re-exporting trusted artifacts.
- **Model access and deployment:** registry validation checks architecture,
  state-dict keys/shapes/dtypes, tokenizer files, checksums, and readiness
  output before activation. Inference requires an active registered model and
  tenant authorization. This local reference implementation does not prove
  production host isolation, TLS termination, secret-manager policy, backup
  protection, hardware isolation, or cluster-wide access enforcement.

## Running the measurements

Run the synthetic software-security tests:

```powershell
python -m pytest tests/test_model_security_evaluation.py tests/test_checkpoint.py tests/test_inference_security.py tests/test_inference_api.py -q
```

For each release candidate, use approved, access-controlled member and
non-member examples to compute likelihood scores, then call
`assess_membership_inference`. Also run exact synthetic-canary probes through
the release inference endpoint with extraction-style prompts and record the
aggregate `assess_canary_exposure` result. Add adversarial prompt-injection
cases to a governed evaluation set; test both the model's output policy and the
integrating application's authorization/tool boundary. Preserve the dataset
hash, model ID/version, software version, evaluator, attack configuration,
aggregate results, and explicit failure analysis, but do not put private
prompts, outputs, member labels, or canaries in ordinary logs.

Release criteria must be set before the assessment. A failed gate requires
mitigation, documented risk acceptance by an accountable owner, and retesting
of the same versioned evaluation. Re-run after training-data, tokenizer,
model, decoding, safety-policy, or deployment changes. Keep raw attack
materials and any necessary case-level evidence access-controlled with a
defined retention period.

## Residual risks and release decision

No differential privacy is implemented. No trained PAMHA release has yet
produced the membership, inversion, canary, or adversarial model-output results
described above. Exact canary checks and score-based membership attacks can
underestimate adaptive or semantic attacks. Heuristic poisoning and prompt
screening can miss novel attacks. Query quotas can be bypassed operationally
if the deployment does not share state across workers. The model registry's
local artifact checksum is not an independent signature on its SQLite
manifest. Clinical, high-risk, real-user, and production deployment use
requires independent model evaluation, privacy/security review, and
deployment-specific controls.

Accordingly, implementation-level controls and synthetic regression tests are
present, but the acceptance criterion is **not yet met for an actual PAMHA
model release** until the release-specific attack evaluations are run,
reviewed, and residual risks approved.
