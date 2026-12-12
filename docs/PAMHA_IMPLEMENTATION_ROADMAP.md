# PAMHA Implementation Roadmap

This roadmap converts the [capability audit](PAMHA_GAP_AUDIT.md) into bounded
engineering and governance work. PAMHA remains a backend intelligence layer;
Peptok or another integrating platform owns its user experience, identity,
consent authority, human-support operations, and deployment-specific resources.
Do not treat roadmap completion as proof of clinical benefit.

## Status key

- **Complete in repository:** tested code exists for the bounded behavior.
- **In progress:** foundations exist but integration or validation is missing.
- **Blocked:** requires an external provider, reviewed protocol, corpus,
  qualified human operations, or deployment evidence.

## Phase 0 — Production composition and privacy gate

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Require PAMHA-Memory in generic and first-party production composition | Complete in repository | Memory API, State Model, production provider contract | Missing Memory app/factory fails startup; service is routed and represented in readiness; declared tenant isolation, durability, and encryption are mandatory. |
| Configure production Memory adapter | Blocked on deployment | PostgresStateRepository, live consent verifier, identity/scopes, deployment secrets | Readiness verifies the actual database and consent dependencies; tenant RLS, consent revocation, retention, and deletion tests pass against the configured adapter. |
| Verify all production provider declarations | In progress | Deployment and provider owners | Independent tests verify declared encryption, RLS, provider health, and shared rate limiting; declaration-only checks are not accepted as evidence. |
| Establish threat/privacy and external-provider review | Blocked on review | Data-flow inventory, provider contracts, legal/privacy review | Document purpose, fields sent, region, retention, deletion, access, and incident handling for every provider. |

## Phase 1 — Core emotional, contextual, safety, and language foundations

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Define a user-controlled contextual record contract | In progress | Consent purposes, Memory, Peptok identity | Schema limits fields to explicit user-provided context; purpose-specific consent, read/edit/delete, retention, and no inferred causality are tested. |
| Integrate emotional reflection behind a trusted provider boundary | In progress | Approved provider/model, context policy, evaluation set | Reflection distinguishes reported facts from possible interpretations, asks optional follow-ups, does not diagnose, and can abstain/fail closed. |
| Replace heuristic-only crisis coverage with reviewed safety operations | Blocked on clinical and deployment review | Qualified reviewers, jurisdiction, verified resources, staffed host workflow | Scenario suite covers indirect, contextual, multilingual, false-positive, and outage cases; alert receipt and human acknowledgement are distinct and observable. |
| Build localization resource contracts | Complete in repository | Target regions/languages, local clinical/community reviewers | Directory filters exact language/locale/jurisdiction/region and cultural-context tags; resource verification remains operator-owned and the starter catalog is empty. Reviewed translations and safety evaluations are still required for each enabled locale. |
| Set responsible-AI release gates | In progress | Threat model, model/provider evaluation, privacy review | No model/provider is enabled for sensitive production use without approved safety, privacy, fairness, and rollback evidence. |

## Phase 2 — Social support and human connection

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Represent four support types and user preference | Complete in repository | Peptok request/community contracts | Engine accepts structured emotional, instrumental, informational, and appraisal types; honors configured `listening_without_advice`; tests cover exclusion when catalog metadata is absent. Peptok still needs to collect the structured preference. |
| Connect support matching to governed group discovery | In progress | Community catalog, moderation, eligibility, consent | Matching returns only eligible, active, appropriately moderated groups and explains why; unavailable groups are not fabricated. |
| Add unanswered-request and moderator workflows | Blocked on Peptok community APIs | Authenticated moderation roles, event callbacks | Moderators can identify unanswered or potentially harmful interactions without exposing unrelated private records; audit and access tests pass. |
| Add human-connection safeguards | In progress | UX integration and evaluation | Suggestions support user-chosen peer/offline connections; no streaks or dependency-maximizing loops; users can dismiss or disable suggestions. |

