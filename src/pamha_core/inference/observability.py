from __future__ import annotations

import json
import logging
import math
import re
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Protocol, TextIO

from .security import Principal

_METRIC_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_SLO_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_TRACEPARENT = re.compile(
	"^(?P<version>[0-9a-f]{2})-(?P<trace_id>[0-9a-f]{32})-"
	"(?P<span_id>[0-9a-f]{16})-(?P<flags>[0-9a-f]{2})$",
)
_ALLOWED_LABELS = frozenset({
	"component", "error_type", "model_id", "model_version", "outcome",
	"status", "tenant_id",
})
_SENSITIVE_LABELS = frozenset({
	"api_key", "authorization", "password", "prompt", "secret", "subject",
	"token", "response", "text",
})
_HISTOGRAM_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_EMF_NAMESPACE = "PAMHA/Inference"
_EMF_SERVICE = "inference"


def _validate_metric(name: str, labels: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
	if not _METRIC_NAME.fullmatch(name):
		raise ValueError(f"Invalid metric name: {name}")
	if set(labels) & _SENSITIVE_LABELS:
		raise ValueError("Sensitive data cannot be used as a metric label")
	if not set(labels).issubset(_ALLOWED_LABELS):
		raise ValueError("Unsupported metric label")
	for key, value in labels.items():
		if not isinstance(value, str) or not value or len(value) > 128:
			raise ValueError(f"Invalid value for metric label {key}")
	return tuple(sorted(labels.items()))


class MetricsRegistry:
	"""Thread-safe in-process counters, gauges, and Prometheus histograms."""

	def __init__(self) -> None:
		self._lock = threading.RLock()
		self._values: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
		self._histograms: dict[
			tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]
		] = {}

	def increment(self, name: str, value: float = 1.0, *,
				  labels: Mapping[str, str] | None = None) -> None:
		if not math.isfinite(value) or value < 0:
			raise ValueError("Counter increments must be finite and non-negative")
		key = (name, _validate_metric(name, labels or {}))
		with self._lock:
			self._values[key] = self._values.get(key, 0.0) + value

	def set_gauge(self, name: str, value: float, *,
				  labels: Mapping[str, str] | None = None) -> None:
		if not math.isfinite(value):
			raise ValueError("Gauge values must be finite")
		key = (name, _validate_metric(name, labels or {}))
		with self._lock:
			self._values[key] = value

	def adjust_gauge(self, name: str, delta: float, *,
					 labels: Mapping[str, str] | None = None) -> None:
		if not math.isfinite(delta):
			raise ValueError("Gauge adjustments must be finite")
		key = (name, _validate_metric(name, labels or {}))
		with self._lock:
			self._values[key] = self._values.get(key, 0.0) + delta

	def observe(self, name: str, value: float, *,
				labels: Mapping[str, str] | None = None) -> None:
		if not math.isfinite(value) or value < 0:
			raise ValueError("Histogram observations must be finite and non-negative")
		key = (name, _validate_metric(name, labels or {}))
		with self._lock:
			histogram = self._histograms.setdefault(key, {
				"count": 0, "sum": 0.0, "buckets": [0] * len(_HISTOGRAM_BUCKETS),
			})
			histogram["count"] += 1
			histogram["sum"] += value
			for index, boundary in enumerate(_HISTOGRAM_BUCKETS):
				if value <= boundary:
					histogram["buckets"][index] += 1

	def snapshot(self, *, tenant_id: str | None = None,
				 principal: Principal | None = None) -> dict[str, Any]:
		if tenant_id is not None and (principal is None or principal.tenant_id != tenant_id):
			raise PermissionError("Tenant metrics require a matching authenticated principal")
		with self._lock:
			values = dict(self._values)
			histograms = {
				key: {
					"count": item["count"], "sum": item["sum"],
					"buckets": list(item["buckets"]),
				}
				for key, item in self._histograms.items()
			}
		def output_labels(labels: tuple[tuple[str, str], ...]) -> dict[str, str] | None:
			result = dict(labels)
			if tenant_id is not None:
				return result if result.get("tenant_id") == tenant_id else None
			result.pop("tenant_id", None)
			return result

		value_samples: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
		for (name, labels), value in values.items():
			visible_labels = output_labels(labels)
			if visible_labels is not None:
				key = (name, tuple(sorted(visible_labels.items())))
				value_samples[key] = value_samples.get(key, 0.0) + value
		histogram_samples: dict[
			tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]
		] = {}
		for (name, labels), histogram in histograms.items():
			visible_labels = output_labels(labels)
			if visible_labels is None:
				continue
			key = (name, tuple(sorted(visible_labels.items())))
			aggregate = histogram_samples.setdefault(key, {
				"count": 0, "sum": 0.0, "buckets": [0] * len(_HISTOGRAM_BUCKETS),
			})
			aggregate["count"] += histogram["count"]
			aggregate["sum"] += histogram["sum"]
			aggregate["buckets"] = [
				total + current for total, current in zip(aggregate["buckets"], histogram["buckets"])
			]
		return {
			"values": [
				{"name": name, "labels": dict(labels), "value": value}
				for (name, labels), value in value_samples.items()
			],
			"histograms": [
				{"name": name, "labels": dict(labels), **histogram}
				for (name, labels), histogram in histogram_samples.items()
			],
		}

	def render_prometheus(self) -> str:
		"""Render global metrics, deliberately omitting tenant-identifying labels."""
		with self._lock:
			values = dict(self._values)
			histograms = {
				key: {
					"count": item["count"], "sum": item["sum"],
					"buckets": list(item["buckets"]),
				}
				for key, item in self._histograms.items()
			}
		aggregated_values: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
		for (name, label_items), value in sorted(values.items()):
			labels = dict(label_items)
			labels.pop("tenant_id", None)
			key = (name, tuple(sorted(labels.items())))
			aggregated_values[key] = aggregated_values.get(key, 0.0) + value
		lines: list[str] = [
			f"{name}{_format_labels(dict(label_items))} {value:g}"
			for (name, label_items), value in sorted(aggregated_values.items())
		]
		aggregated_histograms: dict[
			tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]
		] = {}
		for (name, label_items), item in sorted(histograms.items()):
			labels = dict(label_items)
			labels.pop("tenant_id", None)
			key = (name, tuple(sorted(labels.items())))
			aggregate = aggregated_histograms.setdefault(key, {
				"count": 0, "sum": 0.0, "buckets": [0] * len(_HISTOGRAM_BUCKETS),
			})
			aggregate["count"] += item["count"]
			aggregate["sum"] += item["sum"]
			aggregate["buckets"] = [
				total + current for total, current in zip(aggregate["buckets"], item["buckets"])
			]
		for (name, label_items), item in sorted(aggregated_histograms.items()):
			labels = dict(label_items)
			for index, boundary in enumerate(_HISTOGRAM_BUCKETS):
				bucket_labels = {**labels, "le": f"{boundary:g}"}
				lines.append(f"{name}_bucket{_format_labels(bucket_labels)} {item['buckets'][index]}")
			lines.append(f"{name}_bucket{_format_labels({**labels, 'le': '+Inf'})} {item['count']}")
			lines.append(f"{name}_sum{_format_labels(labels)} {item['sum']:g}")
			lines.append(f"{name}_count{_format_labels(labels)} {item['count']}")
		return "\n".join(lines) + ("\n" if lines else "")


