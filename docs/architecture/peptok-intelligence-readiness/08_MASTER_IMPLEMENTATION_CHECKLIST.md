# Master Implementation Checklist

**Status:** This checklist tracks product, governance, integration, and deployment acceptance gates; its unchecked items are not a claim that source implementation has not started. Source-level status for PAM-001–PAM-146 is maintained in [06_COMPLETE_IMPLEMENTATION_ROADMAP.md](./06_COMPLETE_IMPLEMENTATION_ROADMAP.md). Gates remain unchecked until their stated evidence exists.
**Ownership labels:** Founder/Product, Peptok, PAMHA, Joint, External provider, Privacy/Legal, Clinical/Safety, Security, Operations.

## Gate 0 — Product scope and authority

- [ ] **R0-01 — Decide product scope, model strategy and model-size policy.** Owner: Founder/Product. Dependencies: none.
  **Accept when:** signed decision records initial capabilities, prohibited claims, internal/external/hybrid model direction, approved parameter bounds, target-hardware criteria, and conditions for changing them.
- [ ] **R0-02 — Appoint capability, clinical/safety, privacy/legal, data, security and operations owners.** Owner: Founder/Product. Dependencies: R0-01.
  **Accept when:** named accountable roles, escalation route and sign-off requirements exist for every proposed sensitive service.
- [ ] **R0-03 — Confirm service ownership and application/backend boundary.** Owner: Joint. Dependencies: R0-01.
  **Accept when:** Peptok is documented as owner of identity, source data, consent UX, social/group/message workflows, resource catalogue, moderation, notification and user-rights UX; PAMHA is documented as a stateless/minimally stateful intelligence provider with explicit accepted-data lifecycle.
- [ ] **R0-04 — Decide capability-specific consent and excluded data.** Owner: Peptok + Privacy/Legal + Clinical/Safety. Dependencies: R0-01.
  **Accept when:** journal, conversation, social, enterprise, assessment and risk purposes are separately accepted or explicitly out of scope; messages/social/employee behavior remain excluded by default.

## Gate 1 — Data and provider readiness

- [ ] **R1-01 — Reconcile training/evaluation source inventory and rights.** Owner: PAMHA data + Privacy/Legal. Dependencies: R0-01, R0-04.
  **Accept when:** every source has traceable provenance, license/permission, intended purpose, jurisdiction, expiry, privacy/clinical disposition and reviewer evidence; pending/unresolved sources remain ineligible.
- [ ] **R1-02 — Approve or reject candidate corpus without exposing raw narratives.** Owner: Privacy/Legal + Clinical/Safety + Data. Dependencies: R1-01.
  **Accept when:** signed disposition exists for each source and permitted purpose; registry evidence is complete. A rejection is an acceptable result.
- [ ] **R1-03 — Decide third-party provider and model terms.** Owner: Founder/Product + Security + Privacy/Legal. Dependencies: R0-01, R1-01.
  **Accept when:** provider/model, region, data retention, training use, subprocessors, deletion, safety evidence, SLA and exit plan are approved; otherwise external-model tasks stay blocked.
- [ ] **R1-04 — Decide approved held-out evaluation sources and annotation process.** Owner: Clinical/Safety + Evaluation + Privacy/Legal. Dependencies: R1-01, R1-02.
  **Accept when:** rights, task scope, labels, annotation qualifications, subgroup plan, splits and thresholds are signed before model evaluation.

## Gate 2 — API, identity and deployment

- [ ] **R2-01 — Publish common versioned API contracts and capability manifest.** Owner: Joint. Dependencies: R0-03.
  **Accept when:** Insights, recommendations, privacy erasure and any enabled generation route have shared request/response/error schemas, explicit modality flags, version compatibility and configured-capability reporting.
- [ ] **R2-02 — Define service authentication, tenant and subject mapping.** Owner: Security + Joint. Dependencies: R2-01.
  **Accept when:** issuer/audience/scopes, key rotation, tenant allowlist, opaque subject derivation and negative cross-tenant tests are documented and pass.
- [ ] **R2-03 — Define consent/purpose mapping and revocation behavior.** Owner: Peptok + PAMHA + Privacy/Legal. Dependencies: R2-01.
  **Accept when:** Peptok consent records map exactly to PAMHA purpose/scope, expiry and allowed fields; missing, wrong-purpose and revoked consent are rejected on both sides.
- [ ] **R2-04 — Deploy an actual PAMHA environment.** Owner: PAMHA Operations. Dependencies: R2-01, R2-02; trained inference also requires R1-03/R1-04 and a validated model.
  **Accept when:** authenticated readiness, supported API, monitoring, no-store behavior, TLS/secrets, rate/size limits, rollback and ownership are verified in staging.
- [ ] **R2-05 — Add cross-repository contract and failure tests.** Owner: Joint. Dependencies: R2-01, R2-02, R2-03, R2-04.
  **Accept when:** valid, invalid, oversized, stale-version, missing-field, nullable-field, timeout, provider-unavailable and duplicate-request cases pass; no fallback masquerades as success.
