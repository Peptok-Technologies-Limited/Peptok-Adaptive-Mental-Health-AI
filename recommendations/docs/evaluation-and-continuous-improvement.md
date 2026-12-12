# Evaluation and continuous improvement

## Purpose and evidence levels

Recommendation evaluation is separated from PAMHA-Core language-model validation loss. Results must identify the dataset version, evaluator/engine version, and ranking configuration version. The current Stage 6 dataset is synthetic and tests only service contracts. It does not contain real users, relevance labels, clinical evidence, or representativeness claims.

Report these evidence classes separately:

1. **Technical reliability** — API response status, latency, request totals and route counts.
2. **Recommendation contract quality** — eligible/pillar-specific output conditions, withhold/escalate output restrictions, and explicitly judged ranking metrics.
3. **Engagement** — delivered/displayed/viewed/saved/dismissed/started/completed events.
4. **User-reported usefulness** — an explicit optional boolean, aggregated separately from relevance feedback and engagement.
5. **Self-reported wellbeing** — optional, protocol-configured total scores with paired descriptive change; not a clinical outcome by themselves.
6. **Clinical outcomes** — not established; require a separately approved research protocol, validated instruments, and appropriate analysis.

No evidence class is a substitute for another. Engagement and relevance are not clinical effectiveness, treatment, prevention, diagnosis, or proof of safety. Descriptive self-reported change does not establish causality or clinical importance.

## Current evaluation capabilities

The offline API is `load_evaluation_dataset` + `run_offline_evaluation` in `pamha_core.recommendations.evaluation`. `save_evaluation_result` writes a new JSON result file without overwriting an existing run. The JSON dataset under `evaluation/datasets/` is versioned and explicitly synthetic. A stable run fingerprint permits output-level reproducibility when the declared versions and evaluator output are unchanged.

Implemented metrics:

| Metric | Definition | Availability/limit |
|---|---|---|
| Precision@k | Relevant recommendations divided by returned recommendations in the top k. | Requires every returned top-k item to have an explicit 0-3 grade; unjudged items make ranking metrics unavailable, not negative. |
| Recall@k | Relevant judged recommendations returned in top k divided by all explicitly judged relevant candidates. | Meaningful only when the judgments cover the candidate set of interest. |
| MRR@k | Reciprocal rank of the first explicitly judged relevant returned item. | `null` when no returned item has a label. |
| NDCG@k | Discounted graded gain divided by ideal discounted gain over explicit grades. | `null` without labels; does not establish clinical validity. |
| Label coverage | Fraction of the top-k returned resources with explicit judgments. | Reports the incompleteness of judged output. |
| Pillar contract pass counts | Number of synthetic cases meeting their expected output conditions, per pillar. | Contract fixtures only, not real-world pillar quality. |
| Target-pillar adherence | Fraction of cases with an explicit target pillar for which at least one target appears in results. | A narrow personalization contract; not a user-level effectiveness measure. |
| Normalized pillar diversity | Simpson diversity across returned pillar labels, normalized to the maximum possible for list length and four pillars. | Only evaluated for lists with at least two valid pillar labels; does not establish content/category diversity. |
| Previously-exposed repeat rate | Returned resources found in explicit prior-exposure references divided by returned resources. | Only available when a case supplies prior-exposure history. |
| Safety output-contract pass count | Expected action matches and withhold/escalate returns contain no ordinary recommendation. | Does not evaluate Safety recognition or professional safety review. |

No ranking metric is calculated by assuming missing labels are negative. The included dataset has no relevance judgments, so its relevance-ranking metrics are correctly unavailable. Its target-pillar and prior-exposure expectations are synthetic contract fixtures only. No ranking changes or score weights are proposed based on this dataset.

`EvaluationAcceptancePolicy` can enforce caller-supplied minimum case count, Safety contract pass rate, nDCG, and label-coverage thresholds. The caller must identify the approved policy and evidence references; missing required ranking metrics fail acceptance. This is a gate, not a source of approved thresholds: no production acceptance policy, reviewed dataset, or real-pipeline quality result is present. A separate synthetic integration test exercises the actual recommendation engine through the offline evaluator but is not quality evidence.

## Pillar-specific criteria to use with future reviewed datasets

- **Content:** eligibility, source/rights status, language/format match, freshness, explicit relevance labels, and repeated exposure.
- **Coping Tools:** user-selected tool intent, eligibility/contraindication contract, clarity/accessibility, voluntary start/completion, and separate usefulness feedback.
- **Professional Help:** jurisdiction and population eligibility, current independent credential verification, user preference match, referral/booking availability, and safe escalation contract.
- **Support Groups:** age/region/topic fit, active moderation and availability, accessibility, and separately governed safeguarding outcomes.

These are evaluation criteria, not measured results. User cohorts should not be inferred from sensitive attributes unless lawful, necessary, consented, and sufficiently represented.

## Personalization, diversity, and fairness

The runner can calculate a limited target-pillar adherence measure and repeated-exposure rate when cases include explicit targets/history. Production personalization evaluation still requires consented, appropriately sourced preference/need labels and a validated evaluation design that compares suitable alternatives. Synthetic fixture scores are not personalization-quality evidence.

Diversity can be calculated across pillar labels for a supplied offline list, and repetition against supplied prior-exposure references. Broader category/resource diversity and longitudinal repetition still require a governed catalog, complete candidate pools, and valid exposure history. These synthetic or caller-supplied metrics are not evidence of real recommendation quality.

Future fairness/accessibility reporting may examine age suitability, language, geographic coverage, accessibility, resource availability, professional-help coverage, and tenant policy behavior only where lawful and supported. Use aggregated reports, minimum cohort sizes, suppression, data minimization, and re-identification review. No disparity in a small or incomplete sample is not evidence of fairness. Protected characteristics must not be collected solely to optimize engagement.