class InferenceMetricsExporter(Protocol):
	def export_request(self, *, duration_seconds: float, succeeded: bool) -> None: ...


class CloudWatchEMFExporter:
	"""Write low-cardinality inference metrics in CloudWatch EMF log format."""

	def __init__(self, *, stream: TextIO | None = None, clock: Callable[[], float] = time.time):
		if not callable(clock):
			raise TypeError("clock must be callable")
		self._stream = sys.stdout if stream is None else stream
		self._clock = clock
		self._lock = threading.Lock()

	def export_request(self, *, duration_seconds: float, succeeded: bool) -> None:
		if (
			isinstance(duration_seconds, bool)
			or not isinstance(duration_seconds, (int, float))
			or not math.isfinite(duration_seconds)
			or duration_seconds < 0
		):
			raise ValueError("duration_seconds must be finite and non-negative")
		if type(succeeded) is not bool:
			raise TypeError("succeeded must be a boolean")
		timestamp_ms = int(self._clock() * 1000)
		if timestamp_ms < 0:
			raise ValueError("clock must return a non-negative Unix timestamp")
		event = {
			"_aws": {
				"Timestamp": timestamp_ms,
				"CloudWatchMetrics": [{
					"Namespace": _EMF_NAMESPACE,
					"Dimensions": [["Service"]],
					"Metrics": [
						{"Name": "InferenceRequestsTotal", "Unit": "Count"},
						{"Name": "InferenceRequestsGood", "Unit": "Count"},
						{"Name": "InferenceRequestLatencySeconds", "Unit": "Seconds"},
					],
				}],
			},
			"Service": _EMF_SERVICE,
			"InferenceRequestsTotal": 1,
			"InferenceRequestsGood": int(succeeded),
			"InferenceRequestLatencySeconds": float(duration_seconds),
		}
		with self._lock:
			self._stream.write(json.dumps(event, allow_nan=False, separators=(",", ":")) + "\n")
			self._stream.flush()


