from __future__ import annotations

import multiprocessing
import json
import os
import time
import tracemalloc
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

import psycopg
import pytest
from psycopg import errors, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pamha_core.auth.postgres_revocation import (
	PostgresTokenRevocationChecker,
	PostgresTokenRevocationMaintenance,
	PostgresTokenRevocationWriter,
	TokenRevocationUnavailable,
)
from pamha_core.data.deletion import (
	PostgresDeletionCoordinator,
	RecommendationDeletionTarget,
	ScoreDeletionTarget,
)
from pamha_core.data.enterprise_budget import PostgresEnterprisePrivacyBudgetStore
from pamha_core.data.migrate_postgres import apply_postgres_migrations
from pamha_core.data.postgres import PostgresDatabase
from pamha_core.data.rate_limit import PostgresTenantRateLimiter
from pamha_core.commercial_enforcement import CommercialRoutePolicy
from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.api import EngineOperation
from pamha_core.intelligence.contracts import EngineResponse, EngineResponseStatus
from pamha_core.intelligence.engines.enterprise import (
	EnterprisePrivacyBudgetUnavailable,
)
from pamha_core.intelligence.runtime import ENGINE_IDS
from pamha_core.knowledge.postgres_retrieval import PostgresKnowledgeVectorIndex
from pamha_core.knowledge.repository import KnowledgeRetrievalLimitError
from pamha_core.platform_runtime import PlatformSettings
from pamha_core.production import (
	ProductionProviderBundle,
	ProductionServiceProvider,
	ProductionServices,
	create_production_application,
)
from pamha_core.recommendations.postgres import PostgresRecommendationRepository
from pamha_core.score.contracts import ScoreStatus, WellbeingScoreResult
from pamha_core.score.postgres import PostgresScoreRepository


def _dsn_for_role(admin_dsn: str, role: str, password: str) -> str:
	return make_conninfo(admin_dsn, user=role, password=password, sslmode="disable")


def _check_rate_limit_in_process(arguments: tuple[str, str, int, float]) -> bool:
	dsn, tenant_id, max_requests, window_seconds = arguments

	class CredentialProvider:
		def dsn_for_tenant(self, _tenant_id: str) -> str:
			return dsn

	database = PostgresDatabase(
		CredentialProvider(), environment="testing", max_pool_size=1,
	)
	try:
		return PostgresTenantRateLimiter(
			database,
			max_requests=max_requests,
			window_seconds=window_seconds,
		).check(tenant_id).allowed
	finally:
		database.close()


def _reserve_privacy_budget_in_process(arguments: tuple[str, str, str, float, float]) -> bool:
	dsn, tenant_id, release_id, epsilon, maximum_epsilon = arguments

	class CredentialProvider:
		def dsn_for_tenant(self, _tenant_id: str) -> str:
			return dsn

	database = PostgresDatabase(
		CredentialProvider(), environment="testing", max_pool_size=1,
	)
	try:
		return PostgresEnterprisePrivacyBudgetStore(database).reserve(
			tenant_id, release_id, epsilon, maximum_epsilon,
		)
	finally:
		database.close()


