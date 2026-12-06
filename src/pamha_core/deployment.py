from __future__ import annotations

import importlib
import json
import os
import re
import urllib.error
import urllib.request
from ipaddress import ip_address
from typing import Any, Protocol
from urllib.parse import urlparse

from .inference.observability import configure_structured_logging
from .platform_api import WSGIApplication
from .platform_runtime import PlatformSettings, configure_platform_logging
from .secrets import EnvironmentSecretProvider, SecretProvider

_FACTORY_PATH = re.compile(
	r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:"
	r"[A-Za-z_][A-Za-z0-9_]*$"
)


class PlatformApplicationFactory(Protocol):
	def __call__(
		self,
		*,
		settings: PlatformSettings,
		secrets: SecretProvider,
	) -> WSGIApplication:
		...


def create_application(
	factory_path: str | None = None,
	*,
	secrets: SecretProvider | None = None,
) -> WSGIApplication:
	"""Load a deployment-owned PAMHA factory without importing Peptok runtime code."""
	configured_path = factory_path or os.environ.get("PAMHA_DEPLOYMENT_FACTORY")
	if not isinstance(configured_path, str) or not _FACTORY_PATH.fullmatch(configured_path):
		raise ValueError(
			"PAMHA_DEPLOYMENT_FACTORY must use the trusted module:factory form"
		)
	configure_platform_logging()
	configure_structured_logging(logger_name="pamha.intelligence.api")
	configure_structured_logging(logger_name="pamha.intelligence.orchestration")
	secret_provider = _load_secret_provider() if secrets is None else secrets
	if not callable(getattr(secret_provider, "get_secret", None)):
		raise TypeError("secrets must implement get_secret(name)")
	factory = _load_factory(configured_path)
	application = factory(
		settings=PlatformSettings.from_environment(),
		secrets=secret_provider,
	)
	if not callable(application):
		raise TypeError("Deployment factory must return a WSGI application")
	return application


def _load_factory(path: str) -> PlatformApplicationFactory:
	module_name, attribute_name = path.split(":", 1)
	module = importlib.import_module(module_name)
	factory = getattr(module, attribute_name, None)
	if not callable(factory):
		raise TypeError("Configured deployment factory is not callable")
	return factory


def _load_secret_provider() -> SecretProvider:
	factory_path = os.environ.get("PAMHA_SECRET_PROVIDER_FACTORY")
	if not factory_path:
		return EnvironmentSecretProvider()
	if not _FACTORY_PATH.fullmatch(factory_path):
		raise ValueError(
			"PAMHA_SECRET_PROVIDER_FACTORY must use the trusted module:factory form"
		)
	module_name, attribute_name = factory_path.split(":", 1)
	module = importlib.import_module(module_name)
	factory: Any = getattr(module, attribute_name, None)
	if not callable(factory):
		raise TypeError("Configured secret provider factory is not callable")
	provider = factory()
	if not callable(getattr(provider, "get_secret", None)):
		raise TypeError("Secret provider must implement get_secret(name)")
	return provider


