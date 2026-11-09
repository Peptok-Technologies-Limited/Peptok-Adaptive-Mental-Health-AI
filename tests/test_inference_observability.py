import io
import json
import logging
import time

import pytest

from pamha_core.inference.observability import (
    AlertEvaluator,
    AlertRule,
    CircuitBreaker,
    CircuitOpenError,
    HealthChecker,
    InferenceMonitor,
    MetricsRegistry,
    StructuredJSONFormatter,
    current_trace,
    trace_span,
)
from pamha_core.inference.security import Principal


def test_metrics_tenant_snapshot_is_scoped_and_prometheus_is_aggregated():
    metrics = MetricsRegistry()
    metrics.increment("requests_total", labels={"tenant_id": "tenant-a", "outcome": "success"})
    metrics.increment("requests_total", labels={"tenant_id": "tenant-b", "outcome": "success"})
    metrics.observe("request_duration_seconds", 0.2, labels={"tenant_id": "tenant-a"})
    metrics.observe("request_duration_seconds", 0.4, labels={"tenant_id": "tenant-b"})

    with pytest.raises(PermissionError):
        metrics.snapshot(tenant_id="tenant-a")
    scoped = metrics.snapshot(
        tenant_id="tenant-a",
        principal=Principal(tenant_id="tenant-a", subject="operator"),
    )
    assert len(scoped["values"]) == 1
    assert scoped["values"][0]["labels"]["tenant_id"] == "tenant-a"
    global_snapshot = metrics.snapshot()
    assert len(global_snapshot["values"]) == 1
    assert "tenant_id" not in global_snapshot["values"][0]["labels"]
    assert global_snapshot["values"][0]["value"] == 2
    prometheus = metrics.render_prometheus()
    assert "tenant_id=" not in prometheus
    assert 'requests_total{outcome="success"} 2' in prometheus
    assert "request_duration_seconds_count 2" in prometheus


def test_metrics_reject_sensitive_labels():
    with pytest.raises(ValueError, match="Sensitive"):
        MetricsRegistry().increment("requests_total", labels={"prompt": "private text"})


def test_structured_monitor_logs_correlated_metadata_without_exception_text():
    output = io.StringIO()
    logger = logging.Logger("test.inference")
    handler = logging.StreamHandler(output)
    handler.setFormatter(StructuredJSONFormatter())
    logger.addHandler(handler)
    metrics = MetricsRegistry()
    monitor = InferenceMonitor(metrics, logger)

    with pytest.raises(ValueError):
        monitor.run(
            lambda: (_ for _ in ()).throw(ValueError("private prompt and response")),
            request_id="request-1",
            tenant_id="tenant-a",
            model_id="test-model",
            model_version="v1",
        )

    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert messages[-1]["event"] == "inference_failed"
    assert messages[-1]["request_id"] == "request-1"
    assert messages[-1]["error_type"] == "ValueError"
    assert "private prompt and response" not in output.getvalue()
    request_metric = next(
        sample for sample in metrics.snapshot()["values"]
        if sample["name"] == "pamha_inference_requests_total"
    )
    assert request_metric["labels"]["outcome"] == "failure"
    assert all(
        sample["value"] == 0
        for sample in metrics.snapshot()["values"]
        if sample["name"] == "pamha_inference_active_requests"
    )


def test_trace_span_propagates_trace_id_and_resets_context():
    assert current_trace() is None
    with trace_span("request-1") as parent:
        with trace_span() as child:
            assert child.trace_id == parent.trace_id
            assert child.parent_span_id == parent.span_id
            assert child.request_id == parent.request_id
        assert current_trace() == parent
    assert current_trace() is None


def test_readiness_distinguishes_optional_model_from_required_dependency():
    health = HealthChecker()
    health.add_dependency("registry", lambda: True)
    health.add_dependency("storage", lambda: False)
    health.set_model_status("optional", "unavailable")
    health.set_model_status("required", "loading", required=True)

    report = health.readiness()
    assert report.status == "not_ready"
    assert report.as_dict()["checks"]["model:optional"] == "unavailable"
    assert "details" not in report.as_dict()
    assert health.liveness().status == "ok"

    ready = HealthChecker()
    ready.set_model_status("optional", "unavailable")
    assert ready.readiness().status == "ok"


def test_circuit_breaker_opens_and_recovers_without_retrying():
    breaker = CircuitBreaker(failure_threshold=1, recovery_seconds=0.01)
    attempts = 0

    def fail():
        nonlocal attempts
        attempts += 1
        raise RuntimeError("offline")

    with pytest.raises(RuntimeError):
        breaker.call(fail)
    with pytest.raises(CircuitOpenError):
        breaker.call(fail)
    assert attempts == 1
    time.sleep(0.02)
    assert breaker.call(lambda: "recovered") == "recovered"
    assert breaker.state == "closed"


def test_alert_evaluator_applies_configurable_warning_and_critical_levels():
    alerts = AlertEvaluator((
        AlertRule("latency", "latency_seconds", 1.0, 2.0),
        AlertRule("availability", "availability", 0.99, 0.95, direction="below"),
    ))
    result = alerts.evaluate({"latency_seconds": 1.5, "availability": 0.90})
    assert [item["severity"] for item in result] == ["warning", "critical"]
