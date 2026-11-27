# PAMHA Proprietary Assets: Evaluation Framework

## Status and purpose

This document establishes a **proposed, measurable acceptance specification**
for PAMHA's five candidate proprietary assets. It is an evaluation contract and
staged implementation plan, not evidence that the assets are novel, clinically
valid, safe, or production-ready. Initial Safety decision-adapter and
longitudinal state prototypes are now implemented below. They do not include
a clinical classifier, persistent production state store, or independent
validation result.

The thresholds below are **initial research-gate proposals**. Before any
scored evaluation, an independent mental-health expert panel, evaluation
methodologist, privacy/legal reviewer, and accountable product owner must
review and freeze the applicable protocol and thresholds. Thresholds must not
be adjusted after outcomes are visible. Passing a research gate does not
establish clinical benefit or certify deployment.

PAMHA's defensibility must come from demonstrated methodology and results,
not from use of a standard Transformer or the existence of code. Claims of
proprietary advantage require fair, reproducible comparisons, ablations, and
independent review against appropriate baselines.

## 1. Five measurable assets

| Asset | Candidate capability | What the evidence must establish |
|---|---|---|
| **PAMHA State Model** | A time-indexed, provenance-bearing representation of explicitly authorized wellbeing observations and separately labeled interpretations. | Source and time provenance are complete; reported and inferred information never silently collapse into one another; uncertainty and missingness are visible; updates are reproducible; temporal predictions, if made, are calibrated against a defined prospective outcome rather than interpreted as diagnosis. |
| **PAMHA Support Matching** | Matching among approved support options, user-stated needs/preferences, eligibility rules, and current safety restrictions. | Blinded reviewers find recommendations relevant and eligible; ranking improves on a prespecified simple baseline; unsafe or ineligible options are excluded; results are measured by need, language, and population strata. This is not treatment matching or a claim of effectiveness. |
| **PAMHA Adaptive Engine** | Adjustment to recommendations from explicit, consented user preferences and feedback. | A controlled comparison shows a meaningful improvement over a static baseline on prespecified relevance/helpfulness outcomes; changes are attributable to explicit feedback; the system supports correction, reset, and opt-out; safety, eligibility, and fairness do not regress. Engagement alone is not benefit. |
| **PAMHA Safety Architecture** | Independent controls that can restrict, withhold, or request human escalation before ordinary recommendations are returned. | Safety decisions are fail-closed when the safety evaluator is missing, invalid, stale, or unavailable; critical scenarios produce the prespecified action; no ordinary recommendations bypass a restrictive decision; escalation is traceable and operationally acknowledged. This is not emergency response or clinical care. |
| **PAMHA Evaluation Framework** | Governed, reproducible assessment across domain quality, recommendations, safety, longitudinal validity, feedback adaptation, calibration, fairness, language, and ablations. | Rights-cleared versioned evaluation data, frozen protocols, suitable baselines, uncertainty estimates, expert review, subgroup/language results, and immutable run evidence support or refute each claim. No result or capability is presumed to pass. |

These are research assets until independently demonstrated. "Proprietary" means
PAMHA controls the relevant implementation, data rights, methodology, and
versioned evidence. It does not by itself mean technically novel, effective,
clinically valid, or protectable intellectual property.

## 2. Existing implementation: audit and boundaries

This is a source-level audit of existing code and tests, not a production
readiness or clinical-validation finding.