def verify_live_deployment(
	base_url: str,
	*,
	bearer_token: str | None = None,
	allow_insecure_http: bool = False,
	timeout_seconds: float = 5,
	generation_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
	"""Run bounded synthetic HTTP checks against a deployed PAMHA endpoint."""
	if not isinstance(base_url, str) or not base_url.strip():
		raise ValueError("base_url must be a non-empty URL")
	parsed = urlparse(base_url.strip().rstrip("/"))
	if parsed.scheme not in {"http", "https"} or not parsed.netloc:
		raise ValueError("base_url must be an HTTP or HTTPS URL")
	if parsed.username or parsed.password:
		raise ValueError("base_url must not contain embedded credentials")
	if parsed.scheme == "http":
		try:
			host = ip_address(parsed.hostname or "")
		except ValueError:
			host = None
		if not allow_insecure_http and (
			host is None or not host.is_loopback
		):
			raise ValueError("Plain HTTP is allowed only for loopback or an explicit opt-in")
	if bearer_token is not None and (
		not isinstance(bearer_token, str) or not bearer_token
	):
		raise ValueError("bearer_token must be a non-empty string")
	if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
		raise TypeError("timeout_seconds must be numeric")
	if timeout_seconds <= 0:
		raise ValueError("timeout_seconds must be positive")

	def request(
		path: str,
		*,
		method: str = "GET",
		token: str | None = None,
		payload: dict[str, Any] | None = None,
	) -> tuple[int, dict[str, Any] | list[Any] | str]:
		body = None
		headers = {"Accept": "application/json"}
		if token:
			headers["Authorization"] = f"Bearer {token}"
		if payload is not None:
			body = json.dumps(payload, allow_nan=False).encode("utf-8")
			headers["Content-Type"] = "application/json"
		http_request = urllib.request.Request(
			f"{base_url.strip().rstrip('/')}{path}",
			data=body,
			headers=headers,
			method=method,
		)
		try:
			with urllib.request.urlopen(http_request, timeout=float(timeout_seconds)) as response:
				status = response.status
				content_type = response.headers.get_content_type()
				raw = response.read()
		except urllib.error.HTTPError as exc:
			status = exc.code
			content_type = exc.headers.get_content_type() if exc.headers else "text/plain"
			raw = exc.read()
		except (urllib.error.URLError, TimeoutError, OSError) as exc:
			raise RuntimeError(f"Deployment endpoint unavailable: {type(exc).__name__}") from exc
		if content_type == "application/json":
			try:
				decoded = json.loads(raw)
			except json.JSONDecodeError as exc:
				raise RuntimeError(f"Deployment endpoint returned invalid JSON for {path}") from exc
			if not isinstance(decoded, (dict, list)):
				raise RuntimeError(f"Deployment endpoint returned an unsupported JSON shape for {path}")
			return status, decoded
		return status, raw.decode("utf-8", errors="replace")

	live_status, live_body = request("/health/live")
	ready_status, ready_body = request("/health/ready")
	openapi_status, openapi_body = request("/openapi.json")

	checks: dict[str, dict[str, Any]] = {
		"liveness": {"status": live_status, "passed": live_status == 200},
		"readiness": {"status": ready_status, "passed": ready_status == 200},
		"openapi": {"status": openapi_status, "passed": openapi_status == 200},
	}
	if isinstance(live_body, dict):
		checks["liveness"]["response_status"] = live_body.get("status")
	if isinstance(ready_body, dict):
		checks["readiness"]["response_status"] = ready_body.get("status")
	if isinstance(openapi_body, dict):
		checks["openapi"]["document_version"] = openapi_body.get("openapi")

	unauthorized_status, _ = request("/v1/generations", method="POST", payload={
		"model_id": "pamha-core",
		"model_version": "1.0.0",
		"prompt": "synthetic deployment verification",
		"options": {"max_new_tokens": 1, "greedy": True},
	})
	checks["authentication"] = {
		"status": unauthorized_status,
		"passed": unauthorized_status == 401,
	}

	generation_passed = None
	generation_status = None
	if bearer_token is not None:
		payload = generation_payload or {
			"model_id": "pamha-core",
			"model_version": "1.0.0",
			"prompt": "synthetic deployment verification",
			"options": {"max_new_tokens": 1, "greedy": True},
		}
		generation_status, generation_body = request(
			"/v1/generations",
			method="POST",
			token=bearer_token,
			payload=payload,
		)
		generation_passed = (
			generation_status == 200
			and isinstance(generation_body, dict)
			and generation_body.get("model_id") == payload["model_id"]
			and generation_body.get("model_version") == payload["model_version"]
		)
		checks["authenticated_generation"] = {
			"status": generation_status,
			"passed": generation_passed,
		}

	passed = all(check["passed"] for check in checks.values())
	return {
		"schema_version": 1,
		"target": parsed.hostname,
		"tls": parsed.scheme == "https",
		"authenticated_generation_tested": bearer_token is not None,
		"passed": passed,
		"checks": checks,
		"release_approved": False,
		"live_production_certified": False,
	}


__all__ = [
	"PlatformApplicationFactory",
	"create_application",
	"verify_live_deployment",
]
