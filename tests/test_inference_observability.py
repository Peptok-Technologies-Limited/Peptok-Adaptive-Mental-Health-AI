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
    CloudWatchEMFExporter,
    HealthChecker,
    InferenceMonitor,
    MetricsRegistry,
    ServiceLevelObjective,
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


def test_cloudwatch_emf_exporter_emits_aggregate_request_metrics_without_tenant_data():
    output = io.StringIO()
    exporter = CloudWatchEMFExporter(stream=output, clock=lambda: 1.25)
    monitor = InferenceMonitor(metrics_exporter=exporter)

    result = monitor.run(
        lambda: "done",
        request_id="private-request-id",
        tenant_id="private-tenant-id",
    )

    event = json.loads(output.getvalue())
    assert result == "done"
    assert event["_aws"]["Timestamp"] == 1250
    assert event["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "PAMHA/Inference"
    assert event["Service"] == "inference"
    assert event["InferenceRequestsTotal"] == 1
    assert event["InferenceRequestsGood"] == 1
    assert event["InferenceRequestLatencySeconds"] >= 0
    assert "private-tenant-id" not in output.getvalue()
    assert "private-request-id" not in output.getvalue()


def test_cloudwatch_emf_exporter_counts_failed_requests_as_not_good():
    output = io.StringIO()
    monitor = InferenceMonitor(
        metrics_exporter=CloudWatchEMFExporter(stream=output, clock=lambda: 1.25),
    )

    def fail():
        raise RuntimeError("synthetic inference failure")

    with pytest.raises(RuntimeError):
        monitor.run(fail)

    event = json.loads(output.getvalue())
    assert event["InferenceRequestsTotal"] == 1
    assert event["InferenceRequestsGood"] == 0


def test_metrics_exporter_failure_is_logged_without_masking_inference():
    output = io.StringIO()
    logger = logging.getLogger("test.metrics_export")
    handler = logging.StreamHandler(output)
    handler.setFormatter(StructuredJSONFormatter())
    logger.addHandler(handler)

    class FailingExporter:
        def export_request(self, *, duration_seconds, succeeded):
            raise OSError("collector unavailable")

    try:
        result = InferenceMonitor(
            logger=logger, metrics_exporter=FailingExporter(),
        ).run(lambda: "still served")
    finally:
        logger.removeHandler(handler)

    assert result == "still served"
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert any(event["event"] == "metrics_export_failed" for event in events)


def test_structured_monitor_logs_correlated_metadata_without_exception_text():
    output = io.StringIO()
    logger = logging.Logger("test.inference")
    handler = logging.StreamHandler(output)
    handler.setFormatter(StructuredJSONFormatter())
    logger.addHandler(handler)
    metrics = MetricsRegistry()
    monitor = InferenceMonitor(metrics, logger)
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"

    with pytest.raises(ValueError):
        monitor.run(
            lambda: (_ for _ in ()).throw(ValueError("private prompt and response")),
            request_id="request-1",
            tenant_id="tenant-a",
            model_id="test-model",
            model_version="v1",
            traceparent=f"00-{trace_id}-00f067aa0ba902b7-01",
        )

    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert messages[-1]["event"] == "inference_failed"
    assert messages[-1]["request_id"] == "request-1"
    assert messages[-1]["trace_id"] == trace_id
    assert messages[-1]["parent_span_id"] == "00f067aa0ba902b7"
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


def test_trace_span_accepts_and_propagates_w3c_traceparent():
    incoming = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-00"

    with trace_span("request-1", traceparent=incoming) as server_span:
        assert server_span.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
        assert server_span.parent_span_id == "00f067aa0ba902b7"
        assert server_span.trace_flags == "00"
        assert server_span.traceparent.startswith(
            "00-4bf92f3577b34da6a3ce929d0e0e4736-",
        )
        with trace_span() as child_span:
            assert child_span.trace_id == server_span.trace_id
            assert child_span.parent_span_id == server_span.span_id
            assert child_span.trace_flags == "00"

    with pytest.raises(ValueError, match="all zeroes"):
        with trace_span(traceparent="00-" + "0" * 32 + "-00f067aa0ba902b7-01"):
            pass


def test_service_level_objective_tracks_attainment_and_error_budget():
    objective = ServiceLevelObjective(
        "inference_availability",
        target_fraction=0.99,
        window_seconds=3600,
    )
    within_budget = objective.evaluate(good_events=995, total_events=1000)
    assert within_budget.status == "met"
    assert within_budget.actual_fraction == 0.995
    assert within_budget.error_budget_total == pytest.approx(10)
    assert within_budget.error_budget_remaining == pytest.approx(5)
    assert within_budget.error_budget_remaining_fraction == pytest.approx(0.5)

    breached = objective.evaluate(good_events=980, total_events=1000)
    assert breached.status == "missed"
    assert breached.error_budget_remaining == pytest.approx(-10)
    alerts = AlertEvaluator((AlertRule(
        "availability_budget",
        "inference_availability_error_budget_remaining_fraction",
        0.25,
        0.0,
        direction="below",
    ),))
    assert alerts.evaluate(breached.as_metrics())[0]["severity"] == "critical"

    no_traffic = objective.evaluate(good_events=0, total_events=0)
    assert no_traffic.status == "no_data"
    assert no_traffic.as_metrics() == {}


def test_service_level_objective_rejects_invalid_counts_and_targets():
    with pytest.raises(ValueError, match="target_fraction"):
        ServiceLevelObjective("availability", 1.0, 3600)
    objective = ServiceLevelObjective("availability", 0.99, 3600)
    with pytest.raises(ValueError, match="cannot exceed"):
        objective.evaluate(good_events=2, total_events=1)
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
