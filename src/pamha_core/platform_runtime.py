from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Callable, Iterable

from .inference.observability import (
	CircuitBreaker,
	CircuitOpenError,
	MetricsRegistry,
	configure_structured_logging,
	trace_span,
)
from .timeouts import (
	current_request_clock,
	current_request_deadline,
	request_deadline_scope,
)

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_API_VERSION = "v1"
_trace_request_id: ContextVar[str | None] = ContextVar("pamha_request_id", default=None)


@dataclass(frozen=True)
class PlatformSettings:
	"""Non-secret, process-level settings for the independent PAMHA API runtime."""

	api_version: str = _API_VERSION
	max_request_bytes: int = 1_048_576
	max_response_bytes: int = 2_097_152
	request_timeout_seconds: float = 60.0
	safe_method_retries: int = 1
	retry_backoff_seconds: float = 0.05
	circuit_failure_threshold: int = 5
	circuit_recovery_seconds: float = 30.0

	def __post_init__(self) -> None:
		if self.api_version != _API_VERSION:
			raise ValueError("Only the implemented v1 API version can be served")
		for name in ("max_request_bytes", "max_response_bytes", "circuit_failure_threshold"):
			value = getattr(self, name)
			if isinstance(value, bool) or not isinstance(value, int) or value < 1:
				raise ValueError(f"{name} must be a positive integer")
		for name in ("request_timeout_seconds", "circuit_recovery_seconds"):
			value = getattr(self, name)
			if isinstance(value, bool) or not isinstance(value, (int, float)) \
					or not math.isfinite(value) or value <= 0:
				raise ValueError(f"{name} must be a positive finite number")
		if (
			isinstance(self.safe_method_retries, bool)
			or not isinstance(self.safe_method_retries, int)
			or not 0 <= self.safe_method_retries <= 5
		):
			raise ValueError("safe_method_retries must be between 0 and 5")
		if (
			isinstance(self.retry_backoff_seconds, bool)
			or not isinstance(self.retry_backoff_seconds, (int, float))
			or not math.isfinite(self.retry_backoff_seconds)
			or self.retry_backoff_seconds < 0
		):
			raise ValueError("retry_backoff_seconds must be finite and non-negative")

	@classmethod
	def from_environment(cls, environ: dict[str, str] | None = None) -> PlatformSettings:
		values = os.environ if environ is None else environ

		def integer(name: str, default: int) -> int:
			try:
				return int(values.get(name, str(default)))
			except (TypeError, ValueError) as error:
				raise ValueError(f"{name} must be an integer") from error

		def number(name: str, default: float) -> float:
			try:
				return float(values.get(name, str(default)))
			except (TypeError, ValueError) as error:
				raise ValueError(f"{name} must be a number") from error

		return cls(
			max_request_bytes=integer("PAMHA_MAX_REQUEST_BYTES", cls.max_request_bytes),
			max_response_bytes=integer("PAMHA_MAX_RESPONSE_BYTES", cls.max_response_bytes),
			request_timeout_seconds=number(
				"PAMHA_REQUEST_TIMEOUT_SECONDS", cls.request_timeout_seconds,
			),
			safe_method_retries=integer(
				"PAMHA_SAFE_METHOD_RETRIES", cls.safe_method_retries,
			),
			retry_backoff_seconds=number(
				"PAMHA_RETRY_BACKOFF_SECONDS", cls.retry_backoff_seconds,
			),
			circuit_failure_threshold=integer(
				"PAMHA_CIRCUIT_FAILURE_THRESHOLD", cls.circuit_failure_threshold,
			),
			circuit_recovery_seconds=number(
				"PAMHA_CIRCUIT_RECOVERY_SECONDS", cls.circuit_recovery_seconds,
			),
		)


@dataclass(frozen=True)
class PlatformResponse:
	status: str
	headers: tuple[tuple[str, str], ...]
	body: bytes


