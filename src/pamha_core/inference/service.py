from __future__ import annotations

import hashlib
import hmac
import importlib
import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..auth.cognito import (
	CognitoAuthenticator,
	TokenRevocationChecker,
	load_shared_token_revocation_checker,
)
from ..rate_limit import TenantRateLimiter
from .api import create_inference_wsgi_app
from .engine import GenerationEngine
from .loader import ModelLoader
from .manager import ModelManager, ModelReleaseVerifier
from .observability import (
	CloudWatchEMFExporter,
	HealthChecker,
	InferenceMetricsExporter,
	MetricsRegistry,
	configure_structured_logging,
)
from .registry import ModelRegistry
from .security import Principal, RequestGuard, TenantManager

MODEL_RELEASE_VERIFIER_FACTORY_ENV = "PAMHA_MODEL_RELEASE_VERIFIER_FACTORY"
METRICS_EXPORTER_ENV = "PAMHA_METRICS_EXPORTER"
_FACTORY_PATH = re.compile(
	r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:"
	r"[A-Za-z_][A-Za-z0-9_]*$"
)


def create_app(
	*,
	revocation_checker: TokenRevocationChecker | None = None,
	release_verifier: ModelReleaseVerifier | None = None,
	rate_limiter: TenantRateLimiter | None = None,
	metrics_exporter: InferenceMetricsExporter | None = None,
) -> Callable[..., list[bytes]]:
	"""Build a WSGI service; model serving fails closed without release verification."""
	registry_root = Path(os.environ["PAMHA_REGISTRY_ROOT"])
	environment = os.environ.get("PAMHA_ENVIRONMENT")
	if environment not in {"development", "testing", "staging", "production"}:
		raise RuntimeError("PAMHA_ENVIRONMENT must explicitly identify the deployment environment")
	auth_mode = os.environ.get("PAMHA_AUTH_MODE", "static")
	if auth_mode == "static":
		if environment not in {"development", "testing"}:
			raise RuntimeError(
				"Static API-key authentication is only available in development or testing")
		credentials_file = Path(os.environ["PAMHA_TENANT_CREDENTIALS_FILE"])
		tenant_manager, authenticate = _load_tenants(credentials_file, environment=environment)
	elif auth_mode == "cognito":
		if environment == "production" and revocation_checker is None:
			revocation_checker = load_shared_token_revocation_checker()
		authenticator = CognitoAuthenticator.from_environment(
			revocation_checker=revocation_checker)
		policy_file = Path(os.environ["PAMHA_TENANT_POLICY_FILE"])
		tenant_manager, authenticate = _load_cognito_tenant_policies(policy_file, authenticator)
	else:
		raise RuntimeError("PAMHA_AUTH_MODE must be 'static' or 'cognito'")
	if release_verifier is None:
		release_verifier = load_model_release_verifier()
	if metrics_exporter is None:
		metrics_exporter = load_inference_metrics_exporter()
	device = os.environ.get("PAMHA_DEVICE", "cpu")
	precision = os.environ.get("PAMHA_PRECISION", "fp32")
	configure_structured_logging()

	registry = ModelRegistry(registry_root)
	manager = ModelManager(registry, ModelLoader(registry), release_verifier)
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
		authenticate,
		RequestGuard(tenant_manager),
		health=health,
		metrics=MetricsRegistry(),
		metrics_exporter=metrics_exporter,
		rate_limiter=rate_limiter,
	)


def load_inference_metrics_exporter(
	exporter_name: str | None = None,
) -> InferenceMetricsExporter | None:
	configured_value = (
		exporter_name
		if exporter_name is not None
		else os.environ.get(METRICS_EXPORTER_ENV, "none")
	)
	if not isinstance(configured_value, str):
		raise TypeError(f"{METRICS_EXPORTER_ENV} must be a string")
	configured_name = configured_value.strip().casefold()
	if configured_name == "none":
		return None
	if configured_name == "cloudwatch_emf":
		return CloudWatchEMFExporter()
	raise RuntimeError(
		f"{METRICS_EXPORTER_ENV} must be 'none' or 'cloudwatch_emf'",
	)


def load_model_release_verifier(
	factory_path: str | None = None,
) -> ModelReleaseVerifier:
	"""Load the deployment-owned model release verifier from trusted configuration."""
	configured_path = (
		factory_path
		if factory_path is not None
		else os.environ.get(MODEL_RELEASE_VERIFIER_FACTORY_ENV, "")
	)
	if not isinstance(configured_path, str) or not _FACTORY_PATH.fullmatch(configured_path):
		raise RuntimeError(
			f"{MODEL_RELEASE_VERIFIER_FACTORY_ENV} must use the trusted module:factory form"
		)
	module_name, factory_name = configured_path.split(":", 1)
	try:
		module = importlib.import_module(module_name)
	except ImportError as exc:
		raise RuntimeError("Unable to import the configured model release verifier provider") from exc
	factory = getattr(module, factory_name, None)
	if not callable(factory):
		raise TypeError("Configured model release verifier factory is not callable")
	verifier = factory()
	if not callable(getattr(verifier, "verify_release", None)):
		raise TypeError("Model release verifier factory must return a verifier")
	return verifier