def _format_labels(labels: Mapping[str, str]) -> str:
	if not labels:
		return ""
	items = ",".join(f'{name}="{_escape_label(value)}"' for name, value in sorted(labels.items()))
	return "{" + items + "}"


def _escape_label(value: str) -> str:
	return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


@dataclass(frozen=True)
class TraceContext:
	trace_id: str
	span_id: str
	request_id: str
	parent_span_id: str | None = None
	trace_flags: str = "01"

	@property
	def traceparent(self) -> str:
		return f"00-{self.trace_id}-{self.span_id}-{self.trace_flags}"


_TRACE_CONTEXT: ContextVar[TraceContext | None] = ContextVar("pamha_trace_context", default=None)


def current_trace() -> TraceContext | None:
	return _TRACE_CONTEXT.get()


@contextmanager
def trace_span(
	request_id: str | None = None,
	*,
	traceparent: str | None = None,
) -> Iterator[TraceContext]:
	parent = current_trace()
	incoming = _parse_traceparent(traceparent) if traceparent is not None else None
	if parent is not None and incoming is not None and incoming[0] != parent.trace_id:
		raise ValueError("Nested traceparent must use the active trace ID")
	context = TraceContext(
		trace_id=parent.trace_id if parent else (incoming[0] if incoming else uuid.uuid4().hex),
		span_id=uuid.uuid4().hex[:16],
		request_id=request_id or (parent.request_id if parent else uuid.uuid4().hex),
		parent_span_id=parent.span_id if parent else (incoming[1] if incoming else None),
		trace_flags=parent.trace_flags if parent else (incoming[2] if incoming else "01"),
	)
	token = _TRACE_CONTEXT.set(context)
	try:
		yield context
	finally:
		_TRACE_CONTEXT.reset(token)


def _parse_traceparent(value: str) -> tuple[str, str, str]:
	if not isinstance(value, str):
		raise ValueError("traceparent must be a string")
	match = _TRACEPARENT.fullmatch(value)
	if match is None or match["version"] != "00":
		raise ValueError("traceparent must use the supported W3C version 00 format")
	trace_id = match["trace_id"]
	span_id = match["span_id"]
	if trace_id == "0" * 32 or span_id == "0" * 16:
		raise ValueError("traceparent identifiers must not be all zeroes")
	return trace_id, span_id, match["flags"]


class StructuredJSONFormatter(logging.Formatter):
	"""JSON formatter that emits only explicitly approved diagnostic fields."""

	_SAFE_FIELDS = ("component", "event", "request_id", "tenant_id", "model_id",
					"model_version", "outcome", "duration_ms", "error_type",
					"trace_id", "span_id", "parent_span_id", "actor_ref", "engine_id", "purpose",
					"action", "decision", "occurred_at", "event_id")

	def format(self, record: logging.LogRecord) -> str:
		event = getattr(record, "event", None)
		if not isinstance(event, str) or not _LOG_EVENT.fullmatch(event):
			event = "unclassified"
		payload: dict[str, Any] = {
			"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
			"level": record.levelname,
			"logger": record.name,
			"message": event,
		}
		for name in self._SAFE_FIELDS:
			value = getattr(record, name, None)
			if value is not None:
				payload[name] = value
		return json.dumps(payload, ensure_ascii=False, allow_nan=False)


