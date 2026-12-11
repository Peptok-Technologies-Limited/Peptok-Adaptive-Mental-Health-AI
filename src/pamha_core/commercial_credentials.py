from __future__ import annotations

from typing import Protocol

from .commercial_store import PostgresCommercialStore
from .integration import TenantPrincipal


class CommercialTenantDirectory(Protocol):
	def tenant_id_for_api_key_prefix(self, prefix: str) -> str | None:
		"""Resolve a random non-secret API-key prefix through a trusted tenant directory."""


class CommercialAPIKeyAuthenticator:
	"""Resolve stored customer API keys through the operator's trusted tenant directory."""

	def __init__(
		self,
		store: PostgresCommercialStore,
		tenant_directory: CommercialTenantDirectory,
	):
		if not isinstance(store, PostgresCommercialStore):
			raise TypeError("store must be a PostgresCommercialStore")
		if not callable(getattr(tenant_directory, "tenant_id_for_api_key_prefix", None)):
			raise TypeError("tenant_directory must resolve API-key prefixes")
		self.store = store
		self.tenant_directory = tenant_directory

	def authenticate(self, key: str) -> TenantPrincipal:
		if not isinstance(key, str) or not key.startswith("pamha_"):
			raise PermissionError("Invalid PAMHA API key")
		tenant_id = self.tenant_directory.tenant_id_for_api_key_prefix(key[:14])
		if not isinstance(tenant_id, str) or not tenant_id:
			raise PermissionError("Invalid PAMHA API key")
		record = self.store.authenticate_api_key(tenant_id, key)
		if record is None:
			raise PermissionError("Invalid PAMHA API key")
		return TenantPrincipal(
			tenant_id=tenant_id,
			subject=f"commercial-api-key:{record['key_id']}",
			scopes=frozenset(record["scopes"]),
		)


__all__ = ["CommercialAPIKeyAuthenticator", "CommercialTenantDirectory"]
