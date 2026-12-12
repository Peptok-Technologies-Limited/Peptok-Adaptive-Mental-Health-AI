from __future__ import annotations

import importlib
import os
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .api import Authenticator
from .commercial_enforcement import (
	CommercialEnforcementMiddleware,
	CommercialRoutePolicy,
)
from .commercial_store import PostgresCommercialStore
from .data.migrate_postgres import postgres_migration_checksums
from .data.postgres import (
	PostgresDatabase,
	TenantDatabaseCredentialProvider,
)
from .data.rate_limit import PostgresTenantRateLimiter
from .employer_insights.commercial import EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES
from .idempotency import IdempotencyStore
from .intelligence.runtime import (
	ENGINE_IDS,
	EngineOperationsProvider,
	create_pamha_platform_wsgi_app,
)
from .knowledge.postgres_retrieval import PostgresKnowledgeVectorIndex
from .platform_api import StartResponse, WSGIApplication
from .platform_runtime import PlatformSettings
from .rate_limit import TenantRateLimiter
from .secrets import SecretProvider
from .security_audit import PostgresSecurityAuditSink

PRODUCTION_ADAPTERS_FACTORY_ENV = "PAMHA_PRODUCTION_ADAPTERS_FACTORY"
_FACTORY_PATH = re.compile(
	r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*:"
	r"[A-Za-z_][A-Za-z0-9_]*$",
)
_MOUNTED_SERVICE_IDS = frozenset({
	"commercial", "inference", "insights", "employer_insights", "knowledge", "memory",
	"recommendations", "scores",
})
_PLATFORM_SERVICE_IDS = _MOUNTED_SERVICE_IDS | {"engines"}
_ALLOWED_ENVIRONMENTS = frozenset({"testing", "staging", "production"})


class Closeable(Protocol):
	def close(self) -> None: ...


class ProductionIdempotencyStore(IdempotencyStore, Protocol):
	durable: bool
	shared: bool
	encrypted_at_rest: bool


@dataclass(frozen=True)
class ProductionRuntimeContext:
	"""Shared, PAMHA-owned dependencies passed to deployment service builders."""

	environment: str
	settings: PlatformSettings
	secrets: SecretProvider
	database: PostgresDatabase
	rate_limiter: PostgresTenantRateLimiter
	audit_sink: PostgresSecurityAuditSink
	knowledge_vector_index: PostgresKnowledgeVectorIndex
	commercial_store: PostgresCommercialStore


@dataclass(frozen=True)
class ProductionServiceProvider:
	"""A service builder and its required production data-protection contract."""

	build_application: Callable[[ProductionRuntimeContext], WSGIApplication]
	readiness_check: Callable[[], bool]
	tenant_isolated: bool
	durable: bool
	encrypted_at_rest: bool
	closeables: tuple[Closeable, ...] = ()
	uses_shared_knowledge_vector_index: bool = False


@dataclass(frozen=True)
class ProductionServices:
	"""Deployment-owned capability providers, consumed by the PAMHA composer."""

	authenticator: Authenticator
	engines: Mapping[str, EngineOperationsProvider]
	engine_readiness_check: Callable[[], bool]
	applications: Mapping[str, ProductionServiceProvider]
	idempotency_store: ProductionIdempotencyStore
	metrics_authorizer: Callable[[dict[str, Any]], bool]
	closeables: tuple[Closeable, ...] = ()
	engine_tenant_isolated: bool = True
	commercial_route_policies: tuple[CommercialRoutePolicy, ...] = ()
	tenant_pseudonym_secret_provider: Callable[[str], bytes] | None = None


@dataclass(frozen=True)
class ProductionProviderBundle:
	"""Host adapters for tenant-bound databases and capability APIs.

	Database migrations run separately with the restricted migration identity.
	``read_migration_checksums`` must return the installed migration versions
	and checksums using a read-only verifier before workers are assembled.
	"""

	database_credentials: TenantDatabaseCredentialProvider
	build_services: Callable[
		[ProductionRuntimeContext], ProductionServices,
	]
	read_migration_checksums: Callable[[str], Mapping[str, str]]
	database_encrypted_at_rest: bool
	closeables: tuple[Closeable, ...] = ()