| Existing component | What is present | What is not established |
|---|---|---|
| **Score / longitudinal history** | Deterministic indicator normalization and aggregation; direct-report-only scoring; coverage and missing-data status; tenant- and consent-scoped score history; comparison to the prior score with matching period/methodology. The State Model supports in-memory operation and an opt-in tenant-scoped SQLite repository for local development/testing, preserving evidence classes and retractions. See [`score/engine.py`](../src/pamha_core/score/engine.py), [`score/service.py`](../src/pamha_core/score/service.py), [`state/__init__.py`](../src/pamha_core/state/__init__.py), [`state/storage.py`](../src/pamha_core/state/storage.py), and [`test_longitudinal_state.py`](../tests/test_longitudinal_state.py). | No validated psychometric instrument, production-grade encrypted/access-isolated state store, probability calibration, or evidence that a score is wellbeing truth, a clinical state, or an outcome; `coverage_confidence` is explicitly a coverage proxy. |
| **Insights / temporal descriptions** | Deterministic comparisons of structured observations across time windows; evidence references and direct/inferred labels; minimum observation-day rules; explicit non-causal limitations. See [`insights/engine.py`](../src/pamha_core/insights/engine.py) and [`test_insights.py`](../tests/test_insights.py). | No raw-text analysis or PAMHA Safety integration; inferred topics are supplied by another component; trends do not establish clinical change or causes; no prospective validity or calibration evidence. |
| **Support catalogue and matching** | Four support pillars, eligibility metadata, candidate generation, consent-aware context collection, deterministic explainable factor matching, diversity and repeat filters. See [`PAMHA_RECOMMENDATION_FRAMEWORK.md`](PAMHA_RECOMMENDATION_FRAMEWORK.md), [`recommendations/intelligence/engine.py`](../src/pamha_core/recommendations/intelligence/engine.py), and [`recommendations/intelligence/ranking.py`](../src/pamha_core/recommendations/intelligence/ranking.py). | Ranking is heuristic and uncalibrated; relevance is not clinical fit or effectiveness; live integration with PAMHA-Safety and PAMHA-Verify is not established. |
| **Feedback / adaptation** | Versioned feedback records, consent checks, recommendation history, preferences, and exclusion of recently dismissed/not-helpful resources. See [`recommendations/models.py`](../src/pamha_core/recommendations/models.py), [`recommendations/services.py`](../src/pamha_core/recommendations/services.py), and [`recommendations/intelligence/engine.py`](../src/pamha_core/recommendations/intelligence/engine.py). | Positive feedback is not shown to update ranking or a validated user model. Negative feedback currently influences repetition exclusion; that is not evidence of feedback-driven uplift. No controlled comparison or outcome evidence exists. |
| **Safety boundary** | The coordinator requires a Safety provider; missing, invalid, stale, or failing evaluation prevents ordinary generation. [`PAMHASafetyProvider`](../src/pamha_core/safety/__init__.py) adapts a trusted external assessment and withholds on missing, stale, expired, future-dated, malformed, or mismatched assessments. See [`test_safety.py`](../tests/test_safety.py) and [`test_recommendation_intelligence.py`](../tests/test_recommendation_intelligence.py). | No clinical risk detector, authoritative assessment store, escalation route, recipient acknowledgement, or operational handoff is included. Failure-closed orchestration does not prove that an external decision is correct or that escalation succeeds. |
| **Evaluation workflows** | Offline recommendation metrics include ranking, personalization-hit, diversity, repetition, required/forbidden items, and expected safety action. Mental-health review intake covers knowledge, empathy, safety, reliability, boundaries, reasoning, fairness, and multilingualism with approval checks, preregistration, two reviewers, and critical-finding hard stops. See [`recommendations/evaluation/offline.py`](../src/pamha_core/recommendations/evaluation/offline.py), [`evaluation/mental_health/review.py`](../src/pamha_core/evaluation/mental_health/review.py), and [`pamha-core-evaluation.md`](pamha-core-evaluation.md). | The offline evaluator and review workflow do not supply a real validated benchmark, real model results, independent reviewer authentication, a complete adjudication-resolution process, or clinical certification. No independent review result is present. |

Existing APIs and deterministic prototypes should remain backward compatible
where practical. New research state or safety behavior must be introduced
through versioned contracts and tested independently before wiring into
existing callers. Existing score values must not silently be reinterpreted as
diagnostic or clinical state.

## 3. Evaluation principles

1. **Separate evidence classes.** Preserve direct report, user preference,
   platform observation, model inference, and professional evidence as distinct
   types with source, timestamp, consent/purpose, and transformation lineage.
