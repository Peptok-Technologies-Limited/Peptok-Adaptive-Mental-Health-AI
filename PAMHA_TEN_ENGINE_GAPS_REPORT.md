# PAMHA Ten-Engine Implementation Gaps Report

## Executive summary

The ten exported engine classes are a mix of three central-model-backed
components and seven deterministic or injected-service adapters. They are not
ten independently validated or deployed clinical AI systems. The current
worktree's critical import-time defect was fixed during remediation: the
clinical and social-support engines now import the consent exception from its
defining module.

The implementations contain useful safeguards, including tenant-derived
identity, purpose/scope checks, consent gates, evidence-reference validation,
fail-closed provider behavior, and explicit non-diagnostic limitations.
Remediation has also added fail-closed RAG answer validation, a differentially
private enterprise release path with a required durable lifetime budget
ledger, request-cardinality limits, and more cautious longitudinal reporting.
These code changes do not establish clinical validity, calibrated uncertainty,
production provider availability, or end-to-end safety outcomes.

## Scope and validation

Reviewed all ten public engines in `src/pamha_core/intelligence/engines/`,
their shared request/response contracts, model-provider and recommendation
adapters, knowledge RAG, assessment instrument scoring, longitudinal analysis,
support-group service, and focused tests.

After the user selected "Fix all issues", corrected the import failure and
implemented the code-addressable remediations summarized below. Validation in
the repository virtual environment:

```text
Focused engine, RAG, and longitudinal tests: 104 passed
Ruff F/I checks for changed engine, RAG, state, and test files: passed
Full test suite: 690 passed, 5 skipped
git diff --check: passed
```

The initial focused run had failed collection in seven modules because
`ConsentVerificationUnavailable` was imported from the wrong module. That
failure is resolved. The full suite includes the latest enterprise budget and
threshold changes. No live clinical validation or production-provider
verification was performed.

## Engine-by-engine inventory

| Engine | What the code implements | Main gap / boundary |
|---|---|---|
| Assessment | Authenticated adapter to the assessment service; deterministic, versioned scoring can require clinical and psychometric approval references. | Scoring is not clinical interpretation; approved instruments and independent validity evidence must exist in the deployed registry. |
| Clinical | Consent- and clinical-role-gated request to create a provider-owned review artifact. | `completed` means an artifact was created, not that a qualified clinician reviewed or acted on it. |
| Emotion | Central-inference adapter with an allowed affect-label set, evidence-reference checks, and separate user-reported/model-inferred output. | Provider-reported uncertainty is not calibrated; no subgroup or language performance evidence is present. |
| Enterprise | Tenant-scoped numeric aggregation with unique-subject checks, approved metric ranges, Laplace noise, and a required durable lifetime privacy-budget ledger. | No concrete durable ledger is configured in this repository; the provider must be supplied and independently reviewed before releases are enabled. |
| Knowledge | Governed repository retrieval and consent-gated RAG with retrieved-context safety assessment and required post-generation answer validation. | No production validator is configured; answer generation fails closed until an appropriate validator is injected. |
| Longitudinal | Consent-gated state operations and deterministic trends, temporal counts, and configured Pearson associations with a 30-paired-day minimum. | Associations remain exploratory, are explicitly non-clinical, and have no statistical or clinical validation. |
| Reasoning | Central-inference adapter constrained to a small set of non-diagnostic relations and supplied evidence references, with a six-item evidence cap. | Model uncertainty is self-reported and uncalibrated. |
| Recommendation | Adapter to the existing heuristic recommendation service, which requires an external Safety decision and can route escalations. | Relevance is not clinical suitability or effectiveness; host routing receipts do not show human acknowledgement. |
| Risk | Adapter exposing current external risk decisions and routing escalations; it does not perform risk detection itself. | No configured assessor/router means unavailable; a routed receipt does not prove a human response. |
| Social support | Consent-gated support-group lookup; the existing service filters active, available, moderated groups and requires current safety/facilitator checks. | Eligibility and live availability depend on the configured catalog and its external checks; local tests do not establish a deployed directory. |

`model_providers.py` explicitly lists only mental-health knowledge, reasoning,
and emotion as centrally model-backed. Assessment, clinical review,
enterprise aggregation, longitudinal analysis, recommendations, risk, and
social support are deterministic/service-boundary implementations.

## Findings

