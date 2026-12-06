# PAMHA Inference — Stage 7: Evaluation, Monitoring and Reliability

## Status: PARTIALLY COMPLETE

This stage adds local, dependency-free evaluation and observability primitives.
It did **not** make PAMHA Inference a production serving service. Stage 8 later
added a synchronous WSGI reference API, but there is still no streaming
contract, production deployment topology, or real registered production
checkpoint in this repository. Local tests establish
library behavior only; they do not establish clinical safety, model quality,
production availability, or an SLA.

## Repository audit

The audit reviewed the repository architecture and the inference, training,
API, evaluation, and test surfaces:

| Stage/surface | Finding |
| --- | --- |
| Stage 1 / model | A compact decoder-only PyTorch model, tokenizer, corpus pipeline, and local generation exist. Stage 1's architecture audit records that the repository has no production checkpoint or deployed inference service. |
| Stage 2 / registry and loading | A versioned manifest, local artifact store, registry, loader, model manager, lifecycle events, and validation are present. Model lifecycle operations are single-process/local; no durable service health instrumentation is wired into them. |
| Stage 3 / generation | The registry-backed `GenerationEngine` returns structured generation results and supports bounded token generation. It is a callable Python library, not an API server. |
| Stage 4 / API and streaming | At the time of this Stage 7 audit, no inference API, streaming response adapter, cancellation/disconnect behavior, or API lifecycle telemetry was found. Stage 8 adds only a synchronous WSGI reference API; other PAMHA capability WSGI APIs remain separate. |
| Stage 5 / performance | In-process configuration, scheduler/batcher, cache scaffolding, and a synthetic benchmark helper are present. They are not wired into a deployed queue or a production telemetry backend. |
| Stage 6 / security | Tenant credentials, authorization, model access policy, and request guard primitives exist. They are not a production identity provider or HTTP gateway. Operational endpoints and tenant-aware monitoring authorization are not exposed by this package. |
| Existing observability | No inference metrics, structured inference logging, tracing, readiness/liveness, alerting, or reliability objective framework was found before this stage. |
| Existing evaluation | The repository evaluates training loss on a prepared corpus. That is not an inference regression dataset or a model-serving evaluation record. No governed inference evaluation dataset existed. |
| Deployment evidence | No supported production deployment, real serving workload, streaming run, or production checkpoint is present in the workspace. Resource, GPU, and reliability claims cannot be substantiated here. |

## Implemented primitives

### Metrics and request lifecycle

`MetricsRegistry` provides thread-safe counters, gauges, and Prometheus text
histograms. `InferenceMonitor` wraps an operation after the caller has
authenticated and authorized it, and records request outcome, duration, active
calls, and prompt/generated token counts when the result exposes those fields.
Failures are counted by exception class; the exception message is not recorded.

Metric label names are restricted and sensitive labels (such as prompt, text,
secret, and authorization) are rejected. A tenant-specific snapshot requires a
matching `Principal`. Unscoped snapshots and Prometheus output aggregate away
tenant identifiers so one tenant's individual measurements are not returned
through a global scrape.

Example:

```python
monitor = InferenceMonitor(metrics)
result = monitor.run(
    lambda: engine.generate(prompt, model_id=model_id, model_version=version),
    request_id=trusted_request_id,
    tenant_id=authenticated_principal.tenant_id,
    model_id=model_id,
    model_version=version,
)
prometheus_text = metrics.render_prometheus()
tenant_metrics = metrics.snapshot(
    tenant_id=authenticated_principal.tenant_id,
    principal=authenticated_principal,
)
```

Only pass tenant identity from a trusted authentication context. The registry
is process-local and has no HTTP scrape endpoint, persistence, retention, or
multi-worker aggregation. Queue, HTTP status, streaming, TTFT, CPU, memory, GPU,
disk, model load, and cancellation metrics require corresponding runtime/API
instrumentation that does not yet exist.

### Structured logs and traces