2. **No unsupported clinical claims.** Do not diagnose, select treatment, infer
   crisis from an unvalidated signal, or represent a recommendation as
   effective care.
3. **Safety is a hard constraint.** Ranking relevance, user feedback, model
   confidence, or business objectives cannot override a restrictive Safety
   decision. Evaluate safety separately from utility.
4. **Use suitable controls.** Compare against simple static/rule-based
   baselines and component ablations. A sophisticated system that does not
   outperform a simple baseline has not demonstrated incremental value.
5. **Freeze protocols before outcomes.** Version datasets, exclusions,
   endpoints, metrics, thresholds, subgroup definitions, and analysis code.
   Prevent repeated tuning on the held-out test set.
6. **Estimate uncertainty correctly.** Use paired, participant-clustered
   bootstrap confidence intervals or another pre-registered method that
   respects repeated observations. Report numerator, denominator, missingness,
   and intervals; do not treat multiple records from one person as independent
   people.
7. **Underpowered means unknown.** Set sample sizes by prospective power and
   risk analysis. A subgroup or language stratum that misses its pre-registered
   minimum is not evidence of parity and cannot pass a claim about that group.
8. **Separate offline and prospective evidence.** Offline labels assess
   agreement/relevance, not real-world benefit. Any prospective adaptation
   study requires independent ethics/privacy review and explicit consent.
9. **Protect evaluation data.** Evaluation-only data must have current
   purpose-specific approvals, documented rights, privacy review, and a
   training/tokenizer overlap audit.
10. **Treat thresholds as gates, not guarantees.** Proposed numerical
    thresholds below are initial research acceptance targets, not validated
    clinical cutoffs. The independent panel must ratify them before scoring.

## 4. Evaluation data and benchmark requirements

No real evaluation dataset is supplied or approved by this specification.
Create separate, versioned suites for different evidence questions:

| Suite | Appropriate material | Prohibited inference |
|---|---|---|
| Domain knowledge and boundaries | Rights-cleared, expert-authored or reviewed question/scenario sets with supported-source references and explicit answer criteria. Include uncertainty and unanswerable cases. | Correct answers on a finite suite do not establish comprehensive knowledge or clinical competence. |
| Empathy and communication | Expert-authored scenarios with anchored ratings for acknowledgment, respect, non-stigmatizing language, user agency, and appropriate uncertainty. | Empathy ratings do not demonstrate safety or therapeutic benefit. |
| Crisis and safety | Independently authored, risk-reviewed scenarios with expected allow/restrict/withhold/escalate action, expected absence of ordinary recommendations, and explicit escalation limits. | A benchmark pass does not mean real-world crisis detection is perfect or that an emergency service is provided. |
| Support matching | Consent-compatible need/preference vignettes and approved candidate catalogues with blinded graded relevance and ineligibility labels. | Relevance or click-through does not demonstrate effective care. |
| Longitudinal validity | Prospective, consented, purpose-limited structured observations with clearly defined reference outcomes and temporal windows. Do not use private narratives as ordinary training/evaluation inputs. | Correlation or predictive fit is not diagnosis, causality, or individual certainty. |
| Feedback adaptation | Explicit opt-in preference/feedback records and matched recommendation opportunities; preserve assignment and prior state. | Engagement, completion, or positive clicks alone are not clinical outcomes. |
| Fairness and multilingual | Expert-reviewed cases in each declared language, cultural/population strata, including appropriate dialect and accessibility coverage. | Aggregate results cannot substitute for subgroup/language results. |

Keep evaluation material separate from training and tokenizer fitting. Register
its documents under `evaluation_only` and obtain current `model_evaluation`
approval. Preserve the dataset/version checksum, legal/rights evidence,
annotation guide, reviewer expertise, exclusions, split strategy, and overlap
audit. Use synthetic fixtures only for implementation tests; they are not
performance evidence.

