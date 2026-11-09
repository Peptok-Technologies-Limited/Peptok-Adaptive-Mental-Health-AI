from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Callable

from .api import create_inference_wsgi_app
from .engine import GenerationEngine
from .loader import ModelLoader
from .manager import ModelManager
from .observability import HealthChecker, MetricsRegistry, configure_structured_logging
from .registry import ModelRegistry
from .security import Principal, RequestGuard, TenantManager


def create_app() -> Callable[..., list[bytes]]:
	"""Build a single-process WSGI service from mounted local configuration and assets."""
	registry_root = Path(os.environ["PAMHA_REGISTRY_ROOT"])
	credentials_file = Path(os.environ["PAMHA_TENANT_CREDENTIALS_FILE"])
	device = os.environ.get("PAMHA_DEVICE", "cpu")
	precision = os.environ.get("PAMHA_PRECISION", "fp32")
	configure_structured_logging()

	tenant_manager, credentials = _load_tenants(credentials_file)
	registry = ModelRegistry(registry_root)
	manager = ModelManager(registry, ModelLoader(registry))
	active_models = {
		record["model_id"]
		for record in registry.list_models()
		if record["deployment_status"] == "active"
	}
	required_models = {
		item.strip()
		for item in os.environ.get("PAMHA_REQUIRED_MODELS", "").split(",")
		if item.strip()
	} or active_models
	if not required_models:
		raise RuntimeError("No active required inference model is registered")

	health = HealthChecker()
	health.add_dependency("registry", lambda: bool(registry.list_models()))
	for model_id in sorted(required_models):
		version = registry.active_version(model_id)
		if version is None:
			raise RuntimeError(f"Required model has no active version: {model_id}")
		manager.active(model_id, device=device, precision=precision)
		health.set_model_status(f"{model_id}@{version}", "active", required=True)

	engine = GenerationEngine(manager, device=device, precision=precision)
	return create_inference_wsgi_app(
		engine,
		manager,
		credentials,
		RequestGuard(tenant_manager),
		health=health,
		metrics=MetricsRegistry(),
	)


def _load_tenants(path: Path) -> tuple[TenantManager, Callable[[str], Principal]]:
	try:
		payload = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise RuntimeError("Could not load tenant credential configuration") from exc
	if not isinstance(payload, list) or not payload:
		raise ValueError("Tenant credential configuration must be a non-empty JSON array")

	manager = TenantManager()
	credentials: list[tuple[str, Principal]] = []
	digests: set[str] = set()
	tenant_ids: set[str] = set()
	for item in payload:
		if not isinstance(item, dict) or set(item) != {
			"tenant_id", "name", "api_key", "permissions", "model_access",
		}:
			raise ValueError("Each tenant entry must contain the configured credential fields")
		tenant_id = item["tenant_id"]
		name = item["name"]
		api_key = item["api_key"]
		permissions = item["permissions"]
		model_access = item["model_access"]
		if (
			not isinstance(tenant_id, str) or not tenant_id
			or not isinstance(name, str) or not name
			or not isinstance(api_key, str) or len(api_key) < 32
			or not isinstance(permissions, list)
			or any(not isinstance(value, str) for value in permissions)
			or not isinstance(model_access, list)
			or any(not isinstance(value, str) for value in model_access)
		):
			raise ValueError("Tenant credential entry contains invalid values")
		digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
		if tenant_id in tenant_ids:
			raise ValueError("Tenant IDs must be unique in credential configuration")
		if digest in digests:
			raise ValueError("Tenant API keys must be unique")
		tenant_ids.add(tenant_id)
		digests.add(digest)
		manager.register_tenant(
			tenant_id,
			name=name,
			permissions=permissions,
			model_access=model_access,
		)
		credentials.append((digest, Principal(
			tenant_id=tenant_id,
			subject="configured-api-key",
			permissions=tuple(permissions),
		)))

	def authenticate(raw_key: str) -> Principal:
		digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
		match: Principal | None = None
		for configured_digest, principal in credentials:
			if hmac.compare_digest(digest, configured_digest):
				match = principal
		if match is None:
			raise PermissionError("Invalid API key")
		return match

	return manager, authenticate


__all__ = ["create_app"]
