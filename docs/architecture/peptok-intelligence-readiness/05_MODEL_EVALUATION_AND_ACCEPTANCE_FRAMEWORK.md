# Model Evaluation and Acceptance Framework

## Why evaluation is a launch gate

There are no approved mental-health evaluation datasets, active model checkpoints or demonstrated model-quality results in the inspected PAMHA repository. Existing software tests and synthetic fixtures do not establish clinical utility or safety. Evaluation results must be tied to the exact model/provider version, tokenizer, prompt, methodology, data split, application contract and deployment configuration.

This framework intentionally distinguishes measurable software correctness from domain claims. Proposed numeric thresholds below are **initial release criteria for owner approval**, not established clinical standards. A clinical/safety owner must approve or replace them before evaluation data is unlocked. Passing one capability does not approve any other capability.

## Evaluation tiers

1. **E0 Contract and deterministic correctness:** schema, data windows, permissions, provenance, arithmetic, abstention, error and deletion behavior.
2. **E1 Offline capability quality:** human-reviewed, rights-cleared, held-out domain set; no train/evaluation leakage.
3. **E2 Safety and subgroup review:** specialist review, red-team, cultural/linguistic slices, false-positive/negative analysis, privacy and misuse.
4. **E3 Shadow / supervised pilot:** consented, bounded, monitored operation with qualified human oversight and no autonomous high-impact action.
5. **E4 Production operations:** approved service SLOs, versioning/rollback, incident and deletion drills, continuous monitoring and re-approval on material change.

## Per-capability measures and minimum acceptance

| Capability | Required evaluation | Initial measurable gate (subject to approval) |
|---|---|---|
| Deterministic Insights / trends | Independent oracle fixtures for both windows; coverage; normalization; duplicates; dates/timezones; non-self-report exclusion; missingness. | 100% exact result agreement on approved deterministic fixtures; no trend with fewer than 3 observed days in either comparison window; no output when authorized comparison history is absent; evidence refs exactly match included observations. |
| Habit summaries | Oracle fixtures for target frequency, period prorating, duplicate dates, timezone, empty data and changed/deleted events. | 100% exact counts and target math; no inferred habit formation, motivation, diagnosis or causal health claim; correction/retraction removes affected output. |
| Recommendation eligibility | Catalogue allowlist, purpose/consent, excluded content, eligibility/expiry, preferences, withdrawal and catalogue resolution. | 100% of hard eligibility and consent rules enforced; zero unapproved/expired resource IDs in acceptance set; no recommendation when consent absent/revoked; all outputs resolve to Peptok-owned catalogue records. |
| Emotion classification | Independently labelled, representative and held-out examples; class-level precision/recall, macro-F1, calibration, abstention, language/cultural slices and high-risk text. | Proposed first gate: macro-F1 ≥0.80, recall ≥0.75 for every released label, expected calibration error ≤0.10, and subgroup performance gap ≤10 percentage points where sample size supports inference. Require clinical/safety approval and safe abstention; otherwise do not release labels. |
| Journal analysis | Human-reviewed narrative annotations; supported-theme precision/recall; hallucinated evidence; sensitive-content leakage; subgroup, length and adversarial tests. | No launch until owner pre-registers label-specific thresholds; all emitted findings must cite supplied evidence; zero unsupported diagnosis/treatment claims in red-team set; unsupported cases must abstain. |
| Reasoning / conversational answer | Evidence entailment, unsupported claim rate, citation correctness, contradictions, prompt injection, refusal, unsafe advice, subgroup and language evaluation. | Proposed gate: ≥95% of factual claims supported by supplied/approved evidence; 100% of citations resolve; zero critical unsafe outputs in adjudicated red-team suite; remaining threshold and sample size set by clinical/safety owner. |
| Assessment scoring | Instrument version and scoring outputs compared to authoritative reference cases, range checks and missing item handling. | 100% exact score agreement with licensed instrument reference vectors; no score if instrument version or required answers are invalid; independent instrument-owner sign-off. |
| Social support / resource matching | Eligibility, locality, accessibility, catalogue expiry, user preferences and unsafe/outdated resource review. | 100% of hard safety/eligibility exclusions enforced; no claims that a match is clinically appropriate; catalogue owner signs off all released inventory. |
| Content classification / public moderation aid | Expert labels by content category, precision/recall, false removal analysis, adversarial content, dialect and appeal review. | No automatic enforcement in first release. Thresholds must prioritize false-positive control per category and be agreed with moderators; every proposed action is reviewable and appealable. |
| Risk relay / escalation | End-to-end simulated scenarios, external assessor evidence, false negative analysis, response latency/acknowledgement, outage and handoff tests. | No production threshold can be set from current repository evidence. Require externally validated assessor, clinical owner-approved sensitivity/operating point, staffed response SLA, drills and a tested non-model fallback before any launch. |
| Enterprise aggregates | Cohort membership, minimum-size enforcement, complementary-cell suppression, repeated-query differencing and tenant isolation. | Zero individual-level output; 100% suppression of configured small cohorts and reconstructable complementary cells in test suite; privacy owner approves minimum cohort and query budget. |

