# PAMHA Capability Gap Audit

**Audit date:** 2026-12-11<br>
**Scope:** Current repository working tree; this is a software capability and
readiness assessment, not clinical, legal, security-certification, or deployment
approval.

## Executive summary

PAMHA is a modular backend and research/engineering foundation intended to
provide mental-health intelligence to Peptok and authorized integrations. This
repository does not contain a Peptok end-user frontend, an approved trained
PAMHA model, an approved training corpus, or evidence of a live production
deployment. API contracts and passing software tests establish bounded code
behavior, not clinical validity, service availability, or improved wellbeing.

The codebase already has meaningful foundations in knowledge retrieval,
conversation adapters, structured state/memory, recommendation, outcome
measurement, professional/support discovery, safety gates, authentication,
consent, and data governance. Most of the twelve capabilities remain partial
because provider configuration, user-facing integration, independent
validation, or operational workflows are absent.

The supplied [full repository audit](../PAMHA_FULL_REPOSITORY_AUDIT_2026-12-11.md)
records the broader inventory, model/data readiness, platform boundaries, and
security/operations findings. This document maps those findings to the twelve
requested capabilities. During this audit, a composition defect was fixed:
PAMHA-Memory is now a required first-party platform service and a required
production provider, rather than merely a route supported by the generic
gateway.

## Architecture and evidence boundaries

| Layer | Current repository evidence | Boundary |
|---|---|---|
| Peptok application | No end-user Peptok frontend or social-network runtime is present in this repository. | User experience, user identity, public/private audience controls, human staffing, and community workflows are host-platform responsibilities. |
| PAMHA API/composition | Authenticated WSGI APIs, platform discovery, ten intelligence engines, production composition, tenant rate limiting, and service readiness contracts. | Integrators must supply trusted authentication, providers, durable service adapters, and operations. |
| Intelligence modules | Knowledge/RAG, conversation, risk, recommendations, support groups, scores, insights, assessments, verification, and state/memory packages. | Several modules are deterministic, provider-gated, or reference implementations; module presence is not validation. |
| Data/model infrastructure | Model, tokenizer, training, evaluation, governed data registry, SQLite/PostgreSQL persistence, migrations, and Terraform starting points. | No checkpoint is present; registry records described in the full audit are pending and unprocessed; deployment and provider availability are unverified. |

Evidence comes from the current source, tests, catalogs, and linked full audit.
The full audit reports 827 passed and 11 skipped for its test run; this is
historical snapshot evidence. The current working tree, including the delegated
capability additions, passed the full suite with 850 passed and 11 skipped.
Local ignored data contents were not opened.

## Twelve-gap capability assessment

Statuses describe implementation in this checkout, not availability to
end-users. **PARTIALLY IMPLEMENTED** means testable foundations exist but
important integration, safety, validation, or operational components are
missing. No capability is rated fully implemented.