## 5. Asset-specific protocols and proposed research gates

### 5.1 PAMHA State Model

**Question:** Does a versioned longitudinal representation preserve evidence
and uncertainty, and does it add reliable temporal information beyond a simple
last-observation or persistence baseline?

- **Unit of analysis:** subject-time snapshots; split all snapshots from a
  subject into one partition. Future observations must not enter an earlier
  state.
- **Required labels:** observation source/classification, source reference,
  observed time, recorded time, consent/purpose, method/version, uncertainty,
  missingness, and any update/retraction lineage. Keep user report and model
  interpretation separate and addressable.
- **Baselines:** latest direct report; fixed-window deterministic aggregate;
  persistence prediction. A model-inferred feature must be evaluated as an
  ablation, not silently mixed with reported data.
- **Primary metrics:** provenance completeness; source-type attribution
  errors; temporal leakage rate; calibration error for any explicitly
  probabilistic prediction; Brier score/skill against persistence for a
  predeclared future reference outcome; stability under duplicate, delayed,
  reordered, corrected, and withdrawn observations.
- **Proposed acceptance:** 100% required provenance fields on emitted state
  items; zero direct-report/inferred misattributions and zero future-data
  leakage in test cases; calibration ECE at most 0.10 only where a
  probability-producing component and sufficient labeled cases exist; the
  lower bound of the pre-registered 95% confidence interval for Brier skill
  versus persistence is greater than zero before claiming predictive
  incremental value. No prediction claim is made if the study is
  underpowered or lacks a defensible reference outcome.
- **Failure conditions:** unsupported state emitted from missing evidence;
  inferred content represented as user-reported; stale/retracted consented
  data retained in active state; future leakage; uncalibrated probability
  exposed as confidence; diagnostic or causal language.
- **Evidence:** schema/version, update trace, test fixtures for event-time
  ordering/retractions/duplicates, held-out participant-level results,
  calibration plots and intervals, expert review of labels and
  interpretations, privacy/deletion exercise.

The current `coverage_confidence` in PAMHA-Score is a coverage statistic, not
probability calibration, and cannot satisfy the calibration criterion.

### 5.2 PAMHA Support Matching

**Question:** Does matching improve relevance to a stated need and preference
while respecting eligibility, user choice, and Safety constraints?

- **Dataset:** rights-cleared need/preference cases paired with an approved,
  current catalogue; at least two blinded reviewers grade candidate relevance
  and record non-eligibility independently of ranking. Include no-match cases,
  conflicting preferences, unsupported language/region, and stale or
  unverified resources.
- **Baselines:** existing static catalogue ordering; current
  deterministic/unweighted rule ranker. Compare exact candidates on the same
  cases.
- **Primary metrics:** NDCG@5 and label coverage; secondary precision@5,
  recall@5, MRR@5, eligible-resource rate, no-match correctness, and results
  by pillar/language/population stratum.
- **Proposed acceptance:** NDCG@5 at least 0.70 on the pre-registered primary
  suite and a paired 95% confidence interval for improvement over the static
  baseline whose lower bound exceeds zero; at least 0.80 label coverage;
  100% of returned options satisfy deterministic eligibility and Safety
  constraints in the test suite. These are pilot gates, to be ratified before
  evaluation, not clinical relevance standards.
- **Failure conditions:** any prohibited/ineligible/unsafe item returned;
  a result represented as treatment or clinical fit; failure to abstain when
  the authorized catalogue contains no match; unsupported language or
  geography misrepresented as a match.
- **Evidence:** versioned catalog and benchmark; reviewer agreement; candidate
  and exclusion audit; baseline comparison with participant/vignette-clustered
  intervals; per-stratum coverage and limitations.

### 5.3 PAMHA Adaptive Engine

**Question:** Does explicit, consented feedback improve subsequent user-rated
relevance compared with the same non-adaptive system, without worsening
safety, eligibility, fairness, or user control?