Severity describes implementation or release risk; not every finding is an
exploitable vulnerability.

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|
| 1 | 🔴 CRITICAL | src/pamha_core/intelligence/engines/clinical.py; src/pamha_core/intelligence/engines/social_support.py | 8-12; 8-14 | RESOLVED: both engines import `ConsentVerificationUnavailable` from `pamha_core.consent`; the prior seven-module test collection failure no longer reproduces. | 10/10 |
| 2 | 🟠 HIGH | src/pamha_core/knowledge/rag.py | 23-68; 102-160 | PARTIALLY ADDRESSED: retrieved chunks now receive a safety assessment and generated answers require an `AnswerValidator` for safety and grounding. The system fails closed before generation if no validator is configured. A production validator is still absent, so successful answer generation is not operationally available by default. | 9/10 |
| 3 | 🟠 HIGH | src/pamha_core/intelligence/engines/enterprise.py | 116-137; 138-275; 302-345 | PARTIALLY ADDRESSED: aggregate releases now use Laplace noise, omit public cohort size, and require a durable store to atomically enforce cumulative lifetime epsilon and unique release IDs. No concrete durable store is configured here; release remains fail-closed without a provider and ledger meeting the contract. | 9/10 |
| 4 | 🟠 HIGH | src/pamha_core/intelligence/model_providers.py | 40-44 | The "ten engines" catalog should not be represented as ten AI models: only three IDs are wired to the central model-provider factory. The remaining seven are rule-based or injected-service adapters, and the repository does not establish that their production providers are live. | 10/10 |
| 5 | 🟠 HIGH | src/pamha_core/intelligence/engines/clinical.py; src/pamha_core/intelligence/engines/risk.py | 162-181; 185-194 | Workflow completion is limited to provider artifact/route receipt. The clinical response explicitly says human review is still required; risk explicitly says a routing receipt does not establish acknowledgement or response. No subsequent review/acknowledgement state is verified by these engines. | 10/10 |
| 6 | 🟡 MEDIUM | src/pamha_core/intelligence/engines/emotion.py; src/pamha_core/intelligence/engines/reasoning.py; src/pamha_core/intelligence/engines/assessment.py | 26-69; 22-106; 25-122 | RESOLVED: explicit cardinality bounds now apply to user-reported emotion labels, reasoning evidence, assessment capabilities, and assessment signals; the corresponding operation schemas also declare limits. | 9/10 |
| 7 | 🟡 MEDIUM | src/pamha_core/intelligence/orchestration.py; src/pamha_core/intelligence/contracts.py | 118-126; 91-96 | The operation deadline is cooperative: the orchestrator checks it before and after the synchronous handler, while the context exposes only remaining time. A provider call that blocks does not get interrupted at the deadline, so the HTTP request can remain occupied until the call returns. | 9/10 |
| 8 | 🟡 MEDIUM | src/pamha_core/state/analysis.py | 14-16; 264-309 | MITIGATED: associations require at least 30 paired days, use positive/negative/weak correlation labels rather than protective-effect language, and disclose that they are exploratory and not clinically validated or significance-tested. Statistical and clinical validation remain absent. | 9/10 |
| 9 | 🟡 MEDIUM | src/pamha_core/intelligence/model_providers.py; src/pamha_core/intelligence/engines/reasoning.py; src/pamha_core/intelligence/engines/emotion.py | 40-44; 124-145; 140-180 | MITIGATED: reasoning and emotion limitations now explicitly describe provider uncertainty as qualitative and uncalibrated. No calibration or subgroup-performance evidence is present. | 9/10 |

## Priority actions

1. Configure and independently review a production `AnswerValidator`; keep
   RAG generation fail-closed until then.
2. Implement and review a durable enterprise privacy-budget store; set
   approved epsilon parameters and verify the host's atomic lifetime accounting
   before enabling aggregate releases.
3. Enforce provider deadlines in each actual network/database adapter, where
   transport-specific cancellation and timeout behavior can be guaranteed.
4. Keep clinical review and crisis-routing status explicit as "artifact
   created"/"routed" until acknowledged workflow events are available.
5. Require independent clinical, safety, calibration, fairness, language, and
   live-provider evaluation before describing these engines as validated or
   production-ready.

## Positive controls observed

- Shared engine contexts derive tenant identity from the verified principal;
  subject-scoped calls require purpose-specific consent.
- Risk decisions are age-checked and missing/stale assessments fail closed.
- Recommendation generation fails when Safety is absent, invalid, or stale.
- Knowledge retrieval is constrained to the governed repository; generated
  answers must reference retrieved chunk IDs.
- Social-support search filters inactive/unavailable/unmoderated groups and
  requires current community-safety and facilitator checks in the existing
  service.
- Assessment scoring has no clinical cut-offs or interpretation by default and
  requires independent approval references before an instrument is marked
  approved.
