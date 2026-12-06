from __future__ import annotations

import hashlib
import math
import struct
import uuid
from datetime import timedelta

from ..rate_limit import RateLimitDecision
from ..timeouts import current_request_clock, request_deadline_scope
from .postgres import PostgresDatabase


class PostgresTenantRateLimiter:
	"""Atomic deployment-wide sliding-window rate limiter backed by PostgreSQL."""

	distributed = True

	def __init__(
		self,
		database: PostgresDatabase,
		*,
		max_requests: int = 120,
		window_seconds: float = 60.0,
		timeout_seconds: float = 3.0,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must implement connection_for_tenant()")
		if (
			isinstance(max_requests, bool)
			or not isinstance(max_requests, int)
			or max_requests < 1
		):
			raise ValueError("max_requests must be a positive integer")
		for name, value in (
			("window_seconds", window_seconds),
			("timeout_seconds", timeout_seconds),
		):
			if (
				isinstance(value, bool)
				or not isinstance(value, (int, float))
				or not math.isfinite(value)
				or value <= 0
			):
				raise ValueError(f"{name} must be positive and finite")
		self.database = database
		self.max_requests = max_requests
		self.window_seconds = float(window_seconds)
		self.timeout_seconds = float(timeout_seconds)

	def check(self, tenant_id: str) -> RateLimitDecision:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id is required")
		clock = current_request_clock()
		with (
			request_deadline_scope(
				clock() + self.timeout_seconds,
				clock=clock,
			),
			self.database.connection_for_tenant(tenant_id) as connection,
			connection.transaction(),
		):
			first_lock_key, second_lock_key = _advisory_lock_keys(tenant_id)
			connection.execute(
				"SELECT pg_advisory_xact_lock(%s, %s)",
				(first_lock_key, second_lock_key),
			)
			now = connection.execute(
				"SELECT clock_timestamp() AS current_time",
			).fetchone()["current_time"]
			cutoff = now - timedelta(seconds=self.window_seconds)
			connection.execute(
				"""
				DELETE FROM pamha.tenant_rate_limit_events
				WHERE tenant_id = %s AND occurred_at <= %s
				""",
				(tenant_id, cutoff),
			)
			row = connection.execute(
				"""
				SELECT count(*)::integer AS request_count,
					min(occurred_at) AS oldest_request
				FROM pamha.tenant_rate_limit_events
				WHERE tenant_id = %s AND occurred_at > %s
				""",
				(tenant_id, cutoff),
			).fetchone()
			if row["request_count"] >= self.max_requests:
				retry_after = math.ceil((
					row["oldest_request"]
					+ timedelta(seconds=self.window_seconds)
					- now
				).total_seconds())
				return RateLimitDecision(False, max(1, retry_after))
			connection.execute(
				"""
				INSERT INTO pamha.tenant_rate_limit_events (
					tenant_id, event_id, occurred_at
				) VALUES (%s, %s, %s)
				""",
				(tenant_id, uuid.uuid4(), now),
			)
			return RateLimitDecision(True)


def _advisory_lock_keys(tenant_id: str) -> tuple[int, int]:
	digest = hashlib.sha256(tenant_id.encode("utf-8")).digest()
	return (
		struct.unpack(">i", digest[:4])[0],
		struct.unpack(">i", digest[4:8])[0],
	)


__all__ = ["PostgresTenantRateLimiter"]