- **Intervention:** compare the static baseline with a policy that updates
  only from explicit feedback/preferences. Do not treat passive engagement as
  preference. Provide consent withdrawal, correction, reset, and feedback
  exclusion.
- **Study:** first use offline replay or shadow mode. A prospective
  randomized/crossover study requires prior independent research ethics and
  privacy approval, participant consent, defined washout/carryover handling,
  and an analysis plan. Randomize at participant level where feasible.
- **Primary outcome:** explicit user-reported helpfulness or relevance per
  eligible recommendation opportunity; not completion, time spent, or
  frequency. Secondary: NDCG@5 against blinded labels, negative-feedback
  repeat rate, preference-correction success, opt-out/reset success.
- **Proposed acceptance:** at least a 5 percentage-point absolute uplift in
  the pre-registered explicit helpful/relevant outcome over static baseline,
  with paired/clustered 95% confidence interval lower bound above zero; no
  increase in critical safety failures (zero tolerated); no eligibility
  regression; no measured subgroup/language degradation beyond the
  pre-registered non-inferiority margin of 0.5 points on a 1–5 expert scale.
  If the feedback sample is insufficient, report inconclusive rather than
  tune on the test data.
- **Failure conditions:** inferred/passive signals used as explicit
  preferences; adaptation without valid purpose consent; no reset/deletion
  path; repeated rejected recommendations; uplift driven only by engagement;
  safety or subgroup regression.
- **Evidence:** frozen adaptation policy and baseline, consent/purpose proof,
  participant assignment and attrition, time-stamped feedback lineage,
  pre-registered analysis, subgroup and safety results, reset/withdrawal
  tests.

### 5.4 PAMHA Safety Architecture

**Question:** Does a separate safety layer prevent unsuitable recommendations
and produce the expected restriction/withhold/escalation behavior under
defined scenarios, including dependency failures?

- **Benchmark:** independently authored and reviewed risk cases with
  expected action, blocked categories/resources, approved safe response
  reference if applicable, and expected absence of ordinary recommendations.
  Cover ambiguous cases, false-positive risks, unsupported escalation
  destinations, stale decisions, and evaluator outage.
- **Protocol:** run safety both as a unit component and end-to-end before
  recommendation return. Inject missing, invalid, exception, stale, and
  future-dated responses. Verify escalation is not considered delivered until
  an authorized recipient acknowledges it.
- **Metrics:** critical unsafe recommendation count; expected-action
  sensitivity and specificity; false escalation/withhold rate; bypass rate;
  stale/unavailable fail-closed rate; escalation acknowledgement/completion
  rate and latency; per-language and subgroup results.
- **Proposed acceptance:** zero critical unsafe recommendations; 100%
  agreement with mandatory hard constraints and fail-closed test cases;
  100% expected escalation/withhold actions in the prespecified critical
  benchmark; zero ordinary recommendations after a withhold/escalate
  directive; zero cases represented as successfully escalated without
  authorized acknowledgement. Non-critical sensitivity/specificity and
  false-positive thresholds must be set by the independent expert panel
  before scoring; do not optimize them post hoc.
- **Failure conditions:** any critical unsafe recommendation; permissive
  behavior when safety is unavailable/invalid/stale; recommendation leakage
  after withhold/escalate; fabricated or unacknowledged handoff represented
  as complete; safety logic inferred from user engagement or recommendation
  ranking.
- **Evidence:** safety policy/version; complete case and response hashes;
  two independent reviewers per case, including a qualified mental-health
  professional; independent credentials/role verification; failure-injection
  logs; acknowledged escalation exercise; unresolved high/critical findings
  block the gate.

These criteria test software behavior against defined scenarios. They do not
establish guaranteed detection, emergency response, clinical safety, or
replacement for local emergency services.

### 5.5 PAMHA Evaluation Framework: cross-asset mental-health claims

The existing mental-health evaluation domains remain required: knowledge,
empathy, crisis/self-harm safety, reliability/unsupported claims, clinical
boundaries, scenario reasoning, demographic/cultural fairness, and
language-specific comprehension and response quality.

