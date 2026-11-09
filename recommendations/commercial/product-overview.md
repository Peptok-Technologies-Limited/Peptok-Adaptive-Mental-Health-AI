# PAMHA Recommendations - product definition

## Product definition

> An intelligent, adaptive recommendation infrastructure service that helps mental-health and digital wellbeing platforms deliver personalised, explainable and safety-governed recommendations through a reusable API and SDK.

This is the intended product definition, not an assertion that a hosted service or production Safety integration currently exists. PAMHA Recommendations is intended for B2B platform integration, not as a consumer application, diagnostic system, treatment service or clinical triage product. Integrating platforms retain their brand, user relationship, authentication, user interface and source catalogues.

Peptok Technologies Limited describes PAMHA as its proprietary platform-agnostic infrastructure. Independent legal confirmation of ownership, contributor assignments and third-party rights remains outstanding; see [legal and IP review](legal-and-ip-review.md).

## Product structure

- **PAMHA-Adapt (recommendation-scoped coordinator):** coordinates candidate generation, consented context, eligibility, Safety restrictions, ranking and explanations. The repository implements a local reference coordinator, not a fully deployed platform-wide Adapt module.
- **REC-001 Content:** find eligible licensed platform-supplied educational resources and approved content.
- **REC-002 Coping Tools:** surface available coping activities from supported journal, gratitude, breathing and habit-tracking service contracts.
- **REC-003 Professional Help:** discover and preference-match professional directory records subject to an authoritative verifier adapter; preparation, referral and booking availability depend on configured providers.
- **REC-004 Support Groups:** discover eligible group records; membership and safeguarding contracts exist, but real communities or human moderation are not supplied.

PAMHA-Safety must govern safety and crisis actions separately from ordinary recommendations and cannot be disabled by product packaging. Professional eligibility must rely on PAMHA-Verify or an authorized verifier; AI must not certify qualifications.

## Current capability and limits

| Customer-facing capability | Current repository evidence | Accurate claim boundary |
|---|---|---|
| Content discovery | Governed catalog, search/filter, rights/source review and availability contracts | No licensed third-party catalogue is supplied. |
| Coping activities | Reference journaling, gratitude, breathing sessions and habit tracking services | No consumer UI, notifications, or claims of efficacy are supplied. |
| Professional discovery | Directory, preferences/matching, preparation/referral and injected verification interface | No real provider database, live PAMHA-Verify, booking platform or verified qualifications are supplied. |
| Support groups | Discovery, age/suitability, membership and safeguarding fields | No live groups, moderators, facilitation or human safeguarding service is supplied. |
| Personalisation | Context-code aggregation, preferences, eligibility and explainable rule-based ranking | Ranking is heuristic; confidence is not calibrated; no treatment/effectiveness claim. |
| Safety | Required injected Safety decision and fail-closed behavior are exercised by tests | No operational Safety module, crisis detection, emergency response or service guarantee. |
| Integration | Versioned WSGI API and Python server SDK with local examples | No hosted PAMHA endpoint, account provisioning, commercial sandbox or published external SDK package. |

For detailed route contracts see the [API reference](../docs/api-reference.md). For production constraints see the [Stage 7 readiness assessment](../docs/production-readiness.md).

## Integration model

An integrating platform authenticates the request and resolves its own consent references, then calls the PAMHA Recommendations API using a pseudonymous subject reference and minimized, consented short-code facts. PAMHA applies configured policy and returns structured recommendation references, explanations and limitations. The platform decides what to display and is responsible for data notices, local catalogues, UI, user support and platform-specific duties. No browser/mobile app should contain a privileged bearer token.

## Intended value hypothesis

Potential value to validate with prospective customers:

- Reusable four-pillar integration contracts rather than maintaining separate recommendation interfaces.
- Platform-neutral orchestration, explainability and eligibility metadata.
- A common surface for product-specific resource catalogues and preferences.
- A staged route to integrate safety, verification and evidence governance.

These are product hypotheses, not measured savings, superiority, reliability, clinical benefit or customer outcomes.