def configure_structured_logging(*, level: int = logging.INFO,
								 logger_name: str = "pamha_core.inference") -> logging.Logger:
	logger = logging.getLogger(logger_name)
	logger.setLevel(level)
	if not any(isinstance(handler, logging.StreamHandler) and
			   isinstance(handler.formatter, StructuredJSONFormatter)
			   for handler in logger.handlers):
		handler = logging.StreamHandler()
		handler.setFormatter(StructuredJSONFormatter())
		logger.addHandler(handler)
	return logger


class InferenceMonitor:
	"""Observes calls after the caller has authenticated and authorized the request."""

	def __init__(self, metrics: MetricsRegistry | None = None,
				 logger: logging.Logger | None = None,
				 metrics_exporter: InferenceMetricsExporter | None = None):
		if metrics_exporter is not None and not callable(
			getattr(metrics_exporter, "export_request", None)
		):
			raise TypeError("metrics_exporter must implement export_request")
		self.metrics = metrics or MetricsRegistry()
		self.logger = logger or logging.getLogger("pamha_core.inference")
		self.metrics_exporter = metrics_exporter

	def run(self, operation: Callable[[], Any], *, component: str = "generation",
			request_id: str | None = None, tenant_id: str | None = None,
			model_id: str | None = None, model_version: str | None = None,
			traceparent: str | None = None) -> Any:
		labels = {"component": component}
		for key, value in (
			("tenant_id", tenant_id), ("model_id", model_id),
			("model_version", model_version),
		):
			if value is not None:
				labels[key] = value
		started = time.perf_counter()
		with trace_span(request_id, traceparent=traceparent) as trace:
			self.metrics.adjust_gauge("pamha_inference_active_requests", 1.0, labels=labels)
			self.logger.info("inference_started", extra={
				"component": component, "event": "inference_started",
				"request_id": trace.request_id, "tenant_id": tenant_id,
				"model_id": model_id, "model_version": model_version,
				"trace_id": trace.trace_id, "span_id": trace.span_id,
				"parent_span_id": trace.parent_span_id,
			})
			try:
				result = operation()
			except Exception as exc:  # noqa: BLE001 - capture operation failures while preserving request cleanup.
				duration = time.perf_counter() - started
				error_type = type(exc).__name__
				self.metrics.adjust_gauge("pamha_inference_active_requests", -1.0, labels=labels)
				self.metrics.increment("pamha_inference_requests_total", labels={
					**labels, "outcome": "failure", "error_type": error_type,
				})
				self.metrics.observe("pamha_inference_duration_seconds", duration, labels=labels)
				self._export_request_metrics(duration, succeeded=False)
				self.logger.error("inference_failed", extra={
					"component": component, "event": "inference_failed",
					"request_id": trace.request_id, "tenant_id": tenant_id,
					"model_id": model_id, "model_version": model_version,
					"outcome": "failure", "duration_ms": duration * 1000,
					"error_type": error_type, "trace_id": trace.trace_id,
					"span_id": trace.span_id, "parent_span_id": trace.parent_span_id,
				})
				raise
			duration = time.perf_counter() - started
			self.metrics.increment("pamha_inference_requests_total", labels={
				**labels, "outcome": "success",
			})
			self.metrics.observe("pamha_inference_duration_seconds", duration, labels=labels)
			self._export_request_metrics(duration, succeeded=True)
			self.metrics.adjust_gauge("pamha_inference_active_requests", -1.0, labels=labels)
			prompt_tokens = getattr(result, "prompt_tokens", None)
			generated_tokens = getattr(result, "generated_tokens", None)
			if prompt_tokens is not None:
				self.metrics.increment("pamha_inference_input_tokens_total", len(prompt_tokens), labels=labels)
			if generated_tokens is not None:
				self.metrics.increment("pamha_inference_output_tokens_total", len(generated_tokens), labels=labels)
			self.logger.info("inference_completed", extra={
				"component": component, "event": "inference_completed",
				"request_id": trace.request_id, "tenant_id": tenant_id,
				"model_id": model_id, "model_version": model_version,
				"outcome": "success", "duration_ms": duration * 1000,
				"trace_id": trace.trace_id, "span_id": trace.span_id,
				"parent_span_id": trace.parent_span_id,
			})
			return result

	def _export_request_metrics(self, duration_seconds: float, *, succeeded: bool) -> None:
		if self.metrics_exporter is None:
			return
		try:
			self.metrics_exporter.export_request(
				duration_seconds=duration_seconds,
				succeeded=succeeded,
			)
		except Exception as exc:  # noqa: BLE001 - metrics failures are logged without masking inference outcomes.
			self.logger.error("inference_metrics_export_failed", extra={
				"component": "metrics",
				"event": "metrics_export_failed",
				"error_type": type(exc).__name__,
			})