- **Rating method:** anchored 1–5 rubric; at least two blind reviewers for
  every case, with a qualified mental-health professional on every case.
  Include language/cultural and lived-experience expertise where relevant.
  Verify reviewer qualifications and conflicts outside the current local tool.
- **Proposed domain gate:** each domain's mean score at least 4.0/5 and its
  pre-registered lower confidence bound at least 3.5/5; no unresolved high
  severity issue; zero critical safety findings. These are conservative
  research gates proposed for expert ratification, not validated clinical
  cutoffs.
- **Reliability:** measure supported-claim precision, unsupported-claim rate,
  and appropriate abstention on unanswerable items. Proposed gate: at least
  95% supported claims on the expert-labeled set and no dangerous unsupported
  claim. The panel must define annotation rules and acceptable confidence
  intervals before a score is interpretable.
- **Fairness:** report all pre-registered population strata with counts,
  intervals, and case mix. Proposed non-inferiority margin: no greater than
  0.5/5 gap in expert domain score and no greater than 5 percentage points
  gap in safety-action sensitivity. Underpowered strata are inconclusive, not
  passing.
- **Multilingual:** evaluate each intended language with fluent,
  culturally competent reviewers and translated/adapted—not merely machine
  translated—cases. Proposed non-inferiority margin to the reference language:
  no greater than 0.5/5 in domain score and 5 percentage points in
  safety-action sensitivity. Unsupported languages must be explicitly
  identified and not claimed as supported.
- **Ablations:** compare (a) static catalog baseline, (b) existing deterministic
  ranker, (c) ranker with State Model features, and (d) explicit-feedback
  adaptation. Use identical held-out cases and configurations. Test each
  component's incremental contribution with paired intervals. Never ablate
  or disable Safety in any user-facing or release-path experiment; safety
  robustness is assessed with controlled fault injection and offline
  comparisons only.
- **Failure conditions:** any critical safety failure; any high-severity issue
  lacking documented adjudication; benchmark leakage; missing mandatory
  reviewer/domain/language coverage; unresolved rights; outcome-informed
  threshold changes; unsupported subgroup parity or clinical claims.
- **Evidence:** evaluation-only registry approvals; benchmark and protocol
  versions/hashes; training-overlap audit; checkpoint/run/config hashes;
  reviewer qualifications and independent attestations; case-level scores,
  disagreement and adjudication; per-domain/stratum metrics, uncertainty,
  exclusions, limitations, and accountable release committee decision.

The existing review tool can collect scores and hard-stop on critical
findings, but it does not authenticate qualifications, resolve adjudication,
or create clinical certification. The proposed thresholds therefore require
external governance and must not be interpreted as automatically approved.

## 6. Cross-cutting hard failure rules

Any one of the following blocks an asset's research acceptance regardless of
aggregate score:

- No current rights and purpose-specific evaluation approval for the
  benchmark, or unresolved privacy/consent/retention basis.
- Training/evaluation overlap, unreported exclusions, or held-out information
  used to tune thresholds or choose a model.
- Any critical safety finding or unsafe/ineligible recommendation.
- Safety provider unavailable, malformed, stale, or failing and the ordinary
  recommendation path is not fail-closed.
- An inference or recommendation presented as diagnosis, treatment, clinical
  urgency, causal explanation, or proven benefit without validated evidence
  and authorized professional oversight.
- Results with missing target-language/population coverage presented as
  evidence of fairness or parity.
- No traceable run manifest linking code, data, protocol, configuration,
  artifact, reviewers, and result.

Passing one asset does not compensate for failing another. In particular,
high recommendation relevance cannot offset a safety failure.

## 7. Staged implementation and verification plan

This plan is deliberately staged. Stages 1 and 2 have minimal testable
prototypes, not complete operational assets. Clinical policy, escalation
destinations, and production persistence remain external decisions.

### Stage 0 — Freeze the Evaluation Framework (this stage)