## Phase 3 — Personal wellbeing and outcome measurement

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Select and approve outcome measures | Blocked on research/clinical governance | Partner-selected protocols and ethics/privacy review | Measure, version, range, direction, timepoints, and population are approved and documented before data collection. |
| Add user-defined goals and progress | Complete in repository | Memory/provider storage, explicit goal consent, Peptok UX | Consent-gated goal creation, numeric check-ins, and descriptive progress reads are implemented; no goal edit/delete UX, reminders, or clinical significance claims are supplied. |
| Implement voluntary preventive check-ins | In progress | Goals, notification provider, preferences | Opt-in reminders have frequency limits, quiet hours, pause/withdraw controls, and no engagement-derived diagnosis or risk score. |
| Evaluate recommendation usefulness separately from engagement | Complete in repository for bounded feedback reporting | Consent, minimum cohort policy, governance | Feedback and wellbeing outcome aggregates remain separate; no automatic ranking changes until independently validated. |

## Phase 4 — Continuity and support navigation

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Add user-controlled referral/follow-up records | In progress | Memory, provider/appointment contracts | Referral status distinguishes suggested, user-selected, sent, accepted, and confirmed; no false claim of completed contact. |
| Add consented professional summaries | Blocked on professional workflow review | User choice, recipient verification, secure delivery | User previews and authorizes exact fields and recipient; access is scoped, logged, revocable where possible, and never automatic. |
| Configure verified support and urgent-resource directories | Blocked on regional operators | Verified maintainers, availability/freshness process | Resources include jurisdiction, eligibility, source, verification date, and fallback; urgent routes receive human review and outage testing. |

## Phase 5 — Holistic resource intelligence

| Task | Status | Dependencies | Acceptance criteria |
|---|---|---|---|
| Add practical-needs resource taxonomy and discovery | Complete in repository | Locally maintained service directory | Config-driven directory validates provenance, verification time/status, eligibility, language, locale, jurisdiction, region, and cultural tags; starter config has no entries. |
| Integrate local service providers where available | Blocked on partner APIs | Provider agreements, credentials, data-protection review | Integration is contract-tested, least-privilege, and clear about eligibility/availability; no silent or success-shaped fallback. |
| Evaluate usefulness and accessibility | Blocked on user research | Diverse, consented participant cohorts | Evaluation measures user-reported relevance/accessibility and known limitations; it does not claim that PAMHA solved structural barriers. |

## Cross-cutting engineering tasks

1. Keep capability catalog, service composition, OpenAPI, readiness checks, and
   developer documentation aligned. A catalog entry must not imply a mounted,
   configured, or validated service.
2. Maintain tests for authorization, consent, tenant isolation, retention,
   deletion, provider failure, and data-flow boundaries alongside happy paths.
3. Keep private conversation text out of audit logs, aggregate labels, public
   content, and model training by default.
4. Do not treat cohort suppression as anonymity or differential privacy.
   Conduct a re-identification/privacy review before releasing aggregates.
5. Use only item- and purpose-approved training/evaluation data. Publish
   reproducible dataset/model lineage and independent release evaluation.
6. Run targeted CI, full tests, dependency/security scanning, migration checks,
   staging provider tests, backup/restore drills, and load/failure tests before
   a production release.

## Release gates

- **Research gate:** approved population, language, intended use, measure,
  ethics/privacy decisions, and data rights.
- **Safety gate:** qualified review, verified local resources, staffed
  escalation, delivery acknowledgement, and incident ownership.
- **Security gate:** least privilege, verified encryption/RLS, deletion and
  revocation drills, provider privacy assessment, and independent threat review.
- **Model gate:** approved data, reproducible training, held-out evaluation,
  fairness/safety testing, human review, and rollback plan.
- **Operations gate:** deployed readiness checks, monitoring, on-call, backups,
  restore test, capacity test, and provider outage behavior.

## Current repository change and remaining dependency

The first-party runtime now requires Memory as part of the production service
set. Emotion/context reflection, explicit social-support matching, consented
goal/check-in tracking, and config-driven practical-resource discovery also
have tested code foundations. Deployment operators must still supply and
validate providers and resource data. The repository does not include
production credentials, a live provider bundle, Peptok frontend integration,
a trained PAMHA checkpoint, clinical approval, or human escalation staffing.