| Capability | Status | Evidence and verified boundary |
|---|---|---|
| 1. Emotional understanding | **PARTIALLY IMPLEMENTED** | Emotional Intelligence has a scoped provider boundary and now accepts bounded user-reported context, returns an attributed uncertainty-aware reflection, and can offer an opt-in follow-up (`src/pamha_core/intelligence/engines/emotion.py`). No approved PAMHA model, validated interpretation, or Peptok reflection UX is evidenced. |
| 2. Contextual intelligence | **PARTIALLY IMPLEMENTED** | Conversation can consume caller-supplied context; Memory stores consent-scoped coded observations (`src/pamha_core/state/`, `src/pamha_core/memory/`). The new emotion contract reflects only user-reported context. No unified Peptok life-context profile exists; the system must not infer causation. |
| 3. Wellbeing outcomes | **PARTIALLY IMPLEMENTED** | Consent-gated outcome capture and descriptive reports, feedback summaries, plus separate self-reported goal/check-in/progress APIs are implemented (`src/pamha_core/recommendations/evaluation/outcomes.py`, `analytics.py`). Goals are bounded, owner-scoped, and use a separate consent purpose. No approved clinical instrument, causal estimate, or automated ranking change is provided. |
| 4. Safety and escalation | **PARTIALLY IMPLEMENTED** | Explicit-phrase screening and provider/host escalation boundaries exist (`src/pamha_core/safety/crisis.py`, `src/pamha_core/intelligence/engines/risk.py`). English phrase matching is not comprehensive or clinically validated; routing does not prove a human received or acted on an alert. |
| 5. Cultural and linguistic intelligence | **PARTIALLY IMPLEMENTED** | A config-driven resource directory can filter by language, locale, jurisdiction, region, and operator-defined cultural-context tags (`src/pamha_core/recommendations/resources.py`). The starter catalog is empty; PAMHA provides no reviewed translations, local terminology, culturally verified resources, or multilingual safety evaluation. |
| 6. Continuity of care | **PARTIALLY IMPLEMENTED** | State and Memory support consent-scoped history, snapshots, correction/retraction, and deletion (`src/pamha_core/state/`, `src/pamha_core/memory/api.py`). This change makes Memory a required first-party production mount with readiness/data-protection declarations. No deployment adapter, professional summary sharing, or complete referral follow-up workflow is supplied here. |
| 7. Preventive wellbeing | **PARTIALLY IMPLEMENTED** | Structured state and consent-gated user-defined goals/check-ins provide a voluntary progress foundation. No reminder delivery or validated prevention protocol is supplied; no diagnosis or risk prediction should be inferred. |
| 8. Support and care navigation | **PARTIALLY IMPLEMENTED** | Recommendation pillars and the new injectable practical-resource directory support configured discovery. The starter resource list is empty; verified local crisis resources, booking, and live handoff remain deployment dependencies. |
| 9. Social support | **PARTIALLY IMPLEMENTED** | The engine now defines emotional, instrumental, informational, and appraisal support guidance; can optionally read direct-report/user-preference context from the State Model under separate scope and consent; and ranks eligible groups with explainable structured rules. It does not infer needs from free text or establish outcome benefit. Peptok request UX, populated verified resources, referrals, and evaluated matching remain absent. |
| 10. Human connection and belonging | **PARTIALLY IMPLEMENTED** | Consent-gated discovery can return eligible configured support-group references and respect listening preferences. No Peptok community UX, live peer facilitation, operational handoff, or evaluated safeguards against AI dependency are demonstrated. |
| 11. Holistic wellbeing and resources | **PARTIALLY IMPLEMENTED** | A schema-validated directory supports configured practical resources and filters to current, explicitly verified, eligible entries. The committed starter config contains no entries; operators must verify provenance and availability. Conversational AI cannot resolve structural needs. |
| 12. Privacy, trust, and responsible AI | **PARTIALLY IMPLEMENTED** | Tenant scopes, purpose-specific consent, retention/deletion interfaces, PostgreSQL RLS, audit sinks, request bounds, and production storage declarations exist. Controls are not uniform proof of deployment or certification; provider data flows, user-facing privacy controls, and independent threat/privacy reviews remain outstanding. |

### What is implemented, partial, placeholder, missing, or unverified

- **Working software foundations:** tested APIs and services for structured
  state, memory, knowledge retrieval, recommendations, scores/insights,
  verification contracts, and platform composition.
- **Partially implemented:** model/provider-backed intelligence, safety,
  support navigation, outcome tracking, memory, and production composition.
  Their claims must remain limited to the tested contracts.
- **Placeholder or provider-dependent:** trained-model behavior, live
  conversation generation, external safety assessment, professional/service
  directories, human escalation, payments, and other host-owned adapters.
- **Missing in this checkout:** Peptok end-user UI, configured production
  providers/deployment, approved trained PAMHA weights, a cleared training
  corpus, actual localized resource listings, and validated culturally
  localized support workflows.
- **Unverified:** actual deployed encryption/RLS configuration, external-provider
  privacy terms, live escalation acknowledgement, production latency/capacity,
  and clinical/legal/security approvals.

## Security, privacy, and safety findings

1. Local crisis detection is a narrow phrase heuristic. It can miss indirect,
   contextual, non-English, or novel disclosures. It must not be marketed as
   dependable triage or used as the sole safety control.
2. A host escalation router or API success response is not evidence that a
   qualified human was notified, acknowledged, or acted. Deployment needs
   verified resources, staffed ownership, delivery receipts, monitoring, and
   incident procedures.
3. External generation, safety, consent, answer-validation, and speech
   providers require explicit data-flow, retention, region, and purpose review.
   Provider adapters are not proof of operational availability.
4. The full audit found no approved corpus or checkpoint. Raw/local data must
   not be treated as cleared for training; no PAMHA model capability claim is
   supported until a governed training and release process is complete.
5. SQLite is for local/testing, not real-user outcome or memory storage.
   Production service providers must enforce tenant isolation, durability, and
   encryption at rest; declarations still need independent deployment checks.
