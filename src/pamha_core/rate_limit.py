from __future__ import annotations

import logging
import math
import os
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Protocol

_LOGGER = logging.getLogger("pamha_core.rate_limit")
_HOSTED_ENVIRONMENTS = frozenset({"staging", "production"})


@dataclass(frozen=True)
class RateLimitDecision:
	allowed: bool
	retry_after_seconds: int = 0

	def __post_init__(self) -> None:
		if type(self.allowed) is not bool:
			raise TypeError("allowed must be a boolean")
		if (
			isinstance(self.retry_after_seconds, bool)
			or not isinstance(self.retry_after_seconds, int)
			or self.retry_after_seconds < 0
		):
			raise ValueError("retry_after_seconds must be a non-negative integer")


class TenantRateLimiter(Protocol):
	def check(self, tenant_id: str) -> RateLimitDecision: ...


class SlidingWindowTenantRateLimiter:
	"""Bounded in-process per-tenant sliding-window request limiter."""

	def __init__(
		self,
		*,
		max_requests: int,
		window_seconds: float = 60.0,
		max_tenants: int = 10_000,
		clock: Callable[[], float] = time.monotonic,
	):
		if not isinstance(max_requests, int) or isinstance(max_requests, bool) or max_requests < 1:
			raise ValueError("max_requests must be a positive integer")
		if (
			isinstance(window_seconds, bool) or not isinstance(window_seconds, (int, float))
			or not math.isfinite(window_seconds) or window_seconds <= 0
		):
			raise ValueError("window_seconds must be finite and positive")
		if not isinstance(max_tenants, int) or isinstance(max_tenants, bool) or max_tenants < 1:
			raise ValueError("max_tenants must be a positive integer")
		if not callable(clock):
			raise TypeError("clock must be callable")
		self.max_requests = max_requests
		self.window_seconds = float(window_seconds)
		self.max_tenants = max_tenants
		self._clock = clock
		self._requests: OrderedDict[str, deque[float]] = OrderedDict()
		self._lock = Lock()

	def check(self, tenant_id: str) -> RateLimitDecision:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id is required")
		now = self._clock()
		if not math.isfinite(now):
			raise ValueError("clock must return a finite monotonic time")
		cutoff = now - self.window_seconds
		with self._lock:
			requests = self._requests.get(tenant_id)
			if requests is None:
				for key in tuple(self._requests):
					if not self._requests[key] or self._requests[key][0] <= cutoff:
						self._requests.pop(key)
				if len(self._requests) >= self.max_tenants:
					return RateLimitDecision(False, math.ceil(self.window_seconds))
				requests = deque()
				self._requests[tenant_id] = requests
			else:
				self._requests.move_to_end(tenant_id)
			while requests and requests[0] <= cutoff:
				requests.popleft()
			if len(requests) >= self.max_requests:
				return RateLimitDecision(
					False,
					max(1, math.ceil(requests[0] + self.window_seconds - now)),
				)
			requests.append(now)
			return RateLimitDecision(True)


class RateLimitUnavailable(RuntimeError):
	"""A tenant rate-limit decision could not be verified reliably."""


def configure_tenant_rate_limiter(
	rate_limiter: TenantRateLimiter | None,
	*,
	max_requests: int = 120,
) -> TenantRateLimiter:
	environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
	hosted = environment in _HOSTED_ENVIRONMENTS
	if rate_limiter is None:
		if hosted:
			raise RuntimeError(
				"Staging and production require a deployment-wide tenant rate limiter",
			)
		return SlidingWindowTenantRateLimiter(max_requests=max_requests)
	if not callable(getattr(rate_limiter, "check", None)):
		raise TypeError("rate_limiter must implement check(tenant_id)")
	if hosted and getattr(rate_limiter, "distributed", False) is not True:
		raise RuntimeError(
			"Staging and production require a deployment-wide tenant rate limiter",
		)
	return rate_limiter


def check_tenant_rate_limit(
	rate_limiter: TenantRateLimiter,
	tenant_id: str,
) -> RateLimitDecision:
	try:
		decision = rate_limiter.check(tenant_id)
		if not isinstance(decision, RateLimitDecision):
			raise TypeError("rate limiter returned an invalid decision")
	except Exception as error:
		_LOGGER.error(
			"Tenant rate-limit decision failed",
			extra={
				"event": "tenant_rate_limit_unavailable",
				"component": "rate_limiter",
				"error_type": type(error).__name__,
			},
		)
		raise RateLimitUnavailable(
			"Tenant rate-limit decision is unavailable",
		) from error
	return decision
