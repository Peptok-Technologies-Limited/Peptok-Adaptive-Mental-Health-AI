# PAMHA Inference — Stage 8: Deployment and Enterprise Readiness

## Readiness decision

**No readiness classification is earned yet (below A — Development Complete).**
This repository now has a synchronous authenticated reference WSGI API,
container build files, an OpenAPI contract, local acceptance tests, and an
operator deployment guide. However, the actual system still lacks streaming
and cancellation, shared production identity/tenant storage, production
multi-instance coordination, AWS Terraform, a staging deployment, and verified
production model/assets. Therefore it is not staging-ready, production
deployed, enterprise-pilot-ready, or enterprise-production-ready.

The Docker and Compose definitions are unbuilt in this environment because
Docker is unavailable. No cloud resources were provisioned. Do not interpret
these files or local tests as a production deployment or independent security
certification.

## Full-system audit

This audit assessed the inference implementation and deployment-facing
repository surfaces across Stages 1–8. The `docs/pamha-inference-stage-1.md`
and Stage 7 audit provide prior baseline evidence; the implementation was
rechecked against the current registry, loader, engine, performance,
authorization, observability, API, tests, CI and package configuration.

| Stage or area | Observed implementation | Acceptance gap / deployment blocker |
| --- | --- | --- |
| 1 — Core architecture | PyTorch decoder Transformer, tokenizer, corpus governance and local training/evaluation exist. | No approved trained production checkpoint or performance evidence in the workspace; model quality and clinical suitability are unestablished. |
| 2 — Registry and loading | Local SQLite registry, versioned manifests, artifact checksums, tokenizer validation, weights-only loader and lifecycle manager are implemented. | Registry and artifact store are local single-host facilities, not shared/managed storage; local filesystem permissions remain part of the trust boundary. |
| 3 — Generation | Registry-backed `GenerationEngine` returns structured result metadata. Runtime device/precision selection is configurable, and sampling uses an isolated per-request PyTorch generator. | KV cache is not wired into model forward. |
| 4 — API and streaming | `POST /v1/generations` uses the shared internal `InferenceService` contract and registry-backed implementation, with bearer authentication, model authorization, request/token limits, health routes, protected aggregate metrics and an OpenAPI 3.1 contract. | Synchronous WSGI only. Streaming, cancellation, backpressure, client disconnect handling and TTFT measurement are absent. It must run behind TLS and a supported production ingress/server. |
| 5 — Performance | In-process scheduler, batching and synthetic benchmark primitives exist. Per-tenant active-request limits, bounded waiting capacity and queue wait timeouts are enforced by the request guard. | No continuous batching, shared/distributed queue, measured GPU utilization or capacity baseline. |
| 6 — Security and tenancy | API keys can be supplied via a read-only startup credential file; a trusted authenticator creates principals and model authorization runs before execution. | A security review found default model authorization failed open when grants/policies were empty. Fixed to deny by default with a regression test. Credential rotation currently requires configuration replacement and service restart. Rate limits and metrics are process-local. |
| 7 — Observability and reliability | Local counters/gauges/histograms, privacy-conscious JSON logs, context-local traces, health checks, alerts, circuit breaker, technical evaluation and regression records exist. | No OpenTelemetry exporter, central metrics/logging, external alert delivery, process/GPU/disk metrics, or durable evaluation-run service. No measured SLO. |
| 8 — Deployment | A non-root CPU-first Dockerfile, Compose local integration configuration, pinned runtime dependencies, secret/model mounts, bounded container settings, healthcheck, WSGI factory and generic client example are present. | Docker was not available to build/run these assets. No Terraform, cloud networking/IAM, managed key store, staging environment or deployment pipeline to an environment is supplied. |

### Security and trust boundary