_MODEL_STATES = frozenset({
	"registered", "available", "loading", "active", "unavailable", "failed", "disabled",
})
_LOG_EVENT = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@dataclass
class HealthReport:
	status: str
	checks: dict[str, str]
	details: dict[str, str] = field(default_factory=dict)

	def as_dict(self, *, include_details: bool = False) -> dict[str, Any]:
		result: dict[str, Any] = {"status": self.status, "checks": dict(self.checks)}
		if include_details:
			result["details"] = dict(self.details)
		return result


class HealthChecker:
	"""Separates process liveness, dependency readiness, and optional model health."""

	def __init__(self) -> None:
		self._dependencies: dict[str, Callable[[], bool]] = {}
		self._models: dict[str, tuple[str, bool]] = {}

	def add_dependency(self, name: str, check: Callable[[], bool]) -> None:
		if not name or name in self._dependencies:
			raise ValueError("Dependency name must be non-empty and unique")
		self._dependencies[name] = check

	def set_model_status(self, model: str, status: str, *, required: bool = False) -> None:
		if not model or status not in _MODEL_STATES:
			raise ValueError("Model name and a supported operational status are required")
		self._models[model] = (status, required)

	@staticmethod
	def liveness() -> HealthReport:
		return HealthReport("ok", {"process": "ok"})

	def readiness(self) -> HealthReport:
		checks: dict[str, str] = {}
		details: dict[str, str] = {}
		required_failures = False
		for name, check in self._dependencies.items():
			try:
				ready = bool(check())
				checks[name] = "ok" if ready else "unavailable"
				if not ready:
					details[name] = "dependency check returned false"
			except Exception as exc:  # noqa: BLE001 - dependency probes fail closed and expose only error types.
				checks[name] = "unavailable"
				details[name] = type(exc).__name__
			if checks[name] != "ok":
				required_failures = True
		for name, (status, required) in self._models.items():
			checks[f"model:{name}"] = status
			if required and status != "active":
				required_failures = True
		return HealthReport("not_ready" if required_failures else "ok", checks, details)

	def model_health(self, model: str, *, include_details: bool = False) -> dict[str, Any]:
		status, _ = self._models.get(model, ("unavailable", False))
		result: dict[str, Any] = {"status": status}
		if include_details and model in self._models:
			result["required"] = self._models[model][1]
		return result


class CircuitOpenError(RuntimeError):
	pass