6. Memory is a production composition requirement, but no deployment State
   Model provider is supplied. Production startup fails closed if its provider
   or readiness check is missing.
7. New goal, social-support, and resource APIs remain deployment integration
   boundaries. The resource starter config is empty; no services or
   translations are represented as available by default.

## Change made during this audit

`memory` is included in the supported/required service IDs in
`src/pamha_core/intelligence/runtime.py` and in the required provider set in
`src/pamha_core/production.py`. Production requires its application factory
and readiness check; the existing `ProductionServiceProvider` contract also
requires declared tenant isolation, durability, and encryption at rest.
Additional code now supports user-reported emotion reflection, explicit
support-type matching, user-defined wellbeing goals/check-ins, and
configuration-driven practical-resource discovery. No new database migration
or dependency was added. These APIs require host consent/provider wiring, and
the practical-resource starter config is intentionally empty.

## Validation performed

| Check | Result |
|---|---|
| Full repository suite: `.\.venv\Scripts\python.exe -m pytest -q` | **850 passed, 11 skipped** |
| Focused emotion, social-support, outcomes, practical-resource, and recommendation suite | **59 passed** before the final resource HTTP-status adjustment; resource-focused tests passed **25** after that adjustment. All final changes are included in the full-suite run. |
| `git diff --check` | Passed; Git emitted the existing `uv.lock` LF/CRLF warning. |
| New resource/goal schemas and platform catalog JSON parsing | Passed |
| Targeted Ruff checks | New emotion, social-support, and resource modules passed; broader checks report existing diagnostics in recommendation API/outcome/service files. |
| Live production/provider, clinical, legal, and independent security review | Not run / not evidenced |

## Recommended implementation order

1. **Production/privacy/safety gate:** configure Memory and other required
   providers; verify consent, tenant isolation, encryption, deletion, external
   data flows, and actual readiness; independently review crisis operations.
2. **Core interaction:** connect consent-scoped emotional/contextual
   interpretation to a Peptok UX using an approved model/provider, uncertainty
   language, and human-reviewed safety evaluation.
3. **Social support:** integrate typed support needs, group eligibility,
   moderation, unanswered-request handling, and privacy-safe peer flows.
4. **Outcome/prevention:** select externally approved instruments and user
   goals; implement consented check-ins, follow-up, and protocol-reviewed
   evaluation before adapting recommendations.
5. **Care navigation/localization:** configure region-specific verified
   resources, professional referral status, language variants, and local
   terminology with qualified review.
6. **Release evidence:** train/evaluate only on approved data; independently
   validate model, safety, fairness, privacy, and deployment behavior.

## Acceptance criteria

| Capability | Minimum release acceptance |
|---|---|
| Emotional understanding | Consent-scoped input; uncertainty-aware reflection; no diagnosis; reviewed behavioral evaluation and user-controlled deletion. |
| Contextual intelligence | Explicit user-supplied fields and purpose; no unconsented inference; context can be viewed, edited, revoked, and excluded. |
| Wellbeing outcomes | Externally selected/versioned measure; separate outcome consent; bounded retention; tested paired reporting and disclosure of non-causality. |
| Safety and escalation | Clinically reviewed protocols; multilingual/adversarial evaluation; verified local resources; human acknowledgement workflow and outage behavior tested. |
| Cultural/linguistic | Qualified local review per language/region; localization quality and safety tests; no pan-cultural assumptions. |
| Continuity of care | Memory mounted with tenant-isolated durable storage and live consent; subject access/export/deletion; sharing requires explicit user authorization and audit. |
| Preventive wellbeing | Voluntary opt-in, configurable check-ins/reminders, user-controlled pause/withdrawal; no diagnosis or engagement-based risk inference. |
| Support navigation | Current verified resource metadata and eligibility; referral/handoff states distinguish offered, accepted, and confirmed; urgent pathways reviewed. |
| Social support | Support type and preference represented explicitly; moderation and abuse reporting; no advice when listening is requested; request closure is traceable. |
| Human connection | User-controlled community discovery; safety/moderation rules; clear AI boundaries; measure connection preference without coercive engagement. |
| Holistic resources | Locally maintained, source-attributed practical-resource directory; freshness/availability checks; no claim that AI resolves structural needs. |
| Privacy/responsible AI | Threat/privacy review; least-privilege scopes; enforceable retention/deletion; verified encryption/RLS; no private-to-public leakage; audit without sensitive text. |