The WSGI adapter never accepts a tenant ID in the generation body and obtains
the principal only from the injected authenticator. The example service
authenticator hashes configured API keys and compares digests; raw keys are
not stored in the `TenantManager`. The local credentials JSON still contains
plaintext keys and must be mounted as a secret with restrictive host access,
not checked into Git or included in an image. Production should replace this
single-instance mechanism with the organization's approved identity provider
or secret lifecycle and provide rotation/revocation without worker restart.

The API avoids logging request content and returns generic inference failures.
TLS is not terminated by the WSGI application: use an approved TLS ingress or
reverse proxy. The in-memory tenant manager is application authorization, not
a hostile-tenant database boundary. This repository does not establish
regulatory compliance or guarantee protection against a compromised host,
operator, process, or storage administrator.

## Architecture and deployment topology

```text
External / internal client
       | TLS (deployment ingress; not included)
       v
Single inference host
  Gunicorn sync worker (1 process / 1 worker)
       | bearer principal + tenant/model policy + in-process quota
       v
WSGI generation adapter --> GenerationEngine --> ModelManager / lease
                                 |                       |
                                 +--> inference monitor  +--> SQLite registry
                                                        +--> local model/tokenizer files
```

The current release path is intentionally one host and one worker. The API
process loads the configured active model versions and serves them in-process.
Do not scale API replicas or GPU workers against a shared SQLite path: leases,
quotas, tenant state and metrics are process-local and the registry has no
cross-host coordination. A future split should use a stateless API, authenticated
queue, separately managed CPU/GPU execution workers, shared durable registry,
object storage, and explicit idempotency/cancellation semantics. No such
distributed architecture is implemented here.

CPU is the default. The Dockerfile builds a CPU PyTorch image. A CUDA image
requires building with a compatible PyTorch CUDA wheel/index and CUDA-capable
host/runtime; setting `PAMHA_DEVICE=cuda` alone does not install GPU support.
GPU memory sizing and model resident-memory limits have not been measured.

## Local deployment and acceptance

Prerequisites: Docker Engine/Compose, a registered and activated model with
valid artifacts under the registry root, and a locally generated API key.
Because model registration/activation is an operator workflow, a clean checkout
has no model and will intentionally fail service startup rather than report
ready without a required active model.

1. Build the image and prepare local configuration:

   ```powershell
   Copy-Item deployment\local.env.example deployment\local.env
   Copy-Item deployment\tenant-credentials.example.json deployment\tenant-credentials.json
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```

   Put the generated value in the ignored local credentials file, not in shell
   history or source control. Configure the tenant's least-privilege
   `permissions` and `model_access` and point `PAMHA_REQUIRED_MODELS` at an
   active, approved version.

2. Place the validated registry and artifacts under `deployment\state` using
   the model registration/activation workflow described in
   [Stage 2](pamha-inference-model-registry.md). Keep this directory private.

3. Run `docker compose -f compose.yaml up --build`. The local port is bound only
   to `127.0.0.1:8000`. Check `GET /health/live` and `GET /health/ready`.

4. Validate a synthetic request with the client in
   [examples/inference_client.py](../examples/inference_client.py), setting
   `PAMHA_INFERENCE_URL=http://127.0.0.1:8000`, the API key, model ID and
   registered model version. This local HTTP endpoint is not encrypted; never
   expose it beyond loopback or use real sensitive prompts.

5. Test unauthorized credentials, cross-tenant model denial, revoked/replaced
   credentials, request and token limits, unknown models, registry/artifact
   unavailability, container restart, graceful SIGTERM, and restore from a
   backup in an isolated test environment before any staging use.

The WSGI application exposes `/openapi.json`; API responses include a
server-generated request ID. The API supports synchronous
`POST /v1/generations` only. No stream endpoint is documented or implied.

## Configuration and model deployment