class PlatformRequestOrchestrator:
	"""Route service calls through bounded retries, breakers and shared telemetry.

	Only GET/HEAD calls may be retried automatically. WSGI calls are synchronous;
	the deadline is enforced after the service returns and is also passed in the
	environ for cooperative handlers. Production ingress must enforce its own hard
	worker timeout.
	"""

	def __init__(
		self,
		settings: PlatformSettings | None = None,
		*,
		metrics: MetricsRegistry | None = None,
		logger: logging.Logger | None = None,
		clock: Callable[[], float] = time.monotonic,
		sleep: Callable[[float], None] = time.sleep,
	):
		if settings is not None and not isinstance(settings, PlatformSettings):
			raise TypeError("settings must be a PlatformSettings value")
		self.settings = PlatformSettings() if settings is None else settings
		self.metrics = metrics or MetricsRegistry()
		self.logger = logger or logging.getLogger("pamha.platform")
		self._clock = clock
		self._sleep = sleep
		self._breakers: dict[str, CircuitBreaker] = {}
		self._breakers_lock = threading.Lock()

	def invoke(
		self,
		service_id: str,
		application: Callable[..., Iterable[bytes]],
		environ: dict[str, Any],
		start_response: Callable[..., Any],
		request_id: str,
	) -> Iterable[bytes]:
		method = str(environ.get("REQUEST_METHOD", ""))
		outer_deadline = current_request_deadline()
		clock = current_request_clock() if outer_deadline is not None else self._clock
		started = clock()
		deadline = started + self.settings.request_timeout_seconds
		if outer_deadline is not None:
			deadline = min(deadline, outer_deadline)
		request_environ = dict(environ)
		request_environ["HTTP_X_CORRELATION_ID"] = request_id
		request_environ["pamha.request_id"] = request_id
		request_environ["pamha.deadline_monotonic"] = deadline
		context_token = _trace_request_id.set(request_id)
		retries_allowed = method in {"GET", "HEAD"}
		max_attempts = 1 + (self.settings.safe_method_retries if retries_allowed else 0)
		with self._breakers_lock:
			breaker = self._breakers.setdefault(service_id, CircuitBreaker(
				failure_threshold=self.settings.circuit_failure_threshold,
				recovery_seconds=self.settings.circuit_recovery_seconds,
			))
		last_response: PlatformResponse | None = None
		try:
			with trace_span(request_id) as trace:
				request_environ["pamha.trace_id"] = trace.trace_id
				request_environ["pamha.span_id"] = trace.span_id
				for attempt in range(max_attempts):
					try:
						def invoke_and_check() -> PlatformResponse:
							response = self._invoke_once(
								service_id, application, request_environ,
							)
							if clock() >= deadline:
								raise PlatformRequestTimeoutError(
									"Platform request deadline exceeded"
								)
							if self._status_code(response.status) >= 500:
								raise _ServiceResponseFailure(response)
							return response

						with request_deadline_scope(deadline, clock=clock):
							last_response = breaker.call(invoke_and_check)
						break
					except PlatformRequestTimeoutError:
						last_response = self._error(
							HTTPStatus.GATEWAY_TIMEOUT, "request_timeout",
							"Capability service exceeded the configured request deadline.",
							request_id,
						)
						break
					except _ServiceResponseFailure as failure:
						last_response = failure.response
						if not retries_allowed or attempt + 1 >= max_attempts:
							break
					except CircuitOpenError:
						last_response = self._error(
							HTTPStatus.SERVICE_UNAVAILABLE, "service_unavailable",
							"Capability service is temporarily unavailable.", request_id,
						)
						break
					except Exception as error:  # noqa: BLE001 - capability invocation boundary maps failures to 503.
						self.logger.error(
							"PAMHA service invocation failed",
							extra={
								"event": "service_invocation_failed",
								"component": service_id,
								"request_id": request_id,
								"error_type": type(error).__name__,
								"trace_id": trace.trace_id,
								"span_id": trace.span_id,
							},
						)
						if not retries_allowed or attempt + 1 >= max_attempts:
							last_response = self._error(
								HTTPStatus.GATEWAY_TIMEOUT
								if isinstance(error, TimeoutError)
								else HTTPStatus.BAD_GATEWAY,
								"request_timeout" if isinstance(error, TimeoutError)
								else "service_failure",
								"Capability service exceeded the configured request deadline."
								if isinstance(error, TimeoutError)
								else "Capability service could not complete the request.",
								request_id,
							)
							break
					remaining = deadline - clock()
					if remaining <= 0:
						last_response = self._error(
							HTTPStatus.GATEWAY_TIMEOUT, "request_timeout",
							"Capability service exceeded the configured request deadline.",
							request_id,
						)
						break
					if self.settings.retry_backoff_seconds:
						self._sleep(min(
							self.settings.retry_backoff_seconds * (2 ** attempt),
							1.0,
							remaining,
						))

				if last_response is None:
					last_response = self._error(
						HTTPStatus.BAD_GATEWAY, "service_failure",
						"Capability service returned no response.", request_id,
					)
				elapsed = max(0.0, clock() - started)
				status_code = self._status_code(last_response.status)
				if clock() >= deadline and status_code < 500:
					last_response = self._error(
						HTTPStatus.GATEWAY_TIMEOUT, "request_timeout",
						"Capability service exceeded the configured request deadline.",
						request_id,
					)
					status_code = HTTPStatus.GATEWAY_TIMEOUT.value
				self.metrics.increment(
					"pamha_platform_requests_total",
					labels={
						"component": service_id,
						"outcome": "error" if status_code >= 500 else "success",
						"status": str(status_code),
					},
				)
				self.metrics.observe(
					"pamha_platform_request_duration_seconds",
					elapsed,
					labels={"component": service_id, "status": str(status_code)},
				)
				self.logger.info(
					"PAMHA platform request completed",
					extra={
						"event": "platform_request_completed",
						"component": service_id,
						"request_id": request_id,
						"outcome": "error" if status_code >= 500 else "success",
						"duration_ms": round(elapsed * 1000, 3),
						"trace_id": trace.trace_id,
						"span_id": trace.span_id,
					},
				)
				headers = [
					(name, value) for name, value in last_response.headers
					if name.casefold() not in {
						"x-correlation-id", "x-pamha-api-version", "cache-control",
						"content-length", "connection", "keep-alive",
						"proxy-authenticate", "proxy-authorization", "te",
						"trailer", "transfer-encoding", "upgrade",
					}
				]
				headers.extend((
					("Content-Length", str(len(last_response.body))),
					("X-Correlation-ID", request_id),
					("X-PAMHA-API-Version", self.settings.api_version),
					("Cache-Control", "no-store"),
					("X-Content-Type-Options", "nosniff"),
					("X-Frame-Options", "DENY"),
					("Referrer-Policy", "no-referrer"),
				))
				start_response(last_response.status, headers)
				return [last_response.body]
		finally:
			_trace_request_id.reset(context_token)

	def _invoke_once(
		self,
		service_id: str,
		application: Callable[..., Iterable[bytes]],
		environ: dict[str, Any],
	) -> PlatformResponse:
		captured: dict[str, Any] = {}
		chunks: list[bytes] = []
		total = 0

		def write(value: bytes) -> None:
			nonlocal total
			if not isinstance(value, bytes):
				raise TypeError("WSGI write() requires bytes")
			total += len(value)
			if total > self.settings.max_response_bytes:
				raise OverflowError("Capability response exceeds the platform limit")
			chunks.append(value)

		def capture(status: str, headers: list[tuple[str, str]], exc_info=None):
			if captured and exc_info is None:
				raise RuntimeError("WSGI application called start_response more than once")
			captured["status"] = status
			captured["headers"] = list(headers)
			return write

		iterable = application(environ, capture)
		try:
			for chunk in iterable:
				write(chunk)
		finally:
			close = getattr(iterable, "close", None)
			if callable(close):
				close()
		if "status" not in captured:
			raise RuntimeError(f"{service_id} did not call start_response")
		return PlatformResponse(
			captured["status"],
			tuple(captured.get("headers", ())),
			b"".join(chunks),
		)

	@staticmethod
	def _status_code(status: str) -> int:
		try:
			return int(status.split(" ", 1)[0])
		except (AttributeError, ValueError):
			return HTTPStatus.INTERNAL_SERVER_ERROR.value

	@staticmethod
	def _error(
		status: HTTPStatus, code: str, message: str, request_id: str,
	) -> PlatformResponse:
		body = json.dumps({
			"error": code,
			"message": message,
			"request_id": request_id,
		}, ensure_ascii=False, allow_nan=False).encode("utf-8")
		return PlatformResponse(
			f"{status.value} {status.phrase}",
			(
				("Content-Type", "application/json; charset=utf-8"),
				("Content-Length", str(len(body))),
				("Cache-Control", "no-store"),
			),
			body,
		)


def current_request_id() -> str | None:
	"""Return the correlation ID for logs emitted inside the active request."""
	return _trace_request_id.get()


def configure_platform_logging(*, level: int = logging.INFO) -> logging.Logger:
	"""Configure JSON logging for platform gateway events without logging request data."""
	return configure_structured_logging(
		level=level, logger_name="pamha.platform",
	)


def request_id_from_environ(environ: dict[str, Any]) -> str:
	candidate = environ.get("HTTP_X_CORRELATION_ID")
	return candidate if isinstance(candidate, str) and _REQUEST_ID.fullmatch(candidate) \
		else uuid.uuid4().hex


class _ServiceResponseFailure(RuntimeError):
	def __init__(self, response: PlatformResponse):
		self.response = response
		super().__init__("Capability service returned an error status")


class PlatformRequestTimeoutError(TimeoutError):
	"""A mounted service completed after the shared platform deadline."""


__all__ = [
	"PlatformRequestOrchestrator",
	"PlatformResponse",
	"PlatformSettings",
	"configure_platform_logging",
	"current_request_id",
	"request_id_from_environ",
]
