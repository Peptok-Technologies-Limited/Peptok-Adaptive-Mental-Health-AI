from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from ..api import Authenticator
from ..platform_api import WSGIApplication
from ..platform_api import create_platform_wsgi_app
from ..rate_limit import TenantRateLimiter
from .api import EngineOperation, create_engine_wsgi_app

ENGINE_IDS = (
	"mental_health_knowledge",
	"mental_health_reasoning",
	"emotional_intelligence",
	"assessment",
	"longitudinal_intelligence",
	"recommendation",
	"risk_intelligence",
	"clinical_intelligence",
	"social_support",
	"enterprise_intelligence",
)


class EngineOperationsProvider(Protocol):
	def operations(self) -> tuple[EngineOperation, ...]: ...


def create_intelligence_wsgi_app(
	engines: Mapping[str, EngineOperationsProvider],
	authenticate: Authenticator,
	*,
	max_request_bytes: int = 1_048_576,
	rate_limiter: TenantRateLimiter | None = None,
) -> WSGIApplication:
	"""Compose exactly ten configured service boundaries into one authenticated API."""
	if not isinstance(engines, Mapping):
		raise TypeError("engines must map stable engine IDs to configured services")
	configured = set(engines)
	expected = set(ENGINE_IDS)
	if configured != expected:
		raise ValueError(
			"Engine configuration must include exactly the ten registered systems; "
			f"missing={sorted(expected - configured)}, unexpected={sorted(configured - expected)}"
		)
	operations: list[EngineOperation] = []
	for engine_id in ENGINE_IDS:
		engine = engines[engine_id]
		operation_factory = getattr(engine, "operations", None)
		if not callable(operation_factory):
			raise TypeError(f"{engine_id} must implement operations()")
		engine_operations = operation_factory()
		if not isinstance(engine_operations, tuple) or not engine_operations:
			raise ValueError(f"{engine_id} must expose at least one API operation")
		if any(
			not isinstance(operation, EngineOperation) or operation.engine_id != engine_id
			for operation in engine_operations
		):
			raise ValueError(f"{engine_id} returned an invalid or misowned API operation")
		operations.extend(engine_operations)
	return create_engine_wsgi_app(
		operations,
		authenticate,
		max_request_bytes=max_request_bytes,
		rate_limiter=rate_limiter,
	)


_REQUIRED_PLATFORM_SERVICES = frozenset({
	"inference", "engines", "knowledge", "recommendations",
})


def create_pamha_platform_wsgi_app(
	engines: Mapping[str, EngineOperationsProvider],
	applications: Mapping[str, WSGIApplication],
	authenticate: Authenticator,
	*,
	max_request_bytes: int = 1_048_576,
) -> WSGIApplication:
	"""Construct the governed engine and platform gateway in one fail-fast boundary."""
	if not isinstance(applications, Mapping):
		raise TypeError("applications must map platform service IDs to WSGI applications")
	missing_services = _REQUIRED_PLATFORM_SERVICES.difference(applications)
	if missing_services:
		raise ValueError(
			"Production platform services are missing: "
			+ ", ".join(sorted(missing_services))
		)
	engine_app = create_intelligence_wsgi_app(
		engines,
		authenticate,
		max_request_bytes=max_request_bytes,
	)
	apps = dict(applications)
	apps["engines"] = engine_app
	return create_platform_wsgi_app(apps)


__all__ = [
	"ENGINE_IDS",
	"EngineOperationsProvider",
	"create_intelligence_wsgi_app",
	"create_pamha_platform_wsgi_app",
]