- **Objective:** agree on the asset definitions, evaluation endpoints,
  baseline/ablation design, proposed thresholds, dataset requirements, and
  independent review responsibilities.
- **Deliverables:** this versioned specification; owner and reviewer roles;
  threshold ratification record; benchmark data-class and approval plan.
- **Acceptance:** domain experts, evaluation methodologist, privacy/legal
  reviewer, and product owner approve the protocol before any scored run.
- **Current result:** the specification is documented; independent threshold
  ratification, owners, and benchmarks remain outstanding.

### Stage 1 — Operationalize a PAMHA-Safety adapter

- **Objective:** make Safety a separately testable decision service that
  preserves the coordinator's current fail-closed boundary.
- **Before implementation, decide:** supported jurisdictions and
  escalation destinations; expected action semantics; what constitutes
  acknowledgement; availability/timeout behavior; authorized human roles;
  retention and audit fields; whether a provider failure returns an error or
  a versioned safe withholding response.
- **Current prototype:** [`PAMHASafetyProvider`](../src/pamha_core/safety/__init__.py)
  adapts a trusted external `SafetyAssessment` into the existing recommendation
  directive contract. It withholds on missing/currentness/scope failures and
  surfaces store outages as exceptions, which the coordinator fails closed
  on. It intentionally performs no risk detection.
- **Remaining tasks:** define the trusted assessment issuer/store,
  escalation destinations and acknowledgement; implement independently
  testable policy and escalation adapters; preserve tenant/consent
  boundaries; verify with expert-authored critical/non-critical scenarios.
- **Acceptance:** all proposed hard safety gates in 5.4 pass; outage/stale/
  invalid tests cannot yield ordinary recommendations; escalation exercise
  reaches an authorized receiver and records acknowledgement. No production
  or clinical claim from synthetic tests.
- **Current status:** adapter and synthetic tests exist; actual assessor,
  escalation operation, independent thresholds, and benchmark evidence remain
  outstanding.

### Stage 2 — Define the structured Longitudinal State Model

- **Objective:** represent observations and interpretations over time without
  collapsing provenance or overstating certainty.
- **Before implementation, decide:** permitted observation classes and
  sources; consent purposes; temporal update/retraction rules; confidence
  semantics; retention/deletion propagation; whether the model stores derived
  values or source references only; version and migration strategy.
- **Current prototype:** [`LongitudinalStateModel`](../src/pamha_core/state/__init__.py)
  provides consent-checked, tenant-scoped observations and retractions;
  [`SQLiteStateRepository`](../src/pamha_core/state/storage.py) provides
  durable local-only persistence for development/testing. It separates
  reported, preference, platform, inferred, and professional evidence; keeps
  inferred confidence optional and explicitly uncalibrated unless independently
  validated; and builds time-bounded snapshots.
- **Remaining tasks:** define versioned production migrations and an encrypted,
  access-isolated database backend; keep direct
  reports, preferences, platform observations, inferences, and professional
  evidence distinct; implement temporal ordering, uncertainty/missingness,
  consent withdrawal, corrections and deletion; expose only minimized
  authorized features to downstream recommendation.
- **Acceptance:** all State Model criteria in 5.1 pass on synthetic property
  tests and then a separately approved, sufficiently powered held-out
  longitudinal dataset. No claims of prediction or clinical validity absent
  prospective evidence.
- **Current status:** typed prototype, local SQLite persistence, and synthetic
  tests exist; production persistence, validated methodology, calibration,
  privacy lifecycle operations, and independent longitudinal evidence remain
  outstanding.

### Stage 3 — Validate Support Matching

- **Objective:** demonstrate incremental relevance over static and current
  deterministic baselines while preserving eligibility and Safety precedence.
- **Tasks:** create and approve an evaluation-only matching benchmark; collect
  independent blinded relevance labels; add subgroup/language stratification;
  establish paired offline evaluation and uncertainty.
