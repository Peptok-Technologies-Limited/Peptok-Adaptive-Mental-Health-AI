from __future__ import annotations

import json
import sys
import types
from io import BytesIO

import pytest

from pamha_core.commercial_enforcement import CommercialRoutePolicy
from pamha_core.data.migrate_postgres import postgres_migration_checksums
from pamha_core.data.postgres import PostgresDatabase
from pamha_core.employer_insights.commercial import (
	EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES,
)
from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineOperation
from pamha_core.intelligence.contracts import EngineResponse, EngineResponseStatus
from pamha_core.intelligence.runtime import ENGINE_IDS
from pamha_core.knowledge.postgres_retrieval import PostgresKnowledgeVectorIndex
from pamha_core.platform_runtime import PlatformSettings
from pamha_core.production import (
	PRODUCTION_ADAPTERS_FACTORY_ENV,
	ProductionProviderBundle,
	ProductionRuntimeContext,
	ProductionServiceProvider,
	ProductionServices,
	build_application,
	create_production_application,
)

_REQUIRED_SERVICES = {
	"commercial", "inference", "insights", "employer_insights", "knowledge", "memory",
	"recommendations", "scores",
}


class Credentials:
	def dsn_for_tenant(self, _tenant_id: str) -> str:
		return (
			"host=localhost dbname=pamha_test user=pamha_test "
			"sslmode=disable"
		)


class IdempotencyStore:
	durable = True
	shared = True
	encrypted_at_rest = True

	def execute(self, *_args, **_kwargs):
		return {}


class Engine:
	def __init__(self, engine_id: str):
		self.engine_id = engine_id

	def operations(self):
		def handle(context, _data):
			return EngineResponse(
				self.engine_id,
				context.request_id,
				EngineResponseStatus.COMPLETED,
				{"accepted": True},
			)

		return (EngineOperation(
			path=f"/v1/engines/{self.engine_id}/test",
			engine_id=self.engine_id,
			required_scope="test:read",
			purpose="test-purpose",
			handler=handle,
			subject_scoped=False,
		),)


class CloseFlag:
	def __init__(self):
		self.closed = False

	def close(self):
		self.closed = True


class Secrets:
	def get_secret(self, _name: str) -> str:
		return "test-secret"


def _services(
	*,
	closeables=(),
	missing_application: str | None = None,
	ready: bool = True,
	knowledge_vector_indexed: bool = True,
) -> ProductionServices:
	applications = {
		service_id: ProductionServiceProvider(
			build_application=lambda _context: (
				lambda _environ, _start_response: [b"ok"]
			),
			readiness_check=lambda: ready,
			tenant_isolated=True,
			durable=True,
			encrypted_at_rest=True,
			uses_shared_knowledge_vector_index=(
				service_id != "knowledge" or knowledge_vector_indexed
			),
		)
		for service_id in _REQUIRED_SERVICES
	}
	if missing_application is not None:
		applications.pop(missing_application)
	return ProductionServices(
		authenticator=lambda _token: TenantPrincipal(
			"tenant-test", "synthetic-user", frozenset({"test:read"}),
			frozenset({"test-role"}),
		),
		engines={engine_id: Engine(engine_id) for engine_id in ENGINE_IDS},
		engine_readiness_check=lambda: True,
		applications=applications,
		idempotency_store=IdempotencyStore(),
		metrics_authorizer=lambda _environ: True,
		closeables=closeables,
		commercial_route_policies=(
			CommercialRoutePolicy(
				"/v1/knowledge", "knowledge", "topic_or_emotion_classification",
			),
			*EMPLOYER_INSIGHTS_COMMERCIAL_POLICIES,
		),
	)


def _bundle(
	services: ProductionServices,
	*,
	read_migration_checksums=lambda _environment: postgres_migration_checksums(),
	closeables=(),
) -> ProductionProviderBundle:
	return ProductionProviderBundle(
		database_credentials=Credentials(),
		build_services=lambda _context: services,
		read_migration_checksums=read_migration_checksums,
		database_encrypted_at_rest=True,
		closeables=closeables,
	)


def _request(application, path, *, method="GET", token=None, body=b""):
	result = {}

	def start_response(status, headers, exc_info=None):
		result["status"] = status
		result["headers"] = headers

	environ = {
		"PATH_INFO": path,
		"REQUEST_METHOD": method,
		"CONTENT_TYPE": "application/json",
		"CONTENT_LENGTH": str(len(body)),
		"wsgi.input": BytesIO(body),
	}
	if token is not None:
		environ["HTTP_AUTHORIZATION"] = f"Bearer {token}"
	result["body"] = b"".join(application(environ, start_response))
	return result


