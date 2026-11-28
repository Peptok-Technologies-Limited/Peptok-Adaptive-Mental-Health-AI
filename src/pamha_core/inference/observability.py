from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping

from .security import Principal

_METRIC_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_ALLOWED_LABELS = frozenset({
	"component", "error_type", "model_id", "model_version", "outcome",
	"status", "tenant_id",
})
_SENSITIVE_LABELS = frozenset({
	"api_key", "authorization", "password", "prompt", "secret", "subject",
	"token", "response", "text",
})
_HISTOGRAM_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)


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


_TRACE_CONTEXT: ContextVar[TraceContext | None] = ContextVar("pamha_trace_context", default=None)


def current_trace() -> TraceContext | None:
	return _TRACE_CONTEXT.get()


@contextmanager
def trace_span(request_id: str | None = None) -> Iterator[TraceContext]:
	parent = current_trace()
	context = TraceContext(
		trace_id=parent.trace_id if parent else uuid.uuid4().hex,
		span_id=uuid.uuid4().hex[:16],
		request_id=request_id or (parent.request_id if parent else uuid.uuid4().hex),
		parent_span_id=parent.span_id if parent else None,
	)
	token = _TRACE_CONTEXT.set(context)
	try:
		yield context
	finally:
		_TRACE_CONTEXT.reset(token)


class StructuredJSONFormatter(logging.Formatter):
	"""JSON formatter that emits only explicitly approved diagnostic fields."""

	_SAFE_FIELDS = ("component", "event", "request_id", "tenant_id", "model_id",
					"model_version", "outcome", "duration_ms", "error_type",
					"trace_id", "span_id", "actor_ref", "engine_id", "purpose",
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
				 logger: logging.Logger | None = None):
		self.metrics = metrics or MetricsRegistry()
		self.logger = logger or logging.getLogger("pamha_core.inference")

	def run(self, operation: Callable[[], Any], *, component: str = "generation",
			request_id: str | None = None, tenant_id: str | None = None,
			model_id: str | None = None, model_version: str | None = None) -> Any:
		labels = {"component": component}
		for key, value in (
			("tenant_id", tenant_id), ("model_id", model_id),
			("model_version", model_version),
		):
			if value is not None:
				labels[key] = value
		started = time.perf_counter()
		with trace_span(request_id) as trace:
			self.metrics.adjust_gauge("pamha_inference_active_requests", 1.0, labels=labels)
			self.logger.info("inference_started", extra={
				"component": component, "event": "inference_started",
				"request_id": trace.request_id, "tenant_id": tenant_id,
				"model_id": model_id, "model_version": model_version,
				"trace_id": trace.trace_id, "span_id": trace.span_id,
			})
			try:
				result = operation()
			except Exception as exc:
				duration = time.perf_counter() - started
				error_type = type(exc).__name__
				self.metrics.adjust_gauge("pamha_inference_active_requests", -1.0, labels=labels)
				self.metrics.increment("pamha_inference_requests_total", labels={
					**labels, "outcome": "failure", "error_type": error_type,
				})
				self.metrics.observe("pamha_inference_duration_seconds", duration, labels=labels)
				self.logger.error("inference_failed", extra={
					"component": component, "event": "inference_failed",
					"request_id": trace.request_id, "tenant_id": tenant_id,
					"model_id": model_id, "model_version": model_version,
					"outcome": "failure", "duration_ms": duration * 1000,
					"error_type": error_type, "trace_id": trace.trace_id,
					"span_id": trace.span_id,
				})
				raise
			duration = time.perf_counter() - started
			self.metrics.increment("pamha_inference_requests_total", labels={
				**labels, "outcome": "success",
			})
			self.metrics.observe("pamha_inference_duration_seconds", duration, labels=labels)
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
			})
			return result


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
			except Exception as exc:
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
	"AlertEvaluator", "AlertRule", "CircuitBreaker", "CircuitOpenError",
	"HealthChecker", "HealthReport", "InferenceMonitor", "MetricsRegistry",
	"StructuredJSONFormatter", "TraceContext", "configure_structured_logging",
	"current_trace", "trace_span",
]