- [ ] **R2-06 — Implement end-to-end erasure and correction lifecycle.** Owner: Joint. Dependencies: R2-01, R2-03, R2-04.
  **Accept when:** local and remote state, snapshots, caches and approved provider data are idempotently corrected/deleted; pending states are durable and terminal receipts auditable.

### PAMHA API serving success criteria

These are the twelve required platform work items from the supplemental serving-layer audit. **All twelve must be implemented and verified before the platform serving layer is accepted.** Existing code primitives do not check a box by themselves. Detailed current state, target files, dependencies and verification are in [06_COMPLETE_IMPLEMENTATION_ROADMAP.md](./06_COMPLETE_IMPLEMENTATION_ROADMAP.md).

- [ ] **PAM-001 — Complete unified API serving layer.** One independently deployed service exposes all approved Peptok-compatible routes; staging smoke tests cover health/readiness and each configured API.
- [ ] **PAM-002 — API versioning and backward-compatible contracts.** Published compatibility/deprecation policy; old/new client contract tests pass for each route.
- [ ] **PAM-003 — Central request orchestration.** Approved multi-capability workflows define ordering, context/evidence flow, deadlines, cancellation and partial-failure semantics; orchestration tests pass.
- [ ] **PAM-004 — Capability registration and service discovery.** Discovery accurately distinguishes registered, mounted, configured, healthy, provider/model-ready and tenant-enabled capabilities; no false-ready states.
- [ ] **PAM-005 — Configurable capability execution/routing.** Versioned, auditable configuration enforces tenant capability enablement and routing; disabled/unknown/unconfigured capability requests fail closed.
- [ ] **PAM-006 — Standardized request validation and response serialization.** Shared schemas/OpenAPI and cross-language fixtures cover valid, malformed, missing, unknown, null and incompatible fields; no contract drift.
- [ ] **PAM-007 — Centralized error handling and failure responses.** Stable error taxonomy and mapped responses cover auth, consent, invalid input, unavailable, timeout and internal failures without success-shaped fallback or sensitive leakage.
- [ ] **PAM-008 — Timeouts, retries and circuit breakers.** Per-route deadlines, safe retry policy and breaker behavior are tested under timeout, outage, recovery and non-retriable errors; no unsafe retry of side effects.
- [ ] **PAM-009 — Idempotency where required.** Side-effecting/retryable operations use durable idempotency keys and deterministic duplicate results; concurrent duplicate and timeout-after-commit tests pass.
- [ ] **PAM-010 — Structured logging, tracing and observability.** Correlation/trace continuity, redacted structured logs, service metrics, alerts and approved SLO dashboards verified end-to-end without prompt, message, journal or identity leakage.
- [ ] **PAM-011 — Configuration and secrets management.** Environment-specific external secrets, least privilege, rotation and audited config updates tested; missing/invalid config fails closed and reveals no secret.
- [ ] **PAM-012 — Independent PAMHA deployment.** Clean PAMHA-owned build/deployment runs without Peptok's application runtime/database, with supported health, scaling, migration, monitoring, rollback and on-call procedures.

## Gate 3 — Initial deterministic feature slice

- [ ] **R3-01 — Fix Insights observation-window contract.** Owner: Joint. Dependencies: R2-01, R2-05.
  **Accept when:** PAMHA receives only the explicitly authorized data needed for current and comparison windows, or the approved state service supplies it; no comparison trend is produced from one window.
- [ ] **R3-02 — Verify deterministic trend and coverage outputs.** Owner: PAMHA. Dependencies: R3-01.
  **Accept when:** oracle fixtures pass 100%; sparse-window abstention, normalization, evidence links, duplicate dates, timezone and missingness behavior are documented.
- [ ] **R3-03 — Add consent-scoped Peptok habit adapter.** Owner: Peptok + PAMHA. Dependencies: R2-03, R2-05, R2-06, R3-01.
  **Accept when:** exact self-reported completion counts and targets match fixtures; correction, deletion and timezone behavior pass; no habit-formation/health-causation claims are emitted.
- [ ] **R3-04 — Implement governed longitudinal state handoff.** Owner: Joint. Dependencies: R2-03, R2-06, R3-01.
  **Accept when:** purpose scope, provenance, retention, correction, retraction, export and deletion are testable without making PAMHA the Peptok source-of-truth database.
- [ ] **R3-05 — Review first user-facing output language.** Owner: Product + Clinical/Safety. Dependencies: R3-02, R3-03.
  **Accept when:** outputs identify descriptive vs inferred status, evidence/coverage and limitations; no diagnosis, causal attribution or false reassurance.

## Gate 4 — Recommendations, resource and social-support bridge

- [ ] **R4-01 — Define Peptok-owned resource/support catalogue contract.** Owner: Peptok content owner. Dependencies: R0-03.
  **Accept when:** stable opaque IDs, licensing, categories, eligibility, locale, accessibility, version and expiry are defined.
