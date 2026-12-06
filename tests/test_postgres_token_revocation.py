from __future__ import annotations

from datetime import datetime, timezone
from typing import NoReturn

import psycopg
import pytest
from psycopg_pool import PoolTimeout

from pamha_core.auth.postgres_revocation import (
	PostgresTokenRevocationChecker,
	PostgresTokenRevocationWriter,
	TokenRevocationUnavailable,
)
from pamha_core.data.postgres import PostgresDatabase


class UnusedCredentialProvider:
	def __init__(self):
		self.requested_tenants: list[str] = []

	def dsn_for_tenant(self, _tenant_id: str) -> str:
		self.requested_tenants.append(_tenant_id)
		raise AssertionError("Invalid requests must be rejected before database access")


def _writer() -> PostgresTokenRevocationWriter:
	database = PostgresDatabase(
		UnusedCredentialProvider(), environment="testing",
	)
	return PostgresTokenRevocationWriter(database)


def test_origin_jti_revocation_requires_trusted_session_expiry():
	writer = _writer()
	claims = {
		"custom:tenant_id": "synthetic-tenant",
		"iss": "https://issuer.example",
		"jti": "synthetic-token-id",
		"origin_jti": "synthetic-session-id",
		"exp": 4_000_000_000,
	}

	with pytest.raises(ValueError, match="explicit trusted session expiry"):
		writer.revoke(claims, reason_code="account_disabled")


def test_origin_jti_revocation_rejects_naive_session_expiry():
	writer = _writer()
	claims = {
		"custom:tenant_id": "synthetic-tenant",
		"iss": "https://issuer.example",
		"jti": "synthetic-token-id",
		"origin_jti": "synthetic-session-id",
		"exp": 4_000_000_000,
	}

	with pytest.raises(ValueError, match="timezone-aware"):
		writer.revoke(
			claims,
			reason_code="account_disabled",
			session_expires_at=datetime(2099, 1, 1),
		)


def test_origin_jti_expiry_cannot_precede_access_token_expiry():
	writer = _writer()
	claims = {
		"custom:tenant_id": "synthetic-tenant",
		"iss": "https://issuer.example",
		"jti": "synthetic-token-id",
		"origin_jti": "synthetic-session-id",
		"exp": 4_000_000_000,
	}

	with pytest.raises(ValueError, match="cannot precede"):
		writer.revoke(
			claims,
			reason_code="account_disabled",
			session_expires_at=datetime(2090, 1, 1, tzinfo=timezone.utc),
		)


@pytest.mark.parametrize(
	"failure_type",
	(psycopg.OperationalError, PoolTimeout, TimeoutError),
)
def test_checker_fails_closed_when_postgres_is_unavailable(monkeypatch, failure_type):
	database = PostgresDatabase(
		UnusedCredentialProvider(), environment="testing",
	)

	def unavailable_pool(tenant_id: str) -> NoReturn:
		if tenant_id != "synthetic-tenant":
			raise AssertionError("Unexpected tenant lookup")
		raise failure_type("synthetic database outage")
	monkeypatch.setattr(database, "_pool_for_tenant", unavailable_pool)
	checker = PostgresTokenRevocationChecker(database)

	with pytest.raises(TokenRevocationUnavailable) as failure:
		checker({
			"custom:tenant_id": "synthetic-tenant",
			"iss": "https://issuer.example",
			"jti": "synthetic-token-id",
		})

	assert isinstance(failure.value.__cause__, failure_type)
	assert not isinstance(failure.value, PermissionError)
