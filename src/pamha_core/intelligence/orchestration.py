from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable

from ..inference.observability import (
	CircuitBreaker,
	CircuitOpenError,
	MetricsRegistry,
	trace_span,
)
from ..timeouts import (
	current_request_clock,
	current_request_deadline,
	request_deadline_scope,
)
from .contracts import EngineRequestContext, EngineResponse

_LOGGER = logging.getLogger("pamha.intelligence.orchestration")


@dataclass(frozen=True)
class OperationPolicy:
	timeout_seconds: float = 30.0
	max_retries: int = 0
	retry_safe: bool = False
	circuit_failure_threshold: int = 5
	circuit_recovery_seconds: float = 30.0

	def __post_init__(self) -> None:
		if (
			isinstance(self.timeout_seconds, bool)
			or not isinstance(self.timeout_seconds, (int, float))
			or not math.isfinite(self.timeout_seconds)
			or self.timeout_seconds <= 0
		):
			raise ValueError("timeout_seconds must be a positive finite number")
		if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int) \
				or not 0 <= self.max_retries <= 5:
			raise ValueError("max_retries must be between 0 and 5")
		if not isinstance(self.retry_safe, bool):
			raise TypeError("retry_safe must be a boolean")
		if self.max_retries and not self.retry_safe:
			raise ValueError("Retries require an explicitly retry-safe operation")
		if (
			isinstance(self.circuit_failure_threshold, bool)
			or not isinstance(self.circuit_failure_threshold, int)
			or self.circuit_failure_threshold < 1
		):
			raise ValueError("circuit_failure_threshold must be positive")
		if (
			isinstance(self.circuit_recovery_seconds, bool)
			or not isinstance(self.circuit_recovery_seconds, (int, float))
			or not math.isfinite(self.circuit_recovery_seconds)
			or self.circuit_recovery_seconds <= 0
		):
			raise ValueError("circuit_recovery_seconds must be positive and finite")


class OperationTimeoutError(TimeoutError):
	"""An operation completed after its cooperative deadline."""


class IntelligenceRequestOrchestrator:
	"""Apply operation policy, deadlines, circuit breaking and safe retries."""

	def __init__(
		self,
		*,
		metrics: MetricsRegistry | None = None,
		logger: logging.Logger | None = None,
		clock: Callable[[], float] = time.monotonic,
		sleep: Callable[[float], None] = time.sleep,
	):
		self.metrics = metrics or MetricsRegistry()
		self.logger = logger or _LOGGER
		self._clock = clock
		self._sleep = sleep
		self._breakers: dict[tuple[str, str], CircuitBreaker] = {}
		self._breakers_lock = threading.Lock()

	def execute(
		self,
		operation: object,
		context: EngineRequestContext,
		handler: Callable[[EngineRequestContext], EngineResponse],
		*,
		idempotency_key: str | None = None,
	) -> EngineResponse:
		policy = getattr(operation, "execution_policy", None)
		if policy is None:
			policy = OperationPolicy()
		if not isinstance(policy, OperationPolicy):
			raise TypeError("operation execution_policy must be an OperationPolicy")
		engine_id = getattr(operation, "engine_id", None)
		path = getattr(operation, "path", None)
		if not isinstance(engine_id, str) or not isinstance(path, str):
			raise TypeError("operation must define engine_id and path")
		if policy.max_retries and idempotency_key is None:
			raise ValueError("Safe retries require an Idempotency-Key")

		outer_deadline = current_request_deadline()
		clock = current_request_clock() if outer_deadline is not None else self._clock
		started = clock()
		deadline = started + policy.timeout_seconds
		if outer_deadline is not None:
			deadline = min(deadline, outer_deadline)
		execution_context = replace(context, deadline_monotonic=deadline)
		with self._breakers_lock:
			breaker = self._breakers.setdefault(
				(engine_id, path),
				CircuitBreaker(
					failure_threshold=policy.circuit_failure_threshold,
					recovery_seconds=policy.circuit_recovery_seconds,
				),
			)

		last_error: Exception | None = None
		attempt_limit = 1 + (policy.max_retries if idempotency_key is not None else 0)
		try:
			with trace_span(context.request_id) as span:
				for attempt in range(attempt_limit):
					if self._clock() >= deadline:
						raise OperationTimeoutError("Intelligence operation deadline exceeded")
					try:
						def invoke() -> EngineResponse:
							result = handler(execution_context)
							if clock() >= deadline:
								raise OperationTimeoutError(
									"Intelligence operation completed after its deadline"
								)
							return result

						with request_deadline_scope(deadline, clock=clock):
							result = breaker.call(invoke)
						if not isinstance(result, EngineResponse):
							raise TypeError("Intelligence operation returned an invalid response")
						self.metrics.increment(
							"pamha_intelligence_operations_total",
							labels={"component": engine_id, "outcome": result.status.value},
						)
						return result
					except CircuitOpenError:
						raise
					except (ConnectionError, TimeoutError) as error:
						last_error = error
						if attempt + 1 >= attempt_limit or clock() >= deadline:
							raise
						remaining = deadline - clock()
						if remaining <= 0:
							raise OperationTimeoutError(
								"Intelligence operation deadline exceeded"
							) from error
						self._sleep(min(0.05 * (2 ** attempt), 0.5, remaining))
				if last_error is not None:
					raise last_error
				raise RuntimeError("Intelligence operation completed without a result")
		except Exception as error:
			self.metrics.increment(
				"pamha_intelligence_operations_total",
				labels={"component": engine_id, "outcome": "error"},
			)
			self.logger.error(
				"Intelligence operation failed",
				extra={
					"event": "intelligence_operation_failed",
					"component": engine_id,
					"request_id": context.request_id,
					"trace_id": span.trace_id if "span" in locals() else None,
					"span_id": span.span_id if "span" in locals() else None,
					"outcome": "error",
					"error_type": type(error).__name__,
				},
			)
			raise


__all__ = [
	"IntelligenceRequestOrchestrator",
	"OperationPolicy",
	"OperationTimeoutError",
]