- [ ] **R4-02 — Integrate PAMHA recommendation references with Peptok catalogue.** Owner: Joint. Dependencies: R2-03, R2-05, R2-06, R4-01.
  **Accept when:** every returned reference resolves to eligible current Peptok content; withdrawn consent blocks output; invalid/stale references are rejected.
- [ ] **R4-03 — Integrate social-support catalogue suggestions only.** Owner: Joint. Dependencies: R4-01, R4-02.
  **Accept when:** PAMHA cannot create groups, memberships, messaging or moderation outcomes; Peptok applies safeguarding and access rules.
- [ ] **R4-04 — Decide content classification/search necessity.** Owner: Product + Peptok content owner. Dependencies: R4-01.
  **Accept when:** deterministic metadata/search is evaluated first; if ML is justified, a separate human-reviewed benchmark and workflow are approved.

## Gate 5 — Model/provider and high-sensitivity capabilities

- [ ] **R5-01 — Resolve tokenizer/training/evaluator contract gaps.** Owner: PAMHA model engineering. Dependencies: R1-01 through R1-04.
  **Accept when:** default and standalone tokenizer paths produce reproducible artifacts accepted by both training and held-out evaluation tests.
- [ ] **R5-02 — Train or configure a selected model/provider.** Owner: PAMHA + External provider as applicable. Dependencies: R1-03, R1-04, R5-01.
  **Accept when:** pinned version/artifacts, rights-compliant data manifest, reproducible run, security review and capability-specific benchmark are available. If not selected, defer.
- [ ] **R5-03 — Evaluate emotion, reasoning and journal tasks independently.** Owner: Evaluation + Clinical/Safety. Dependencies: R5-02.
  **Accept when:** pre-registered metrics, subgroup analysis, calibration/abstention, red-team and signed claims/limitations pass for each task.
- [ ] **R5-04 — Enable journal analysis.** Owner: Peptok + PAMHA + Privacy/Legal + Clinical/Safety. Dependencies: R0-04, R2-03, R2-06, R5-03.
  **Accept when:** distinct explicit consent, minimal text path, retention/deletion, user control, inference safety and task-specific approval are verified.
- [ ] **R5-05 — Configure and register PeptokAI only after safety review.** Owner: Joint. Dependencies: R2-04, R5-02, R5-03.
  **Accept when:** approved safety provider works on inputs and outputs, prompt injection/grounding/refusal tests pass, module registration is intentional, monitoring/fallback is staffed.
- [ ] **R5-06 — Approve assessment scoring instrument by instrument.** Owner: Peptok + instrument/clinical owner. Dependencies: R0-04, R2-01.
  **Accept when:** license, version, authoritative scoring vectors and missing-item behavior pass 100% reference agreement; outputs are not presented as diagnosis without authority.
- [ ] **R5-07 — Approve risk, clinical and therapist workflows separately.** Owner: Clinical/Safety + Peptok. Dependencies: R0-02, R2-02, R2-03.
  **Accept when:** named qualified owner, external assessor where applicable, response SLA, human workflow, jurisdiction and outage drills pass. No model-only crisis claim.
- [ ] **R5-08 — Add public-content moderation assistance only if approved.** Owner: Peptok moderation + Evaluation. Dependencies: R4-04, R5-03.
  **Accept when:** category-level benchmark, human review, appeal and audit pass; classifier cannot independently enforce. Private messages remain excluded by default.

## Gate 6 — Enterprise and operations

- [ ] **R6-01 — Approve aggregate enterprise use and privacy budget.** Owner: Peptok + PAMHA + Privacy/Legal. Dependencies: R0-04, R2-02, R2-03.
  **Accept when:** minimum cohorts, complementary suppression, repeated-query budgets, membership changes and prohibited individual/employment decisions are defined and tested.
- [ ] **R6-02 — Complete privacy attack and tenant isolation review.** Owner: Security + Privacy. Dependencies: R6-01.
  **Accept when:** differencing, re-identification and cross-tenant attempts produce no individual disclosure.
- [ ] **R6-03 — Establish production SLOs, incident response and rollback.** Owner: Joint Operations. Dependencies: R2-04 and each enabled capability's acceptance.
  **Accept when:** on-call, provider contacts, dashboards, deletion SLA, rollback criteria and incident drills are complete.
- [ ] **R6-04 — Sign final capability-specific release approval.** Owner: Product + Security + Privacy/Legal + Clinical/Safety as applicable. Dependencies: all relevant earlier gates.
  **Accept when:** no critical open defect; evidence, model/provider version, scope, user wording, monitoring and rollback are approved.

## Final integration completion definition

Peptok is fully integrated with PAMHA only for capabilities that have passed their own gates and are available in the actual deployed environment. Completion requires authenticated live service calls; mapped tenant and consent; validated current data windows; explicit modality scope; compatible versioned contracts; proven unavailability behavior; resolved resources; end-to-end correction/deletion; audit and monitoring; task-specific independent evaluation; operational ownership; and user-facing limitations. Completion of a source adapter or health check alone does not meet this definition.
