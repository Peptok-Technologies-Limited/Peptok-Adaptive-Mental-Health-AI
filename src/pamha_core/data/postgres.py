from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any, Callable, Generator, Protocol

from psycopg import Connection
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class TenantDatabaseCredentialProvider(Protocol):
	def dsn_for_tenant(self, tenant_id: str) -> str: ...


class SecretsManagerClient(Protocol):
	def get_secret_value(self, *, SecretId: str) -> dict[str, Any]: ...


class AwsSecretsManagerTenantCredentialProvider:
	"""Resolve tenant-bound RDS credentials from Secrets Manager without logging values."""

	def __init__(
		self,
		secrets_client: SecretsManagerClient,
		secret_id_for_tenant: Callable[[str], str],
		*,
		ca_bundle: str | Path,
		allowed_host_suffixes: tuple[str, ...] = (
			".rds.amazonaws.com", ".rds.amazonaws.com.cn",
		),
	):
		if not callable(getattr(secrets_client, "get_secret_value", None)):
			raise TypeError("secrets_client must implement get_secret_value")
		if not callable(secret_id_for_tenant):
			raise TypeError("secret_id_for_tenant must be callable")
		self.secrets_client = secrets_client
		self.secret_id_for_tenant = secret_id_for_tenant
		self.ca_bundle = Path(ca_bundle)
		self.allowed_host_suffixes = tuple(
			suffix.casefold() for suffix in allowed_host_suffixes
			if isinstance(suffix, str) and suffix.startswith(".")
		)
		if not self.allowed_host_suffixes:
			raise ValueError("At least one dot-prefixed RDS host suffix is required")
		if not self.ca_bundle.is_file():
			raise ValueError("A readable RDS CA bundle is required")

	def dsn_for_tenant(self, tenant_id: str) -> str:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		secret_id = self.secret_id_for_tenant(tenant_id)
		if not isinstance(secret_id, str) or not secret_id.strip():
			raise ValueError("The tenant credential resolver returned an invalid secret identifier")
		response = self.secrets_client.get_secret_value(SecretId=secret_id)
		secret_string = response.get("SecretString")
		if not isinstance(secret_string, str) or not secret_string:
			raise ValueError("Tenant database secret must contain a JSON SecretString")
		try:
			payload = json.loads(secret_string)
		except json.JSONDecodeError as exc:
			raise ValueError("Tenant database secret is not valid JSON") from exc
		if not isinstance(payload, dict):
			raise ValueError("Tenant database secret must be a JSON object")
		required = {"tenant_id", "host", "dbname", "username", "password"}
		if not required.issubset(payload):
			raise ValueError("Tenant database secret is missing required fields")
		if payload["tenant_id"] != tenant_id:
			raise PermissionError("Tenant database secret is not bound to the requested tenant")
		host = payload["host"]
		if not isinstance(host, str) or not host.casefold().endswith(self.allowed_host_suffixes):
			raise ValueError("Tenant database secret host is not an allowed RDS endpoint")
		if any(not isinstance(payload[key], str) or not payload[key] for key in ("dbname", "username", "password")):
			raise ValueError("Tenant database secret contains invalid credentials")
		port = payload.get("port", 5432)
		if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
			raise ValueError("Tenant database secret port must be between 1 and 65535")
		return make_conninfo(
			host=host,
			port=port,
			dbname=payload["dbname"],
			user=payload["username"],
			password=payload["password"],
			sslmode="verify-full",
			sslrootcert=str(self.ca_bundle),
			connect_timeout=10,
		)


class PostgresDatabase:
	"""Tenant-role PostgreSQL connections with certificate-verified TLS and pooling."""

	def __init__(
		self,
		credential_provider: TenantDatabaseCredentialProvider,
		*,
		environment: str | None = None,
		max_pool_size: int = 10,
	):
		if not callable(getattr(credential_provider, "dsn_for_tenant", None)):
			raise TypeError("credential_provider must implement dsn_for_tenant")
		if not isinstance(max_pool_size, int) or isinstance(max_pool_size, bool) or max_pool_size < 1:
			raise ValueError("max_pool_size must be a positive integer")
		self.credential_provider = credential_provider
		self.environment = environment or os.environ.get("PAMHA_ENVIRONMENT", "").strip()
		if self.environment not in {"development", "testing", "staging", "production"}:
			raise RuntimeError("PAMHA_ENVIRONMENT must explicitly identify the database environment")
		self.max_pool_size = max_pool_size
		self._pools: dict[str, ConnectionPool[Connection]] = {}
		self._pool_lock = RLock()

	@contextmanager
	def connection_for_tenant(self, tenant_id: str) -> Generator[Connection, None, None]:
		if not isinstance(tenant_id, str) or not tenant_id.strip():
			raise ValueError("tenant_id must be a non-empty string")
		pool = self._pool_for_tenant(tenant_id)
		with pool.connection() as connection:
			row = connection.execute("SELECT pamha.current_tenant_id()").fetchone()
			if row is None or row["current_tenant_id"] != tenant_id:
				raise PermissionError("Database login role is not bound to the requested tenant")
			yield connection

	def invalidate_tenant(self, tenant_id: str) -> None:
		"""Close a tenant pool after its database credential is rotated or revoked."""
		with self._pool_lock:
			pool = self._pools.pop(tenant_id, None)
		if pool is not None:
			pool.close()

	def close(self) -> None:
		with self._pool_lock:
			pools = tuple(self._pools.values())
			self._pools.clear()
		for pool in pools:
			pool.close()

	def _pool_for_tenant(self, tenant_id: str) -> ConnectionPool[Connection]:
		with self._pool_lock:
			pool = self._pools.get(tenant_id)
			if pool is not None:
				return pool
			dsn = self.credential_provider.dsn_for_tenant(tenant_id)
			self.validate_dsn(dsn, environment=self.environment)
			pool = ConnectionPool(
				conninfo=dsn,
				min_size=1,
				max_size=self.max_pool_size,
				timeout=10,
				kwargs={"row_factory": dict_row, "connect_timeout": 10},
				open=False,
			)
			pool.open(wait=False)
			self._pools[tenant_id] = pool
			return pool

	@staticmethod
	def validate_dsn(dsn: str, *, environment: str) -> dict[str, str]:
		if not isinstance(dsn, str) or not dsn.strip():
			raise ValueError("A PostgreSQL DSN is required")
		try:
			parameters = conninfo_to_dict(dsn)
		except Exception as exc:
			raise ValueError("PostgreSQL DSN is invalid") from exc
		if not parameters.get("host") or not parameters.get("dbname") or not parameters.get("user"):
			raise ValueError("PostgreSQL DSN must define host, dbname, and user")
		sslmode = parameters.get("sslmode", "")
		if environment in {"staging", "production"}:
			if sslmode != "verify-full":
				raise ValueError("Staging and production database connections require sslmode=verify-full")
			ca_bundle = parameters.get("sslrootcert", "")
			if not ca_bundle or not Path(ca_bundle).is_file():
				raise ValueError("Staging and production database connections require a readable sslrootcert")
		elif sslmode != "verify-full":
			host = parameters["host"].strip("[]").casefold()
			if sslmode != "disable" or host not in {"localhost", "127.0.0.1", "::1"}:
				raise ValueError("Non-TLS database connections are allowed only to loopback in non-production")
		return parameters