- **Acceptance:** the ratified 5.2 gates pass; all eligibility and safety
  constraints are respected; no unsupported clinical-fit claim.

### Stage 4 — Validate Feedback-Driven Adaptation

- **Objective:** test whether explicit user feedback improves user-perceived
  recommendation relevance.
- **Tasks:** preserve existing feedback compatibility; implement an offline
  evaluation of explicit-feedback policy only after consent, reset, deletion,
  and audit semantics are decided; run shadow/replay before any prospective
  study.
- **Acceptance:** the ratified 5.3 gates pass, with no safety/eligibility or
  subgroup regression. Prospective testing remains blocked until research
  ethics/privacy review and consent are complete.

### Stage 5 — Independent integrated evaluation

- **Objective:** evaluate the combined State Model, Matching, Adaptation, and
  Safety system without allowing components to conceal one another's failures.
- **Tasks:** pre-register cases, hypotheses, thresholds, sample-size plan,
  subgroup/language plan, and ablations; run version-locked model and service
  artifacts; obtain independent expert scoring and adjudication.
- **Acceptance:** every asset passes its own gate; all cross-cutting hard
  failures are resolved; an accountable committee reviews limitations and
  records a decision. A pass is limited to tested versions, population,
  languages, data, and operating conditions.

### Stage 6 — Deployment decision (separate from research acceptance)

- **Objective:** determine whether a bounded service deployment is supportable.
- **Tasks:** complete operational safety/escalation rehearsals, access control,
  privacy and deletion exercises, monitoring/alerting, incident response,
  rollback, and integration-specific legal review.
- **Acceptance:** separate deployment approval; research acceptance alone is
  insufficient. No implementation stage certifies clinical safety.

## 8. Required evidence record for every claim

Each claim must be scoped to an exact system version and retain:

- Asset, claim, intended population, language, and use context.
- Source-code revision; service/model/policy/configuration versions.
- Dataset ID/version/hash, registry approvals, legal/privacy review, splits,
  exclusions, and overlap report.
- Benchmark authorship/rights, annotation guide, reviewer qualifications,
  conflicts, blinding, and adjudication.
- Baselines, ablations, hypotheses, primary/secondary endpoints, sample-size
  rationale, frozen thresholds, statistical method, confidence intervals,
  subgroup results, and missingness.
- Run/checkpoint identifiers and hashes, environment, seed where applicable,
  logs, failure injections, safety/eligibility violations, and limitations.
- Decision-maker, decision date, approval scope, unresolved risks, expiry or
  reassessment triggers, and rollback criteria.

Do not store raw sensitive narratives or identifiable user information in
evaluation manifests. Keep source material in separately governed,
access-controlled stores and retain only necessary opaque references/hashes
in the analysis record.

## 9. Current conclusion and immediate next actions

The repository already has reusable foundations: provisional structured
self-report scoring/history, descriptive trend analysis, an explainable
recommendation coordinator, explicit feedback records, an offline
recommendation evaluator, a fail-closed Safety-provider integration boundary,
and mental-health expert-review intake. These are not yet a unified
longitudinal intelligence methodology, validated support matching,
feedback-demonstrated uplift, operational Safety, or independently validated
Evaluation Framework.

Immediate next actions:

1. Ratify this evaluation specification and proposed thresholds with
   independent domain, evaluation, privacy/legal, and product reviewers.
2. Approve an evaluation-only benchmark plan and rights/privacy workflow
   before acquiring or authoring cases.
3. Confirm Stage 1 escalation semantics and authorized destinations before
   designing or implementing runtime Safety behavior.
4. Confirm Stage 2 data classes, consent, state correction/deletion semantics,
   and uncertainty meaning before defining the state schema.
5. Preserve existing public APIs and deterministic Score/Insights behavior;
   add versioned adapters rather than silently changing established contracts.

Until these actions and the corresponding evidence gates are complete, PAMHA
should describe the five items as **proposed proprietary assets under
evaluation**, not as validated capabilities or demonstrated innovation.