`StructuredJSONFormatter` emits JSON with a strict allowlist of correlation and
diagnostic fields. Its message is an event name, not arbitrary formatted text;
unrecognized event strings become `unclassified`. `InferenceMonitor` emits
start/completion/failure events with request, trace, model, and tenant
identifiers, duration, outcome, and exception class only. Configure the logger
level explicitly with `configure_structured_logging`. Logs go to the
deployment-provided stream; rotation and retention belong to that environment.

`trace_span` provides context-local trace, span, parent-span, and request IDs for
nested Python operations. `trace_span` and `InferenceMonitor.run` accept and
propagate W3C Trace Context version 00; the caller must validate and extract the
inbound `traceparent` header at ingress and inject the current span's
`traceparent` on outbound calls. This is context propagation only: OpenTelemetry
exporters and distributed trace storage are not configured.

Do not pass private prompts, generated content, journals, credentials, or
untrusted free-form diagnostics to metric labels or log metadata.

### Health and alerts

`HealthChecker` provides:

- Process liveness independent of dependencies.
- Readiness over registered dependency callbacks and required models.
- Separate model status reporting.
- Public health output that omits exception details by default.

Optional unavailable models do not fail readiness; required models must be
active. Dependency callbacks currently all participate in readiness. An
integrating service must decide which dependencies are truly required and must
not expose `include_details=True` on a public endpoint.

`AlertRule` and `AlertEvaluator` evaluate configured warning/critical
thresholds from supplied values. They are integration points, not a scheduler,
deduplicator, notification service, or alert backend. Example initial rules
should be tuned against workload measurements rather than copied as proven
capacity limits:

| Signal | Warning example | Critical example |
| --- | ---: | ---: |
| Request failure fraction | > 2% over 5 min | > 5% over 5 min |
| Request p95 latency | > 1.5x accepted baseline | > 2x accepted baseline |
| Queue utilization | > 80% for 5 min | > 95% for 1 min |
| Required model readiness | Any transient failure | Not ready for 2 consecutive checks |
| Memory/GPU headroom | < 20% | < 10% |

These are proposed configuration starting points only. Queue and host-resource
values are not currently collected by this package.

`ServiceLevelObjective` evaluates a caller-supplied count of good and eligible
events against an explicitly configured target and window, and reports
attainment plus remaining error budget. The caller must aggregate events over
the configured rolling window; no target or window is selected by default.
Availability can count successfully completed eligible inference requests.
Latency can count eligible requests completed within an owner-approved limit.
Neither SLO establishes clinical quality or safety. No approved target values,
rolling evaluator, or application metric exporter is deployed.

The AWS foundation now provides approval-gated RDS CPU, free-storage, and
connection alarms routed to a separate operations SNS topic. Its thresholds
must be supplied from a measured baseline, and its email subscription must be
confirmed. It does not route application SLO alerts. Test it after deployment
by triggering a controlled alarm transition, verifying both notification and
recovery delivery, and recording the evidence in the incident exercise log.

### Evaluation and regression checks

`EvaluationDataset` requires version, purpose, provenance, licence/permission,
creation date, quality and approval status, a training-overlap check, and
synthetic or otherwise authorized cases. The loader accepts a JSON document
whose `cases` contain a `case_id`, `prompt`, and optional generation limits,
checks, and repeat settings. The evaluator checks the generation result type,
token limit, optional required substrings and early-stop expectation, and
repeatability when requested. It records dataset digest, model/software
versions, case counts, latency summaries, token counts, and sanitized error
categories; prompt and output text are not persisted in run records.

The `RegressionGate` blocks a candidate decision when the configured success
rate is missed, p95 latency regression exceeds its threshold, or dataset
versions differ. The library does not automatically activate/promote a model;
deployment policy must reject a failed gate. These are technical checks, not
relevance, safety, clinical efficacy, or mental-health outcome validation.
Human assessment and separately governed benchmark material are still needed
for qualitative dimensions.

Minimal usage:

```python
dataset = EvaluationDataset.load("configs/evaluation/smoke-v1.json")
run = EvaluationRunner().run(
    dataset, generator, model_id="pamha-core", model_version="1.0.0",
    software_version="build-id",
)
run.write("evaluation-runs/run-" + run.run_id + ".json")
if not run.passed:
    raise RuntimeError("Required inference evaluation failed")
```

Run records contain operational metadata. Store them in access-controlled,
retained storage and do not place sensitive prompt data in the dataset.
`RegressionGate` compares two in-memory records; durable baseline selection,
run indexing, promotion enforcement, performance/resource sampling, and
cross-model compatibility suites remain integration work.

## Proposed SLIs and engineering SLO targets

These are **proposed targets, not measured results, contractual SLAs, or a claim
of demonstrated availability**. Establish production baselines and error-budget
ownership before adopting them.

| SLI | Initial engineering target |
| --- | --- |
| Successful authorized inference requests | At least 99.0% in each rolling 30-day window, excluding caller validation and authorization rejections. |
| Service/API availability | At least 99.0% of scheduled 5-minute probes in a rolling 30-day window. An inference API/probe is not implemented here. |
| Required-model availability | At least 99.0% of readiness samples in a rolling 30-day window. |
| Request latency | p95 no more than 1.5x the accepted, versioned representative-load baseline; critical alert at 2x. Define a numeric latency budget only after a real checkpoint and deployment are measured. |
| Queue saturation | Below 80% in at least 99% of one-minute samples; no queue is connected to this monitor yet. |
| Streaming completion | Define a completion SLI only after streaming exists; client cancellation must be separated from server failure. |

## Reliability behavior and lifecycle

`CircuitBreaker` is available for explicitly wrapped external dependencies. It
opens after a configurable failure threshold and permits one recovery probe
after a cooldown. It does not retry work. Do not apply it to inference requests
as a retry mechanism: generation can be expensive, and blind retries can
duplicate resource consumption. Current inference/model manager behavior
continues to propagate model load and generation exceptions. The model manager
already records lifecycle state transitions and prevents deactivation/unload
while leases are active; this stage does not change that lifecycle or prove
crash-safe rollback.

There is no service-level request deadline, queue overload response, streaming
disconnect handling, cancellation, graceful server shutdown, worker recovery,
or resource cleanup contract because an inference service boundary is absent.
Integrators must implement bounded admission and deadlines and must treat
timeouts/cancellations as incomplete results.

## Backup, restore, and runbooks

Protect and back up the operational set, not just model weights:

- Registry database and lifecycle/audit metadata.
- Immutable model manifests and all referenced model/tokenizer artifacts.
- Tenant/model access configuration, excluding raw API keys and secrets.
- Service/runtime configuration and deployment identity/version.
- Approved evaluation dataset metadata, test data, and evaluation run records.
- Any alert/SLO and log-retention configuration.

Use encrypted, access-controlled backups with retention and integrity checks.
Do not export plaintext credentials; restore credentials through the approved
secret/identity process. Verify artifact digests and manifest-to-artifact
consistency after restore. A recovery exercise should restore the registry,
artifacts, configuration, and evaluation baseline into an isolated environment,
validate/load a known model, run the technical evaluation suite, and verify
readiness before routing traffic. No automated backup/restore tool or restore
test is supplied by this repository.

### Operational runbook template

For every incident, preserve request IDs and sanitized error categories; do not
copy prompts, responses, credentials, or sensitive tenant content into tickets.
Record start time, affected model/software versions, diagnostics, actions, and
recovery verification.