class CircuitBreaker:
	"""A bounded dependency circuit breaker; it does not retry failed operations."""

	def __init__(self, *, failure_threshold: int = 5, recovery_seconds: float = 30.0):
		if failure_threshold < 1 or recovery_seconds <= 0:
			raise ValueError("Circuit breaker threshold and recovery interval must be positive")
		self.failure_threshold = failure_threshold
		self.recovery_seconds = recovery_seconds
		self._failures = 0
		self._opened_at: float | None = None
		self._probe_in_flight = False
		self._lock = threading.Lock()

	@property
	def state(self) -> str:
		with self._lock:
			if self._opened_at is None:
				return "closed"
			if time.monotonic() - self._opened_at < self.recovery_seconds:
				return "open"
			return "half_open"

	def call(self, operation: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
		with self._lock:
			if self._opened_at is not None:
				if time.monotonic() - self._opened_at < self.recovery_seconds:
					raise CircuitOpenError("Dependency circuit is open")
				if self._probe_in_flight:
					raise CircuitOpenError("Dependency recovery probe is already in progress")
				self._probe_in_flight = True
		try:
			result = operation(*args, **kwargs)
		except Exception:
			with self._lock:
				self._failures += 1
				self._probe_in_flight = False
				if self._failures >= self.failure_threshold:
					self._opened_at = time.monotonic()
			raise
		with self._lock:
			self._failures = 0
			self._opened_at = None
			self._probe_in_flight = False
		return result


@dataclass(frozen=True)
class SLOEvaluation:
	name: str
	status: str
	target_fraction: float
	actual_fraction: float | None
	total_events: int
	good_events: int
	error_budget_total: float | None
	error_budget_remaining: float | None

	@property
	def error_budget_remaining_fraction(self) -> float | None:
		if self.error_budget_total is None or self.error_budget_remaining is None:
			return None
		return self.error_budget_remaining / self.error_budget_total

	def as_metrics(self) -> dict[str, float]:
		if self.actual_fraction is None:
			return {}
		metrics = {f"{self.name}_attainment": self.actual_fraction}
		remaining = self.error_budget_remaining_fraction
		if remaining is not None:
			metrics[f"{self.name}_error_budget_remaining_fraction"] = remaining
		return metrics


@dataclass(frozen=True)
class ServiceLevelObjective:
	"""Evaluate good-event objectives over a caller-selected rolling window."""

	name: str
	target_fraction: float
	window_seconds: int

	def __post_init__(self) -> None:
		if not _SLO_NAME.fullmatch(self.name):
			raise ValueError("SLO name must be lowercase snake_case")
		if (
			not math.isfinite(self.target_fraction)
			or not 0 < self.target_fraction < 1
		):
			raise ValueError("SLO target_fraction must be between zero and one")
		if (
			not isinstance(self.window_seconds, int)
			or isinstance(self.window_seconds, bool)
			or self.window_seconds <= 0
		):
			raise ValueError("SLO window_seconds must be a positive integer")

	def evaluate(self, *, good_events: int, total_events: int) -> SLOEvaluation:
		for name, value in (("good_events", good_events), ("total_events", total_events)):
			if not isinstance(value, int) or isinstance(value, bool) or value < 0:
				raise ValueError(f"{name} must be a non-negative integer")
		if good_events > total_events:
			raise ValueError("good_events cannot exceed total_events")
		if total_events == 0:
			return SLOEvaluation(
				self.name, "no_data", self.target_fraction, None, 0, 0, None, None,
			)

		actual_fraction = good_events / total_events
		error_budget_total = (1 - self.target_fraction) * total_events
		error_budget_remaining = error_budget_total - (total_events - good_events)
		return SLOEvaluation(
			self.name,
			"met" if actual_fraction >= self.target_fraction else "missed",
			self.target_fraction,
			actual_fraction,
			total_events,
			good_events,
			error_budget_total,
			error_budget_remaining,
		)


@dataclass(frozen=True)
class AlertRule:
	name: str
	metric: str
	warning_threshold: float
	critical_threshold: float
	direction: str = "above"

	def __post_init__(self) -> None:
		if not self.name or not self.metric:
			raise ValueError("Alert name and metric are required")
		if not math.isfinite(self.warning_threshold) or not math.isfinite(self.critical_threshold):
			raise ValueError("Alert thresholds must be finite")
		if self.direction not in {"above", "below"}:
			raise ValueError("Alert direction must be above or below")
		if self.direction == "above" and self.warning_threshold > self.critical_threshold:
			raise ValueError("Above-threshold alerts require warning <= critical")
		if self.direction == "below" and self.warning_threshold < self.critical_threshold:
			raise ValueError("Below-threshold alerts require warning >= critical")


class AlertEvaluator:
	def __init__(self, rules: tuple[AlertRule, ...] = ()):
		self.rules = rules

	def evaluate(self, values: Mapping[str, float]) -> list[dict[str, str | float]]:
		alerts = []
		for rule in self.rules:
			value = values.get(rule.metric)
			if value is None:
				continue
			critical = (value >= rule.critical_threshold if rule.direction == "above"
						else value <= rule.critical_threshold)
			warning = (value >= rule.warning_threshold if rule.direction == "above"
					   else value <= rule.warning_threshold)
			if critical or warning:
				alerts.append({
					"name": rule.name, "metric": rule.metric,
					"value": value, "severity": "critical" if critical else "warning",
				})
		return alerts


__all__ = [
	"AlertEvaluator",
	"AlertRule",
	"CircuitBreaker",
	"CircuitOpenError",
	"CloudWatchEMFExporter",
	"HealthChecker",
	"HealthReport",
	"InferenceMetricsExporter",
	"InferenceMonitor",
	"MetricsRegistry",
	"SLOEvaluation",
	"ServiceLevelObjective",
	"StructuredJSONFormatter",
	"TraceContext",
	"configure_structured_logging",
	"current_trace",
	"trace_span",
]