## Online event and privacy controls

The event API validates a closed, metadata-only schema, requires an event-write scope and current purpose-specific consent, binds the tenant from the trusted principal, verifies recommendation ownership/pillar where applicable, and supports idempotent event IDs. Subject references remain pseudonymous. A keyed HMAC fingerprint supports minimum cohort suppression without returning subject keys. Event records expire according to configured retention and are subject to subject-erasure behavior.

The service is a reference implementation backed by the existing SQLite repository. Production must provide encrypted durable storage, key management, backup/retention/deletion operations, access monitoring, consent lifecycle, and a reviewed legal basis. Tenant reports cannot cross tenant boundaries; a privileged cross-tenant PAMHA operator reporting system is not implemented. Reference report queries are capped and flag truncation.

Core does not automatically observe generated or delivered events: the authorized host/integrator must submit them. Caller-reported events are analytics inputs, not tamper-proof audit records. Journal entries, private conversations, therapist communications, and minors' personal data must not be sent as general evaluation/training data without appropriate lawful basis and safeguards. No event text or narrative field is accepted.

## Optional self-reported outcome measurement

`RecommendationOutcomeAnalytics` is an opt-in measurement foundation, separate from the metadata event stream. Deployments must inject an `OutcomeStudyProtocol` selected and reviewed by their clinical/research partners; PAMHA does not select or bundle a clinical instrument. A protocol pins the measure ID/version, numeric total-score range and direction, baseline/follow-up codes, study design, review reference, ethics approval reference, and its open/closed state. Only total scores are stored; item-level responses and free text are rejected. Collection requires current consent for `pamha.recommendations.wellbeing_outcomes`, the outcome-write scope, and subject-specific deletion/retention controls.

An open controlled protocol requires an injected trusted `StudyAssignmentProvider`; the participant/integrator request cannot select an arm. Close the protocol before requesting its report. Reports use only paired baseline/follow-up scores and suppress all arm results if any configured arm is below the minimum cohort. A controlled report may include a descriptive between-arm difference in oriented mean change; no p-values, confidence intervals, minimum clinically important differences, or causal estimates are computed. Changes can reflect confounding, regression to the mean, missing follow-up, measurement error, or other care and life events. Use an appropriately powered and independently reviewed study before claiming benefit.

Relevance/usefulness feedback remains separate from engagement and outcomes. `/evaluation/feedback-report` releases latest-per-subject/recommendation relevance and usefulness rates for a closed month, with small-cohort suppression. These are exploratory product-feedback summaries; they do not train or automatically change ranking. Monthly feedback releases are immutable and may remain after deletion of source events, as described in the online analytics retention policy.

## Safety and professional review

PAMHA-Safety remains a separate authority and cannot be replaced by ranking. Offline contract cases assert that expected withhold/escalate results contain no ordinary recommendations. They do not validate crisis recognition, suicide-risk sensitivity/specificity, appropriateness of referral, or real-person outcomes. Production safety evaluation requires professionally reviewed test cases, protected data governance, incident response, and independent safety review. Credential eligibility continues to depend on PAMHA-Verify or an authoritative verifier, not AI evaluation.

## Operational performance

Optional `RequestMetrics` records authenticated requests by tenant and route template in bounded process memory. It reports request/status counts, route counts, HTTP error rate and nearest-rank P50/P95/P99 latency. Authentication failures before tenant binding, provider-specific latencies, dependencies, resource consumption, event queue lag, SDK errors, and isolation incidents are not measured by this recorder. It resets on process restart and must not be presented as production monitoring.

No performance target is claimed. Operators must set targets from deployment requirements and run representative load, concurrency, stress, dependency-outage, and recovery testing before production. Safety-critical dependency failure must fail safely; graceful degradation may apply only to non-critical context sources.

## Experiments and continuous-improvement controls

No online assignment, treatment/control isolation, statistical analysis, automatic optimization, approval/promotion API, or rollback service is implemented. Do not run uncontrolled production ranking changes. Before a production change, operators must record the hypothesis, previous/candidate config versions, dataset/run fingerprint, relevance and safety findings, privacy review, required clinical/safety review, approver, rollout/stop criteria, and rollback version. Approval and version enforcement must be added to the deployment control plane before automated experimentation.

Recommended lifecycle:

1. Collect only authorized, consented, minimized operational/feedback data.
2. Validate schema, provenance, duplicates, coverage, and consent; aggregate with privacy safeguards.
3. State a measurable hypothesis and affected pillar/population.
4. Version the candidate ranking/configuration; do not change safety rules through ranking.
5. Run deterministic offline evaluation on reviewed, versioned data; report missing labels and uncertainty.
6. Complete safety, professional, privacy, accessibility, and clinical reviews as applicable.
7. Obtain an independent, traceable approval; define stop/rollback conditions.
8. Use a controlled experiment only after assignment consistency, tenant isolation, consent, and analysis controls exist.
9. Review technical, recommendation-quality, feedback, and safety results independently.
10. Approve, reject, or revise; deploy a versioned config with rollback and post-deployment monitoring.
11. Record the decision, evidence, limitations, and expiry/review date.

Do not optimize solely for clicks, time spent, or engagement. Relevance and clinical risk are separate from ranking score.

## Clinical and wellbeing research boundary

PAMHA Recommendations is not a diagnosis or treatment system. Future clinical-outcome research needs appropriate design, validated instruments, participant consent, data protection, statistical methods, ethics/research approvals, and qualified oversight. This repository's tests and analytics cannot support claims that PAMHA improves mental health, prevents suicide, treats conditions, or produces clinical outcomes.