@pytest.fixture(scope="module")
def postgres_repositories():
	admin_dsn = os.environ.get("PAMHA_TEST_POSTGRES_DSN", "").strip()
	if not admin_dsn:
		pytest.skip("PAMHA_TEST_POSTGRES_DSN is not configured")
	parameters = conninfo_to_dict(admin_dsn)
	if parameters.get("dbname", "").casefold().startswith("pamha_test") is False:
		pytest.fail("PostgreSQL integration tests require a database named pamha_test*")
	host = parameters.get("host", "").strip("[]").casefold()
	if host not in {"localhost", "127.0.0.1", "::1"}:
		pytest.fail("PostgreSQL integration tests may connect only to loopback")

	apply_postgres_migrations(admin_dsn, environment="testing")
	with psycopg.connect(admin_dsn) as connection:
		migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '001_sensitive_repositories'
		""").fetchone()
		revocation_migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '002_token_revocations'
		""").fetchone()
		rate_limit_migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '007_tenant_rate_limit'
		""").fetchone()
		privacy_budget_migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '008_enterprise_privacy_budget'
		""").fetchone()
		vector_index_migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '009_knowledge_vector_index'
		""").fetchone()
	assert migration is not None
	assert len(migration[0]) == 64
	assert revocation_migration is not None
	assert len(revocation_migration[0]) == 64
	assert rate_limit_migration is not None
	assert len(rate_limit_migration[0]) == 64
	assert privacy_budget_migration is not None
	assert len(privacy_budget_migration[0]) == 64
	assert vector_index_migration is not None
	assert len(vector_index_migration[0]) == 64

	tenant_dsns: dict[str, str] = {}
	revocation_reader_dsns: dict[str, str] = {}
	revocation_writer_dsns: dict[str, str] = {}
	revocation_maintenance_dsns: dict[str, str] = {}
	with psycopg.connect(admin_dsn) as connection:
		for suffix in ("a", "b", "c"):
			tenant_id = f"synthetic-tenant-{suffix}-{uuid.uuid4().hex[:8]}"
			role_sets = (
				("data", "pamha_runtime", tenant_dsns),
				("revocation_reader", "pamha_revocation_reader", revocation_reader_dsns),
				("revocation_writer", "pamha_revocation_writer", revocation_writer_dsns),
				(
					"revocation_maintenance",
					"pamha_revocation_maintainer",
					revocation_maintenance_dsns,
				),
			)
			for _, group_role, dsn_map in role_sets:
				role = f"pamha_test_{uuid.uuid4().hex[:16]}"
				password = uuid.uuid4().hex + uuid.uuid4().hex
				connection.execute(sql.SQL(
					"CREATE ROLE {} LOGIN PASSWORD {}",
				).format(sql.Identifier(role), sql.Literal(password)))
				connection.execute(
					sql.SQL("GRANT {} TO {}").format(
						sql.Identifier(group_role), sql.Identifier(role),
					),
				)
				connection.execute("""
					INSERT INTO pamha.tenant_database_roles(database_role, tenant_id)
					VALUES (%s, %s)
				""", (role, tenant_id))
				dsn_map[tenant_id] = _dsn_for_role(admin_dsn, role, password)

	class CredentialProvider:
		def __init__(self, dsns: dict[str, str]):
			self.dsns = dsns

		def dsn_for_tenant(self, tenant_id: str) -> str:
			return self.dsns[tenant_id]

	database = PostgresDatabase(
		CredentialProvider(tenant_dsns), environment="testing", max_pool_size=1,
	)
	revocation_reader_database = PostgresDatabase(
		CredentialProvider(revocation_reader_dsns), environment="testing", max_pool_size=1,
	)
	revocation_writer_database = PostgresDatabase(
		CredentialProvider(revocation_writer_dsns), environment="testing", max_pool_size=1,
	)
	revocation_maintenance_database = PostgresDatabase(
		CredentialProvider(revocation_maintenance_dsns), environment="testing", max_pool_size=1,
	)
	yield (
		database,
		PostgresRecommendationRepository(database),
		PostgresScoreRepository(database),
		tuple(tenant_dsns),
		revocation_reader_database,
		revocation_writer_database,
		revocation_maintenance_database,
	)
	for repository_database in (
		database,
		revocation_reader_database,
		revocation_writer_database,
		revocation_maintenance_database,
	):
		repository_database.close()


def test_postgres_repositories_enforce_tenant_rls_and_coordinated_erasure(postgres_repositories):
	database, recommendations, scores, tenants, *_ = postgres_repositories
	tenant_a, tenant_b = tenants
	subject = f"synthetic-subject-{uuid.uuid4().hex}"
	now = datetime.now(timezone.utc)

	recommendations.create(
		tenant_a, "journal_entry", f"entry-{uuid.uuid4().hex}", subject,
		{"subject_ref": subject, "entry": "synthetic content"},
		actor_ref="synthetic-actor", retain_history=True,
	)
	score = WellbeingScoreResult(
		score_id=f"score-{uuid.uuid4().hex}",
		tenant_id=tenant_a,
		subject_ref=subject,
		consent_ref="synthetic-consent",
		status=ScoreStatus.INSUFFICIENT_DATA,
		overall_score=None,
		dimensions=(),
		period_start=now - timedelta(days=7),
		period_end=now,
		period_days=7,
		observed_indicators=0,
		expected_indicators=1,
		observation_days=0,
		data_coverage=0.0,
		temporal_coverage=0.0,
		coverage_confidence=0.0,
		excluded_non_self_report_count=0,
		methodology_version="synthetic-test",
		calculated_at=now,
	)
	scores.save(tenant_a, score)

	with database.connection_for_tenant(tenant_b) as connection:
		row = connection.execute("""
			SELECT count(*) AS count FROM pamha.recommendation_records WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()
	assert row["count"] == 0
	with pytest.raises(errors.InsufficientPrivilege):
		with database.connection_for_tenant(tenant_b) as connection:
			connection.execute("""
				INSERT INTO pamha.recommendation_records (
					tenant_id, record_type, record_id, owner_ref, record_version,
					created_at, updated_at, data_json
				) VALUES (%s, 'journal_entry', %s, %s, 1, %s, %s, '{}'::jsonb)
			""", (
				tenant_a, f"cross-tenant-{uuid.uuid4().hex}", subject, now, now,
			))

	coordinator = PostgresDeletionCoordinator(
		database,
		(
			RecommendationDeletionTarget(recommendations),
			ScoreDeletionTarget(scores),
		),
		required_targets=frozenset({"recommendations", "scores"}),
	)
	outcome = coordinator.erase_subject(tenant_a, subject, actor_ref="synthetic-actor")

	assert outcome.complete
	assert outcome.status == "complete"
	assert outcome.deleted_records == 2
	assert not recommendations.contains_subject(tenant_a, subject)
	assert not scores.contains_subject(tenant_a, subject)
	assert coordinator.erase_subject(
		tenant_a, subject, actor_ref="synthetic-actor",
	).request_id == outcome.request_id

	with pytest.raises(errors.InsufficientPrivilege):
		recommendations.create(
			tenant_a, "journal_entry", f"entry-{uuid.uuid4().hex}", subject,
			{"subject_ref": subject, "entry": "must not be re-created"},
			actor_ref="synthetic-actor",
		)
	with pytest.raises(errors.InsufficientPrivilege):
		scores.save(
			tenant_a, replace(score, score_id=f"score-{uuid.uuid4().hex}", calculated_at=now),
		)