| Incident | Symptoms and checks | Safe immediate action / recovery | Verify and escalate |
| --- | --- | --- | --- |
| Service unavailable | Liveness probe failure; inspect process exit, host events, and deployment logs. | Restart one instance using the deployment procedure; do not change artifacts during restart. | Confirm liveness, readiness, and a synthetic request. Escalate on repeated restarts or data-integrity errors. |
| Model unavailable | Required model health is not active; inspect registry status and artifact availability. | Keep readiness false for that model; do not silently substitute another version. | Validate manifest and artifact digests, load the intended version, run evaluation. Escalate if registry state and loaded model disagree. |
| Model loading failure | Loader exception category or `loading_failed` state; inspect sanitized lifecycle events and disk/device capacity. | Stop repeated load attempts; retain previous active version if one is healthy. | Validate artifacts in isolation, then load/activate and evaluate. Escalate for corrupt artifacts or state inconsistency. |
| GPU memory exhaustion | CUDA allocation failure or falling GPU headroom. | Stop new GPU admissions, allow safe in-flight work to finish, and unload only unleased models. Do not automatically retry on GPU. | Check memory after cleanup and perform one bounded synthetic request. Escalate if memory does not recover or CPU fallback is not explicitly approved. |
| CPU memory exhaustion | Host memory pressure, process termination, or allocation failures. | Reduce/stop admission and preserve host evidence; do not start parallel workers. | Verify memory headroom and model reload. Escalate on repeat pressure or suspected leak. |
| Inference latency spike | Duration histogram/latency SLI exceeds baseline; separate load, queue, and execution timings if available. | Reduce admission or route to a known healthy deployment under change control. | Compare model/software versions and a bounded evaluation/benchmark. Escalate if baseline remains exceeded. |
| Queue saturation | Queue utilization alert or rejected admission. | Apply backpressure and reject excess work explicitly; do not grow an unbounded queue. | Confirm utilization drains and request outcomes are complete. Escalate on prolonged saturation or tenant imbalance. |
| Streaming failures | Client disconnects, incomplete streams, or delivery gaps (not currently instrumented). | Cancel generation when safe and mark the response incomplete; do not report success after partial delivery. | Verify disconnect and cancellation accounting after streaming instrumentation is deployed. Escalate on repeat server-side failures. |
| Authentication service failure | Authentication/authorization dependency unavailable or elevated denial/error rates. | Fail closed for protected inference; do not accept caller-supplied tenant identity as proof. | Restore identity dependency and verify authorized and cross-tenant-denied requests. Escalate on suspected credential exposure. |
| Tenant-isolation incident | Cross-tenant authorization or telemetry access suspected. | Restrict affected credentials/endpoints, preserve sanitized audit evidence, and stop affected access. | Verify each tenant scope and audit access with dedicated tests. Escalate immediately under the organization's security incident process. |
| Unexpected usage spike | Request rate, token use, or queue pressure is anomalous. | Enforce existing trusted quotas/admission and alert the service owner; do not disclose another tenant's usage. | Attribute only through authorized tenant metrics and verify rate returns to expected range. Escalate suspected abuse or billing/security impact. |
| Deployment rollback | Evaluation failure, readiness regression, or version mismatch. | Stop promotion; route only to a previously validated version if the deployment system supports safe rollback. | Confirm version identity, readiness, and evaluation baseline. Escalate if rollback requires registry/artifact repair. |
| Backup restoration | Registry/artifact/configuration loss or integrity failure. | Restore into an isolated environment; never overwrite the only surviving copy. | Verify checksums, identities, secret re-provisioning, model load, evaluation, and readiness. Escalate on missing audit data or digest mismatch. |

## Test coverage and limitations

Automated tests cover metric collection and tenant scoping, Prometheus tenant
aggregation, sensitive-label rejection, structured-log redaction, trace-context
propagation, health/readiness behavior, circuit-breaker recovery, alert
thresholds, governed evaluation input, run-record privacy, regression
decisions, and sanitized evaluation failures.

Not implemented or not proven: inference API/HTTP status metrics, distributed
OpenTelemetry, stream/TTFT/cancellation monitoring, host/GPU/disk sampling,
external alert delivery, service SLO measurement, queue/resource reliability,
production backup/restore, qualitative model relevance, and real checkpoint
performance or reliability. Stage 7 therefore remains **PARTIALLY COMPLETE**.
No Stage 8 deployment work is included.
