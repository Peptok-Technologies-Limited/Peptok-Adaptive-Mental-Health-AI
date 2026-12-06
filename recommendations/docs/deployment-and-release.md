# Deployment and release requirements

## Current artifact status

The repository provides Python source, a general WSGI API factory, and a fail-closed `create_production_wsgi_app` assembly gate. The gate requires a staging/production PostgreSQL repository, shared repository use, configured Safety/handoff/verification/community providers, coordinated deletion, and a deployment-wide rate limiter. It is not a production entry point or deployment: there is no production WSGI server, environment-specific configuration, secrets integration, database migration tool, staging or production deployment, release automation, or rollback mechanism. No deployment has been performed.

## Environment separation

Create separate development, test, staging and production resources and credentials. Do not use production user data in development/test. Use synthetic data for tests. Keep signing keys, database credentials and provider secrets in an approved secret manager; never in source control, `.env` committed files, container layers, URLs, logs or SDK clients.

The application is dependency-injected. The assembly gate checks several required production dependencies, but the host must still construct the tenant authenticator, consent verifier, PAMHA-Safety/Verify adapters, repository and services from validated environment configuration. Fail startup if required production dependencies are absent, insecure storage is selected, or a required policy is invalid. Provider ownership, secrets/configuration, server lifecycle, and deployment wiring remain unimplemented.

## Build and verification

The validation-only CI workflow runs a focused recommendation regression suite, Ruff checks, Bandit, and package build on Python 3.11. Tool/dependency versions are resolved at workflow time and are not locked. Tests use synthetic fixtures and injected providers. Release CI must additionally execute full functional tests in an environment with supported PyTorch, a dedicated dependency vulnerability scan, migration checks, API/SDK compatibility tests and artifact provenance. A successful CI job alone is not a deployment verification.

Do not deploy automatically from this repository until staging deploy, readiness checks, human approval where required, post-deploy verification, and rollback are implemented and exercised. The initial workflow is validation-only and never deploys to an environment.

## API and SDK compatibility policy

- `/v1` is the current API path. Additive changes must preserve existing response fields and semantics.
- Breaking request, response, authorization or pagination changes require a new versioned contract or an explicit migration path.
- Keep an SDK release compatible with the API versions it documents; test route shapes and error types against the API.
- Deprecation requires advance notice, a published removal date, a migration guide, and a way to identify active integrations. Usage/deprecation reporting is not currently available.
- Retries must remain restricted to idempotent operations or requests with an explicit idempotency key and server-side deduplication.

## Database migration and rollback gates

The SQLite reference schema uses initialization-time `CREATE TABLE IF NOT EXISTS`, not a versioned migration system. Before production, introduce a migration mechanism with a schema version table, backup-before-migration, forward and compatibility checks, tested rollback/restore procedures, and tenant data integrity checks. Application rollback must not silently roll back an incompatible schema.

## Deployment checklist

- [ ] Pin runtime and dependency versions; build and sign/version an immutable artifact.
- [ ] Complete threat model and security/privacy review; resolve critical findings.
- [ ] Provision isolated tenant credentials and least-privilege scopes.
- [ ] Configure TLS, gateway limits, distributed rate limiting, and upstream timeouts.
- [ ] Configure encrypted durable storage, migration, backups, retention, deletion and restore test.
- [ ] Verify consent, PAMHA-Safety, PAMHA-Verify and all provider failure behavior.
- [ ] Configure redacted structured logs, correlation IDs, durable metrics, alerts and on-call ownership.
- [ ] Exercise readiness/dependency diagnostics and confirm no secrets or sensitive narratives are logged.
- [ ] Run regression, security, migration, concurrency, load, fault and recovery tests on staging.
- [ ] Record release approval, rollout/stop criteria, and tested rollback steps.
- [ ] Validate tenant isolation and end-to-end privacy deletion/export in staging.
- [ ] Human operator authorizes any production promotion and verifies post-deployment health.

## No measured capacity claim

No load test or resource measurement is available. Set capacity, SLO, RTO, RPO, retention and scaling targets from business requirements, deployed architecture and representative measurements. Do not infer scale from unit tests or synthetic examples.
