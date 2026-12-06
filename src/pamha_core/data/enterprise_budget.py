from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation

import psycopg
from psycopg_pool import PoolTimeout

from ..intelligence.engines.enterprise import EnterprisePrivacyBudgetUnavailable
from ..timeouts import current_request_clock, request_deadline_scope
from .postgres import PostgresDatabase

_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")


class PostgresEnterprisePrivacyBudgetStore:
	"""Tenant-isolated PostgreSQL ledger for lifetime epsilon reservations."""

	durable = True

	def __init__(
		self,
		database: PostgresDatabase,
		*,
		timeout_seconds: float = 3.0,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must implement connection_for_tenant()")
		if (
			isinstance(timeout_seconds, bool)
			or not isinstance(timeout_seconds, (int, float))
			or not math.isfinite(timeout_seconds)
			or timeout_seconds <= 0
		):
			raise ValueError("timeout_seconds must be positive and finite")
		self.database = database
		self.timeout_seconds = float(timeout_seconds)

	def reserve(
		self,
		tenant_id: str,
		release_id: str,
		epsilon: float,
		maximum_epsilon: float,
	) -> bool:
		if not isinstance(tenant_id, str) or not _OPAQUE_REFERENCE.fullmatch(tenant_id):
			raise ValueError("tenant_id must be an opaque reference")
		if (
			not isinstance(release_id, str)
			or not _OPAQUE_REFERENCE.fullmatch(release_id)
		):
			raise ValueError("release_id must be an opaque reference")
		epsilon_value = _decimal_value(epsilon, "epsilon")
		maximum_value = _decimal_value(maximum_epsilon, "maximum_epsilon")
		if epsilon_value <= 0 or maximum_value <= 0:
			raise ValueError("epsilon values must be positive")
		if epsilon_value > maximum_value:
			return False

		clock = current_request_clock()
		try:
			with (
				request_deadline_scope(clock() + self.timeout_seconds, clock=clock),
				self.database.connection_for_tenant(tenant_id) as connection,
				connection.transaction(),
			):
				connection.execute(
					"SELECT pg_advisory_xact_lock(hashtextextended(%s, 800813))",
					(tenant_id,),
				)
				connection.execute(
					"""
					INSERT INTO pamha.enterprise_privacy_budgets (
						tenant_id, maximum_epsilon
					) VALUES (%s, %s)
					ON CONFLICT (tenant_id) DO NOTHING
					""",
					(tenant_id, maximum_value),
				)
				budget = connection.execute(
					"""
					SELECT maximum_epsilon
					FROM pamha.enterprise_privacy_budgets
					WHERE tenant_id = %s
					""",
					(tenant_id,),
				).fetchone()
				if budget is None:
					raise EnterprisePrivacyBudgetUnavailable(
						"Tenant privacy budget row could not be verified",
					)
				if budget["maximum_epsilon"] != maximum_value:
					raise ValueError(
						"maximum_epsilon differs from the persisted tenant policy",
					)

				existing = connection.execute(
					"""
					SELECT 1
					FROM pamha.enterprise_privacy_budget_releases
					WHERE tenant_id = %s AND release_id = %s
					""",
					(tenant_id, release_id),
				).fetchone()
				if existing is not None:
					return False

				reserved = connection.execute(
					"""
					SELECT COALESCE(sum(epsilon), 0::numeric) AS epsilon
					FROM pamha.enterprise_privacy_budget_releases
					WHERE tenant_id = %s
					""",
					(tenant_id,),
				).fetchone()["epsilon"]
				if reserved + epsilon_value > maximum_value:
					return False

				inserted = connection.execute(
					"""
					INSERT INTO pamha.enterprise_privacy_budget_releases (
						tenant_id, release_id, epsilon
					) VALUES (%s, %s, %s)
					ON CONFLICT (tenant_id, release_id) DO NOTHING
					RETURNING release_id
					""",
					(tenant_id, release_id, epsilon_value),
				).fetchone()
				return inserted is not None
		except (
			psycopg.Error,
			PoolTimeout,
			TimeoutError,
			OSError,
			ConnectionError,
		) as error:
			raise EnterprisePrivacyBudgetUnavailable(
				"PostgreSQL privacy budget reservation could not be verified",
			) from error


def _decimal_value(value: object, name: str) -> Decimal:
	if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
		raise TypeError(f"{name} must be a finite number")
	try:
		result = Decimal(str(value))
	except InvalidOperation as error:
		raise ValueError(f"{name} must be a finite number") from error
	if not result.is_finite():
		raise ValueError(f"{name} must be a finite number")
	return result


__all__ = ["PostgresEnterprisePrivacyBudgetStore"]
