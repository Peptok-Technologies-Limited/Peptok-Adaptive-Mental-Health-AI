from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg_pool import PoolTimeout

from ..data.postgres import PostgresDatabase

_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


class TokenRevocationUnavailable(PermissionError):
	"""Raised when shared revocation state cannot be checked reliably."""


def _claim_string(claims: Mapping[str, Any], name: str) -> str:
	value = claims.get(name)
	if not isinstance(value, str) or not value.strip():
		raise PermissionError(f"Token contains an invalid {name} claim")
	return value


def _token_identifier_hash(identifier_type: str, identifier: str) -> str:
	value = f"{identifier_type}\0{identifier}".encode("utf-8")
	return hashlib.sha256(value).hexdigest()


def _set_statement_timeout(connection: Any, timeout_ms: int) -> None:
	connection.execute(
		"SELECT set_config('statement_timeout', %s, true)",
		(f"{timeout_ms}ms",),
	)


def _validate_statement_timeout(timeout_ms: int) -> None:
	if (
		not isinstance(timeout_ms, int)
		or isinstance(timeout_ms, bool)
		or not 1 <= timeout_ms <= 30_000
	):
		raise ValueError("statement_timeout_ms must be between 1 and 30000")


class PostgresTokenRevocationChecker:
	"""Check tenant-scoped revocations on each request without caching positive results."""

	def __init__(
		self,
		database: PostgresDatabase,
		*,
		tenant_claim: str = "custom:tenant_id",
		statement_timeout_ms: int = 2_000,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must provide tenant-bound PostgreSQL connections")
		if not isinstance(tenant_claim, str) or not tenant_claim.strip():
			raise ValueError("tenant_claim must be a non-empty claim name")
		_validate_statement_timeout(statement_timeout_ms)
		self.database = database
		self.tenant_claim = tenant_claim
		self.statement_timeout_ms = statement_timeout_ms

	def __call__(self, claims: Mapping[str, Any]) -> bool:
		if not isinstance(claims, Mapping):
			raise TypeError("claims must be a mapping")
		tenant_id = _claim_string(claims, self.tenant_claim)
		issuer = _claim_string(claims, "iss")
		token_id = _claim_string(claims, "jti")
		origin_token_id = claims.get("origin_jti")
		if origin_token_id is not None and (
			not isinstance(origin_token_id, str) or not origin_token_id.strip()
		):
			raise PermissionError("Token contains an invalid origin_jti claim")

		identifiers = [("jti", _token_identifier_hash("jti", token_id))]
		if origin_token_id is not None:
			identifiers.append((
				"origin_jti",
				_token_identifier_hash("origin_jti", origin_token_id),
			))
		identifier_types = [identifier_type for identifier_type, _ in identifiers]
		identifier_hashes = [identifier_hash for _, identifier_hash in identifiers]
		query = """
			SELECT EXISTS (
				SELECT 1
				FROM pamha.token_revocations AS revocation
				WHERE revocation.tenant_id = %s
					AND revocation.issuer = %s
					AND revocation.expires_at > clock_timestamp()
					AND EXISTS (
						SELECT 1
						FROM unnest(%s::text[], %s::text[])
							AS candidate(identifier_type, identifier_sha256)
						WHERE candidate.identifier_type = revocation.identifier_type
							AND candidate.identifier_sha256 = revocation.identifier_sha256
					)
			) AS revoked
		"""
		try:
			with self.database.connection_for_tenant(tenant_id) as connection:
				_set_statement_timeout(connection, self.statement_timeout_ms)
				row = connection.execute(
					query,
					(tenant_id, issuer, identifier_types, identifier_hashes),
				).fetchone()
		except (psycopg.Error, PoolTimeout, TimeoutError, OSError) as exc:
			raise TokenRevocationUnavailable(
				"Shared token revocation status could not be verified",
			) from exc
		if row is None or type(row.get("revoked")) is not bool:
			raise TokenRevocationUnavailable(
				"Shared token revocation provider returned an invalid response",
			)
		return row["revoked"]


class PostgresTokenRevocationWriter:
	"""Append tenant-scoped revocations using a dedicated writer database role."""

	def __init__(
		self,
		database: PostgresDatabase,
		*,
		tenant_claim: str = "custom:tenant_id",
		statement_timeout_ms: int = 2_000,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must provide tenant-bound PostgreSQL connections")
		if not isinstance(tenant_claim, str) or not tenant_claim.strip():
			raise ValueError("tenant_claim must be a non-empty claim name")
		_validate_statement_timeout(statement_timeout_ms)
		self.database = database
		self.tenant_claim = tenant_claim
		self.statement_timeout_ms = statement_timeout_ms

	def revoke(
		self,
		verified_claims: Mapping[str, Any],
		*,
		reason_code: str,
		session_expires_at: datetime | None = None,
	) -> int:
		if not isinstance(verified_claims, Mapping):
			raise TypeError("verified_claims must be a mapping")
		if not isinstance(reason_code, str) or not _REASON_CODE.fullmatch(reason_code):
			raise ValueError("reason_code must be a lowercase snake-case code")

		tenant_id = _claim_string(verified_claims, self.tenant_claim)
		issuer = _claim_string(verified_claims, "iss")
		token_id = _claim_string(verified_claims, "jti")
		expires_at_claim = verified_claims.get("exp")
		if (
			not isinstance(expires_at_claim, int)
			or isinstance(expires_at_claim, bool)
			or expires_at_claim <= 0
		):
			raise PermissionError("Token contains an invalid exp claim")
		try:
			token_expires_at = datetime.fromtimestamp(
				expires_at_claim, tz=timezone.utc,
			)
		except (OverflowError, OSError, ValueError) as exc:
			raise PermissionError("Token contains an invalid exp claim") from exc

		origin_token_id = verified_claims.get("origin_jti")
		if origin_token_id is not None and (
			not isinstance(origin_token_id, str) or not origin_token_id.strip()
		):
			raise PermissionError("Token contains an invalid origin_jti claim")
		if origin_token_id is not None:
			if not isinstance(session_expires_at, datetime):
				raise ValueError(
					"An explicit trusted session expiry is required for origin_jti revocation",
				)
			if (
				session_expires_at.tzinfo is None
				or session_expires_at.utcoffset() is None
			):
				raise ValueError("session_expires_at must be timezone-aware")
			if session_expires_at.astimezone(timezone.utc) < token_expires_at:
				raise ValueError(
					"session_expires_at cannot precede the access-token expiry",
				)
		elif session_expires_at is not None:
			raise ValueError("session_expires_at requires an origin_jti claim")

		entries = [(
			"jti",
			_token_identifier_hash("jti", token_id),
			token_expires_at,
		)]
		if origin_token_id is not None and session_expires_at is not None:
			entries.append((
				"origin_jti",
				_token_identifier_hash("origin_jti", origin_token_id),
				session_expires_at.astimezone(timezone.utc),
			))

		inserted = 0
		with self.database.connection_for_tenant(tenant_id) as connection:
			_set_statement_timeout(connection, self.statement_timeout_ms)
			for identifier_type, identifier_hash, expiry in entries:
				cursor = connection.execute(
					"""
					INSERT INTO pamha.token_revocations (
						revocation_id, tenant_id, issuer, identifier_type,
						identifier_sha256, revoked_at, expires_at, reason_code
					)
					SELECT %s, %s, %s, %s, %s, clock_timestamp(), %s, %s
					WHERE %s > clock_timestamp()
					ON CONFLICT (
						tenant_id, issuer, identifier_type, identifier_sha256, expires_at
					) DO NOTHING
					""",
					(
						uuid.uuid4(),
						tenant_id,
						issuer,
						identifier_type,
						identifier_hash,
						expiry,
						reason_code,
						expiry,
					),
				)
				inserted += cursor.rowcount
		return inserted


class PostgresTokenRevocationMaintenance:
	"""Remove expired records in bounded batches using a dedicated maintenance role."""

	def __init__(
		self,
		database: PostgresDatabase,
		*,
		statement_timeout_ms: int = 2_000,
	):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must provide tenant-bound PostgreSQL connections")
		_validate_statement_timeout(statement_timeout_ms)
		self.database = database
		self.statement_timeout_ms = statement_timeout_ms

	def purge_expired(self, tenant_id: str, *, batch_size: int = 500) -> int:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		if (
			not isinstance(batch_size, int)
			or isinstance(batch_size, bool)
			or not 1 <= batch_size <= 10_000
		):
			raise ValueError("batch_size must be between 1 and 10000")
		with self.database.connection_for_tenant(tenant_id) as connection:
			_set_statement_timeout(connection, self.statement_timeout_ms)
			cursor = connection.execute(
				"""
				WITH expired AS (
					SELECT revocation_id
					FROM pamha.token_revocations
					WHERE tenant_id = %s
						AND expires_at <= clock_timestamp()
					ORDER BY expires_at
					LIMIT %s
				)
				DELETE FROM pamha.token_revocations AS revocations
				USING expired
				WHERE revocations.revocation_id = expired.revocation_id
				""",
				(tenant_id, batch_size),
			)
			deleted = cursor.rowcount
		return deleted


__all__ = [
	"PostgresTokenRevocationChecker",
	"PostgresTokenRevocationMaintenance",
	"PostgresTokenRevocationWriter",
	"TokenRevocationUnavailable",
]
