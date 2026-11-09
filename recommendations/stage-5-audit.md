# Stage 5 repository audit

Audit date: 2026-11-09

## Repository and stack

The repository is Python (`requires-python >=3.10`) with setuptools and pytest. The existing external HTTP boundary is a framework-neutral WSGI adapter under `/v1/recommendations`; authentication is injected as a callback that must return a trusted `TenantPrincipal`. There is no existing TypeScript/JavaScript SDK or API framework, and no existing first-party integration registration/credential service was found. The recommendation reference repository is SQLite JSON storage, tenant-scoped at the record layer, and does not encrypt data at rest.

## Stage 1–4 foundations verified

| Stage | Repository evidence | Verification and qualification |
|---|---|---|
| 1 — Taxonomy and contracts | `recommendations/taxonomy/`, `recommendations/schemas/`, `recommendations/docs/` | Taxonomy and schema tests pass; machine-readable four-pillar taxonomy exists. |
| 2 — Models and workflows | `src/pamha_core/recommendations/models.py`, `validation.py`, `workflow.py` | Model and framework tests pass, including pillar-specific bundle validation and approval transitions. The approval workflow is an in-memory reference, not durable production workflow state. |
| 3 — Pillar services/API | `services.py`, `storage.py`, `api.py` and service/API tests | Content, coping tools, professional help, and moderated support-group service surfaces exist and the WSGI routes are exercised. SQLite is a local reference backend; external verification, booking, consent, Safety, and handoff behavior depends on injected providers. |
| 4 — PAMHA-Adapt coordinator | `src/pamha_core/recommendations/intelligence/` and `tests/test_recommendation_intelligence.py` | A real coordinator calls the existing pillar services. Tests generate eligible candidates across REC-001 through REC-004, verify explanation metadata, preferences/feedback repeat controls, age/staleness constraints, and fail-closed Safety. Ranking is a deterministic heuristic, not clinically validated. Safety and optional PAMHA context modules are injected contracts, not deployed integrations. |

Baseline command executed:

```shell
uvx --python <selected Python 3.16 interpreter> --with pytest pytest tests/test_recommendation_framework.py tests/test_recommendation_models.py tests/test_recommendation_services.py tests/test_recommendation_api.py tests/test_recommendation_intelligence.py tests/test_knowledge_taxonomy.py
```

Result: **56 passed**.

## Stage 5 capabilities absent or incomplete

- No integration registration or tenant-configuration administration API.
- No built-in client credential issuance, key rotation/revocation, or secret storage. Existing authentication is intentionally host-injected.
- No user identity registry or persisted consent lifecycle; the existing services accept opaque user/consent references and delegate consent verification.
- At the time of the Stage 5 audit, no API rate limiter, usage/health analytics, or billing hooks existed. Stage 6 added bounded reference analytics; Stage 7 adds an optional process-local per-tenant limiter. Production distributed limits, billing, and durable monitoring remain absent.
- Existing recommendation history is bounded by service limits but the API does not provide cursor pagination.
- No distributable external SDK or executable third-party integration examples.
- No production storage encryption, deployment server, TLS termination, or operational monitoring is included.

## Stage 5 implementation boundary

Stage 5 should add only reusable integration surfaces that can be implemented against the actual repository. It must not claim production onboarding or security controls where the host must still supply authentication, consent authority, TLS, durable encrypted storage, and rate limiting. The four pillar services remain independent; PAMHA-Adapt coordinates through their contracts. No Peptok-specific identity, schema, UI, or special engine behavior is introduced.

## Implemented Stage 5 integration slice

- Extended the existing WSGI adapter, not a second API framework. Responses include a safe `X-Request-ID`; `/v1/health` is explicitly liveness-only. Recommendation routes continue to invoke the actual coordinator and existing tenant-scoped services.
- Added a server-side standard-library Python SDK for generation, refresh, retrieval, history, explanation, preferences, dismissal, save/activity/feedback, history reset, privacy erase, status, and liveness. It requires HTTPS except explicitly enabled loopback HTTP in development; it bounds response size and retries only idempotent GET requests.
- Added a real HTTP integration test for four-pillar generation and SDK lifecycle calls, plus a two-tenant HTTP test with different enabled-pillar policies and distinct test catalogue records. Cross-tenant record retrieval is rejected.
- Added executable generic, coping/content-only wellness, and Peptok reference examples. All three execute against the actual WSGI test API; Peptok receives no special handling.
- Added developer docs for what is implemented and the explicit production integration gaps.

## Completion status

This is a **functional reference integration slice, not production-ready or full Stage 5 completion**. Tenant onboarding/credential lifecycle, persistent identity and consent administration, server-side rate limiting, cursor pagination, usage reporting, a production encrypted backend, deployment operations, and independent external hosting remain unimplemented. Usage and billing are not claimed. A real deployable test tenant with production PAMHA-Safety/Verify and consent adapters was not available; integration tests use clearly local test providers.