class ProductionAdapterFactory(Protocol):
	def __call__(
		self,
		*,
		settings: PlatformSettings,
		secrets: SecretProvider,
	) -> ProductionProviderBundle: ...


class ManagedWSGIApplication:
	"""WSGI application with explicit, idempotent dependency shutdown."""

	def __init__(
		self,
		application: WSGIApplication,
		closeables: Iterable[Closeable],
	):
		self._application = application
		self._closeables = tuple(closeables)
		self._close_lock = threading.Lock()
		self._closed = False

	def __call__(
		self,
		environ: dict[str, Any],
		start_response: StartResponse,
	) -> Iterable[bytes]:
		if self._closed:
			raise RuntimeError("The production application has been closed")
		return self._application(environ, start_response)

	def close(self) -> None:
		with self._close_lock:
			if self._closed:
				return
			self._closed = True
		errors = _close_resources(self._closeables)
		if errors:
			error_types = ", ".join(type(error).__name__ for error in errors)
			raise RuntimeError(
				f"Production application shutdown failed for: {error_types}",
			) from errors[0]

def build_application(
	*,
	settings: PlatformSettings,
	secrets: SecretProvider,
) -> ManagedWSGIApplication:
	"""Load provider adapters and compose a first-party production WSGI application."""
	if not isinstance(settings, PlatformSettings):
		raise TypeError("settings must be a PlatformSettings value")
	if not callable(getattr(secrets, "get_secret", None)):
		raise TypeError("secrets must implement get_secret(name)")
	environment = os.environ.get("PAMHA_ENVIRONMENT", "").strip().casefold()
	if environment not in _ALLOWED_ENVIRONMENTS:
		raise RuntimeError(
			"PAMHA_ENVIRONMENT must be testing, staging, or production",
		)
	factory_path = os.environ.get(PRODUCTION_ADAPTERS_FACTORY_ENV, "").strip()
	if not _FACTORY_PATH.fullmatch(factory_path):
		raise RuntimeError(
			f"{PRODUCTION_ADAPTERS_FACTORY_ENV} must use the trusted module:factory form",
		)
	module_name, attribute_name = factory_path.split(":", 1)
	try:
		module = importlib.import_module(module_name)
	except ImportError as error:
		raise RuntimeError("Unable to import the configured PAMHA provider adapters") from error
	factory: Any = getattr(module, attribute_name, None)
	if not callable(factory):
		raise TypeError("Configured PAMHA provider adapter factory is not callable")
	bundle = factory(settings=settings, secrets=secrets)
	return create_production_application(
		settings=settings,
		secrets=secrets,
		environment=environment,
		providers=bundle,
	)


