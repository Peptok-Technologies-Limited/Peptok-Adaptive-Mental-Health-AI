from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from ..api import Authenticator
from ..idempotency import IdempotencyStore
from ..platform_api import WSGIApplication, create_platform_wsgi_app
from ..platform_runtime import PlatformSettings
from ..rate_limit import TenantRateLimiter, configure_tenant_rate_limiter
from ..security_audit import SecurityAuditSink
from .api import EngineOperation, create_engine_wsgi_app
from .orchestration import IntelligenceRequestOrchestrator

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
	max_request_bytes: int | None = None,
	rate_limiter: TenantRateLimiter | None = None,
	idempotency_store: IdempotencyStore | None = None,
	orchestrator: IntelligenceRequestOrchestrator | None = None,
	audit_sink: SecurityAuditSink | None = None,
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
		idempotency_store=idempotency_store,
		orchestrator=orchestrator,
		audit_sink=audit_sink,
	)


_REQUIRED_PLATFORM_SERVICES = frozenset({
	"commercial", "inference", "engines", "insights", "employer_insights", "knowledge",
	"memory", "recommendations", "scores",
})
_PLATFORM_SERVICE_IDS = frozenset({
	"assessments", "commercial", "engines", "inference", "insights", "employer_insights", "knowledge",
	"memory", "recommendations", "scores", "verification",
})
_REQUIRED_MOUNTED_SERVICES = _REQUIRED_PLATFORM_SERVICES - {"engines"}


class PlatformServiceApplicationFactory(Protocol):
	def __call__(
		self,
		*,
		rate_limiter: TenantRateLimiter,
	) -> WSGIApplication: ...


def create_pamha_platform_wsgi_app(
	engines: Mapping[str, EngineOperationsProvider],
	applications: Mapping[str, WSGIApplication],
	authenticate: Authenticator,
	*,
	application_factories: (
		Mapping[str, PlatformServiceApplicationFactory] | None
	) = None,
	max_request_bytes: int | None = None,
	settings: PlatformSettings | None = None,
	readiness_checks: Mapping[str, Callable[[], bool]] | None = None,
	metrics_authorizer: Callable[[dict[str, Any]], bool] | None = None,
	idempotency_store: IdempotencyStore | None = None,
	orchestrator: IntelligenceRequestOrchestrator | None = None,
	audit_sink: SecurityAuditSink | None = None,
	rate_limiter: TenantRateLimiter | None = None,
) -> WSGIApplication:
	"""Construct the governed engine and platform gateway in one fail-fast boundary."""
	if not isinstance(applications, Mapping):
		raise TypeError(
			"applications must map platform service IDs to WSGI applications",
		)
	if set(applications) - _PLATFORM_SERVICE_IDS:
		raise ValueError("applications contains an unsupported service ID")
	if any(not callable(application) for application in applications.values()):
		raise TypeError("each mounted application must be a WSGI application")
	if application_factories is None:
		factories: Mapping[str, PlatformServiceApplicationFactory] = {}
	elif not isinstance(application_factories, Mapping):
		raise TypeError("application_factories must map service IDs to app factories")
	else:
		factories = application_factories
	if set(factories) - (_PLATFORM_SERVICE_IDS - {"engines"}):
		raise ValueError("application_factories contains an unsupported service ID")
	if "engines" in factories:
		raise ValueError(
			"The engines application is constructed by this platform factory",
		)
	if any(not callable(factory) for factory in factories.values()):
		raise TypeError("each application factory must be callable")
	if set(applications) & set(factories):
		raise ValueError("a mounted service cannot have both an app and an app factory")
	missing_services = _REQUIRED_MOUNTED_SERVICES.difference(applications, factories)
	environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip()
	if environment in {"staging", "production"}:
		if applications:
			raise RuntimeError(
				"Staging and production mounted services must be built with "
				"application_factories and the shared tenant rate limiter",
			)
		missing_factories = _REQUIRED_MOUNTED_SERVICES.difference(factories)
		if missing_factories:
			raise RuntimeError(
				"Staging and production require shared-limiter factories for: "
				+ ", ".join(sorted(missing_factories))
			)
	if missing_services:
		raise ValueError(
			"Production platform services are missing: "
			+ ", ".join(sorted(missing_services))
		)
	if settings is not None and not isinstance(settings, PlatformSettings):
		raise TypeError("settings must be a PlatformSettings value")
	platform_settings = (
		PlatformSettings.from_environment() if settings is None else settings
	)
	shared_rate_limiter = configure_tenant_rate_limiter(rate_limiter)
	effective_max_request_bytes = (
		platform_settings.max_request_bytes
		if max_request_bytes is None
		else max_request_bytes
	)
	engine_app = create_intelligence_wsgi_app(
		engines,
		authenticate,
		max_request_bytes=effective_max_request_bytes,
		rate_limiter=shared_rate_limiter,
		idempotency_store=idempotency_store,
		orchestrator=orchestrator,
		audit_sink=audit_sink,
	)
	apps = dict(applications)
	for service_id, factory in factories.items():
		application = factory(rate_limiter=shared_rate_limiter)
		if not callable(application):
			raise TypeError(
				f"Application factory for {service_id} must return a WSGI application",
			)
		apps[service_id] = application
	apps["engines"] = engine_app
	return create_platform_wsgi_app(
		apps,
		settings=platform_settings,
		required_services=_REQUIRED_PLATFORM_SERVICES,
		readiness_checks=readiness_checks,
		metrics_authorizer=metrics_authorizer,
	)


__all__ = [
	"ENGINE_IDS",
	"EngineOperationsProvider",
	"PlatformServiceApplicationFactory",
	"create_intelligence_wsgi_app",
	"create_pamha_platform_wsgi_app",
]
