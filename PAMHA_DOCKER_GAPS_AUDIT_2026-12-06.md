# PAMHA Docker Setup — Gap Audit

**Audit date:** 2026-12-06

**Repository commit reviewed:** `d28f5b4`

**Scope:** `Dockerfile`, `compose.yaml`, `.dockerignore`, container CI, runtime
service factory, and the deployment documentation.

## Executive assessment

The repository has a **reasonably hardened, CPU-first container build
template**, but it is not yet a verified deployable inference container. The
strong local controls include a digest-pinned Python base image, hash-pinned
runtime dependencies, a non-root runtime user, and restrictive Compose
settings. CI is configured to build an OCI image, scan high/critical OS and
library vulnerabilities, and produce SBOM/provenance evidence.

The principal blocker is functional: the stock image entrypoint does not
provide the trusted model-release verifier required by the inference service,
and the service also requires a registered active model. The checked-in
Compose configuration supplies neither. As documented, the image is a
packaging/reference setup, not a ready-to-run inference deployment.

Docker, Podman, Terraform, and Trivy were unavailable in the audit
environment. The implementation updates below add CI coverage, but no current
hosted workflow result has yet been independently checked.

## Findings

### DKR-01 — Stock image entrypoint cannot serve a model

**Severity: HIGH — deployment blocker**

