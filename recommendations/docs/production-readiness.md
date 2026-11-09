# Production-readiness assessment

Assessment date: 2026-11-09. Status is evaluated independently per area; a single aggregate score would conceal release blockers. Evidence means repository implementation/tests only unless an external deployment/test is named. No external deployment, certification, penetration test, recovery drill, or pilot is evidenced.

| Area | Status | Evidence and remaining blocker |
|---|---|---|
| 1. Architecture | Ready with documented limitations | Modular reference architecture documented; actual service is one WSGI composition. Production dependency/hosting choices are not implemented. |
| 2. Security | Not ready | Request bounds, tenant scopes, optional process limiter and response headers exist; Bandit reported zero findings on recommendation sources. No independent threat review, penetration test, production secret lifecycle, gateway/WAF or dependency vulnerability audit. |
| 3. Privacy and governance | Not ready | Purpose-based consent interfaces and deletion hooks exist. No consent registry, formal legal assessment, verified export/correction process, encrypted production storage or cross-border/subprocessor governance. |
| 4. Authentication | Not ready | Authenticator is host-injected. Credential issue, rotation, revocation, tenant administration and admin roles are outside the repository. |
| 5. Tenant isolation | Ready with documented limitations | Principal-derived tenant scoping and cross-tenant integration tests exist. No production database row-level enforcement or adversarial test/independent review. |
| 6. Recommendation functionality | Ready with documented limitations | Four pillars and PAMHA-Adapt are functionally tested reference services. Heuristic ranking is not clinically validated; remote providers are not live. |
| 7. Safety | Not ready | Coordinator fails closed through injected Safety contract. No production Safety adapter, professionally reviewed safety suite, service-level agreement or crisis-detection validation. |
| 8. Data integrity | Not ready | SQLite provides transactions/version checks for reference operations. No production encrypted database, versioned migrations, durable workflow, backup or restore verification. |
| 9. API and SDK | Ready with documented limitations | Versioned WSGI contract, server-side Python SDK, request IDs, bounds, tests and optional in-process rate limiter. No durable distributed quota, health/readiness diagnosis, pagination, production compatibility program or stable service release. |
| 10. Performance | Not assessed | No representative benchmark, load/concurrency/stress test, resource profile, capacity or cost measurement. |
| 11. Monitoring | Not ready | Request IDs and optional process-local counters exist. No durable telemetry, tracing, dashboard, alert routing, dependency probes or on-call operation. |
| 12. Backup and recovery | Not assessed | No production backup system, restore test, measured RTO/RPO or disaster-recovery evidence. |
| 13. Deployment | Not ready | No WSGI server entry point, container, environment manifests, secret integration, staging/production configuration or actual deployment. |
| 14. CI/CD | Ready with documented limitations | Validation-only GitHub Actions workflow added; its configured test selection/build/lint were verified locally, but it is not yet demonstrated on GitHub and has no deployment approval, deployment, rollback, dependency audit or staging gates. |
| 15. Documentation | Ready with documented limitations | Architecture, deployment/release, operations, audit and this checklist are documented. They are operator templates, not proof of operational execution. |
| 16. Enterprise operations | Not ready | No tenant control plane, credential lifecycle, usage metering, quotas, billing, administrator portal, support/on-call capability or independent customer pilot. |

## Release decision

**Development-only.** Critical authentication, data encryption, external Safety/Verify, consent administration, database, monitoring, recovery, and deployment controls are not supplied or verified. Do not connect real users or represent the service as production-ready. A staging deployment cannot be claimed until an operator deploys and verifies it.

## Evidence required to change statuses

- Documented threat model, independent security/privacy review, dependency/security scan, and remediation evidence.
- Tenant credential issuer/revocation, admin authorization, gateway quotas, and cross-tenant tests against the selected production datastore.
- Encrypted durable database, migrations, retention/deletion/export workflows, backups, and measured isolated restore drill.
- Live consent, PAMHA-Safety and PAMHA-Verify adapters with outage/failure exercises.
- Staging deployment, readiness checks, rollback exercise, SDK/API compatibility checks and human release approval.
- Durable redacted logs/metrics, alerts, incident ownership and tabletop exercise.
- Representative concurrency/load/recovery tests; documented and measured capacity before any scale claim.