| Setting | Meaning |
| --- | --- |
| `PAMHA_REGISTRY_ROOT` | Persistent local registry and artifact root; mount with operator-controlled access. |
| `PAMHA_TENANT_CREDENTIALS_FILE` | Read-only JSON secret file containing tenant ID/name, API key, explicit permissions and allowed model IDs. |
| `PAMHA_DEVICE` | `cpu` by default; `cuda` requires a CUDA-enabled PyTorch image and host. |
| `PAMHA_PRECISION` | Validated model precision, such as `fp32`; it must be supported by the model manifest and hardware. |
| `PAMHA_REQUIRED_MODELS` | Comma-separated active model IDs which must load before service starts; defaults to all active registry models. |

`create_app()` intentionally does not create a release verifier. A deployment
must inject its trusted `ModelReleaseVerifier` into the WSGI factory; without
that provider active model startup fails closed. The example Docker command
does not supply a verifier and is therefore only a packaging/reference setup,
not a runnable production model deployment.

Model release remains separate from application image release:

1. Produce an inference-only state-dict artifact from a trusted source; never
   put model weights in the image.
2. Register an immutable manifest and verify checksums/tokenizer compatibility.
3. Validate and load the candidate, then run the approved technical evaluation.
4. Activate only after an operator approves results and access grants.
5. Roll back via the model lifecycle manager to a known-good version; retain the
   previous artifacts and verify readiness after change.

The service factory preloads required active models before serving. It does
not register, promote, or download models. The artifact interface currently
uses local storage. S3 retrieval and cloud IAM integration are not implemented.

## Containers and CI/CD

The multi-stage `Dockerfile` installs a pinned CPU PyTorch build, JSON Schema
runtime and Gunicorn; the final process runs as UID/GID 10001, uses one
synchronous worker, receives SIGTERM for graceful shutdown, and contains no
application secrets or model weights. Compose makes the filesystem read-only
except the private persistent registry mount and `/tmp`, drops Linux
capabilities, disables privilege escalation, sets process/CPU/memory limits,
and defines an HTTP liveness check. Compose resource limits are local
development defaults, not measured production sizing.

`uv.lock` resolves the Python dependency graph, and CI verifies a hash-pinned
runtime export in `deployment/requirements-runtime.lock`, including the CPU
Torch wheel. Docker installs from that export using the PyTorch CPU index and
pins its Python base image by digest; CUDA builds must lock a PyTorch wheel
compatible with the target driver/runtime and scan it separately. CI is
configured to produce a CycloneDX SBOM and GitHub artifact attestations for
Python distributions. Trusted runs are configured to produce a short-retention
OCI image artifact with BuildKit SBOM/provenance and a GitHub attestation for
its digest. Container publishing and registry-bound image attestations remain
release-environment work because this repository does not publish an image.

GitHub Actions currently validates selected tests, lint, package build, and
recommendation security. Extend/require the Stage 8 API/service tests and
inference security scan before release. This repository does not publish an
image, deploy to staging/production, perform image vulnerability scanning or secret scanning,
or gate releases with environment approvals. No production credentials belong
in GitHub workflow files. A production release should require protected
environment approval, immutable artifact digest promotion, vulnerability and
secret scanning, staging acceptance, and rollback evidence.

## AWS and other infrastructure

The application is cloud-neutral at its WSGI boundary; its current storage and
tenant state are not cloud-neutral production adapters. No AWS infrastructure
was created or deployed. Terraform is intentionally not supplied yet: an AWS
resource definition would be premature while serving is single-process,
SQLite-backed and coupled to local artifact paths, with no established network,
identity, artifact-retrieval, or scaling contract. Do not apply a generic EC2
module as if it were the production architecture.

An eventual cost-conscious AWS design should start with one operator-managed
EC2 host/container and no automatic GPU provisioning, private model storage
with versioning and encryption, least-privilege instance role, Secrets Manager
or an approved secret injector, CloudWatch logs/metrics, TLS termination, and
restricted network access. Add an ALB, managed database, queue, ECR automation,
GPU fleet or autoscaling only after an actual workload and shared-state design
justify them. Use equivalent primitives in private cloud or other providers.
Resource costs depend on region, storage, network and instance choice and are
not estimated or incurred by this repository.

