# PAMHA Recommendations

PAMHA Recommendations provides a platform-neutral foundation and local reference services for four support pillars. It is not a diagnostic, treatment, clinical triage, or efficacy-determination system.

## Pillars

| ID | Pillar | Implemented service surface |
| --- | --- | --- |
| REC-001 | Content | Governed content catalog, filters, availability, related resources, review and rights gates. |
| REC-002 | Coping Tools | Consent-gated journaling, gratitude, bounded breathing sessions, and habit tracking. |
| REC-003 | Professional Help | Verification-aware discovery, preference matching, preparation, referrals, and provider interfaces for booking and Safety-authorized handoff. |
| REC-004 | Support Groups | Moderated group discovery, age eligibility, membership lifecycle, capacity checks, and safety reports. |

These are four independently owned pillar service capabilities. PAMHA-Adapt is the coordination layer that may consume their versioned, platform-neutral contracts; it does not own their catalogues, domain workflows, or service lifecycles. The current versioned WSGI adapter can host the services together as a local reference composition, which is not a requirement that they be deployed or licensed as one coupled application. The implementation uses opaque references and injected authentication, consent, verification, booking, Safety, facilitator, and handoff interfaces. No live external provider is implied.

## Repository map

- `taxonomy/` and `schemas/`: Stage 1 taxonomy and JSON contracts.
- `governance/`: safety, evidence, licensing, privacy, and review requirements.
- `docs/`: architecture, taxonomy/schema references, Stage 2 models/workflow, API, service, privacy, integration, and roadmap.
- `content/`, `coping_tools/`, `professional_help/`, `support_groups/`: pillar-specific guides.
- `evaluation/`: synthetic offline evaluation dataset, explicit-label metrics, event contract, and measurement limits.
- `docs/production-*`, `docs/deployment-and-release.md`, `docs/operations-runbook.md`: Stage 7 readiness and operator requirements.
- `commercial/`: Stage 8 capability audit, product/package/licensing/pricing proposals, onboarding, sandbox demo, operational gaps, legal/IP register, pilot, go-to-market and sales drafts.
- `src/pamha_core/recommendations/`: models, validation, workflow, SQLite repository, pillar services, evaluation analytics, and WSGI API.
- `tests/test_recommendation_*.py`: taxonomy, models, services, and API tests.

## Architecture and data flow

The Stage 4 PAMHA-Adapt reference service coordinates four-pillar candidate generation, context aggregation, eligibility, Safety restrictions, explainable heuristic ranking, preferences, and feedback. Each pillar remains an independent service and source of truth for its domain; Adapt consumes candidates and metadata through service contracts and returns a coordinated result without absorbing pillar data ownership or lifecycle. It accepts optional trusted adapters for Insights, Score, Memory, and Knowledge, but none are installed by default. A current affirmative PAMHA-Safety decision is required for generation; PAMHA-Verify or an authorized verifier establishes professional eligibility. Neither ranking nor a language model may override these modules.

The Stage 6 evaluation package provides a deterministic offline contract runner over synthetic cases, explicit-judgement ranking metrics, consent-gated tenant-scoped event reporting, and optional in-process request timing. It does not contain real user events or professional/clinical validation. See [Stage 6 audit](stage-6-audit.md), [evaluation reference](evaluation/README.md), and [evaluation and continuous-improvement specification](docs/evaluation-and-continuous-improvement.md) for precise limitations.

Stage 7 adds optional bounded in-process per-tenant throttling and deployment/security/operator documentation. The overall status remains **Development-only**: no production hosting, credential lifecycle, encrypted persistence, live Safety/Verify, backups, durable monitoring, or customer deployment is implemented. See the [Stage 7 audit](stage-7-audit.md) and [production-readiness assessment](docs/production-readiness.md).

Stage 8 adds an evidence-based commercial capability audit, illustrative UK/EU pricing model, proposed packages, onboarding and governance materials, plus a local-only sandbox demonstration that uses the actual WSGI API and Python SDK with conspicuously synthetic provider/resource fixtures. No shared hosted sandbox, self-service enterprise administration, billable metering, real provider directory, live crisis service, contract, pricing offer or customer pilot is provided. See the [Stage 8 commercial package](commercial/README.md).

Recommendations use opaque content, provider, group, subject, and consent references. The recommendation bundle is a transport envelope, not a mandate to share storage or deploy all pillars together. Integrating platforms supply authentication, licensed resources, consent decisions, storage/deployment controls, UI, and business processes. No Peptok-specific schema or identity dependency is required.

## Running tests

From the repository root:

```shell
python -m pytest tests/test_recommendation_framework.py tests/test_recommendation_models.py tests/test_recommendation_services.py tests/test_recommendation_api.py tests/test_knowledge_taxonomy.py
```

## Deployment constraints

The SQLite repository is a local reference backend, not a hardened production data store. It does not encrypt data at rest; production deployments must supply encrypted storage, protected backups, operational retention/deletion, and appropriate transport security. The WSGI adapter relies on an injected authenticator that returns a trusted `TenantPrincipal`. Configure least-privilege scopes, consent verification, request limits, monitoring, and per-tenant data lifecycle controls at integration time.

External booking, referrals, Safety escalation/human handoff, professional synchronization, notifications, facilitator verification, and group communications only work when trusted provider adapters are configured. Without an adapter, these paths fail explicitly or remain non-transmitting; they do not simulate success.

Private journal, gratitude, preparation, feedback, and membership records are consent-gated where required and can be deleted through privacy operations. Audit events intentionally contain metadata rather than sensitive record bodies. Retention and deletion obligations for platform copies, backups, logs, and derived caches remain the deploying platform's responsibility.

## References

Start with the [architecture](docs/architecture.md), [production architecture](docs/production-architecture.md), [production-readiness assessment](docs/production-readiness.md), [deployment and release requirements](docs/deployment-and-release.md), [operations runbook](docs/operations-runbook.md), [intelligence documentation](intelligence/README.md), [external platform integration and Python SDK](integrations/README.md), [Stage 5 audit](stage-5-audit.md), [Stage 6 audit](stage-6-audit.md), [Stage 7 audit](stage-7-audit.md), [evaluation reference](evaluation/README.md), [evaluation governance](docs/evaluation-and-continuous-improvement.md), [pillar implementation](docs/pillar-implementation.md), [API reference](docs/api-reference.md), [module integration](docs/module-integration.md), [security and privacy](docs/security-and-privacy.md), [taxonomy reference](docs/taxonomy-reference.md), [data schema](docs/data-schema.md), [governance policy](governance/recommendation_policy.md), and [development roadmap](docs/development-roadmap.md).