def test_production_composition_checks_dependencies_and_exposes_health():
	contexts = []
	services = _services()
	providers = _bundle(services)
	original_build_services = providers.build_services

	def build_services(context: ProductionRuntimeContext):
		contexts.append(context)
		return original_build_services(context)

	providers = ProductionProviderBundle(
		database_credentials=providers.database_credentials,
		build_services=build_services,
		read_migration_checksums=providers.read_migration_checksums,
		database_encrypted_at_rest=True,
	)
	application = create_production_application(
		settings=PlatformSettings(),
		secrets=Secrets(),
		environment="testing",
		providers=providers,
	)

	assert len(contexts) == 1
	assert isinstance(contexts[0].database, PostgresDatabase)
	assert contexts[0].rate_limiter.distributed is True
	assert contexts[0].audit_sink.durable is True
	assert isinstance(contexts[0].knowledge_vector_index, PostgresKnowledgeVectorIndex)
	assert contexts[0].knowledge_vector_index.database is contexts[0].database
	assert _request(application, "/health/live")["status"].startswith("200 ")
	assert _request(application, "/health/ready")["status"].startswith("200 ")
	application.close()
	with pytest.raises(RuntimeError, match="has been closed"):
		_request(application, "/health/live")


def test_production_composition_mounts_employer_insights_and_checks_readiness():
	def employer_insights_app(environ, start_response):
		start_response("200 OK", [("Content-Type", "application/json")])
		return [b'{"status":"ready"}']

	services = _services()
	provider = services.applications["employer_insights"]
	services.applications["employer_insights"] = ProductionServiceProvider(
		build_application=lambda _context: employer_insights_app,
		readiness_check=provider.readiness_check,
		tenant_isolated=provider.tenant_isolated,
		durable=provider.durable,
		encrypted_at_rest=provider.encrypted_at_rest,
	)
	application = create_production_application(
		settings=PlatformSettings(),
		secrets=Secrets(),
		environment="testing",
		providers=_bundle(services),
	)

	readiness = json.loads(_request(application, "/health/ready")["body"])
	capabilities = json.loads(_request(application, "/v1/capabilities")["body"])
	employer_insights = next(
		service for service in capabilities["services"]
		if service["service_id"] == "employer_insights"
	)

	assert readiness["services"]["employer_insights"]["status"] == "ready"
	assert employer_insights["mounted"] is True
	assert employer_insights["readiness"] == "ready"
	application.close()


def test_production_composition_rejects_missing_memory_service_and_closes_resources():
	resource = CloseFlag()
	providers = _bundle(
		_services(missing_application="memory", closeables=(resource,)),
	)

	with pytest.raises(RuntimeError, match="Production requires providers"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment="testing",
			providers=providers,
		)
	assert resource.closed


def test_production_composition_requires_shared_knowledge_vector_index():
	with pytest.raises(RuntimeError, match="shared PostgreSQL vector index"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment="testing",
			providers=_bundle(
				_services(knowledge_vector_indexed=False),
			),
		)


def test_production_composition_requires_verified_migrations():
	with pytest.raises(RuntimeError, match="migrations are missing"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment="testing",
			providers=_bundle(
				_services(),
				read_migration_checksums=lambda _environment: {},
			),
		)


def test_production_composition_rejects_migration_checksum_mismatch():
	checksums = postgres_migration_checksums()
	checksums["001_sensitive_repositories"] = "invalid"
	with pytest.raises(RuntimeError, match="checksums differ"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment="testing",
			providers=_bundle(
				_services(),
				read_migration_checksums=lambda _environment: checksums,
			),
		)


@pytest.mark.parametrize("environment", ["development", ""])
def test_production_composition_rejects_non_hosted_environment(environment):
	with pytest.raises(RuntimeError, match="PAMHA_ENVIRONMENT"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment=environment,
			providers=_bundle(_services()),
		)


def test_production_composition_rejects_non_encrypted_storage():
	providers = ProductionProviderBundle(
		database_credentials=Credentials(),
		build_services=lambda _context: _services(),
		read_migration_checksums=lambda _environment: postgres_migration_checksums(),
		database_encrypted_at_rest=False,
	)

	with pytest.raises(RuntimeError, match="encryption at rest"):
		create_production_application(
			settings=PlatformSettings(),
			secrets=Secrets(),
			environment="testing",
			providers=providers,
		)


def test_deployment_factory_loads_trusted_production_adapter_factory(monkeypatch):
	module = types.ModuleType("test_pamha_production_adapters")
	module.build = lambda *, settings, secrets: _bundle(_services())
	monkeypatch.setitem(sys.modules, module.__name__, module)
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	monkeypatch.setenv(
		PRODUCTION_ADAPTERS_FACTORY_ENV,
		f"{module.__name__}:build",
	)

	application = build_application(settings=PlatformSettings(), secrets=Secrets())

	assert _request(application, "/health/ready")["status"].startswith("200 ")
	application.close()
