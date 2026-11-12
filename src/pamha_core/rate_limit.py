from __future__ import annotations

import math
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from threading import Lock
from typing import Callable, Protocol


@dataclass(frozen=True)
class RateLimitDecision:
	allowed: bool
	retry_after_seconds: int = 0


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
			raise ValueError("clock must be callable")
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
