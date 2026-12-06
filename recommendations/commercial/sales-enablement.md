# Sales-enablement drafts (internal review only)

All copy below is a draft for discovery, not an approved public claim, customer offer, legal statement or service promise. Use the [product definition](product-overview.md) and [production-readiness assessment](../docs/production-readiness.md) as claim boundaries.

## One-page product brief

**PAMHA Recommendations** is a proposed platform-agnostic recommendation infrastructure service for digital mental-health and wellbeing platforms. Its intended API/SDK integrates four independently owned recommendation pillars: content, coping tools, professional help and support groups. A recommendations-scoped PAMHA-Adapt reference coordinator combines candidate generation, consented short-code context, eligibility checks, Safety restrictions, heuristic prioritization and structured explanations.

The repository includes a local WSGI reference API, server-side Python SDK, local service surfaces, synthetic tests and a local-only sandbox demonstration. Customers supply their own identity, consent process, suitable resources and interface. Safety, consent, professional verification and directory adapters are external interfaces; production adapters and a hosted service are not supplied. Ranking is not clinically validated. No customer deployment, certification, production availability, clinical outcome or live directory is claimed.

**Next step:** technical discovery using synthetic sandbox fixtures, not a production trial.

## Enterprise pitch outline (draft slides)

1. **Problem hypothesis:** platforms may have separate, inconsistent recommendation workflows. Validate this with buyer interviews; no research results are claimed.
2. **Product:** a reusable, platform-neutral recommendation API/SDK concept.
3. **Four pillars:** REC-001 Content; REC-002 Coping Tools; REC-003 Professional Help; REC-004 Support Groups.
4. **Coordinator:** recommendation-scoped PAMHA-Adapt reference flow: context -> eligibility/Safety gate -> candidate generation -> heuristic ranking -> explanation.
5. **Integration:** customer auth and consent -> server-side API -> platform resolves and renders owned/authorized resource references.
6. **Evidence today:** local implementation, functional tests and synthetic live-API demo only.
7. **Limitations and launch gates:** no hosted endpoint, live Safety/Verify, production control plane, customer catalogue, operations or security certification.
8. **Proposed next step:** scoped design-partner sandbox evaluation; no real-user pilot until readiness gates pass.

## Technical capability statement

- API: WSGI `/v1/recommendations` reference contract.
- SDK: server-side Python client; no JavaScript/mobile SDK.
- Pillars: local reference services; customer catalogs/providers remain external.
- Tenant identity: injected host authenticator and principal-derived scope checks; no credential issuer/control plane.
- Consent/Safety/Verify: injected interfaces; not live PAMHA deployments.
- Storage: local SQLite reference database; JSON records not encrypted at rest.
- Analytics: synthetic offline evaluation and optional process-local metrics; not durable, billable or clinical evidence.
- Deployment: no production service entry point, container, hosting configuration, backup or availability measurement.

## Generic pilot proposal template

- **Customer/problem:** `[to be completed after discovery]`
- **Country/use case/population:** `[to be assessed and approved]`
- **Enabled pillars and customer-owned resource inventory:** `[scope]`
- **Integration and environments:** `[architecture, identity, consent, providers]`
- **Pilot duration and cohort:** `[proposed only after readiness approval]`
- **Responsibilities and support:** `[named customer/PAMHA owners, coverage, escalation]`
- **Data/privacy:** `[fields, purpose, retention, locations, deletion, agreement]`
- **Measures:** integration, relevance, reported usefulness, reliability, safety review and customer satisfaction measured separately. No clinical efficacy claim without an appropriate research design and oversight.
- **Costs:** `[unpriced pending actual cost inputs and approved rate card]`
- **Exit:** stop criteria, credential revoke, data return/erasure, review and continuation decision.
- **Approval status:** draft; no customer commitment or authorization implied.

## Commercial proposal template

- Customer and contracting entity; intended use, country and target population.
- License modules/environments, white-label rights, included usage and billable event definition.
- Proposed fees, taxes, overage, term, renewal, onboarding and support.
- Hosting, security, identity, consent, Safety, Verify, content and integration responsibilities.
- Data-processing terms, subprocessors, retention, deletion, incident notification and audit.
- API version, compatibility/deprecation, service objectives and remedy (approved only if measurable).
- Assumptions, exclusions, validity period, approvals and signature authority.

Do not populate price, service commitment, data location, named subprocessor or deployment promise from assumptions.

## FAQ draft

**Is PAMHA Recommendations hosted and ready to integrate?** No shared hosted endpoint is evidenced. The repository has an API/SDK reference composition and a loopback-only synthetic demo.

**Does PAMHA diagnose, treat, triage or establish clinical effectiveness?** No. It is a recommendation infrastructure reference; relevance/engagement is not clinical effectiveness.

**Are professionals verified by PAMHA?** The code supports an injected authoritative verification lookup. No live PAMHA-Verify connection or genuine professional directory is supplied.

**Are crisis support and human escalation operational?** Safety is an injected required boundary in the recommendation coordinator. No live Safety, crisis service, human response team or emergency service exists here.

**Can customers use their own branding/catalogue?** The contracts are platform-neutral and opaque references permit that architecture. Commercial license, resource rights, hosted deployment and tenant entitlements remain to be built/agreed.

**What does it cost?** No approved rate card or measured cost exists. The repository includes clearly illustrative UK/EU GBP sensitivity assumptions only.

**What certifications or uptime does PAMHA hold?** No certification or measured availability is evidenced. No SLA should be quoted.

## Proposed service-level topics (not commitments)

Define service boundary, measurement window, availability formula/exclusions, latency percentile and workload, planned maintenance, incident severity and notification, support hours, response/restore objectives, dependencies, service credits/remedies, data recovery, reporting and termination. Do not insert numeric targets until a deployed service has representative measurements, resilient architecture, funded support and approved contract language. Current measured availability: **not available**.