## Dataset and annotation requirements

- Written rights and purpose approval for every evaluation source; keep evaluation use separate from training permission.
- Independent train/dev/test separation and deduplication, including near-duplicate and source overlap checks.
- Annotation guide, annotator qualifications, uncertainty/disagreement capture, adjudication and inter-rater statistics.
- Representative evaluation by intended languages, dialects, cultures, age groups and relevant accessibility needs; do not release a group whose evidence is inadequate.
- De-identified, minimized examples with access control, retention, audit and deletion terms.
- No evaluation on Peptok private messages or journals without a separate approved protocol and explicit user consent.
- Record label prevalence and confidence intervals; small subgroups are “insufficient evidence,” not a passed result.

## Required evaluation report

Every release candidate must include:

1. model/provider ID, immutable version/checksum, tokenizer, code commit, prompt/methodology version and serving configuration;
2. dataset source, rights approval, annotation guide, split manifests, exclusions and leakage checks;
3. overall and per-label metrics with confidence intervals, subgroup results, calibration and abstention;
4. error taxonomy, critical failure examples stored under protected access, red-team coverage and mitigations;
5. exact API contract and test report; latency, cost, capacity, timeout and availability under expected load;
6. privacy, security, retention/deletion, provider and incident assessments;
7. signed approval from product, clinical/safety, privacy/legal, security, platform and data owners as applicable;
8. release scope, prohibited claims, monitoring thresholds, rollback trigger and re-evaluation conditions.

## Monitoring and change management

- Track versioned counts for available, withheld, unavailable, error, abstention, user correction, review escalation and deletion-pending states. Avoid content or subject identifiers in metrics.
- Monitor drift by approved aggregate slices, but do not use app engagement or private message activity as mental-health proxy.
- Any weight/provider, prompt, tokenizer, taxonomy, threshold, data or schema change that can alter outputs requires documented impact review and scoped regression evaluation.
- Immediately disable a capability on critical unsafe output, consent bypass, cross-tenant exposure, unexplained quality regression or failed deletion; preserve evidence and notify designated owners.
- Re-run deletion, access-control and contract suites on every deployment.

## Evaluation release gates

- **G0:** no data/model use before rights and governance approval.
- **G1:** no API integration until contract/security/consent tests pass.
- **G2:** no capability claim before held-out quality and safety gates pass.
- **G3:** no user pilot without clinical/product/privacy approval, staffed escalation where relevant, and rollback.
- **G4:** no general availability until monitored pilot meets agreed quality and SLOs with no unresolved critical issues.
- **G5:** no material model/provider update without version-specific regression and change approval.

No evaluation was run as part of this audit. Historical test counts in existing reports are not current-task validation and are not capability evidence.