def _load_cognito_tenant_policies(
	path: Path, authenticator: CognitoAuthenticator,
) -> tuple[TenantManager, Callable[[str], Principal]]:
	try:
		payload = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise RuntimeError("Could not load Cognito tenant authorization policies") from exc
	if not isinstance(payload, dict) or set(payload) != {"version", "tenants"}:
		raise ValueError("Tenant authorization policies must contain version and tenants")
	if payload["version"] != "v1" or not isinstance(payload["tenants"], list) or not payload["tenants"]:
		raise ValueError("Tenant authorization policies must use v1 and contain tenants")

	manager = TenantManager()
	for item in payload["tenants"]:
		if not isinstance(item, dict) or set(item) != {
			"tenant_id", "name", "model_access", "role_permissions",
		}:
			raise ValueError("Each tenant policy must contain tenant_id, name, model_access, and role_permissions")
		tenant_id = item["tenant_id"]
		name = item["name"]
		model_access = item["model_access"]
		role_permissions = item["role_permissions"]
		if (
			not isinstance(tenant_id, str) or not tenant_id.strip()
			or not isinstance(name, str) or not name.strip()
			or not isinstance(model_access, list)
			or any(not isinstance(value, str) or not value.strip() for value in model_access)
			or not isinstance(role_permissions, dict) or not role_permissions
			or any(
				not isinstance(role, str) or not role.strip()
				or not isinstance(grants, list)
				or any(not isinstance(grant, str) or not grant.strip() for grant in grants)
				for role, grants in role_permissions.items()
			)
		):
			raise ValueError("Tenant authorization policy contains invalid values")
		permissions = set().union(*(set(grants) for grants in role_permissions.values()))
		if not permissions:
			raise ValueError("Tenant roles must grant at least one API permission")
		manager.register_tenant(
			tenant_id,
			name=name,
			permissions=permissions,
			model_access=model_access,
			role_permissions=role_permissions,
		)

	def authenticate(access_token: str) -> Principal:
		identity = authenticator.authenticate(access_token)
		tenant = manager.tenants.get(identity.tenant_id)
		if tenant is None or tenant.status != "active":
			raise PermissionError("Token tenant is not active")
		roles = identity.roles.intersection(tenant.role_permissions)
		if not roles:
			raise PermissionError("Token contains no tenant-authorized role")
		role_permissions = set().union(*(
			tenant.role_permissions[role] for role in roles
		))
		effective_permissions = identity.scopes.intersection(role_permissions)
		return Principal(
			tenant_id=identity.tenant_id,
			subject=identity.subject,
			roles=tuple(sorted(roles)),
			permissions=tuple(sorted(effective_permissions)),
			scopes=tuple(sorted(effective_permissions)),
			mfa_verified=identity.mfa_verified,
		)

	return manager, authenticate


def _load_tenants(
	path: Path, *, environment: str,
) -> tuple[TenantManager, Callable[[str], Principal]]:
	if environment not in {"development", "testing", "staging", "production"}:
		raise ValueError("Unsupported deployment environment")
	try:
		payload = json.loads(path.read_text(encoding="utf-8"))
	except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
		raise RuntimeError("Could not load tenant credential configuration") from exc
	if not isinstance(payload, list) or not payload:
		raise ValueError("Tenant credential configuration must be a non-empty JSON array")

	manager = TenantManager()
	credentials: list[tuple[str, Principal, datetime]] = []
	digests: set[str] = set()
	tenant_ids: set[str] = set()
	for item in payload:
		if not isinstance(item, dict) or set(item) != {
			"tenant_id", "name", "api_key", "permissions", "model_access",
			"roles", "environment", "expires_at",
		}:
			raise ValueError("Each tenant entry must contain the configured credential fields")
		tenant_id = item["tenant_id"]
		name = item["name"]
		api_key = item["api_key"]
		permissions = item["permissions"]
		model_access = item["model_access"]
		roles = item["roles"]
		configured_environment = item["environment"]
		expires_at_value = item["expires_at"]
		if (
			not isinstance(tenant_id, str) or not tenant_id
			or not isinstance(name, str) or not name
			or not isinstance(api_key, str) or len(api_key) < 32
			or not isinstance(permissions, list) or not permissions
			or any(not isinstance(value, str) for value in permissions)
			or not isinstance(model_access, list)
			or any(not isinstance(value, str) for value in model_access)
			or not isinstance(roles, list) or len(roles) != 1
			or any(not isinstance(value, str) or not value.strip() for value in roles)
			or configured_environment != environment
			or not isinstance(expires_at_value, str)
		):
			raise ValueError("Tenant credential entry contains invalid values or environment mismatch")
		try:
			expires_at = datetime.fromisoformat(expires_at_value.replace("Z", "+00:00"))
		except ValueError as exc:
			raise ValueError("Credential expires_at must be an ISO timezone-aware datetime") from exc
		now = datetime.now(timezone.utc)
		if expires_at.tzinfo is None or expires_at.utcoffset() is None:
			raise ValueError("Credential expires_at must be timezone-aware")
		if not now < expires_at.astimezone(timezone.utc) <= now + timedelta(days=90):
			raise ValueError("Credential expiry must be in the future and within 90 days")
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
			role_permissions={roles[0]: permissions},
		)
		credentials.append((digest, Principal(
			tenant_id=tenant_id,
			subject="configured-api-key",
			roles=(roles[0],),
			permissions=tuple(permissions),
		), expires_at.astimezone(timezone.utc)))

	def authenticate(raw_key: str) -> Principal:
		if not isinstance(raw_key, str) or not raw_key:
			raise PermissionError("Invalid API key")
		digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
		match: tuple[Principal, datetime] | None = None
		for configured_digest, principal, expires_at in credentials:
			if hmac.compare_digest(digest, configured_digest):
				match = (principal, expires_at)
		if match is None:
			raise PermissionError("Invalid API key")
		principal, expires_at = match
		if datetime.now(timezone.utc) >= expires_at:
			raise PermissionError("API key is expired")
		return principal

	return manager, authenticate


__all__ = ["create_app"]