## Operations, privacy, retention and recovery

- Request prompts and generated content are processed in memory and returned
  to the caller. The API does not write them to the registry or standard logs.
- API keys are held in a read-only startup secret file and hashed in memory;
  rotate by updating the secret file and restarting. The sample file is ignored
  by Git. Never include it in support bundles, logs or backups unencrypted.
- Operational metadata includes registry manifests/events, tenant/model
  settings, logs, metrics, and evaluation run records. Set retention and access
  policies in the deployment platform; process-local metrics disappear on
  restart. No customer-content retention or training on prompts is implemented.
- Back up the registry SQLite database, model manifests, checkpoint and
  tokenizer artifacts, approved evaluation data/results, non-secret runtime
  configuration, and audit records as a consistent protected set. Use encrypted
  access-controlled storage, integrity checks, version retention, and a
  separate secret re-provisioning process. Back up no raw API key.
- Restore to an isolated host, verify artifact hashes and manifest identities,
  restore configuration/secrets through authorized channels, preload required
  models, run synthetic evaluation, then validate readiness before switching
  traffic. No backup automation or restore drill is included.

Proposed **targets only**: RPO <= 24 hours for registry/configuration changes
and RTO <= 8 hours for a single-host restore. Neither target has been tested or
is a commitment. Production owners must determine business impact, backup
frequency, retention, recovery staffing, and test evidence before adopting
these values.

Use the Stage 7 [operations runbooks](pamha-inference-stage-7.md#backup-restore-and-runbooks)
for service/model unavailability, load failure, resource pressure, latency,
queue saturation, authentication failure, tenant isolation, rollback and
backup recovery. A security incident must follow the organization's incident
process. Do not copy prompts or generated content into incident tickets.

## Enterprise integration contract

The synchronous public API uses bearer authentication, explicit model ID and
version, JSON generation options, and returns request ID, generated text,
token counts, model identity and early-stop state. Supported errors include
401 unauthorized, 403 forbidden, 413 oversized body, 422 invalid/over-limit
request, 429 quota exceeded, 500 generic inference failure and 503 readiness
failure. The API and internal callers share a registry-backed `InferenceService`
contract. The `RequestGuard` tracks rate limits, active requests and bounded
queue wait per tenant in process memory; generation and prompt bounds are
checked against the configured quota object. The included service factory
uses one shared `TenantQuota` policy for all tenants, and all quota state
resets on restart. This is not suitable as a distributed or contractual quota.

An independent integrator must obtain a tenant credential through an
operator-approved channel, use TLS, request only granted models/scopes, keep
the bearer key in a secret store, set timeouts, handle non-2xx errors without
logging prompts, and pass request IDs to support. The generic example has no
Peptok-specific dependency. There is no customer endpoint, customer deployment,
SDK package, streaming protocol, billing/usage contract, or SLA.

## Final acceptance status and remaining blockers

Implemented locally: API/authentication adapter, API contract, limits, model
authorization, deny-by-default correction, health endpoints, protected
aggregated metrics, non-root CPU Docker/Compose definitions, environment
templates, external Python client example, and regression tests.

Not verified or absent: Docker build/start in this environment, actual
registered production checkpoint, streaming/cancellation, CUDA image/runtime,
horizontal worker safety, durable shared tenant quotas, external identity and
credential rotation, cloud infrastructure/IaC, TLS termination, managed model
storage, production monitoring/alerts, security/image/dependency/secret scans,
backup restore drill, staging deployment, load/capacity tests, and independent
enterprise pilot evidence.

Accordingly Stage 8 implementation is **incomplete** and no A–E deployment
readiness category is awarded. No Stage 8 follow-on or unrelated PAMHA module
work is included.