The Dockerfile starts Gunicorn with
`pamha_core.inference.service:create_app()` ([Dockerfile](./Dockerfile#L46)).
`create_app` accepts an injected verifier or loads one through the configured
trusted factory; the repository does not ship a production factory
([service.py](./src/pamha_core/inference/service.py#L25)). The model manager
fails closed when no trusted verifier is configured
([manager.py](./src/pamha_core/inference/manager.py#L47)). The service also
requires an active model at startup ([service.py](./src/pamha_core/inference/service.py#L58)).
Compose sets `PAMHA_REQUIRED_MODELS=pamha-core` through the example
environment but provides no model registry/artifact or verifier.

**Impact:** A clean Compose setup cannot become ready; adding model files alone
does not solve the missing verifier. This is a fail-closed safety property, but
there is no supported stock-image configuration path for supplying the required
provider.

**Original recommended action:** Define an explicit deployment factory/provider
loading contract for the trusted verifier and model release. Keep missing or
invalid approval fail-closed. Add an image-level smoke test using an isolated
synthetic model/release fixture; do not ship a development verifier as a
production default.

**Implementation update:** Trusted verifier factory loading and a CI-only
synthetic verifier/model acceptance fixture are now present. This proves the
image can execute with explicit test dependencies; it does not add a production
verifier or active model to the stock image, so deployment remains blocked
until those deployment-owned assets are supplied.

### DKR-02 — Build context exclusions need broader local-file coverage

**Severity: MEDIUM — build-context exposure risk**

Compose builds with the repository root as its context
([compose.yaml](./compose.yaml#L3)). `.dockerignore` excludes Git, Python
environments, data, checkpoints, common `.env` files, Terraform state and
`.tfvars`, plus explicitly named deployment files
([.dockerignore](./.dockerignore#L1)); broader database/private-key exclusions
remain open.

At the original audit baseline, root/nested `.env` files, Terraform state and
variable files, local SQLite/database files, private key files, and other
local credential/config files were not excluded. `.gitignore` rules do not
automatically apply to a Docker build context. The current Dockerfile copies
only named files and does not copy unused files into the image; remote
builders may nevertheless receive build-context files.

**Impact:** Local builds, especially remote BuildKit builds, may transmit
operator-local secrets or large state files to the build daemon.

**Implementation update:** `.dockerignore` now excludes root and nested
`.env` files, Terraform state, and `.tfvars` files. CI builds a synthetic
context containing sentinel secret/state files and verifies that BuildKit
omits them while preserving a normal file.

**Remaining:** SQLite/database and private-key patterns are not part of this
change; keep local runtime state outside the build context and add exclusions
if those files may be present at the repository root.

### DKR-03 — Host-specific state bind permissions remain environment-dependent

**Severity: MEDIUM — environment-dependent startup/runtime risk**

The image runs as UID/GID `10001` and correctly owns `/var/lib/pamha` in the
image ([Dockerfile](./Dockerfile#L36)). Compose then bind-mounts
`./deployment/state` over that directory as writable
([compose.yaml](./compose.yaml#L11)). A bind mount hides the image directory's
ownership; the host directory's permissions control writes.

**Impact:** On Linux hosts where the source directory is owned by a different
UID and is not group/world writable, registry or artifact writes may fail even
though the image directory was `chown`ed. This could not be reproduced without
a container runtime.

**Recommended action:** Document and validate host ownership/ACL requirements
for UID 10001, or use a named volume with an explicit, reviewed ownership
initialization strategy. Include a write/read test in container acceptance
checks.

**Implementation update:** CI prepares the mounted state directory for UID
10001, verifies registry ownership, and checks that the running non-root
container can write to the persistent mount. The local operator instructions
now document the native-Linux ownership requirement; other host/VM ACL behavior
still depends on the Docker host.

### DKR-04 — Graceful shutdown under in-flight work is not verified

**Severity: MEDIUM — graceful shutdown risk**

Gunicorn is configured with `--graceful-timeout=30` and the image sends
`SIGTERM` ([Dockerfile](./Dockerfile#L45)). Compose now sets a 35-second
`stop_grace_period` ([compose.yaml](./compose.yaml#L1)), longer than Gunicorn's
30-second graceful timeout.

**Impact:** The configured grace period now exceeds Gunicorn's graceful
timeout, but the acceptance check only stops an idle service. Request draining
and cleanup under in-flight generation remain unverified.

**Implementation update:** CI sends SIGTERM through `docker stop` with the
configured 35-second grace period and requires a clean exit. Draining an
in-flight generation is not currently exercised by the synthetic acceptance
test.

### DKR-05 — Container acceptance is configured but hosted result is unverified

**Severity: MEDIUM — runtime validation gap**

The container job builds and Trivy-scans an OCI image with BuildKit
SBOM/provenance ([ci.yml](./.github/workflows/ci.yml#L87)). It now loads the
same build into Docker and tests readiness, auth, synthetic generation,
mounted-state writes, read-only root, protected metrics, CloudWatch EMF output,
and SIGTERM.

**Impact:** Until the hosted workflow passes, runtime assumptions remain
unverified. Trivy's vulnerability gate also does not replace Dockerfile
misconfiguration or image-secret scanning.

**Implementation update:** The CI harness executes the above acceptance checks
using a CI-only verifier and random synthetic model. It compares the loaded
image's config digest with the BuildKit metadata and Trivy scans the OCI
artifact from that same build. These workflows are configured but have not yet
been confirmed by a hosted run. Dockerfile misconfiguration scanning,
image-secret scanning, and in-flight shutdown remain outside this change.

### DKR-06 — Final image retains builder-installed Python tooling

**Severity: LOW — image size and attack-surface reduction**

The runtime stage copies all of `/usr/local` from the builder
([Dockerfile](./Dockerfile#L34)). That includes the installed application and
runtime libraries, but also Python packaging tools installed in the builder,
including pip, setuptools, and wheel.

**Recommended action:** Install runtime packages into a dedicated prefix or
virtual environment and copy only that runtime environment into the final
stage. Compare image size and scan results before and after.

### DKR-07 — Deployment documentation must track CI and runtime status

**Severity: LOW — operational documentation inconsistency**

At the original audit baseline, the Stage 8 document said the repository did
not perform image vulnerability scanning and recommended adding an inference
security scan ([Stage 8](./docs/pamha-inference-stage-8.md#L184)). The current
CI defines a Trivy image vulnerability scan, an inference Bandit scan, and a
separate Terraform validation workflow
([ci.yml](./.github/workflows/ci.yml#L95),
[security workflow](./.github/workflows/security-assurance.yml#L15)).

**Implementation update:** Stage 8 and AWS foundation documentation now
describe the configured CI acceptance/scan path, optional CloudWatch EMF
exporter, approval-gated application SLO alarms, and the remaining lack of a
deployed service or verified alert delivery.

## Positive controls

- Python base image is pinned by digest; Dependabot is configured for weekly
  Docker dependency updates.
- Runtime Python dependencies are hash-pinned and the image is CPU-first.
- The final process uses a non-root UID, no login shell, and no application
  secrets or model weights are copied into the image.
- Compose binds the published port to loopback, uses a read-only root
  filesystem, a bounded `noexec`/`nosuid` `/tmp`, drops all Linux
  capabilities, sets `no-new-privileges`, and configures process and resource
  limits.
- The credential and model-state files are mounted rather than baked into the
  image; the known local credential file and model-state directory are
  excluded from the build context.
- CI is configured for BuildKit SBOM/provenance, a HIGH/CRITICAL Trivy
  vulnerability gate, short-retention OCI artifacts on trusted runs, and
  digest attestation on trusted branch pushes.

## Readiness conclusion

**Current Docker maturity: hardened packaging with configured synthetic CI
acceptance, not a production deployment artifact.** The stock image still
requires deployment-owned model/verifier assets. Docker and Terraform checks
must pass in hosted CI, and real deployment wiring/alert delivery remains
unverified. A successful image test or scan would not establish a trained
model, clinical suitability, production identity, or production hosting.
