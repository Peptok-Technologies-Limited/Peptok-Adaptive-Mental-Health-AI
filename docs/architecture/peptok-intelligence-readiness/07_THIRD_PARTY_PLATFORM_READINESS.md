# Third-Party and Platform Readiness

## Observed platform dependencies

| Component | Evidence in the repositories | Readiness / required action |
|---|---|---|
| Peptok API runtime | NestJS API with modular application registration; current `AppModule` registers Wellbeing, Community, Messaging, Notifications, WellnessHubs and other application modules. | Application backend is actively implemented. Confirm actual deployed module/config versions; PeptokAI is not registered in the inspected root module. |
| Peptok identity | Firebase Admin dependency and `FirebaseIdentityProvider` implementation. | Peptok identity is distinct from PAMHA tenant principals. Define secure service-to-service token exchange and trusted identity/tenant mapping; do not treat Firebase user tokens as PAMHA service credentials without explicit design. |
| Peptok persistence | Prisma with PostgreSQL adapter; schema holds application and wellbeing/social data. | Keep these records Peptok-owned. Define only minimal read/egress adapters and consented purpose views; no PAMHA replica of the application database. |
| PAMHA-Core API composition | `platform_api.py` and `intelligence/runtime.py` provide WSGI composition, versioned route dispatch and capability catalogs. `gunicorn` is an optional `serve` extra; FastAPI is not a PAMHA-Core dependency. | This is code-level infrastructure, not a verified hosted API deployment. Complete and evidence PAM-001–PAM-012: unified service assembly, compatibility, orchestration, real readiness, consistent validation/errors, resilience, idempotency, tracing, configuration/secrets and independent operations. |
| PAMHA inference runtime | Python/PyTorch model and authenticated generation API, model registry/loader, health and metrics. | Software exists but no active checkpoint was found. Requires runtime deployment, accelerator/capacity choice, supported model registry, active weights and verified readiness. |
| PAMHA knowledge retrieval | Optional `sentence-transformers` knowledge dependency and retrieval interfaces. | No approved production knowledge corpus or end-to-end Peptok corpus adapter was verified. Evaluate index source rights, update/removal, region and embedding provider before enabling. |
| PAMHA database | `psycopg`/PostgreSQL dependency and multiple governed state/registry abstractions. | Production storage, backup, encryption, tenancy, retention and deletion configuration were not verified. Do not equate development database code with deployed service readiness. |
| PAMHA serving app bundled in Peptok | `D:\Abibama Technologies Projects\peptok\PeptokApps\pamha\serving\src\peptok_pamha\app.py` imports FastAPI and exposes only `GET /health`; its app description says inference is not implemented. | This is a separate Peptok-side health stub, not PAMHA-Core's API composition layer and not a substitute for Insights, recommendations, privacy or engine APIs. Do not treat it as the deployed intelligence service. |
| PAMHA client configuration | Peptok environment keys include `PAMHA_BASE_URL`, `PAMHA_API_TOKEN`, `PAMHA_INFERENCE_BASE_URL`, `PAMHA_INFERENCE_API_TOKEN`, `PAMHA_INFERENCE_MODEL_ID` and `PAMHA_INFERENCE_MODEL_VERSION`. | Secret values were not inspected. Use a managed secrets system, separate credentials per environment, rotation and least privilege; never bake credentials into mobile/web clients. |
| External model vendor | No approved OpenAI/Anthropic/Azure/Bedrock/Vertex or other mental-health model provider binding was evidenced in the inspected PAMHA provider layer. | Provider choice remains a founder decision. Before use, review data processing, region, retention, model-training use, subprocessors, deletion, safety, change notice, cost and service SLA. |
| External safety assessor | Risk engine accepts an external safety provider; no configured assessor was verified. | Must be independently validated and contractually/service-operationally governed. A generic model endpoint is not a crisis-assessment service. |
| Content/media storage | Peptok services include local content storage abstractions and optional attachment storage. | Production storage provider, access policy, encryption, malware scanning, retention and cross-service URL handling must be verified before sending any content to PAMHA. Keep assets in Peptok. |
| Notifications | Peptok owns notification modules and workflows. No PAMHA delivery integration was found. | Keep push/email/SMS provider credentials and delivery in Peptok. PAMHA may suggest content only under approved consent; Peptok applies opt-outs, quiet hours and caps. |

## Provider decision checklist

For each hosted model, embedding, moderation, analytics or cloud provider, require:

- named service, region, data-flow diagram, tenant boundary and exact fields transmitted;
- approved purpose and user notice/consent; retention, training-use, log and deletion terms;
- subprocessors, cross-border transfers, breach notice, audit rights, incident process and exit plan;
- security controls, key custody, network egress allowlist, service identity, rotation and access review;
- model/version pinning, change notification, reproducibility or documented limitations, safety evidence and rollback;
- availability, latency, throughput, rate limits, cost, quota, support and outage fallback;
- confirmation that high-sensitivity journal/message content is not used by default or for provider training;
- contractual and privacy/legal review appropriate to the jurisdiction and intended product use.

## Deployment acceptance

Before calling a third-party-backed service production-ready:

1. Deploy separate development/staging/production resources with no shared secrets or datasets.
2. Verify service identity, scoped credentials, TLS, network restrictions, encrypted persistence and backup restore.
3. Confirm health/readiness reports actual model/provider availability rather than process liveness alone.
4. Prove provider timeout, quota exhaustion, malformed output, revocation, deletion and region outage behavior.
5. Demonstrate redacted logging and trace correlation; no prompts, messages, journals, tokens or subject identifiers in metrics.
6. Document provider/model/version and data location in the operational register; rehearse credential rotation and shutdown.
7. Obtain provider, privacy, security, clinical/safety and product approval for each enabled modality.

No third-party credentials or secret values were read during this audit. No cloud environment, model endpoint or vendor contract was tested.

## Platform-independence conclusion

PAMHA-Core is source-level platform-independent: its Python package and WSGI APIs do not import Peptok's NestJS, Firebase or Prisma runtime. The platform gateway accepts configured services and tenant principals rather than binding to Peptok-specific routes. What remains unproven is an independently deployable, operated and monitored environment with a complete compatible contract. Complete PAM-012 and the other PAM-001–PAM-012 serving gates before external-platform claims; do not build third-party onboarding abstractions that are not needed for the Peptok pilot.