def test_postgres_rate_limiter_shares_atomic_budget_across_processes(postgres_repositories):
	database, _, _, tenants, *_ = postgres_repositories
	tenant_a, tenant_b = tenants
	dsns = database.credential_provider.dsns
	max_requests = 4
	context = multiprocessing.get_context("spawn")
	with context.Pool(processes=8) as pool:
		results = pool.map(
			_check_rate_limit_in_process,
			[(dsns[tenant_a], tenant_a, max_requests, 30.0)] * 8,
		)
	assert sum(results) == max_requests

	tenant_b_limiter = PostgresTenantRateLimiter(
		database, max_requests=1, window_seconds=0.1,
	)
	assert tenant_b_limiter.check(tenant_b).allowed
	assert not tenant_b_limiter.check(tenant_b).allowed
	time.sleep(0.15)
	assert tenant_b_limiter.check(tenant_b).allowed


def test_postgres_production_composition_wires_shared_dependencies_and_shutdown(
	postgres_repositories,
	monkeypatch,
):
	database, _, _, tenants, *_ = postgres_repositories
	tenant_a, tenant_b = tenants
	admin_dsn = os.environ["PAMHA_TEST_POSTGRES_DSN"]
	built_contexts = []
	closed = []

	class CloseFlag:
		def close(self):
			closed.append(True)

	class IdempotencyStore:
		durable = True
		shared = True
		encrypted_at_rest = True

		def execute(self, *_args, **_kwargs):
			return {}

	class Secrets:
		def get_secret(self, _name):
			return "synthetic-secret"

	class Engine:
		def __init__(self, engine_id):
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
				purpose="synthetic_test",
				handler=handle,
				subject_scoped=False,
			),)

	def build_services(context):
		def readiness_check():
			with context.database.connection_for_tenant(tenant_a) as connection:
				return connection.execute("SELECT 1").fetchone() is not None

		def build_service(context):
			built_contexts.append(context)
			return lambda _environ, _start_response: [b"synthetic"]

		applications = {
			service_id: ProductionServiceProvider(
				build_application=build_service,
				readiness_check=readiness_check,
				tenant_isolated=True,
				durable=True,
				encrypted_at_rest=True,
				uses_shared_knowledge_vector_index=service_id == "knowledge",
			)
			for service_id in (
				"commercial", "inference", "insights", "knowledge", "memory",
				"recommendations", "scores",
			)
		}

		def authenticate(token):
			if token != "synthetic-token":
				raise PermissionError("Invalid synthetic token")
			return TenantPrincipal(
				tenant_a,
				"synthetic-analyst",
				frozenset({"test:read"}),
				frozenset({"synthetic-role"}),
			)

		return ProductionServices(
			authenticator=authenticate,
			engines={engine_id: Engine(engine_id) for engine_id in ENGINE_IDS},
			engine_readiness_check=readiness_check,
			applications=applications,
			idempotency_store=IdempotencyStore(),
			metrics_authorizer=lambda _environ: True,
			closeables=(CloseFlag(),),
			commercial_route_policies=(
				CommercialRoutePolicy(
					"/v1/engines", "engines", "wellbeing_indicator",
				),
			),
		)

	def read_migration_checksums(environment):
		assert environment == "testing"
		with psycopg.connect(admin_dsn) as connection:
			return dict(connection.execute(
				"SELECT version, checksum_sha256 FROM pamha.schema_migrations",
			).fetchall())

	providers = ProductionProviderBundle(
		database_credentials=database.credential_provider,
		build_services=build_services,
		read_migration_checksums=read_migration_checksums,
		database_encrypted_at_rest=True,
	)
	monkeypatch.setenv("PAMHA_ENVIRONMENT", "testing")
	application = create_production_application(
		settings=PlatformSettings(),
		secrets=Secrets(),
		environment="testing",
		providers=providers,
	)
	assert len(built_contexts) == 6
	assert all(context is built_contexts[0] for context in built_contexts)
	assert built_contexts[0].database.environment == "testing"
	assert built_contexts[0].rate_limiter.distributed is True
	with psycopg.connect(admin_dsn) as connection:
		now = datetime.now(timezone.utc)
		connection.execute(
			"""
			INSERT INTO pamha.commercial_pricing_versions (
				tenant_id, version, catalogue, status, created_by, approved_by,
				approved_at, published_by, published_at
			)
			VALUES (%s, 1, %s, 'published', 'admin-a', 'admin-b', %s, 'admin-c', %s)
			""",
			(
				tenant_a,
				json.dumps({
					"plans": [{
						"plan_id": "startup",
						"monthly_price_usd": "99",
						"annual_price_usd": "990",
						"monthly_credits": 10_000,
						"overage_per_1000_usd": "12",
						"production_access": True,
					}],
					"operation_credit_weights": {"wellbeing_indicator": 1},
					"token_credit_rates": {
						"input_pic_per_1000_tokens": "1",
						"output_pic_per_1000_tokens": "4",
					},
				}),
				now,
				now,
			),
		)
		connection.execute(
			"""
			INSERT INTO pamha.commercial_subscriptions (
				tenant_id, subscription_id, plan_id, pricing_version,
				billing_interval, status, period_start, period_end,
				monthly_credit_allowance, endpoint_entitlements,
				overage_enabled, approved_by
			)
			VALUES (%s, %s, 'startup', 1, 'monthly', 'active', %s, %s, 10000, %s, FALSE, 'payment:verified')
			""",
			(
				tenant_a,
				uuid.uuid4(),
				now - timedelta(days=1),
				now + timedelta(days=29),
				json.dumps(["engines"]),
			),
		)

	def request(path, *, token=None, body=b""):
		response = {}

		def start_response(status, headers, exc_info=None):
			response["status"] = status

		environ = {
			"PATH_INFO": path,
			"REQUEST_METHOD": "POST" if body else "GET",
			"CONTENT_TYPE": "application/json",
			"CONTENT_LENGTH": str(len(body)),
			"wsgi.input": BytesIO(body),
		}
		if body:
			environ["HTTP_IDEMPOTENCY_KEY"] = f"request-{uuid.uuid4().hex}"
		if token is not None:
			environ["HTTP_AUTHORIZATION"] = f"Bearer {token}"
		response["body"] = b"".join(application(environ, start_response))
		return response

	assert request("/health/ready")["status"].startswith("200 ")
	with built_contexts[0].database.connection_for_tenant(tenant_a) as connection:
		initial_events = connection.execute("""
			SELECT count(*) AS count
			FROM pamha.tenant_rate_limit_events
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()["count"]
	engine_path = f"/v1/engines/{ENGINE_IDS[0]}/test"
	assert request(engine_path, token="invalid", body=b"{}")[
		"status"
	].startswith("401 ")
	assert request(engine_path, token="synthetic-token", body=b"{}")[
		"status"
	].startswith("200 ")
	with built_contexts[0].database.connection_for_tenant(tenant_a) as connection:
		own_events = connection.execute("""
			SELECT count(*) AS count
			FROM pamha.tenant_rate_limit_events
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()["count"]
	with built_contexts[0].database.connection_for_tenant(tenant_b) as connection:
		other_tenant_events = connection.execute("""
			SELECT count(*) AS count
			FROM pamha.tenant_rate_limit_events
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()["count"]
	assert own_events == initial_events + 1
	assert other_tenant_events == 0

	recommendations = PostgresRecommendationRepository(built_contexts[0].database)
	subject = f"synthetic-composition-subject-{uuid.uuid4().hex}"
	recommendations.create(
		tenant_a,
		"journal_entry",
		f"composition-entry-{uuid.uuid4().hex}",
		subject,
		{"subject_ref": subject, "entry": "synthetic composition fixture"},
		actor_ref="synthetic-composition-actor",
		retain_history=True,
	)
	deletion = PostgresDeletionCoordinator(
		built_contexts[0].database,
		(RecommendationDeletionTarget(recommendations),),
		required_targets=frozenset({"recommendations"}),
	)
	outcome = deletion.erase_subject(
		tenant_a, subject, actor_ref="synthetic-composition-actor",
	)
	assert outcome.complete
	assert not recommendations.contains_subject(tenant_a, subject)

	application.close()
	application.close()
	assert closed == [True]


def test_postgres_enterprise_privacy_budget_is_tenant_scoped_and_atomic(postgres_repositories):
	database, _, _, tenants, *_ = postgres_repositories
	tenant_a, tenant_b = tenants
	store = PostgresEnterprisePrivacyBudgetStore(database)
	assert store.durable is True
	assert store.reserve(tenant_a, "shared-release", 0.1, 1.0)
	assert store.reserve(tenant_b, "shared-release", 0.1, 1.0)
	assert not store.reserve(tenant_a, "shared-release", 0.1, 1.0)
	with pytest.raises(ValueError, match="persisted tenant policy"):
		store.reserve(tenant_a, "policy-change", 0.1, 2.0)

	dsns = database.credential_provider.dsns
	context = multiprocessing.get_context("spawn")
	with context.Pool(processes=8) as pool:
		distinct_results = pool.map(
			_reserve_privacy_budget_in_process,
			[
				(dsns[tenant_a], tenant_a, f"concurrent-{index}", 0.25, 1.0)
				for index in range(8)
			],
		)
		duplicate_results = pool.map(
			_reserve_privacy_budget_in_process,
			[
				(dsns[tenant_b], tenant_b, "concurrent-duplicate", 0.25, 1.0)
				for _ in range(8)
			],
		)
	assert sum(distinct_results) == 3
	assert sum(duplicate_results) == 1
	assert not store.reserve(tenant_a, "over-budget", 0.2, 1.0)

	with database.connection_for_tenant(tenant_a) as connection:
		tenant_a_ledger = connection.execute("""
			SELECT count(*) AS releases, sum(epsilon) AS epsilon
			FROM pamha.enterprise_privacy_budget_releases
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()
	with database.connection_for_tenant(tenant_b) as connection:
		tenant_b_ledger = connection.execute("""
			SELECT count(*) AS releases, sum(epsilon) AS epsilon
			FROM pamha.enterprise_privacy_budget_releases
			WHERE tenant_id = %s
		""", (tenant_b,)).fetchone()
		cross_tenant_rows = connection.execute("""
			SELECT count(*) AS count
			FROM pamha.enterprise_privacy_budget_releases
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()
	assert tenant_a_ledger["releases"] == 4
	assert tenant_a_ledger["epsilon"] == Decimal("0.85")
	assert tenant_b_ledger["releases"] == 2
	assert tenant_b_ledger["epsilon"] == Decimal("0.35")
	assert cross_tenant_rows["count"] == 0
	with pytest.raises(errors.InsufficientPrivilege), database.connection_for_tenant(
		tenant_b,
	) as connection:
		connection.execute("""
			INSERT INTO pamha.enterprise_privacy_budgets (
				tenant_id, maximum_epsilon
			) VALUES (%s, 1.0)
		""", (tenant_a,))
	with pytest.raises(errors.InsufficientPrivilege), database.connection_for_tenant(
		tenant_a,
	) as connection:
		connection.execute("""
			UPDATE pamha.enterprise_privacy_budgets
			SET maximum_epsilon = 2.0
			WHERE tenant_id = %s
		""", (tenant_a,))


def test_postgres_knowledge_vector_search_is_bounded_and_tenant_scoped(postgres_repositories):
	database, _, _, tenants, *_ = postgres_repositories
	tenant_a, tenant_b = tenants
	index = PostgresKnowledgeVectorIndex(
		database,
		max_vectors_per_tenant=3,
		max_query_vector_products=6,
		max_candidates=3,
	)
	index.upsert_embeddings(
		tenant_a,
		"synthetic-embedding",
		"1",
		{
			"stable-a": [1.0, 0.0],
			"stable-b": [1.0, 0.0],
			"orthogonal": [0.0, 1.0],
		},
	)
	index.upsert_embeddings(
		tenant_b,
		"synthetic-embedding",
		"1",
		{"stable-a": [0.0, 1.0]},
	)

	ranked = index.search(
		tenant_a, [1.0, 0.0], "synthetic-embedding", "1", limit=2,
	)
	assert [candidate.chunk_id for candidate in ranked] == ["stable-a", "stable-b"]
	assert [candidate.similarity for candidate in ranked] == [1.0, 1.0]
	other_tenant = index.search(
		tenant_b, [0.0, 1.0], "synthetic-embedding", "1",
	)
	assert [candidate.chunk_id for candidate in other_tenant] == ["stable-a"]

	with pytest.raises(KnowledgeRetrievalLimitError, match="vector-work budget"):
		index.search(
			tenant_a,
			[1.0, 0.0, 0.0],
			"synthetic-embedding",
			"1",
		)
	with pytest.raises(KnowledgeRetrievalLimitError, match="corpus quota"):
		index.upsert_embeddings(
			tenant_a,
			"synthetic-embedding",
			"1",
			{"over-quota": [0.0, 1.0]},
		)

	assert index.delete_chunks(tenant_a, ["orthogonal", "orthogonal"]) == 1
	assert index.upsert_embeddings(
		tenant_a,
		"synthetic-embedding",
		"1",
		{"replacement": [0.0, 1.0]},
	) == 1


def test_postgres_knowledge_vector_search_benchmark_at_tenant_quota(
	postgres_repositories,
	request,
):
	database, _, _, tenants, *_ = postgres_repositories
	tenant = tenants[2]
	index = PostgresKnowledgeVectorIndex(database)
	vector_size = 384
	for batch_start in range(0, index.max_vectors_per_tenant, 500):
		batch = {}
		for item in range(
			batch_start,
			min(batch_start + 500, index.max_vectors_per_tenant),
		):
			vector = [0.0] * vector_size
			vector[item % vector_size] = 1.0
			batch[f"benchmark-{item:05d}"] = vector
		assert index.upsert_embeddings(
			tenant,
			"benchmark-embedding",
			"1",
			batch,
		) == len(batch)

	query_vector = [1.0] + [0.0] * (vector_size - 1)
	elapsed_seconds = []
	expected_ids = None
	tracemalloc.start()
	try:
		for _ in range(3):
			started_at = time.perf_counter()
			result = index.search(
				tenant,
				query_vector,
				"benchmark-embedding",
				"1",
				limit=20,
			)
			elapsed_seconds.append(time.perf_counter() - started_at)
			result_ids = [candidate.chunk_id for candidate in result]
			assert result_ids == sorted(result_ids)
			if expected_ids is None:
				expected_ids = result_ids
			else:
				assert result_ids == expected_ids
			assert len(result) == 20
		_, peak_client_bytes = tracemalloc.get_traced_memory()
	finally:
		tracemalloc.stop()

	assert max(elapsed_seconds) < index.timeout_seconds
	assert peak_client_bytes < 8 * 1024 * 1024
	request.node.user_properties.extend((
		("knowledge_vectors", index.max_vectors_per_tenant),
		("embedding_dimensions", vector_size),
		("query_vector_products", index.max_vectors_per_tenant * vector_size),
		("maximum_query_seconds", round(max(elapsed_seconds), 4)),
		("peak_client_bytes", peak_client_bytes),
	))


def test_postgres_enterprise_privacy_budget_rolls_back_partial_reservation(
	postgres_repositories,
):
	database, _, _, tenants, *_ = postgres_repositories
	tenant_a = tenants[0]
	admin_dsn = os.environ["PAMHA_TEST_POSTGRES_DSN"]
	function_name = f"reject_privacy_release_{uuid.uuid4().hex}"
	trigger_name = f"reject_privacy_release_{uuid.uuid4().hex}"
	with psycopg.connect(admin_dsn) as connection:
		connection.execute(sql.SQL("""
			CREATE FUNCTION public.{}() RETURNS trigger
			LANGUAGE plpgsql AS $body$
			BEGIN
				RAISE EXCEPTION 'synthetic release insert failure';
			END
			$body$
		""").format(sql.Identifier(function_name)))
		connection.execute(sql.SQL("""
			CREATE TRIGGER {}
			BEFORE INSERT ON pamha.enterprise_privacy_budget_releases
			FOR EACH ROW EXECUTE FUNCTION public.{}()
		""").format(sql.Identifier(trigger_name), sql.Identifier(function_name)))

	try:
		with pytest.raises(EnterprisePrivacyBudgetUnavailable):
			PostgresEnterprisePrivacyBudgetStore(database).reserve(
				tenant_a, "rollback-release", 0.25, 1.0,
			)
		with database.connection_for_tenant(tenant_a) as connection:
			budget_rows = connection.execute("""
				SELECT count(*) AS count
				FROM pamha.enterprise_privacy_budgets
				WHERE tenant_id = %s
			""", (tenant_a,)).fetchone()["count"]
			release_rows = connection.execute("""
				SELECT count(*) AS count
				FROM pamha.enterprise_privacy_budget_releases
				WHERE tenant_id = %s
			""", (tenant_a,)).fetchone()["count"]
		assert budget_rows == 0
		assert release_rows == 0
	finally:
		with psycopg.connect(admin_dsn) as connection:
			connection.execute(sql.SQL("DROP TRIGGER {} ON pamha.enterprise_privacy_budget_releases").format(
				sql.Identifier(trigger_name),
			))
			connection.execute(sql.SQL("DROP FUNCTION public.{}()").format(
				sql.Identifier(function_name),
			))

	assert PostgresEnterprisePrivacyBudgetStore(database).reserve(
		tenant_a, "rollback-release", 0.25, 1.0,
	)


def test_postgres_deletion_retries_partial_failure_and_replays_restore_tombstones(
	postgres_repositories,
):
	database, recommendations, scores, tenants, *_ = postgres_repositories
	tenant_a = tenants[0]
	subject = f"synthetic-recovery-subject-{uuid.uuid4().hex}"
	recommendations.create(
		tenant_a, "journal_entry", f"recovery-entry-{uuid.uuid4().hex}", subject,
		{"subject_ref": subject, "entry": "synthetic restore fixture"},
		actor_ref="synthetic-actor", retain_history=True,
	)

	class TransientArchiveTarget:
		name = "synthetic_archive"

		def __init__(self):
			self.present = True
			self.fail_once = True

		def delete_subject(self, _tenant_id, subject_ref, _actor_ref):
			assert subject_ref == subject
			if self.fail_once:
				self.fail_once = False
				raise ConnectionError("synthetic archive outage")
			deleted = int(self.present)
			self.present = False
			return deleted

		def contains_subject(self, _tenant_id, subject_ref):
			assert subject_ref == subject
			return self.present

	archive = TransientArchiveTarget()
	coordinator = PostgresDeletionCoordinator(
		database,
		(
			RecommendationDeletionTarget(recommendations),
			ScoreDeletionTarget(scores),
			archive,
		),
		required_targets=frozenset({"recommendations", "scores", "synthetic_archive"}),
	)
	request = coordinator.request_erasure(
		tenant_a, subject, actor_ref="synthetic-actor",
	)
	with pytest.raises(ConnectionError, match="synthetic archive outage"):
		coordinator.process(tenant_a, request.request_id)

	assert not recommendations.contains_subject(tenant_a, subject)
	with database.connection_for_tenant(tenant_a) as connection:
		request_row = connection.execute("""
			SELECT status FROM pamha.deletion_requests
			WHERE tenant_id = %s AND request_id = %s
		""", (tenant_a, uuid.UUID(request.request_id))).fetchone()
		failed_receipt = connection.execute("""
			SELECT status, last_error_code FROM pamha.deletion_target_receipts
			WHERE tenant_id = %s AND request_id = %s AND target_name = 'synthetic_archive'
		""", (tenant_a, uuid.UUID(request.request_id))).fetchone()
	assert request_row["status"] == "retry_required"
	assert failed_receipt["status"] == "retry_required"
	assert failed_receipt["last_error_code"] == "ConnectionError"

	retried = coordinator.process(tenant_a, request.request_id)
	assert retried.complete
	assert retried.status == "complete"
	assert not archive.present

	archive.present = True
	replayed = coordinator.reapply_tombstones(
		tenant_a, (subject,), actor_ref="synthetic-recovery-operator",
	)
	assert len(replayed) == 1
	assert replayed[0].complete
	assert not archive.present
	assert not recommendations.contains_subject(tenant_a, subject)


def test_postgres_token_revocations_are_shared_tenant_scoped_and_expirable(postgres_repositories):
	(
		runtime_database,
		_,
		_,
		tenants,
		reader_database,
		writer_database,
		maintenance_database,
	) = postgres_repositories
	tenant_a, tenant_b = tenants
	checker = PostgresTokenRevocationChecker(reader_database)
	writer = PostgresTokenRevocationWriter(writer_database)
	maintenance = PostgresTokenRevocationMaintenance(maintenance_database)
	now = datetime.now(timezone.utc)
	issuer = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_synthetic"
	token_id = uuid.uuid4().hex
	session_id = uuid.uuid4().hex
	claims = {
		"custom:tenant_id": tenant_a,
		"iss": issuer,
		"jti": token_id,
		"origin_jti": session_id,
		"exp": int((now + timedelta(minutes=5)).timestamp()),
	}

	with pytest.raises(TokenRevocationUnavailable) as failure:
		PostgresTokenRevocationChecker(runtime_database)(claims)
	assert isinstance(failure.value.__cause__, errors.InsufficientPrivilege)
	assert checker(claims) is False
	session_expires_at = (now + timedelta(hours=1)).astimezone(timezone(
		timedelta(hours=3),
	))
	assert writer.revoke(
		claims,
		reason_code="account_disabled",
		session_expires_at=session_expires_at,
	) == 2
	assert checker(claims) is True
	assert PostgresTokenRevocationChecker(reader_database)(claims) is True
	assert checker({
		**claims,
		"custom:tenant_id": tenant_b,
	}) is False
	assert checker({
		**claims,
		"jti": uuid.uuid4().hex,
	}) is True

	with reader_database.connection_for_tenant(tenant_a) as connection:
		rls = connection.execute("""
			SELECT relrowsecurity, relforcerowsecurity
			FROM pg_catalog.pg_class
			WHERE oid = 'pamha.token_revocations'::regclass
		""").fetchone()
	assert rls == {
		"relrowsecurity": True,
		"relforcerowsecurity": True,
	}
	with reader_database.connection_for_tenant(tenant_b) as connection:
		row = connection.execute("""
			SELECT count(*) AS count
			FROM pamha.token_revocations
			WHERE tenant_id = %s
		""", (tenant_a,)).fetchone()
	assert row["count"] == 0

	with reader_database.connection_for_tenant(tenant_a) as connection:
		rows = connection.execute("""
			SELECT revocation_id, identifier_type, identifier_sha256
			FROM pamha.token_revocations
			WHERE tenant_id = %s AND issuer = %s
		""", (tenant_a, issuer)).fetchall()
		assert {row["identifier_type"] for row in rows} == {"jti", "origin_jti"}
		assert all(
			token_id not in row["identifier_sha256"]
			and session_id not in row["identifier_sha256"]
			for row in rows
		)
		origin = connection.execute("""
			SELECT revocation_id, expires_at
			FROM pamha.token_revocations
			WHERE tenant_id = %s AND issuer = %s AND identifier_type = 'origin_jti'
		""", (tenant_a, issuer)).fetchone()
	assert origin is not None
	assert origin["expires_at"] == session_expires_at.astimezone(timezone.utc)
	origin_revocation_id = origin["revocation_id"]

	with pytest.raises(errors.InsufficientPrivilege):
		with reader_database.connection_for_tenant(tenant_a) as connection:
			connection.execute("""
				DELETE FROM pamha.token_revocations WHERE tenant_id = %s
			""", (tenant_a,))
	with pytest.raises(errors.InsufficientPrivilege):
		with writer_database.connection_for_tenant(tenant_a) as connection:
			connection.execute("""
				DELETE FROM pamha.token_revocations WHERE tenant_id = %s
			""", (tenant_a,))
	with pytest.raises(errors.InsufficientPrivilege):
		with writer_database.connection_for_tenant(tenant_b) as connection:
			connection.execute("""
				INSERT INTO pamha.token_revocations (
					revocation_id, tenant_id, issuer, identifier_type,
					identifier_sha256, revoked_at, expires_at, reason_code
				) VALUES (%s, %s, %s, 'jti', %s, %s, %s, 'account_disabled')
			""", (
				uuid.uuid4(), tenant_a, issuer, "0" * 64, now,
				now + timedelta(minutes=1),
			))
	with pytest.raises(errors.InsufficientPrivilege):
		with maintenance_database.connection_for_tenant(tenant_a) as connection:
			connection.execute("""
				INSERT INTO pamha.token_revocations (
					revocation_id, tenant_id, issuer, identifier_type,
					identifier_sha256, revoked_at, expires_at, reason_code
				) VALUES (%s, %s, %s, 'jti', %s, %s, %s, 'account_disabled')
			""", (
				uuid.uuid4(), tenant_a, issuer, "0" * 64, now,
				now + timedelta(minutes=1),
			))
	with pytest.raises(errors.InsufficientPrivilege):
		with maintenance_database.connection_for_tenant(tenant_a) as connection:
			connection.execute("""
				UPDATE pamha.token_revocations
				SET reason_code = 'changed'
				WHERE tenant_id = %s
			""", (tenant_a,))
	with pytest.raises(errors.CheckViolation):
		with writer_database.connection_for_tenant(tenant_a) as connection:
			connection.execute("""
				INSERT INTO pamha.token_revocations (
					revocation_id, tenant_id, issuer, identifier_type,
					identifier_sha256, revoked_at, expires_at, reason_code
				) VALUES (%s, %s, %s, 'jti', %s, %s, %s, 'account_disabled')
			""", (
				uuid.uuid4(), tenant_a, issuer, "malformed", now,
				now + timedelta(minutes=1),
			))

	with psycopg.connect(os.environ["PAMHA_TEST_POSTGRES_DSN"]) as connection:
		connection.execute("""
			UPDATE pamha.token_revocations
			SET revoked_at = clock_timestamp() - interval '2 seconds',
				expires_at = clock_timestamp() - interval '1 second'
			WHERE tenant_id = %s AND issuer = %s
				AND revocation_id = %s
		""", (tenant_a, issuer, origin_revocation_id))

	claims_with_other_token = {**claims, "jti": uuid.uuid4().hex}
	assert checker(claims_with_other_token) is False
	assert maintenance.purge_expired(tenant_a, batch_size=1) == 1
	assert checker(claims_with_other_token) is False
	assert checker(claims) is True