def create_production_application(
	*,
	settings: PlatformSettings,
	secrets: SecretProvider,
	environment: str,
	providers: ProductionProviderBundle,
) -> ManagedWSGIApplication:
	"""Validate provider contracts and assemble required APIs behind the platform."""
	if not isinstance(settings, PlatformSettings):
		raise TypeError("settings must be a PlatformSettings value")
	if not callable(getattr(secrets, "get_secret", None)):
		raise TypeError("secrets must implement get_secret(name)")
	if environment not in _ALLOWED_ENVIRONMENTS:
		raise RuntimeError(
			"PAMHA_ENVIRONMENT must be testing, staging, or production",
		)
	if not isinstance(providers, ProductionProviderBundle):
		raise TypeError("providers must be a ProductionProviderBundle")
	try:
		if not callable(getattr(providers.database_credentials, "dsn_for_tenant", None)):
			raise TypeError("database_credentials must implement dsn_for_tenant(tenant_id)")
		if not callable(providers.build_services):
			raise TypeError("build_services must be callable")
		if not callable(providers.read_migration_checksums):
			raise TypeError("read_migration_checksums must be callable")
		if providers.database_encrypted_at_rest is not True:
			raise RuntimeError("Production PostgreSQL storage must declare encryption at rest")
		_validate_closeables(providers.closeables, "provider bundle")
	except Exception as startup_error:
		bundle_closeables = (
			providers.closeables
			if isinstance(providers.closeables, tuple)
			else ()
		)
		close_errors = _close_resources(bundle_closeables)
		if close_errors:
			error_types = ", ".join(type(error).__name__ for error in close_errors)
			raise RuntimeError(
				f"Provider validation failed and cleanup failed for: {error_types}",
			) from startup_error
		raise

	resources = list(providers.closeables)
	try:
		database = PostgresDatabase(
			providers.database_credentials,
			environment=environment,
		)
		resources.append(database)
		applied_migrations = providers.read_migration_checksums(environment)
		if (
			not isinstance(applied_migrations, Mapping)
			or dict(applied_migrations) != postgres_migration_checksums()
		):
			raise RuntimeError(
				"Required PostgreSQL migrations are missing or their checksums differ",
			)
		rate_limiter = PostgresTenantRateLimiter(database)
		audit_sink = PostgresSecurityAuditSink(database)
		knowledge_vector_index = PostgresKnowledgeVectorIndex(database)
		commercial_store = PostgresCommercialStore(database)
		context = ProductionRuntimeContext(
			environment=environment,
			settings=settings,
			secrets=secrets,
			database=database,
			rate_limiter=rate_limiter,
			audit_sink=audit_sink,
			knowledge_vector_index=knowledge_vector_index,
			commercial_store=commercial_store,
		)
		services = providers.build_services(context)
		if isinstance(services, ProductionServices):
			if isinstance(services.closeables, tuple):
				resources.extend(services.closeables)
			if isinstance(services.applications, Mapping):
				for provider in services.applications.values():
					if (
						isinstance(provider, ProductionServiceProvider)
						and isinstance(provider.closeables, tuple)
					):
						resources.extend(provider.closeables)
		_validate_services(services)

		application_factories = {
			service_id: _platform_factory(provider, context)
			for service_id, provider in services.applications.items()
		}
		readiness_checks = {
			service_id: provider.readiness_check
			for service_id, provider in services.applications.items()
		}
		readiness_checks["engines"] = services.engine_readiness_check
		_run_startup_checks(readiness_checks)

		application = create_pamha_platform_wsgi_app(
			engines=services.engines,
			applications={},
			authenticate=services.authenticator,
			application_factories=application_factories,
			settings=settings,
			readiness_checks=readiness_checks,
			metrics_authorizer=services.metrics_authorizer,
			idempotency_store=services.idempotency_store,
			audit_sink=audit_sink,
			rate_limiter=rate_limiter,
		)
		application = CommercialEnforcementMiddleware(
			application,
			commercial_store,
			services.authenticator,
			services.commercial_route_policies,
			environment=environment,
			tenant_secret=services.tenant_pseudonym_secret_provider,
			max_request_bytes=settings.max_request_bytes,
		)
		return ManagedWSGIApplication(application, resources)
	except Exception as startup_error:
		close_errors = _close_resources(resources)
		if close_errors:
			error_types = ", ".join(type(error).__name__ for error in close_errors)
			raise RuntimeError(
				f"Production startup failed and cleanup failed for: {error_types}",
			) from startup_error
		raise


def _validate_services(services: ProductionServices) -> None:
	if not isinstance(services, ProductionServices):
		raise TypeError("build_services must return ProductionServices")
	if not callable(services.authenticator):
		raise TypeError("A trusted authenticator is required")
	if not isinstance(services.engines, Mapping) or set(services.engines) != set(ENGINE_IDS):
		raise RuntimeError("Production must configure exactly the ten registered engines")
	if services.engine_tenant_isolated is not True:
		raise RuntimeError("Production engine providers must enforce tenant isolation")
	if not callable(services.engine_readiness_check):
		raise TypeError("An engine readiness check is required")
	if not isinstance(services.applications, Mapping):
		raise TypeError("applications must map service IDs to providers")
	if set(services.applications) != _MOUNTED_SERVICE_IDS:
		raise RuntimeError(
			"Production requires providers for: "
			+ ", ".join(sorted(_MOUNTED_SERVICE_IDS)),
		)
	for service_id, provider in services.applications.items():
		if not isinstance(provider, ProductionServiceProvider):
			raise TypeError(f"{service_id} must use a ProductionServiceProvider")
		if (
			not callable(provider.build_application)
			or not callable(provider.readiness_check)
		):
			raise TypeError(f"{service_id} requires an application and readiness factory")
		if (
			provider.tenant_isolated is not True
			or provider.durable is not True
			or provider.encrypted_at_rest is not True
		):
			raise RuntimeError(
				f"{service_id} must declare tenant isolation, durable storage, "
				"and encryption at rest",
			)
		if (
			service_id == "knowledge"
			and provider.uses_shared_knowledge_vector_index is not True
		):
			raise RuntimeError(
				"Production Knowledge must use the shared PostgreSQL vector index",
			)
		_validate_closeables(provider.closeables, service_id)
	if not callable(getattr(services.idempotency_store, "execute", None)):
		raise TypeError("A shared durable idempotency store is required")
	if (
		getattr(services.idempotency_store, "durable", False) is not True
		or getattr(services.idempotency_store, "shared", False) is not True
		or getattr(services.idempotency_store, "encrypted_at_rest", False) is not True
	):
		raise RuntimeError(
			"Production idempotency storage must be shared, durable, and encrypted",
		)
	if not callable(services.metrics_authorizer):
		raise TypeError("A metrics authorizer is required")
	if not isinstance(services.commercial_route_policies, tuple) or not services.commercial_route_policies:
		raise RuntimeError("Production requires explicit commercial policies for billable API routes")
	if any(
		not isinstance(policy, CommercialRoutePolicy)
		for policy in services.commercial_route_policies
	):
		raise TypeError("commercial_route_policies must contain CommercialRoutePolicy values")
	for required_policy in EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES:
		matching = [
			policy for policy in services.commercial_route_policies
			if policy.path_prefix == required_policy.path_prefix
		]
		if (
			len(matching) != 1
			or matching[0].entitlement != required_policy.entitlement
			or matching[0].operation != required_policy.operation
			or matching[0].generation
			or matching[0].longitudinal
			or matching[0].safety_critical
		):
			raise RuntimeError(
				"Production requires the approved Employer Insights commercial policies",
			)
	if (
		any(policy.longitudinal for policy in services.commercial_route_policies)
		and not callable(services.tenant_pseudonym_secret_provider)
	):
		raise RuntimeError("Longitudinal commercial metering requires a tenant pseudonym secret provider")
	_validate_closeables(services.closeables, "production services")


def _platform_factory(
	provider: ProductionServiceProvider,
	context: ProductionRuntimeContext,
) -> Callable[..., WSGIApplication]:
	def build(*, rate_limiter: TenantRateLimiter) -> WSGIApplication:
		if rate_limiter is not context.rate_limiter:
			raise RuntimeError("All mounted APIs must use the shared PostgreSQL limiter")
		application = provider.build_application(context)
		if not callable(application):
			raise TypeError("A production service provider returned a non-WSGI application")
		return application

	return build


def _run_startup_checks(checks: Mapping[str, Callable[[], bool]]) -> None:
	if set(checks) != _PLATFORM_SERVICE_IDS:
		raise RuntimeError("Readiness checks are required for every mounted platform service")
	for service_id in sorted(checks):
		try:
			ready = checks[service_id]()
		except Exception as error:
			raise RuntimeError(
				f"Startup dependency check failed for {service_id}: "
				f"{type(error).__name__}",
			) from error
		if ready is not True:
			raise RuntimeError(f"Startup dependency check failed for {service_id}")


def _validate_closeables(resources: Iterable[Closeable], name: str) -> None:
	if not isinstance(resources, tuple) or any(
		not callable(getattr(resource, "close", None))
		for resource in resources
	):
		raise TypeError(f"{name} closeables must be a tuple of closeable resources")


def _close_resources(resources: Iterable[Closeable]) -> tuple[Exception, ...]:
	errors: list[Exception] = []
	closed: set[int] = set()
	for resource in reversed(tuple(resources)):
		if id(resource) in closed:
			continue
		closed.add(id(resource))
		try:
			resource.close()
		except Exception as error:  # noqa: BLE001 - close every dependency and report failures.
			errors.append(error)
	return tuple(errors)


__all__ = [
	"PRODUCTION_ADAPTERS_FACTORY_ENV",
	"ManagedWSGIApplication",
	"ProductionAdapterFactory",
	"ProductionProviderBundle",
	"ProductionRuntimeContext",
	"ProductionServiceProvider",
	"ProductionServices",
	"build_application",
	"create_production_application",
]
